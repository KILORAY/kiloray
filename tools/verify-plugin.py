#!/usr/bin/env python3
"""Exercise an explicitly pinned battery-check plugin over paired HTTPS. Read pairing code on stdin."""
import argparse
import importlib.util
import json
import math
from pathlib import Path
import re
import statistics
import sys
import time
import uuid

spec = importlib.util.spec_from_file_location("stability", Path(__file__).with_name("verify-android-stability.py"))
stability = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stability)
PATH = "/v1/automation"


def run(read, devices, digest, limit):
    key = "verify-plugin-" + uuid.uuid4().hex
    request = dict(op="plugin.run", digest=digest, id=key, devices=devices, limit=limit,
                   grants=["battery.read"], params={"min": 0}, overrides={devices[-1]: {"min": 100}})
    print(json.dumps(dict(event="submit", batch=key, limit=limit)), flush=True)
    receipt = None
    for _ in range(2):
        info = read(PATH, request)
        pin = info["plugin"]
        if (info["id"] != key or pin["digest"] != digest or pin["grants"] != request["grants"]
                or info["limit"] != limit or (receipt is not None and info["submitted"] != receipt)):
            raise RuntimeError("Batch receipt mismatch")
        receipt = info["submitted"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        info = read(PATH, dict(op="status", id=key))
        jobs = info["jobs"]
        if info["plugin"] != pin or info["submitted"] != receipt or [j["device"] for j in jobs] != devices:
            raise RuntimeError("Batch identity mismatch")
        if not any(j["status"] in {"queued", "running", "waiting"} for j in jobs):
            break
        time.sleep(.2)
    else:
        raise RuntimeError("Timeout. Check the original batch before retrying.")
    for i, job in enumerate(jobs):
        msg = job["message"]
        level = msg.get("level") if isinstance(msg, dict) else None
        threshold = 100 if i == len(devices) - 1 else 0
        if (job["status"] != "done" or job["attempt"] != 1 or type(level) is not int
                or not 0 <= level <= 100 or msg.get("ok") is not (level >= threshold)):
            raise RuntimeError(f"Unexpected result on device {i + 1}, status={job['status']}")
    return [j["duration_ms"] for j in jobs]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--digest", required=True, help="SHA-256 of your signed battery-check example")
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 11))
    parser.add_argument("devices", nargs="+")
    args = parser.parse_args()
    ids = args.devices
    if not re.fullmatch(r"[a-f0-9]{64}", args.digest):
        parser.error("Invalid digest")
    if not (2 <= len(ids) <= 32 and len(ids) == len(set(ids))
            and all(re.fullmatch(r"KILO[A-F0-9]{20}", identity) for identity in ids)):
        parser.error("Specify 2 to 32 distinct Android device IDs")
    read = stability.client(sys.stdin.readline().strip(), args.host)
    if read("/v1/heartbeat").get("plugin_sdk_version") != 1:
        raise RuntimeError("Unsupported plugin version")
    plugins = read(PATH, dict(op="plugin.list"))["plugins"]
    if not any(p["digest"] == args.digest and p["trusted"] is True
               and p["manifest"]["id"] == "app.kiloray.battery-check"
               and p["manifest"]["permissions"] == ["battery.read"] for p in plugins):
        raise RuntimeError("Trusted battery-check plugin missing")
    for limit in range(1, min(3, len(ids)) + 1):
        start = time.monotonic()
        durations = []
        for _ in range(args.rounds):
            durations.extend(run(read, ids, args.digest, limit))
        elapsed = time.monotonic() - start
        print(json.dumps(dict(event="complete", limit=limit, rounds=args.rounds, devices=len(ids),
                              jobs=len(durations), seconds=round(elapsed, 3),
                              p50_ms=statistics.median(durations),
                              p95_ms=sorted(durations)[math.ceil(.95 * len(durations)) - 1],
                              max_ms=max(durations))), flush=True)


if __name__ == "__main__":
    main()
