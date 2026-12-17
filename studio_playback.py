"""Immutable revision playback: ordered, bounded and independent of a display backend."""
from contextlib import closing
from itertools import islice
from pathlib import Path

from studio import HEADER, StudioError, Video, index, require
from studio_range import (
    DEFAULT_NATIVE_WORKERS, MAX_BATCH_BYTES, MAX_BATCH_FRAMES, MAX_NATIVE_WINDOW_BYTES,
    MAX_NATIVE_WINDOW_FRAMES, MAX_NATIVE_WORKERS,
    stream_vvf_range,
)


def fingerprint(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


# Opt-in lookahead limits. One group holds at most 4 exact decoded frames,
# 96 MiB of pixel payload and 4 timeline spans. It never spans a source gap.
OVERLAP_BYTES = 96 * 1024**2
OVERLAP_SPANS = 4


def overlap_groups(rows, limit, is_vvf):
    """Union consecutive requests for the same source only if they overlap."""
    group = []
    left = right = 0
    for row in rows:
        here, stop, asset, source = row
        end = source + stop - here
        if group:
            can_merge = (
                limit and asset == group[0][2] and is_vvf(asset) and len(group) < OVERLAP_SPANS
                and source < right and end > left
                and max(end,right)-min(source,left) <= limit
            )
            if not can_merge:
                yield group, left, right
                group = []
        left, right = (min(source,left),max(end,right)) if group else (source,end)
        group.append(row)
    if group:
        yield group, left, right


class TimelinePlayback:
    """A timeline snapshot with source integrity checked before playback starts."""

    def __init__(self, project, snapshot=None):
        self.project = project
        snap = project.state() if snapshot is None else snapshot
        self.revision = snap["revision"]
        graph = snap["graph"]
        fmt, self.count = project.validate(graph)
        require(fmt, "empty timeline")
        self.video = Video(*fmt, self.count).validate(materialized=False)
        self.spans = project.timeline_spans(graph)
        self.sources = {}
        for identity in {row[2] for row in self.spans if row[2]}:
            path = project.asset_path(identity)
            before = fingerprint(path)
            project.checked_path(identity)
            require(fingerprint(path) == before, "source changed while preparing playback")
            self.sources[identity] = path, project.asset(identity), before

    def batches(self, first=0, end=None, batch=MAX_BATCH_FRAMES, stream=True, *, native_window=None, native_workers=None, reuse_overlaps=False):
        first = index(first, "first frame")
        end = self.count if end is None else index(end, "exclusive end frame")
        if not first < end <= self.count or type(batch) is not int or not 1 <= batch <= MAX_BATCH_FRAMES:
            raise StudioError("invalid playback range or batch size")
        if native_window is not None and (not stream or type(native_window) is not int
                                          or not 1 <= native_window <= MAX_NATIVE_WINDOW_FRAMES):
            raise StudioError("invalid window for continuous native streaming")
        if native_workers is not None and (not stream or type(native_workers) is not int
                                           or not 1 <= native_workers <= MAX_NATIVE_WORKERS):
            raise StudioError("invalid worker count for continuous native streaming")
        if type(reuse_overlaps) is not bool or (reuse_overlaps and not stream):
            raise StudioError("overlap reuse requires continuous native streaming")
        frame_bytes = self.video.frame_bytes
        step = min(batch, MAX_BATCH_BYTES // frame_bytes)
        # A bigger native window amortises coded-brick parsing; host delivery
        # stays limited to the caller's batch. Keep the existing default for
        # random-seek/low-startup use and account for reconstructed frame bytes.
        window = min(native_window or step, MAX_NATIVE_WINDOW_BYTES // frame_bytes)
        def requested():
            for left, right, asset, source_start in self.spans:
                here,stop=max(first,left),min(end,right)
                if here < stop:
                    yield here,stop,asset,source_start+here-left

        if reuse_overlaps:
            cap=min(MAX_BATCH_FRAMES, OVERLAP_BYTES // frame_bytes)
            def is_vvf(asset):
                return asset is not None and self.sources[asset][0].suffix == ".vvf"
            groups=overlap_groups(requested(),cap,is_vvf)
        else:
            groups=(([row],0,0) for row in requested())

        for group, source_first, source_end in groups:
            here,stop,asset,source_start=group[0]
            if len(group)>1:
                path,video,original=self.sources[asset]
                require(fingerprint(path)==original,"immutable source changed during playback")
                count=source_end-source_first
                with closing(stream_vvf_range(self.project.vvf,path,video,source_first,source_end,
                                              min(window,count),workers=native_workers or DEFAULT_NATIVE_WORKERS)) as native:
                    cached=tuple(native)
                require(fingerprint(path)==original and len(cached)==count,
                        "source changed or truncated during playback")
                # Publish only after the union's successful native exit; sharing
                # immutable byte objects avoids additional pixel copies.
                for left,right,_,source in group:
                    for pos in range(left,right,step):
                        require(fingerprint(path)==original,"immutable source changed during playback")
                        offset=source-source_first+pos-left
                        yield pos,cached[offset:offset+min(step,right-pos)]
                del cached
                continue
            if asset is None:
                frame = bytes(frame_bytes)
                for pos in range(here, stop, step):
                    yield pos, (frame,) * min(step, stop-pos)
                continue
            path, video, original = self.sources[asset]
            if stream and path.suffix == ".vvf":
                for span_pos in range(here,stop,64):
                    span_end = min(span_pos+64,stop)
                    offset = source_start+span_pos-here
                    require(fingerprint(path) == original, "immutable source changed during playback")
                    with closing(stream_vvf_range(self.project.vvf,path,video,offset,
                                                  offset+span_end-span_pos,min(window,span_end-span_pos),
                                                  workers=native_workers or DEFAULT_NATIVE_WORKERS)) as native:
                        for pos in range(span_pos,span_end,step):
                            n = min(step,span_end-pos)
                            frames = tuple(islice(native,n))
                            require(fingerprint(path) == original and len(frames) == n,
                                    "source changed or truncated during playback")
                            if pos+n==span_end:
                                # Confirm native exit before returning the final batch.
                                require(next(native,None) is None,"native stream returned extra frames")
                            yield pos, frames
                            del frames
                continue
            for pos in range(here, stop, step):
                require(fingerprint(path) == original, "immutable source changed during playback")
                offset = source_start + pos - here
                number = min(step, stop-pos)
                if path.suffix == ".vvf":
                    frames = self.project.native_samples(path, video, offset, offset+number)
                else:
                    with path.open("rb") as source:
                        source.seek(HEADER.size+offset*frame_bytes)
                        frames = tuple(source.read(frame_bytes) for _ in range(number))
                require(fingerprint(path) == original and all(len(frame)==frame_bytes for frame in frames),
                        "source changed or truncated during playback")
                yield pos, frames
                del frames
