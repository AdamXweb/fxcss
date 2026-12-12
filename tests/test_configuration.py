"""Exercise the dotfiles CLI against isolated profiles and frozen remotes."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fxcss import cli, complete, configuration, fetch, install


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


def snapshot(folder):
    return {p.relative_to(folder): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in folder.rglob("*")}


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name).resolve()
        self.theme = self.base / "theme"
        self.entry = write(self.theme / "chrome/userChrome.css", "#sidebar { color: red }\n")
        write(self.theme / "custom/blue.css", "#sidebar { color: blue }\n")
        write(self.theme / "prefs.js", 'user_pref("example.pref", true);\n')
        self.profile = self.base / "random.work"
        write(self.profile / "prefs.js", "/* profile marker */")
        self.original = 'user_pref("private.setting", "do not export");\r\n'
        write(self.profile / "user.js", self.original)
        self.chrome = self.profile / "chrome"
        self.file = write(self.base / "theme.toml", '[theme]\npath = "theme"\n')
        self.lock = self.base / "theme.toml.lock"
        profiles = [{"name": "work", "path": self.profile, "default": True}]
        patch = mock.patch.object(install, "discover_profiles", return_value=profiles)
        patch.start()
        self.addCleanup(patch.stop)

    def invoke(self, *args, expect=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, {"CI": "1", "NO_COLOR": "1"}):
            code = cli.main(list(map(str, args)))
        self.assertEqual(code, expect, (args, out.getvalue(), err.getvalue()))
        return err.getvalue() if expect == 2 else out.getvalue()

    def test_read_only_then_apply_twice_is_a_no_op(self):
        before = snapshot(self.base)
        with mock.patch.object(install, "install_theme", side_effect=AssertionError):
            diff = self.invoke("plan", self.file)
            self.assertIn("+ chrome/userChrome.css", diff)
            self.assertIn("user.js", diff)
            self.invoke("apply", "--config", self.file, "--check", expect=1)
        self.assertEqual(before, snapshot(self.base))
        self.invoke("apply", self.file)
        self.assertEqual((self.chrome / "userChrome.css").read_bytes(), self.entry.read_bytes())
        before = snapshot(self.base)
        with mock.patch.object(install, "install_theme", side_effect=AssertionError):
            self.assertIn("No changes", self.invoke("apply", self.file, "--yes"))
            self.invoke("apply", self.file, "--check")
            self.invoke("plan", self.file)
        self.assertEqual(before, snapshot(self.base))
        self.assertFalse(list(self.profile.glob("chrome.backup-*")))

    def test_overlays_keep_imports_and_export_only_portable_choices(self):
        write(self.base / "personal/flags.css", '@import "../common.css";\n')
        common = write(self.base / "common.css", "#sidebar { color: grey }\n")
        write(self.file, '[theme]\npath="theme"\noptions=["blue"]\nprefs=["prefs.js"]\n'
                         '[firefox]\nprofile="work"\n[custom]\nstylesheets=["./personal/flags.css"]\n')
        self.invoke("apply", self.file)
        self.assertIn('fxcss-personal/personal/flags.css', (self.chrome / "userChrome.css").read_text())
        self.assertEqual((self.chrome / "fxcss-personal/common.css").read_bytes(), common.read_bytes())
        self.assertIn("example.pref", install.read_prefs(self.profile / "user.js"))
        exported = self.base / "my setup.toml"
        self.invoke("export", "--out", exported)
        text = exported.read_text()
        for word in ("do not export", "random.work", "work", str(self.base), "user_pref"):
            self.assertNotIn(word, text)
        self.assertEqual(configuration._read(exported)["theme"]["options"], ["custom/blue.css"])
        self.invoke("apply", exported, "--check")
        self.invoke("export", "--out", exported, expect=2)
        self.assertEqual(exported.read_text(), text)
        write(common, "/* updated */")
        self.assertIn("~ chrome/fxcss-personal/common.css", self.invoke("plan", exported))
        self.invoke("apply", exported)
        self.assertEqual((self.chrome / "fxcss-personal/common.css").read_bytes(), common.read_bytes())
        write(self.file, '[theme]\npath="theme"\n')
        diff = self.invoke("plan", self.file)
        self.assertIn("- chrome/fxcss-personal/common.css", diff)
        self.assertIn("- user.js preferences: example.pref", diff)
        self.invoke("apply", self.file)
        self.assertFalse((self.chrome / "fxcss-personal").exists())
        self.invoke("uninstall", "--yes")
        self.assertEqual(install.read_prefs(self.profile / "user.js"), self.original)

    def test_configuration_is_relative_to_file_and_profile_override_wins(self):
        config = self.base / "fxcss/theme.toml"
        write(config, '[theme]\npath="source"\n[firefox]\nprofile="missing"\n')
        write(config.parent / "source/chrome/userChrome.css", "/* base */")
        cwd = self.base / "empty-cwd"
        cwd.mkdir()
        previous = os.getcwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, previous)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.base)}):
            self.assertIn("missing", self.invoke("apply", expect=2))
            self.invoke("apply", "--profile", "work")
            self.invoke("apply", "--profile", self.profile, "--check")

    def test_local_lock_detects_changed_input_and_can_be_refreshed(self):
        before = snapshot(self.profile)
        self.invoke("lock", self.file)
        self.assertEqual(before, snapshot(self.profile))
        self.assertIn("sha256", self.lock.read_text())
        self.invoke("apply", self.file)
        self.assertIn("current", self.invoke("lock", self.file))
        before = snapshot(self.profile)
        write(self.entry, "/* new */")
        self.assertIn("differs", self.invoke("apply", self.file, expect=2))
        self.assertEqual(before, snapshot(self.profile))
        self.invoke("lock", self.file)
        self.invoke("apply", self.file, "--check", expect=1)
        self.invoke("apply", self.file)
        self.assertEqual(len(list(self.profile.glob("chrome.backup-*"))), 1)
        self.invoke("rollback", "--yes")
        self.assertIn("color: red", (self.chrome / "userChrome.css").read_text())

    def test_flat_theme_beside_config_does_not_hash_or_install_its_own_lock(self):
        folder = self.base / "flat"
        config = write(folder / "my setup.toml", '[theme]\npath="."\n')
        write(folder / "userChrome.css", '@import "parts/red.css";\n')
        write(folder / "parts/red.css", "#sidebar { color: red }")
        self.invoke("lock", config)
        self.assertIn("current", self.invoke("lock", config))
        self.invoke("apply", config)
        self.invoke("apply", config, "--check")
        self.assertFalse(list(self.chrome.glob("my setup.toml*")))
        self.assertTrue((self.chrome / "parts/red.css").is_file())
        write(folder / "parts/red.css", "#sidebar { color: green }")
        self.assertIn("differs", self.invoke("apply", config, expect=2))

    def test_external_local_theme_link_cannot_be_installed_or_locked(self):
        nested = self.base / "dotfiles"
        config = write(nested / "theme.toml", '[theme]\npath="repo"\n')
        write(nested / "repo/chrome/userChrome.css", "/* base */")
        link = nested / "repo/chrome/unrelated.css"
        try:
            link.symlink_to(self.entry)
        except OSError:
            self.skipTest("cannot make symbolic links here")
        before = snapshot(self.base)
        for command in ("plan", "lock", "apply"):
            self.assertIn("outside", self.invoke(command, config, expect=2))
        self.assertEqual(before, snapshot(self.base))

    def test_missing_nested_personal_stylesheet_is_reported_before_install(self):
        write(self.file, '[theme]\npath="theme"\n[custom]\nstylesheets=["mine.css"]\n')
        write(self.base / "mine.css", '@import "inner.css";\n')
        write(self.base / "inner.css", '@import "not-here.css";\n')
        before = snapshot(self.profile)
        self.assertIn("not-here.css", self.invoke("apply", self.file, expect=2))
        self.assertEqual(before, snapshot(self.profile))

    def test_lock_never_overwrites_an_unrelated_file(self):
        write(self.lock, "important")
        self.invoke("lock", self.file, expect=2)
        self.assertEqual(self.lock.read_text(), "important")

    def test_remote_lock_freezes_commit_and_verifies_identity(self):
        write(self.file, '[theme]\nrepository="u/r"\nref="v1"\n')
        commit = "a" * 40
        with mock.patch.object(fetch, "branch_head", return_value=commit) as head:
            self.invoke("lock", self.file)
            head.assert_called_once_with("u", "r", "v1")
        self.assertIn(commit, self.lock.read_text())
        with mock.patch.object(fetch, "resolve_commit", side_effect=AssertionError), \
                mock.patch.object(fetch, "download", return_value=self.theme) as download:
            self.invoke("apply", self.file)
            self.assertEqual(download.call_args.args[:3], ("u", "r", commit))
            self.invoke("apply", self.file, "--check")
            self.assertEqual(install.read_manifest(self.profile)["source"]["resolved"], commit)
            self.assertIn(commit, self.invoke("export"))
            self.assertIn("fxcss apply", self.invoke("upgrade", expect=2))
            download.reset_mock()
            for source in ('repository="u/other"\nref="v1"', 'repository="u/r"\nref="v2"'):
                write(self.file, "[theme]\n" + source)
                self.assertIn("lock", self.invoke("apply", self.file, expect=2))
            download.assert_not_called()

    def test_unlocked_latest_moves_only_on_apply(self):
        write(self.file, '[theme]\nrepository="u/r"\n')
        info = {"default_branch": "main", "release": {"tag": "v1"}}
        with mock.patch.object(fetch, "resolve", return_value=info), \
                mock.patch.object(fetch, "branch_head", return_value="a" * 40) as head, \
                mock.patch.object(fetch, "download", return_value=self.theme):
            self.invoke("apply", self.file)
            head.assert_called_once_with("u", "r", "v1")
            info["release"]["tag"] = "v2"
            head.return_value = "b" * 40
            before = snapshot(self.profile)
            self.assertIn("@v2", self.invoke("apply", self.file, "--check", expect=1))
            self.assertEqual(before, snapshot(self.profile))
            self.invoke("apply", self.file)
            self.invoke("apply", self.file, "--check")

    def test_locked_revision_mismatch_or_unreadable_lock_never_falls_back(self):
        sha = "e" * 40
        write(self.file, f'[theme]\nrepository="u/r"\nref="{sha}"')
        self.invoke("lock", self.file)
        wrong = self.lock.read_text().replace('commit = "' + sha, 'commit = "' + "a" * 40)
        with mock.patch.object(fetch, "download", side_effect=AssertionError):
            for content in (wrong, "not TOML", 'repository = "u/r"'):
                write(self.lock, content)
                self.invoke("plan", self.file, expect=2)
        self.assertFalse(self.chrome.exists())

    def test_reviewed_snapshot_and_intervening_profile_edits(self):
        reviewed = self.entry.read_bytes()

        def edit_source(*args):
            write(self.entry, "/* changed after plan */")
            return True

        with mock.patch.object(cli, "_confirm", side_effect=edit_source):
            self.invoke("apply", self.file)
        self.assertEqual((self.chrome / "userChrome.css").read_bytes(), reviewed)

        def edit_profile(*args):
            write(self.chrome / "userChrome.css", "/* changed locally */")
            return True

        with mock.patch.object(cli, "_confirm", side_effect=edit_profile):
            self.invoke("apply", self.file, expect=2)
        self.assertEqual((self.chrome / "userChrome.css").read_text(), "/* changed locally */")
        self.assertFalse(list(self.profile.glob("chrome.backup-*")))

    def test_multiple_profiles_and_declining_do_not_silently_pick_a_target(self):
        before = snapshot(self.base)
        with mock.patch.object(install, "discover_profiles", return_value=[
                {"name": name, "path": self.base / name, "default": False}
                for name in ("one", "two")]):
            self.assertIn("--profile", self.invoke("apply", self.file, expect=2))
        with mock.patch.object(cli, "_confirm", return_value=False):
            self.invoke("apply", self.file, expect=1)
        self.assertEqual(before, snapshot(self.base))

    def test_unmanaged_chrome_edits_and_collisions_are_protected(self):
        mine = write(self.chrome / "mine.css", "/* mine */")
        self.assertIn("unmanaged", self.invoke("apply", self.file, expect=2))
        mine.unlink()
        self.invoke("apply", self.file)
        write(mine, "/* mine */")
        write(self.entry, "/* theme update */")
        self.invoke("apply", self.file)
        self.assertEqual(mine.read_text(), "/* mine */")
        write(self.theme / "chrome/mine.css", "/* collision */")
        before = snapshot(self.profile)
        self.assertIn("cannot preserve", self.invoke("apply", self.file, expect=2))
        self.assertEqual(before, snapshot(self.profile))
        (self.theme / "chrome/mine.css").unlink()
        write(self.chrome / "userChrome.css", "/* manual edit */")
        before = snapshot(self.profile)
        self.assertIn("edited locally", self.invoke("apply", self.file, "--yes", expect=2))
        self.assertEqual(before, snapshot(self.profile))

    def test_real_drift_and_edits_to_preferences(self):
        self.invoke("apply", self.file)
        (self.chrome / "userChrome.css").unlink()
        self.invoke("apply", self.file, "--check", expect=1)
        self.invoke("apply", self.file)
        user_js = self.profile / "user.js"
        write(user_js, install.read_prefs(user_js).replace("true", "false"))
        self.assertIn("edited", self.invoke("apply", self.file, expect=2))
        self.assertIn("false", user_js.read_text())

    def test_malformed_install_data_cannot_authorise_overwriting_edits(self):
        self.invoke("apply", self.file)
        manifest = self.chrome / install.MANIFEST_NAME
        write(manifest, '{"files":["chrome/userChrome.css"],"digests":{"chrome/userChrome.css":42}}')
        before = snapshot(self.profile)
        self.invoke("apply", self.file, expect=2)
        self.assertEqual(before, snapshot(self.profile))

    def test_profile_symlink_is_never_replaced(self):
        file = self.profile / "user.js"
        file.unlink()
        try:
            file.symlink_to(self.entry)
        except OSError:
            self.skipTest("cannot make symbolic links here")
        self.assertIn("symbolic", self.invoke("apply", self.file, expect=2))
        self.assertTrue(file.is_symlink())

    def test_invalid_configuration_never_writes_profile(self):
        before = snapshot(self.profile)
        for content in ('', 'unexpected=true', '[theme]\npath="theme"\noption=["blue"]',
                        '[theme]\npath="theme"\noptions=["missing"]',
                        '[theme]\npath="theme"\nprefs=["../private.js"]',
                        '[theme]\npath="theme"\noptions="blue"',
                        '[theme]\npath="theme"\nref="v1"', '[theme]\npath="theme"\n[custom]\n'
                        'stylesheets=["../outside.css"]', '[theme]\npath="theme"\n[custom]\n'
                        'stylesheets=["missing.css"]', '[theme]\npath="theme"\n[firefox]\nprofile=5',
                        '[theme]\npath="theme"\nrepository="u/r"', '[theme'):
            with self.subTest(content=content):
                write(self.file, content)
                self.invoke("apply", self.file, expect=2)
                self.assertEqual(before, snapshot(self.profile))

    def test_large_plans_summarise_files_with_a_verbose_escape_hatch(self):
        for n in range(20):
            write(self.theme / "chrome" / f"extra-{n}.css", "/* test */")
        summary = self.invoke("plan", self.file)
        self.assertIn("21 added", summary)
        self.assertNotIn("extra-5", summary)
        self.assertIn("+ chrome/extra-5.css", self.invoke("plan", "--verbose", self.file))

    def test_config_completions_are_offline(self):
        with mock.patch.object(fetch, "download", side_effect=AssertionError):
            for name in ("export", "plan", "apply", "lock"):
                self.assertIn(name, complete.candidates(["fxcss", name[:2]], 1))
            for name, flag in (("apply", "--check"), ("apply", "--yes"), ("plan", "--verbose"),
                               ("lock", "--config"), ("export", "--out")):
                self.assertIn(flag, complete.candidates(["fxcss", name, "--"], 2))
            self.assertEqual(complete.candidates(["fxcss", "apply", "--profile", "w"], 3), ["work"])
            self.assertEqual(complete.candidates(["fxcss", "export", "--out", ""], 3), [])
            for shell in complete.SHELLS:
                self.assertIn("fxcss __complete", complete.script(shell))

    def test_chained_symlink_escape_and_symlink_cycle_are_rejected(self):
        nested = self.base / "dotfiles"
        config = write(nested / "theme.toml", '[theme]\npath="repo"\n')
        write(nested / "repo/chrome/userChrome.css", "/* base */")
        shared = nested / "shared"
        shared.mkdir(parents=True)
        try:
            (shared / "evil.css").symlink_to(self.entry)
            (nested / "repo/chrome/shared").symlink_to(shared)
        except OSError:
            self.skipTest("cannot make symbolic links here")
        before = snapshot(self.profile)
        for command in ("plan", "lock", "apply"):
            self.assertIn("outside", self.invoke(command, config, expect=2))
        self.assertEqual(before, snapshot(self.profile))
        (shared / "evil.css").unlink()
        (shared / "loop").symlink_to(nested / "repo/chrome")
        for command in ("plan", "lock", "apply"):
            self.assertIn("cycle", self.invoke(command, config, expect=2))
        self.assertEqual(before, snapshot(self.profile))

    def test_profile_nested_inside_local_theme_is_rejected(self):
        folder = self.base / "ancestor"
        config = write(folder / "theme.toml", '[theme]\npath="."\n')
        write(folder / "userChrome.css", "/* flat */")
        nested_profile = folder / "profiles/work"
        write(nested_profile / "prefs.js", "/* profile marker */")
        before = snapshot(nested_profile)
        with mock.patch.object(install, "discover_profiles",
                               return_value=[{"name": "work", "path": nested_profile, "default": True}]):
            for command in ("plan", "apply"):
                self.assertIn("outside the target profile", self.invoke(command, config, expect=2))
        self.assertEqual(before, snapshot(nested_profile))

    def test_private_github_repo_resolve_commit_uses_cli_login(self):
        sha = "c" * 40
        with mock.patch.object(fetch, "_token", return_value=(None, None)), \
                mock.patch.object(fetch, "branch_head", side_effect=[None, sha]) as head, \
                mock.patch.object(fetch, "_use_cli_login", return_value=True) as cli_login:
            self.assertEqual(fetch.resolve_commit("github.com", "u", "private", "v1"), sha)
            cli_login.assert_called_once()
            self.assertEqual(head.call_count, 2)

    def test_remote_apply_export_round_trip_matches_without_drift(self):
        write(self.file, '[theme]\nrepository="u/r"\nref="v2.2.0"\n')
        commit = "d" * 40
        with mock.patch.object(fetch, "branch_head", return_value=commit), \
                mock.patch.object(fetch, "download", return_value=self.theme):
            self.invoke("apply", self.file)
            exported = self.base / "exported.toml"
            self.invoke("export", "--out", exported)
            self.assertIn(commit, exported.read_text())
            self.invoke("apply", exported, "--check")

    def test_unnormalized_duplicate_personal_stylesheets_are_rejected(self):
        write(self.base / "personal.css", "/* mine */\n")
        for sheets in ('["personal.css", "./personal.css"]', '["./personal.css", "personal.css"]',
                       '["."]', '["./"]'):
            write(self.file, f'[theme]\npath="theme"\n[custom]\nstylesheets={sheets}\n')
            self.invoke("plan", self.file, expect=2)

    def test_flat_theme_with_personal_css_does_not_install_overlay_twice(self):
        folder = self.base / "flat-personal"
        config = write(folder / "theme.toml",
                       '[theme]\npath="."\n[custom]\nstylesheets=["personal.css"]\n')
        write(folder / "userChrome.css", '@import "shared.css";\n')
        write(folder / "shared.css", "/* theme shared */\n")
        write(folder / "personal.css", '@import "dep.css";\n@import "shared.css";\n')
        write(folder / "dep.css", "/* personal dep */\n")
        self.invoke("apply", config)
        self.assertFalse((self.chrome / "personal.css").exists())
        self.assertFalse((self.chrome / "dep.css").exists())
        self.assertTrue((self.chrome / "shared.css").is_file())
        self.assertTrue((self.chrome / "fxcss-personal/personal.css").is_file())
        self.assertTrue((self.chrome / "fxcss-personal/dep.css").is_file())
        self.invoke("apply", config, "--check")
        # Plain upgrade must refuse flat dotfile installs so theme.toml isn't copied into chrome/.
        self.assertIn("fxcss apply", self.invoke("upgrade", expect=2))

    def test_renamed_remote_uses_canonical_name_and_stays_stable_when_locked(self):
        write(self.file, '[theme]\nrepository="https://gitlab.com/old/repo"\n')
        commit = "f" * 40
        info = {"owner": "new", "name": "repo", "default_branch": "main",
                "release": {"tag": "v1"}, "renamed_from": "old/repo"}
        with mock.patch.object(fetch, "resolve", return_value=info), \
                mock.patch.object(fetch, "resolve_commit", return_value=commit) as res_commit, \
                mock.patch.object(fetch, "download", return_value=self.theme) as download:
            self.invoke("apply", self.file)
            res_commit.assert_called_once_with("gitlab.com", "new", "repo", "v1")
            self.assertEqual(download.call_args.args[:3], ("new", "repo", commit))
            self.invoke("apply", self.file, "--check")
            self.invoke("lock", self.file)
            # Switching from unlocked to locked changes only the lock state, not the theme owner/name.
            diff = self.invoke("plan", self.file)
            self.assertIn("~ lock: off -> on", diff)
            self.assertNotIn("~ theme:", diff)
            self.invoke("apply", self.file)
            self.invoke("apply", self.file, "--check")

    def test_mangled_source_or_adopted_manifest_exits_two_on_check(self):
        self.invoke("apply", self.file)
        manifest = self.chrome / install.MANIFEST_NAME
        raw = manifest.read_text()
        for bad in (raw.replace('"local"', '123'),
                    raw[:-2] + ', "adopted": {"differing": 5}}\n'):
            write(manifest, bad)
            self.invoke("apply", self.file, "--check", expect=2)

    def test_symlink_into_profile_inside_config_folder_is_rejected(self):
        nested = self.base / "dots"
        config = write(nested / "theme.toml", '[theme]\npath="theme"\n')
        write(nested / "theme/chrome/userChrome.css", "/* base */\n")
        prof = nested / "profile"
        write(prof / "prefs.js", "/* profile marker */")
        write(prof / "chrome/secret.css", "/* secret */")
        try:
            (nested / "theme/chrome/fromprofile").symlink_to(prof / "chrome")
        except OSError:
            self.skipTest("cannot make symbolic links here")
        with mock.patch.object(install, "discover_profiles",
                               return_value=[{"name": "work", "path": prof, "default": True}]):
            self.assertIn("target profile", self.invoke("plan", config, expect=2))

    def test_benign_in_base_symlinks_and_pruned_dirs_are_allowed(self):
        nested = self.base / "dots-ok"
        config = write(nested / "theme.toml", '[theme]\npath="repo"\n')
        write(nested / "repo/chrome/userChrome.css", "/* base */\n")
        write(nested / "shared/part.css", "/* part */\n")
        write(nested / "repo/node_modules/.bin/tool", "")
        try:
            (nested / "repo/chrome/a").symlink_to(nested / "shared")
            (nested / "repo/chrome/b").symlink_to(nested / "shared")
            (nested / "repo/node_modules/.bin/outside").symlink_to(self.entry)
        except OSError:
            self.skipTest("cannot make symbolic links here")
        self.invoke("apply", config)
        self.assertTrue((self.chrome / "a/part.css").is_file())
        self.assertTrue((self.chrome / "b/part.css").is_file())

    def test_private_github_repo_missing_auth_raises_not_found_hint(self):
        with mock.patch.object(fetch, "_token", return_value=(None, None)), \
                mock.patch.object(fetch, "_api", return_value=None), \
                mock.patch.object(fetch, "_use_cli_login", return_value=False):
            with self.assertRaises(fetch.FetchError) as ctx:
                fetch.resolve_commit("github.com", "u", "private", "v1")
            self.assertIn("gh auth login", str(ctx.exception))

    def test_profile_hint_rewrite_and_ds_store_and_user_js_eof_newline(self):
        with mock.patch.object(install, "discover_profiles", return_value=[
                {"name": "dup-prof", "path": self.base / "p1", "default": False},
                {"name": "Dup-Prof", "path": self.base / "p2", "default": False}]):
            err = self.invoke("plan", self.file, "--profile", "dup-prof", expect=2)
            self.assertIn("fxcss profiles shows them", err)
            self.assertNotIn("fxcss install fxcss profiles", err)
        write(self.chrome / ".DS_Store", "litter")
        self.invoke("apply", self.file)
        user_js = self.profile / "user.js"
        write(user_js, install.read_prefs(user_js).rstrip("\n"))
        write(self.file, '[theme]\npath="theme"\nprefs=["prefs.js"]\n')
        self.invoke("apply", self.file)
        self.assertIn("example.pref", install.read_prefs(user_js))

    def test_plain_install_protects_locked_or_overlay_profile_without_force(self):
        write(self.base / "personal.css", "/* mine */\n")
        write(self.file, '[theme]\npath="theme"\n[custom]\nstylesheets=["personal.css"]\n')
        self.invoke("apply", self.file)
        self.assertIn("--force", self.invoke("install", self.theme, "--yes", expect=2))
        self.assertTrue((self.chrome / "fxcss-personal/personal.css").is_file())
        self.invoke("install", self.theme, "--yes", "--force")

    def test_export_reports_lock_hint_and_migration_reports_tracking_change(self):
        source = {"kind": "github", "host": "github.com", "owner": "u", "name": "r",
                  "ref": "v1", "ref_kind": "release", "resolved": "v1", "path": None}
        extra = {"layout": {"kind": "standard", "subpath": None, "entry": None},
                 "pref_files": [], "sheet_paths": {}, "sheet_ids": []}
        install.install_theme(self.theme, self.profile, "u/r@v1", source=source, extra=extra)
        exported = self.base / "migrated.toml"
        self.invoke("export", "--out", exported)
        with mock.patch.object(fetch, "branch_head", return_value="a" * 40), \
                mock.patch.object(fetch, "download", return_value=self.theme):
            diff = self.invoke("plan", exported)
            self.assertIn("~ tracking: release -> explicit", diff)
        write(self.file, '[theme]\npath="theme"\noptions=["./custom/blue.css"]\n')
        self.invoke("lock", self.file)
        self.invoke("apply", self.file)
        out, err = io.StringIO(), io.StringIO()
        exported_locked = self.base / "locked-export.toml"
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, {"CI": "1", "NO_COLOR": "1"}):
            code = cli.main(["export", "--out", str(exported_locked)])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn('options = ["custom/blue.css"]', exported_locked.read_text())
        self.assertIn("fxcss lock", err.getvalue())

    def test_case_insensitive_config_exclusion_and_profile_overlap(self):
        folder = self.base / "flat-case"
        config = write(folder / "theme.toml", '[theme]\npath="."\n')
        write(folder / "userChrome.css", "/* flat */\n")
        upper = folder / "THEME.toml"
        if not upper.exists():
            self.skipTest("filesystem is case-sensitive")
        self.invoke("apply", upper)
        self.assertFalse((self.chrome / "theme.toml").exists())
        self.assertFalse((self.chrome / "THEME.toml").exists())
        inside_cfg = write(self.profile / "cfg/theme.toml", '[theme]\npath="."\n')
        write(self.profile / "cfg/userChrome.css", "/* flat */\n")
        upper_profile = self.profile.parent / self.profile.name.upper()
        self.assertIn("outside the target profile",
                      self.invoke("plan", inside_cfg, "--profile", upper_profile, expect=2))
