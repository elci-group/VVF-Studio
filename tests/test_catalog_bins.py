"""Manual bin identity, schema migration, and member lifecycle."""
from contextlib import closing
import errno
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio import MAX_ASSET, Codec, Project
from studio_audio import MAX_BYTES as MAX_PCM
from studio_catalog_bins import bin_members, change_bin, list_bins
from studio_catalog_collections import DB_NAME, DIRECTORY, change_collection, list_collections


class ManualBinTests(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        home = Path(session.name)
        self.root = home / "working-project"
        self.catalog = self.root / DIRECTORY / DB_NAME
        p = Project(self.root, create=True)
        self.ids = []
        try:
            for n in range(3):
                picture = home / f"clip{n}.rgbv"
                picture.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 1) + bytes([n, n, n]))
                pcm = home / f"clip{n}.pcm"
                pcm.write_bytes(bytes.fromhex("01020304") * 2000)
                self.ids.append(p.import_rgbv(picture, f"Clip {n}", pcm_path=pcm if n == 1 else None))
        finally:
            p.close()

    def create(self, name="Interview selects"):
        return change_bin(self.root, {"op":"create", "name":name})["id"]

    def add(self, ident, asset):
        return change_bin(self.root, {"op":"add", "id":ident, "asset_id":asset})

    def remove(self, ident, asset):
        return change_bin(self.root, {"op":"remove", "id":ident, "asset_id":asset})

    def version(self):
        with closing(sqlite3.connect(self.catalog)) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]

    def project_fingerprint(self):
        files = [self.root / "project.sqlite3", self.root / "project.id",
                 *list((self.root / "assets").iterdir())]
        return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}

    def test_create_add_remove_reopen_stable_order_without_media_copies(self):
        original = self.project_fingerprint()
        self.assertEqual(list_bins(self.root), [])
        self.assertFalse(self.catalog.exists())
        a, b = self.create(), self.create("Review")
        self.assertRegex(a, "[a-f0-9]{32}")
        for identity in self.ids:
            self.assertTrue(self.add(a, identity)["changed"])
        self.assertFalse(self.add(a, self.ids[0])["changed"])
        self.assertTrue(self.add(b, self.ids[0])["changed"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.create("interview SELECTS")
        self.assertEqual([x["count"] for x in list_bins(self.root)], [3, 1])
        first = bin_members(self.root, a, limit=2)
        second = bin_members(self.root, a, after=first["next_after"], limit=2)
        self.assertEqual([x["asset_id"] for x in first["members"] + second["members"]], sorted(self.ids))
        self.assertIsNone(second["next_after"])
        self.assertTrue(all(x["status"] == "present" for x in first["members"] + second["members"]))
        out = subprocess.check_output(
            [sys.executable, str(Path(__file__).resolve().parents[1] / "studio.py"),
             str(self.root), "bins", "members", a],
            timeout=5,
        )
        self.assertEqual([x["asset_id"] for x in json.loads(out)["members"]], sorted(self.ids))
        self.assertTrue(self.remove(a, self.ids[1])["changed"])
        self.assertFalse(self.remove(a, self.ids[1])["changed"])
        self.assertEqual(bin_members(self.root, b)["members"][0]["asset_id"], self.ids[0])
        self.assertEqual(self.project_fingerprint(), original)

    def test_missing_unsafe_or_tampered_asset_refuses_add_and_orphans_are_removable(self):
        a,b = self.create(), self.create("Review")
        for identity in self.ids:
            self.add(a, identity)
        with self.assertRaisesRegex(ValueError, "exact lowercase"):
            self.add(b, "x');DROP TABLE bin")
        with self.assertRaisesRegex(ValueError, "not registered"):
            self.add(b, "f" * 64)
        with self.assertRaisesRegex(ValueError, "exact lowercase"):
            bin_members(self.root, a, after="../assets")
        with self.assertRaisesRegex(ValueError, "Manual bin no longer exists"):
            self.add("b" * 32, self.ids[0])

        media = self.root / "assets" / f"{self.ids[0]}.rgbv"
        media.unlink()
        with self.assertRaisesRegex(ValueError, "missing or unsafe"):
            self.add(b, self.ids[0])
        audio = self.root / "assets" / f"{self.ids[1]}.pcm"
        audio.write_bytes(bytes(8000))  # Same length, wrong paired content.
        with self.assertRaisesRegex(ValueError, "immutable asset hash mismatch"):
            self.add(b, self.ids[1])
        with closing(sqlite3.connect(self.root / "project.sqlite3")) as db:
            db.execute("DELETE FROM assets WHERE id=?", (self.ids[2],))
            db.commit()
        by_id = {x["asset_id"]: x for x in bin_members(self.root, a)["members"]}
        self.assertEqual(by_id[self.ids[0]]["status"], "offline")
        self.assertEqual(by_id[self.ids[2]], {"asset_id": self.ids[2], "label": None, "status": "orphan"})
        self.assertEqual(by_id[self.ids[1]]["status"], "present")  # Listing doesn't promise re-verification.
        self.assertTrue(self.remove(a, self.ids[2])["changed"])
        self.assertEqual(bin_members(self.root, b)["members"], [])

    def test_v1_smart_store_read_is_untouched_and_migrates_on_first_bin(self):
        smart = change_collection(self.root, {"op":"save", "name":"Interview selects", "filters":{"query":"clip"}})
        self.assertEqual(self.version(), 1)
        original = self.catalog.read_bytes()
        self.assertEqual(list_bins(self.root), [])
        self.assertEqual(self.catalog.read_bytes(), original)
        self.create()
        self.assertEqual(self.version(), 2)
        self.assertEqual(list_collections(self.root), smart["collections"])
        updated = change_collection(self.root, {"op":"rename", "id":smart["id"], "name":"Smart clips"})
        self.assertEqual(updated["collections"][0]["name"], "Smart clips")
        self.assertEqual(len(list_bins(self.root)), 1)

    def test_failed_migration_rolls_back_tables_version_and_smart_definitions(self):
        smart = change_collection(self.root, {"op":"save", "name":"All media", "filters":{}})
        original_catalog, original_project = self.catalog.read_bytes(), self.project_fingerprint()
        with patch("studio_catalog_bins._bins", side_effect=OSError(errno.ENOSPC, "simulated precommit failure")):
            with self.assertRaises(OSError):
                self.create()
        self.assertEqual(self.version(), 1)
        self.assertEqual(self.catalog.read_bytes(), original_catalog)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_schema WHERE name IN ('bin','bin_member')").fetchall(), [])
        self.assertEqual(list_collections(self.root), smart["collections"])
        self.assertEqual(self.project_fingerprint(), original_project)
        self.create()
        self.assertEqual(self.version(), 2)

    def test_limits_and_membership_rollback_with_existing_bin(self):
        a = self.create()
        with patch("studio_catalog_bins.MAX_BINS", 1):
            with self.assertRaisesRegex(ValueError, "bin limit"):
                self.create("Another")
        self.add(a, self.ids[0])
        for setting in ("MAX_BIN_MEMBERS", "MAX_ALL_MEMBERS"):
            with patch(f"studio_catalog_bins.{setting}", 1):
                with self.assertRaisesRegex(ValueError, "membership limit"):
                    self.add(a, self.ids[1])
        with patch("studio_catalog_bins._bins", side_effect=OSError(errno.ENOSPC, "simulated member rollback")):
            with self.assertRaises(OSError):
                self.add(a, self.ids[1])
        self.assertEqual([x["asset_id"] for x in bin_members(self.root, a)["members"]], [self.ids[0]])
        self.add(a, self.ids[1])
        self.assertEqual(len(bin_members(self.root, a)["members"]), 2)

    def test_other_project_cannot_reuse_catalogue_bin_db(self):
        a = self.create()
        self.add(a, self.ids[0])
        other = self.root.with_name("another")
        Project(other, create=True).close()
        dest = other / DIRECTORY
        dest.mkdir()
        (dest / DB_NAME).write_bytes(self.catalog.read_bytes())
        with self.assertRaisesRegex(ValueError, "different project"):
            list_bins(other)
        with self.assertRaisesRegex(ValueError, "different project"):
            bin_members(other, a)

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"), "native VVF binary required")
    def test_native_vvf_asset_is_hashed_without_copying(self):
        codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        root = self.root
        fixture = root.parent / "native.rgbv"
        fixture.write_bytes(b"RGBV" + struct.pack("<IIIII", 2, 2, 1, 24, 4) + bytes(range(48)))
        encoded = root.parent / "native.vvf"
        codec.run("encode", fixture, "-o", encoded, "--max-error", 0, "--tiled", "--memory-profile", "consumer")
        p = Project(root)
        try:
            vid = codec.import_vvf(p, encoded)
        finally:
            p.close()
        original = self.project_fingerprint()
        b = self.create()
        self.assertTrue(self.add(b, vid)["changed"])
        self.assertEqual(bin_members(root, b)["members"][0]["asset_id"], vid)
        self.assertEqual(self.project_fingerprint(), original)
        self.assertEqual((root / "assets" / (vid + ".vvf")).read_bytes(), encoded.read_bytes())

    def test_tampered_oversized_picture_and_audio_refuse_before_hashing(self):
        target = self.create()
        assets = self.root / "assets"
        for identity, path, size, message in (
            (self.ids[0], assets / f"{self.ids[0]}.rgbv", MAX_ASSET, "Picture exceeds"),
            (self.ids[1], assets / f"{self.ids[1]}.pcm", MAX_PCM, "Audio exceeds"),
        ):
            with self.subTest(message=message):
                with path.open("r+b") as file:
                    file.truncate(size + 1)
                with patch("studio_catalog_bins._ReadOnlyAsset.checked_path", side_effect=AssertionError("started hashing")):
                    with self.assertRaisesRegex(ValueError, message):
                        self.add(target, identity)
        self.assertEqual(bin_members(self.root, target)["members"], [])
