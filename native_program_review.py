"""Live native review transport. The first revision stays pinned for the session."""
from pathlib import Path
import re
import struct
import subprocess
from threading import Condition, Thread

from native_program import HEADER, MAGIC, snapshot
from studio import Project, StudioError, require
from studio_range import RangeError

SCENE = Path(__file__).resolve().parent / "scenes/native-program-review.gscene"
SERIAL = struct.Struct("<Q")
REQUEST = re.compile(rb"studio-review request ([1-9][0-9]{0,18}) ([0-9]{1,19})\n")


class Latest:
    """One pending slot; newer work replaces it and stale results are dropped."""
    def __init__(self, end):
        self.end = end
        self.cv = Condition()
        self.latest = 0
        self.request = None
        self.closed = False

    def accept(self, line):
        m = REQUEST.fullmatch(line)
        if not m:
            return False
        serial, tick = map(int, m.groups())
        with self.cv:
            if not self.closed and self.latest < serial < 1<<63 and tick < self.end:
                self.latest = serial
                self.request = serial, tick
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


def run(project_path, revision, first, end, *, goya, codec, smoke=False):
    require(type(first) is int and 0 <= first < end < 1<<63, "frame outside timeline")
    channel = Latest(end)
    cmd = [str(goya.resolve()), "studio-program-review", str(SCENE),
           str(revision), str(first), str(end), "test-step" if smoke else "interactive"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        def decode():
            try:
                p = Project(project_path, vvf=codec)
                try:
                    while (job := channel.take()) is not None:
                        serial, tick = job
                        try:
                            w, h, sample = snapshot(p, revision, tick)
                        except (StudioError, RangeError, OSError, subprocess.SubprocessError):
                            w, h, sample = 0, 0, b""
                        if channel.wanted(serial):
                            child.stdin.write(SERIAL.pack(serial))
                            child.stdin.write(HEADER.pack(MAGIC, revision, tick, w, h))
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
