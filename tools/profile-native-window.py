#!/usr/bin/env python3
"""Profile the pinned VVF CLI without Studio batching, rendering, or output files."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio_range import FIELDS, HEADER, executable, inspect_vvf

TIMEOUT = 180
RSS_FIELDS = {"VmRSS": "rss_kib", "VmHWM": "hwm_kib"}


def rss(pid):
    try:
        lines = Path(f"/proc/{pid}/status").read_text().splitlines()
    except OSError:
        return {}
    values = {}
    for line in lines:
        key, separator, after = line.partition(":")
        if separator and key in RSS_FIELDS:
            values[RSS_FIELDS[key]] = int(after.split()[0])
    return values


def rchar(pid):
    try:
        for line in Path(f"/proc/{pid}/io").read_text().splitlines():
            if line.startswith("rchar:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


def drainer(pipe, target):
    view = memoryview(target)
    while view:
        consumed = pipe.readinto(view)
        if not consumed:
            raise RuntimeError("decoder or reference ended within a frame")
        view = view[consumed:]


def probe(cli, source, spec, window, workers, *, instrumented=False, exact=False):
    width, height, num, den, count = spec
    size = 3 * width * height
    frame = bytearray(size)
    expected_header = HEADER.pack(b"RGBV", *spec)
    sha = hashlib.sha256() if exact else None
    highest = 0
    sampled = 0

    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as err:
        ledger = Path(work) / "decode.jsonl"
        cmd = [cli, "decode", str(source), "-o", "-", "--start", "0", "--end", str(count),
               "--decode-n", "0", "--no-afro", "--workers", str(workers),
               "--window-frames", str(window)]
        if instrumented:
            cmd.extend(("--shadow-ledger", str(ledger), "--shadow-events", "64"))
        # Keep the classic CLI policy for independently reproducible runs.
        env = os.environ.copy()
        env["VVF_PROGRESSIVE"] = "0"
        t0 = time.perf_counter()
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=err, env=env) as proc:
            done = threading.Event()

            def watch():
                nonlocal highest, sampled
                while not done.is_set():
                    current = rss(proc.pid).get("hwm_kib")
                    if current is not None:
                        sampled += 1
                        highest = max(highest, current)
                    done.wait(.01)

            monitor = threading.Thread(target=watch, daemon=True)
            timer = threading.Timer(TIMEOUT, proc.kill)
            timer.daemon = True
            monitor.start()
            timer.start()
            try:
                if proc.stdout.read(HEADER.size) != expected_header:
                    raise RuntimeError("native decoder returned the wrong source shape")
                for index in range(count):
                    drainer(proc.stdout, frame)
                    if index == 0:
                        first = time.perf_counter() - t0
                        first_rss = rss(proc.pid)
                    if sha is not None:
                        sha.update(frame)
                    if index == count // 2:
                        mid_read = rchar(proc.pid)
                last = time.perf_counter() - t0
                final_read = rchar(proc.pid)
                if proc.stdout.read(1):
                    raise RuntimeError("native decoder returned trailing data")
                if proc.wait() != 0:
                    raise RuntimeError("native decoder exited unsuccessfully")
                total = time.perf_counter() - t0
            except RuntimeError as exc:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                err.seek(0)
                raise RuntimeError(f"{exc}: {err.read(8192).decode(errors='replace')}") from exc
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                done.set()
                timer.cancel()
                monitor.join()
        err.seek(0)
        diagnostic = err.read(65536).decode(errors="replace")
        tile_frames = re.search(r"decoded_tile_frames=(\d+)", diagnostic)
        shadow = None
        if instrumented:
            entries = [json.loads(line) for line in ledger.read_text().splitlines()]
            shadow = [row for row in entries if row.get("type") == "summary" and row.get("operation") == "decode"]
            if not shadow or any(row["successes"] != row["count"] for row in shadow):
                raise RuntimeError("native decoder telemetry is missing or incomplete")
        return {"first_frame_sec": first, "first_frame_decoder_rss_kib": first_rss.get("rss_kib"),
                "decoder_sampled_hwm_kib": highest if sampled else None, "decoder_rss_samples": sampled,
                "last_frame_sec": last, "total_process_sec": total,
                "decoder_rchar_mid": mid_read, "decoder_rchar_last_before_exit": final_read,
                "decoded_tile_frames": int(tile_frames[1]) if tile_frames else None,
                "decode_stage_telemetry": shadow, "rgb8_sha256": sha.hexdigest() if sha else None}


def oracle(ref, spec):
    sha = hashlib.sha256()
    remaining = spec[0] * spec[1] * 3 * spec[4]
    with ref.open("rb") as source:
        if source.read(HEADER.size) != HEADER.pack(b"RGBV", *spec):
            raise ValueError("reference does not match VVF metadata")
        while remaining:
            part = source.read(min(remaining, 1024**2))
            if not part:
                raise ValueError("reference is truncated")
            sha.update(part)
            remaining -= len(part)
        if source.read(1):
            raise ValueError("reference has trailing data")
    return sha.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vvf", required=True)
    parser.add_argument("--window", type=int, nargs="+", default=[4,8])
    parser.add_argument("--workers", type=int, nargs="+", default=[2,4])
    parser.add_argument("--repeats", type=int, choices=range(1,6), default=3)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    if any(not 1 <= item <= 8 for item in args.window + args.workers):
        parser.error("windows and worker counts must be between 1 and 8")
    cli = executable(args.vvf)
    source = args.source.resolve()
    meta = inspect_vvf(cli, source)
    spec = tuple(meta[key] for key in FIELDS)
    if not 1 <= spec[4] <= 64:
        parser.error("probe accepts a short source of at most 64 frames")
    if any(window * spec[0] * spec[1] * 3 > 192 * 1024**2 for window in args.window):
        parser.error("requested native window exceeds the Studio byte budget")
    reference = oracle(args.reference, spec)
    configs = [(w, jobs) for w in dict.fromkeys(args.window) for jobs in dict.fromkeys(args.workers)]
    results = {config: [] for config in configs}
    for repeat in range(args.repeats):
        # Reverse alternate runs to reduce order and warm-cache bias.
        for window, jobs in (configs if repeat % 2 == 0 else configs[::-1]):
            result = probe(cli, source, spec, window, jobs)
            results[(window, jobs)].append(result)
            print(f"run {repeat + 1}: {window=} {jobs=} {result['total_process_sec']:.3f} s",
                  file=sys.stderr, flush=True)
    entries = []
    for (window,jobs), passes in results.items():
        audited = probe(cli, source, spec, window, jobs, instrumented=True, exact=True)
        if audited["rgb8_sha256"] != reference:
            raise SystemExit(f"exact pixel comparison failed for {window=} {jobs=}")
        entries.append({"window_frames": window, "workers": jobs, "timed": passes,
                        "median_total_sec": statistics.median(row["total_process_sec"] for row in passes),
                        "median_first_frame_sec": statistics.median(row["first_frame_sec"] for row in passes),
                        "untimed_independent_audit": audited})
    print(json.dumps({"scope": "Native decoder process only; no Studio, proxy, audio or presentation",
                      "encoded_bytes": source.stat().st_size, "video": meta,
                      "cpu_affinity": sorted(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else None,
                      "cases": entries}, indent=2))

if __name__ == "__main__":
    main()
