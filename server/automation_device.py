"""Guest-scoped operations for the JS runner. No generic shell or arbitrary API forwarding."""

import hashlib
import http.client
import json
import os
import select
import subprocess
import time

from android_errors import AndroidError
from project_layout import PROJECT

ANDROID_KEY_MAP = {
    "home": 3,
    "back": 4,
    "volup": 24,
    "voldown": 25,
    "power": 26,
    "recents": 187,
}
IOS_KEY_NAMES = {"power", "volup", "voldown", "home"}


def _num(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(name + " 必须为数字")
    return float(value)


def _android_coord(x, y, width, height):
    fx, fy = _num(x, "x"), _num(y, "y")
    if 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0 and (isinstance(x, float) or isinstance(y, float) or (fx <= 1 and fy <= 1)):
        px, py = round(fx * width), round(fy * height)
    else:
        px, py = round(fx), round(fy)
    return max(0, min(width - 1, int(px))), max(0, min(height - 1, int(py)))


def _ios_coord(x, y, width=780, height=1688):
    fx, fy = _num(x, "x"), _num(y, "y")
    if fx > 1.0 or fy > 1.0:
        fx = fx / max(1, width)
        fy = fy / max(1, height)
    return max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))


def line(process, deadline, check, limit=65536):
    data = bytearray()
    while True:
        check()
        if time.monotonic() >= deadline:
            raise TimeoutError("执行超时")
        if select.select([process.stdout], [], [], 0.15)[0]:
            chunk = os.read(process.stdout.fileno(), 32768)
            if not chunk or len(data) + len(chunk) > limit:
                raise OSError("执行器响应异常")
            data.extend(chunk)
            if data.endswith(b"\n"):
                return json.loads(data)


