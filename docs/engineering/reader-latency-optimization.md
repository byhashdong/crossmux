# Reader latency and bounded background work

Status: first-stage implementation complete; focused host checks, independent
review and Plus firmware build passed. Physical acceptance pending.

## Problem and evidence

A connected Metalio E-Ink4 Plus produced the following serial measurements on
2026-12-05. These are individual samples, not median/P95 results:

| Operation | Measured time |
| --- | ---: |
| Load uncached chapter 5 to completed first-page render | 12,539 ms |
| Chapter parsing/layout, 5,946-byte XHTML, six pages | 10,116 ms |
| First emitted page, relative to chapter-load start | about 4,845 ms |
| First-page render after chapter build | 2,178 ms |
| Cold image page render | 6,247 ms |
| Image extraction/decode preparation within that render | 1,604 ms |
| Base-page rendering within that render | 2,671 ms |

Serial evidence is retained locally at `/tmp/crossmux-diagnosis/serial.log`.
Earlier boot evidence at `build/weread-prefetch/upgrade/boot-renew.log` shows a
14,691 KiB Microsoft YaHei TTF, 18 pt, streamed from SD with a 1 MiB source-prefix
cache. This historical boot does not establish the current device/source identity.
A baseline/candidate hardware comparison must identify both binaries explicitly.

## Existing architecture and bottlenecks

The main loop samples input, runs the active Activity and handles power/lifecycle.
ActivityManager owns one render task; supported multicore builds pin it to core 1.
RenderLock protects shared rendering state. HalStorage serializes SD operations.
The renderer and image probes/decoders can share a framebuffer through scoped
loans. Background layout therefore cannot safely become an unconstrained second
renderer merely by creating another FreeRTOS task.

The cache hierarchy separates book metadata, extracted chapter XHTML, section
layout, font source bytes, glyph pixels and decoded image pixels. A section-cache
hit avoids layout, but not necessarily font/image loading or framebuffer drawing.

The relevant baseline paths are:

- `src/activities/reader/EpubReaderActivity.h`: foreground build batches of eight
  pages and background batches of two pages.
- `EpubReaderActivity::renderBook()`: builds a missing target under the render
  lock. A six-page chapter completes within the first eight-page batch.
- `EpubReaderActivity::loop()`: optional font warming and `updateChapterBuild()`
  precede touch handling; another background-build path runs after input handling.
- `Section::buildSomeMore()`: checks the page quota/cancellation only after
  `ChapterHtmlSlimParser::parseStep()` returns. One step reads 1 KiB of XHTML;
  callbacks can perform substantial layout and font work before returning.
- Routine TTF chapter builds and cold image decode call full font-cache release.
  This can discard a working set that must immediately be loaded again.
- `TtfEpdFont::faultGlyph()` loads fractional metrics and rasterizes on a miss.
  A future change can reduce duplicate font loading, but must preserve exact
  fractional advances, kerning, fallback, style and size behavior.

## Design constraints

1. Keep the C3/no-PSRAM behavior safe; the current experiment targets Plus.
2. Add no task, task stack, full-chapter copy, full-screen cache or larger glyph
   budget in stage 1. Reuse existing parser, glyph caches, render task and HAL.
3. Distinguish internal RAM, internal/DMA largest blocks and PSRAM. PSRAM cannot
   replace every internal allocation. Admission thresholds are heuristics, not
   reservations or proof that a later allocation succeeds.
4. Preserve full reclamation for OOM, MemoryManager pressure, network transitions,
   sleep and existing recovery paths. Do not change the meaning of
   `FontCacheManager::releaseSdFontCaches()`; its callback also destroys TTF
   size variants before per-font reclamation.
5. Keep framebuffer ownership, render/storage lock ordering and font eviction
   locks intact. No ordinary draw may run during an exclusive framebuffer loan.
6. Preserve page/anchor/content-offset restoration, percentage navigation,
   partial-cache persistence and Bluetooth lifecycle. Do not change on-disk
   layouts or delete reading progress; no cache-version bump is required.
7. Cancellation is cooperative. A timer checked after an expensive parser step
   is not a hard upper bound on input latency.

## Stage 1: target-first scheduling and admitted cache retention

### Foreground

Build only until the requested page/anchor/content offset is available, using
single-page batches for ordinary navigation. Retain intentional full-section
construction for percentage jumps. Apply the policy to initial and extension
builds so the fast path does not disappear at a partial-cache watermark.

This reduces surplus foreground work; it does not guarantee a fast first page.
The cold first page already required several seconds in the baseline.

### Background

