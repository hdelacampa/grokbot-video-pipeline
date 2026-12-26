"""Shared helpers for grokbot-video-pipeline: config loading, validation, guardrails, ffprobe.

Standard library only (Python 3.9+). Pillow is optional and only used by qa_check.py.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
from typing import Any, Dict, Iterable, List, Optional, Tuple

WIDTH, HEIGHT, FPS = 1080, 1920, 30
MIN_DURATION, MAX_DURATION = 15.0, 18.0
TEMPLATES = ("shock_zoom", "editorial_parallax", "split_duel")
AUTHOR_POSITIONS = ("opening", "middle", "closing")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_PALETTE = {
    "background": "#0D1117",
    "background_alt": "#161B22",
    "accent": "#22C55E",
    "text": "#FFFFFF",
    "muted": "#9CA3AF",
}

# Copy keys and the defaults used when a key is missing.
COPY_DEFAULTS = {
    "author": "",
    "kicker": "",
    "hook": [],            # 1 or 2 lines
    "headline": "",
    "badge": "",
    "summary": [],         # 0 to 2 lines
    "left_label": "Option A",
    "right_label": "Option B",
    "bridge_kicker": "",
    "bridge": "",
    "closing": "",
    "handle": "",
    "disclaimer": "",
}

PLACEHOLDER_LABELS = {
    "title": "YOUR SCREEN RECORDING",
    "subtitle": "Placeholder clip generated with FFmpeg",
    "steps": ["1 · Open", "2 · Ask", "3 · Answer"],
}


class ConfigError(ValueError):
    """Raised when a recipe config is invalid or breaks a guardrail."""


# --------------------------------------------------------------------------- shell helpers

def run(cmd: List[str], timeout: int = 120, env: Optional[dict] = None, cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    """Run a command, raising RuntimeError with the tail of stderr on failure."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
    except FileNotFoundError as exc:
        raise RuntimeError("Command not found: %s" % cmd[0]) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Timed out after %ss: %s" % (timeout, " ".join(cmd[:3]))) from exc
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-2500:]
        raise RuntimeError("%s failed (exit %s):\n%s" % (os.path.basename(cmd[0]), proc.returncode, tail))
    return proc


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError("%s is required but was not found on PATH" % name)
    return path


def ffprobe(path: str) -> Dict[str, Any]:
    require_tool("ffprobe")
    proc = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path], timeout=60)
    return json.loads(proc.stdout)


