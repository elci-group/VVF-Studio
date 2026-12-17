# VVF-STUDIO-PARITY-001 — Professional workflow parity

**Baseline:** Studio `cda115f`, compared against documented DaVinci Resolve Studio 21.1 and the live Premiere desktop help catalogue (reviewed 17 December 2026). Record exact rival build/OS for every comparative test; desktop Premiere help is a moving reference, not a frozen build. Scope is professional editing workflows with user-visible outcomes, including adjacent workflows where the rival advertises them. This is a release-controlled baseline, not a claim that every proprietary subfeature has already been enumerated or that equivalent workflows mechanically clone either UI. No milestone can mark untested capability as delivered.

## Verified baseline

Studio currently imports a restricted class of SDR sources, offers frame-accurate picture editing and opaque overlays with linked base-track stereo, constructs a revision-pinned proxy, delivers H.264/AAC MP4 and reconstructs a checked VVF picture/PCM master. The current Goya-compiled workspaces are presented through a local browser. A 320×180 fixture delivered all 24 display callbacks over one second after preparation. In the 4K Beauty test, one second of input took 103.34 seconds to prepare a 720p proxy; this is not native 4K playback. [The hosted build fails to fetch the RUGID workspace dependency](https://github.com/elci-group/VVF-Studio/actions/runs/49977410451). [Detailed Studio evidence](../VVF-STUDIO-EDITORIAL-AV-003.md).

## Architecture and delivery sequence

- **P0: trustworthy build and interactive playback.** Pin the entire runtime graph. Separate exact VVF range reconstruction from presentation, use an audio-owned playback clock, and expose decoded, presented and dropped frame counts separately. Flush requests by revision, use bounded rings and cancel stale work. Use one Goya command contract; desktop, browser, CLI and automation must agree about edit state.
- **P1: daily editorial work.** Maintain immutable asset identities, rational source and timeline timestamps, an explicit track model and a reversible edit journal. Separate project commands, read models, render manifests and exports. A reopened version must not silently use newer source, stale proxies or changed decoder settings.
- **P2: end-to-end finishing and shared work.** Add a shared typed picture/effects graph, explicit colour spaces, an independent audio graph, documented interchange mappings and recoverable output jobs. Separate CPU fallback, GPU qualification and per-platform support. Exercise accessibility and multi-operator conflicts as product features, not as release cleanup.
- **P3: specialist and ecosystem parity.** Qualify deeper colour/VFX/audio, specialist hardware, RAW and broadcast formats, AI and collaboration. Proprietary integrations may need licensing or documented negotiated substitutes; keep them blocked until the requirement actually passes or the user explicitly redefines it.

### Pass/fail rules

1. Preserve original media. Use independent reference frames or waveform comparisons, CRC/hash receipts and exact RGB/PCM for lossless paths. For creative transforms retain a separately identified rendered output. No compactness-for-speed trade: same precision, no larger file for the claimed VVF fast path, or use the verified conventional fallback. Report existing VVF same-bitstream decode acceleration against its separate ≥66% time-reduction gate where claimed.
2. Benchmark on declared target hardware and an owned or licensed corpus: 8/10/12-bit, SDR/HDR, mixed timebases, 4K, overlays, difficult footage and long-form. Run cold and warm, publish hardware/OS/GPU/driver, clip hashes, source frame rate, heap/RSS/GPU memory, startup, seek, dropped frames, audio underruns and any cache or proxy use. Initial VVF decoder memory target ≤512 MiB; report application and GPU memory separately. No full-timeline RGBV intermediate in native interactive qualification. Repeat serious performance claims at least three times.
3. For each capability keep a named owner role, one implementation/evidence PR, fixture revisions and reproducible command, plus independent acceptance where applicable. Open/partial/blocked are not closed. A verified row requires an immutable passing evidence link tied to a source commit; the release gate fails with any open gaps. Delete no rows to make the gate green. Record newly discovered subfeatures against stable IDs. If a proprietary service or deployment platform cannot be tested, show the limitation and keep that row open.
4. Work in a dedicated integration branch, preserve existing project data, preserve codec compatibility and do not upload private footage or buy/rent services silently. Each milestone includes code, tests, migration/rollback notes, updated docs, screenshots and recorded workflows from the actual application where applicable. Run Deliver in strict mode with reports retained. A passing engineering check says the tracking is sound; only the separate release gate can say parity is closed.

## Capability register

| ID | Phase | Benchmark | Capability | Acceptance |
|---|---|---|---|---|
| ST-001 | P0 | Both | Reproducible dependency graph and fresh Linux CI | Build from empty dependency cache at exact pinned revisions; compile actual GScene; run unit and real editor-to-export smoke tests. |
| ST-002 | P0 | Both | Atomic saves, autosave, undo, recovery, upgrade and rollback | Kill or exhaust disk during every write phase; reopen last committed revision; migrate and restore versioned fixture projects without losing edits. |
| ST-003 | P0 | Both | Native responsive 4K timeline, not a fully rendered proxy | Run 10-minute UHD24 exact single-stream reference with zero dropped frames after preroll and no full RGBV materialization; separately report UHD30/60, two layers, playback start, p95 seek and total memory. |
| ST-004 | P0 | Both | Actual Goya workflow state and bounded renderer handoff | Compare command and UI outcomes on the same revision; restart, seek and cancel under pressure, with no stale frame shown as current. |
| ST-005 | P1 | Both | MP4, MOV, MXF, image sequences and common camera codecs | Import vendor-neutral fixtures with H.264, HEVC, AV1, DNxHR, ProRes and WAV where legally available; verify presentation timestamps, metadata and channel layout. |
| ST-006 | P1 | Both | Mixed frame rate, VFR, interlace, rotation and pixel aspect | Conform a mixed-timing timeline against independent frame and audio markers and document field order, resampling, display orientation and exactness boundaries. |
| ST-007 | P3 | Resolve | Camera RAW, supported manufacturers and metadata | Version a capability/licensing matrix and validate exposure, white balance, debayer and changeability on each admitted SDK and sample. |
| ST-008 | P1 | Both | Bins, search, smart filters, metadata, markers and subclips | Find and organise a 10,000-asset fixture without losing IDs, metadata or source ranges across reopen. |
| ST-009 | P1 | Both | Copy-and-verify ingest, relink, proxies, consolidation and offline media | Move the library between roots, reject false matches, relink by stable IDs and export from originals with caches deleted. |
| ST-010 | P1 | Both | Multitrack picture, independent audio, lock/target/sync controls and linked edits | Run scripted keyboard and pointer operations on a mixed 8-video / 16-audio fixture; check reference edit decisions and audio sync. |
| ST-011 | P1 | Both | Source and program monitors, three-point editing, insert and overwrite | Verify explicit source/timeline ranges, track patching, overwrite vs ripple behaviour and one-step undo. |
| ST-012 | P1 | Both | Ripple, roll, slip, slide, trim, snapping and range edits | Compare in/out points, gaps, transitions, linked tracks and undo/redo against golden edit decisions at sequence boundaries. |
| ST-013 | P1 | Both | Markers, nested sequences, compound clips, takes and sequence versions | Reopen and revise nested edits, check cache invalidation and reject cycles without losing references. |
| ST-014 | P2 | Both | Multicam with timecode, waveform sync and live angle switching | Switch four UHD inputs with a reference sync slate, preserve selected audio, and report sustained playback separately from single-stream targets. |
| ST-015 | P2 | Both | Retime, reverse, speed ramps, freeze and optical flow | Check deterministic source mapping and angular/motion edge cases; separate synthesised pixels from exact reconstructions. |
| ST-016 | P2 | Resolve | Cut-page style fast assembly, sync bins and live replay workflows | Time representative interview selects and multicamera sports assembly; validate replay cue and export without making live hardware a requirement for basic editing. |
| ST-017 | P1 | Both | Workspace layouts, shortcuts, contextual help and accessibility | Complete intake-to-delivery using keyboard alone, verify visible focus and screen-reader labels, resize without losing task context, and record authentic workflows. |
| ST-018 | P2 | Both | Timeline navigation, trimming feedback, waveforms, thumbnails and responsive scrub | Replay measured interactions on long timelines; publish p50/p95 input latency, waveform and thumbnail cold/warm costs. |
| ST-019 | P1 | Both | Multitrack mixer, automation, buses, sends, pan and fades | Null-test unprocessed tracks and compare automated effects, stereo and multichannel exports against offline reference. |
| ST-020 | P2 | Both | Audio meters, loudness, dynamics, EQ, repair and plugin host | Run calibrated tone and dialogue tests, verify true peak and LUFS against independent tools, and isolate failing plugins. |
| ST-021 | P3 | Resolve | ADR, Foley, control surfaces, surround and immersive delivery | Record synced ADR takes, route multichannel stems and test hardware/emulated transports; certify/licence immersive formats before claiming support. |
| ST-022 | P3 | Both | Speech and music separation, dialogue enhancement and automatic remix | Compare quality, artifacts, privacy and processing time on a licensed corpus; retain original tracks. |
| ST-023 | P2 | Both | Managed SDR pipeline, scopes, LUTs, curves, keyframes and secondary corrections | Test ramps, primaries, masked corrections and scope readings against reference transforms and measurement tolerances. |
| ST-024 | P2 | Both | HDR, wide-gamut, 10/12-bit and display/output transforms | Validate PQ/HLG tags, linear processing, range conversions and round-trip of unmodified precision per admitted format. |
| ST-025 | P3 | Resolve | Node graph, shot matching, gallery, tracked windows, groups and remote grades | Reproduce grade versions across a scene and conform revised shots while retaining adjustments and reversible node history. |
| ST-026 | P3 | Both | Noise reduction, sharpening, deinterlace, restoration and profiling | Test fidelity, artefacts and processing budgets on reference footage; never advertise them as lossless transforms. |
| ST-027 | P2 | Both | Transitions, masks, motion controls, keyframes, titles, generators and template editing | Compare reference frame sequences, easing, font fallback and alpha behaviour across machines and reopen. |
| ST-028 | P3 | Resolve | Node compositing, keying, roto, tracking, paint, particles and 3D tools | Run tracked green-screen and composite shots, compare independent frame/matte references, and recover failed graph renders. |
| ST-029 | P3 | Premiere | Motion graphics templates and companion-app workflows | Build portable templates and editable handoffs; document unsupported proprietary Dynamic Link and MOGRT behaviours rather than claiming native equivalence. |
| ST-030 | P2 | Both | Transcription, captions, text-based editing and transcript search | Test multilingual timing, edits with speaker changes, review correction and SRT/VTT export while retaining source and consent controls. |
| ST-031 | P3 | Both | Object masks, reframing, silence/filler removal and generative extension | Publish quality/cost/privacy measurements, require review and provenance, and keep every generated sample outside preservation claims. |
| ST-032 | P1 | Both | Queued and resumable export, presets, watch folders and revision pinning | Cancel, interrupt and resume jobs; independently validate metadata, timecode, audio and captions; never publish partial files as complete. |
| ST-033 | P2 | Both | Professional masters, mezzanine, web, HDR, captions and stems | Validate per-format manifests, range, labels, language, channel assignments and device playback against declared targets. |
| ST-034 | P3 | Resolve | Broadcast/cinema packages, source handles, IMF/DCP and hardware IO | Run independent conformance checks and real hardware tests for every claimed target; document certification/licensing blockers. |
| ST-035 | P2 | Both | OTIO, EDL, XML and AAF import/export and conform | Round-trip reference projects against available rival installs; explicitly report unsupported constructs and preserve an interchange loss report. |
| ST-036 | P3 | Both | Effects/audio/VFX interchange, plugin SDKs, scripting and storage APIs | Qualify plugin isolation and API versioning; verify at least one production-like round trip for each supported ecosystem path. |
| ST-037 | P2 | Both | Shared project access, bins, locks, permissions and offline reconnection | Simulate two concurrent editors, partition/reconnect and role changes; prove no lost edits or stale ownership. |
| ST-038 | P3 | Both | Review, comments, approvals, cloud/shared storage and audit | Validate frame-anchored comments across revisions, permission revocation, conflict reconciliation, access isolation and auditable recovery. |
| ST-039 | P2 | Both | Installers, update/rollback, GPU/driver fallback and platform QA | Run clean tests on supported Linux, Windows and macOS matrices; record unsupported hardware, signed builds and rollback per platform. |
| ST-040 | P1 | Both | Diagnostics, crash reporting, sandboxing, privacy, dependency and licence inventory | Inject malformed media and resources failures; check bounded parsing, default-private logs, SBOM, signed release artefacts and recovery. |
| ST-041 | P2 | Both | Long-form scale, reliable background jobs and cache management | Exercise eight-hour media, multi-day project history and pressure on memory/disk; verify no project-state corruption and deterministic cleanup. |
| ST-042 | P3 | Both | Localization, enterprise deployment, help, support and lifecycle | Qualify locale/UI layout, diagnostics bundle, install/rollback playbooks, backward compatibility and point-release support. |
| ST-043 | P3 | Resolve | Photo finishing, stereo, immersive edit and specialised surfaces | Inventory currently documented Resolve modules, validate representative photo/stereo/immersive workflows, and isolate from canonical 2D playback. |
| ST-044 | P3 | Premiere | Media Encoder, After Effects, Audition, Frame.io and partner extension workflows | Define functional outcomes individually; demonstrate alternate interoperable paths and retain unresolved exact vendor integrations as blocked. |
| ST-045 | P1 | Studio | Range decode, sample-exact masters and no growth for block-reuse exports | Compare untouched compressed blocks, exact decoded RGB and PCM, peak RSS and file size against best approved same-precision baseline with fallback on regression. |
| ST-046 | P3 | Studio | Spatial/depth timeline and verified canonical separation | Edit depth without modifying canonical RGB; check provenance, occlusion confidence, playback fallback and exact output across versions. |

The [machine-readable ledger](parity-gaps.json) carries live status. Before claiming full parity, crosswalk each current vendor guide section and listed integration to a ledger row or a new subfeature ID. Run comparative editorial, long-form documentary, mixed-camera broadcast, VFX/colour round trip, multilingual-caption, multichannel audio, archive and collaborative review workflows. Passing the same reference task is evidence of workflow parity, not equivalence to every specific vendor implementation.

## Reference scope

- [Blackmagic DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve), [Resolve 21.1 reference manual](https://documents.blackmagicdesign.com/SupportNotes/DaVinciResolveReferenceManual.pdf), [Resolve 21 new-feature guide](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_21_New_Features_Guide.pdf).
- [Adobe Premiere help and reference](https://helpx.adobe.com/premiere-pro/user-guide.html), [ingest and proxies](https://helpx.adobe.com/uk/premiere/desktop/organize-media/ingest-proxy-workflow/ingest-and-proxy-workflow.html), [Productions](https://helpx.adobe.com/uk/premiere/desktop/collaborate-with-others/collaborate-using-productions/configure-productions-settings.html), [export settings](https://helpx.adobe.com/premiere/desktop/render-and-export/export-files/overview-of-export-settings.html).

## Running the gates

From the Studio checkout, install the pinned Deliver CLI and run:

```sh
cargo install --locked --git https://github.com/elci-group/deliver.git --rev 8560413a659e1d28171a72551bf11b68b9f54a03 deliver
deliver --spec deliver.toml --strict --format json
deliver --spec deliver-release.toml --strict --format json
```

The first command validates tracking on every build; the release check deliberately exits 1 while any parity row remains unverified. Keep the two CI meanings separate. At each milestone, attach the actual acceptance logs and measurements, not merely the ledger check result.
