"""Regression tests for Phases 1-3 correctness, security, and performance changes."""

import argparse
import errno
import gzip
import io
import json
import os
import struct
import tarfile
import tempfile
import threading
import time
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from fxcss import (
    adopt,
    audit,
    capture,
    catalogue,
    checklist,
    cli,
    compare,
    complete,
    core,
    fetch,
    install,
    inventory,
    layout,
    omni,
    scaffold,
    sheets,
    support,
    tweaks,
)


def _make_local_zip_entry(name: str, data: bytes) -> bytes:
    """Build a minimal uncompressed ZIP local-file-header entry (like omni.ja)."""
    name_bytes = name.encode("utf-8")
    header = struct.pack(
        "<IHHHHHIIIHH",
        0x04034B50,  # signature
        20,          # version needed
        0,           # flags
        0,           # method: stored
        0, 0,        # mod time/date
        0,           # crc32 (unused by read_entries)
        len(data),   # compressed size
        len(data),   # uncompressed size
        len(name_bytes),
        0,           # extra length
    )
    return header + name_bytes + data


def _random_png(width=200, height=100) -> bytes:
    """Return an incompressible PNG strictly larger than 2000 bytes."""
    img = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class Phase1CorrectnessTests(unittest.TestCase):
    def test_omni_read_entries_handles_zero_byte_entry_and_suffix_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            jar = Path(tmp) / "omni.ja"
            jar.write_bytes(
                _make_local_zip_entry("chrome/empty.css", b"")
                + _make_local_zip_entry("chrome/after.css", b"#tab-bar { color: red; }")
                + _make_local_zip_entry("chrome/script.js", b'el.classList.add("demo");')
            )
            all_entries = dict(omni.read_entries(jar))
            self.assertEqual(set(all_entries), {"chrome/empty.css", "chrome/after.css", "chrome/script.js"})
            self.assertEqual(all_entries["chrome/empty.css"], b"")
            self.assertEqual(all_entries["chrome/after.css"], b"#tab-bar { color: red; }")

            css_only = dict(omni.read_entries(jar, suffixes=(".css",)))
            self.assertEqual(set(css_only), {"chrome/empty.css", "chrome/after.css"})

    def test_tweaks_clusters_exact_counts_modes_and_no_deprecation_warnings(self):
        # 64x64 mask with two separated bright blocks: 8x8 (64 px) and 12x12 (144 px)
        mask = Image.new("L", (64, 64), 0)
        for y in range(4, 12):
            for x in range(4, 12):
                mask.putpixel((x, y), 255)
        for y in range(40, 52):
            for x in range(40, 52):
                mask.putpixel((x, y), 255)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            clusters = tweaks._clusters(mask, cell=8)
        dep_warnings = [w for w in caught if issubclass(w.category, DeprecationWarning)]
        self.assertEqual(dep_warnings, [])
        self.assertEqual(dict(clusters), {(0, 0, 16, 16): 64, (40, 40, 56, 56): 144})

        # Solid 8x8 block in an exact 8x8 cell must report 64 changed pixels (not 255)
        solid = Image.new("L", (16, 16), 0)
        solid.paste(255, (0, 0, 8, 8))
        self.assertEqual(tweaks._clusters(solid, cell=8), [((0, 0, 8, 8), 64)])

        # Partially padded odd-sized mask and 1-bit mode both produce exact counts
        tiny = Image.new("1", (5, 5), 0)
        tiny.putpixel((2, 2), 1)
        self.assertEqual(tweaks._clusters(tiny, cell=8), [((0, 0, 5, 5), 1)])

        # Overlapping bounding boxes (L-shape wrapping a detached inner dot) must count per-cell
        overlap_mask = Image.new("L", (40, 40), 0)
        # Outer L: cells (0,0)-(0,4) and (0,4)-(4,4) -> 5 + 4 = 9 cells -> 9 pixels
        for idx in range(5):
            overlap_mask.putpixel((2, idx * 8 + 2), 255)
            overlap_mask.putpixel((idx * 8 + 2, 34), 255)
        # Inner detached dot at cell (3, 1) -> 1 pixel, inside L's bbox (0,0,40,40)
        overlap_mask.putpixel((26, 10), 255)
        overlap_clusters = dict(tweaks._clusters(overlap_mask, cell=8))
        self.assertEqual(overlap_clusters[(0, 0, 40, 40)], 9)
        self.assertEqual(overlap_clusters[(24, 8, 32, 16)], 1)

    def test_complete_profile_option_offers_profile_names_not_paths(self):
        with mock.patch.object(complete, "profile_names", return_value=["default-release", "dev-edition"]):
            self.assertEqual(
                complete.candidates(["fxcss", "install", "--profile", "def"], 3),
                ["default-release"],
            )
            self.assertEqual(
                complete.candidates(["fxcss", "install", "--profile", "/tmp/my"], 3),
                [],
            )
            self.assertEqual(
                complete.candidates(["fxcss", "uninstall", "def"], 2),
                [],
            )

    def test_layout_extract_zip_rejects_oversized_and_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "bomb.zip"
            payload = b"A" * 4096
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("chrome/userChrome.css", payload)
            dest = root / "out"
            sentinel = dest / "chrome" / "userChrome.css"
            sentinel.parent.mkdir(parents=True)
            sentinel.write_bytes(b"original-sentinel")

            # 1) Normal oversized member rejected before touching sentinel
            with mock.patch.object(layout, "MAX_UNPACKED_BYTES", 512):
                with self.assertRaisesRegex(layout.LayoutError, "unpacks to more than"):
                    layout.extract_zip(archive, dest)
            self.assertEqual(sentinel.read_bytes(), b"original-sentinel")

            # 2) Spoofed small file_size still caught by streamed byte counter
            orig_infolist = zipfile.ZipFile.infolist

            def spoofed_infolist(self_zf):
                infos = orig_infolist(self_zf)
                for info in infos:
                    info.file_size = 1
                return infos

            with mock.patch.object(layout, "MAX_UNPACKED_BYTES", 512), \
                    mock.patch.object(zipfile.ZipFile, "infolist", spoofed_infolist), \
                    mock.patch.object(zipfile.ZipFile, "open", lambda self_zf, m: io.BytesIO(payload)):
                with self.assertRaisesRegex(layout.LayoutError, "unpacks to more than"):
                    layout.extract_zip(archive, dest)
            self.assertEqual(sentinel.read_bytes(), b"original-sentinel")
            self.assertEqual(list(sentinel.parent.glob("*.tmp")), [])

            # 3) Extracted files have readable 0644 permissions (not 0600 from NamedTemporaryFile)
            good_dest = root / "good_out"
            layout.extract_zip(archive, good_dest)
            extracted = good_dest / "chrome" / "userChrome.css"
            self.assertEqual(extracted.read_bytes(), payload)
            if os.name != "nt":
                self.assertEqual(extracted.stat().st_mode & 0o777, 0o644)

    def test_layout_materialize_prunes_top_level_docs_but_keeps_nested_theme_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "repo"
            (src / "screenshots" / "nested").mkdir(parents=True)
            (src / "screenshots" / "nested" / "shot.png").write_bytes(b"fake")
            (src / "theme" / "images" / "icons").mkdir(parents=True)
            (src / "theme" / "images" / "icons" / "x.svg").write_text("<svg/>", encoding="utf-8")
            (src / "userchromejs" / "scripts" / "ffu").mkdir(parents=True)
            (src / "userchromejs" / "scripts" / "ffu" / "mod.js").write_text("// js", encoding="utf-8")
            (src / "userChrome.css").write_text(":root { color: red; }\n", encoding="utf-8")

            plan = layout.discover(src)
            theme_root = layout.materialize(plan, root / "work")
            chrome = theme_root / "chrome"
            self.assertTrue((chrome / "userChrome.css").is_file())
            self.assertFalse((chrome / "screenshots").exists())
            # Nested images/ and scripts/ inside theme directories must survive
            self.assertTrue((chrome / "theme" / "images" / "icons" / "x.svg").is_file())
            self.assertTrue((chrome / "userchromejs" / "scripts" / "ffu" / "mod.js").is_file())

    def test_sheets_declarations_escapes_strings_commas_and_unterminated_quote_speed(self):
        css = r"""
        :is(#tab-a, #tab-b) {
            content: "/* not a comment */";
            color: red;
        }
        .one\,two, .other {
            margin: 1px;
        }
        .a\(b, .c {
            padding: 2px;
        }
        /* real comment */
        #nav-bar, #PersonalToolbar {
            background: blue;
        }
        """
        decls = sheets.declarations(css)
        self.assertEqual(decls[((), ":is(#tab-a, #tab-b)", "content")], '"/* not a comment */"')
        self.assertEqual(decls[((), ":is(#tab-a, #tab-b)", "color")], "red")
        self.assertEqual(decls[((), r".one\,two", "margin")], "1px")
        self.assertEqual(decls[((), ".other", "margin")], "1px")
        self.assertEqual(decls[((), r".a\(b", "padding")], "2px")
        self.assertEqual(decls[((), ".c", "padding")], "2px")
        self.assertEqual(decls[((), "#nav-bar", "background")], "blue")
        self.assertEqual(decls[((), "#PersonalToolbar", "background")], "blue")

        # Unterminated quote with many escaped quotes must not backtrack quadratically
        nasty = ':root { content: "' + r'\"' * 20000 + "\n} #a { color: red; }"
        t0 = time.perf_counter()
        parsed = sheets.declarations(nasty)
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertEqual(parsed[((), "#a", "color")], "red")

    def test_inventory_and_install_regexes_linear_on_adversarial_inputs(self):
        # Unclosed unquoted url() with many hex escapes previously backtracked 2^N
        t0 = time.perf_counter()
        self.assertEqual(list(inventory.references("url(" + r"\a" * 1000)), [])
        self.assertLess(time.perf_counter() - t0, 0.5)

        # Unclosed quote in untrusted user.js must not backtrack quadratically
        t0 = time.perf_counter()
        self.assertEqual(install.pref_names('user_pref("' + r'\"' * 5000), [])
        self.assertLess(time.perf_counter() - t0, 0.5)

        # Unclosed url( + spaces and repeated url( must stay linear in support & omni
        for payload in ("url(" + " " * 5000, "url(" * 20000):
            t0 = time.perf_counter()
            support._blank(payload)
            omni.CSS_NOISE.sub(" ", payload)
            self.assertLess(time.perf_counter() - t0, 0.5)

        # Unterminated /* comment must stay linear in audit.COMMENT
        t0 = time.perf_counter()
        audit._blank_comments("/* x */" + "/*a" * 20000)
        self.assertLess(time.perf_counter() - t0, 0.5)

    def test_upgrade_compare_stages_native_import_slot_cascade(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme, profile = root / "theme", root / "profile"
            (theme / "chrome").mkdir(parents=True)
            (theme / "optional").mkdir()
            # Native import slot comes BEFORE #nav-bar { color: blue }
            (theme / "chrome" / "userChrome.css").write_text(
                '@import "custom/compact.css";\n#nav-bar { color: blue; }\n',
                encoding="utf-8",
            )
            opt = theme / "optional" / "compact.css"
            opt.write_text("#nav-bar { color: red; }\n", encoding="utf-8")
            profile.mkdir()
            install.install_theme(
                theme, profile, str(theme), sheets=[opt],
                source={"kind": "local", "path": str(theme)},
                extra={"sheet_paths": {"compact": "optional/compact.css"},
                       "sheet_ids": ["optional/compact.css"]},
                repo_root=theme,
            )
            # Modify theme slightly so upgrade does not exit "already up to date"
            (theme / "chrome" / "extra.css").write_text(":root {}\n", encoding="utf-8")

            seen_sessions = []

            class FakeSession:
                def __init__(self, repo, firefox, **kwargs):
                    uc = (Path(repo) / "chrome" / "userChrome.css").read_text(encoding="utf-8")
                    compact_exists = (Path(repo) / "chrome" / "custom" / "compact.css").is_file()
                    seen_sessions.append((Path(repo), uc, compact_exists, kwargs))

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            with mock.patch.object(cli, "_choose_profile", return_value={"path": profile, "name": "test"}), \
                    mock.patch.object(cli, "choose_firefox", return_value="/fake/firefox"), \
                    mock.patch.object(core, "Session", FakeSession), \
                    mock.patch.object(core, "capture_views"), \
                    mock.patch.object(compare, "run", return_value=0), \
                    mock.patch.object(cli, "_confirm", return_value=False), \
                    mock.patch("sys.stdout", io.StringIO()), \
                    mock.patch("sys.stderr", io.StringIO()):
                rc = cli.main(["upgrade", "--compare"])
            self.assertEqual(rc, 1)  # user declined confirm
            self.assertEqual(len(seen_sessions), 2)
            _new_repo, new_uc, compact_in_slot, new_kwargs = seen_sessions[1]
            self.assertTrue(compact_in_slot)
            # Candidate preview must NOT wrap userChrome.css with a trailing theme_sheets import
            self.assertNotIn("theme_sheets", new_kwargs)
            self.assertIn("theme_prefs", seen_sessions[0][3])
            self.assertIn("theme_prefs", new_kwargs)
            self.assertIn('@import "custom/compact.css";', new_uc)
            self.assertLess(new_uc.index("custom/compact.css"), new_uc.index("color: blue"))

    def test_inventory_scan_revisit_branch_no_duplicate_edges(self):
        # Intermediate sheet on userContent side forces shared.css to be
        # dequeued first under chrome, then revisited later under content.
        with tempfile.TemporaryDirectory() as tmp:
            chrome = Path(tmp) / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text('@import "shared.css";\n', encoding="utf-8")
            (chrome / "userContent.css").write_text('@import "mid.css";\n', encoding="utf-8")
            (chrome / "mid.css").write_text('@import "shared.css";\n', encoding="utf-8")
            (chrome / "shared.css").write_text('@import "leaf.css";\n', encoding="utf-8")
            (chrome / "leaf.css").write_text(":root { color: red; }\n", encoding="utf-8")
            inv = inventory.scan(chrome)
            leaf_edges = [e for e in inv["edges"] if e["target"] == "leaf.css"]
            self.assertEqual(len(leaf_edges), 1)
            self.assertEqual(set(inv["sheets"]["leaf.css"]["scope"]), {"chrome", "content"})

    def test_fetch_safe_members_accepts_dot_root_directory_and_rejects_traversal(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            dot = tarfile.TarInfo(".")
            dot.type = tarfile.DIRTYPE
            tf.addfile(dot)
            finfo = tarfile.TarInfo("./repo/userChrome.css")
            data = b":root {}"
            finfo.size = len(data)
            tf.addfile(finfo, io.BytesIO(data))
        buf.seek(0)
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(fileobj=buf, mode="r") as tf:
                members = list(fetch._safe_members(tf, Path(tmp)))
            self.assertEqual([m.name for m in members], ["./repo/userChrome.css"])

        bad = io.BytesIO()
        with tarfile.open(fileobj=bad, mode="w") as tf:
            evil = tarfile.TarInfo("../escape.txt")
            evil.size = 1
            tf.addfile(evil, io.BytesIO(b"x"))
        bad.seek(0)
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(fileobj=bad, mode="r") as tf:
                with self.assertRaisesRegex(fetch.FetchError, "outside the target"):
                    list(fetch._safe_members(tf, Path(tmp)))

    def test_scaffold_new_theme_copies_starter_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "my-theme"
            created = scaffold.new_theme(dest)
            self.assertTrue((dest / "chrome" / "userChrome.css").is_file())
            self.assertGreater(len(created), 0)

    def test_support_builds_cache_write_is_thread_safe_and_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            sample = {"ids": {"nav-bar"}, "classes": {"tab"}, "properties": {"--bg"}}
            errors = []

            def worker():
                try:
                    b = support.Builds(cache=cache_dir, download=lambda ver: sample)
                    self.assertEqual(b.get("162.0"), sample)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            cached_file = support.Builds(cache=cache_dir)._path("162.0")
            self.assertTrue(cached_file.is_file())
            self.assertEqual(list(cache_dir.glob("*.tmp")), [])
            parsed = json.loads(gzip.decompress(cached_file.read_bytes()))
            self.assertEqual(parsed["version"], "162.0")

    def test_cli_fingerprint_tolerates_vanished_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp)
            chrome = theme / "chrome"
            chrome.mkdir()
            good = chrome / "a.css"
            vanished = chrome / "b.css"
            good.write_text(":root {}", encoding="utf-8")
            vanished.write_text(":root {}", encoding="utf-8")
            real_stat = Path.stat

            def flaky_stat(self_p, *args, **kwargs):
                if self_p == vanished:
                    raise FileNotFoundError(errno.ENOENT, "gone during atomic save")
                return real_stat(self_p, *args, **kwargs)

            with mock.patch.object(cli, "_watched_files", return_value=[good, vanished]), \
                    mock.patch.object(Path, "stat", flaky_stat):
                fp = cli._fingerprint(theme)
            self.assertEqual(list(fp.keys()), [good])

    def test_cli_profiles_check_cache_key_and_error_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1, p2 = Path(tmp) / "p1", Path(tmp) / "p2"
            p1.mkdir()
            p2.mkdir()
            profiles = [
                {"name": "release-prof", "path": p1, "default": True, "kind": "Release"},
                {"name": "branch-prof", "path": p2, "default": False, "kind": "Developer Edition"},
            ]
            m1 = {
                "schema": 2, "theme": "owner/theme@v1.0", "files": [], "digests": {},
                "source": {"kind": "github", "host": "github.com", "owner": "owner",
                           "name": "theme", "ref": "v1.0", "ref_kind": "release", "resolved": "v1.0"},
            }
            m2 = {
                "schema": 2, "theme": "owner/theme@main", "files": [], "digests": {},
                "source": {"kind": "github", "host": "github.com", "owner": "owner",
                           "name": "theme", "ref": "main", "ref_kind": "branch", "resolved": "aaa"},
            }
            states = []

            def fake_update_state(src, info):
                states.append((src["ref_kind"], src["ref"]))
                return {"state": "current", "label": f"{src['ref_kind']}:{src['ref']}", "detail": ""}

            with mock.patch.object(install, "discover_profiles", return_value=profiles), \
                    mock.patch.object(install, "read_manifest", side_effect=[m1, m2]), \
                    mock.patch.object(install, "drift", return_value={"modified": [], "missing": [], "extra": [], "checked": 0}), \
                    mock.patch.object(install, "local_changes", return_value=[]), \
                    mock.patch.object(fetch, "resolve", return_value={"owner": "owner", "name": "theme", "host": "github.com", "default_branch": "main"}), \
                    mock.patch.object(fetch, "update_state", side_effect=fake_update_state):
                buf = io.StringIO()
                with mock.patch("sys.stdout", buf):
                    rc = cli.cmd_profiles(argparse.Namespace(check=True, json=False, no_colour=True))
            self.assertEqual(rc, 0)
            self.assertEqual(states, [("release", "v1.0"), ("branch", "main")])

            # Failed resolve on same repo_key is cached rather than retried per ref
            m3 = dict(m1, source=dict(m1["source"], ref="v2.0", resolved="v2.0"))
            resolve_mock = mock.Mock(side_effect=RuntimeError("rate limited"))
            with mock.patch.object(install, "discover_profiles", return_value=profiles), \
                    mock.patch.object(install, "read_manifest", side_effect=[m1, m3]), \
                    mock.patch.object(install, "drift", return_value={"modified": [], "missing": [], "extra": [], "checked": 0}), \
                    mock.patch.object(install, "local_changes", return_value=[]), \
                    mock.patch.object(fetch, "resolve", resolve_mock):
                with mock.patch("sys.stdout", io.StringIO()):
                    rc = cli.cmd_profiles(argparse.Namespace(check=True, json=False, no_colour=True))
            self.assertEqual(rc, 0)
            self.assertEqual(resolve_mock.call_count, 1)

    def test_session_capture_session_preserves_native_menus_and_merges_extra_prefs(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "theme"
            (theme / "chrome").mkdir(parents=True)
            (theme / "chrome" / "userChrome.css").write_text(":root {}", encoding="utf-8")
            parent = core.Session(
                theme, "/fake/firefox",
                native_menus=False,
                extra_prefs='user_pref("a.b", 1);\n',
            )
            try:
                child = parent.capture_session(extra_prefs='user_pref("c.d", 2);\n')
                try:
                    self.assertFalse(child.native_menus)
                    user_js = (child.profile / "user.js").read_text(encoding="utf-8")
                    self.assertIn('user_pref("a.b", 1);', user_js)
                    self.assertIn('user_pref("c.d", 2);', user_js)
                    self.assertIn('user_pref("widget.macos.native-context-menus", false);', user_js)
                finally:
                    child.__exit__()
            finally:
                parent.__exit__()


class Phase2PerformanceParityTests(unittest.TestCase):
    def test_omni_chrome_names_boundaries_and_cached_suggestions(self):
        with tempfile.TemporaryDirectory() as tmp:
            jar = Path(tmp) / "omni.ja"
            css = b":root { --toolbar-bgcolor: red; color: var(--tab-selected-bg); } #nav-bar .chromeclass-toolbar {} a#not-boundary { ---triple: 1; }"
            js = b'const x = document.getElementById("urlbar-input"); el.classList.add("urlbar-focused"); el.querySelector("#tabs-newtab-button .toolbarbutton-1");'
            markup = b'<hbox id="real-id" xid="fake-id" class="real-cls" xclass="fake-cls"/>'
            jar.write_bytes(
                _make_local_zip_entry("chrome/browser/browser.css", css)
                + _make_local_zip_entry("chrome/browser/browser.js", js)
                + _make_local_zip_entry("chrome/browser/browser.xhtml", markup)
            )
            names = omni.chrome_names([jar])
            self.assertIn("nav-bar", names["ids"])
            self.assertIn("urlbar-input", names["ids"])
            self.assertIn("tabs-newtab-button", names["ids"])
            self.assertIn("real-id", names["ids"])
            self.assertNotIn("not-boundary", names["ids"])
            self.assertNotIn("fake-id", names["ids"])
            self.assertIn("chromeclass-toolbar", names["classes"])
            self.assertIn("urlbar-focused", names["classes"])
            self.assertIn("toolbarbutton-1", names["classes"])
            self.assertIn("real-cls", names["classes"])
            self.assertNotIn("fake-cls", names["classes"])
            self.assertIn("--toolbar-bgcolor", names["properties"])
            self.assertIn("--tab-selected-bg", names["properties"])
            self.assertNotIn("---triple", names["properties"])

            with mock.patch.object(omni, "pack_paths", return_value=[jar]):
                pack = omni.scan("/fake/firefox")
            self.assertIn("--toolbar-bgcolor", pack["declared"])
            self.assertIn("--tab-selected-bg", pack["consumed"])

            cache = {}
            self.assertEqual(
                omni.suggest_property("--toolbar-bgcolr", pack, _cache=cache),
                omni.suggest_property("--toolbar-bgcolr", pack),
            )
            self.assertEqual(
                omni.suggest_provided("--tab-selected-b", pack, _cache=cache),
                omni.suggest_provided("--tab-selected-b", pack),
            )

    def test_compare_byte_identical_fast_path_and_rgba_diff_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, head, out = root / "base", root / "head", root / "out"
            base.mkdir()
            head.mkdir()
            img = Image.new("RGB", (64, 32), (30, 40, 50))
            buf = io.BytesIO()
            img.save(buf, "PNG")
            raw = buf.getvalue()
            (base / "light-01-window.png").write_bytes(raw)
            (head / "light-01-window.png").write_bytes(raw)

            with mock.patch.object(compare, "diff_stats", side_effect=AssertionError("fast path bypassed")):
                status = compare.run(base, head, out, "local")
            self.assertEqual(status, 0)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertFalse(summary["any_change"])
            self.assertEqual(summary["views"][0]["changed_pixels"], 0)
            self.assertEqual(summary["views"][0]["total_pixels"], 64 * 32)
            self.assertTrue((out / "full" / "light-01-window.png").is_file())

        # Opaque RGBA images with differing RGB channels must NOT report 0 changed
        rgba_a = Image.new("RGBA", (8, 8), (0, 0, 0, 255))
        rgba_b = Image.new("RGBA", (8, 8), (255, 255, 255, 255))
        changed, total, _mask = compare.diff_stats(rgba_a, rgba_b)
        self.assertEqual((changed, total), (64, 64))
        self.assertEqual(compare._strong_changes(rgba_a, rgba_b), 64)

    def test_compare_group_changes_renders_distinct_representative_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, head, out = root / "base", root / "head", root / "out"
            base.mkdir()
            head.mkdir()
            # Two views with changes at disjoint locations and distinct colours
            b1 = Image.new("RGB", (120, 80), (20, 20, 20))
            h1 = b1.copy()
            h1.paste((255, 0, 0), (8, 8, 48, 36))
            b2 = Image.new("RGB", (120, 80), (20, 20, 20))
            h2 = b2.copy()
            h2.paste((0, 0, 255), (68, 40, 112, 72))
            b1.save(base / "light-01-window.png")
            h1.save(head / "light-01-window.png")
            b2.save(base / "dark-01-window.png")
            h2.save(head / "dark-01-window.png")

            rc = compare.run(base, head, out, "local")
            self.assertEqual(rc, 0)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(summary["changes"]), 2)
            img1 = (out / summary["changes"][0]["image"]).read_bytes()
            img2 = (out / summary["changes"][1]["image"]).read_bytes()
            self.assertNotEqual(img1, img2)

    def test_audit_extract_tokens_quoted_data_uri_does_not_swallow_closing_brace(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp)
            chrome = theme / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(
                '@-moz-document url("about:newtab") {\n'
                '.a {list-style-image: url("data:image/svg+xml,%3Csvg%3E%3Cpath transform=\'matrix(1 0)\' d=\'M0\'/%3E%3C/svg%3E")}\n'
                "}\n"
                "#renamed-thing { color: red }\n",
                encoding="utf-8",
            )
            tokens = audit.extract_tokens(theme)
            self.assertIn("#renamed-thing", tokens)
            self.assertFalse(tokens["#renamed-thing"][0]["scoped_out"])

    def test_audit_mark_duplicate_patches_handles_multiline_and_same_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp)
            chrome = theme / "chrome"
            chrome.mkdir()
            (chrome / "userChrome.css").write_text(
                "#old-id { color: red; }\n"
                "#old-id, #new-id { color: blue; }\n",
                encoding="utf-8",
            )
            result = {
                "findings": [
                    {"token": "#old-id", "confidence": "renamed", "replacement": "#new-id",
                     "uses": [{"file": "chrome/userChrome.css", "line": 1},
                              {"file": "chrome/userChrome.css", "line": 2}]},
                ]
            }
            audit._mark_duplicate_patches(result, theme)
            use_l1, use_l2 = result["findings"][0]["uses"]
            self.assertNotIn("patch_note", use_l1)
            self.assertIn("patch_note", use_l2)

    def test_checklist_walk_prunes_git_and_preserves_component_sort_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git" / "objects").mkdir(parents=True)
            (root / ".git" / "objects" / "user.js").write_text("user_pref('a', 1);", encoding="utf-8")
            (root / "node_modules" / "pkg").mkdir(parents=True)
            (root / "node_modules" / "pkg" / "user.js").write_text("user_pref('b', 1);", encoding="utf-8")
            (root / "chrome").mkdir()
            (root / "chrome" / "userChrome.css").write_text(":root {}", encoding="utf-8")
            (root / "JS").mkdir()
            (root / "JS" / "boot.uc.js").write_text("// js", encoding="utf-8")
            (root / "z.uc.js").write_text("// js", encoding="utf-8")
            seen = [rel for _path, rel in checklist._walk(root)]
            self.assertNotIn(".git/objects/user.js", seen)
            self.assertNotIn("node_modules/pkg/user.js", seen)
            items = checklist.build(root)
            js_items = [i for i in items if "uc.js" in i.get("evidence", "")]
            self.assertTrue(js_items)
            self.assertLess(
                js_items[0]["evidence"].index("JS/boot.uc.js"),
                js_items[0]["evidence"].index("z.uc.js"),
            )

    def test_support_stylesheet_handles_quoted_data_uri_parens_and_comments(self):
        css = (
            "/* #ignored-id { color: red; } */\n"
            ':root { --a: URL("data:image/svg+xml,matrix(1 0 0 1) \'q"); }\n'
            "#nav-bar.chromeclass-toolbar {\n"
            '  content: "#in-string";\n'
            "  color: var(--toolbar-bgcolor);\n"
            "}\n"
            "/* don't break */\n"
            ".tab-label { --my-var: 1; }\n"
            r".a\'b { color: red; } .e { color: blue; } .h\'i { color: green; }" + "\n"
        )
        selectors, props = support.stylesheet(css)
        self.assertEqual(selectors[":root"][0], 2)
        self.assertEqual(selectors["#nav-bar.chromeclass-toolbar"][0], 3)
        self.assertEqual(selectors[".tab-label"][0], 8)
        self.assertIn(".e", selectors)
        self.assertIn(r".a\'b", selectors)
        self.assertNotIn("#ignored-id", selectors)
        self.assertNotIn("#in-string", selectors)
        self.assertEqual(props["--my-var"], 8)

    def test_adopt_compare_reuses_local_tree_falls_back_for_symlinks_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chrome = root / "chrome"
            chrome.mkdir()
            (root / "secret.js").write_text("secret", encoding="utf-8")
            (chrome / "userChrome.css").write_text(":root { color: red; }\n", encoding="utf-8")
            linked_src = root / "linked"
            linked_src.mkdir()
            (linked_src / "part.css").write_text(".x { color: blue; }\n", encoding="utf-8")
            (chrome / "sub").symlink_to(linked_src)

            local_hashes = adopt.local_tree(chrome)
            part_sha = adopt.file_blob_sha(linked_src / "part.css")[0]
            tree = {
                "chrome/userChrome.css": local_hashes["userChrome.css"][0],
                "chrome/sub/part.css": part_sha,
                "chrome/../secret.js": adopt.file_blob_sha(root / "secret.js")[0],
            }
            res = adopt.compare(chrome, tree, local_hashes=local_hashes)
            self.assertEqual(res["matched"], 2)
            self.assertEqual(res["missing"], ["../secret.js"])
            self.assertEqual(res["extra"], [])
            self.assertEqual(res, adopt.compare(chrome, tree))

    def test_install_variant_destinations_null_byte_safe_and_moved_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chrome = root / "chrome"
            (chrome / "custom").mkdir(parents=True)
            (chrome / "userChrome.css").write_text(
                '@import "%00.css";\n@import "custom/compact.css";\n@import "../escape.css";\n',
                encoding="utf-8",
            )
            slots = install._variant_destinations(chrome)
            self.assertEqual(slots.get("compact.css"), install.variant_destination(chrome, "compact.css"))
            self.assertNotIn("escape.css", slots)

            profile = root / "profile"
            profile.mkdir()
            manifest = {"schema": 2, "files": [], "digests": {}}
            moved = {"modified": ["chrome/a.css"], "missing": [], "extra": [], "checked": 1}
            with mock.patch.object(install, "drift", side_effect=AssertionError("drift called")):
                self.assertEqual(install.local_changes(profile, manifest, moved=moved), ["chrome/a.css"])
                self.assertEqual(install.user_additions(profile, manifest, moved=moved), {"files": [], "skipped": []})

    def test_sheets_preparsed_decls_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.css"
            b = Path(tmp) / "b.css"
            a.write_text(":root { --bg: #112233; --fg: #ffffff; }", encoding="utf-8")
            b.write_text(":root { --bg: #aa2233; --fg: #000000; }", encoding="utf-8")
            decls = {a: sheets.read_declarations(a), b: sheets.read_declarations(b)}
            self.assertEqual(sheets.conflicts([a, b]), sheets.conflicts([a, b], _decls=decls))
            clashes = sheets.contested([a, b], _decls=decls)
            self.assertEqual(clashes, sheets.contested([a, b]))
            self.assertEqual(
                sheets.palettes([a, b]),
                sheets.palettes([a, b], _contested=clashes),
            )

    def test_catalogue_preload_css_reads_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp)
            (theme / "chrome").mkdir()
            (theme / "chrome" / "userChrome.css").write_text("#nav-bar { color: red; }\n", encoding="utf-8")
            files = catalogue._preload_css(theme)
            self.assertEqual(
                catalogue._references_in(files, "#nav-bar"),
                catalogue.css_references(theme, "#nav-bar"),
            )


