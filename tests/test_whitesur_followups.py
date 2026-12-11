"""Tests for WhiteSur Firefox 162 audit follow-ups: macOS profile isolation,
audit fallback var() handling, --strict-vars on undefined reads, reachable
native import slots in apply_variants / install, workflow concurrency/cleanup
retries & races, changelog grammar, and new surfaces.
"""

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fxcss import audit, capture, cli, core, fetch, install, omni, scaffold


class MacOSProfileIsolationTests(unittest.TestCase):
    def test_darwin_sets_moz_app_data_inside_workdir_without_cffixed_home(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            session = core.Session.__new__(core.Session)
            session.firefox = "firefox"
            session.workdir = root / "work"
            session.workdir.mkdir()
            session.profile = session.workdir / "profile"
            session.port = 4242
            session.apply_harness_css = mock.Mock()
            with mock.patch.object(core.sys, "platform", "darwin"), \
                    mock.patch.dict(os.environ, {}, clear=False), \
                    mock.patch.object(core.subprocess, "Popen") as launch, \
                    mock.patch.object(core, "Marionette"):
                before_app = os.environ.get("MOZ_APP_DATA")
                session._start_browser()
                child_env = launch.call_args.kwargs["env"]
                self.assertEqual(child_env["MOZ_APP_DATA"], str(session.workdir / "app-data"))
                self.assertEqual(child_env["MOZ_LOCAL_APP_DATA"], str(session.workdir / "local-app-data"))
                self.assertTrue((session.workdir / "app-data").is_dir())
                self.assertTrue((session.workdir / "local-app-data").is_dir())
                self.assertNotIn("CFFIXED_USER_HOME", child_env)
                self.assertEqual(os.environ.get("MOZ_APP_DATA"), before_app)

    def test_non_darwin_does_not_inject_moz_app_data(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            session = core.Session.__new__(core.Session)
            session.firefox = "firefox"
            session.workdir = root / "work"
            session.workdir.mkdir()
            session.profile = session.workdir / "profile"
            session.port = 4242
            session.apply_harness_css = mock.Mock()
            with mock.patch.object(core.sys, "platform", "linux"), \
                    mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(core.subprocess, "Popen") as launch, \
                    mock.patch.object(core, "Marionette"):
                session._start_browser()
                child_env = launch.call_args.kwargs["env"]
                self.assertNotIn("MOZ_APP_DATA", child_env)
                self.assertNotIn("MOZ_LOCAL_APP_DATA", child_env)

    def test_startup_failure_includes_bounded_firefox_stderr_tail(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            session = core.Session.__new__(core.Session)
            session.firefox = "firefox"
            session.workdir = root / "work"
            session.workdir.mkdir()
            session.profile = session.workdir / "profile"
            session.port = 4242

            def fake_popen(cmd, env=None, stdout=None, stderr=None):
                stderr.write(b"noise\n" * 5000)
                stderr.write(b"Error: Could not find profile folder.\n")
                stderr.flush()
                return mock.Mock(poll=mock.Mock(return_value=1))

            fake_m = mock.Mock()
            fake_m.connect.side_effect = core.MarionetteError("connection refused")
            with mock.patch.object(core.subprocess, "Popen", side_effect=fake_popen), \
                    mock.patch.object(core, "Marionette", return_value=fake_m):
                with self.assertRaises(core.MarionetteError) as ctx:
                    session._start_browser()
            msg = str(ctx.exception)
            self.assertIn("Could not find profile folder.", msg)
            self.assertLess(len(msg), 1000)


class AuditVarFallbackAndStrictVarsTests(unittest.TestCase):
    PACK = {
        "declared": {"--toolbarbutton-padding-inner", "--known-primary"},
        "consumed": {
            "--toolbarbutton-padding-inner": ["omni!a.css"],
            "--consumed-only-hook": ["omni!hook.css"],
        },
        "devtools_declared": {"--devtools-primary"},
        "devtools_consumed": {"--devtools-primary": ["omni!dt.css"]},
        "ids": set(),
        "classes": set(),
        "paths": [],
    }

    def _classify(self, css, pack=None, firefox_knows=()):
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "chrome").mkdir()
            (theme / "chrome" / "userChrome.css").write_text(css, encoding="utf-8")
            static = audit.collect_unused(theme)
            return audit.classify_unused(static, set(firefox_knows), pack=pack)

    def test_guarded_fallback_var_is_not_flagged_undefined(self):
        css = (
            "#nav-bar {\n"
            "  padding: var(--toolbarbutton-padding-inner, var(--toolbarbutton-inner-padding));\n"
            "  color: var(--known-primary, color-mix(in srgb, var(--old-mix-var) 50%, red));\n"
            "  margin: var(\n"
            "    --known-primary,\n"
            "    var(--old-multiline-fallback, 4px)\n"
            "  );\n"
            "}\n"
        )
        result = self._classify(css, pack=self.PACK)
        self.assertEqual(result["missing_properties"], [])

    def test_consumed_only_firefox_hook_does_not_guard_unknown_fallback(self):
        css = "#nav-bar { color: var(--consumed-only-hook, var(--typo-fallback)); }\n"
        result = self._classify(css, pack=self.PACK)
        names = [item["name"] for item in result["missing_properties"]]
        self.assertEqual(names, ["--typo-fallback"])

    def test_fallback_guarded_by_theme_defined_var_is_not_flagged(self):
        css = (
            ":root { --theme-pad: 4px; }\n"
            "#nav-bar { padding: var(--theme-pad, var(--legacy-firefox-pad)); }\n"
        )
        result = self._classify(css, pack=self.PACK)
        self.assertEqual(result["missing_properties"], [])

    def test_same_var_used_both_guarded_and_bare_is_flagged_at_unguarded_line(self):
        css = (
            "#a { padding: var(--toolbarbutton-padding-inner, var(--old-pad)); }\n"
            "#b { padding: var(--old-pad); }\n"
        )
        result = self._classify(css, pack=self.PACK)
        missing = result["missing_properties"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["name"], "--old-pad")
        self.assertEqual(missing[0]["line"], 2)
        self.assertEqual(missing[0]["uses"], 1)
        self.assertFalse(missing[0]["has_fallback"])

    def test_both_unknown_primary_and_unknown_fallback_are_flagged(self):
        css = "#nav-bar { padding: var(--typo-primary, var(--typo-fallback)); }\n"
        result = self._classify(css, pack=self.PACK)
        by_name = {item["name"]: item for item in result["missing_properties"]}
        self.assertEqual(sorted(by_name), ["--typo-fallback", "--typo-primary"])
        self.assertTrue(by_name["--typo-primary"]["has_fallback"])
        self.assertFalse(by_name["--typo-fallback"]["has_fallback"])

    def test_devtools_only_primary_does_not_guard_browser_chrome_fallback(self):
        css = "#nav-bar { color: var(--devtools-primary, var(--legacy-fallback)); }\n"
        result = self._classify(css, pack=self.PACK)
        names = [item["name"] for item in result["missing_properties"]]
        self.assertEqual(names, ["--devtools-primary", "--legacy-fallback"])

    def test_strings_continuations_escapes_and_hyphenated_functions(self):
        css = (
            ':root { --accent\\+main: red; }\n'
            '#nav-bar {\n'
            '  color: var(--accent\\+main);\n'
            '  content: "var(--inside-string)";\n'
            '  content: "continued \\\n'
            'var(--inside-continued-string)";\n'
            '  width: my-var(--not-css-var);\n'
            '}\n'
        )
        result = self._classify(css, pack=self.PACK)
        self.assertEqual(result["missing_properties"], [])

    def test_fxcss_keep_is_comment_only_per_location_and_does_not_hide_def_line_typos(self):
        css = (
            "#a { --known-override: var(--typo-on-def-line); /* fxcss-keep */ }\n"
            '#b { content: "fxcss-keep"; color: var(--string-not-comment); }\n'
            "#c { color: var(--per-line-var); }\n"
            "#d { color: var(--per-line-var); /* fxcss-keep */ }\n"
            "#e { color: var(\n"
            "  --multiline-kept\n"
            "); /* fxcss-keep */ }\n"
        )
        result = self._classify(css, pack=self.PACK)
        by_name = {item["name"]: item for item in result["missing_properties"]}
        self.assertIn("--typo-on-def-line", by_name)
        self.assertIn("--string-not-comment", by_name)
        self.assertIn("--per-line-var", by_name)
        self.assertEqual(by_name["--per-line-var"]["line"], 3)
        self.assertEqual(by_name["--per-line-var"]["uses"], 1)
        self.assertNotIn("--multiline-kept", by_name)
        self.assertIn("--multiline-kept", result["kept"])

    def test_deep_nested_var_fallbacks_stay_linear_and_fast(self):
        # 400 nested var() calls would produce ~80k guard entries if copied per level.
        depth = 400
        expr = "".join(f"var(--p-{i}, " for i in range(depth)) + "1px" + (")" * depth)
        css = ":root { --p-0: 2px; }\n#nav-bar { padding: " + expr + "; }\n"
        result = self._classify(css, pack=self.PACK)
        self.assertEqual(result["missing_properties"], [])

    def test_custom_properties_keeps_four_tuple_contract(self):
        with tempfile.TemporaryDirectory() as td:
            sheet = Path(td) / "a.css"
            sheet.write_text(":root { --a: 1px; color: var(--a, var(--b)); }\n", encoding="utf-8")
            result = audit.custom_properties([sheet])
            self.assertEqual(len(result), 4)
            defined, used, kept, devtools = result
            self.assertIn("--a", defined)
            self.assertIn("--b", used)

    def _run_cmd_audit(self, css, pack=None, strict_vars=True, no_unused=True):
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "chrome").mkdir()
            (theme / "chrome" / "userChrome.css").write_text(css, encoding="utf-8")
            args = argparse.Namespace(
                theme=theme, firefox="firefox", no_unused=no_unused,
                strict=True, strict_vars=strict_vars, no_colour=True, all=False, patch=None,
            )
            buf = io.StringIO()
            with mock.patch.object(cli, "choose_firefox", return_value="firefox"), \
                    mock.patch.object(omni, "scan", return_value=pack), \
                    mock.patch.object(core, "Session"), \
                    mock.patch.object(audit, "audit", return_value={"findings": []}), \
                    mock.patch.object(audit, "report"), \
                    mock.patch.object(audit, "collect_dom", return_value={}), \
                    mock.patch.object(audit, "probe_properties", return_value=set()), \
                    contextlib.redirect_stdout(buf):
                code = cli.cmd_audit(args)
            return code, buf.getvalue()

    def test_strict_vars_fails_on_unfallback_undefined_var_only_when_packed(self):
        code, out = self._run_cmd_audit("#nav-bar { color: var(--gone-var); }\n", pack=self.PACK)
        self.assertEqual(code, 1)
        self.assertIn("--strict-vars", out)
        self.assertIn("--gone-var", out)

        # Literal fallback hook remains advisory under --strict-vars.
        code_fb, _ = self._run_cmd_audit("#nav-bar { padding: var(--user-hook, 4px); }\n", pack=self.PACK)
        self.assertEqual(code_fb, 0)

        # Without omni.ja (unpacked live probe), undefined reads stay advisory.
        code_unpacked, _ = self._run_cmd_audit("#nav-bar { color: var(--gone-var); }\n", pack=None)
        self.assertEqual(code_unpacked, 0)


class ApplyVariantsAndShotWithTests(unittest.TestCase):
    def test_apply_variants_honours_native_slot_for_chrome_and_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = root / "theme"
            (theme / "chrome" / "WhiteSur").mkdir(parents=True)
            (theme / "custom").mkdir()
            (theme / "chrome" / "userChrome.css").write_text('@import "WhiteSur/theme.css";\n', encoding="utf-8")
            (theme / "chrome" / "WhiteSur" / "theme.css").write_text(
                '@import "custom/theme-nord.css";\n@import "contrast.css";\n', encoding="utf-8")
            (theme / "chrome" / "WhiteSur" / "contrast.css").write_text(
                ":root { --accent: blue; }\n", encoding="utf-8")
            (theme / "chrome" / "userContent.css").write_text(
                '@import "WhiteSur/custom/theme-nord.css";\n', encoding="utf-8")
            nord = theme / "custom" / "theme-nord.css"
            nord.write_text(":root { --accent: #88c0d0; }\n", encoding="utf-8")

            profile = root / "profile"
            core.build_profile(theme, profile)
            fetch.apply_variants(profile, [nord])

            slot = profile / "chrome" / "WhiteSur" / "custom" / "theme-nord.css"
            self.assertTrue(slot.is_file())
            self.assertIn(nord.resolve().as_uri(), slot.read_text(encoding="utf-8"))
            self.assertFalse((profile / "chrome" / "fxcss-base-userChrome.css").exists())
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(encoding="utf-8"),
                '@import "WhiteSur/theme.css";\n',
            )

    def test_apply_variants_ignores_unreachable_slots_and_fills_both_distinct_slots(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = root / "theme"
            (theme / "chrome" / "extras").mkdir(parents=True)
            (theme / "chrome" / "custom").mkdir(parents=True)
            (theme / "custom").mkdir()
            # Unreachable orphan + unselected option sheet must NOT steal the slot.
            (theme / "chrome" / "extras" / "abandoned.css").write_text(
                '@import "unused/opt.css";\n', encoding="utf-8")
            (theme / "chrome" / "custom" / "bundle.css").write_text(
                '@import "opt.css";\n', encoding="utf-8")
            (theme / "chrome" / "userChrome.css").write_text(
                "#nav-bar { color: red; }\n", encoding="utf-8")
            opt = theme / "custom" / "opt.css"
            opt.write_text(":root { --x: 1; }\n", encoding="utf-8")

            profile = root / "profile1"
            core.build_profile(theme, profile)
            fetch.apply_variants(profile, [opt])
            self.assertFalse((profile / "chrome" / "extras" / "unused" / "opt.css").exists())
            self.assertFalse((profile / "chrome" / "custom" / "opt.css").exists())
            self.assertIn(opt.resolve().as_uri(),
                          (profile / "chrome" / "userChrome.css").read_text(encoding="utf-8"))

            # Separate reachable slots in userChrome.css and userContent.css: BOTH get filled.
            (theme / "chrome" / "userChrome.css").write_text('@import "nav/opt.css";\n', encoding="utf-8")
            (theme / "chrome" / "userContent.css").write_text('@import "content/opt.css";\n', encoding="utf-8")
            profile2 = root / "profile2"
            core.build_profile(theme, profile2)
            fetch.apply_variants(profile2, [opt])
            self.assertTrue((profile2 / "chrome" / "nav" / "opt.css").is_file())
            self.assertTrue((profile2 / "chrome" / "content" / "opt.css").is_file())
            self.assertFalse((profile2 / "chrome" / "fxcss-base-userChrome.css").exists())

            # Content-only slot still layers onto userChrome.css too.
            (theme / "chrome" / "userChrome.css").write_text("#nav-bar { color: red; }\n", encoding="utf-8")
            profile3 = root / "profile3"
            core.build_profile(theme, profile3)
            fetch.apply_variants(profile3, [opt])
            self.assertTrue((profile3 / "chrome" / "content" / "opt.css").is_file())
            self.assertIn(opt.resolve().as_uri(),
                          (profile3 / "chrome" / "userChrome.css").read_text(encoding="utf-8"))

    def test_apply_variants_rejects_occupied_and_colliding_slots_like_install(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = root / "theme"
            (theme / "chrome" / "custom").mkdir(parents=True)
            (theme / "a").mkdir()
            (theme / "b").mkdir()
            (theme / "chrome" / "userChrome.css").write_text('@import "custom/opt.css";\n', encoding="utf-8")
            first = theme / "a" / "opt.css"
            second = theme / "b" / "opt.css"
            first.write_text(":root { --x: 1; }\n", encoding="utf-8")
            second.write_text(":root { --x: 2; }\n", encoding="utf-8")

            profile = root / "profile"
            core.build_profile(theme, profile)
            with self.assertRaisesRegex(RuntimeError, "share the native import slot"):
                fetch.apply_variants(profile, [first, second])

            # Different existing file at the slot must raise instead of silently falling back.
            (profile / "chrome" / "custom" / "opt.css").write_text(":root { --x: 99; }\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "overwrite a different file"):
                fetch.apply_variants(profile, [first])

    def test_apply_variants_content_only_theme_wraps_user_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = root / "profile"
            (profile / "chrome").mkdir(parents=True)
            (profile / "chrome" / "userContent.css").write_text("body { color: black; }\n", encoding="utf-8")
            extra = root / "dark-content.css"
            extra.write_text("body { color: white; }\n", encoding="utf-8")

            fetch.apply_variants(profile, [extra])
            text = (profile / "chrome" / "userContent.css").read_text(encoding="utf-8")
            self.assertIn('@import "fxcss-base-userContent.css";', text)
            self.assertIn(extra.resolve().as_uri(), text)

    def test_cmd_shot_with_supports_subfolder_layout_and_skips_double_loading_variant(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Subfolder theme with optional sheet at repo root (flat/nested layout).
            theme = root / "repo"
            (theme / "firefox" / "chrome").mkdir(parents=True)
            (theme / "custom").mkdir()
            (theme / "firefox" / "chrome" / "userChrome.css").write_text(":root {}\n", encoding="utf-8")
            nord = theme / "custom" / "theme-nord.css"
            nord.write_text(":root { --a: #88c0d0; }\n", encoding="utf-8")

            seen = {}

            class FakeSession:
                def __init__(self, repo, firefox, **kwargs):
                    seen["kwargs"] = kwargs
                    self.theme_sheets = tuple(kwargs.get("theme_sheets") or ())

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            with mock.patch.object(cli, "choose_firefox", return_value="/fake/firefox"), \
                    mock.patch.object(core, "Session", FakeSession), \
                    mock.patch.object(core, "capture_views"), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["shot", "--theme", str(theme), "--out", str(root / "out"),
                                 "--with", "theme-nord"])
            self.assertEqual(code, 0)
            self.assertEqual([p.resolve() for p in seen["kwargs"]["theme_sheets"]], [nord.resolve()])

            # Verify --variants does not double-load a sheet already active via --with.
            out = root / "out2"
            session = mock.MagicMock()
            session.theme_sheets = (nord.resolve(),)
            session.info.return_value = {
                "version": "162.0", "os": "Darwin", "dpr": 2,
                "outer": [1280, 480], "legacyStylesheets": True,
            }
            vr = mock.MagicMock()
            vr.__enter__.return_value = vr
            session.capture_session.return_value = vr
            with mock.patch.object(core, "_shot", side_effect=lambda m, o, n, **kw: (o / f"{n}.png").write_bytes(b"png") or True), \
                    mock.patch.object(core.time, "sleep"):
                core.capture_views(session, out, variants={"theme-nord": nord}, views="variant-theme-nord")
            loaded = [c.args[0] for c in vr.m.script.call_args_list if c.args and c.args[0] == core.LOAD_VARIANT_SHEET]
            self.assertEqual(loaded, [])

            with mock.patch.object(cli, "choose_firefox", side_effect=AssertionError("should not launch")), \
                    contextlib.redirect_stderr(io.StringIO()), \
                    contextlib.redirect_stdout(io.StringIO()):
                bad = cli.main(["shot", "--theme", str(theme), "--out", str(root / "out"),
                                "--with", "does-not-exist"])
            self.assertEqual(bad, 2)


class ChangelogGrammarTests(unittest.TestCase):
    def _run_changelog(self, removed):
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "chrome").mkdir()
            (theme / "chrome" / "userChrome.css").write_text("#a, #b { color: red; }\n", encoding="utf-8")
            snap = theme / "base.json"
            snap.write_text(json.dumps({"version": "161.0", "ids": list(removed), "classes": []}), encoding="utf-8")
            fake_session = mock.MagicMock()
            fake_session.__enter__.return_value = fake_session
            fake_session.info.return_value = {"version": "162.0"}
            buf = io.StringIO()
            with mock.patch.object(cli, "choose_firefox", return_value="/fake/firefox"), \
                    mock.patch.object(core, "Session", return_value=fake_session), \
                    mock.patch.object(audit, "collect_dom", return_value={"ids": set(), "classes": set()}), \
                    contextlib.redirect_stdout(buf):
                code = cli.main(["changelog", "--theme", str(theme), "--baseline", str(snap)])
            self.assertEqual(code, 0)
            return buf.getvalue()

    def test_singular_and_plural_verb_agreement(self):
        one = self._run_changelog(["a"])
        self.assertIn("1 of them is used by this theme:", one)
        two = self._run_changelog(["a", "b"])
        self.assertIn("2 of them are used by this theme:", two)


class WorkflowConcurrencyAndCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.theme = self.root / "theme"
        (self.theme / "chrome").mkdir(parents=True)
        (self.theme / "chrome" / "userChrome.css").write_text(":root {}\n", encoding="utf-8")
        scaffold.write_workflows(self.theme, [])

    def workflow(self, name):
        return (self.theme / ".github" / "workflows" / name).read_text(encoding="utf-8")

    def test_publish_and_cleanup_have_safe_concurrency_and_no_pull_request_target(self):
        pub = self.workflow("pr-preview-publish.yml")
        self.assertIn("concurrency:\n  group: ci-previews\n  cancel-in-progress: false\n  queue: max", pub)
        cln = self.workflow("pr-preview-cleanup.yml")
        self.assertNotIn("pull_request_target:", cln)
        self.assertIn("branches: [master, main]", cln)
        self.assertIn("schedule:", cln)
        self.assertIn("workflow_dispatch:", cln)
        self.assertIn("pull-requests: read", cln)
        self.assertIn("concurrency:\n  group: ci-previews-cleanup\n  cancel-in-progress: false", cln)

    def _remote_entries(self, bare):
        out = subprocess.run(
            ["git", "--git-dir", str(bare), "ls-tree", "--name-only", "ci-previews"],
            check=True, capture_output=True, text=True,
        ).stdout
        return set(out.splitlines())

    @unittest.skipUnless(shutil.which("bash") and shutil.which("git"),
                         "workflow shell tests need bash and git")
    def test_cleanup_fetches_before_listing_prs_verifies_remote_and_handles_errors(self):
        from tests.test_workflows import script as extract_script
        body = extract_script(self.workflow("pr-preview-cleanup.yml"),
                              "Remove preview images for closed pull requests")
        bare = self.root / "origin.git"
        work = self.root / "work"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "init", str(work)], check=True, capture_output=True)

        def git(*args, cwd=work):
            subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)

        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.invalid")
        git("remote", "add", "origin", str(bare))
        git("checkout", "--orphan", "ci-previews")
        # Include pr-1 and pr-10 to prove exact line matching (not substring).
        for num in ("1", "10", "11", "12"):
            (work / f"pr-{num}").mkdir()
            (work / f"pr-{num}" / "img.png").write_bytes(b"png")
        (work / "README.md").write_text("previews\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "seed")
        git("push", "origin", "ci-previews")

        env = dict(os.environ, GITHUB_REPOSITORY="owner/repo", GH_TOKEN="tok")

        # Transport error from ls-remote must fail loudly, not claim "no ci-previews branch".
        bad_remote_stub = 'git() { if [ "$1" = ls-remote ]; then return 128; fi; command git "$@"; }\n'
        res = subprocess.run([shutil.which("bash"), "-c", bad_remote_stub + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 128)

        # API error must abort before deleting anything on origin.
        fail_stub = 'gh() { return 1; }\n'
        res = subprocess.run([shutil.which("bash"), "-c", fail_stub + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-1", "pr-10", "pr-11", "pr-12"})

        # Verify ordering: git fetch MUST run BEFORE gh api (so a PR opened and
        # published before fetch is included in open_prs and never deleted),
        # and verify --paginate + state=open are passed, and remote is updated.
        order_log = self.root / "order.log"
        gh_args_log = self.root / "gh-args.log"
        wrapper = (
            f'ORDER_LOG={order_log.as_posix()!r}\n'
            f'GH_LOG={gh_args_log.as_posix()!r}\n'
            'sleep() { :; }\n'
            'git() {\n'
            '  if [ "$1" = fetch ]; then echo fetch >> "$ORDER_LOG"; fi\n'
            '  command git "$@"\n'
            '}\n'
            'gh() {\n'
            '  echo gh >> "$ORDER_LOG"\n'
            '  printf "%s\\n" "$*" > "$GH_LOG"\n'
            '  printf "10\\n"\n'
            '}\n'
        )
        res = subprocess.run([shutil.which("bash"), "-c", wrapper + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(order_log.read_text().splitlines()[:2], ["fetch", "gh"])
        gh_args = gh_args_log.read_text()
        self.assertIn("--paginate", gh_args)
        self.assertIn("state=open", gh_args)
        # Only pr-10 survives on origin; pr-1, pr-11, pr-12 were pushed as deleted.
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-10"})

    @unittest.skipUnless(shutil.which("bash") and shutil.which("git"),
                         "workflow shell tests need bash and git")
    def test_publish_retries_first_orphan_push_and_concurrent_push(self):
        from tests.test_workflows import script as extract_script
        body = extract_script(self.workflow("pr-preview-publish.yml"),
                              "Publish images to ci-previews branch")
        bare = self.root / "pub-origin.git"
        work = self.root / "pub-work"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "init", str(work)], check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=work, check=True, capture_output=True)
        (work / "staged").mkdir()
        (work / "staged" / "light-01-window.png").write_bytes(b"png")

        # Make the VERY FIRST push fail transiently when origin/ci-previews does
        # not exist yet; attempt 2 must succeed without "branch already exists".
        marker = self.root / "failed-once"
        stub = (
            f'MARKER={marker.as_posix()!r}\n'
            'sleep() { :; }\n'
            'git() {\n'
            '  if [ "$1" = push ] && [ ! -f "$MARKER" ]; then\n'
            '    touch "$MARKER"\n'
            '    return 1\n'
            '  fi\n'
            '  command git "$@"\n'
            '}\n'
        )
        env = dict(os.environ, PR="7", SHA="a" * 40)
        res = subprocess.run([shutil.which("bash"), "-c", stub + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertTrue(marker.exists())
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-7"})


class NewSurfaceCoverageTests(unittest.TestCase):
    NEW_VIEWS = {
        "light-14-addons",
        "dark-14-addons",
        "extra-16-sidebar-bookmarks-dark",
        "extra-17-sidebar-history-dark",
        "extra-18-customize-dark",
        "extra-19-vertical-tabs-dark",
    }

    def test_new_views_in_inventory_and_guarded_by_since_0_29(self):
        expected = set(capture.expected_views())
        self.assertLessEqual(self.NEW_VIEWS, expected)
        self.assertLessEqual(self.NEW_VIEWS, capture.new_since("0.28.0"))
        self.assertFalse(self.NEW_VIEWS & capture.new_since("0.29.0"))
        for name in self.NEW_VIEWS:
            with self.subTest(view=name):
                self.assertIn(capture.category_for(name), capture.CATEGORIES)

    def test_0_28_baseline_without_new_views_stays_valid(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old = [n for n in capture.expected_views() if n not in capture.new_since("0.28.0")]
            for name in old:
                (root / f"{name}.png").write_bytes(b"png")
            capture.write_coverage(root, {"version": "162.0"}, old)
            path = root / capture.REPORT
            data = json.loads(path.read_text(encoding="utf-8"))
            data["fxcss"] = "0.28.0"
            path.write_text(json.dumps(data), encoding="utf-8")
            capture.validate_coverage(root)

    def test_vertical_tabs_dark_unsupported_validation_checks_firefox_version(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            names = capture.expected_views()
            for name in names:
                if name not in ("extra-14-vertical-tabs", "extra-19-vertical-tabs-dark"):
                    (root / f"{name}.png").write_bytes(b"png")
            unsupported = {
                "extra-14-vertical-tabs": "Firefox before 133",
                "extra-19-vertical-tabs-dark": "Firefox before 133",
            }
            capture.write_coverage(root, {"version": "128.10"}, names, unsupported)
            capture.validate_coverage(root)
            capture.write_coverage(root, {"version": "162.0"}, names, unsupported)
            with self.assertRaisesRegex(ValueError, "extra-19-vertical-tabs-dark"):
                capture.validate_coverage(root)

    def test_capture_surface_views_captures_and_cleans_up_about_addons_even_on_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            session = mock.MagicMock()
            # Light succeeds; dark times out (returns False). CLOSE_ADDONS must run for BOTH.
            session.m.async_script.side_effect = [True, False]
            session.m.script.side_effect = lambda script, args=None: (
                [1280, 900] if script == core.SURFACE_WINDOW else True
            )
            captured = []

            def fake_shot(m, outdir, name, **kwargs):
                captured.append(name)
                return True

            cov = {"wanted": frozenset({"light-14-addons", "dark-14-addons"}),
                   "unsupported": {}, "failed": {}}
            with mock.patch.object(core, "_element_ref", return_value="el-ref"), \
                    mock.patch.object(core, "_shot", side_effect=fake_shot), \
                    mock.patch.object(core.time, "sleep"), \
                    contextlib.redirect_stdout(io.StringIO()):
                core._capture_surface_views(session, out, ("light", "dark"), cov)
            self.assertEqual(captured, ["light-14-addons"])
            self.assertEqual(session.set_dark.call_args_list, [mock.call(False), mock.call(True)])
            self.assertEqual(
                [c.args[0] for c in session.m.async_script.call_args_list],
                [core.OPEN_ADDONS, core.OPEN_ADDONS],
            )
            self.assertEqual(
                [c.args[0] for c in session.m.script.call_args_list],
                [core.SURFACE_WINDOW, core.CLOSE_ADDONS, core.CLOSE_ADDONS],
            )

    def test_dark_extras_set_dark_mode_and_restore_customize_and_scheme(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            session = mock.MagicMock()
            session.info.return_value = {
                "version": "162.0", "os": "Darwin", "dpr": 2,
                "outer": [1280, 480], "legacyStylesheets": True,
            }
            events = []
            dark_flag = {"value": False}

            def set_dark(val):
                dark_flag["value"] = bool(val)
                events.append(("dark", bool(val)))

            session.set_dark.side_effect = set_dark

            def fake_script(src, args=None):
                if src == core.ENTER_CUSTOMIZE:
                    events.append(("enter_customize", dark_flag["value"]))
                elif src == core.EXIT_CUSTOMIZE:
                    events.append(("exit_customize", dark_flag["value"]))
                elif src == core.HIDE_SIDEBAR:
                    events.append(("hide_sidebar", dark_flag["value"]))
                return True

            session.m.script.side_effect = fake_script

            def fake_open_sidebar(m, panel):
                events.append(("sidebar", panel, dark_flag["value"]))
                return True

            def fake_shot(m, outdir, name, **kwargs):
                events.append(("shot", name, dark_flag["value"]))
                (outdir / f"{name}.png").write_bytes(b"png")
                return True

            with mock.patch.object(core, "_open_sidebar_panel", side_effect=fake_open_sidebar), \
                    mock.patch.object(core, "_shot", side_effect=fake_shot), \
                    mock.patch.object(core.time, "sleep"):
                core.capture_views(
                    session, out,
                    views="extra-16-sidebar-bookmarks-dark,extra-17-sidebar-history-dark,extra-18-customize-dark",
                )
            self.assertIn(("sidebar", "viewBookmarksSidebar", True), events)
            self.assertIn(("shot", "extra-16-sidebar-bookmarks-dark", True), events)
            self.assertIn(("sidebar", "viewHistorySidebar", True), events)
            self.assertIn(("shot", "extra-17-sidebar-history-dark", True), events)
            self.assertIn(("hide_sidebar", True), events)
            self.assertIn(("enter_customize", True), events)
            self.assertIn(("shot", "extra-18-customize-dark", True), events)
            self.assertIn(("exit_customize", True), events)
            self.assertEqual(events[-1], ("dark", False))


if __name__ == "__main__":
    unittest.main()
