#!/usr/bin/env python3
"""Shared machinery for the fxcss toolkit.

Drives Firefox over Marionette, its built-in automation protocol. Marionette is
plain TCP with length-prefixed JSON, so nothing outside the Python standard
library is needed -- no Selenium, no geckodriver, and therefore no
driver-to-browser version matching to keep working.

Two things here are worth knowing before changing anything:

* Screenshots are taken in Marionette's *chrome* context, which captures the
  browser window's own document. An ordinary WebDriver screenshot only captures
  page content, so toolbars and tabs would never appear.
* Native popup widgets (context menus, the app menu) are separate OS-level
  windows and are absent from those screenshots. See README.md.
"""

import base64
import configparser
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

_LAYOUT_LOCK = threading.Lock()
_LAYOUT_BUFFERS = {}

MARIONETTE_DEFAULT_PORT = 2828
WINDOW_WIDTH = 1280
# Tall enough for the chrome, a strip of page content, and the find bar docked
# at the bottom -- without a screenful of empty page padding in every capture.
WINDOW_HEIGHT = 480


class MarionetteError(RuntimeError):
    pass


class CaptureError(RuntimeError):
    """A capture run ended without a view it should have, for a known reason."""


class BrowserStartupError(MarionetteError):
    """Firefox opened its chrome window without an initial page document."""


class FixtureNavigationStall(MarionetteError):
    """A local fixture page did not load before Marionette's navigation deadline.

    Marionette reports only that its deadline passed. `state` records what the
    tab looked like at that moment -- its remote type, content process, current
    document and loading flags -- so a CI log alone can say whether the tab
    never received a content process or a page was merely slow. None when that
    state could not be collected.
    """

    def __init__(self, message, state=None):
        super().__init__(message)
        self.state = state

    @property
    def unattached(self):
        """Did the stalled tab never get a content process behind it?

        Only this case is the known Windows startup condition, where a browser
        accepts commands but its child processes never come up. A tab with a
        content process that did not finish loading is a different failure.
        """
        return (isinstance(self.state, dict) and "process" in self.state
                and self.state["process"] is None)


def free_port():
    """Pick an unused port for this session's Marionette listener.

    Firefox's default is a fixed 2828. If a previous run leaked a browser (a
    hard kill skips cleanup), a new session would silently attach to that stale
    browser instead of its own -- which looks like the theme mysteriously not
    applying. A per-session port makes that impossible and lets several
    sessions run at once.
    """
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Marionette:
    """Minimal Marionette client. Wire framing is '<byte-length>:<json>'."""

    def __init__(self, host="127.0.0.1", port=MARIONETTE_DEFAULT_PORT):
        self.host, self.port = host, port
        self.sock = None
        self._msgid = 0
        self._buf = bytearray()

    def connect(self, timeout=120, *, process=None):
        """Connect, optionally watching a Firefox process owned by the caller.

        Remote clients have no process to watch and keep their usual socket
        timeouts. Owned launches also poll while waiting for the handshake or
        NewSession response, since the listener can open before Firefox exits.
        """
        deadline = time.monotonic() + timeout
        self._startup_process = process
        self._startup_deadline = deadline
        last = None
        try:
            while time.monotonic() < deadline:
                self._check_startup_process()
                try:
                    self.sock = socket.create_connection(
                        (self.host, self.port), timeout=0.5 if process is not None else 30)
                    self.sock.settimeout(0.5 if process is not None else 180)
                    break
                except OSError as exc:
                    last = exc
                    self._check_startup_process()
                    time.sleep(0.15 if process is not None else 0.5)
            else:
                self._check_startup_process()
                raise MarionetteError(
                    f"could not connect to Marionette at {self.host}:{self.port} "
                    f"in {timeout}s: {last}; check that Firefox is running "
                    "with Marionette enabled and the host/port are reachable")

            self._check_startup_process()
            handshake = self._recv()
            if "marionetteProtocol" not in handshake:
                raise MarionetteError(f"unexpected Marionette handshake: {handshake}")
            self.command("WebDriver:NewSession", {"capabilities": {}})
            self._check_startup_process()
            self.sock.settimeout(180)
        except BaseException as exc:
            if self.sock is not None:
                self.sock.close()
                self.sock = None
            self._buf.clear()
            if isinstance(exc, (OSError, MarionetteError)):
                self._check_startup_process()
                raise MarionetteError(
                    f"Marionette connection at {self.host}:{self.port} failed: {exc}") from exc
            raise
        finally:
            self._startup_process = None

    def _check_startup_process(self):
        process = getattr(self, "_startup_process", None)
        if process is not None:
            code = process.poll()
            if code is not None:
                raise MarionetteError(
                    f"Firefox exited with status {code} before Marionette was ready "
                    f"at {self.host}:{self.port}")

    def _read_more(self):
        while True:
            self._check_startup_process()
            if (getattr(self, "_startup_process", None) is not None
                    and time.monotonic() >= self._startup_deadline):
                raise MarionetteError("timed out waiting for Marionette startup response")
            try:
                chunk = self.sock.recv(1 << 16)
                break
            except socket.timeout:
                if getattr(self, "_startup_process", None) is None:
                    raise
        if not chunk:
            raise MarionetteError("Marionette connection closed unexpectedly")
        self._buf.extend(chunk)

    def _recv(self):
        while True:
            sep = self._buf.find(b":")
            if sep != -1:
                break
            self._read_more()
        need = int(self._buf[:sep])
        del self._buf[:sep + 1]
        while len(self._buf) < need:
            self._read_more()
        payload = bytes(self._buf[:need])
        del self._buf[:need]
        return json.loads(payload.decode("utf-8"))

    def command(self, name, params=None):
        self._msgid += 1
        msg = json.dumps([0, self._msgid, name, params or {}]).encode("utf-8")
        self.sock.sendall(str(len(msg)).encode("ascii") + b":" + msg)
        while True:
            resp = self._recv()
            if isinstance(resp, list) and len(resp) == 4 and resp[0] == 1:
                _, msgid, error, result = resp
                if msgid != self._msgid:
                    continue
                if error:
                    raise MarionetteError(f"{name} failed: {error}")
                return result

    def set_context(self, value):
        # Context switching is a Marionette extension rather than a WebDriver
        # spec command, and its namespace has moved between Firefox versions.
        tried = []
        for name in ("Marionette:SetContext", "WebDriver:SetContext", "setContext"):
            try:
                return self.command(name, {"value": value})
            except MarionetteError as exc:
                if "unknown command" not in str(exc):
                    raise
                tried.append(name)
        raise MarionetteError(f"no usable SetContext command (tried {tried})")

    @staticmethod
    def _unwrap(result):
        if isinstance(result, dict) and set(result) == {"value"}:
            return result["value"]
        return result

    def script(self, source, args=None):
        return self._unwrap(self.command("WebDriver:ExecuteScript", {
            "script": source, "args": args or [],
            "sandbox": "system", "newSandbox": False,
        }))

    def async_script(self, source, args=None, timeout=30000):
        return self._unwrap(self.command("WebDriver:ExecuteAsyncScript", {
            "script": source, "args": args or [],
            "sandbox": "system", "newSandbox": False, "scriptTimeout": timeout,
        }))

    def screenshot(self, element=None):
        params = {"full": True, "hash": False}
        if element is not None:
            params = {"id": element, "full": False, "hash": False, "scroll": False}
        return base64.b64decode(self.command("WebDriver:TakeScreenshot", params)["value"])

    def quit(self):
        try:
            self.command("Marionette:Quit", {"flags": ["eForceQuit"]})
        except Exception:
            pass
        finally:
            if self.sock:
                try:
                    self.sock.close()
                except Exception:
                    pass


# --- profile ---------------------------------------------------------------

EXTRA_PREFS = """
user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true);
user_pref("browser.tabs.inTitlebar", 1);
user_pref("browser.tabs.drawInTitlebar", true);
user_pref("browser.uidensity", 0);
user_pref("marionette.port", %(port)d);

// Skip everything that would otherwise cover the window on first launch.
user_pref("browser.startup.page", 0);
user_pref("browser.startup.homepage", "about:blank");
user_pref("browser.startup.firstrunSkipsHomepage", true);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.newtabpage.enabled", false);
user_pref("browser.messaging-system.whatsNewPanel.enabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("app.update.auto", false);
user_pref("app.update.enabled", false);
user_pref("extensions.update.enabled", false);

// Promos and rollout-gated features add toolbar items that come and go with
// Mozilla's campaigns. Left enabled they can differ between two runs and show
// up as diffs that have nothing to do with the change under test.
user_pref("browser.vpn_promo.enabled", false);
user_pref("browser.promo.focus.enabled", false);
user_pref("browser.contentblocking.report.hide_vpn_banner", true);
user_pref("browser.ipProtection.enabled", false);
user_pref("browser.urlbar.quicksuggest.enabled", false);
user_pref("browser.urlbar.suggest.quicksuggest.sponsored", false);
user_pref("extensions.pocket.enabled", false);
user_pref("app.normandy.enabled", false);
user_pref("app.shield.optoutstudies.enabled", false);
user_pref("messaging-system.rsexperimentloader.enabled", false);
user_pref("browser.discovery.enabled", false);

// Determinism.
user_pref("toolkit.cosmeticAnimations.enabled", false);
user_pref("ui.prefersReducedMotion", 1);
// A blinking caret in a focused text field lands in a different phase on every
// run, so a screenshot of the find bar would never match itself.
user_pref("ui.caretBlinkTime", 0);
// Firefox flashes the find bar yellow for a moment when it opens, to draw the
// eye. It is transient, so a screenshot lands on it or misses it depending on
// timing -- which made the find bar view differ between two runs of an
// unchanged theme. 0 disables the flash.
user_pref("accessibility.typeaheadfind.flashBar", 0);
// Stops the find bar being pre-filled from a page selection, which would make
// its contents depend on what happened to be selected.
user_pref("accessibility.typeaheadfind.prefillwithselection", false);
user_pref("browser.findbar.prefillWithSelection", false);
// An overlay scrollbar shows when its content changes and then fades out --
// after 2.5 s on Windows, which is longer than a capture waits for a view to
// stop changing. Two frames half a second apart could both hold the scrollbar
// and pass as settled, so one run saved the History sidebar with a scrollbar
// and the next saved it without. Ending the fade at once leaves the resting
// state, which is what a person sees when they are not scrolling.
user_pref("ui.scrollbarFadeBeginDelay", 0);
user_pref("ui.scrollbarFadeDuration", 0);
user_pref("browser.search.region", "US");
user_pref("signon.rememberSignons", false);
user_pref("browser.toolbars.bookmarks.visibility", "always");
user_pref("browser.bookmarks.restore_default_bookmarks", false);
user_pref("browser.places.importBookmarksHTML", false);
"""

# The Browser Toolbox is the devtools window that can inspect the browser's own
# UI rather than page content -- the only built-in way to hover a toolbar button
# and read its selector. It is off by default; these six prefs enable it,
# disable the connection prompt, and open it in its own window.
DEVTOOLS_PREFS = """
user_pref("devtools.chrome.enabled", true);
user_pref("devtools.debugger.remote-enabled", true);
// Without this, attaching raises a modal that has to be clicked every time.
user_pref("devtools.debugger.prompt-connection", false);
user_pref("devtools.everOpened", true);
user_pref("devtools.f12.enabled", true);
user_pref("devtools.toolbox.host", "window");
"""

# Hides artifacts of the automation harness itself -- never theme rules -- so
# what you see is what a real user would see. Injected as its own user sheet
# rather than written into the profile: an earlier version put these rules in
# customChrome.css, which only takes effect for themes that happen to @import
# it, so most themes showed the automation icons in every capture.
HARNESS_CSS = """/* Injected by fxcss -- harness only.
 * Firefox marks automated sessions with a robot icon in the address bar. */
#remote-control-box, #remote-control-icon { display: none !important; }

/* Rollout-gated Mozilla feature button: present or absent depending on a
 * remote config rather than on this repo. */
#ipprotection-button { display: none !important; }
"""

# Firefox marks a window under remote control by setting `remotecontrol` on its
# root element, and its own urlbar.css keys three things on that attribute:
# the robot icon, a red diagonal hatch across the address bar background (its
# equivalent of Chrome's "controlled by automated software" banner), and a rule
# that switches the address bar's opening animation off. Left alone the hatch
# is in every preview and capture of a theme that does not paint the address
# bar itself, and makes a perfectly good theme look broken.
#
# No stylesheet can undo that without also outranking the theme under test.
# The hatch is an author rule in the browser's own sheet, so an agent sheet
# loses to it -- an earlier version loaded `.urlbar-background {
# background-image: none }` that way and Firefox's rule won -- while anything
# strong enough to win would beat a theme's own background as well. Taking the
# attribute off leaves exactly the cascade a person sees in their own Firefox.
#
# Firefox sets the attribute as each browser window loads, and again whenever
# a remote-control server starts or a DevTools socket opens (opening the
# Browser Toolbox does that), so every browser window gets a MutationObserver
# that takes it straight back off, before the window paints. The watcher is
# kept on the shared system global, like the sheet injector below, so it is
# set up once and reaches windows opened later.
CLEAR_AUTOMATION_CUE = """
const CU = typeof Cu !== "undefined" ? Cu : Components.utils;
const sysGlobal = CU.getGlobalForObject(Services);
let cue = sysGlobal._fxcssAutomationCue;
if (!cue || CU.isDeadWrapper(cue)) {
  cue = sysGlobal._fxcssAutomationCue = {
    watch(win) {
      try {
        const root = win.document.documentElement;
        if (root.getAttribute("windowtype") !== "navigator:browser") { return false; }
        root.removeAttribute("remotecontrol");
        if (!win._fxcssAutomationCue) {
          win._fxcssAutomationCue = new win.MutationObserver(
            () => root.removeAttribute("remotecontrol"));
          win._fxcssAutomationCue.observe(
            root, {attributes: true, attributeFilter: ["remotecontrol"]});
        }
        return true;
      } catch (e) { return false; }
    },
    observe(subject) { cue.watch(subject); },
  };
  // "before-show" comes just ahead of the point where Firefox sets the
  // attribute on a new window; the later topic covers a window that somehow
  // skipped it.
  Services.obs.addObserver(cue, "browser-window-before-show");
  Services.obs.addObserver(cue, "browser-delayed-startup-finished");
}
let watched = 0;
for (const win of Services.wm.getEnumerator("navigator:browser")) {
  if (cue.watch(win)) { watched++; }
}
return watched;
"""

XULSTORE = {
    "chrome://browser/content/browser.xhtml": {
        "main-window": {
            "screenX": "0", "screenY": "0",
            "width": str(WINDOW_WIDTH), "height": str(WINDOW_HEIGHT),
            "sizemode": "normal",
        }
    }
}

SAMPLE_PAGES = {
    "start.html": ("Start", "<h1>Theme preview</h1><p>First tab.</p>"),
    "docs.html": ("Documentation", "<h1>Documentation</h1><p>Second tab.</p>"),
    "issues.html": ("Issue tracker", "<h1>Issues</h1><p>Third tab.</p>"),
    "audio.html": ("Now playing", "<h1>Audio indicators</h1><p>Playing and muted "
                   "tab states for theme screenshots.</p>"),
}


def build_pages(dest=None):
    """Local pages so a capture never depends on the network.

    The directory name is derived from the page content rather than being a
    fresh mkdtemp each run, because the file:// path is *visible in the address
    bar*. A random path there changes the rendered URL text between two runs of
    an unchanged theme, which reads as a real pixel difference. Content
    addressing keeps the path stable while still invalidating when these pages
    change.
    """
    if dest is None:
        digest = hashlib.sha256(
            json.dumps(SAMPLE_PAGES, sort_keys=True).encode("utf-8")
        ).hexdigest()[:10]
        dest = Path(tempfile.gettempdir()) / f"fxcss-pages-{digest}"
    dest.mkdir(parents=True, exist_ok=True)
    urls = {}
    for name, (title, body) in SAMPLE_PAGES.items():
        path = dest / name
        _write_atomic(
            path,
            "<!doctype html><meta charset=utf-8>"
            f"<title>{title}</title>"
            "<link rel=icon href=\"data:image/svg+xml,"
            "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E"
            "%3Ccircle cx='8' cy='8' r='7' fill='%23315bef'/%3E%3C/svg%3E\">"
            "<body style=\"background:#fff;color:#222;padding:36px;"
            "font:16px -apple-system,'Segoe UI',sans-serif\">" + body)
        urls[name] = path.resolve().as_uri()
    return urls


def _write_atomic(path: Path, text: str):
    """Write via a temp file and rename, so a concurrent session never reads a
    half-written page out of the shared directory."""
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


CUSTOM_CHROME_PLACEHOLDER = "/* placeholder created by fxcss */\n"


def _ensure_custom_chrome(theme_chrome: Path, dest_chrome: Path):
    """Make sure `@import "customChrome.css"` resolves in a copied chrome/ tree.

    userChrome.css conventionally @imports customChrome.css as the place for a
    user's own overrides, and most themes leave it unshipped; an empty file
    keeps the import from failing. A theme that does ship one has put rules in
    it, and those must survive the copy the way `fxcss install` keeps them --
    writing the placeholder over the top would preview a theme missing part of
    itself.
    """
    if not (theme_chrome / "customChrome.css").is_file():
        (dest_chrome / "customChrome.css").write_text(
            CUSTOM_CHROME_PLACEHOLDER, encoding="utf-8")


def build_profile(repo: Path, profile: Path, dark=False, native_menus=None,
                  empty_user_chrome=False, port=MARIONETTE_DEFAULT_PORT,
                  devtools=False, extra_prefs=None, theme_prefs=None):
    """Install the theme into a fresh profile the way install.sh does.

    empty_user_chrome leaves userChrome.css blank so the caller owns the
    stylesheet entirely -- used by watch mode, where replacing one sheet gives
    exact fidelity even when a rule is deleted.

    theme_prefs is user.js text from preference files the theme ships outside
    configuration/user.js and the person chose (`fxcss try --prefs`).
    """
    profile.mkdir(parents=True, exist_ok=True)
    if not (repo / "chrome").is_dir():
        # A flat, content-only or packaged layout: plan it and lay it out
        # the standard way first, so the copy below is the same for every
        # theme. The materialised root lives in the throwaway profile.
        from . import layout
        repo = layout.materialize(layout.discover(repo, workdir=profile / ".fxcss-layout"),
                                  profile / ".fxcss-layout")
    shutil.copytree(repo / "chrome", profile / "chrome", dirs_exist_ok=True)
    _ensure_custom_chrome(repo / "chrome", profile / "chrome")
    if empty_user_chrome:
        (profile / "chrome" / "userChrome.css").write_text(
            '/* Theme styles are loaded explicitly by the caller. */\n', encoding="utf-8")

    prefs = ""
    repo_userjs = repo / "configuration" / "user.js"
    if repo_userjs.exists():
        prefs += repo_userjs.read_text(encoding="utf-8-sig") + "\n"
    if theme_prefs:
        # Ahead of the harness's own prefs, like configuration/user.js: where
        # the two disagree the later line wins, so a theme cannot move the
        # Marionette port or undo what keeps captures repeatable.
        prefs += theme_prefs.rstrip("\n") + "\n"
    prefs += EXTRA_PREFS % {"port": port}
    if devtools:
        prefs += DEVTOOLS_PREFS
    # The theme's dark rules sit behind @media (prefers-color-scheme: dark),
    # so this pref is what switches between the two.
    prefs += 'user_pref("ui.systemUsesDarkTheme", %d);\n' % (1 if dark else 0)
    if extra_prefs:
        prefs += extra_prefs
    if native_menus is not None:
        # On macOS Firefox uses native context menus by default, and CSS cannot
        # style them at all. Turning this off makes them XUL menus, which the
        # theme does style.
        val = "true" if native_menus else "false"
        for p in ("widget.macos.native-context-menus", "widget.gtk.native-context-menus"):
            prefs += f'user_pref("{p}", {val});\n'
    (profile / "user.js").write_text(prefs, encoding="utf-8")
    (profile / "xulstore.json").write_text(json.dumps(XULSTORE), encoding="utf-8")


