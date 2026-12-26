#!/usr/bin/env python3
"""Automated QA for rendered vertical videos + frame-by-frame contact sheet.

Checks: 1080x1920, 30 fps, H.264 / yuv420p, +faststart, duration bounds, audio stream,
0 black frames (ffmpeg blackdetect), and an optional text guardrail lint on the recipe
config and/or a text file (forbidden terms, required brand/credit strings).

Examples:
  python3 pipeline/qa_check.py out/demo_shock_zoom.mp4 --config examples/demo_shock_zoom.json
  python3 pipeline/qa_check.py out/demo.mp4 --sheet out/demo_sheet.png --step 1.5 --json
Exit code: 0 = all checks passed, 1 = at least one check failed, 2 = usage/tool error.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from pipeline.common import (  # noqa: E402
    FPS, HEIGHT, MAX_DURATION, MIN_DURATION, WIDTH, ffprobe, is_faststart, iter_strings,
    lint_texts, load_config, parse_rate, run, video_stream, audio_stream,
)


def detect_black_segments(path: str, min_duration: float = 0.05, pic_th: float = 0.98) -> List[str]:
    proc = run(["ffmpeg", "-v", "info", "-i", path, "-vf", "blackdetect=d=%s:pic_th=%s" % (min_duration, pic_th),
                "-an", "-f", "null", "-"], timeout=180)
    return [line.strip() for line in (proc.stderr or "").splitlines() if "black_start" in line]


def check_video(path: str, min_duration: float = MIN_DURATION, max_duration: float = MAX_DURATION,
                expect_audio: bool = True, tolerance: float = 0.1) -> Dict[str, Any]:
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    info = ffprobe(path)
    v = video_stream(info)
    a = audio_stream(info)
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: Any) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    if v is None:
        add("video_stream", False, "no video stream")
        return {"file": path, "ok": False, "checks": checks}

    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    add("resolution", (w, h) == (WIDTH, HEIGHT), "%dx%d" % (w, h))
    fps = parse_rate(v.get("r_frame_rate") or v.get("avg_frame_rate"))
    add("fps", abs(fps - FPS) < 0.01, "%.3f" % fps)
    add("codec", v.get("codec_name") == "h264", "%s (%s)" % (v.get("codec_name"), v.get("profile")))
    add("pixel_format", v.get("pix_fmt") == "yuv420p", v.get("pix_fmt"))
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    add("duration", (min_duration - tolerance) <= dur <= (max_duration + tolerance),
        "%.3f s (allowed %.1f-%.1f s)" % (dur, min_duration, max_duration))
    add("faststart", is_faststart(path), "moov before mdat")
    if expect_audio:
        add("audio", a is not None, ("%s %s Hz %s ch" % (a.get("codec_name"), a.get("sample_rate"), a.get("channels"))) if a else "no audio stream")
    blacks = detect_black_segments(path)
    add("black_frames", not blacks, blacks or "none")
    return {"file": path, "duration": dur, "ok": all(c["ok"] for c in checks), "checks": checks}


def lint_files(config: Optional[str], text_files: List[str], forbidden: List[str], required: List[str]) -> Dict[str, Any]:
    texts = []
    req = list(required)
    forb = list(forbidden)
    if config:
        cfg = load_config(config)
        guard = cfg.get("guardrails") or {}
        forb += list(guard.get("forbidden_terms", []))
        req += list(guard.get("required_strings", []))
        texts += list(iter_strings(cfg.get("copy") or {}, "copy"))
        texts += list(iter_strings((cfg.get("media") or {}).get("placeholder_labels") or {}, "media.placeholder_labels"))
    for tf in text_files:
        with open(tf, encoding="utf-8") as fh:
            texts.append((os.path.basename(tf), fh.read()))
    problems = lint_texts(texts, forb, req)
    return {"check": "text_guardrails", "ok": not problems, "detail": problems or "clean",
            "forbidden_terms": forb, "required_strings": req}


# --------------------------------------------------------------------------- contact sheet

def _font(size: int):
    from PIL import ImageFont
    from pipeline.render_video import find_font
    path = find_font()
    try:
        return ImageFont.truetype(path, size) if path else ImageFont.load_default()
    except OSError:
        return ImageFont.load_default()


def contact_sheet(path: str, dst: str, step: float = 1.5, cols: int = 6, title: Optional[str] = None) -> str:
    """Grid of frames every step seconds, each labeled with its timestamp."""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("Pillow is required for contact sheets: pip install -r requirements.txt") from exc
    info = ffprobe(path)
    dur = float(info.get("format", {}).get("duration") or 0)
    stamps: List[float] = []
    t = 0.0
    while t < dur - 0.05:
        stamps.append(round(t, 2))
        t += step
    if dur > 0.1:
        stamps.append(round(dur - 0.1, 2))
    tmp = tempfile.mkdtemp(prefix="contact_")
    try:
        tw, th, label_h, header = 216, 384, 44, 64
        rows = max(1, math.ceil(len(stamps) / cols))
        sheet = Image.new("RGB", (cols * tw, header + rows * (th + label_h)), (24, 24, 28))
        draw = ImageDraw.Draw(sheet)
        draw.text((16, 16), title or "%s | %.2f s | 1 frame every %.1f s" % (os.path.basename(path), dur, step),
                  font=_font(28), fill=(255, 255, 255))
        for i, ts in enumerate(stamps):
            fp = os.path.join(tmp, "f%03d.png" % i)
            run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % ts, "-i", path, "-frames:v", "1", fp], timeout=60)
            frame = Image.open(fp).convert("RGB").resize((tw, th), Image.LANCZOS)
            x = (i % cols) * tw
            y = header + (i // cols) * (th + label_h)
            sheet.paste(frame, (x, y))
            draw.rectangle([x, y, x + tw - 1, y + th - 1], outline=(60, 60, 68))
            draw.text((x + 8, y + th + 8), "%.2f s" % ts, font=_font(24), fill=(235, 235, 235))
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        sheet.save(dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dst


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="QA checks and contact sheet for a rendered vertical MP4.")
    ap.add_argument("video")
    ap.add_argument("--config", help="recipe JSON whose copy is linted against its guardrails")
    ap.add_argument("--text", action="append", default=[], help="extra text file to lint (repeatable)")
    ap.add_argument("--forbid", action="append", default=[], help="extra forbidden term (repeatable)")
    ap.add_argument("--require", action="append", default=[], help="extra required string (repeatable)")
    ap.add_argument("--min-duration", type=float, default=MIN_DURATION)
    ap.add_argument("--max-duration", type=float, default=MAX_DURATION)
    ap.add_argument("--no-audio", action="store_true", help="do not require an audio stream")
    ap.add_argument("--sheet", help="contact sheet PNG path (default: <video>_sheet.png)")
    ap.add_argument("--no-sheet", action="store_true")
    ap.add_argument("--step", type=float, default=1.5, help="seconds between contact sheet frames")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = ap.parse_args(argv)

    try:
        report = check_video(args.video, args.min_duration, args.max_duration, expect_audio=not args.no_audio)
        if args.config or args.text or args.forbid or args.require:
            lint = lint_files(args.config, args.text, args.forbid, args.require)
            report["checks"].append(lint)
            report["ok"] = report["ok"] and lint["ok"]
        if not args.no_sheet:
            sheet = args.sheet or re.sub(r"\.[^.]+$", "", args.video) + "_sheet.png"
            report["contact_sheet"] = contact_sheet(args.video, sheet, args.step)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for c in report["checks"]:
            print("[%s] %-16s %s" % ("PASS" if c["ok"] else "FAIL", c["check"], c["detail"]))
        if report.get("contact_sheet"):
            print("contact sheet: %s" % report["contact_sheet"])
        print("RESULT: %s" % ("PASS" if report["ok"] else "FAIL"))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
