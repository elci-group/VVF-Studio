# Export an OpenTimelineIO edit list

```sh
python3 studio_interchange.py ./my-edit ./timeline.otio
```

Studio records picture tracks, upper-layer gaps, source in/out frames,
and the linked A1 track. The export stores the original rational Studio
timebase in metadata alongside the OTIO timestamps. It does not render,
convert, embed or try to relink media automatically. A file without a
media map deliberately has **missing** source references; it is an
editable cut list, not a playable project or delivery master.

For a real handoff, supply a JSON media map from a Studio asset ID to
an object with optional `video` and `audio` local file paths. Relative
paths are resolved beside the map. The original source frames and audio
timebase must line up with the supplied media. Studio checks that the
files exist but does not check the mapped pictures or sound. It does not
claim a matched render from this command.

```sh
python3 studio_interchange.py ./my-edit ./timeline.otio --media-map ./media-map.json
```

The same OTIO document will expose those paths and source labels, so
review what the document contains before sharing it with another editor.
Existing output files are never replaced. Studio's project and assets
are unchanged.

An independent OpenTimelineIO 0.18.1 reader accepted the test export
and checked exact V1/V3/A1 placements on a 24000/1001 fps project. Studio
tests also cover missing refs, path mapping, range placement and refusal
without publishing a file. No Resolve/Premiere round-trip, OTIO import,
XML, EDL or AAF is claimed by this slice.

[OpenTimelineIO's official timeline structure](https://github.com/AcademySoftwareFoundation/OpenTimelineIO/blob/main/docs/tutorials/otio-timeline-structure.md)
