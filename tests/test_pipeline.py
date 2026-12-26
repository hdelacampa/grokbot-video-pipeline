"""Unit tests for grokbot-video-pipeline. Run: python3 -m unittest discover -s tests -v"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pipeline import qa_check, render_video  # noqa: E402
from pipeline.common import (  # noqa: E402
    ConfigError, lint_config, lint_texts, load_config, normalize_config, validate_config, visible_text,
)

EXAMPLES = os.path.join(ROOT, "examples")
HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def example(name: str):
    return load_config(os.path.join(EXAMPLES, name))


class ConfigValidationTests(unittest.TestCase):
    def test_examples_are_valid(self):
        for name in ("demo_shock_zoom.json", "demo_editorial.json", "demo_split_duel.json"):
            cfg = example(name)
            self.assertEqual(validate_config(cfg), [], name)
            self.assertEqual(lint_config(cfg), [], name)

    def test_examples_cover_three_templates_and_credit_positions(self):
        cfgs = [example(n) for n in ("demo_shock_zoom.json", "demo_editorial.json", "demo_split_duel.json")]
        self.assertEqual({c["template"] for c in cfgs}, {"shock_zoom", "editorial_parallax", "split_duel"})
        self.assertEqual({c["author_position"] for c in cfgs}, {"opening", "middle", "closing"})

    def test_rejects_bad_values(self):
        base = example("demo_shock_zoom.json")
        for key, bad in (("template", "carousel"), ("duration", 12), ("duration", 25),
                         ("duration", "17"), ("author_position", "top")):
            cfg = copy.deepcopy(base)
            cfg[key] = bad
            self.assertTrue(validate_config(cfg), "%s=%r should be rejected" % (key, bad))
        cfg = copy.deepcopy(base)
        cfg["palette"]["accent"] = "green"
        self.assertTrue(validate_config(cfg))
        cfg = copy.deepcopy(base)
        cfg["audio"]["mode"] = "loud"
        self.assertTrue(validate_config(cfg))

    def test_defaults_are_filled(self):
        cfg = normalize_config({"copy": {"hook": "Hello"}})
        self.assertEqual(cfg["copy"]["hook"], ["Hello"])
        self.assertEqual(cfg["template"], "shock_zoom")
        self.assertIn("accent", cfg["palette"])

    def test_invalid_json_raises(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            fh.write("{not json")
        try:
            with self.assertRaises(ConfigError):
                load_config(fh.name)
        finally:
            os.remove(fh.name)


class TimelineTests(unittest.TestCase):
    def test_blocks_are_ordered_and_inside_duration(self):
        for d in (15.0, 17.0, 18.0):
            tl = render_video.compute_timeline(d)
            self.assertLess(0, tl["opening_end"])
            self.assertLess(tl["opening_end"], tl["summary_at"])
            self.assertLess(tl["summary_at"], tl["demo_end"])
            self.assertLess(tl["demo_end"], tl["middle_end"])
            self.assertLess(tl["middle_end"], d)

    def test_transitions_never_overlap_text(self):
        # outgoing fade ends at boundary; incoming starts GAP later
        self.assertGreater(render_video.GAP, 0)
        for template in ("shock_zoom", "editorial_parallax", "split_duel"):
            js = render_video.timeline_js(template, render_video.compute_timeline(17.0))
            self.assertIn('window.__timelines["main"] = tl', js)
            self.assertIn("paused: true", js)


class GuardrailTests(unittest.TestCase):
    def test_forbidden_term_whole_word_case_insensitive(self):
        problems = lint_texts([("copy.hook", "A handy SHORTCUT here")], ["shortcut"])
        self.assertEqual(len(problems), 1)
        self.assertEqual(lint_texts([("copy.hook", "shortcutz and preshortcut")], ["shortcut"]), [])

    def test_required_string_missing(self):
        problems = lint_texts([("copy.author", "by Someone")], [], ["by Alex Rivera"])
        self.assertEqual(len(problems), 1)
        self.assertEqual(lint_texts([("copy.author", "by Alex Rivera")], [], ["by Alex Rivera"]), [])

    def test_config_guardrails(self):
        cfg = example("demo_editorial.json")
        cfg["copy"]["closing"] = "TODO write this"
        self.assertTrue(lint_config(cfg))

    def test_build_aborts_on_guardrail_violation(self):
        cfg = example("demo_shock_zoom.json")
        cfg["copy"]["hook"] = ["lorem ipsum"]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                render_video.build(cfg, os.path.join(tmp, "x.mp4"), tmp, dry_run=True)

    def test_visible_text_ignores_css_and_js(self):
        page = "<style>.todo{}</style><div>Hello</div><script>var todo = 1;</script>"
        self.assertEqual(visible_text(page).split(), ["Hello"])


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe required")
class HtmlGenerationTests(unittest.TestCase):
    def _gsap_available(self):
        try:
            render_video.find_gsap()
            return True
        except RuntimeError:
            return False

    def test_dry_run_generates_html_for_each_template(self):
        if not self._gsap_available():
            self.skipTest("gsap not installed (npm install)")
        for name, marker in (("demo_shock_zoom.json", "shock_zoom"), ("demo_editorial.json", "editorial_parallax"),
                             ("demo_split_duel.json", "split_duel")):
            cfg = example(name)
            with tempfile.TemporaryDirectory() as tmp:
                res = render_video.build(cfg, os.path.join(tmp, "x.mp4"), tmp, dry_run=True)
                with open(res["html"], encoding="utf-8") as fh:
                    page = fh.read()
                self.assertIn(marker, page)
                self.assertIn('data-composition-id="main"', page)
                self.assertIn('data-duration="%s"' % render_video._n(cfg["duration"]), page)
                self.assertEqual(page.count("</script>"), 2)
                self.assertNotRegex(page, r"\$[A-Z_]+")
                self.assertTrue(os.path.isfile(os.path.join(tmp, "project", "assets", "screen.mp4")))
                author = cfg["copy"]["author"]
                self.assertEqual(page.count(author), 1, "author credit must appear exactly once")
                self.assertIn('credit-%s' % cfg["author_position"], page)

    def test_html_is_escaped(self):
        if not self._gsap_available():
            self.skipTest("gsap not installed (npm install)")
        cfg = example("demo_editorial.json")
        cfg["copy"]["closing"] = "<b>Bold</b> & safe"
        cfg["guardrails"]["required_strings"] = []
        with tempfile.TemporaryDirectory() as tmp:
            res = render_video.build(cfg, os.path.join(tmp, "x.mp4"), tmp, dry_run=True)
            with open(res["html"], encoding="utf-8") as fh:
                page = fh.read()
        self.assertIn("&lt;b&gt;Bold&lt;/b&gt; &amp; safe", page)
        self.assertNotIn("<b>Bold</b>", page)

    def test_placeholder_clips_have_expected_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "screen.mp4")
            render_video.make_placeholder_screen(dst, 6.0, "chat", "#F59E0B", {})
            info = render_video.ffprobe(dst)
            v = render_video.video_stream(info)
            self.assertEqual((v["width"], v["height"]), (540, 960))
            intro = os.path.join(tmp, "intro.mp4")
            render_video.make_placeholder_intro(intro, 3.0, "#22C55E", "#0D1117")
            v = render_video.video_stream(render_video.ffprobe(intro))
            self.assertEqual((v["width"], v["height"]), (1080, 1920))


def _make_clip(path, size="1080x1920", rate=30, duration=16, source="testsrc2", audio=True, faststart=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", ("%s:s=%s:r=%s:d=%s" if "=" in source else "%s=s=%s:r=%s:d=%s") % (source, size, rate, duration)]
    if audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", str(duration), "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if faststart:
        cmd += ["-movflags", "+faststart"]
    subprocess.run(cmd + [path], check=True, timeout=120)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe required")
class QaCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _status(self, report, name):
        return [c["ok"] for c in report["checks"] if c["check"] == name][0]

    def test_good_clip_passes(self):
        p = os.path.join(self.tmp, "good.mp4")
        _make_clip(p)
        rep = qa_check.check_video(p)
        self.assertTrue(rep["ok"], rep)

    def test_wrong_resolution_fails(self):
        p = os.path.join(self.tmp, "small.mp4")
        _make_clip(p, size="720x1280")
        rep = qa_check.check_video(p)
        self.assertFalse(self._status(rep, "resolution"))

    def test_wrong_fps_fails(self):
        p = os.path.join(self.tmp, "fps.mp4")
        _make_clip(p, rate=24)
        self.assertFalse(self._status(qa_check.check_video(p), "fps"))

    def test_black_frames_fail(self):
        p = os.path.join(self.tmp, "black.mp4")
        _make_clip(p, source="color=c=black")
        self.assertFalse(self._status(qa_check.check_video(p), "black_frames"))

    def test_short_duration_fails(self):
        p = os.path.join(self.tmp, "short.mp4")
        _make_clip(p, duration=5)
        self.assertFalse(self._status(qa_check.check_video(p), "duration"))

    def test_missing_audio_fails(self):
        p = os.path.join(self.tmp, "silent.mp4")
        _make_clip(p, audio=False)
        self.assertFalse(self._status(qa_check.check_video(p), "audio"))

    def test_lint_from_config_and_cli_terms(self):
        res = qa_check.lint_files(os.path.join(EXAMPLES, "demo_shock_zoom.json"), [], [], [])
        self.assertTrue(res["ok"])
        res = qa_check.lint_files(os.path.join(EXAMPLES, "demo_shock_zoom.json"), [], ["Focus app"], [])
        self.assertFalse(res["ok"])
        res = qa_check.lint_files(None, [], [], ["missing brand"])
        self.assertFalse(res["ok"])

    def test_contact_sheet_png(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")
        p = os.path.join(self.tmp, "good.mp4")
        _make_clip(p)
        sheet = qa_check.contact_sheet(p, os.path.join(self.tmp, "sheet.png"), step=1.5)
        from PIL import Image
        with Image.open(sheet) as im:
            self.assertEqual(im.format, "PNG")
            self.assertGreater(im.size[0], 1000)

    def test_cli_exit_codes(self):
        p = os.path.join(self.tmp, "good.mp4")
        _make_clip(p)
        self.assertEqual(qa_check.main([p, "--no-sheet"]), 0)
        bad = os.path.join(self.tmp, "small.mp4")
        _make_clip(bad, size="720x1280")
        self.assertEqual(qa_check.main([bad, "--no-sheet"]), 1)


if __name__ == "__main__":
    unittest.main()
