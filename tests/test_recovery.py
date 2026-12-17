import errno
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio import Project, StudioError
from studio_recovery import checkpoint, recover


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = Project(self.root / "source", create=True)
        self.addCleanup(self.project.close)
        self.source = self.root / "media.rgbv"
        self.pcm = self.root / "media.pcm"
        values = bytes(range(36))
        self.source.write_bytes(b"RGBV" + struct.pack("<IIIII", 2, 2, 1, 24, 3) + values)
        self.pcm.write_bytes(bytes.fromhex("fffe0100") * 6000)
        self.identity = self.project.import_rgbv(self.source, pcm_path=self.pcm)
        self.project.command({"op": "append", "asset": self.identity, "in": 0, "out": 3}, 0, "append")
        self.save = self.root / "edit.checkpoint"
        self.target = self.root / "restored"

    def test_committed_wal_checkpoint_audio_and_redo(self):
        self.project.command({"op": "undo"}, 1, "undo")
        before = self.project.state()
        self.assertGreater((self.project.root / "project.sqlite3-wal").stat().st_size, 0)
        self.assertEqual(checkpoint(self.project, self.save)["revision"], 2)
        self.project.command({"op": "redo"}, 2, "redo-after-checkpoint")
        self.assertEqual(recover(self.project.assets, self.save, self.target)["revision"], 2)
        recovered = Project(self.target)
        try:
            self.assertEqual(recovered.state(), before)
            recovered.command({"op": "redo"}, 2, "redo-from-checkpoint")
            self.assertEqual(recovered.frame(2)[1], self.source.read_bytes()[-12:])
            self.assertEqual((recovered.assets / (self.identity + ".pcm")).read_bytes(), self.pcm.read_bytes())
            self.assertEqual(self.project.state()["revision"], 3)
        finally:
            recovered.close()

    def test_restore_when_source_database_is_gone_and_reject_overwrite(self):
        checkpoint(self.project, self.save)
        backup_root = self.root / "media-only"
        backup_root.mkdir()
        shutil.copy2(self.project.root / "project.id", backup_root / "project.id")
        media_only = backup_root / "assets"
        shutil.copytree(self.project.assets, media_only)
        recover(media_only, self.save, self.target)
        with self.assertRaises(FileExistsError):
            recover(media_only, self.save, self.target)
        with self.assertRaises(FileExistsError):
            checkpoint(self.project, self.save)
        self.assertTrue((self.target / "project.sqlite3").is_file())
        self.assertEqual(self.project.state()["revision"], 1)

    def test_corrupt_database_or_missing_audio_publishes_no_project(self):
        self.save.write_bytes(b"not sqlite")
        with self.assertRaises(sqlite3.DatabaseError):
            recover(self.project.assets, self.save, self.target)
        self.assertFalse(self.target.exists())
        self.save.unlink()
        checkpoint(self.project, self.save)
        (self.project.assets / (self.identity + ".pcm")).unlink()
        with self.assertRaisesRegex(StudioError, "asset hash mismatch"):
            recover(self.project.assets, self.save, self.target)
        self.assertFalse(self.target.exists())

    def test_cli_checkpoint_recovers_without_original_database(self):
        cli = Path(__file__).resolve().parents[1] / "studio.py"

        def run(*args):
            result = subprocess.run(
                [sys.executable, str(cli), *map(str, args)],
                capture_output=True, timeout=10, check=True,
            )
            return json.loads(result.stdout)

        self.assertEqual(run(self.project.root, "checkpoint", self.save)["revision"], 1)
        media_only = self.root / "db-lost"
        media_only.mkdir()
        shutil.copy2(self.project.root / "project.id", media_only / "project.id")
        shutil.copytree(self.project.assets, media_only / "assets")
        self.assertEqual(run(media_only, "recover", self.save, self.target)["assets"], 1)
        self.assertEqual(run(self.target, "state"), self.project.state())

    def test_failed_flush_and_disk_full_leave_no_outputs(self):
        with patch("studio_recovery.sync_dir", side_effect=OSError(errno.ENOSPC, "simulated full disk")):
            with self.assertRaises(OSError):
                checkpoint(self.project, self.save)
        self.assertFalse(self.save.exists())
        checkpoint(self.project, self.save)
        with patch("studio_recovery.flush_file", side_effect=OSError(errno.ENOSPC, "simulated full disk")):
            with self.assertRaises(OSError):
                recover(self.project.assets, self.save, self.target)
        self.assertFalse(self.target.exists())
        self.assertTrue(self.save.is_file())
        self.assertEqual(self.project.state()["revision"], 1)

    def test_failed_parent_sync_does_not_leave_visible_project(self):
        checkpoint(self.project, self.save)
        import studio_recovery
        real_sync = studio_recovery.sync_dir

        def sync_except_parent(path):
            if path == self.target.parent:
                raise OSError(errno.ENOSPC, "simulated parent directory sync failure")
            real_sync(path)

        with patch("studio_recovery.sync_dir", side_effect=sync_except_parent):
            with self.assertRaises(OSError):
                recover(self.project.assets, self.save, self.target)
        self.assertFalse(self.target.exists())
        self.assertTrue(self.save.is_file())
