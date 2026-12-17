"""Local durable delivery worker with revision-pinned exports and publication recovery."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import uuid

from studio import Codec, Project, StudioError, bounded_json, digest, publish, require, sync_dir
from studio_delivery import export_master, export_mp4

FORMATS = {"mp4": ".mp4", "master": ".zip"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
JOB_ID = re.compile(r"[a-f0-9]{32}")


def directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    require(path.is_dir() and not path.is_symlink(), "unsafe delivery directory")
    return path


class DeliveryQueue:
    def __init__(self, project):
        self.project = project
        self.root = directory(project.root / ".delivery-queue")
        self.output = directory(project.root / "deliveries")
        db_path = self.root / "jobs.sqlite3"
        require(not db_path.is_symlink(), "unsafe delivery database")
        self.db = sqlite3.connect(db_path, isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs(
            sequence INTEGER PRIMARY KEY,
            id TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            format TEXT NOT NULL,
            snapshot TEXT NOT NULL,
            revision INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('queued','running','staged','done','failed','cancelled')),
            attempts INTEGER NOT NULL DEFAULT 0,
            receipt TEXT,
            error TEXT
        )""")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def _row(self, job):
        require(isinstance(job, str) and JOB_ID.fullmatch(job), "invalid delivery job ID")
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        require(row is not None, "delivery job not found")
        return row

    def get(self, job):
        item = dict(self._row(job))
        item.pop("snapshot")
        item.pop("sequence")
        if item["receipt"] is not None:
            item["receipt"] = json.loads(item["receipt"])
        return item

    def list(self):
        return [self.get(row["id"]) for row in
                self.db.execute("SELECT id FROM jobs ORDER BY sequence").fetchall()]

    @staticmethod
    def _name(name, format):
        require(format in FORMATS and isinstance(name, str) and NAME.fullmatch(name)
                and name.endswith(FORMATS[format]), "invalid delivery name or format")
        return name

    def enqueue(self, name, format):
        name = self._name(name, format)
        require(not os.path.lexists(self.output / name), "delivery target already exists")
        snap = self.project.state()
        fmt, _ = self.project.validate(snap["graph"])
        require(fmt is not None, "empty timeline")
        job = uuid.uuid4().hex
        try:
            self.db.execute("INSERT INTO jobs(id,name,format,snapshot,revision,state) VALUES(?,?,?,?,?,'queued')",
                            (job, name, format, bounded_json(snap), snap["revision"]))
        except sqlite3.IntegrityError as exc:
            raise StudioError("delivery name already reserved") from exc
        return self.get(job)

    def cancel(self, job):
        self._row(job)
        changed = self.db.execute("UPDATE jobs SET state='cancelled' WHERE id=? AND state='queued'", (job,))
        require(changed.rowcount == 1, "only queued delivery jobs can be cancelled")
        return self.get(job)

    def retry(self, job):
        self._row(job)
        changed = self.db.execute(
            "UPDATE jobs SET state='queued',receipt=NULL,error=NULL WHERE id=? AND state='failed'", (job,))
        require(changed.rowcount == 1, "only failed delivery jobs can be retried")
        return self.get(job)

    @contextmanager
    def _worker(self):
        fd = os.open(self.root / "worker.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StudioError("another delivery worker is active") from exc
            yield
        finally:
            os.close(fd)

    def _claim(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT * FROM jobs WHERE state IN ('queued','running','staged') "
                "ORDER BY CASE state WHEN 'staged' THEN 0 WHEN 'running' THEN 1 ELSE 2 END, sequence LIMIT 1"
            ).fetchone()
            if row and row["state"] != "staged":
                self.db.execute("UPDATE jobs SET state='running',attempts=attempts+1 WHERE id=?", (row["id"],))
            self.db.execute("COMMIT")
            return row
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _work(self, row):
        require(JOB_ID.fullmatch(row["id"]), "invalid staged delivery ID")
        return self.root / row["id"]

    def _render(self, row, codec, work, stage):
        require(not work.is_symlink(), "unsafe delivery stage")
        if work.exists():
            shutil.rmtree(work)
        directory(work)
        sync_dir(self.root)
        snap = json.loads(row["snapshot"])
        require(snap["revision"] == row["revision"], "delivery snapshot revision mismatch")
        if row["format"] == "mp4":
            receipt = export_mp4(self.project, stage, snapshot=snap)
        else:
            receipt = export_master(self.project, codec or Codec(self.project.vvf), stage, snapshot=snap)
        require(receipt["revision"] == row["revision"], "delivery rendered the wrong revision")
        require(receipt["output_sha256"] == digest(stage), "staged delivery hash mismatch")
        self.db.execute("UPDATE jobs SET state='staged',receipt=? WHERE id=?",
                        (bounded_json(receipt), row["id"]))

    def _complete(self, row, stage, output):
        require(not stage.parent.is_symlink() and stage.is_file() and not stage.is_symlink(),
                "verified delivery stage missing or unsafe")
        receipt = json.loads(row["receipt"])
        require(stage.stat().st_size == receipt["bytes"] and digest(stage) == receipt["output_sha256"],
                "verified delivery stage changed")
        if not os.path.lexists(output):
            publish(stage, output)
        require(not output.is_symlink() and output.is_file()
                and os.path.samestat(stage.stat(), output.stat()),
                "delivery target already exists")
        sync_dir(self.output)
        self.db.execute("UPDATE jobs SET state='done',error=NULL WHERE id=?", (row["id"],))

    def run_next(self, codec=None):
        with self._worker():
            row = self._claim()
            if row is None:
                return None
            work = self._work(row)
            target = self.output / self._name(row["name"], row["format"])
            stage = work / ("verified" + FORMATS[row["format"]])
            try:
                if row["state"] != "staged":
                    require(not os.path.lexists(target), "delivery target already exists")
                    self._render(row, codec, work, stage)
                    row = self._row(row["id"])
                self._complete(row, stage, target)
            except (OSError, StudioError, ValueError, sqlite3.Error) as exc:
                # A staged export may already be linked but not yet committed.
                # Preserve it for recovery on transient filesystem/database errors.
                if (isinstance(exc, (OSError, sqlite3.Error))
                        and self._row(row["id"])["state"] == "staged"):
                    raise
                self.db.execute("UPDATE jobs SET state='failed',error=? WHERE id=?",
                                (str(exc)[:500], row["id"]))
                return self.get(row["id"])
            try:
                shutil.rmtree(work)
            except OSError:
                # The durable receipt and complete output do not depend on cleanup.
                pass
            return self.get(row["id"])


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("--vvf")
    sub = cli.add_subparsers(dest="command", required=True)
    enqueue = sub.add_parser("enqueue")
    enqueue.add_argument("format", choices=FORMATS)
    enqueue.add_argument("filename")
    for action in ("cancel", "retry", "show"):
        sub.add_parser(action).add_argument("job")
    sub.add_parser("list")
    sub.add_parser("run-next")
    args = cli.parse_args(argv)
    project = None
    try:
        project = Project(args.project, vvf=args.vvf)
        with DeliveryQueue(project) as q:
            if args.command == "enqueue":
                result = q.enqueue(args.filename, args.format)
            elif args.command == "show":
                result = q.get(args.job)
            elif args.command in ("cancel", "retry"):
                result = getattr(q, args.command)(args.job)
            elif args.command == "list":
                result = q.list()
            else:
                result = q.run_next()
        print(json.dumps(result, sort_keys=True))
        return int(isinstance(result, dict) and result["state"] == "failed")
    except (StudioError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if project is not None:
            project.close()


if __name__ == "__main__":
    sys.exit(main())
