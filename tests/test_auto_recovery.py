import errno
import fcntl
import json
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio import Project
from studio_recovery import AUTO_DIR, auto_checkpoints, recover


class AutoRecoveryTests(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.root = Path(session.name)
        self.project = Project(self.root / "project", create=True)
        self.addCleanup(self.project.close)
        media = self.root / "source.rgbv"
        media.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 2) + b"\x10\x20\x30\x40\x50\x60")
        self.asset = self.project.import_rgbv(media)
        self.checkpoint_dir = self.project.root / AUTO_DIR
        self.append = {"op": "append", "asset": self.asset, "in": 0, "out": 2}

    def test_retains_three_and_recovers_exact_latest_revision(self):
        with patch("studio_recovery.AUTO_INTERVAL", 0):
            for rev in range(7):
                self.project.command(self.append, rev, str(rev))
        rows = auto_checkpoints(self.project.root)
        self.assertEqual([x["revision"] for x in rows], [7, 6, 5])
        self.assertFalse(any(x["media_included"] for x in rows))
        target = self.root / "restored"
        recover(self.project.assets, rows[0]["path"], target)
        restored = Project(target)
        try:
            self.assertEqual(restored.state(), self.project.state())
            self.assertEqual(restored.frame(13)[1], b"\x40\x50\x60")
        finally:
            restored.close()

    def test_default_throttles_and_replay_does_not_save(self):
        self.project.command(self.append, 0, "first")
        self.project.command(self.append, 1, "second")
        self.assertTrue(self.project.command(self.append, 0, "first")["replayed"])
        self.assertEqual([x["revision"] for x in auto_checkpoints(self.project.root)], [1])
        self.assertEqual(self.project.state()["revision"], 2)

    def test_nonblocking_lock_preserves_prior_snapshots_and_reaps_abandoned_copy(self):
        self.checkpoint_dir.mkdir(mode=0o700)
        stale = self.checkpoint_dir / ".studio-auto-stage-crashed"
        stale.mkdir()
        (stale / "project.sqlite3").write_bytes(b"unfinished")
        custom = self.checkpoint_dir / ".studio-auto-stage-user-copy"
        custom.mkdir()
        protected = custom / "important.txt"
        protected.write_bytes(b"keep this too")
        note = self.checkpoint_dir / "manual-note.txt"
        note.write_text("keep", encoding="utf-8")
        with patch("studio_recovery.AUTO_INTERVAL", 0):
            with (self.checkpoint_dir / ".lock").open("w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                editor = Project(self.project.root)
                try:
                    self.assertEqual(editor.command(self.append, 0, "one")["revision"], 1)
                finally:
                    editor.close()
                self.assertEqual(auto_checkpoints(self.project.root), [])
                self.assertTrue(stale.exists())
            self.assertEqual(self.project.command(self.append, 1, "two")["revision"], 2)
        self.assertFalse(stale.exists())
        self.assertEqual(protected.read_bytes(), b"keep this too")
        self.assertEqual(note.read_text(), "keep")
        self.assertEqual([x["revision"] for x in auto_checkpoints(self.project.root)], [2])

    def test_permission_full_and_size_failures_keep_all_ordered_edits(self):
        with patch("studio_recovery.AUTO_INTERVAL", 0):
            self.project.command(self.append, 0, "good")
            for n, error in enumerate((errno.EACCES, errno.ENOSPC), start=1):
                with patch("studio_recovery.checkpoint", side_effect=OSError(error, "injected")):
                    with self.assertLogs("studio_recovery", level="WARNING"):
                        self.assertEqual(self.project.command(self.append, n, str(n))["revision"], n + 1)
            with patch("studio_recovery.AUTO_BYTES", 1):
                with self.assertLogs("studio_recovery", level="WARNING"):
                    self.assertEqual(self.project.command(self.append, 3, "oversize")["revision"], 4)
        self.assertEqual([x["revision"] for x in auto_checkpoints(self.project.root)], [1])
        self.assertEqual(self.project.state()["revision"], 4)

    def test_list_does_not_open_live_database(self):
        self.project.command(self.append, 0, "first")
        # Use the same backup files with no original database at all.
        unavailable = self.root / "unavailable"
        unavailable.mkdir()
        # The public listing must read only the filenames, not even open SQLite.
        with patch.object(sqlite3, "connect", side_effect=AssertionError("database opened")):
            self.assertEqual(len(auto_checkpoints(self.project.root)), 1)
            self.assertEqual(auto_checkpoints(unavailable), [])
        cli = Path(__file__).resolve().parents[1] / "studio.py"
        result = subprocess.run(
            [sys.executable, str(cli), str(unavailable), "checkpoints"],
            capture_output=True, timeout=10, check=True,
        )
        self.assertEqual(json.loads(result.stdout), {"checkpoints": []})
