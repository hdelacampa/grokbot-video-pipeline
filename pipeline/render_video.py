#!/usr/bin/env python3
"""Render a vertical 1080x1920 video from a JSON recipe with HyperFrames, GSAP and FFmpeg.

Examples:
  python3 pipeline/render_video.py --config examples/demo_shock_zoom.json --out out/demo_shock_zoom.mp4
  python3 pipeline/render_video.py --config examples/demo_editorial.json --screen-recording my_capture.mp4
  python3 pipeline/render_video.py --config examples/demo_split_duel.json --dry-run   # HTML only
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from string import Template
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from pipeline.common import (  # noqa: E402
    FPS, HEIGHT, WIDTH, ConfigError, audio_stream, esc, ffprobe, is_faststart, lint_config,
    lint_texts, load_config, require_tool, resolve_path, run, validate_config, video_stream,
    visible_text,
)

TEMPLATES_DIR = os.path.join(ROOT, "templates")
TRANSITION = 0.4     # seconds for a fade out / fade in
GAP = 0.06           # seconds of clean background between outgoing and incoming text


# --------------------------------------------------------------------------- timeline

def compute_timeline(duration: float) -> Dict[str, float]:
    """Block boundaries scale with the total duration (reference layout: 17 s)."""
    d = float(duration)
    t = {
        "duration": d,
        "opening_end": round(d * 2.6 / 17.0, 3),
        "demo_end": round(d * 12.4 / 17.0, 3),
        "middle_end": round(d * 14.4 / 17.0, 3),
    }
    demo_len = t["demo_end"] - t["opening_end"]
    t["demo_start"] = t["opening_end"]
    t["summary_at"] = round(t["opening_end"] + demo_len * 0.62, 3)
    t["curtain_at"] = round(t["opening_end"] + demo_len * 0.42, 3)
    return t


def _n(x: float) -> str:
    return ("%.3f" % x).rstrip("0").rstrip(".")


# --------------------------------------------------------------------------- media

def find_font() -> Optional[str]:
    candidates = [
        os.environ.get("PIPELINE_FONT", ""),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/Library/Fonts/Arial.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _font_opt() -> str:
    font = find_font()
    return ":fontfile='%s'" % font.replace(":", "\\:") if font else ""


def _dt_escape(text: Any) -> str:
    return str(text).replace("\\", "").replace("'", "\u2019").replace(":", "\\:").replace("%", "\\%")


def make_placeholder_screen(dst: str, duration: float, style: str, accent: str, labels: Dict[str, Any]) -> str:
    """Synthetic vertical 'screen recording': three beats (open, ask, answer) drawn with FFmpeg."""
    require_tool("ffmpeg")
    w, h = 540, 960
    acc = "0x" + accent.lstrip("#")
    steps = list(labels.get("steps") or ["1 · Open", "2 · Ask", "3 · Answer"])
    while len(steps) < 3:
        steps.append("")
    third = duration / 3.0
    f = _font_opt()

    def txt(text: str, x: str, y: int, size: int, color: str, enable: Optional[str] = None) -> str:
        s = "drawtext=%s:text='%s':x=%s:y=%d:fontsize=%d:fontcolor=%s" % (f, _dt_escape(text), x, y, size, color)
        return s + (":enable='%s'" % enable if enable else "")

    filters: List[str] = []
    filters.append("drawbox=x=0:y=0:w=%d:h=96:color=0x1F2937:t=fill" % w)
    filters.append("drawbox=x=24:y=30:w=36:h=36:color=%s:t=fill" % acc)
    filters.append(txt(labels.get("title", "YOUR SCREEN RECORDING"), "76", 32, 26, "white"))
    for i, step in enumerate(steps[:3]):
        x = 24 + i * 168
        start = i * third
        filters.append("drawbox=x=%d:y=880:w=156:h=52:color=%s@0.25:t=fill:enable='gte(t,%.2f)'" % (x, acc, start))
        filters.append("drawbox=x=%d:y=880:w=156:h=52:color=%s:t=3" % (x, acc))
        filters.append(txt(step, "%d+18" % x, 893, 22, "white"))

    if style == "chat":
        for i in range(4):
            y = 140 + i * 110
            filters.append("drawbox=x=24:y=%d:w=492:h=92:color=0x1F2937:t=fill:enable='lt(t,%.2f)'" % (y, third))
            filters.append("drawbox=x=44:y=%d:w=52:h=52:color=%s@0.8:t=fill:enable='lt(t,%.2f)'" % (y + 20, acc, third))
            filters.append("drawbox=x=116:y=%d:w=%d:h=16:color=0x9CA3AF:t=fill:enable='lt(t,%.2f)'" % (y + 26, 300 - i * 40, third))
            filters.append("drawbox=x=116:y=%d:w=%d:h=12:color=0x4B5563:t=fill:enable='lt(t,%.2f)'" % (y + 54, 220 + i * 30, third))
        beat2 = "gte(t,%.2f)*lt(t,%.2f)" % (third, 2 * third)
        filters.append("drawbox=x=120:y=150:w=396:h=110:color=%s@0.35:t=fill:enable='%s'" % (acc, beat2))
        filters.append("drawbox=x=24:y=790:w=492:h=70:color=0x1F2937:t=fill:enable='%s'" % beat2)
        for k in range(6):
            t0 = third + 0.25 + k * (third - 0.6) / 6.0
            filters.append("drawbox=x=%d:y=816:w=44:h=18:color=white@0.85:t=fill:enable='gte(t,%.2f)*lt(t,%.2f)'" % (44 + k * 52, t0, 2 * third))
        beat3 = "gte(t,%.2f)" % (2 * third)
        filters.append("drawbox=x=120:y=150:w=396:h=110:color=%s@0.35:t=fill:enable='%s'" % (acc, beat3))
        filters.append("drawbox=x=24:y=300:w=470:h=420:color=0x1F2937:t=fill:enable='%s'" % beat3)
        filters.append("drawbox=x=24:y=300:w=10:h=420:color=%s:t=fill:enable='%s'" % (acc, beat3))
        for k, wdt in enumerate((380, 330, 400, 290, 360)):
            col = "white@0.9" if k % 2 == 0 else "0xD1D5DB@0.8"
            filters.append("drawbox=x=64:y=%d:w=%d:h=20:color=%s:t=fill:enable='%s'" % (340 + k * 70, wdt, col, beat3))
    else:
        for i in range(3):
            x = 24 + i * 168
            filters.append("drawbox=x=%d:y=140:w=156:h=150:color=0x1F2937:t=fill:enable='lt(t,%.2f)'" % (x, third))
            filters.append("drawbox=x=%d:y=250:w=110:h=18:color=%s:t=fill:enable='lt(t,%.2f)'" % (x + 22, acc, third))
        for i in range(3):
            y = 330 + i * 120
            filters.append("drawbox=x=24:y=%d:w=492:h=100:color=0x1F2937:t=fill:enable='lt(t,%.2f)'" % (y, third))
            filters.append("drawbox=x=48:y=%d:w=%d:h=18:color=0xD1D5DB:t=fill:enable='lt(t,%.2f)'" % (y + 40, 360 - i * 60, third))
        beat2 = "gte(t,%.2f)*lt(t,%.2f)" % (third, 2 * third)
        filters.append("drawbox=x=24:y=150:w=492:h=560:color=0x1F2937:t=fill:enable='%s'" % beat2)
        for k in range(3):
            filters.append("drawbox=x=56:y=%d:w=428:h=70:color=0x0D1117:t=fill:enable='%s'" % (250 + k * 110, beat2))
        filters.append("drawbox=x=56:y=610:w=428:h=22:color=0x374151:t=fill:enable='%s'" % beat2)
        filters.append("drawbox=x=56:y=610:w=428:h=22:color=%s:t=fill:enable='%s'" % (acc, beat2))
        beat3 = "gte(t,%.2f)" % (2 * third)
        filters.append("drawbox=x=24:y=150:w=492:h=640:color=0x1F2937:t=fill:enable='%s'" % beat3)
        filters.append("drawbox=x=170:y=210:w=200:h=200:color=%s@0.85:t=fill:enable='%s'" % (acc, beat3))
        for k, wdt in enumerate((400, 340, 380)):
            filters.append("drawbox=x=%d:y=%d:w=%d:h=22:color=white@0.9:t=fill:enable='%s'" % (24 + (492 - wdt) // 2, 470 + k * 70, wdt, beat3))

    vf = ",".join(filters) + ",format=yuv420p"
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "color=c=0x111827:s=%dx%d:r=%d:d=%.3f" % (w, h, FPS, duration),
         "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
         "-movflags", "+faststart", dst], timeout=120)
    return dst


def make_placeholder_intro(dst: str, duration: float, accent: str, background: str) -> str:
    """Synthetic abstract intro clip (moving gradient) for the shock + zoom opening."""
    require_tool("ffmpeg")
    acc = "0x" + accent.lstrip("#")
    bg = "0x" + background.lstrip("#")
    src = "gradients=s=%dx%d:r=%d:d=%.3f:c0=%s:c1=%s:c2=%s:c3=0x1F2937:nb_colors=4:speed=0.06:type=spiral" % (
        WIDTH, HEIGHT, FPS, duration, bg, acc, bg)
    try:
        run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "18", "-pix_fmt", "yuv420p", "-an", dst], timeout=120)
    except RuntimeError:
        run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             "testsrc2=s=%dx%d:r=%d:d=%.3f" % (WIDTH, HEIGHT, FPS, duration),
             "-vf", "hue=s=0.6,eq=brightness=-0.25:contrast=1.1,boxblur=12,format=yuv420p", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "18", "-an", dst], timeout=120)
    return dst


def prepare_screen_recording(src: str, dst: str, duration: float, scenes: Optional[List[Dict[str, Any]]]) -> str:
    """Fit a user recording into the phone slot: optional scene cuts, each retimed to fill its share."""
    require_tool("ffmpeg")
    info = ffprobe(src)
    if not video_stream(info):
        raise ConfigError("screen recording has no video stream: %s" % src)
    src_dur = float(info["format"].get("duration") or 0)
    w, h = 540, 960
    base = "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1,fps=%d" % (w, h, w, h, FPS)
    if scenes:
        n = len(scenes)
        share = duration / n
        inputs: List[str] = []
        parts: List[str] = []
        for i, sc in enumerate(scenes):
            start, end = float(sc["start"]), float(sc["end"])
            if src_dur and start >= src_dur:
                raise ConfigError("scenes[%d].start %.2f is beyond the recording length %.2f" % (i, start, src_dur))
            end = min(end, src_dur) if src_dur else end
            factor = share / (end - start)
            inputs += ["-ss", "%.3f" % start, "-t", "%.3f" % (end - start), "-i", src]
            parts.append("[%d:v]%s,setpts=(PTS-STARTPTS)*%.5f,tpad=stop_mode=clone:stop_duration=%.3f,"
                         "trim=duration=%.3f,setpts=PTS-STARTPTS[s%d]" % (i, base, factor, share, share, i))
        chain = "".join("[s%d]" % i for i in range(n))
        fc = ";".join(parts) + ";%sconcat=n=%d:v=1:a=0,format=yuv420p[v]" % (chain, n)
        cmd = ["ffmpeg", "-v", "error", "-y"] + inputs + ["-filter_complex", fc, "-map", "[v]"]
    else:
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", src, "-vf",
               "%s,tpad=stop_mode=clone:stop_duration=%.3f,trim=duration=%.3f,setpts=PTS-STARTPTS,format=yuv420p"
               % (base, duration, duration)]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
            "-movflags", "+faststart", dst]
    run(cmd, timeout=180)
    return dst


# --------------------------------------------------------------------------- html

def _br(value: Any) -> str:
    return esc(value).replace("\n", "<br>")


def _lines(items: List[str], cls: str) -> str:
    return "".join('<div class="%s anim">%s</div>' % (cls, _br(x)) for x in items if str(x).strip())


def _text(value: str, cls: str) -> str:
    if not str(value).strip():
        return ""
    return '<div class="%s anim">%s</div>' % (cls, _br(value))


def build_context(cfg: Dict[str, Any], tl: Dict[str, float], has_screen: bool, has_intro: bool) -> Dict[str, str]:
    copy = cfg["copy"]
    pal = cfg["palette"]
    pos = cfg["author_position"]
    author = copy.get("author", "").strip()
    d = tl["duration"]

    def credit(where: str) -> str:
        if not author or pos != where:
            return ""
        return '<div class="credit credit-%s anim">%s</div>' % (where, esc(author))

    screen_start = max(0.0, tl["opening_end"] - 0.6)
    screen_len = tl["demo_end"] - tl["opening_end"] + 1.2
    if has_screen:
        screen = ('<video id="screen" src="assets/screen.mp4" data-start="%s" data-duration="%s" '
                  'data-media-start="0" data-track-index="1" muted playsinline></video>'
                  % (_n(screen_start), _n(screen_len)))
    else:
        screen = ('<div class="slot"><div class="slot-icon"></div>'
                  '<div class="slot-title">YOUR SCREEN RECORDING</div></div>')
    intro = ""
    if has_intro:
        intro = ('<video id="intro" class="clip" src="assets/intro.mp4" data-start="0" data-duration="%s" '
                 'data-media-start="0" data-track-index="0" muted playsinline></video>' % _n(tl["opening_end"] + 1.6))

    screen_b = screen.replace('id="screen"', 'id="screenB"').replace('data-track-index="1"', 'data-track-index="6"')
    screen_c = screen.replace('id="screen"', 'id="screenC"').replace('data-track-index="1"', 'data-track-index="7"')
    return {
        "SCREEN_B": screen_b,
        "SCREEN_C": screen_c,
        "BRIDGE_TEXT": _br(copy.get("bridge", "")),
        "DURATION": _n(d),
        "BG": pal["background"], "BG2": pal["background_alt"], "ACCENT": pal["accent"],
        "TEXT": pal["text"], "MUTED": pal["muted"],
        "KICKER": _text(copy.get("kicker", ""), "kicker"),
        "HOOK": _lines(copy.get("hook", []), "hook"),
        "HEADLINE": esc(copy.get("headline", "")),
        "BADGE": esc(copy.get("badge", "")),
        "SUMMARY": _lines(copy.get("summary", []), "summary-line"),
        "LEFT_LABEL": esc(copy.get("left_label", "")),
        "RIGHT_LABEL": esc(copy.get("right_label", "")),
        "BRIDGE_KICKER": _text(copy.get("bridge_kicker", ""), "bridge-kicker"),
        "BRIDGE": _text(copy.get("bridge", ""), "bridge-main"),
        "CLOSING": _text(copy.get("closing", ""), "closing-main"),
        "HANDLE": _text(copy.get("handle", ""), "closing-handle"),
        "DISCLAIMER": esc(copy.get("disclaimer", "")),
        "CREDIT_OPENING": credit("opening"),
        "CREDIT_MIDDLE": credit("middle"),
        "CREDIT_CLOSING": credit("closing"),
        "SCREEN": screen,
        "INTRO": intro,
        "TIMELINE_JS": timeline_js(cfg["template"], tl),
    }


def timeline_js(template: str, tl: Dict[str, float]) -> str:
    """GSAP timeline. Rule: outgoing text is fully gone before incoming text starts (no half-faded overlap)."""
    o, de, me, d = tl["opening_end"], tl["demo_end"], tl["middle_end"], tl["duration"]
    s = tl["summary_at"]
    tr, gap = TRANSITION, GAP
    js: List[str] = ["const tl = gsap.timeline({ paused: true });"]

    if template == "shock_zoom":
        js += [
            'tl.fromTo("#intro", { scale: 1.0 }, { scale: 1.18, duration: %s, ease: "none" }, 0);' % _n(o + 1.6),
            'tl.to(["#intro", "#introShade"], { opacity: 0, duration: 0.9, ease: "sine.inOut" }, %s);' % _n(o + 0.6),
            'tl.fromTo("#opening .anim", { opacity: 1, y: 34 }, { opacity: 1, y: 0, duration: 0.55, stagger: 0.08, ease: "power3.out" }, 0.05);',
            'tl.fromTo("#rule", { scaleX: 0 }, { scaleX: 1, duration: 0.5, ease: "power3.out" }, 0.25);',
            'tl.to("#opening", { opacity: 0, y: -50, duration: %s, ease: "power2.in" }, %s);' % (_n(tr), _n(o - tr)),
            'tl.fromTo("#stage", { opacity: 0, scale: 0.84, y: 90 }, { opacity: 1, scale: 1, y: 0, duration: 0.75, ease: "power3.out" }, %s);' % _n(o + gap),
            'tl.fromTo("#meta", { opacity: 0, y: -18 }, { opacity: 1, y: 0, duration: 0.45, ease: "power2.out" }, %s);' % _n(o + gap + 0.3),
            'tl.to("#phone", { scale: 1.06, duration: 1.0, ease: "sine.inOut" }, %s);' % _n(o + 2.4),
            'tl.to("#phone", { scale: 1.0, duration: 1.0, ease: "sine.inOut" }, %s);' % _n(o + 3.6),
            'tl.fromTo("#sweep", { x: -600, opacity: 0 }, { opacity: 1, duration: 0.25, ease: "sine.in" }, %s);' % _n(o + 2.6),
            'tl.to("#sweep", { x: 2100, duration: 1.5, ease: "sine.inOut" }, %s);' % _n(o + 2.6),
            'tl.to("#sweep", { opacity: 0, duration: 0.3, ease: "sine.out" }, %s);' % _n(o + 3.8),
        ]
    elif template == "editorial_parallax":
        js += [
            'tl.fromTo("#colA", { y: 0 }, { y: -260, duration: %s, ease: "none" }, 0);' % _n(d),
            'tl.fromTo("#colB", { y: 0 }, { y: 220, duration: %s, ease: "none" }, 0);' % _n(d),
            'tl.fromTo("#colC", { y: 0 }, { y: -160, duration: %s, ease: "none" }, 0);' % _n(d),
            'tl.fromTo("#opening .anim", { opacity: 1, x: -70 }, { opacity: 1, x: 0, duration: 0.6, stagger: 0.1, ease: "expo.out" }, 0.05);',
            'tl.fromTo("#rule", { scaleX: 0 }, { scaleX: 1, duration: 0.55, ease: "power3.out" }, 0.3);',
            'tl.to("#opening", { opacity: 0, x: -120, duration: %s, ease: "power2.in" }, %s);' % (_n(tr), _n(o - tr)),
            'tl.fromTo("#stage", { opacity: 0, x: 160 }, { opacity: 1, x: 0, duration: 0.7, ease: "power3.out" }, %s);' % _n(o + gap),
            'tl.fromTo("#meta", { opacity: 0, x: -30 }, { opacity: 1, x: 0, duration: 0.45, ease: "power2.out" }, %s);' % _n(o + gap + 0.3),
            'tl.fromTo("#stagePhone", { y: 30 }, { y: -30, duration: %s, ease: "none" }, %s);' % (_n(de - o), _n(o)),
            'tl.fromTo("#sweep", { x: -1400 }, { x: 1400, duration: 1.3, ease: "power2.inOut" }, %s);' % _n(o + 2.8),
        ]
    else:  # split_duel
        c = tl["curtain_at"]
        js += [
            'tl.fromTo("#opening .anim", { opacity: 1, y: 30 }, { opacity: 1, y: 0, duration: 0.5, stagger: 0.08, ease: "power3.out" }, 0.05);',
            'tl.to("#opening", { opacity: 0, duration: %s, ease: "power2.in" }, %s);' % (_n(tr), _n(o - tr)),
            'tl.fromTo("#stage", { opacity: 0 }, { opacity: 1, duration: 0.5, ease: "power2.out" }, %s);' % _n(o + gap),
            'tl.fromTo("#left", { x: -560 }, { x: 0, duration: 0.7, ease: "power3.out" }, %s);' % _n(o + gap),
            'tl.fromTo("#right", { x: 560 }, { x: 0, duration: 0.7, ease: "power3.out" }, %s);' % _n(o + gap),
            'tl.fromTo("#vs", { opacity: 0, scale: 0.6 }, { opacity: 1, scale: 1, duration: 0.45, ease: "back.out(1.6)" }, %s);' % _n(o + gap + 0.5),
            'tl.fromTo("#curtainL", { x: 0 }, { x: 540, duration: 0.55, ease: "power2.inOut" }, %s);' % _n(c),
            'tl.fromTo("#curtainR", { x: 0 }, { x: -540, duration: 0.55, ease: "power2.inOut" }, %s);' % _n(c),
            'tl.set("#duel", { opacity: 0 }, %s);' % _n(c + 0.58),
            'tl.set("#verdict", { opacity: 1 }, %s);' % _n(c + 0.58),
            'tl.to("#curtainL", { x: 0, duration: 0.6, ease: "power2.inOut" }, %s);' % _n(c + 0.7),
            'tl.to("#curtainR", { x: 0, duration: 0.6, ease: "power2.inOut" }, %s);' % _n(c + 0.7),
            'tl.fromTo("#verdictPhone", { scale: 0.96 }, { scale: 1.03, duration: %s, ease: "sine.inOut" }, %s);'
            % (_n(max(0.5, de - c - 1.4)), _n(c + 1.3)),
        ]

    if template != "split_duel":
        js += [
            'tl.to("#meta", { opacity: 0, y: -14, duration: 0.3, ease: "power1.in" }, %s);' % _n(s - 0.3),
            'tl.fromTo("#summary", { opacity: 0, y: 18 }, { opacity: 1, y: 0, duration: 0.4, ease: "power2.out" }, %s);' % _n(s + gap),
            'tl.to("#summary", { opacity: 0, duration: %s, ease: "power1.in" }, %s);' % (_n(tr), _n(de - tr)),
        ]
    js += [
        'tl.to("#stage", { opacity: 0, scale: 0.96, duration: %s, ease: "power2.in" }, %s);' % (_n(tr), _n(de - tr)),
        'tl.fromTo("#middle", { opacity: 0 }, { opacity: 1, duration: %s, ease: "power2.out" }, %s);' % (_n(tr), _n(de + gap)),
        'tl.fromTo("#middle .anim", { y: 28 }, { y: 0, duration: 0.5, stagger: 0.08, ease: "power3.out" }, %s);' % _n(de + gap + 0.05),
        'tl.to("#middle", { opacity: 0, duration: %s, ease: "power2.in" }, %s);' % (_n(tr), _n(me - tr)),
        'tl.fromTo("#closing", { opacity: 0 }, { opacity: 1, duration: %s, ease: "power2.out" }, %s);' % (_n(tr), _n(me + gap)),
        'tl.fromTo("#closing .anim", { y: 30 }, { y: 0, duration: 0.5, stagger: 0.08, ease: "power3.out" }, %s);' % _n(me + gap + 0.05),
        'tl.fromTo("#disclaimer", { opacity: 0 }, { opacity: 1, duration: 0.6, ease: "none" }, 0.2);',
        'window.__timelines = window.__timelines || {};',
        'window.__timelines["main"] = tl;',
        'tl.seek(0);',
    ]
    return "\n".join(js)


def render_html(cfg: Dict[str, Any], tl: Dict[str, float], has_screen: bool, has_intro: bool) -> str:
    path = os.path.join(TEMPLATES_DIR, "%s.html" % cfg["template"])
    with open(path, encoding="utf-8") as fh:
        tpl = Template(fh.read())
    return tpl.substitute(build_context(cfg, tl, has_screen, has_intro))


# --------------------------------------------------------------------------- toolchain

def find_hyperframes(explicit: Optional[str] = None) -> List[str]:
    for cand in (explicit, os.environ.get("HYPERFRAMES_BIN")):
        if cand:
            if os.path.isfile(cand):
                return [cand]
            raise RuntimeError("HyperFrames binary not found: %s" % cand)
    local = os.path.join(ROOT, "node_modules", ".bin", "hyperframes")
    if os.path.isfile(local):
        return [local]
    found = shutil.which("hyperframes")
    if found:
        return [found]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--no-install", "hyperframes"]
    raise RuntimeError("HyperFrames not found. Run npm install in the repo, or set HYPERFRAMES_BIN.")


def find_gsap() -> str:
    candidates = [
        os.environ.get("GSAP_PATH", ""),
        os.path.join(ROOT, "node_modules", "gsap", "dist", "gsap.min.js"),
        os.path.join(ROOT, "vendor", "gsap.min.js"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    raise RuntimeError("gsap.min.js not found. Run npm install in the repo, or set GSAP_PATH.")


# --------------------------------------------------------------------------- audio + normalize

def finish(raw: str, dst: str, duration: float, audio: Dict[str, Any], base_dir: str) -> None:
    """Normalize to H.264 High / yuv420p / 30 fps / +faststart and add audio with fades."""
    require_tool("ffmpeg")
    nf = int(round(duration * FPS))
    mode = audio.get("mode", "ambient")
    fade_in = float(audio.get("fade_in", 0.6))
    fade_out = float(audio.get("fade_out", 1.0))
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", raw]
    audio_map = None
    if mode == "file":
        path = resolve_path(audio.get("file"), base_dir)
        if not path or not os.path.isfile(path):
            raise ConfigError("audio file not found: %s" % audio.get("file"))
        cmd += ["-stream_loop", "-1", "-i", path]
        audio_map = "1:a"
    elif mode == "ambient":
        cmd += ["-f", "lavfi", "-t", "%.3f" % duration, "-i",
                "aevalsrc=0.045*(sin(2*PI*146.83*t)+sin(2*PI*220*t)+0.6*sin(2*PI*293.66*t))"
                "*(0.75+0.25*sin(2*PI*0.2*t)):s=48000:c=stereo"]
        audio_map = "1:a"
    elif mode == "silence":
        cmd += ["-f", "lavfi", "-t", "%.3f" % duration, "-i", "anullsrc=r=48000:cl=stereo"]
        audio_map = "1:a"
    elif audio_stream(ffprobe(raw)):
        audio_map = "0:a"

    fc = ("[0:v]fps=%d:start_time=0,tpad=stop_mode=clone:stop_duration=1,trim=end_frame=%d,setpts=N/(%d*TB),"
          "scale=%d:%d,setsar=1,format=yuv420p[v]" % (FPS, nf, FPS, WIDTH, HEIGHT))
    if audio_map:
        fades = []
        if fade_in > 0:
            fades.append("afade=t=in:st=0:d=%.3f" % fade_in)
        if fade_out > 0:
            fades.append("afade=t=out:st=%.3f:d=%.3f" % (max(0.0, duration - fade_out), fade_out))
        chain = ",".join(["atrim=duration=%.3f" % duration, "asetpts=PTS-STARTPTS", "aresample=48000"]
                         + fades + ["apad=whole_dur=%.3f" % duration])
        fc += ";[%s]%s[a]" % (audio_map, chain)
    cmd += ["-filter_complex", fc, "-map", "[v]"]
    if audio_map:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
    cmd += ["-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p",
            "-color_range", "tv", "-frames:v", str(nf), "-movflags", "+faststart", dst]
    run(cmd, timeout=300)


# --------------------------------------------------------------------------- main flow

def build(cfg: Dict[str, Any], out: str, work_dir: str, screen: Optional[str] = None, intro: Optional[str] = None,
          dry_run: bool = False, hyperframes_bin: Optional[str] = None) -> Dict[str, Any]:
    errors = validate_config(cfg)
    if errors:
        raise ConfigError("Invalid config:\n- " + "\n- ".join(errors))
    problems = lint_config(cfg)
    if problems:
        raise ConfigError("Guardrail check failed:\n- " + "\n- ".join(problems))

    base = cfg.get("_config_dir", os.getcwd())
    tl = compute_timeline(cfg["duration"])
    proj = os.path.join(work_dir, "project")
    assets = os.path.join(proj, "assets")
    os.makedirs(assets, exist_ok=True)
    demo_len = tl["demo_end"] - tl["opening_end"] + 1.2

    screen_src = resolve_path(screen or cfg.get("screen_recording"), base)
    screen_dst = os.path.join(assets, "screen.mp4")
    if os.path.exists(screen_dst):
        os.remove(screen_dst)
    has_screen = False
    screen_kind = "none"
    if screen_src:
        if not os.path.isfile(screen_src):
            raise ConfigError("screen recording not found: %s" % screen_src)
        prepare_screen_recording(screen_src, screen_dst, demo_len, cfg.get("scenes"))
        has_screen, screen_kind = True, "recording"
    elif cfg["media"].get("placeholder", True):
        labels = dict(cfg["media"].get("placeholder_labels") or {})
        make_placeholder_screen(screen_dst, demo_len, cfg["media"].get("placeholder_style", "app"),
                                cfg["palette"]["accent"], labels)
        has_screen, screen_kind = True, "placeholder"

    intro_src = resolve_path(intro or cfg.get("intro_clip"), base)
    intro_dst = os.path.join(assets, "intro.mp4")
    if os.path.exists(intro_dst):
        os.remove(intro_dst)
    has_intro = False
    if cfg["template"] == "shock_zoom":
        intro_len = tl["opening_end"] + 1.6
        if intro_src:
            if not os.path.isfile(intro_src):
                raise ConfigError("intro clip not found: %s" % intro_src)
            run(["ffmpeg", "-v", "error", "-y", "-i", intro_src, "-vf",
                 "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1,fps=%d,"
                 "tpad=stop_mode=clone:stop_duration=%.3f,trim=duration=%.3f,format=yuv420p"
                 % (WIDTH, HEIGHT, WIDTH, HEIGHT, FPS, intro_len, intro_len),
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-an", intro_dst], timeout=180)
            has_intro = True
        elif cfg["media"].get("placeholder", True):
            make_placeholder_intro(intro_dst, intro_len, cfg["palette"]["accent"], cfg["palette"]["background"])
            has_intro = True

    shutil.copy(find_gsap(), os.path.join(assets, "gsap.min.js"))
    page = render_html(cfg, tl, has_screen, has_intro)
    guard = cfg.get("guardrails") or {}
    html_problems = lint_texts([("generated HTML", visible_text(page))],
                               guard.get("forbidden_terms", []), guard.get("required_strings", []))
    if html_problems:
        raise ConfigError("Guardrail check failed on generated HTML:\n- " + "\n- ".join(html_problems))
    with open(os.path.join(proj, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(page)
    with open(os.path.join(proj, "hyperframes.json"), "w", encoding="utf-8") as fh:
        json.dump({"paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
                   "media": {"autoProxy": True}}, fh)

    result: Dict[str, Any] = {"project": proj, "timeline": tl, "screen": screen_kind, "intro": has_intro}
    if dry_run:
        result["html"] = os.path.join(proj, "index.html")
        return result

    raw = os.path.join(work_dir, "render_raw.mp4")
    if os.path.exists(raw):
        os.remove(raw)
    env = dict(os.environ, HYPERFRAMES_NO_TELEMETRY="1")
    cmd = find_hyperframes(hyperframes_bin) + ["render", proj, "-o", raw, "--fps", str(FPS), "-q", "looks",
                                               "--format", "mp4", "--quiet"]
    proc = run(cmd, timeout=900, env=env, cwd=proj)
    with open(os.path.join(work_dir, "render.log"), "w", encoding="utf-8") as fh:
        fh.write((proc.stdout or "") + "\n" + (proc.stderr or ""))
    if not os.path.isfile(raw):
        raise RuntimeError("HyperFrames finished but produced no file. See %s" % os.path.join(work_dir, "render.log"))

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    finish(raw, out, tl["duration"], cfg["audio"], base)
    result["output"] = out
    result["faststart"] = is_faststart(out)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Render a 1080x1920 30 fps vertical MP4 from a JSON recipe.")
    ap.add_argument("--config", required=True, help="recipe JSON (see examples/)")
    ap.add_argument("--out", help="output MP4 (default: out/<config name>.mp4)")
    ap.add_argument("--screen-recording", help="your screen recording MP4 (overrides screen_recording in the config)")
    ap.add_argument("--intro-clip", help="intro clip for shock_zoom (overrides intro_clip in the config)")
    ap.add_argument("--work-dir", help="folder for the generated HyperFrames project (default: .work/<config name>)")
    ap.add_argument("--hyperframes-bin", help="path to the hyperframes CLI")
    ap.add_argument("--dry-run", action="store_true", help="build the HyperFrames project and HTML without rendering")
    ap.add_argument("--no-placeholder", action="store_true", help="do not synthesize placeholder clips")
    ap.add_argument("--audio", choices=["ambient", "silence", "file", "none"], help="override audio.mode")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
        if args.no_placeholder:
            cfg["media"]["placeholder"] = False
        if args.audio:
            cfg["audio"]["mode"] = args.audio
        name = os.path.splitext(os.path.basename(args.config))[0]
        out = args.out or os.path.join("out", name + ".mp4")
        work = args.work_dir or os.path.join(ROOT, ".work", name)
        res = build(cfg, out, work, args.screen_recording, args.intro_clip, args.dry_run, args.hyperframes_bin)
    except (ConfigError, RuntimeError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
