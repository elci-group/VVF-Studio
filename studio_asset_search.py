"""Read-only, bounded keyset search over the Studio asset catalog."""
from functools import lru_cache
import contextlib
from pathlib import Path
import re
import sqlite3
import stat
import time
import unicodedata

import studio_schema

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_QUERY = 160
QUERY_SECONDS = 3
ASSET_ID = re.compile(r"[a-f0-9]{64}")
PIC = ("rgbv", "vvf", "offline", "unsafe")
AUDIO = ("sidecar", "absent", "suspect")


def _check(condition, detail):
    if not condition:
        raise ValueError(detail)


def _fold(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _stat(path):
    try:
        return path.lstat(), False
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, True



def validate_asset_filters(*, query="", representation=None, audio=None, width=None, height=None):
    """Report invalid filters before querying or saving a collection."""
    _check(isinstance(query, str) and len(query) <= MAX_QUERY, "asset query exceeds 160 characters")
    _check(representation is None or representation in PIC, "unknown asset representation filter")
    _check(audio is None or audio in AUDIO, "unknown asset audio observation filter")
    for number in (width, height):
        _check(number is None or (type(number) is int and 1 <= number <= 2**32-1),
               "asset dimensions must be positive u32 pixels")

def asset_search(root, *, query="", representation=None, audio=None,
                 width=None, height=None, after=None, limit=DEFAULT_LIMIT):
    """Return no more than `limit` media records from a single SQLite snapshot.

    Picture and audio state describe paths and audio length, never media hashes.
    """
    validate_asset_filters(query=query, representation=representation, audio=audio, width=width, height=height)
    _check(type(limit) is int and 1 <= limit <= MAX_LIMIT, "asset search limit must be 1..200")
    _check(after is None or (isinstance(after, str) and ASSET_ID.fullmatch(after)),
           "asset cursor must be a lowercase 64-digit asset ID")
    root = Path(root).resolve(strict=True)
    database = root / "project.sqlite3"
    _check(database.is_file() and not database.is_symlink(), "project database not found or unsafe")
    assets = root / "assets"
    directory, directory_error = _stat(assets)
    needle = _fold(query.strip())
    hex_prefix = re.fullmatch(r"[a-f0-9]{1,64}", needle) is not None

    def label_match(identity, label):
        return bool(
            isinstance(identity, str) and hex_prefix and identity.startswith(needle)
            or isinstance(label, str) and needle in _fold(label)
        )

    @lru_cache(maxsize=256)
    def observe(identity, num, den, count):
        # A corrupt catalog row can never send the search outside the asset root.
        if not isinstance(identity, str) or not ASSET_ID.fullmatch(identity):
            return "unsafe", "suspect"
        if directory_error or (directory is not None and not stat.S_ISDIR(directory.st_mode)):
            return "unsafe", "suspect"
        if directory is None:
            return "offline", "absent"
        picture = "offline"
        # Mirror the Studio resolver's RGBV-first preference without decoding.
        for extension in ("rgbv", "vvf"):
            found, failed = _stat(assets / f"{identity}.{extension}")
            if failed or (found is not None and not stat.S_ISREG(found.st_mode)):
                picture = "unsafe"
                break
            if found is not None:
                picture = extension
                break
        sidecar, failed = _stat(assets / f"{identity}.pcm")
        if failed:
            return picture, "suspect"
        if sidecar is None:
            return picture, "absent"
        if (not stat.S_ISREG(sidecar.st_mode) or
                not all(type(v) is int and 0 < v <= 2**32-1 for v in (num, den, count))):
            return picture, "suspect"
        expected = (count * num * 48000 // den) * 4
        return picture, "sidecar" if expected > 0 and sidecar.st_size == expected else "suspect"

    def path_match(identity, num, den, count):
        picture, observation = observe(identity, num, den, count)
        return bool((representation is None or picture == representation) and
                    (audio is None or observation == audio))

    clauses = ["id > ?", "length(id) = 64", "id NOT GLOB '*[^0-9a-f]*'"]
    params = [after or ""]
    if width is not None:
        clauses.append("width = ?")
        params.append(width)
    if height is not None:
        clauses.append("height = ?")
        params.append(height)
    if needle:
        clauses.append("studio_label_match(id,substr(label,1,256))")
    if representation is not None or audio is not None:
        clauses.append("studio_path_match(id,num,den,count)")
    params.append(limit + 1)

    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.create_function("studio_label_match", 2, label_match, deterministic=True)
        db.create_function("studio_path_match", 4, path_match)
        db.execute("BEGIN")
        version, project_id = studio_schema.schema_identity(db)
        _check(studio_schema.read_marker(root) == project_id, "project identity marker mismatch")
        revision = db.execute("SELECT revision FROM meta").fetchone()[0]
        deadline = time.monotonic() + QUERY_SECONDS
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        try:
            rows = db.execute(
                "SELECT id,substr(label,1,256),width,height,num,den,count FROM assets WHERE "
                + " AND ".join(clauses) + " ORDER BY id LIMIT ?", params,
            ).fetchall()
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                raise ValueError("asset search exceeded its work budget; narrow the filters") from error
            raise

    found = []
    for identity, label, w, h, num, den, count in rows[:limit]:
        picture, observation = observe(identity, num, den, count)
        found.append({
            "id": identity, "label": label,
            "video": {"width": w, "height": h, "num": num, "den": den, "count": count},
            "representation": picture, "audio_observation": observation,
        })
    # The catalog revision is the edit-journal snapshot, not an import change token.
    return {"schema_version": version, "project_revision": revision, "assets": found,
            "next_after": found[-1]["id"] if len(rows) > limit else None}
