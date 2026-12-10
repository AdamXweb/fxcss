"""The address-bar-results views: captured only while the dropdown shows its results."""

import contextlib
import inspect
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fxcss import capture, compare, core

PNG = b"\x89PNG" + b"x" * 4000


class UrlbarResultsViewTests(unittest.TestCase):
    """A capture of a closed dropdown is an ordinary window.

    Marionette draws the window the same whatever the address bar shows, so
    two captures agreeing says nothing about whether the results were there.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        patcher = patch.object(core.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def browser(self, opened=(), still_shown=(), seeded=True):
        """A stand-in browser.

        `opened` is what each attempt to open the results reports, and
        `still_shown` what the dropdown says once each capture has settled.
        """
        opened, still_shown = iter(opened), iter(still_shown)
        answers = {core.URLBAR_RESULTS_SHOWN: lambda: next(still_shown),
                   core.VIEWPORT_SIZE: lambda: [1280, 480],
                   core.LAYOUT_STATE: lambda: {"width": 4, "height": 4, "boxes": []}}
        replies = {core.OPEN_URLBAR_RESULTS: lambda: next(opened),
                   core.SEED_URLBAR_RESULTS: lambda: seeded}
        session = Mock()
        session.m.async_script.side_effect = lambda script, args=None: (
            replies.get(script, lambda: True)())
        session.m.script.side_effect = lambda script, args=None: answers.get(script, lambda: 1)()
        session.m.screenshot.return_value = PNG
        return session

    def run_views(self, opened, still_shown, modes=("light", "dark"), seeded=True):
        session = self.browser(opened, still_shown, seeded)
        coverage = {"unsupported": {}, "failed": {}}
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            core._capture_urlbar_results_views(session, self.out, modes, coverage)
        return session, coverage, printed.getvalue()

    def scripts(self, method):
        return [call.args[0] for call in method.call_args_list]

    def test_both_schemes_are_captured_from_the_seeded_bookmarks(self):
        session, coverage, printed = self.run_views([True, True], [True, True])
        self.assertEqual(coverage["failed"], {})
        for name in ("light-13-urlbar-results", "dark-13-urlbar-results"):
            self.assertEqual((self.out / f"{name}.png").read_bytes(), PNG)
            self.assertIn(f"captured {name}.png", printed)
        self.assertEqual([call.args[0] for call in session.set_dark.call_args_list],
                         [False, True])
        calls = [call.args for call in session.m.async_script.call_args_list]
        self.assertEqual(calls[0], (core.SEED_URLBAR_RESULTS,
                                    [[list(b) for b in core.URLBAR_RESULTS_BOOKMARKS]]))
        # Focus first each time: Firefox closes the dropdown in a window without it.
        self.assertEqual(calls[1:], [(core.ACTIVATE_WINDOW,),
                                     (core.OPEN_URLBAR_RESULTS, [core.URLBAR_RESULTS_QUERY])] * 2)
        layout = json.loads((self.out / capture.LAYOUT).read_text())
        self.assertEqual(sorted(layout), ["dark-13-urlbar-results", "light-13-urlbar-results"])

    def test_the_pointer_is_parked_clear_of_the_dropdown_before_it_opens(self):
        session, _coverage, _printed = self.run_views([True], [True], modes=("light",))
        (command, body), = [call.args for call in session.m.command.call_args_list]
        self.assertEqual(command, "WebDriver:PerformActions")
        move, = body["actions"][0]["actions"]
        self.assertEqual((move["type"], move["x"], move["y"]), ("pointerMove", 640, 472))
        order = [name for name, _args, _kwargs in session.m.mock_calls]
        self.assertLess(order.index("command"), order.index("screenshot"))

    def test_the_address_bar_is_put_back_after_each_scheme(self):
        session, _coverage, _printed = self.run_views([True, True], [True, True])
        scripts = self.scripts(session.m.script)
        self.assertEqual(scripts.count(core.RESTORE_URLBAR), 2)
        self.assertEqual(scripts[-1], core.RESTORE_URLBAR)

    def test_a_capture_is_not_kept_when_it_is_no_longer_of_the_results(self):
        session, coverage, printed = self.run_views([True] * 3, [False, False, True],
                                                    modes=("light",))
        self.assertEqual(coverage["failed"], {})
        self.assertTrue((self.out / "light-13-urlbar-results.png").is_file())
        scripts = self.scripts(session.m.async_script)
        self.assertEqual(scripts.count(core.OPEN_URLBAR_RESULTS), 3)
        self.assertEqual(scripts.count(core.ACTIVATE_WINDOW), 3)
        # `fxcss check` counts every "captured" line as a finished view.
        self.assertEqual(printed.count("captured light-13-urlbar-results.png"), 1)
        self.assertIn("the results were not open in a focused window; opening them again "
                      "(attempt 2 of 3)", printed)
        self.assertIn("(attempt 3 of 3)", printed)

    def test_results_that_never_show_fail_their_view_and_the_next_carries_on(self):
        problem = "TypeError: bar.search is not a function"
        session, coverage, printed = self.run_views([True, problem, True, True],
                                                    [False, False, True])
        self.assertEqual(coverage["failed"],
                         {"light-13-urlbar-results": capture.RESULTS_NOT_SHOWN})
        self.assertFalse((self.out / "light-13-urlbar-results.png").exists())
        self.assertNotIn("light-13-urlbar-results", (self.out / capture.LAYOUT).read_text())
        self.assertIn(f"  failed light-13-urlbar-results: {capture.RESULTS_NOT_SHOWN}", printed)
        # What Firefox said is passed on, not replaced by a guess.
        self.assertIn(f"opening the results returned {problem!r}; opening them again "
                      "(attempt 3 of 3)", printed)
        self.assertTrue((self.out / "dark-13-urlbar-results.png").is_file())
        self.assertEqual(self.scripts(session.m.script).count(core.RESTORE_URLBAR), 2)

    def test_bookmarks_that_could_not_be_added_are_said_and_the_view_still_decides(self):
        _session, coverage, printed = self.run_views(
            [True] * 3, [False] * 3, modes=("light",), seeded="Error: no places")
        self.assertIn("seeding the address bar's results returned 'Error: no places'", printed)
        self.assertEqual(coverage["failed"],
                         {"light-13-urlbar-results": capture.RESULTS_NOT_SHOWN})

    def test_the_address_bar_is_put_back_when_a_capture_raises(self):
        session = self.browser()
        session.m.screenshot.side_effect = core.MarionetteError("gone")
        session.m.async_script.side_effect = None
        session.m.async_script.return_value = True
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(core.MarionetteError):
                core._capture_urlbar_results_views(session, self.out, ("light",), {"failed": {}})
        self.assertEqual(self.scripts(session.m.script)[-1], core.RESTORE_URLBAR)

    def test_the_typed_word_finds_only_the_seeded_bookmarks(self):
        word = core.URLBAR_RESULTS_QUERY
        for title, url in core.URLBAR_RESULTS_BOOKMARKS:
            self.assertIn(word, title.lower())
            self.assertIn(word, url)
            # A host that starts with the word would be completed inline
            # instead, and the first row would stop being a search.
            self.assertFalse(url.split("//", 1)[1].startswith(word))
        # Nothing else these captures start with may match it.
        self.assertNotIn(word, core.SEED_BOOKMARKS.lower())
        self.assertNotIn(word, json.dumps(core.SAMPLE_PAGES).lower())


class UrlbarResultsScriptTests(unittest.TestCase):
    """The chrome scripts, as far as their text can be held to."""

    def test_the_results_are_opened_by_a_search_and_waited_for(self):
        script = core.OPEN_URLBAR_RESULTS
        self.assertLess(script.index("bar.focus();"), script.index("bar.search(query);"))
        self.assertLess(script.index("bar.search(query);"),
                        script.index("await bar.lastQueryContextPromise;"))
        self.assertLess(script.index("await bar.lastQueryContextPromise;"),
                        script.index("done(true);"))

    def test_the_bookmarks_are_kept_off_the_toolbar_every_view_shows(self):
        self.assertIn("parentGuid: PlacesUtils.bookmarks.menuGuid", core.SEED_URLBAR_RESULTS)
        self.assertNotIn("toolbarGuid", core.SEED_URLBAR_RESULTS)

    def test_a_capture_is_kept_only_in_the_state_the_view_is_for(self):
        urls = json.dumps([url for _title, url in core.URLBAR_RESULTS_BOOKMARKS])
        self.assertTrue(core.URLBAR_RESULTS_SHOWN.rstrip().endswith(
            'return win.gURLBar.view.isOpen\n'
            '  && doc.getElementById("urlbar").hasAttribute("focused")\n'
            '  && !doc.documentElement.matches(":-moz-window-inactive")\n'
            '  && !doc.querySelector("#urlbar .urlbarView-row:hover")\n'
            f'  && {urls}.every(url => listed.has(url));'), core.URLBAR_RESULTS_SHOWN)

    def test_rows_a_theme_hides_still_count_as_listed(self):
        # Asked of Firefox, not measured: a theme that hides rows would
        # otherwise never have this view captured at all.
        script = core.URLBAR_RESULTS_SHOWN
        self.assertIn(".filter(row => row.result && !row.hidden)", script)
        self.assertNotIn("getBoundingClientRect", script)
        self.assertNotIn("checkVisibility", script)


class UrlbarResultsSessionTests(unittest.TestCase):
    def test_the_session_takes_nothing_from_the_network_and_keeps_bookmark_rows(self):
        self.assertEqual(
            sorted(line for line in core.URLBAR_RESULTS_PREFS.splitlines() if line),
            ['user_pref("browser.search.suggest.enabled", false);',
             'user_pref("browser.urlbar.speculativeConnect.enabled", false);',
             'user_pref("browser.urlbar.suggest.bookmark", true);',
             'user_pref("browser.urlbar.suggest.quickactions", false);',
             'user_pref("browser.urlbar.suggest.searches", false);',
             'user_pref("browser.urlbar.suggest.trending", false);'])

    def test_a_themes_own_preferences_cannot_turn_the_rows_off(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, profile = Path(temp) / "theme", Path(temp) / "profile"
            (repo / "chrome").mkdir(parents=True)
            (repo / "chrome/userChrome.css").write_text("")
            profile.mkdir()
            core.build_profile(
                repo, profile, extra_prefs=core.URLBAR_RESULTS_PREFS,
                theme_prefs='user_pref("browser.urlbar.suggest.bookmark", false);\n')
            lines = [line for line in (profile / "user.js").read_text().splitlines()
                     if "browser.urlbar.suggest.bookmark" in line]
        self.assertEqual(lines, ['user_pref("browser.urlbar.suggest.bookmark", false);',
                                 'user_pref("browser.urlbar.suggest.bookmark", true);'])

    def test_capture_views_gives_the_view_its_own_session_after_the_unfocused_one(self):
        source = inspect.getsource(core._capture_views)
        own = ("        with session.capture_session(extra_prefs=URLBAR_RESULTS_PREFS) as ur:\n"
               "            ur.setup_window()\n"
               "            _capture_urlbar_results_views(ur, outdir, modes, coverage)\n")
        self.assertEqual(source.count(own), 1)
        self.assertEqual(source.count("URLBAR_RESULTS"), 1)
        order = [source.index(step) for step in (
            "_capture_surface_views(sf, outdir, modes, coverage)",
            "_capture_unfocused_views(uf, outdir, modes, coverage)", own, "# Optional stylesheets, one capture per variant.")]
        self.assertEqual(order, sorted(order))


class UrlbarResultsPlacementTests(unittest.TestCase):
    """A change in the open dropdown belongs to the address bar on every Firefox.

    The boxes are the ones recorded with the starter theme on Firefox 162,
    where #urlbar stays the size of the field, and on ESR 153, where it grows
    around the dropdown and ends up larger than the navigation toolbar. The
    tab strip is where a theme with its tabs under the toolbars has it: under
    the dropdown.
    """

    NAME = "light-13-urlbar-results"
    FRAME = (1280, 480)
    TABS = ["Tabs", 0, 127, 1280, 40]
    PAGE = ["Content", 0, 167, 1280, 313]
    LAYOUTS = {
        "162": [["Toolbars", 0, 44, 1280, 43], ["Address bar", 251, 48, 814, 34],
                ["Address bar", 252, 49, 812, 32], ["Address bar", 249, 78, 819, 199, "over"],
                ["Address bar", 244, 63, 828, 218, "over"], TABS, PAGE],
        "esr153": [["Toolbars", 0, 44, 1280, 43], ["Address bar", 218, 44, 844, 222],
                   ["Address bar", 219, 45, 842, 42], ["Address bar", 226, 87, 828, 178, "over"],
                   TABS, PAGE],
    }
    # The rows, the whole dropdown, what was typed, and one small spot in a
    # row that has the tab strip under it.
    REGIONS = {"162": [(256, 104, 1064, 272), (248, 64, 1072, 280), (312, 56, 400, 72),
                       (880, 136, 904, 152)],
               "esr153": [(232, 96, 1048, 264), (224, 48, 1056, 264), (280, 56, 368, 72),
                          (880, 136, 904, 152)]}

    def located(self, firefox, boxes):
        layout = {self.NAME: {"width": 1280, "height": 480, "boxes": boxes}}
        return [compare.locate(self.NAME, region, self.FRAME, layout)[0]
                for region in self.REGIONS[firefox]]

    def test_the_dropdown_and_the_field_are_recorded_as_landmarks(self):
        selectors = {selector for category, selector in capture.LAYOUT_LANDMARKS
                     if category == "Address bar"}
        self.assertLessEqual({"#urlbar", "#urlbar .urlbar-input-container"}
                             | capture.LAYOUT_OVERLAYS, selectors)
        self.assertEqual(capture.LAYOUT_OVERLAYS,
                         {"#urlbar .urlbarView", "#urlbar .urlbarView-background"})

    def test_the_layout_script_marks_what_lies_over_the_window(self):
        m = Mock()
        m.script.return_value = {"width": 4, "height": 4, "boxes": []}
        with tempfile.TemporaryDirectory() as temp:
            core._record_layout(m, Path(temp), self.NAME)
        script, (landmarks,) = m.script.call_args.args
        self.assertIs(script, core.LAYOUT_STATE)
        self.assertEqual({selector for _category, selector, over in landmarks if over},
                         capture.LAYOUT_OVERLAYS)
        self.assertEqual([pair[:2] for pair in landmarks],
                         [list(pair) for pair in capture.LAYOUT_LANDMARKS])
        self.assertIn('.concat(over ? ["over"] : [])', core.LAYOUT_STATE)

    def test_changes_in_the_open_dropdown_are_address_bar_changes(self):
        for firefox, boxes in self.LAYOUTS.items():
            with self.subTest(firefox=firefox):
                self.assertEqual(self.located(firefox, boxes), ["Address bar"] * 4)

    def test_the_boxes_recorded_before_filed_them_elsewhere(self):
        # What the test above is for: the same regions against only the boxes
        # that used to be recorded.
        self.assertEqual(self.located("162", [self.LAYOUTS["162"][i] for i in (0, 1, 5, 6)]),
                         ["Content", "Content", "Address bar", "Tabs"])
        self.assertEqual(self.located("esr153", [self.LAYOUTS["esr153"][i] for i in (0, 1, 4, 5)]),
                         ["Address bar", "Address bar", "Toolbars", "Tabs"])

    def test_a_dropdown_that_merely_overlaps_a_change_does_not_take_it(self):
        # Most of this region is tab strip outside the dropdown.
        layout = {self.NAME: {"width": 1280, "height": 480, "boxes": self.LAYOUTS["162"]}}
        category, _box = compare.locate(self.NAME, (0, 128, 1280, 160), self.FRAME, layout)
        self.assertEqual(category, "Tabs")

    def test_a_malformed_overlay_box_is_ignored(self):
        for bad in (["Address bar", 0, 0, 1280, 480, "under"], ["Address bar", 0, 0, 1280, 480, 1],
                    ["Address bar", 0, 0, 1280, 480, "over", "over"]):
            with self.subTest(bad=bad):
                layout = {self.NAME: {"width": 1280, "height": 480, "boxes": [bad, self.PAGE]}}
                category, _box = compare.locate(self.NAME, (0, 200, 100, 300), self.FRAME, layout)
                self.assertEqual(category, "Content")


class UrlbarResultsInventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_the_view_is_expected_once_per_colour_scheme(self):
        names = capture.expected_views()
        self.assertIn("light-13-urlbar-results", names)
        self.assertIn("dark-13-urlbar-results", names)
        self.assertEqual(capture.title_for("dark-13-urlbar-results"),
                         ("Address bar results", "dark"))
        self.assertEqual(capture.category_for("light-13-urlbar-results"), "Address bar")

    def test_a_baseline_made_before_the_view_existed_is_still_complete(self):
        views = {"light-13-urlbar-results", "dark-13-urlbar-results"}
        self.assertLessEqual(views, capture.new_since("0.27.0"))
        self.assertFalse(views & capture.new_since("0.28.0"))
        new = capture.new_since("0.27.0")
        old = [name for name in capture.expected_views() if name not in new]
        for name in old:
            (self.root / f"{name}.png").write_bytes(PNG)
        capture.write_coverage(self.root, {"version": "158.0"}, old)
        path = self.root / capture.REPORT
        data = json.loads(path.read_text())
        data["fxcss"] = "0.27.0"
        path.write_text(json.dumps(data))
        capture.validate_coverage(self.root)

    def test_results_that_never_showed_are_never_an_accepted_skip(self):
        names = capture.expected_views()
        for name in names:
            if name != "dark-13-urlbar-results":
                (self.root / f"{name}.png").write_bytes(PNG)
        capture.write_coverage(self.root, {"version": "158.0"}, names,
                               {"dark-13-urlbar-results": capture.RESULTS_NOT_SHOWN})
        with self.assertRaisesRegex(ValueError, "dark-13-urlbar-results"):
            capture.validate_coverage(self.root, names)


if __name__ == "__main__":
    unittest.main()
