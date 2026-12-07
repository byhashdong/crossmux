# Plus sleep cover — editorial specification

## Recommendation: Open Margin

Treat the surface as the opening page of a personal reading journal. A short horizontal rule establishes the reading origin. Two serif lines carry the complete sentence, with the comma naturally separating the clauses. The signature closes the composition on the same optical left edge. No title, reading statistics, emblem, border or invented authorship is added.

The design is intentionally quiet at the actual approximately 57.9 × 103.0 mm active area. Noto Serif Regular at 52 native px has roughly 3.2 mm capital height; this is readable body-sized lettering at a normal reading distance, rather than a headline scaled to dominate a desktop preview. The text's 76 px baseline step gives breathing room without splitting the sentence into unrelated objects. The 64 px rule is 5.4 mm long and 3 px thick. At 300 ppi, the signature's 173 × 72 px actual ink is approximately 14.6 × 6.1 mm.

All coordinates are portrait logical pixels, origin top left, canvas 684 × 1216. White is paper; black is ink. Graphic stroke thickness is 3 px. Font outlines retain the source typeface, including fine serif details; no grayscale or dithering is present in delivered panel previews.

| Element | Geometry |
|---|---|
| Editorial margin | x = 104 px, or approximately 8.8 mm |
| Rule | x 104–167 inclusive; y 412–414 inclusive |
| First clause | “One more page,”; Noto Serif Regular 52 px; left x 104; baseline y 494; text bounds (104,456)–(494,507) |
| Second clause | “another world.”; same typeface and size; baseline y 570; bounds (104,530)–(474,571) |
| Terry bitmap | Unchanged 192 × 80 px source at (95,654); actual ink (104,658)–(277,730) |
| Whole ink envelope | Approximately (104,412)–(494,730) |

The ink envelope is above the geometric midpoint by approximately 37 px: it reads as a page, while leaving a long unoccupied foot. The signature's source has 9 px left whitespace; placing the bitmap at x 95 aligns its actual ink with x 104. This optical correction matters more than centering the bitmap rectangle. The first line ends about 190 px from the right screen edge; the deliberate extra open right margin makes the composition directional and personal.

## Distinct simpler alternative: Quiet Center

Noto Sans Regular, 42 px. First baseline y 512, left x 182; second baseline y 578, left x 196. Baseline step 66 px. Bounds are recorded in measurements.json. Center each line independently by its actual advance. Place the unchanged 192 × 80 px signature at (246,678), actual ink approximately (255,682)–(428,754). No rule. This gives an even, neutral reading rhythm, less editorial character and a smaller typographic voice. Recommend Open Margin because its aligned text and autograph form a stronger personal identity.

## Evidence and device contract

The source profile in freeink-sdk/libs/hardware/BoardConfig/include/BoardConfig.h:1858–1910 identifies a 1216 × 684 native Plus panel and portrait mounting, giving the 684 × 1216 logical canvas used here. The portrait insets are 2/2/12/2; the source explicitly calls the bottom inset an estimate. This is not an X3/X4 device shell. The prototype skill's source-priority, native-coordinate and guide principles are applied; its incompatible X3/X4 template is intentionally not reused.

src/components/UITheme.cpp:310–331 currently uses UI_12_FONT_ID, centers one slogan line with its signature, and plots the signature through renderer.drawPixel so rotation works. That construction explains why a dedicated composition needs an explicit multiline hierarchy. The supplied TerrySignature.pbm is retained pixel-for-pixel, with no rescaling, tracing, font replacement or outline alteration. The PNGs are mode 1 monochrome at native size; HTML embeds those PNGs directly and makes no network request.

## Implementation budget and path

These are design artifacts, not installed firmware fonts. Repository TTFs are used only by the offline builder. Do not bundle the source TTF or add a runtime font family for this fixed sentence. A byte-aligned 392 × 320 px 1-bit crop at screen (104,412) is included as 01-open-margin-392x320.pbm. Its pixel payload is exactly 15,680 bytes, excluding the tiny PBM header. Bake only its pixel bytes into a const firmware asset and draw through GUI / the renderer into the existing framebuffer, preserving orientation. This raster option also locks the line breaks and exact typography. The crop includes the unchanged signature pixels, so no second signature should be drawn. Existing signature storage can remain for other uses.