# --- session ---------------------------------------------------------------

LAUNCH_FLAGS = [
    "--marionette",
    # Firefox 137+ requires this opt-in before Marionette will hand out the
    # chrome context that makes browser-UI screenshots possible.
    "-remote-allow-system-access",
    "--no-remote",
]


def _is_startup_race(exc):
    """Is this Marionette failure the initial browser's not-yet-attached tab?

    Marionette starts answering commands while the first window's browser is
    still wiring itself up, and a loadURI in that gap throws from deep inside
    tabbrowser -- seen intermittently on Windows CI runners as `TypeError:
    can't access property "maybeCancelContentJSExecution",
    this._browser.frameLoader.remoteTab is null`. A newly created tab can also
    retain a discarded content context even after re-selection, or sit at its
    navigation deadline without a content process ever attaching (a
    windows-latest run timed out loading a local fixture page seconds after a
    fresh start). Fixture setup may replace its temporary tabs for these
    failures; unrelated errors, including a timeout on a tab that does have a
    content process, still surface unchanged.
    """
    message = str(exc)
    return ("remoteTab is null" in message or "frameLoader is null" in message
            or _is_discarded_navigation(exc)
            or (isinstance(exc, FixtureNavigationStall) and exc.unattached))


def _is_discarded_navigation(exc):
    message = str(exc)
    return (message.startswith("WebDriver:Navigate failed:")
            and "'error': 'no such window'" in message
            and "Browsing context has been discarded" in message)


def _is_navigation_timeout(exc):
    message = str(exc)
    return (message.startswith("WebDriver:Navigate failed:")
            and "'error': 'timeout'" in message)


# Seconds to wait before each retry of the startup race, one entry per retry.
# The original budget -- two retries, 2s apart -- was not enough: a
# windows-latest run burned both and failed on the same race, so a slow
# runner can need well over 4s to attach the initial browser's remoteTab.
# Backing off exponentially keeps the first retry cheap for runners that only
# need a nudge while giving the slowest ones ~30s before we give up.
STARTUP_RACE_DELAYS = (2.0, 4.0, 8.0, 16.0)


def _retry_startup_race(operation, delays=STARTUP_RACE_DELAYS, sleep=time.sleep):
    """Run fixture setup, replacing tabs after known browser startup races.

    Only the failure _is_startup_race recognises is retried; anything else
    surfaces unchanged, and so does the race itself once the delays run out.
    """
    for delay in delays:
        try:
            return operation()
        except MarionetteError as exc:
            if not _is_startup_race(exc):
                raise
            print(f"  note: fixture browser was not usable, replacing tabs in "
                  f"{delay:.0f}s ({exc})", flush=True)
            sleep(delay)
    return operation()


def _fixture_pages_loaded(state, expected):
    return (isinstance(state, list) and len(state) == len(expected)
            and all(isinstance(tab, dict) and tab.get("url") == url
                    and tab.get("title") == title
                    and tab.get("busy") is False and tab.get("loading") is False
                    and tab.get("iconReady") is True
                    for tab, (url, title) in zip(state, expected)))


def startup_attempts():
    """How many times a session launches Firefox before giving up.

    Windows can connect Marionette before its first content process is
    ready. Give that process time, then try a fresh launch if it stalls --
    and one launch more there, where a second stall in a row is not rare.
    """
    return 3 if sys.platform == "win32" else 2


class Session:
    """A running Firefox with a themed profile and a Marionette connection."""

    def __init__(self, repo: Path, firefox: str, dark=False, native_menus=None,
                 empty_user_chrome=False, keep_profile=False, devtools=False,
                 extra_prefs=None, theme_prefs=None, theme_sheets=()):
        self.repo, self.firefox = Path(repo), firefox
        # Kept so the short dedicated sessions a capture run starts for its
        # contaminating views are set up like this one.
        self.native_menus = native_menus
        self.extra_prefs = extra_prefs
        self.theme_prefs = theme_prefs
        self.theme_sheets = tuple(theme_sheets)
        self.workdir = Path(tempfile.mkdtemp(prefix="fxcss-"))
        self.profile = self.workdir / "profile"
        self.keep_profile = keep_profile
        self.urls = build_pages()
        self.port = free_port()
        try:
            build_profile(self.repo, self.profile, dark=dark, native_menus=native_menus,
                          empty_user_chrome=empty_user_chrome, port=self.port,
                          devtools=devtools, extra_prefs=extra_prefs,
                          theme_prefs=theme_prefs)
            if self.theme_sheets:
                from .fetch import apply_variants
                apply_variants(self.profile, self.theme_sheets, theme_root=self.repo)
        except BaseException:
            shutil.rmtree(self.workdir, ignore_errors=True)
            raise
        self.proc = None
        self.m = None
        self._generation = 0
        self._window_ready = False

    def capture_session(self, extra_prefs=None):
        """A fresh profile with the same theme selection for an isolated view."""
        merged_prefs = "\n".join(p.rstrip("\n") for p in (self.extra_prefs, extra_prefs) if p)
        return Session(self.repo, self.firefox, native_menus=self.native_menus,
                       theme_prefs=self.theme_prefs, theme_sheets=self.theme_sheets,
                       extra_prefs=(merged_prefs + "\n") if merged_prefs else None)

    def __enter__(self):
        attempts = startup_attempts()
        try:
            for attempt in range(attempts):
                self._start_browser()
                try:
                    self._wait_for_initial_document()
                    return self
                except BrowserStartupError as exc:
                    self._stop_browser()
                    if attempt == attempts - 1:
                        raise
                    print(f"  note: {exc}; restarting the temporary Firefox process",
                          flush=True)
        except BaseException:
            # A context manager does not call __exit__ when __enter__ fails.
            self.__exit__()
            raise

    def _start_browser(self):
        env = dict(os.environ)
        env["MOZ_DISABLE_AUTO_SAFE_MODE"] = "1"
        env["MOZ_CRASHREPORTER_DISABLE"] = "1"
        # Newer Firefox builds use the environment opt-in for system access.
        # Keep the command-line flag as well for older Firefox builds.
        env["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"
        # Chrome UI does not paint in headless mode.
        env.pop("MOZ_HEADLESS", None)
        workdir = getattr(self, "workdir", None)
        if sys.platform == "darwin" and workdir is not None:
            # Isolate Firefox's application data directories inside workdir on
            # macOS instead of touching ~/Library/Application Support/Firefox
            # (which may be absent or TCC-restricted, causing a modal "Profile
            # Missing" dialog). Using MOZ_APP_DATA / MOZ_LOCAL_APP_DATA rather
            # than CFFIXED_USER_HOME avoids macOS creating delete-protected
            # Downloads/Library ACL folders and leaves ~/Downloads intact.
            app_data = workdir / "app-data"
            local_data = workdir / "local-app-data"
            app_data.mkdir(exist_ok=True)
            local_data.mkdir(exist_ok=True)
            env["MOZ_APP_DATA"] = str(app_data)
            env["MOZ_LOCAL_APP_DATA"] = str(local_data)
        cmd = [self.firefox, "--profile", str(self.profile), *LAUNCH_FLAGS,
               "--new-window", "about:blank"]
        if sys.platform == "win32":
            # firefox.exe is a launcher on Windows. Keep it alive until its
            # browser exits so cleanup cannot race the browser's shutdown.
            cmd.append("-wait-for-browser")
        stderr_log = (workdir / "firefox-stderr.log") if workdir is not None else None
        try:
            if stderr_log is not None:
                with stderr_log.open("wb") as err:
                    self.proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                                                 stderr=err)
            else:
                self.proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise MarionetteError(
                f"could not launch Firefox {self.firefox!r}: {exc}; "
                "check --firefox points to an executable Firefox binary") from exc
        self.m = Marionette(port=self.port)
        try:
            self.m.connect(process=self.proc)
        except MarionetteError as exc:
            detail = ""
            if stderr_log is not None:
                try:
                    with stderr_log.open("rb") as err_f:
                        err_f.seek(0, os.SEEK_END)
                        size = err_f.tell()
                        err_f.seek(max(0, size - 8192))
                        raw = err_f.read().decode("utf-8", errors="replace").strip()
                    if raw:
                        lines = [line.strip() for line in raw.splitlines() if line.strip()]
                        snippet = " | ".join(lines[-5:])[-400:]
                        detail = f" (stderr: {snippet})"
                except OSError:
                    pass
            raise MarionetteError(
                f"could not start Firefox {self.firefox!r}: {exc}{detail}. "
                "Try running that binary directly to inspect its startup output, "
                "or select another build with --firefox") from exc
        self.m.set_context("chrome")
        self.m.script(RESIZE, [WINDOW_WIDTH, WINDOW_HEIGHT])
        self.apply_harness_css()

    def __exit__(self, *exc):
        self._stop_browser()
        if not self.keep_profile:
            shutil.rmtree(self.workdir, ignore_errors=True)

    def _stop_browser(self):
        m, self.m = self.m, None
        proc, self.proc = self.proc, None
        # No established connection means Quit cannot stop the owned process.
        # Kill it immediately rather than waiting another 45s after a failed
        # connection. Never apply this to a caller's remote Firefox.
        disconnected = m is None or m.sock is None
        if m:
            m.quit()
        if proc:
            if disconnected and proc.poll() is None:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   check=False)
                else:
                    proc.kill()
            try:
                proc.wait(timeout=45)
            except subprocess.TimeoutExpired:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   check=False)
                else:
                    proc.kill()
                proc.wait(timeout=5)

    def _wait_for_initial_document(self, timeout=None):
        # A Windows startup can leave every browser connected but without a
        # WindowGlobal or child process. Its chrome accepts commands, yet new
        # tabs never load. Detect this before adding fixture tabs so startup
        # can retry with a fresh process and the same prepared theme profile.
        if timeout is None:
            timeout = 20 if sys.platform == "win32" else 5
        deadline = time.monotonic() + timeout
        while True:
            state = self.m.script(INITIAL_DOCUMENT_STATE)
            if state.get("ready") is True:
                return
            if time.monotonic() >= deadline:
                raise BrowserStartupError(
                    f"Firefox did not create an initial page document in {timeout}s: {state}")
            time.sleep(0.1)

    def info(self):
        return self.m.script(BROWSER_INFO)

    def setup_window(self, pinned=True):
        # Idempotent: callers legitimately nest (a command sets the window up,
        # then hands the session to something that does the same). Seeding
        # bookmarks twice used to leave the toolbar showing each one twice.
        if self._window_ready:
            return
        _retry_startup_race(lambda: self._open_fixture_tabs(pinned))
        # Selecting a tab through browser chrome does not update Marionette's
        # content context. Re-select this chrome window through the protocol so
        # content commands target its selected tab instead of the discarded one.
        handle = Marionette._unwrap(self.m.command("WebDriver:GetWindowHandle"))
        self.m.command("WebDriver:SwitchToWindow", {"handle": handle})
        self._wait_for_fixture_pages()
        self.m.async_script(FINALIZE_FIXTURE_LABELS)
        result = self.m.async_script(SEED_BOOKMARKS)
        if result is not True:
            print(f"  note: bookmark seeding returned {result!r}", flush=True)
        time.sleep(0.5)
        self._window_ready = True

    def _open_fixture_tabs(self, pinned):
        original = self.m.script(INITIAL_TABS)
        # NewWindow waits for the browser's initial context; Navigate waits
        # for the page load. Direct addTab(url) calls can start navigation
        # before that context exists and leave every tab busy at about:blank
        # on Windows. Keep the original tabs until all replacements load.
        self.m.command("WebDriver:SetTimeouts", {"pageLoad": 30000})
        try:
            for name in ("start.html", "docs.html", "issues.html"):
                # Background NewWindow restores Marionette's previous tab,
                # which may be precisely the unusable tab being replaced.
                window = Marionette._unwrap(self.m.command(
                    "WebDriver:NewWindow", {"type": "tab", "focus": True}))
                self._navigate_fixture_tab(window["handle"], self.urls[name])
        finally:
            self.m.set_context("chrome")
        self.m.script(SETUP_TABS, [original, pinned])

    def _navigate_fixture_tab(self, handle, url):
        # A process switch can discard the context remembered by Marionette
        # between selecting a new tab and navigating it. Re-select the same
        # tab to refresh that context; never create another tab or retry an
        # arbitrary navigation error. These fixture pages have no side effects.
        # If it stays unusable, setup_window's bounded retry replaces the
        # temporary tabs while retaining the original window until success.
        for attempt in range(3):
            self.m.command("WebDriver:SwitchToWindow", {"handle": handle})
            self.m.set_context("content")
            try:
                self.m.command("WebDriver:Navigate", {"url": url})
                return
            except MarionetteError as exc:
                if _is_navigation_timeout(exc):
                    raise self._fixture_navigation_stall(url, exc) from exc
                if attempt == 2 or not _is_discarded_navigation(exc):
                    raise
                print("  note: new tab context changed; refreshing it before navigation",
                      flush=True)
            finally:
                self.m.set_context("chrome")
            time.sleep(0.5)

    def _fixture_navigation_stall(self, url, exc):
        # Marionette's timeout says nothing about why a local page never
        # loaded. Record the tab's state while it is still selected, so the
        # failure is diagnosable from a log, and so setup_window's retry can
        # tell a tab without a content process from a page that was slow.
        self.m.set_context("chrome")
        try:
            state = self.m.script(FIXTURE_TAB_STATE)
        except MarionetteError as state_exc:
            state = None
            detail = f"tab state unavailable: {state_exc}"
        else:
            detail = f"tab state: {state}"
        return FixtureNavigationStall(
            f"fixture page {url} did not load before the navigation deadline "
            f"({exc}); {detail}", state)

    def _wait_for_fixture_pages(self, timeout=30):
        # A loading page can paint the same blank frame twice, so _shot's
        # visual stability check cannot establish that navigation finished.
        expected = [(self.urls[name], SAMPLE_PAGES[name][0]) for name in
                    ("start.html", "docs.html", "issues.html")]
        deadline = time.monotonic() + timeout
        while True:
            state = self.m.script(FIXTURE_PAGES_STATE)
            if _fixture_pages_loaded(state, expected):
                return
            if time.monotonic() >= deadline:
                raise MarionetteError(
                    f"sample pages did not finish loading in {timeout}s: {state}")
            time.sleep(0.1)

    def apply_harness_css(self):
        """Hide artifacts of the automation harness in every window.

        Firefox's remote-control marking comes off each browser window, which
        leaves the theme's cascade as it is outside automation; the user sheet
        hides harness-only widgets and must win over a theme.
        """
        self.m.script(CLEAR_AUTOMATION_CUE)
        return self.m.script(LOAD_HARNESS_SHEET, [HARNESS_CSS])

    def apply_css(self, css_text):
        """Load a small ad-hoc rule set as a user sheet (for experiments)."""
        return self.m.script(SWAP_SHEET, [css_text])

    def reload_theme(self):
        """Re-read chrome/ from the repo and swap it into the running browser.

        Each reload copies the tree to a fresh numbered directory and loads
        userChrome.css from there by file URI. The new path gives every file --
        the entry sheet and each @import beneath it -- a URI Firefox has not
        seen, which is what actually defeats the style-sheet cache.

        Copying rather than concatenating matters: @namespace is scoped to the
        stylesheet that declares it, so inlining imports into one sheet would
        let one file's namespace leak across all the others and silently change
        which elements match.
        """
        self._generation += 1
        dest = self.profile / "chrome" / f"live-{self._generation}"
        shutil.copytree(self.repo / "chrome", dest, dirs_exist_ok=True)
        _ensure_custom_chrome(self.repo / "chrome", dest)

        uri = (dest / "userChrome.css").resolve().as_uri()
        self.m.script(SWAP_FILE_SHEET, [uri])
        # Re-apply after the theme so the harness rules stay on top.
        self.apply_harness_css()

        previous = self.profile / "chrome" / f"live-{self._generation - 1}"
        if previous.exists():
            shutil.rmtree(previous, ignore_errors=True)
        return uri

    def set_dark(self, dark):
        self.m.script(SET_DARK, [1 if dark else 0])


# --- chrome-context scripts ------------------------------------------------

RESIZE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
win.moveTo(0, 0);
win.resizeTo(arguments[0], arguments[1]);
return [win.outerWidth, win.outerHeight];
"""

INITIAL_DOCUMENT_STATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const browser = win.gBrowser.selectedBrowser;
const context = browser?.browsingContext;
return {
  ready: !!(browser?.isConnected && context && !context.isDiscarded &&
            context.currentWindowGlobal),
  remoteType: browser?.remoteType,
  connected: !!browser?.isConnected,
  discarded: context?.isDiscarded,
  document: context?.currentWindowGlobal?.documentURI?.spec ?? null
};
"""

SEED_BOOKMARKS = """
const done = arguments[arguments.length - 1];
(async () => {
  try {
    const win = Services.wm.getMostRecentWindow("navigator:browser");
    const {PlacesUtils} = win;
    const bookmarks = [["GitHub", "https://github.com/"],
                       ["Mozilla", "https://www.mozilla.org/"],
                       ["Example", "https://example.com/"]];
    const guids = new Set();
    const urls = new Set();
    const titles = new Set();
    for (const [title, url] of bookmarks) {
      const inserted = await PlacesUtils.bookmarks.insert({
        parentGuid: PlacesUtils.bookmarks.toolbarGuid,
        type: PlacesUtils.bookmarks.TYPE_BOOKMARK, title, url});
      if (inserted?.guid) { guids.add(inserted.guid); }
      urls.add(url);
      titles.add(title);
    }
    const deadline = Date.now() + 2500;
    while (Date.now() < deadline) {
      const items = win.document.querySelectorAll(
        "#PlacesToolbarItems toolbarbutton.bookmark-item");
      const matched = new Set();
      for (const item of items) {
        if (item.getBoundingClientRect().width <= 0) { continue; }
        const node = item._placesNode;
        if (node?.bookmarkGuid && guids.has(node.bookmarkGuid)) {
          matched.add(node.bookmarkGuid);
        } else if (node?.uri && urls.has(node.uri)) {
          matched.add(node.uri);
        } else if (!node && titles.has(item.getAttribute("label"))) {
          matched.add(item.getAttribute("label"));
        }
      }
      if (matched.size >= bookmarks.length) { break; }
      await new Promise(resolve => win.setTimeout(resolve, 50));
    }
    await new Promise(resolve => {
      const timer = win.setTimeout(resolve, 250);
      win.requestAnimationFrame(() => win.requestAnimationFrame(() => {
        win.clearTimeout(timer);
        resolve();
      }));
    });
    done(true);
  } catch (e) { done("error: " + e); }
})();
"""

