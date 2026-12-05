# Personal develop integration

This branch builds the complete active personal firmware. It includes session
renewal and resumable whole-book caching, target-first/cooperative pagination,
Plus routine font retention, combined TTF glyph loading and bounded Plus JPEG/PNG
image predecode. The closed on-demand chapter-reading/background-download design
(PR #483) is deliberately excluded.

The SDK is pinned to the tested commit on the personal `byhashdong/freeink-sdk`
fork; its tracking branch is `develop`. Ordinary recursive checkout uses the
pinned SHA. Do not replace the SDK with upstream main while expecting this
firmware to retain the combined glyph API.

Build the Plus using an isolated S31 PlatformIO Core directory as documented in
[build-system.md](build-system.md). Artifacts must record `git rev-parse HEAD`,
`git -C freeink-sdk rev-parse HEAD` and the firmware SHA-256. Use a clean source
checkout; do not reconstruct release firmware from unrelated dirty overlays.

The individual optimization PRs remain independent review units. This integration
branch retains their complete combined behavior and the active WeRead fixes.
Physical image-predecode acceptance remains experimental until the recorded
cold/warm, cancellation and memory checks pass.
