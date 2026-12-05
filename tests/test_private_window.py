"""The private-window view, with a stand-in for Marionette and for Firefox.

A real Firefox is needed to see the window; these pin what does not need one:
that the fixture page is not loaded until the window's own first page has
finished, that a browser with no remote tab yet is waited out rather than
ending the run, and that a window which never becomes usable costs only its
own view. The readiness script itself runs under Node against fake windows.
"""
import contextlib
import inspect
import io
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from fxcss import core

VIEW = "extra-08-private"
URL = "file:///pages/start.html"

# What Firefox 161 answered when the fixture was loaded into a private window
# whose browser had no remote tab yet, as Marionette.command reports it.
REMOTE_TAB_NULL = "WebDriver:ExecuteScript failed: " + str({
    "error": "javascript error",
    "message": "TypeError: can't access property \"maybeCancelContentJSExecution\", "
               "this._browser.frameLoader.remoteTab is null"})
OTHER_ERROR = "WebDriver:ExecuteScript failed: " + str({
    "error": "javascript error", "message": "TypeError: browser.loadURI is not a function"})

# The newest window as the step sees it while a private window comes up: still
# the main window, then the private one on its blank placeholder, then loading
# its own first page, then done.
MAIN = {"ready": False, "mode": None, "connected": True, "attached": True,
        "document": "file:///pages/docs.html", "loading": False}
BLANK = dict(MAIN, mode="temporary", document="about:blank")
LOADING = dict(BLANK, document="about:privatebrowsing", loading=True)
READY = dict(LOADING, ready=True, loading=False)

LOADED = [{"url": URL, "title": "Start", "busy": False, "loading": False, "iconReady": True}]
STILL_LOADING = [dict(LOADED[0], busy=True, loading=True, iconReady=False)]


class Clock:
    """time.sleep and time.monotonic that pass time without waiting for it."""

    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class PrivateWindow:
    """A Marionette that answers what the private-window step asks of it.

    `states`, `loads` and `pages` are the answers to successive reads of the
    window's state, attempts to load the fixture and reads of its page; the
    last one repeats. An exception among them is raised instead. `events` is
    what the step did, in order.
    """

    def __init__(self, states=(READY,), loads=(True,), pages=(LOADED,), opens=True,
                 closes=True):
        self.answers = {core.PRIVATE_WINDOW_STATE: list(states),
                        core.NAVIGATE_REPLACING: list(loads),
                        core.FIXTURE_PAGES_STATE: list(pages),
                        core.OPEN_PRIVATE: [opens],
                        core.CLOSE_PRIVATE_WINDOWS: [closes],
                        core.RESIZE: [[core.WINDOW_WIDTH, core.WINDOW_HEIGHT]]}
        self.names = {core.PRIVATE_WINDOW_STATE: "state", core.NAVIGATE_REPLACING: "load",
                      core.FIXTURE_PAGES_STATE: "pages", core.OPEN_PRIVATE: "open",
                      core.CLOSE_PRIVATE_WINDOWS: "close", core.RESIZE: "resize"}
        self.handles = ["main"]
        self.events = []
        self.loaded = []

    def script(self, source, args=None):
        self.events.append(self.names[source])
        answers = self.answers[source]
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        if source == core.OPEN_PRIVATE:
            self.handles.append("private")
        elif source == core.CLOSE_PRIVATE_WINDOWS:
            self.handles = [handle for handle in self.handles if handle != "private"]
        elif source == core.NAVIGATE_REPLACING:
            self.loaded.append(args)
        elif source == core.RESIZE:
            self.resized = args
        return answer

    def command(self, name, params=None):
        if name == "WebDriver:GetWindowHandle":
            return "main"
        if name == "WebDriver:GetWindowHandles":
            return list(self.handles)
        if name == "WebDriver:SwitchToWindow":
            if params["handle"] not in self.handles:
                raise core.MarionetteError("no such window")
            self.events.append("switch to " + params["handle"])
            return None
        raise AssertionError(f"unexpected command {name}")


