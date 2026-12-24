"""Durable paired-host JS queue. A step is the unit of recovery, never a JS stack."""

from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from android_errors import AndroidError
from automation_device import Device, IosDevice, close, line
from plugin_format import authorize, validate_params
from plugin_registry import PluginRegistry
from project_layout import SERVER

RUNNER = SERVER / "automation-runner.cjs"
DEVICE_ID_RE = re.compile(r"(?:KILO|IOS)[A-F0-9]{20}")
WRITES = {"open", "swipe", "tap", "back", "home", "input", "tap_point", "swipe_points", "press_key"}
OPS = {
    "battery": 0,
    "page": 0,
    "log": 1,
    "sleep": 1,
    "open": 1,
    "tap": 1,
    "tap_point": 2,
    "home": 0,
    "input": 1,
    "swipe": 0,
    "swipe_points": 5,
    "press_key": 1,
    "screenshot_hash": 0,
    "wait_change": 2,
    "back": 0,
    "wait": 2,
    "begin": 1,
    "commit": 2,
    "result": 1,
    "failure": 1,
}
LIVE = {"running", "queued", "waiting", "pausing", "stopping"}


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def require(ok, message="参数无效"):
    if not ok:
        raise AndroidError(message, 400)


def compact(value, size):
    require(len(encode(value)) <= size, "脚本结果或参数过大")
    return value


class Interrupted(Exception):
    pass


@contextmanager
def _plugin_device_lock(lock, end, check):
    """Observe cancellation, revocation and the plugin deadline during contention."""
    while not lock.acquire(timeout=min(0.1, max(0, end - time.monotonic()))):
        check()
    try:
        check()
        yield
    finally:
        lock.release()


