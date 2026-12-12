"""Offline reliability checks with isolated themes, profiles and browser doubles."""
import contextlib
import gzip
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zlib

from PIL import Image
from fxcss import cli, compare, complete, core, fetch, install, support


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def theme_archive():
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name in ("userChrome.css", "extra.css"):
            sheet = tarfile.TarInfo(f"theme/chrome/{name}")
            body = b"#nav-bar { color: red }"
            sheet.size = len(body)
            archive.addfile(sheet, io.BytesIO(body))
    return data.getvalue()


class Reliability(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="fxcss audit café ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.profile = self.root / "profile"
        self.theme = self.root / "theme"
        self.entry = self.theme / "chrome/userChrome.css"
        self.active = self.profile / "chrome/userChrome.css"
        self.prefs = self.profile / "user.js"
        put(self.profile / "prefs.js", "")
        put(self.entry, ":root { --version: one }")
        for mock in (patch.dict(os.environ, {"CI": "1", "NO_COLOR": "1"}),
                     patch.object(install, "discover_profiles", return_value=[]),
                     patch.object(cli, "_install_signal_handlers"),
                     patch.object(fetch, "_token", return_value=(None, None)),
                     patch.object(fetch, "_open", side_effect=AssertionError("unexpected network")),
                     patch.object(core, "Session", side_effect=AssertionError("unexpected Firefox"))):
            mock.start()
            self.addCleanup(mock.stop)

    def command(self, *argv):
        self.log = io.StringIO()
        with contextlib.redirect_stdout(self.log), contextlib.redirect_stderr(self.log):
            try:
                return cli.main(list(map(str, argv)))
            except SystemExit as exit:
                return exit.code if isinstance(exit.code, int) else 1

    def manage(self, *argv, expected=0):
        result = self.command(*argv, "--profile", self.profile, "--yes")
        self.assertEqual(result, expected, self.log.getvalue())

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symbolic links unavailable on this filesystem ({exc})")

    def test_basic_preservation(self):
        original = b'user_pref("custom", true);\r\n// caf\xe9'
        put(self.prefs, original)
        put(self.active, "/* original */")
        self.manage("install", self.theme)
        put(self.entry, ":root { --version: two }")
        self.manage("upgrade", "--check", expected=1)
        self.assertIn("one", self.active.read_text())
        self.manage("upgrade")
        self.assertIn("two", self.active.read_text())
        self.manage("rollback")
        self.assertIn("one", self.active.read_text())
        self.manage("uninstall")
        self.assertEqual(self.prefs.read_bytes(), original)
        self.assertEqual(self.active.read_text(), "/* original */")

    def test_linked_preferences_survive(self):
        target = put(self.root / "my-prefs.js", 'user_pref("x", 1);\n')
        self.link(self.prefs, target)
        self.manage("install", self.theme, expected=2)
        self.assertIn("symbolic link", self.log.getvalue())
        self.assertFalse(self.active.parent.exists())
        self.assertTrue(self.prefs.is_symlink(), "user.js was detached from its target")
        self.assertTrue(self.prefs.samefile(target))
        self.assertEqual(target.read_text(), 'user_pref("x", 1);\n')

    def test_linked_original_chrome_survives(self):
        original = put(self.root / "my-theme/userChrome.css", "/* personal */")
        self.link(self.active.parent, original.parent)
        self.manage("install", self.theme, expected=2)
        self.assertIn("symbolic link", self.log.getvalue())
        self.assertFalse(self.prefs.exists())
        self.assertTrue(self.active.parent.is_symlink(), "install detached the original chrome/ link")
        self.assertTrue(self.active.samefile(original))
        self.assertEqual(original.read_bytes(), b"/* personal */")

    def test_linked_profile_stops_before_remote_install_or_upgrade_render(self):
        self.manage("install", self.theme)
        target = self.root / "shared.js"
        self.prefs.rename(target)
        self.link(self.prefs, target)
        put(self.entry, "/* updated */")
        with patch.object(cli, "_confirm", side_effect=AssertionError("unexpected prompt")):
            self.manage("install", "org/repo", "--ref", "v2", expected=2)
            self.manage("upgrade", "--compare", expected=2)
        self.manage("upgrade", "--check", expected=1)

    def test_recovery_leaves_unrelated_linked_preferences_alone(self):
        put(self.active, "/* original */")
        self.manage("install", self.theme)
        self.prefs.unlink()
        personal = b'user_pref("personal", true);\r\n'
        target = put(self.root / "shared.js", personal)
        self.link(self.prefs, target)
        self.manage("rollback")
        self.assertEqual(self.active.read_bytes(), b"/* original */")
        self.assertTrue(self.prefs.is_symlink() and self.prefs.samefile(target))
        # The installed backup would have to reapply its preference block.
        self.manage("rollback", expected=2)
        self.assertIn("symbolic link", self.log.getvalue())
        self.assertEqual(self.active.read_bytes(), b"/* original */")
        self.assertTrue(self.prefs.is_symlink() and self.prefs.samefile(target))
        install.adopt_theme(self.profile, str(self.theme),
                            {"kind": "local", "path": str(self.theme)}, {})
        self.manage("uninstall")
        self.assertIsNone(install.read_manifest(self.profile))
        self.assertTrue(self.prefs.is_symlink() and self.prefs.samefile(target))
        self.assertEqual(target.read_bytes(), personal)

    def test_recovery_cannot_detach_linked_preferences_with_a_managed_block(self):
        put(self.active, "/* original */")
        self.manage("install", self.theme)
        target = self.root / "shared.js"
        self.prefs.rename(target)
        original = target.read_bytes()
        self.link(self.prefs, target)
        for operation in ("rollback", "uninstall"):
            with self.subTest(operation=operation):
                self.manage(operation, expected=2)
                self.assertIn("symbolic link", self.log.getvalue())
                self.assertTrue(self.prefs.is_symlink() and self.prefs.samefile(target))
                self.assertEqual(target.read_bytes(), original)
                self.assertEqual(self.active.read_bytes(), self.entry.read_bytes())

    def test_recovery_cannot_move_a_linked_preference_target(self):
        put(self.active, "/* original */")
        put(self.entry.parent / "my-prefs.js", 'user_pref("personal", true);')
        self.manage("install", self.theme)
        self.prefs.unlink()
        target = self.active.parent / "my-prefs.js"
        self.link(self.prefs, target)
        for operation in ("rollback", "uninstall"):
            with self.subTest(operation=operation):
                self.manage(operation, expected=2)
                self.assertIn("symbolic link", self.log.getvalue())
                self.assertTrue(self.prefs.is_symlink() and self.prefs.samefile(target))
                self.assertEqual(target.read_bytes(), b'user_pref("personal", true);')

    def test_rollback_to_adoption_clears_new_prefs(self):
        original = b'user_pref("mine", true);\r\n'
        put(self.prefs, original)
        put(self.active, "/* already installed */")
        install.adopt_theme(self.profile, str(self.theme),
                            {"kind": "local", "path": str(self.theme)}, {})
        put(self.theme / "configuration/user.js", 'user_pref("new.setting", 3);\n')
        self.manage("upgrade")
        self.assertIn(b"new.setting", self.prefs.read_bytes())
        self.manage("rollback")
        self.assertEqual(self.active.read_text(), "/* already installed */")
        self.assertEqual(self.prefs.read_bytes(), original)

    def test_rollback_to_adoption_restores_absent_user_js(self):
        put(self.active, "/* already installed */")
        install.adopt_theme(self.profile, str(self.theme),
                            {"kind": "local", "path": str(self.theme)}, {})
        self.manage("upgrade")
        self.assertTrue(self.prefs.exists())
        self.manage("rollback")
        self.assertFalse(self.prefs.exists())

    def test_adoption_preserves_dangling_links(self):
        put(self.active, "/* mine */")
        self.link(self.active.parent / "missing.css", self.root / "absent.css")
        manifest = install.adopt_theme(self.profile, "example", {}, {})
        self.assertTrue((self.profile / manifest["backup"] / "missing.css").is_symlink())

    def test_failed_adoption_does_not_leave_a_partial_backup(self):
        put(self.active, "/* mine */")

        def fail(source, dest, **options):
            put(dest / "partial.css", "")
            raise OSError("copy interrupted")

        with patch.object(shutil, "copytree", side_effect=fail), \
                self.assertRaisesRegex(RuntimeError, "copy interrupted"):
            install.adopt_theme(self.profile, "example", {}, {})
        self.assertFalse(install.list_backups(self.profile))
        self.assertIsNone(install.read_manifest(self.profile))
        self.assertEqual(self.active.read_bytes(), b"/* mine */")

    def test_setup_change_respects_explicit_pin(self):
        info = {"owner": "org", "name": "repo", "host": "github.com",
                "default_branch": "main", "commit": {"full_sha": "a" * 40, "sha": "aaaaaaa"},
                "release": None, "tracked": None}
        original = self.entry.read_bytes()

        def downloaded(owner, name, ref, into, **kwargs):
            tree = shutil.copytree(self.theme, into)
            if ref == "a" * 40:
                put(tree / "chrome/userChrome.css", original)
            return tree
        put(self.theme / "custom/red.css", "#nav-bar { color: red }")
        with patch.object(fetch, "download", side_effect=downloaded), \
                patch.object(fetch, "resolve", return_value=info):
            self.manage("install", "org/repo", "--ref", "main")
            before = self.active.read_bytes()
            info["commit"] = {"full_sha": "b" * 40, "sha": "bbbbbbb"}
            put(self.entry, ":root { --version: two }")
            code = self.command("upgrade", "--profile", self.profile, "--with", "red", "--yes")
            self.assertEqual(code, 2, self.log.getvalue())
            self.assertIn("--ref", self.log.getvalue())
            self.assertEqual(self.active.read_bytes(), before)
            self.manage("upgrade", "--ref", "main", "--with", "red")
            self.assertEqual(install.read_manifest(self.profile)["source"]["resolved"], "b" * 40)
            self.assertIn("custom/red.css", self.active.read_text())
            self.assertTrue(any(p.read_bytes() == self.entry.read_bytes()
                                for p in self.active.parent.rglob("*.css")))

    def test_setup_changes_on_tag_and_short_commit_pins(self):
        info = {"owner": "org", "name": "repo", "host": "github.com",
                "default_branch": "main", "release": None, "tracked": None}
        option = put(self.theme / "custom/red.css", "#nav-bar { color: red }")
        put(self.theme / "config/user.js", 'user_pref("example", true);')
        with patch.object(fetch, "resolve", return_value=info), \
                patch.object(fetch, "download", return_value=self.theme):
            for ref in ("v2.0", "abcdef1"):
                with self.subTest(ref=ref):
                    self.manage("install", "org/repo", "--ref", ref)
                    self.manage("upgrade", "--check", "--with", "red", expected=1)
                    self.manage("upgrade", "--with", "red")
                    self.manage("upgrade", "--check", "--with", "red")
                    self.manage("upgrade", "--prefs", "config/user.js")
                    self.assertIn(b'"example"', self.prefs.read_bytes())
                    source = install.read_manifest(self.profile)["source"]
                    self.assertEqual((source["ref_kind"], source["ref"]), ("explicit", ref))
                    self.manage("uninstall")
            self.manage("install", "org/repo", "--ref", "feature")
            put(option, "/* changed only the unselected sheet */")
            self.manage("upgrade", "--check", "--with", "red", expected=2)
            self.assertIn("--ref", self.log.getvalue())

    def test_legacy_pin_verifies_original_setup_before_changing_it(self):
        info = {"owner": "org", "name": "repo", "host": "github.com",
                "default_branch": "main", "release": None, "tracked": None}
        put(self.theme / "custom/red.css", "#nav-bar { color: red }")
        with patch.object(fetch, "resolve", return_value=info), \
                patch.object(fetch, "download", return_value=self.theme):
            self.manage("install", "org/repo", "--ref", "v2.0", "--with", "red")
            meta = self.active.parent / install.MANIFEST_NAME
            record = json.loads(meta.read_bytes())
            del record["source"]["tree_sha256"]
            put(meta, json.dumps(record))
            self.manage("upgrade", "--check", "--with", "", expected=1)
            put(self.entry, "/* the tag moved */")
            self.manage("upgrade", "--with", "", expected=2)
            self.assertIn("--ref", self.log.getvalue())
            self.assertIn("custom/red.css", self.active.read_text())

    def test_missing_profile_check_is_not_update_available(self):
        self.assertEqual(self.command("upgrade", "--check", "--profile", self.root / "missing"), 2)

    def test_profile_completion_offers_matching_profiles(self):
        with patch.object(install, "discover_profiles", return_value=[{"name": "demo"}]):
            self.assertEqual(complete.candidates(["fxcss", "upgrade", "--profile", "de"], 3),
                             ["demo"])

    def test_two_profiles_have_independent_update_results(self):
        rows = []
        for ref in ("v1", "v2"):
            source = {"kind": "github", "owner": "org", "name": "repo",
                      "ref_kind": "release", "ref": ref}
            rows.append({"name": ref, "kind": "stable", "default": False, "path": self.root / ref,
                         "state": "managed", "manifest": {"source": source},
                         "running": False, "drift": {}})
        with patch.object(cli, "survey_profiles", return_value=rows), \
                patch.object(fetch, "resolve", return_value={"release": {"tag": "v2"}}):
            self.assertEqual(self.command("profiles", "--check", "--json"), 0)
        self.assertEqual([row["update"]["state"] for row in json.loads(self.log.getvalue())],
                         ["available", "current"])

    def test_invalid_source_path_never_uses_working_directory(self):
        self.manage("install", self.theme)
        meta = self.active.parent / install.MANIFEST_NAME
        record = json.loads(meta.read_text())
        other = self.root / "unrelated"
        put(other / "chrome/userChrome.css", "/* other theme */")
        previous = Path.cwd()
        try:
            os.chdir(other)
            for value in (None, "", " ", 123, ".", "./", str(other) + "\0"):
                with self.subTest(path=value):
                    if value is None:
                        del record["source"]["path"]
                    else:
                        record["source"]["path"] = value
                    put(meta, json.dumps(record))
                    self.manage("upgrade", expected=2)
                    self.assertIn("source path", self.log.getvalue())
                    self.assertEqual(self.active.read_bytes(), self.entry.read_bytes())
                    self.assertFalse(install.list_backups(self.profile))
        finally:
            os.chdir(previous)

    def test_pruning_retains_immediate_rollback_after_clock_change(self):
        self.manage("install", self.theme)
        for stamp in ("20300101000000", "20290101000000"):
            before = self.active.read_bytes()
            put(self.entry, "/* " + stamp + " */")
            with patch.object(install, "_timestamp", return_value=stamp):
                self.manage("upgrade", "--keep", "1")
        name = install.read_manifest(self.profile)["backup"]
        backup = self.profile / name / "userChrome.css"
        self.assertTrue(backup.is_file(), "the upgrade just deleted its own rollback: " + name)
        self.assertEqual(backup.read_bytes(), before)

    def test_default_rollback_follows_upgrade_order_across_clock_and_pruning_gaps(self):
        self.manage("install", self.theme)
        for index, stamp in enumerate(("20300101000000", "20290101000000",
                                       "20290101000000", "20290101000000")):
            before = self.active.read_bytes()
            put(self.entry, f":root {{ --version: {index} }}")
            with patch.object(install, "_timestamp", return_value=stamp):
                self.manage("upgrade", "--keep", "2")
            newest = install.list_backups(self.profile)[0]
            self.assertEqual((newest["path"] / "userChrome.css").read_bytes(), before)
        self.assertEqual(len(install.list_backups(self.profile)), 2)
        self.manage("rollback")
        self.assertEqual(self.active.read_bytes(), before)
        self.manage("rollback")
        self.assertEqual(self.active.read_bytes(), self.entry.read_bytes())

    def test_hand_named_copy_does_not_displace_or_consume_a_rollback(self):
        self.manage("install", self.theme)
        manual = self.profile / "chrome.backup-mine"
        shutil.copytree(self.active.parent, manual)
        for index in range(3):
            previous = self.active.read_bytes()
            put(self.entry, f"/* version {index} */")
            self.manage("upgrade", "--keep", "2")
        self.assertEqual(len(install.list_backups(self.profile)), 3)
        self.manage("rollback")
        self.assertEqual(self.active.read_bytes(), previous)
        self.manage("rollback", "--to", manual.name)
        self.assertIn(b"one", self.active.read_bytes())

    def test_compare_preserves_png_it_did_not_generate(self):
        base, head, out = (self.root / d for d in ("base", "head", "out"))
        for folder in (base, head, out):
            folder.mkdir()
        for folder in (base, head):
            Image.new("RGB", (20, 10), "red").save(folder / "light-01-window.png")
        personal = out / "light-01-window.png"
        Image.new("RGB", (2, 2), "blue").save(personal)
        original = personal.read_bytes()
        for _ in range(2):
            code = self.command("compare", "--base", base, "--head", head, "--out", out)
            self.assertEqual(code, 0, self.log.getvalue())
            self.assertIsNone(json.loads((out / "summary.json").read_text())["views"][0]["image"])
            self.assertTrue(personal.exists(), "an identical pair never generated this panel")
            self.assertEqual(personal.read_bytes(), original)

    def test_removed_view_does_not_claim_existing_images(self):
        base, head, out = (self.root / d for d in ("base", "head", "out"))
        for folder in (base, head):
            folder.mkdir()
            Image.new("RGB", (20, 10), "red").save(folder / "shared.png")
        Image.new("RGB", (20, 10), "blue").save(base / "gone.png")
        files = [put(folder / "gone.png", b"personal") for folder in (out, out / "full")]
        for _ in range(2):
            self.assertEqual(self.command("compare", "--base", base, "--head", head, "--out", out), 0)
            for path in files:
                self.assertEqual(path.read_bytes(), b"personal")

    def test_corrupt_baseline_has_actionable_exit(self):
        baseline = put(self.root / "snap.json", '{"version": "162", "ids": []}')
        with patch.object(cli, "choose_firefox", return_value="unused"):
            result = self.command("changelog", "--theme", self.theme, "--baseline", baseline)
        self.assertEqual(result, 2)
        self.assertIn("snap.json", self.log.getvalue())

    def test_visually_identical_control(self):
        self.assertEqual(compare.diff_stats(Image.new("RGB", (32, 8), "white"),
                                            Image.new("RGB", (32, 8), "white"))[0], 0)

    def test_upgrade_preview_carries_custom_chrome_like_install(self):
        put(self.entry, '@import "customChrome.css";\n:root { --version: one }')
        self.manage("install", self.theme)
        hook = put(self.active.parent / "customChrome.css", "#nav-bar { color: red }")
        put(self.entry, '@import "customChrome.css";\n:root { --version: two }')
        seen = []

        def inspect_tree(repo, *args, **kwargs):
            path = Path(repo) / "chrome/customChrome.css"
            seen.append(path.read_bytes() if path.is_file() else None)
            return contextlib.nullcontext()
        with patch.object(cli, "choose_firefox", return_value="unused"), \
                patch.object(core, "Session", side_effect=inspect_tree), \
                patch.object(core, "capture_views"), \
                patch.object(compare, "run", return_value=0), \
                patch.object(tempfile, "tempdir", str(self.root)):
            self.manage("upgrade", "--compare")
        self.assertIn("two", self.active.read_text())
        self.assertEqual(hook.read_text(), "#nav-bar { color: red }")
        self.assertEqual(seen, [hook.read_bytes(), hook.read_bytes()])

    def test_upgrade_preview_stops_before_capture_on_personal_file_collision(self):
        self.manage("install", self.theme)
        personal = put(self.active.parent / "extra.css", "/* personal */")
        put(self.entry.parent / "extra.css", "/* new upstream file */")
        with patch.object(cli, "choose_firefox", return_value="unused"):
            self.manage("upgrade", "--compare", expected=2)
        self.assertIn("extra.css", self.log.getvalue())
        self.assertEqual(personal.read_bytes(), b"/* personal */")
        self.assertFalse(install.list_backups(self.profile))

    def test_cache_with_wrong_shape_gets_rebuilt(self):
        cache = self.root / "cache"
        put(cache / "linux-154.0.json.gz", gzip.compress(b"[]"))
        names = {"ids": {"nav-bar"}, "classes": set(), "properties": set()}
        self.assertEqual(support.Builds(cache, download=lambda version: names).get("154.0"), names)

    def test_unavailable_oldest_is_not_a_success_for_declaration_changes(self):
        other = self.root / "other"
        put(self.entry, "#nav-bar { color: red }")
        put(other / "chrome/userChrome.css", "#nav-bar { color: blue }")
        with patch.object(support, "build_version", return_value="158.0"), \
                self.assertRaises(support.Unavailable):
            support.run_check(self.theme, other, "unused", oldest=153,
                              cache=self.root / "cache", download=lambda version: None,
                              releases=lambda: {})

    def test_exhausted_budget_before_previous_release_is_not_a_pass(self):
        other = self.root / "other"
        put(self.entry, "#retired-panel { color: red }")
        put(other / "chrome/userChrome.css", "/* removed */")

        def index(version):
            return {"ids": {"retired-panel"} if version == "157.0" else set(),
                    "classes": set(), "properties": set()}
        with patch.object(support, "build_version", return_value="158.0"), \
                patch.object(support.omni, "pack_paths", return_value=[]), \
                self.assertRaisesRegex(support.OutOfDownloads, "--max-downloads"):
            support.run_check(self.theme, other, "unused", oldest=153, max_downloads=2,
                              cache=self.root / "cache", download=index, releases=lambda: {})

    def test_faint_recolour_is_detected(self):
        a, b = [Image.new("RGB", (64, 64), (n, n, n)) for n in (100, 104)]
        self.assertGreater(compare.diff_stats(a, b)[0], 0)

    def test_timeout_is_a_fetch_error(self):
        with patch.object(fetch, "_open", side_effect=TimeoutError("timed out")):
            self.assertEqual(self.command("try", "org/repo", "--info"), 2)
            self.assertIn("timed out", self.log.getvalue())

    def test_interrupted_archive_read_leaves_no_installation(self):
        response = MagicMock()
        response.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"half")
        with patch.object(fetch, "_open", return_value=response):
            self.manage("install", "org/repo", "--ref", "v1", expected=2)
        self.assertFalse(self.active.parent.exists())
        self.assertFalse(self.prefs.exists())

    def test_archive_extraction_errors_leave_profile_untouched(self):
        payload = gzip.compress(theme_archive())
        for error in (zlib.error("corrupt stream"), OSError("disk full")):
            with self.subTest(error=error), \
                    patch.object(fetch, "_open", return_value=io.BytesIO(payload)), \
                    patch.object(tarfile.TarFile, "extractall", side_effect=error):
                self.manage("install", "org/repo", "--ref", "v1", expected=2)
                self.assertIn(str(error), self.log.getvalue())
                self.assertFalse(self.active.parent.exists())
                self.assertFalse(self.prefs.exists())

    def test_corrupt_downloads_do_not_install_a_partial_theme(self):
        raw = bytearray(theme_archive())
        payload = bytearray(gzip.compress(raw))
        payload[-8] ^= 1  # CRC mismatch, all member bytes still readable
        raw[1024] ^= 1  # second tar header invalid, first sheet still usable
        for data in (payload, payload[:-8], gzip.compress(raw)):
            with self.subTest(length=len(data)), \
                    patch.object(fetch, "_open", return_value=io.BytesIO(data)):
                self.manage("install", "org/repo", "--ref", "v1", expected=2)
                self.assertFalse(self.active.parent.exists())
                self.assertFalse(self.prefs.exists())

    def test_valid_archive_installs_both_sheets(self):
        with patch.object(fetch, "_open", return_value=io.BytesIO(gzip.compress(theme_archive()))):
            self.manage("install", "org/repo", "--ref", "v1")
        self.assertEqual(self.active.read_bytes(), b"#nav-bar { color: red }")
        self.assertEqual((self.active.parent / "extra.css").read_bytes(), self.active.read_bytes())

    def test_uncompressed_limit_counts_tar_padding_before_extraction(self):
        with patch.object(fetch, "MAX_TAR_BYTES", 4096), \
                patch.object(fetch, "_open", return_value=io.BytesIO(gzip.compress(theme_archive()))):
            self.manage("install", "org/repo", "--ref", "v1", expected=2)
        self.assertIn("tar stream", self.log.getvalue())
        self.assertFalse(self.active.parent.exists())

    def test_host_collection_endpoints_accept_only_lists_of_objects(self):
        responses = [io.BytesIO(body) for body in (
            b'[{"tag_name":"v2"}]', b'[{"name":"v1"}]', b'{}')]
        with patch.object(fetch, "_open", side_effect=responses):
            refs = fetch.known_refs("org", "repo")
        self.assertEqual([r["ref"] for r in refs], ["v2", "v1"])
        with patch.object(fetch, "_open", side_effect=[io.BytesIO(b'{}'), io.BytesIO(b'["bad"]')]), \
                self.assertRaisesRegex(fetch.FetchError, "gitlab.com"):
            fetch.resolve("org", "repo", host="gitlab.com")

    def test_bad_forge_response_is_a_fetch_error(self):
        for url in ("org/repo", "https://codeberg.org/org/repo", "https://gitlab.com/org/repo"):
            for body in (b"Bad gateway", b"[]", b'"unavailable"', b"null"):
                with self.subTest(url=url, body=body), \
                        patch.object(fetch, "_open", return_value=io.BytesIO(body)):
                    self.assertEqual(self.command("try", url, "--info"), 2)
                    self.assertIn("error", self.log.getvalue().lower())

    def test_invalid_repository_response_is_not_an_available_update(self):
        with patch.object(fetch, "download", return_value=self.theme):
            self.manage("install", "org/repo", "--ref", "v1")
        with patch.object(fetch, "_open", return_value=io.BytesIO(b"[]")):
            self.manage("upgrade", "--check", expected=2)
        self.assertIn("GitHub", self.log.getvalue())

    def test_watch_rejects_invalid_intervals_before_launch(self):
        with patch.object(cli, "choose_firefox", return_value="unused"):
            for value in ("-1", "0", "nan", "inf"):
                with self.subTest(value=value):
                    self.assertEqual(self.command("watch", "--theme", self.theme,
                                                  "--interval", value), 2)

    def test_watch_recovers_after_one_failed_save_without_another_edit(self):
        browser = MagicMock()
        browser.__enter__.return_value = browser
        browser.reload_theme.side_effect = [None, OSError("sharing violation"), None]
        original, edited = {self.entry: 1}, {self.entry: 2}
        with patch.object(core, "Session", return_value=browser), \
                patch.object(cli, "choose_firefox", return_value="unused"), \
                patch.object(cli, "_fingerprint", side_effect=[original, edited, edited, KeyboardInterrupt]), \
                patch.object(cli.time, "sleep"):
            self.assertEqual(self.command("watch", "--theme", self.theme), 0)
        self.assertEqual(browser.reload_theme.call_count, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
