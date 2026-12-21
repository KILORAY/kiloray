"""Signed package lifecycle with real Ed25519 / QuickJS and a temporary device API."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import threading
import time

from android_errors import AndroidError
from automation import Automation
from plugin_registry import _verified_payload
from test_automation import A, B, Devices

SDK = Path(__file__).resolve().parents[1] / "plugin-sdk"
SAMPLE = SDK / "examples" / "battery-check"


class PluginRuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = Devices(Path(tmp.name))
        self.restart()
        self.private = self.api.state / "author.pem"
        public = self.api.state / "public.pem"
        subprocess.run(["node", str(SDK / "cli.cjs"), "keygen", self.private, public],
                       check=True, stdout=subprocess.DEVNULL)
        self.public = public.read_bytes()
        self.publisher = hashlib.sha256(self.public).hexdigest()
        self.key = self.q.plugins.trust / (self.publisher + ".pem")
        self.key.parent.mkdir()
        self.key.write_bytes(self.public)
        self.m = json.loads((SAMPLE / "manifest.json").read_text())
        self.digest = None
        self.addCleanup(_verified_payload.cache_clear)

    def restart(self):
        self.q = Automation(self.api, launch=False)
        self.addCleanup(self.q.db.close)

    def bundle(self, src=None):
        code = """const sign = require(process.argv[1]).signBundle
        const [manifest, source] = JSON.parse(require('fs').readFileSync(0))
        process.stdout.write(sign(manifest,source,require('fs').readFileSync(process.argv[2],'utf8')))"""
        return subprocess.check_output(
            ["node", "-e", code, SDK / "signature.cjs", self.private],
            input=json.dumps([self.m, src or (SAMPLE / "main.js").read_text()]).encode())

    def install(self, src=None, raw=None):
        raw = raw or self.bundle(src)
        self.digest = hashlib.sha256(raw).hexdigest()
        req = dict(op="plugin.install", bundle=base64.b64encode(raw).decode(), publisher=self.publisher)
        self.assertEqual(self.q.request(req)["digest"], self.digest)
        return raw

    def submit(self, **options):
        return self.q.request(dict(dict(op="plugin.run", id="plugin-test-0001", digest=self.digest,
                                        devices=[A], grants=self.m["permissions"]), **options))

    def execute(self, n=0, key="plugin-test-0001"):
        b = self.q.batches[key]
        job = b["jobs"][n]
        job["status"] = "running"
        self.q.active[job["device"]] = b["id"]
        self.q.execute(b, job)
        return job

    def test_battery_batch_idempotent_versioned_isolated_from_scripts(self):
        bundle = self.install()
        opts = dict(devices=[A, B], overrides={B: {"min": 90}})
        first = self.submit(**opts)
        self.install(raw=bundle)
        self.assertEqual(first, self.submit(**opts))
        self.assertEqual(self.q.request({"op": "list"})["scripts"], [])
        with self.assertRaises(AndroidError):
            self.q.request({"op": "script", "id": self.digest})
        self.assertEqual(first["plugin"]["grants"], ["battery.read"])
        self.assertEqual(self.execute()["message"], {"level": 82, "ok": True})
        self.restart()
        self.assertEqual(self.execute(1)["message"], {"level": 82, "ok": False})
        self.assertEqual(len(self.q.batches), 1)
        with self.assertRaises(AndroidError):
            self.submit(params={"min": 1})

    def test_denies_extra_source_grants_and_bad_params(self):
        self.install()
        for opts in [dict(grants=[]), dict(grants=["battery.read","input.key"]),
                     dict(source="return 5"), dict(params={"min": True}),
                     dict(overrides={A: {"min": -1}}), dict(devices=["IOS" + "A"*20])]:
            with self.subTest(opts=opts), self.assertRaises(AndroidError):
                self.submit(**opts)
        self.assertFalse(self.q.batches)

    def test_rejects_unrelated_overrides_before_parsing_values(self):
        self.install()
        for invalid in ({B: {"min": -1}}, {A: {}, B: {}}, []):
            with self.subTest(overrides=invalid), self.assertRaises(AndroidError) as exc:
                self.submit(overrides=invalid)
            self.assertIn("目标设备", str(exc.exception))
        self.assertFalse(self.q.batches)

    def test_publisher_fingerprint_pinned_across_pem_line_endings(self):
        raw = self.install()
        alternate = self.public.replace(b"\n", b"\r\n")
        alias = hashlib.sha256(alternate).hexdigest()
        (self.key.parent / (alias + ".pem")).write_bytes(alternate)
        request = dict(op="plugin.install", publisher=alias, bundle=base64.b64encode(raw).decode())
        for removed in (False, True):
            if removed:
                self.q.request({"op": "plugin.remove", "digest": self.digest})
            with self.subTest(removed=removed), self.assertRaises(AndroidError) as exc:
                self.q.request(request)
            self.assertEqual(exc.exception.code, 409)
            current = self.q.request({"op": "plugin.list"})["plugins"]
            self.assertEqual([row["publisher"] for row in current], [] if removed else [self.publisher])
        self.install(raw=raw)
        self.submit()
        self.assertEqual(self.execute()["status"], "done")

    def test_only_verification_429_is_retryable(self):
        self.install()
        self.submit()
        _verified_payload.cache_clear()
        with patch("plugin_registry.VERIFY_SLOTS") as slots:
            slots.acquire.return_value = False
            job = self.execute()
            self.assertEqual((job["status"], job["retries"]), ("waiting", 1))
            self.assertIn("验签", job["message"])
            job["retries"] = 4
            self.assertEqual(self.execute()["status"], "failed")
        self.q.request({"op": "retry", "id": "plugin-test-0001"})
        with patch.object(self.api, "_wf_state", side_effect=AndroidError("设备繁忙", 429)):
            job = self.execute()
            self.assertEqual((job["status"], job["retries"]), ("failed", 0))
            self.assertIn("设备繁忙", job["message"])

    def test_bad_publisher_package_and_immutable_revision(self):
        raw = self.install()
        original = self.digest
        self.key.unlink()
        self.assertFalse(self.q.request({"op": "plugin.list"})["plugins"][0]["trusted"])
        with self.assertRaises(AndroidError):
            self.install(raw=raw)
        self.key.write_bytes(b"untrusted")
        with self.assertRaises(AndroidError):
            self.submit()
        self.key.write_bytes(self.public)
        tampered = json.loads(raw)
        tampered["signature"] = base64.b64encode(bytes(64)).decode()
        for blob in [b"X"*65537, b"{", json.dumps(tampered).encode(), raw.replace(b'{',b'{"format":1,',1)]:
            with self.assertRaises(AndroidError):
                self.install(raw=blob)
        with self.assertRaises(AndroidError) as exc:
            self.install("return 999")
        self.assertEqual(exc.exception.code, 409)
        self.assertEqual(self.q.request({"op": "plugin.list"})["plugins"][0]["digest"], original)

    def test_removal_invalidates_queued_jobs_even_after_reinstall(self):
        raw = self.install()
        self.submit()
        request = dict(op="plugin.remove", digest=self.digest)
        self.assertTrue(self.q.request(request)["removed"])
        self.assertFalse(self.q.request(request)["removed"])
        self.install(raw=raw)
        self.assertEqual(self.execute()["status"], "failed")

    def test_signature_and_digest_checked_on_restart(self):
        self.install()
        self.submit()
        with self.q.db:
            self.q.db.execute("UPDATE local_plugins SET bundle=?", (b'invalid',))
        self.restart()
        self.assertEqual(self.execute()["status"], "failed")

    def test_ungranted_device_action_blocked_before_dispatch(self):
        self.install('await step("test", () => home()); return true')
        self.submit()
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertIn("input.key", job["message"])
        self.assertFalse(self.api.changes)
        self.assertFalse(job["dirty"])

    def test_isolated_guest_and_private_device_identity(self):
        self.m["permissions"] = []
        self.install("return [typeof __bridge, typeof require, typeof process, typeof fetch, "
                     "typeof WebSocket, typeof device.id, typeof device.name, device.os]")
        self.submit()
        self.assertEqual(self.execute()["message"], ["undefined"] * 7 + ["android"])

    def test_granted_writes_require_steps(self):
        self.m["permissions"] = ["input.key"]
        self.install("home();return 1")
        self.submit()
        self.assertEqual(self.execute()["status"], "failed")
        self.assertFalse(self.api.changes)

    def test_checkpointed_write(self):
        self.m["permissions"] = ["input.key"]
        self.m["limits"]["maxCalls"] = 3  # begin + home + commit, no charge for the final result
        self.install('return await step("confirm", async()=>{home();return true})')
        self.submit()
        self.assertEqual(self.execute()["status"], "done")
        self.assertEqual(self.api.changes, [(A,3)])
        self.assertEqual(self.execute()["status"], "done")
        self.assertEqual(self.api.changes, [(A,3)])

    def test_resume_rejects_changed_branch_before_second_write(self):
        self.m["permissions"] = ["battery.read", "input.key"]
        self.install("""
            if (battery().level > 50) {
                await step('original', () => home())
                throw Error('模拟中断')
            }
            return await step('changed', () => back())
        """)
        self.submit()
        self.assertEqual(self.execute()["status"], "failed")
        self.assertEqual(self.api.changes, [(A, 3)])
        self.restart()
        self.q.request({"op": "retry", "id": "plugin-test-0001"})
        old = self.api.v2
        self.api.v2 = lambda i, op, *args: {"level": 10} if op == "battery/get" else old(i, op, *args)
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertIn("分支不一致", job["message"])
        self.assertEqual(self.api.changes, [(A, 3)])

    def test_device_lock_wait_observes_deadline_and_revocation(self):
        for revoke in (False, True):
            with self.subTest(revoke=revoke):
                self.m["version"] = "1.0.1" if revoke else "1.0.0"
                self.m["limits"]["timeoutMs"] = 15000 if revoke else 500
                self.install("return true")
                key = "plugin-test-lock-" + str(int(revoke))
                self.submit(id=key)
                job = self.q.batches[key]["jobs"][0]
                waiting = threading.Event()
                lock = self.q.device_lock(A)

                def observed_lock(_device):
                    waiting.set()
                    return lock

                with patch.object(self.q, "device_lock", side_effect=observed_lock), lock:
                    worker = threading.Thread(target=self.execute, kwargs={"key": key})
                    worker.start()
                    self.assertTrue(waiting.wait(2))
                    if revoke:
                        self.key.unlink()
                    worker.join(2)
                    self.assertFalse(worker.is_alive())
                self.assertEqual(job["status"], "failed")
                self.assertIn("信任" if revoke else "超时", job["message"])
                self.assertFalse(self.q.active)

    def test_budget_cannot_be_raised_by_guest(self):
        self.m["limits"]["maxCalls"] = 1
        self.install("log('one');log('two');return 1")
        self.submit()
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertIn("动作限制", job["message"])

    def test_wall_timeout_and_slot_release(self):
        self.m["limits"]["timeoutMs"] = 500
        self.install("sleep(5000);return 1")
        self.submit()
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertIn("超时", job["message"])
        self.assertFalse(self.q.active)

    def test_cpu_timeout(self):
        self.install("while(true){}")
        self.submit()
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertLess(job["duration_ms"], 10000)
        self.assertFalse(self.q.active)

    def test_revocation_during_run(self):
        self.install('log("started");sleep(3500);return 1')
        self.submit()
        t = threading.Thread(target=self.execute)
        t.start()
        job = self.q.batches["plugin-test-0001"]["jobs"][0]
        until = time.monotonic() + 2
        while not job["logs"] and time.monotonic() < until:
            time.sleep(.02)
        self.assertIn("started", job["logs"])
        self.key.unlink()
        t.join(2)
        self.assertEqual(job["status"], "failed")
        self.assertIn("信任", job["message"])

    def test_oversized_result(self):
        self.install("return 'x'.repeat(2500)")
        self.submit()
        self.assertEqual(self.execute()["status"], "failed")

    def test_memory_limit(self):
        self.install("new Uint8Array(32 * 1024 * 1024); return 1")
        self.submit()
        self.assertEqual(self.execute()["status"], "failed")
        self.assertFalse(self.q.active)

    def test_microtask_budget(self):
        self.install("while (true) await Promise.resolve(1)")
        self.submit()
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertLess(job["duration_ms"], 7000)
        self.assertFalse(self.q.active)

    def test_protocol_privilege_does_not_come_from_guest(self):
        self.install("""JSON.stringify = () => '{"op":"home","args":[]}'
                        battery(); return true""")
        self.submit()
        job = self.execute()
        self.assertEqual(job["status"], "failed")
        self.assertIn("input.key", job["message"])
        self.assertFalse(self.api.changes)
