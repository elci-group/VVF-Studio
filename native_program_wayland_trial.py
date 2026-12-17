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
        review = subprocess.run(
            ["sh", str(ROOT/"run-local.sh"), str(home/"edit"), "--native-review", "0",
             "--revision", "2", "--test-review-step"],
            env=env, capture_output=True, text=True, timeout=50,
        )
        if review.returncode != 0:
            raise RuntimeError(f"native review failed:\n{review.stdout}\n{review.stderr}")
        assert re.findall(r"committed revision 2 frame (\d+)", review.stdout) == ["0", "1"], review.stdout
        assert len(re.findall(r"wl_surface[#@]\d+\.attach\(wl_buffer[#@]", review.stderr)) >= 2
        edit = subprocess.run(
            ["sh", str(ROOT/"run-local.sh"), str(home/"edit"), "--native-edit", "2",
             "--revision", "2", "--test-review-step"],
            env=env, capture_output=True, text=True, timeout=50,
        )
        if edit.returncode:
            raise RuntimeError(f"native edit failed:\n{edit.stdout}\n{edit.stderr}")
        assert re.findall(r"committed revision (\d+) frame (\d+)", edit.stdout) == [("2", "2"), ("3", "2"), ("4", "2"), ("5", "2"), ("5", "0")], edit.stdout
        assert re.findall(r"timeline revision (\d+) base (\d+) upper (\d+)", edit.stdout) == [
            ("2", "1", "1"), ("3", "2", "1"), ("4", "1", "1"), ("5", "2", "1"), ("5", "2", "1")], edit.stdout
        assert len(re.findall(r"wl_surface[#@]\d+\.attach\(wl_buffer[#@]", edit.stderr)) >= 5
        from studio import Project
        exact = Project(home/"edit", vvf=vvf)
        try:
            state = exact.state()
            assert state["revision"] == 5
            assert [(c["in"], c["out"]) for c in state["graph"]["clips"]] == [(0,2),(2,3)]
        finally:
            exact.close()
    print("PASS: Wayland received a pinned still, two stepped review frames, and matching timeline projections across split, Undo, Redo, and a seek.")


if __name__ == "__main__":
    main()
