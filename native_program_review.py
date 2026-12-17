"""Live native review transport. The first revision stays pinned for the session."""
from pathlib import Path
import re
import struct
import subprocess
import uuid
from threading import Condition, Thread

from native_program import HEADER, MAGIC, snapshot
from studio import MAX_CLIPS, Project, StudioError, require
from studio_range import RangeError

SCENES = Path(__file__).resolve().parent / "scenes"
SERIAL = struct.Struct("<Q")
EDIT = re.compile(rb"studio-review (split|undo|redo) ([1-9][0-9]{0,18}) ([0-9]{1,19})\n")
REQUEST = re.compile(rb"studio-review request ([1-9][0-9]{0,18}) ([0-9]{1,19})\n")


class Latest:
    """One pending slot; newer work replaces it and stale results are dropped."""
    def __init__(self, end, edit=False):
        self.end = end
        self.edit = edit
        self.cv = Condition()
        self.latest = 0
        self.request = None
        self.closed = False

    def accept(self, line):
        m = REQUEST.fullmatch(line)
        edit = self.edit and EDIT.fullmatch(line)
        if not (m or edit):
            return False
        serial, tick = map(int, (m or edit).groups()[-2:])
        action = edit[1].decode("ascii") if edit else None
        with self.cv:
            if not self.closed and self.latest < serial < 1<<63 and tick < self.end:
                self.latest = serial
                self.request = (serial, tick, action) if self.edit else (serial, tick)
                self.cv.notify()
        return True

    def take(self):
        with self.cv:
            self.cv.wait_for(lambda: self.closed or self.request is not None)
            if self.closed:
                return None
            value, self.request = self.request, None
            return value

    def wanted(self, serial):
        with self.cv:
            return not self.closed and serial == self.latest

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()


def timeline_packet(graph, duration):
    """Bounded timeline overview. No asset names, edits or source offsets."""
    clips, layers = graph["clips"], graph.get("layers", [])
    require(0 < len(clips) + len(layers) <= MAX_CLIPS, "Invalid timeline overview count")
    spans, pos = [], 0
    for clip in clips:
        stop = pos + clip["out"] - clip["in"]
        spans.append((pos, stop, 0))
        pos = stop
    for clip in layers:
        start = clip["at"]
        spans.append((start, start + clip["out"] - clip["in"], clip["track"]))
    require(all(0 <= a < b <= duration and 0 <= track <= 31 for a, b, track in spans)
            and max(b for _, b, _ in spans) == duration, "Invalid overview interval")
    return struct.pack("<I", len(spans)) + b"".join(struct.pack("<QQB", *span) for span in spans)


def split_base(project, revision, tick, command_id):
    state = project.state()
    require(state["revision"] == revision, "stale Program revision")
    graph = state["graph"]
    require(not any(c["at"] <= tick < c["at"]+c["out"]-c["in"]
                    for c in graph.get("layers", [])), "Upper picture covers the playhead")
    start = 0
    for index, clip in enumerate(graph["clips"]):
        end = start + clip["out"] - clip["in"]
        if start < tick < end:
            return project.command({"op":"split", "clip":index, "at":clip["in"]+tick-start},
                                   revision, command_id)["revision"]
        start = end
    raise StudioError("Playhead must be inside a base clip, not on a boundary")


class SplitHistory:
    """Controls can only traverse splits acknowledged by this session."""
    def __init__(self):
        self.undo = self.redo = 0

    def apply(self, project, revision, tick, command_id, operation):
        if operation == "split":
            result = split_base(project, revision, tick, command_id)
            self.undo += 1
            self.redo = 0
        elif operation == "undo":
            require(self.undo > 0, "No native split to undo")
            result = project.command({"op":"undo"}, revision, command_id)["revision"]
            self.undo -= 1
            self.redo += 1
        elif operation == "redo":
            require(self.redo > 0, "No native split to redo")
            result = project.command({"op":"redo"}, revision, command_id)["revision"]
            self.redo -= 1
            self.undo += 1
        else:
            raise StudioError("Unknown native history operation")
        return result


def run(project_path, revision, first, end, *, goya, codec, smoke=False, edit=False):
    require(type(first) is int and 0 <= first < end < 1<<63, "frame outside timeline")
    channel = Latest(end, edit)
    scene = SCENES / ("native-program-edit.gscene" if edit else "native-program-review.gscene")
    mode = ("test-edit" if smoke else "edit") if edit else ("test-step" if smoke else "interactive")
    cmd = [str(goya.resolve()), "studio-program-review", str(scene),
           str(revision), str(first), str(end), mode]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        def decode():
            current = revision
            history = SplitHistory()
            session = "native-split-" + uuid.uuid4().hex
            try:
                p = Project(project_path, vvf=codec)
                try:
                    while (job := channel.take()) is not None:
                        serial, tick = job[:2]
                        try:
                            if edit and job[2]:
                                current = history.apply(p, current, tick, f"{session}-{serial}", job[2])
                            if edit:
                                w, h, sample, spans = snapshot(p, current, tick,
                                    projection=lambda graph: timeline_packet(graph, end))
                            else:
                                w, h, sample = snapshot(p, current, tick)
                        except (StudioError, RangeError, OSError, subprocess.SubprocessError):
                            w, h, sample = 0, 0, b""
                        if channel.wanted(serial):
                            child.stdin.write(SERIAL.pack(serial))
                            child.stdin.write(HEADER.pack(MAGIC, current, tick, w, h))
                            child.stdin.write(sample)
                            if edit and w:
                                child.stdin.write(spans)
                            child.stdin.flush()
                finally:
                    p.close()
            except (StudioError, RangeError, OSError, subprocess.SubprocessError):
                pass
            finally:
                try:
                    child.stdin.close()
                except OSError:
                    pass
        worker = Thread(target=decode)
        worker.start()
        try:
            for line in child.stdout:
                if not channel.accept(line):
                    print(line.decode("utf-8", errors="replace").rstrip(), flush=True)
            require(child.wait() == 0, "Native Program review failed")
        finally:
            channel.close()
            if child.poll() is None:
                child.terminate()
            # Keep ownership of a running decoder until its bounded range
            # read exits. The Wayland window already closed.
            worker.join()
    return 0
