"""Offline smoke test for a signed package. No supervisor, host API or device sockets."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from android_errors import AndroidError
from automation import Automation


class SampleDevice:
    reads = 0

    def action(self, op, args):
        if op == "battery" and not args:
            return {"level": 82, "plugged": 0, "status": 3, "present": True}
        raise ValueError("此操作需要在实际主机上测试")


def simulate(queue, request):
    key = request["publicKey"].encode("ascii")
    publisher = hashlib.sha256(key).hexdigest()
    queue.plugins.trust.mkdir(mode=0o700)
    (queue.plugins.trust / (publisher + ".pem")).write_bytes(key)
    installed = queue.request(dict(op="plugin.install", bundle=request["bundle"], publisher=publisher))
    manifest = installed["manifest"]
    perms = manifest["permissions"]
    if set(perms) - {"battery.read"}:
        raise ValueError("离线模拟仅支持无设备权限或 battery.read，请在实际主机上测试其他权限")

    platform = manifest["platforms"][0]
    device_id = ("IOS" if platform == "ios" else "KILO") + "0" * 20
    pin, _, params = queue.plugins.prepare(dict(
        digest=installed["digest"], devices=[device_id], grants=perms, params=json.loads(request["params"]),
    ))
    package = queue.plugins.for_job(pin, platform)
    job = dict(device=device_id, status="running", logs=[], dirty=False, saved={})
    batch = dict(id="offline-sample", params=params, overrides={}, jobs=[job])
    end = time.monotonic() + manifest["limits"]["timeoutMs"] / 1000

    def check():
        if time.monotonic() >= end:
            raise TimeoutError("离线模拟执行超时")
        queue.plugins.check_active(pin)

    result = queue.run(batch, job, SampleDevice(), end, check, package)
    check()
    return dict(mode="离线模拟", platform=platform, result=result)


def main():
    request = json.load(sys.stdin.buffer)
    with TemporaryDirectory(prefix="kiloray-sdk-") as directory:
        queue = Automation(SimpleNamespace(state=Path(directory)), launch=False)
        with closing(queue.db):
            return simulate(queue, request)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (AndroidError, ValueError, TimeoutError) as exc:
        sys.exit("离线模拟失败 " + json.dumps(str(exc)[:220], ensure_ascii=False))