class Automation:
    def __init__(self, api, launch=True):
        self.api = api
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.active = {}
        self.hosted = None
        self.batches = {}
        self.db = sqlite3.connect(api.state / "automation.sqlite", check_same_thread=False)
        os.chmod(api.state / "automation.sqlite", 0o600)
        self.db.execute("CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS scripts(id TEXT PRIMARY KEY, name TEXT, source TEXT)")
        self.plugins = PluginRegistry(api, self.db, self.lock)
        # Separate index keeps old releases able to read/write the two-column table.
        self.db.execute("CREATE TABLE IF NOT EXISTS finished(id TEXT PRIMARY KEY)")
        latest = {r[0] for r in self.db.execute("SELECT id FROM batches ORDER BY rowid DESC LIMIT 100")}
        rows = self.db.execute(
            "SELECT b.id,b.data,f.id FROM batches b LEFT JOIN finished f ON b.id=f.id "
            "WHERE f.id IS NULL OR b.rowid IN (SELECT rowid FROM batches ORDER BY rowid DESC LIMIT 100) "
            "ORDER BY b.rowid"
        )
        for key, data, indexed in rows:
            batch = self.batches[key] = json.loads(data)
            changed = False
            for j in batch["jobs"]:
                if j["status"] in ("running", "pausing", "stopping"):
                    changed = True
                    j["status"] = (
                        "review"
                        if j.get("dirty")
                        else {"running": "queued", "pausing": "paused", "stopping": "stopped"}[j["status"]]
                    )
                    j["message"] = (
                        "服务重启，写入结果需核对" if j["status"] == "review" else "服务重启，保留已完成步骤"
                    )
            if changed:
                self.save(batch)
            if not indexed and self.finished(batch):
                self.db.execute("INSERT OR IGNORE INTO finished VALUES (?)", (key,))
                if key not in latest:
                    self.batches.pop(key)
        self.db.commit()
        api.automation = self
        if launch:
            threading.Thread(target=self.schedule, daemon=True, name="automation-queue").start()

    @staticmethod
    def finished(batch):
        return all(j["status"] in ("done", "closed") for j in batch["jobs"])

    def save(self, batch):
        with self.db:
            self.db.execute(
                "INSERT INTO batches VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                (batch["id"], encode(batch)),
            )
            if self.finished(batch):
                self.db.execute("INSERT OR IGNORE INTO finished VALUES (?)", (batch["id"],))

    def request(self, data):
        op = data.get("op")
        key = data.get("id")
        if isinstance(op, str) and op.startswith("hosted."):
            # The standalone offline SDK uses this queue without host-only modules.
            with self.lock:
                if self.hosted is None:
                    from hosted_jobs import HostedJobs
                    self.hosted = HostedJobs(self, _plugin_device_lock)
            return self.hosted.request(data)
        pin = None
        if isinstance(op, str) and op.startswith("plugin."):
            try:
                if op != "plugin.run":
                    return self.plugins.manage(data)
                pin, name, params = self.plugins.prepare(data)
                version = pin["digest"]
            except ValueError as exc:
                raise AndroidError(str(exc), 400) from None
        if op in ("inspect", "apps"):
            i = data.get("device")
            if isinstance(i, str) and i.startswith("IOS"):
                res = self.api.call("/ios_api/v1/list?id=" + i + "&probe=0")
                rows = (res.get("data") or {}).get("list") if res.get("code") == 200 else []
                row = rows[0] if rows else None
                if not row or row.get("state") != "running":
                    raise AndroidError("iOS 云机未运行或不存在", 404)
            else:
                row = self.api.target(i)
            lock = self.device_lock(i)
            if not lock.acquire(blocking=False):
                raise AndroidError("云机正在执行任务")
            try:
                if self.occupied(i):
                    raise AndroidError("云机正在执行任务")
                device = IosDevice(self.api, i, row["created"], lambda: None) if i.startswith("IOS") else Device(self.api, i, row["created"], lambda: None)
                try:
                    if op == "apps":
                        return {"apps": device.apps(icons=True)}
                    return {"nodes": device.page(), "width": row.get("width", 780), "height": row.get("height", 1688)}
                finally:
                    device.close()
            finally:
                lock.release()
        if op in ("save", "run"):
            src = data.get("source")
            name = data.get("name")
            require(isinstance(src, str) and src.strip() and len(src.encode()) <= 32768)
            require(isinstance(name, str) and 0 < len(name.strip()) <= 80)
            version = hashlib.sha256(encode([name, src]).encode()).hexdigest()
            with self.lock, self.db:
                self.db.execute("INSERT OR IGNORE INTO scripts VALUES (?,?,?)", (version, name, src))
            if op == "save":
                return {"version": version}
        if op in ("run", "plugin.run"):
            ids = data.get("devices")
            require(isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]{12,80}", key))
            require(
                isinstance(ids, list)
                and 1 <= len(ids) <= 32
                and all(isinstance(i, str) and DEVICE_ID_RE.fullmatch(i) for i in ids)
                and len(set(ids)) == len(ids)
            )
            limit = data.get("limit", 2)
            require(type(limit) is int and 1 <= limit <= 3)
            params = compact(params if pin else data.get("params", {}), 8192)
            overrides = compact(data.get("overrides", {}), 16384)
            require(
                isinstance(params, dict)
                and isinstance(overrides, dict)
                and set(overrides) <= set(ids)
                and all(isinstance(v, dict) for v in overrides.values())
            )
            identity = [ids, version, limit, params, overrides]
            if pin:
                identity.append(pin)
                for values in overrides.values():
                    compact({**params, **values}, 8192)
            digest = hashlib.sha256(encode(identity).encode()).hexdigest()
            with self.lock:
                if self.lookup(key):
                    return self.existing(key, digest)
            inventory = {}
            if any(i.startswith("KILO") for i in ids):
                rows = self.api.call("/container_api/v1/get_db", {})
                if rows.get("code") != 200:
                    raise AndroidError("无法核对云机清单", 503)
                for r in rows["data"]["list"]:
                    inventory[r["db_id"]] = r
            if any(i.startswith("IOS") for i in ids):
                ios_rows = self.api.call("/ios_api/v1/list?probe=0")
                if ios_rows.get("code") != 200:
                    raise AndroidError("无法核对 iOS 云机清单", 503)
                for r in ios_rows["data"]["list"]:
                    inventory[r["id"]] = r
            require(all(inventory.get(i, {}).get("created") for i in ids), "设备不属于当前主机")
            jobs = [
                dict(
                    device=i,
                    created=inventory[i]["created"],
                    name=inventory[i]["name"],
                    status="queued",
                    step="",
                    logs=[],
                    attempt=0,
                    saved={},
                    dirty=False,
                    reads=0,
                    message="",
                )
                for i in ids
            ]
            batch = dict(
                id=key,
                digest=digest,
                version=version,
                name=name,
                params=params,
                overrides=overrides,
                jobs=jobs,
                limit=limit,
                submitted=time.time(),
            )
            if pin:
                batch["plugin"] = pin
            with self.lock:
                if self.lookup(key):
                    return self.existing(key, digest)
                if sum(any(j["status"] in LIVE for j in b["jobs"]) for b in self.batches.values()) >= 32:
                    raise AndroidError("等待批次过多", 429)
                self.save(batch)
                self.batches[key] = batch
                self.wake.set()
                return self.view(batch)
        with self.lock:
            if op == "list":
                recent = set(list(self.batches)[-100:])
                scripts = [
                    dict(version=v, name=n)
                    for v, n in self.db.execute("SELECT id,name FROM scripts ORDER BY rowid DESC LIMIT 100")
                ]
                return dict(
                    scripts=scripts,
                    batches=[
                        dict(
                            id=b["id"],
                            name=b["name"],
                            submitted=b["submitted"],
                            count=len(b["jobs"]),
                            active=any(j["status"] in LIVE for j in b["jobs"]),
                        )
                        for b in sorted(self.batches.values(), key=lambda b: b["submitted"], reverse=True)
                        if any(j["status"] not in ("done", "closed") for j in b["jobs"]) or b["id"] in recent
                    ],
                )
            require(isinstance(key, str))
            if op == "script":
                row = self.db.execute("SELECT name,source FROM scripts WHERE id=?", (key,)).fetchone()
                if row:
                    return dict(name=row[0], source=row[1])
                raise AndroidError("脚本版本不存在", 404)
            batch = self.lookup(key)
            if not batch:
                raise AndroidError("批次不存在", 404)
            if op == "status":
                return self.view(batch)
            if data.get("device") is not None:
                require(any(j["device"] == data["device"] for j in batch["jobs"]), "当前批次不包含这台云机")
            require(op in ("pause", "resume", "stop", "retry", "ack"))
            for j in batch["jobs"]:
                if data.get("device") is not None and j["device"] != data["device"]:
                    continue
                status = j["status"]
                if op in ("pause", "stop") and status in LIVE | {"paused"}:
                    active = self.active.get(j["device"]) == key
                    j["status"] = (
                        ("pausing" if op == "pause" else "stopping")
                        if active
                        else ("paused" if op == "pause" else "stopped")
                    )
                elif (op == "resume" and status in ("paused", "waiting")) or (
                    op == "retry" and status in ("failed", "stopped", "waiting")
                ):
                    j.update(status="queued", message="", next_at=0, retries=0)
                elif op == "ack" and status == "review" and data.get("device") == j["device"]:
                    j.update(status="closed", message="人工核对后已终止")
            self.save(batch)
            self.wake.set()
            return self.view(batch)

    def view(self, b):
        return dict(
            **({"plugin": dict(b["plugin"])} if "plugin" in b else {}),
            id=b["id"],
            version=b["version"],
            name=b["name"],
            limit=b["limit"],
            submitted=b["submitted"],
            jobs=[
                {k: v for k, v in j.items() if k not in ("saved", "dirty")}
                for j in json.loads(encode(b["jobs"]))
            ],
        )

    def lookup(self, key):
        if key not in self.batches:
            row = self.db.execute("SELECT data FROM batches WHERE id=?", (key,)).fetchone()
            if row:
                self.batches[key] = json.loads(row[0])
        return self.batches.get(key)

    def existing(self, key, digest):
        batch = self.batches[key]
        if batch["digest"] != digest:
            raise AndroidError("同一批次不能更换脚本或参数")
        return self.view(batch)

    def device_lock(self, i):
        with self.api.lock:
            return self.api.locks.setdefault(i, threading.RLock())

    def occupied(self, i):
        with self.lock:
            return i in self.active

    def schedule(self):
        while True:
            self.wake.wait(0.8)
            self.wake.clear()
            try:
                with self.lock:
                    # Keep history on disk without polling years of completed work.
                    for key, b in list(self.batches.items())[:-100]:
                        if self.finished(b):
                            self.batches.pop(key)
                    for b in self.batches.values():
                        for j in b["jobs"]:
                            i = j["device"]
                            if (
                                len(self.active) >= 3
                                or list(self.active.values()).count(b["id"]) >= b["limit"]
                            ):
                                break
                            if (
                                i in self.active
                                or j["status"] not in ("queued", "waiting")
                                or j.get("next_at", 0) > time.time()
                            ):
                                continue
                            if any(
                                t["device"] == i and t["status"] == "review"
                                for other in self.batches.values()
                                for t in other["jobs"]
                            ):
                                j.update(status="paused", message="之前的操作待核对，请先处理对应批次")
                                self.save(b)
                                continue
                            self.active[i] = b["id"]
                            j.update(
                                status="running",
                                attempt=j["attempt"] + 1,
                                started=time.time(),
                                message="",
                                step="",
                                reads=0,
                            )
                            self.save(b)
                            threading.Thread(target=self.execute, args=(b, j), daemon=True).start()
            except Exception:
                import traceback

                traceback.print_exc(limit=2)

    def execute(self, b, j):
        i = j["device"]
        start = time.monotonic()
        end = start + 600
        pin = b.get("plugin")

        def check():
            if j["status"] != "running":
                raise Interrupted()
            if time.monotonic() >= end:
                raise TimeoutError()
            if pin:
                self.plugins.check_active(pin)

        is_ios = i.startswith("IOS")
        device = IosDevice(self.api, i, j["created"], check) if is_ios else Device(self.api, i, j["created"], check)
        state, msg = "failed", "脚本执行失败"
        try:
            package = None
            if pin:
                package = self.plugins.for_job(pin, "ios" if is_ios else "android")
                end = start + package["manifest"]["limits"]["timeoutMs"] / 1000
                check()
            lock = self.device_lock(i)
            with _plugin_device_lock(lock, end, check) if pin else lock:
                if not is_ios:
                    current = self.api._wf_state(i)["current"]
                    if current and current["status"] in ("PENDING", "RUNNING"):
                        raise AndroidError("旧版工作流正在执行", 503)
                device.target()
                lease_ctx = (self.api.task_lease(i, reason="plugin" if pin else "automation", ttl=600)
                             if (not is_ios and callable(getattr(self.api, "task_lease", None))) else nullcontext())
                with lease_ctx:
                    result = self.run(b, j, device, end, check, package)
                check()
                state, msg = "done", result
        except Interrupted:
            state, msg = "paused", "已暂停"
        except (AndroidError, OSError, subprocess.SubprocessError) as e:
            if isinstance(e, TimeoutError):
                msg = "脚本或页面读取超时"
            elif pin and package is None and isinstance(e, AndroidError) and e.code == 429:
                # Only pre-execution verification can be retried on 429. A device
                # response with the same status may follow a side effect.
                if j.get("retries", 0) < 4:
                    state, msg = "waiting", "插件验签繁忙，稍后重试"
                else:
                    msg = "插件验签持续繁忙，请稍后重试"
            elif isinstance(e, AndroidError) and e.code not in (201, 502, 503, 504):
                msg = str(e)[:200]
            elif j.get("retries", 0) < 4:
                state, msg = "waiting", "设备暂不可用，稍后重试"
            else:
                msg = "设备连续不可用，请检查连接"
        except (ValueError, TypeError, KeyError, IndexError) as e:
            msg = "脚本 CPU 时间超限" if str(e) == "interrupted" else str(e)[:200]
        except Exception:
            msg = "脚本执行器异常"
        finally:
            try:
                device.close()
            except OSError:
                pass
            with self.lock:
                if j["status"] == "stopping":
                    state, msg = "stopped", "已停止"
                if j["dirty"] and state != "done":
                    state, msg = "review", "步骤包含未确认的写操作，需人工核对。" + str(msg)[:160]
                if state == "waiting":
                    j["retries"] = j.get("retries", 0) + 1
                    j["next_at"] = time.time() + min(60, 3 ** j["retries"])
                j.update(
                    status=state,
                    message=msg,
                    reads=device.reads,
                    fallback=device.fallback,
                    duration_ms=round((time.monotonic() - start) * 1000),
                )
                self.active.pop(i, None)
                self.save(b)
                self.wake.set()

    def run(self, b, j, device, end, check, package=None):
        params = dict(b["params"], **b["overrides"].get(j["device"], {}))
        info = {"os": "ios" if j["device"].startswith("IOS") else "android"}
        if package:
            manifest = package["manifest"]
            source = package["source"]
            params = compact(validate_params(manifest, params), 8192)
            max_calls = manifest["limits"]["maxCalls"]
        else:
            with self.lock:
                source = self.db.execute("SELECT source FROM scripts WHERE id=?", (b["version"],)).fetchone()[0]
            info.update(name=j["name"], id=j["device"])
            max_calls = 999
        data = {"source": source, "params": params, "device": info}
        node = shutil.which("node")
        if not node:
            raise AndroidError("Node 运行时不可用")
        opts = {}
        if os.getuid() == 0:
            opts.update(user=65534, group=65534, extra_groups=[])
        proc = subprocess.Popen(
            [node, "--max-old-space-size=64", str(RUNNER)],
            env={"PATH": "/usr/bin:/bin"},
            cwd="/",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **opts,
        )
        current = None
        seen = set()

        def trace(text):
            j["logs"] = (j["logs"] + [str(text)[:180]])[-24:]

        try:
            reply = data
            for count in range(max_calls + 1):
                check()
                proc.stdin.write((encode(reply) + "\n").encode())
                proc.stdin.flush()
                msg = line(proc, min(end, time.monotonic() + 8), check)
                op, args = msg["op"], msg["args"]
                require(isinstance(op, str) and op in OPS and isinstance(args, list) and len(args) == OPS[op], "无效动作")
                if package:
                    check()
                    authorize(manifest, op)
                if count == max_calls and op not in ("failure", "result"):
                    raise ValueError("超过单次动作限制")
                value = None
                if op == "failure":
                    raise ValueError(str(args[0])[:200])
                if op == "result":
                    require(current is None, "步骤未结束")
                    require(set(j["saved"]) <= seen, "已确认步骤与当前分支不一致")
                    return compact(args[0], 2048)
                if op == "log":
                    trace(args[0])
                elif op == "sleep":
                    require(type(args[0]) is int and 0 <= args[0] <= 60000, "等待范围为 0–60000 毫秒")
                    until = time.monotonic() + args[0] / 1000
                    while time.monotonic() < until:
                        check()
                        time.sleep(max(0, min(0.15, until - time.monotonic())))
                elif op == "begin":
                    name = args[0]
                    require(
                        isinstance(name, str)
                        and 0 < len(name) <= 64
                        and current is None
                        and name not in seen
                        and len(seen) < 64,
                        "命名步骤不允许重复或嵌套",
                    )
                    seen.add(name)
                    j["step"] = name
                    if name in j["saved"]:
                        value = dict(done=True, value=j["saved"][name])
                        trace("已恢复 · " + name)
                    else:
                        if package:
                            # Do not execute a new branch before replaying committed steps.
                            require(j["saved"].keys() <= seen, "已确认步骤与当前分支不一致")
                        require(not j["dirty"], "请将写操作放入命名步骤并确认结果")
                        current = name
                        value = dict(done=False)
                        trace("开始 · " + name)
                elif op == "commit":
                    require(current is not None and args[0] == current, "步骤不匹配")
                    with self.lock:
                        j["saved"][current] = compact(args[1], 1024)
                        j["dirty"] = False
                        trace("已确认 · " + current)
                        current = None
                        self.save(b)
                else:
                    t = time.monotonic()
                    if op == "open":
                        try:
                            args = [device.resolve_app(args[0] if args else None)]
                        except ValueError as error:
                            reply = {"error": str(error)}
                            continue
                    if op in WRITES:
                        if package:
                            require(current is not None, "插件写操作必须放在命名步骤内")
                        with self.lock:
                            check()
                            j["dirty"] = True
                            self.save(b)
                    try:
                        value = device.action(op, args)
                    except ValueError as error:
                        reply = {"error": str(error)[:180]}
                        continue
                    j["reads"] = device.reads
                    trace("%s · %d ms" % (op, round((time.monotonic() - t) * 1000)))
                reply = {"value": value}
            raise ValueError("超过单次动作限制")
        finally:
            close(proc)
