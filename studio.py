#!/usr/bin/env python3
"""P0 reference edit host. Video-only RGBV; real VVF operations require the CLI."""
from __future__ import annotations
import argparse
import contextlib
import http.client
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
import transport
import studio_schema

HEADER = struct.Struct("<4sIIIII")
MAX_ASSET = 2 * 1024**3
MAX_FRAME = 32 * 1024**2
MAX_CLIPS = 10000
MAX_GRAPH_BYTES = 4 * 1024**2
HISTORY_BYTES = 128 * 1024**2
CHUNK = 1024**2
MAX_U32 = 2**32 - 1
HASH = re.compile(r"[0-9a-f]{64}\Z")


class StudioError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise StudioError(reason)


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    num: int
    den: int
    count: int

    @property
    def frame_bytes(self):
        return self.width * self.height * 3

    def format(self):
        return (self.width, self.height, self.num, self.den)

    def header(self):
        return HEADER.pack(b"RGBV", self.width, self.height, self.num, self.den, self.count)

    def validate(self, materialized=True):
        require(all(type(x) is int and 0 < x <= MAX_U32 for x in
                    (self.width, self.height, self.num, self.den, self.count)), "invalid RGBV header")
        require(self.frame_bytes <= MAX_FRAME, "frame exceeds reference host cap")
        if materialized:
            require(HEADER.size + self.frame_bytes * self.count <= MAX_ASSET, "asset exceeds reference host cap")
        return self


def inspect_file(path):
    with open(path, "rb") as source:
        raw = source.read(HEADER.size)
        require(len(raw) == HEADER.size, "truncated RGBV header")
        magic, *values = HEADER.unpack(raw)
        require(magic == b"RGBV", "not RGBV")
        video = Video(*values).validate()
        require(os.fstat(source.fileno()).st_size == HEADER.size + video.frame_bytes * video.count,
                "RGBV byte length does not match header")
    return video


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def copy_bounded(source, target, cap=MAX_ASSET):
    count = 0
    while block := source.read(CHUNK):
        count += len(block)
        require(count <= cap, "copy exceeded byte limit")
        target.write(block)
    return count


def flush_file(file):
    file.flush()
    os.fsync(file.fileno())


