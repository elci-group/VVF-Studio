"""Small versioned project-local store of saved asset filter definitions."""
from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unicodedata
import uuid

import studio_schema
from studio import sync_dir
from studio_asset_search import validate_asset_filters

LEGACY_SCHEMA_VERSION = 1
SCHEMA_VERSION = 2
MAX_COLLECTIONS = 128
MAX_NAME = 64
DIRECTORY = ".studio-catalog"
DB_NAME = "collections.sqlite3"
IDENTIFIER = re.compile(r"[a-f0-9]{32}")
FILTER_KEYS = {"query", "representation", "audio", "width", "height"}
DDL = """
PRAGMA user_version=1;
CREATE TABLE meta (project_identity TEXT);
CREATE TABLE collection (
  id TEXT PRIMARY KEY NOT NULL,
  name TEXT NOT NULL,
  name_key TEXT NOT NULL UNIQUE,
  filters TEXT NOT NULL
);
"""


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _name(value):
    _require(isinstance(value, str) and len(value) <= MAX_NAME * 2, "Collection name is too long or invalid.")
    name = " ".join(part for part in unicodedata.normalize("NFKC", value).split(" ") if part)
    _require(0 < len(name) <= MAX_NAME and any(unicodedata.category(c)[0] in "LN" for c in name)
             and all(c in " '-_.&()" or unicodedata.category(c)[0] in "LNM" for c in name),
             "Use 1–64 letters, numbers, spaces or simple punctuation in a collection name.")
    return name, name.casefold()


def _filters(value):
    _require(isinstance(value, dict) and set(value) <= FILTER_KEYS, "Invalid saved filters.")
    validate_asset_filters(**value)
    return {k: (v.strip() if k == "query" else v) for k, v in value.items()
            if v is not None and (k != "query" or v.strip())}


def _id(value):
    _require(isinstance(value, str) and IDENTIFIER.fullmatch(value), "Invalid collection ID.")
    return value


def _metadata_root(root):
    root = Path(root).resolve(strict=True)
    project = root / "project.sqlite3"
    _require(project.is_file() and not project.is_symlink(), "Project database not found.")
    with closing(sqlite3.connect(project.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        _, identity = studio_schema.schema_identity(db)
    _require(studio_schema.read_marker(root) == identity, "Project identity marker mismatch.")
    return root, identity


def _folder(path, create=False):
    if create:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            sync_dir(path.parent)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    _require(stat.S_ISDIR(mode), "Saved collection directory is unsafe.")
    return path


def _database(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    _require(stat.S_ISREG(mode), "Saved collection database is unsafe.")
    return path


@contextmanager
def _write_lock(directory):
    fd = os.open(directory / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "rb") as file:
        _require(stat.S_ISREG(os.fstat(file.fileno()).st_mode), "Collection write lock is unsafe.")
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Saved collections are busy. Try again.") from error
        yield


def _initialize(directory, final, identity):
    with tempfile.TemporaryDirectory(dir=directory, prefix=".collection-init-") as work:
        scratch = Path(work) / DB_NAME
        with closing(sqlite3.connect(scratch)) as db:
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.executescript(DDL)
                db.execute("INSERT INTO meta VALUES(?)", (identity,))
            _require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)],
                     "Saved collection database failed its integrity check.")
        os.chmod(scratch, 0o600)
        with scratch.open("rb") as file:
            os.fsync(file.fileno())
        os.link(scratch, final)
        try:
            sync_dir(directory)
        except OSError:
            final.unlink()
            raise


@contextmanager
def _connection(path, identity, write=False):
    with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                                 uri=True, timeout=2, isolation_level=None)) as db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 32768)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL" if write else "PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            _require(version in {LEGACY_SCHEMA_VERSION, SCHEMA_VERSION},
                     "Unsupported saved collection schema.")
            _require(db.execute("SELECT project_identity FROM meta LIMIT 2").fetchall() == [(identity,)],
                     "Saved collections belong to a different project.")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                try:
                    db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise


def _listed(db):
    rows = db.execute("SELECT id,name,filters FROM collection ORDER BY name_key,id LIMIT ?",
                      (MAX_COLLECTIONS + 1,)).fetchall()
    _require(len(rows) <= MAX_COLLECTIONS, "Saved collection count exceeds the supported limit.")
    return [{"id": _id(identity), "name": _name(name)[0], "filters": _filters(json.loads(filters))}
            for identity, name, filters in rows]


def list_collections(root):
    root, identity = _metadata_root(root)
    directory = _folder(root / DIRECTORY)
    database = _database(directory / DB_NAME) if directory is not None else None
    if database is None:
        return []
    with _connection(database, identity) as db:
        return _listed(db)


def change_collection(root, command):
    _require(isinstance(command, dict), "Invalid saved collection command.")
    action = command.get("op")
    if action == "save":
        _require(set(command) == {"op", "name", "filters"}, "Invalid save collection command.")
        name, key = _name(command["name"])
        filters = json.dumps(_filters(command["filters"]), sort_keys=True, separators=(",", ":"))
        ident = uuid.uuid4().hex
    elif action == "rename":
        _require(set(command) == {"op", "id", "name"}, "Invalid rename collection command.")
        ident, (name, key) = _id(command["id"]), _name(command["name"])
    elif action == "remove":
        _require(set(command) == {"op", "id"}, "Invalid remove collection command.")
        ident = _id(command["id"])
    else:
        raise ValueError("Unknown saved collection command.")

    root, identity = _metadata_root(root)
    directory = _folder(root / DIRECTORY, create=action == "save")
    _require(directory is not None, "Saved collection no longer exists.")
    database = directory / DB_NAME
    with _write_lock(directory):
        if _database(database) is None:
            _require(action == "save", "Saved collection no longer exists.")
            _initialize(directory, database, identity)
        with _connection(database, identity, write=True) as db:
            try:
                if action == "save":
                    current = db.execute(
                        "SELECT COUNT(*) FROM (SELECT id FROM collection LIMIT ?)", (MAX_COLLECTIONS,)
                    ).fetchone()[0]
                    _require(current < MAX_COLLECTIONS, "Saved collection limit reached.")
                    db.execute("INSERT INTO collection VALUES(?,?,?,?)", (ident, name, key, filters))
                elif action == "rename":
                    changed = db.execute("UPDATE collection SET name=?, name_key=? WHERE id=?", (name, key, ident))
                    _require(changed.rowcount == 1, "Saved collection no longer exists.")
                else:
                    changed = db.execute("DELETE FROM collection WHERE id=?", (ident,))
                    _require(changed.rowcount == 1, "Saved collection no longer exists.")
            except sqlite3.IntegrityError as error:
                if action in {"save", "rename"} and db.execute(
                        "SELECT 1 FROM collection WHERE name_key=?", (key,)).fetchone():
                    raise ValueError("A saved collection with that name already exists.") from error
                raise
            return {"id": ident, "collections": _listed(db)}
