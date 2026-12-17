"""Explicit Studio revision checkpoints and recovery into a new project."""
import contextlib
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time

from studio import copy_bounded, flush_file, publish, require, sync_dir
from studio_audio import MAX_BYTES as MAX_PCM

DB = "project.sqlite3"
MAX_CHECKPOINT = 512 * 1024**2


def _check(db):
    require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "checkpoint database integrity check failed")
    require(db.execute("SELECT schema_version FROM meta").fetchall() == [(1,)], "unsupported checkpoint schema")
    return db.execute("SELECT revision FROM meta").fetchone()[0]


def _publish_checkpoint(staging, target):
    # A failed directory sync must not leave an apparently successful backup.
    os.link(staging, target)
    try:
        sync_dir(target.parent)
    except OSError:
        target.unlink()
        raise


def checkpoint(project, target):
    """Save committed database state, including history, without copying media."""
    target = Path(target).absolute()
    require(not project.db.in_transaction, "checkpoint requires a committed transaction")
    deadline = time.monotonic() + 30

    def progress(_status, _remaining, total):
        require(time.monotonic() < deadline, "checkpoint timed out")
        require(total * page_size <= MAX_CHECKPOINT, "checkpoint exceeds size limit")

    # SQLite's online backup includes the committed WAL, unlike a raw file copy.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".studio-backup-") as work:
        staging = Path(work) / DB
        with contextlib.closing(sqlite3.connect(staging, timeout=1)) as copied:
            page_size = project.db.execute("PRAGMA page_size").fetchone()[0]
            project.db.backup(copied, pages=128, progress=progress, sleep=0.01)
            copied.execute("PRAGMA journal_mode=DELETE")
            revision = _check(copied)
        os.chmod(staging, 0o600)
        with staging.open("rb") as file:
            os.fsync(file.fileno())
        _publish_checkpoint(staging, target)
    return {"revision": revision, "path": str(target), "media_included": False}


def _copy(path, target, cap=None):
    # Reject symlinks, pipes, devices and sparse reads above existing asset bounds.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source, target.open("xb") as dest:
        require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), "unsafe recovery source")
        if cap is None:
            copy_bounded(source, dest)
        else:
            copy_bounded(source, dest, cap=cap)
        flush_file(dest)


def recover(media, checkpoint_path, target):
    """Restore a checkpoint using immutable assets; never replace the source."""
    from studio import Project

    media = Path(media).absolute()
    target = Path(target).absolute()
    require(media.is_dir() and not media.is_symlink(), "invalid recovery media directory")
    require(not target.resolve().is_relative_to(media.resolve()), "recovery target cannot be inside source media")
    # Exclusive directory ownership. Until the database is published last, the
    # target cannot be opened as a project, including after a hard interruption.
    target.mkdir(mode=0o700, exist_ok=False)
    published = False
    try:
        with tempfile.TemporaryDirectory(dir=target, prefix=".studio-restore-") as work:
            staging = Path(work)
            snapshot = staging / DB
            _copy(Path(checkpoint_path).absolute(), snapshot, MAX_CHECKPOINT)
            with contextlib.closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                revision = _check(db)
            result = Project(staging)
            try:
                assets = result.list_assets()
                for row in assets:
                    identity = row["id"]
                    result.asset(identity)
                    picture = media / (identity + ".rgbv")
                    if not picture.exists() and not picture.is_symlink():
                        picture = media / (identity + ".vvf")
                    _copy(picture, result.assets / picture.name)
                    pcm = media / (identity + ".pcm")
                    if pcm.exists() or pcm.is_symlink():
                        _copy(pcm, result.assets / pcm.name, MAX_PCM)
                    result.checked_path(identity)
                # No edits were made by restoration; normalize the recovered
                # database to a self-contained file before publication.
                result.db.execute("PRAGMA journal_mode=DELETE")
            finally:
                result.close()
            sync_dir(staging / "assets")
            os.rename(staging / "assets", target / "assets")
            with snapshot.open("rb") as file:
                os.fsync(file.fileno())
            publish(snapshot, target / DB)
        sync_dir(target.parent)
        published = True
    finally:
        if not published:
            shutil.rmtree(target)
    return {"revision": revision, "path": str(target), "assets": len(assets)}