class PrivateWindowCaptureTests(unittest.TestCase):
    def capture(self, window, timeout=30, shot_error=None):
        session = core.Session.__new__(core.Session)
        session.m = window
        session.urls = {"start.html": URL}
        session.apply_harness_css = lambda: window.events.append("harness css")
        self.clock = Clock()
        self.coverage = {"info": {}, "unsupported": {}, "failed": {}}
        self.shots = []
        output = io.StringIO()

        def shot(m, outdir, name, **options):
            window.events.append("shot")
            self.shots.append((m, outdir, name, options))
            if shot_error:
                raise shot_error

        with patch.object(core.time, "sleep", self.clock.sleep), \
                patch.object(core.time, "monotonic", self.clock.monotonic), \
                patch.object(core, "_shot", shot), contextlib.redirect_stdout(output):
            core._capture_private_view(session, Path("shots"), self.coverage, timeout=timeout)
        return output.getvalue()

    def assert_skipped(self, window, output, reason):
        """The view was given up on, and nothing else was: the run goes on."""
        self.assertEqual(self.shots, [])
        self.assertTrue(self.coverage["failed"][VIEW].startswith(reason),
                        self.coverage["failed"])
        self.assertIn(f"  note: {reason}", output)
        self.assertTrue(output.rstrip().endswith("; skipping that view"), output)
        # The window is closed and the main one is current again for the next view.
        self.assertEqual(window.events[-2:], ["close", "switch to main"])
        self.assertEqual(window.handles, ["main"])

    def test_the_fixture_is_loaded_only_once_the_windows_first_page_has_finished(self):
        window = PrivateWindow(states=[MAIN, BLANK, LOADING, READY])
        output = self.capture(window)
        self.assertEqual(window.events, [
            "open", "state", "state", "state", "state", "switch to private", "harness css",
            "resize", "load", "pages", "shot", "close", "switch to main"])
        self.assertEqual(self.shots, [(window, Path("shots"), VIEW, {"layout": True})])
        self.assertEqual(window.loaded, [[URL]])
        self.assertEqual(window.resized, [core.WINDOW_WIDTH, core.WINDOW_HEIGHT])
        # Three polls, the settle before the screenshot, the close.
        self.assertEqual(self.clock.sleeps, [0.25, 0.25, 0.25, 3.0, 1.5])
        self.assertEqual(self.coverage["failed"], {})
        self.assertEqual(output, "")

    def test_a_window_that_is_ready_at_once_is_not_made_to_wait(self):
        window = PrivateWindow()
        self.capture(window)
        self.assertEqual(window.events[:3], ["open", "state", "switch to private"])
        self.assertEqual(self.clock.sleeps, [3.0, 1.5])

    def test_the_screenshot_waits_for_the_fixture_page_itself(self):
        window = PrivateWindow(pages=[STILL_LOADING, STILL_LOADING, LOADED])
        self.capture(window)
        self.assertEqual(window.events[window.events.index("load"):], [
            "load", "pages", "pages", "pages", "shot", "close", "switch to main"])
        # One load only: a second would be a second navigation to settle.
        self.assertEqual(window.loaded, [[URL]])
        self.assertEqual(len(self.shots), 1)

    def test_a_missing_remote_tab_is_waited_out_and_the_load_retried(self):
        window = PrivateWindow(states=[READY, dict(READY, ready=False, attached=False), READY],
                               loads=[core.MarionetteError(REMOTE_TAB_NULL), True])
        output = self.capture(window)
        # The window is switched to, styled and sized once, not once per try.
        self.assertEqual(window.events, [
            "open", "state", "switch to private", "harness css", "resize", "load",
            "state", "state", "load", "pages", "shot", "close", "switch to main"])
        self.assertEqual(window.loaded, [[URL]])
        self.assertEqual(len(self.shots), 1)
        self.assertEqual(self.coverage["failed"], {})
        self.assertIn("  note: private window was not ready for a page load", output)
        self.assertNotIn("skipping", output)

    def test_a_window_that_never_becomes_ready_costs_only_its_own_view(self):
        window = PrivateWindow(states=[MAIN, BLANK])
        output = self.capture(window)
        self.assert_skipped(window, output, "private window was not ready in 30s")
        self.assertIn("'document': 'about:blank'", output)
        # Bounded: polled for the whole allowance and not a moment longer, and
        # the window is never switched to or loaded into.
        self.assertEqual(window.events, ["open"] + ["state"] * 121 + ["close", "switch to main"])
        self.assertEqual(self.clock.sleeps, [0.25] * 120 + [1.5])

    def test_a_remote_tab_that_never_attaches_is_skipped_not_raised(self):
        window = PrivateWindow(loads=[core.MarionetteError(REMOTE_TAB_NULL)])
        output = self.capture(window)
        self.assert_skipped(window, output, "private window could not start a page load in 30s")
        self.assertIn("remoteTab is null", self.coverage["failed"][VIEW])
        self.assertEqual(window.events.count("load"), 121)
        self.assertEqual(window.events.count("switch to private"), 1)

    def test_readiness_and_the_retries_share_one_allowance(self):
        window = PrivateWindow(states=[BLANK] * 60 + [READY],
                               loads=[core.MarionetteError(REMOTE_TAB_NULL)])
        output = self.capture(window)
        self.assert_skipped(window, output, "private window could not start a page load in 30s")
        # 15s went on the window; the retries get the other 15s, not a new 30s.
        self.assertEqual(window.events.count("load"), 61)

    def test_a_fixture_page_that_never_loads_is_skipped(self):
        window = PrivateWindow(pages=[STILL_LOADING])
        output = self.capture(window)
        self.assert_skipped(window, output, "private window did not load its page in 30s")
        self.assertEqual(window.events.count("pages"), 121)
        self.assertEqual(window.loaded, [[URL]])

    def test_a_shorter_allowance_is_honoured(self):
        window = PrivateWindow(states=[BLANK])
        output = self.capture(window, timeout=2)
        self.assert_skipped(window, output, "private window was not ready in 2s")
        self.assertEqual(window.events.count("state"), 9)

    def test_any_other_failure_while_preparing_skips_the_view_without_a_retry(self):
        window = PrivateWindow(loads=[core.MarionetteError(OTHER_ERROR)])
        output = self.capture(window)
        self.assert_skipped(window, output, "private window could not be prepared")
        self.assertIn("loadURI is not a function", self.coverage["failed"][VIEW])
        self.assertEqual(window.events.count("load"), 1)

    def test_a_window_that_cannot_be_opened_is_skipped(self):
        window = PrivateWindow(opens=core.MarionetteError(OTHER_ERROR))
        output = self.capture(window)
        self.assert_skipped(window, output, "private window could not be prepared")
        self.assertEqual(window.events, ["open", "close", "switch to main"])

    def test_a_failed_screenshot_restores_the_original_window(self):
        window = PrivateWindow()
        window.handles.insert(0, "another")
        with self.assertRaisesRegex(OSError, "disk full"):
            self.capture(window, shot_error=OSError("disk full"))
        self.assertEqual(window.events[-2:], ["close", "switch to main"])
        self.assertEqual(window.handles, ["another", "main"])

    def test_a_window_that_cannot_be_closed_still_ends_the_run(self):
        # Carrying on with a second window open would photograph the wrong one.
        gone = core.MarionetteError("Marionette connection closed unexpectedly")
        with self.assertRaises(core.MarionetteError) as raised:
            self.capture(PrivateWindow(closes=gone))
        self.assertIs(raised.exception, gone)

    def test_the_wait_returns_the_last_state_it_read(self):
        window = PrivateWindow(states=[None, BLANK, READY])
        clock = Clock()
        with patch.object(core.time, "sleep", clock.sleep), \
                patch.object(core.time, "monotonic", clock.monotonic):
            self.assertEqual(core._wait_for_private_window(window, clock.now + 30, "private"), READY)
            self.assertEqual(clock.sleeps, [0.25, 0.25])
            window = PrivateWindow(states=[BLANK])
            self.assertEqual(core._wait_for_private_window(window, clock.now, "private"), BLANK)
            self.assertEqual(window.events, ["state"])

    def test_capture_views_hands_the_window_to_this_step(self):
        # Several changes meet in _capture_views; the run must not get back a
        # copy of the step that opens the window and loads into it unchecked.
        source = inspect.getsource(core._capture_views)
        self.assertIn("_capture_private_view(session, outdir, coverage)", source)
        self.assertNotIn("OPEN_PRIVATE", source)


