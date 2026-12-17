"""Process-exit and disk-full tests at Studio project publication boundaries."""
import contextlib
import errno
import hashlib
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
import studio_recovery as recovery
import studio_schema as schema
from studio import Project

EXIT = 83
APPEND_FIELDS = {"op": "append", "in": 0, "out": 3}


def _exit(*_args, **_kw):
    os._exit(EXIT)


def _tree(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


def _capture(real, when, condition=lambda _args, _kw: True):
    def wrapped(*args, **kw):
        matched = condition(args, kw)
        if matched and when == "before":
            _exit()
        result = real(*args, **kw)
        if matched and when == "after":
            _exit()
        return result
    return wrapped


def _child(phase, source, target, checkpoint):
    if phase.startswith(("commit-", "manual-", "auto-")):
        project = Project(source)
        mutate = dict(APPEND_FIELDS, asset=project.list_assets()[0]["id"])
        revision = project.state()["revision"]
        if phase == "commit-before":
            project.db.set_trace_callback(lambda sql: _exit() if sql.strip().upper() == "COMMIT" else None)
            project.command(mutate, revision, "write")
        elif phase == "commit-after":
            project._commit_command(mutate, revision, "write")
            _exit()
        elif phase.startswith("manual-"):
            when = phase.rsplit("-", 1)[1]
            with patch.object(recovery, "_publish_checkpoint", _capture(recovery._publish_checkpoint, when)):
                recovery.checkpoint(project, target)
        else:
            when = phase.rsplit("-", 1)[1]
            def dest(args, kw):
                folder = args[1].parent.name
                if phase.startswith("auto-inner-"):
                    return folder.startswith(".studio-auto-stage-")
                return folder == recovery.AUTO_DIR
            with patch.object(recovery, "AUTO_INTERVAL", 0), patch.object(
                    recovery, "_publish_checkpoint", _capture(recovery._publish_checkpoint, when, dest)):
                project.command(mutate, revision, "write")
    elif phase.startswith("migration-"):
        when = phase.rsplit("-", 1)[1]
        with patch.object(schema, "add_identity", _capture(schema.add_identity, when)):
            recovery.upgrade(source, target)
    else:
        phase, when = phase.rsplit("-", 1)
        if phase == "asset-move":
            selected = lambda args, kw: args[1] == target / "assets"
            with patch.object(recovery.os, "rename", _capture(recovery.os.rename, when, selected)):
                recovery.recover(source / "assets", checkpoint, target)
        elif phase == "database-link":
            selected = lambda args, kw: args[1] == target / recovery.DB
            with patch.object(recovery, "publish", _capture(recovery.publish, when, selected)):
                recovery.recover(source / "assets", checkpoint, target)
    raise AssertionError(f"unreached fault boundary: {phase}")


class RecoveryFaultMatrix(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.counter = 0

    def fixture(self, legacy=False, revisions=1):
        self.counter += 1
        home = self.temp / str(self.counter)
        home.mkdir()
        root = home / "original"
        if legacy:
            root.mkdir()
            (root / "assets").mkdir()
            with contextlib.closing(sqlite3.connect(root / recovery.DB)) as db:
                db.executescript("""
                    CREATE TABLE meta(schema_version INTEGER NOT NULL, revision INTEGER NOT NULL, cursor INTEGER NOT NULL);
                    CREATE TABLE states(pos INTEGER PRIMARY KEY, graph TEXT NOT NULL);
                    CREATE TABLE assets(id TEXT PRIMARY KEY, label TEXT NOT NULL, width INTEGER NOT NULL,
                        height INTEGER NOT NULL, num INTEGER NOT NULL, den INTEGER NOT NULL, count INTEGER NOT NULL);
                    CREATE TABLE commands(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, request TEXT NOT NULL);
                    INSERT INTO meta VALUES(1,0,0);
                    INSERT INTO states VALUES(0,'{"clips":[]}');
                """)
        source = home / "test.rgbv"
        source.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 3) + bytes(range(9)))
        project = Project(root, create=not legacy)
        try:
            asset = project.import_rgbv(source)
            with patch.object(recovery, "AUTO_INTERVAL", 0):
                for revision in range(revisions):
                    project.command(dict(APPEND_FIELDS, asset=asset), revision, f"fixture-{revision}")
            saved = home / "manual.checkpoint"
            result = project.state()
            recovery.checkpoint(project, saved)
        finally:
            project.close()
        return root, home / "destination", saved, result, asset

    def child(self, phase, source, target, saved):
        completed = subprocess.run(
            [sys.executable, __file__, phase, str(source), str(target), str(saved)],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=10,
        )
        self.assertEqual(completed.returncode, EXIT, completed.stderr.decode(errors="replace"))

    def assert_revision(self, source, revision):
        opened = Project(source)
        try:
            self.assertEqual(opened.state()["revision"], revision)
            self.assertEqual(opened.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(opened.frame(2)[1], bytes(range(6, 9)))
        finally:
            opened.close()

    def test_wal_abort_before_and_after_commit(self):
        for phase, observed in (("commit-before", 1), ("commit-after", 2)):
            with self.subTest(phase=phase):
                root, target, saved, _, asset = self.fixture()
                identity_file = root / "assets" / (asset + ".rgbv")
                source_bytes = identity_file.read_bytes()
                self.child(phase, root, target, saved)
                self.assert_revision(root, observed)
                self.assertEqual(identity_file.read_bytes(), source_bytes)

    def test_real_sqlite_full_reports_original_error_and_rolls_back(self):
        root, _, _, before, _ = self.fixture()
        opened = Project(root)
        try:
            pages = opened.db.execute("PRAGMA page_count").fetchone()[0]
            self.assertEqual(opened.db.execute(f"PRAGMA max_page_count={pages}").fetchone()[0], pages)
            with self.assertRaises(sqlite3.OperationalError) as fault:
                with opened.tx():
                    opened.db.execute("UPDATE meta SET revision=999")
                    opened.db.execute("INSERT INTO commands VALUES ('full',999,zeroblob(4194304))")
            self.assertEqual(fault.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
            self.assertFalse(opened.db.in_transaction)
            self.assertEqual(opened.state(), before)
            self.assertEqual(opened.db.execute("SELECT id FROM commands WHERE id='full'").fetchall(), [])
        finally:
            opened.close()
        self.assert_revision(root, 1)

    def test_process_exit_on_both_sides_of_manual_durable_link(self):
        for phase, exists in (("manual-before", False), ("manual-after", True)):
            with self.subTest(phase=phase):
                root, target, prior, _, _ = self.fixture()
                old_digest = prior.read_bytes()
                self.child(phase, root, target, prior)
                self.assertEqual(target.exists(), exists)
                self.assertEqual(prior.read_bytes(), old_digest)
                self.assertTrue(list(target.parent.glob(".studio-backup-*")))
                self.assert_revision(root, 1)
                if exists:
                    with contextlib.closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
                        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                        self.assertEqual(db.execute("SELECT revision FROM meta").fetchone(), (1,))
                opened = Project(root)
                try:
                    if exists:
                        with self.assertRaises(FileExistsError):
                            recovery.checkpoint(opened, target)
                    else:
                        self.assertEqual(recovery.checkpoint(opened, target)["revision"], 1)
                finally:
                    opened.close()
                self.assertEqual(prior.read_bytes(), old_digest)

    def test_auto_rotation_repairs_abandoned_work_without_discarding_last_good_copy(self):
        for phase, expected in (("auto-inner-before", [3, 2, 1]), ("auto-before", [3, 2, 1]),
                                ("auto-after", [4, 3, 2, 1])):
            with self.subTest(phase=phase):
                root, target, prior, _, _ = self.fixture(revisions=3)
                original = {x["revision"]: Path(x["path"]).read_bytes()
                            for x in recovery.auto_checkpoints(root)}
                self.child(phase, root, target, prior)
                rows = recovery.auto_checkpoints(root)
                self.assertEqual([x["revision"] for x in rows], expected)
                for row in rows:
                    if row["revision"] in original:
                        self.assertEqual(Path(row["path"]).read_bytes(), original[row["revision"]])
                auto_dir = root / recovery.AUTO_DIR
                self.assertTrue(list(auto_dir.glob(".studio-auto-stage-*")))
                if phase == "auto-inner-before":
                    self.assertTrue(list(auto_dir.glob(".studio-auto-stage-*/.studio-backup-*/project.sqlite3")))
                self.assert_revision(root, 4)
                opened = Project(root)
                try:
                    with patch.object(recovery, "AUTO_INTERVAL", 0):
                        recovery.auto_checkpoint(opened, 4)
                finally:
                    opened.close()
                self.assertEqual([x["revision"] for x in recovery.auto_checkpoints(root)], [4, 3, 2])
                self.assertFalse(list((root / recovery.AUTO_DIR).glob(".studio-auto-stage-*")))

    def test_auto_staging_cleanup_keeps_unknown_nested_files(self):
        root, _, _, _, _ = self.fixture()
        unknown = root / recovery.AUTO_DIR / ".studio-auto-stage-original" / ".studio-backup-original"
        unknown.mkdir(parents=True)
        (unknown / "not-studio").write_bytes(b"keep this evidence")
        project = Project(root)
        try:
            with patch.object(recovery, "AUTO_INTERVAL", 0):
                recovery.auto_checkpoint(project, 1)
        finally:
            project.close()
        self.assertEqual((unknown / "not-studio").read_bytes(), b"keep this evidence")

    def test_rotation_enospc_is_bounded_and_later_repairs_retention(self):
        root, _, _, _, asset = self.fixture(revisions=3)
        real_prune = recovery._prune
        project = Project(root)
        try:
            def fault(directory, rows):
                if len(rows) > recovery.AUTO_KEEP:
                    raise OSError(errno.ENOSPC, "injected rotation failure")
                real_prune(directory, rows)

            with patch.object(recovery, "AUTO_INTERVAL", 0):
                with patch.object(recovery, "_prune", fault):
                    for rev in (3, 4):
                        with self.assertLogs("studio_recovery", level="WARNING"):
                            receipt = project.command(dict(APPEND_FIELDS, asset=asset), rev, f"full-{rev}")
                        self.assertEqual(receipt["revision"], rev + 1)
                        self.assertEqual([x["revision"] for x in recovery.auto_checkpoints(root)], [4, 3, 2, 1])
                recovery.auto_checkpoint(project, 5)
            self.assertEqual(project.state()["revision"], 5)
            self.assertEqual([x["revision"] for x in recovery.auto_checkpoints(root)], [5, 4, 3])
        finally:
            project.close()

    def test_manual_full_disk_at_copy_and_durable_link_fences(self):
        for module, name in ((recovery.os, "fsync"), (recovery.os, "link"), (recovery, "sync_dir")):
            with self.subTest(stage=name):
                root, target, prior, _, _ = self.fixture()
                prior_bytes = prior.read_bytes()
                project = Project(root)
                try:
                    with patch.object(module, name, side_effect=OSError(errno.ENOSPC, "injected")):
                        with self.assertRaises(OSError) as exc:
                            recovery.checkpoint(project, target)
                    self.assertEqual(exc.exception.errno, errno.ENOSPC)
                finally:
                    project.close()
                self.assertFalse(target.exists())
                self.assertFalse(list(target.parent.glob(".studio-backup-*")))
                self.assertEqual(prior.read_bytes(), prior_bytes)
                self.assert_revision(root, 1)

    def test_migration_abort_leaves_exact_legacy_source_and_detectable_incomplete_target(self):
        for phase in ("migration-before", "migration-after"):
            with self.subTest(phase=phase):
                root, target, prior, _, _ = self.fixture(legacy=True)
                before = _tree(root)
                self.child(phase, root, target, prior)
                self.assertEqual(_tree(root), before)
                self.assertTrue(target.is_dir())
                self.assertFalse((target / recovery.DB).exists())
                with self.assertRaisesRegex(ValueError, "project database not found"):
                    Project(target)
                with self.assertRaisesRegex(ValueError, "already exists"):
                    recovery.upgrade(root, target)
                ready = target.with_name("second-destination")
                self.assertEqual(recovery.upgrade(root, ready)["schema_version"], 2)
                self.assertEqual(_tree(root), before)
                self.assert_revision(ready, 1)

    def test_recovery_exit_before_and_after_asset_move_and_final_db_link(self):
        for phase, complete in (("asset-move-before", False), ("asset-move-after", False),
                                ("database-link-before", False), ("database-link-after", True)):
            with self.subTest(phase=phase):
                root, target, prior, _, _ = self.fixture()
                before = _tree(root)
                self.child(phase, root, target, prior)
                self.assertEqual(_tree(root), before)
                self.assertTrue(target.is_dir())
                self.assertEqual((target / recovery.DB).exists(), complete)
                if complete:
                    self.assert_revision(target, 1)
                else:
                    with self.assertRaisesRegex(ValueError, "project database not found"):
                        Project(target)
                observed = _tree(target)
                with self.assertRaises(FileExistsError):
                    recovery.recover(root / "assets", prior, target)
                self.assertEqual(_tree(target), observed)
                retry = target.with_name("safe-new-name")
                recovery.recover(root / "assets", prior, retry)
                self.assert_revision(retry, 1)
                self.assertEqual(_tree(root), before)

    def test_injected_enospc_at_file_publication_fences_leaves_no_candidate(self):
        stages = (
            (Path, "mkdir"),
            (recovery, "_copy"),
            (schema, "write_marker"),
            (recovery.os, "rename"),
            (recovery, "publish"),
            (recovery, "sync_dir"),
        )
        for operation in (recovery.recover, recovery.upgrade):
            for module, name in stages:
                with self.subTest(operation=operation.__name__, stage=name):
                    is_upgrade = operation is recovery.upgrade
                    root, target, prior, _, _ = self.fixture(legacy=is_upgrade)
                    before = _tree(root)
                    argument = (root, target) if is_upgrade else (root / "assets", prior, target)
                    with patch.object(module, name, side_effect=OSError(errno.ENOSPC, "injected full disk")):
                        with self.assertRaises(OSError) as exc:
                            operation(*argument)
                    self.assertEqual(exc.exception.errno, errno.ENOSPC)
                    self.assertFalse(target.exists())
                    self.assertEqual(_tree(root), before)


if __name__ == "__main__":
    _child(sys.argv[1], *(Path(path) for path in sys.argv[2:]))
