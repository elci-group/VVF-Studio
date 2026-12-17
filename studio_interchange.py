"""Export the Studio cut to a standards-readable OpenTimelineIO edit list."""
from argparse import ArgumentParser
import json
from pathlib import Path
import tempfile

from studio import Project, StudioError, flush_file, publish, require
from studio_audio import audio_path

MAX_MAP_BYTES = 8 * 1024**2
MAX_EXPORT_BYTES = 48 * 1024**2


def record(schema, **fields):
    return {"OTIO_SCHEMA": schema, **fields}


def item(schema, name="", source_range=None, **fields):
    return record(schema, metadata={}, name=name, source_range=source_range,
                  effects=[], markers=[], enabled=True, color=None, **fields)


def time_range(first, length, rate):
    def rt(value):
        return record("RationalTime.1", rate=rate, value=float(value))
    return record("TimeRange.1", duration=rt(length), start_time=rt(first))


def read_media_map(path):
    if path is None:
        return {}
    with path.open("rb") as f:
        data = f.read(MAX_MAP_BYTES + 1)
    require(len(data) <= MAX_MAP_BYTES, "media map exceeds byte limit")
    values = json.loads(data)
    require(isinstance(values, dict), "media map must be an object")
    for identity, pair in values.items():
        require(isinstance(pair, dict) and pair and set(pair) <= {"video", "audio"},
                f"invalid media map entry: {identity}")
        for kind, location in pair.items():
            require(isinstance(location, str) and location, "media map values must be local paths")
            target = Path(location)
            if not target.is_absolute():
                target = path.resolve().parent / target
            target = target.resolve(strict=True)
            require(target.is_file(), "media map target must be an existing regular file")
            pair[kind] = target.as_uri()
    return values


def export_timeline(project, target, media_map=None):
    """Snapshot edits without mutation or opening relinked media as input."""
    snap = project.state()
    graph = snap["graph"]
    require(not graph.get("markers"), "OTIO export refuses native timeline markers rather than dropping them")
    size, count = project.validate(graph)
    require(size is not None, "empty timeline")
    _, _, num, den = size
    rate = den / num
    target = target.absolute()
    require(target.suffix.lower() == ".otio", "target must have an .otio suffix")
    remap = read_media_map(media_map)
    asset_rows = {r["id"]: r for r in project.list_assets()}
    require(set(remap) <= asset_rows.keys(), "media map contains an unknown asset ID")
    tracks = []
    missing = set()

    def gap(length):
        return item("Gap.1", source_range=time_range(0, length, rate))

    def clip(segment, kind):
        identity = segment["asset"]
        asset = asset_rows[identity]
        source = project.asset(identity)
        uri = remap.get(identity, {}).get(kind)
        details = {"studio": {"asset_id":identity,"kind":kind,
                              "timebase_num":num,"timebase_den":den}}
        ref = record("ExternalReference.1" if uri else "MissingReference.1",
                     name=asset["label"], metadata=details,
                     available_range=time_range(0, source.count, rate),
                     available_image_bounds=None)
        if uri:
            ref["target_url"] = uri
        else:
            missing.add((identity, kind))
        result = item("Clip.2", name=asset["label"],
                      source_range=time_range(segment["in"], segment["out"]-segment["in"], rate),
                      media_references={"DEFAULT_MEDIA":ref},active_media_reference_key="DEFAULT_MEDIA")
        result["metadata"] = details
        return result

    def append_track(name, kind, entries):
        children, cursor = [], 0
        for position, length, segment in entries:
            if position > cursor:
                children.append(gap(position - cursor))
            children.append(clip(segment, kind.lower()) if segment is not None else gap(length))
            cursor = position + length
        if cursor < count:
            children.append(gap(count - cursor))
        tracks.append(item("Track.1", name, kind=kind, children=children))

    v1, a1, pos = [], [], 0
    for segment in graph["clips"]:
        length = segment["out"] - segment["in"]
        v1.append((pos,length,segment))
        a1.append((pos,length,segment if audio_path(project, segment["asset"]) is not None else None))
        pos += length

    for identity in {c["asset"] for c in graph["clips"] + graph.get("layers", [])}:
        project.checked_path(identity)

    append_track("V1", "Video", v1)
    layer_tracks = {}
    for c in graph.get("layers", []):
        layer_tracks.setdefault(c["track"], []).append((c["at"], c["out"]-c["in"], c))
    for track, entries in sorted(layer_tracks.items()):
        append_track(f"V{track+1}", "Video", sorted(entries,key=lambda entry:entry[0]))
    if any(segment is not None for _, _, segment in a1):
        append_track("A1", "Audio", a1)

    report = {"revision":snap["revision"],"frames":count,"tracks":len(tracks),
              "unlinked_media":[{"asset_id":a,"kind":k} for a,k in sorted(missing)],
              "media_embedded":False,"mapped_sources_verified":False}
    payload = record("Timeline.1", name=target.stem, global_start_time=None,
                     metadata={"studio":{**report,"timebase_num":num,"timebase_den":den}},
                     tracks=item("Stack.1", "tracks", children=tracks))
    output = json.dumps(payload, indent=2, allow_nan=False, ensure_ascii=False).encode("utf-8") + b"\n"
    require(len(output) <= MAX_EXPORT_BYTES, "OTIO export exceeds byte limit")
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".studio-otio-") as work:
        stage = Path(work)/"export.otio"
        with stage.open("xb") as f:
            f.write(output)
            flush_file(f)
        publish(stage,target)
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--media-map", type=Path)
    args = parser.parse_args()
    try:
        project = Project(args.project)
        try:
            print(json.dumps(export_timeline(project,args.target,args.media_map),sort_keys=True))
        finally:
            project.close()
    except (StudioError, OSError, ValueError) as exc:
        parser.exit(1, f"Studio interchange: {exc}\n")


if __name__ == "__main__":
    main()