Prioritize input, pending turns, overlays and lifecycle actions over speculative
layout. Schedule optional work after handling input, using existing execution
contexts. Continue partial-build resume and heap/Bluetooth admission without
starting speculative layout ahead of touch handling.

Background work uses a one-page quota and an 8 ms cooperative elapsed-time yield request,
and check physical buttons/touch and pending foreground work at safe boundaries.
Avoid unbounded drains. Keep a single active section/parser. The parser-step
boundary remains the stage-1 worst-case limit; a resumable line/paragraph layout
state machine is a later change if measured steps still cause visible stalls.

### Routine font retention

On the admitted Plus path only, retain existing font caches at chapter and cold
image transitions with at least 64 KiB internal free, a 32 KiB internal largest
block, 2 MiB PSRAM free and a 1 MiB PSRAM largest block. These conservative
initial thresholds require physical validation. Otherwise use existing full release. Log the decision and
heap snapshots so preservation is observable. Do not allocate additional caches.

This is a bounded retention policy, not unconditional preservation. A later
allocation/MemoryManager pressure event must still be able to evict glyphs.
The image path needs the same policy; optimizing only chapter startup would
allow the first illustration to discard the newly prepared glyph working set.

## Later stages

- Separate layout metrics from rasterized glyph lifetime, or combine FreeType
  metric/raster loads while retaining exact fixed-point values and pixel parity.
- Instrument font read offsets, bytes, calls, glyph/kerning misses and evictions
  before adding a bounded PSRAM tail/table cache. The existing 1 MiB prefix and
  glyph arena solve different problems. A complete roughly 14.35 MiB font cannot simply
  be loaded into the observed 11-12 MiB of free PSRAM.
- Prepare at most one next section after current-section completion; invalidate
  speculative work on font/layout/book changes and cancel on foreground demand.
- Warm next-image extraction/decoded `.pxc` during idle. Read Pico's existing
  idle page cache has different target and grayscale capability gates; do not
  enable it on Plus by changing a macro without ownership/cancellation tests.
- Only introduce another task after page preparation owns its mutable state and
  no longer competes for the live framebuffer/font objects throughout a long
  operation. Publish complete results with generation identities rather than
  exposing an actively mutated page to rendering.

## Verification and rollout

Host checks must cover target-first batches, input precedence, cancellation and
budget boundaries, retained partial/Bluetooth behavior, and cache admission at
thresholds and missing/low PSRAM. Keep existing full-release and TTF persistence
checks. Build the Plus firmware and relevant host/parser tests; host tests do not
establish display quality, actual timing or low-memory device stability.

Before flashing, preserve the current firmware/recovery evidence and progress.
Use the same device, SD, book, font, layout and radio settings for baseline and
candidate. Change one experiment at a time. Cold runs invalidate only the selected
book's relevant rebuildable cache; retain progress. Warm runs retain that cache.

Capture at least 30 turns per representative mode: cold/warm chapters, text,
cold/warm images, forward/back, anchor/percentage jumps and partial-cache resume.
Record input-to-first-visible and final-gray completion median/P95, parser-step
and lock-held maxima, cooperative cancellation delay, and internal/DMA/PSRAM
minimum free and largest blocks. Record binary hashes and actual font settings.
Exercise touch/menu/exit during work, font/rotation changes, BLE, sleep/wake and
repeated book entry/exit. Reject crashes, wrong/missing text, stale frames,
progress loss, sustained memory loss or a material interaction regression.

No measured speedup, hard response bound or stability acceptance is claimed until
these device checks pass. The first candidate is a development build, not a
validated release.

## First-stage verification record

- Production `updateChapterBuild()` and `backgroundBuildTick()` compiled and
  executed with collaborators in C3/BLE and non-C3 configurations. Threshold,
  timer wraparound, input/lock/overlay gates, partial-window resume/suspend,
  framebuffer-loan repaint and failure dispatch checks passed.
- Existing production failure-handler checks passed for PSRAM/no-PSRAM modes.
- All 14 FontCacheManager host tests passed; four TTF cache persistence checks
  passed. Scoped clang-format 21 and whitespace checks passed.
- Independent review found no actionable regression. These tests substitute the
  actual parser, BLE stack and allocator; they do not verify device stability.
- The broad local CMake configure attempted an unrelated dependency download and
  was stopped. An empty `ctest` listing is not counted as test success; the
  relevant tests above ran directly against production methods/sources.
- `metalio_eink4_plus` compiled and linked successfully with the isolated S31
  toolchain. Reported static RAM: 122,036 / 327,680 bytes (37.2%); application
  Flash: 6,420,684 / 6,553,600 bytes (98.0%). Static size is not a runtime peak
  measurement, and Flash expansion space is limited.
