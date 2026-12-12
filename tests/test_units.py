"""Unit tests for the pure parts of fxcss -- no Firefox, no display, no network.

These pin behaviour that was previously only checked by throwaway scripts:
the fuzzy matcher's judgement calls, token extraction quirks, and the small
parsers. The full pipeline is exercised by the smoke job in CI; this file is
for the logic that can regress silently inside it.
"""

import json
import shutil
import re
import tempfile
import unittest
from pathlib import Path


class NearMissTests(unittest.TestCase):
    """The matcher must accept Firefox's rename patterns and reject lookalikes.

    Every case here comes from a real WhiteSur audit. The rejected pairs are
    genuinely different controls that share naming scaffolding; suggesting one
    for the other would be worse than saying nothing.
    """

    def check(self, a, b, expected):
        from fxcss.audit import _is_near_miss
        self.assertIs(_is_near_miss(a, b), expected, f"{a} ~ {b}")

    def test_suffix_versioning_accepted(self):
        self.check("appMenu-fullscreen-button", "appMenu-fullscreen-button2", True)
        self.check("appMenu-fxa-label", "appMenu-fxa-label2", True)

    def test_typos_accepted(self):
        self.check("TabsToolbarß", "TabsToolbar", True)
        self.check("idenity-box", "identity-box", True)

    def test_unrelated_controls_rejected(self):
        self.check("appMenu-paste-button", "appMenu-translate-button", False)
        self.check("appMenu-cut-button", "appMenu-copy-button", False)
        self.check("urlbar-go-button", "urlbar-page-action", False)


class ReplaceInLineTests(unittest.TestCase):
    def replace(self, text, token, repl):
        from fxcss.audit import replace_in_line
        return replace_in_line(text, token, repl)

    def test_replaces_whole_token(self):
        self.assertEqual(
            self.replace("#idenity-box { color: red; }", "#idenity-box", "#identity-box"),
            "#identity-box { color: red; }")

    def test_does_not_touch_longer_tokens(self):
        # #urlbar must not rewrite the inside of #urlbar-background.
        line = "#urlbar-background { }"
        self.assertEqual(self.replace(line, "#urlbar", "#renamed"), line)

    def test_replaces_every_occurrence_in_line(self):
        self.assertEqual(
            self.replace(".a-b, .a-b { }", ".a-b", ".c-d"),
            ".c-d, .c-d { }")


class ExtractTokensTests(unittest.TestCase):
    def tokens_for(self, css):
        from fxcss.audit import extract_tokens
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(css, encoding="utf-8")
            return extract_tokens(Path(td))

    def test_finds_ids_and_classes(self):
        toks = self.tokens_for("#nav-bar { }\n.tab-content { }\n")
        self.assertIn("#nav-bar", toks)
        self.assertIn(".tab-content", toks)

    def test_ignores_block_comments_across_lines(self):
        toks = self.tokens_for("/* talks about #urlbar-background\n"
                               "across lines */\n#real { }\n")
        self.assertNotIn("#urlbar-background", toks)
        self.assertIn("#real", toks)

    def test_ignores_hex_colours_and_hack_tokens(self):
        toks = self.tokens_for("#abc { color: #ffffff; }\n"
                               "x:not(#hack) { }\n")
        self.assertNotIn("#ffffff", toks)
        self.assertNotIn("#hack", toks)

    def test_line_numbers_survive_comment_blanking(self):
        toks = self.tokens_for("/* one\ntwo */\n#target { }\n")
        self.assertEqual(toks["#target"][0]["line"], 3)


