# Exact local GBR-style preview: real 4K qualification

Two frames (indices 0–1) of real UVG-VCM Highway footage at 3840×2160 were measured from a fixed VVF artifact, previously encoded from **normalized RGB8**. Reconstruction and all checks compare against that RGB8 reference; this is not a claim about reproducing the source YUV exactly. Reproduction uses an SQLite read-only snapshot and a private copy of the fixed native VVF.

The bounded pipeline compares repeated canonical Studio range delivery against the current opt-in recipe hook (including recipe preparation and verification and any fallback) and against an optimistic exact raster cache (including a full native population, then in-memory replay). One logical CPU was used to stress local contention; not a physical low-end device or hardware/renderer test. Timing excludes initial project and asset hash preparation common to all variants. Timing is development-host wall clock, one run per configuration. The window is only one two-frame pair. An independent preparation for each frame shows whether the pair-level first refusal masked an eligible second frame.

No recipe admitted means negative evidence for these candidates on this real sample, not a verdict on every possible GBR representation. The baseline remains canonical; no default changes. A separate post-decode fast rejection witness compares the first two scanlines: differing rows disprove both local candidate families (a solid image or one repeated scanline). This avoids full candidate construction after a canonical frame already exists, not the underlying VVF decode. It is an evidence probe only, not a shipping optimization.

## Measured result

- Canonical, two independent replays of the pair: **85,152.1 ms**.
- Warm raster cache: **36,412.6 ms** including native fill, retaining 49,766,400 RGB bytes.
- Existing recipe path: **95,622.1 ms** including 18,403.6 ms prep, plus canonical fallback for both replays. Zero admitted uses.
- Frame 0: independently refused; 24,883,200 comparison-budget bytes. Twenty post-decode witness attempts took 29.7 µs versus 62.6 ms to construct/compare current candidates. The decisive witness uses no more than 23,040 bytes.
- Frame 1: independently refused; 24,883,200 comparison-budget bytes. Twenty post-decode witness attempts took 30.0 µs versus 67.8 ms to construct/compare current candidates. The decisive witness uses no more than 23,040 bytes.

All visible picture samples reconstructed by the tested native route and controls matched the normalized RGB8 exactly. Keep default unchanged and do not offer speculative preparation on unknown 4K material by default.