- Candidate binary, build log, source-overlay hash and verification manifest are
  retained locally in `build/reader-latency-stage1/` (ignored build artifacts).
  The build checkout starts at `be89a88` and applies an overlay containing local
  renewal changes plus this implementation; identify the candidate by its binary
  hash rather than its generic Git-derived version label.
- On 2026-12-05 the candidate was written to inactive app1 after a fresh full
  16 MiB backup. Independent full-flash readback matched the candidate and
  confirmed all regions outside app1 unchanged before committing its OTA selector.
  Bootloader and partition table matched the build. Startup display and OTA
  confirmation succeeded with the original Microsoft YaHei 18 pt font.
- Interactive performance/pressure acceptance and the broader hardware-target
  firmware matrix remain unverified. See the local artifact manifest and
  `device-test/runtime.log` for continuing physical evidence.

### Preliminary physical findings, 2026-12-05

The first new uncached chapter (index 6, 5,016 bytes) emitted page 0 after
1,448 ms; the first page finished rendering 7,272 ms after load start, before
remaining pages were built. Its cold image contributed to a 5,651 ms render.
A background main-loop interval reached 2,574 ms. Target-first scheduling is
working, but stage-1 latency acceptance is **not met**: a parser step still
blocks far beyond the cooperative budget. Full matched cold/warm comparisons
and user-visible correctness/pressure acceptance remain pending.

The routine image gate correctly reclaimed caches at 62,704 bytes internal free
and a 32,756-byte largest block. The observed internal minimum was 24,180 bytes,
with no fatal marker in this short session. This is not evidence for lowering
thresholds or claiming long-run memory safety. See the ignored local
`build/reader-latency-stage1/device-test/TEST-REPORT.md` and runtime log.

## Stage 2: shared glyph loading and callback-level parser suspension

Status: host verification and independent review passed; firmware build and
physical comparison in progress. Stage-1 behavior and
resource admission remain in place; no relaxed heap thresholds or larger caches.

`FtFont` now exposes a combined metrics/raster operation so the adapter can
retain the exact pre-render fractional advance while loading a cold glyph once.
Existing separate APIs and failure retry behavior remain available. Host tests
compare all pixels/metrics with the old two-call sequence for regular/bold/italic,
monochrome, hinting, fractional sizes, variable and CFF fonts. Streamed fixture
reads/bytes were halved; this is a mechanism test, not a device speed guarantee.
No font object fields, buffers, caches or allocations are added by this change.

`ChapterHtmlSlimParser` now uses Expat's resumable `XML_StopParser(XML_TRUE)`
and `XML_ResumeParser` at completed XML callbacks. `Section::buildSomeMore()`
passes its page quota and existing yield check through a short-lived stack
context. This prevents unrelated callbacks in the rest of the same 1 KiB input
from running after quota/deadline/input demand. The parser resumes retained
input before reading again, including a suspended final buffer. Borrowed yield
pointers are cleared before returning; stop/OOM still abort rather than resume.
There is no task or chapter copy and the existing Expat buffer is reused.
The parser adds two booleans and two pointers; its existing bounded heap object
grows only by these fixed fields/alignment. The Section call adds a small fixed
stack context. Long paragraph/table callbacks and finalization remain atomic;
this does not establish an 8 ms upper bound. A slow-slice diagnostic records
remaining overshoot on hardware.

Tests must exercise repeated suspension including EOF/empty elements/UTF-8,
malformed input, stop while suspended, and byte-identical completed section
cache, visible text and notes compared with an uninterrupted parse. Existing
partial cache and failure suites remain required. No persistent layout or
pagination algorithm changes are intended; no cache-version bump is made.

The SDK submodule has local source edits: its commit ID alone cannot reproduce
stage 2. The candidate source overlay/manifest must include all dirty SDK files
and their hashes. Preserve stage-1 binary/backup/logs for rollback and comparison.

Stage-2 host results: 209 parser/upstream tests passed, including byte-identical
complete cache/text/footnotes under repeated suspension, plus existing partial
and OOM paths. Reader scheduling/failure checks passed in C3/non-C3 and
PSRAM/no-PSRAM variants. SDK font rendering, ligature (37) and GPOS (105) suites
passed; combined metric/pixel parity includes variable SFNS and CFF STIX fixtures.
The TTF adapter test passed with ASan/UBSan. Fixture stream reads and bytes were
exactly halved in these runs; no end-to-end latency percentage is inferred.
Independent review found no actionable defect. Scoped formatting and whitespace
checks passed. Physical timing and pressure acceptance remain pending.

