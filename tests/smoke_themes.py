"""Render representative theme layouts in a real Firefox with temporary profiles."""
import tempfile
import time
from pathlib import Path
from fxcss import core, install
from tests.theme_fixtures import EXPECTED_LAYOUTS, SHIPPED_CUSTOM_CHROME, write_themes

CHROME_PROPERTY = '''
    const win = Services.wm.getMostRecentWindow("navigator:browser");
    return win.getComputedStyle(win.document.documentElement)
        .getPropertyValue(arguments[0]).trim();
'''


def chrome_property(session, name):
    return session.m.script(CHROME_PROPERTY, [name])


def wait_for_property(session, name, expected, attempts=40):
    """Poll a computed custom property on the chrome root until it matches."""
    for _ in range(attempts):
        actual = chrome_property(session, name)
        if actual == expected:
            break
        time.sleep(0.25)
    return actual


# What the History sidebar shows, in either of Firefox's two panels: the cards
# of the current sidebar, or the top-level rows of the older Places tree.
HISTORY_GROUPS = '''
    const win = Services.wm.getMostRecentWindow("navigator:browser");
    const doc = win.document.getElementById("sidebar").contentDocument;
    const page = doc && doc.querySelector("sidebar-history");
    if (page) {
      const lists = [...page.shadowRoot.querySelectorAll("sidebar-tab-list")];
      return {
        grouping: page.controller.sortOption,
        rows: lists.reduce((count, list) =>
          count + list.shadowRoot.querySelectorAll("sidebar-tab-row").length, 0),
        groups: [...page.shadowRoot.querySelectorAll("moz-card")].map(card => ({
          heading: card.heading,
          args: card.getAttribute("data-l10n-args"),
        })),
      };
    }
    const tree = doc && doc.getElementById("historyTree");
    if (!tree || !tree.view) { return null; }
    const shown = {grouping: "tree", rows: 0, groups: []};
    for (let i = 0; i < tree.view.rowCount; i++) {
      if (tree.view.getLevel(i) > 0) { shown.rows++; continue; }
      shown.groups.push({
        heading: tree.view.getCellText(i, tree.columns[0]), args: null});
    }
    return shown;
'''


def check_history_sidebar_carries_no_date(theme, firefox):
    """The History sidebar must be captured the same on any day.

    Firefox groups that panel by day and prints the day in each heading, so a
    stored capture compared as changed on every later day. Asserted on what the
    panel shows rather than on the clock: no heading may be built from a date
    or hold a digit, and the visits must still be listed under one.
    """
    with core.Session(theme, firefox) as session:
        session.setup_window()
        assert core._open_sidebar_panel(session.m, "viewHistorySidebar"), \
            "the History sidebar did not open"
        shown = session.m.script(HISTORY_GROUPS)
        assert shown and shown["groups"] and shown["rows"], shown
        assert shown["grouping"] in ("site", "tree"), shown
        for group in shown["groups"]:
            assert group["args"] is None, shown
            assert group["heading"], shown
            assert not any(ch.isdigit() for ch in group["heading"]), shown


def check_installed(theme, expected, profile, firefox):
    sheets = sorted((theme / "optional").glob("*.css"))
    install.install_theme(theme, profile, "local-fixture", sheets=sheets)
    with core.Session(profile, firefox) as session:
        session.setup_window()
        actual = wait_for_property(session, "--fxcss-layout", expected)
        assert actual == expected, (theme.name, actual, expected)
        if expected == "nested":
            palette = chrome_property(session, "--fxcss-palette")
            assert palette == "loaded", palette
        if expected == "content":
            session.m.set_context("content")
            try:
                content = session.m.script('return window.getComputedStyle(document.documentElement).getPropertyValue("--fxcss-content").trim();')
                assert content == "loaded", content
            finally:
                session.m.set_context("chrome")
        if expected == "custom":
            shipped = chrome_property(session, "--fxcss-custom-chrome")
            assert shipped == "shipped", (theme.name, shipped)
    install.uninstall_theme(profile)
    assert not (profile / "chrome").exists(), profile
    assert not (profile / "user.js").exists(), profile


def check_custom_chrome_preview(theme, firefox):
    """A theme's own customChrome.css must survive `try` previews and live reloads.

    build_profile and reload_theme both copy chrome/ and write a placeholder
    customChrome.css for themes that only @import it. A theme that ships the
    file used to have its rules overwritten by that placeholder, so the preview
    showed a theme missing part of itself.
    """
    with core.Session(theme, firefox) as session:
        session.setup_window()
        copied = (session.profile / "chrome" / "customChrome.css").read_text(encoding="utf-8")
        assert copied == SHIPPED_CUSTOM_CHROME, copied
        shipped = wait_for_property(session, "--fxcss-custom-chrome", "shipped")
        assert shipped == "shipped", shipped
    # watch mode leaves the profile's userChrome.css empty and loads each copy
    # of chrome/ as a live sheet, so a reload is where an overwrite would show.
    with core.Session(theme, firefox, empty_user_chrome=True) as session:
        session.setup_window()
        session.reload_theme()
        shipped = wait_for_property(session, "--fxcss-custom-chrome", "shipped")
        assert shipped == "shipped", shipped
        (theme / "chrome" / "customChrome.css").write_text(
            ':root { --fxcss-custom-chrome: reloaded; }\n', encoding="utf-8")
        session.reload_theme()
        reloaded = wait_for_property(session, "--fxcss-custom-chrome", "reloaded")
        assert reloaded == "reloaded", reloaded


def main():
    firefox = core.find_firefox()
    with tempfile.TemporaryDirectory(prefix="fxcss-layout-smoke-") as td:
        root = Path(td)
        themes = write_themes(root)
        assert [theme.name for theme in themes] == list(EXPECTED_LAYOUTS), themes
        check_history_sidebar_carries_no_date(themes[0], firefox)
        print("history sidebar: visits are listed under a heading with no date in it", flush=True)
        for theme in themes:
            profile = root / (theme.name + " profile")
            profile.mkdir()
            check_installed(theme, EXPECTED_LAYOUTS[theme.name], profile, firefox)
            print(f"{theme.name}: styling loaded and clean removal restored the empty profile", flush=True)
        check_custom_chrome_preview(themes[-1], firefox)
        print("shipped custom chrome: the theme's own customChrome.css survived preview and live reload", flush=True)


if __name__ == "__main__":
    main()
