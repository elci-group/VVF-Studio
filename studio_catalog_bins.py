"""Manual Studio bins: durable references to existing verified media, never copies."""
import contextlib
from pathlib import Path
import sqlite3
import uuid

from studio import MAX_ASSET, Project
from studio_audio import MAX_BYTES as MAX_PCM, audio_path
from studio_asset_search import ASSET_ID, MAX_LIMIT
from studio_catalog_collections import (
    DB_NAME,
    DIRECTORY,
    IDENTIFIER,
    LEGACY_SCHEMA_VERSION,
    SCHEMA_VERSION,
    _connection,
    _database,
    _folder,
    _initialize,
    _metadata_root,
    _name,
    _require,
    _write_lock,
)

MAX_BINS = 128
MAX_BIN_MEMBERS = 1000
MAX_ALL_MEMBERS = 10_000


def _version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def _add_bin_schema(db):
    # Keep one SQLite transaction: don't use executescript, which commits first.
    if _version(db) == LEGACY_SCHEMA_VERSION:
        db.execute("""CREATE TABLE bin (
            id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE
        )""")
        db.execute("""CREATE TABLE bin_member (
            bin_id TEXT NOT NULL REFERENCES bin(id),
            asset_id TEXT NOT NULL,
            PRIMARY KEY (bin_id, asset_id)
        )""")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def _bin_id(value):
    _require(isinstance(value, str) and IDENTIFIER.fullmatch(value), "Invalid bin ID.")
    return value


def _asset_id(value):
    _require(isinstance(value, str) and ASSET_ID.fullmatch(value), "An exact lowercase Studio asset ID is required.")
    return value


def _bins(db):
    if _version(db) == LEGACY_SCHEMA_VERSION:
        return []
    rows = db.execute("""SELECT b.id,b.name,COUNT(m.asset_id) FROM bin b
        LEFT JOIN bin_member m ON b.id=m.bin_id
        GROUP BY b.id ORDER BY b.name_key,b.id LIMIT ?""", (MAX_BINS + 1,)).fetchall()
    _require(len(rows) <= MAX_BINS, "Manual bin count exceeds the supported limit.")
    return [{"id": _bin_id(ident), "name": _name(name)[0], "count": count} for ident, name, count in rows]


@contextlib.contextmanager
def _project_catalog(root):
    path = root / "project.sqlite3"
    _require(path.is_file() and not path.is_symlink(), "Project database not found.")
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


class _ReadOnlyAsset:
    """Reuse the edit host's canonical ID check without constructing a writer."""
    asset = Project.asset
    asset_path = Project.asset_path
    asset_matches = Project.asset_matches
    checked_path = Project.checked_path

    def __init__(self, root, db):
        self.assets = root / "assets"
        self.db = db


def _verify_asset(root, identity):
    with _project_catalog(root) as db:
        _require(db.execute("SELECT id FROM assets WHERE id=?", (identity,)).fetchone() is not None,
                 "Asset is not registered in this project.")
        reader = _ReadOnlyAsset(root, db)
        _require(reader.assets.is_dir() and not reader.assets.is_symlink(), "Project asset folder is unsafe.")
        picture = reader.asset_path(identity)
        _require(0 < picture.stat().st_size <= MAX_ASSET, "Picture exceeds the Studio import size limit.")
        pcm = audio_path(reader, identity)
        _require(pcm is None or 0 < pcm.stat().st_size <= MAX_PCM, "Audio exceeds the Studio import size limit.")
        reader.checked_path(identity)


def _observe_members(root, members):
    found = []
    with _project_catalog(root) as db:
        reader = _ReadOnlyAsset(root, db)
        for (identity,) in members:
            _asset_id(identity)
            row = db.execute("SELECT substr(label,1,256) FROM assets WHERE id=?", (identity,)).fetchone()
            status = "orphan"
            if row:
                status = "offline"
                try:
                    if reader.assets.is_dir() and not reader.assets.is_symlink():
                        reader.asset_path(identity)
                        status = "present"
                except (OSError, ValueError):
                    pass
            found.append({"asset_id": identity, "label": row[0] if row else None, "status": status})
    return found


def _locate(root):
    root, identity = _metadata_root(root)
    directory = _folder(root / DIRECTORY)
    database = _database(directory / DB_NAME) if directory is not None else None
    return root, identity, directory, database


def list_bins(root):
    _, identity, _, database = _locate(root)
    if database is None:
        return []
    with _connection(database, identity) as db:
        return _bins(db)


