"""Queue/restart tests use temporary storage and real QuickJS, never an ADB server."""

import tempfile
import threading
import unittest
from pathlib import Path

from automation import Automation
from android_api import AndroidAPI
from android_errors import AndroidError

A, B = "KILO" + "A" * 20, "KILO" + "B" * 20


class Devices:
    def __init__(self, path):
        self.state = path
        self.lock = threading.Lock()
        self.locks = {}
        self.changes = []
        self.online = True
        self.gen = "first"

    def _wf_state(self, i):
        return {"current": None}

    def call(self, path, body=None):
        if path.startswith("/ios_api/v1/list"):
            rows = list(getattr(self, "ios_rows", []))
            return {"code": 200, "data": {"list": rows}}
        return {"code": 200, "data": {"list": [self.target(i) for i in [A, B]]}}

    def target(self, i):
        if not self.online:
            raise AndroidError("offline", 201)
        return dict(db_id=i, name=i, created=self.gen)

    package = staticmethod(AndroidAPI.package)

    def framework(self, i, op, payload):
        assert op == "package.launchers"
        return {"apps": [dict(package_name="org.demo.clock", label="Clock", zh_label="时钟")]}

    def v2(self, i, op, body, query):
        if op == "activity/start":
            self.changes.append((i, body["package_name"]))
            return True
        if op == "battery/get":
            return {"level": 82}
        if op == "input/keyevent":
            self.changes.append((i, body["key_code"]))
            return True
        raise AssertionError(op)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = Devices(Path(tmp.name))
        self.restart()

    def restart(self):
        self.q = Automation(self.api, launch=False)
        self.addCleanup(self.q.db.close)

    def submit(self, src="return 1", **opts):
        req = dict(
            op="run", id="workflow-test1", devices=[A, B], source=src, name="test"
        )
        req.update(opts)
        return self.q.request(req)

    def start(self, index=0, key="workflow-test1"):
        b = self.q.batches[key]
        j = b["jobs"][index]
        self.q.active[j["device"]] = b["id"]
        j["status"] = "running"
        self.q.execute(b, j)
        return j

    def test_app_names_and_direct_package(self):
        self.assertEqual(self.q.request(dict(op="apps", device=A))["apps"][0]["zh_label"], "时钟")
        self.submit('await openApp("时钟"); await openApp("clock"); return true')
        self.assertEqual(self.start()["status"], "done")
        self.api.framework = lambda *a: self.fail("Package launches must skip enumeration")
        self.submit('await openApp("org.demo.clock"); return true', id="workflow-test2")
        self.assertEqual(self.start(1, "workflow-test2")["status"], "done")
        self.assertEqual(self.api.changes, [(A, "org.demo.clock")]*2+[(B, "org.demo.clock")])

    def test_ambiguous_and_unknown_names_do_not_launch(self):
        self.api.framework = lambda *a: {"apps": [dict(package_name=p, label="时钟") for p in ("a.clock","b.clock")]}
        self.submit('await openApp("时钟"); return true')
        job = self.start()
        self.assertIn("同名", job["message"])
        self.assertFalse(job["dirty"])
        self.api.framework = lambda *a: {"apps": []}
        self.assertIn("未找到", self.start(1)["message"])
        self.assertEqual(self.api.changes, [])

    def test_restart_keeps_open_jobs_and_recalls_old_receipts(self):
        self.submit()
        for n in range(105):
            key = f"completed-test-{n}"
            self.submit(id=key)
            batch = self.q.batches[key]
            for job in batch["jobs"]:
                job["status"] = "done"
            self.q.save(batch)
        restored = Automation(self.api, launch=False)
        self.addCleanup(restored.db.close)
        self.assertEqual(len(restored.batches), 101)
        self.assertIn("workflow-test1", restored.batches)
        self.assertNotIn("completed-test-0", restored.batches)
        receipt = restored.request(dict(op="status", id="completed-test-0"))
        self.assertEqual(receipt["jobs"][0]["status"], "done")

    def test_idempotency_and_frozen_script(self):
        first = self.submit()
        self.q.request(dict(op="save", source="return 2", name="test"))
        self.assertEqual(first, self.submit())
        with self.assertRaises(AndroidError):
            self.submit("return 3")
        self.assertEqual(self.start()["message"], 1)

    def test_read_only_branch_and_isolation(self):
        self.submit(
            "const b=await battery();return [typeof require,typeof process,typeof fetch,b.level<params.min]",
            params={"min": 10},
            overrides={B: {"min": 90}},
        )
        for n in [0, 1]:
            self.assertEqual(self.start(n)["message"], ["undefined"] * 3 + [bool(n)])

    def test_no_retry_of_unconfirmed_write(self):
        self.submit('await home(); throw Error("unknown")')
        self.assertEqual(self.start()["status"], "review")
        self.q.request(dict(op="retry", id="workflow-test1"))
        self.assertEqual(self.api.changes, [(A, 3)])
        self.assertEqual(
            self.q.request(dict(op="status", id="workflow-test1"))["jobs"][0]["status"],
            "review",
        )

    def test_resume_checkpoint_after_restart(self):
        self.submit('return await step("safe", async()=>{await home();return 77})')
        b = self.q.batches["workflow-test1"]
        b["jobs"][0].update(status="running", saved={"safe": 42})
        b["jobs"][1].update(status="running", dirty=True)
        self.q.save(b)
        self.restart()
        self.assertEqual(
            [j["status"] for j in self.q.batches[b["id"]]["jobs"]], ["queued", "review"]
        )
        self.assertEqual(self.start()["message"], 42)
        self.assertEqual(self.api.changes, [])

    def test_generation_and_outage(self):
        self.submit("await home();return 1")
        self.api.online = False
        self.assertEqual(self.start()["status"], "waiting")
        self.api.online = True
        self.api.gen = "changed"
        self.assertEqual(self.start()["status"], "failed")
        self.assertFalse(self.api.changes)

    def test_per_device_control(self):
        self.submit()
        ctl = lambda op: self.q.request(dict(op=op, id="workflow-test1", device=A))[
            "jobs"
        ][0]["status"]
        self.assertEqual(ctl("pause"), "paused")
        self.assertEqual(ctl("resume"), "queued")
        self.assertEqual(ctl("stop"), "stopped")
        self.assertEqual(self.start(1)["status"], "done")
        self.assertEqual(ctl("retry"), "queued")
        self.assertEqual(self.q.batches["workflow-test1"]["jobs"][1]["status"], "done")

    def test_limits_and_invalid_device(self):
        for opts in [
            dict(devices=[A, A]),
            dict(devices=["KILO" + "C" * 20]),
            dict(limit=4),
            dict(overrides={"other": {}}),
        ]:
            with self.assertRaises(AndroidError):
                self.submit(**opts)

    def test_syntax_errors_and_missing_results(self):
        self.submit("if (")
        self.assertEqual(self.start()["status"], "failed")
        self.submit("let a=42", id="workflow-test2")
        b = self.q.batches["workflow-test2"]
        j = b["jobs"][0]
        j["status"] = "running"
        self.q.execute(b, j)
        self.assertEqual(j["status"], "failed")

    def test_ios_automation_actions(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import json

        ios_id = "IOS" + "A" * 20
        events = []
        frame = [b"frame-one"]

        class Panel(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/snapshot.jpg"):
                    data = frame[0]
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n) or b"{}")
                events.append((self.path, body))
                frame[0] = b"frame-two"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        srv = HTTPServer(("127.0.0.1", 0), Panel)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            self.api.ios_rows = [dict(id=ios_id, db_id=ios_id, name="iOS-1", created="ios-gen1", state="running", web_port=port, ws_port=port)]
            src = (
                "const before = screenshotHash();"
                "await step('tap', async () => { tapPoint(0.5, 0.5); pressKey('power'); return true; });"
                "const changed = waitForChange(before, 2000);"
                "return { os: device.os, changed };"
            )
            self.submit(src, devices=[ios_id], id="workflow-ios1")
            b = self.q.batches["workflow-ios1"]
            j = b["jobs"][0]
            j["status"] = "running"
            self.q.execute(b, j)
            self.assertEqual(j["status"], "done")
            self.assertEqual(j["message"], {"os": "ios", "changed": True})
            self.assertEqual([p for p, _ in events], ["/api/touch", "/api/touch", "/api/key"])
        finally:
            srv.shutdown()
            srv.server_close()
