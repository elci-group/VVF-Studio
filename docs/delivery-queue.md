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