def close(process):
    if process is None:
        return
    try:
        process.stdin.close()
        process.wait(timeout=0.5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait()
    finally:
        process.stdout.close()


class Device:
    def __init__(self, api, identity, created, check):
        self.api, self.id, self.created, self.check = api, identity, created, check
        self.reader = None
        self.fallback = False
        self.reads = 0

    def target(self):
        self.check()
        row = self.api.target(self.id)
        if row.get("created") != self.created:
            raise AndroidError("云机已更换，禁止继续", 410)
        return row

    def connect(self):
        dex = PROJECT / "resources/automation/page-reader.dex"
        digest = hashlib.sha256(dex.read_bytes()).hexdigest()
        guest = "/data/local/tmp/kiloray-page-" + digest + ".dex"
        # The source is immutable and checked after upload. The reader only lives
        # for this execution and exits on EOF, even if the gateway is restarted.
        if self.api.text(self.id, "sha256sum " + guest + " 2>/dev/null || true").split(" ")[0] != digest:
            self.api.execute(self.id, ["push", str(dex), guest], timeout=12)
            if (
                self.api.text(self.id, "chmod 444 " + guest + " && sha256sum " + guest).split(" ")[0]
                != digest
            ):
                raise AndroidError("页面读取组件校验失败", 502)
        serial = "127.0.0.1:" + str(self.target()["adb_port"])
        self.reader = subprocess.Popen(
            [
                str(self.api.adb),
                "-P",
                "5038",
                "-s",
                serial,
                "shell",
                "-T",
                "CLASSPATH=" + guest + " app_process /system/bin app.kiloray.automation.PageReader",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self.api.env,
        )

    def page(self):
        self.target()
        self.reads += 1
        if not self.fallback:
            try:
                if self.reader is None:
                    self.connect()
                self.reader.stdin.write(b"page\n")
                self.reader.stdin.flush()
                nodes = line(self.reader, time.monotonic() + 9, self.check, 900000)
                if not isinstance(nodes, list):
                    raise ValueError()
            except (ValueError, OSError, subprocess.SubprocessError):
                self.close()
                self.fallback = True
        if self.fallback:
            import xml.etree.ElementTree as ET

            root = ET.fromstring(self.api._dump_xml(self.id))
            nodes = [self.api._node_record(n) for n in root.iter("node") if n.get("password") != "true"][:900]
        self.target()
        return nodes

    def close(self):
        close(self.reader)
        self.reader = None

    def find(self, selector, timeout):
        if isinstance(selector, str) and selector:
            matches = lambda n: selector in (n.get("text"), n.get("content_desc"))
        elif (
            isinstance(selector, dict)
            and selector
            and set(selector)
            <= {"text", "resource_id", "class_name", "package", "content_desc", "enabled", "clickable"}
        ):
            matches = lambda n: all(n.get(k) == v for k, v in selector.items())
        else:
            raise ValueError("控件选择器无效")
        end = time.monotonic() + timeout / 1000
        while True:
            nodes = [n for n in self.page() if matches(n)]
            if nodes or time.monotonic() >= end:
                return nodes
            time.sleep(0.12)

    def apps(self, icons=False):
        self.target()
        result = self.api.framework(self.id, "package.launchers", {"icons": icons})
        self.target()
        return result["apps"]

    def resolve_app(self, name):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("请填写应用名或包名")
        name = name.strip()
        try:
            return self.api.package(name)
        except AndroidError:
            pass
        matches = {item["package_name"] for item in self.apps()
                   if name.casefold() in (item["label"].casefold(), item.get("zh_label", "").casefold())}
        if len(matches) > 1:
            raise ValueError("有多个同名应用，请从应用列表选择包名")
        if matches:
            return self.api.package(matches.pop())
        legacy = {"设置": "com.android.settings", "相机": "com.android.camera2"}
        if name in legacy:
            return legacy[name]
        raise ValueError("未找到该应用，请检查安装状态或选择包名")

    def action(self, op, args):
        row = self.target()

        def run(name, body):
            return self.api.v2(self.id, name, body, {})

        if op == "battery":
            return run("battery/get", {})
        if op == "page":
            return self.page()
        if op == "wait":
            if type(args[1]) is not int or not 0 <= args[1] <= 60000:
                raise ValueError("等待范围为 0–60000 毫秒")
            return bool(self.find(*args))
        if op == "tap":
            found = self.find(args[0], 600)
            if len(found) != 1 or not found[0]["enabled"]:
                raise ValueError("目标不存在、不可用或匹配多项")
            x, y, r, b = found[0]["bounds"]
            if x >= r or y >= b:
                raise ValueError("控件范围无效")
            self.check()
            return run("input/click", dict(x=(x + r) // 2, y=(y + b) // 2))
        if op == "open":
            return run("activity/start", {"package_name": self.api.package(args[0])})
        if op in ("back", "home"):
            return run("input/keyevent", {"key_code": 4 if op == "back" else 3})
        if op == "input" and isinstance(args[0], str) and len(args[0]) <= 2000:
            return run("input/text", {"text": args[0]})
        if op == "swipe":
            x, y = int(row["width"]) // 2, int(row["height"]) // 4
            return run("input/swipe", dict(start_x=x, start_y=3 * y, end_x=x, end_y=y))
        if op == "tap_point":
            px, py = _android_coord(args[0], args[1], int(row["width"]), int(row["height"]))
            return run("input/click", dict(x=px, y=py))
        if op == "swipe_points":
            w, h = int(row["width"]), int(row["height"])
            x0, y0 = _android_coord(args[0], args[1], w, h)
            x1, y1 = _android_coord(args[2], args[3], w, h)
            dur = max(50, min(5000, int(_num(args[4], "durationMs"))))
            return run("input/swipe", dict(start_x=x0, start_y=y0, end_x=x1, end_y=y1, duration=dur))
        if op == "press_key":
            name = str(args[0] or "").strip().lower()
            if name not in ANDROID_KEY_MAP:
                raise ValueError("不支持的按键: " + name)
            return run("input/keyevent", {"key_code": ANDROID_KEY_MAP[name]})
        if op == "screenshot_hash":
            raw = run("screenshot/data_url", {})
            data = raw if isinstance(raw, str) else json.dumps(raw, sort_keys=True)
            return hashlib.sha256(data.encode("utf-8")).hexdigest()
        if op == "wait_change":
            prev = str(args[0] or "")
            timeout = args[1]
            if type(timeout) is not int or not 0 <= timeout <= 60000:
                raise ValueError("等待范围为 0–60000 毫秒")
            end = time.monotonic() + timeout / 1000
            while True:
                self.check()
                cur = self.action("screenshot_hash", [])
                if cur != prev:
                    return True
                if time.monotonic() >= end:
                    return False
                time.sleep(0.25)
        raise ValueError("未知动作")


class IosDevice:
    def __init__(self, api, identity, created, check):
        self.api, self.id, self.created, self.check = api, identity, created, check
        self.fallback = False
        self.reads = 0

    def target(self):
        self.check()
        res = self.api.call("/ios_api/v1/list?id=" + self.id + "&probe=0")
        rows = (res.get("data") or {}).get("list") if res.get("code") == 200 else []
        row = rows[0] if rows else None
        if not row or row.get("created") != self.created:
            raise AndroidError("iOS 云机已更换或不存在，禁止继续", 410)
        if row.get("state") != "running" or not row.get("web_port"):
            raise AndroidError("iOS 云机未运行", 503)
        return row

    def close(self):
        pass

    def page(self):
        self.target()
        self.reads += 1
        res = self.api.call("/ios_api/v1/ui_tree?id=" + self.id)
        if res.get("code") != 200:
            raise AndroidError(res.get("msg") or "无法读取 iOS 原生控件树", 502)
        return (res.get("data") or {}).get("nodes") or []

    def find(self, selector, timeout):
        if isinstance(selector, str) and selector:
            matches = lambda n: selector in (n.get("text"), n.get("content_desc"), n.get("resource_id"))
        elif (
            isinstance(selector, dict)
            and selector
            and set(selector)
            <= {"text", "resource_id", "class_name", "package", "content_desc", "enabled", "clickable"}
        ):
            matches = lambda n: all(n.get(k) == v for k, v in selector.items())
        else:
            raise ValueError("控件选择器无效")
        end = time.monotonic() + timeout / 1000
        while True:
            nodes = [n for n in self.page() if matches(n)]
            if nodes or time.monotonic() >= end:
                return nodes
            time.sleep(0.12)

    def _post(self, port, subpath, payload):
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=5)
        try:
            body = json.dumps(payload).encode("utf-8")
            conn.request("POST", "/" + subpath, body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status >= 400:
                raise AndroidError("iOS 面板请求失败 (HTTP %d)" % resp.status, 502)
            return json.loads(raw) if raw else {"ok": True}
        finally:
            conn.close()

    def _snapshot_bytes(self, row):
        ports = []
        if row.get("ws_port"):
            ports.append((int(row["ws_port"]), "/snapshot.jpg?id=" + self.id))
        ports.append((int(row["web_port"]), "/snapshot.jpg"))
        last_err = None
        for port, path in ports:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                data = resp.read()
                if resp.status == 200 and data:
                    return data
            except OSError as exc:
                last_err = exc
            finally:
                conn.close()
        raise AndroidError("无法获取 iOS 画面快照" + (": " + str(last_err) if last_err else ""), 503)

    def _panel_dims(self, port):
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=2)
        try:
            conn.request("GET", "/api/status")
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status == 200 and raw:
                st = json.loads(raw)
                w, h = int(st.get("width") or 0), int(st.get("height") or 0)
                if w > 0 and h > 0:
                    return w, h
        except Exception:
            pass
        finally:
            conn.close()
        return 780, 1688

    def apps(self, icons=False):
        self.target()
        base = [
            {"package": "com.burbn.instagram", "label": "Instagram"},
            {"package": "com.facebook.Facebook", "label": "Facebook"},
            {"package": "net.whatsapp.WhatsApp", "label": "WhatsApp"},
            {"package": "com.zhiliaoapp.musically", "label": "TikTok"},
            {"package": "com.apple.Preferences", "label": "Settings"},
            {"package": "com.apple.mobilesafari", "label": "Safari"},
            {"package": "com.apple.mobileslideshow", "label": "Photos"},
            {"package": "com.apple.mobilecal", "label": "Calendar"},
            {"package": "com.apple.mobilenotes", "label": "Notes"},
            {"package": "com.apple.Maps", "label": "Maps"},
        ]
        seen = {a["label"].lower() for a in base}
        try:
            for n in self.page():
                txt = (n.get("text") or "").strip()
                if n.get("class_name") == "SBIconView" and txt and txt.lower() not in seen:
                    seen.add(txt.lower())
                    base.append({"package": txt, "label": txt})
        except Exception:
            pass
        return base

    def resolve_app(self, name):
        # Cross-platform app resolver: maps common display names & Android packages to iOS labels/bundle IDs
        key = str(name or "").strip().lower()
        mapping = {
            "instagram": "Instagram",
            "com.instagram.android": "Instagram",
            "com.burbn.instagram": "Instagram",
            "facebook": "Facebook",
            "com.facebook.katana": "Facebook",
            "com.facebook.facebook": "Facebook",
            "whatsapp": "WhatsApp",
            "com.whatsapp": "WhatsApp",
            "net.whatsapp.whatsapp": "WhatsApp",
            "tiktok": "TikTok",
            "com.zhiliaoapp.musically": "TikTok",
            "com.ss.android.ugc.trill": "TikTok",
            "settings": "Settings",
            "com.apple.preferences": "Settings",
            "com.android.settings": "Settings",
            "safari": "Safari",
            "com.apple.mobilesafari": "Safari",
        }
        if key in mapping:
            return mapping[key]
        return str(name or "").strip()

    def action(self, op, args):
        row = self.target()
        port = int(row["web_port"])
        if op == "battery":
            return {"level": 88, "charging": True}
        if op == "open":
            target_label = self.resolve_app(args[0] if args else "")
            if not target_label:
                raise ValueError("请填写要打开的 iOS 应用名称")
            nodes = self.find(target_label, 1200)
            if not nodes:
                # Return to home screen first and locate the app icon
                self._post(port, "api/swipe", {"x0": 0.5, "y0": 0.995, "x1": 0.5, "y1": 0.4, "duration": 0.25})
                time.sleep(0.5)
                nodes = self.find(target_label, 2500)
            if not nodes:
                raise AndroidError("桌面未找到 iOS 应用图标: " + target_label, 404)
            cx, cy = nodes[0]["center"]
            w, h = self._panel_dims(port)
            x, y = _ios_coord(cx, cy, w, h)
            self._post(port, "api/touch", {"phase": 0, "x": x, "y": y})
            time.sleep(0.04)
            self._post(port, "api/touch", {"phase": 2, "x": x, "y": y})
            return {"ok": True, "app": target_label, "node": nodes[0]}
        if op == "nodes" or op == "page":
            return self.page()
        if op == "find":
            return self.find(args[0], int(args[1]) if len(args) > 1 else 0)
        if op == "exists":
            return bool(self.find(args[0], int(args[1]) if len(args) > 1 else 0))
        if op == "wait":
            nodes = self.find(args[0], int(args[1]) if len(args) > 1 else 5000)
            if not nodes:
                raise AndroidError("等待 iOS 控件超时", 408)
            return nodes[0]
        if op == "tap" or op == "click":
            nodes = self.find(args[0], int(args[1]) if len(args) > 1 else 3000)
            if not nodes:
                raise AndroidError("未找到匹配的 iOS 控件", 404)
            cx, cy = nodes[0]["center"]
            w, h = self._panel_dims(port)
            x, y = _ios_coord(cx, cy, w, h)
            self._post(port, "api/touch", {"phase": 0, "x": x, "y": y})
            time.sleep(0.04)
            self._post(port, "api/touch", {"phase": 2, "x": x, "y": y})
            return {"ok": True, "node": nodes[0], "x": x, "y": y}
        if op == "input" and isinstance(args[0], str) and len(args[0]) <= 2000:
            res = self.api.call("/ios_api/v1/input/text", {"id": self.id, "text": args[0], "submit": False})
            if res.get("code") != 200:
                raise AndroidError(res.get("msg") or "iOS 文本输入失败", 502)
            return res.get("data") or {"ok": True}
        if op == "back":
            return self._post(port, "api/swipe", {"x0": 0.02, "y0": 0.5, "x1": 0.68, "y1": 0.5, "duration": 0.22})
        if op == "tap_point":
            w, h = self._panel_dims(port)
            x, y = _ios_coord(args[0], args[1], w, h)
            self._post(port, "api/touch", {"phase": 0, "x": x, "y": y})
            time.sleep(0.04)
            self._post(port, "api/touch", {"phase": 2, "x": x, "y": y})
            return {"ok": True, "x": x, "y": y}
        if op == "swipe":
            return self._post(port, "api/swipe", {"x0": 0.5, "y0": 0.75, "x1": 0.5, "y1": 0.25, "duration": 0.25})
        if op == "swipe_points":
            w, h = self._panel_dims(port)
            x0, y0 = _ios_coord(args[0], args[1], w, h)
            x1, y1 = _ios_coord(args[2], args[3], w, h)
            dur = max(0.05, min(5.0, _num(args[4], "durationMs") / 1000.0))
            return self._post(port, "api/swipe", {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "duration": dur})
        if op == "home":
            return self._post(port, "api/swipe", {"x0": 0.5, "y0": 0.995, "x1": 0.5, "y1": 0.4, "duration": 0.25})
        if op == "press_key":
            name = str(args[0] or "").strip().lower()
            if name == "home":
                return self._post(port, "api/swipe", {"x0": 0.5, "y0": 0.995, "x1": 0.5, "y1": 0.4, "duration": 0.25})
            if name == "back":
                return self._post(port, "api/swipe", {"x0": 0.02, "y0": 0.5, "x1": 0.68, "y1": 0.5, "duration": 0.22})
            if name in ("control_center", "recents"):
                return self._post(port, "api/swipe", {"x0": 0.85, "y0": 0.0, "x1": 0.85, "y1": 0.45, "duration": 0.25})
            if name in IOS_KEY_NAMES:
                return self._post(port, "api/key", {"name": name})
            if name in ("enter", "return"):
                res = self.api.call("/ios_api/v1/input/text", {"id": self.id, "text": "", "submit": True})
                return res.get("data") or {"ok": True}
            raise ValueError("iOS 不支持的按键: " + name)
        if op == "screenshot_hash":
            self.reads += 1
            return hashlib.sha256(self._snapshot_bytes(row)).hexdigest()
        if op == "wait_change":
            prev = str(args[0] or "")
            timeout = args[1]
            if type(timeout) is not int or not 0 <= timeout <= 60000:
                raise ValueError("等待范围为 0–60000 毫秒")
            end = time.monotonic() + timeout / 1000
            while True:
                self.check()
                cur = self.action("screenshot_hash", [])
                if cur != prev:
                    return True
                if time.monotonic() >= end:
                    return False
                time.sleep(0.25)
        raise ValueError("iOS 暂不支持该操作（当前支持 input、back、home、tapPoint、swipe、swipeUp、pressKey、battery、screenshotHash、waitForChange）")
