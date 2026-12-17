"""Fresh project initialization boundaries and no-overwrite qualification."""
import errno
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio
import studio_schema as schema
from studio import Project

EXIT = 84
DB = "project.sqlite3"


def _child(phase, root):
    real_link, real_sync = studio.os.link, studio.sync_dir

    def link(source, target):
        if phase == "before-db" and target == root / DB:
            os._exit(EXIT)
        real_link(source, target)
        if ((phase == "after-marker" and target == root / schema.MARKER)
                or (phase == "after-db" and target == root / DB)):
            os._exit(EXIT)

    def sync(path):
        real_sync(path)
        if phase == "durable" and path == root.parent:
            os._exit(EXIT)

    def at_schema(_db_path):
        os._exit(EXIT)

    if phase == "seed":
        with patch.object(studio, "_seed_project_db", at_schema):
            Project(root, create=True)
    else:
        with patch.object(studio.os, "link", link), patch.object(studio, "sync_dir", sync):
            Project(root, create=True)
    raise AssertionError(f"unreached fresh initialization fault: {phase}")


class ProjectInitFaults(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.top = Path(session.name)
        self.guard = self.top / "untouched-source"
        self.guard.write_bytes(b"keep")

    def assert_initialized(self, root):
        p = Project(root)
        try:
            self.assertEqual(p.state(), {"revision": 0, "cursor": 0, "graph": {"clips": []}})
            self.assertEqual(p.schema_version, 2)
            self.assertEqual(p.project_id, (root / schema.MARKER).read_text().strip())
            self.assertEqual(p.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(p.db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            self.assertTrue(p.assets.is_dir())
        finally:
            p.close()

    def test_runtime_keeps_fail_closed_before_db_and_exact_state_after(self):
        for phase in ("seed", "after-marker", "before-db", "after-db", "durable"):
            with self.subTest(phase=phase):
                root = self.top / phase
                completed = subprocess.run(
                    [sys.executable, __file__, phase, str(root)], capture_output=True, timeout=10,
                    cwd=Path(__file__).resolve().parents[1],
                )
                self.assertEqual(completed.returncode, EXIT, completed.stderr.decode(errors="replace"))
                self.assertEqual(self.guard.read_bytes(), b"keep")
                self.assertTrue(root.is_dir())
                if phase in ("after-db", "durable"):
                    self.assert_initialized(root)
                else:
                    self.assertFalse((root / DB).exists())
                    with self.assertRaisesRegex(ValueError, "project database not found"):
                        Project(root)
                before = {str(f.relative_to(root)): f.read_bytes() for f in root.rglob("*") if f.is_file()}
                with self.assertRaises(FileExistsError):
                    Project(root, create=True)
                self.assertEqual({str(f.relative_to(root)): f.read_bytes() for f in root.rglob("*") if f.is_file()},
                                 before)

    def test_ordinary_enospc_at_creation_fences_removes_only_attempt(self):
        parent = self.top
        for phase in ("root-mkdir", "staging", "marker-write", "marker-sync", "db-file-sync", "assets-mkdir",
                      "marker-link", "db-link", "root-sync", "parent-sync"):
            with self.subTest(phase=phase):
                root = parent / phase
                real_mkdir, real_link, real_sync = Path.mkdir, studio.os.link, studio.sync_dir
                real_fsync = os.fsync

                def full():
                    raise OSError(errno.ENOSPC, "injected initialization failure")

                def mkdir(path, *args, **kw):
                    if (phase, path) in (("root-mkdir", root), ("assets-mkdir", root / "assets")):
                        full()
                    return real_mkdir(path, *args, **kw)

                def link(source, destination):
                    if (phase, destination) in (("marker-link", root / schema.MARKER), ("db-link", root / DB)):
                        full()
                    return real_link(source, destination)

                def sync(path):
                    if (phase, path) in (("root-sync", root), ("parent-sync", parent)):
                        full()
                    return real_sync(path)

                with patch.object(Path, "mkdir", mkdir), patch.object(studio.os, "link", link),                         patch.object(studio, "sync_dir", sync):
                    with self.assertRaises(OSError) as exc:
                        if phase == "marker-write":
                            with patch.object(schema, "write_marker", side_effect=OSError(errno.ENOSPC, "marker")):
                                Project(root, create=True)
                        elif phase in {"marker-sync", "db-file-sync"}:
                            stem = schema.MARKER if phase == "marker-sync" else DB

                            def fail_selected_file(fd):
                                if Path(os.readlink(f"/proc/self/fd/{fd}")).name == stem:
                                    full()
                                real_fsync(fd)

                            with patch.object(studio.os, "fsync", fail_selected_file):
                                Project(root, create=True)
                        elif phase == "staging":
                            with patch.object(studio.tempfile, "mkdtemp", side_effect=OSError(errno.ENOSPC, "stage")):
                                Project(root, create=True)
                        else:
                            Project(root, create=True)
                self.assertEqual(exc.exception.errno, errno.ENOSPC)
                self.assertFalse(root.exists())
                self.assertEqual(self.guard.read_bytes(), b"keep")
                Project(root, create=True).close()
                self.assert_initialized(root)

    def test_real_sqlite_full_while_seeding_leaves_no_project(self):
        root = self.top / "sqlite"
        connect = sqlite3.connect

        def capped(path, *args, **kw):
            db = connect(path, *args, **kw)
            db.execute("PRAGMA max_page_count=2")
            return db

        with patch.object(studio.sqlite3, "connect", capped):
            with self.assertRaises(sqlite3.OperationalError) as fault:
                Project(root, create=True)
        self.assertEqual(fault.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.assertFalse(root.exists())
        self.assertEqual(self.guard.read_bytes(), b"keep")

    def test_failed_attempt_does_not_remove_new_user_file_or_preexisting_dir(self):
        existing = self.top / "existing"
        existing.mkdir()
        (existing / "notes").write_bytes(b"pre-existing")
        with self.assertRaises(FileExistsError):
            Project(existing, create=True)
        self.assertEqual((existing / "notes").read_bytes(), b"pre-existing")
        symlink = self.top / "dangling"
        target = self.top / "missing-target"
        symlink.symlink_to(target, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            Project(symlink, create=True)
        self.assertTrue(symlink.is_symlink())
        self.assertFalse(target.exists())

        root = self.top / "concurrent-user-file"
        extra = root / "assets" / "notes"
        real_sync = studio.sync_dir

        def inject(path):
            if path == root:
                extra.write_bytes(b"not created by Studio")
                raise OSError(errno.ENOSPC, "late sync")
            real_sync(path)

        with patch.object(studio, "sync_dir", inject), self.assertRaises(OSError):
            Project(root, create=True)
        self.assertEqual(extra.read_bytes(), b"not created by Studio")
        self.assertFalse((root / DB).exists())
        self.assertFalse((root / schema.MARKER).exists())
        with self.assertRaisesRegex(ValueError, "project database not found"):
            Project(root)
        with self.assertRaises(FileExistsError):
            Project(root, create=True)

    def test_existing_startup_never_reinitializes_or_changes_id_and_edits(self):
        root = self.top / "reopen"
        Project(root, create=True).close()
        clip = self.top / "clip.rgbv"
        clip.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 1) + b"\x08\x10\x20")
        p = Project(root)
        try:
            identity = p.project_id
            asset = p.import_rgbv(clip)
            p.command({"op": "append", "asset": asset, "in": 0, "out": 1}, 0, "append")
        finally:
            p.close()
        with patch.object(studio, "_initialize_project", side_effect=AssertionError("unexpected init")):
            p = Project(root)
            try:
                self.assertEqual(p.project_id, identity)
                self.assertEqual(p.state()["revision"], 1)
                self.assertEqual(p.frame(0)[1], b"\x08\x10\x20")
            finally:
                p.close()


if __name__ == "__main__":
    _child(sys.argv[1], Path(sys.argv[2]))
