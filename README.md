# grokbot-video-pipeline

Turn a short JSON recipe into a finished **vertical 1080x1920, 30 fps** video for TikTok, Reels or Shorts, rendered locally with [HyperFrames](https://github.com/heygen-com/hyperframes), GSAP and FFmpeg. No paid credits, no browser automation, no cloud rendering.

It solves the repetitive part of short-form production: keeping one visual system while rotating layouts and credit placement, dropping in a real screen recording (or a synthetic placeholder while you don't have one), exporting a platform-safe MP4, and checking the result automatically before anyone reviews it.

## Features

- **Recipe-driven CLI.** One JSON file describes template, duration (15-18 s), palette, copy, credit position, media and audio.
- **3 modular templates** written as plain HTML/CSS/GSAP.
- **Rotating author credit**: `opening`, `middle` or `closing`, shown exactly once.
- **Smooth GSAP transitions.** Outgoing text is fully gone before incoming text starts, so two half-faded texts never overlap. The split template swaps scenes behind a closed curtain.
- **Screen recordings or placeholders.** Use your own capture, optionally cut into scenes that are retimed to fill the demo block, or let FFmpeg draw a synthetic three-beat placeholder (open, ask, answer) so the pipeline runs out of the box.
- **Safe export.** H.264 High, `yuv420p`, 30 fps, AAC 48 kHz stereo, `+faststart`, with audio fade-in and fade-out. Renders run with `HYPERFRAMES_NO_TELEMETRY=1`.
- **Automated QA.** Resolution, fps, codec, pixel format, faststart, duration bounds, audio, black frames (`blackdetect`), and a text guardrail linter (forbidden terms and required brand/credit strings).
- **Contact sheet.** A PNG grid with one frame every 1.5 s (configurable) and timestamps, for frame-by-frame review.

## Architecture

```text
examples/*.json ──► render_video.py ──► validate config + guardrails
                         │
                         ├─► FFmpeg: prepare screen recording or draw placeholder
                         │           (shock_zoom also gets an intro clip)
                         ├─► templates/<template>.html + recipe ──► .work/<name>/project/index.html
                         ├─► HyperFrames render (headless Chrome, GSAP timeline) ──► render_raw.mp4
                         └─► FFmpeg normalize + audio fades ──► out/<name>.mp4
                                                                  │
qa_check.py ◄─────────────────────────────────────────────────────┘
   ├─► ffprobe checks, blackdetect, text guardrails
   └─► contact sheet PNG (Pillow)
```

## Quickstart

Requirements: Python 3.9+, Node.js 18+, FFmpeg/ffprobe on PATH.

```bash
git clone <your-fork-url> grokbot-video-pipeline
cd grokbot-video-pipeline
npm install                 # hyperframes + gsap
pip install -r requirements.txt   # Pillow, for contact sheets

# Render a demo with synthetic placeholder media
python3 pipeline/render_video.py --config examples/demo_shock_zoom.json --out out/demo_shock_zoom.mp4

# Check it and build the contact sheet
python3 pipeline/qa_check.py out/demo_shock_zoom.mp4 --config examples/demo_shock_zoom.json
```

Use your own screen recording:

```bash
python3 pipeline/render_video.py --config examples/demo_editorial.json \
  --screen-recording path/to/my_capture.mp4 --out out/editorial.mp4
```

To pick scenes from a longer capture, add them to the recipe. Each scene is retimed to fill an equal share of the demo block:

```json
"scenes": [
  { "start": 1.0, "end": 4.0 },
  { "start": 6.5, "end": 11.0 },
  { "start": 20.0, "end": 25.0 }
]
```

Other useful flags: `--dry-run` (build the HyperFrames project without rendering), `--no-placeholder`, `--audio ambient|silence|file|none`, `--intro-clip` (shock_zoom), `--work-dir`. If HyperFrames is installed elsewhere, set `HYPERFRAMES_BIN` or pass `--hyperframes-bin`.

## Templates

| Template | Look | Motion | Best for |
|---|---|---|---|
| `shock_zoom` | Full-bleed intro clip, phone mockup with accent border, light sweep | Intro zooms slowly and dissolves, phone scales in, gentle zoom pulse | Strong openings and product reveals |
| `editorial_parallax` | Left-aligned typography, parallax columns, offset accent shadow | Text slides in from the left, phone drifts from the right, lateral light sweep | Explainers and contrast hooks |
| `split_duel` | Two half panels side by side with labels and a VS badge, then a single verdict phone | Panels slide in from both sides, vertical curtain closes and opens on the verdict | Comparisons and head-to-head stories |

Every template shares the same block order: opening hook, demo (screen), middle bridge card, closing card, plus a small disclaimer line. Block boundaries scale with the duration.

## Recipe format

```json
{
  "template": "shock_zoom",
  "duration": 17.5,
  "author_position": "opening",
  "palette": { "background": "#0D1117", "background_alt": "#161B22", "accent": "#22C55E", "text": "#FFFFFF", "muted": "#9CA3AF" },
  "copy": {
    "author": "Alex Rivera presents...",
    "kicker": "Product demo",
    "hook": ["Too many tabs open?", "Ask once."],
    "headline": "Focus app",
    "badge": "Live walkthrough",
    "summary": ["One question in", "One clear answer out"],
    "bridge_kicker": "Available on",
    "bridge": "Web · Desktop · Mobile",
    "closing": "Less switching.\nMore doing.",
    "handle": "@your_channel",
    "disclaimer": "Demo copy. Replace with your own brand text."
  },
  "screen_recording": null,
  "media": { "placeholder": true, "placeholder_style": "app" },
  "audio": { "mode": "ambient", "fade_in": 0.6, "fade_out": 1.0 },
  "guardrails": { "forbidden_terms": ["lorem"], "required_strings": ["Alex Rivera"] }
}
```

- `author_position`: `opening`, `middle` or `closing`.
- `media.placeholder_style`: `app` or `chat`.
- `audio.mode`: `ambient` (soft generated pad), `silence`, `file` (uses `audio.file`, looped) or `none`.
- `split_duel` also reads `copy.left_label` and `copy.right_label`.

## QA workflow

```bash
python3 pipeline/qa_check.py out/demo_split_duel.mp4 \
  --config examples/demo_split_duel.json \
  --forbid "lorem" --require "by Alex Rivera" \
  --sheet out/demo_split_duel_sheet.png --step 1.5
```

Exit code 0 means every check passed, 1 means at least one failed, 2 means a usage or tool error. Add `--json` for a machine-readable report. Review the contact sheet frame by frame before publishing: automated checks catch technical problems, not editorial ones.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests cover config validation, timeline rules, HTML generation, guardrails, placeholder generation, QA checks and contact sheets. They do not need HyperFrames.

## Licenses

This project is MIT licensed (see [LICENSE](LICENSE)). It calls HyperFrames (Apache-2.0) and GSAP, which is installed from npm and governed by its own standard license; neither is redistributed in this repository. FFmpeg is an external dependency under its own license.