INITIAL_TABS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return Array.from(win.gBrowser.tabs, tab => tab.linkedPanel);
"""

# The selected tab at the moment a fixture navigation timed out. `process` is
# the content process behind the tab, null when none ever attached.
FIXTURE_TAB_STATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const gb = win.gBrowser;
const tab = gb.selectedTab;
const browser = tab.linkedBrowser;
const context = browser.browsingContext;
return {
  url: browser.currentURI.spec,
  remoteType: browser.remoteType,
  process: browser.frameLoader?.remoteTab?.osPid ?? null,
  document: context?.currentWindowGlobal?.documentURI?.spec ?? null,
  discarded: context?.isDiscarded ?? null,
  loading: browser.webProgress.isLoadingDocument,
  busy: tab.hasAttribute("busy"),
  tabs: gb.tabs.length,
  contentProcesses: typeof ChromeUtils.getAllDOMProcesses === "function"
    ? ChromeUtils.getAllDOMProcesses().length - 1 : null
};
"""

FINALIZE_FIXTURE_LABELS = """
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
win.document.l10n.ready.then(() => {
  // A title set before pseudo-localisation changes document.dir keeps the
  // earlier labelendaligned value until the title changes again.
  for (const tab of win.gBrowser.tabs) {
    tab.removeAttribute("label");
    win.gBrowser.setTabTitle(tab);
  }
  done(true);
});
"""

SETUP_TABS = """
const [originalIds, pinned] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const gb = win.gBrowser;
const original = Array.from(gb.tabs).filter(tab => originalIds.includes(tab.linkedPanel));
const fresh = Array.from(gb.tabs).filter(tab => !originalIds.includes(tab.linkedPanel));
if (fresh.length !== 3) { throw new Error("expected three loaded fixture tabs"); }
if (pinned) { gb.pinTab(fresh[0]); }
gb.selectedTab = fresh[1];
for (const tab of original) { gb.removeTab(tab, {animate: false}); }
return gb.tabs.length;
"""

FIXTURE_PAGES_STATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const icons = Services.prefs.getBoolPref("browser.chrome.site_icons", true);
return Array.from(win.gBrowser.tabs, tab => {
  const browser = tab.linkedBrowser;
  return {
    url: browser.currentURI.spec,
    title: browser.contentTitle,
    busy: tab.hasAttribute("busy"),
    loading: browser.webProgress.isLoadingDocument,
    iconReady: !icons || !!tab.getAttribute("image"),
  };
});
"""

# Live sheets used to load into the top browser window's windowUtils only,
# which silently missed every other chrome document: the window-modal dialog
# (commonDialog.xhtml is its own document inside #window-modal-dialog), and
# any window opened after the swap. So a `watch` session showed edits
# everywhere except the quit prompt, which kept rendering the theme the
# profile started with -- with no error anywhere. The injector walks every
# chrome docshell for the swap itself, keeps the current sheet URIs on the
# shared system global (the one place that outlives Marionette's per-script
# sandboxes), and re-applies them to each chrome document as it is created --
# the same reach the profile's real userChrome.css gets.
_INJECTOR_JS = """
const CU = typeof Cu !== "undefined" ? Cu : Components.utils;
const sysGlobal = CU.getGlobalForObject(Services);
let injector = sysGlobal._fxcssInjector;
if (!injector) {
  injector = sysGlobal._fxcssInjector = {
    sheets: {},
    observe(subject) {
      try {
        const doc = subject.document;
        if (!doc || !doc.nodePrincipal.isSystemPrincipal) { return; }
        const wu = subject.windowUtils;
        for (const uri of Object.values(injector.sheets)) {
          if (uri) {
            try { wu.loadSheetUsingURIString(uri, wu.USER_SHEET); } catch (e) {}
          }
        }
      } catch (e) {}
    },
  };
  Services.obs.addObserver(injector, "chrome-document-global-created");
}
function fxcssChromeWindows() {
  const found = [];
  for (const win of Services.wm.getEnumerator(null)) {
    try {
      for (const shell of win.docShell.getAllDocShellsInSubtree(
          Ci.nsIDocShellTreeItem.typeChrome, Ci.nsIDocShell.ENUMERATE_FORWARDS)) {
        if (shell.domWindow) { found.push(shell.domWindow); }
      }
    } catch (e) { found.push(win); }
  }
  return found;
}
function fxcssSwapSheet(slot, uri) {
  const old = injector.sheets[slot];
  for (const win of fxcssChromeWindows()) {
    let wu;
    try { wu = win.windowUtils; } catch (e) { continue; }
    if (old) {
      try { wu.removeSheetUsingURIString(old, wu.USER_SHEET); } catch (e) {}
    }
    if (uri) {
      try { wu.loadSheetUsingURIString(uri, wu.USER_SHEET); } catch (e) {}
    }
  }
  injector.sheets[slot] = uri;
}
"""

SWAP_SHEET = _INJECTOR_JS + """
const uri = "data:text/css;charset=utf-8," + encodeURIComponent(arguments[0]);
fxcssSwapSheet("adhoc", uri);
return uri.length;
"""

LOAD_HARNESS_SHEET = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const u = win.windowUtils;
const uri = "data:text/css;charset=utf-8," + encodeURIComponent(arguments[0]);
if (win._fxcssHarnessSheet) {
  try { u.removeSheetUsingURIString(win._fxcssHarnessSheet, u.USER_SHEET); } catch (e) {}
}
u.loadSheetUsingURIString(uri, u.USER_SHEET);
win._fxcssHarnessSheet = uri;
return true;
"""

SWAP_FILE_SHEET = _INJECTOR_JS + """
fxcssSwapSheet("theme", arguments[0]);
return arguments[0];
"""

SET_DENSITY = """
Services.prefs.setIntPref("browser.uidensity", arguments[0]);
return Services.prefs.getIntPref("browser.uidensity");
"""

# SidebarController.show is async. Marionette's ExecuteScript does not await,
# so the plain-script version of this returned while the panel's inner document
# was still loading and the tree was empty -- measured: currentID flips at
# +0.02s, the document reaches "complete" with rows at +0.07s. Awaiting removes
# the guesswork entirely. An unknown panel id resolves false and leaves the
# previous panel up rather than throwing, so the boolean must be checked.
SHOW_SIDEBAR_PANEL = """
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const ui = win.SidebarController;
if (!ui) { done(false); }
else {
  (async () => {
    try {
      const ok = await ui.show(arguments[0]);
      done(ok === true && ui.currentID === arguments[0]);
    } catch (e) { done(false); }
  })();
}
"""

# A fresh profile shows history as a single collapsed "Today" row and bookmarks
# as three collapsed folders -- a panel with nothing in it for a theme to style.
# Expanding is what makes these views worth capturing. Bottom-up, because
# opening a container inserts rows below it and invalidates later indices.
EXPAND_SIDEBAR_TREE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const browser = win.document.getElementById("sidebar");
const doc = browser && browser.contentDocument;
if (!doc) { return null; }
const tree = doc.getElementById("historyTree") || doc.getElementById("bookmarks-view");
if (!tree || !tree.view) { return null; }
for (let i = tree.view.rowCount - 1; i >= 0; i--) {
  if (tree.view.getLevel(i) === 0 &&
      tree.view.isContainer(i) && !tree.view.isContainerOpen(i)) {
    tree.view.toggleOpenState(i);
  }
}
return {id: tree.id, rows: tree.view.rowCount};
"""

# The History panel groups visits by day and prints the day in each group's
# heading -- "Today - Thursday, December 3, 2026" -- so a capture stored on one
# day compared as changed on every day after it. Grouping by site is the same
# panel a person gets from its own "Sort by site" menu item: the same accordion
# heading and the same rows, under a heading that names the site ("(local
# files)" for the sample pages) and holds no date.
#
# Visits with a fixed date in the past are no way out: the panel lists the last
# 60 days only, so they would not be listed at all.
#
# Set on the panel's controller, which is what that menu item calls, rather
# than through the sidebar.history.sortOption pref: nothing is left behind in
# the profile, and a build from before the pref existed is handled the same.
# The older Places tree has no such element. Its group reads "Today" with no
# date, and it is left as it is.
#
# Reports what the panel then shows, so a build this no longer works on is
# named in the capture log instead of quietly bringing the date back.
GROUP_HISTORY_BY_SITE = """
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
(async () => {
  const sleep = ms => new Promise(resolve => win.setTimeout(resolve, ms));
  const browser = win.document.getElementById("sidebar");
  const doc = browser && browser.contentDocument;
  const page = doc && doc.querySelector("sidebar-history");
  if (!page) { return done({panel: "tree"}); }
  const controller = page.controller;
  const read = () => {
    const cards = page.shadowRoot
      ? [...page.shadowRoot.querySelectorAll("moz-card")] : [];
    const dated = card => {
      try { return "date" in JSON.parse(card.getAttribute("data-l10n-args")); }
      catch (e) { return false; }
    };
    return {
      panel: "cards",
      sort: controller ? controller.sortOption : null,
      headings: cards.map(card => card.heading || card.getAttribute("heading") || ""),
      dated: cards.filter(dated).length,
    };
  };
  if (controller && controller.sortOption !== "site" &&
      typeof controller.onChangeSortOption === "function") {
    // Both forms the method has had: the value as an argument, and before
    // that read from the menu item the event came from.
    controller.onChangeSortOption({target: {value: "site"}}, "site");
  }
  // The switch queries history again and the heading arrives through
  // localisation, so the day groups stay up for a few frames after the call
  // returns and the new heading is briefly empty.
  let state = read();
  for (let i = 0; i < 50; i++) {
    await page.updateComplete;
    state = read();
    if (state.sort === "site" && !state.dated &&
        state.headings.length && state.headings.every(Boolean)) { break; }
    await sleep(100);
  }
  done(state);
})().catch(e => done({panel: "cards", error: String(e)}));
"""


def _open_sidebar_panel(m, panel):
    """Show a sidebar panel the way it is captured; False where there is none."""
    if m.async_script(SHOW_SIDEBAR_PANEL, [panel]) is not True:
        return False
    time.sleep(1.0)
    m.script(EXPAND_SIDEBAR_TREE)
    if panel == "viewHistorySidebar":
        state = m.async_script(GROUP_HISTORY_BY_SITE) or {}
        if state.get("error") or state.get("dated") or (
                state.get("panel") == "cards" and state.get("sort") != "site"):
            print("  warning: the History sidebar could not be grouped by site "
                  f"({state.get('error') or state.get('headings')}); a heading "
                  "that shows the date compares as changed on any other day",
                  flush=True)
    time.sleep(0.8)
    return True


HIDE_SIDEBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const ui = win.SidebarController;
if (ui) { try { ui.hide(); } catch (e) {} }
return true;
"""

# One pref does it: Firefox writes sidebar.revamp itself in response. Setting
# revamp alone does nothing (measured: the strip stayed horizontal in
# #TabsToolbar-customization-target). This applies live -- unlike the RTL pref,
# the startup route is actively worse here, producing a nav bar missing its
# stop/reload, downloads and account buttons.
ENABLE_VERTICAL_TABS = """
Services.prefs.setBoolPref("sidebar.verticalTabs", true);
return Services.prefs.getBoolPref("sidebar.verticalTabs");
"""

# The pref reads back true long before -- and independently of -- the layout
# moving, so the pref is not the test. #tabbrowser-tabs is physically relocated
# into #vertical-tabs, and that relocation is what a theme's #TabsToolbar
# descendant selectors stop matching against.
VERTICAL_TABS_STATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tabs = win.document.querySelector("#tabbrowser-tabs");
if (!tabs) { return null; }
const rect = tabs.getBoundingClientRect();
return {
  orient: tabs.getAttribute("orient"),
  parent: tabs.parentElement ? tabs.parentElement.id : null,
  width: Math.round(rect.width),
  height: Math.round(rect.height),
};
"""

# win.CustomizableUI, not ChromeUtils.importESModule: the module URL moved
# between builds (moz-src:/// on 153, resource:/// on ESR 140) and each hard
# fails on the other, while the window property is the same object on both.
#
# addWidgetToArea neither throws nor validates -- a misspelled id is written
# into the placements and getWidget() answers plausibly for it. An actual DOM
# node is the only proof a widget id was real, which is what makes the typo in
# someone's --toolbar an error message rather than a silently empty capture.
APPLY_TOOLBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const CUI = win.CustomizableUI;
if (!CUI) { return null; }
const applied = [], unknown = [];
for (const op of arguments[0]) {
  try {
    if (op.op === "remove") {
      CUI.removeWidgetFromArea(op.widget);
    } else if (op.position === null) {
      CUI.addWidgetToArea(op.widget, op.area);
    } else {
      CUI.addWidgetToArea(op.widget, op.area, op.position);
    }
  } catch (e) {
    unknown.push(op.widget);
    continue;
  }
  const node = win.document.getElementById(op.widget);
  const ok = op.op === "remove" ? !node : !!node;
  (ok ? applied : unknown).push(op.widget);
}
const navbar = win.document.getElementById("nav-bar");
return {
  applied: applied,
  unknown: unknown,
  overflowing: navbar ? navbar.hasAttribute("overflowing") : false,
};
"""

GET_DIRECTION = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return win.getComputedStyle(win.document.documentElement).direction;
"""

ENTER_CUSTOMIZE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
try { win.gCustomizeMode.enter(); return true; } catch (e) { return false; }
"""

EXIT_CUSTOMIZE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
try { win.gCustomizeMode.exit(); } catch (e) {}
return true;
"""

LOAD_VARIANT_SHEET = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const u = win.windowUtils;
if (!win._fxcssVariantSheets) { win._fxcssVariantSheets = []; }
u.loadSheetUsingURIString(arguments[0], u.USER_SHEET);
win._fxcssVariantSheets.push(arguments[0]);
return win._fxcssVariantSheets.length;
"""

UNLOAD_VARIANT_SHEETS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const u = win.windowUtils;
for (const uri of (win._fxcssVariantSheets || [])) {
  try { u.removeSheetUsingURIString(uri, u.USER_SHEET); } catch (e) {}
}
win._fxcssVariantSheets = [];
return true;
"""

SET_DARK = """
Services.prefs.setIntPref("ui.systemUsesDarkTheme", arguments[0]);
return Services.prefs.getIntPref("ui.systemUsesDarkTheme");
"""

FOCUS_URLBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
win.gURLBar.focus();
win.gURLBar.value = arguments[0];
win.gURLBar.setPageProxyState("invalid");
win.gURLBar.selectionStart = win.gURLBar.selectionEnd = arguments[0].length;
return win.gURLBar.value;
"""

BLUR_URLBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
if (win.gURLBar.view.isOpen) { win.gURLBar.view.close(); }
win.gURLBar.value = "";
win.gURLBar.blur();
win.gBrowser.selectedBrowser.focus();
return true;
"""

OPEN_FINDBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
win.document.getElementById("cmd_find").doCommand();
return true;
"""

# The find bar is captured with an empty field on purpose.
#
# Firefox recolours the input to reflect the result of a search, and that state
# is set asynchronously and persists across close/reopen. With a term in the
# field, two runs of an unchanged theme could settle on different colours --
# reliably so in dark mode, which reuses the bar after the light pass. Both runs
# were internally stable, so waiting longer never converged them.
#
# An empty bar still shows everything a theme styles here: the field, the
# previous/next buttons, the checkboxes and the bar's own background. Trading a
# little realism for a view that always matches itself is the right way round
# for a tool whose whole job is comparing renders.
SELECT_TAB = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const gb = win.gBrowser;
const i = Math.min(arguments[0], gb.tabs.length - 1);
gb.selectedTab = gb.tabs[i];
return i;
"""

RESET_FINDBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const bar = win.gFindBar || win.gBrowser.getFindBar();
if (bar && bar._findField) {
  bar._findField.value = "";
  // Deliberately no input event: dispatching one runs a search, and a search
  // is the only thing that sets the status attribute below.
  bar._findField.removeAttribute("status");
  if (bar.removeAttribute) { bar.removeAttribute("status"); }
  const box = bar.querySelector(".findbar-textbox, .findbar-container");
  if (box) { box.removeAttribute("status"); }
}
return !!bar;
"""

CLOSE_FINDBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
if (win.gFindBar) { win.gFindBar.close(); }
return true;
"""

OPEN_AUDIO_TAB = """
const [url] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const sp = Services.scriptSecurityManager.getSystemPrincipal();
// This local page has no media playback. The capture fixture controls the
// indicator attributes, so machines without an audio device render the same UI.
const tab = win.gBrowser.addTab(url, {triggeringPrincipal: sp});
win.gBrowser.selectedTab = tab;
return true;
"""

AUDIO_STATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tab = win.gBrowser.selectedTab;
return {playing: tab.hasAttribute("soundplaying"), muted: tab.hasAttribute("muted")};
"""

SET_AUDIO_STATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tab = win.gBrowser.selectedTab;
if (arguments[0] === null) {
  tab.removeAttribute("soundplaying");
  tab.removeAttribute("muted");
} else {
  tab.setAttribute("soundplaying", "true");
  tab.toggleAttribute("muted", Boolean(arguments[0]));
}
if (typeof win.gBrowser._tabAttrModified === "function") {
  win.gBrowser._tabAttrModified(tab, ["soundplaying", "muted"]);
}
return true;
"""


def _capture_audio_views(m, outdir, wanted=None):
    """Render Firefox's indicator states without requiring an OS sound device."""
    try:
        for muted, name in ((False, "extra-04-audio"), (True, "extra-05-muted")):
            if wanted is not None and name not in wanted:
                continue
            m.script(SET_AUDIO_STATE, [muted])
            time.sleep(0.8)
            state = m.script(AUDIO_STATE) or {}
            if not state.get("playing") or state.get("muted") is not muted:
                raise RuntimeError(f"could not establish audio indicator state for {name}: {state}")
            _shot(m, outdir, name, layout=True)
    finally:
        # Audio-only theme rules must not affect later sidebar or toolbar views.
        m.script(SET_AUDIO_STATE, [None])



