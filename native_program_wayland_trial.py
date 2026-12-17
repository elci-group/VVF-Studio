#!/usr/bin/env python3
"""Launch Studio's real native Program path against a private Wayland compositor."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tests"))
from test_native_program import create_fixture


def main():
    goya, vvf = os.environ["GOYA_STUDIO_BIN"], os.environ["VVF_STUDIO_TEST_VVF"]
    env = {**os.environ, "GOYA_STUDIO_BIN": goya, "VVF_BIN": vvf, "WAYLAND_DEBUG": "client"}
    with tempfile.TemporaryDirectory(prefix="vvf-program-") as work:
        home = Path(work)
        project, w, h, _ = create_fixture(home)
        project.close()
        command = ["sh", str(ROOT/"run-local.sh"), str(home/"edit"), "--native-program", "1",
                   "--revision", "2", "--native-frames", "1"]
        trial = subprocess.run(command, env=env, capture_output=True, text=True, timeout=45)
        if trial.returncode != 0:
            raise RuntimeError(f"native launch failed:\n{trial.stdout}\n{trial.stderr}")
        assert f"studio-program: committed revision 2 frame 1 ({w}x{h} RGBA8)" in trial.stdout, trial.stdout
        assert re.search(r"wl_surface[#@]\d+\.attach\(wl_buffer[#@]", trial.stderr), trial.stderr
        attached = trial.stderr.index(".attach(")
        assert re.search(r"wl_surface[#@]\d+\.commit\(", trial.stderr[attached:]), trial.stderr
        command[-3] = "1"
        stale = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        assert stale.returncode and "stale Program revision" in stale.stderr and ".attach(" not in stale.stderr, stale
    print("PASS: VVF Studio native launcher committed a revision-2 Program still to Wayland; stale revision refused.")


if __name__ == "__main__":
    main()