class MozDocumentScopeTests(unittest.TestCase):
    """A rule scoped to another document cannot be judged by this window's DOM.

    The live audit only ever opens a browser window, but a theme also styles
    the Library, DevTools and about: pages through @-moz-document. Comparing
    those rules against the browser window's DOM invents renames between
    unrelated documents: WhiteSur's `#placesToolbar` (the Library toolbar, in
    places.xhtml) drew a confident suggestion of `#PlacesToolbar` -- the main
    window's bookmarks toolbar, a different element one letter of case away.
    """

    LIBRARY = 'chrome://browser/content/places/places.xhtml'
    DOM = {"ids": {"PlacesToolbar"}, "classes": set()}

    def tokens_for(self, css):
        from fxcss.audit import extract_tokens
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(css, encoding="utf-8")
            return extract_tokens(Path(td))

    def test_a_rule_in_another_document_is_marked_out_of_scope(self):
        toks = self.tokens_for(
            f'@-moz-document url("{self.LIBRARY}") {{\n'
            '#placesToolbar { color: red; }\n'
            '}\n')
        self.assertTrue(toks["#placesToolbar"][0]["scoped_out"])

    def test_an_unscoped_rule_is_not(self):
        toks = self.tokens_for("#nav-bar { color: red; }\n")
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_a_condition_naming_the_audited_window_is_not(self):
        toks = self.tokens_for(
            '@-moz-document url("chrome://browser/content/browser.xhtml") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_a_url_prefix_covering_the_audited_window_is_not(self):
        toks = self.tokens_for(
            '@-moz-document url-prefix("chrome://browser/") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_an_unmodelled_condition_counts_as_covering(self):
        # Being wrong this way reports a finding a human resolves; the other
        # way hides a real one.
        toks = self.tokens_for(
            '@-moz-document regexp("https:.*") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_scope_ends_with_its_block(self):
        toks = self.tokens_for(
            f'@-moz-document url("{self.LIBRARY}") {{\n'
            '#placesToolbar { color: red; }\n'
            '}\n'
            '#nav-bar { color: red; }\n')
        self.assertTrue(toks["#placesToolbar"][0]["scoped_out"])
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_a_brace_closing_beside_a_declaration_still_ends_the_block(self):
        # Declaration-only lines are skipped for token extraction, so the
        # closing brace on one has to be counted before the skip.
        toks = self.tokens_for(
            f'@-moz-document url("{self.LIBRARY}") {{\n'
            '#placesToolbar {\n'
            '\tcolor: red; }\n'
            '}\n'
            '#nav-bar { color: red; }\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_a_multi_line_condition_is_read_whole(self):
        # A condition wrapped across lines used to be evaluated from its first
        # line alone, which finds no url() at all and scores as "excludes the
        # audited window" -- silently hiding every finding inside the block.
        toks = self.tokens_for(
            '@-moz-document\n'
            '  url("chrome://browser/content/browser.xhtml") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_a_condition_whose_brace_is_on_its_own_line(self):
        toks = self.tokens_for(
            '@-moz-document\n'
            '  url("about:preferences")\n'
            '{\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertTrue(toks["#nav-bar"][0]["scoped_out"])

    def test_a_wrapped_multi_condition_is_read_whole(self):
        toks = self.tokens_for(
            '@-moz-document url-prefix("chrome://devtools/"),\n'
            '  url("about:devtools-toolbox") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertTrue(toks["#nav-bar"][0]["scoped_out"])

    def test_a_brace_inside_a_string_does_not_shift_the_depth(self):
        toks = self.tokens_for(
            f'@-moz-document url("{self.LIBRARY}") {{\n'
            '#placesToolbar { content: "}"; }\n'
            '}\n'
            '#nav-bar { color: red; }\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_an_unbalanced_brace_in_an_unquoted_url_does_not_end_the_block(self):
        # Brace counting runs on `cleaned`, where url() bodies are already
        # neutralised as well as quoted strings. Blanking only strings lets a
        # data: url carrying a lone `}` close the block early, and every rule
        # after it silently goes back to being judged against the browser
        # window. Balanced braces cancel out, so a tidy fixture will not catch
        # this -- the brace here is deliberately unmatched.
        toks = self.tokens_for(
            '@-moz-document url("about:preferences") {\n'
            '.odd { background: url(data:text/plain,}); }\n'
            '#still-inside { color: red; }\n'
            '}\n')
        self.assertTrue(toks["#still-inside"][0]["scoped_out"])

    def test_a_mixed_condition_list_covers_if_any_entry_does(self):
        toks = self.tokens_for(
            '@-moz-document url("about:preferences"), '
            'url("chrome://browser/content/browser.xhtml") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertFalse(toks["#nav-bar"][0]["scoped_out"])

    def test_a_mixed_condition_list_none_of_which_covers(self):
        toks = self.tokens_for(
            '@-moz-document url("about:preferences"), url("about:addons") {\n'
            '#nav-bar { color: red; }\n'
            '}\n')
        self.assertTrue(toks["#nav-bar"][0]["scoped_out"])

    def test_a_nested_at_rule_does_not_end_the_block_early(self):
        toks = self.tokens_for(
            f'@-moz-document url("{self.LIBRARY}") {{\n'
            '@media (prefers-color-scheme: dark) {\n'
            '#placesToolbar { color: red; }\n'
            '}\n'
            '#placesList { color: red; }\n'
            '}\n')
        self.assertTrue(toks["#placesToolbar"][0]["scoped_out"])
        self.assertTrue(toks["#placesList"][0]["scoped_out"])

    def test_one_token_under_two_scopes_yields_two_findings(self):
        # --patch rewrites the exact sites a finding carries, so a token
        # written both globally and inside an @-moz-document block must not
        # share one verdict: the confident half would drag the unjudgeable
        # half into the patch with it.
        from fxcss import audit
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(
                '#shared { color: red; }\n'
                '@-moz-document url-prefix("about:") {\n'
                '#shared { color: blue; }\n'
                '}\n', encoding="utf-8")
            tokens = audit.extract_tokens(Path(td))

            dom = {"ids": set(), "classes": {"shared"}}
            findings = []
            for scoped in sorted({u["scoped_out"] for u in tokens["#shared"]}):
                group = [u for u in tokens["#shared"]
                         if u["scoped_out"] is scoped]
                info = audit.suggest("#shared", dom, scoped_out=scoped)
                info.update({"token": "#shared", "uses": group})
                findings.append(info)

            by_confidence = {f["confidence"]: f for f in findings}
            self.assertIn("renamed", by_confidence)
            self.assertIn("other-document", by_confidence)
            # The global use is the only one the rename may touch.
            self.assertEqual(
                [u["line"] for u in by_confidence["renamed"]["uses"]], [1])

            out = Path(td) / "fix.diff"
            audit.write_patch({"findings": findings}, Path(td), out)
            rewritten = [l for l in out.read_text().splitlines()
                         if l[:1] in "+-" and not l.startswith(("+++", "---"))]

        # Only the global line, never the about:-scoped one.
        self.assertEqual(rewritten,
                         ["-#shared { color: red; }", "+.shared { color: red; }"])

    def test_out_of_scope_never_draws_a_fuzzy_rename(self):
        from fxcss import audit
        finding = audit.suggest("#placesToolbar", self.DOM, scoped_out=True)
        self.assertIsNone(finding["replacement"])
        self.assertEqual(finding["confidence"], "other-document")

    def test_in_scope_still_draws_one(self):
        from fxcss import audit
        finding = audit.suggest("#placesToolbar", self.DOM, scoped_out=False)
        self.assertEqual(finding["replacement"], "#PlacesToolbar")

    def test_the_shipped_pack_still_answers_for_another_document(self):
        from fxcss import audit
        pack = {"ids": {"placesToolbar": "omni.ja!chrome/places.xhtml"},
                "classes": {}, "consumed": {}, "declared": set(), "paths": []}
        finding = audit.suggest("#placesToolbar", self.DOM, pack=pack,
                                scoped_out=True)
        self.assertEqual(finding["confidence"], "offscreen")
        self.assertIn("places.xhtml", finding["reason"])

    def test_other_document_never_reaches_a_patch(self):
        from fxcss import audit
        result = {"findings": [
            {"confidence": "other-document", "token": "#placesToolbar",
             "uses": []}]}
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "fix.diff"
            self.assertEqual(audit.write_patch(result, Path(td), out), 0)


class ImportGraphTests(unittest.TestCase):
    def test_orphan_is_not_reachable(self):
        from fxcss.audit import import_graph
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text('@import "linked.css";\n')
            (chrome / "linked.css").write_text("#a { }\n")
            (chrome / "orphan.css").write_text("#b { }\n")
            reachable = import_graph(Path(td))
            names = {p.name for p in reachable}
            self.assertIn("linked.css", names)
            self.assertNotIn("orphan.css", names)


class ParseRepoTests(unittest.TestCase):
    def parse(self, spec):
        from fxcss.fetch import parse_repo
        return parse_repo(spec)

    def test_accepted_shapes(self):
        for spec in ("owner/name",
                     "github.com/owner/name",
                     "https://github.com/owner/name",
                     "https://www.github.com/owner/name/",
                     "owner/name.git"):
            self.assertEqual(self.parse(spec), ("owner", "name"), spec)

    def test_rejected_shapes(self):
        from fxcss.fetch import parse_repo
        for spec in ("not a repo", "https://gitlab.com/o/n/x/y", "owner"):
            with self.assertRaises(ValueError, msg=spec):
                parse_repo(spec)


class FetchFailureTests(unittest.TestCase):
    """A repository that cannot be read is a message, not a traceback."""

    def setUp(self):
        import os
        from unittest import mock
        from fxcss import fetch
        self.fetch = fetch
        # No token from the environment, and a fresh gh-login lookup each test.
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for var in ("GITHUB_TOKEN", "GH_TOKEN"):
            os.environ.pop(var, None)
        self.addCleanup(self.env.stop)
        self.login = mock.patch.dict(fetch._cli_login, {"token": None, "tried": False})
        self.login.start()
        self.addCleanup(self.login.stop)

    def run_cli(self, *argv):
        import contextlib
        import io
        from fxcss import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_missing_public_repo_explains_what_to_try(self):
        from unittest import mock
        with mock.patch.object(self.fetch, "_api", return_value=None), \
                mock.patch.object(self.fetch.shutil, "which", return_value=None):
            code, _, err = self.run_cli("try", "owner/missing", "--info")
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err)
        self.assertIn("GitHub has no public repository owner/missing", err)
        self.assertIn("gh auth login", err)
        self.assertIn("pass its folder instead", err)

    def test_private_repo_uses_the_gh_login_after_an_anonymous_miss(self):
        from unittest import mock
        seen = []

        def api(path):
            token = self.fetch._token()[0]
            seen.append(token)
            if token != "gho_example":
                return None
            return {"default_branch": "main"} if path == "/repos/me/private" else None

        done = mock.Mock(returncode=0, stdout="gho_example\n")
        with mock.patch.object(self.fetch, "_api", side_effect=api), \
                mock.patch.object(self.fetch.shutil, "which", return_value="/usr/bin/gh"), \
                mock.patch.object(self.fetch.subprocess, "run", return_value=done) as run:
            info = self.fetch.resolve("me", "private")
        self.assertEqual(info["default_branch"], "main")
        self.assertEqual(seen[0], None)  # the first lookup is anonymous
        self.assertEqual(seen[1], "gho_example")
        run.assert_called_once()
        self.assertEqual(self.fetch._token(), ("gho_example", "gh auth token"))

    def test_not_found_with_a_token_names_where_it_came_from(self):
        import os
        os.environ["GITHUB_TOKEN"] = "ghp_example"
        message = str(self.fetch.not_found("me", "private"))
        self.assertIn("token from GITHUB_TOKEN can read", message)

    def test_unreachable_network_is_a_message(self):
        import urllib.error
        from unittest import mock
        failure = urllib.error.URLError("Connection refused")
        with mock.patch.object(self.fetch.urllib.request, "urlopen", side_effect=failure):
            with self.assertRaisesRegex(self.fetch.FetchError, "could not reach GitHub"):
                self.fetch.resolve("owner", "name")

    def test_spec_errors_are_still_value_errors(self):
        with self.assertRaises(ValueError):
            self.fetch.parse_repo("owner")

    def test_try_reads_a_local_folder(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "chrome").mkdir()
            (Path(td) / "chrome/userChrome.css").write_text("#nav-bar { }\n")
            code, out, _ = self.run_cli("try", td, "--info")
        self.assertEqual(code, 0)
        self.assertIn("fxcss try", out)
        self.assertIn("at the top of the folder", out)

    def test_try_reports_a_missing_folder(self):
        code, _, err = self.run_cli("try", "./no-such-theme-folder", "--info")
        self.assertEqual(code, 2)
        self.assertIn("no folder at", err)

    def test_try_reports_a_folder_without_a_theme(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "README.md").write_text("not a theme\n")
            code, _, err = self.run_cli("try", td, "--info")
        self.assertEqual(code, 2)
        self.assertIn("No userChrome.css anywhere in this folder", err)


class FlagLineTests(unittest.TestCase):
    def test_readme_flag_bullets_parse(self):
        from fxcss.fetch import FLAG_LINE
        m = FLAG_LINE.match("- `-c` Left hand side tab close button")
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "-c")
        m = FLAG_LINE.match("* --dark — start in dark mode")
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "--dark")

    def test_backticked_flag_keeps_its_argument(self):
        from fxcss.fetch import FLAG_LINE
        m = FLAG_LINE.match("- `-t <name>` Colour theme (see Colour themes below)")
        self.assertEqual(m.groups(), ("-t <name>", "Colour theme (see Colour themes below)"))
        m = FLAG_LINE.match("- `--theme=<name>`: pick a palette")
        self.assertEqual(m.groups(), ("--theme=<name>", "pick a palette"))
        # An unclosed backtick still reads as a bare flag, as before.
        m = FLAG_LINE.match("- `-c Left hand side tab close button")
        self.assertEqual(m.groups(), ("-c", "Left hand side tab close button"))

    def test_try_info_aligns_flags_with_arguments(self):
        import contextlib
        import io
        import os
        from unittest import mock
        from fxcss import cli
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "chrome").mkdir()
            (Path(td) / "chrome/userChrome.css").write_text("#nav-bar { }\n")
            (Path(td) / "README.md").write_text(
                "- `-c` Left hand side tab close button\n"
                "- `-t <name>` Colour theme (see Colour themes below)\n")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer), \
                    mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
                code = cli.main(["try", td, "--info"])
        out = buffer.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("    -c         Left hand side tab close button\n", out)
        self.assertIn("    -t <name>  Colour theme (see Colour themes below)\n", out)
        self.assertNotIn("`", out)

    def test_prose_bullets_do_not_parse(self):
        from fxcss.fetch import FLAG_LINE
        self.assertIsNone(FLAG_LINE.match("- just a sentence about things"))

    def test_css_custom_properties_in_a_code_sample_do_not_parse(self):
        # The first dash of "--name" used to be taken for the list bullet.
        from fxcss.fetch import FLAG_LINE
        for line in ("  --toolbar-bgcolor: rgb(36,44,59) !important;",
                     "--tf-font-size: 14px; /* Font size of config */",
                     "    --uc-menu-bkgnd: var(--toolbar-bgcolor);",
                     "--- | --- | ---",
                     "-ProfilePath 'path' sets the profile"):
            self.assertIsNone(FLAG_LINE.match(line), line)

    def test_a_flag_documented_twice_is_listed_once(self):
        from fxcss.fetch import flag_entries
        readme = ("## Linux\n- `-s` Silent install\n- `-p <path>` Profile folder\n"
                  "## macOS\n- `-s` Silent install\n- `-p <path>` Profile folder\n"
                  ":root {\n  --accent: #ea4335 !important;\n}\n")
        self.assertEqual(flag_entries(readme), [
            {"flag": "-s", "text": "Silent install"},
            {"flag": "-p <path>", "text": "Profile folder"}])


class SlugifyTests(unittest.TestCase):
    def test_url_slugs(self):
        from fxcss.core import slugify_url
        self.assertEqual(
            slugify_url("https://github.com/AdamXweb/WhiteSurFirefoxThemeMacOS"),
            "github-com-adamxweb-whitesurfirefoxthememacos")
        self.assertEqual(slugify_url("https://adam.kostarelas.com/?utm_source=x"),
                         "adam-kostarelas-com")
        self.assertEqual(slugify_url("https://x.com/a/b#frag"), "x-com-a-b")


class SamplePagesTests(unittest.TestCase):
    def test_pages_path_is_stable_across_calls(self):
        # The file:// path shows in the address bar, so it must not vary
        # between runs -- that was a real determinism bug.
        from fxcss.core import build_pages
        self.assertEqual(build_pages(), build_pages())


class AuditExitStatusTests(unittest.TestCase):
    def run_audit(self, **changes):
        import argparse
        import contextlib
        import io
        from unittest.mock import Mock, patch
        from fxcss import cli, core, audit, omni
        args = argparse.Namespace(theme=Path("."), firefox="firefox", no_unused=True,
                                  strict=True, strict_vars=False, no_colour=True,
                                  all=False, patch=None)
        for name, value in changes.items():
            setattr(args, name, value)
        self.static = {"used": {}, "defined": {"--old-token": []}}
        self.unused = getattr(self, "unused", None) or {
            "unused_properties": [{"name": "--old-token"}], "stale_overrides": []}
        with patch.object(cli, "choose_firefox", return_value="firefox"), patch.object(
                omni, "scan", return_value={"paths": []}), patch.object(core, "Session") as session, patch.object(
                audit, "audit", return_value={"findings": []}), patch.object(audit, "report"), patch.object(
                audit, "collect_unused", return_value=self.static) as collect, patch.object(
                audit, "classify_unused", return_value=self.unused), patch.object(audit, "report_unused") as report, contextlib.redirect_stderr(
                io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as out:
            if getattr(self, "failure", None):
                session.side_effect = self.failure
            result = cli.cmd_audit(args)
            self.stdout = out.getvalue()
            return result, collect.call_count, report.call_count, err.getvalue()

    def test_browser_failure_is_not_a_selector_finding(self):
        from fxcss import core
        self.failure = core.MarionetteError("system access is required")
        code, _, _, error = self.run_audit()
        self.assertEqual(code, 2)
        self.assertIn("audit could not complete", error)
        self.assertNotIn("Traceback", error)

    def test_hidden_unused_section_does_not_disable_explicit_strict_vars(self):
        code, collected, reported, _ = self.run_audit(strict_vars=True)
        self.assertEqual(code, 1)
        self.assertEqual(collected, 1)
        self.assertEqual(reported, 0)
        # With the report hidden, the failure itself has to name the property.
        self.assertIn("--old-token", self.stdout)

    def test_strict_vars_failure_says_where_each_property_is_set(self):
        self.unused = {"unused_properties": [],
                       "stale_overrides": [{"name": "--stale-token", "file": "chrome/theme.css", "line": 12}]}
        code, _, _, _ = self.run_audit(strict_vars=True)
        self.assertEqual(code, 1)
        self.assertIn("--stale-token", self.stdout)
        self.assertIn("chrome/theme.css:12", self.stdout)

    def test_no_unused_still_skips_checks_without_strict_vars(self):
        code, collected, _, _ = self.run_audit()
        self.assertEqual((code, collected), (0, 0))

    def test_strict_vars_fails_on_a_name_only_devtools_reads(self):
        self.unused = {"unused_properties": [], "stale_overrides": [],
                       "devtools_only": [{"name": "--toolbarbutton-hover-background",
                                          "file": "chrome/toolbar.css", "line": 3}]}
        code, _, _, _ = self.run_audit(strict_vars=True)
        self.assertEqual(code, 1)
        self.assertIn("--toolbarbutton-hover-background", self.stdout)
        self.assertIn("chrome/toolbar.css:3", self.stdout)


class HarnessMarksTests(unittest.TestCase):
    def test_harness_setup_takes_firefoxs_remote_control_marking_off(self):
        # A stylesheet cannot beat the hatch Firefox paints across the address
        # bar without also beating the theme, so the attribute it keys on goes.
        from unittest.mock import Mock
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.m = Mock()
        session.apply_harness_css()
        scripts = [call.args[0] for call in session.m.script.call_args_list]
        self.assertEqual(scripts, [core.CLEAR_AUTOMATION_CUE, core.LOAD_HARNESS_SHEET])
        self.assertIn('removeAttribute("remotecontrol")', core.CLEAR_AUTOMATION_CUE)
        self.assertIn("MutationObserver", core.CLEAR_AUTOMATION_CUE)
        self.assertIn("browser-window-before-show", core.CLEAR_AUTOMATION_CUE)


class TransientScrollbarTests(unittest.TestCase):
    def test_every_profile_ends_the_overlay_scrollbar_fade_at_once(self):
        # Windows keeps an overlay scrollbar up for 2.5 s after its content
        # changes, longer than a capture's two-matching-frames wait, so the
        # same view was saved with it in one run and without it in the next.
        from fxcss import core
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td) / "theme"
            (theme / "chrome").mkdir(parents=True)
            (theme / "chrome" / "userChrome.css").write_text("#nav-bar { }\n", encoding="utf-8")
            core.build_profile(theme, Path(td) / "profile")
            prefs = (Path(td) / "profile" / "user.js").read_text(encoding="utf-8")
        self.assertIn('user_pref("ui.scrollbarFadeBeginDelay", 0);', prefs)
        self.assertIn('user_pref("ui.scrollbarFadeDuration", 0);', prefs)


class SessionCleanupTests(unittest.TestCase):
    def test_system_access_is_enabled_only_for_the_owned_browser(self):
        import os
        from unittest.mock import Mock, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.firefox = "firefox"
        session.profile = Path("temporary-profile")
        session.port = 4242
        session.apply_harness_css = Mock()
        with patch.dict(os.environ, {"MOZ_REMOTE_ALLOW_SYSTEM_ACCESS": "0", "MOZ_HEADLESS": "1"}), patch.object(
                core.subprocess, "Popen") as launch, patch.object(core, "Marionette"):
            session._start_browser()
            child = launch.call_args.kwargs["env"]
            self.assertEqual(child["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"], "1")
            self.assertNotIn("MOZ_HEADLESS", child)
            self.assertEqual(os.environ["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"], "0")
            self.assertEqual(os.environ["MOZ_HEADLESS"], "1")

    def test_windows_timeout_kills_only_the_owned_launcher_tree_and_waits(self):
        from unittest.mock import Mock, call, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.m = m = Mock()
        session.proc = proc = Mock(pid=4242)
        proc.wait.side_effect = [core.subprocess.TimeoutExpired("firefox", 45), None]
        session.keep_profile = True
        with patch.object(core.sys, "platform", "win32"), patch.object(core.subprocess, "run") as run:
            session.__exit__()
        m.quit.assert_called_once_with()
        run.assert_called_once_with(
            ["taskkill", "/PID", "4242", "/T", "/F"],
            stdout=core.subprocess.DEVNULL, stderr=core.subprocess.DEVNULL, check=False)
        self.assertEqual(proc.wait.call_args_list, [call(timeout=45), call(timeout=5)])
        self.assertIsNone(session.proc)
        self.assertIsNone(session.m)

    def test_persistent_missing_document_stops_after_bounded_restarts_and_cleans_up(self):
        from unittest.mock import Mock, patch
        from fxcss import core
        for platform, attempts in (("linux", 2), ("win32", 3)):
            with self.subTest(platform=platform):
                session = core.Session.__new__(core.Session)
                session._start_browser = Mock()
                session._stop_browser = Mock()
                session._wait_for_initial_document = Mock(
                    side_effect=core.BrowserStartupError("no document"))
                session.__exit__ = Mock()
                with patch.object(core.sys, "platform", platform):
                    with self.assertRaisesRegex(core.BrowserStartupError, "no document"):
                        session.__enter__()
                self.assertEqual(session._start_browser.call_count, attempts)
                self.assertEqual(session._stop_browser.call_count, attempts)
                session.__exit__.assert_called_once_with()

    def test_unrelated_startup_error_is_cleaned_up_without_retry(self):
        from unittest.mock import Mock
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session._start_browser = Mock(side_effect=core.MarionetteError("connection failed"))
        session.__exit__ = Mock()
        with self.assertRaisesRegex(core.MarionetteError, "connection failed"):
            session.__enter__()
        session._start_browser.assert_called_once_with()
        session.__exit__.assert_called_once_with()

    def test_initial_document_wait_is_bounded(self):
        from unittest.mock import Mock, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.m = Mock()
        session.m.script.return_value = {"ready": False, "document": None}
        with patch.object(core.sys, "platform", "linux"), patch.object(
                core.time, "monotonic", side_effect=[0, 6]):
            with self.assertRaisesRegex(core.BrowserStartupError, "initial page document.*None"):
                session._wait_for_initial_document()

    def test_windows_initial_document_gets_more_time(self):
        from unittest.mock import Mock, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.m = Mock()
        session.m.script.return_value = {"ready": False, "document": None}
        with patch.object(core.sys, "platform", "win32"), patch.object(
                core.time, "monotonic", side_effect=[0, 6, 21]), patch.object(
                core.time, "sleep"):
            with self.assertRaisesRegex(core.BrowserStartupError, "in 20s"):
                session._wait_for_initial_document()
        self.assertEqual(session.m.script.call_count, 2)


class SessionSetupTests(unittest.TestCase):
    def test_failed_setup_can_be_retried_without_duplicate_bookmarks(self):
        from unittest.mock import Mock, call, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session._window_ready = False
        session.urls = {name: f"file:///{name}" for name in
                        ("start.html", "docs.html", "issues.html")}
        session.m = Mock()
        ready = [{"url": session.urls[name], "title": core.SAMPLE_PAGES[name][0],
                  "busy": False, "loading": False, "iconReady": True}
                 for name in ("start.html", "docs.html", "issues.html")]
        session._open_fixture_tabs = Mock(side_effect=[core.MarionetteError("setup failed"), None])
        session.m.script.return_value = ready
        session.m.command.return_value = {"value": "chrome-window"}
        session.m.async_script.return_value = True
        with patch.object(core.time, "sleep"):
            with self.assertRaisesRegex(core.MarionetteError, "setup failed"):
                session.setup_window()
            self.assertFalse(session._window_ready)
            session.m.async_script.assert_not_called()
            session.setup_window()
            session.setup_window()
        self.assertTrue(session._window_ready)
        self.assertEqual(session._open_fixture_tabs.call_count, 2)
        self.assertEqual(session.m.script.call_count, 1)
        self.assertEqual(session.m.command.call_args_list, [
            call("WebDriver:GetWindowHandle"),
            call("WebDriver:SwitchToWindow", {"handle": "chrome-window"}),
        ])
        self.assertEqual(session.m.async_script.call_args_list, [
            call(core.FINALIZE_FIXTURE_LABELS), call(core.SEED_BOOKMARKS),
        ])

    def test_blank_or_incomplete_pages_are_never_ready(self):
        from fxcss import core
        expected = [("file:///docs.html", "Documentation")]
        ready = {"url": expected[0][0], "title": expected[0][1],
                 "busy": False, "loading": False, "iconReady": True}
        self.assertTrue(core._fixture_pages_loaded([ready], expected))
        for change in ({"url": "about:blank"}, {"title": ""}, {"busy": True},
                       {"loading": True}, {"iconReady": False}):
            with self.subTest(change=change):
                self.assertFalse(core._fixture_pages_loaded([dict(ready, **change)], expected))
        for incomplete in (None, [], [ready, ready]):
            self.assertFalse(core._fixture_pages_loaded(incomplete, expected))

    def test_page_wait_is_bounded_and_reports_the_loading_state(self):
        from unittest.mock import Mock, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.urls = {name: f"file:///{name}" for name in
                        ("start.html", "docs.html", "issues.html")}
        session.m = Mock()
        session.m.script.return_value = [{"url": "about:blank", "busy": True}]
        with patch.object(core.time, "monotonic", side_effect=[0, 31]):
            with self.assertRaisesRegex(core.MarionetteError, "sample pages.*about:blank"):
                session._wait_for_fixture_pages()

    def test_failed_navigation_keeps_original_tabs_and_restores_chrome_context(self):
        from unittest.mock import Mock
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.urls = {"start.html": "file:///start.html"}
        session.m = Mock()
        session.m.script.return_value = ["original-tab"]

        def command(name, args):
            if name == "WebDriver:NewWindow":
                return {"handle": "new-tab"}
            if name == "WebDriver:Navigate":
                raise core.MarionetteError("navigation failed")

        session.m.command.side_effect = command
        with self.assertRaisesRegex(core.MarionetteError, "navigation failed"):
            session._open_fixture_tabs(True)
        session.m.script.assert_called_once_with(core.INITIAL_TABS)
        session.m.set_context.assert_called_with("chrome")

    def test_discarded_context_refreshes_the_same_tab_without_recreating_it(self):
        from unittest.mock import Mock, call, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.m = Mock()
        session.m.command.side_effect = [None, core.MarionetteError(
            "WebDriver:Navigate failed: {'error': 'no such window', "
            "'message': 'Browsing context has been discarded'}"), None, None]
        with patch.object(core.time, "sleep"):
            session._navigate_fixture_tab("same-tab", "file:///docs.html")
        self.assertEqual(session.m.command.call_args_list, [
            call("WebDriver:SwitchToWindow", {"handle": "same-tab"}),
            call("WebDriver:Navigate", {"url": "file:///docs.html"}),
        ] * 2)
        session.m.set_context.assert_called_with("chrome")

    def test_discarded_context_retry_is_bounded(self):
        from unittest.mock import Mock, patch
        from fxcss import core
        session = core.Session.__new__(core.Session)
        session.m = Mock()
        error = core.MarionetteError(
            "WebDriver:Navigate failed: {'error': 'no such window', "
            "'message': 'Browsing context has been discarded'}")
        session.m.command.side_effect = [None, error] * 3
        with patch.object(core.time, "sleep"):
            with self.assertRaises(core.MarionetteError) as raised:
                session._navigate_fixture_tab("same-tab", "file:///docs.html")
        self.assertIs(raised.exception, error)
        self.assertEqual(session.m.command.call_count, 6)
        session.m.set_context.assert_called_with("chrome")


class StartupRaceTests(unittest.TestCase):
    """Only the initial-browser race may be retried; real failures must not.

    The accepted string below is the verbatim error from the Windows runners
    that motivated the retry (seen twice, at v0.9.0 and v0.12.0). Retrying
    anything broader would paper over genuine script bugs three times before
    reporting them.
    """

    def is_race(self, message):
        from fxcss.core import MarionetteError, _is_startup_race
        return _is_startup_race(MarionetteError(message))

    def test_the_observed_ci_error_is_retryable(self):
        self.assertTrue(self.is_race(
            "WebDriver:ExecuteScript failed: {'error': 'javascript error', "
            "'message': 'TypeError: can\\'t access property "
            "\"maybeCancelContentJSExecution\", "
            "this._browser.frameLoader.remoteTab is null'}"))

    def test_a_missing_frameloader_is_retryable(self):
        self.assertTrue(self.is_race("TypeError: browser.frameLoader is null"))

    def test_a_persistently_discarded_fixture_navigation_is_retryable(self):
        self.assertTrue(self.is_race(
            "WebDriver:Navigate failed: {'error': 'no such window', "
            "'message': 'Browsing context has been discarded'}"))

    def test_real_failures_are_not(self):
        for message in ("WebDriver:ExecuteScript failed: timeout",
                        "TypeError: gb.addTab is not a function",
                        "ReferenceError: remoteTab is not defined",
                        "WebDriver:TakeScreenshot failed: {'error': 'no such window', "
                        "'message': 'Browsing context has been discarded'}",
                        "Marionette connection closed unexpectedly"):
            with self.subTest(message=message):
                self.assertFalse(self.is_race(message))


class StartupRaceRetryTests(unittest.TestCase):
    """The retry budget must outlast a slow runner without masking real bugs.

    The original budget -- two retries, 2s apart -- was observed being fully
    spent on a windows-latest run that then failed on the same race, which is
    why the delays now back off exponentially. These tests pin the contract:
    only the race is retried, every configured delay is actually slept, and
    the budget is finite.
    """

    RACE = ("TypeError: can't access property "
            '"maybeCancelContentJSExecution", '
            "this._browser.frameLoader.remoteTab is null")

    def run_retry(self, outcomes):
        """Drive _retry_startup_race over scripted attempts.

        outcomes holds one entry per allowed attempt: an error message to
        raise, or None to succeed. Returns (result-or-exception, attempts
        actually made, delays actually slept).
        """
        from fxcss.core import MarionetteError, _retry_startup_race
        remaining, sleeps, made = iter(outcomes), [], []

        def operation():
            message = next(remaining)
            made.append(message)
            if message is None:
                return "ok"
            raise MarionetteError(message)

        try:
            result = _retry_startup_race(operation, sleep=sleeps.append)
        except MarionetteError as exc:
            result = exc
        return result, len(made), sleeps

    def test_a_slow_runner_is_waited_out(self):
        # Three consecutive races would have exhausted the old budget.
        result, attempts, _ = self.run_retry([self.RACE] * 3 + [None])
        self.assertEqual(result, "ok")
        self.assertEqual(attempts, 4)

    def test_delays_back_off_and_widen_the_old_budget(self):
        from fxcss.core import STARTUP_RACE_DELAYS
        result, _, sleeps = self.run_retry(
            [self.RACE] * len(STARTUP_RACE_DELAYS) + [None])
        self.assertEqual(result, "ok")
        self.assertEqual(sleeps, list(STARTUP_RACE_DELAYS))
        # The failed run showed ~4s was not enough, so the total wait must be
        # substantially larger, and each delay should grow so fast runners
        # pay little while slow ones get real headroom.
        self.assertGreater(sum(sleeps), 10)
        self.assertEqual(sleeps, sorted(sleeps))

    def test_the_race_still_fails_once_the_budget_is_spent(self):
        from fxcss.core import MarionetteError, STARTUP_RACE_DELAYS
        budget = len(STARTUP_RACE_DELAYS) + 1
        result, attempts, sleeps = self.run_retry([self.RACE] * budget)
        self.assertIsInstance(result, MarionetteError)
        self.assertEqual(attempts, budget)
        self.assertEqual(len(sleeps), len(STARTUP_RACE_DELAYS))

    def test_real_failures_spend_no_budget(self):
        from fxcss.core import MarionetteError
        result, attempts, sleeps = self.run_retry(
            ["TypeError: gb.addTab is not a function"])
        self.assertIsInstance(result, MarionetteError)
        self.assertEqual(attempts, 1)
        self.assertEqual(sleeps, [])

    def test_success_needs_no_retry(self):
        result, attempts, sleeps = self.run_retry([None])
        self.assertEqual((result, attempts, sleeps), ("ok", 1, []))


class DiffStatsTests(unittest.TestCase):
    def test_threshold_separates_noise_from_change(self):
        from PIL import Image
        from fxcss.compare import diff_stats
        a = Image.new("RGB", (10, 10), (100, 100, 100))
        b = a.copy()
        b.putpixel((5, 5), (100, 100, 110))     # below threshold: noise
        changed, total, _ = diff_stats(a, b)
        self.assertEqual((changed, total), (0, 100))
        b.putpixel((5, 5), (255, 255, 255))     # far above threshold
        changed, _, _ = diff_stats(a, b)
        self.assertEqual(changed, 1)


class HeadOnlyViewsTests(unittest.TestCase):
    """A capture with no base-side counterpart must still count as a change.

    A PR that adds a variant stylesheet produces a head-only capture: nothing
    exists to diff it against, so it can never reach changed_views. If
    any_change stayed false, the preview comment would say "no visual change"
    about the one PR whose entire point is a new look.
    """

    def test_only_in_head_marks_any_change(self):
        from PIL import Image
        from fxcss.compare import run
        with tempfile.TemporaryDirectory() as td:
            base, head, out = (Path(td) / n for n in ("base", "head", "out"))
            base.mkdir()
            head.mkdir()
            img = Image.new("RGB", (8, 8), (100, 100, 100))
            img.save(base / "light-01-window.png")
            img.save(head / "light-01-window.png")
            img.save(head / "variant-new-look.png")
            run(base, head, out, "testos")
            summary = json.loads((out / "summary.json").read_text())
            self.assertEqual(summary["only_in_head"], ["variant-new-look"])
            self.assertEqual(summary["changed_views"], [])
            self.assertTrue(summary["any_change"])

    def test_identical_sides_stay_unchanged(self):
        from PIL import Image
        from fxcss.compare import run
        with tempfile.TemporaryDirectory() as td:
            base, head, out = (Path(td) / n for n in ("base", "head", "out"))
            base.mkdir()
            head.mkdir()
            img = Image.new("RGB", (8, 8), (100, 100, 100))
            img.save(base / "light-01-window.png")
            img.save(head / "light-01-window.png")
            run(base, head, out, "testos")
            summary = json.loads((out / "summary.json").read_text())
            self.assertEqual(summary["only_in_head"], [])
            self.assertFalse(summary["any_change"])


class ImportabilityTests(unittest.TestCase):
    def test_every_module_imports(self):
        # Doubles as the Python-floor check when CI runs this on 3.9.
        import fxcss.audit, fxcss.catalogue, fxcss.cli   # noqa: F401,E401
        import fxcss.compare, fxcss.core, fxcss.fetch    # noqa: F401,E401
        import fxcss.install, fxcss.probe, fxcss.sheets  # noqa: F401,E401
        import fxcss.adopt, fxcss.omni                   # noqa: F401,E401


class TitleForTests(unittest.TestCase):
    def title(self, name):
        from fxcss.compare import title_for
        return title_for(name)

    def test_standard_views(self):
        self.assertEqual(self.title("light-01-window"), ("Browser window", "light"))
        self.assertEqual(self.title("dark-03-findbar"), ("Find bar", "dark"))

    def test_extra_views(self):
        self.assertEqual(self.title("extra-09-compact"), ("Compact density", "extra"))
        self.assertEqual(self.title("extra-13-customize"), ("Customize mode", "extra"))

    def test_every_standard_view_has_a_readable_title(self):
        from fxcss import capture
        for name in capture.expected_views():
            with self.subTest(name=name):
                self.assertNotEqual(self.title(name)[0], name)

    def test_variant_views_are_generic(self):
        self.assertEqual(self.title("variant-tabs-swapclose"),
                         ("Variant: tabs-swapclose", "variant"))

    def test_unknown_name_falls_back_to_itself(self):
        self.assertEqual(self.title("mystery-view")[0], "mystery-view")


class FindVariantSheetsTests(unittest.TestCase):
    def test_discovers_and_slugs(self):
        from fxcss.core import find_variant_sheets
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "custom").mkdir()
            (theme / "custom" / "Compact Tabs.css").write_text("x{}")
            (theme / "optional").mkdir()
            (theme / "optional" / "no-line.css").write_text("y{}")
            (theme / "chrome").mkdir()
            (theme / "chrome" / "not-a-variant.css").write_text("z{}")
            sheets = find_variant_sheets(theme)
            self.assertEqual(sorted(sheets), ["compact-tabs", "no-line"])

    def test_empty_theme_has_none(self):
        from fxcss.core import find_variant_sheets
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(find_variant_sheets(Path(td)), {})


class ScaffoldTests(unittest.TestCase):
    def test_variant_alternation(self):
        from fxcss.scaffold import variant_alternation
        pattern = re.compile("^(?:" + variant_alternation([]).lstrip("|") + ")$")
        for name in ("variant-new-option", "variant-a+b", "variant-compact-tabs"):
            self.assertRegex(name, pattern)
        for name in ("variant-../bad", "variant-<script>", "variant-x/y", "variant-" + "a" * 161):
            self.assertIsNone(pattern.fullmatch(name))

    def test_https_repo_url(self):
        from fxcss.scaffold import https_repo_url
        self.assertEqual(https_repo_url("git@github.com:o/r.git"),
                         "https://github.com/o/r")
        self.assertEqual(https_repo_url("https://github.com/o/r.git"),
                         "https://github.com/o/r")
        self.assertEqual(https_repo_url("https://github.com/o/r/"),
                         "https://github.com/o/r")
        self.assertIsNone(https_repo_url(""))
        self.assertIsNone(https_repo_url("not a remote"))

    def test_ssh_repo_urls(self):
        from fxcss.scaffold import https_repo_url
        cases = {
            "ssh://git@github.com/o/r.git": "https://github.com/o/r",
            "ssh://github.com/o/r": "https://github.com/o/r",
            "ssh://git@[::1]:2222/o/r.git": "https://[::1]/o/r",
            "ssh://git@github.com/o/r.git/": "https://github.com/o/r",
            "ssh://git@code.example.org:2222/team/theme.git":
                "https://code.example.org/team/theme",
        }
        for remote, expected in cases.items():
            with self.subTest(remote=remote):
                self.assertEqual(https_repo_url(remote), expected)
        for remote in ("ssh:///o/r.git", "ssh://git@github.com", "ssh://["):
            with self.subTest(remote=remote):
                self.assertIsNone(https_repo_url(remote))

    def test_showcase_uses_the_ssh_origin_url(self):
        import subprocess
        from fxcss.scaffold import write_workflows
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            subprocess.run(["git", "init", "--quiet", str(theme)], check=True)
            subprocess.run(["git", "-C", str(theme), "remote", "add", "origin",
                            "ssh://git@github.com/o/r.git"], check=True)
            write_workflows(theme, [], showcase=True, version="9.9.9")
            workflow = (theme / ".github/workflows/showcase.yml").read_text()
            self.assertIn("default: 'https://github.com/o/r'", workflow)
            self.assertIn("DEFAULT_URLS: >-\n    https://github.com/o/r", workflow)
            self.assertNotIn("https://example.com", workflow)

    def test_write_workflows_and_skip(self):
        from fxcss.scaffold import write_workflows
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "chrome").mkdir()
            (theme / "custom").mkdir()
            (theme / "custom" / "my-variant.css").write_text("x{}")
            written, skipped = write_workflows(theme, ["my-variant"],
                                               version="9.9.9")
            self.assertEqual(len(written), 3)
            self.assertEqual(skipped, [])
            publish = (theme / ".github" / "workflows"
                       / "pr-preview-publish.yml").read_text()
            self.assertIn("|variant-[a-z0-9][a-z0-9+-]{0,159}", publish)
            self.assertNotIn("__FXCSS_", publish)
            preview = (theme / ".github" / "workflows" / "pr-preview.yml").read_text()
            self.assertIn("FXCSS_VERSION: 9.9.9", preview)
            self.assertIn("fxcss[images]==${{ env.FXCSS_VERSION }}", preview)
            self.assertNotIn("git+https", preview)
            # second run leaves the files alone
            written2, skipped2 = write_workflows(theme, [], version="9.9.9")
            self.assertEqual(written2, [])
            self.assertEqual(len(skipped2), 3)


class ReadmePreviewsTemplateTests(unittest.TestCase):
    """The previews workflow is opt-in, and must read `shot`'s output shape."""

    def _write(self, **kwargs):
        from fxcss.scaffold import write_workflows
        td = tempfile.mkdtemp()
        theme = Path(td)
        (theme / "chrome").mkdir()
        written, _ = write_workflows(theme, [], version="9.9.9", **kwargs)
        return theme, written

    def test_opt_in_only(self):
        theme, written = self._write()
        self.assertNotIn(Path(".github/workflows/readme-previews.yml"), written)
        theme, written = self._write(previews=True)
        self.assertIn(Path(".github/workflows/readme-previews.yml"), written)

    def test_reads_shot_output_not_compare_output(self):
        # The bug this guards: `shot` writes captures FLAT into --out, while
        # the full/ subdirectory belongs to `compare`. Copying from
        # shots/full/ published nothing and failed the job outright.
        theme, _ = self._write(previews=True)
        wf = (theme / ".github" / "workflows" / "readme-previews.yml").read_text()
        self.assertIn("cp shots/*.png .", wf)
        self.assertNotIn("shots/full/", wf)
        self.assertNotIn("__FXCSS_", wf)
        self.assertIn("FXCSS_VERSION: 9.9.9", wf)

    def test_next_steps_explains_previews_only_when_asked(self):
        # "previews" alone is no signal here: the default text already talks
        # about the ci-previews branch and carries a "theme previews" badge.
        from fxcss.scaffold import next_steps
        off = next_steps([], [], [], False, False)
        self.assertNotIn("readme-previews", off)
        self.assertNotIn("raw.githubusercontent.com", off)
        on = next_steps([], [], [], False, False, True)
        self.assertIn("readme-previews", on)
        self.assertIn("raw.githubusercontent.com", on)


class DocsAndCliConsistencyTests(unittest.TestCase):
    def test_next_steps_mentions_watch_pr_setting_and_main_master_triggers(self):
        from fxcss.scaffold import next_steps
        text = next_steps([], [], [], True, False, True)
        self.assertIn("FXCSS_VARIANTS", text)
        self.assertIn("FXCSS_OLDEST_FIREFOX", text)
        self.assertIn("main/master", text)
        self.assertIn("Allow GitHub Actions to create", text)

    def test_every_cli_option_has_help_and_compare_hides_firefox(self):
        import argparse
        from fxcss import cli, complete
        parser = cli.build_parser()
        sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        for name, sp in sub.choices.items():
            for action in sp._actions:
                if action.option_strings:
                    self.assertIsNotNone(action.help, f"{name} {action.option_strings} missing help")
        ns = parser.parse_args(["compare", "--base", "a", "--head", "b", "--out", "c", "--firefox", "stable"])
        self.assertEqual(ns.firefox, "stable")
        self.assertNotIn("--firefox", sub.choices["compare"].format_help())
        opts, _ = complete._parser_bits()
        self.assertNotIn("--firefox", opts["compare"])

    def test_readme_commands_table_matches_cli_subcommands(self):
        import argparse
        import re
        from fxcss import cli
        parser = cli.build_parser()
        sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
        section = re.search(r"## Commands\n(.*?)\n## ", readme, re.S)
        self.assertIsNotNone(section)
        listed = set(re.findall(r"\[`([a-z]+)`\]\(#fxcss-[a-z]+\)", section.group(1)))
        self.assertEqual(listed, set(sub.choices.keys()))

    def test_available_variant_sheets_consistent_across_layouts(self):
        from fxcss import cli, layout
        # Flat at root with active custom sheet: not rediscovered as optional.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "userChrome.css").write_text('@import "custom/base.css";\n', encoding="utf-8")
            (root / "custom").mkdir()
            (root / "custom" / "base.css").write_text("#nav-bar { color: red; }\n", encoding="utf-8")
            theme, plan = layout.standard_root(root, with_plan=True)
            self.assertEqual(cli._available_variant_sheets(theme, plan), {})

        # Flat in subfolder with repo-root optional sheet: root sheet discovered.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "userChrome.css").write_text("#nav-bar {}\n", encoding="utf-8")
            (root / "custom").mkdir()
            (root / "custom" / "nord.css").write_text("#nav-bar { color: blue; }\n", encoding="utf-8")
            theme, plan = layout.standard_root(root, with_plan=True)
            self.assertIn("nord", cli._available_variant_sheets(theme, plan))

        # Nested standard with repo-root optional sheet: root sheet discovered.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "firefox" / "chrome").mkdir(parents=True)
            (root / "firefox" / "chrome" / "userChrome.css").write_text("#nav-bar {}\n", encoding="utf-8")
            (root / "custom").mkdir()
            (root / "custom" / "nord.css").write_text("#nav-bar { color: blue; }\n", encoding="utf-8")
            theme, plan = layout.standard_root(root, with_plan=True)
            self.assertIn("nord", cli._available_variant_sheets(theme, plan))

        # Content-only at root with duplicate stems in custom/ and extras/: no extra repo-root duplicates.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "userContent.css").write_text("body { color: red; }\n", encoding="utf-8")
            (root / "custom").mkdir()
            (root / "custom" / "nord.css").write_text("body { color: blue; }\n", encoding="utf-8")
            (root / "extras").mkdir()
            (root / "extras" / "nord.css").write_text("body { color: green; }\n", encoding="utf-8")
            theme, plan = layout.standard_root(root, with_plan=True)
            self.assertEqual(set(cli._available_variant_sheets(theme, plan)),
                             {"chrome-custom-nord", "chrome-extras-nord"})


class ProfileKindTests(unittest.TestCase):
    def test_channel_suffixes(self):
        from fxcss.install import profile_kind
        self.assertEqual(profile_kind("8f2b1a.default-release"), "Release")
        self.assertEqual(profile_kind("8f2b1a.dev-edition-default"),
                         "Developer Edition")
        self.assertEqual(profile_kind("8f2b1a.default-esr"), "ESR")
        # longest match wins: default-esr must not be read as default
        self.assertNotEqual(profile_kind("x.default-esr"),
                            profile_kind("x.default"))

    def test_unknown_names_say_nothing(self):
        # A profile someone named themselves gets no label rather than a
        # guessed one -- this is shown next to "about to overwrite chrome/".
        from fxcss.install import profile_kind
        self.assertEqual(profile_kind("work"), "")
        self.assertEqual(profile_kind(""), "")
        self.assertEqual(profile_kind(None), "")

    def test_packaging_from_root(self):
        from fxcss.install import profile_kind
        self.assertEqual(
            profile_kind("a.default-release",
                         "/home/u/snap/firefox/common/.mozilla/firefox"),
            "Release, snap")
        self.assertEqual(
            profile_kind("work", "/home/u/.var/app/org.mozilla.firefox/x"),
            "flatpak")


class RefOptionsTests(unittest.TestCase):
    RELEASE = {"tag": "v2.0", "date": "2025-01-03T00:00:00Z"}

    def _info(self, release=None, commit=None):
        return {"default_branch": "master", "release": release,
                "commit": commit, "owner": "o", "name": "r"}

    def test_commit_is_newer_needs_both_sides(self):
        from fxcss.fetch import commit_is_newer
        newer = {"sha": "abc", "date": "2026-08-01T00:00:00Z", "message": "m"}
        self.assertTrue(commit_is_newer(self._info(self.RELEASE, newer)))
        older = {"sha": "abc", "date": "2024-01-01T00:00:00Z", "message": "m"}
        self.assertFalse(commit_is_newer(self._info(self.RELEASE, older)))
        self.assertFalse(commit_is_newer(self._info(None, newer)))
        self.assertFalse(commit_is_newer(self._info(self.RELEASE, None)))

    def test_release_is_offered_first(self):
        from fxcss.fetch import ref_options
        commit = {"sha": "abc", "date": "2026-08-01T00:00:00Z", "message": "fix"}
        options = ref_options(self._info(self.RELEASE, commit))
        self.assertEqual([o["ref"] for o in options], ["v2.0", "master"])
        self.assertIn("newer than the release", options[1]["note"])

    def test_no_release_still_offers_the_branch(self):
        from fxcss.fetch import ref_options
        options = ref_options(self._info(None, None))
        self.assertEqual([o["ref"] for o in options], ["master"])


class SelectionTests(unittest.TestCase):
    def test_forms_accepted(self):
        from fxcss.cli import parse_selection
        self.assertEqual(parse_selection("1,3", 4), [0, 2])
        self.assertEqual(parse_selection("1 3", 4), [0, 2])
        self.assertEqual(parse_selection("all", 3), [0, 1, 2])
        self.assertEqual(parse_selection("", 3), [])
        self.assertEqual(parse_selection(None, 3), [])

    def test_bad_input_under_selects(self):
        # Out of range and unreadable tokens are dropped: this writes files
        # into a real profile, so a typo must never add something.
        from fxcss.cli import parse_selection
        self.assertEqual(parse_selection("9", 3), [])
        self.assertEqual(parse_selection("2,nonsense,99", 3), [1])
        self.assertEqual(parse_selection("2,2,1", 3), [0, 1])


class CompletionTests(unittest.TestCase):
    def _theme(self, td):
        theme = Path(td)
        (theme / "chrome").mkdir()
        (theme / "custom").mkdir()
        for name in ("compact-tabs", "theme-nord", "theme-dracula"):
            (theme / "custom" / f"{name}.css").write_text("x{}")
        return theme

    def test_subcommands_and_flags(self):
        from fxcss.complete import candidates, subcommands
        self.assertIn("install", subcommands())
        self.assertNotIn("__complete", subcommands())
        # a prefix shared by two commands offers both, and the shell decides
        self.assertEqual(candidates(["fxcss", "ins"], 1), ["inspect", "install"])
        self.assertEqual(candidates(["fxcss", "inst"], 1), ["install"])
        flags = candidates(["fxcss", "install", "--w"], 2)
        self.assertEqual(flags, ["--with"])

    def test_sheet_values_come_from_the_theme(self):
        from fxcss.complete import candidates
        with tempfile.TemporaryDirectory() as td:
            theme = self._theme(td)
            got = candidates(["fxcss", "install", str(theme), "--with", "theme-"], 4)
            self.assertEqual(got, ["theme-dracula", "theme-nord"])

    def test_sheet_values_are_comma_aware(self):
        from fxcss.complete import candidates
        with tempfile.TemporaryDirectory() as td:
            theme = self._theme(td)
            got = candidates(
                ["fxcss", "install", str(theme), "--with", "theme-nord,comp"], 4)
            # carries the part already typed, and does not re-offer the choice
            self.assertEqual(got, ["theme-nord,compact-tabs"])
            got = candidates(
                ["fxcss", "install", str(theme), "--with", "theme-nord,"], 4)
            self.assertNotIn("theme-nord,theme-nord", got)

    def test_sheet_combinations_complete_after_plus(self):
        from fxcss.complete import candidates
        cases = {
            "compact-tabs+theme-": ["compact-tabs+theme-dracula", "compact-tabs+theme-nord"],
            "compact-tabs+": ["compact-tabs+theme-dracula", "compact-tabs+theme-nord"],
            "compact-tabs+theme-nord+theme-": ["compact-tabs+theme-nord+theme-dracula"],
            "theme-nord+theme-n": [],
        }
        with tempfile.TemporaryDirectory() as td:
            theme = self._theme(td)
            for command, option in (("tweaks", "--combo"), ("shot", "--variants")):
                for current, expected in cases.items():
                    with self.subTest(option=option, current=current):
                        words = ["fxcss", command, "--theme", str(theme), option, current]
                        self.assertEqual(candidates(words, 5), expected)

    def test_sheet_combinations_preserve_comma_separated_captures(self):
        from fxcss.complete import candidates
        cases = {
            "theme-nord,compact-tabs+theme-": [
                "theme-nord,compact-tabs+theme-dracula",
                "theme-nord,compact-tabs+theme-nord"],
            "compact-tabs+theme-nord,theme-": [
                "compact-tabs+theme-nord,theme-dracula",
                "compact-tabs+theme-nord,theme-nord"],
            "compact-tabs+theme-nord,compact-tabs+theme-": [
                "compact-tabs+theme-nord,compact-tabs+theme-dracula"],
            "theme-nord,theme-": ["theme-nord,theme-dracula"],
        }
        with tempfile.TemporaryDirectory() as td:
            theme = self._theme(td)
            for command, option in (("tweaks", "--combo"), ("shot", "--variants")):
                for current, expected in cases.items():
                    with self.subTest(option=option, current=current):
                        words = ["fxcss", command, "--theme", str(theme), option, current]
                        self.assertEqual(candidates(words, 5), expected)

    def test_path_options_defer_to_the_shell(self):
        from fxcss.complete import candidates
        self.assertEqual(candidates(["fxcss", "shot", "--out", ""], 3), [])

    def test_never_raises(self):
        from fxcss.complete import complete_line
        for words, cword in ((["fxcss"], 99), ([], 0), (["fxcss", "--with"], 1)):
            self.assertIsInstance(complete_line(words, cword), list)

    def test_every_shell_has_a_script(self):
        from fxcss.complete import SHELLS, script
        for shell in SHELLS:
            self.assertIn("fxcss __complete", script(shell))
        self.assertIsNone(script("csh"))


class FocusCropTests(unittest.TestCase):
    """Crops must show what an option did, not the window it did it in."""

    def _mask(self, size, boxes):
        from PIL import Image, ImageDraw
        mask = Image.new("L", size, 0)
        draw = ImageDraw.Draw(mask)
        for box in boxes:
            draw.rectangle(box, fill=255)
        return mask

    def test_clusters_split_on_distance_and_merge_when_adjacent(self):
        from fxcss.tweaks import _clusters
        far = self._mask((400, 200), [(10, 10, 20, 20), (300, 150, 310, 160)])
        self.assertEqual(len(_clusters(far)), 2)
        touching = self._mask((400, 200), [(10, 10, 20, 20), (21, 10, 30, 20)])
        self.assertEqual(len(_clusters(touching)), 1)

    def test_repeated_change_crops_to_one_instance(self):
        # The tab-close-swap case: the same change on every tab. Cropping to
        # the union is the whole strip, which is what made these previews
        # useless -- the crop has to be a fraction of it.
        from fxcss.tweaks import focus_box
        size = (960, 360)
        boxes = [(x, 70, x + 10, 80) for x in range(120, 900, 150)]
        mask = self._mask(size, boxes)
        union = mask.getbbox()
        box = focus_box(mask, size)
        union_width = union[2] - union[0]
        crop_width = box[2] - box[0]
        self.assertLess(crop_width, union_width / 2)
        self.assertLessEqual(crop_width, size[0] * 0.62 + 1)

    def test_tight_change_is_padded_out_for_context(self):
        from fxcss.tweaks import FOCUS_MIN, focus_box
        size = (960, 360)
        box = focus_box(self._mask(size, [(500, 100, 516, 116)]), size)
        self.assertGreaterEqual(box[2] - box[0], FOCUS_MIN[0])
        self.assertGreaterEqual(box[3] - box[1], FOCUS_MIN[1])

    def test_box_stays_inside_the_image(self):
        from fxcss.tweaks import focus_box
        size = (960, 360)
        for spot in ((0, 0, 8, 8), (952, 352, 960, 360)):
            box = focus_box(self._mask(size, [spot]), size)
            self.assertGreaterEqual(box[0], 0)
            self.assertGreaterEqual(box[1], 0)
            self.assertLessEqual(box[2], size[0])
            self.assertLessEqual(box[3], size[1])

    def test_no_change_has_no_focus(self):
        from fxcss.tweaks import focus_box
        self.assertIsNone(focus_box(self._mask((100, 100), []), (100, 100)))

    def test_panels_scale_up_as_well_as_down(self):
        # The old code only shrank, so a correctly cropped 16px button still
        # reached the README at 16px.
        from PIL import Image
        from fxcss.tweaks import _fit
        self.assertEqual(_fit(Image.new("RGB", (100, 50)), 400).width, 300)
        self.assertEqual(_fit(Image.new("RGB", (900, 100)), 400).width, 400)
        self.assertEqual(_fit(Image.new("RGB", (400, 100)), 400).width, 400)


class ChromaSensitivityTests(unittest.TestCase):
    def test_chroma_only_shift_is_detected(self):
        # A blue-grey to peach tint changes channels by (+19, -4, -30): its
        # luminance delta is ~11, under the threshold, but any theme user
        # would see it. The per-channel max must catch it.
        from PIL import Image
        from fxcss.compare import diff_stats
        a = Image.new("RGB", (10, 10), (0xEA, 0xEE, 0xFB))
        b = Image.new("RGB", (10, 10), (0xFD, 0xEA, 0xDD))
        changed, total, _ = diff_stats(a, b)
        self.assertEqual((changed, total), (100, 100))


class VariantSpecTests(unittest.TestCase):
    def available(self):
        return {"a": Path("/t/a.css"), "b": Path("/t/b.css"), "c": Path("/t/c.css")}

    def test_all_and_singles(self):
        from fxcss.core import parse_variant_spec
        self.assertEqual(sorted(parse_variant_spec("all", self.available())), ["a", "b", "c"])
        self.assertEqual(parse_variant_spec("b", self.available()),
                         {"b": [Path("/t/b.css")]})

    def test_combo_loads_together(self):
        from fxcss.core import parse_variant_spec
        result = parse_variant_spec("a+c,b", self.available())
        self.assertEqual(result["a+c"], [Path("/t/a.css"), Path("/t/c.css")])
        self.assertEqual(result["b"], [Path("/t/b.css")])

    def test_unknown_names_raise_listing_available(self):
        from fxcss.core import parse_variant_spec
        with self.assertRaises(ValueError) as ctx:
            parse_variant_spec("a+nope,zap", self.available())
        self.assertIn("nope", str(ctx.exception))
        self.assertIn("zap", str(ctx.exception))
        self.assertIn("a, b, c", str(ctx.exception))

    def test_combo_slug_is_regex_escaped_in_allowlist(self):
        from fxcss.scaffold import variant_alternation
        self.assertRegex("variant-a+b", "^(?:" + variant_alternation([]).lstrip("|") + ")$")


class TweaksMarkdownTests(unittest.TestCase):
    def test_document_shape(self):
        from fxcss.tweaks import render_markdown
        entries = [
            {"slug": "compact-tabs", "sheets": [Path("/t/custom/compact-tabs.css")],
             "percent": 3.21, "image": "compact-tabs-diff.png"},
            {"slug": "a+b", "sheets": [Path("/t/custom/a.css"), Path("/t/custom/b.css")],
             "percent": 5.0, "image": "a+b-diff.png"},
            {"slug": "stale-one", "sheets": [Path("/t/custom/stale-one.css")],
             "percent": 0.0, "image": None},
        ]
        flags = [{"flag": "-c", "text": "Left hand side tab close button"}]
        md = render_markdown(Path("/t"), entries, flags, "153.0.3")
        self.assertIn("<details>", md)
        self.assertIn("changes 3.21% of the chrome", md)
        self.assertIn("a + b", md)                       # combo title humanised
        self.assertIn("changes nothing on current Firefox", md)
        self.assertIn("| `-c` | Left hand side tab close button |", md)
        self.assertIn("![before and after of compact-tabs](compact-tabs-diff.png)", md)
        # relative paths only -- the doc must be committable anywhere
        self.assertNotIn("/t/custom", md.replace("`custom/", ""))


class NewThemeTests(unittest.TestCase):
    def test_scaffolds_the_starter(self):
        from fxcss.scaffold import new_theme
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "my-theme"
            created = new_theme(target)
            self.assertIn(Path("chrome/userChrome.css"), created)
            self.assertIn(Path("custom/accent-red.css"), created)
            text = (target / "chrome/userChrome.css").read_text()
            self.assertIn("--demo-accent", text)

    def test_refuses_non_empty_target(self):
        from fxcss.scaffold import new_theme
        with tempfile.TemporaryDirectory() as td:
            target = Path(td)
            (target / "existing.txt").write_text("x")
            with self.assertRaises(FileExistsError):
                new_theme(target)

    def test_refuses_existing_file_without_changing_it(self):
        from fxcss.scaffold import new_theme
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "existing theme.css"
            target.write_text("/* preserve this */")
            with self.assertRaisesRegex(FileExistsError, "not a directory"):
                new_theme(target)
            self.assertEqual(target.read_text(), "/* preserve this */")

    def test_scaffolds_into_an_empty_directory(self):
        from fxcss.scaffold import new_theme
        with tempfile.TemporaryDirectory() as td:
            target = Path(td)
            created = new_theme(target)
            self.assertIn(Path("chrome/userChrome.css"), created)
            self.assertTrue((target / "chrome" / "userChrome.css").is_file())

    def test_cli_reports_existing_file_as_a_usage_error(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from fxcss import cli
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "existing theme.css"
            target.write_text("/* preserve this */")
            errors = StringIO()
            with redirect_stdout(StringIO()), redirect_stderr(errors):
                result = cli.main(["new", str(target)])
            self.assertEqual(result, 2)
            self.assertIn("error:", errors.getvalue())
            self.assertIn("not a directory", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            self.assertEqual(target.read_text(), "/* preserve this */")


class FirefoxDiscoveryTests(unittest.TestCase):
    def fake_apps(self, td, names):
        for name in names:
            macos = Path(td) / f"{name}.app" / "Contents" / "MacOS"
            macos.mkdir(parents=True)
            binary = macos / "firefox"
            binary.write_text("#!/bin/sh\n")
            binary.chmod(0o755)

    def test_labels(self):
        from fxcss.core import _label_for
        self.assertEqual(_label_for("Firefox"), "stable")
        self.assertEqual(_label_for("Firefox Nightly"), "nightly")
        self.assertEqual(_label_for("Firefox Developer Edition"), "developer")
        self.assertEqual(_label_for("FirefoxESR"), "esr")
        self.assertEqual(_label_for("LibreWolf"), "librewolf")
        self.assertIsNone(_label_for("Google Chrome"))

    def test_discovery_orders_and_dedupes(self):
        from fxcss.core import discover_firefoxes
        with tempfile.TemporaryDirectory() as td:
            self.fake_apps(td, ["Firefox Nightly", "Firefox", "LibreWolf"])
            builds = discover_firefoxes(extra_roots=[Path(td)])
            labels = [b["label"] for b in builds
                      if Path(td).resolve() in Path(b["path"]).parents]
            self.assertEqual(labels, ["stable", "nightly", "librewolf"])

    def test_channel_resolution_and_helpful_error(self):
        import os
        from fxcss.core import find_firefox
        with tempfile.TemporaryDirectory() as td:
            self.fake_apps(td, ["Firefox Nightly"])
            os.environ["FXCSS_FIREFOX_ROOTS"] = td
            try:
                path = find_firefox("nightly")
                self.assertIn("Firefox Nightly.app", path)
                with self.assertRaises(SystemExit) as ctx:
                    find_firefox("floorp")
                self.assertIn("nightly", str(ctx.exception))
            finally:
                del os.environ["FXCSS_FIREFOX_ROOTS"]


class MenuChoiceTests(unittest.TestCase):
    def test_parse_choice(self):
        from fxcss.cli import _parse_choice
        self.assertEqual(_parse_choice("", 3, 0), 0)       # Enter = default
        self.assertEqual(_parse_choice("2", 3, 0), 1)
        self.assertEqual(_parse_choice("9", 3, 0), 0)      # out of range
        self.assertEqual(_parse_choice("x", 3, 0), 0)      # nonsense
        self.assertEqual(_parse_choice(None, 3, 2), 2)


class PillowFreeCoreTests(unittest.TestCase):
    """Commands that do no image work must never touch PIL.

    Pillow is a required dependency, but fxcss still runs without it: from a
    checkout that was never installed, or after `pip install --no-deps`.

    This exact regression shipped once: css_references lived in catalogue.py,
    whose module header imports PIL, so `fxcss pick` crashed for anyone
    without Pillow.
    """

    def run_blocked(self, code):
        import subprocess, sys
        return subprocess.run(
            [sys.executable, "-c", "import sys; sys.modules['PIL'] = None; " + code],
            capture_output=True, text=True)

    def test_core_modules_import_without_pillow(self):
        result = self.run_blocked(
            "import fxcss.cli, fxcss.core, fxcss.audit, fxcss.probe, "
            "fxcss.fetch, fxcss.scaffold, fxcss.install, fxcss.omni; "
            "from fxcss.audit import css_references; print('ok')")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)

    def test_image_commands_explain_instead_of_crashing(self):
        result = self.run_blocked(
            "from fxcss.cli import main; "
            "import sys; sys.exit(main(['compare', '--base', 'a', '--head', 'b', "
            "'--out', 'c', '--platform', 'p']))")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("needs Pillow", result.stderr)
        self.assertIn("pipx inject fxcss pillow", result.stderr)


class PublishAllowlistCoverageTests(unittest.TestCase):
    """Every view core captures must survive the publish workflow's allowlist.

    The allowlist filters an untrusted artifact, so it is deliberately an
    enumeration rather than a pattern -- and an enumeration someone has to
    remember to extend is one that silently drops views, which is exactly what
    happened once: five newer views vanished from PR comments with no error
    anywhere. This closes that door by construction.
    """

    def view_names(self):
        from fxcss import capture
        source = (Path(__file__).parent.parent / "fxcss" / "core.py").read_text()
        # Match the names wherever they are written, not just as a literal
        # argument to _shot: views captured in a loop keep their names in a
        # tuple, and an earlier version of this guard silently skipped those --
        # which is the same class of gap it exists to catch.
        names = set(re.findall(r'"(extra-\d{2}-[a-z0-9-]+)"', source))
        for name in re.findall(r'f"\{mode\}-(\d{2}-[a-z0-9-]+)"', source):
            names.update({f"light-{name}", f"dark-{name}"})
        for name in re.findall(r'\("(\d{2}-[a-z0-9-]+)", "[a-z-]+"\)', source):
            names.update({f"light-{name}", f"dark-{name}"})
        return names | set(capture.expected_views())

    def rendered(self):
        from fxcss import scaffold
        template = (Path(__file__).parent.parent / "fxcss" / "templates"
                    / "pr-preview-publish.yml").read_text()
        return scaffold.render_template(template, "0", "", None)

    def test_every_captured_view_is_publishable(self):
        template = self.rendered()
        pattern = re.search(r"const NAME = /\^(.+?)\$/", template).group(1)
        names = self.view_names()
        self.assertGreaterEqual(len(names), 34, "view extraction looks broken")
        for name in sorted(names):
            with self.subTest(view=name):
                self.assertRegex(name + ".png", pattern,
                                 f"{name} is captured but the publish allowlist "
                                 f"drops it; add it to NAME in "
                                 f"templates/pr-preview-publish.yml")

    def test_head_only_views_are_surfaced(self):
        # A head-only capture (a variant the PR adds) has no diff image, so the
        # comment must pull it from summary.only_in_head -- otherwise the one
        # PR whose whole point is a new view reads as "no visual change".
        template = (Path(__file__).parent.parent / "fxcss" / "templates"
                    / "pr-preview-publish.yml").read_text()
        self.assertIn("s.only_in_head", template)
        self.assertIn("new in this PR", template)

    def test_every_extra_view_has_a_title(self):
        template = self.rendered()
        table = json.loads(re.search(r"const VIEWS = (\{.+?\});", template).group(1))
        titled = set(table)
        for name in sorted(self.view_names()):
            group = "scheme" if name.startswith(("light-", "dark-")) else "extra"
            key = group + ":" + name.split("-", 1)[1]
            with self.subTest(view=name):
                self.assertIn(key, titled,
                              f"{name} would appear in the PR comment as a raw "
                              f"slug; add it to TITLES")


class ToolbarSpecTests(unittest.TestCase):
    def parse(self, spec):
        from fxcss.core import parse_toolbar_spec
        return parse_toolbar_spec(spec)

    def test_move_remove_and_position(self):
        ops = self.parse("new-tab-button>nav-bar, -downloads-button, "
                         "home-button>nav-bar@2")
        self.assertEqual([o["op"] for o in ops], ["move", "remove", "move"])
        self.assertEqual(ops[0], {"op": "move", "widget": "new-tab-button",
                                  "area": "nav-bar", "position": None})
        self.assertEqual(ops[1]["widget"], "downloads-button")
        self.assertEqual(ops[2]["position"], 2)

    def test_order_is_preserved(self):
        # Positions are resolved against the arrangement as it stands when each
        # step runs, so reordering the ops would change the result.
        ops = self.parse("a>nav-bar@0, b>nav-bar@0")
        self.assertEqual([o["widget"] for o in ops], ["a", "b"])

    def test_whitespace_and_empties_are_tolerated(self):
        self.assertEqual(len(self.parse("  a>nav-bar ,, -b ,  ")), 2)
        self.assertEqual(self.parse(""), [])
        self.assertEqual(self.parse(None), [])

    def test_rejects_nonsense_with_a_usable_message(self):
        for spec, expected in (("new-tab-button", "widget>area"),
                               ("x>somewhere", "not a toolbar area"),
                               ("-", "no widget"),
                               (">nav-bar", "no widget"),
                               ("a>nav-bar@x", "not a position number")):
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError) as ctx:
                    self.parse(spec)
                self.assertIn(expected, str(ctx.exception))

    def test_default_arrangement_is_valid_and_small(self):
        from fxcss.core import DEFAULT_TOOLBAR, default_toolbar_ops
        ops = default_toolbar_ops()
        self.assertTrue(all(o["area"] == "nav-bar" for o in ops))
        # A longer list overflows the nav bar at the capture window width,
        # which hides the widgets the view exists to show.
        self.assertLessEqual(len(ops), 6, DEFAULT_TOOLBAR)


class ProfilesIniTests(unittest.TestCase):
    """profiles.ini fixtures modelled on real files, one shape per Firefox era.

    A wrong answer here does not crash anything -- it installs a theme into
    the profile the user does not use, which reads as 'fxcss did nothing'.
    """

    MODERN = """\
[Install4F96D1932A9F858E]
Default=Profiles/abcd1234.default-release
Locked=1

[Profile1]
Name=default
IsRelative=1
Path=Profiles/oldstyle.default
Default=1

[Profile0]
Name=default-release
IsRelative=1
Path=Profiles/abcd1234.default-release

[General]
StartWithLastProfile=1
Version=2
"""

    def parse(self, text):
        from fxcss.install import parse_profiles_ini
        return parse_profiles_ini(text)

    def pick(self, text):
        from fxcss.install import pick_default
        return pick_default(*self.parse(text))

    def test_install_section_beats_old_style_default_flag(self):
        # Firefox 67+ records the profile each installation opens in an
        # [Install*] section; the Default=1 flag is the pre-67 mechanism and
        # frequently points at a stale profile on upgraded machines.
        picked = self.pick(self.MODERN)
        self.assertEqual(picked["name"], "default-release")

    def test_locked_install_section_still_parses(self):
        profiles, install_defaults = self.parse(self.MODERN)
        self.assertEqual(install_defaults,
                         ["Profiles/abcd1234.default-release"])
        self.assertEqual(len(profiles), 2)

    def test_old_style_default_flag(self):
        picked = self.pick("[Profile0]\nName=a\nIsRelative=1\nPath=Profiles/a\n\n"
                           "[Profile1]\nName=b\nIsRelative=1\nPath=Profiles/b\n"
                           "Default=1\n")
        self.assertEqual(picked["name"], "b")

    def test_single_profile_needs_no_default_marker(self):
        picked = self.pick("[Profile0]\nName=only\nIsRelative=1\n"
                           "Path=Profiles/only.default\n")
        self.assertEqual(picked["name"], "only")

    def test_several_profiles_without_a_default_is_ambiguous(self):
        self.assertIsNone(
            self.pick("[Profile0]\nName=a\nIsRelative=1\nPath=Profiles/a\n\n"
                      "[Profile1]\nName=b\nIsRelative=1\nPath=Profiles/b\n"))

    def test_disagreeing_install_sections_are_ambiguous(self):
        # Two Firefox installations, two default profiles: guessing silently
        # would put the theme where the user did not mean it to go.
        self.assertIsNone(
            self.pick("[InstallAAA]\nDefault=Profiles/a\n\n"
                      "[InstallBBB]\nDefault=Profiles/b\n\n"
                      "[Profile0]\nName=a\nIsRelative=1\nPath=Profiles/a\n\n"
                      "[Profile1]\nName=b\nIsRelative=1\nPath=Profiles/b\n"))

    def test_absolute_path_profile_is_not_resolved_against_root(self):
        from fxcss.install import discover_profiles
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "profiles.ini").write_text(
                "[Profile0]\nName=portable\nIsRelative=0\n"
                "Path=/somewhere/else/profile\n", encoding="utf-8")
            (found,) = discover_profiles(roots=[root])
            self.assertEqual(found["path"], Path("/somewhere/else/profile"))
            self.assertTrue(found["default"])

    def test_relative_path_resolves_against_its_root(self):
        from fxcss.install import discover_profiles
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "profiles.ini").write_text(self.MODERN, encoding="utf-8")
            found = discover_profiles(roots=[root])
            by_name = {p["name"]: p for p in found}
            self.assertEqual(by_name["default-release"]["path"],
                             root / "Profiles" / "abcd1234.default-release")
            self.assertTrue(by_name["default-release"]["default"])
            self.assertFalse(by_name["default"]["default"])

    def test_missing_or_junk_ini_yields_no_profiles(self):
        from fxcss.install import discover_profiles
        self.assertEqual(self.parse("")[0], [])
        self.assertEqual(self.parse("; comment only\nnot ini at all\n")[0], [])
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(discover_profiles(roots=[Path(td)]), [])


