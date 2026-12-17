"""Versioned metadata and independent project-lineage marker."""
import os
from pathlib import Path
import re
import stat
import uuid

LEGACY = 1
CURRENT = 2
MARKER_GRAPH = 3  # Explicit experiment; normal project initialisation stays V2.
MARKER = "project.id"
_LINEAGE = re.compile(r"[a-f0-9]{32}")
IDENTITY_DDL = """CREATE TABLE project_identity (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), project_id TEXT NOT NULL
)"""


def schema_identity(db):
    versions = db.execute("SELECT schema_version FROM meta").fetchall()
    if versions == [(LEGACY,)]:
        return LEGACY, None
    if versions not in ([(CURRENT,)], [(MARKER_GRAPH,)]):
        raise ValueError("unsupported project schema")
    rows = db.execute("SELECT singleton,project_id FROM project_identity").fetchall()
    if (len(rows) != 1 or rows[0][0] != 1 or
            not isinstance(rows[0][1], str) or not _LINEAGE.fullmatch(rows[0][1])):
        raise ValueError("invalid project identity")
    return versions[0][0], rows[0][1]


def read_marker(root):
    path = Path(root) / MARKER
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("unsafe project identity marker")
        raw = file.read(34)
    if not re.fullmatch(rb"[a-f0-9]{32}\n", raw):
        raise ValueError("malformed project identity marker")
    return raw[:-1].decode("ascii")


def write_marker(root, identity):
    if not _LINEAGE.fullmatch(identity):
        raise ValueError("invalid project identity")
    fd = os.open(Path(root) / MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(identity.encode("ascii") + b"\n")
        file.flush()
        os.fsync(file.fileno())


def add_identity(db):
    """Update an exclusive staged V1 database in one transaction."""
    version, _ = schema_identity(db)
    if version != LEGACY:
        raise ValueError("only schema V1 projects can be upgraded")
    identity = uuid.uuid4().hex
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(IDENTITY_DDL)
        db.execute("INSERT INTO project_identity VALUES (1, ?)", (identity,))
        db.execute("UPDATE meta SET schema_version=?", (CURRENT,))
    return identity
