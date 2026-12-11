#!/usr/bin/env python3
"""Build Firefox CSS updates datasets from official Mozilla release archives.

Streams Linux release tarballs from archive.mozilla.org, reads only their
omni.ja and browser/omni.ja archives (never launching Firefox), extracts CSS
classes, IDs, and custom properties grouped by scope (browser chrome,
in-content pages, DevTools), and diffs each major Firefox release since the
current ESR plus upcoming Beta.

Writes two artefacts:
  1. public/firefox-updates/data-<sha256[:16]>.json — full minified dataset
     served as an immutable static asset for search, older releases, and the
     in-browser CSS checker.
  2. content/firefox-updates.json — compact server-side payload containing
     release summaries, teaser highlights, the hashed data URL, and the
     initial release diffs so SSR stays fast and small.
"""

from __future__ import annotations

import argparse
import difflib
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zlib
from collections import Counter
from pathlib import Path

USER_AGENT = "fxcss-website/1.0 (+https://fxcss.com/cssupdate)"
ARCHIVE = "https://archive.mozilla.org/pub/firefox/"
PRODUCT_DETAILS = "https://product-details.mozilla.org/1.0/"
OMNI_MEMBERS = ("firefox/omni.ja", "firefox/browser/omni.ja")
MAX_OMNI_BYTES = 200 * 1024 * 1024
INDEX_FORMAT = 4

