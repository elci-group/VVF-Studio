"""Read one exact Program frame; present a revision-pinned preview in native Goya."""
import argparse
from pathlib import Path
import struct
import subprocess
import sys

from studio import Project, StudioError, require
from studio_range import RangeError

SCENE = Path(__file__).resolve().parent / "scenes/native-program.gscene"
# Stream contract is private to Studio. This is not a VVF file format.
MAGIC = b"VVPIC01\0"
HEADER = struct.Struct("<8sQQII")
MAX_WIDTH, MAX_HEIGHT = 896, 504


def display_sample(video, rgb):
    """Nearest-neighbour integer subsampling, only for the displayed picture."""
    require(len(rgb) == video.frame_bytes, "Incomplete Program frame")
    step = max(1, (video.width + MAX_WIDTH - 1) // MAX_WIDTH,
                  (video.height + MAX_HEIGHT - 1) // MAX_HEIGHT)
    w, h = ((video.width + step - 1) // step, (video.height + step - 1) // step)
    out = bytearray(w * h * 4)
    src = memoryview(rgb)
    start = 0
    for y in range(0, video.height, step):
        row = src[y * video.width * 3:(y + 1) * video.width * 3]
        end = start + w * 4
        for c in range(3):
            out[start + c:end:4] = row[c::step * 3].tobytes()
        out[start + 3:end:4] = b"\xff" * w
        start = end
    return w, h, out


def snapshot(project, revision, tick, *, projection=None):
    limit = (1 << 63) - 1
    require(type(revision) is int and 0 <= revision <= limit and
            type(tick) is int and 0 <= tick <= limit, "Invalid Program frame key")
    project.db.execute("BEGIN")
    try:
        state = project.state()
        require(state["revision"] == revision, "stale Program revision")
        metadata = projection(state["graph"]) if projection is not None else None
        video, rgb = project.frame(tick)
    finally:
        project.db.execute("ROLLBACK")
    sample = display_sample(video, rgb)
    require(project.state()["revision"] == revision, "stale Program revision")
    return sample if projection is None else (*sample, metadata)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=Path)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--native-program", type=int, metavar="FRAME")
    mode.add_argument("--native-review", type=int, metavar="FIRST_FRAME")
    mode.add_argument("--native-edit", type=int, metavar="FIRST_FRAME")
    p.add_argument("--test-review-step", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--revision", type=int, help="Require this existing project revision")
    p.add_argument("--goya", type=Path, required=True)
    p.add_argument("--codec", type=Path, required=True)
    p.add_argument("--native-frames", type=int, default=0,
                   help="Close after this many presented frames (0: wait for close)")
    args = p.parse_args(argv)
    require(0 <= args.native_frames <= 600, "Invalid native presentation frame budget")
    first = args.native_review if args.native_edit is None else args.native_edit
    require(not args.test_review_step or first is not None,
            "Review test mode requires native review")
    project = Project(args.project, vvf=args.codec)
    try:
        state = project.state()
        revision = state["revision"] if args.revision is None else args.revision
        if first is not None:
            require(revision == state["revision"], "stale Program revision")
            end = project.validate(state["graph"])[1]
        else:
            w, h, sample = snapshot(project, revision, args.native_program)
    finally:
        project.close()
    if first is not None:
        from native_program_review import run
        return run(args.project, revision, first, end, goya=args.goya, codec=args.codec,
                   smoke=args.test_review_step, edit=args.native_edit is not None)
    with subprocess.Popen([str(args.goya.resolve()), "studio-program", str(SCENE), str(args.native_frames)],
                          stdin=subprocess.PIPE) as child:
        try:
            child.stdin.write(HEADER.pack(MAGIC, revision, args.native_program, w, h))
            child.stdin.write(sample)
        except BrokenPipeError:
            # Surface the actual renderer error on stderr, then fail below.
            pass
        finally:
            try:
                child.stdin.close()
            except BrokenPipeError:
                pass
        require(child.wait() == 0, "Native Program presentation failed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (StudioError, RangeError, OSError, subprocess.SubprocessError) as error:
        print(f"VVF Studio Program: {error}", file=sys.stderr)
        sys.exit(1)