# After the strip overflows, Firefox scrolls the selected tab into view -- and
# where that lands is bistable between runs (seen live: two runs settling at
# different offsets, each internally stable, ~1% of pixels apart). Pinning the
# strip to its start before capture removes the freedom. Runs as a _shot
# `before` hook because a relayout (density change, sidebar opening) triggers
# the ensure-visible scroll again.
PIN_TABSTRIP = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const box = win.gBrowser.tabContainer.arrowScrollbox;
if (box && box.scrollbox) {
  box.scrollbox.scrollTo({left: 0, top: 0, behavior: "instant"});
}
return true;
"""

# A loading URL may overflow its tab before the short fixture title arrives.
# A stale overflow event can leave textoverflow set, which also forces LTR
# text direction inside RTL chrome. Reconcile it with the current geometry
# before each RTL frame, retaining real overflow introduced by a theme.
SYNC_TAB_LABEL_OVERFLOW = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
for (const tab of win.gBrowser.tabs) {
  const label = tab.querySelector(".tab-label-container");
  if (label && label.clientWidth > 0) {
    label.toggleAttribute("textoverflow", label.scrollWidth > label.clientWidth);
  }
}
"""

MANY_TABS = """
const [url, count] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const sp = Services.scriptSecurityManager.getSystemPrincipal();
for (let i = 0; i < count; i++) {
  win.gBrowser.addTab(url, {triggeringPrincipal: sp});
}
return win.gBrowser.tabs.length;
"""

# Off the window, for the same reason APPLY_TOOLBAR takes CustomizableUI that
# way: Firefox 154 moved this module from resource://gre/modules/ to
# moz-src:///toolkit/components/contextualidentity/, and importing either URL
# hard fails on the build that does not have it -- which is how it broke, in
# the field, the day 154 shipped. browser.js declares it with
# ChromeUtils.defineESModuleGetters(this, ...) on both, so the window property
# is the same object either side and names no URL to go stale.
CONTAINER_TABS = """
const [url] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const sp = Services.scriptSecurityManager.getSystemPrincipal();
Services.prefs.setBoolPref("privacy.userContext.enabled", true);
const {ContextualIdentityService} = win;
const ids = ContextualIdentityService.getPublicIdentities().slice(0, 3);
// History lists visits to this URL separately by identity, newest first.
// Wait for each Places commit before the next container can start loading.
const events = ["page-visited"];
const observers = win.PlacesObservers;
let recordsVisits = observers && Services.prefs.getBoolPref("places.history.enabled", true) &&
  !win.document.documentElement.hasAttribute("privatebrowsingmode");
return (async () => {
  for (const {userContextId} of ids) {
    const openTab = () => win.gBrowser.addTab(url, {triggeringPrincipal: sp, userContextId});
    if (!recordsVisits) {
      openTab();
      continue;
    }
    let onVisit, timer;
    try {
      await new Promise(resolve => {
        onVisit = visits => {
          if (visits.some(v => v.url === url &&
              (v.userContextId === undefined || v.userContextId === userContextId))) {
            resolve();
          }
        };
        observers.addListener(events, onVisit);
        timer = win.setTimeout(() => {
          // Some profiles suppress visits. Keep their container tabs usable.
          recordsVisits = false;
          resolve();
        }, 8000);
        openTab();
      });
    } finally {
      win.clearTimeout(timer);
      observers.removeListener(events, onVisit);
    }
  }
  if (ids.length) {
    win.gBrowser.selectedTab = win.gBrowser.tabs[win.gBrowser.tabs.length - 1];
  }
  return ids.map(i => i.userContextId);
})();
"""

OPEN_PRIVATE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const opened = win.OpenBrowserWindow({private: true});
const id = opened.browsingContext?.id;
if (id == null) {
  opened.close();
  throw new Error("the private Firefox window has no browsing context ID");
}
return String(id);
"""

# Whether the newest browser window is a private one that can take a page load.
# A new window's browser starts on a blank placeholder and only then loads the
# window's own first page, about:privatebrowsing. A load started before that
# page has finished either throws (no remote tab yet), is overtaken by it, or
# lands beside it in session history -- which of those depends on timing. Any
# error while the window is half built reads as not ready rather than failing.
PRIVATE_WINDOW_STATE = """
const state = {ready: false, mode: null, connected: false, attached: false,
               document: null, loading: null};
try {
  const win = Services.wm.getMostRecentWindow("navigator:browser");
  const browser = win.gBrowser?.selectedBrowser;
  const context = browser?.browsingContext;
  state.mode = win.document.documentElement.getAttribute("privatebrowsingmode");
  state.connected = !!browser?.isConnected;
  state.attached = !!browser &&
    (!browser.isRemoteBrowser || !!browser.frameLoader?.remoteTab);
  state.document = (context && !context.isDiscarded &&
                    context.currentWindowGlobal?.documentURI?.spec) || null;
  state.loading = browser?.webProgress?.isLoadingDocument ?? null;
  state.ready = !!(win.browsingContext && String(win.browsingContext.id) === arguments[0] &&
                   state.mode && state.connected && state.attached &&
                   state.document && state.document !== "about:blank" &&
                   state.loading === false);
} catch (e) {
  state.error = String(e);
}
return state;
"""

# Replaces the current session-history entry instead of adding one, so the
# window keeps the single entry -- and the disabled Back button -- of a private
# window that has just been opened.
NAVIGATE_REPLACING = """
const [url] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const sp = Services.scriptSecurityManager.getSystemPrincipal();
win.gBrowser.selectedBrowser.loadURI(Services.io.newURI(url), {
  triggeringPrincipal: sp,
  loadFlags: Ci.nsIWebNavigation.LOAD_FLAGS_REPLACE_HISTORY,
});
return true;
"""

# The original window may also be private when user.js requests permanent
# private browsing. Only close the window created by OPEN_PRIVATE.
CLOSE_PRIVATE_WINDOWS = """
for (const win of Services.wm.getEnumerator("navigator:browser")) {
  const id = win.browsingContext?.id;
  if (id != null && String(id) === arguments[0]) {
    win.close();
    return 1;
  }
}
return 0;
"""

# Seconds a new private window gets to show its first page, and then the
# fixture page. It needs a content process of its own, and on a busy machine
# that has taken longer than the 3.5s this step used to sleep for.
PRIVATE_WINDOW_TIMEOUT = 30


def _wait_for_private_window(m, deadline, window_id):
    """Poll until the newest window is a private one showing its first page.

    Returns the last state read; its `ready` is True unless the deadline passed.
    """
    while True:
        state = m.script(PRIVATE_WINDOW_STATE, [window_id]) or {}
        if state.get("ready") is True or time.monotonic() >= deadline:
            return state
        time.sleep(0.25)


def _show_private_fixture(session, before, window_id, timeout=PRIVATE_WINDOW_TIMEOUT):
    """Bring the private window that was just opened to a known local page.

    Returns None once it is ready for its screenshot, or the reason it is not.
    `before` is the window handles that existed before it was opened.
    """
    m = session.m
    url, title = session.urls["start.html"], SAMPLE_PAGES["start.html"][0]
    deadline = time.monotonic() + timeout
    switched = False
    while True:
        state = _wait_for_private_window(m, deadline, window_id)
        if state.get("ready") is not True:
            return f"private window was not ready in {timeout}s: {state}"
        if not switched:
            opened = [h for h in m.command("WebDriver:GetWindowHandles") if h not in before]
            if not opened:
                return "private window did not open"
            # Marionette screenshots the window it is *switched to*, not the
            # most recently opened one, so opening a window is not enough --
            # without the switch this captured the original window again and
            # looked like the view was simply duplicated.
            m.command("WebDriver:SwitchToWindow", {"handle": opened[0]})
            # Harness sheets are loaded per window, so a newly opened one
            # starts without them and would show the automation icons.
            session.apply_harness_css()
            m.script(RESIZE, [WINDOW_WIDTH, WINDOW_HEIGHT])
            switched = True
        # Load a known local page rather than leaving about:privatebrowsing up.
        # That page is tall enough to need a scrollbar in some runs and not
        # others, and a 2px scrollbar appearing is a real pixel difference. The
        # private chrome is what this view is for; the content is incidental.
        try:
            m.script(NAVIGATE_REPLACING, [url])
            break
        except MarionetteError as exc:
            # The same race as the main window's first load (_is_startup_race):
            # the state read above can be a moment out of date.
            if not _is_startup_race(exc):
                raise
            if time.monotonic() >= deadline:
                return f"private window could not start a page load in {timeout}s: {exc}"
            print("  note: private window was not ready for a page load; "
                  "waiting for it again", flush=True)
            time.sleep(0.25)
    # A loading page can paint the same frame twice, so _shot's stability check
    # cannot establish that navigation finished (see _wait_for_fixture_pages).
    deadline = time.monotonic() + timeout
    while True:
        pages = m.script(FIXTURE_PAGES_STATE)
        if _fixture_pages_loaded(pages, [(url, title)]):
            break
        if time.monotonic() >= deadline:
            return f"private window did not load its page in {timeout}s: {pages}"
        time.sleep(0.25)
    # The tab's loading indicator and the toolbar buttons settle after the load.
    time.sleep(3.0)
    return None


def _capture_private_view(session, outdir, coverage, timeout=PRIVATE_WINDOW_TIMEOUT):
    """Capture a private window: a separate window with its own styling.

    Plenty of themes style it and never look at it again. Nothing that goes
    wrong while the window is being prepared ends the run: the view is skipped
    with its reason, the window is closed and the remaining views carry on.
    """
    name = "extra-08-private"
    m = session.m
    original = Marionette._unwrap(m.command("WebDriver:GetWindowHandle"))
    before = set(m.command("WebDriver:GetWindowHandles"))
    window_id = None
    try:
        try:
            window_id = m.script(OPEN_PRIVATE)
            problem = _show_private_fixture(session, before, window_id, timeout)
        except MarionetteError as exc:
            problem = f"private window could not be prepared: {str(exc)[:200]}"
        if problem:
            coverage["failed"][name] = problem
            print(f"  note: {problem}; skipping that view", flush=True)
        else:
            _shot(m, outdir, name, layout=True)
    finally:
        m.script(CLOSE_PRIVATE_WINDOWS, [window_id])
        time.sleep(1.5)
        m.command("WebDriver:SwitchToWindow", {"handle": original})


NAVIGATE = """
const [url] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const sp = Services.scriptSecurityManager.getSystemPrincipal();
win.gBrowser.selectedBrowser.loadURI(Services.io.newURI(url), {triggeringPrincipal: sp});
return true;
"""

PAGE_TITLE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return {title: win.gBrowser.selectedTab.label,
        busy: win.gBrowser.selectedTab.hasAttribute("busy")};
"""

BROWSER_INFO = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const pref = (n) => { try { return Services.prefs.getBoolPref(n); } catch (e) { return null; } };
return {
  version: Services.appinfo.version,
  buildID: Services.appinfo.appBuildID,
  os: Services.appinfo.OS,
  dpr: win.devicePixelRatio,
  outer: [win.outerWidth, win.outerHeight],
  legacyStylesheets: pref("toolkit.legacyUserProfileCustomizations.stylesheets"),
  nativeContextMenus: {
    macos: pref("widget.macos.native-context-menus"),
    gtk: pref("widget.gtk.native-context-menus"),
    windows: pref("widget.windows.native-context-menus"),
  },
};
"""


# --- views -----------------------------------------------------------------

# The window-modal prompt (commonDialog.xhtml inside #window-modal-dialog --
# the quit confirmation and friends). It is painted by its own chrome
# document, not the browser window's, which is exactly why themes get it
# wrong without noticing: WhiteSur's dialog body rendered white under every
# dark palette because the token it overrode had been dropped, and no other
# view would ever have shown it.
#
# This view cannot go through _shot. Marionette's prompt listener treats an
# open modal dialog as something to handle: it aborts whatever script is in
# flight the moment one opens, and dismisses the dialog itself on the next
# command. So the whole open -> settle -> draw -> close sequence runs
# fire-and-forget inside this one script, which returns immediately and
# writes its result to a file for Python to poll -- no Marionette command is
# sent while the dialog exists. Sleeps are nsITimer because the parent window
# is in a modal state, which suspends its own setTimeout callbacks. A browser
# snapshot includes this in-document top-layer dialog; it is not an OS popup.
DIALOG_VIEW = """
const outPath = arguments[0];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const put = obj => win.IOUtils.writeUTF8(outPath, JSON.stringify(obj));
const sleep = ms => new Promise(resolve => {
  const timer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
  timer.initWithCallback(resolve, ms, Ci.nsITimer.TYPE_ONE_SHOT);
  win._fxcssDialogTimers = (win._fxcssDialogTimers || []);
  win._fxcssDialogTimers.push(timer);
});
(async () => {
  const ps = Services.prompt;
  if (!ps.asyncConfirmEx || !("MODAL_TYPE_INTERNAL_WINDOW" in ps)) {
    await put({done: true, skip: "no in-window modal prompts on this Firefox"});
    return;
  }
  const flags = ps.BUTTON_POS_0 * ps.BUTTON_TITLE_IS_STRING +
                ps.BUTTON_POS_1 * ps.BUTTON_TITLE_IS_STRING +
                ps.BUTTON_POS_0_DEFAULT;
  // MODAL_TYPE_INTERNAL_WINDOW is the in-window gDialogBox path Firefox's own
  // quit prompt takes. MODAL_TYPE_WINDOW opens a separate OS-modal window and
  // blocks a nested event loop until a human closes it -- never use it here.
  const dlgPromise = ps.asyncConfirmEx(win.browsingContext,
    ps.MODAL_TYPE_INTERNAL_WINDOW, "Close this window?",
    "A modal prompt, as the quit confirmation renders it.", flags,
    "Close", "Cancel", null, null, false);

  let frame, idoc, dlg;
  for (let i = 0; i < 40; i++) {
    frame = win.document.querySelector("#window-modal-dialog browser");
    idoc = frame && frame.contentDocument;
    dlg = idoc && idoc.readyState === "complete" && idoc.querySelector("dialog");
    if (dlg && dlg.getButton && dlg.getButton("accept")) { break; }
    dlg = null;
    await sleep(250);
  }
  if (!dlg) {
    await put({done: true, skip: "the modal prompt never became ready"});
    return;
  }
  await sleep(600);

  const scale = win.devicePixelRatio;
  const width = win.innerWidth, height = win.innerHeight;
  const draw = async () => {
    const canvas = win.document.createElementNS(
      "http://www.w3.org/1999/xhtml", "canvas");
    canvas.width = width * scale;
    canvas.height = height * scale;
    const ctx = canvas.getContext("2d");
    // Match Marionette's screenshot path. The legacy drawWindow repaint can
    // rasterize text differently from the regular browser snapshots. The
    // snapshot already has device-pixel dimensions, so do not scale it again.
    const snapshot = await win.browsingContext.currentWindowGlobal.drawSnapshot(
      new win.DOMRect(0, 0, width, height), scale, "#ffffff");
    try {
      ctx.drawImage(snapshot, 0, 0);
    } finally {
      snapshot.close();
    }
    return canvas.toDataURL("image/png");
  };
  // The same contract _shot enforces: two consecutive identical captures.
  let previous = await draw(), shot = previous;
  for (let i = 0; i < 8; i++) {
    await sleep(500);
    shot = await draw();
    if (shot === previous) { break; }
    previous = shot;
  }

  const frameBox = frame.getBoundingClientRect();
  const box = [frameBox.x, frameBox.y, frameBox.width, frameBox.height];
  dlg.getButton("cancel").click();
  await Promise.race([dlgPromise.catch(() => {}), sleep(3000)]);
  await put({done: true, shot, box});
})().catch(async e => {
  try {
    const browser = win.document.querySelector("#window-modal-dialog browser");
    const dlg = browser && browser.contentDocument &&
                browser.contentDocument.querySelector("dialog");
    if (dlg) { dlg.getButton("cancel").click(); }
  } catch (e2) {}
  await put({done: true, skip: "modal prompt capture failed: " + e});
});
return "kicked";
"""


def _dialog_shot(session: "Session", outdir: Path, name: str, timeout=45.0):
    """Capture the window-modal prompt as `name`, via DIALOG_VIEW's handoff
    file. A timeout cannot wedge the run: the next Marionette command
    dismisses a dialog left open, that being the listener behaviour the
    fire-and-forget shape exists to sidestep."""
    handoff = outdir / f".{name}.dialog.json"
    if handoff.exists():
        handoff.unlink()
    kicked = session.m.script(DIALOG_VIEW, [str(handoff)])
    if kicked != "kicked":
        print(f"  note: could not start the modal prompt; skipping {name}",
              flush=True)
        return
    result = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.5)
        if not handoff.exists():
            continue
        try:
            data = json.loads(handoff.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue  # a write in progress
        if data.get("done"):
            result = data
            break
    try:
        handoff.unlink()
    except OSError:
        pass
    if result is None:
        print(f"  note: {name} timed out; skipping that view", flush=True)
        return
    if result.get("skip"):
        if result["skip"] == "no in-window modal prompts on this Firefox":
            return "no in-window modal prompts"
        print(f"  note: {result['skip']}; skipping {name}", flush=True)
        return
    png = base64.b64decode(result["shot"].split(",", 1)[1])
    if len(png) < 2000:
        raise RuntimeError(f"screenshot {name} is implausibly small ({len(png)} bytes)")
    (outdir / f"{name}.png").write_bytes(png)
    _add_dialog_to_layout(outdir, name, result.get("box"))
    print(f"  captured {name}.png ({len(png) // 1024} KB)", flush=True)


def _add_dialog_to_layout(outdir, name, box):
    """Place the prompt itself in the layout noted before it opened."""
    from . import capture
    if not (isinstance(box, list) and len(box) == 4):
        return
    key = Path(outdir).resolve()
    with _LAYOUT_LOCK:
        buf = _LAYOUT_BUFFERS.get(key)
        if buf is not None:
            entry = buf.get(name)
            if isinstance(entry, dict) and isinstance(entry.get("boxes"), list):
                entry["boxes"].append(["Dialogs", *box])
            return
    path = Path(outdir) / capture.LAYOUT
    if not path.is_file():
        return
    try:
        layout = json.loads(path.read_text(encoding="utf-8"))
        layout[name]["boxes"].append(["Dialogs", *box])
    except (ValueError, KeyError, TypeError, AttributeError):
        return
    path.write_text(json.dumps(layout, indent=1) + "\n", encoding="utf-8")


# --- surface views ---------------------------------------------------------
#
# Parts of the UI no full-window view shows: toolbar buttons under the
# pointer, the search engine button and its menu, the panels that drop from
# the toolbar, and Settings. Each image is cropped to its own surface, so a
# change somewhere else -- a restyled tab strip, say -- leaves it alone, and a
# preview only pictures these when they really changed.

# The surface views' window: tall enough that an open panel lies entirely over
# Firefox's own window -- so its translucent edges and rounded corners show
# the browser, never whatever else is on the desktop -- and no larger than the
# screen, so a screen capture can reach all of it (GitHub's Windows runners
# have a 1024x768 screen).
SURFACE_WINDOW_HEIGHT = 900

SURFACE_WINDOW = """
const [width, height] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const screen = win.screen;
win.moveTo(screen.availLeft, screen.availTop);
win.resizeTo(Math.min(width, screen.availWidth), Math.min(height, screen.availHeight));
return [win.outerWidth, win.outerHeight];
"""

# Locked rather than hovered with the pointer so several show at once. The
# lock is the state :hover rules see; moz-button hosts (the search engine
# button) ignore it, which is why that view moves the pointer instead.
HOVER_BUTTONS = ("sidebar-button", "reload-button", "home-button", "firefox-view-button",
                 "tabs-newtab-button", "alltabs-button", "unified-extensions-button",
                 "fxa-toolbar-menu-button", "PanelUI-menu-button")

HOVER_LOCK = """
const [ids, on] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
let count = 0;
for (const id of ids) {
  const el = win.document.getElementById(id);
  if (!el) { continue; }
  if (on) {
    win.InspectorUtils.addPseudoClassLock(el, ":hover");
    count += 1;
  } else {
    win.InspectorUtils.clearPseudoClassLocks(el);
  }
}
return count;
"""

# A visible element to crop a capture to. Marionette crops a chrome-context
# screenshot to an element reference itself, so no image library is needed.
SURFACE_ELEMENT = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const el = arguments[0] === "selected-browser" ? win.gBrowser.selectedBrowser
  : win.document.querySelector(arguments[0]);
if (!el) { return null; }
const r = el.getBoundingClientRect();
return r.width > 0 && r.height > 0 ? el : null;
"""