def video_stream(info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for s in info.get("streams", []):
        if s.get("codec_type") == "video":
            return s
    return None


def audio_stream(info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for s in info.get("streams", []):
        if s.get("codec_type") == "audio":
            return s
    return None


def parse_rate(value: Optional[str]) -> float:
    if not value or value == "0/0":
        return 0.0
    if "/" in value:
        num, den = value.split("/", 1)
        return float(num) / float(den) if float(den) else 0.0
    return float(value)


def is_faststart(path: str) -> bool:
    """True when the moov atom sits before mdat (streamable MP4)."""
    with open(path, "rb") as fh:
        head = fh.read(4_000_000)
    moov, mdat = head.find(b"moov"), head.find(b"mdat")
    return moov != -1 and (mdat == -1 or moov < mdat)


# --------------------------------------------------------------------------- config

def load_config(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except FileNotFoundError as exc:
        raise ConfigError("Config not found: %s" % path) from exc
    except json.JSONDecodeError as exc:
        raise ConfigError("Config is not valid JSON (%s): %s" % (path, exc)) from exc
    if not isinstance(cfg, dict):
        raise ConfigError("Config root must be a JSON object")
    cfg["_config_dir"] = os.path.dirname(os.path.abspath(path))
    return normalize_config(cfg)


def normalize_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Fill defaults without mutating the caller's dict."""
    out = dict(cfg)
    palette = dict(DEFAULT_PALETTE)
    palette.update(out.get("palette") or {})
    if out.get("accent"):
        palette["accent"] = out["accent"]
    out["palette"] = palette
    copy = dict(COPY_DEFAULTS)
    copy.update(out.get("copy") or {})
    for key in ("hook", "summary"):
        if isinstance(copy.get(key), str):
            copy[key] = [copy[key]]
        copy[key] = list(copy.get(key) or [])
    out["copy"] = copy
    out.setdefault("template", "shock_zoom")
    out.setdefault("duration", 17.0)
    out.setdefault("author_position", "opening")
    out.setdefault("screen_recording", None)
    out.setdefault("intro_clip", None)
    media = dict(out.get("media") or {})
    media.setdefault("placeholder", True)
    media.setdefault("placeholder_style", "app")
    out["media"] = media
    audio = dict(out.get("audio") or {})
    audio.setdefault("mode", "ambient")
    audio.setdefault("file", None)
    audio.setdefault("fade_in", 0.6)
    audio.setdefault("fade_out", 1.0)
    out["audio"] = audio
    guard = dict(out.get("guardrails") or {})
    guard.setdefault("forbidden_terms", [])
    guard.setdefault("required_strings", [])
    out["guardrails"] = guard
    return out


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate_config(cfg: Dict[str, Any]) -> List[str]:
    """Return a list of problems (empty list means the config is valid)."""
    errors: List[str] = []
    if cfg.get("template") not in TEMPLATES:
        errors.append("template must be one of %s (got %r)" % (", ".join(TEMPLATES), cfg.get("template")))
    dur = cfg.get("duration")
    if not _is_number(dur) or not (MIN_DURATION <= float(dur) <= MAX_DURATION):
        errors.append("duration must be a number between %.0f and %.0f seconds (got %r)" % (MIN_DURATION, MAX_DURATION, dur))
    if cfg.get("author_position") not in AUTHOR_POSITIONS:
        errors.append("author_position must be one of %s (got %r)" % (", ".join(AUTHOR_POSITIONS), cfg.get("author_position")))
    for key, value in (cfg.get("palette") or {}).items():
        if key not in DEFAULT_PALETTE:
            errors.append("unknown palette key %r" % key)
        elif not isinstance(value, str) or not HEX_COLOR.match(value):
            errors.append("palette.%s must be a #RRGGBB color (got %r)" % (key, value))
    copy = cfg.get("copy") or {}
    for key, value in copy.items():
        if key not in COPY_DEFAULTS:
            errors.append("unknown copy key %r" % key)
        elif key in ("hook", "summary"):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                errors.append("copy.%s must be a list of strings" % key)
            elif len(value) > 2:
                errors.append("copy.%s accepts at most 2 lines" % key)
        elif not isinstance(value, str):
            errors.append("copy.%s must be a string" % key)
    if not (copy.get("hook") or copy.get("closing")):
        errors.append("copy needs at least a hook or a closing line")
    media = cfg.get("media") or {}
    if media.get("placeholder_style") not in ("app", "chat"):
        errors.append("media.placeholder_style must be 'app' or 'chat'")
    audio = cfg.get("audio") or {}
    if audio.get("mode") not in ("ambient", "silence", "file", "none"):
        errors.append("audio.mode must be one of ambient, silence, file, none")
    for key in ("fade_in", "fade_out"):
        v = audio.get(key)
        if not _is_number(v) or v < 0 or (_is_number(dur) and v > float(dur) / 2):
            errors.append("audio.%s must be between 0 and half the duration (got %r)" % (key, v))
    if audio.get("mode") == "file" and not audio.get("file"):
        errors.append("audio.mode is 'file' but audio.file is empty")
    guard = cfg.get("guardrails") or {}
    for key in ("forbidden_terms", "required_strings"):
        v = guard.get(key, [])
        if not isinstance(v, list) or not all(isinstance(t, str) and t for t in v):
            errors.append("guardrails.%s must be a list of non-empty strings" % key)
    scenes = cfg.get("scenes")
    if scenes is not None:
        if not isinstance(scenes, list) or not scenes:
            errors.append("scenes must be a non-empty list of {start, end} objects")
        else:
            for i, sc in enumerate(scenes):
                if not isinstance(sc, dict) or not _is_number(sc.get("start")) or not _is_number(sc.get("end")):
                    errors.append("scenes[%d] needs numeric start and end" % i)
                elif sc["start"] < 0 or sc["end"] <= sc["start"]:
                    errors.append("scenes[%d] must satisfy 0 <= start < end" % i)
    return errors


# --------------------------------------------------------------------------- guardrails

def iter_strings(obj: Any, path: str = "") -> Iterable[Tuple[str, str]]:
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).startswith("_"):
                continue
            yield from iter_strings(v, "%s.%s" % (path, k) if path else str(k))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from iter_strings(v, "%s[%d]" % (path, i))


def _term_regex(term: str) -> "re.Pattern[str]":
    # Whole-word, case-insensitive. Terms may be short phrases.
    return re.compile(r"(?<!\w)%s(?!\w)" % re.escape(term.strip()), re.IGNORECASE)


def lint_texts(texts: Iterable[Tuple[str, str]], forbidden: Iterable[str] = (), required: Iterable[str] = ()) -> List[str]:
    """Check (location, text) pairs for forbidden terms and required strings."""
    problems: List[str] = []
    pairs = list(texts)
    for term in forbidden:
        rx = _term_regex(term)
        for where, text in pairs:
            if rx.search(text):
                problems.append("forbidden term %r found in %s" % (term, where or "text"))
    joined = "\n".join(t for _, t in pairs)
    for needle in required:
        if needle not in joined:
            problems.append("required string %r is missing" % needle)
    return problems


def visible_text(page: str) -> str:
    """Text a viewer could read in an HTML composition (drops style, script and tags)."""
    body = re.sub(r"<style\b.*?</style\s*>|<script\b.*?</script\s*>", " ", page, flags=re.S | re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    return html.unescape(body)


def lint_config(cfg: Dict[str, Any], extra_forbidden: Iterable[str] = (), extra_required: Iterable[str] = ()) -> List[str]:
    guard = cfg.get("guardrails") or {}
    forbidden = list(guard.get("forbidden_terms", [])) + list(extra_forbidden)
    required = list(guard.get("required_strings", [])) + list(extra_required)
    texts = list(iter_strings(cfg.get("copy") or {}, "copy"))
    texts += list(iter_strings((cfg.get("media") or {}).get("placeholder_labels") or {}, "media.placeholder_labels"))
    return lint_texts(texts, forbidden, required)


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def resolve_path(path: Optional[str], base: str) -> Optional[str]:
    if not path:
        return None
    return path if os.path.isabs(path) else os.path.normpath(os.path.join(base, path))
