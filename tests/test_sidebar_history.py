"""The History sidebar capture must not depend on the day it is taken.

Firefox groups that panel by day and prints the day in each group's heading,
so the harness regroups it by site before the capture. The script runs here
against fake Firefox objects, without a browser; tests.smoke_themes checks the
same thing against a real one.
"""
import contextlib
import io
import json
import shutil
import subprocess
import unittest
from unittest.mock import Mock, call, patch

from fxcss import core


# A panel whose controller behaves like Firefox's: changing the sort option
# queries history again, and only then re-renders the cards.
HARNESS = r"""
const fs = require("node:fs");
const {source, panel, sort, canSort, fromEvent} = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [];
const card = (heading, args) => ({
  heading,
  getAttribute: name => (name === "data-l10n-args" ? args : null),
});
const render = option => option === "site"
  ? [card("(local files)", null)]
  : [card("Today - Thursday, December 3, 2026", JSON.stringify({date: 1796295474591})),
     card("Yesterday - Wednesday, December 2, 2026", JSON.stringify({date: 1796209074591}))];
let cards = render(sort);
const controller = {sortOption: sort};
if (canSort) {
  // Older builds read the value from the menu item the event came from.
  controller.onChangeSortOption = (event, given) => {
    const value = fromEvent ? event.target.value : given;
    calls.push(value);
    controller.sortOption = value;
    setImmediate(() => { cards = render(value); });
  };
}
const page = {
  controller,
  get updateComplete() { return new Promise(resolve => setImmediate(resolve)); },
  shadowRoot: {querySelectorAll: () => cards},
};
const sidebar = {contentDocument: {
  querySelector: selector => (panel === "cards" && selector === "sidebar-history" ? page : null),
}};
const win = {
  setTimeout: callback => setImmediate(callback),
  document: {getElementById: id => (id === "sidebar" ? sidebar : null)},
};
global.Services = {wm: {getMostRecentWindow: () => win}};
new Promise(resolve => new Function(source)(resolve)).then(state => {
  process.stdout.write(JSON.stringify({state, calls}));
}).catch(error => { console.error(error); process.exitCode = 1; });
"""


@unittest.skipUnless(shutil.which("node"), "sidebar script checks require Node")
class GroupHistoryBySiteTests(unittest.TestCase):
    def run_script(self, panel="cards", sort="date", can_sort=True, from_event=False):
        result = subprocess.run(
            [shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": core.GROUP_HISTORY_BY_SITE, "panel": panel,
                              "sort": sort, "canSort": can_sort,
                              "fromEvent": from_event}),
            text=True, capture_output=True, check=True, timeout=120,
        )
        return json.loads(result.stdout)

    def test_day_groups_are_replaced_by_a_site_group_without_a_date(self):
        for from_event in (False, True):
            with self.subTest(from_event=from_event):
                result = self.run_script(from_event=from_event)
                self.assertEqual(result["calls"], ["site"])
                self.assertEqual(result["state"], {
                    "panel": "cards", "sort": "site",
                    "headings": ["(local files)"], "dated": 0,
                })

    def test_a_panel_already_grouped_by_site_is_left_alone(self):
        result = self.run_script(sort="site")
        self.assertEqual(result["calls"], [])
        self.assertEqual(result["state"]["headings"], ["(local files)"])
        self.assertEqual(result["state"]["dated"], 0)

    def test_the_places_tree_has_no_dated_heading_and_is_not_touched(self):
        result = self.run_script(panel="tree")
        self.assertEqual(result, {"state": {"panel": "tree"}, "calls": []})

    def test_a_build_that_cannot_regroup_reports_the_dated_headings(self):
        state = self.run_script(can_sort=False)["state"]
        self.assertEqual((state["sort"], state["dated"]), ("date", 2))
        self.assertIn("December 3, 2026", state["headings"][0])


@unittest.skipUnless(shutil.which("node"), "container fixture checks require Node")
class ContainerHistoryTests(unittest.TestCase):
    def test_each_container_visit_commits_before_the_next_tab_opens(self):
        # An unrelated visit must not advance the fixture. Older Firefox
        # reports the URL only, so exercise both versions of PlacesVisit.
        harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const source = fs.readFileSync(0, "utf8");