The parser suite was additionally built against the firmware's bundled Expat
2.7.3 with `XML_GE=0` and `XML_CONTEXT_BYTES=0`: all 209 tests passed.
The isolated firmware workspace required repairing copied `.pio-link` cwd
records and populating the pinned epdiy/lucide SDK submodules; initial build
failures from stale/missing dependencies are not counted as successful builds.
No shared/original workspace dependencies were modified.

Stage-2 Plus firmware compiled and linked successfully after repairing isolated
build dependencies. Static RAM remains 122,036 bytes (unchanged from stage 1).
Reported Flash is 6,420,992 bytes, an increase of 308 bytes, within the existing
6,553,600-byte application partition. This does not measure the small parser
object/stack state at runtime; physical pressure checks remain required.

Stage-2 candidate was flashed to inactive app0 on 2026-12-05 after a fresh
16 MiB backup. Full readback matched binary SHA-256 and all regions outside
app0 were unchanged before committing OTA sequence 5 in sector 0. Stage 1
remains in app1. Bootloader/partition table matched; startup display and OTA
confirmation succeeded with Microsoft YaHei 18 pt. Interactive timing and
pressure results are pending in `build/reader-latency-stage2/device-test/`.

### Stage-2 preliminary physical results

The user reports noticeably improved experience. This snapshot recorded 12 page renders ranging
1,704-5,463 ms. New chapter7's text-first display completed2,821ms after
load start; it is not comparable as a speedup percentage to stage1's
image-first chapter6. Background slices measured17-338ms, versus one
2,574ms background activity interval in stage1; workloads differ and
callbacks still exceed8ms. No hard bound/P95 claim is made.

Chapter6/page0's BW-render phase was essentially unchanged (2,487 vs
2,495ms). Host font-read reduction did not establish equivalent device
render acceleration. Image pages still require around4-5s. Minimum sampled
internal free was25,860bytes with no fatal marker in this short session;
long-run memory/stress acceptance remains pending. Local complete evidence:
`build/reader-latency-stage2/device-test/TEST-REPORT.md`.

## Stage 3: Plus next-page JPEG/PNG cache preparation

Status: isolated/combined host tests and independent review passed; integrated
`develop` firmware build and physical acceptance pending.

The Plus uses ActivityManager's existing render task idle hook once after
400 ms. It prepares only cold images of the next laid-out page in the current
completed section. A building section, stale render identity, overlay, pending
activity switch, font prompt or cancelled generation skips optional work.
The identity includes section/render generation, page, font/layout and drawing
settings. Main input snapshots cancel Plus idle work before any handler can
wait for RenderLock. There is no new task or whole-chapter queue.

One lazily allocated PSRAM-only frame backup (103,968 bytes on this panel)
preserves the live framebuffer during the existing decoder scratch loan. It
is reused and released on reader exit; there is no internal-RAM fallback or
text-plane allocation. A runtime-sized frame cannot fit on the task stack.
Internal free/largest-block and PSRAM reserves are checked before page load,
after its retained allocations, and after backup allocation. Failure after
allocation releases the optional backup. Memory pressure skips predecode.
PNG input buffers retain their existing bounded/fallible PSRAM policy.

Only JPEG/PNG decoders currently implement cache-only output and cooperative
cancellation. Cold GIF/unsupported pages are rejected before extraction or
framebuffer loans, including mixed supported/unsupported pages. The shared
`warmImages` guard also prevents those formats entering other idle callers;
foreground GIF rendering is unchanged. This restriction and post-load reserve
checks were added after independent review found the unsafe paths.

The normal foreground image path consumes the resulting `.pxc` cache. Display
quality and grayscale waveform are unchanged; pixel caches are not full-page
render caches. Success/failure/cancellation restores the frame/mode after the
loan ends, releases transient image pixels and removes interrupted cache output
through existing decoder cleanup. No TTF working-set clear is added.

Verification: Plus production-method tests (2), Pico cache tests (5), image
PSRAM I/O test and bundled parser/upstream tests (209) passed. New cases cover
unsupported formats and heap loss inside page loading/backup allocation.
Pinned production PNG/JPEG callback cancellation passed. Full physical PNG,
JPEG, mixed-page cancellation, optical quality, latency and memory measurements
remain pending; the upstream image PR remains Draft. A single early idle
attempt may skip an unfinished section; later foreground renders provide the
next opportunity. No hard cancellation or page-turn time is promised.
