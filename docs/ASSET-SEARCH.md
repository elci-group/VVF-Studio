# Search the Studio asset catalog

In Studio, use **Library → Search media** to open the paged Media Catalogue. Filter by label or stable ID, picture representation, audio observation, and resolution. A page shows up to 25 assets; **Next** and **Previous** retain the filters. The dedicated page requests only paged metadata, not the legacy timeline state or source previews.

Use `assets-search` when you need the same search from the command line:

```sh
python3 studio.py PROJECT assets-search --query "interview" --width 3840 --height 2160 --limit 50
python3 studio.py PROJECT assets-search --representation vvf --audio absent
python3 studio.py PROJECT assets-search --query "interview" --after LAST_ASSET_ID --limit 50
```

Search uses a literal, Unicode-normalized, case-insensitive label substring. A hexadecimal query can also match the start of an asset's immutable ID. Filters combine with AND. Use `next_after` from the last response, with the same filters, to continue. A null cursor means that page was the last. Page size is 1–200.

- **Picture**: `rgbv` or `vvf` names the first recognized regular file (RGBV takes precedence); `offline` means neither path was found; `unsafe` means a non-regular or inaccessible expected path. This is observation, not playback or integrity verification.
- **Audio**: `sidecar` means the regular PCM path has the expected length; `absent` means no sidecar was observed, not that the source is silent; `suspect` means inaccessible, unsafe, or a size mismatch. No asset is hashed or decoded.
- SQLite opens with `mode=ro` and `query_only`. It sees the committed WAL snapshot for that request and does not change schema, media, or the editing revision. SQLite can use/write its usual WAL coordination files; the application does not open a write transaction. Observations of files are live and can change after the query.
- Each request sees its own snapshot. Adding assets between pages might add or skip rows relative to the cursor; `project_revision` reports the edit revision, not a catalog change token. Archive the resulting IDs if a workflow needs a frozen selection.

Keyset order uses the existing ID index; only a page of result rows is returned. Literal label and file-observation filters can scan a sparse catalog, and the query has a SQLite progress deadline. There is no full in-memory index, background crawler, or claim of instant arbitrary filtered scans. The 10,000-row independent metadata fixture checks every result across five pages. Reproduce:

```sh
python3 -m unittest discover -s tests -p test_asset_search.py -v
```

This feature does not yet add editable bins, saved smart collections, new metadata/marker/subclip schemas, or replacement of Studio’s existing import and source-selection panel.


Run the browser flow against a real Goya build and Chromium (with Playwright available), using the 10,000-asset fixture:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python3 asset_catalog_browser_trial.py
```