def bin_members(root, ident, *, after=None, limit=50):
    ident = _bin_id(ident)
    if after is not None:
        _asset_id(after)
    _require(type(limit) is int and 1 <= limit <= MAX_LIMIT, "Bin page limit must be 1..200.")
    root, identity, _, database = _locate(root)
    _require(database is not None, "Manual bin no longer exists.")
    with _connection(database, identity) as db:
        _require(_version(db) == SCHEMA_VERSION, "Manual bin no longer exists.")
        row = db.execute("SELECT name FROM bin WHERE id=?", (ident,)).fetchone()
        _require(row is not None, "Manual bin no longer exists.")
        rows = db.execute("""SELECT asset_id FROM bin_member
            WHERE bin_id=? AND asset_id>? ORDER BY asset_id LIMIT ?""",
            (ident, after or "", limit + 1)).fetchall()
    return {"id": ident, "name": _name(row[0])[0], "members": _observe_members(root, rows[:limit]),
            "next_after": rows[limit - 1][0] if len(rows) > limit else None}


def change_bin(root, command):
    _require(isinstance(command, dict), "Invalid manual bin command.")
    action = command.get("op")
    _require(isinstance(action, str), "Unknown manual bin command.")
    if action == "create":
        _require(set(command) == {"op", "name"}, "Invalid create bin command.")
        name, key = _name(command["name"])
        ident = uuid.uuid4().hex
    elif action in {"add", "remove"}:
        _require(set(command) == {"op", "id", "asset_id"}, "Invalid bin membership command.")
        ident, media_id = _bin_id(command["id"]), _asset_id(command["asset_id"])
    else:
        raise ValueError("Unknown manual bin command.")

    root, identity, directory, database = _locate(root)
    if action == "add":
        _require(database is not None, "Manual bin no longer exists.")
        with _connection(database, identity) as db:
            _require(_version(db) == SCHEMA_VERSION and
                     db.execute("SELECT 1 FROM bin WHERE id=?", (ident,)).fetchone(),
                     "Manual bin no longer exists.")
        # Verify the source bytes without making the catalogue lock wait on I/O.
        _verify_asset(root, media_id)
    if directory is None and action == "create":
        directory = _folder(root / DIRECTORY, create=True)
    _require(directory is not None, "Manual bin no longer exists.")
    database = directory / DB_NAME
    with _write_lock(directory):
        if _database(database) is None:
            _require(action == "create", "Manual bin no longer exists.")
            _initialize(directory, database, identity)
        with _connection(database, identity, write=True) as db:
            if action == "create":
                _add_bin_schema(db)
                current = db.execute("SELECT COUNT(*) FROM (SELECT id FROM bin LIMIT ?)", (MAX_BINS,)).fetchone()[0]
                _require(current < MAX_BINS, "Manual bin limit reached.")
                _require(not db.execute("SELECT 1 FROM bin WHERE name_key=?", (key,)).fetchone(),
                         "A manual bin with that name already exists.")
                db.execute("INSERT INTO bin VALUES(?,?,?)", (ident, name, key))
                changed = True
            else:
                _require(_version(db) == SCHEMA_VERSION and
                         db.execute("SELECT 1 FROM bin WHERE id=?", (ident,)).fetchone(),
                         "Manual bin no longer exists.")
                if action == "add":
                    present = db.execute("SELECT 1 FROM bin_member WHERE bin_id=? AND asset_id=?",
                                         (ident, media_id)).fetchone()
                    changed = present is None
                    if changed:
                        cap = db.execute("""SELECT COUNT(*) FROM (
                            SELECT asset_id FROM bin_member WHERE bin_id=? LIMIT ?
                        )""", (ident, MAX_BIN_MEMBERS)).fetchone()[0]
                        total = db.execute("""SELECT COUNT(*) FROM (
                            SELECT asset_id FROM bin_member LIMIT ?
                        )""", (MAX_ALL_MEMBERS,)).fetchone()[0]
                        _require(cap < MAX_BIN_MEMBERS and total < MAX_ALL_MEMBERS,
                                 "Manual bin membership limit reached.")
                        db.execute("INSERT INTO bin_member VALUES(?,?)", (ident, media_id))
                else:
                    # Removing an orphan, missing file or already removed ID is safe.
                    changed = db.execute("DELETE FROM bin_member WHERE bin_id=? AND asset_id=?",
                                         (ident, media_id)).rowcount == 1
            return {"id": ident, "changed": changed, "bins": _bins(db)}
