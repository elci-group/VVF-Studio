# Plan a flat OpenTimelineIO conform without changing a project

First inspect the local OTIO file. The result gives every clip a slot
such as `V1:0` or `V3:1`. The item index starts at zero and counts gaps.
No media URI or original asset ID in the OTIO is trusted or opened.

```sh
python3 studio_interchange_import.py inspect ./received.otio
```

Create a local JSON object mapping **every** clip slot, including linked
audio slots, to an existing Studio asset ID in the destination project.
Use the IDs from that project's asset list. The operator is responsible
for confirming these are the same assets and source frame origins the
sender edited; the planner verifies the **mapped Studio bytes**, not the
sender's media.

```json
{
  "V1:0": "<existing 64-character Studio asset ID>",
  "A1:0": "<same Studio asset ID as V1:0, including linked PCM>"
}
```

```sh
python3 studio_interchange_import.py plan ./existing-edit ./received.otio --asset-map ./asset-map.json
```

Review the returned graph, exact frame timebase, expected destination
revision, destination project ID, and source-file SHA-256. This command
does **not** create tracks, apply the graph, append an edit command, or
import media. An application feature must separately compare the live
revision and reconcile the same verified assets before changing a project.

Supported: flat, opaque picture clips, upper-picture gaps, integral
source ranges at one matching rate, and either no audio or one audio
track precisely matching Studio's linked V1 PCM at each audible cut.
Tracks named V followed by their number preserve sparse track numbering;
other picture labels are assigned increasing track numbers. Editorial
labels/metadata are not carried into the proposed Studio graph. External
references are inert identifiers; embedded media maps are not accepted.

Refused: a nonzero timeline/source origin, base-track black before or
between clips, unrepresentable trailing silence/black, nested or trimmed
stacks/tracks, transitions, effects, markers, disabled items, multiple
media representations, fractional coordinates, mixed rates or formats,
and independent, muted, or differently cut audio. The planner also
refuses an unsafe or damaged local project asset. No Premiere or Resolve
application round-trip, XML, AAF, EDL, or journal apply is claimed.

## Verify with the official reader

The core test suite includes plain JSON fixtures and requires no OTIO
package. The separate interoperability trial requires version 0.18.1
and refuses to proceed if the version is missing or different:

```sh
python3 -m venv ./otio-trial-venv
./otio-trial-venv/bin/python -m pip install opentimelineio==0.18.1
./otio-trial-venv/bin/python otio_conform_trial.py
```

It reads the Studio export through the official library, independently
checks track/source positions, rewrites and conforms that export, then
constructs a second test timeline without using Studio's exporter.

## Apply a reviewed cut list

For a V2 destination, review the `plan` JSON and copy its
`confirm_sha256` into:

```sh
python3 studio_interchange_import.py apply ./my-edit ./timeline.otio \
  --asset-map ./slots.json --confirm-sha256 HASH_FROM_REVIEWED_PLAN
```

Studio recalculates the plan from the source bytes, asset-map bytes,
verified assets, destination identity and current revision. Any change
invalidates the confirmation. It refuses to modify a nonempty timeline
unless you pass `--replace-existing`. A successful conform is one edit
in the existing undo/redo history. Only Studio's flat, frame-aligned
picture and linked audio subset is supported; no remote references
are opened.

The read-only `inspect` and `plan` commands don't modify a project.
Applying is explicit and must not be confused with their output.
