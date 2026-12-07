"""The unfocused-window views: captured only while the window is unfocused."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fxcss import capture, core

PNG = b"\x89PNG" + b"x" * 4000


class UnfocusedWindowViewTests(unittest.TestCase):
    """A capture of a window that has its focus back is an ordinary window.

    Marionette draws the window the same whether it has focus or not, so two
    captures agreeing says nothing about which state they are of.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        patcher = patch.object(core.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_views(self, unfocus, still_unfocused, modes=("light", "dark")):
        """Run the views against a stand-in browser.

        `unfocus` is what each attempt to take focus away reports, and
        `still_unfocused` what the window says once each capture has settled.
        """
        unfocus, still_unfocused = iter(unfocus), iter(still_unfocused)
        answers = {core.WINDOW_UNFOCUSED: lambda: next(still_unfocused),
                   core.LAYOUT_STATE: lambda: {"width": 4, "height": 4, "boxes": []}}
        session = Mock()
        session.m.async_script.side_effect = lambda script, args=None: (
            next(unfocus) if script == core.UNFOCUS_WINDOW else True)
        session.m.script.side_effect = lambda script, args=None: answers.get(script, lambda: 1)()
        session.m.screenshot.return_value = PNG
        coverage = {"unsupported": {}, "failed": {}}
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            core._capture_unfocused_views(session, self.out, modes, coverage)
        return session, coverage, printed.getvalue()

    def scripts(self, method):
        return [call.args[0] for call in method.call_args_list]

    def test_both_schemes_are_captured_and_the_focus_taker_is_closed(self):
        session, coverage, printed = self.run_views([True, True], [True, True])
        self.assertEqual(coverage["failed"], {})
        for name in ("light-12-unfocused", "dark-12-unfocused"):
            self.assertEqual((self.out / f"{name}.png").read_bytes(), PNG)
            self.assertIn(f"captured {name}.png", printed)
        self.assertEqual([call.args[0] for call in session.set_dark.call_args_list],
                         [False, True])
        self.assertEqual(session.m.script.call_args_list[-1].args,
                         (core.CLOSE_FOCUS_TAKER, [core.FOCUS_TAKER]))
        layout = json.loads((self.out / capture.LAYOUT).read_text())
        self.assertEqual(sorted(layout), ["dark-12-unfocused", "light-12-unfocused"])

    def test_a_capture_is_not_kept_when_the_window_has_focus_again(self):
        session, coverage, printed = self.run_views([True, True], [False, True], modes=("light",))
        self.assertEqual(coverage["failed"], {})
        self.assertTrue((self.out / "light-12-unfocused.png").is_file())
        self.assertEqual(self.scripts(session.m.async_script).count(core.UNFOCUS_WINDOW), 2)
        # `fxcss check` counts every "captured" line as a finished view.
        self.assertEqual(printed.count("captured light-12-unfocused.png"), 1)
        self.assertIn("attempt 2 of 3", printed)

    def test_a_window_that_keeps_focus_fails_its_view_and_the_next_carries_on(self):
        session, coverage, printed = self.run_views(
            [False, "Error: no window", True, True], [False, True])
        self.assertEqual(coverage["failed"], {"light-12-unfocused": capture.WINDOW_KEPT_FOCUS})
        self.assertFalse((self.out / "light-12-unfocused.png").exists())
        self.assertNotIn("light-12-unfocused", (self.out / capture.LAYOUT).read_text())
        self.assertIn(f"  failed light-12-unfocused: {capture.WINDOW_KEPT_FOCUS}", printed)
        self.assertTrue((self.out / "dark-12-unfocused.png").is_file())
        self.assertIn(core.CLOSE_FOCUS_TAKER, self.scripts(session.m.script))

    def test_the_focus_taker_is_closed_when_a_capture_raises(self):
        session = Mock()
        session.m.async_script.side_effect = core.MarionetteError("gone")
        with self.assertRaises(core.MarionetteError):
            core._capture_unfocused_views(session, self.out, ("light",), {"failed": {}})
        session.m.script.assert_called_once_with(core.CLOSE_FOCUS_TAKER, [core.FOCUS_TAKER])


class UnfocusedWindowInventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_the_view_is_expected_once_per_colour_scheme(self):
        names = capture.expected_views()
        self.assertIn("light-12-unfocused", names)
        self.assertIn("dark-12-unfocused", names)
        self.assertEqual(capture.title_for("dark-12-unfocused"), ("Unfocused window", "dark"))
        self.assertEqual(capture.category_for("light-12-unfocused"), "Window")

    def test_a_baseline_made_before_the_view_existed_is_still_complete(self):
        views = {"light-12-unfocused", "dark-12-unfocused"}
        self.assertLessEqual(views, capture.new_since("0.27.0"))
        self.assertFalse(views & capture.new_since("0.28.0"))
        old = [name for name in capture.expected_views() if name not in views]
        for name in old:
            (self.root / f"{name}.png").write_bytes(PNG)
        capture.write_coverage(self.root, {"version": "158.0"}, old)
        path = self.root / capture.REPORT
        data = json.loads(path.read_text())
        data["fxcss"] = "0.27.0"
        path.write_text(json.dumps(data))
        capture.validate_coverage(self.root)

    def test_a_window_that_kept_focus_is_never_an_accepted_skip(self):
        names = capture.expected_views()
        for name in names:
            if name != "dark-12-unfocused":
                (self.root / f"{name}.png").write_bytes(PNG)
        capture.write_coverage(self.root, {"version": "158.0"}, names,
                               {"dark-12-unfocused": capture.WINDOW_KEPT_FOCUS})
        with self.assertRaisesRegex(ValueError, "dark-12-unfocused"):
            capture.validate_coverage(self.root, names)


if __name__ == "__main__":
    unittest.main()
