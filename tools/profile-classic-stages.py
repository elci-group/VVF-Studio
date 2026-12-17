#!/usr/bin/env python3
"""Compare exact classic VVF with an optional research-only timer build."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import struct
import subprocess
import threading
import time

HEADER = struct.Struct("<4s5I")
CHUNK = 1024 * 1024
STAGES = {"read", "scene_parse", "sample_setup", "sample_integrity",
          "sample_code", "sample_emit"}


def measure(binary, source, start, end, header, expected, window, profile):
    args = [str(binary.resolve()), "decode", str(source.resolve()), "-o", "-",
            "--start", str(start), "--end", str(end), "--decode-n", "0",
            "--workers", "2", "--window-frames", str(window), "--no-afro"]
    env = dict(os.environ, VVF_PROGRESSIVE="0",
               VVF_CLASSIC_STAGE_PROBE="1" if profile else "0")
    digest = hashlib.sha256()
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env) as child:
        timer = threading.Timer(120, child.kill)
        t0 = time.monotonic()
        timer.start()
        # The probe emits six stderr lines and regular CLI diagnostics.
        # Read concurrently; retain only the first 64 KiB for diagnostics.
        messages = bytearray()

        def drain():
            for block in iter(lambda: child.stderr.read(CHUNK), b""):
                messages.extend(block[:max(0, 65536 - len(messages))])

        reader = threading.Thread(target=drain)
        reader.start()
        try:
            if child.stdout.read(HEADER.size) != header:
                raise ValueError("decoded header mismatch")
            size = 0
            for block in iter(lambda: child.stdout.read(CHUNK), b""):
                digest.update(block)
                size += len(block)
            if child.wait() != 0:
                raise RuntimeError("native decode failed")
            wall_ms = (time.monotonic() - t0) * 1000
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            reader.join()
            timer.cancel()
    if (size, digest.hexdigest()) != expected:
        raise ValueError("decoded RGB8 does not match the independent source")
    stage = {name: {"count": int(count), "thread_ms": int(ns) / 1e6}
             for name, count, ns in re.findall(r"^classic_stage (\w+) (\d+) (\d+)$",
                                              messages.decode(errors="replace"), re.M)}
    if profile and (set(stage) != STAGES or not stage["read"]["count"]):
        raise ValueError("patched CLI did not report complete classic stages")
    if not profile and stage:
        raise ValueError("unexpected stage timer output from control binary")
    return {"wall_ms_with_hash": wall_ms, "rgb8_bytes": size, "sha256": digest.hexdigest(),
            "stages": stage}


def digest_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ["reference", "source", "control", "instrumented"]:
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    source_digest = digest_file(args.source)
    with args.reference.open("rb") as ref:
        signature, w, h, num, den, frames = HEADER.unpack(ref.read(HEADER.size))
        if signature != b"RGBV" or not 8 <= frames <= 64 or not (w and h and num and den):
            parser.error("expected a short RGBV reference with at least eight frames")
        stride = 3 * w * h
        if stride > 32 * CHUNK or ref.seek(0, os.SEEK_END) != HEADER.size + frames * stride:
            parser.error("reference is not tightly packed bounded RGB8")
        cases = []
        for start, end, window in [(0, 8, 4), (0, 8, 8), (0, 1, 4), (7, 8, 4)]:
            header = HEADER.pack(signature, w, h, num, den, end - start)
            ref.seek(HEADER.size + start * stride)
            remaining = stride * (end - start)
            oracle = hashlib.sha256()
            while remaining:
                block = ref.read(min(CHUNK, remaining))
                if not block:
                    raise ValueError("source reference changed")
                remaining -= len(block)
                oracle.update(block)
            expected = (stride * (end - start), oracle.hexdigest())
            def run(binary, profile):
                return measure(binary, args.source, start, end, header, expected, window, profile)
            first = run(args.control, False)
            profiled = run(args.instrumented, True)
            last = run(args.control, False)
            cases.append({"interval": [start, end], "window": window,
                          "controls": [first, last], "probe": profiled,
                          "control_median_ms": statistics.median(r["wall_ms_with_hash"] for r in (first,last))})
    if digest_file(args.source) != source_digest:
        raise RuntimeError("source changed during the experiment")
    print(json.dumps({"bitstream_sha256": source_digest,
                      "control_binary_sha256": digest_file(args.control),
                      "instrumented_binary_sha256": digest_file(args.instrumented),
                      "workers": 2, "decode_n": 0, "runs": cases}, indent=2))


if __name__ == "__main__":
    main()