VERSION_RE = re.compile(r"^([1-9]\d{0,2})\.\d+(?:\.\d+)?(?:a\d+|b\d+|esr)?$")
# Single-pass CSS lexical stripper: comments, quoted strings, and unquoted url(...).
# Matching comments and strings together prevents `content: "/*"` or `)` inside
# data-URI strings from swallowing subsequent rules.
CSS_MASK = re.compile(
    r'/\*[\s\S]*?\*/|url\(\s*(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[^)]*)\s*\)|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
    re.I,
)
CSS_ATTR = re.compile(r"\[[^\]]*\]")
# Inside selector preludes (outside declaration blocks), compound selectors like
# `toolbarbutton.tab-close-button` and `.tabbrowser-tab.selected#active` are common.
# Only reject digits directly before `.` (e.g. `0.5` if ever seen) and require a
# valid CSS identifier start.
SELECTOR_NAME = re.compile(r"(?<!\d)([#.])([A-Za-z_][\w-]*)")
ATTR_ID_SELECTOR = re.compile(r"""\[\s*id\s*=\s*["']?([A-Za-z_][\w-]*)["']?\s*\]""")
PROPERTY_NAME = re.compile(r"(?<![\w-])(--[A-Za-z_][\w-]*[A-Za-z0-9])(?![\w-])")
JS_STYLE_PROP = re.compile(
    r"""(?:setProperty|getPropertyValue|removeProperty)\(\s*["'`](--[A-Za-z_][\w-]*[A-Za-z0-9])["'`]"""
)
ID_ATTR = re.compile(r'(?<![\w-])id="([A-Za-z_][\w-]*)"')
CLASS_ATTR = re.compile(r'(?<![\w-])class="([^"]+)"')
JS_ID = re.compile(r"""getElementById\(\s*["'`]([A-Za-z_][\w-]*)["'`]""")
JS_CLASS_CALL = re.compile(
    r"""classList\.(?:add|remove|toggle|contains|replace)\(([^)]*)\)"""
)
JS_SET_ATTR = re.compile(
    r"""setAttribute\(\s*["'](id|class)["']\s*,\s*["'`]([^"'`]*)["'`]"""
)
JS_ASSIGN = re.compile(r"""\.(id|className)\s*=\s*["'`]([^"'`]*)["'`]""")
JS_STRING = re.compile(r"""(["'`])((?:\\.|(?!\1)[^\\\n])*)\1""")
NAME_RE = re.compile(r"^[A-Za-z_][\w-]*$")
HEX_COLOR_RE = re.compile(r"^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

MARKUP_SUFFIXES = (".xhtml", ".html", ".xml", ".inc")
SCRIPT_SUFFIXES = (".js", ".mjs", ".jsm")
TEXT_SUFFIXES = (".css",) + MARKUP_SUFFIXES + SCRIPT_SUFFIXES

SCOPES = ("chrome", "in-content", "devtools")
KINDS = ("class", "id", "property")

# Explicit browser-chrome windows/panels that would otherwise match an in-content
# substring (e.g. `aboutDialog.xhtml`, `protectionsPanel`, Picture-in-Picture).
CHROME_OVERRIDE_MARKERS = (
    "aboutdialog",
    "protectionspanel",
    "pictureinpicture/player",
    "pictureinpicture/content/player",
)

IN_CONTENT_MARKERS = (
    "activity-stream",
    "newtab",
    "/preferences/",
    "/in-content/",
    "aboutaddons",
    "aboutlogins",
    "aboutwelcome",
    "asrouter",
    "pocket",
    "/protections/",
    "protections.",
    "firefoxview",
    "certerror",
    "neterror",
    "blockedsite",
    "error-pages",
    "aboutsupport",
    "aboutconfig",
    "aboutprofiles",
    "aboutmemory",
    "aboutnetworking",
    "aboutprocesses",
    "abouttelemetry",
    "abouturlclassifier",
    "aboutwebrtc",
    "aboutglean",
    "aboutlogging",
    "aboutwebauthn",
    "aboutcompat",
    "videocontrols",
    "texttracks",
    "media/toplevel",
    "piptoggle",
    "xmlprettyprint",
    "datetimebox",
)

# Minimum sanity thresholds per Firefox Linux build so a broken archive or
# packaging change fails loudly instead of publishing mass false removals.
MIN_CHROME_CLASSES = 500
MIN_CHROME_IDS = 300
MIN_CHROME_PROPERTIES = 300
REQUIRED_CHROME_ANCHORS = ("TabsToolbar", "nav-bar", "urlbar")


def major_of(version: str) -> int:
    match = VERSION_RE.match(str(version or "").strip())
    if not match:
        raise ValueError(f"Unrecognised Firefox version: {version!r}")
    return int(match.group(1))


def fetch_json(url: str, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def archive_urls(version: str) -> list[str]:
    if not VERSION_RE.match(version):
        raise ValueError(f"Invalid Firefox version: {version!r}")
    stem = f"releases/{version}/linux-x86_64/en-US/firefox-{version}.tar"
    return [f"{ARCHIVE}{stem}.{ext}" for ext in ("xz", "bz2")]


def read_entries(path: Path):
    """Yield (entry_name, content_bytes) by walking ZIP local file headers.

    Validates header bounds and decompression strictly so a truncated or
    changed archive format fails loudly instead of silently dropping entries.
    """
    data = path.read_bytes()
    size = len(data)
    pos = 0
    found = 0
    while True:
        pos = data.find(b"PK\x03\x04", pos)
        if pos < 0:
            break
        if pos + 30 > size:
            raise RuntimeError(f"{path.name}: truncated ZIP local file header at {pos}")
        (_, _, flags, method, _, _, _, csize, usize, nlen, elen) = struct.unpack_from(
            "<IHHHHHIIIHH", data, pos
        )
        # Skip central directory / false magic hits if name length is impossible
        start = pos + 30 + nlen + elen
        end = start + csize
        if end > size:
            raise RuntimeError(f"{path.name}: entry extends past archive end at {pos}")
        name = data[pos + 30 : pos + 30 + nlen].decode("utf-8", "replace")
        raw = data[start:end]
        if method == 0:
            content = raw
        elif method == 8:
            decomp = zlib.decompressobj(-15)
            content = decomp.decompress(raw) + decomp.flush()
            if not decomp.eof:
                raise RuntimeError(f"{path.name}: truncated deflate stream for {name}")
            if usize and len(content) != usize and not (flags & 0x08):
                raise RuntimeError(
                    f"{path.name}: size mismatch for {name} ({len(content)} != {usize})"
                )
        else:
            raise RuntimeError(f"{path.name}: unsupported ZIP compression method {method} for {name}")
        found += 1
        yield name, content
        # `start` is strictly > `pos` (at least +30), so even for 0-byte entries
        # `pos = end` advances past this header without skipping the next byte.
        pos = end
    if found == 0:
        raise RuntimeError(f"{path.name}: no ZIP local file entries found")


def css_selectors(text: str):
    """Yield selector preludes from CSS while skipping comments, strings, urls, and declarations."""
    cleaned = CSS_MASK.sub(" ", text)
    buf: list[str] = []
    for ch in cleaned:
        if ch == "{":
            prelude = "".join(buf).strip()
            buf = []
            if ";" in prelude:
                prelude = prelude.rsplit(";", 1)[-1].strip()
            if prelude and not prelude.startswith("@"):
                yield prelude
        elif ch == "}":
            buf = []
        else:
            buf.append(ch)


def classify_scope(entry: str) -> str | None:
    if entry.startswith("chrome/devtools/"):
        return "devtools"
    if entry.startswith(
        (
            "chrome/pdfjs/",
            "chrome/browser/builtin-addons/",
            "chrome/remote/",
            "modules/",
            "moz-src/",
        )
    ):
        return None
    low = entry.lower()
    if any(marker in low for marker in CHROME_OVERRIDE_MARKERS):
        return "chrome"
    if any(marker in low for marker in IN_CONTENT_MARKERS):
        return "in-content"
    if entry.startswith(
        (
            "chrome/browser/skin/",
            "chrome/toolkit/skin/",
            "chrome/browser/content/browser/",
            "chrome/toolkit/content/global/",
        )
    ):
        if "/about" in low:
            return "in-content"
        return "chrome"
    return None


def classify_area(entry: str, scope: str) -> str:
    low = entry.lower()
    base = low.rsplit("/", 1)[-1]
    if scope == "devtools":
        return "DevTools"
    if scope == "in-content":
        if "preferences" in low:
            return "Settings"
        if "firefoxview" in low or "opentabs" in low:
            return "Firefox View"
        if any(k in low for k in ("activity-stream", "newtab", "aboutwelcome", "asrouter")):
            return "New tab & onboarding"
        if "aboutaddons" in low:
            return "Add-ons"
        if any(k in low for k in ("videocontrols", "texttracks", "piptoggle")):
            return "Media controls"
        if "error" in low or "blockedsite" in low:
            return "Error pages"
        return "In-content pages"

    # Browser UI (chrome) — check specific areas before broad ones (`aitab` before `tab`).
    if any(k in low for k in ("sidebar", "/genai", "/aitab", "aitab-", "/ai-", "smartwindow", "chat")):
        return "Sidebar & AI"
    if any(k in low for k in ("tabbrowser", "/tabs", "tab-", "tabstrip", "vertical-tabs", "tabgroup", "tab.tokens")):
        return "Tabs"
    if any(k in low for k in ("urlbar", "searchbar", "smartbar", "identity", "autocomplete", "unifiedsearch")):
        return "Address bar"
    if "download" in low:
        return "Downloads"
    if any(
        k in low
        for k in (
            "panel",
            "menu",
            "popup",
            "notification",
            "appmenu",
            "protectionspanel",
            "ipprotection",
            "unified-extensions",
        )
    ):
        return "Panels & menus"
    if any(k in low for k in ("bookmark", "places", "library", "history")):
        return "Bookmarks & library"
    if any(
        k in low
        for k in (
            "toolbar",
            "browser.css",
            "browser-shared",
            "browser.xhtml",
            "navigator",
            "titlebar",
            "compacttheme",
            "customizableui",
            "pictureinpicture",
        )
    ) or base == "aboutdialog.xhtml":
        return "Toolbars & window"
    if any(k in low for k in ("findbar", "statuspanel", "content-area", "splitview")):
        return "Browser chrome"
    if entry.startswith("chrome/toolkit/"):
        return "Toolkit widgets"
    return "Browser chrome"


def valid_ident(token: str, kind: str) -> bool:
    if len(token) < 2 or len(token) > 80:
        return False
    if token.endswith("-"):
        return False
    if kind == "property":
        return token.startswith("--") and len(token) >= 4
    if not NAME_RE.match(token):
        return False
    if kind == "id" and HEX_COLOR_RE.match(token):
        return False
    return True


def file_priority(entry: str) -> tuple[int, int, str]:
    """Prefer browser stylesheets and markup over toolkit/scripts for stable area labels."""
    if entry.endswith(".css"):
        suffix_rank = 0
    elif entry.endswith(MARKUP_SUFFIXES):
        suffix_rank = 1
    else:
        suffix_rank = 2
    # Prefer core browser chrome files over auxiliary components
    origin_rank = 0 if entry.startswith("chrome/browser/") else 1
    return (suffix_rank, origin_rank, entry)


def extract_index(omni_paths: list[Path]) -> dict:
    buckets: dict[str, dict[str, dict[str, str]]] = {
        scope: {kind: {} for kind in KINDS} for scope in SCOPES
    }

    def record(scope: str, kind: str, name: str, entry: str):
        if not valid_ident(name, kind):
            return
        table = buckets[scope][kind]
        prev = table.get(name)
        if prev is None or file_priority(entry) < file_priority(prev):
            table[name] = entry

    for pack in omni_paths:
        for entry, content in read_entries(pack):
            if not entry.endswith(TEXT_SUFFIXES):
                continue
            scope = classify_scope(entry)
            if scope is None:
                continue
            text = content.decode("utf-8", "replace")
            if entry.endswith(".css"):
                for prop in PROPERTY_NAME.findall(text):
                    record(scope, "property", prop, entry)
                for sel in css_selectors(text):
                    for attr_id in ATTR_ID_SELECTOR.findall(sel):
                        record(scope, "id", attr_id, entry)
                    sel_clean = CSS_ATTR.sub(" ", sel)
                    for sigil, val in SELECTOR_NAME.findall(sel_clean):
                        record(scope, "class" if sigil == "." else "id", val, entry)
            elif entry.endswith(SCRIPT_SUFFIXES):
                # In scripts, only treat `--foo` passed to CSSOM style methods as CSS custom properties
                # so CLI flags like `--setpref` or `--embed-file` are never misread.
                for prop in JS_STYLE_PROP.findall(text):
                    record(scope, "property", prop, entry)
                for val in JS_ID.findall(text):
                    record(scope, "id", val, entry)
                for args in JS_CLASS_CALL.findall(text):
                    for _, val in JS_STRING.findall(args):
                        for tok in val.split():
                            record(scope, "class", tok, entry)
                for attr_kind, val in JS_SET_ATTR.findall(text) + JS_ASSIGN.findall(text):
                    target = "id" if attr_kind == "id" else "class"
                    for tok in val.split():
                        record(scope, target, tok, entry)
            else:
                for prop in PROPERTY_NAME.findall(text):
                    record(scope, "property", prop, entry)
                for val in ID_ATTR.findall(text):
                    record(scope, "id", val, entry)
                for val in CLASS_ATTR.findall(text):
                    for tok in val.split():
                        record(scope, "class", tok, entry)

    validate_index(buckets)
    return {"format": INDEX_FORMAT, "scopes": buckets}


def validate_index(buckets: dict[str, dict[str, dict[str, str]]]) -> None:
    chrome = buckets["chrome"]
    if (
        len(chrome["class"]) < MIN_CHROME_CLASSES
        or len(chrome["id"]) < MIN_CHROME_IDS
        or len(chrome["property"]) < MIN_CHROME_PROPERTIES
    ):
        raise RuntimeError(
            "Sanity check failed: extracted chrome index is unexpectedly small "
            f"(classes={len(chrome['class'])}, ids={len(chrome['id'])}, properties={len(chrome['property'])})"
        )
    missing_anchors = [a for a in REQUIRED_CHROME_ANCHORS if a not in chrome["id"]]
    if missing_anchors:
        raise RuntimeError(
            f"Sanity check failed: missing core Firefox chrome anchors {missing_anchors}"
        )


def download_and_index(version: str) -> dict | None:
    """Download both omni.ja archives for `version` and index them.

    Returns None only when archive.mozilla.org returns 404 for every format.
    """
    with tempfile.TemporaryDirectory(prefix=f"fxcss-ff-{version}-") as work:
        for url in archive_urls(version):
            found: dict[str, Path] = {}
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=180) as resp, tarfile.open(
                    fileobj=resp, mode="r|*"
                ) as tar:
                    for member in tar:
                        if not (member.isfile() and member.name in OMNI_MEMBERS):
                            continue
                        if member.size > MAX_OMNI_BYTES:
                            raise RuntimeError(f"{member.name} in {version} exceeds size cap")
                        dest = Path(work) / member.name.replace("/", "-")
                        src = tar.extractfile(member)
                        if src is None:
                            raise RuntimeError(f"Could not extract {member.name} in {version}")
                        with src, dest.open("wb") as out:
                            shutil.copyfileobj(src, out)
                        found[member.name] = dest
                        if len(found) == len(OMNI_MEMBERS):
                            break
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    continue
                raise RuntimeError(
                    f"archive.mozilla.org returned HTTP {exc.code} for Firefox {version}"
                ) from exc
            if len(found) != len(OMNI_MEMBERS):
                missing = sorted(set(OMNI_MEMBERS) - set(found))
                raise RuntimeError(
                    f"Incomplete Firefox {version} archive: missing {missing}"
                )
            return extract_index([found[m] for m in OMNI_MEMBERS])
    return None


def load_or_fetch_index(version: str, cache_dir: Path, *, allow_missing: bool = False) -> dict | None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"linux-{version}-v{INDEX_FORMAT}.json.gz"
    if cache_path.is_file():
        with gzip.open(cache_path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("format") == INDEX_FORMAT:
            validate_index(data["scopes"])
            return data
    print(f"  downloading Firefox {version}…", file=sys.stderr, flush=True)
    data = download_and_index(version)
    if data is None:
        if allow_missing:
            return None
        raise RuntimeError(f"Could not find Linux archive for Firefox {version}")
    tmp = cache_path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    tmp.replace(cache_path)
    return data


def _words(prop_name: str) -> list[str]:
    return prop_name.lstrip("-").split("-")


def _is_reworded_property(old: str, new: str) -> bool:
    w_old, w_new = _words(old), _words(new)
    if old == new or not w_old or not w_new or w_old[0] != w_new[0]:
        return False
    c_old, c_new = Counter(w_old), Counter(w_new)
    return not (c_old - c_new) and sum((c_new - c_old).values()) <= 1


def _is_near_miss_property(old: str, new: str) -> bool:
    shorter, longer = sorted((old, new), key=len)
    if longer.startswith(shorter) and len(longer) - len(shorter) <= 8:
        return True
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    matched = sum(b.size for b in matcher.get_matching_blocks())
    return (len(old) - matched) + (len(new) - matched) <= 3


def _edit_distance(a: str, b: str) -> int:
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return (len(a) - matched) + (len(b) - matched)


def _selector_rename_score(old: str, new: str, old_file: str, new_file: str) -> tuple[float, str] | None:
    if old == new:
        return None
    if old.lower() == new.lower():
        return (1.2, "exact")
    if re.fullmatch(re.escape(old) + r"[-_]?(?:v?\d+)", new):
        return (1.0, "exact")
    if re.fullmatch(re.escape(new) + r"[-_]?(?:v?\d+)", old):
        return (0.98, "exact")
    if len(old) < 6 or len(new) < 6:
        return None
    ratio = difflib.SequenceMatcher(None, old, new, autojunk=False).ratio()
    dist = _edit_distance(old, new)
    same_file = old_file.rsplit("/", 1)[-1] == new_file.rsplit("/", 1)[-1]
    if same_file and ratio >= 0.84 and dist <= 6:
        return (ratio, "likely")
    if ratio >= 0.90 and dist <= 4:
        return (ratio - 0.05, "likely")
    return None


def short_file(entry: str) -> str:
    return entry.rsplit("/", 1)[-1]


def diff_scope(
    prev_all_scopes: dict[str, dict],
    curr_all_scopes: dict[str, dict],
    scope: str,
) -> dict:
    prev_scope = prev_all_scopes[scope]
    curr_scope = curr_all_scopes[scope]

    removed_by_kind: dict[str, dict[str, str]] = {}
    added_by_kind: dict[str, dict[str, str]] = {}
    for kind in KINDS:
        prev_map = prev_scope[kind]
        curr_map = curr_scope[kind]
        removed_by_kind[kind] = {k: prev_map[k] for k in prev_map if k not in curr_map}
        added_by_kind[kind] = {k: curr_map[k] for k in curr_map if k not in prev_map}

    renames: list[dict] = []
    used_removed: dict[str, set[str]] = {k: set() for k in KINDS}
    used_added: dict[str, set[str]] = {k: set() for k in KINDS}

    # 1. Kind switches (#foo -> .foo or .foo -> #foo): ONLY when the target was
    # genuinely added in this release (never pairing with a pre-existing unrelated name).
    for old_kind, new_kind in (("id", "class"), ("class", "id")):
        for name in sorted(removed_by_kind[old_kind]):
            if name in added_by_kind[new_kind]:
                old_entry = removed_by_kind[old_kind][name]
                new_entry = added_by_kind[new_kind][name]
                same_file = short_file(old_entry) == short_file(new_entry)
                renames.append(
                    {
                        "fromKind": old_kind,
                        "toKind": new_kind,
                        "from": name,
                        "to": name,
                        "confidence": "exact" if same_file else "likely",
                        "area": classify_area(new_entry, scope),
                        "file": short_file(new_entry),
                    }
                )
                used_removed[old_kind].add(name)
                used_added[new_kind].add(name)

    # 2. Same-kind renames for classes and IDs
    for kind in ("class", "id"):
        candidates: list[tuple[float, str, str, str, str]] = []
        rem_names = sorted(k for k in removed_by_kind[kind] if k not in used_removed[kind])
        add_names = sorted(k for k in added_by_kind[kind] if k not in used_added[kind])
        if rem_names and add_names:
            for old in rem_names:
                old_entry = removed_by_kind[kind][old]
                close = difflib.get_close_matches(old, add_names, n=5, cutoff=0.78)
                for new in close:
                    new_entry = added_by_kind[kind][new]
                    scored = _selector_rename_score(old, new, old_entry, new_entry)
                    if scored is not None:
                        score, conf = scored
                        candidates.append((score, old, new, conf, new_entry))
            candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
            for _score, old, new, conf, new_entry in candidates:
                if old in used_removed[kind] or new in used_added[kind]:
                    continue
                used_removed[kind].add(old)
                used_added[kind].add(new)
                renames.append(
                    {
                        "fromKind": kind,
                        "toKind": kind,
                        "from": old,
                        "to": new,
                        "confidence": conf,
                        "area": classify_area(new_entry, scope),
                        "file": short_file(new_entry),
                    }
                )

    # 3. Custom property renames (exact case-change, near-miss, and reworded tokens)
    prop_rem = sorted(k for k in removed_by_kind["property"] if k not in used_removed["property"])
    prop_add = sorted(k for k in added_by_kind["property"] if k not in used_added["property"])
    if prop_rem and prop_add:
        prop_candidates: list[tuple[float, str, str, str, str]] = []
        for old in prop_rem:
            close = [
                c
                for c in difflib.get_close_matches(old, prop_add, n=4, cutoff=0.80)
                if _is_near_miss_property(old, c)
            ]
            for new in close:
                if old.lower() == new.lower():
                    continue
                ratio = difflib.SequenceMatcher(None, old, new, autojunk=False).ratio()
                prop_candidates.append((ratio + 0.1, old, new, "likely", added_by_kind["property"][new]))
            for new in prop_add:
                if old.lower() == new.lower():
                    prop_candidates.append((2.0, old, new, "exact", added_by_kind["property"][new]))
                    continue
                if _is_reworded_property(old, new):
                    ratio = difflib.SequenceMatcher(None, old, new, autojunk=False).ratio()
                    prop_candidates.append((ratio, old, new, "likely", added_by_kind["property"][new]))
        prop_candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        for _score, old, new, conf, new_entry in prop_candidates:
            if old in used_removed["property"] or new in used_added["property"]:
                continue
            used_removed["property"].add(old)
            used_added["property"].add(new)
            renames.append(
                {
                    "fromKind": "property",
                    "toKind": "property",
                    "from": old,
                    "to": new,
                    "confidence": conf,
                    "area": classify_area(new_entry, scope),
                    "file": short_file(new_entry),
                }
            )

    renames.sort(
        key=lambda r: (
            0 if r["confidence"] == "exact" else 1,
            KINDS.index(r["fromKind"]),
            r["from"],
        )
    )

    removed: list[dict] = []
    added: list[dict] = []
    other_scopes = [s for s in SCOPES if s != scope]
    for kind in KINDS:
        for name in sorted(removed_by_kind[kind]):
            if name in used_removed[kind]:
                continue
            entry = removed_by_kind[kind][name]
            record_item: dict = {
                "kind": kind,
                "name": name,
                "area": classify_area(entry, scope),
                "file": short_file(entry),
            }
            still_in = [s for s in other_scopes if name in curr_all_scopes[s][kind]]
            if still_in:
                record_item["stillIn"] = still_in
            removed.append(record_item)
        for name in sorted(added_by_kind[kind]):
            if name in used_added[kind]:
                continue
            entry = added_by_kind[kind][name]
            added.append(
                {
                    "kind": kind,
                    "name": name,
                    "area": classify_area(entry, scope),
                    "file": short_file(entry),
                }
            )

    counts = {
        "renames": len(renames),
        "removed": len(removed),
        "added": len(added),
        "byKind": {
            kind: {
                "renames": sum(1 for r in renames if r["fromKind"] == kind or r["toKind"] == kind),
                "removed": sum(1 for item in removed if item["kind"] == kind),
                "added": sum(1 for item in added if item["kind"] == kind),
            }
            for kind in KINDS
        },
    }

    return {
        "counts": counts,
        "renames": renames,
        "removed": removed,
        "added": added,
    }


def resolve_release_plan() -> dict:
    versions = fetch_json(PRODUCT_DETAILS + "firefox_versions.json")
    major_dates = fetch_json(PRODUCT_DETAILS + "firefox_history_major_releases.json")

    esr_version = versions["FIREFOX_ESR"]
    latest_version = versions["LATEST_FIREFOX_VERSION"]
    beta_version = versions.get("LATEST_FIREFOX_DEVEL_VERSION") or ""
    next_release_date = versions.get("NEXT_RELEASE_DATE") or ""

    esr_major = major_of(esr_version)
    latest_major = major_of(latest_version)

    chain: list[dict] = []
    for m in range(esr_major, latest_major + 1):
        ver = f"{m}.0"
        chain.append(
            {
                "version": ver,
                "major": m,
                "channel": "stable" if m == latest_major else "release",
                "releaseDate": major_dates.get(ver, ""),
            }
        )

    if beta_version and VERSION_RE.match(beta_version):
        beta_major = major_of(beta_version)
        if beta_major > latest_major:
            chain.append(
                {
                    "version": beta_version,
                    "major": beta_major,
                    "channel": "beta",
                    "releaseDate": next_release_date,
                }
            )

    return {
        "esr": esr_version,
        "esrMajor": esr_major,
        "latestStable": latest_version,
        "latestMajor": latest_major,
        "beta": beta_version if chain[-1]["channel"] == "beta" else None,
        "chain": chain,
    }


def write_if_changed(path: Path, text: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def build_dataset(cache_dir: Path, summary_out: Path, public_dir: Path) -> dict:
    plan = resolve_release_plan()
    chain = list(plan["chain"])
    print(
        f"Building Firefox CSS updates for {chain[0]['version']} -> {chain[-1]['version']} ({len(chain)} builds)…",
        file=sys.stderr,
        flush=True,
    )

    indexes: dict[str, dict] = {}
    resolved_chain: list[dict] = []
    for entry in chain:
        is_beta = entry["channel"] == "beta"
        idx = load_or_fetch_index(entry["version"], cache_dir, allow_missing=is_beta)
        if idx is None:
            print(
                f"  skipping Beta {entry['version']} (archive not published yet).",
                file=sys.stderr,
            )
            continue
        indexes[entry["version"]] = idx
        resolved_chain.append(entry)

    releases: list[dict] = []
    for prev_meta, curr_meta in zip(resolved_chain, resolved_chain[1:]):
        prev_idx = indexes[prev_meta["version"]]["scopes"]
        curr_idx = indexes[curr_meta["version"]]["scopes"]
        scopes = {
            scope: diff_scope(prev_idx, curr_idx, scope)
            for scope in SCOPES
        }
        # Guard against sudden catastrophic extraction collapse (>60% of chrome vanished)
        prev_chrome_total = sum(len(prev_idx["chrome"][k]) for k in KINDS)
        removed_chrome = scopes["chrome"]["counts"]["removed"]
        if prev_chrome_total > 0 and removed_chrome / prev_chrome_total > 0.6:
            raise RuntimeError(
                f"Sanity check failed on {curr_meta['version']}: {removed_chrome}/{prev_chrome_total} chrome names vanished"
            )
        releases.append(
            {
                "id": f"v{curr_meta['major']}" + ("-beta" if curr_meta["channel"] == "beta" else ""),
                "version": curr_meta["version"],
                "major": curr_meta["major"],
                "fromVersion": prev_meta["version"],
                "fromMajor": prev_meta["major"],
                "channel": curr_meta["channel"],
                "releaseDate": curr_meta["releaseDate"],
                "scopes": scopes,
            }
        )

    releases.reverse()

    beta_entry = next((r for r in releases if r["channel"] == "beta"), None)
    full_dataset = {
        "schemaVersion": 2,
        "source": {
            "platform": "linux-x86_64",
            "archive": "archive.mozilla.org",
            "productDetails": "product-details.mozilla.org",
        },
        "baseline": {
            "version": resolved_chain[0]["version"],
            "major": resolved_chain[0]["major"],
            "esr": plan["esr"],
            "releaseDate": resolved_chain[0]["releaseDate"],
        },
        "latestStable": plan["latestStable"],
        "beta": beta_entry["version"] if beta_entry else None,
        "releases": releases,
    }

    # Write minified full dataset to public/firefox-updates/data-<hash>.json
    # for immutable edge caching and on-demand loading in the browser.
    full_json = json.dumps(full_dataset, separators=(",", ":"))
    digest = hashlib.sha256(full_json.encode("utf-8")).hexdigest()[:16]
    asset_name = f"data-{digest}.json"
    asset_url = f"/firefox-updates/{asset_name}"

    public_dir.mkdir(parents=True, exist_ok=True)
    for old in public_dir.iterdir():
        if re.fullmatch(r"data-[a-f0-9]+\.json", old.name) and old.name != asset_name:
            old.unlink()
    write_if_changed(public_dir / asset_name, full_json)

    # Compact server-side payload: release summaries + full detail ONLY for the
    # newest Stable and Beta releases so SSR HTML stays lean (~40 KB instead of 540 KB).
    initial_ids = {
        r["id"]
        for r in releases
        if r["channel"] in ("stable", "beta")
    }
    if not initial_ids and releases:
        initial_ids.add(releases[0]["id"])

    summary_releases = []
    for rel in releases:
        if rel["id"] in initial_ids:
            summary_releases.append(rel)
        else:
            summary_releases.append(
                {
                    "id": rel["id"],
                    "version": rel["version"],
                    "major": rel["major"],
                    "fromVersion": rel["fromVersion"],
                    "fromMajor": rel["fromMajor"],
                    "channel": rel["channel"],
                    "releaseDate": rel["releaseDate"],
                    "summaryOnly": True,
                    "scopes": {
                        scope: {
                            "counts": rel["scopes"][scope]["counts"],
                            "renames": [],
                            "removed": [],
                            "added": [],
                        }
                        for scope in SCOPES
                    },
                }
            )

    summary_payload = {
        "schemaVersion": full_dataset["schemaVersion"],
        "dataUrl": asset_url,
        "source": full_dataset["source"],
        "baseline": full_dataset["baseline"],
        "latestStable": full_dataset["latestStable"],
        "beta": full_dataset["beta"],
        "releases": summary_releases,
    }
    summary_text = json.dumps(summary_payload, indent=2) + "\n"
    changed = write_if_changed(summary_out, summary_text)
    print(
        f"Wrote {asset_url} ({len(full_json) / 1024:.1f} KB) and {summary_out.name} "
        f"({len(summary_text) / 1024:.1f} KB){' [updated]' if changed else ' [unchanged]'}.",
        file=sys.stderr,
    )
    return full_dataset


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    default_cache = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "fxcss"
        / "website-firefox-index"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache",
        type=Path,
        default=default_cache,
        help="Directory for cached per-release omni.ja name indexes",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "content" / "firefox-updates.json",
        help="Compact server summary JSON path",
    )
    parser.add_argument(
        "--public-dir",
        type=Path,
        default=repo_root / "public" / "firefox-updates",
        help="Directory for the hashed full dataset asset",
    )
    args = parser.parse_args()
    build_dataset(args.cache, args.out, args.public_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
