#!/usr/bin/env python3
"""Live read-only batch check for an explicitly selected set of paired KILORAY guests."""

import argparse
import importlib.util
import json
from pathlib import Path
import re
import statistics
import sys
import time
import uuid

spec = importlib.util.spec_from_file_location(
    "stability", Path(__file__).with_name("verify-android-stability.py")
)
stability = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stability)

SCRIPT = """const level = await step("电池", async () => {
  const info = await battery()
  check(info.present && Number.isInteger(info.level) && info.level >= 0 && info.level <= 100)
  return info.level
})
return level < params.min ? "低" : "正常" """
PAGE = """const p = await readPage()
const counts = ["电池","显示","应用"].map(s => p.findAll(s).length)
check(counts.join(",") === "0,0,1", "需停留在中文设置首页")
return counts"""


def verify(read, ids, limit, page):
    key = "verify-" + uuid.uuid4().hex
    path = "/v1/automation"
    request = dict(
        op="run",
        id=key,
        devices=ids,
        limit=limit,
        name="只读批量复测",
        source=PAGE if page else SCRIPT,
        params={"min": 0},
        overrides={ids[-1]: {"min": 101}},
    )
    print(json.dumps(dict(batch=key, limit=limit, event="submit")), flush=True)
    for _ in range(2):
        if read(path, request)["id"] != key:
            raise RuntimeError("Batch receipt mismatch")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        jobs = read(path, dict(op="status", id=key))["jobs"]
        if not any(j["status"] in {"queued", "running", "waiting"} for j in jobs):
            break
        time.sleep(0.25)
    else:
        raise RuntimeError(
            "Timed out. Check the original batch in the client before retrying."
        )
    if [j["device"] for j in jobs] != ids:
        raise RuntimeError("Device mismatch")
    for i, j in enumerate(jobs):
        expected = [0, 0, 1] if page else ("低" if i == len(ids) - 1 else "正常")
        if j["status"] != "done" or j["message"] != expected or j["reads"] != int(page):
            raise RuntimeError(
                f"Unexpected result on device {i + 1}, status={j['status']}"
            )
    return [j["duration_ms"] for j in jobs], sum(bool(j["fallback"]) for j in jobs)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--host", required=True)
    cli.add_argument(
        "--settings-page",
        action="store_true",
        help="Expect Chinese Settings already open on the test device",
    )
    cli.add_argument("--rounds", type=int, choices=range(1, 31), default=1)
    cli.add_argument("devices", nargs="+")
    args = cli.parse_args()
    ids = args.devices
    if not (
        2 <= len(ids) <= 32
        and len(ids) == len(set(ids))
        and all(re.fullmatch(r"KILO[A-F0-9]{20}", i) for i in ids)
    ):
        cli.error("Specify 2 to 32 distinct KILORAY IDs")
    read = stability.client(sys.stdin.readline().strip(), args.host)
    if read("/v1/heartbeat").get("automation_version") != 1:
        raise RuntimeError("Unsupported automation version")
    for limit in (1, 2):
        start = time.monotonic()
        times = []
        fallbacks = 0
        for _ in range(args.rounds):
            durations, count = verify(read, ids, limit, args.settings_page)
            times.extend(durations)
            fallbacks += count
        print(
            json.dumps(
                dict(
                    limit=limit,
                    completed=len(times),
                    fallbacks=fallbacks,
                    seconds=round(time.monotonic() - start, 2),
                    median_task_ms=statistics.median(times),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
