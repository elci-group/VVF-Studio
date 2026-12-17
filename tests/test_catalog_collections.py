"""Saved filter lifecycle, version and lineage validation, and no AV mutation."""
from contextlib import closing, contextmanager
import errno
import fcntl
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

from studio import Project
from studio_asset_search import asset_search
from studio_catalog_collections import (DB_NAME, DIRECTORY, MAX_COLLECTIONS,
                                        change_collection, list_collections)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        home = Path(session.name)
        self.root = home / "original"
        source = home / "source.rgbv"
        source.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 2) + bytes(range(6)))
        p = Project(self.root, create=True)
        try:
            self.identity = p.import_rgbv(source, label="Radio interview")
        finally:
            p.close()
        self.media = self.root / "assets" / (self.identity + ".rgbv")
        self.project_db = self.root / "project.sqlite3"
        self.catalog = self.root / DIRECTORY / DB_NAME
        self.save = {"op": "save", "name": "  Rory's  radio ", "filters": {"query": " interview ", "width": 1}}

    def test_create_reopen_apply_rename_remove_keeps_id_and_project_bytes(self):
        project_bytes, media_bytes = self.project_db.read_bytes(), self.media.read_bytes()
        self.assertEqual(list_collections(self.root), [])
        self.assertFalse(self.catalog.parent.exists())
        created = change_collection(self.root, self.save)
        identity = created["id"]
        self.assertRegex(identity, r"^[a-f0-9]{32}$")
        expected = {"id": identity, "name": "Rory's radio", "filters": {"query": "interview", "width": 1}}
        self.assertEqual(created["collections"], [expected])
        listing = subprocess.check_output(
            [sys.executable, "-c", "import json,sys; from studio_catalog_collections import list_collections; "
             "print(json.dumps(list_collections(sys.argv[1])))", str(self.root)],
            cwd=Path(__file__).resolve().parents[1], timeout=5,
        )
        self.assertEqual(json.loads(listing), [expected])
        matches = asset_search(self.root, **expected["filters"])["assets"]
        self.assertEqual([x["id"] for x in matches], [self.identity])
        renamed = change_collection(self.root, {"op": "rename", "id": identity, "name": "Archives"})
        self.assertEqual(renamed["collections"], [{**expected, "name": "Archives"}])
        self.assertEqual(change_collection(self.root, {"op": "remove", "id": identity})["collections"], [])
        self.assertEqual(list_collections(self.root), [])
        self.assertEqual(self.project_db.read_bytes(), project_bytes)
        self.assertEqual(self.media.read_bytes(), media_bytes)

    def test_duplicate_names_and_invalid_fields_never_overwrite(self):
        first = change_collection(self.root, self.save)
        with self.assertRaisesRegex(ValueError, "already exists"):
            change_collection(self.root, {**self.save, "name": "RORY'S RADIO", "filters": {"query": "other"}})
        for command in (
                {**self.save, "name": "../samples"},
                {**self.save, "name": "x'); DROP TABLE collection; --"},
                {**self.save, "name": "..."},
                {**self.save, "filters": {"path": "/tmp/source"}},
                {**self.save, "filters": {"after": "a" * 64}},
                {**self.save, "filters": {"width": False}},
                {"op": "remove", "id": "bad-id"},
        ):
            with self.subTest(command=command), self.assertRaises(ValueError):
                change_collection(self.root, command)
        self.assertEqual(list_collections(self.root), first["collections"])
        second = change_collection(self.root, {**self.save, "name": "Literal query", "filters": {"query": "' OR 1 = 1"}})
        payload = next(x["filters"] for x in second["collections"] if x["id"] == second["id"])
        self.assertEqual(payload, {"query": "' OR 1 = 1"})
        self.assertEqual(asset_search(self.root, **payload)["assets"], [])

    def test_version_lineage_and_capacity_limits(self):
        first = change_collection(self.root, self.save)
        other = self.root.with_name("another")
        Project(other, create=True).close()
        (other / DIRECTORY).mkdir()
        shutil.copy2(self.catalog, other / DIRECTORY / DB_NAME)
        with self.assertRaisesRegex(ValueError, "different project"):
            list_collections(other)
        with closing(sqlite3.connect(self.catalog)) as db:
            db.executemany("INSERT INTO collection VALUES(?,?,?,?)", [
                (f"{i:032x}", f"Fixture {i}", f"fixture {i}", "{}") for i in range(MAX_COLLECTIONS - 1)
            ])
            db.commit()
        self.assertEqual(len(list_collections(self.root)), MAX_COLLECTIONS)
        with self.assertRaisesRegex(ValueError, "limit reached"):
            change_collection(self.root, {**self.save, "name": "Another"})
        self.assertIn(first["id"], {x["id"] for x in list_collections(self.root)})
        with closing(sqlite3.connect(self.catalog)) as db:
            db.execute("PRAGMA user_version=9")
        content = self.catalog.read_bytes()
        with self.assertRaisesRegex(ValueError, "Unsupported saved collection schema"):
            list_collections(self.root)
        with self.assertRaisesRegex(ValueError, "Unsupported saved collection schema"):
            change_collection(self.root, {**self.save, "name": "No migration"})
        self.assertEqual(self.catalog.read_bytes(), content)

    def test_enospc_creation_and_concurrent_writer_leave_no_unconfirmed_name(self):
        with patch("studio_catalog_collections.os.link", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError):
                change_collection(self.root, self.save)
        self.assertFalse(self.catalog.exists())
        self.assertEqual(list_collections(self.root), [])
        first = change_collection(self.root, self.save)
        with (self.catalog.parent / ".lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, "busy"):
                change_collection(self.root, {**self.save, "name": "Concurrent"})
            self.assertEqual(list_collections(self.root), first["collections"])
        self.assertEqual(len(change_collection(self.root, {**self.save, "name": "Resumed"})["collections"]), 2)


    def test_existing_store_late_write_fault_rolls_back_without_losing_names(self):
        first = change_collection(self.root, self.save)
        import studio_catalog_collections as store
        real_connection = store._connection

        @contextmanager
        def fail_before_commit(*args, **kwargs):
            with real_connection(*args, **kwargs) as db:
                yield db
                if kwargs.get("write"):
                    raise OSError(errno.ENOSPC, "simulated full disk before commit")

        with patch.object(store, "_connection", fail_before_commit):
            with self.assertRaises(OSError):
                change_collection(self.root, {**self.save, "name": "Uncommitted"})
        self.assertEqual(list_collections(self.root), first["collections"])