class MatchProfileTests(unittest.TestCase):
    def profiles(self):
        return [{"name": "default-release", "path": Path("/r/Profiles/x.default-release"),
                 "root": Path("/r"), "default": True},
                {"name": "dev", "path": Path("/r/Profiles/y.dev"),
                 "root": Path("/r"), "default": False}]

    def test_matches_by_name_and_dir_name(self):
        from fxcss.install import match_profile
        self.assertEqual(match_profile(self.profiles(), "dev")["name"], "dev")
        self.assertEqual(
            match_profile(self.profiles(), "x.default-release")["name"],
            "default-release")

    def test_unknown_name_lists_what_exists(self):
        from fxcss.install import match_profile
        with self.assertRaises(ValueError) as ctx:
            match_profile(self.profiles(), "nope")
        self.assertIn("default-release", str(ctx.exception))

    def test_explicit_path_must_look_like_a_profile(self):
        # A typo'd --profile path must not become the place a theme lands.
        from fxcss.install import match_profile
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError) as ctx:
                match_profile([], td)
            self.assertIn("does not look like a Firefox profile",
                          str(ctx.exception))
            (Path(td) / "prefs.js").write_text("", encoding="utf-8")
            picked = match_profile([], td)
            self.assertEqual(picked["path"], Path(td))