# The address bar focused and empty, which is when Firefox shows the search
# engine button. Returns the button's box, or null where there is none.
SEARCH_BUTTON = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
if (arguments[0]) {
  win.gURLBar.focus();
  win.gURLBar.value = "";
  win.gURLBar.setPageProxyState("invalid");
}
const button = [...win.document.querySelectorAll("#urlbar .searchmode-switcher")]
  .find(el => !el.checkVisibility || el.checkVisibility());
if (!button) { return null; }
const r = button.getBoundingClientRect();
return r.width > 0 && r.height > 0 ? [r.x, r.y, r.width, r.height] : null;
"""

# Brings this Firefox to the front and waits for the window to take focus.
# Panels are their own OS windows: a screen capture photographs whatever is on
# top, and a panel opened while focus is still moving closes itself again.
ACTIVATE_WINDOW = """
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
(async () => {
  const sleep = ms => new Promise(resolve => win.setTimeout(resolve, ms));
  try {
    Cc["@mozilla.org/widget/macdocksupport;1"]
      .getService(Ci.nsIMacDockSupport).activateApplication(true);
  } catch (e) {}
  win.focus();
  for (let i = 0; i < 25; i++) {
    if (win.document.hasFocus() && Services.focus.activeWindow === win) { break; }
    await sleep(200);
  }
  await sleep(600);
  done(true);
})().catch(e => done(String(e)));
"""

# Whether the browser window is unfocused. :-moz-window-inactive is how
# Firefox tells CSS, and so the state its own styles and a theme's react to.
WINDOW_UNFOCUSED = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return win.document.documentElement.matches(":-moz-window-inactive");
"""

# The small window that takes focus from the browser window.
FOCUS_TAKER = "fxcss-focus-taker"

# Takes focus from the browser window by giving it to another window of this
# Firefox, as opening a second browser window does. Firefox has no switch for
# the unfocused state, and no other application can be counted on to be
# there to take focus. A window that is already unfocused, because another
# application is in front, is left alone. Returns whether the browser window
# is unfocused, having waited out the 200ms Firefox takes to fade to it.
UNFOCUS_WINDOW = """
const [name] = arguments;
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
(async () => {
  const sleep = ms => new Promise(resolve => win.setTimeout(resolve, ms));
  const unfocused = () => win.document.documentElement.matches(":-moz-window-inactive");
  if (!unfocused()) {
    const taker = [...Services.wm.getEnumerator(null)].find(w => w.name === name) ||
      Services.ww.openWindow(null, "about:blank", name,
                             "chrome,dialog=no,width=240,height=120", null);
    for (let i = 0; i < 50 && !unfocused(); i++) {
      taker.focus();
      await sleep(200);
    }
  }
  await sleep(600);
  done(unfocused());
})().catch(e => done(String(e)));
"""

CLOSE_FOCUS_TAKER = """
let closed = 0;
for (const win of Services.wm.getEnumerator(null)) {
  if (win.name === arguments[0]) {
    win.close();
    closed += 1;
  }
}
return closed;
"""

# Screen geometry: CSS pixels times `scale` are the desktop coordinates a
# screen capture takes (points on macOS, device pixels elsewhere).
SCREEN_GEOMETRY = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const navEl = win.document.getElementById("nav-bar");
const nav = navEl.getBoundingClientRect();
const desktop = win.desktopToDeviceScale || 1;
return {x: win.mozInnerScreenX, y: win.mozInnerScreenY, dpr: win.devicePixelRatio,
        scale: win.devicePixelRatio / desktop, navbar: [nav.x, nav.y, nav.width, nav.height],
        viewport: [win.innerWidth, win.innerHeight], element: navEl};
"""

# The screen rectangle of the largest open panel, or null when none is open
# with a real size: a panel that has closed reports 0,0,0,0.
LARGEST_PANEL = """
const largestPanel = doc => [...doc.querySelectorAll("panel, menupopup")]
  .filter(p => p.state === "open")
  .map(p => p.getOuterScreenRect())
  .filter(r => r.width >= 1 && r.height >= 1)
  .sort((a, b) => b.width * b.height - a.width * a.height)
  .map(r => [r.x, r.y, r.width, r.height])[0] || null;
"""

PANEL_RECT = LARGEST_PANEL + """
return largestPanel(Services.wm.getMostRecentWindow("navigator:browser").document);
"""

OPEN_PANEL = LARGEST_PANEL + """
const done = arguments[arguments.length - 1];
const which = arguments[0];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const doc = win.document;
(async () => {
  const sleep = ms => new Promise(resolve => win.setTimeout(resolve, ms));
  const visible = el => el && (!el.checkVisibility || el.checkVisibility());
  if (which === "app-menu") {
    win.PanelUI.show();
  } else if (which === "extensions-panel") {
    const button = doc.getElementById("unified-extensions-button");
    if (!visible(button)) { return done({skip: "no extensions button on this Firefox"}); }
    button.click();
  } else if (which === "account-panel") {
    const button = doc.getElementById("fxa-toolbar-menu-button");
    if (!visible(button)) { return done({skip: "no account button on this Firefox"}); }
    button.click();
  }
  // The search engine menu was opened by a pointer click before this ran.
  for (let i = 0; i < 30; i++) {
    if (largestPanel(doc)) {
      await sleep(700);
      // Read again now it has settled: a panel that closed meanwhile has no
      // rectangle to capture, and the caller opens it again.
      const rect = largestPanel(doc);
      return done(rect ? {rect} : {closed: "the panel closed as soon as it opened"});
    }
    await sleep(200);
  }
  done({closed: "the panel did not open"});
})().catch(e => done({error: String(e)}));
"""

CLOSE_PANELS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
for (const p of win.document.querySelectorAll("panel, menupopup")) {
  if (p.state === "open" || p.state === "showing") { p.hidePopup(); }
}
return true;
"""

OPEN_SETTINGS = """
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
(async () => {
  const sleep = ms => new Promise(resolve => win.setTimeout(resolve, ms));
  const sp = Services.scriptSecurityManager.getSystemPrincipal();
  // Remembered so closing Settings returns to the same tab: every later view
  // shows it, and a panel's translucent edge shows the page behind it.
  win._fxcssBeforeSettings = win.gBrowser.selectedTab;
  const tab = win.gBrowser.addTab("about:preferences", {triggeringPrincipal: sp});
  win._fxcssSettingsTab = tab;
  win.gBrowser.selectedTab = tab;
  for (let i = 0; i < 100; i++) {
    const doc = tab.linkedBrowser.contentDocument;
    if (doc && doc.readyState === "complete" && doc.querySelector("#categories, moz-page-nav")) {
      await sleep(1000);
      // Rest state: no focus ring on the search field Settings focuses.
      if (doc.activeElement && doc.activeElement !== doc.body) { doc.activeElement.blur(); }
      return done(true);
    }
    await sleep(100);
  }
  done(false);
})().catch(e => done(String(e)));
"""

CLOSE_SETTINGS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tab = win._fxcssSettingsTab || win.gBrowser.selectedTab;
const previous = win._fxcssBeforeSettings;
if (tab && !tab.closing && (tab === win._fxcssSettingsTab || tab.linkedBrowser.currentURI.spec.startsWith("about:preferences"))) {
  if (previous && !previous.closing) { win.gBrowser.selectedTab = previous; }
  win.gBrowser.removeTab(tab, {animate: false});
}
delete win._fxcssSettingsTab;
delete win._fxcssBeforeSettings;
return win.gBrowser.selectedTab === previous;
"""

OPEN_ADDONS = """
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
(async () => {
  const sleep = ms => new Promise(resolve => win.setTimeout(resolve, ms));
  const sp = Services.scriptSecurityManager.getSystemPrincipal();
  // Scope offline about:addons prefs strictly to this capture so global prefs
  // like extensions.getAddons.showPane do not alter *-09-extensions-panel.
  const prefs = [
    "extensions.htmlaboutaddons.recommendations.enabled",
    "extensions.getAddons.showPane",
  ];
  win._fxcssAddonsPrefs = prefs.map(name => ({
    name,
    had: Services.prefs.prefHasUserValue(name),
    val: Services.prefs.prefHasUserValue(name) ? Services.prefs.getBoolPref(name) : null,
  }));
  for (const name of prefs) {
    Services.prefs.setBoolPref(name, false);
  }
  win._fxcssBeforeAddons = win.gBrowser.selectedTab;
  const tab = win.gBrowser.addTab("about:addons", {triggeringPrincipal: sp});
  win._fxcssAddonsTab = tab;
  win.gBrowser.selectedTab = tab;
  for (let i = 0; i < 100; i++) {
    const doc = tab.linkedBrowser.contentDocument;
    if (doc && doc.readyState === "complete" && doc.querySelector("addon-list, recommended-addon-list, .addon-list-empty, message-bar")) {
      await sleep(1000);
      if (doc.activeElement && doc.activeElement !== doc.body) { doc.activeElement.blur(); }
      return done(true);
    }
    await sleep(100);
  }
  done(false);
})().catch(e => done(String(e)));
"""

CLOSE_ADDONS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tab = win._fxcssAddonsTab || win.gBrowser.selectedTab;
const previous = win._fxcssBeforeAddons;
if (tab && !tab.closing && (tab === win._fxcssAddonsTab || tab.linkedBrowser.currentURI.spec.startsWith("about:addons"))) {
  if (previous && !previous.closing) { win.gBrowser.selectedTab = previous; }
  win.gBrowser.removeTab(tab, {animate: false});
}
for (const entry of (win._fxcssAddonsPrefs || [])) {
  try {
    if (entry.had) {
      Services.prefs.setBoolPref(entry.name, entry.val);
    } else {
      Services.prefs.clearUserPref(entry.name);
    }
  } catch (e) {}
}
delete win._fxcssAddonsPrefs;
delete win._fxcssAddonsTab;
delete win._fxcssBeforeAddons;
return win.gBrowser.selectedTab === previous;
"""