def sync_dir(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish(temp, target):
    # Atomic no-replace publication on same filesystem. No unsafe overwrite fallback.
    os.link(temp, target)
    sync_dir(Path(target).parent)


def bounded_json(value):
    s = json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
    require(len(s.encode()) <= MAX_GRAPH_BYTES, "graph exceeds budget")
    return s


def index(value, label):
    require(type(value) is int and 0 <= value <= MAX_U32, f"invalid {label}")
    return value


def _seed_project_db(path, *, marker_schema=False):
    """Build and close a complete empty database in private staging."""
    with contextlib.closing(sqlite3.connect(path, isolation_level=None, timeout=5)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(f"""
            BEGIN IMMEDIATE;
            CREATE TABLE meta(schema_version INTEGER NOT NULL, revision INTEGER NOT NULL, cursor INTEGER NOT NULL);
            CREATE TABLE states(pos INTEGER PRIMARY KEY, graph TEXT NOT NULL);
            CREATE TABLE assets(id TEXT PRIMARY KEY, label TEXT NOT NULL, width INTEGER NOT NULL,
                height INTEGER NOT NULL, num INTEGER NOT NULL, den INTEGER NOT NULL, count INTEGER NOT NULL);
            CREATE TABLE commands(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, request TEXT NOT NULL);
            {studio_schema.IDENTITY_DDL};
            INSERT INTO project_identity VALUES(1,lower(hex(randomblob(16))));
            INSERT INTO meta VALUES({studio_schema.MARKER_GRAPH if marker_schema else studio_schema.CURRENT},0,0);
            INSERT INTO states VALUES(0,'{{"clips":[]}}');
            COMMIT;
        """)
        _, identity = studio_schema.schema_identity(db)
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "new project integrity check failed")
        db.execute("PRAGMA journal_mode=WAL")
    return identity


def _path_identity(path):
    st = path.lstat()
    return st.st_dev, st.st_ino


def _remove_owned(path, identity, directory=False):
    """An incomplete initialization may release its own path, not user content."""
    with contextlib.suppress(OSError):
        if _path_identity(path) == identity:
            (path.rmdir if directory else path.unlink)()


def _clean_init_stage(stage):
    known = {"project.sqlite3", "project.sqlite3-journal", "project.sqlite3-wal",
             "project.sqlite3-shm", studio_schema.MARKER}
    # Staging is private, but still never remove unknown files or recurse.
    with contextlib.suppress(OSError):
        for path in stage.iterdir():
            if path.name in known and stat.S_ISREG(path.lstat().st_mode):
                path.unlink()
        stage.rmdir()


def _initialize_project(root, *, marker_schema=False):
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    root_identity = _path_identity(root)
    stage = None
    owned = []
    committed = False
    try:
        stage = Path(tempfile.mkdtemp(prefix=".studio-init-", dir=root))
        staged_db = stage / "project.sqlite3"
        identity = (_seed_project_db(staged_db, marker_schema=True) if marker_schema
                    else _seed_project_db(staged_db))
        studio_schema.write_marker(stage, identity)
        with staged_db.open("rb") as db_file:
            os.fsync(db_file.fileno())
        assets = root / "assets"
        assets.mkdir(mode=0o700)
        owned.append((assets, _path_identity(assets), True))
        for name in (studio_schema.MARKER, "project.sqlite3"):
            private = stage / name
            destination = root / name
            inode = _path_identity(private)
            # A complete DB is the last public entry. No call overwrites a path.
            os.link(private, destination)
            owned.append((destination, inode, False))
        sync_dir(root)
        sync_dir(root.parent)
        committed = True
    finally:
        if stage is not None:
            _clean_init_stage(stage)
        if not committed:
            for path, inode, directory in reversed(owned):
                _remove_owned(path, inode, directory)
            _remove_owned(root, root_identity, True)


class Project:
    """SQLite transaction journal with monotonic revision and durable undo/redo states."""
    def __init__(self, root, create=False, vvf=None, *, marker_schema=False):
        given = Path(root)
        if create and given.is_symlink():
            raise FileExistsError("project directory already exists")
        self.root = given.resolve()
        self.vvf = vvf
        require(type(marker_schema) is bool and (not marker_schema or create),
                "native marker schema must be chosen at project creation")
        if create:
            if marker_schema:
                _initialize_project(self.root, marker_schema=True)
            else:
                _initialize_project(self.root)
        require(self.root.is_dir(), "project directory not found")
        path = self.root / "project.sqlite3"
        require(path.is_file(), "project database not found")
        self.assets = self.root / "assets"
        self.assets.mkdir(mode=0o700, exist_ok=True)
        require(not self.assets.is_symlink(), "asset directory must not be a symlink")
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.schema_version, self.project_id = studio_schema.schema_identity(self.db)
            require(studio_schema.read_marker(self.root) == self.project_id, "project identity marker mismatch")
            self.validate(self.state()["graph"])
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            # SQLITE_FULL and certain I/O errors can roll SQLite back itself.
            # Do not mask the original fault with a second rollback error.
            if self.db.in_transaction:
                with contextlib.suppress(sqlite3.Error):
                    self.db.execute("ROLLBACK")
            raise

    def state(self):
        # A concurrent edit can replace the same history slot after undo.
        # Read revision, cursor and graph from one SQLite snapshot.
        row = self.db.execute(
            "SELECT meta.revision, meta.cursor, states.graph "
            "FROM meta LEFT JOIN states ON states.pos=meta.cursor"
        ).fetchone()
        require(row is not None and row[2] is not None, "missing graph revision")
        rev, cur, graph = row
        return {"revision": rev, "cursor": cur, "graph": json.loads(graph)}

    def list_assets(self):
        return [{"id": r[0], "label": r[1], "video": Video(*r[2:]).__dict__}
                for r in self.db.execute("SELECT * FROM assets ORDER BY id")]

    def asset(self, identity):
        require(isinstance(identity, str) and HASH.fullmatch(identity), "invalid asset identity")
        row = self.db.execute("SELECT width,height,num,den,count FROM assets WHERE id=?", (identity,)).fetchone()
        require(row is not None, "asset not in project")
        return Video(*row).validate(materialized=False)

    def asset_path(self, identity):
        self.asset(identity)
        p = self.assets / (identity + ".rgbv")
        if not p.exists() and not p.is_symlink():
            p = self.assets / (identity + ".vvf")
        require(p.is_file() and not p.is_symlink(), "asset missing or unsafe")
        return p

    def import_rgbv(self, path, label=None, *, pcm_path=None):
        # Copy first, then validate and identify exact staged bytes.
        path = Path(path)
        require(path.is_file(), "source is not a file")
        with tempfile.NamedTemporaryFile(dir=self.assets, prefix=".import-", delete=False) as dest:
            temp = Path(dest.name)
            try:
                with path.open("rb") as source:
                    copy_bounded(source, dest)
                flush_file(dest)
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
        try:
            video = inspect_file(temp)
            from studio_audio import audio_identity, publish_audio
            identity = audio_identity(temp, pcm_path)
            picture_digest = digest(temp)
            target = self.assets / (identity + ".rgbv")
            with self.tx():
                try:
                    publish(temp, target)
                except FileExistsError:
                    require(not target.is_symlink() and digest(target) == picture_digest,
                            "existing asset identity mismatch")
                if pcm_path is not None:
                    publish_audio(self, identity, pcm_path)
                self.db.execute("INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?,?,?)",
                                (identity, (label or path.name)[:256], *video.format(), video.count))
                require(self.asset_matches(identity, target), "staged asset failed integrity check")
            return identity
        finally:
            temp.unlink(missing_ok=True)

    def validate(self, graph):
        supported = ({"clips"}, {"clips", "layers"})
        if self.schema_version == studio_schema.MARKER_GRAPH:
            supported += ({"clips", "markers"}, {"clips", "layers", "markers"})
        require(isinstance(graph, dict) and set(graph) in supported, "invalid graph")
        clips = graph["clips"]
        require(isinstance(clips, list) and len(clips) <= MAX_CLIPS, "clip quota")
        fmt = None
        count = 0
        for clip in clips:
            require(isinstance(clip, dict) and set(clip) == {"asset", "in", "out"}, "invalid clip")
            video = self.asset(clip["asset"])
            start, end = index(clip["in"], "in"), index(clip["out"], "out")
            require(start < end <= video.count, "clip range outside source")
            if fmt is None:
                fmt = video.format()
            require(fmt == video.format(), "mixed dimensions or timebases require explicit normalization")
            count += end - start
        layers = graph.get("layers", [])
        require(isinstance(layers, list) and len(clips) + len(layers) <= MAX_CLIPS, "clip quota")
        by_track = {}
        for c in layers:
            require(isinstance(c, dict) and set(c) == {"asset", "in", "out", "track", "at"}, "invalid layer clip")
            track, at = index(c["track"], "track"), index(c["at"], "timeline position")
            require(1 <= track <= 31, "track outside 1..31")
            video = self.asset(c["asset"])
            start, end = index(c["in"], "in"), index(c["out"], "out")
            require(start < end <= video.count, "clip range outside source")
            fmt = fmt or video.format()
            require(fmt == video.format(), "mixed dimensions or timebases require explicit normalization")
            stop = at + end - start
            count = max(count, stop)
            by_track.setdefault(track, []).append((at, stop))
        for spans in by_track.values():
            spans.sort()
            require(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), "overlap within same track")
        if fmt:
            Video(*fmt, count).validate(materialized=False)
        if "markers" in graph:
            from studio_marker_metadata import validate_markers
            try:
                validate_markers(graph["markers"], count)
            except ValueError as exc:
                raise StudioError(str(exc)) from exc
        return fmt, count

    @staticmethod
    def base_segment(clips, start, stop):
        """Take intersections at cumulative V1 coordinates without touching source bytes."""
        pos = 0
        result = []
        for c in clips:
            end = pos + c["out"] - c["in"]
            lo, hi = max(start, pos), min(stop, end)
            if lo < hi:
                result.append(dict(c, **{"in": c["in"] + lo - pos, "out": c["in"] + hi - pos}))
            pos = end
            if pos >= stop:
                break
        return result

    def source_frame(self, identity, tick):
        tick = index(tick, "source frame")
        video = self.asset(identity)
        require(tick < video.count, "frame outside source")
        path = self.checked_path(identity)
        if path.suffix == ".vvf":
            data, = self.native_samples(path, video, tick, tick + 1)
        else:
            with path.open("rb") as f:
                f.seek(HEADER.size + tick * video.frame_bytes)
                data = f.read(video.frame_bytes)
        require(len(data) == video.frame_bytes and self.asset_matches(identity, path), "incomplete or changed source frame")
        return video, data

    def command(self, command, expected, command_id):
        result = self._commit_command(command, expected, command_id)
        if not result["replayed"]:
            from studio_recovery import auto_checkpoint
            auto_checkpoint(self, result["revision"])
        return result

    def _commit_command(self, command, expected, command_id):
        require(isinstance(command_id, str) and 0 < len(command_id) <= 128, "invalid command id")
        index(expected, "expected revision")
        require(isinstance(command, dict) and isinstance(command.get("op"), str), "invalid command")
        request = bounded_json(command)
        with self.tx():
            prior = self.db.execute("SELECT revision,request FROM commands WHERE id=?", (command_id,)).fetchone()
            if prior:
                require(prior[1] == request, "command ID reused with changed payload")
                return {"revision": prior[0], "replayed": True}
            state = self.state()
            require(expected == state["revision"], "stale revision")
            cursor, graph = state["cursor"], state["graph"]
            clips = graph["clips"]
            op = command["op"]
            if op in {"undo", "redo"}:
                require(set(command) == {"op"}, "unexpected command fields")
                cursor += -1 if op == "undo" else 1
                historic = self.db.execute("SELECT graph FROM states WHERE pos=?", (cursor,)).fetchone()
                require(historic is not None, "no history in direction")
                if self.schema_version == studio_schema.MARKER_GRAPH:
                    self.validate(json.loads(historic[0]))
            else:
                if op == "append":
                    require(set(command) == {"op", "asset", "in", "out"}, "unexpected command fields")
                    clips.append({k: command[k] for k in ("asset", "in", "out")})
                elif op == "set-markers":
                    require(self.schema_version == studio_schema.MARKER_GRAPH,
                            "native markers require an explicitly created V3 project")
                    require(set(command) == {"op", "before_sha256", "markers"},
                            "unexpected native marker fields")
                    from studio_marker_metadata import marker_digest
                    previous = graph.get("markers", [])
                    require(command["before_sha256"] == marker_digest(previous), "stale full marker list")
                    require(command["markers"] != previous, "marker edit has no changes")
                    graph["markers"] = command["markers"]
                elif op == "conform-otio":
                    require(set(command) == {"op", "graph", "replace_existing", "source_sha256", "plan_sha256"},
                            "unexpected OTIO conform fields")
                    require(type(command["replace_existing"]) is bool, "invalid replacement choice")
                    require(command["replace_existing"] or not (clips or graph.get("layers")),
                            "the destination already has cuts; explicit replacement is required")
                    require(all(isinstance(command[k], str) and HASH.fullmatch(command[k])
                                for k in ("source_sha256", "plan_sha256")), "invalid OTIO conform digest")
                    replacement = command["graph"]
                    require(isinstance(replacement, dict) and "markers" not in replacement,
                            "OTIO conform cannot supply native markers")
                    graph = dict(replacement, markers=graph["markers"]) if "markers" in graph else replacement
                    fmt, _ = self.validate(graph)
                    require(fmt is not None, "OTIO conform is empty")
                    for aid in sorted({c["asset"] for c in graph["clips"] + graph.get("layers", [])}):
                        self.checked_path(aid)
                elif op in {"insert-range", "overwrite-range"}:
                    require(set(command) == {"op", "asset", "in", "out", "at"}, "unexpected command fields")
                    asset = self.asset(command["asset"])
                    start, end = index(command["in"], "source in"), index(command["out"], "source out")
                    require(start < end <= asset.count, "clip range outside source")
                    where = index(command["at"], "V1 edit point")
                    base_length = sum(c["out"] - c["in"] for c in clips)
                    require(where <= base_length, "Edit point lies beyond V1; choose a V1 frame or its end")
                    added = end - start
                    stop = where if op == "insert-range" else min(base_length, where + added)
                    graph["clips"] = [
                        *self.base_segment(clips, 0, where),
                        {"asset": command["asset"], "in": start, "out": end},
                        *self.base_segment(clips, stop, base_length),
                    ]
                    if op == "insert-range" and graph.get("layers"):
                        rippled = []
                        for layer in graph["layers"]:
                            at = layer["at"]
                            layer_end = at + layer["out"] - layer["in"]
                            if at >= where:
                                rippled.append(dict(layer, at=at + added))
                            elif layer_end > where:
                                cut = layer["in"] + where - at
                                rippled.append(dict(layer, out=cut))
                                rippled.append(dict(layer, at=where + added, **{"in": cut}))
                            else:
                                rippled.append(layer)
                        graph["layers"] = rippled
                elif op == "overwrite-layer-range":
                    require(set(command) == {"op", "asset", "track", "at", "in", "out"},
                            "unexpected upper overwrite fields")
                    asset = self.asset(command["asset"])
                    track = index(command["track"], "upper picture track")
                    at = index(command["at"], "timeline start")
                    start, stop = index(command["in"], "source in"), index(command["out"], "source out")
                    require(1 <= track <= 31, "choose a picture track from V2 to V32")
                    require(start < stop <= asset.count, "upper overwrite source range outside asset")
                    end = at + stop - start
                    base_length = sum(c["out"] - c["in"] for c in clips)
                    require(end <= base_length, "upper overwrite must fit within V1")
                    # Legacy same-track overlaps sort by interval end. Carving an
                    # ambiguous lane could change its picture outside this edit.
                    layers = graph.get("layers", [])
                    lane_end = 0
                    for c in sorted((c for c in layers if c["track"] == track), key=lambda c: c["at"]):
                        require(c["at"] >= lane_end, "resolve overlapping clips on the target track first")
                        lane_end = c["at"] + c["out"] - c["in"]
                    output = []
                    for c in layers:
                        pos = c["at"]
                        tail = pos + c["out"] - c["in"]
                        if c["track"] != track or tail <= at or pos >= end:
                            output.append(c)
                            continue
                        if pos < at:
                            output.append(dict(c, out=c["in"] + at - pos))
                        if tail > end:
                            output.append(dict(c, at=end, **{"in": c["in"] + end - pos}))
                    output.append(dict(asset=command["asset"], track=track, at=at, **{"in": start, "out": stop}))
                    graph["layers"] = output
                elif op == "place":
                    require(set(command) == {"op", "asset", "in", "out", "track", "at"}, "unexpected command fields")
                    graph.setdefault("layers", []).append({k: v for k, v in command.items() if k != "op"})
                elif op in {"move-layer", "trim-layer", "delete-layer", "split-layer"}:
                    fields = {"move-layer":{"track","at"}, "trim-layer":{"in","out"}, "delete-layer":set(), "split-layer":{"at"}}[op]
                    require(set(command) == {"op", "layer"} | fields, "unexpected command fields")
                    layers = graph.get("layers", [])
                    i = index(command["layer"], "layer")
                    require(i < len(layers), "layer not found")
                    if op == "delete-layer":
                        del layers[i]
                    elif op == "split-layer":
                        c = layers[i]
                        at = index(command["at"], "source split")
                        require(c["in"] < at < c["out"], "split must be inside clip")
                        layers[i:i+1] = [dict(c, out=at), dict(c, at=c["at"]+at-c["in"], **{"in":at})]
                    else:
                        layers[i] = dict(layers[i], **{k: command[k] for k in fields})
                elif op == "roll":
                    require(set(command) == {"op", "right", "delta"}, "unexpected roll fields")
                    right_index = index(command["right"], "right V1 clip")
                    delta = command["delta"]
                    require(type(delta) is int and delta != 0 and -MAX_U32 <= delta <= MAX_U32,
                            "roll requires a nonzero signed frame delta")
                    require(1 <= right_index < len(clips), "roll needs two adjacent V1 clips")
                    left, right = clips[right_index-1:right_index+1]
                    # Both trims move by the same signed count. V1 duration,
                    # subsequent cuts and every upper-layer position stay fixed.
                    left_out, right_in = left["out"] + delta, right["in"] + delta
                    require(left["in"] < left_out <= self.asset(left["asset"]).count
                            and 0 <= right_in < right["out"],
                            "roll exceeds source handles or would empty a clip")
                    clips[right_index-1:right_index+1] = [
                        dict(left, out=left_out), dict(right, **{"in": right_in})]
                elif op == "slip":
                    require(set(command) == {"op", "clip", "delta"}, "unexpected slip fields")
                    clip_index = index(command["clip"], "V1 clip")
                    delta = command["delta"]
                    require(type(delta) is int and delta != 0 and -MAX_U32 <= delta <= MAX_U32,
                            "slip requires a nonzero signed frame delta")
                    require(clip_index < len(clips), "V1 slip clip not found")
                    clip = clips[clip_index]
                    source_in, source_out = clip["in"] + delta, clip["out"] + delta
                    require(0 <= source_in and source_out <= self.asset(clip["asset"]).count,
                            "slip exceeds source handles")
                    # Shifting the whole half-open source interval preserves
                    # the clip's timeline slot and duration on every track.
                    clips[clip_index] = dict(clip, **{"in": source_in, "out": source_out})
                elif op == "slide":
                    require(set(command) == {"op", "clip", "delta"}, "unexpected slide fields")
                    clip_index = index(command["clip"], "V1 clip")
                    delta = command["delta"]
                    require(type(delta) is int and delta != 0 and -MAX_U32 <= delta <= MAX_U32,
                            "slide requires a nonzero signed frame delta")
                    require(1 <= clip_index < len(clips)-1, "slide needs V1 neighbors on both sides")
                    left, center, right = clips[clip_index-1:clip_index+2]
                    left_out, right_in = left["out"] + delta, right["in"] + delta
                    require(left["in"] < left_out <= self.asset(left["asset"]).count
                            and 0 <= right_in < right["out"],
                            "slide exceeds source handles or would empty a neighbor")
                    # The center source stays fixed. Trimming its neighbors
                    # equally moves both center cut points without rippling.
                    clips[clip_index-1:clip_index+2] = [
                        dict(left, out=left_out), center, dict(right, **{"in": right_in})]
                elif op in {"split", "delete", "trim"}:
                    require(set(command) == ({"op","clip","at"} if op == "split" else
                                             {"op","clip","in","out"} if op == "trim" else {"op","clip"}),
                            "unexpected command fields")
                    i = index(command["clip"], "clip")
                    require(i < len(clips), "clip not found")
                    c = clips[i]
                    if op == "split":
                        at = index(command["at"], "source split")
                        require(c["in"] < at < c["out"], "split must be inside clip")
                        clips[i:i+1] = [dict(c, out=at), dict(c, **{"in": at})]
                    elif op == "trim":
                        clips[i] = dict(c, **{"in": command["in"], "out": command["out"]})
                    else:
                        del clips[i]
                else:
                    raise StudioError("unsupported edit operation")
                self.validate(graph)
                encoded = bounded_json(graph)
                used = self.db.execute("SELECT COALESCE(SUM(length(graph)),0) FROM states WHERE pos<=?", (cursor,)).fetchone()[0]
                require(used + len(encoded) <= HISTORY_BYTES, "history quota reached; commit refused")
                self.db.execute("DELETE FROM states WHERE pos>?", (cursor,))
                cursor += 1
                self.db.execute("INSERT INTO states VALUES(?,?)", (cursor, encoded))
            rev = state["revision"] + 1
            self.db.execute("UPDATE meta SET revision=?,cursor=?", (rev, cursor))
            self.db.execute("INSERT INTO commands VALUES(?,?,?)", (command_id, rev, request))
            return {"revision": rev, "replayed": False}

    def asset_matches(self, identity, path):
        from studio_audio import check_audio_identity
        return check_audio_identity(self, identity, path)

    def checked_path(self, identity):
        path = self.asset_path(identity)
        require(self.asset_matches(identity, path), "immutable asset hash mismatch")
        if path.suffix == ".rgbv":
            require(inspect_file(path) == self.asset(identity), "asset metadata mismatch")
        return path

    def timeline_spans(self, graph):
        """Return (start, end, visible asset or None, source start) for opaque video."""
        self.validate(graph)
        events = {}
        def add(track, pos, c):
            end = pos + c["out"] - c["in"]
            events.setdefault(pos, []).append((-track, end, c["asset"], c["in"]-pos))
            events.setdefault(end, [])
            return end
        pos = 0
        for c in graph["clips"]:
            pos = add(0, pos, c)
        for c in graph.get("layers", []):
            add(c["track"], c["at"], c)
        bounds = sorted(events.keys() | {0})
        active = []
        spans = []
        for start, end in zip(bounds, bounds[1:]):
            for item in events.get(start, []):
                heapq.heappush(active, item)
            while active and active[0][1] <= start:
                heapq.heappop(active)
            current = (start, end, active[0][2], start + active[0][3]) if active else (start,end,None,0)
            if spans and current[2] == spans[-1][2] and (not current[2] or current[3] == spans[-1][3]+start-spans[-1][0]):
                old = spans.pop()
                current = old[0], end, old[2], old[3]
            spans.append(current)
        return spans

    def native_samples(self, path, video, start, end):
        from studio_range import read_vvf_range
        executable = self.vvf or Codec(None).executable
        return read_vvf_range(executable, path, video.__dict__, start, end)

    def render_rgbv(self, target, snapshot=None):
        snapshot = self.state() if snapshot is None else snapshot
        graph = snapshot["graph"]
        fmt, count = self.validate(graph)
        require(fmt is not None, "empty timeline")
        video = Video(*fmt, count).validate()
        spans = self.timeline_spans(graph)
        paths = {identity: self.checked_path(identity) for identity in {c[2] for c in spans if c[2]}}
        target = Path(target).absolute()
        require(not target.exists(), "target already exists")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".studio-render-") as work:
            temp = Path(work) / "master.rgbv"
            with temp.open("xb") as out:
                out.write(video.header())
                black = bytes(CHUNK)
                for start, end, identity, offset in spans:
                    remaining = (end - start) * video.frame_bytes
                    if identity is None:
                        while remaining:
                            n = min(CHUNK, remaining)
                            out.write(black[:n])
                            remaining -= n
                    elif paths[identity].suffix == ".vvf":
                        source_video = self.asset(identity)
                        last = offset + end - start
                        from studio_range import MAX_BATCH_BYTES, MAX_BATCH_FRAMES
                        batch = min(MAX_BATCH_FRAMES, MAX_BATCH_BYTES // source_video.frame_bytes)
                        for first in range(offset, last, batch):
                            for frame in self.native_samples(paths[identity], source_video, first, min(first+batch,last)):
                                out.write(frame)
                    else:
                        with paths[identity].open("rb") as src:
                            src.seek(HEADER.size + offset * video.frame_bytes)
                            while remaining:
                                block = src.read(min(CHUNK, remaining))
                                require(block, "unexpected end of source")
                                out.write(block)
                                remaining -= len(block)
                flush_file(out)
            # Detect source mutation during evaluation before publication.
            for identity, path in paths.items():
                require(self.asset_matches(identity, path), "source changed during render")
            require(inspect_file(temp) == video, "render header mismatch")
            receipt = {"revision": snapshot["revision"], "samples_sha256": digest(temp),
                       "frames": count, "bytes": temp.stat().st_size,
                       "format": "RGBV", "verification": "reference graph render"}
            publish(temp, target)
        return receipt

    def frame(self, tick):
        tick = index(tick, "timeline frame")
        snap = self.state()
        fmt, count = self.validate(snap["graph"])
        require(fmt and tick < count, "frame outside timeline")
        for start, end, identity, offset in self.timeline_spans(snap["graph"]):
            if start <= tick < end:
                if identity is None:
                    video = Video(*fmt, count).validate(materialized=False)
                    return video, bytes(video.frame_bytes)
                path = self.checked_path(identity)
                video = self.asset(identity)
                first = offset + tick - start
                if path.suffix == ".vvf":
                    data, = self.native_samples(path, video, first, first+1)
                else:
                    with path.open("rb") as f:
                        f.seek(HEADER.size + first * video.frame_bytes)
                        data = f.read(video.frame_bytes)
                require(len(data) == video.frame_bytes and self.asset_matches(identity, path), "incomplete or changed frame")
                return video, data
        raise StudioError("frame not found")


class Codec:
    """Structured real CLI invocation; no claim of native qualification without it."""
    def __init__(self, executable):
        resolved = shutil.which(executable) if executable else shutil.which("vvf")
        require(resolved is not None, "VVF executable unavailable")
        self.executable = str(Path(resolved).resolve())

    def run(self, *args):
        # Child diagnostics are suppressed in this reference host; no shell.
        # A timeout bounds wait; this prototype does not yet enforce OS RSS/disk quotas.
        result = subprocess.run([self.executable, *map(str,args)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        require(result.returncode == 0, f"VVF {args[0]} failed (exit {result.returncode})")

    def import_vvf(self, project, path):
        from studio_range import inspect_vvf
        path = Path(path)
        require(path.is_file(), "source is not a file")
        with tempfile.TemporaryDirectory(dir=project.assets, prefix=".native-import-") as work:
            temp = Path(work)/"source.vvf"
            with path.open("rb") as source, temp.open("xb") as dest:
                copy_bounded(source, dest)
                flush_file(dest)
            video = Video(**inspect_vvf(self.executable, temp)).validate(materialized=False)
            self.run("verify", temp, "--conformance", "--window-frames", 4, "--workers", 2)
            identity = digest(temp)
            target = project.assets / (identity + ".vvf")
            with project.tx():
                try:
                    publish(temp, target)
                except FileExistsError:
                    require(not target.is_symlink() and digest(target) == identity,
                            "existing asset identity mismatch")
                project.db.execute("INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?,?,?)",
                                   (identity,path.name[:256],*video.format(),video.count))
            project.vvf = self.executable
            return identity

    def export(self, project, target, snapshot=None):
        project.vvf = self.executable
        target = Path(target).absolute()
        require(not target.exists(), "target already exists")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".studio-export-") as work:
            master = Path(work) / "master.rgbv"
            result = project.render_rgbv(master, snapshot=snapshot)
            encoded = Path(work) / "master.vvf"
            decoded = Path(work) / "check.rgbv"
            self.run("encode", master, "-o", encoded, "--max-error", 0, "--tiled", "--memory-profile", "consumer")
            self.run("verify", encoded, "--conformance")
            self.run("verify", encoded, "--source", master)
            self.run("decode", encoded, "-o", decoded, "--decode-n", 0)
            require(inspect_file(decoded) == inspect_file(master) and digest(decoded) == digest(master),
                    "native exact roundtrip mismatch")
            result.update(format="VVF", verification="conformance + source verify + exact RGBV decode",
                          output_sha256=digest(encoded), bytes=encoded.stat().st_size)
            with encoded.open("rb") as f:
                os.fsync(f.fileno())
            publish(encoded, target)
            return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=Path)
    sub = p.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("--timeline-markers", action="store_true",
                      help="Create an experimental V3 marker project; older Studio cannot open it")
    sub.add_parser("state")
    sub.add_parser("markers", help="Read the native timeline markers and their full-list revision guard")
    sub.add_parser("assets")
    bins = sub.add_parser("bins", help="Organize verified asset references into named manual bins")
    bin_command = bins.add_subparsers(dest="bin_action", required=True)
    bin_command.add_parser("list")
    bin_create = bin_command.add_parser("create")
    bin_create.add_argument("name")
    for op in ("add", "remove"):
        member = bin_command.add_parser(op)
        member.add_argument("bin_id")
        member.add_argument("asset_id")
    bin_list = bin_command.add_parser("members")
    bin_list.add_argument("bin_id")
    bin_list.add_argument("--after")
    bin_list.add_argument("--limit", type=int, default=50)
    search = sub.add_parser("assets-search", help="Find local assets without opening the editing journal")
    search.add_argument("--query", default="", help="Case-folded label substring or asset ID prefix")
    search.add_argument("--representation", choices=("rgbv", "vvf", "offline", "unsafe"))
    search.add_argument("--audio", choices=("sidecar", "absent", "suspect"),
                        help="Observed PCM sidecar state; not a media verification")
    search.add_argument("--width", type=int)
    search.add_argument("--height", type=int)
    search.add_argument("--after", help="Exclusive stable asset ID cursor from next_after")
    search.add_argument("--limit", type=int, default=50)
    sub.add_parser("checkpoints", help="List automatic recovery files without opening the project database")
    backup = sub.add_parser("checkpoint", help="Save a committed edit and undo history, without media")
    backup.add_argument("path", type=Path)
    restore = sub.add_parser("recover", help="Restore a checkpoint and verified media to a new project")
    restore.add_argument("checkpoint", type=Path)
    restore.add_argument("target", type=Path)
    migrate = sub.add_parser("upgrade", help="Copy a closed V1 project to a new V2 project; preserve original for rollback")
    migrate.add_argument("target", type=Path)
    imp = sub.add_parser("import")
    imp.add_argument("path", type=Path)
    imp.add_argument("--vvf", help="trusted path to real VVF CLI for .vvf sources")
    conventional = sub.add_parser("import-media", help="Normalize a local conventional video to RGB8 CFR")
    conventional.add_argument("path", type=Path)
    conventional.add_argument("--fps", required=True, help="Explicit output rate, e.g. 24 or 24000/1001")
    conventional.add_argument("--discard-audio", action="store_true", help="Import only picture, even when the source has audio")
    remote = sub.add_parser("import-url")
    remote.add_argument("url")
    remote.add_argument("--format", choices=("rgbv","vvf"), required=True)
    remote.add_argument("--vvf")
    remote.add_argument("--local-ip", help="explicitly permit only this non-public resolved address")
    cmd = sub.add_parser("edit")
    cmd.add_argument("command", help="typed JSON edit command")
    cmd.add_argument("--revision", type=int, required=True)
    cmd.add_argument("--id", required=True)
    render = sub.add_parser("render")
    render.add_argument("path", type=Path)
    render.add_argument("--vvf", help="trusted VVF CLI for native sources and export")
    render.add_argument("--endpoint")
    render.add_argument("--authorize-delivery", action="store_true")
    render.add_argument("--local-ip", help="explicitly permit only this non-public resolved address")
    for kind in ("render-mp4", "render-master", "render-proxy"):
        delivery = sub.add_parser(kind, help="Local verified delivery or bounded preview")
        delivery.add_argument("path",type=Path)
        delivery.add_argument("--vvf",help="trusted VVF CLI for a native source or verified master")
    aligned = sub.add_parser("render-aligned", help="Experimental exact VVF export for whole compatible bricks")
    aligned.add_argument("path", type=Path)
    aligned.add_argument("--max-bytes", type=int, help="Refuse candidates above this byte ceiling")
    aligned.add_argument("--vvf", help="trusted VVF CLI with splice-tiles support")
    hybrid = sub.add_parser("render-hybrid", help="Experimental hybrid trim with exact compactness guard")
    hybrid.add_argument("path", type=Path)
    hybrid.add_argument("--max-bytes", type=int, help="Use this explicit ceiling instead of a conventional comparison")
    hybrid.add_argument("--vvf", help="trusted VVF CLI with tile-layout and splice-tiles")
    preview = sub.add_parser("frame")
    preview.add_argument("tick", type=int)
    preview.add_argument("path", type=Path)
    preview.add_argument("--vvf", help="trusted VVF CLI for native source playback")
    args = p.parse_args(argv)
    if args.action == "upgrade":
        from studio_recovery import upgrade
        print(json.dumps(upgrade(args.project, args.target), sort_keys=True))
        return 0
    if args.action == "checkpoints":
        from studio_recovery import auto_checkpoints
        print(json.dumps({"checkpoints": auto_checkpoints(args.project)}, sort_keys=True))
        return 0
    if args.action == "recover":
        from studio_recovery import recover
        # The original database may be damaged or gone; only its media is read.
        print(json.dumps(recover(args.project / "assets", args.checkpoint, args.target), sort_keys=True))
        return 0
    if args.action == "bins":
        from studio_catalog_bins import bin_members, change_bin, list_bins
        operation = args.bin_action
        if operation == "list":
            result = {"bins": list_bins(args.project)}
        elif operation == "members":
            result = bin_members(args.project, args.bin_id, after=args.after, limit=args.limit)
        elif operation == "create":
            result = change_bin(args.project, {"op": operation, "name": args.name})
        else:
            result = change_bin(args.project, {"op": operation, "id": args.bin_id, "asset_id": args.asset_id})
        print(json.dumps(result, sort_keys=True))
        return 0
    if args.action == "assets-search":
        from studio_asset_search import asset_search
        result = asset_search(args.project, query=args.query, representation=args.representation,
                              audio=args.audio, width=args.width, height=args.height,
                              after=args.after, limit=args.limit)
        print(json.dumps(result, sort_keys=True))
        return 0
    project = Project(args.project, create=args.action == "init", vvf=getattr(args,"vvf",None),
                      marker_schema=getattr(args,"timeline_markers",False))
    try:
        if args.action in ("init", "state"):
            result = project.state()
        elif args.action == "markers":
            from studio_marker_metadata import marker_digest
            snap = project.state()
            markers = snap["graph"].get("markers", [])
            result = {"enabled": project.schema_version == studio_schema.MARKER_GRAPH,
                      "revision": snap["revision"], "before_sha256": marker_digest(markers), "markers": markers}
        elif args.action == "checkpoint":
            from studio_recovery import checkpoint
            result = checkpoint(project, args.path)
        elif args.action == "assets":
            result = project.list_assets()
        elif args.action == "import":
            path = args.path.resolve(strict=True)
            if path.suffix.lower() == ".vvf":
                result = {"asset": Codec(args.vvf).import_vvf(project, path)}
            else:
                result = {"asset": project.import_rgbv(path)}
        elif args.action == "import-media":
            from studio_media import ingest
            result = ingest(project, args.path, args.fps, args.discard_audio, Video, require, MAX_ASSET, HEADER.size)
        elif args.action == "import-url":
            with tempfile.TemporaryDirectory(dir=project.root, prefix=".remote-import-") as work:
                path = Path(work) / ("download." + args.format)
                with path.open("xb") as dest:
                    transport.get(args.url, dest, explicit_local_ip=args.local_ip)
                    flush_file(dest)
                identity = (Codec(args.vvf).import_vvf(project, path) if args.format == "vvf"
                            else project.import_rgbv(path, "remote RGBV"))
                result = {"asset": identity}
        elif args.action == "edit":
            result = project.command(json.loads(args.command), args.revision, args.id)
        elif args.action == "render-aligned":
            from studio_mnle import export_aligned
            result = export_aligned(Codec(args.vvf), project, args.path, max_bytes=args.max_bytes)
        elif args.action in {"render-mp4", "render-master", "render-proxy"}:
            from studio_delivery import export_mp4, export_master
            if args.action == "render-master":
                result = export_master(project, Codec(args.vvf), args.path)
            else:
                result = export_mp4(project,args.path,proxy=args.action=="render-proxy")
        elif args.action == "render-hybrid":
            from studio_hybrid import export_hybrid
            result = export_hybrid(Codec(args.vvf), project, args.path, max_bytes=args.max_bytes)
        elif args.action == "frame":
            video, data = project.frame(args.tick)
            with args.path.open("xb") as f:
                f.write(f"P6\n{video.width} {video.height}\n255\n".encode())
                f.write(data)
            result = {"path": str(args.path), "format": "PPM", "frame": args.tick}
        else:
            require(not args.endpoint or args.authorize_delivery, "endpoint delivery requires explicit authorization")
            require(not args.authorize_delivery or args.endpoint, "no endpoint provided")
            if args.endpoint:
                transport.validate_url(args.endpoint)
            result = (Codec(args.vvf).export(project, args.path) if args.path.suffix.lower() == ".vvf"
                      else project.render_rgbv(args.path))
            if args.endpoint:
                try:
                    result["delivery"] = transport.put(args.endpoint, args.path,
                        expected_sha256=result.get("output_sha256", result["samples_sha256"]),
                        explicit_local_ip=args.local_ip)
                except (ValueError, OSError, http.client.HTTPException) as error:
                    # Local verified output persists; never claim a remote success.
                    print(json.dumps({"local_output_retained":str(args.path), "delivery":"failed or ambiguous"}))
                    raise StudioError("delivery failed or ambiguous; do not retry automatically") from error
        print(json.dumps(result, sort_keys=True))
        return 0
    finally:
        project.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, transport.TransportError, OSError, sqlite3.Error, subprocess.SubprocessError, json.JSONDecodeError, http.client.HTTPException) as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        sys.exit(1)