class UserJsBlockTests(unittest.TestCase):
    def test_block_carries_the_stylesheet_pref(self):
        from fxcss.install import user_js_with_block, STYLESHEET_PREF
        text = user_js_with_block("", STYLESHEET_PREF)
        self.assertIn("toolkit.legacyUserProfileCustomizations.stylesheets",
                      text)
        self.assertIn("/* >>> fxcss install >>> */", text)

    def test_reinstall_replaces_rather_than_stacks(self):
        from fxcss.install import user_js_with_block
        once = user_js_with_block('user_pref("mine", 1);\n', "a();")
        twice = user_js_with_block(once, "b();")
        self.assertEqual(twice.count("/* >>> fxcss install >>> */"), 1)
        self.assertIn('user_pref("mine", 1);', twice)
        self.assertIn("b();", twice)
        self.assertNotIn("a();", twice)

    def test_strip_removes_block_and_keeps_the_rest(self):
        from fxcss.install import user_js_with_block, strip_user_js_block
        text = user_js_with_block('user_pref("mine", 1);\n', "theirs();")
        stripped = strip_user_js_block(text)
        self.assertEqual(stripped, 'user_pref("mine", 1);\n')

    def test_unclosed_block_is_left_alone(self):
        # Deleting from a lone BEGIN to EOF could take a user's own lines;
        # a duplicated pref is harmless where a lost one is not.
        from fxcss.install import strip_user_js_block
        text = ('/* >>> fxcss install >>> */\n'
                'user_pref("theirs", 1);\n'
                'user_pref("written-after", 1);\n')
        self.assertEqual(strip_user_js_block(text), text)


class VariantDestinationTests(unittest.TestCase):
    def test_import_site_names_the_spot(self):
        # WhiteSur's theme.css imports custom/<name>.css and relies on its
        # installer copying the sheet there; the import of a missing file
        # failing silently is the whole on/off mechanism.
        from fxcss.install import variant_destination
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            (chrome / "WhiteSur").mkdir(parents=True)
            (chrome / "WhiteSur" / "theme.css").write_text(
                '@import "custom/compact-tabs.css";\n', encoding="utf-8")
            self.assertEqual(
                variant_destination(chrome, "compact-tabs.css"),
                chrome / "WhiteSur" / "custom" / "compact-tabs.css")

    def test_unreferenced_sheet_has_no_destination(self):
        from fxcss.install import variant_destination
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text("#a { }\n", encoding="utf-8")
            self.assertIsNone(variant_destination(chrome, "compact-tabs.css"))

    def test_import_may_not_point_a_write_outside_chrome(self):
        from fxcss.install import variant_destination
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(
                '@import "../../evil/compact-tabs.css";\n', encoding="utf-8")
            self.assertIsNone(variant_destination(chrome, "compact-tabs.css"))


def _make_theme(root):
    """A miniature WhiteSur: an @import chain and a custom/ sheet it names."""
    theme = root / "theme"
    (theme / "chrome" / "WhiteSur").mkdir(parents=True)
    (theme / "chrome" / "userChrome.css").write_text(
        '@import "WhiteSur/theme.css";\n@import "customChrome.css";\n',
        encoding="utf-8")
    (theme / "chrome" / "WhiteSur" / "theme.css").write_text(
        '@import "custom/compact-tabs.css";\n#nav-bar { }\n',
        encoding="utf-8")
    (theme / "custom").mkdir()
    (theme / "custom" / "compact-tabs.css").write_text(
        ".tab { height: 28px; }\n", encoding="utf-8")
    (theme / "custom" / "loose-sheet.css").write_text(
        "#loose { }\n", encoding="utf-8")
    (theme / "configuration").mkdir()
    (theme / "configuration" / "user.js").write_text(
        'user_pref("svg.context-properties.content.enabled", true);\n',
        encoding="utf-8")
    return theme


def _make_profile(root):
    profile = root / "profile"
    (profile / "chrome").mkdir(parents=True)
    (profile / "chrome" / "userChrome.css").write_text(
        "/* the user's own */\n", encoding="utf-8")
    (profile / "prefs.js").write_text("", encoding="utf-8")
    (profile / "user.js").write_text('user_pref("mine", 1);\n',
                                     encoding="utf-8")
    return profile


class InstallThemeTests(unittest.TestCase):
    """Install into a fake profile directory -- pure filesystem, no Firefox."""

    def test_install_backs_up_records_and_enables(self):
        from fxcss.install import install_theme, read_manifest
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            result = install_theme(theme, profile, "o/n@v1",
                                   sheets=[theme / "custom" / "compact-tabs.css"],
                                   stamp="20260814120000")
            self.assertEqual(result["backup"], "chrome.backup-20260814120000")
            self.assertEqual(
                (profile / result["backup"] / "userChrome.css").read_text(),
                "/* the user's own */\n")
            # theme is in place, with the sheet where the @import expects it
            self.assertIn("WhiteSur/theme.css",
                          (profile / "chrome" / "userChrome.css").read_text())
            self.assertTrue((profile / "chrome" / "WhiteSur" / "custom"
                             / "compact-tabs.css").is_file())
            # the shipped-nowhere customChrome.css import resolves
            self.assertTrue((profile / "chrome" / "customChrome.css").is_file())
            user_js = (profile / "user.js").read_text()
            self.assertIn('user_pref("mine", 1);', user_js)
            self.assertIn("legacyUserProfileCustomizations", user_js)
            self.assertIn("svg.context-properties", user_js)
            manifest = read_manifest(profile)
            self.assertEqual(manifest["theme"], "o/n@v1")
            self.assertEqual(manifest["backup"], result["backup"])
            self.assertFalse(manifest["user_js_created"])
            self.assertIn("chrome/WhiteSur/custom/compact-tabs.css",
                          manifest["files"])

    def test_unreferenced_sheet_falls_back_to_an_import(self):
        from fxcss.install import install_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            install_theme(theme, profile, "o/n@v1",
                          sheets=[theme / "custom" / "loose-sheet.css"])
            self.assertTrue((profile / "chrome" / "custom"
                             / "loose-sheet.css").is_file())
            self.assertIn('@import "custom/loose-sheet.css";',
                          (profile / "chrome" / "userChrome.css").read_text())

    def test_two_installs_in_one_second_keep_both_backups(self):
        from fxcss.install import install_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            first = install_theme(theme, profile, "o/n@v1",
                                  stamp="20260814120000")
            second = install_theme(theme, profile, "o/n@v1",
                                   stamp="20260814120000")
            self.assertEqual(first["backup"], "chrome.backup-20260814120000")
            self.assertEqual(second["backup"], "chrome.backup-20260814120000-2")
            self.assertTrue((profile / first["backup"]).is_dir())
            self.assertTrue((profile / second["backup"]).is_dir())

    def test_missing_profile_or_theme_refuses(self):
        from fxcss.install import install_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = _make_theme(root)
            with self.assertRaises(RuntimeError):
                install_theme(theme, root / "no-such-profile", "x")
            profile = _make_profile(root)
            with self.assertRaises(RuntimeError):
                install_theme(root / "not-a-theme", profile, "x")


class UninstallThemeTests(unittest.TestCase):
    def installed(self, root):
        from fxcss.install import install_theme
        theme = _make_theme(root)
        profile = _make_profile(root)
        install_theme(theme, profile, "o/n@v1",
                      sheets=[theme / "custom" / "compact-tabs.css"],
                      stamp="20260814120000")
        return profile

    def test_uninstall_restores_the_backup_exactly(self):
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            summary = uninstall_theme(profile)
            self.assertGreater(summary["removed"], 0)
            self.assertEqual(summary["restored"],
                             "chrome.backup-20260814120000")
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "/* the user's own */\n")
            self.assertEqual(list(profile.glob("chrome.backup-*")), [])
            user_js = (profile / "user.js").read_text()
            self.assertEqual(user_js, 'user_pref("mine", 1);\n')

    def test_a_doctored_backup_path_is_ignored(self):
        import json
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = self.installed(root)
            precious = root / "precious"
            precious.mkdir()
            (precious / "keep.txt").write_text("mine\n", encoding="utf-8")
            manifest = profile / "chrome" / "fxcss-install.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            # Both fields name a directory uninstall may move over chrome/,
            # so both have to be refused.
            data["backup"] = "../precious"
            data["origin_backup"] = "../precious"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            summary = uninstall_theme(profile)
            # the outside directory stays put, nothing is "restored" from it
            self.assertTrue((precious / "keep.txt").is_file())
            self.assertIsNone(summary["restored"])

    def test_a_doctored_backup_cannot_displace_a_sound_origin(self):
        """Tampering with one field does not get to veto the other.

        `origin_backup` is what uninstall restores; a `backup` edited to point
        somewhere else must be ignored rather than allowed to abort the
        restore and strand the user's own chrome/ in a backup directory.
        """
        import json
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = self.installed(root)
            manifest = profile / "chrome" / "fxcss-install.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["backup"] = "/etc"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            summary = uninstall_theme(profile)
            self.assertEqual(summary["restored"],
                             "chrome.backup-20260814120000")
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "/* the user's own */\n")

    def test_files_the_user_added_survive_and_block_no_restore(self):
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            added = profile / "chrome" / "my-notes.css"
            added.write_text("/* added after install */\n", encoding="utf-8")
            summary = uninstall_theme(profile)
            self.assertTrue(added.is_file())
            self.assertEqual(summary["kept"], ["chrome/my-notes.css"])
            # the backup is not allowed to clobber the survivor
            self.assertIsNone(summary["restored"])
            self.assertTrue(
                (profile / "chrome.backup-20260814120000").is_dir())

    def test_without_manifest_nothing_is_deleted_or_restored(self):
        """A chrome/ with no manifest is the person's own state, whatever
        backups sit beside it: uninstall has nothing managed to remove and
        must not swap a theme backup back in over it."""
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            (profile / "chrome" / "fxcss-install.json").unlink()
            before = sorted(p.relative_to(profile).as_posix()
                            for p in profile.rglob("*") if p.is_file())
            summary = uninstall_theme(profile, stamp="20260814130000")
            self.assertTrue(summary["noop"])
            self.assertIsNone(summary["moved_aside"])
            self.assertIsNone(summary["restored"])
            self.assertEqual(summary["backups"], ["chrome.backup-20260814120000"])
            after = sorted(p.relative_to(profile).as_posix()
                           for p in profile.rglob("*") if p.is_file())
            self.assertEqual(before, after)
            self.assertFalse(list(profile.glob("chrome.removed-*")))

    def test_missing_chrome_with_backups_requires_explicit_rollback(self):
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            shutil.rmtree(profile / "chrome")
            summary = uninstall_theme(profile)
            self.assertTrue(summary["noop"])
            self.assertIsNone(summary["restored"])
            self.assertFalse((profile / "chrome").exists())
            self.assertTrue((profile / "chrome.backup-20260814120000").is_dir())

    def test_nothing_installed_is_a_noop_not_a_wipe(self):
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            (profile / "chrome").mkdir()
            original = profile / "chrome" / "userChrome.css"
            original.write_bytes(b"/* hand-made */\n")
            self.assertTrue(uninstall_theme(profile)["noop"])
            self.assertEqual(original.read_bytes(), b"/* hand-made */\n")

    def test_tampered_manifest_cannot_reach_outside_chrome(self):
        import json
        from fxcss.install import uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            outside = profile / "prefs.js"
            manifest = profile / "chrome" / "fxcss-install.json"
            data = json.loads(manifest.read_text())
            data["files"] += ["prefs.js", "../outside.txt", "/etc/passwd",
                              "chrome/../prefs.js"]
            manifest.write_text(json.dumps(data), encoding="utf-8")
            uninstall_theme(profile)
            self.assertTrue(outside.is_file())


class UninstallSafetyTests(unittest.TestCase):
    def test_an_edited_file_survives_without_a_backup(self):
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = root / "profile"
            profile.mkdir()
            install.install_theme(_make_theme(root), profile, "o/n@v1")
            edited = profile / "chrome" / "userChrome.css"
            edited.write_text("/* my edits */", encoding="utf-8")
            result = install.uninstall_theme(profile)
            self.assertEqual(edited.read_text(), "/* my edits */")
            self.assertIn("chrome/userChrome.css", result["kept"])
            self.assertIsNone(result["restored"])

    def test_modified_files_prevent_a_backup_from_clobbering_them(self):
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = _make_profile(root)
            first = install.install_theme(_make_theme(root), profile, "o/n@v1")
            edited = profile / "chrome" / "WhiteSur" / "theme.css"
            edited.write_text("/* changed by hand */", encoding="utf-8")
            result = install.uninstall_theme(profile)
            self.assertEqual(edited.read_text(), "/* changed by hand */")
            self.assertIsNone(result["restored"])
            self.assertTrue((profile / first["backup"]).is_dir())

    def test_files_without_hashes_are_preserved(self):
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = _make_profile(root)
            install.install_theme(_make_theme(root), profile, "o/n@v1")
            path = profile / "chrome" / install.MANIFEST_NAME
            manifest = json.loads(path.read_text())
            del manifest["digests"]
            path.write_text(json.dumps(manifest), encoding="utf-8")
            result = install.uninstall_theme(profile)
            self.assertEqual(result["removed"], 0)
            self.assertEqual(sorted(result["kept"]), sorted(manifest["files"]))

    def test_unreadable_recorded_files_are_preserved(self):
        from unittest.mock import patch
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = _make_profile(root)
            install.install_theme(_make_theme(root), profile, "o/n@v1")
            with patch("fxcss.install._digest", return_value=None):
                result = install.uninstall_theme(profile)
            self.assertEqual(result["removed"], 0)
            self.assertIn("chrome/userChrome.css", result["kept"])

    def test_upgrades_do_not_restore_a_theme_to_an_originally_empty_profile(self):
        from fxcss import install
        for existing_prefs in (None, 'user_pref("mine", 1);\n'):
            with self.subTest(existing_prefs=existing_prefs):
                with tempfile.TemporaryDirectory() as td:
                    root = Path(td)
                    theme = _make_theme(root)
                    profile = root / "profile"
                    profile.mkdir()
                    if existing_prefs is not None:
                        (profile / "user.js").write_text(existing_prefs)
                    manifest = install.install_theme(theme, profile, "o/n@v1")
                    for version in ("v2", "v3"):
                        manifest = install.install_theme(
                            theme, profile, f"o/n@{version}",
                            origin_backup=manifest["origin_backup"])
                    result = install.uninstall_theme(profile)
                    self.assertIsNone(result["restored"])
                    self.assertFalse((profile / "chrome").exists())
                    self.assertEqual(len(install.list_backups(profile)), 2)
                    if existing_prefs is None:
                        self.assertFalse((profile / "user.js").exists())
                    else:
                        self.assertEqual((profile / "user.js").read_text(),
                                         existing_prefs)

    def test_absent_origin_key_still_uses_the_legacy_backup(self):
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = _make_profile(root)
            manifest = install.install_theme(_make_theme(root), profile, "o/n@v1")
            path = profile / "chrome" / install.MANIFEST_NAME
            del manifest["origin_backup"]
            path.write_text(json.dumps(manifest), encoding="utf-8")
            result = install.uninstall_theme(profile)
            self.assertEqual(result["restored"], manifest["backup"])
            self.assertEqual((profile / "chrome" / "userChrome.css").read_text(),
                             "/* the user's own */\n")


class InstallFailureTests(unittest.TestCase):
    """Failures during preparation or activation must leave the profile intact."""

    def snapshot(self, root):
        return {path.relative_to(root).as_posix():
                path.read_bytes() if path.is_file() else None
                for path in root.rglob("*")}

    def test_partial_copy_failure_leaves_the_original_untouched(self):
        from unittest.mock import patch
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            before = self.snapshot(profile)

            def fail_copy(source, destination):
                destination.mkdir()
                (destination / "partial.css").write_text("partial")
                raise OSError("simulated copy failure")

            with patch("fxcss.install.shutil.copytree", side_effect=fail_copy):
                with self.assertRaisesRegex(RuntimeError, "simulated copy failure"):
                    install.install_theme(theme, profile, "o/n@v2")
            self.assertEqual(self.snapshot(profile), before)

    def test_optional_sheet_copy_failure_leaves_the_original_untouched(self):
        from unittest.mock import patch
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            before = self.snapshot(profile)
            with patch("fxcss.install.shutil.copy2", side_effect=OSError("copy failed")):
                with self.assertRaises(RuntimeError):
                    install.install_theme(theme, profile, "o/n@v2", sheets=[
                        theme / "custom" / "loose-sheet.css"])
            self.assertEqual(self.snapshot(profile), before)

    def test_prefs_and_manifest_write_failures_leave_the_original_untouched(self):
        from unittest.mock import patch
        from fxcss import install
        write_text, write_bytes = Path.write_text, Path.write_bytes
        for filename in ("user.js", install.MANIFEST_NAME):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                theme, profile = _make_theme(root), _make_profile(root)
                before = self.snapshot(profile)

                def failing(original):
                    def fail_write(path, *args, **kwargs):
                        if path.name == filename:
                            raise OSError("simulated write failure")
                        return original(path, *args, **kwargs)
                    return fail_write

                # user.js is written as bytes, so its exact contents survive.
                with patch.object(Path, "write_text", failing(write_text)), \
                        patch.object(Path, "write_bytes", failing(write_bytes)):
                    with self.assertRaisesRegex(RuntimeError, "simulated write failure"):
                        install.install_theme(theme, profile, "o/n@v2")
                self.assertEqual(self.snapshot(profile), before)

    def test_failed_activation_restores_the_previous_chrome(self):
        from unittest.mock import patch
        from fxcss import install
        rename = Path.rename
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            before = self.snapshot(profile)

            def fail_activation(path, destination):
                if path.name == "chrome" and path.parent.name.startswith(".fxcss-install-"):
                    raise OSError("simulated activation failure")
                return rename(path, destination)

            with patch.object(Path, "rename", fail_activation):
                with self.assertRaisesRegex(RuntimeError, "simulated activation failure"):
                    install.install_theme(theme, profile, "o/n@v2")
            self.assertEqual(self.snapshot(profile), before)

    def test_failed_prefs_swap_restores_both_empty_and_existing_profiles(self):
        from unittest.mock import patch
        from fxcss import install
        for empty in (False, True):
            for error in (OSError("simulated prefs failure"), KeyboardInterrupt()):
                with self.subTest(empty=empty, error=type(error).__name__):
                    with tempfile.TemporaryDirectory() as td:
                        root = Path(td)
                        theme = _make_theme(root)
                        profile = root / "profile" if empty else _make_profile(root)
                        profile.mkdir(exist_ok=True)
                        before = self.snapshot(profile)
                        expected = RuntimeError if isinstance(error, OSError) else KeyboardInterrupt
                        with patch.object(Path, "replace", side_effect=error):
                            with self.assertRaises(expected):
                                install.install_theme(theme, profile, "o/n@v2")
                        self.assertEqual(self.snapshot(profile), before)

    def test_a_failed_restore_keeps_the_original_backup_and_names_it(self):
        from unittest.mock import patch
        from fxcss import install
        rename = Path.rename
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            original_prefs = (profile / "user.js").read_bytes()

            def fail_restore(path, destination):
                if path.name.startswith("chrome.backup-"):
                    raise OSError("simulated restore failure")
                return rename(path, destination)

            with patch.object(Path, "rename", fail_restore), patch.object(
                    Path, "replace", side_effect=OSError("prefs swap failed")):
                with self.assertRaisesRegex(RuntimeError, "previous theme is kept at"):
                    install.install_theme(theme, profile, "o/n@v2", stamp="123")
            self.assertEqual(
                (profile / "chrome.backup-123" / "userChrome.css").read_text(),
                "/* the user's own */\n")
            self.assertEqual((profile / "user.js").read_bytes(), original_prefs)


class LayeredStylesheetTests(unittest.TestCase):
    def test_base_contents_and_relative_paths_survive_wrapping(self):
        from fxcss.core import layer_stylesheets
        with tempfile.TemporaryDirectory() as td:
            entry = Path(td) / "userChrome.css"
            contents = (b'@charset "UTF-8";\r\n@import "nested/base.css";\r\n'
                        b'@namespace xul url("urn:xul");\r\n'
                        b':root { background: url("images/bg.svg"); }\r\n')
            entry.write_bytes(contents)
            layer_stylesheets(entry, ["custom/a.css", "custom/b.css"])
            self.assertEqual((entry.parent / "fxcss-base-userChrome.css").read_bytes(), contents)
            self.assertEqual(re.findall(r'@import "([^"]+)";', entry.read_text()),
                             ["fxcss-base-userChrome.css", "custom/a.css", "custom/b.css"])
            self.assertNotIn("@namespace", entry.read_text())

    def test_existing_base_filename_is_never_overwritten(self):
        from fxcss.core import layer_stylesheets
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "fxcss-base-userChrome.css").write_text("/* belongs to theme */")
            entry = root / "userChrome.css"
            entry.write_text("/* base */")
            layer_stylesheets(entry, ["option.css"])
            self.assertEqual((root / "fxcss-base-userChrome.css").read_text(),
                             "/* belongs to theme */")
            self.assertEqual((root / "fxcss-base-userChrome-2.css").read_text(), "/* base */")

    def test_install_records_the_wrapper_base_and_optional_sheet(self):
        from fxcss import install
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = _make_theme(root), _make_profile(root)
            before = (theme / "chrome" / "userChrome.css").read_bytes()
            manifest = install.install_theme(theme, profile, "o/n@v1", sheets=[
                theme / "custom" / "loose-sheet.css"])
            self.assertIn("chrome/fxcss-base-userChrome.css", manifest["files"])
            self.assertIn("chrome/custom/loose-sheet.css", manifest["files"])
            self.assertEqual(install.drift(profile)["modified"], [])
            self.assertEqual((theme / "chrome" / "userChrome.css").read_bytes(), before)


class ParseThemeIdTests(unittest.TestCase):
    """A schema-1 manifest's only record of the theme is one string.

    Taking it apart is what lets an old install still be described, so the
    shapes it can hold are pinned here. What the string cannot say -- whether
    the ref was a tag or a branch -- must come back as "unknown" rather than
    as a plausible default.
    """

    def test_owner_name_ref(self):
        from fxcss.install import parse_theme_id
        got = parse_theme_id("AdamXweb/WhiteSurFirefoxThemeMacOS@v2.0.0")
        self.assertEqual(got["kind"], "github")
        self.assertEqual(got["owner"], "AdamXweb")
        self.assertEqual(got["name"], "WhiteSurFirefoxThemeMacOS")
        self.assertEqual(got["ref"], "v2.0.0")
        self.assertEqual(got["ref_kind"], "unknown")

    def test_a_ref_may_hold_slashes(self):
        from fxcss.install import parse_theme_id
        got = parse_theme_id("o/n@release/2026-08")
        self.assertEqual((got["kind"], got["ref"]), ("github", "release/2026-08"))

    def test_absolute_path_is_a_local_install(self):
        from fxcss.install import parse_theme_id
        got = parse_theme_id("/Users/me/themes/WhiteSur")
        self.assertEqual(got["kind"], "local")
        self.assertEqual(got["path"], "/Users/me/themes/WhiteSur")

    def test_unreadable_stays_unknown(self):
        from fxcss.install import parse_theme_id
        for text in ("", None, "just-a-name", "o/n"):
            self.assertEqual(parse_theme_id(text)["kind"], "unknown", text)


class ManifestNormalisationTests(unittest.TestCase):
    """Old and tampered manifests both have to come back in one shape."""

    def _write(self, profile, data):
        (profile / "chrome").mkdir(parents=True, exist_ok=True)
        (profile / "chrome" / "fxcss-install.json").write_text(
            json.dumps(data), encoding="utf-8")

    def test_schema_1_is_filled_out_in_memory(self):
        from fxcss.install import read_manifest
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            raw = {"theme": "o/n@v1", "installed": "2026-01-01 00:00:00",
                   "backup": "chrome.backup-1", "user_js_created": False,
                   "sheets": ["compact-tabs"], "files": ["chrome/a.css"]}
            self._write(profile, raw)
            got = read_manifest(profile)
            self.assertEqual(got["schema"], 1)
            self.assertEqual(got["source"]["owner"], "o")
            self.assertEqual(got["origin_backup"], "chrome.backup-1")
            self.assertEqual(got["digests"], {})
            # and the file itself is left exactly as it was found
            on_disk = json.loads(
                (profile / "chrome" / "fxcss-install.json").read_text())
            self.assertEqual(on_disk, raw)

    def test_wrong_types_degrade_rather_than_crash(self):
        from fxcss.install import read_manifest
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            self._write(profile, {"theme": "o/n@v1", "schema": "two",
                                  "source": "not-a-dict", "files": "nope",
                                  "sheets": 7, "digests": ["no"]})
            got = read_manifest(profile)
            self.assertEqual(got["schema"], 1)
            self.assertEqual(got["source"]["kind"], "github")
            self.assertEqual((got["files"], got["sheets"], got["digests"]),
                             ([], [], {}))

    def test_a_list_at_the_top_level_is_not_a_manifest(self):
        from fxcss.install import read_manifest
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            (profile / "chrome").mkdir()
            (profile / "chrome" / "fxcss-install.json").write_text(
                "[1, 2, 3]", encoding="utf-8")
            self.assertIsNone(read_manifest(profile))


class DriftTests(unittest.TestCase):
    """What changed in chrome/ after the install that recorded it."""

    def installed(self, root):
        from fxcss.install import install_theme
        theme = _make_theme(root)
        profile = _make_profile(root)
        install_theme(theme, profile, "o/n@v1", stamp="20260814120000")
        return profile

    def test_a_clean_install_has_not_drifted(self):
        from fxcss.install import drift
        with tempfile.TemporaryDirectory() as td:
            got = drift(self.installed(Path(td)))
            self.assertEqual((got["modified"], got["missing"], got["extra"]),
                             ([], [], []))
            self.assertGreater(got["checked"], 0)

    def test_edits_additions_and_deletions_are_each_named(self):
        from fxcss.install import drift
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            (profile / "chrome" / "userChrome.css").write_text(
                "/* edited by hand */\n", encoding="utf-8")
            (profile / "chrome" / "mine.css").write_text("#a{}\n",
                                                         encoding="utf-8")
            (profile / "chrome" / "WhiteSur" / "theme.css").unlink()
            got = drift(profile)
            self.assertEqual(got["modified"], ["chrome/userChrome.css"])
            self.assertEqual(got["missing"], ["chrome/WhiteSur/theme.css"])
            self.assertEqual(got["extra"], ["chrome/mine.css"])

    def test_the_manifest_itself_is_not_an_addition(self):
        from fxcss.install import drift
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(drift(self.installed(Path(td)))["extra"], [])

    def test_without_digests_nothing_is_claimed(self):
        """Schema 1 recorded no hashes, so "unchanged" is not knowable.

        The danger is the opposite answer: reporting a hand-edited profile as
        clean would let an upgrade overwrite work without warning.
        """
        from fxcss.install import drift
        with tempfile.TemporaryDirectory() as td:
            profile = self.installed(Path(td))
            path = profile / "chrome" / "fxcss-install.json"
            data = json.loads(path.read_text())
            del data["digests"]
            path.write_text(json.dumps(data), encoding="utf-8")
            (profile / "chrome" / "userChrome.css").write_text(
                "/* edited */\n", encoding="utf-8")
            got = drift(profile)
            self.assertEqual(got["checked"], 0)
            self.assertEqual(got["modified"], [])

    def test_no_manifest_means_no_answer(self):
        from fxcss.install import drift
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(drift(Path(td))["checked"], 0)