Latest parent-measured firmware headroom is 126,656 bytes; 15,680 payload bytes consume about 12.4% before linker alignment and metadata, leaving approximately 110,976 bytes. These are arithmetic budget estimates, not a measured new firmware build. A full-panel 103,968-byte bitmap would consume most remaining Flash and is unnecessary. No extra framebuffer or dynamic allocation is required: constant asset reads and drawPixel calls can use bounded scalar locals. Confirm linker placement in Flash and final binary headroom before claiming zero DRAM overhead. The unchanged existing panel framebuffer remains the render target.

For responsive layouts beyond this Plus portrait target, recompose from renderer oriented metrics and safe content bounds; do not transplant these absolute Plus coordinates into shared device code. Any user-visible dynamic copy must retain the normal tr() localization contract; this fixed requested English artwork is not a new general-purpose text renderer.

## Review and reproduce

Run `/tmp/pdfvenv/bin/python design/sleep-cover-v2/build.py` from the repository. Requires Pillow and the repository source TTFs; it writes only this design directory. Open index.html locally. Inspect at native 100%, 50%, and approximate physical scale with safe guides toggled. CSS physical mode assumes 96 CSS px/in and 300 device ppi; monitor density and browser zoom make it approximate, not CAD-calibrated. Print or device display is required for true size judgement.

Before firmware acceptance, show the composition on actual Plus glass under normal reading light. Check serif hairlines, signature fidelity, crop rotation, visible margins and bottom bezel clearance. Verify the exact copy including comma and period, plus the complete 192 × 80 signature against its source. Check binary size and heap/largest-block readings around sleep entry; the intended implementation introduces no heap allocation. The original design delivery preceded firmware integration; see the implementation record below. Hardware acceptance remains pending.

## Firmware implementation (Open Margin approval)

`src/components/UITheme.cpp::drawSleepSlogan` now uses the approved 392 × 320 crop on Plus when the localized slogan still equals the approved English sentence. It draws zero-bit ink from `src/images/OpenMarginSleepCover.h` through the orientation-aware `renderer.drawPixel`, inside the existing physical PixelScope. It never invokes the rectangular bitmap blit. The old Terry asset is retained for live-copy fallback; the fixed artwork already contains the signature and draws it only once.

The origin derives from `getContentArea`: left margin is 15% of safe width, rounded to nearest pixel, and top is 410/1202 of safe height, rounded. Both margins clamp so the complete unscaled crop fits. On the approved 680 × 1202 safe area this reproduces screen (104,412) exactly. A smaller content area or changed localized sentence uses the registered live font and old signature; signature plotting is clipped to safe content bounds. Other orientations preserve glyph pixels and derive margins from their oriented safe areas.

Regenerate the header with `python3 scripts/gen_open_margin_sleep_cover.py`. It reads the approved PBM using only Python's standard library, validates the dimensions and exact payload length, and complements each byte: PBM uses one for black while the firmware asset uses zero for ink. The generated array has a compile-time 15,680-byte size assertion. No framebuffer, dynamic allocation, runtime font family, or runtime asset file is added. Final Flash/DRAM placement and image headroom must be established from the actual firmware linker output.

Run `/tmp/pdfvenv/bin/python test/test_open_margin_sleep_cover.py` (or any Python with Pillow) and `python3 test/test_sleep_refresh.py`. The first compiles the production UITheme method against a recording renderer and compares every native output pixel to both the approved PNG composition and PBM crop, then exercises the production renderer coordinate transform in four rotations, inverted polarity, small bounds, and changed-copy fallback. The second compiles the production sleep methods and checks both Plus and shared-target routing/refresh ownership. Hardware acceptance remains necessary for physical serif readability and actual panel rotation. Existing LIGHT uses black ink on white paper; existing DARK inverts the same frame. The single full refresh and SDK cleanup policy are unchanged by the artwork.
