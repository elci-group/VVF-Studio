import errno
import hashlib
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
from studio_recovery import checkpoint, recover, upgrade


def source_bytes(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


class MigrationTests(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.root = Path(session.name)
        self.old = self.root / "v1"
        self.new = self.root / "v2"
        self.old.mkdir()
        (self.old / "assets").mkdir()
        # Independent historical V1 schema, not produced by the migrator.
        db = sqlite3.connect(self.old / "project.sqlite3")
        try:
            db.executescript("""
                CREATE TABLE meta(schema_version INTEGER NOT NULL, revision INTEGER NOT NULL, cursor INTEGER NOT NULL);
                CREATE TABLE states(pos INTEGER PRIMARY KEY, graph TEXT NOT NULL);
                CREATE TABLE assets(id TEXT PRIMARY KEY, label TEXT NOT NULL, width INTEGER NOT NULL,
                    height INTEGER NOT NULL, num INTEGER NOT NULL, den INTEGER NOT NULL, count INTEGER NOT NULL);
                CREATE TABLE commands(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, request TEXT NOT NULL);
                INSERT INTO meta VALUES(1,0,0);
                INSERT INTO states VALUES(0,'{"clips":[]}');
            """)
        finally:
            db.close()
        self.rgb = self.root / "source.rgbv"
        self.rgb.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 2) + b"\x10\x20\x30\x40\x50\x60")
        prior = Project(self.old)
        try:
            self.identity = prior.import_rgbv(self.rgb)
            prior.command({"op": "append", "asset": self.identity, "in": 0, "out": 2}, 0, "append")
            prior.command({"op": "undo"}, 1, "undo-old")
            self.old_state = prior.state()
        finally:
            prior.close()

    def test_cli_upgrade_is_exact_and_original_is_ready_for_rollback(self):
        original = source_bytes(self.old)
        cli = Path(__file__).resolve().parents[1] / "studio.py"
        run = subprocess.run(
            [sys.executable, str(cli), str(self.old), "upgrade", str(self.new)],
            capture_output=True, timeout=10, check=True,
        )
        result = json.loads(run.stdout)
        self.assertEqual(source_bytes(self.old), original)
        self.assertEqual(result["schema_version"], 2)
        self.assertEqual(result["rollback_project"], str(self.old))
        self.assertRegex(result["project_id"], r"^[a-f0-9]{32}$")
        migrated = Project(self.new)
        try:
            self.assertEqual(migrated.state(), self.old_state)
            self.assertEqual(migrated.project_id, result["project_id"])
            self.assertEqual((self.new / "project.id").read_text().strip(), migrated.project_id)
            self.assertEqual(source_bytes(self.old / "assets"), source_bytes(self.new / "assets"))
            migrated.command({"op": "redo"}, 2, "redo-v2")
            self.assertEqual(migrated.frame(1)[1], b"\x40\x50\x60")
        finally:
            migrated.close()
        rollback = Project(self.old)
        try:
            self.assertEqual(rollback.schema_version, 1)
            self.assertEqual(rollback.state(), self.old_state)
            rollback.command({"op": "redo"}, 2, "redo-v1")
            self.assertEqual(rollback.frame(1)[1], b"\x40\x50\x60")
        finally:
            rollback.close()

    def test_rejects_another_project_even_with_identical_media(self):
        a = Project(self.root / "a", create=True)
        b = Project(self.root / "b", create=True)
        snapshot = self.root / "snapshot"
        try:
            self.assertEqual(a.import_rgbv(self.rgb), b.import_rgbv(self.rgb))
            self.assertNotEqual(a.project_id, b.project_id)
            self.assertEqual(checkpoint(a, snapshot)["project_id"], a.project_id)
            target = self.root / "wrong"
            with self.assertRaisesRegex(ValueError, "different project"):
                recover(b.assets, snapshot, target)
            self.assertFalse(target.exists())
            recover(a.assets, snapshot, target)
            restored = Project(target)
            try:
                self.assertEqual(restored.project_id, a.project_id)
            finally:
                restored.close()
        finally:
            a.close()
            b.close()

    def test_running_source_and_existing_destination_are_refused(self):
        a = Project(self.old)
        try:
            a.db.execute("BEGIN IMMEDIATE")
            with self.assertRaisesRegex(ValueError, "close the source"):
                upgrade(self.old, self.new)
            self.assertFalse(self.new.exists())
        finally:
            a.close()
        self.new.mkdir()
        (self.new / "keep").write_text("unchanged")
        with self.assertRaisesRegex(ValueError, "already exists"):
            upgrade(self.old, self.new)
        self.assertEqual((self.new / "keep").read_text(), "unchanged")

    def test_unknown_version_fails_without_modifying_input(self):
        db = sqlite3.connect(self.old / "project.sqlite3")
        try:
            db.execute("UPDATE meta SET schema_version=999")
            db.commit()
        finally:
            db.close()
        original = source_bytes(self.old)
        with self.assertRaisesRegex(ValueError, "unsupported project schema"):
            upgrade(self.old, self.new)
        self.assertFalse(self.new.exists())
        self.assertEqual(source_bytes(self.old), original)

    def test_late_disk_error_leaves_original_and_no_new_project(self):
        original = source_bytes(self.old)
        with patch("studio_recovery.publish", side_effect=OSError(errno.ENOSPC, "injected")):
            with self.assertRaises(OSError):
                upgrade(self.old, self.new)
        self.assertEqual(source_bytes(self.old), original)
        self.assertFalse(self.new.exists())

    def test_marker_loss_fails_closed_for_v2_but_not_legacy(self):
        newer = Project(self.root / "v2a", create=True)
        saved = self.root / "v2.backup"
        try:
            checkpoint(newer, saved)
            marker = newer.root / "project.id"
            marker.unlink()
            with self.assertRaisesRegex(ValueError, "identity marker"):
                recover(newer.assets, saved, self.new)
            self.assertFalse(self.new.exists())
        finally:
            newer.close()
        prior = Project(self.old)
        try:
            checkpoint(prior, self.root / "v1.backup")
            recover(prior.assets, self.root / "v1.backup", self.new)
            restored = Project(self.new)
            try:
                self.assertEqual(restored.schema_version, 1)
            finally:
                restored.close()
        finally:
            prior.close()