class SafeBackupNameTests(unittest.TestCase):
    """The manifest names a directory that gets moved over chrome/."""

    def test_a_plain_backup_name_is_allowed(self):
        from fxcss.install import safe_backup_name
        self.assertEqual(safe_backup_name("chrome.backup-20260814120000"),
                         "chrome.backup-20260814120000")

    def test_traversal_absolute_and_lookalikes_are_refused(self):
        from fxcss.install import safe_backup_name
        for bad in ("../chrome.backup-1", "/tmp/chrome.backup-1",
                    "chrome.backup-1/../..", "prefs.js", "chrome", "", None,
                    12, "chrome.removed-1"):
            self.assertIsNone(safe_backup_name(bad), bad)


class OriginBackupTests(unittest.TestCase):
    """After an upgrade, `uninstall` must still reach the *original* chrome/.

    Upgrades move each previous install aside, so the newest chrome.backup-*
    holds the last version of the theme rather than what the user had before
    fxcss arrived. Restoring the newest would hand someone an old copy of the
    theme and call it their own files back.
    """

    def test_uninstall_restores_the_origin_not_the_newest(self):
        from fxcss.install import install_theme, uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = _make_theme(root)
            profile = _make_profile(root)
            first = install_theme(theme, profile, "o/n@v1",
                                  stamp="20260814120000")
            origin = first["backup"]
            # what an upgrade does: keep the origin, back the theme up again
            install_theme(theme, profile, "o/n@v2", stamp="20260815120000",
                          origin_backup=origin)
            summary = uninstall_theme(profile)
            self.assertEqual(summary["restored"], origin)
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "/* the user's own */\n")

    def test_a_first_install_is_its_own_origin(self):
        from fxcss.install import install_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result = install_theme(_make_theme(root), _make_profile(root),
                                   "o/n@v1", stamp="20260814120000")
            self.assertEqual(result["origin_backup"], result["backup"])

    def test_a_profile_with_no_chrome_has_no_origin(self):
        from fxcss.install import install_theme
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = root / "clean"
            profile.mkdir()
            (profile / "prefs.js").write_text("", encoding="utf-8")
            result = install_theme(_make_theme(root), profile, "o/n@v1")
            self.assertIsNone(result["origin_backup"])


class UpdateStateTests(unittest.TestCase):
    """Five outcomes, because "cannot tell" is not "up to date"."""

    RELEASED = {"release": {"tag": "v2.0.0", "date": "2026-08-16"},
                "default_branch": "main",
                "commit": {"sha": "abc1234", "message": "tweak the tabs"}}

    def test_a_tracked_release_that_moved_on(self):
        from fxcss.fetch import update_state
        got = update_state({"kind": "github", "ref_kind": "release",
                            "ref": "v1.0.0"}, self.RELEASED)
        self.assertEqual((got["state"], got["ref"]), ("available", "v2.0.0"))

    def test_a_tracked_release_at_the_newest_tag(self):
        from fxcss.fetch import update_state
        got = update_state({"kind": "github", "ref_kind": "release",
                            "ref": "v2.0.0"}, self.RELEASED)
        self.assertEqual(got["state"], "current")

    def test_a_branch_compares_the_commit_not_the_name(self):
        from fxcss.fetch import update_state
        source = {"kind": "github", "ref_kind": "branch", "ref": "main",
                  "resolved": "abc1234"}
        self.assertEqual(update_state(source, self.RELEASED)["state"],
                         "current")
        moved = dict(source, resolved="0000000")
        self.assertEqual(update_state(moved, self.RELEASED)["state"],
                         "available")

    def test_an_explicit_ref_is_pinned_not_behind(self):
        from fxcss.fetch import update_state
        got = update_state({"kind": "github", "ref_kind": "explicit",
                            "ref": "v1.0.0"}, self.RELEASED)
        self.assertEqual(got["state"], "pinned")

    def test_an_unrecorded_ref_kind_is_not_reported_as_current(self):
        from fxcss.fetch import update_state
        got = update_state({"kind": "github", "ref_kind": "unknown",
                            "ref": "v2.0.0"}, self.RELEASED)
        self.assertEqual(got["state"], "unknown")

    def test_local_and_missing_sources(self):
        from fxcss.fetch import update_state
        self.assertEqual(
            update_state({"kind": "local", "path": "/x"}, {})["state"],
            "unsupported")
        self.assertEqual(update_state({}, {})["state"], "unknown")
        self.assertEqual(update_state(None, {})["state"], "unknown")

    def test_a_theme_with_no_releases_is_not_current(self):
        from fxcss.fetch import update_state
        got = update_state({"kind": "github", "ref_kind": "release",
                            "ref": "v1.0.0"}, {"release": None})
        self.assertEqual(got["state"], "unknown")


class InstallSourceTests(unittest.TestCase):
    """`ref_kind` is settled where it is known, and never inferred later."""

    INFO = {"release": {"tag": "v2.0.0"}, "default_branch": "main",
            "commit": {"sha": "abc1234", "full_sha": "abc1234" + "0" * 33}}

    def test_a_release_tag_is_recorded_as_a_release(self):
        from fxcss.cli import _install_source
        got = _install_source("o", "n", "v2.0.0", self.INFO, explicit=False)
        self.assertEqual(got["ref_kind"], "release")
        self.assertEqual(got["resolved"], "v2.0.0")

    def test_a_branch_resolves_to_the_commit_it_pointed_at(self):
        from fxcss.cli import _install_source
        got = _install_source("o", "n", "main", self.INFO, explicit=False)
        self.assertEqual(got["ref_kind"], "branch")
        self.assertEqual(got["resolved"], "abc1234" + "0" * 33)

    def test_an_explicit_ref_says_so_without_a_lookup(self):
        from fxcss.cli import _install_source
        got = _install_source("o", "n", "v1.0.0", None, explicit=True)
        self.assertEqual(got["ref_kind"], "explicit")


class BackupOrderTests(unittest.TestCase):
    """Which backup "the newest" means decides what a rollback restores."""

    def test_spare_copies_sort_numerically_not_as_text(self):
        from fxcss.install import _backup_key
        names = ["chrome.backup-20260814120000",
                 "chrome.backup-20260814120000-2",
                 "chrome.backup-20260814120000-10",
                 "chrome.backup-20260813120000"]
        self.assertEqual(sorted(names, key=_backup_key), [
            "chrome.backup-20260813120000",
            "chrome.backup-20260814120000",
            "chrome.backup-20260814120000-2",
            "chrome.backup-20260814120000-10",
        ])


class ListBackupsTests(unittest.TestCase):
    """A backup can say what it holds, because the manifest travels with it."""

    def test_backups_describe_themselves_and_the_original_does_not(self):
        from fxcss.install import install_theme, list_backups
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = _make_theme(root)
            profile = _make_profile(root)
            first = install_theme(theme, profile, "o/n@v1",
                                  stamp="20260814120000")
            install_theme(theme, profile, "o/n@v2", stamp="20260815120000",
                          origin_backup=first["backup"])
            backups = list_backups(profile)
            self.assertEqual([b["theme"] for b in backups], ["o/n@v1", None])
            self.assertEqual(backups[-1]["name"], first["backup"])

    def test_stray_directories_are_not_offered_as_backups(self):
        from fxcss.install import list_backups
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            (profile / "chrome.backup-20260814120000").mkdir()
            (profile / "chrome.removed-20260814120000").mkdir()
            (profile / "chrome.backup-notes.txt").write_text("x")
            names = [b["name"] for b in list_backups(profile)]
            self.assertEqual(names, ["chrome.backup-20260814120000"])


class RollbackTests(unittest.TestCase):

    def two_versions(self, root):
        from fxcss.install import install_theme
        theme = _make_theme(root)
        profile = _make_profile(root)
        first = install_theme(theme, profile, "o/n@v1",
                              stamp="20260814120000")
        second = install_theme(theme, profile, "o/n@v2",
                               stamp="20260815120000",
                               origin_backup=first["backup"])
        return profile, first, second

    def test_rollback_restores_the_previous_version(self):
        from fxcss.install import read_manifest, rollback_to
        with tempfile.TemporaryDirectory() as td:
            profile, _, second = self.two_versions(Path(td))
            summary = rollback_to(profile, second["backup"],
                                  stamp="20260816120000")
            self.assertEqual(summary["restored"], second["backup"])
            self.assertEqual(read_manifest(profile)["theme"], "o/n@v1")

    def test_what_was_installed_becomes_a_backup_so_it_is_undoable(self):
        from fxcss.install import read_manifest, rollback_to
        with tempfile.TemporaryDirectory() as td:
            profile, _, second = self.two_versions(Path(td))
            summary = rollback_to(profile, second["backup"],
                                  stamp="20260816120000")
            forward = summary["moved_aside"]
            self.assertTrue((profile / forward).is_dir())
            rollback_to(profile, forward, stamp="20260817120000")
            self.assertEqual(read_manifest(profile)["theme"], "o/n@v2")

    def test_the_origin_carries_through_a_rollback(self):
        """Rolling back must not strand the user's own files.

        The restored manifest is the older one, which already names the
        origin; the risk is a rollback that rewrites or drops it.
        """
        from fxcss.install import read_manifest, rollback_to, uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile, first, second = self.two_versions(Path(td))
            rollback_to(profile, second["backup"], stamp="20260816120000")
            self.assertEqual(read_manifest(profile)["origin_backup"],
                             first["backup"])
            uninstall_theme(profile)
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "/* the user's own */\n")

    def test_rolling_back_to_the_original_takes_the_prefs_with_it(self):
        from fxcss.install import install_theme, rollback_to
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = _make_theme(root)
            profile = _make_profile(root)
            result = install_theme(theme, profile, "o/n@v1",
                                   stamp="20260814120000")
            summary = rollback_to(profile, result["backup"],
                                  stamp="20260815120000")
            self.assertEqual(summary["user_js"], "removed")
            # the profile's own pref survives; only the fxcss block goes
            self.assertEqual((profile / "user.js").read_text(),
                             'user_pref("mine", 1);\n')
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "/* the user's own */\n")

    def test_a_version_that_recorded_no_prefs_is_reported_not_invented(self):
        from fxcss.install import rollback_to
        with tempfile.TemporaryDirectory() as td:
            profile, _, second = self.two_versions(Path(td))
            stale = profile / second["backup"] / "fxcss-install.json"
            data = json.loads(stale.read_text())
            del data["user_js_block"]
            stale.write_text(json.dumps(data), encoding="utf-8")
            before = (profile / "user.js").read_text()
            summary = rollback_to(profile, second["backup"],
                                  stamp="20260816120000")
            self.assertEqual(summary["user_js"], "unknown")
            self.assertEqual((profile / "user.js").read_text(), before)

    def test_a_backup_outside_the_profile_is_refused(self):
        from fxcss.install import rollback_to
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile, _, _ = self.two_versions(root)
            for bad in ("../elsewhere", "/etc", "chrome", "chrome.removed-1"):
                with self.assertRaises(RuntimeError):
                    rollback_to(profile, bad)
            self.assertTrue((profile / "chrome" / "userChrome.css").is_file())


class PruneBackupsTests(unittest.TestCase):

    def _stack(self, profile, count):
        """Backups of themes fxcss installed: each holds that install's manifest."""
        for i in range(count):
            backup = profile / f"chrome.backup-2026081412000{i}"
            backup.mkdir(parents=True)
            (backup / "fxcss-install.json").write_text(
                json.dumps({"theme": f"o/n@v{i}"}), encoding="utf-8")

    def test_keeps_the_newest_and_never_the_protected_one(self):
        from fxcss.install import prune_backups
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            self._stack(profile, 5)
            origin = "chrome.backup-20260814120000"
            removed = prune_backups(profile, keep=2, protect=[origin])
            left = sorted(p.name for p in profile.glob("chrome.backup-*"))
            self.assertIn(origin, left)
            self.assertEqual(left, [origin,
                                    "chrome.backup-20260814120003",
                                    "chrome.backup-20260814120004"])
            self.assertEqual(len(removed), 2)

    def test_the_protected_backup_does_not_use_up_the_allowance(self):
        """`--keep 2` means two besides the original, not one plus it."""
        from fxcss.install import prune_backups
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            self._stack(profile, 4)
            prune_backups(profile, keep=2,
                          protect=["chrome.backup-20260814120000"])
            self.assertEqual(len(list(profile.glob("chrome.backup-*"))), 3)

    def test_none_prunes_nothing(self):
        from fxcss.install import prune_backups
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            self._stack(profile, 4)
            self.assertEqual(prune_backups(profile, keep=None), [])
            self.assertEqual(len(list(profile.glob("chrome.backup-*"))), 4)


class SheetContinuityTests(unittest.TestCase):
    """An option that vanishes between versions must not vanish quietly."""

    def variants(self, *names):
        return [Path("custom") / f"{name}.css" for name in names]

    def test_a_renamed_sheet_is_reported_missing(self):
        from fxcss.fetch import sheet_continuity
        got = sheet_continuity(["theme-nord", "compact-tabs"],
                               self.variants("compact-tabs", "theme-nordic"))
        self.assertEqual(got["missing"], ["theme-nord"])
        self.assertEqual([s.stem for s in got["kept"]], ["compact-tabs"])

    def test_matching_ignores_case_and_survives_no_sheets(self):
        from fxcss.fetch import sheet_continuity
        got = sheet_continuity(["Compact-Tabs"], self.variants("compact-tabs"))
        self.assertEqual((got["missing"], len(got["kept"])), ([], 1))
        self.assertEqual(sheet_continuity([], self.variants("a")),
                         {"kept": [], "missing": []})
        self.assertEqual(sheet_continuity(None, []),
                         {"kept": [], "missing": []})


class DeclarationsTests(unittest.TestCase):
    """The parser only has to answer "does this sheet set that, there"."""

    def parse(self, text):
        from fxcss.sheets import declarations
        return declarations(text)

    def test_selector_lists_land_under_every_selector(self):
        got = self.parse("a, b { color: red; }")
        self.assertEqual(got, {((), "a", "color"): "red",
                               ((), "b", "color"): "red"})

    def test_comments_are_not_css_even_when_they_hold_braces(self):
        got = self.parse("/* } .fake { color: blue; */ .real { color: red }")
        self.assertEqual(got, {((), ".real", "color"): "red"})

    def test_a_media_query_is_part_of_the_address(self):
        got = self.parse("""
            :root { --x: 1px }
            @media (-moz-platform: windows) { :root { --x: 2px } }
        """)
        self.assertEqual(got[((), ":root", "--x")], "1px")
        self.assertEqual(
            got[(("@media (-moz-platform: windows)",), ":root", "--x")],
            "2px")

    def test_braces_and_semicolons_inside_strings_are_text(self):
        got = self.parse('.a { content: "}; color: blue"; color: red }')
        self.assertEqual(got, {((), ".a", "content"): '"}; color: blue"',
                               ((), ".a", "color"): "red"})

    def test_a_last_declaration_needs_no_semicolon(self):
        self.assertEqual(self.parse(".a { color: red }"),
                         {((), ".a", "color"): "red"})

    def test_top_level_at_rules_are_not_declarations(self):
        got = self.parse('@namespace url("http://x");\n'
                         '@import "other.css";\n.a { color: red }')
        self.assertEqual(got, {((), ".a", "color"): "red"})

    def test_importance_is_part_of_the_value(self):
        got = self.parse(".a { color: red !important }")
        self.assertEqual(got[((), ".a", "color")], "red !important")

    def test_whitespace_never_changes_the_answer(self):
        self.assertEqual(self.parse(".a>.b{color:red}"),
                         self.parse("  .a > .b  {\n  color :  red ;\n}\n"))


class OverlapTests(unittest.TestCase):
    """Alternatives, subsumed, overlap — and the difference between them."""

    def verdict(self, a, b):
        from fxcss.sheets import declarations, overlap, verdict
        return verdict(overlap(("a", declarations(a)), ("b", declarations(b))))

    def test_same_ground_different_values_are_alternatives(self):
        """The colour-theme case, which is what this exists for."""
        a = ":root { --bg: #111; --fg: #eee; --accent: #a00 }"
        b = ":root { --bg: #222; --fg: #ddd; --accent: #0a0 }"
        self.assertEqual(self.verdict(a, b), "alternatives")

    def test_agreeing_sheets_are_not_in_conflict(self):
        """Identical declarations compete for nothing.

        This is the case a conflicting-count metric gets right and a
        shared-count metric alone would not.
        """
        a = ":root { --bg: #111; --fg: #eee }"
        self.assertEqual(self.verdict(a, a), "")

    def test_partly_agreeing_palettes_are_still_alternatives(self):
        """Two palettes sharing a few exact colours are not thereby milder.

        Measured on WhiteSur: theme-nord and theme-dracula set the same 122
        declarations but only 87 differ, so judging by differences alone put
        them under the threshold and let both install.
        """
        a = ":root { --bg: #111; --fg: #eee; --edge: #777; --line: #777 }"
        b = ":root { --bg: #222; --fg: #ddd; --edge: #777; --line: #777 }"
        self.assertEqual(self.verdict(a, b), "alternatives")

    def test_a_small_sheet_swallowed_by_a_big_one_is_subsumed(self):
        small = ".tab { height: 28px }"
        big = (".tab { height: 40px }\n.x{a:1}\n.y{b:2}\n.z{c:3}\n"
               ".w{d:4}\n.v{e:5}")
        self.assertEqual(self.verdict(small, big), "subsumed")

    def test_sheets_that_merely_disagree_somewhere_are_overlap(self):
        a = ".tab { height: 28px }\n.a{p:1}\n.b{p:1}\n.c{p:1}\n.d{p:1}"
        b = ".tab { height: 40px }\n.e{p:1}\n.f{p:1}\n.g{p:1}\n.h{p:1}"
        self.assertEqual(self.verdict(a, b), "overlap")

    def test_disjoint_sheets_say_nothing(self):
        self.assertEqual(self.verdict(".a { color: red }",
                                      ".b { height: 10px }"), "")

    def test_the_same_property_elsewhere_is_not_a_clash(self):
        self.assertEqual(self.verdict(".a { color: red }",
                                      ".b { color: blue }"), "")

    def test_the_same_rule_under_different_conditions_is_not_a_clash(self):
        a = "@media (-moz-platform: windows) { .a { color: red } }"
        b = "@media (-moz-platform: macos) { .a { color: blue } }"
        self.assertEqual(self.verdict(a, b), "")

    def test_which_sheet_stops_mattering_is_named(self):
        from fxcss.sheets import declarations, overlap, overridden
        small = declarations(".tab { height: 28px }")
        big = declarations(".tab { height: 40px }\n.x{a:1}\n.y{b:2}\n"
                           ".z{c:3}\n.w{d:4}\n.v{e:5}")
        report = overlap(("compact", small), ("everything", big))
        self.assertEqual(overridden(report), "compact")


class ConflictsTests(unittest.TestCase):

    def _sheets(self, root, **bodies):
        paths = []
        for name, text in bodies.items():
            path = root / f"{name}.css"
            path.write_text(text, encoding="utf-8")
            paths.append(path)
        return paths

    def test_every_clashing_pair_is_found_and_the_rest_left_out(self):
        from fxcss.sheets import conflicts
        with tempfile.TemporaryDirectory() as td:
            paths = self._sheets(
                Path(td),
                nord=":root { --bg: #2e3440; --fg: #eceff4 }",
                dracula=":root { --bg: #282a36; --fg: #f8f8f2 }",
                compact=".tab { height: 28px }")
            found = conflicts(paths)
            self.assertEqual(len(found), 1)
            self.assertEqual({found[0]["a"], found[0]["b"]},
                             {"nord", "dracula"})

    def test_an_unreadable_sheet_is_not_a_crash(self):
        from fxcss.sheets import conflicts, read_declarations
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "gone.css"
            self.assertEqual(read_declarations(missing), {})
            self.assertEqual(conflicts([missing]), [])


class SelectorSpellingTests(unittest.TestCase):
    """Two sheets written by different hands must still compare."""

    def parse(self, text):
        from fxcss.sheets import declarations
        return declarations(text)

    def test_combinator_spacing_is_normalised(self):
        for spelling in (".a>.b", ".a > .b", ".a  >  .b", ".a>  .b"):
            self.assertEqual(list(self.parse(spelling + "{c:1}"))[0][1],
                             ".a > .b", spelling)

    def test_attribute_and_nth_child_operators_are_left_alone(self):
        cases = {
            '[class~="identity-color-blue"]{c:1}':
                '[class~="identity-color-blue"]',
            ".tab:nth-child(2n+1){c:1}": ".tab:nth-child(2n+1)",
            'a[href~="x"] > .b{c:1}': 'a[href~="x"] > .b',
        }
        for text, expected in cases.items():
            self.assertEqual(list(self.parse(text))[0][1], expected, text)


class BlobShaTests(unittest.TestCase):
    """Identification rests on hashing files exactly as git does."""

    def test_matches_git_hash_object(self):
        """Checked against git itself rather than a copied constant.

        Skipped where git is missing; the CI images all have it.

        blob_sha hashes the bytes as they are, which is what git stores
        when no filter applies. `--no-filters` asks git for that same
        reading, so a developer's `core.autocrlf=input` (which would
        quietly hash the CRLF file as LF) cannot turn this into a test of
        their git configuration.
        """
        import shutil as sh
        import subprocess
        from fxcss.adopt import blob_sha
        if not sh.which("git"):
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as td:
            for name, data in (("text.css", b"#nav-bar { color: red }\n"),
                               ("empty.css", b""),
                               ("binary.png", bytes(range(256)) * 4),
                               ("crlf.css", b".a {\r\n  color: red;\r\n}\r\n")):
                path = Path(td) / name
                path.write_bytes(data)
                for autocrlf in ("false", "input", "true"):
                    want = subprocess.run(
                        ["git", "-c", f"core.autocrlf={autocrlf}", "hash-object",
                         "--no-filters", str(path)],
                        capture_output=True, text=True, check=True).stdout
                    self.assertEqual(blob_sha(data), want.strip(),
                                     f"{name} with core.autocrlf={autocrlf}")

    def test_crlf_files_offer_an_lf_reading_and_others_do_not(self):
        from fxcss.adopt import blob_sha, file_blob_sha
        with tempfile.TemporaryDirectory() as td:
            crlf = Path(td) / "a.css"
            crlf.write_bytes(b".a {\r\n  color: red;\r\n}\r\n")
            raw, as_lf = file_blob_sha(crlf)
            self.assertEqual(as_lf, blob_sha(b".a {\n  color: red;\n}\n"))
            self.assertNotEqual(raw, as_lf)

            plain = Path(td) / "b.css"
            plain.write_bytes(b".b { color: red }\n")
            self.assertIsNone(file_blob_sha(plain)[1])

            binary = Path(td) / "c.png"
            binary.write_bytes(b"\x89PNG\0\r\n\x1a\n" + bytes(200))
            self.assertIsNone(file_blob_sha(binary)[1])


class CandidateRepoTests(unittest.TestCase):
    """Where a chrome/ folder might say it came from."""

    def test_a_clone_names_its_own_origin(self):
        from fxcss.adopt import candidates
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            (chrome / ".git").mkdir(parents=True)
            (chrome / ".git" / "config").write_text(
                '[remote "origin"]\n'
                '\turl = https://github.com/owner/theme.git\n',
                encoding="utf-8")
            found = candidates(chrome)
            self.assertEqual(found[0]["repo"], "owner/theme")
            self.assertTrue(found[0]["certain"])

    def test_an_ssh_remote_reads_the_same(self):
        from fxcss.adopt import git_config_remote
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            (chrome / ".git").mkdir(parents=True)
            (chrome / ".git" / "config").write_text(
                '[remote "origin"]\n\turl = git@github.com:owner/theme.git\n',
                encoding="utf-8")
            self.assertEqual(git_config_remote(chrome), "owner/theme")

    def test_urls_in_the_theme_are_hints_not_certainties(self):
        from fxcss.adopt import candidates
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(
                "/* from https://github.com/owner/theme, with palette\n"
                "   ideas from https://github.com/someone/else */\n",
                encoding="utf-8")
            found = candidates(chrome)
            self.assertEqual([c["repo"] for c in found],
                             ["owner/theme", "someone/else"])
            self.assertFalse(any(c["certain"] for c in found))

    def test_a_theme_that_says_nothing_offers_nothing(self):
        """WhiteSur's installed chrome/ carries no URL at all — measured."""
        from fxcss.adopt import candidates
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text("#nav-bar { }\n",
                                                   encoding="utf-8")
            self.assertEqual(candidates(chrome), [])


