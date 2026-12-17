"""Exact bounded stereo peak envelopes for Studio's revision-pinned linked A1."""
import argparse
import json
import os
from pathlib import Path
import stat
import struct

from studio import Project, StudioError, index, require
from studio_audio import RATE, SAMPLE_BYTES, _spans, audio_path, frame_to_sample

MAX_BINS = 512
MAX_WINDOW_BYTES = 4 * 1024**2
READ_CHUNK = 64 * 1024
PCM_FRAME = struct.Struct("<hh")


class Envelope:
    def __init__(self, lo, hi, bins):
        self.cursor = lo
        self.bounds = [lo + (hi - lo) * i // bins for i in range(bins + 1)]
        self.index = 0
        self.points = []
        self.peaks = [32767, -32768, 32767, -32768]

    def advance(self, count, read=None):
        while count:
            end = self.bounds[self.index + 1]
            block = min(count, end - self.cursor)
            lo_l, hi_l, lo_r, hi_r = self.peaks
            if read is None:
                lo_l, hi_l = min(lo_l, 0), max(hi_l, 0)
                lo_r, hi_r = min(lo_r, 0), max(hi_r, 0)
            else:
                block = min(block, READ_CHUNK // SAMPLE_BYTES)
                raw = read(block * SAMPLE_BYTES)
                require(len(raw) == block * SAMPLE_BYTES, "PCM waveform window is truncated")
                for left, right in PCM_FRAME.iter_unpack(raw):
                    lo_l, hi_l = min(lo_l, left), max(hi_l, left)
                    lo_r, hi_r = min(lo_r, right), max(hi_r, right)
            self.peaks = [lo_l, hi_l, lo_r, hi_r]
            self.cursor += block
            count -= block
            if self.cursor == end:
                self.points.append({"start_sample": self.bounds[self.index], "end_sample": end,
                                    "left": self.peaks[:2], "right": self.peaks[2:]})
                self.index += 1
                self.peaks = [32767, -32768, 32767, -32768]


def _signature(info):
    require(stat.S_ISREG(info.st_mode), "unsafe PCM waveform source")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def timeline_waveform(project, revision, start, end, bins):
    """Report exact extrema of the locally available linked PCM; no full-asset hash."""
    revision, start, end = index(revision, "revision"), index(start, "start frame"), index(end, "end frame")
    require(type(bins) is int and 1 <= bins <= MAX_BINS, "waveform bins must be 1..512")
    snap = project.state()
    require(snap["revision"] == revision, "stale waveform revision")
    fmt, duration = project.validate(snap["graph"])
    require(fmt is not None and start < end <= duration, "waveform range is outside the timeline")
    num, den = fmt[2:]
    def sample(frame):
        return frame_to_sample(frame, num, den)

    lo, hi = sample(start), sample(end)
    require(bins <= hi - lo, "waveform bins exceed the sample count")
    require((hi - lo) * SAMPLE_BYTES <= MAX_WINDOW_BYTES, "waveform window exceeds 4 MiB PCM work limit")

    accumulator = Envelope(lo, hi, bins)
    frame_at, total_read = 0, 0
    sources = {}
    for identity, source_start, source_end in _spans(snap["graph"]):
        next_frame = frame_at + source_end - source_start
        t0, t1 = sample(frame_at), sample(next_frame)
        frame_at = next_frame
        if t0 >= hi:
            break
        a, b = max(t0, lo), min(t1, hi)
        if a >= b:
            continue
        if identity not in sources:
            project.asset_path(identity)
            path = audio_path(project, identity)
            pcm = _signature(path.stat(follow_symlinks=False)) if path is not None else None
            if pcm:
                source = project.asset(identity)
                require(pcm[2] == frame_to_sample(source.count, source.num, source.den) * SAMPLE_BYTES,
                        "PCM sidecar length does not match the Studio asset")
            sources[identity] = path, pcm
        path, signature = sources[identity]
        data_end = min(b, t0 + sample(source_end) - sample(source_start)) if path else a
        if a < data_end:
            offset = (sample(source_start) + a - t0) * SAMPLE_BYTES
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                require(_signature(os.fstat(fd)) == signature, "PCM waveform source changed")
                def read(size):
                    nonlocal offset, total_read
                    part = os.pread(fd, size, offset)
                    offset += len(part)
                    total_read += len(part)
                    return part
                accumulator.advance(data_end-a, read)
                require(_signature(os.fstat(fd)) == signature, "PCM waveform source changed")
            finally:
                os.close(fd)
        accumulator.advance(b - max(a, data_end))
    # Positioned picture-only layers can outlast A1; the extra tail is silent.
    accumulator.advance(hi - accumulator.cursor)
    for identity, (path, signature) in sources.items():
        current = audio_path(project, identity)
        require(current == path and (current is None or
                _signature(current.stat(follow_symlinks=False)) == signature), "PCM waveform source changed")
    require(project.state()["revision"] == revision, "stale waveform revision")
    return {"schema": "vvf-studio.waveform/1", "revision": revision, "start_frame": start,
            "end_frame": end, "sample_rate": RATE, "channels": 2, "points": accumulator.points,
            "pcm_bytes_read": total_read, "source_validation": "window-stat-preview-not-full-hash"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--start", type=int, required=True, help="first included timeline frame")
    parser.add_argument("--end", type=int, required=True, help="first excluded timeline frame")
    parser.add_argument("--bins", type=int, required=True)
    args = parser.parse_args()
    try:
        project = Project(args.project)
        try:
            print(json.dumps(timeline_waveform(project, args.revision, args.start, args.end, args.bins),
                             sort_keys=True))
        finally:
            project.close()
    except (OSError, ValueError, StudioError) as exc:
        parser.exit(1, f"Studio waveform: {exc}\n")


if __name__ == "__main__":
    main()