class Phase3CapturePipelineTests(unittest.TestCase):
    def test_marionette_bytearray_recv_fragmented_utf8_and_multi_message(self):
        m = core.Marionette()
        msg1 = json.dumps({"marionetteProtocol": 3, "note": "café"}, ensure_ascii=False).encode("utf-8")
        msg2 = json.dumps([1, 1, None, {"value": "ok"}]).encode("utf-8")
        stream = (
            f"{len(msg1)}:".encode("ascii") + msg1
            + f"{len(msg2)}:".encode("ascii") + msg2
        )
        # Deliver 1 byte at a time so multi-byte UTF-8 ("é") is split across recv() calls.
        chunks = [stream[i:i + 1] for i in range(len(stream))]
        m.sock = mock.Mock()
        m.sock.recv.side_effect = chunks
        self.assertEqual(m._recv(), {"marionetteProtocol": 3, "note": "café"})
        self.assertEqual(m._recv(), [1, 1, None, {"value": "ok"}])
        self.assertEqual(len(m._buf), 0)

    def test_screen_difference_element_capture_clipping_and_fallbacks(self):
        bar = Image.new("RGB", (200, 40), "navy")
        buf = io.BytesIO()
        bar.save(buf, "PNG")
        full = Image.new("RGB", (200, 100), "white")
        full.paste("navy", (0, 10, 200, 50))
        full_buf = io.BytesIO()
        full.save(full_buf, "PNG")

        # 1) Normal in-viewport navbar uses element screenshot
        m = mock.Mock()
        m.script.return_value = {
            "x": 100, "y": 50, "dpr": 1, "scale": 1,
            "navbar": [0, 10, 200, 40], "viewport": [1280, 900],
            "element": {"element-6066-11e4-a52e-4f735466cecf": "nav-uuid"},
        }
        with mock.patch.object(core, "_screen_grab", return_value=bar), \
                mock.patch.object(core, "_capture_png", return_value=buf.getvalue()) as cap:
            self.assertEqual(core._screen_difference(m), 0.0)
        cap.assert_called_once_with(m, attempts=1, element="nav-uuid")

        # 2) Hidden #nav-bar (0x0) must not call element screenshot or raise MarionetteError
        m.script.return_value = {
            "x": 100, "y": 50, "dpr": 1, "scale": 1,
            "navbar": [0, 10, 0, 0], "viewport": [1280, 900],
            "element": {"element-6066-11e4-a52e-4f735466cecf": "nav-uuid"},
        }
        with mock.patch.object(core, "_screen_grab", return_value=Image.new("RGB", (1, 1), "navy")), \
                mock.patch.object(core, "_capture_png", return_value=full_buf.getvalue()) as cap:
            self.assertEqual(core._screen_capture_problem(m), capture.SCREEN_NOT_SEEN)
        cap.assert_called_once_with(m)

        # 3) Clipped navbar (y < 0) falls back to full-window crop
        m.script.return_value = {
            "x": 100, "y": 50, "dpr": 1, "scale": 1,
            "navbar": [0, -10, 200, 40], "viewport": [1280, 900],
            "element": {"element-6066-11e4-a52e-4f735466cecf": "nav-uuid"},
        }
        with mock.patch.object(core, "_screen_grab", return_value=bar), \
                mock.patch.object(core, "_capture_png", return_value=full_buf.getvalue()) as cap:
            core._screen_difference(m)
        cap.assert_called_once_with(m)

        # 4) MarionetteError on element capture falls back cleanly to full window
        m.script.return_value = {
            "x": 100, "y": 50, "dpr": 1, "scale": 1,
            "navbar": [0, 10, 200, 40], "viewport": [1280, 900],
            "element": {"element-6066-11e4-a52e-4f735466cecf": "nav-uuid"},
        }
        def cap_side_effect(mock_m, attempts=4, delay=1.5, element=None):
            if element is not None:
                raise core.MarionetteError("Unable to capture screenshot")
            return full_buf.getvalue()

        with mock.patch.object(core, "_screen_grab", return_value=bar), \
                mock.patch.object(core, "_capture_png", side_effect=cap_side_effect):
            self.assertEqual(core._screen_difference(m), 0.0)

    def test_capture_views_preserves_unselected_pngs_and_rejects_concurrent_same_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shots"
            out.mkdir()
            other = out / "dark-01-window.png"
            other.write_bytes(b"existing-dark")
            (out / capture.LAYOUT).write_text(json.dumps({"dark-01-window": {"width": 1, "height": 1, "boxes": []}}), encoding="utf-8")

            session = mock.MagicMock()
            session.info.return_value = {
                "version": "162.0", "os": "Darwin", "dpr": 2,
                "outer": [1280, 480], "legacyStylesheets": True,
            }
            session.m.script.side_effect = lambda script, args=None: (
                {"width": 1280, "height": 480, "boxes": [["Toolbars", 0, 0, 1280, 40]]}
                if script == core.LAYOUT_STATE else True
            )

            png = _random_png()
            with mock.patch.object(core, "_capture_png", return_value=png), \
                    mock.patch.object(core.time, "sleep"):
                core.capture_views(session, out, views="light-01-window")

            session.capture_session.assert_not_called()
            self.assertTrue((out / "light-01-window.png").is_file())
            # Unselected view and its layout entry are preserved
            self.assertEqual(other.read_bytes(), b"existing-dark")
            layout_data = json.loads((out / capture.LAYOUT).read_text(encoding="utf-8"))
            self.assertEqual(set(layout_data.keys()), {"dark-01-window", "light-01-window"})

            # Second concurrent capture into the same outdir is rejected immediately
            with core._LAYOUT_LOCK:
                core._LAYOUT_BUFFERS[out.resolve()] = {}
            try:
                with self.assertRaisesRegex(RuntimeError, "another capture is already writing"):
                    core.capture_views(session, out, views="light-01-window")
            finally:
                with core._LAYOUT_LOCK:
                    core._LAYOUT_BUFFERS.pop(out.resolve(), None)

            # A failed filtered re-capture must evict its stale layout entry while keeping others
            with mock.patch.object(core, "_capture_views", side_effect=RuntimeError("boom")):
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    core.capture_views(session, out, views="light-01-window")
            layout_after = json.loads((out / capture.LAYOUT).read_text(encoding="utf-8"))
            self.assertEqual(list(layout_after.keys()), ["dark-01-window"])
            self.assertNotIn(out.resolve(), core._LAYOUT_BUFFERS)

            # Evicting the ONLY layout entry on a failed filtered run removes layout.json
            with mock.patch.object(core, "_capture_views", side_effect=RuntimeError("boom")):
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    core.capture_views(session, out, views="dark-01-window")
            self.assertFalse((out / capture.LAYOUT).exists())

            # Filtered re-run merges compatible prior capture-coverage.json (preserving unsupported)
            prior_cov = {
                "format": 1, "fxcss": core.__import__("fxcss").__version__ if hasattr(core, "__import__") else __import__("fxcss").__version__,
                "browser": session.info.return_value,
                "views": {
                    "light-01-window": {"status": "captured"},
                    "dark-01-window": {"status": "captured"},
                    "light-04-dialog": {"status": "unsupported", "reason": "no in-window modal prompts"},
                },
            }
            (out / "dark-01-window.png").write_bytes(png)
            (out / capture.REPORT).write_text(json.dumps(prior_cov), encoding="utf-8")
            with mock.patch.object(core, "_capture_png", return_value=png), \
                    mock.patch.object(core.time, "sleep"):
                core.capture_views(session, out, views="light-01-window")
            merged_cov = json.loads((out / capture.REPORT).read_text(encoding="utf-8"))
            self.assertEqual(merged_cov["views"]["light-01-window"]["status"], "captured")
            self.assertEqual(merged_cov["views"]["dark-01-window"]["status"], "captured")
            self.assertEqual(merged_cov["views"]["light-04-dialog"],
                             {"status": "unsupported", "reason": "no in-window modal prompts"})

            # An OSError while flushing layout.json must not skip write_coverage()
            real_write_text = Path.write_text

            def fail_layout_write(self_p, *args, **kwargs):
                if self_p.name == capture.LAYOUT:
                    raise OSError("disk full")
                return real_write_text(self_p, *args, **kwargs)

            with mock.patch.object(core, "_capture_png", return_value=png), \
                    mock.patch.object(core.time, "sleep"), \
                    mock.patch.object(Path, "write_text", fail_layout_write):
                core.capture_views(session, out, views="light-01-window")
            self.assertTrue((out / capture.REPORT).is_file())
            self.assertNotIn(out.resolve(), core._LAYOUT_BUFFERS)

    def test_capture_views_filtered_state_matches_full_run_for_dependent_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = _random_png()

            def simulate(views_arg):
                out = Path(tmp) / ("full" if views_arg is None else f"f-{views_arg}")
                state = {"dark": False, "tab": 1, "urlbar_cleared": False,
                         "audio_tab": False, "audio_attr": None,
                         "containers": False, "many_tabs": False, "density": 0}
                snapshots = {}

                session = mock.MagicMock()
                session.urls = {"audio.html": "file:///audio.html", "docs.html": "file:///docs.html"}
                session.info.return_value = {
                    "version": "162.0", "os": "Darwin", "dpr": 2,
                    "outer": [1280, 480], "legacyStylesheets": True,
                }
                session.set_dark.side_effect = lambda d: state.__setitem__("dark", bool(d))

                def run_script(script, args=None):
                    if script == core.FOCUS_URLBAR:
                        state["urlbar_cleared"] = False
                    elif script == core.BLUR_URLBAR:
                        state["urlbar_cleared"] = True
                    elif script == core.SELECT_TAB:
                        if state["tab"] != args[0]:
                            state["tab"] = args[0]
                            state["urlbar_cleared"] = False
                    elif script == core.OPEN_AUDIO_TAB:
                        state["audio_tab"] = True
                        state["tab"] = 3
                        state["urlbar_cleared"] = False
                    elif script == core.SET_AUDIO_STATE:
                        state["audio_attr"] = args[0]
                    elif script == core.AUDIO_STATE:
                        return {"playing": True, "muted": bool(state["audio_attr"])}
                    elif script == core.CONTAINER_TABS:
                        state["containers"] = True
                    elif script == core.MANY_TABS:
                        state["many_tabs"] = True
                    elif script == core.SET_DENSITY:
                        state["density"] = args[0]
                    elif script == core.LAYOUT_STATE:
                        return {"width": 1280, "height": 480, "boxes": []}
                    return True

                session.m.script.side_effect = run_script

                def fake_shot(m, outdir, name, **kwargs):
                    snapshots[name] = dict(state)
                    (outdir / f"{name}.png").write_bytes(png)
                    return True

                def fake_dialog(sess, outdir, name):
                    snapshots[name] = dict(state)
                    (outdir / f"{name}.png").write_bytes(png)
                    return None

                def fake_private(sess, outdir, cov):
                    snapshots["extra-08-private"] = dict(state)
                    (outdir / "extra-08-private.png").write_bytes(png)

                def fake_isolated(extra_prefs=None):
                    child = mock.MagicMock()
                    child.__enter__.return_value = child
                    child.m.script.side_effect = lambda s, a=None: (
                        "rtl" if s == core.GET_DIRECTION else
                        {"orient": "vertical", "parent": "vertical-tabs", "width": 220}
                        if s == core.VERTICAL_TABS_STATE else
                        {"applied": True} if s == core.APPLY_TOOLBAR else True
                    )
                    return child

                session.capture_session.side_effect = fake_isolated
                with mock.patch.object(core, "_shot", side_effect=fake_shot), \
                        mock.patch.object(core, "_dialog_shot", side_effect=fake_dialog), \
                        mock.patch.object(core, "_capture_private_view", side_effect=fake_private), \
                        mock.patch.object(core, "_open_sidebar_panel", return_value=True), \
                        mock.patch.object(core, "_capture_surface_views",
                                          side_effect=lambda s, o, md, c: [
                                              (o / f"{m}-{k}.png").write_bytes(png)
                                              for m in md for k in ("05-toolbar-hover", "06-search-engine",
                                                                    "07-search-menu", "08-app-menu",
                                                                    "09-extensions-panel", "10-account-panel",
                                                                    "11-settings", "14-addons")
                                              if core._want(c, f"{m}-{k}")
                                          ]), \
                        mock.patch.object(core, "_capture_unfocused_views",
                                          side_effect=lambda s, o, md, c: [
                                              (o / f"{m}-12-unfocused.png").write_bytes(png)
                                              for m in md if core._want(c, f"{m}-12-unfocused")
                                          ]), \
                        mock.patch.object(core, "_capture_urlbar_results_views",
                                          side_effect=lambda s, o, md, c: [
                                              (o / f"{m}-13-urlbar-results.png").write_bytes(png)
                                              for m in md if core._want(c, f"{m}-13-urlbar-results")
                                          ]), \
                        mock.patch.object(core.time, "sleep"):
                    core.capture_views(session, out, views=views_arg)
                return snapshots

            full_states = simulate(None)
            for view_name in (
                "light-01-window", "light-02-urlbar", "light-03-findbar", "light-04-dialog",
                "dark-01-window", "dark-02-urlbar", "dark-03-findbar", "dark-04-dialog",
                "extra-04-audio", "extra-05-muted", "extra-06-containers",
                "extra-07-many-tabs", "extra-09-compact", "extra-10-sidebar-bookmarks",
                "extra-11-sidebar-history", "extra-13-customize",
                "extra-16-sidebar-bookmarks-dark", "extra-17-sidebar-history-dark",
                "extra-18-customize-dark",
            ):
                with self.subTest(view=view_name):
                    filtered_states = simulate(view_name)
                    self.assertEqual(filtered_states[view_name], full_states[view_name])

    def test_capture_views_isolated_view_skips_main_setup_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shots"
            session = mock.MagicMock()
            session.info.return_value = {
                "version": "162.0", "os": "Darwin", "dpr": 2,
                "outer": [1280, 480], "legacyStylesheets": True,
            }
            vt_session = mock.MagicMock()
            vt_session.__enter__.return_value = vt_session
            vt_session.m.script.side_effect = lambda script, args=None: (
                {"orient": "vertical", "parent": "vertical-tabs", "width": 220}
                if script == core.VERTICAL_TABS_STATE else
                {"width": 1280, "height": 480, "boxes": [["Tabs", 0, 0, 220, 480]]}
                if script == core.LAYOUT_STATE else True
            )
            session.capture_session.return_value = vt_session

            png = _random_png()
            with mock.patch.object(core, "_capture_png", return_value=png), \
                    mock.patch.object(core.time, "sleep"):
                core.capture_views(session, out, views="extra-14-vertical-tabs")

            session.setup_window.assert_not_called()
            vt_session.setup_window.assert_called_once()
            self.assertTrue((out / "extra-14-vertical-tabs.png").is_file())
            cov = json.loads((out / capture.REPORT).read_text(encoding="utf-8"))
            self.assertEqual(list(cov["views"].keys()), ["extra-14-vertical-tabs"])

    def test_cmd_shot_rejects_unmatched_views_before_launching_firefox(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "theme"
            (theme / "chrome").mkdir(parents=True)
            (theme / "chrome" / "userChrome.css").write_text(":root {}", encoding="utf-8")
            with mock.patch.object(cli, "choose_firefox", side_effect=AssertionError("should not run")):
                stderr = io.StringIO()
                with mock.patch("sys.stderr", stderr):
                    code = cli.main(["shot", "--theme", str(theme), "--out", str(Path(tmp) / "out"),
                                     "--views", "does-not-exist"])
            self.assertEqual(code, 2)
            self.assertIn("no view matches", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
