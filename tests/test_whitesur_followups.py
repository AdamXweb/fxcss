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
                    mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(core.subprocess, "Popen") as launch, \
                    mock.patch.object(core, "Marionette"):
                session._start_browser()
                child_env = launch.call_args.kwargs["env"]
                self.assertEqual(child_env["MOZ_APP_DATA"], str(session.workdir / "app-data"))
                self.assertEqual(child_env["MOZ_LOCAL_APP_DATA"], str(session.workdir / "local-app-data"))
                self.assertTrue((session.workdir / "app-data").is_dir())
                self.assertTrue((session.workdir / "local-app-data").is_dir())
                self.assertNotIn("CFFIXED_USER_HOME", child_env)
                self.assertNotIn("MOZ_APP_DATA", os.environ)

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

    def _classify(self, css, pack=None, firefox_knows=(), content_css=None):
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "chrome").mkdir()
            (theme / "chrome" / "userChrome.css").write_text(css, encoding="utf-8")
            if content_css is not None:
                (theme / "chrome" / "userContent.css").write_text(content_css, encoding="utf-8")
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

    def test_fallback_guarded_by_theme_defined_var_or_at_property_is_not_flagged(self):
        css = (
            "@property --registered-tone {\n"
            "  syntax: '<color>';\n"
            "  inherits: true;\n"
            "  initial-value: red;\n"
            "}\n"
            ":root { --theme-pad: 4px; }\n"
            "#nav-bar {\n"
            "  padding: var(--theme-pad, var(--legacy-firefox-pad));\n"
            "  color: var(--registered-tone);\n"
            "  border-color: var(--registered-tone, var(--legacy-tone));\n"
            "}\n"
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

    def test_mixed_fallback_and_bare_read_reports_first_bare_line(self):
        css = (
            "#a { color: var(--oops, red); }\n"
            "#b { color: var(--oops); }\n"
        )
        result = self._classify(css, pack=self.PACK)
        missing = result["missing_properties"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["line"], 2)
        self.assertFalse(missing[0]["has_fallback"])

    def test_both_unknown_primary_and_unknown_fallback_are_flagged(self):
        css = "#nav-bar { padding: var(--typo-primary, var(--typo-fallback)); }\n"
        result = self._classify(css, pack=self.PACK)
        by_name = {item["name"]: item for item in result["missing_properties"]}
        self.assertEqual(sorted(by_name), ["--typo-fallback", "--typo-primary"])
        self.assertTrue(by_name["--typo-primary"]["has_fallback"])
        self.assertFalse(by_name["--typo-fallback"]["has_fallback"])

    def test_devtools_primary_guards_devtools_only_never_browser_chrome(self):
        css = (
            '@-moz-document url-prefix("chrome://devtools/") {\n'
            '  .dt { color: var(--devtools-primary, var(--dt-fallback)); }\n'
            '}\n'
            '#nav-bar { color: var(--devtools-primary, var(--browser-oops)); }\n'
        )
        result = self._classify(css, pack=self.PACK)
        names = [item["name"] for item in result["missing_properties"]]
        self.assertNotIn("--dt-fallback", names)
        self.assertIn("--browser-oops", names)

    def test_strings_continuations_escapes_u2028_and_comment_boundaries(self):
        css = (
            ':root { --accent\\+main: red; --a: 1px; }\n'
            '#s { content: "line\u2028sep"; }\n'
            '#nav-bar {\n'
            '  color: var(--accent\\+main);\n'
            '  padding: var(--\\61);\n'
            '  content: "var(--inside-string)";\n'
            '  content: "/*"; color: var(--after-slash-star-in-string);\n'
            '  content: "continued \\\n'
            'var(--inside-continued-string)";\n'
            '  width: my-var(--not-css-var);\n'
            '}\n'
        )
        result = self._classify(css, pack=self.PACK)
        by_name = {item["name"]: item for item in result["missing_properties"]}
        # Only the real bare read after content: "/*" is reported, at exact line 7.
        self.assertEqual(list(by_name), ["--after-slash-star-in-string"])
        self.assertEqual(by_name["--after-slash-star-in-string"]["line"], 7)

    def test_fxcss_keep_ignores_strings_supports_multiline_and_scopes_per_line(self):
        css = (
            "#a { --known-override: var(--typo-on-def-line); /* fxcss-keep */ }\n"
            '#b { content: "/* fxcss-keep */"; color: var(--comment-in-string); }\n'
            "#c { color: var(--per-line-var); }\n"
            "#d { color: var(--per-line-var); /* fxcss-keep */ }\n"
            "/* legacy:\n"
            "   fxcss-keep */ #e { --multiline-def-kept: 1px; }\n"
            "#f { color: var(\n"
            "  --multiline-read-kept\n"
            "); /* fxcss-keep */ }\n"
        )
        result = self._classify(css, pack=self.PACK)
        by_name = {item["name"]: item for item in result["missing_properties"]}
        self.assertIn("--typo-on-def-line", by_name)
        self.assertIn("--comment-in-string", by_name)
        self.assertIn("--per-line-var", by_name)
        self.assertEqual(by_name["--per-line-var"]["line"], 3)
        self.assertEqual(by_name["--per-line-var"]["uses"], 1)
        self.assertNotIn("--multiline-read-kept", by_name)
        self.assertIn("--multiline-read-kept", result["kept"])
        self.assertIn("--multiline-def-kept", result["kept"])
        self.assertEqual([i["name"] for i in result["unused_properties"]], [])

    def test_deep_nested_var_fallbacks_do_not_recurse_tuple_hashing(self):
        # Depth 5000 would trigger deep C tuple hashing / quadratic slowdowns if keyed by tuple value.
        depth = 5000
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

    def _run_cmd_audit(self, css, pack=None, strict_vars=True, no_unused=True, content_css=None):
        with tempfile.TemporaryDirectory() as td:
            theme = Path(td)
            (theme / "chrome").mkdir()
            (theme / "chrome" / "userChrome.css").write_text(css, encoding="utf-8")
            if content_css is not None:
                (theme / "chrome" / "userContent.css").write_text(content_css, encoding="utf-8")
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

    def test_strict_vars_gates_chrome_bare_reads_when_packed_and_always_names_them(self):
        # Even with 11 fallback hooks ahead of 1 bare typo and no_unused=False,
        # --strict-vars fails and explicitly names --z-bare-typo.
        hooks = "\n".join(f"#h{i} {{ padding: var(--a-hook-{i:02d}, 4px); }}" for i in range(11))
        css = hooks + "\n#bad { color: var(--z-bare-typo); }\n"
        code, out = self._run_cmd_audit(css, pack=self.PACK, no_unused=False)
        self.assertEqual(code, 1)
        self.assertIn("--strict-vars", out)
        self.assertIn("--z-bare-typo", out)

        # Literal fallback hook remains advisory under --strict-vars.
        code_fb, _ = self._run_cmd_audit("#nav-bar { padding: var(--user-hook, 4px); }\n", pack=self.PACK)
        self.assertEqual(code_fb, 0)

        # Web-domain userContent.css reads stay advisory under --strict-vars.
        code_web, _ = self._run_cmd_audit(
            ":root {}\n",
            content_css='@-moz-document domain(github.com) { body { color: var(--bgColor-default); } }\n',
            pack=self.PACK,
        )
        self.assertEqual(code_web, 0)

        # Without omni.ja (unpacked live probe), undefined reads stay advisory.
        code_unpacked, _ = self._run_cmd_audit("#nav-bar { color: var(--gone-var); }\n", pack=None)
        self.assertEqual(code_unpacked, 0)


class ApplyVariantsInstallParityAndShotWithTests(unittest.TestCase):
    def test_apply_variants_and_install_both_populate_native_chrome_and_content_slots(self):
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
            fetch.apply_variants(profile, [nord], theme_root=theme)

            slot = profile / "chrome" / "WhiteSur" / "custom" / "theme-nord.css"
            self.assertTrue(slot.is_file())
            # Content-reachable slot is copied directly (not a file:// stub) so
            # Firefox's content sandbox applies it on http(s):// pages too.
            self.assertEqual(slot.read_text(encoding="utf-8"), nord.read_text(encoding="utf-8"))
            self.assertFalse((profile / "chrome" / "fxcss-base-userChrome.css").exists())
            self.assertEqual(
                (profile / "chrome" / "userChrome.css").read_text(encoding="utf-8"),
                '@import "WhiteSur/theme.css";\n',
            )

    def test_existing_imported_file_and_in_chrome_option_match_install(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = root / "theme"
            (theme / "chrome" / "parts").mkdir(parents=True)
            (theme / "chrome" / "optional").mkdir(parents=True)
            (theme / "custom").mkdir()
            (theme / "chrome" / "userChrome.css").write_text('@import "parts/tabs.css";\n', encoding="utf-8")
            (theme / "chrome" / "parts" / "tabs.css").write_text("#a { color: red; }\n", encoding="utf-8")
            in_chrome_opt = theme / "chrome" / "optional" / "tabs.css"
            in_chrome_opt.write_text("#a { color: blue; }\n", encoding="utf-8")
            ext_opt = theme / "custom" / "tabs.css"
            ext_opt.write_text("#a { color: green; }\n", encoding="utf-8")

            # Neither in-chrome option nor external option sharing a basename with
            # an already-existing imported theme file may crash or overwrite parts/tabs.css.
            for opt in (in_chrome_opt, ext_opt):
                with self.subTest(opt=opt.relative_to(theme)):
                    profile = root / f"prof-{opt.parent.name}"
                    core.build_profile(theme, profile)
                    fetch.apply_variants(profile, [opt], theme_root=theme)
                    self.assertEqual(
                        (profile / "chrome" / "parts" / "tabs.css").read_text(encoding="utf-8"),
                        "#a { color: red; }\n",
                    )
                    self.assertTrue((profile / "chrome" / "fxcss-base-userChrome.css").is_file())

                    staged = root / f"inst-{opt.parent.name}"
                    install._prepare_chrome(theme, staged, sheets=[opt])
                    self.assertEqual(
                        (staged / "parts" / "tabs.css").read_text(encoding="utf-8"),
                        "#a { color: red; }\n",
                    )
                    self.assertTrue((staged / "fxcss-base-userChrome.css").is_file())

    def test_apply_variants_and_install_agree_on_unreachable_distinct_and_content_only_slots(self):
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
            (theme / "chrome" / "userChrome.css").write_text("#nav-bar { color: red; }\n", encoding="utf-8")
            opt = theme / "custom" / "opt.css"
            opt.write_text(":root { --x: 1; }\n", encoding="utf-8")

            profile1 = root / "profile1"
            core.build_profile(theme, profile1)
            fetch.apply_variants(profile1, [opt], theme_root=theme)
            self.assertFalse((profile1 / "chrome" / "extras" / "unused" / "opt.css").exists())
            self.assertIn(opt.resolve().as_uri(),
                          (profile1 / "chrome" / "userChrome.css").read_text(encoding="utf-8"))

            # Separate reachable slots in userChrome.css and userContent.css: BOTH get filled in preview AND install.
            (theme / "chrome" / "userChrome.css").write_text('@import "nav/opt.css";\n', encoding="utf-8")
            (theme / "chrome" / "userContent.css").write_text('@import "content/opt.css";\n', encoding="utf-8")
            profile2 = root / "profile2"
            core.build_profile(theme, profile2)
            fetch.apply_variants(profile2, [opt], theme_root=theme)
            self.assertTrue((profile2 / "chrome" / "nav" / "opt.css").is_file())
            self.assertTrue((profile2 / "chrome" / "content" / "opt.css").is_file())
            self.assertFalse((profile2 / "chrome" / "fxcss-base-userChrome.css").exists())

            staged2 = root / "staged2"
            install._prepare_chrome(theme, staged2, sheets=[opt])
            self.assertTrue((staged2 / "nav" / "opt.css").is_file())
            self.assertTrue((staged2 / "content" / "opt.css").is_file())
            self.assertFalse((staged2 / "fxcss-base-userChrome.css").exists())

            # Content-only slot stays in userContent.css without wrapping userChrome.css in BOTH preview and install.
            (theme / "chrome" / "userChrome.css").write_text("#nav-bar { color: red; }\n", encoding="utf-8")
            profile3 = root / "profile3"
            core.build_profile(theme, profile3)
            fetch.apply_variants(profile3, [opt], theme_root=theme)
            self.assertTrue((profile3 / "chrome" / "content" / "opt.css").is_file())
            self.assertFalse((profile3 / "chrome" / "fxcss-base-userChrome.css").exists())

            staged3 = root / "staged3"
            install._prepare_chrome(theme, staged3, sheets=[opt])
            self.assertTrue((staged3 / "content" / "opt.css").is_file())
            self.assertFalse((staged3 / "fxcss-base-userChrome.css").exists())

    def test_content_only_theme_wraps_user_content_in_both_preview_and_install(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = root / "theme"
            (theme / "chrome").mkdir(parents=True)
            (theme / "custom").mkdir()
            (theme / "chrome" / "userContent.css").write_text("body { color: black; }\n", encoding="utf-8")
            extra = theme / "custom" / "dark-content.css"
            extra.write_text("body { color: white; }\n", encoding="utf-8")

            profile = root / "profile"
            core.build_profile(theme, profile)
            fetch.apply_variants(profile, [extra], theme_root=theme)
            self.assertFalse((profile / "chrome" / "userChrome.css").exists())
            text = (profile / "chrome" / "userContent.css").read_text(encoding="utf-8")
            self.assertIn('@import "fxcss-base-userContent.css";', text)

            staged = root / "staged"
            install._prepare_chrome(theme, staged, sheets=[extra])
            self.assertFalse((staged / "userChrome.css").exists())
            inst_text = (staged / "userContent.css").read_text(encoding="utf-8")
            self.assertIn('@import "fxcss-base-userContent.css";', inst_text)

    def test_colliding_native_slots_raise_and_cmd_try_reports_clean_error(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = root / "theme"
            (theme / "chrome").mkdir(parents=True)
            (theme / "custom").mkdir()
            (theme / "optional").mkdir()
            (theme / "chrome" / "userChrome.css").write_text('@import "slots/opt.css";\n', encoding="utf-8")
            first = theme / "custom" / "opt.css"
            second = theme / "optional" / "opt.css"
            first.write_text(":root { --x: 1; }\n", encoding="utf-8")
            second.write_text(":root { --x: 2; }\n", encoding="utf-8")

            profile = root / "profile"
            core.build_profile(theme, profile)
            with self.assertRaisesRegex(RuntimeError, "share the native import slot"):
                fetch.apply_variants(profile, [first, second], theme_root=theme)

            err = io.StringIO()
            with mock.patch.object(cli, "choose_firefox", return_value="/fake/firefox"), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(err):
                code = cli.main(["try", str(theme), "--with", "custom/opt.css,optional/opt.css"])
            self.assertEqual(code, 2)
            self.assertIn("share the native import slot", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())

    def test_cmd_shot_with_and_variants_agree_on_subfolder_layout_and_skip_double_load(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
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

            def fake_capture(session, outdir, **kwargs):
                seen["capture_kwargs"] = kwargs

            with mock.patch.object(cli, "choose_firefox", return_value="/fake/firefox"), \
                    mock.patch.object(core, "Session", FakeSession), \
                    mock.patch.object(core, "capture_views", side_effect=fake_capture), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["shot", "--theme", str(theme), "--out", str(root / "out"),
                                 "--with", "theme-nord", "--variants", "theme-nord",
                                 "--views", "variant-theme-nord"])
            self.assertEqual(code, 0)
            self.assertEqual([p.resolve() for p in seen["kwargs"]["theme_sheets"]], [nord.resolve()])
            self.assertEqual(
                {k: [p.resolve() for p in (v if isinstance(v, list) else [v])]
                 for k, v in seen["capture_kwargs"]["variants"].items()},
                {"theme-nord": [nord.resolve()]},
            )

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
        self.assertIn("refs/heads/ci-previews", pub)
        cln = self.workflow("pr-preview-cleanup.yml")
        self.assertNotIn("pull_request_target:", cln)
        self.assertIn("branches: [master, main]", cln)
        self.assertIn("schedule:", cln)
        self.assertIn("workflow_dispatch:", cln)
        self.assertIn("pull-requests: read", cln)
        self.assertIn("refs/heads/ci-previews", cln)
        self.assertIn("concurrency:\n  group: ci-previews-cleanup\n  cancel-in-progress: false", cln)

    def _remote_entries(self, bare):
        out = subprocess.run(
            ["git", "--git-dir", str(bare), "ls-tree", "--name-only", "ci-previews"],
            check=True, capture_output=True, text=True,
        ).stdout
        return set(out.splitlines())

    def _git_env(self, **extra):
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        env.update(extra)
        return env

    @unittest.skipUnless(shutil.which("bash") and shutil.which("git"),
                         "workflow shell tests need bash and git")
    def test_cleanup_verifies_exact_ref_fetch_order_per_pr_state_and_retries(self):
        from tests.test_workflows import script as extract_script
        body = extract_script(self.workflow("pr-preview-cleanup.yml"),
                              "Remove preview images for closed pull requests")
        bare = self.root / "origin.git"
        work = self.root / "work"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "init", str(work)], check=True, capture_output=True)

        env = self._git_env(GITHUB_REPOSITORY="owner/repo", GH_TOKEN="tok")

        def git(*args, cwd=work):
            subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)

        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.invalid")
        git("remote", "add", "origin", str(bare))
        # A feat/ci-previews branch alone must NOT match refs/heads/ci-previews.
        git("checkout", "--orphan", "feat/ci-previews")
        (work / "README.md").write_text("unrelated\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "other branch")
        git("push", "origin", "feat/ci-previews")

        res = subprocess.run([shutil.which("bash"), "-c", "sleep() { :; }\n" + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("no ci-previews branch", res.stdout)

        # Now seed real ci-previews with pr-1, pr-10, pr-11 (pagination-shifted open), pr-12 (closed).
        git("checkout", "--orphan", "ci-previews")
        git("rm", "-rf", "--cached", ".")
        for num in ("1", "10", "11", "12"):
            (work / f"pr-{num}").mkdir()
            (work / f"pr-{num}" / "img.png").write_bytes(b"png")
        (work / "README.md").write_text("previews\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "seed")
        git("push", "origin", "ci-previews")

        # Transport error from ls-remote must fail loudly after retries.
        bad_remote_stub = (
            'sleep() { :; }\n'
            'git() { if [ "$1" = ls-remote ]; then return 128; fi; command git "$@"; }\n'
        )
        res = subprocess.run([shutil.which("bash"), "-c", bad_remote_stub + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 128)

        # API error must abort before deleting anything on origin.
        fail_stub = 'sleep() { :; }\ngh() { return 1; }\n'
        res = subprocess.run([shutil.which("bash"), "-c", fail_stub + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-1", "pr-10", "pr-11", "pr-12"})

        # Verify:
        # 1) git fetch runs BEFORE gh api
        # 2) pr-11 is omitted from paginated list (simulating >100 PR page shift)
        #    but per-PR lookup returns "open" -> MUST NOT be deleted!
        # 3) pr-1 and pr-12 return "closed" -> deleted & pushed on origin!
        order_log = self.root / "order.log"
        wrapper = (
            f'ORDER_LOG={order_log.as_posix()!r}\n'
            'sleep() { :; }\n'
            'git() {\n'
            '  if [ "$1" = fetch ]; then echo fetch >> "$ORDER_LOG"; fi\n'
            '  command git "$@"\n'
            '}\n'
            'gh() {\n'
            '  echo gh >> "$ORDER_LOG"\n'
            '  case "$*" in\n'
            '    *"pulls?state=open"*) printf "10\\n" ;;\n'
            '    *"pulls/11"*) printf "open\\n" ;;\n'
            '    *"pulls/"*) printf "closed\\n" ;;\n'
            '  esac\n'
            '}\n'
        )
        res = subprocess.run([shutil.which("bash"), "-c", wrapper + body],
                             cwd=work, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(order_log.read_text().splitlines()[:2], ["fetch", "gh"])
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-10", "pr-11"})

    @unittest.skipUnless(shutil.which("bash") and shutil.which("git"),
                         "workflow shell tests need bash and git")
    def test_publish_retries_first_orphan_push_and_concurrent_push(self):
        from tests.test_workflows import script as extract_script
        body = extract_script(self.workflow("pr-preview-publish.yml"),
                              "Publish images to ci-previews branch")
        bare = self.root / "pub-origin.git"
        work = self.root / "pub-work"
        peer = self.root / "pub-peer"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "init", str(work)], check=True, capture_output=True)
        env_base = self._git_env()
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=work, env=env_base,
                       check=True, capture_output=True)
        (work / "staged").mkdir()
        (work / "staged" / "light-01-window.png").write_bytes(b"png")

        # 1) First-ever orphan push fails transiently; attempt 2 pushes cleanly.
        marker = self.root / "failed-once"
        stub1 = (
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
        env1 = self._git_env(PR="7", SHA="a" * 40)
        res1 = subprocess.run([shutil.which("bash"), "-c", stub1 + body],
                              cwd=work, env=env1, capture_output=True, text=True)
        self.assertEqual(res1.returncode, 0, res1.stderr + res1.stdout)
        self.assertTrue(marker.exists())
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-7"})

        # 2) Concurrent push race: a peer pushes pr-8 right before work's first push;
        #    work gets non-fast-forward rejection, re-fetches, and preserves BOTH pr-8 and pr-9.
        subprocess.run(["git", "clone", "-b", "ci-previews", str(bare), str(peer)],
                       env=env_base, check=True, capture_output=True)
        raced = self.root / "raced-once"
        stub2 = (
            f'RACED={raced.as_posix()!r}\n'
            f'PEER={peer.as_posix()!r}\n'
            'sleep() { :; }\n'
            'git() {\n'
            '  if [ "$1" = push ] && [ ! -f "$RACED" ]; then\n'
            '    touch "$RACED"\n'
            '    (cd "$PEER" && command git config user.name Peer && command git config user.email p@x && '
            '     mkdir -p pr-8/bbbb && echo x > pr-8/bbbb/a.png && command git add pr-8 && '
            '     command git commit -m "peer pr-8" >/dev/null && command git push origin ci-previews >/dev/null 2>&1)\n'
            '  fi\n'
            '  command git "$@"\n'
            '}\n'
        )
        env2 = self._git_env(PR="9", SHA="c" * 40)
        res2 = subprocess.run([shutil.which("bash"), "-c", stub2 + body],
                              cwd=work, env=env2, capture_output=True, text=True)
        self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
        self.assertTrue(raced.exists())
        self.assertEqual(self._remote_entries(bare), {"README.md", "pr-7", "pr-8", "pr-9"})


class NewSurfaceCoverageTests(unittest.TestCase):
    NEW_VIEWS = {
        "light-14-addons",
        "dark-14-addons",
        "extra-16-sidebar-bookmarks-dark",
        "extra-17-sidebar-history-dark",
        "extra-18-customize-dark",
        "extra-19-vertical-tabs-dark",
    }

    def test_addons_prefs_are_scoped_to_addons_capture_not_global_profile(self):
        self.assertNotIn("extensions.getAddons.showPane", core.EXTRA_PREFS)
        self.assertNotIn("extensions.htmlaboutaddons.recommendations.enabled", core.EXTRA_PREFS)
        self.assertIn("extensions.getAddons.showPane", core.OPEN_ADDONS)
        self.assertIn("clearUserPref", core.CLOSE_ADDONS)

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

    def test_capture_surface_views_cleans_up_addons_on_timeout_and_preserves_primary_error(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            session = mock.MagicMock()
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
            self.assertEqual(
                [c.args[0] for c in session.m.script.call_args_list],
                [core.SURFACE_WINDOW, core.CLOSE_ADDONS, core.CLOSE_ADDONS],
            )

            # If OPEN_ADDONS raises a connection error and CLOSE_ADDONS also fails,
            # the original error must propagate rather than being masked.
            dead = mock.MagicMock()
            dead.m.async_script.side_effect = core.MarionetteError("original crash")
            dead.m.script.side_effect = lambda script, args=None: (
                [1280, 900] if script == core.SURFACE_WINDOW else
                (_ for _ in ()).throw(core.MarionetteError("cleanup failure"))
            )
            with mock.patch.object(core.time, "sleep"):
                with self.assertRaisesRegex(core.MarionetteError, "original crash"):
                    core._capture_surface_views(dead, out, ("light",), cov)

    def test_dark_extras_and_vertical_tabs_dark_enable_dark_mode(self):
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

            vt = mock.MagicMock()
            vt.__enter__.return_value = vt
            vt.m.script.side_effect = lambda src, args=None: (
                {"orient": "vertical", "parent": "vertical-tabs", "width": 220}
                if src == core.VERTICAL_TABS_STATE else True
            )
            session.capture_session.return_value = vt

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
                    views="extra-16-sidebar-bookmarks-dark,extra-17-sidebar-history-dark,"
                          "extra-18-customize-dark,extra-19-vertical-tabs-dark",
                )
            self.assertIn(("sidebar", "viewBookmarksSidebar", True), events)
            self.assertIn(("shot", "extra-16-sidebar-bookmarks-dark", True), events)
            self.assertIn(("sidebar", "viewHistorySidebar", True), events)
            self.assertIn(("shot", "extra-17-sidebar-history-dark", True), events)
            self.assertIn(("hide_sidebar", True), events)
            self.assertIn(("enter_customize", True), events)
            self.assertIn(("shot", "extra-18-customize-dark", True), events)
            self.assertIn(("exit_customize", True), events)
            vt.set_dark.assert_called_once_with(True)


if __name__ == "__main__":
    unittest.main()
