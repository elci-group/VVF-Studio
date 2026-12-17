# Studio delivery queue (ST-032, first slice)

Queue local exports from a project that already has an edited sequence.
The worker uses the same validated exporters as Studio's existing direct
delivery actions. It runs on Linux and writes beneath the project, without
changing the timeline or sending anything outside the machine.

```sh
python3 studio_delivery_queue.py ./my-edit enqueue mp4 review.mp4
python3 studio_delivery_queue.py ./my-edit enqueue master preservation.zip
python3 studio_delivery_queue.py ./my-edit list
python3 studio_delivery_queue.py ./my-edit --vvf /path/to/vvf run-next
```

Each `run-next` processes one job. There is one worker per project; a second
worker refuses instead of racing. The output appears in `my-edit/deliveries/`
only after the existing exporter validates it. The job receipt includes the
queued timeline revision, frame count, output SHA-256, and the format-specific
verification details. Use `show JOB_ID` to see it, `cancel JOB_ID` to cancel
a queued job, or `retry JOB_ID` after correcting a failed job's cause.
A retry keeps the original revision; later edits never change a queued export.

If the worker is interrupted, run it again. A job interrupted while rendering
restarts from the beginning with its original snapshot and discards incomplete
scratch data. If validation finished, the next worker checks the saved stage
hash and publishes it without repeating the encode. If the file was already
linked into its output location, only the matching staged file can complete
that receipt; an unrelated file at the same path is never replaced, even if it
has identical contents. The queue database is separate from project history.

This is not mid-file encoder resumption, preset/watch-folder automation,
cancellation of a running render, or a queue UI. Export remains subject to
Studio's current formats, source validation, and local disk limits.

## Named presets and short worker batches

Use `presets` to list versioned contracts. Add `--preset ID` to `enqueue`:

| Preset | Output |
|---|---|
| `h264-delivery@1` | Standard H.264/AAC MP4. Keeps source dimensions except for the standard even-pixel padding. Default for MP4. |
| `h264-review-720p@1` | H.264/AAC review MP4, fitted within 1280×720. Requires even source dimensions; refuses timelines over 30 seconds or 1 GiB of decoded RGB work. |
| `vvf-n0-master@1` | Verified exact VVF picture and PCM audio ZIP. Default for master. |

```sh
python3 studio_delivery_queue.py ./my-edit presets
python3 studio_delivery_queue.py ./my-edit enqueue mp4 review.mp4 --preset h264-review-720p@1
python3 studio_delivery_queue.py ./my-edit list --state queued
python3 studio_delivery_queue.py ./my-edit --vvf /path/to/vvf drain --max-jobs 3
```

Jobs pin both the timeline revision and the full preset contract. Older jobs
keep their original default route. A restarted worker refuses mismatched or
unsupported saved presets rather than reinterpreting them; it also checks
the verified receipt before completing a staged job. New preset contracts
must use new versioned IDs, not modify an existing version in place.

A drain processes at most 1–20 jobs and exits on an empty queue. The limit
counts job attempts, not seconds; each job remains subject to existing
encoder timeouts. For one-job control or to avoid waiting on a long queue,
use `run-next`. `list --state running` also shows interrupted jobs awaiting
recovery; that state does not guarantee a live worker.