class CompareTreeTests(unittest.TestCase):
    """Matching a profile's files against one version of a repository."""

    def build(self, root, **files):
        chrome = root / "chrome"
        for name, text in files.items():
            path = chrome / name.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return chrome

    def tree_of(self, prefix, **files):
        from fxcss.adopt import blob_sha
        return {f"{prefix}{name.replace('__', '/')}":
                blob_sha(text.encode()) for name, text in files.items()}

    def test_an_identical_tree_is_an_exact_match(self):
        from fxcss.adopt import compare, exact
        files = {"userChrome.css": "#nav-bar { }\n", "parts__tabs.css": ".t{}\n"}
        with tempfile.TemporaryDirectory() as td:
            chrome = self.build(Path(td), **files)
            result = compare(chrome, self.tree_of("chrome/", **files))
            self.assertTrue(exact(result))
            self.assertEqual((result["matched"], result["files"]), (2, 2))

    def test_edited_missing_and_added_files_are_each_named(self):
        from fxcss.adopt import compare, exact
        with tempfile.TemporaryDirectory() as td:
            chrome = self.build(Path(td), **{"userChrome.css": "#nav-bar { }\n",
                                             "mine.css": ".mine{}\n"})
            tree = self.tree_of("chrome/", **{"userChrome.css": "#nav-bar { color: red }\n",
                                              "gone.css": ".g{}\n"})
            result = compare(chrome, tree)
            self.assertFalse(exact(result))
            self.assertEqual(result["differing"], ["userChrome.css"])
            self.assertEqual(result["missing"], ["gone.css"])
            self.assertEqual(result["extra"], ["mine.css"])

    def test_a_theme_kept_under_src_is_still_found(self):
        from fxcss.adopt import compare, exact
        files = {"userChrome.css": "#nav-bar { }\n"}
        with tempfile.TemporaryDirectory() as td:
            chrome = self.build(Path(td), **files)
            result = compare(chrome, self.tree_of("src/chrome/", **files))
            self.assertTrue(exact(result))

    def test_files_added_by_hand_do_not_spoil_an_exact_match(self):
        """Scored against the version's files, not the profile's.

        Someone who dropped an extra sheet into chrome/ still has an
        unmodified copy of the release, and pinning the version is the point.
        """
        from fxcss.adopt import compare, exact
        files = {"userChrome.css": "#nav-bar { }\n"}
        with tempfile.TemporaryDirectory() as td:
            chrome = self.build(Path(td), **files)
            (chrome / "extra.css").write_text(".x{}\n", encoding="utf-8")
            result = compare(chrome, self.tree_of("chrome/", **files))
            self.assertTrue(exact(result))
            self.assertEqual(result["extra"], ["extra.css"])

    def test_line_endings_alone_still_match_and_say_so(self):
        from fxcss.adopt import compare, exact
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_bytes(b"#nav-bar {\r\n}\r\n")
            tree = self.tree_of("chrome/",
                                **{"userChrome.css": "#nav-bar {\n}\n"})
            result = compare(chrome, tree)
            self.assertTrue(exact(result))
            self.assertTrue(result["eol"])

    def test_a_tree_with_no_userchrome_matches_nothing(self):
        from fxcss.adopt import compare
        with tempfile.TemporaryDirectory() as td:
            chrome = self.build(Path(td), **{"userChrome.css": "#a{}\n"})
            result = compare(chrome, {"README.md": "abc"})
            self.assertEqual((result["files"], result["matched"]), (0, 0))

    def test_the_closer_of_two_versions_wins(self):
        from fxcss.adopt import better, compare
        files = {"userChrome.css": "#nav-bar { }\n", "b.css": ".b{}\n"}
        with tempfile.TemporaryDirectory() as td:
            chrome = self.build(Path(td), **files)
            near = compare(chrome, self.tree_of("chrome/", **files))
            far = compare(chrome, self.tree_of(
                "chrome/", **{"userChrome.css": "#nav-bar { }\n",
                              "b.css": ".changed{}\n"}))
            self.assertTrue(better(near, far))
            self.assertFalse(better(far, near))
            self.assertTrue(better(far, None))


class AdoptThemeTests(unittest.TestCase):
    """Recording a theme fxcss did not install."""

    def hand_installed(self, root):
        profile = root / "profile"
        (profile / "chrome").mkdir(parents=True)
        (profile / "chrome" / "userChrome.css").write_text(
            "#nav-bar { }\n", encoding="utf-8")
        (profile / "prefs.js").write_text("", encoding="utf-8")
        (profile / "user.js").write_text('user_pref("mine", 1);\n',
                                         encoding="utf-8")
        return profile

    SOURCE = {"kind": "github", "owner": "o", "name": "n", "ref": "v1",
              "ref_kind": "release", "resolved": "v1", "path": None}
    MATCH = {"ref": "v1", "matched": 1, "files": 1, "score": 1.0,
             "differing": [], "missing": [], "extra": [], "eol": False}

    def test_the_theme_is_copied_not_moved(self):
        from fxcss.install import adopt_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.hand_installed(Path(td))
            result = adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH,
                                 stamp="20260814120000")
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "#nav-bar { }\n")
            self.assertTrue(
                (profile / result["backup"] / "userChrome.css").is_file())
            self.assertEqual(result["origin_backup"], result["backup"])

    def test_user_js_is_left_exactly_as_it_was(self):
        from fxcss.install import adopt_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.hand_installed(Path(td))
            adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH)
            self.assertEqual((profile / "user.js").read_text(),
                             'user_pref("mine", 1);\n')

    def test_adopting_twice_is_refused(self):
        from fxcss.install import adopt_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.hand_installed(Path(td))
            adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH)
            with self.assertRaises(RuntimeError):
                adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH)

    def test_a_profile_with_no_theme_is_refused(self):
        from fxcss.install import adopt_theme
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "empty"
            profile.mkdir()
            with self.assertRaises(RuntimeError):
                adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH)

    def test_uninstall_puts_the_adopted_theme_back(self):
        from fxcss.install import adopt_theme, uninstall_theme
        with tempfile.TemporaryDirectory() as td:
            profile = self.hand_installed(Path(td))
            adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH)
            uninstall_theme(profile)
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(),
                "#nav-bar { }\n")

    def test_differences_found_at_adoption_count_as_local_changes(self):
        """An upgrade must not overwrite what already differed.

        Adoption records the files as they are, so `drift` sees nothing --
        the comparison against the release is the only place that knowledge
        lives, and `local_changes` is what joins the two.
        """
        from fxcss.install import adopt_theme, drift, local_changes
        with tempfile.TemporaryDirectory() as td:
            profile = self.hand_installed(Path(td))
            match = dict(self.MATCH, matched=0,
                         differing=["userChrome.css"], score=0.0)
            adopt_theme(profile, "o/n@v1", self.SOURCE, match)
            self.assertEqual(drift(profile)["modified"], [])
            self.assertEqual(local_changes(profile),
                             ["chrome/userChrome.css"])

    def test_local_changes_ignores_a_tampered_adopted_record(self):
        from fxcss.install import adopt_theme, local_changes
        with tempfile.TemporaryDirectory() as td:
            profile = self.hand_installed(Path(td))
            adopt_theme(profile, "o/n@v1", self.SOURCE, self.MATCH)
            path = profile / "chrome" / "fxcss-install.json"
            data = json.loads(path.read_text())
            data["adopted"]["differing"] = ["../../../etc/passwd", "gone.css"]
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(local_changes(profile), [])


class ProfileChoiceTests(unittest.TestCase):
    """Which profile a command acts on when several exist.

    The rule that matters: a theme installed deliberately into a profile that
    is *not* the one Firefox opens must still be findable. Choosing Firefox's
    default there would report "nothing installed" -- true of that profile,
    and useless.
    """

    def fake_root(self, root, managed=(), unmanaged=(), default=None):
        import os
        names = list(managed) + list(unmanaged) + ["spare"]
        lines = []
        for i, name in enumerate(names):
            directory = root / "Profiles" / name
            directory.mkdir(parents=True)
            (directory / "prefs.js").write_text("", encoding="utf-8")
            lines.append(f"[Profile{i}]\nName={name}\nIsRelative=1\n"
                         f"Path=Profiles/{name}\n")
            if name in managed:
                chrome = directory / "chrome"
                chrome.mkdir()
                (chrome / "userChrome.css").write_text("#a{}\n",
                                                      encoding="utf-8")
                (chrome / "fxcss-install.json").write_text(
                    json.dumps({"theme": "o/n@v1", "files": []}),
                    encoding="utf-8")
            elif name in unmanaged:
                chrome = directory / "chrome"
                chrome.mkdir()
                (chrome / "userChrome.css").write_text("#a{}\n",
                                                      encoding="utf-8")
        if default:
            lines.append(f"[Install01]\nDefault=Profiles/{default}\n")
        (root / "profiles.ini").write_text("\n".join(lines), encoding="utf-8")
        os.environ["FXCSS_PROFILE_ROOTS"] = str(root)
        self.addCleanup(os.environ.pop, "FXCSS_PROFILE_ROOTS", None)

    def test_the_themed_profile_wins_over_firefoxs_default(self):
        from fxcss.cli import _choose_profile
        with tempfile.TemporaryDirectory() as td:
            self.fake_root(Path(td), managed=["dev"], default="spare")
            self.assertEqual(
                _choose_profile(None, False, prefer="managed")["name"], "dev")

    def test_adopt_looks_for_a_theme_fxcss_did_not_install(self):
        from fxcss.cli import _choose_profile
        with tempfile.TemporaryDirectory() as td:
            self.fake_root(Path(td), managed=["dev"], unmanaged=["byhand"],
                           default="spare")
            self.assertEqual(
                _choose_profile(None, False, prefer="unmanaged")["name"],
                "byhand")

    def test_an_explicit_profile_still_wins(self):
        from fxcss.cli import _choose_profile
        with tempfile.TemporaryDirectory() as td:
            self.fake_root(Path(td), managed=["dev"], default="spare")
            self.assertEqual(
                _choose_profile("spare", False, prefer="managed")["name"],
                "spare")

    def test_several_candidates_fall_back_to_firefoxs_default(self):
        from fxcss.cli import _choose_profile
        with tempfile.TemporaryDirectory() as td:
            self.fake_root(Path(td), managed=["one", "two"], default="one")
            self.assertEqual(
                _choose_profile(None, False, prefer="managed")["name"], "one")

    def test_several_candidates_and_no_default_is_an_error_not_a_guess(self):
        from fxcss.cli import _choose_profile
        with tempfile.TemporaryDirectory() as td:
            self.fake_root(Path(td), managed=["one", "two"])
            with self.assertRaises(SystemExit):
                _choose_profile(None, False, prefer="managed")

    def test_no_candidate_leaves_the_command_to_explain(self):
        """Falling back keeps the old behaviour, so the command still runs
        and reports what it wanted in its own words."""
        from fxcss.cli import _choose_profile
        with tempfile.TemporaryDirectory() as td:
            self.fake_root(Path(td), default="spare")
            self.assertEqual(
                _choose_profile(None, False, prefer="managed")["name"],
                "spare")

    def test_profile_state_tells_the_three_apart(self):
        from fxcss.cli import profile_state
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.fake_root(root, managed=["m"], unmanaged=["u"])
            states = {name: profile_state({"path": root / "Profiles" / name})
                      for name in ("m", "u", "spare")}
            self.assertEqual(states, {"m": "managed", "u": "unmanaged",
                                      "spare": "empty"})


class ModuleUrlTests(unittest.TestCase):
    """Chrome scripts must reach Firefox modules off the window, not by URL.

    Module URLs move. `resource://gre/modules/ContextualIdentityService.sys.mjs`
    became `moz-src:///toolkit/components/contextualidentity/…` in Firefox 154
    and every capture broke the day it shipped, on a line that had been correct
    for a year. `ChromeUtils.defineESModuleGetters` puts the same objects on
    the browser window under a name that does not move, so a script naming a
    URL is a dated assumption waiting for the next uplift.

    Scanning the source rather than listing the scripts by name: a new script
    with a fresh import is exactly what this needs to catch.
    """

    def source(self):
        from fxcss import core
        return Path(core.__file__).read_text(encoding="utf-8")

    def test_no_script_imports_a_module_by_url(self):
        offenders = [line.strip() for line in self.source().splitlines()
                     if "importESModule" in line and not
                     line.lstrip().startswith("#")]
        self.assertEqual(offenders, [], "reach these off the window instead")

    def test_the_scripts_that_needed_modules_still_name_them(self):
        """Guard the guard: a passing scan means nothing if the uses vanished."""
        source = self.source()
        for name in ("ContextualIdentityService", "PlacesUtils"):
            self.assertIn(name, source, name)


class SelectionRejectTests(unittest.TestCase):
    """Under-selecting on a typo is right; doing it silently is not.

    Someone typed "20, 4" at the install menu and got sheet 4 alone. Their
    terminal had leaked a Page Up escape into the line, so the first token
    arrived as "\\x1b[5~20", int() refused it, and it was dropped without a
    word. The parse was working as designed; the silence was the defect.
    """

    def test_the_escape_sequence_case_is_reported(self):
        from fxcss.cli import scan_selection
        picked, ignored = scan_selection("\x1b[5~20, 4", 30)
        self.assertEqual(picked, [3])
        self.assertEqual(ignored, [("\x1b[5~20", "not a number")])

    def test_out_of_range_is_reported_too(self):
        from fxcss.cli import scan_selection
        picked, ignored = scan_selection("99, 4", 30)
        self.assertEqual(picked, [3])
        self.assertEqual(ignored, [("99", "outside 1-30")])

    def test_a_clean_selection_reports_nothing(self):
        from fxcss.cli import scan_selection
        for raw in ("20, 4", "4, 20", "20 4", "all", ""):
            self.assertEqual(scan_selection(raw, 30)[1], [], raw)

    def test_parse_selection_keeps_its_old_shape(self):
        """Callers with nothing to say about rejects still get a plain list."""
        from fxcss.cli import parse_selection
        self.assertEqual(parse_selection("2,nonsense,99", 3), [1])


class InstallSheetConflictTests(unittest.TestCase):
    """Every route out of the picker must respect install's --force gate."""

    def install(self, answers, *options):
        from contextlib import ExitStack, redirect_stderr, redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from fxcss import cli, install

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme, profile = root / "theme", root / "profile"
            (theme / "chrome").mkdir(parents=True)
            (theme / "custom").mkdir()
            (theme / "chrome" / "userChrome.css").write_text("/* base */")
            for name, colour in (("a", "red"), ("b", "blue")):
                (theme / "custom" / f"{name}.css").write_text(
                    f":root {{ --accent: {colour}; }}")
            profile.mkdir()
            (profile / "prefs.js").touch()
            args = cli.build_parser().parse_args(
                ["install", str(theme), "--profile", str(profile), "--yes",
                 *options])
            output, errors = StringIO(), StringIO()
            with ExitStack() as stack:
                stack.enter_context(redirect_stdout(output))
                stack.enter_context(redirect_stderr(errors))
                stack.enter_context(patch.object(output, "isatty", return_value=True))
                stack.enter_context(patch("fxcss.cli.sys.stdin.isatty", return_value=True))
                stack.enter_context(patch.dict("os.environ", {"CI": "", "NO_COLOR": "1"}))
                stack.enter_context(patch("builtins.input", side_effect=answers))
                stack.enter_context(patch("fxcss.install.discover_profiles", return_value=[]))
                result = cli.cmd_install(args)
            manifest = install.read_manifest(profile)
            if result != 0:
                self.assertEqual(list(profile.iterdir()), [profile / "prefs.js"])
            return result, manifest, errors.getvalue()

    def test_conflicting_menu_answers_install_one_without_force(self):
        # The menu asks which of the pair to keep; Enter, EOF or an answer it
        # cannot use keeps the one that loads last, which would have won.
        for answers in (["1,2", ""], ["1,2", EOFError()],
                        ["1,2", "1,2"], ["1,2,99", "", ""]):
            with self.subTest(answers=answers):
                result, manifest, error = self.install(answers)
                self.assertEqual(result, 0)
                self.assertEqual(manifest["sheets"], ["b"])
                self.assertNotIn("Pick one, or pass --force", error)

    def test_corrected_menu_selection_installs(self):
        result, manifest, _ = self.install(["1,2", "1"])
        self.assertEqual(result, 0)
        self.assertEqual(manifest["sheets"], ["a"])

    def test_enter_keeps_a_valid_partial_selection(self):
        result, manifest, _ = self.install(["1,99", ""])
        self.assertEqual(result, 0)
        self.assertEqual(manifest["sheets"], ["a"])

    def test_force_allows_conflicting_menu_selection(self):
        result, manifest, _ = self.install(["1,2", ""], "--force")
        self.assertEqual(result, 0)
        self.assertEqual(manifest["sheets"], ["a", "b"])

    def test_explicit_selection_still_requires_force(self):
        result, manifest, error = self.install([], "--with", "a,b")
        self.assertEqual(result, 2)
        self.assertIsNone(manifest)
        self.assertIn("Pick one, or pass --force", error)

    def test_force_still_allows_explicit_conflicts(self):
        result, manifest, _ = self.install([], "--with", "a,b", "--force")
        self.assertEqual(result, 0)
        self.assertEqual(manifest["sheets"], ["a", "b"])


class ProfileIdentityTests(unittest.TestCase):
    """Which profile is mine? The kind alone did not answer it.

    Three profiles, the (Enter) default on dev-edition-default, and the
    Firefox actually in use on default-release. Nothing on screen said which
    one was live, so the theme went into the wrong profile and looked like it
    had simply not worked.
    """

    def test_home_paths_are_shortened(self):
        from fxcss.cli import _short_path
        inside = Path.home() / "Library" / "profile"
        self.assertEqual(Path(_short_path(inside)), Path("~/Library/profile"))

    def test_paths_outside_home_are_left_alone(self):
        from fxcss.cli import _short_path
        outside = Path("/opt/profile")
        self.assertEqual(_short_path(outside), str(outside))

    def test_a_profile_with_its_own_chrome_is_called_out(self):
        from fxcss.cli import _profile_notes
        with tempfile.TemporaryDirectory() as td:
            chrome = Path(td) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text("/* mine */")
            notes = _profile_notes({"path": Path(td)})
        self.assertIn("has its own chrome/", notes)

    def test_an_untouched_profile_says_nothing(self):
        from fxcss.cli import _profile_notes
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(_profile_notes({"path": Path(td)}), [])

    def test_the_notes_reach_the_rendered_line(self):
        from fxcss.cli import _profile_line
        line = _profile_line({"name": "default-release", "kind": "Release",
                              "path": Path("/opt/p")},
                             number=3, notes=["open in Firefox now"])
        self.assertIn("open in Firefox now", line)


class PaintTests(unittest.TestCase):
    def test_no_colour_env_wins(self):
        from fxcss.cli import paint
        import os
        old = os.environ.get("NO_COLOR")
        os.environ["NO_COLOR"] = "1"
        try:
            self.assertEqual(paint(True)("\033[1m", "text"), "text")
        finally:
            if old is None:
                del os.environ["NO_COLOR"]
            else:
                os.environ["NO_COLOR"] = old

    def test_disabled_returns_plain_text(self):
        from fxcss.cli import paint
        self.assertEqual(paint(False)("\033[1m", "text"), "text")


class SuggestionPresentationTests(unittest.TestCase):
    """A guess must not be presented as the change being proposed.

    RENAMED and SIMILAR used to render identically -- same before/after diff,
    separated only by a colour that `--no-colour` strips. WhiteSur's weekly
    watch then advertised `#placesToolbar` -> `#PlacesToolbar` in three pull
    request bodies, formatted exactly like the fix it had applied. They are
    different elements in different documents; applying it would have moved
    Library window styling onto the browser window's bookmarks toolbar.
    """

    RENAMED = {"confidence": "renamed", "token": "#old-id",
               "replacement": ".old-id",
               "reason": "same name, now a class rather than an id",
               "uses": [{"file": "a.css", "line": 1, "text": "#old-id {"}]}
    SIMILAR = {"confidence": "similar", "token": "#placesToolbar",
               "replacement": "#PlacesToolbar",
               "reason": "no exact match; closest live name is #PlacesToolbar",
               "replacement_home": "browser.xhtml",
               "uses": [{"file": "b.css", "line": 9, "text": "#placesToolbar {"}]}

    def render(self, findings):
        import io, contextlib
        from fxcss import audit
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            audit.report({"findings": findings}, colour=False)
        return buf.getvalue()

    def test_an_exact_match_still_renders_as_a_diff(self):
        out = self.render([self.RENAMED])
        self.assertIn("- #old-id {", out)
        self.assertIn("+ .old-id {", out)

    def test_a_guess_does_not_render_as_a_diff(self):
        """No +/- lines: the shape is what invites a paste."""
        out = self.render([self.SIMILAR])
        self.assertNotIn("- #placesToolbar {", out)
        self.assertNotIn("+ #PlacesToolbar {", out)
        self.assertIn("#placesToolbar {", out)   # the current line, unadorned

    def test_a_guess_says_it_was_not_applied(self):
        self.assertIn("not applied", self.render([self.SIMILAR]))

    def test_a_guess_names_the_document_the_replacement_belongs_to(self):
        """The one line that makes the placesToolbar error self-evident."""
        self.assertIn("#PlacesToolbar belongs to browser.xhtml",
                      self.render([self.SIMILAR]))

    def test_the_two_are_distinguishable_without_colour(self):
        both = self.render([self.RENAMED, self.SIMILAR])
        self.assertIn("RENAMED", both)
        self.assertIn("SIMILAR", both)
        self.assertEqual(both.count("not applied"), 1)


class MarkupHomeTests(unittest.TestCase):
    PACK = {"ids": {"PlacesToolbar": "omni.ja!chrome/browser/content/browser/browser.xhtml"},
            "classes": {"sidebar-panel": "omni.ja!chrome/browser/places/bookmarksSidebar.xhtml"},
            "consumed": {}, "declared": set(), "paths": []}

    def test_reports_the_file_not_the_whole_pack_path(self):
        from fxcss.audit import _markup_home
        self.assertEqual(_markup_home(self.PACK, "#", "PlacesToolbar"),
                         "browser.xhtml")
        self.assertEqual(_markup_home(self.PACK, ".", "sidebar-panel"),
                         "bookmarksSidebar.xhtml")

    def test_an_unknown_name_or_absent_pack_is_silent(self):
        from fxcss.audit import _markup_home
        self.assertIsNone(_markup_home(self.PACK, "#", "neverExisted"))
        self.assertIsNone(_markup_home(None, "#", "PlacesToolbar"))

    def test_a_near_miss_finding_carries_it(self):
        from fxcss import audit
        dom = {"ids": {"PlacesToolbar"}, "classes": set()}
        finding = audit.suggest("#placesToolbar", dom, pack=self.PACK)
        self.assertEqual(finding["confidence"], "similar")
        self.assertEqual(finding["replacement_home"], "browser.xhtml")


class TemplateActionVersionTests(unittest.TestCase):
    """The shipped templates must not fall behind fxcss's own workflows.

    Dependabot watches .github/workflows/ and bumps the actions there; it
    does not know fxcss/templates/ holds the same actions, shipped in the
    wheel for every theme that runs `fxcss init`. That is how the templates
    sat on checkout@v4 / setup-python@v5 -- the Node 20 set GitHub is
    retiring -- while fxcss's CI had moved to v7 months earlier. Pinning the
    two to each other turns the next Dependabot bump into a failing test.
    """

    # `actions/cache/restore@v5` is actions/cache: the sub-path is not a
    # separate action and is versioned with its parent.
    PIN = re.compile(r"uses:\s*actions/([a-z-]+)(?:/[a-z-]+)?@v(\d+)")

    def versions(self, paths):
        found = {}
        for path in paths:
            for name, major in self.PIN.findall(
                    path.read_text(encoding="utf-8")):
                found.setdefault(name, set()).add(int(major))
        return found

    def test_templates_match_the_workflows_fxcss_itself_runs(self):
        root = Path(__file__).resolve().parent.parent
        own = self.versions((root / ".github" / "workflows").glob("*.yml"))
        shipped = self.versions((root / "fxcss" / "templates").glob("*.yml"))
        self.assertTrue(own and shipped)
        for name, majors in shipped.items():
            self.assertEqual(len(majors), 1,
                             f"{name} pinned inconsistently in templates")
            if name in own:
                self.assertEqual(majors, own[name],
                                 f"templates pin actions/{name}@v{majors} but "
                                 f"fxcss's own CI runs v{own[name]}")

    def test_no_template_action_targets_node_20(self):
        """The majors GitHub's deprecation notice names, by action.

        Kept as a floor rather than derived: what counts as "old" is a fact
        about GitHub's runners on a date, and a test should say which date.
        Floors as of 2026-08, each read from the action's own action.yml at
        that tag: the first major declaring `using: node24`.
        """
        root = Path(__file__).resolve().parent.parent
        floors = {"checkout": 5, "setup-python": 6, "upload-artifact": 6,
                  "download-artifact": 7, "github-script": 8, "cache": 5}
        shipped = self.versions((root / "fxcss" / "templates").glob("*.yml"))
        for name, floor in floors.items():
            for major in shipped.get(name, ()):
                self.assertGreaterEqual(
                    major, floor, f"actions/{name}@v{major} runs on Node 20")


class ComboVerdictTests(unittest.TestCase):
    """`a+b` rendering identically to `b` alone proves `a` did nothing there.

    This is the pixel half of the sheet-conflict story: sheets.py sees two
    sheets fighting over the same declarations, and cannot see two sheets
    fighting over the same pixels through different rules (tabs-swapclose vs
    windows-swapclose share no declarations at all). The rendered images are
    the honest judge, with "identical" meaning the same thing it means in
    compare: no changed pixel, by diff_stats' count.
    """

    def image(self, colour):
        from PIL import Image
        return Image.new("RGB", (24, 16), colour)

    def entry(self, slug):
        return {"slug": slug, "sheets": [], "percent": 0.0, "image": None}

    def test_a_combo_identical_to_one_part_names_that_part(self):
        from fxcss.tweaks import combo_verdict
        captures = {"a": self.image((200, 50, 50)),
                    "b": self.image((100, 100, 100)),
                    "a+b": self.image((100, 100, 100))}
        self.assertEqual(combo_verdict(self.entry("a+b"), captures), "b")

    def test_noise_below_the_diff_threshold_still_counts_as_identical(self):
        from fxcss.tweaks import combo_verdict
        near = self.image((100, 100, 100))
        near.putpixel((12, 8), (100, 100, 110))  # the DiffStats noise case
        captures = {"a": self.image((200, 50, 50)),
                    "b": self.image((100, 100, 100)), "a+b": near}
        self.assertEqual(combo_verdict(self.entry("a+b"), captures), "b")

    def test_a_combo_a_shade_off_all_over_is_more_than_its_parts(self):
        from fxcss.tweaks import combo_verdict
        captures = {"a": self.image((200, 50, 50)),
                    "b": self.image((100, 100, 100)),
                    "a+b": self.image((100, 100, 110))}
        self.assertIsNone(combo_verdict(self.entry("a+b"), captures))

    def test_a_combo_that_is_more_than_its_parts_matches_nothing(self):
        from fxcss.tweaks import combo_verdict
        captures = {"a": self.image((200, 50, 50)),
                    "b": self.image((100, 100, 100)),
                    "a+b": self.image((50, 200, 50))}
        self.assertIsNone(combo_verdict(self.entry("a+b"), captures))

    def test_single_options_are_never_judged(self):
        from fxcss.tweaks import combo_verdict
        captures = {"a": self.image((1, 2, 3)), "b": self.image((1, 2, 3))}
        self.assertIsNone(combo_verdict(self.entry("a"), captures))

    def test_a_window_that_changed_size_is_not_compared(self):
        from PIL import Image
        from fxcss.tweaks import combo_verdict
        captures = {"a": Image.new("RGB", (10, 10), (1, 2, 3)),
                    "a+b": self.image((1, 2, 3))}
        self.assertIsNone(combo_verdict(self.entry("a+b"), captures))

    def test_the_markdown_carries_the_verdict(self):
        from fxcss.tweaks import render_markdown
        with tempfile.TemporaryDirectory() as td:
            entries = [
                {"slug": "a+b", "sheets": [], "percent": 1.0,
                 "image": None, "same_as": "b"},
                {"slug": "compact-tabs", "sheets": [], "percent": 1.0,
                 "image": None},
            ]
            text = render_markdown(Path(td), entries, [], "154.0")
            self.assertIn("renders pixel-identically to `b` alone", text)
            self.assertIn("`a` has no effect here", text)
            self.assertEqual(text.count("Not a real combination"), 1)