HARNESS = r"""
const fs = require("node:fs");
const {open, state, load, close, windows} = JSON.parse(fs.readFileSync(0, "utf8"));
global.Ci = {nsIWebNavigation: {LOAD_FLAGS_REPLACE_HISTORY: 64}, nsILoadContext: "context"};
const log = {loads: [], closed: []};

function fake(spec) {
  const b = spec.browser;
  const browser = b && {
    isConnected: b.connected,
    isRemoteBrowser: b.remote,
    frameLoader: b.frameLoader === false ? null : {remoteTab: b.remoteTab ? {} : null},
    browsingContext: b.context === false ? null : {
      isDiscarded: !!b.discarded,
      currentWindowGlobal: b.document ? {documentURI: {spec: b.document}} : null,
    },
    webProgress: {isLoadingDocument: b.loading},
    loadURI(uri, options) { log.loads.push({window: spec.name, uri: uri.spec, options}); },
  };
  const win = {
    name: spec.name,
    browsingContext: {id: spec.mode && spec.owned !== false ? 3 : 1},
    document: {documentElement: {
      getAttribute: name => name === "privatebrowsingmode" ? spec.mode : null}},
    docShell: {QueryInterface(iface) {
      if (spec.opaque) { throw Error("not a load context"); }
      return {usePrivateBrowsing: iface === "context" && !!spec.mode};
    }},
    close() { log.closed.push(spec.name); },
  };
  if (spec.broken) {
    Object.defineProperty(win, "gBrowser", {get() { throw Error("window is not built yet"); }});
  } else if (browser !== undefined) {
    win.gBrowser = {selectedBrowser: browser};
  }
  return win;
}

const run = (source, newest, all, args = []) => {
  global.Services = {
    wm: {getMostRecentWindow: () => newest, getEnumerator: () => all},
    io: {newURI: spec => ({spec})},
    scriptSecurityManager: {getSystemPrincipal: () => "system"},
  };
  return new Function(source)(...args);
};
const states = windows.map(spec => run(state, fake(spec), [], ["3"]));
const all = windows.filter(spec => spec.open).map(fake);
const loaded = run(load, all[all.length - 1], all, ["file:///pages/start.html"]);
const id = run(open, {OpenBrowserWindow: () => all[all.length - 1]}, all);
const count = run(close, all[0], all, [id]);
let closedUnidentified = false;
const unidentified = {close() { closedUnidentified = true; }};
try { run(open, {OpenBrowserWindow: () => unidentified}, []); } catch (e) {
  if (!e.message.includes("no browsing context ID")) throw e;
}
const unknownCount = run(close, all[0], [unidentified, ...all], [null]);
process.stdout.write(JSON.stringify({states, loaded, count, id, closedUnidentified, unknownCount, ...log}));
"""

