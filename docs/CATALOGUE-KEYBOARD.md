# Catalogue keyboard and view restoration

## What the controls should do

- A keyboard editor can jump from the page header straight to the filter field or matching results, and from results back to filters. The links use ordinary Tab/Enter; there are no global single-key shortcuts.
- Enter in the filter field searches and leaves focus in the field. Page controls regain focus after a response if still available. At a first or last page, a button that became disabled falls back to the labelled results or member heading. If an editor moves focus while the request runs, Studio must not take it back.
- Saved search and manual bin operations keep focus on the initiating control when possible, or on the next useful labelled control. Dialog Cancel and Escape do not mutate anything. If an explicit Remove eliminates the initiating button, focus returns to the membership heading.
- Reopening the Catalogue in the same browser session restores an explicitly opened saved search and starts it at page one. Manual bins remain collapsed; no bin lookup runs until the user opens the panel, and then the prior bin is restored if it still exists. Do not retain free-text searches, result cursors, or auth credentials. Store only selected stable IDs under a non-secret digest scoped to the current loopback host session; unsupported session storage is a graceful no-op.
- Restoration and keyboard navigation only issue read requests. No option selection, Enter in a name field, or reload implicitly saves, creates, removes, or verifies assets. Explicit activation of the named mutation button is still required.

## Verification

Run the real local host with Goya and Chromium. At 390 px, test keyboard jump links, Enter filters, exact keyset pages, enabled and disabled pager focus, and no focus theft on a delayed response. Reload an opened saved search and manually reopen a bin, and verify exact expected filter/results, identity, and GET-only behavior. Enter in a name field and Escape from a removal confirmation must not issue a POST. Verify explicit removal still works and returns focus to the membership heading, without altering AV files or the edit database.
