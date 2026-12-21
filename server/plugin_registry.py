"""Signed local packages. Author trust, installation and per-batch grants are independent."""
import base64
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from android_errors import AndroidError
from plugin_format import validate_grants, validate_manifest, validate_params
from project_layout import PROJECT

VERIFY = PROJECT / "plugin-sdk" / "signature.cjs"
VERIFY_SLOTS = threading.BoundedSemaphore(2)
HEX = re.compile(r"[0-9a-f]{64}")
MAX_BUNDLE = 65536


def _expect(ok, message, status=400):
    if not ok:
        raise AndroidError(message, status)


def _fingerprint(value):
    _expect(isinstance(value, str) and HEX.fullmatch(value), "需要完整的小写 SHA-256 指纹")
    return value


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("插件包有重复字段")
        result[key] = value
    return result


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise AndroidError("插件包格式无效或字段重复", 400) from None


@functools.lru_cache(maxsize=32)
def _verified_payload(bundle, pem):
    # Cache only immutable verified bytes. Trust and registry membership are never cached.
    node = shutil.which("node")
    _expect(node, "未找到 Node 运行时", 503)
    opts = dict(user=65534, group=65534, extra_groups=[]) if os.getuid() == 0 else {}
    request = {"bundle": base64.b64encode(bundle).decode(), "publicKey": pem.decode("ascii")}
    _expect(VERIFY_SLOTS.acquire(timeout=1), "插件验签繁忙", 429)
    try:
        result = subprocess.run(
            [node, "--max-old-space-size=64", str(VERIFY)],
            cwd="/", env={"PATH": "/usr/bin:/bin"}, input=json.dumps(request).encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, **opts,
        )
    except (OSError, subprocess.SubprocessError):
        raise AndroidError("插件验证器不可用", 503) from None
    finally:
        VERIFY_SLOTS.release()
    _expect(result.returncode == 0 and 0 < len(result.stdout) <= MAX_BUNDLE, "签名验证失败或插件包损坏", 403)
    return result.stdout


def _verify(raw, pem):
    _expect(0 < len(raw) <= MAX_BUNDLE, "插件包大小无效")
    _json(raw)
    payload = _json(_verified_payload(raw, pem))
    validate_manifest(payload["manifest"])
    return payload