class OmniPackTests(unittest.TestCase):
    """Reading the shipped chrome out of omni.ja without zipfile.

    The real archives are "optimized" ZIPs whose central directory Python's
    zipfile rejects outright, so read_entries walks local file headers
    instead. A zipfile-written archive keeps conventional local headers, which
    makes it the right fixture: it proves the walk and both storage methods
    without needing a Firefox on the test machine.
    """

    def build(self, td, entries, compression):
        import zipfile
        path = Path(td) / "omni.ja"
        with zipfile.ZipFile(path, "w", compression) as zf:
            for name, text in entries:
                zf.writestr(name, text)
        return path

    def test_reads_stored_and_deflated_entries(self):
        import zipfile
        from fxcss import omni
        entries = [("chrome/a.css", ":root { color: var(--live-token); }"),
                   ("chrome/b.js", 'style.getPropertyValue("--js-token");')]
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            with tempfile.TemporaryDirectory() as td:
                path = self.build(td, entries, method)
                got = dict(omni.read_entries(path))
                self.assertIn("chrome/a.css", got)
                self.assertIn(b"--live-token", got["chrome/a.css"])
                self.assertIn(b"--js-token", got["chrome/b.js"])

    def fake_firefox(self, td, entries):
        """A macOS-shaped install around a zipfile-built omni.ja."""
        import zipfile
        contents = Path(td) / "Contents"
        binary = contents / "MacOS" / "firefox"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")
        resources = contents / "Resources"
        resources.mkdir()
        with zipfile.ZipFile(resources / "omni.ja", "w") as zf:
            for name, text in entries:
                zf.writestr(name, text)
        return binary

    def test_scan_separates_consumed_from_declared(self):
        from fxcss import omni
        with tempfile.TemporaryDirectory() as td:
            binary = self.fake_firefox(td, [
                ("chrome/global.css",
                 ":root { --declared-only: white; }\n"
                 "body { background: var(--consumed-token); }"),
                ("chrome/browser.js", 'setProperty("--script-token", v);'),
                ("chrome/commonDialog.xhtml",
                 '<dialog id="commonDialog" class="dialogBody another"/>'),
            ])
            pack = omni.scan(binary)
        self.assertIn("--consumed-token", pack["consumed"])
        self.assertIn("--script-token", pack["consumed"])
        self.assertNotIn("--declared-only", pack["consumed"])
        self.assertIn("--declared-only", pack["declared"])
        self.assertIn("commonDialog", pack["ids"])
        self.assertIn("dialogBody", pack["classes"])
        self.assertIn("another", pack["classes"])

    def test_scan_keeps_devtools_apart(self):
        from fxcss import omni
        with tempfile.TemporaryDirectory() as td:
            binary = self.fake_firefox(td, [
                ("chrome/devtools/skin/variables.css",
                 ":root { --toolbarbutton-hover-background: grey; }\n"
                 ".devtools-button:hover { background: var(--toolbarbutton-hover-background); }"),
                ("chrome/devtools/modules/devtools/client/shared/theme.js",
                 'setProperty("--devtools-script-token", v);'),
                ("chrome/devtools/content/framework/toolbox.xhtml",
                 '<div id="toolbox-tabs" class="devtools-tabbar"/>'),
                # The startup shim is loaded into browser windows, not DevTools.
                ("chrome/devtools-startup/content/shim.css",
                 "#nav-bar { color: var(--startup-token); }"),
                ("chrome/browser/skin/classic/browser/toolbarbuttons.css",
                 "toolbarbutton:hover { background: var(--toolbarbutton-background-color-hover); }"),
            ])
            pack = omni.scan(binary)
        self.assertNotIn("--toolbarbutton-hover-background", pack["consumed"])
        self.assertNotIn("--toolbarbutton-hover-background", pack["declared"])
        self.assertIn("--toolbarbutton-hover-background", pack["devtools_consumed"])
        self.assertIn("--toolbarbutton-hover-background", pack["devtools_declared"])
        self.assertIn("--devtools-script-token", pack["devtools_consumed"])
        self.assertIn("--startup-token", pack["consumed"])
        self.assertIn("--toolbarbutton-background-color-hover", pack["consumed"])
        # Selectors are not split: DevTools' markup still answers for them.
        self.assertIn("toolbox-tabs", pack["ids"])

    def test_scan_returns_none_without_archives(self):
        from fxcss import omni
        with tempfile.TemporaryDirectory() as td:
            binary = Path(td) / "firefox"
            binary.write_bytes(b"")
            self.assertIsNone(omni.scan(binary))


class SuggestPropertyTests(unittest.TestCase):
    """The rename inference for custom properties.

    Properties version by appending whole words (--panel-background became
    --panel-background-color), so the near-miss window is wider than the
    two-character one element renames get -- but a name with no close consumed
    relative must yield nothing rather than a guess.
    """

    PACK = {"consumed": {"--panel-background-color": "omni.ja!a.css",
                         "--toolbar-color": "omni.ja!a.css"}}

    def test_suffix_rename_is_suggested(self):
        from fxcss import omni
        self.assertEqual(
            omni.suggest_property("--panel-background", self.PACK),
            "--panel-background-color")

    def test_unrelated_name_gets_no_guess(self):
        from fxcss import omni
        self.assertIsNone(
            omni.suggest_property("--in-content-page-background", self.PACK))

    REWORDED = {"consumed": {"--toolbarbutton-background-color-hover": "omni.ja!a.css",
                             "--toolbarbutton-background-color-active": "omni.ja!a.css",
                             "--toolbarbutton-icon-fill": "omni.ja!a.css",
                             "--toolbar-color": "omni.ja!a.css"},
                "declared": {"--toolbarbutton-padding-inner",
                             "--toolbarbutton-outer-padding", "--bar-width"},
                "devtools_consumed": {"--theme-toolbar-background-color": "omni.ja!d.css"},
                "devtools_declared": set()}

    def test_reordered_words_with_one_added_are_a_rename(self):
        from fxcss import omni
        self.assertEqual(
            omni.suggest_property("--toolbarbutton-hover-background", self.REWORDED),
            "--toolbarbutton-background-color-hover")
        self.assertEqual(
            omni.suggest_provided("--toolbarbutton-inner-padding", self.REWORDED),
            "--toolbarbutton-padding-inner")

    def test_rewording_keeps_the_lead_word_and_every_word(self):
        from fxcss import omni
        # A theme's own prefix is not a Firefox name with a word dropped...
        self.assertIsNone(omni.suggest_property("--gnome-toolbar-color", self.REWORDED))
        # ...and an opacity is not the fill it qualified.
        self.assertIsNone(
            omni.suggest_provided("--toolbarbutton-icon-fill-opacity", self.REWORDED))

    def test_provided_names_are_matched_by_words_only(self):
        from fxcss import omni
        # Three letters apart, unrelated: character distance would offer it.
        self.assertIsNone(omni.suggest_provided("--urlbar-width", self.REWORDED))

    def test_devtools_readers_join_the_pool_only_when_asked(self):
        from fxcss import omni
        self.assertIsNone(
            omni.suggest_property("--theme-toolbar-background", self.REWORDED))
        self.assertEqual(
            omni.suggest_property("--theme-toolbar-background", self.REWORDED,
                                  devtools=True),
            "--theme-toolbar-background-color")


class ClassifyUnusedPackTests(unittest.TestCase):
    """With shipped-chrome evidence, declared-but-unread overrides surface.

    This is the class of bug the resolution probe can never see: the name
    still resolves (something declares it), so probing calls the override
    healthy while no rule reads the value any more. --in-content-page-background
    died exactly this way, and cost a white dialog body under dark palettes.
    """

    def static(self, td, kept=()):
        theme = Path(td)
        sheet = theme / "chrome" / "x.css"
        return {
            "theme": theme,
            "reachable": 1,
            "orphans": [],
            "optional": [],
            "defined": {name: [(sheet, 1)] for name in
                        ("--dead-token", "--stale-token", "--healthy-override",
                         "--kept-token")},
            "used": {},
            "kept": set(kept),
        }

    PACK = {"consumed": {"--healthy-override": "omni.ja!a.css"},
            "declared": {"--stale-token"},
            "ids": {}, "classes": {}, "paths": []}

    def test_pack_splits_dead_stale_and_healthy(self):
        from fxcss import audit
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "chrome").mkdir()
            result = audit.classify_unused(
                self.static(td, kept=("--kept-token",)), set(), pack=self.PACK)
        self.assertEqual([i["name"] for i in result["stale_overrides"]],
                         ["--stale-token"])
        self.assertEqual([i["name"] for i in result["unused_properties"]],
                         ["--dead-token"])
        self.assertEqual(result["overrides"], 1)
        self.assertEqual(result["kept"], ["--kept-token"])
        self.assertTrue(result["packed"])

    def test_without_pack_behaviour_is_the_old_one(self):
        from fxcss import audit
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "chrome").mkdir()
            result = audit.classify_unused(
                self.static(td), {"--stale-token", "--healthy-override"})
        # A resolution probe cannot tell stale from healthy: both count as
        # overrides, and only the never-declared name reads as dead.
        self.assertEqual(result["stale_overrides"], [])
        self.assertEqual(result["overrides"], 2)
        self.assertEqual([i["name"] for i in result["unused_properties"]],
                         ["--dead-token", "--kept-token"])
        self.assertFalse(result["packed"])


class DevToolsReachTests(unittest.TestCase):
    """Which theme rules count as reaching DevTools documents.

    Only an @-moz-document block that can match chrome://devtools/ does:
    userChrome.css never reaches the Browser Toolbox, and an unscoped rule is
    written for the browser window even where it could cascade into a docked
    toolbox.
    """

    def test_conditions(self):
        from fxcss import audit
        reaches = audit._reaches_devtools
        self.assertTrue(reaches([("url-prefix", "chrome://devtools/")]))
        self.assertTrue(reaches([("url-prefix", "chrome://")]))
        self.assertTrue(reaches(
            [("url", "chrome://devtools/content/webconsole/index.html")]))
        self.assertTrue(reaches([("url", "about:devtools-toolbox"),
                                 ("url-prefix", "chrome://devtools/content/")]))
        self.assertTrue(reaches([("domain", "devtools")]))
        self.assertTrue(reaches([("regexp", "chrome://(browser|devtools)/.*")]))
        self.assertTrue(reaches([("regexp", ".*")]))
        self.assertFalse(reaches([("url", "chrome://browser/content/browser.xhtml")]))
        self.assertFalse(reaches([("url-prefix", "chrome://browser/")]))
        self.assertFalse(reaches([("regexp", "chrome://browser/.*")]))
        self.assertFalse(reaches([("regexp", "([")]))
        self.assertFalse(reaches([]))

    def test_names_inside_a_devtools_block_are_collected(self):
        from fxcss import audit
        with tempfile.TemporaryDirectory() as td:
            sheet = Path(td) / "a.css"
            sheet.write_text(
                "#nav-bar { --unscoped: red; }\n"
                '@-moz-document url-prefix("chrome://devtools/"),\n'
                '               url("about:devtools-toolbox") {\n'
                "  :root.theme-dark {\n"
                "    --theme-toolbar-background: var(--gnome-dark); }\n"
                "  .devtools-tab { color: var(--theme-body-color); } }\n"
                "@-moz-document url(chrome://browser/content/browser.xhtml) {\n"
                "  @-moz-document url-prefix(chrome://) {\n"
                "    :root { --browser-only: red; } } }\n"
                ":root { --after: var(--after-use); }\n",
                encoding="utf-8")
            _, _, _, devtools = audit.custom_properties([sheet])
        self.assertEqual(devtools, {"--theme-toolbar-background", "--gnome-dark",
                                    "--theme-body-color"})


class DevToolsOnlyPropertyTests(unittest.TestCase):
    """A name only DevTools still reads is not a working browser override.

    WhiteSur set --toolbarbutton-hover-background on #nav-bar and
    #TabsToolbar, and read it on #back-button, long after the toolbar had
    moved to --toolbarbutton-background-color-hover. DevTools' variables.css
    still declares and reads the old name, and that alone kept the audit
    quiet: the override was dead in every browser window. This builds the
    same shape -- a synthetic omni.ja with a DevTools half and a theme that
    sets, reads and scopes names -- and runs it through the real scan.
    """

    BROWSER_CSS = (
        ":root { --toolbarbutton-padding-inner: 8px;"
        " --toolbarbutton-background-color-hover: grey; }\n"
        "toolbarbutton:hover { background: var(--toolbarbutton-background-color-hover); }\n"
        "toolbarbutton { padding: var(--toolbarbutton-padding-inner); }\n"
        "#nav-bar { color: var(--toolbar-color); }\n")
    DEVTOOLS_CSS = (
        ":root { --toolbarbutton-hover-background: grey; --theme-body-color: black; }\n"
        ".devtools-button:hover { background: var(--toolbarbutton-hover-background); }\n"
        ".theme-toolbar { background: var(--theme-toolbar-background); }\n"
        ".devtools-toolbar { color: var(--theme-toolbar-color); }\n")
    THEME = {
        "userChrome.css": '@import "toolbar.css";\n@import "devtools.css";\n',
        "toolbar.css": (
            "#nav-bar {\n"
            "  --toolbarbutton-hover-background: transparent !important;\n"
            "  --toolbar-color: white;\n"
            "}\n"
            "#back-button:hover > .toolbarbutton-icon {\n"
            "  background-color: var(--toolbarbutton-hover-background) !important;\n"
            "  padding: var(--toolbarbutton-inner-padding);\n"
            "  color: var(--theme-body-color);\n"
            "}\n"),
        "devtools.css": (
            '@-moz-document url-prefix("chrome://devtools/") {\n'
            "  :root { --theme-toolbar-background: #333; }\n"
            "}\n"
            "#TabsToolbar { --theme-toolbar-color: white; /* fxcss-keep */ }\n"),
    }

    def classify(self, theme=None):
        import zipfile
        from fxcss import audit, omni
        with tempfile.TemporaryDirectory() as td:
            contents = Path(td) / "Firefox.app" / "Contents"
            binary = contents / "MacOS" / "firefox"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"")
            (contents / "Resources").mkdir()
            with zipfile.ZipFile(contents / "Resources" / "omni.ja", "w") as zf:
                zf.writestr("chrome/browser/skin/toolbarbuttons.css", self.BROWSER_CSS)
                zf.writestr("chrome/devtools/skin/variables.css", self.DEVTOOLS_CSS)
            chrome = Path(td) / "theme" / "chrome"
            chrome.mkdir(parents=True)
            for name, text in (theme or self.THEME).items():
                (chrome / name).write_text(text, encoding="utf-8")
            pack = omni.scan(binary)
            return audit.classify_unused(
                audit.collect_unused(chrome.parent), set(), pack=pack)

    def test_dead_toolbar_override_is_reported_with_its_new_name(self):
        result = self.classify()
        self.assertEqual([i["name"] for i in result["devtools_only"]],
                         ["--toolbarbutton-hover-background"])
        item = result["devtools_only"][0]
        self.assertEqual((Path(item["file"]), item["line"]), (Path("chrome/toolbar.css"), 2))
        self.assertEqual(item["suggestion"], "--toolbarbutton-background-color-hover")
        # Read by the theme too, which is why "read nowhere here" missed it.
        self.assertEqual(item["read_here"]["line"], 6)

    def test_devtools_scoped_override_still_counts_as_read(self):
        result = self.classify()
        dead = {i["name"] for i in result["unused_properties"] + result["devtools_only"]
                + result["stale_overrides"]}
        self.assertNotIn("--theme-toolbar-background", dead)
        # --toolbar-color for the browser, --theme-toolbar-background for DevTools.
        self.assertEqual(result["overrides"], 2)

    def test_undefined_names_say_what_replaced_them(self):
        result = self.classify()
        missing = {i["name"]: i for i in result["missing_properties"]}
        self.assertEqual(missing["--toolbarbutton-inner-padding"]["suggestion"],
                         "--toolbarbutton-padding-inner")
        self.assertFalse(missing["--toolbarbutton-inner-padding"]["devtools"])
        # Declared by DevTools, read from a rule for the browser window.
        self.assertTrue(missing["--theme-body-color"]["devtools"])

    def test_keep_pragma_exempts_a_devtools_only_name(self):
        result = self.classify()
        self.assertIn("--theme-toolbar-color", result["kept"])
        self.assertNotIn("--theme-toolbar-color",
                         [i["name"] for i in result["devtools_only"]])

    def test_scoping_the_override_to_devtools_clears_it(self):
        theme = dict(self.THEME)
        theme["toolbar.css"] = (
            '@-moz-document url-prefix("chrome://devtools/") {\n'
            "  :root { --toolbarbutton-hover-background: transparent; }\n"
            "}\n")
        result = self.classify(theme)
        self.assertEqual(result["devtools_only"], [])
        self.assertNotIn("--toolbarbutton-hover-background",
                         [i["name"] for i in result["unused_properties"]])

    def test_report_names_the_section_and_the_rename(self):
        import contextlib
        import io
        from fxcss import audit
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            audit.report_unused(self.classify(), colour=False)
        text = out.getvalue()
        self.assertIn("DEVTOOLS ONLY", text)
        self.assertIn("→ --toolbarbutton-background-color-hover is what this Firefox reads",
                      text)
        self.assertIn(f"also read at {Path('chrome/toolbar.css')}:6", text)
        self.assertIn("→ --toolbarbutton-padding-inner is what this Firefox provides", text)
        self.assertIn("only DevTools declares it", text)


class UnusedReportWordingTests(unittest.TestCase):
    """The closing section of the audit, when there is little to put in it."""

    EMPTY = {"orphans": [], "unused_properties": [], "stale_overrides": [],
             "devtools_only": [], "missing_properties": []}

    def report(self, **found):
        import contextlib
        import io
        from fxcss import audit
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            audit.report_unused(dict(self.EMPTY, **found), colour=False, context=[])
        return out.getvalue()

    MISSING = [{"name": "--gone", "file": "chrome/userChrome.css", "line": 4}]

    def test_no_heading_over_nothing(self):
        text = self.report(missing_properties=self.MISSING)
        self.assertIn("UNDEFINED", text)
        self.assertNotIn("Unused and unreachable", text)

    def test_the_heading_stays_over_a_finding(self):
        text = self.report(missing_properties=self.MISSING, orphans=["chrome/old.css"])
        self.assertLess(text.index("Unused and unreachable"), text.index("NOT IMPORTED"))

    def test_the_heading_stays_over_the_all_clear(self):
        text = self.report()
        self.assertLess(text.index("Unused and unreachable"), text.index("Nothing unused found."))

    def test_one_of_a_thing_is_singular(self):
        import contextlib
        import io
        from fxcss import audit
        rows = [{"count": 1, "kind": "token", "text": "x"},
                {"count": 1, "kind": "property", "text": "y"},
                {"count": 2, "kind": "file", "text": "z"}]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            audit.print_context(rows, False, False)
        text = " ".join(out.getvalue().split())      # it wraps in a narrow terminal
        self.assertIn("1 token out of reach", text)
        self.assertIn("1 property skipped", text)
        self.assertIn("2 files left out", text)


class KeepPragmaTests(unittest.TestCase):
    """`/* fxcss-keep */` on a declaration line exempts that property.

    The audit judges against one Firefox, but themes support several: WhiteSur
    keeps --in-content-page-background for ESR 140, which current Firefox has
    dropped entirely. The pragma is how an author records that on the line
    itself rather than in a CI flag nobody finds later.
    """

    def test_pragma_is_collected_from_the_raw_line(self):
        from fxcss import audit
        with tempfile.TemporaryDirectory() as td:
            sheet = Path(td) / "a.css"
            sheet.write_text(
                ":root {\n"
                "  --kept-one: red; /* fxcss-keep: ESR 140 still reads it */\n"
                "  --plain-one: blue;\n"
                "}\n", encoding="utf-8")
            defined, used, kept, _ = audit.custom_properties([sheet])
        self.assertEqual(kept, {"--kept-one"})
        self.assertIn("--plain-one", defined)


class OffscreenSelectorTests(unittest.TestCase):
    """A selector missing live but shipped in chrome markup is healthy.

    The live audit cannot open every state -- the window-modal dialog most of
    all, since Marionette dismisses it on sight -- so #commonDialog used to
    land in `unresolved` with the suspicious framing that implies. The pack
    knows better: the markup ships, the state just never opened.
    """

    DOM = {"ids": set(), "classes": set()}
    PACK = {"ids": {"commonDialog": "omni.ja!chrome/commonDialog.xhtml"},
            "classes": {"dialogBody": "omni.ja!chrome/commonDialog.xhtml"},
            "consumed": {}, "declared": set(), "paths": []}

    def test_shipped_markup_resolves_to_offscreen(self):
        from fxcss import audit
        finding = audit.suggest("#commonDialog", self.DOM, pack=self.PACK)
        self.assertEqual(finding["confidence"], "offscreen")
        self.assertIn("commonDialog.xhtml", finding["reason"])

    def test_unknown_name_stays_unresolved(self):
        from fxcss import audit
        finding = audit.suggest("#neverExisted", self.DOM, pack=self.PACK)
        self.assertEqual(finding["confidence"], "unresolved")

    def test_offscreen_never_reaches_a_patch(self):
        from fxcss import audit
        result = {"findings": [
            {"confidence": "offscreen", "token": "#commonDialog", "uses": []}]}
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "fix.diff"
            self.assertEqual(audit.write_patch(result, Path(td), out), 0)


class OffscreenBeatsFuzzyTests(unittest.TestCase):
    """Shipping the exact name outranks looking like a different one.

    The fuzzy matchers compare spellings, not meanings, so a token Firefox
    ships under its own name can still read as a typo for some unrelated live
    element. WhiteSur's `#placesToolbar` is the case that found this: it is
    the Library window's toolbar in places.xhtml, a window the live audit
    never opens, and the near-miss branch offered `#PlacesToolbar` -- the
    main window's bookmarks toolbar, a different element in a different
    document. Because `similar` is patchable, the weekly watch would have
    opened a pull request moving Library styling onto the bookmarks bar.
    """

    # Only the capitalised name is live; the lower-cased one merely ships.
    DOM = {"ids": {"PlacesToolbar"}, "classes": set()}
    PACK = {"ids": {"placesToolbar": "omni.ja!chrome/browser/places/places.xhtml"},
            "classes": {}, "consumed": {}, "declared": set(), "paths": []}

    def test_shipped_name_wins_over_a_near_miss(self):
        from fxcss import audit
        finding = audit.suggest("#placesToolbar", self.DOM, pack=self.PACK)
        self.assertEqual(finding["confidence"], "offscreen")
        self.assertIsNone(finding["replacement"])
        self.assertIn("places.xhtml", finding["reason"])

    def test_the_near_miss_still_fires_when_nothing_ships_it(self):
        from fxcss import audit
        empty = {"ids": {}, "classes": {}, "consumed": {},
                 "declared": set(), "paths": []}
        finding = audit.suggest("#placesToolbar", self.DOM, pack=empty)
        self.assertEqual(finding["confidence"], "similar")
        self.assertEqual(finding["replacement"], "#PlacesToolbar")

    def test_an_exact_namespace_flip_still_outranks_the_pack(self):
        """Deliberate: same name as a class is direct evidence of a rename,
        which is stronger than the same name shipping elsewhere as an id."""
        from fxcss import audit
        dom = {"ids": set(), "classes": {"placesToolbar"}}
        finding = audit.suggest("#placesToolbar", dom, pack=self.PACK)
        self.assertEqual(finding["confidence"], "renamed")
        self.assertEqual(finding["replacement"], ".placesToolbar")


class ActionableFindingsTests(unittest.TestCase):
    """One definition of "the theme's problem", so callers cannot drift.

    `fxcss upgrade --audit` had grown the inverse test (`!= "unresolved"`),
    which counts `offscreen` -- a name Firefox demonstrably still ships -- as
    a reason to block an upgrade. Harmless while almost nothing resolved to
    offscreen; not harmless once the pack started putting names there.
    """

    FINDINGS = [
        {"confidence": "renamed", "token": "#a"},
        {"confidence": "similar", "token": "#b"},
        {"confidence": "offscreen", "token": "#c"},
        {"confidence": "unresolved", "token": "#d"},
    ]

    def test_only_renamed_and_similar_count(self):
        from fxcss import audit
        self.assertEqual([f["token"] for f in audit.actionable(self.FINDINGS)],
                         ["#a", "#b"])

    def test_a_shipped_name_does_not_block_an_upgrade(self):
        from fxcss import audit
        offscreen_only = [f for f in self.FINDINGS
                          if f["confidence"] == "offscreen"]
        self.assertEqual(audit.actionable(offscreen_only), [])


class DialogViewContractTests(unittest.TestCase):
    """Pin the constraints the modal-dialog capture cannot survive without.

    Each of these was found the hard way: Marionette's prompt listener aborts
    in-flight scripts and dismisses the dialog on the next command (hence the
    handoff file), the parent window's setTimeout is suspended while modal
    (hence nsITimer), and MODAL_TYPE_WINDOW blocks a nested event loop until
    a human closes the OS window (hence INTERNAL_WINDOW only).
    """

    def source(self):
        from fxcss import core
        return core.DIALOG_VIEW

    def test_result_travels_by_file_not_return_value(self):
        self.assertIn("IOUtils.writeUTF8", self.source())

    def test_sleeps_are_nsitimer_not_settimeout(self):
        source = self.source()
        self.assertIn("nsITimer", source)
        self.assertNotIn("setTimeout", source)

    def test_only_the_in_window_modal_type_is_used(self):
        # The comment may (and should) warn about MODAL_TYPE_WINDOW; the
        # argument actually passed is what must stay INTERNAL_WINDOW.
        source = self.source()
        self.assertIn("ps.MODAL_TYPE_INTERNAL_WINDOW,", source)
        self.assertNotIn("ps.MODAL_TYPE_WINDOW,", source)

    def test_the_view_is_captured_per_colour_scheme(self):
        from fxcss import core
        source = Path(core.__file__).read_text(encoding="utf-8")
        self.assertIn('f"{mode}-04-dialog"', source)


class InjectorReachTests(unittest.TestCase):
    """Live sheets must reach every chrome document, present and future.

    Loading into the top window's windowUtils misses the window-modal
    dialog's own document and every window opened later -- a watch session
    then shows edits everywhere except the quit prompt, silently. The swap
    walks all chrome docshells and an observer covers documents created
    afterwards; both halves have to stay in the scripts.
    """

    def test_swaps_walk_every_chrome_docshell(self):
        from fxcss import core
        for script in (core.SWAP_SHEET, core.SWAP_FILE_SHEET):
            self.assertIn("getAllDocShellsInSubtree", script)

    def test_future_documents_are_covered_by_the_observer(self):
        from fxcss import core
        for script in (core.SWAP_SHEET, core.SWAP_FILE_SHEET):
            self.assertIn("chrome-document-global-created", script)

    def test_no_module_urls_sneak_in(self):
        from fxcss import core
        self.assertNotIn("importESModule", core._INJECTOR_JS)


