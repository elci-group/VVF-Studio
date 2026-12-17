"""Explicit Studio revision checkpoints and recovery into a new project."""
import contextlib
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time

from studio import copy_bounded, flush_file, publish, require, sync_dir
from studio_audio import MAX_BYTES as MAX_PCM

DB = "project.sqlite3"
MAX_CHECKPOINT = 512 * 1024**2
AUTO_BYTES = 32 * 1024**2
AUTO_SECONDS = 0.4
AUTO_INTERVAL = 60
AUTO_KEEP = 3
AUTO_DIR = ".studio-recovery"
_AUTO_FILE = re.compile(r"auto-([0-9]{20})[.]checkpoint")
_LOG = logging.getLogger(__name__)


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


def checkpoint(project, target, *, byte_limit=MAX_CHECKPOINT, time_limit=30):
    """Save committed database state, including history, without copying media."""
    target = Path(target).absolute()
    require(not project.db.in_transaction, "checkpoint requires a committed transaction")
    deadline = time.monotonic() + time_limit

    page_size = project.db.execute("PRAGMA page_size").fetchone()[0]
    pages = project.db.execute("PRAGMA page_count").fetchone()[0]
    require(pages * page_size <= byte_limit, "checkpoint exceeds size limit")

    def progress(_status, _remaining, total):
        require(time.monotonic() < deadline, "checkpoint timed out")
        require(total * page_size <= byte_limit, "checkpoint exceeds size limit")

    # SQLite's online backup includes the committed WAL, unlike a raw file copy.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".studio-backup-") as work:
        staging = Path(work) / DB
        with contextlib.closing(sqlite3.connect(staging, timeout=1)) as copied:
            project.db.backup(copied, pages=128, progress=progress, sleep=0.01)
            copied.execute("PRAGMA journal_mode=DELETE")
            copied.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            revision = _check(copied)
            require(time.monotonic() < deadline, "checkpoint timed out")
        os.chmod(staging, 0o600)
        with staging.open("rb") as file:
            os.fsync(file.fileno())
        _publish_checkpoint(staging, target)
    return {"revision": revision, "path": str(target), "media_included": False}



def _managed(directory):
    """Newest revision first; ignore all files outside the reserved naming scheme."""
    if not directory.exists() and not directory.is_symlink():
        return []
    require(stat.S_ISDIR(directory.lstat().st_mode), "automatic checkpoint path is unsafe")
    rows = []
    for path in directory.iterdir():
        name = _AUTO_FILE.fullmatch(path.name)
        if name:
            try:
                file = path.lstat()
            except FileNotFoundError:
                # A concurrent editor can prune an old file during listing.
                continue
            if stat.S_ISREG(file.st_mode):
                rows.append((int(name[1]), file.st_mtime, path))
    return sorted(rows, reverse=True)


def auto_checkpoints(root):
    """List metadata without opening even a missing or corrupted project database."""
    return [
        {"revision": revision, "path": str(path), "media_included": False}
        for revision, _, path in _managed(Path(root).absolute() / AUTO_DIR)
    ]


def _prune(directory, rows):
    expired = rows[AUTO_KEEP:]
    for _, _, path in expired:
        path.unlink()
    if expired:
        sync_dir(directory)


def auto_checkpoint(project, revision):
    """Best-effort safety copy; never change the outcome of an already committed edit."""
    # Do not keep probing disk after each edit in a long-lived editor session.
    now = time.monotonic()
    if now < getattr(project, "_auto_checkpoint_after", 0):
        return
    project._auto_checkpoint_after = now + min(5, AUTO_INTERVAL)
    try:
        # POSIX-only host feature; no opportunistic lockless fallback.
        import fcntl

        directory = project.root / AUTO_DIR
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            sync_dir(project.root)
        require(stat.S_ISDIR(directory.lstat().st_mode), "automatic checkpoint path is unsafe")
        fd = os.open(directory / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "rb") as lock:
            require(stat.S_ISREG(os.fstat(lock.fileno()).st_mode), "automatic checkpoint lock is unsafe")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            # Remove only recognised Studio staging artifacts, never arbitrary
            # contents placed inside a similarly named directory.
            for path in directory.glob(".studio-auto-stage-*"):
                if not stat.S_ISDIR(path.lstat().st_mode):
                    continue
                entries = sorted(path.iterdir())
                if all(
                    entry.name in {DB, DB + "-journal", DB + "-wal", DB + "-shm"}
                    and stat.S_ISREG(entry.lstat().st_mode)
                    for entry in entries
                ):
                    for entry in entries:
                        entry.unlink()
                    path.rmdir()
            previous = _managed(directory)
            # If earlier cleanup failed, don't publish another file until it works.
            _prune(directory, previous)
            if previous:
                latest, written, _ = previous[0]
                age = time.time() - written
                if latest >= revision or 0 <= age < AUTO_INTERVAL:
                    return
            with tempfile.TemporaryDirectory(dir=directory, prefix=".studio-auto-stage-") as work:
                staged = Path(work) / DB
                receipt = checkpoint(project, staged, byte_limit=AUTO_BYTES, time_limit=AUTO_SECONDS)
                name = "auto-{:020d}.checkpoint".format(receipt["revision"])
                _publish_checkpoint(staged, directory / name)
            _prune(directory, _managed(directory))
            project._auto_checkpoint_after = now + AUTO_INTERVAL
    except (ImportError, OSError, ValueError, sqlite3.Error) as error:
        # Warnings are separate from the editor/CLI success response.
        _LOG.warning("Automatic Studio checkpoint maintenance failed: %s", error)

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
