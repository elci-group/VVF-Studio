#!/usr/bin/env python3
"""Verify one named Studio qualification gate without allowing test skips."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def binary(name):
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Set {name} to the pinned native executable")
    path = Path(value).resolve(strict=True)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise SystemExit(f"{name} must identify an executable file")
    os.environ[name] = str(path)
    return path


def verify(stage):
    os.chdir(ROOT)
    if stage == "mnle":
        return subprocess.run([sys.executable, "mnle/validate.py"], check=False).returncode
    if stage == "gscene":
        goya = binary("GOYA_STUDIO_BIN")
        return subprocess.run([sys.executable, "professional.py", "--check", "--goya", str(goya)],
                              check=False).returncode
    binary("GOYA_STUDIO_BIN")
    binary("VVF_STUDIO_TEST_VVF")
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    log = os.environ.get("VVF_STUDIO_TEST_LOG")
    if log:
        # CI supplies a fresh private runner path; do not write inside a project.
        with Path(log).open("x", encoding="utf-8", buffering=1) as output:
            return run_tests(suite, output)
    return run_tests(suite, sys.stderr)


def run_tests(suite, output):
    result = unittest.TextTestRunner(verbosity=2, stream=output).run(suite)
    if result.skipped or result.expectedFailures:
        print("Studio qualification refuses skips and expected failures.", file=output)
        return 1
    return 0 if result.testsRun and result.wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("mnle", "gscene", "native-suite"))
    return verify(parser.parse_args().stage)


if __name__ == "__main__":
    sys.exit(main())