PRIVATE_PAGE = {"connected": True, "remote": True, "remoteTab": True,
                "document": "about:privatebrowsing", "loading": False}
# name -> (window, whether the step may load the fixture into it)
WINDOWS = {
    "the main window is still the newest": (
        {"mode": None, "browser": dict(PRIVATE_PAGE, document="file:///pages/docs.html"),
         "open": True}, False),
    "pre-existing permanently private main window": (
        {"mode": "permanent", "browser": dict(PRIVATE_PAGE), "open": True, "owned": False}, False),
    "no browser yet": ({"mode": "temporary", "browser": None}, False),
    "browser not connected": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, connected=False)}, False),
    "no remote tab": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, remoteTab=False)}, False),
    "no frame loader": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, frameLoader=False)}, False),
    "no browsing context": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, context=False)}, False),
    "discarded browsing context": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, discarded=True)}, False),
    "no window global": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, document=None)}, False),
    "blank placeholder": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, document="about:blank")}, False),
    "first page still loading": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, loading=True)}, False),
    "window not built": ({"mode": "temporary", "broken": True}, False),
    "an opaque window": ({"mode": None, "opaque": True, "open": True,
                          "browser": dict(PRIVATE_PAGE)}, False),
    "first page finished, in the parent process": (
        {"mode": "temporary", "browser": dict(PRIVATE_PAGE, remote=False, remoteTab=False)},
        True),
    "first page finished": ({"mode": "temporary", "browser": dict(PRIVATE_PAGE), "open": True},
                            True),
}