def _pointer(m, x=None, y=None, click=False):
    """Move the synthesized pointer to (x, y) in the window, optionally clicking."""
    actions = []
    if x is not None:
        actions.append({"type": "pointerMove", "x": int(x), "y": int(y),
                        "origin": "viewport", "duration": 0})
    if click:
        actions += [{"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]
    m.command("WebDriver:PerformActions", {"actions": [{
        "type": "pointer", "id": "fxcss-pointer", "parameters": {"pointerType": "mouse"},
        "actions": actions}]})


def _element_ref(m, selector):
    found = m.script(SURFACE_ELEMENT, [selector])
    if isinstance(found, dict) and found:
        return next(iter(found.values()))
    return None


def _screen_grab(box):
    from PIL import ImageGrab
    x, y, w, h = box
    return ImageGrab.grab(bbox=(round(x), round(y), round(x + w), round(y + h))).convert("RGB")


# The most a screen capture of the navigation bar may differ from Marionette's
# own capture of it, as a mean over its pixels of 0-255, and still be Firefox.
SCREEN_DIFFERENCE_LIMIT = 8


def _screen_difference(m, apart_from=None):
    """How far the screen is from showing this Firefox window, as a mean of 0-255.

    Compares a screen capture of the navigation bar with Marionette's own
    capture of it. `apart_from` is an open panel's screen rectangle: a panel is
    on the screen but not in Marionette's capture, so where a theme draws one
    over the navigation bar that part is left out of the comparison.
    """
    import io
    from PIL import Image, ImageChops, ImageDraw
    geometry = m.script(SCREEN_GEOMETRY)
    dpr, scale = geometry["dpr"], geometry["scale"]
    x, y, w, h = geometry["navbar"]
    seen = _screen_grab(((geometry["x"] + x) * scale, (geometry["y"] + y) * scale,
                         w * scale, h * scale))
    elem = geometry.get("element")
    ref = next(iter(elem.values())) if isinstance(elem, dict) and elem else None
    viewport = geometry.get("viewport")
    in_viewport = (
        x >= 0 and y >= 0
        and (not isinstance(viewport, (list, tuple)) or len(viewport) != 2
             or (x + w <= viewport[0] and y + h <= viewport[1]))
    )
    own = None
    if ref and w * dpr >= 1 and h * dpr >= 1 and in_viewport:
        try:
            with Image.open(io.BytesIO(_capture_png(m, attempts=1, element=ref))) as img:
                candidate = img.convert("RGB")
                if candidate.width >= 1 and candidate.height >= 1:
                    own = candidate
        except MarionetteError:
            own = None
    if own is None:
        with Image.open(io.BytesIO(_capture_png(m))) as img:
            own = img.convert("RGB").crop(
                (round(x * dpr), round(y * dpr), round((x + w) * dpr), round((y + h) * dpr)))
    if seen.size != own.size:
        seen = seen.resize(own.size)
    if apart_from:
        px, py, pw, ph = apart_from
        left, top = px - geometry["x"] - x, py - geometry["y"] - y
        box = [round(edge * dpr) for edge in (left, top, left + pw, top + ph)]
        for image in (seen, own):
            ImageDraw.Draw(image).rectangle(box, fill="black")
    histogram = ImageChops.difference(seen, own).convert("L").histogram()
    return sum(i * n for i, n in enumerate(histogram)) / max(1, own.width * own.height)


# How many times the screen is checked for Firefox before the panel views are
# given up on. Once is not enough: a window that comes to the front between
# Firefox being brought forward and the screen being captured is gone again a
# moment later, and one failed check used to cost a run every panel view.
SCREEN_CHECK_ATTEMPTS = 3


def _screen_capture_problem(m):
    """None when a screen capture shows this Firefox window, else the reason.

    Checked against Marionette's own capture of the navigation bar, so a
    missing screen-recording permission, another window on top or a display
    the capture cannot reach is reported rather than photographed.

    A screen that shows something else is checked SCREEN_CHECK_ATTEMPTS times
    in all, with Firefox brought to the front again before each check. A
    capture that cannot be made at all is not tried again: nothing about it
    changes between one check and the next.
    """
    from . import capture
    try:
        from PIL import Image, ImageChops, ImageGrab  # noqa: F401
    except ImportError:
        return capture.NO_PILLOW
    for attempt in range(1, SCREEN_CHECK_ATTEMPTS + 1):
        m.async_script(ACTIVATE_WINDOW)
        try:
            mean = _screen_difference(m)
        except MarionetteError:
            raise
        except Exception as exc:
            print(f"  note: screen capture failed: {str(exc)[:120]}", flush=True)
            return capture.SCREEN_NOT_SEEN
        if mean <= SCREEN_DIFFERENCE_LIMIT:
            return None
        if attempt < SCREEN_CHECK_ATTEMPTS:
            print(f"  note: the screen shows something other than Firefox there "
                  f"(mean difference {mean:.1f}); bringing Firefox to the front and "
                  f"checking again (attempt {attempt + 1} of {SCREEN_CHECK_ATTEMPTS})",
                  flush=True)
            # Whatever took the front gets a moment to finish with it.
            time.sleep(1.0)
    # A warning, not a note: this may only be a window that stayed in front,
    # and the run goes on to pass without its panel views.
    print(f"  warning: the screen still shows something other than Firefox there after "
          f"{SCREEN_CHECK_ATTEMPTS} checks (mean difference {mean:.1f}), so the panel "
          f"views are skipped; if another window was in front of Firefox, run the "
          f"capture again without using the machine", flush=True)
    return capture.SCREEN_NOT_SEEN


def _open_search_menu(m):
    """Click the search engine button; True once its menu is open."""
    m.script(SEARCH_BUTTON, [True])
    time.sleep(0.5)
    button = m.script(SEARCH_BUTTON, [False])
    if not button:
        return False
    bx, by, bw, bh = button
    _pointer(m, bx + bw / 2, by + bh / 2, click=True)
    time.sleep(0.8)
    return bool(m.script(SEARCH_MENU_OPEN))


SEARCH_MENU_OPEN = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const list = win.document.querySelector(".searchmode-switcher-panel-list");
return Boolean(list && list.hasAttribute("open"));
"""


# How many times a panel is opened before its view is given up on.
PANEL_ATTEMPTS = 3


class PanelLost(Exception):
    """The panel was closed, or behind another window, when it was captured."""


def _has_area(rect):
    """True for an [x, y, width, height] with something in it to capture."""
    return bool(rect) and len(rect) == 4 and rect[2] >= 1 and rect[3] >= 1


def _panel_shot(m, outdir, name, which, tries=8):
    """Open a panel and capture its screen area once two captures agree.

    Returns an unsupported reason, or None once the view is captured or skipped.
    A panel closes when another application comes to the front, and another
    window can cover one that stays open. Either way the panel is opened again,
    PANEL_ATTEMPTS times in all; after that PanelLost is raised.
    """
    for attempt in range(1, PANEL_ATTEMPTS + 1):
        try:
            return _open_and_capture_panel(m, outdir, name, which, tries)
        except PanelLost as exc:
            if attempt == PANEL_ATTEMPTS:
                raise
            print(f"  note: {name}: {exc}; opening it again "
                  f"(attempt {attempt + 1} of {PANEL_ATTEMPTS})", flush=True)


def _open_and_capture_panel(m, outdir, name, which, tries):
    """One attempt at _panel_shot; raises PanelLost if the panel is not there."""
    # Focus first: a panel open while focus is still arriving closes itself.
    m.async_script(ACTIVATE_WINDOW)
    try:
        if which == "search-menu" and not (_open_search_menu(m) or _open_search_menu(m)):
            raise PanelLost("the search engine menu did not open")
        result = m.async_script(OPEN_PANEL, [which]) or {}
        if result.get("skip"):
            return result["skip"]
        if result.get("closed"):
            raise PanelLost(result["closed"])
        if "rect" not in result:
            print(f"  note: {result.get('error', 'no panel')}; skipping {name}", flush=True)
            return None
        if not _has_area(result["rect"]):
            raise PanelLost("the panel had no size")
        geometry = m.script(SCREEN_GEOMETRY)
        scale, dpr = geometry["scale"], geometry["dpr"]
        x, y, w, h = result["rect"]
        box = (x * scale, y * scale, w * scale, h * scale)
        previous = _screen_grab(box)
        prev_bytes = previous.tobytes()
        image = previous
        for _ in range(tries):
            time.sleep(0.5)
            image = _screen_grab(box)
            curr_bytes = image.tobytes()
            if curr_bytes == prev_bytes:
                break
            previous = image
            prev_bytes = curr_bytes
        else:
            print(f"  warning: {name} never settled after {tries} attempts; "
                  f"this view may compare as changed when nothing did", flush=True)
        # Two captures agree just as well on what a closed panel leaves behind,
        # so the panel has to be open still for the image to be of it.
        if not _has_area(m.script(PANEL_RECT)):
            raise PanelLost("the panel closed while it was being captured")
        # Firefox goes on reporting a panel as open behind a window that has
        # come in front of it, so ask the screen whether Firefox is showing.
        if _screen_difference(m, apart_from=result["rect"]) > SCREEN_DIFFERENCE_LIMIT:
            raise PanelLost("another window was in front of Firefox")
        # The same pixel density as Marionette's captures on every platform.
        size = (round(w * dpr), round(h * dpr))
        if abs(image.width - size[0]) > 1 or abs(image.height - size[1]) > 1:
            image = image.resize(size)
        image.save(outdir / f"{name}.png", optimize=True)
        print(f"  captured {name}.png ({(outdir / f'{name}.png').stat().st_size // 1024} KB)",
              flush=True)
        return None
    finally:
        m.script(CLOSE_PANELS)
        time.sleep(0.8)


def _panel_view(m, outdir, name, which, coverage, screen_problem=None):
    """Capture one panel view, or record why it is unsupported or failed.

    A panel that cannot be captured fails its own view and the run carries on:
    the other views are still worth having, and the run as a whole is rejected
    for the missing one when it ends (see capture_views).
    """
    from . import capture
    try:
        reason = screen_problem or _panel_shot(m, outdir, name, which)
    except PanelLost:
        coverage["failed"][name] = capture.PANEL_LOST
        print(f"  failed {name}: {capture.PANEL_LOST}", flush=True)
        return
    if reason:
        coverage["unsupported"][name] = reason
        print(f"  unsupported {name}: {reason}", flush=True)


def _want(coverage, *names):
    """True when no view filter is active or at least one of `names` is selected."""
    wanted = coverage.get("wanted") if isinstance(coverage, dict) else None
    return wanted is None or any(name in wanted for name in names)


def _capture_surface_views(session, outdir, modes, coverage):
    """The cropped surface views, in a session of their own.

    Pointer position, hover locks and opened panels all leave traces, so none
    of this may run in the window the full-window views come from. Settings
    goes first, in both schemes, before the pointer has moved anywhere it could
    hover a part of the page.
    """
    from . import capture
    m = session.m
    size = m.script(SURFACE_WINDOW, [WINDOW_WIDTH, SURFACE_WINDOW_HEIGHT])
    print(f"  surface views: window {size[0]}x{size[1]}", flush=True)
    time.sleep(1.5)
    for mode in modes:
        want_settings = _want(coverage, f"{mode}-11-settings")
        want_addons = _want(coverage, f"{mode}-14-addons")
        if not want_settings and not want_addons:
            continue
        session.set_dark(mode == "dark")
        time.sleep(2.0)
        if want_settings:
            raised = False
            try:
                if m.async_script(OPEN_SETTINGS) is True:
                    ref = _element_ref(m, "selected-browser")
                    if ref:
                        _shot(m, outdir, f"{mode}-11-settings", element=ref)
                else:
                    print("  note: Settings did not open; skipping that view", flush=True)
            except BaseException:
                raised = True
                raise
            finally:
                try:
                    closed = m.script(CLOSE_SETTINGS)
                except Exception:
                    if not raised:
                        raise
                else:
                    if not closed:
                        print("  warning: could not return to the original tab after Settings; "
                              "later views may show a different tab", flush=True)
                    time.sleep(0.8)
        if want_addons:
            raised = False
            try:
                if m.async_script(OPEN_ADDONS) is True:
                    ref = _element_ref(m, "selected-browser")
                    if ref:
                        _shot(m, outdir, f"{mode}-14-addons", element=ref)
                else:
                    print("  note: Add-ons Manager did not open; skipping that view", flush=True)
            except BaseException:
                raised = True
                raise
            finally:
                try:
                    closed = m.script(CLOSE_ADDONS)
                except Exception:
                    if not raised:
                        raise
                else:
                    if not closed:
                        print("  warning: could not return to the original tab after Add-ons; "
                              "later views may show a different tab", flush=True)
                    time.sleep(0.8)

    screen_problem = None
    checked_screen = False
    for mode in modes:
        mode_surface = (f"{mode}-05-toolbar-hover", f"{mode}-06-search-engine",
                        f"{mode}-07-search-menu", f"{mode}-08-app-menu",
                        f"{mode}-09-extensions-panel", f"{mode}-10-account-panel")
        if not _want(coverage, *mode_surface):
            continue
        session.set_dark(mode == "dark")
        time.sleep(2.0)

        if _want(coverage, f"{mode}-05-toolbar-hover"):
            locked = m.script(HOVER_LOCK, [list(HOVER_BUTTONS), True])
            time.sleep(0.8)
            try:
                ref = _element_ref(m, "#navigator-toolbox")
                if locked and ref:
                    _shot(m, outdir, f"{mode}-05-toolbar-hover", element=ref)
                else:
                    print("  note: no toolbar buttons to hover; skipping that view", flush=True)
            finally:
                m.script(HOVER_LOCK, [list(HOVER_BUTTONS), False])
            time.sleep(0.5)

        button = None
        if _want(coverage, f"{mode}-06-search-engine", f"{mode}-07-search-menu"):
            button = m.script(SEARCH_BUTTON, [True])
            time.sleep(0.8)
            button = m.script(SEARCH_BUTTON, [False])
            if button:
                if _want(coverage, f"{mode}-06-search-engine"):
                    bx, by, bw, bh = button
                    _pointer(m, bx + bw / 2, by + bh / 2)
                    time.sleep(0.8)
                    ref = _element_ref(m, "#urlbar-container")
                    if ref:
                        _shot(m, outdir, f"{mode}-06-search-engine", element=ref)
                    else:
                        print("  note: no address bar to crop to; skipping that view", flush=True)
            else:
                for name in (f"{mode}-06-search-engine", f"{mode}-07-search-menu"):
                    if _want(coverage, name):
                        coverage["unsupported"][name] = capture.NO_SEARCH_BUTTON
                        print(f"  unsupported {name}: {capture.NO_SEARCH_BUTTON}", flush=True)

        panels = [("08-app-menu", "app-menu"), ("09-extensions-panel", "extensions-panel"),
                  ("10-account-panel", "account-panel")]
        if button:
            panels.insert(0, ("07-search-menu", "search-menu"))
        panels = [(key, which) for key, which in panels if _want(coverage, f"{mode}-{key}")]
        if panels:
            if not checked_screen:
                screen_problem = _screen_capture_problem(m)
                checked_screen = True
            for key, which in panels:
                _panel_view(m, outdir, f"{mode}-{key}", which, coverage, screen_problem)
        m.script(RESTORE_URLBAR)
        # Park the pointer low on the page, clear of every toolbar and panel.
        width, height = m.script(VIEWPORT_SIZE)
        _pointer(m, width // 2, height - 8)
        time.sleep(0.5)


# How many times the browser window is unfocused before its view is given up on.
UNFOCUS_ATTEMPTS = 3


def _capture_unfocused_views(session, outdir, modes, coverage):
    """The browser window without focus, in a session of its own.

    Firefox restyles a window that is not the focused one: it fades the title
    bar, and a theme has rules of its own for :-moz-window-inactive. Every
    other view is of a focused window, so none of that was ever looked at -- a
    dark theme whose tab strip turned pale grey on losing focus compared as
    unchanged.

    Focus that does not come back would change every view taken afterwards,
    which is why this is not done in the window the other views come from.

    The window can take focus back at any moment, and two captures agree just
    as well on a focused window, so a capture is only kept if the window is
    still unfocused once it has settled. Otherwise focus is taken away and the
    view captured again, UNFOCUS_ATTEMPTS times in all. After that the view is
    recorded as failed and the run carries on.
    """
    from . import capture
    m = session.m
    try:
        for mode in modes:
            name = f"{mode}-12-unfocused"
            if not _want(coverage, name):
                continue
            session.set_dark(mode == "dark")
            time.sleep(2.0)
            for attempt in range(1, UNFOCUS_ATTEMPTS + 1):
                if (m.async_script(UNFOCUS_WINDOW, [FOCUS_TAKER]) is True
                        and _shot(m, outdir, name, layout=True, keep=WINDOW_UNFOCUSED)):
                    break
                if attempt < UNFOCUS_ATTEMPTS:
                    print(f"  note: {name}: the Firefox window had focus; taking it away "
                          f"again (attempt {attempt + 1} of {UNFOCUS_ATTEMPTS})", flush=True)
            else:
                coverage["failed"][name] = capture.WINDOW_KEPT_FOCUS
                print(f"  failed {name}: {capture.WINDOW_KEPT_FOCUS}", flush=True)
    finally:
        m.script(CLOSE_FOCUS_TAKER, [FOCUS_TAKER])


# How many times the address bar results are opened before their view is given
# up on.
URLBAR_RESULTS_ATTEMPTS = 3

# What is typed, and the bookmarks it finds. The word is in no page, tab or
# bookmark these captures start with, so the rows are the same on every run.
# The bookmarks go in the Bookmarks Menu, which no view shows; the toolbar
# holds the ones every other view is taken with.
URLBAR_RESULTS_QUERY = "harbour"
URLBAR_RESULTS_BOOKMARKS = (("Harbour docs", "https://example.org/harbour/docs"),
                            ("Harbour changelog", "https://example.net/harbour/changelog"),
                            ("Harbour roadmap", "https://example.com/harbour/roadmap"))

# Suggestions from a search engine depend on the network and on the day, and
# Firefox warms up a connection to the first result; neither belongs in a
# capture. The rows are bookmarks, so a theme's own preferences may not turn
# bookmark results off here: these lines come after the theme's.
URLBAR_RESULTS_PREFS = """
user_pref("browser.search.suggest.enabled", false);
user_pref("browser.urlbar.suggest.searches", false);
user_pref("browser.urlbar.suggest.trending", false);
user_pref("browser.urlbar.suggest.quickactions", false);
user_pref("browser.urlbar.suggest.bookmark", true);
user_pref("browser.urlbar.speculativeConnect.enabled", false);
"""

SEED_URLBAR_RESULTS = """
const [bookmarks] = arguments;
const done = arguments[arguments.length - 1];
const {PlacesUtils} = Services.wm.getMostRecentWindow("navigator:browser");
(async () => {
  for (const [title, url] of bookmarks) {
    await PlacesUtils.bookmarks.insert({
      parentGuid: PlacesUtils.bookmarks.menuGuid,
      type: PlacesUtils.bookmarks.TYPE_BOOKMARK, title, url});
  }
  done(true);
})().catch(e => done(String(e)));
"""

# Types into the address bar the way a person does, which is what opens the
# dropdown: setting the field's value, as *-02-urlbar does, runs no search.
# Returns once Firefox has every result for what was typed.
OPEN_URLBAR_RESULTS = """
const [query] = arguments;
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const bar = win.gURLBar;
(async () => {
  bar.focus();
  bar.search(query);
  await bar.lastQueryContextPromise;
  done(true);
})().catch(e => done(String(e)));
"""

# Whether the capture is of the state the view is for: the dropdown open with
# every bookmark seeded for it, in a focused window, with no row hovered.
#
# The rows are asked of Firefox rather than measured, so a theme that hides
# some of them is still captured as it draws them. Focus is part of the state
# because Firefox closes the dropdown and takes the focus ring off the field
# when its window loses focus, and reopening it there gives a dropdown under
# an unfocused window's toolbars: a different picture from the same theme.
URLBAR_RESULTS_SHOWN = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const doc = win.document;
const listed = new Set([...doc.querySelectorAll("#urlbar .urlbarView-row")]
  .filter(row => row.result && !row.hidden)
  .map(row => row.result.payload.url));
return win.gURLBar.view.isOpen
  && doc.getElementById("urlbar").hasAttribute("focused")
  && !doc.documentElement.matches(":-moz-window-inactive")
  && !doc.querySelector("#urlbar .urlbarView-row:hover")
  && %s.every(url => listed.has(url));
""" % json.dumps([url for _title, url in URLBAR_RESULTS_BOOKMARKS])


def _capture_urlbar_results_views(session, outdir, modes, coverage):
    """The address bar with its results dropdown open, in a session of its own.

    *-02-urlbar has text in the address bar and no dropdown under it, because
    nothing was typed. So the dropdown -- its background, the selected row, the
    headings, the links -- was in no view, and a theme that repainted it
    compared as unchanged.

    The rows come from bookmarks this session adds, and it changes what the
    address bar suggests (see URLBAR_RESULTS_PREFS), which is why it is not
    the window the other views come from.

    A dropdown that has closed captures as an ordinary window, and two
    captures agree on that just as well, so a capture is only kept if it is
    still of the state the view is for once it has settled (see
    URLBAR_RESULTS_SHOWN). Otherwise the window is given focus and the
    dropdown opened and captured again, URLBAR_RESULTS_ATTEMPTS times in all.
    After that the view is recorded as failed and the run carries on.
    """
    from . import capture
    m = session.m
    seeded = m.async_script(SEED_URLBAR_RESULTS, [[list(b) for b in URLBAR_RESULTS_BOOKMARKS]])
    if seeded is not True:
        print(f"  note: seeding the address bar's results returned {seeded!r}", flush=True)
    # Low on the page, clear of the dropdown: a row under the pointer is drawn
    # hovered.
    width, height = m.script(VIEWPORT_SIZE)
    _pointer(m, width // 2, height - 8)
    for mode in modes:
        name = f"{mode}-13-urlbar-results"
        if not _want(coverage, name):
            continue
        session.set_dark(mode == "dark")
        time.sleep(2.0)
        try:
            for attempt in range(1, URLBAR_RESULTS_ATTEMPTS + 1):
                m.async_script(ACTIVATE_WINDOW)
                opened = m.async_script(OPEN_URLBAR_RESULTS, [URLBAR_RESULTS_QUERY])
                if opened is True and _shot(m, outdir, name, layout=True,
                                            keep=URLBAR_RESULTS_SHOWN):
                    break
                if attempt < URLBAR_RESULTS_ATTEMPTS:
                    problem = ("the results were not open in a focused window" if opened is True
                               else f"opening the results returned {opened!r}")
                    print(f"  note: {name}: {problem}; opening them again "
                          f"(attempt {attempt + 1} of {URLBAR_RESULTS_ATTEMPTS})", flush=True)
            else:
                coverage["failed"][name] = capture.RESULTS_NOT_SHOWN
                print(f"  failed {name}: {capture.RESULTS_NOT_SHOWN}", flush=True)
        finally:
            m.script(RESTORE_URLBAR)
            time.sleep(0.8)


# Back to showing the page's address, as every other view does: emptying the
# address bar for the search engine button leaves it empty after a blur.
RESTORE_URLBAR = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
if (win.gURLBar.view.isOpen) { win.gURLBar.view.close(); }
win.gURLBar.blur();
win.gBrowser.selectedBrowser.focus();
if (typeof win.gURLBar.handleRevert === "function") { win.gURLBar.handleRevert(); }
else { win.gURLBar.setURI(); }
return win.gURLBar.value;
"""


VIEWPORT_SIZE = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return [win.innerWidth, win.innerHeight];
"""

def capture_views(session: Session, outdir: Path, modes=("light", "dark"),
                  variants=None, toolbar=None, views=None):
    """Capture views and require every supported state to be represented."""
    from . import __version__, capture
    all_expected = capture.expected_views(variants or (), modes)
    patterns = capture.parse_view_patterns(views)
    if patterns:
        selected = set(capture.select_views(all_expected, patterns))
        expected = [name for name in all_expected if name in selected]
    else:
        expected = all_expected
    outdir.mkdir(parents=True, exist_ok=True)
    layout_key = outdir.resolve()
    prior_coverage = None
    with _LAYOUT_LOCK:
        if layout_key in _LAYOUT_BUFFERS:
            raise RuntimeError(f"another capture is already writing to {outdir}")
        initial_layout = {}
        if patterns:
            existing_layout = outdir / capture.LAYOUT
            if existing_layout.is_file():
                try:
                    loaded = json.loads(existing_layout.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        initial_layout = {k: v for k, v in loaded.items() if k not in expected}
                except (OSError, ValueError):
                    initial_layout = {}
            existing_report = outdir / capture.REPORT
            if existing_report.is_file():
                try:
                    loaded_cov = json.loads(existing_report.read_text(encoding="utf-8"))
                    if (isinstance(loaded_cov, dict) and loaded_cov.get("format") == 1
                            and loaded_cov.get("fxcss") == __version__
                            and isinstance(loaded_cov.get("views"), dict)
                            and isinstance(loaded_cov.get("browser"), dict)):
                        prior_coverage = loaded_cov
                except (OSError, ValueError):
                    prior_coverage = None
        _LAYOUT_BUFFERS[layout_key] = initial_layout
    interrupted = False
    coverage = {"info": {}, "unsupported": {}, "failed": {}}
    if patterns:
        coverage["wanted"] = frozenset(expected)
    merged_expected = expected
    try:
        # Old generated images cannot mask a failed view on a repeated run.
        # Filtered --views runs only replace the selected views and merge layout.
        if patterns:
            expected_set = set(expected)
            for path in outdir.glob("*.png"):
                if path.stem in expected_set:
                    path.unlink()
            (outdir / capture.REPORT).unlink(missing_ok=True)
        else:
            standard = set(capture.expected_views())
            for path in outdir.glob("*.png"):
                if path.stem in standard or capture.VARIANT.fullmatch(path.stem):
                    path.unlink()
            for name in (capture.LAYOUT, capture.REPORT, "render-info.json"):
                (outdir / name).unlink(missing_ok=True)
        info = _capture_views(session, outdir, modes, variants, toolbar, coverage)
    except KeyboardInterrupt:
        interrupted = True
        raise
    finally:
        try:
            with _LAYOUT_LOCK:
                layout = dict(_LAYOUT_BUFFERS.get(layout_key) or {})
            layout_path = outdir / capture.LAYOUT
            if layout:
                try:
                    layout_path.write_text(
                        json.dumps(layout, indent=1) + "\n", encoding="utf-8")
                except OSError as exc:
                    print(f"  note: could not write {capture.LAYOUT}: {exc}", flush=True)
            else:
                try:
                    layout_path.unlink(missing_ok=True)
                except OSError:
                    pass
            # Merge unselected views from a compatible prior coverage report so
            # refreshing a subset via --views keeps an existing full directory valid.
            merged_unsupported = dict(coverage["unsupported"])
            if patterns and prior_coverage is not None:
                prior_browser = prior_coverage["browser"]
                cur_info = coverage["info"]
                env_keys = ("version", "os", "dpr", "outer")
                if cur_info and all(prior_browser.get(k) == cur_info.get(k) for k in env_keys):
                    expected_set = set(expected)
                    kept_prior = []
                    for name, record in prior_coverage["views"].items():
                        if name in expected_set or not isinstance(record, dict):
                            continue
                        status = record.get("status")
                        if status == "captured" and (outdir / f"{name}.png").is_file():
                            kept_prior.append(name)
                        elif status == "unsupported" and isinstance(record.get("reason"), str):
                            kept_prior.append(name)
                            merged_unsupported[name] = record["reason"]
                    if kept_prior:
                        combined = set(kept_prior) | expected_set
                        ordered = [n for n in all_expected if n in combined]
                        ordered.extend(n for n in kept_prior if n not in ordered)
                        merged_expected = ordered
            capture.write_coverage(outdir, coverage["info"], merged_expected,
                                   merged_unsupported, coverage["failed"],
                                   interrupted=interrupted)
        finally:
            with _LAYOUT_LOCK:
                _LAYOUT_BUFFERS.pop(layout_key, None)
    if coverage["failed"]:
        # Said in full here: the coverage check below only names the views.
        raise CaptureError(capture.failure_summary(coverage["failed"]))
    capture.validate_coverage(outdir, merged_expected)
    return info


def _capture_views(session: Session, outdir: Path, modes=("light", "dark"),
                   variants=None, toolbar=None, coverage=None):
    """Capture the standard set of views. Returns the browser info dict."""
    outdir.mkdir(parents=True, exist_ok=True)
    main_scheme = [f"{mode}-{key}" for mode in modes
                   for key in ("01-window", "02-urlbar", "03-findbar", "04-dialog")]
    main_extras = ("extra-04-audio", "extra-05-muted", "extra-06-containers",
                   "extra-07-many-tabs", "extra-08-private", "extra-09-compact",
                   "extra-10-sidebar-bookmarks", "extra-11-sidebar-history",
                   "extra-13-customize", "extra-16-sidebar-bookmarks-dark",
                   "extra-17-sidebar-history-dark", "extra-18-customize-dark")
    need_main = _want(coverage, *main_scheme, *main_extras)
    if need_main:
        session.setup_window()
    info = session.info()
    coverage["info"] = info
    print(f"  firefox {info['version']} ({info['os']}), dpr={info['dpr']}, "
          f"window={info['outer']}, legacyStylesheets={info['legacyStylesheets']}",
          flush=True)
    if not info["legacyStylesheets"]:
        raise RuntimeError(
            "toolkit.legacyUserProfileCustomizations.stylesheets is false; "
            "userChrome.css would not be applied and this would be a preview "
            "of unthemed Firefox")

    m = session.m
    dark_active = False
    # SETUP_TABS leaves tab index 1 (docs.html) selected with its URL shown.
    # light-02-urlbar clears tab 1's address bar via FOCUS_URLBAR + BLUR_URLBAR,
    # leaving it blank for light-03-findbar, light-04-dialog, and dark-01-window.
    current_tab = 1
    urlbar_cleared = False
    seen_light = False
    for mode in modes:
        want_mode = _want(coverage, f"{mode}-01-window", f"{mode}-02-urlbar",
                          f"{mode}-03-findbar", f"{mode}-04-dialog")
        if not want_mode:
            if mode == "light":
                seen_light = True
            continue
        session.set_dark(mode == "dark")
        dark_active = (mode == "dark")
        if mode == "dark":
            time.sleep(2.0)

        if mode == "dark" and seen_light and not urlbar_cleared and _want(
                coverage, f"{mode}-01-window"):
            m.script(FOCUS_URLBAR, ["firefox css theme"])
            m.script(BLUR_URLBAR)
            time.sleep(0.5)
            urlbar_cleared = True

        if _want(coverage, f"{mode}-01-window"):
            _shot(m, outdir, f"{mode}-01-window", layout=True)

        if _want(coverage, f"{mode}-02-urlbar"):
            m.script(FOCUS_URLBAR, ["firefox css theme"])
            time.sleep(1.0)
            _shot(m, outdir, f"{mode}-02-urlbar", layout=True)
            m.script(BLUR_URLBAR)
            time.sleep(0.8)
            if mode == "light":
                urlbar_cleared = True

        if mode == "light" and not urlbar_cleared and _want(
                coverage, f"{mode}-03-findbar", f"{mode}-04-dialog"):
            m.script(FOCUS_URLBAR, ["firefox css theme"])
            m.script(BLUR_URLBAR)
            time.sleep(0.5)
            urlbar_cleared = True

        target_tab = 1 if mode == "light" else 2
        if _want(coverage, f"{mode}-03-findbar", f"{mode}-04-dialog") and (
                current_tab != target_tab or coverage.get("wanted") is None):
            # Find bars belong to a tab, and one that has already been used keeps
            # state from that use. Light mode runs on tab 1 and dark on tab 2;
            # dialogs open on the same tab even when the findbar shot is skipped.
            m.script(SELECT_TAB, [target_tab])
            time.sleep(1.0)
            current_tab = target_tab

        if _want(coverage, f"{mode}-03-findbar"):
            m.script(OPEN_FINDBAR)
            time.sleep(1.2)
            m.script(RESET_FINDBAR)
            time.sleep(0.8)
            _shot(m, outdir, f"{mode}-03-findbar", before=RESET_FINDBAR, layout=True)
            m.script(CLOSE_FINDBAR)
            time.sleep(0.6)

        if _want(coverage, f"{mode}-04-dialog"):
            # The dialog draws itself, so note the window's layout before it opens.
            _record_layout(m, outdir, f"{mode}-04-dialog")
            # The window-modal prompt is a per-scheme view like the three above:
            # its body is painted by its own document, and dark is where themes
            # break it (see DIALOG_VIEW). Captured through its handoff file, not
            # _shot -- no Marionette command may run while the dialog is up.
            unsupported = _dialog_shot(session, outdir, f"{mode}-04-dialog")
            if unsupported:
                name = f"{mode}-04-dialog"
                coverage["unsupported"][name] = unsupported
                print(f"  unsupported {name}: {unsupported}", flush=True)
        if mode == "light":
            seen_light = True

    # Extra chrome states, captured once rather than per colour scheme: each is
    # about a distinct piece of UI appearing, not about light versus dark.
    if _want(coverage, *main_extras):
        if dark_active or coverage.get("wanted") is None:
            session.set_dark(False)
            time.sleep(1.5)

    # Audio tab, container tabs, and the overflowing tab strip remain open for
    # subsequent main-window views (containers, many-tabs, compact, sidebars,
    # customize), so establish those tabs whenever any dependent view is
    # selected to keep filtered captures pixel-identical to full runs.
    later_main = ("extra-07-many-tabs", "extra-09-compact",
                  "extra-10-sidebar-bookmarks", "extra-11-sidebar-history",
                  "extra-13-customize", "extra-16-sidebar-bookmarks-dark",
                  "extra-17-sidebar-history-dark", "extra-18-customize-dark")
    want_audio_views = _want(coverage, "extra-04-audio", "extra-05-muted")
    if want_audio_views or _want(coverage, "extra-06-containers", *later_main):
        # Set the same attributes Firefox uses for playing/muted tabs. This is a
        # CSS state fixture: OS audio devices are absent on many CI machines, and
        # playback failure must not turn an audio screenshot into an ordinary tab.
        m.script(OPEN_AUDIO_TAB, [session.urls["audio.html"]])
        time.sleep(2.0)
        if want_audio_views:
            _capture_audio_views(m, outdir, wanted=coverage.get("wanted"))
            info["audioIndicators"] = "controlled playing and muted tab attributes"
        else:
            m.script(SET_AUDIO_STATE, [None])

    if _want(coverage, "extra-06-containers", *later_main):
        # Container tabs: each carries an identity colour along the tab and an
        # identity label in the address bar, both of which themes style and neither
        # of which appears in an ordinary window.
        containers = m.script(CONTAINER_TABS, [session.urls["docs.html"]])
        time.sleep(3.0)
        if _want(coverage, "extra-06-containers"):
            if containers:
                _shot(m, outdir, "extra-06-containers", layout=True)
            else:
                print("  note: no container identities available; skipping that view", flush=True)

    if _want(coverage, *later_main):
        # Enough tabs to overflow the strip, which brings out the scroll controls
        # and the shrunken tab layout.
        m.script(MANY_TABS, [session.urls["docs.html"], 18])
        time.sleep(3.0)
        if _want(coverage, "extra-07-many-tabs"):
            _shot(m, outdir, "extra-07-many-tabs", before=PIN_TABSTRIP, layout=True)

    # A private window is a separate window with its own styling; plenty of
    # themes style it and never look at it again.
    if _want(coverage, "extra-08-private"):
        _capture_private_view(session, outdir, coverage)

    # Density, direction, the sidebar and customize mode are in-window states
    # of the same browser, captured once each. Every one restores what it
    # changed so the next view starts from the same place.
    if _want(coverage, "extra-09-compact"):
        m.script(SET_DENSITY, [1])
        time.sleep(1.5)
        _shot(m, outdir, "extra-09-compact", before=PIN_TABSTRIP, layout=True)
        m.script(SET_DENSITY, [0])
        time.sleep(1.0)

    if _want(coverage, "extra-10-sidebar-bookmarks", "extra-11-sidebar-history"):
        for panel, name in (("viewBookmarksSidebar", "extra-10-sidebar-bookmarks"),
                            ("viewHistorySidebar", "extra-11-sidebar-history")):
            if not _want(coverage, name):
                continue
            if _open_sidebar_panel(m, panel):
                _shot(m, outdir, name, before=PIN_TABSTRIP, layout=True)
            else:
                print(f"  note: {panel} unavailable here; skipping that view",
                      flush=True)
        m.script(HIDE_SIDEBAR)
        time.sleep(1.0)

    # Dark-mode sidebars run before Customize mode so EXIT_CUSTOMIZE cannot
    # disturb #urlbar's textoverflow fade state on the active container tab.
    if _want(coverage, "extra-16-sidebar-bookmarks-dark", "extra-17-sidebar-history-dark"):
        session.set_dark(True)
        time.sleep(2.0)
        for panel, name in (("viewBookmarksSidebar", "extra-16-sidebar-bookmarks-dark"),
                            ("viewHistorySidebar", "extra-17-sidebar-history-dark")):
            if not _want(coverage, name):
                continue
            if _open_sidebar_panel(m, panel):
                _shot(m, outdir, name, before=PIN_TABSTRIP, layout=True)
            else:
                print(f"  note: {panel} unavailable here; skipping that view",
                      flush=True)
        m.script(HIDE_SIDEBAR)
        time.sleep(1.0)
        session.set_dark(False)
        if _want(coverage, "extra-13-customize"):
            time.sleep(1.5)

    # Current Firefox ignores intl.uidirection entirely -- the pref reaches the
    # profile and the chrome stays LTR (measured, not assumed). The supported
    # lever is pseudo-localisation: intl.l10n.pseudo="bidi" builds the chrome
    # right-to-left, applied at startup in a short dedicated session. Labels
    # come out in Firefox's fake-bidi lettering by design; the point of the
    # view is the mirrored layout, not the strings.
    if _want(coverage, "extra-12-rtl"):
        with session.capture_session(extra_prefs='user_pref("intl.l10n.pseudo", "bidi");\n') as rtl:
            rtl.setup_window()
            if rtl.m.script(GET_DIRECTION) == "rtl":
                _shot(rtl.m, outdir, "extra-12-rtl", before=SYNC_TAB_LABEL_OVERFLOW, layout=True)
            else:
                print("  note: chrome did not come up RTL; skipping that view", flush=True)

    if _want(coverage, "extra-13-customize"):
        if m.script(ENTER_CUSTOMIZE):
            time.sleep(2.5)
            _shot(m, outdir, "extra-13-customize", before=PIN_TABSTRIP, layout=True)
            m.script(EXIT_CUSTOMIZE)
            time.sleep(2.0)
        else:
            print("  note: customize mode unavailable; skipping that view", flush=True)

    if _want(coverage, "extra-18-customize-dark"):
        session.set_dark(True)
        time.sleep(2.0)
        if m.script(ENTER_CUSTOMIZE):
            time.sleep(2.5)
            _shot(m, outdir, "extra-18-customize-dark", before=PIN_TABSTRIP, layout=True)
            m.script(EXIT_CUSTOMIZE)
            time.sleep(2.0)
        else:
            print("  note: customize mode unavailable; skipping that view", flush=True)
        session.set_dark(False)

    # Vertical tabs and a customised toolbar both leave the window changed in
    # ways that do not undo, so each gets its own short Session rather than
    # contaminating everything captured after it. Turning vertical tabs back off
    # restores the tab strip's geometry but leaves the launcher rail behind, and
    # CustomizableUI.reset() does not restore a nav bar that has overflowed --
    # measured at 1.0% of pixels on Firefox 153 and 2.8% on ESR 140, with the
    # placements reading as default the whole time.
    if _want(coverage, "extra-14-vertical-tabs", "extra-19-vertical-tabs-dark"):
        with session.capture_session() as vt:
            vt.setup_window()
            vt.m.script(ENABLE_VERTICAL_TABS)
            time.sleep(2.5)
            state = vt.m.script(VERTICAL_TABS_STATE) or {}
            # Not "taller than wide": at this window size ESR's strip is 242x227,
            # so that test would skip a view that is working perfectly. The
            # relocation into #vertical-tabs is the real signal, and a non-zero
            # width rules out the hidden-sidebar state, which keeps orient=vertical
            # while rendering no strip at all.
            if (state.get("orient") == "vertical"
                    and state.get("parent") == "vertical-tabs"
                    and state.get("width")):
                if _want(coverage, "extra-14-vertical-tabs"):
                    _shot(vt.m, outdir, "extra-14-vertical-tabs", layout=True)
                if _want(coverage, "extra-19-vertical-tabs-dark"):
                    vt.set_dark(True)
                    time.sleep(2.0)
                    _shot(vt.m, outdir, "extra-19-vertical-tabs-dark", layout=True)
            else:
                version = re.match(r"\d+", str(info.get("version", "")))
                noted = False
                for vt_name in ("extra-14-vertical-tabs", "extra-19-vertical-tabs-dark"):
                    if not _want(coverage, vt_name):
                        continue
                    if version and int(version[0]) < 133:
                        coverage["unsupported"][vt_name] = "Firefox before 133"
                        print(f"  unsupported {vt_name}: Firefox before 133", flush=True)
                    elif not noted:
                        print("  note: vertical tabs unavailable on this Firefox "
                              "(needs 133+); skipping that view", flush=True)
                        noted = True

    if _want(coverage, "extra-15-toolbar"):
        with session.capture_session() as tb:
            tb.setup_window()
            result = tb.m.script(APPLY_TOOLBAR, [toolbar or default_toolbar_ops()])
            if result and result.get("applied"):
                if result.get("unknown"):
                    print(f"  note: no such toolbar widget: "
                          f"{', '.join(result['unknown'])}", flush=True)
                if result.get("overflowing"):
                    print("  note: the nav bar overflowed, so some widgets are "
                          "behind the chevron rather than visible", flush=True)
                time.sleep(2.0)
                _shot(tb.m, outdir, "extra-15-toolbar", before=PIN_TABSTRIP, layout=True)
            else:
                print("  note: could not rearrange the toolbar; skipping that view",
                      flush=True)

    surface_views = [f"{mode}-{key}" for mode in modes
                     for key in ("05-toolbar-hover", "06-search-engine", "07-search-menu",
                                 "08-app-menu", "09-extensions-panel", "10-account-panel",
                                 "11-settings", "14-addons")]
    if _want(coverage, *surface_views):
        with session.capture_session() as sf:
            sf.setup_window()
            _capture_surface_views(sf, outdir, modes, coverage)

    # After the surface views on purpose. Their panels are photographed from
    # the screen and close when Firefox loses focus, so nothing that moves
    # focus about runs ahead of them.
    if _want(coverage, *(f"{mode}-12-unfocused" for mode in modes)):
        with session.capture_session() as uf:
            uf.setup_window()
            _capture_unfocused_views(uf, outdir, modes, coverage)

    # Last of the sessions that need the window focused, for the same reason.
    if _want(coverage, *(f"{mode}-13-urlbar-results" for mode in modes)):
        with session.capture_session(extra_prefs=URLBAR_RESULTS_PREFS) as ur:
            ur.setup_window()
            _capture_urlbar_results_views(ur, outdir, modes, coverage)

    # Optional stylesheets, one capture per variant. Loaded live as a user
    # sheet by file URI -- relative url()s inside the sheet keep resolving --
    # then removed, so variants never contaminate each other.
    #
    # In its own session, like the other contaminating states above: by this
    # point the shared window is 18 tabs deep with a container tab selected,
    # and every variant capture inherited that. Measured on a real run, a
    # variant image sat 0.63% from the many-tabs view and 3.69% from a clean
    # window -- so what a reader saw was mostly Firefox's overflowed strip and
    # a container identity stripe, with the stylesheet's effect somewhere
    # underneath. These captures are the ones a theme's README shows off, so
    # they get a clean window.
    selected_variants = [(slug, sheets) for slug, sheets in sorted((variants or {}).items())
                         if _want(coverage, "variant-" + slug)]
    if selected_variants:
        active_sheets = {Path(p).resolve() for p in getattr(session, "theme_sheets", ())}
        with session.capture_session() as vr:
            vr.setup_window()
            for slug, sheets in selected_variants:
                # A value may be one sheet or several: a combo loads them
                # together, the way a user stacking install options would.
                # Skip any sheet already enabled in the session via --with so
                # it is not applied a second time at the end of the cascade.
                loaded_any = False
                for sheet in ([sheets] if isinstance(sheets, Path) else sheets):
                    resolved = sheet.resolve()
                    if resolved not in active_sheets:
                        vr.m.script(LOAD_VARIANT_SHEET, [resolved.as_uri()])
                        loaded_any = True
                if loaded_any:
                    time.sleep(1.5)
                _shot(vr.m, outdir, "variant-" + slug, layout=True)
                if loaded_any:
                    vr.m.script(UNLOAD_VARIANT_SHEETS)
                    time.sleep(0.8)

    (outdir / "render-info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def _capture_png(m, attempts=4, delay=1.5, element=None):
    """Take a screenshot, tolerating transient capture failures.

    Windows runners occasionally fail a single WebDriver:TakeScreenshot with
    "Unable to capture screenshot" from the canvas layer and then succeed
    immediately afterwards. A screenshot is idempotent, so a short bounded
    retry is strictly better than aborting a multi-minute capture run. A
    browser that is genuinely gone still raises, after the last attempt.
    """
    last = None
    for attempt in range(attempts):
        try:
            return m.screenshot(element) if element is not None else m.screenshot()
        except MarionetteError as exc:
            last = exc
            if attempt < attempts - 1:
                print(f"  note: screenshot attempt {attempt + 1} failed "
                      f"({str(exc)[:80]}); retrying", flush=True)
                time.sleep(delay)
    raise last


LAYOUT_STATE = """
const [landmarks] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const boxes = [];
for (const [category, selector, over] of landmarks) {
  for (const el of win.document.querySelectorAll(selector)) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && (!el.checkVisibility || el.checkVisibility())) {
      boxes.push([category, r.x, r.y, r.width, r.height].concat(over ? ["over"] : []));
    }
  }
}
return {width: win.innerWidth, height: win.innerHeight, boxes};
"""


def _record_layout(m, outdir: Path, name: str):
    """Note where each landmark was in a full-window capture (see capture.LAYOUT)."""
    from . import capture
    try:
        state = m.script(LAYOUT_STATE, [[
            [category, selector, selector in capture.LAYOUT_OVERLAYS]
            for category, selector in capture.LAYOUT_LANDMARKS]])
    except MarionetteError as exc:
        print(f"  note: could not record the layout of {name}: {str(exc)[:80]}", flush=True)
        return
    key = Path(outdir).resolve()
    with _LAYOUT_LOCK:
        buf = _LAYOUT_BUFFERS.get(key)
        if buf is not None:
            buf[name] = state
            return
    path = Path(outdir) / capture.LAYOUT
    try:
        layout = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        layout = {}
    layout[name] = state
    path.write_text(json.dumps(layout, indent=1) + "\n", encoding="utf-8")


def _shot(m, outdir: Path, name: str, tries=8, delay=0.5, before=None, element=None,
          layout=False, keep=None):
    """Capture once the window has stopped changing.

    Some UI state arrives asynchronously -- the find bar recolours its field
    once a search reports back, for instance -- so a fixed sleep races it and
    the same theme can render two different screenshots. Waiting for two
    consecutive identical captures removes that whole class of flake without
    having to know which widget is late.

    Compares encoded PNG bytes rather than pixels so this stays dependency-free.

    `before` is a chrome script re-run ahead of every capture attempt, for state
    a widget may set again asynchronously after being cleared once. Two
    consecutive identical captures then mean it stayed cleared, rather than
    merely having been cleared at some earlier point.

    `element` crops the capture to that element; `layout` records where the
    window's landmarks were for a full-window view.

    `keep` is a chrome script asked once the capture has settled whether the
    state it was for still holds. Unless it returns true nothing is written and
    the result is False, so the caller can set the state up and capture again.
    """
    if before:
        m.script(before)
    previous = _capture_png(m, element=element)
    png = previous
    for attempt in range(tries):
        time.sleep(delay)
        if before:
            m.script(before)
        png = _capture_png(m, element=element)
        if png == previous:
            break
        previous = png
    else:
        print(f"  warning: {name} never settled after {tries} attempts; "
              f"this view may compare as changed when nothing did", flush=True)

    if len(png) < 2000:
        raise RuntimeError(f"screenshot {name} is implausibly small ({len(png)} bytes)")
    if keep and m.script(keep) is not True:
        return False
    (outdir / f"{name}.png").write_bytes(png)
    if layout:
        _record_layout(m, outdir, name)
    print(f"  captured {name}.png ({len(png) // 1024} KB)", flush=True)
    return True


# Exactly the areas CustomizableUI registers, measured on both builds. Naming a
# real-but-unregistered area (toolbar-menubar, say) throws "Unknown
# customization area" deep inside Firefox; catching it here says so in English.
TOOLBAR_AREAS = ("nav-bar", "TabsToolbar", "PersonalToolbar", "vertical-tabs",
                 "unified-extensions-area", "widget-overflow-fixed-list")

# What the toolbar view arranges when nobody says otherwise. Moving
# new-tab-button into the nav bar is not an arbitrary choice: it is the
# rearrangement WhiteSur's own README asks users to make by hand, and themes
# that document such a setup have no other way to test it. Kept deliberately
# small -- a longer list overflows the nav bar at this window width, which hides
# the very widgets the view exists to show.
DEFAULT_TOOLBAR = ("new-tab-button>nav-bar, home-button>nav-bar, "
                   "bookmarks-menu-button>nav-bar, history-panelmenu>nav-bar, "
                   "preferences-button>nav-bar")


def parse_toolbar_spec(spec):
    """Turn "widget>area@position, -widget" into CustomizableUI operations.

    'widget>area' moves a widget into an area, optionally at '@position';
    '-widget' removes one. Order is preserved, because position indices are
    resolved against the arrangement as it stands when each step runs.
    """
    ops = []
    for raw in (spec or "").split(","):
        item = raw.strip()
        if not item:
            continue
        if item.startswith("-"):
            widget = item[1:].strip()
            if not widget:
                raise ValueError("'-' with no widget after it")
            ops.append({"op": "remove", "widget": widget,
                        "area": None, "position": None})
            continue
        if ">" not in item:
            raise ValueError(
                f"{item!r} is not a toolbar move: write 'widget>area', "
                f"e.g. 'new-tab-button>nav-bar', or '-widget' to remove one")
        widget, _, target = (part.strip() for part in item.partition(">"))
        area, _, position = (part.strip() for part in target.partition("@"))
        if not widget:
            raise ValueError(f"{item!r} has no widget before the '>'")
        if area not in TOOLBAR_AREAS:
            raise ValueError(
                f"{area!r} is not a toolbar area. Known areas: "
                f"{', '.join(TOOLBAR_AREAS)}")
        if position:
            try:
                position = int(position)
            except ValueError:
                raise ValueError(f"{position!r} is not a position number "
                                 f"in {item!r}") from None
        ops.append({"op": "move", "widget": widget, "area": area,
                    "position": position if position != "" else None})
    return ops


def default_toolbar_ops():
    return parse_toolbar_spec(DEFAULT_TOOLBAR)


def layer_stylesheets(user_chrome: Path, urls):
    """Load the base sheet, then optional sheets, through an import-only entry.

    Appending @import after style rules or @namespace makes it invalid.
    Prepending it would reverse the intended cascade. Keep the original in
    the same directory so its relative imports and image URLs still resolve,
    and give each stylesheet its own namespace and charset scope.
    """
    if not urls:
        return
    stem, suffix = user_chrome.stem, user_chrome.suffix or ".css"
    base = user_chrome.with_name(f"fxcss-base-{stem}{suffix}")
    counter = 2
    while base.exists() or base.is_symlink():
        base = user_chrome.with_name(f"fxcss-base-{stem}-{counter}{suffix}")
        counter += 1
    user_chrome.rename(base)
    lines = ["/* Base theme, then optional sheets layered on by fxcss. */",
             f'@import "{base.name}";']
    lines.extend(f"@import {json.dumps(url, ensure_ascii=False)};" for url in urls)
    user_chrome.write_text("\n".join(lines) + "\n", encoding="utf-8")


def find_variant_sheets(theme: Path):
    """Optional stylesheets a theme ships for users to layer on.

    Looks in the same folders `fxcss try --with` does. Keys are slugs safe for
    a filename, so a capture can be named after its variant.

    Slugs fold case and punctuation, so two sheets can arrive at the same one.
    Letting the later file silently replace the earlier would capture, list and
    complete only one of them. Sheets in different folders are told apart by
    folder (`custom-tabs` and `optional-tabs`) -- a stable name, since it only
    depends on the two files themselves. Sheets in one folder that differ only
    in case or punctuation have nothing to tell them apart, and are an error
    that names both files. Adding optional/tabs.css beside custom/tabs.css
    renames the existing `tabs` slug to `custom-tabs`; update explicit variant
    selections and review and refresh baselines for the renamed captures.
    """
    from . import inventory
    by_slug = {}
    # The same option inventory install and upgrade use: option folders
    # beside chrome/ and inside it, minus sheets an entry already imports.
    for option in inventory.options(theme):
        css = option["path"]
        folder = f"chrome-{option['folder']}" if option["inside_chrome"] else option["folder"]
        slug = re.sub(r"[^a-z0-9-]+", "-", css.stem.lower()).strip("-")
        if slug:
            by_slug.setdefault(slug, []).append((folder, css))

    def clash(name, first, second):
        first, second = (p.relative_to(theme).as_posix() for p in (first, second))
        return ValueError(
            f"optional stylesheets {first} and {second} would both be called "
            f"`{name}`; rename one so --variants can tell them apart")

    sheets = {}
    for slug, entries in by_slug.items():
        per_folder = Counter(folder for folder, _ in entries)
        if len(entries) > 1 and max(per_folder.values()) > 1:
            same = [css for folder, css in entries if per_folder[folder] > 1]
            raise clash(slug, same[0], same[1])
        for folder, css in entries:
            name = slug if len(entries) == 1 else f"{folder}-{slug}"
            if name in sheets:
                raise clash(name, sheets[name], css)
            sheets[name] = css
    return sheets


def parse_variant_spec(spec, available):
    """Turn a --variants value into {slug: [sheet, ...]}.

    Commas separate captures; a plus combines sheets within one capture, the
    way a user stacking install options would run them:

        all                     every optional sheet, one capture each
        a,b                     two captures
        a+b,c                   a and b together, then c alone

    Raises ValueError naming anything unknown, listing what exists.
    """
    if not spec:
        return {}
    spec = spec.strip()
    if spec.lower() == "all":
        return {slug: [path] for slug, path in available.items()}
    chosen = {}
    unknown = []
    for part in (p.strip().lower() for p in spec.split(",") if p.strip()):
        names = [n.strip() for n in part.split("+") if n.strip()]
        missing = [n for n in names if n not in available]
        if missing:
            unknown += missing
            continue
        chosen["+".join(names)] = [available[n] for n in names]
    if unknown:
        raise ValueError(
            "no optional stylesheet named " + ", ".join(sorted(set(unknown)))
            + "; available: " + (", ".join(sorted(available)) or "none"))
    return chosen


# Order matters twice over: it is the menu order, and the first entry is the
# default when nothing is chosen. Gecko forks are included because userChrome
# themes are as popular there as in Firefox proper, and they speak Marionette.
CHANNEL_ORDER = ("stable", "beta", "developer", "nightly", "esr",
                 "librewolf", "floorp", "waterfox", "zen")

CHANNEL_ALIASES = {"dev": "developer", "developer-edition": "developer",
                   "release": "stable", "firefox": "stable"}


def _label_for(name):
    """Which build a file or app name looks like, or None."""
    n = name.lower()
    # A channel word alone (for example T3 Code (Beta)) is not evidence of
    # Firefox. Bound fork names too: "Citizen" is not Zen.
    for fork in CHANNEL_ORDER[5:]:
        if re.search(r"(?<![a-z0-9])" + fork + r"(?![a-z0-9])", n):
            return fork
    if not re.search(r"(?<![a-z0-9])firefox(?:esr)?(?![a-z0-9])", n):
        return None
    for label in CHANNEL_ORDER[1:5]:
        if label in n:
            return label
    return "stable"


def _mac_binary(app: Path):
    macos_dir = app / "Contents" / "MacOS"
    if not macos_dir.is_dir():
        return None
    for name in ("firefox", "librewolf", "floorp", "waterfox", "zen"):
        candidate = macos_dir / name
        if candidate.is_file():
            return candidate
    return None


def discover_firefoxes(extra_roots=None):
    """Every Gecko build installed in the usual places.

    Returns [{"label", "path"}] in CHANNEL_ORDER, one entry per label, first
    found wins. FXCSS_FIREFOX_ROOTS (os.pathsep-separated directories) extends
    the search, for builds kept somewhere unusual.
    """
    roots = list(extra_roots or [])
    env_roots = os.environ.get("FXCSS_FIREFOX_ROOTS", "")
    roots += [Path(r) for r in env_roots.split(os.pathsep) if r]

    found = {}

    def record(label, binary):
        if label and binary and label not in found:
            found[label] = str(Path(binary).resolve())

    if sys.platform == "darwin" or extra_roots or env_roots:
        for root in roots + [Path("/Applications"), Path.home() / "Applications"]:
            if not Path(root).is_dir():
                continue
            for app in sorted(Path(root).glob("*.app")):
                record(_label_for(app.stem), _mac_binary(app))

    if sys.platform == "win32":
        program_dirs = [Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")]
        names = {"Mozilla Firefox": "stable", "Firefox Nightly": "nightly",
                 "Firefox Developer Edition": "developer", "Firefox Beta": "beta",
                 "Mozilla Firefox ESR": "esr", "LibreWolf": "librewolf",
                 "Ablaze Floorp": "floorp", "Waterfox": "waterfox",
                 "Zen Browser": "zen"}
        for base in program_dirs + [Path(r) for r in roots]:
            for folder, label in names.items():
                for exe_name in ("firefox.exe", "librewolf.exe", "floorp.exe",
                                 "waterfox.exe", "zen.exe"):
                    exe = Path(base) / folder / exe_name
                    if exe.is_file():
                        record(label, exe)

    if sys.platform.startswith("linux"):
        which_names = {"firefox": "stable", "firefox-esr": "esr",
                       "firefox-beta": "beta", "firefox-nightly": "nightly",
                       "firefox-developer-edition": "developer",
                       "librewolf": "librewolf", "floorp": "floorp",
                       "waterfox": "waterfox", "zen-browser": "zen"}
        for name, label in which_names.items():
            binary = shutil.which(name)
            if binary:
                record(label, binary)
        for opt in sorted(Path("/opt").glob("firefox*")) if Path("/opt").is_dir() else []:
            binary = opt / "firefox"
            if binary.is_file():
                record(_label_for(opt.name) or "stable", binary)

    return [{"label": label, "path": found[label]}
            for label in CHANNEL_ORDER if label in found]


def application_ini(binary):
    """The [App] section of a build's application.ini, or None if unreadable."""
    binary = Path(binary)
    for ini in (binary.parent / "application.ini",
                binary.parent.parent / "Resources" / "application.ini"):
        if ini.is_file():
            config = configparser.ConfigParser(interpolation=None)
            try:
                config.read(ini, encoding="utf-8")
            except configparser.Error:
                return None
            return dict(config["App"]) if config.has_section("App") else {}
    return None


def build_identity(binary):
    """A build's (product name, version), never by running it: name may be a fork's."""
    app = application_ini(binary) or {}
    return app.get("name") or "Firefox", app.get("version")


def firefox_version(binary):
    """The build's version string, or None if it will not say."""
    try:
        out = subprocess.run([str(binary), "--version"], capture_output=True,
                             text=True, timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out.split("Firefox")[-1].strip() or out or None


def find_firefox(explicit=None):
    """Resolve a Firefox: a path, a channel name, or the best install found.

    `explicit` may be a filesystem path, or a channel/fork name -- stable,
    beta, developer (or dev), nightly, esr, librewolf, floorp, waterfox, zen --
    resolved against the builds installed on this machine. Always returns an
    absolute path: Firefox resolves its own application directory from argv[0],
    and a relative path surfaces much later as a Marionette connection timeout.
    """
    if explicit:
        looks_like_path = (os.sep in explicit or explicit.startswith("~")
                           or Path(explicit).exists())
        if looks_like_path:
            return str(Path(explicit).expanduser().resolve())
        wanted = CHANNEL_ALIASES.get(explicit.lower(), explicit.lower())
        builds = discover_firefoxes()
        for build in builds:
            if build["label"] == wanted:
                return build["path"]
        installed = ", ".join(b["label"] for b in builds) or "none found"
        raise SystemExit(
            f"No {explicit!r} build installed (installed: {installed}). "
            f"Pass a path instead, or set FXCSS_FIREFOX_ROOTS if it lives "
            f"somewhere unusual.")

    env = os.environ.get("FIREFOX_BIN")
    if env:
        return str(Path(env).expanduser().resolve())

    builds = discover_firefoxes()
    if builds:
        return builds[0]["path"]
    found = shutil.which("firefox")
    if found:
        return found
    raise SystemExit(
        "Could not find Firefox. Pass --firefox /path/to/firefox or set FIREFOX_BIN.")


def slugify_url(url):
    """A short, filesystem-safe name for a URL."""
    trimmed = re.sub(r"^https?://(www\.)?", "", url)
    trimmed = re.sub(r"[?#].*$", "", trimmed).strip("/")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", trimmed).strip("-").lower()
    return (slug or "page")[:48]


def live_capture_names(urls):
    """Pair each requested URL with a distinct, deterministic capture name.

    slugify_url drops the scheme, `www.`, query and fragment and truncates long
    paths, so two different URLs can share a slug -- and the second capture
    would silently overwrite the first. A URL whose slug nobody else has keeps
    it, so existing names do not move. Clashing URLs are numbered in request
    order, skipping any name another URL already holds outright. The same
    `--url` list therefore always yields the same names.
    """
    urls = list(urls)
    slugs = [slugify_url(url) for url in urls]
    shared = {slug for slug, count in Counter(slugs).items() if count > 1}
    taken = set(slugs)
    ordinal = Counter()
    named = []
    for url, slug in zip(urls, slugs):
        name = slug
        if slug in shared:
            ordinal[slug] += 1
            if ordinal[slug] > 1:
                suffix = ordinal[slug]
                while f"{slug}-{suffix}" in taken:
                    suffix += 1
                name = f"{slug}-{suffix}"
        taken.add(name)
        named.append((url, name))
    return named


def capture_live(session, outdir: Path, urls, modes=("light", "dark"), settle=6.0):
    """Screenshot the theme against real websites.

    Written into a `live/` subdirectory, which is deliberate: `compare` only
    looks at PNGs at the top level, so these never take part in the pass/fail
    comparison. They cannot -- someone else's page can change its content, its
    title or its favicon between two runs, and a theme pull request would get
    blamed for it. These are for looking at, not for diffing.
    """
    live_dir = Path(outdir) / "live"
    live_dir.mkdir(parents=True, exist_ok=True)
    m = session.m
    session.setup_window()

    captured = []
    for url, slug in live_capture_names(urls):
        m.script(NAVIGATE, [url])

        # Wait for the tab to stop reporting itself busy, then let the page
        # settle. _shot additionally waits for two identical frames, which
        # covers late-loading images without needing to understand the page.
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            time.sleep(1.0)
            if not m.script(PAGE_TITLE).get("busy"):
                break
        time.sleep(settle)

        info = m.script(PAGE_TITLE)
        print(f"  {url}\n    loaded: {info['title'][:64]!r}", flush=True)
        for mode in modes:
            session.set_dark(mode == "dark")
            time.sleep(2.0)
            _shot(m, live_dir, f"{slug}-{mode}")
            captured.append(live_dir / f"{slug}-{mode}.png")
        session.set_dark(False)
        time.sleep(1.0)
    return captured