const url = "file:///docs.html";
async function run(hasIdentity, policy = "normal") {
  let listener, pending = false;
  const tabs = [];
  const win = {
    setTimeout: (cb, ms) => setTimeout(cb, policy === "suppressed" ? 0 : ms),
    clearTimeout,
    document: {documentElement: {hasAttribute: () => policy === "private"}},
    PlacesObservers: {
      addListener(events, cb) { assert.equal(listener, undefined); listener = cb; },
      removeListener(events, cb) { assert.equal(cb, listener); listener = undefined; },
    },
    ContextualIdentityService: {
      getPublicIdentities: () => [1, 2, 3].map(userContextId => ({userContextId})),
    },
    gBrowser: { tabs, addTab(href, {userContextId}) {
      assert.equal(href, url);
      tabs.push({userContextId});
      if (policy !== "normal") {
        if (policy !== "suppressed" || userContextId > 1) { assert.equal(listener, undefined); }
        return;
      }
      assert.equal(pending, false, "the previous visit has not committed");
      pending = true;
      const noise = [{url: "file:///other.html"}];
      if (hasIdentity) { noise.push({url, userContextId: 0}); }
      listener(noise);
      setImmediate(() => {
        pending = false;
        listener([hasIdentity ? {url, userContextId} : {url}]);
      });
    }},
  };
  global.Services = {wm: {getMostRecentWindow: () => win},
    prefs: {setBoolPref() {}, getBoolPref: () => policy !== "disabled"},
    scriptSecurityManager: {getSystemPrincipal() {}}};
  if (policy === "no-observer") { delete win.PlacesObservers; }
  assert.deepEqual(await new Function(source)(url), [1, 2, 3]);
  assert.equal(pending, false);
  assert.equal(listener, undefined);
  assert.equal(win.gBrowser.selectedTab, tabs[2]);
}
(async () => {
  await run(true);
  await run(false);
  for (const policy of ["disabled", "private", "no-observer", "suppressed"]) {
    await run(true, policy);
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
        subprocess.run([shutil.which("node"), "-e", harness],
                       input=core.CONTAINER_TABS, text=True, check=True, timeout=30)


class OpenSidebarPanelTests(unittest.TestCase):
    SITE = {"panel": "cards", "sort": "site", "headings": ["(local files)"], "dated": 0}
    DATED = {"panel": "cards", "sort": "date",
             "headings": ["Today - Thursday, December 3, 2026"], "dated": 1}

    def open(self, panel, shown=True, state=None):
        m = Mock()
        m.async_script.side_effect = [shown, state]
        output = io.StringIO()
        with patch.object(core.time, "sleep"), contextlib.redirect_stdout(output):
            opened = core._open_sidebar_panel(m, panel)
        return m, opened, output.getvalue()

    def test_history_is_grouped_by_site_before_it_is_captured(self):
        m, opened, output = self.open("viewHistorySidebar", state=self.SITE)
        self.assertTrue(opened)
        self.assertEqual(m.async_script.call_args_list, [
            call(core.SHOW_SIDEBAR_PANEL, ["viewHistorySidebar"]),
            call(core.GROUP_HISTORY_BY_SITE),
        ])
        m.script.assert_called_once_with(core.EXPAND_SIDEBAR_TREE)
        self.assertEqual(output, "")

    def test_the_places_tree_is_captured_without_a_warning(self):
        _, opened, output = self.open("viewHistorySidebar", state={"panel": "tree"})
        self.assertTrue(opened)
        self.assertEqual(output, "")

    def test_a_heading_that_still_shows_the_date_is_reported(self):
        for state in (self.DATED, dict(self.SITE, sort="date"), dict(self.SITE, dated=1),
                      {"panel": "cards", "error": "TypeError: no controller"}):
            with self.subTest(state=state):
                _, opened, output = self.open("viewHistorySidebar", state=state)
                self.assertTrue(opened)
                self.assertIn("could not be grouped by site", output)
                self.assertIn("compares as changed on any other day", output)
        self.assertIn("Today - Thursday, December 3, 2026",
                      self.open("viewHistorySidebar", state=self.DATED)[2])

    def test_bookmarks_are_not_regrouped(self):
        m, opened, output = self.open("viewBookmarksSidebar")
        self.assertTrue(opened)
        m.async_script.assert_called_once_with(
            core.SHOW_SIDEBAR_PANEL, ["viewBookmarksSidebar"])
        self.assertEqual(output, "")

    def test_a_panel_that_does_not_open_is_not_captured(self):
        m, opened, _ = self.open("viewHistorySidebar", shown=False)
        self.assertFalse(opened)
        m.async_script.assert_called_once()
        m.script.assert_not_called()

    def test_the_capture_run_opens_both_panels_through_this_step(self):
        import inspect
        source = inspect.getsource(core._capture_views)
        self.assertIn("_open_sidebar_panel(m, panel)", source)
        self.assertNotIn("SHOW_SIDEBAR_PANEL", source)


if __name__ == "__main__":
    unittest.main()