@unittest.skipUnless(shutil.which("node"), "private window script checks require Node")
class PrivateWindowScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One start of Node for the class; the limit is only there to stop a hang.
        windows = [dict(spec, name=name) for name, (spec, _) in WINDOWS.items()]
        result = subprocess.run(
            [shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"open": core.OPEN_PRIVATE, "state": core.PRIVATE_WINDOW_STATE,
                              "load": core.NAVIGATE_REPLACING,
                              "close": core.CLOSE_PRIVATE_WINDOWS, "windows": windows}),
            text=True, capture_output=True, check=True, timeout=120)
        cls.result = json.loads(result.stdout)

    def test_only_a_private_window_past_its_first_page_is_ready(self):
        for (name, (_, ready)), state in zip(WINDOWS.items(), self.result["states"]):
            with self.subTest(window=name):
                self.assertIs(state["ready"], ready, state)

    def test_the_state_says_what_is_missing(self):
        states = dict(zip(WINDOWS, self.result["states"]))
        self.assertIsNone(states["the main window is still the newest"]["mode"])
        self.assertIs(states["browser not connected"]["connected"], False)
        self.assertIs(states["no remote tab"]["attached"], False)
        self.assertIs(states["no frame loader"]["attached"], False)
        self.assertIsNone(states["no window global"]["document"])
        self.assertIsNone(states["discarded browsing context"]["document"])
        self.assertEqual(states["blank placeholder"]["document"], "about:blank")
        self.assertIs(states["first page still loading"]["loading"], True)
        # A half-built window reads as not ready instead of failing the read.
        self.assertIn("window is not built yet", states["window not built"]["error"])
        self.assertEqual(states["first page finished"], {
            "ready": True, "mode": "temporary", "connected": True, "attached": True,
            "document": "about:privatebrowsing", "loading": False})

    def test_the_fixture_replaces_the_first_page_in_history(self):
        # Replacing leaves one history entry, so Back stays disabled, as it is
        # in a private window nobody has browsed in yet.
        self.assertIs(self.result["loaded"], True)
        self.assertEqual(self.result["loads"], [{
            "window": "first page finished", "uri": "file:///pages/start.html",
            "options": {"triggeringPrincipal": "system", "loadFlags": 64}}])

    def test_only_private_windows_are_closed(self):
        # Not the main window, and not one that cannot say what it is.
        self.assertEqual(self.result["closed"], ["first page finished"])
        self.assertEqual(self.result["count"], 1)

    def test_only_an_identifiable_window_can_be_handed_to_cleanup(self):
        self.assertEqual(self.result["id"], "3")
        self.assertTrue(self.result["closedUnidentified"])
        self.assertEqual(self.result["unknownCount"], 0)


if __name__ == "__main__":
    unittest.main()
