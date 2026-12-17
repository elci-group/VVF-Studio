"""Live native review transport. The first revision stays pinned for the session."""
from pathlib import Path
import re
import struct
import subprocess
import uuid
from threading import Condition, Thread

from native_program import HEADER, MAGIC, snapshot
from studio import Project, StudioError, require
from studio_range import RangeError

SCENES = Path(__file__).resolve().parent / "scenes"
SERIAL = struct.Struct("<Q")
EDIT = re.compile(rb"studio-review split ([1-9][0-9]{0,18}) ([0-9]{1,19})\n")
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
        m = m or edit
        serial, tick = map(int, m.groups())
        with self.cv:
            if not self.closed and self.latest < serial < 1<<63 and tick < self.end:
                self.latest = serial
                self.request = (serial, tick, bool(edit)) if self.edit else (serial, tick)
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
            session = "native-split-" + uuid.uuid4().hex
            try:
                p = Project(project_path, vvf=codec)
                try:
                    while (job := channel.take()) is not None:
                        serial, tick = job[:2]
                        try:
                            if edit and job[2]:
                                current = split_base(p, current, tick, f"{session}-{serial}")
                            w, h, sample = snapshot(p, current, tick)
                        except (StudioError, RangeError, OSError, subprocess.SubprocessError):
                            w, h, sample = 0, 0, b""
                        if channel.wanted(serial):
                            child.stdin.write(SERIAL.pack(serial))
                            child.stdin.write(HEADER.pack(MAGIC, current, tick, w, h))
                            child.stdin.write(sample)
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
