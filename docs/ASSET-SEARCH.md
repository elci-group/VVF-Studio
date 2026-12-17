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

## Saved searches

After setting your filters, enter a **Collection name** and choose **Save current filters**. Choose a saved collection and **Open** to apply its filters to the latest catalogue, starting on page 1. **Rename** keeps the same collection ID. **Remove** asks for confirmation and removes only the definition.

The project-local store holds up to 128 named filter definitions with stable IDs. It uses a separate versioned SQLite database, is tied to the V2 project identity, and does not change the edit journal, sources, or audio/video files. Names must be unique after Unicode normalization and case folding. No files are duplicated and newly imported media can match on the next search.

Saved searches reopen with the project. Studio's edit checkpoints protect the project's timeline database, not this separate saved-search store. Keep the .studio-catalog folder if you make a full project-folder backup and need saved searches carried forward.

## Manual bins

Open **Manual bins** in the Media Catalogue. Create or choose a bin, search for your clip, choose it under **Asset from current search page**, and select **Add asset to bin**. New searches and pages clear the old candidate choice. The confirmation under **Remove from bin** drops only the reference.

Manual bins store chosen IDs, not a saved filter. An asset can belong to more than one bin without creating another media file. Use the exact ID returned by `assets-search`:

```sh
python3 studio.py PROJECT bins create "Interview selects"
python3 studio.py PROJECT bins list
python3 studio.py PROJECT bins add BIN_ID ASSET_ID
python3 studio.py PROJECT bins members BIN_ID --limit 50
python3 studio.py PROJECT bins members BIN_ID --after LAST_ASSET_ID --limit 50
python3 studio.py PROJECT bins remove BIN_ID ASSET_ID
```

Adding an asset verifies that it is registered in this project and that its source media still matches the immutable ID. A file above Studio’s import limit is refused before hashing. For RGBV with PCM, the existing Studio check validates paired pixel and audio identity; for VVF it verifies the stored VVF byte identity without decoding it. Add can take time on large media and does not change it.

A listed member is `present` (there is a safe picture path), `offline` (registered, but the picture is missing or unsafe), or `orphan` (its database registration is gone). Listing reports observations without rehashing media. Orphan members stay in the bin until removed. Repeated add does not duplicate a membership; removing a reference leaves the original alone.

The first creation transaction adds catalogue schema v2 tables without changing saved searches. It stores a maximum of 128 bins, 1,000 members per bin, and 10,000 total memberships. Both features remain in the separate .studio-catalog folder. Broad asset metadata, markers, and subclips are still separate work. See the [Manual bins design and acceptance notes](MANUAL-BINS-UI.md).


Run the browser flow against a real Goya build and Chromium (with Playwright available), using the 10,000-asset fixture:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python3 asset_catalog_browser_trial.py
```


Exercise persistence, query application, rename and removal in Chromium:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python3 collections_browser_trial.py
```


Exercise the opt-in manual-bin workflow in real Chromium:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python3 manual_bins_browser_trial.py
```


## Keyboard and reopen behavior

Use **Jump to filters** or **Jump to results**, and navigate with Tab and Enter. Paging returns focus to the activated button when available, or to the result heading at an end. The view remembers opened saved-search and selected manual-bin IDs for the current host run and browser tab. On reload, a saved search starts at page 1. Manual bins remain closed until opened, then restore the last valid choice; ordinary typed queries and cursors are not retained.

Run the real keyboard and read-only restoration trial:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python3 catalogue_keyboard_browser_trial.py
```