class PluginRegistry:
    """The gateway shares its SQLite connection and RLock with the durable queue."""

    def __init__(self, api, db, lock):
        self.trust = Path(api.state) / "plugin-trust"
        self.db, self.lock = db, lock
        db.execute("""CREATE TABLE IF NOT EXISTS local_plugins(
            digest TEXT PRIMARY KEY, publisher TEXT NOT NULL, plugin_id TEXT NOT NULL,
            version TEXT NOT NULL, manifest TEXT NOT NULL, bundle BLOB, generation INTEGER NOT NULL,
            UNIQUE(publisher, plugin_id, version))""")

    def key(self, publisher):
        path = self.trust / (_fingerprint(publisher) + ".pem")
        try:
            _expect(not self.trust.is_symlink() and not path.is_symlink() and path.is_file(),
                    "发布者未受信任或信任已撤销", 403)
            with path.open("rb") as f:
                pem = f.read(2049)
        except OSError:
            raise AndroidError("无法读取受信任的发布者公钥", 403) from None
        _expect(len(pem) <= 2048 and pem.isascii() and hashlib.sha256(pem).hexdigest() == publisher,
                "发布者公钥指纹不匹配", 403)
        return pem

    def install(self, data):
        _expect(set(data) == {"op", "publisher", "bundle"}, "安装参数无效")
        publisher, blob = data["publisher"], data["bundle"]
        pem = self.key(publisher)
        _expect(type(blob) is str and len(blob) <= 87384, "插件包过大或编码无效")
        try:
            raw = base64.b64decode(blob, validate=True)
        except ValueError:
            raise AndroidError("插件包编码无效", 400) from None
        _expect(base64.b64encode(raw).decode() == blob, "插件包编码无效")
        m = _verify(raw, pem)["manifest"]
        digest = hashlib.sha256(raw).hexdigest()
        with self.lock, self.db:
            self.key(publisher)
            old = self.db.execute(
                "SELECT digest FROM local_plugins WHERE publisher=? AND plugin_id=? AND version=?",
                (publisher, m["id"], m["version"]),
            ).fetchone()
            _expect(not old or old[0] == digest, "同一发布者的已发布版本不可覆盖，请升级版本号", 409)
            self.db.execute(
                """INSERT INTO local_plugins VALUES(?,?,?,?,?,?,1)
                ON CONFLICT(digest) DO UPDATE SET bundle=excluded.bundle,
                generation=generation+1 WHERE local_plugins.bundle IS NULL
                    AND local_plugins.publisher=excluded.publisher""",
                (digest, publisher, m["id"], m["version"], json.dumps(m), raw),
            )
            # Equivalent public keys can have different file fingerprints (LF vs CRLF).
            # Check after the upsert, inside the write transaction, including reinstalls.
            owner = self.db.execute("SELECT publisher FROM local_plugins WHERE digest=?", (digest,)).fetchone()
            _expect(owner and owner[0] == publisher, "相同插件包已绑定其他发布者指纹，请核对原公钥文件", 409)
        return dict(publisher=publisher, digest=digest, manifest=m)

    def manage(self, data):
        if data["op"] == "plugin.install":
            return self.install(data)
        with self.lock, self.db:
            if data["op"] == "plugin.list":
                _expect(set(data) == {"op"}, "列表参数无效")
                plugins = []
                for digest, publisher, m in self.db.execute(
                    "SELECT digest,publisher,manifest FROM local_plugins WHERE bundle IS NOT NULL ORDER BY rowid DESC"
                ):
                    try:
                        self.key(publisher)
                        trusted = True
                    except AndroidError:
                        trusted = False
                    plugins.append(dict(publisher=publisher, digest=digest, manifest=json.loads(m), trusted=trusted))
                return {"plugins": plugins}
            _expect(data["op"] == "plugin.remove" and set(data) == {"op", "digest"}, "未知插件操作或参数")
            digest = _fingerprint(data["digest"])
            # Leave a version pin. Reinstallation cannot silently revive queued jobs.
            removed = self.db.execute(
                "UPDATE local_plugins SET bundle=NULL WHERE digest=? AND bundle IS NOT NULL", (digest,)
            ).rowcount
            return dict(digest=digest, removed=bool(removed))

    def resolve(self, digest):
        with self.lock:
            row = self.db.execute(
                "SELECT publisher,bundle,generation FROM local_plugins WHERE digest=? AND bundle IS NOT NULL",
                (_fingerprint(digest),),
            ).fetchone()
        _expect(row, "插件未安装或已移除", 404)
        publisher, raw, generation = row
        _expect(hashlib.sha256(raw).hexdigest() == digest, "插件内容已变化", 403)
        payload = _verify(raw, self.key(publisher))
        return dict(publisher=publisher, generation=generation, digest=digest), payload

    def prepare(self, data):
        _expect(set(data) <= {"op", "digest", "id", "devices", "limit", "params", "overrides", "grants"},
                "插件仅接受已安装的内容摘要和运行参数")
        pin, payload = self.resolve(data.get("digest"))
        m = payload["manifest"]
        pin.update(id=m["id"], version=m["version"], grants=validate_grants(m, data.get("grants")))
        params = validate_params(m, data.get("params", {}))
        ids = data.get("devices")
        _expect(isinstance(ids, list) and 1 <= len(ids) <= 32 and
                all(isinstance(i, str) and ("ios" if i.startswith("IOS") else "android") in m["platforms"]
                    for i in ids), "插件与目标设备平台不兼容")
        overrides = data.get("overrides", {})
        _expect(isinstance(overrides, dict) and len(overrides) <= len(ids)
                and overrides.keys() <= set(ids), "仅可为目标设备指定参数")
        for values in overrides.values():
            validate_params(m, values)
        return pin, m["name"], params

    def check_active(self, pin):
        self.key(pin["publisher"])
        with self.lock:
            ok = self.db.execute(
                """SELECT 1 FROM local_plugins WHERE digest=? AND generation=?
                   AND publisher=? AND bundle IS NOT NULL""",
                (pin["digest"], pin["generation"], pin["publisher"]),
            ).fetchone()
        _expect(ok, "插件已移除或重新安装，请重新授权", 403)

    def for_job(self, pin, platform):
        current, payload = self.resolve(pin["digest"])
        m = payload["manifest"]
        current.update(id=m["id"], version=m["version"], grants=validate_grants(m, pin["grants"]))
        _expect(pin == current and platform in m["platforms"], "插件版本、授权或设备不符", 403)
        return payload
