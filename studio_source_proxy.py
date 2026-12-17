"""Opt-in source-only proxy audition. No timeline, presenter or delivery integration."""

import argparse
import base64
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import tempfile

from studio import HEADER, Project, StudioError, Video, flush_file, index, publish, require
from studio_audio import audio_path
from studio_playback import fingerprint
from studio_range import MAX_BATCH_BYTES, stream_vvf_range

MAGIC = b"VSP1"
VSP = struct.Struct("<4s32s7I32s")
MAX_WIDTH, MAX_HEIGHT = 640, 360
MAX_TICKS, MAX_AUDITION_TICKS = 240, 12
MAX_PROXY_BYTES = 128 * 1024**2
MAX_SOURCE_WORK = 2 * 1024**3


def source_binding(project, identity, source):
    path = project.asset_path(identity)
    require(path == source and not path.is_symlink(), "unsafe or changed canonical source path")
    audio = audio_path(project, identity)
    return fingerprint(path), (audio, fingerprint(audio)) if audio is not None else None


def source_snapshot(project, identity):
    source = project.asset_path(identity)
    bound = source_binding(project, identity, source)
    source_video = project.asset(identity)
    require(project.checked_path(identity) == source and source_binding(project, identity, source) == bound,
            "canonical source changed while validating proxy")
    return source, source_video, bound


