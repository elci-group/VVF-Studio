# Manual bins in the Media Catalogue

## Design and safety constraints

Manual bins are separate from saved searches. A saved search stores filters, while a manual bin holds deliberately chosen stable Studio asset IDs. No row duplicates or modifies an AV file or writes to the edit journal.

- The panel is collapsed at launch and fetches bin data only when opened. Existing Goya and editing presenters are unchanged.
- Create a named bin, choose an asset from the current search page, and explicitly add it. A new search or page clears the older asset choice before loading the next results. The server independently checks IDs, registration and media identity.
- Membership uses stable-ID next/previous cursors. The UI distinguishes a present picture path, missing/unsafe media, and an orphaned registration. Presence is not a new verification claim.
- Removing a reference requires confirmation. Cancel makes no request. The source stays in the catalogue, and a missing/orphaned reference can still be removed.
- The authenticated loopback endpoints keep the existing Host, Origin, cookie and token checks. Write envelopes contain only exact operation fields, an authored name or stable IDs. No endpoint accepts paths or external URLs.
- At most one bin mutation runs in a host while an add verifies media. Large assets can take time; the UI signals verification and does not promise that closing the page cancels a confirmed request.

## Acceptance checks

Check the current Catalogue at narrow and desktop sizes. In Chromium, open the panel, name a bin, add a verified asset from exact search results, navigate/persist across reload, cancel removal and then remove it. Start a new search and verify Add is disabled until choosing a current result. Validate that invalid and orphaned IDs are refused, normal selections remain accessible, and the original media and edit DB remain byte-identical. Verify unauthenticated/wrong-Origin writes and malformed request fields are refused.
