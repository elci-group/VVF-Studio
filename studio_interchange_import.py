"""Plan a flat OTIO conform against verified, already imported Studio assets."""
from argparse import ArgumentParser
from contextlib import contextmanager, closing
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat

from studio import HASH, MAX_CLIPS, MAX_U32, Project, StudioError, bounded_json, require
from studio_audio import audio_path
from studio_schema import read_marker, schema_identity

MAX_OTIO_BYTES = 12 * 1024**2
MAX_MAP_BYTES = 2 * 1024**2
MAX_OBJECTS = MAX_CLIPS * 3 + 64
ITEM_FIELDS = {"OTIO_SCHEMA", "metadata", "name", "source_range", "effects",
               "markers", "enabled", "color"}
REFERENCE_FIELDS = {"OTIO_SCHEMA", "metadata", "name", "available_range",
                    "available_image_bounds"}
TRACK_NUMBER = re.compile(r"V([1-9][0-9]?)")


def _pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read_json(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), "expected a regular local JSON file")
        data = source.read(limit + 1)
    require(len(data) <= limit, "interchange input exceeds byte limit")
    def invalid_constant(_):
        raise StudioError("nonfinite JSON value")
    try:
        value = json.loads(data, object_pairs_hook=_pairs, parse_constant=invalid_constant)
    except (UnicodeError, RecursionError) as exc:
        raise StudioError("invalid or excessively nested interchange JSON") from exc
    return value, hashlib.sha256(data).hexdigest()


def _schema(value, name, fields, context):
    require(isinstance(value, dict) and value.get("OTIO_SCHEMA") == name,
            f"{context}: unsupported OTIO schema; expected {name}")
    require(set(value) <= fields | {"OTIO_SCHEMA"}, f"{context}: unsupported OTIO fields")
    if "metadata" in value:
        require(isinstance(value["metadata"], dict), f"{context}: invalid metadata")
    return value


def _item(value, name, fields, context):
    _schema(value, name, ITEM_FIELDS | fields, context)
    require(value.get("enabled", True) is True and value.get("effects", []) == []
            and value.get("markers", []) == [], f"{context}: disabled, effected or marked items are unsupported")


class _Rate:
    def __init__(self, metadata):
        studio_meta = metadata.get("studio", {})
        require(isinstance(studio_meta, dict), "invalid Studio OTIO timebase metadata")
        has_exact = bool({"timebase_num", "timebase_den"} & studio_meta.keys())
        self.exact = None
        self.rate = None
        if has_exact:
            pair = tuple(studio_meta.get(name) for name in ("timebase_num", "timebase_den"))
            require(all(type(n) is int and 0 < n <= MAX_U32 for n in pair),
                    "invalid exact Studio OTIO timebase")
            self.exact = pair
            self.rate = pair[1] / pair[0]

    def value(self, item, context):
        _schema(item, "RationalTime.1", {"rate", "value"}, context)
        rate, value = item.get("rate"), item.get("value")
        require(type(rate) in (float, int) and 0 < rate <= 1_000_000,
                f"{context}: invalid OTIO frame rate")
        if self.rate is None:
            self.rate = float(rate)
        require(abs(rate - self.rate) <= 4 * math.ulp(self.rate),
                f"{context}: mixed or unsupported OTIO rates")
        require(type(value) in (float, int) and 0 <= value <= MAX_U32 and value == int(value),
                f"{context}: noninteger or invalid OTIO frame coordinate")
        return int(value)

    def range(self, item, context):
        _schema(item, "TimeRange.1", {"start_time", "duration"}, context)
        begin = self.value(item.get("start_time"), context)
        length = self.value(item.get("duration"), context)
        require(length > 0 and begin + length <= MAX_U32, f"{context}: invalid OTIO range length")
        return begin, length


def _reference(child, rate, context, begin, length):
    refs, key = child.get("media_references"), child.get("active_media_reference_key")
    require(isinstance(refs, dict) and len(refs) == 1 and isinstance(key, str) and key in refs,
            f"{context}: alternate or invalid media references are unsupported")
    ref = refs[key]
    schema = ref.get("OTIO_SCHEMA") if isinstance(ref, dict) else None
    require(isinstance(schema, str) and schema in {"ExternalReference.1", "MissingReference.1"},
            f"{context}: only missing or external reference types are supported")
    extra = {"target_url"} if schema == "ExternalReference.1" else set()
    _schema(ref, schema, REFERENCE_FIELDS | extra, context)
    # A URI is never parsed, resolved, read, returned, or used as an asset key.
    if ref.get("available_range") is not None:
        first, available = rate.range(ref["available_range"], context)
        require(first == 0 and begin + length <= available,
                f"{context}: nonzero source origins or out-of-range references are unsupported")
    return schema