class ProfilesListingTests(unittest.TestCase):
    """`fxcss profiles` with a theme that came from a repository.

    The closing notes are (mark, text) pairs. The hint about --check went in
    as a bare string, so the listing printed and then died unpacking it --
    for exactly the people who had installed something from GitHub.
    """

    def listing(self, argv, source):
        import contextlib
        import io
        from unittest import mock
        from fxcss import cli
        row = {"name": "default-release", "path": Path("/profiles/abc.default-release"),
               "kind": "Release", "default": True, "state": "managed",
               "running": False,
               "drift": {"modified": [], "missing": [], "extra": [], "checked": 1},
               "manifest": {"theme": "example/theme", "source": source,
                            "installed": "2026-11-10T09:00:00",
                            "files": ["chrome/userChrome.css"]}}
        out = io.StringIO()
        with mock.patch("fxcss.cli.survey_profiles", return_value=[row]), \
                mock.patch("fxcss.fetch.resolve", side_effect=RuntimeError("offline")), \
                contextlib.redirect_stdout(out):
            code = cli.cmd_profiles(cli.build_parser().parse_args(argv))
        return code, out.getvalue()

    REMOTE = {"kind": "github", "owner": "example", "name": "theme",
              "ref": "v1.0.0", "ref_kind": "release"}

    def test_a_repository_theme_lists_and_offers_the_check(self):
        code, text = self.listing(["profiles"], self.REMOTE)
        self.assertEqual(code, 0)
        self.assertIn("example/theme @ v1.0.0", text)
        self.assertIn("Pass --check to ask GitHub", text)

    def test_the_check_is_not_offered_twice(self):
        code, text = self.listing(["profiles", "--check"], self.REMOTE)
        self.assertEqual(code, 0)
        self.assertNotIn("Pass --check", text)

    def test_a_local_theme_has_nothing_to_check(self):
        code, text = self.listing(["profiles"], {"kind": "local", "path": "/themes/mine"})
        self.assertEqual(code, 0)
        self.assertNotIn("Pass --check", text)


class ConfirmPromptTests(unittest.TestCase):
    """A yes/no question sits at the indent of the lines above it.

    The upgrade and adopt questions open with a blank line, and the newline
    was counted as indent: they sat one column to the right of everything.
    """

    def asked(self, question):
        from unittest import mock
        from fxcss import cli, style
        style.set_colour(False)
        self.addCleanup(style.set_colour, None)
        with mock.patch("builtins.input", return_value="") as prompt:
            self.assertTrue(cli._confirm(question, True, False))
        return prompt.call_args[0][0]

    def test_a_leading_blank_line_is_not_indent(self):
        self.assertEqual(self.asked("\n  Upgrade to v2?"), "\n  Upgrade to v2? [Y/n] ")

    def test_the_indent_given_is_the_indent_used(self):
        self.assertEqual(self.asked("  Roll back to this?"), "  Roll back to this? [Y/n] ")
        self.assertEqual(self.asked("    Deeper?"), "    Deeper? [Y/n] ")


class PanelCaptureTests(unittest.TestCase):
    """A panel captured from the screen has to be open, and showing, when it is.

    Firefox closes its panels when another application comes to the front, and
    a closed panel reports a rectangle of 0,0,0,0. Asking the system to capture
    that area ended the whole run in a traceback. A window in front of one that
    stayed open was saved as the panel.
    """

    VIEW = "dark-10-account-panel"
    RECT = [100, 80, 320, 240]

    def setUp(self):
        from unittest.mock import patch
        from PIL import Image
        from fxcss import core
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "shots"
        self.out.mkdir()
        self.grabbed, self.differences, self.compared = [], [], []
        self.real_difference = core._screen_difference

        def grab(box):
            self.grabbed.append(box)
            self.assertGreaterEqual(min(box[2:]), 1, "an empty area was sent to the screen capture")
            return Image.new("RGB", (round(box[2]), round(box[3])), "navy")

        def difference(m, apart_from=None):
            """The screen shows Firefox unless a test says how far from it it is."""
            self.compared.append(apart_from)
            return self.differences.pop(0) if self.differences else 0

        for patcher in (patch.object(core, "_screen_grab", grab),
                        patch.object(core, "_screen_difference", difference),
                        patch.object(core.time, "sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def browser(self, openings, after_capture=()):
        """A stand-in browser: what each opening of the panel reports, then what
        is still open each time its area has been captured."""
        from unittest.mock import Mock
        from fxcss import core
        openings, after_capture = iter(openings), iter(after_capture)
        answers = {core.SCREEN_GEOMETRY: lambda: {"scale": 1, "dpr": 2},
                   core.PANEL_RECT: lambda: next(after_capture)}
        m = Mock()
        m.async_script.side_effect = lambda script, args=None: (
            next(openings) if script == core.OPEN_PANEL else True)
        m.script.side_effect = lambda script, args=None: answers.get(script, lambda: True)()
        return m

    def calls(self, method, script):
        return sum(call.args[0] == script for call in method.call_args_list)

    def shot(self, m):
        """`fxcss shot` with every view captured but the account panel, which
        goes through the real panel code against the stand-in browser."""
        import argparse
        import contextlib
        import io
        from unittest.mock import MagicMock, patch
        from PIL import Image
        from fxcss import capture, cli, core
        theme = self.root / "theme"
        (theme / "chrome").mkdir(parents=True)
        (theme / "chrome" / "userChrome.css").write_text("", encoding="utf-8")

        def views(session, outdir, modes, variants, toolbar, coverage):
            for name in capture.expected_views():
                if name != self.VIEW:
                    Image.new("RGB", (4, 4)).save(outdir / f"{name}.png")
            core._panel_view(m, outdir, self.VIEW, "account-panel", coverage)
            return {"version": "150.0"}

        out, err = io.StringIO(), io.StringIO()
        with patch.object(core, "Session", MagicMock()), \
                patch.object(core, "_capture_views", views), \
                patch.object(cli, "choose_firefox", return_value="firefox"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.cmd_shot(argparse.Namespace(theme=theme, firefox=None, out=self.out))
        return code, out.getvalue(), err.getvalue()

    def panel_shot(self, m, which="account-panel"):
        import contextlib
        import io
        from fxcss import core
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = core._panel_shot(m, self.out, self.VIEW, which)
        return result, out.getvalue()

    def test_a_panel_with_no_rectangle_fails_its_view_in_one_line(self):
        from fxcss import capture, core
        m = self.browser([{"rect": [0, 0, 0, 0]}] * core.PANEL_ATTEMPTS)
        code, out, err = self.shot(m)
        self.assertEqual(code, 2)
        self.assertEqual(err, f"error: could not capture {self.VIEW}: {capture.PANEL_LOST}\n")
        self.assertIn("Firefox probably lost focus", err)
        self.assertIn("run the capture again without using the machine", err)
        self.assertNotIn("Traceback", out + err)
        self.assertEqual(self.grabbed, [])
        self.assertEqual(self.calls(m.async_script, core.OPEN_PANEL), core.PANEL_ATTEMPTS)
        self.assertIn(f"  failed {self.VIEW}: {capture.PANEL_LOST}\n", out)
        self.assertFalse((self.out / f"{self.VIEW}.png").exists())
        views = json.loads((self.out / capture.REPORT).read_text(encoding="utf-8"))["views"]
        self.assertEqual(views[self.VIEW], {"status": "failed", "reason": capture.PANEL_LOST})
        # The run carried on: every other view is there to look at.
        self.assertEqual({v["status"] for name, v in views.items() if name != self.VIEW},
                         {"captured"})
        with self.assertRaisesRegex(ValueError, "incomplete capture: " + self.VIEW):
            capture.validate_coverage(self.out)

    def test_a_panel_that_closed_is_opened_again_and_captured(self):
        from PIL import Image
        from fxcss import capture, core
        m = self.browser([{"rect": [0, 0, 0, 0]}, {"rect": self.RECT}], after_capture=[self.RECT])
        code, out, err = self.shot(m)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.calls(m.async_script, core.OPEN_PANEL), 2)
        # Brought to the front again before each opening, and closed after each.
        self.assertEqual(self.calls(m.async_script, core.ACTIVATE_WINDOW), 2)
        self.assertEqual(self.calls(m.script, core.CLOSE_PANELS), 2)
        self.assertIn(f"  note: {self.VIEW}: the panel had no size; opening it again "
                      "(attempt 2 of 3)\n", out)
        self.assertEqual(self.grabbed[0], (100, 80, 320, 240))
        with Image.open(self.out / f"{self.VIEW}.png") as image:
            self.assertEqual(image.size, (640, 480))
        views = json.loads((self.out / capture.REPORT).read_text(encoding="utf-8"))["views"]
        self.assertEqual(views[self.VIEW], {"status": "captured"})

    def test_every_way_of_having_no_panel_is_retried_then_given_up(self):
        from fxcss import core
        for opening in ({"rect": [0, 0, 0, 0]}, {"rect": [100, 80, 0, 240]},
                        {"closed": "the panel closed as soon as it opened"},
                        {"closed": "the panel did not open"}):
            with self.subTest(opening=opening):
                m = self.browser([opening] * core.PANEL_ATTEMPTS)
                with self.assertRaises(core.PanelLost):
                    self.panel_shot(m)
                self.assertEqual(self.calls(m.async_script, core.OPEN_PANEL), core.PANEL_ATTEMPTS)
                self.assertEqual(self.calls(m.script, core.CLOSE_PANELS), core.PANEL_ATTEMPTS)
                self.assertEqual(self.grabbed, [])

    def test_a_capture_is_discarded_when_the_panel_closed_during_it(self):
        from fxcss import core
        # Two captures of what a closed panel leaves behind agree with each
        # other, so agreement alone would save the page as the panel.
        m = self.browser([{"rect": self.RECT}] * core.PANEL_ATTEMPTS,
                         after_capture=[None] * core.PANEL_ATTEMPTS)
        with self.assertRaises(core.PanelLost):
            self.panel_shot(m)
        self.assertGreaterEqual(len(self.grabbed), core.PANEL_ATTEMPTS)
        self.assertEqual(list(self.out.glob("*.png")), [])

        m = self.browser([{"rect": self.RECT}] * 2, after_capture=[None, self.RECT])
        result, out = self.panel_shot(m)
        self.assertIsNone(result)
        self.assertIn("the panel closed while it was being captured; opening it again", out)
        self.assertTrue((self.out / f"{self.VIEW}.png").is_file())

    def test_a_window_in_front_of_firefox_is_not_saved_as_the_panel(self):
        from fxcss import core
        # Firefox goes on calling a panel open, with a size, behind another
        # window, so only the screen can say the capture is of something else.
        self.differences = [200] * core.PANEL_ATTEMPTS
        m = self.browser([{"rect": self.RECT}] * core.PANEL_ATTEMPTS,
                         after_capture=[self.RECT] * core.PANEL_ATTEMPTS)
        with self.assertRaises(core.PanelLost):
            self.panel_shot(m)
        self.assertEqual(self.compared, [self.RECT] * core.PANEL_ATTEMPTS)
        self.assertEqual(list(self.out.glob("*.png")), [])

        self.differences = [200]
        m = self.browser([{"rect": self.RECT}] * 2, after_capture=[self.RECT] * 2)
        result, out = self.panel_shot(m)
        self.assertIsNone(result)
        self.assertIn("another window was in front of Firefox; opening it again", out)
        self.assertTrue((self.out / f"{self.VIEW}.png").is_file())

    def test_the_screen_is_compared_with_firefox_apart_from_the_panel(self):
        import io
        from unittest.mock import Mock, patch
        from PIL import Image
        from fxcss import core
        # A 200x100 window at twice the density, 300,150 on the screen, with a
        # navy navigation bar 10 down and 40 tall.
        window = Image.new("RGB", (400, 200), "white")
        window.paste("navy", (0, 20, 400, 100))
        png = io.BytesIO()
        window.save(png, "PNG")
        m = Mock()
        m.script.return_value = {"x": 300, "y": 150, "dpr": 2, "scale": 1,
                                 "navbar": [0, 10, 200, 40]}

        def difference(on_screen, apart_from=None):
            with patch.object(core, "_screen_grab", return_value=on_screen) as grab, \
                    patch.object(core, "_capture_png", return_value=png.getvalue()):
                result = self.real_difference(m, apart_from)
            self.assertEqual(grab.call_args.args[0], (300, 160, 200, 40))
            return result

        self.assertLess(difference(Image.new("RGB", (200, 40), "navy")), 1)
        self.assertGreater(difference(Image.new("RGB", (200, 40), "white")),
                           core.SCREEN_DIFFERENCE_LIMIT)
        # A panel a theme has moved over the right half of the navigation bar
        # is on the screen and not in Firefox's own picture of its window.
        under_panel = Image.new("RGB", (200, 40), "navy")
        under_panel.paste("white", (100, 0, 200, 40))
        self.assertGreater(difference(under_panel), core.SCREEN_DIFFERENCE_LIMIT)
        self.assertLess(difference(under_panel, apart_from=[400, 150, 100, 300]), 1)

    def test_a_search_menu_that_will_not_open_is_a_failure_not_a_skip(self):
        from unittest.mock import patch
        from fxcss import core
        m = self.browser([])
        with patch.object(core, "_open_search_menu", return_value=False) as click, \
                self.assertRaises(core.PanelLost):
            self.panel_shot(m, "search-menu")
        self.assertEqual(click.call_count, 2 * core.PANEL_ATTEMPTS)

    def test_a_missing_button_is_unsupported_and_not_retried(self):
        import contextlib
        import io
        from fxcss import core
        reason = "no account button on this Firefox"
        m = self.browser([{"skip": reason}])
        coverage = {"unsupported": {}, "failed": {}}
        with contextlib.redirect_stdout(io.StringIO()):
            core._panel_view(m, self.out, self.VIEW, "account-panel", coverage)
        self.assertEqual(coverage, {"unsupported": {self.VIEW: reason}, "failed": {}})
        self.assertEqual(self.calls(m.async_script, core.OPEN_PANEL), 1)

    def test_a_screen_that_cannot_be_captured_never_opens_the_panel(self):
        import contextlib
        import io
        from fxcss import capture, core
        m = self.browser([])
        coverage = {"unsupported": {}, "failed": {}}
        with contextlib.redirect_stdout(io.StringIO()):
            core._panel_view(m, self.out, self.VIEW, "account-panel", coverage,
                             capture.SCREEN_CAPTURE_REASONS[1])
        self.assertEqual(coverage["unsupported"], {self.VIEW: capture.SCREEN_CAPTURE_REASONS[1]})
        m.async_script.assert_not_called()

    def test_the_closing_line_names_each_failed_view_once(self):
        from fxcss import capture
        line = capture.failure_summary({"light-08-app-menu": capture.PANEL_LOST,
                                        "dark-10-account-panel": capture.PANEL_LOST})
        self.assertEqual(line, "could not capture dark-10-account-panel, light-08-app-menu: "
                               + capture.PANEL_LOST)
        self.assertNotIn("\n", line)

    def test_check_shows_a_failed_view_as_it_happens(self):
        import io
        from fxcss import capture, check
        log, terminal = io.StringIO(), io.StringIO()
        progress = check.CaptureProgress(log, terminal, 43)
        progress.write("  captured dark-09-extensions-panel.png (94 KB)\n"
                       f"  failed {self.VIEW}: {capture.PANEL_LOST}\n")
        self.assertEqual(terminal.getvalue().splitlines()[1],
                         f"  view 2/43: {self.VIEW} failed ({capture.PANEL_LOST})")
        self.assertIn(f"  failed {self.VIEW}: ", log.getvalue())

    def test_a_failed_capture_from_any_command_is_one_line_and_not_a_pass(self):
        import contextlib
        import io
        from unittest.mock import patch
        from fxcss import capture, cli, core
        message = capture.failure_summary({self.VIEW: capture.PANEL_LOST})
        err = io.StringIO()
        # `try --shot` has no handler of its own for a failed capture.
        with patch.object(cli, "cmd_try", side_effect=core.CaptureError(message)), \
                contextlib.redirect_stderr(err):
            code = cli.main(["try", "owner/theme", "--shot", str(self.out)])
        self.assertEqual(code, 2)
        self.assertEqual(err.getvalue().strip(), "error: " + message)


class ScreenCheckTests(unittest.TestCase):
    """One check of the screen does not decide the panel views.

    Before the panel views a run brings Firefox to the front and compares a
    screen capture of the navigation bar with Firefox's own picture of it. A
    window that came to the front between those two steps failed that one
    comparison, and every panel view in both colour schemes was recorded as
    unsupported: a reason the coverage check accepts, so the run passed
    without them.
    """

    PANEL_VIEWS = [f"{mode}-{key}" for mode in ("light", "dark")
                   for key in ("07-search-menu", "08-app-menu", "09-extensions-panel",
                               "10-account-panel")]
    OTHER_WINDOW = 200

    def setUp(self):
        from unittest.mock import Mock, patch
        from fxcss import core
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "shots"
        self.out.mkdir()
        # What each check of the screen finds, as a difference from Firefox's
        # own picture or an error, then what every later check finds.
        self.checks, self.then = [], 0
        self.events = []

        def difference(m, apart_from=None):
            self.events.append("check")
            found = self.checks.pop(0) if self.checks else self.then
            if isinstance(found, Exception):
                raise found
            return found

        def async_script(script, args=None):
            if script == core.ACTIVATE_WINDOW:
                self.events.append("front")
                return True
            return None

        self.m = Mock()
        self.m.async_script.side_effect = async_script
        for patcher in (patch.object(core, "_screen_difference", difference),
                        patch.object(core.time, "sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self):
        import contextlib
        import io
        from fxcss import core
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = core._screen_capture_problem(self.m)
        return result, out.getvalue()

    def surface_views(self):
        """The surface views against a stand-in browser with a search engine
        button and nothing else to capture. Returns the coverage, the panel
        views that went on to be opened, and what was printed."""
        import contextlib
        import io
        from unittest.mock import Mock, patch
        from fxcss import core
        answers = {core.SURFACE_WINDOW: [1280, 900], core.VIEWPORT_SIZE: [1280, 800],
                   core.SEARCH_BUTTON: [600, 40, 24, 24]}
        self.m.script.side_effect = lambda script, args=None: answers.get(script)
        coverage = {"info": {}, "unsupported": {}, "failed": {}}
        out = io.StringIO()
        with patch.object(core, "_panel_shot", return_value=None) as opened, \
                contextlib.redirect_stdout(out):
            core._capture_surface_views(Mock(m=self.m), self.out, ("light", "dark"), coverage)
        return coverage, [call.args[2] for call in opened.call_args_list], out.getvalue()

    def shot(self):
        """`fxcss shot` with every other view captured, and the panel views
        decided by the real screen check against the stand-in browser."""
        import argparse
        import contextlib
        import io
        from unittest.mock import MagicMock, patch
        from PIL import Image
        from fxcss import capture, cli, core
        theme = self.root / "theme"
        (theme / "chrome").mkdir(parents=True)
        (theme / "chrome" / "userChrome.css").write_text("", encoding="utf-8")

        def save(m, outdir, name, which):
            Image.new("RGB", (4, 4)).save(outdir / f"{name}.png")

        def views(session, outdir, modes, variants, toolbar, coverage):
            for name in capture.expected_views():
                if name not in self.PANEL_VIEWS:
                    save(None, outdir, name, None)
            problem = core._screen_capture_problem(self.m)
            for name in self.PANEL_VIEWS:
                core._panel_view(self.m, outdir, name, name.split("-", 2)[2], coverage, problem)
            return {"version": "150.0"}

        out, err = io.StringIO(), io.StringIO()
        with patch.object(core, "Session", MagicMock()), \
                patch.object(core, "_capture_views", views), \
                patch.object(core, "_panel_shot", side_effect=save), \
                patch.object(cli, "choose_firefox", return_value="firefox"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.cmd_shot(argparse.Namespace(theme=theme, firefox=None, out=self.out))
        report = json.loads((self.out / capture.REPORT).read_text(encoding="utf-8"))
        return code, out.getvalue(), err.getvalue(), report["views"]

    def test_a_screen_showing_firefox_is_checked_once(self):
        result, out = self.check()
        self.assertIsNone(result)
        self.assertEqual(self.events, ["front", "check"])
        self.assertEqual(out, "")

    def test_a_window_in_front_for_one_check_is_not_the_verdict(self):
        from fxcss import core
        self.checks = [self.OTHER_WINDOW]
        result, out = self.check()
        self.assertIsNone(result)
        # Brought to the front again before the second check, not only the first.
        self.assertEqual(self.events, ["front", "check", "front", "check"])
        self.assertEqual(out, "  note: the screen shows something other than Firefox there "
                              "(mean difference 200.0); bringing Firefox to the front and "
                              "checking again (attempt 2 of 3)\n")
        core.time.sleep.assert_called_once()

    def test_the_last_check_counts_as_much_as_the_first(self):
        from fxcss import core
        self.checks = [self.OTHER_WINDOW] * (core.SCREEN_CHECK_ATTEMPTS - 1)
        result, out = self.check()
        self.assertIsNone(result)
        self.assertEqual(self.events, ["front", "check"] * core.SCREEN_CHECK_ATTEMPTS)
        self.assertIn(f"(attempt {core.SCREEN_CHECK_ATTEMPTS} of {core.SCREEN_CHECK_ATTEMPTS})",
                      out)

    def test_a_screen_that_never_shows_firefox_is_given_up_on(self):
        from fxcss import capture, core
        self.then = self.OTHER_WINDOW
        result, out = self.check()
        self.assertEqual(result, capture.SCREEN_NOT_SEEN)
        self.assertEqual(self.events, ["front", "check"] * core.SCREEN_CHECK_ATTEMPTS)
        last = out.splitlines()[-1]
        self.assertTrue(last.startswith("  warning: the screen still shows"), last)
        self.assertIn(f"still shows something other than Firefox there after "
                      f"{core.SCREEN_CHECK_ATTEMPTS} checks (mean difference 200.0)", last)
        self.assertIn("run the capture again without using the machine", last)

    def test_a_capture_that_cannot_be_made_is_not_tried_again(self):
        import subprocess
        from fxcss import capture
        # No screen-recording permission, no display to capture, a Wayland
        # session: none of these is different a second later.
        for error in (OSError("screen grab failed"),
                      subprocess.CalledProcessError(1, ["screencapture", "-x"]),
                      ValueError("no image")):
            with self.subTest(error=error):
                self.events.clear()
                self.checks = [error]
                result, out = self.check()
                self.assertEqual(result, capture.SCREEN_NOT_SEEN)
                self.assertEqual(self.events, ["front", "check"])
                self.assertTrue(out.startswith("  note: screen capture failed: "), out)
                self.assertEqual(out.count("\n"), 1)
        self.events.clear()
        self.checks = [self.OTHER_WINDOW, OSError("screen grab failed")]
        result, out = self.check()
        self.assertEqual(result, capture.SCREEN_NOT_SEEN)
        self.assertEqual(self.events, ["front", "check"] * 2)

    def test_without_pillow_the_window_is_left_where_it_is(self):
        import sys
        from unittest.mock import patch
        from fxcss import capture
        with patch.dict(sys.modules, {"PIL": None}):
            result, out = self.check()
        self.assertEqual(result, capture.NO_PILLOW)
        self.assertEqual(self.events, [])

    def test_a_browser_error_is_not_taken_for_a_screen_problem(self):
        from fxcss import core
        self.checks = [core.MarionetteError("no such window")]
        with self.assertRaises(core.MarionetteError):
            self.check()

    def test_one_failed_check_no_longer_costs_a_run_its_panel_views(self):
        self.checks = [self.OTHER_WINDOW]
        coverage, opened, out = self.surface_views()
        self.assertEqual(opened, self.PANEL_VIEWS)
        self.assertEqual((coverage["unsupported"], coverage["failed"]), ({}, {}))
        self.assertNotIn("unsupported", out)
        # Checked once for the run, not once for each colour scheme.
        self.assertEqual(self.events.count("check"), 2)

    def test_one_verdict_covers_the_panel_views_of_both_colour_schemes(self):
        from fxcss import capture, core
        self.then = self.OTHER_WINDOW
        coverage, opened, out = self.surface_views()
        self.assertEqual(opened, [])
        self.assertEqual(coverage["unsupported"],
                         dict.fromkeys(self.PANEL_VIEWS, capture.SCREEN_NOT_SEEN))
        self.assertEqual(coverage["failed"], {})
        self.assertEqual(self.events.count("check"), core.SCREEN_CHECK_ATTEMPTS)

    def test_shot_keeps_its_panel_views_after_one_failed_check(self):
        self.checks = [self.OTHER_WINDOW]
        code, out, err, views = self.shot()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual({view["status"] for view in views.values()}, {"captured"})

    def test_a_screen_that_still_shows_something_else_is_unsupported_not_failed(self):
        from fxcss import capture
        # Another window is one way to get here. A strongly coloured toolbar
        # on a wide-gamut display is another, and so is a screen capture that
        # returns a picture with no Firefox in it; those are the same on every
        # run, and failing would leave them with no capture at all.
        self.then = self.OTHER_WINDOW
        code, out, err, views = self.shot()
        self.assertEqual((code, err), (0, ""))
        for name in self.PANEL_VIEWS:
            self.assertIn(f"  unsupported {name}: {capture.SCREEN_NOT_SEEN}\n", out)
            self.assertEqual(views[name], {"status": "unsupported",
                                           "reason": capture.SCREEN_NOT_SEEN})
        self.assertIn("run the capture again without using the machine", out)
        self.assertEqual(sum(view["status"] == "captured" for view in views.values()),
                         len(views) - len(self.PANEL_VIEWS))
        capture.validate_coverage(self.out)

    def test_a_capture_that_cannot_be_made_stays_unsupported(self):
        from fxcss import capture
        # What a runner without a screen to capture reports, and passes with.
        self.checks = [OSError("screen grab failed")]
        code, out, err, views = self.shot()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual({views[name]["reason"] for name in self.PANEL_VIEWS},
                         {capture.SCREEN_NOT_SEEN})
        self.assertNotIn("checking again", out)
        capture.validate_coverage(self.out)


class SubcommandUsageTests(unittest.TestCase):
    """Every subcommand introduces itself as `fxcss <name>`.

    Before Python 3.14 argparse builds a subparser's name from the parent's
    usage line, and the parent's is written by hand, so `fxcss new` called
    itself `fxcss <command> [options] new` in its usage and its errors.
    """

    def subparsers(self):
        import argparse
        from fxcss import cli
        (action,) = [a for a in cli.build_parser()._actions
                     if isinstance(a, argparse._SubParsersAction)]
        return action.choices

    def test_each_one_is_named_after_the_program_and_itself(self):
        for name, parser in self.subparsers().items():
            with self.subTest(command=name):
                self.assertEqual(parser.prog, f"fxcss {name}")

    def test_an_error_says_which_command_it_came_from(self):
        import contextlib
        import io
        import os
        from unittest import mock
        from fxcss import cli
        err = io.StringIO()
        # NO_COLOR: from Python 3.14 argparse colours its own usage line.
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            cli.build_parser().parse_args(["new"])
        self.assertIn("usage: fxcss new ", err.getvalue())
        self.assertIn("fxcss new: error:", err.getvalue())
        self.assertNotIn("<command>", err.getvalue())


if __name__ == "__main__":
    unittest.main()