def proxy_size(video):
    step = max(2, (video.width + MAX_WIDTH - 1) // MAX_WIDTH,
               (video.height + MAX_HEIGHT - 1) // MAX_HEIGHT)
    width, height = (video.width + step - 1) // step, (video.height + step - 1) // step
    require(width < video.width or height < video.height, "source is too small to proxy")
    return width, height, step


def limits(video, width, height):
    require(video.count <= MAX_TICKS and video.count * video.frame_bytes <= MAX_SOURCE_WORK,
            "source exceeds proxy frame or input-work limit")
    require(video.count * width * height * 3 <= MAX_PROXY_BYTES, "proxy exceeds cache byte limit")


def downsample(frame, video, width, height, step):
    require(len(frame) == video.frame_bytes, "canonical source frame truncated")
    src = memoryview(frame)
    result = bytearray(width * height * 3)
    for y in range(height):
        offset = y * step * video.width * 3
        row = src[offset:offset + video.width * 3]
        written = y * width * 3
        for c in range(3):
            result[written + c:written + width * 3:3] = row[c::step * 3].tobytes()
    return result


def source_frames(project, path, video, *, background=False):
    if path.suffix == ".vvf":
        window = 1 if background else min(4, MAX_BATCH_BYTES // video.frame_bytes)
        for start in range(0, video.count, 64):
            with closing(stream_vvf_range(project.vvf, path, video, start, min(start + 64, video.count),
                                          window, workers=1 if background else 2)) as stream:
                yield from stream
    else:
        with path.open("rb") as source:
            require(source.read(HEADER.size) == video.header(), "canonical RGBV header changed")
            for _ in range(video.count):
                yield source.read(video.frame_bytes)
            require(not source.read(1), "canonical RGBV gained trailing data")


def build_proxy(project, identity, target, *, background=False):
    """Write an immutable derived cache, never an asset or project revision."""
    target = Path(target).absolute()
    require(not target.exists() and not target.is_symlink(), "proxy target already exists")
    source, video, binding = source_snapshot(project, identity)
    width, height, step = proxy_size(video)
    limits(video, width, height)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".source-proxy-") as work:
        staging = Path(work) / "proxy.vsp"
        sha = hashlib.sha256()
        seen = 0
        with staging.open("xb") as out:
            out.write(bytes(VSP.size))
            with closing(source_frames(project, source, video, background=background)) as frames:
                for frame in frames:
                    require(seen < video.count, "native source returned excess frames")
                    sample = downsample(frame, video, width, height, step)
                    out.write(sample)
                    sha.update(sample)
                    seen += 1
            require(seen == video.count, "native source returned the wrong frame count")
            require(project.checked_path(identity) == source and source_binding(project, identity, source) == binding,
                    "canonical source changed; proxy was not published")
            out.seek(0)
            out.write(VSP.pack(MAGIC, bytes.fromhex(identity), *video.format(), video.count,
                               width, height, sha.digest()))
            flush_file(out)
        publish(staging, target)
    return {"profile": "source-proxy-only", "asset": identity, "width": width, "height": height,
            "frames": video.count, "timebase_num": video.num, "timebase_den": video.den,
            "proxy_rgb8_sha256": sha.hexdigest()}


def stat_signature(found):
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns


def file_signature(fd):
    return stat_signature(os.fstat(fd))


def path_signature(path):
    try:
        found=path.lstat()
    except OSError as exc:
        raise StudioError("proxy cache path changed") from exc
    require(stat.S_ISREG(found.st_mode), "unsafe proxy cache type")
    return stat_signature(found)


class SourceProxy:
    def __init__(self, project, identity, source, video, binding, width, height, file, seal, target):
        self.project, self.identity, self.source, self.video = project, identity, source, video
        self.binding, self.width, self.height, self.file, self.seal = binding, width, height, file, seal
        self.target=target

    def _active(self, project):
        require(project.asset(self.identity) == self.video
                and source_binding(project, self.identity, self.source) == self.binding,
                "canonical asset changed; proxy is stale")
        require(path_signature(self.target) == self.seal and file_signature(self.file.fileno()) == self.seal,
                "proxy payload changed or truncated")

    def frame(self, tick, *, project=None):
        tick = index(tick, "source frame")
        require(tick < self.video.count, "proxy tick outside canonical source")
        project = self.project if project is None else project
        self._active(project)
        size = self.width * self.height * 3
        self.file.seek(VSP.size + tick * size)
        pixels = self.file.read(size)
        require(len(pixels) == size, "proxy payload truncated")
        self._active(project)
        return pixels


@contextmanager
def open_proxy(project, identity, target):
    source, video, binding = source_snapshot(project, identity)
    target = Path(target).absolute()
    require(not target.is_symlink(), "unsafe proxy cache path")
    try:
        # Nonblocking prevents a hostile FIFO from hanging before type validation.
        fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise StudioError("cannot safely open proxy cache") from exc
    with os.fdopen(fd, "rb") as file:
        require(stat.S_ISREG(os.fstat(fd).st_mode), "unsafe proxy cache type")
        seal = file_signature(fd)
        require(path_signature(target) == seal, "proxy cache path changed")
        header = file.read(VSP.size)
        require(len(header) == VSP.size, "proxy header truncated")
        magic, asset, w, h, num, den, count, pw, ph, sha = VSP.unpack(header)
        require(magic == MAGIC and asset.hex() == identity, "proxy identity is not the selected canonical asset")
        require(Video(w, h, num, den, count) == video, "proxy canonical metadata mismatch")
        require((pw, ph) == proxy_size(video)[:2], "proxy derived geometry mismatch")
        limits(video, pw, ph)
        require(seal[2] == VSP.size + pw * ph * 3 * count, "proxy payload length mismatch")
        actual = hashlib.sha256()
        while data := file.read(1024**2):
            actual.update(data)
        require(actual.digest() == sha and file_signature(fd) == seal and path_signature(target) == seal,
                "proxy payload integrity mismatch")
        yield SourceProxy(project, identity, source, video, binding, pw, ph, file, seal, target)


def audition_page(proxy, start, end):
    """Build a bounded offline, locally scrubbed and visibly labelled snapshot."""
    from professional import png_preview

    require(type(start) is int and type(end) is int and 0 <= start < end <= proxy.video.count
            and end - start <= MAX_AUDITION_TICKS, "audition must include 1–12 canonical source ticks")
    rendered = Video(proxy.width, proxy.height, proxy.video.num, proxy.video.den, proxy.video.count)
    images = [base64.b64encode(png_preview(rendered, proxy.frame(t))).decode("ascii") for t in range(start, end)]
    payload = json.dumps(images, separators=(",", ":"))
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Source proxy audition</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>body{{background:#171922;color:#f1f3fa;font:1rem system-ui;max-width:48rem;margin:2rem auto;padding:0 1rem}}
header{{background:#fbd879;color:#241e0d;padding:.8rem;font-weight:700}}img{{display:block;max-width:100%;margin:1rem 0}}
input{{width:100%}}output{{display:block;margin:1rem 0}}</style>
<header>LOW-RES SOURCE PROXY · preview only · not export</header>
<p>{proxy.width}×{proxy.height} preview of {proxy.video.width}×{proxy.video.height} source.
Source asset {proxy.identity[:12]}, {proxy.video.count} frames at {proxy.video.num}/{proxy.video.den} seconds per tick.</p>
<img id="view" alt="Low-resolution source proxy frame" width="{proxy.width}" height="{proxy.height}">
<label for="tick">Canonical source tick</label>
<input id="tick" type="range" min="{start}" max="{end-1}" value="{start}" step="1">
<output id="where" for="tick"></output>
<p>This is a silent snapshot for source audition. Exact stills, edits and delivery use the original.</p>
<script>
const frames={payload};
const slider=document.getElementById("tick"), view=document.getElementById("view"), where=document.getElementById("where");
function seek(){{
  const tick=Number(slider.value);
  view.src="data:image/png;base64,"+frames[tick-{start}];
  where.textContent="Proxy • source frame "+tick+" • "+tick+" × {proxy.video.num}/{proxy.video.den} s";
}}
slider.addEventListener("input",seek);seek();
</script></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vvf", help="Pinned native VVF executable, for VVF asset ranges")
    parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("project", type=Path)
    parser.add_argument("asset")
    actions = parser.add_subparsers(dest="action", required=True)
    build = actions.add_parser("build")
    build.add_argument("cache", type=Path)
    audition = actions.add_parser("audition")
    audition.add_argument("cache", type=Path)
    audition.add_argument("page", type=Path)
    audition.add_argument("--start", type=int, default=0)
    audition.add_argument("--end", type=int, required=True)
    args = parser.parse_args()
    p = Project(args.project, vvf=args.vvf)
    try:
        if args.action == "build":
            print(json.dumps(build_proxy(p, args.asset, args.cache, background=args.background)))
        else:
            require(not args.page.exists() and not args.page.is_symlink(), "audition page already exists")
            with open_proxy(p, args.asset, args.cache) as proxy:
                rendered = audition_page(proxy, args.start, args.end)
            with tempfile.TemporaryDirectory(dir=args.page.absolute().parent, prefix=".proxy-page-") as work:
                tmp = Path(work) / "audition.html"
                with tmp.open("xb") as page:
                    page.write(rendered.encode("utf-8"))
                    flush_file(page)
                publish(tmp, args.page)
    finally:
        p.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