def inspect_document(document):
    _schema(document, "Timeline.1", {"metadata", "name", "global_start_time", "tracks"}, "timeline")
    rate = _Rate(document.get("metadata", {}))
    if document.get("global_start_time") is not None:
        require(rate.value(document["global_start_time"], "timeline start") == 0,
                "nonzero timeline start is unsupported")
    stack = document.get("tracks")
    _item(stack, "Stack.1", {"children"}, "track stack")
    require(stack.get("source_range") is None, "trimmed track stacks are unsupported")
    tracks = stack.get("children")
    require(isinstance(tracks, list) and 1 <= len(tracks) <= 33, "unsupported OTIO track count")
    result, last_video, audio_count, objects, slots = [], 0, 0, 0, 0
    for track in tracks:
        _item(track, "Track.1", {"children", "kind"}, "track")
        require(track.get("source_range") is None, "trimmed tracks are unsupported")
        kind, label = track.get("kind"), track.get("name", "")
        require(isinstance(label, str), "invalid OTIO track name")
        if kind == "Video":
            match = TRACK_NUMBER.fullmatch(label)
            number = int(match[1]) if match else last_video + 1
            require(last_video < number <= 32 and (last_video or number == 1),
                    "picture tracks must begin at V1 and increase without reordering")
            last_video = number
            slug = f"V{number}"
        elif kind == "Audio":
            require(audio_count == 0, "independent or multiple audio tracks are unsupported")
            audio_count += 1
            slug = "A1"
        else:
            raise StudioError("unsupported OTIO track kind")
        children = track.get("children")
        require(isinstance(children, list) and children, f"{slug}: empty or invalid OTIO track")
        objects += len(children)
        require(objects <= MAX_OBJECTS, "interchange item quota exceeded")
        cursor, entries = 0, []
        for i, child in enumerate(children):
            ctx = f"{slug}:{i}"
            schema = child.get("OTIO_SCHEMA") if isinstance(child, dict) else None
            if schema == "Gap.1":
                _item(child, schema, set(), ctx)
                start, length = rate.range(child.get("source_range"), ctx)
                require(start == 0, f"{ctx}: nonzero gap origin is unsupported")
                entry = {"at": cursor, "length": length, "gap": True}
            elif schema == "Clip.2":
                _item(child, schema, {"media_references", "active_media_reference_key"}, ctx)
                start, length = rate.range(child.get("source_range"), ctx)
                ref = _reference(child, rate, ctx, start, length)
                name = child.get("name", "")
                require(isinstance(name, str), f"{ctx}: invalid OTIO clip name")
                slots += 1
                require(slots <= MAX_CLIPS * 2, "interchange clip quota exceeded")
                entry = {"at": cursor, "length": length, "gap": False, "in": start,
                         "slot": ctx, "label": name[:200], "reference_type": ref}
            else:
                raise StudioError(f"{ctx}: transitions, nested compositions and non-Clip.2 items are unsupported")
            cursor += length
            require(cursor <= MAX_U32, f"{slug}: timeline exceeds frame coordinate range")
            entries.append(entry)
        require(any(not entry["gap"] for entry in entries), f"{slug}: track has no clips")
        result.append({"track": slug, "kind": kind, "length": cursor, "entries": entries})
    require(last_video > 0, "no picture tracks")
    return {"rate": rate.rate, "exact_timebase": list(rate.exact) if rate.exact else None,
            "frames": max(t["length"] for t in result), "tracks": result}


def _audio_spans(entries, stop, assets, has_audio):
    spans = []
    end = 0
    for e in entries:
        length = e["length"]
        asset = None if e["gap"] else assets[e["slot"]]
        start = e.get("in", 0)
        if asset is not None and not has_audio[asset]:
            asset = None
        if spans and asset is None and spans[-1][0] is None:
            old = spans.pop()
            spans.append((asset, old[1], old[2] + length))
        else:
            spans.append((asset, start if asset else 0, length))
        end += length
    if end < stop:
        if spans and spans[-1][0] is None:
            spans[-1] = (None, 0, spans[-1][2] + stop - end)
        else:
            spans.append((None, 0, stop - end))
    return spans


