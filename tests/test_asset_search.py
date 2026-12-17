"""Independent large-catalog, query policy, observation and cursor fixtures."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from studio import Project
from studio_asset_search import MAX_LIMIT, asset_search
import studio_asset_search as search_module

ROOT = Path(__file__).resolve().parents[1]


def asset_id(index):
    return hashlib.sha256(f"asset-fixture/{index}".encode()).hexdigest()


class AssetSearchTests(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.temp = Path(session.name)
        self.root = self.temp / "workspace"
        Project(self.root, create=True).close()
        self.assets = self.root / "assets"
        self.database = self.root / "project.sqlite3"

    def bulk(self, rows):
        with closing(sqlite3.connect(self.database)) as db:
            db.executemany("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", rows)
            db.commit()

    def large_fixture(self):
        def row(index):
            label = (f"Archive E\u0301dition {index}" if index % 20 == 0
                     else f"Daily shoot {index}")
            width = 3840 if index % 3 == 0 else 1920
            return asset_id(index), label, width, width * 9 // 16, 1, 24, 5

        self.bulk(map(row, range(10_000)))

    def test_independent_10000_asset_query_paginates_in_stable_id_order(self):
        self.large_fixture()
        original = self.database.read_bytes()
        expected = sorted(asset_id(i) for i in range(0, 10_000, 20) if i % 3 == 0)
        cursor = None
        found = []
        calls = 0
        started = time.monotonic()
        while True:
            result = asset_search(self.root, query="ARCHIVE ÉDITION", width=3840,
                                  height=2160, after=cursor, limit=39)
            calls += 1
            rows = result["assets"]
            self.assertLessEqual(len(rows), 39)
            self.assertEqual(result["project_revision"], 0)
            self.assertTrue(all(x["video"]["height"] == 2160 for x in rows))
            found.extend(r["id"] for r in rows)
            cursor = result["next_after"]
            if cursor is None:
                break
            self.assertEqual(cursor, rows[-1]["id"])
            self.assertLess(calls, 10, "paging failed to converge")
        self.assertEqual(found, expected)
        self.assertEqual(len(found), 167)
        self.assertEqual(calls, 5)
        self.assertEqual(self.database.read_bytes(), original)
        print(f"asset-search fixture: 10000 rows, {len(found)} matches in {calls} pages, {time.monotonic()-started:.3f}s")

    def test_combines_format_and_observed_audio_without_claiming_identity(self):
        self.bulk((asset_id(i), "Cut", 1920 if i != 4 else 1280, 1080, 1, 24, 3) for i in range(7))
        (self.assets / f"{asset_id(0)}.rgbv").write_bytes(b"observed raw path; not a media verification")
        (self.assets / f"{asset_id(0)}.pcm").write_bytes(bytes(3 * 2000 * 4))
        (self.assets / f"{asset_id(1)}.vvf").write_bytes(b"observed compressed path")
        (self.assets / f"{asset_id(2)}.rgbv").write_bytes(b"another file")
        (self.assets / f"{asset_id(2)}.pcm").write_bytes(b"wrong sample length")
        (self.assets / f"{asset_id(3)}.rgbv").symlink_to(self.temp / "outside")
        (self.assets / f"{asset_id(4)}.rgbv").write_bytes(b"wrong resolution")
        (self.assets / f"{asset_id(4)}.pcm").write_bytes(bytes(3 * 2000 * 4))
        (self.assets / f"{asset_id(6)}.pcm").symlink_to(self.temp / "outside")
        strong = asset_search(self.root, query="cut", representation="rgbv", audio="sidecar", width=1920)
        self.assertEqual([x["id"] for x in strong["assets"]], [asset_id(0)])
        self.assertEqual(strong["assets"][0]["audio_observation"], "sidecar")
        self.assertEqual([x["id"] for x in asset_search(self.root, representation="vvf", audio="absent")["assets"]],
                         [asset_id(1)])
        self.assertEqual([x["id"] for x in asset_search(self.root, representation="unsafe")["assets"]], [asset_id(3)])
        self.assertEqual({x["id"] for x in asset_search(self.root, audio="suspect")["assets"]}, {asset_id(2), asset_id(6)})
        self.assertEqual({x["id"] for x in asset_search(self.root, representation="offline")["assets"]},
                         {asset_id(5), asset_id(6)})
        with self.assertRaisesRegex(ValueError, "unknown asset audio observation"):
            asset_search(self.root, audio="silent")

    def test_literal_search_cli_id_prefix_and_validation(self):
        self.bulk([(asset_id(0), "50%_Straße", 2, 1, 1, 24, 3),
                   (asset_id(1), "50xother", 2, 1, 1, 24, 3),
                   ("../outside", "Unsafe manufactured catalog row", 2, 1, 1, 24, 3)])
        self.assertEqual([x["id"] for x in asset_search(self.root, query="%_STRASSE")["assets"]], [asset_id(0)])
        args = [sys.executable, str(ROOT / "studio.py"), str(self.root), "assets-search"]
        raw = subprocess.check_output(args + ["--query", asset_id(1)[:12].upper()], cwd=ROOT, timeout=5)
        self.assertEqual([x["id"] for x in json.loads(raw)["assets"]], [asset_id(1)])
        self.assertEqual(asset_search(self.root, query="' OR 1 = 1")["assets"], [])
        self.assertEqual(len(asset_search(self.root)["assets"]), 2)
        for args in ({"after": "../outside"}, {"limit": 0}, {"limit": MAX_LIMIT + 1},
                     {"query": "x" * 161}, {"width": -1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                asset_search(self.root, **args)

    def test_no_catalog_overwrite_and_unfiltered_path_observations_are_page_bounded(self):
        self.large_fixture()
        with patch.object(search_module, "_stat", wraps=search_module._stat) as files:
            first = asset_search(self.root, limit=7)
            self.assertEqual(len(first["assets"]), 7)
            self.assertLessEqual(files.call_count, 1 + 3 * 7)
        with patch.object(search_module.time, "monotonic", side_effect=[0] + [4] * 100):
            with self.assertRaisesRegex(ValueError, "exceeded its work budget"):
                asset_search(self.root, query="impossible")
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assets").fetchone(), (10_000,))

    def test_legacy_schema_search_without_migration_and_marker_mismatch_refusal(self):
        self.bulk([(asset_id(0), "Legacy Media", 2, 1, 1, 24, 3)])
        marker = self.root / "project.id"
        good = marker.read_bytes()
        marker.write_text(("0" if good[0] != 48 else "1") + good.decode()[1:])
        with self.assertRaisesRegex(ValueError, "identity marker mismatch"):
            asset_search(self.root)
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript("UPDATE meta SET schema_version=1; DROP TABLE project_identity;")
        marker.unlink()
        original = self.database.read_bytes()
        result = asset_search(self.root, query="legacy")
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual([x["id"] for x in result["assets"]], [asset_id(0)])
        self.assertFalse(marker.exists())
        self.assertEqual(self.database.read_bytes(), original)

    def test_readonly_search_sees_committed_active_wal_and_does_not_change_revision(self):
        p = Project(self.root)
        try:
            with p.tx():
                p.db.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", (asset_id(9), "visible", 2, 1, 1, 24, 3))
            self.assertEqual(asset_search(self.root, query="visible")["assets"][0]["id"], asset_id(9))
            p.db.execute("BEGIN IMMEDIATE")
            p.db.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", (asset_id(8), "hidden", 2, 1, 1, 24, 3))
            self.assertEqual(asset_search(self.root, query="hidden")["assets"], [])
            p.db.execute("ROLLBACK")
            self.assertEqual(p.state()["revision"], 0)
        finally:
            p.close()