def plan_conform(project, document, mapping, source_sha256):
    revision = project.state()["revision"]
    wanted = inspect_document(document)
    slots = {e["slot"] for t in wanted["tracks"] for e in t["entries"] if not e["gap"]}
    require(isinstance(mapping, dict) and set(mapping) == slots,
            "explicit asset map must contain exactly the listed OTIO clip slots")
    require(all(isinstance(a, str) and HASH.fullmatch(a) for a in mapping.values()),
            "asset map values must be existing local Studio asset IDs")
    require(isinstance(source_sha256, str) and HASH.fullmatch(source_sha256), "invalid OTIO source digest")
    videos, has_audio = {}, {}
    for asset in sorted(set(mapping.values())):
        video = project.asset(asset)
        project.checked_path(asset)
        videos[asset] = video
        has_audio[asset] = audio_path(project, asset) is not None
        require(abs(video.den / video.num - wanted["rate"]) <= 4 * math.ulp(wanted["rate"]),
                "local asset does not match the OTIO frame rate")
        if wanted["exact_timebase"] is not None:
            require([video.num, video.den] == wanted["exact_timebase"],
                    "local asset does not match the exact Studio OTIO timebase")
    clips, layers, audios, base = [], [], [], []
    for track in wanted["tracks"]:
        slug, entries = track["track"], track["entries"]
        audio = track["kind"] == "Audio"
        if audio:
            audios = entries
        elif slug == "V1":
            base = entries
        gap_seen = False
        for e in entries:
            if e["gap"]:
                gap_seen = True
                continue
            asset = mapping[e["slot"]]
            start, end = e["in"], e["in"] + e["length"]
            require(end <= videos[asset].count, f"{e['slot']}: clip range exceeds the mapped Studio asset")
            if audio:
                require(has_audio[asset], f"{e['slot']}: audio slots need a verified linked PCM asset")
                continue
            clip = {"asset": asset, "in": start, "out": end}
            if slug == "V1":
                require(not gap_seen, "black gaps before or between V1 clips cannot be represented")
                clips.append(clip)
            else:
                layers.append({**clip, "track": int(slug[1:]) - 1, "at": e["at"]})
    graph = {"clips": clips, **({"layers": layers} if layers else {})}
    fmt, frames = project.validate(graph)
    require(fmt is not None and frames == wanted["frames"],
            "OTIO duration is not representable without extending the Studio picture timeline")
    require(_audio_spans(base, frames, mapping, has_audio) == _audio_spans(audios, frames, mapping, has_audio),
            "OTIO audio does not exactly match Studio's linked V1 audio; independent or muted audio is unsupported")
    bounded_json(graph)
    require(project.state()["revision"] == revision, "destination revision changed during conform planning")
    return {"schema": "vvf-studio.otio-conform-plan/1", "project_id": project.project_id,
            "expected_revision": revision, "source_sha256": source_sha256,
            "frames": frames, "timebase": {"num": fmt[2], "den": fmt[3]}, "graph": graph,
            "media_references_opened": False, "applied": False}


@contextmanager
def _read_only_project(root):
    root = root.resolve(strict=True)
    path, assets = root / "project.sqlite3", root / "assets"
    require(path.is_file() and not path.is_symlink() and assets.is_dir() and not assets.is_symlink(),
            "cannot open a verified local Studio project")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        dbver, identity = schema_identity(db)
        require(read_marker(root) == identity, "Studio project identity marker mismatch")
        project = Project.__new__(Project)
        project.root, project.assets, project.db = root, assets, db
        project.vvf, project.schema_version, project.project_id = None, dbver, identity
        yield project


def reviewed_plan(project, document, mapping, source_sha256, map_sha256):
    report = plan_conform(project, document, mapping, source_sha256)
    require(isinstance(map_sha256, str) and HASH.fullmatch(map_sha256), "invalid asset map digest")
    report["asset_map_sha256"] = map_sha256
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False)
    report["confirm_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return report


def apply_conform(project, report, confirmation, *, replace_existing=False):
    require(isinstance(confirmation, str) and HASH.fullmatch(confirmation)
            and confirmation == report["confirm_sha256"],
            "reviewed plan changed; make and review a fresh plan")
    require(report["project_id"] is not None and report["project_id"] == project.project_id,
            "apply requires a V2 project matching the reviewed plan")
    result = project.command({
        "op": "conform-otio", "graph": report["graph"], "replace_existing": replace_existing,
        "source_sha256": report["source_sha256"], "plan_sha256": confirmation,
    }, report["expected_revision"], "otio:" + confirmation)
    return {**report, "applied": True, "committed_revision": result["revision"]}


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("inspect").add_argument("otio", type=Path)
    plan = commands.add_parser("plan")
    plan.add_argument("project", type=Path)
    plan.add_argument("otio", type=Path)
    plan.add_argument("--asset-map", type=Path, required=True)
    apply = commands.add_parser("apply")
    apply.add_argument("project", type=Path)
    apply.add_argument("otio", type=Path)
    apply.add_argument("--asset-map", type=Path, required=True)
    apply.add_argument("--confirm-sha256", required=True, help="confirmation hash from a reviewed plan")
    apply.add_argument("--replace-existing", action="store_true", help="replace nonempty timeline in one undoable edit")
    args = parser.parse_args()
    try:
        document, digest = read_json(args.otio, MAX_OTIO_BYTES)
        if args.action == "inspect":
            result = inspect_document(document)
        else:
            mapping, map_digest = read_json(args.asset_map, MAX_MAP_BYTES)
            with _read_only_project(args.project) as project:
                result = reviewed_plan(project, document, mapping, digest, map_digest)
            if args.action == "apply":
                require(args.confirm_sha256 == result["confirm_sha256"],
                        "reviewed plan changed; make and review a fresh plan")
                with closing(Project(args.project)) as project:
                    result = apply_conform(project, result, args.confirm_sha256,
                                           replace_existing=args.replace_existing)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"Studio conform: {exc}\n")


if __name__ == "__main__":
    main()
