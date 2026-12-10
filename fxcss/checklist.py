#!/usr/bin/env python3
"""What a theme needs beyond its files, stated as a checklist.

Copying ``chrome/`` and enabling one pref is a complete installation for
many themes and a fraction of one for many others: a root ``user.js`` with
twenty prefs the README calls required, a Sidebery settings file to import,
a userChrome.js loader, a particular fork, fonts, a compositor. The 132-theme
evaluation found manifests recording hundreds of copied files while every
one of those stayed undone, and nothing in the output said so.

This module reads the theme's own files and README and reports items in
three states, each with its evidence:

  required   the theme's files or wording say it will not work without this
  optional   offered by the theme; the person decides
  unknown    mentioned, but whether it is needed cannot be read off the files

Nothing here is applied. Preference files outside ``configuration/user.js``
are listed with their pref names so a person can choose them with
``--prefs`` (on ``install``, or on ``try`` for the throwaway profile); README
prose and CSS ``-moz-pref`` toggles are only reported.
That is deliberate: a crawler that applies every pref-like string it finds
would set things nobody asked for, and a copy operation that calls itself
"configured" would be a lie a person acts on.
"""

import os
import re
import shlex
from pathlib import Path

from .install import _printable, pref_names, safe_theme_path
from .style import plural as _pl

MAX_README_BYTES = 512 * 1024
MAX_PREF_FILE_BYTES = 1024 * 1024

# Preference files themes ship outside the one location fxcss applies.
# Matched against repository-relative paths, case-insensitively.
PREF_FILE_RE = re.compile(
    r"(^|/)((example[-_.]?)?user(\.js|\.js\.example|\.example\.js)"
    r"|prefs?(\.js)?|[\w-]*\.user\.js|user[-_][\w-]+\.js)$", re.I)
PREF_DIRS_RE = re.compile(r"(^|/)(prefs?|config|configuration|preferences)/[^/]+\.js$", re.I)
REQUIRED_WORD_RE = re.compile(r"(required|mandatory|needed|must)", re.I)
INSTALL_VERB_RE = re.compile(r"\b(copy|place|put|move|drop|paste|add|save)\b", re.I)
OPTIONAL_WORD_RE = re.compile(r"(optional|recommended|example|suggested)", re.I)

# Signals read from shipped files, not prose.
LOADER_FILE_RE = re.compile(r"\.(uc\.js|uc\.mjs|sys\.mjs|as\.css)$|(^|/)(config\.js|config-prefs\.js|userChrome\.js)$", re.I)
EXTENSION_CONFIG_RE = re.compile(
    r"(^|/)[\w .-]*(sidebery|tst|tree[-_ ]?style[-_ ]?tab|tab[-_ ]?center|"
    r"firefox[-_ ]?color|ublock|stylus)[\w .-]*\.(json|css|txt)$", re.I)
FONT_RE = re.compile(r"\.(ttf|otf|woff2?)$", re.I)

# Things a README can say that files cannot show. Each is (pattern, item,
# state, note). Kept to names whose presence in a theme README is almost
# always about a requirement, and reported as "unknown" unless the sentence
# around it uses a required-word.
README_SIGNALS = (
    (re.compile(r"\bfx-?autoconfig\b|\buserChrome\.js\b|\bautoconfig\b|\buserChromeJS\b", re.I),
     "a userChrome.js loader (fx-autoconfig or similar)",
     "fxcss does not install loaders; .uc.js scripts stay inert without one"),
    (re.compile(r"\bsidebery\b", re.I), "the Sidebery extension (and its settings)",
     "fxcss does not install extensions or import their settings"),
    (re.compile(r"\btree ?style ?tabs?\b|\bTST\b", re.I), "the Tree Style Tab extension",
     "fxcss does not install extensions"),
    (re.compile(r"\btab ?center ?reborn\b", re.I), "the Tab Center Reborn extension",
     "fxcss does not install extensions"),
    (re.compile(r"\bfirefox ?color\b", re.I), "a Firefox Color theme",
     "fxcss does not apply Firefox Color themes"),
    (re.compile(r"\bfloorp\b", re.I), "Floorp (a Firefox fork)", "verified only on the browser you run"),
    (re.compile(r"\bzen browser\b|\bzen-browser\b", re.I), "Zen Browser (a Firefox fork)",
     "verified only on the browser you run"),
    (re.compile(r"\blibrewolf\b", re.I), "LibreWolf (a Firefox fork)", "verified only on the browser you run"),
    (re.compile(r"\bwaterfox\b", re.I), "Waterfox (a Firefox fork)", "verified only on the browser you run"),
    (re.compile(r"\bmica\b|\bwindows 11\b", re.I), "Windows 11 (Mica/compositor effects)",
     "platform-specific appearance cannot be reproduced elsewhere"),
    (re.compile(r"\bgnome\b|\bkde\b|\bpicom\b|\bhyprland\b|\bcompositor\b", re.I),
     "a Linux desktop/compositor setup", "transparency and blur depend on it"),
    (re.compile(r"\bvertical tabs?\b|\bsidebar\.verticalTabs\b", re.I), "Firefox's native vertical tabs",
     "a setting in Firefox's own sidebar options"),
    (re.compile(r"\bfont\b|\bfonts\b|\bnerd font\b", re.I), "fonts the theme expects",
     "fonts are not installed by fxcss"),
    (re.compile(r"\bdevPixelsPerPx\b|\bui\.scale\b", re.I), "a display scaling preference",
     "listed because changing it affects every window, not only the theme"),
)
# Pref names in prose: "browser.tabs.allow_transparent_browser" and the like.
README_PREF_RE = re.compile(
    r"\b((?:toolkit|browser|layout|svg|widget|ui|sidebar|gfx|devtools|privacy|"
    r"network|dom|security|general|extensions|uc|userChrome|userchrome|full-screen-api|"
    r"app|font|media|pdfjs|print|signon|places|services|nglayout|mousewheel|"
    r"zoom|view_source|image|html5|intl|keyword|middlemouse|permissions|pref|"
    r"reader|startup|accessibility|alerts|apz|clipboard|config|content|"
    r"cookiebanners|datareporting|identity|javascript|lightweightThemes|"
    r"mail|mailnews|findbar|urlclassifier|webgl|xpinstall)\.[A-Za-z0-9_.-]*[A-Za-z0-9_])\b")

CSS_PREF_RE = re.compile(r"""-moz-(?:bool-)?pref\(\s*["']([^"']+)["']""")


def _read(path, limit, encoding="utf-8"):
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(encoding=encoding, errors="replace")
    except OSError:
        return ""


def pref_names_in(path):
    """Pref names a JavaScript preference file sets, in order, deduplicated.

    The names come from a theme and are shown in a terminal, so anything
    unprintable in one is escaped rather than replayed.
    """
    return pref_names(_read(path, MAX_PREF_FILE_BYTES, encoding="utf-8-sig"))


def prefs_option(relative):
    """A copyable --prefs argument for a path shown in the terminal."""
    path = _printable(relative)
    # Ordinary spaced paths can use double quotes in POSIX shells,
    # PowerShell and cmd.exe alike.
    if " " in path and re.fullmatch(r"[\w .()/\-]+", path):
        argument = f'"{path}"'
    else:
        argument = shlex.quote(path)
    separator = "=" if path.startswith("-") else " "
    return f"--prefs{separator}{argument}"


_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__"})


def _walk(root, limit=20000):
    root = Path(root)
    count = 0
    found = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        cur = Path(current)
        rel_dir = cur.relative_to(root)
        prefix = "" if rel_dir == Path(".") else rel_dir.as_posix() + "/"
        for name in sorted(files):
            path = cur / name
            count += 1
            if count > limit:
                break
            if not path.is_symlink() and path.is_file():
                found.append((path, prefix + name))
        if count > limit:
            break
    found.sort(key=lambda pair: Path(pair[1]).parts)
    yield from found


def discovered_pref_paths(repo_root, _walked=None):
    """Paths to preference files recognized by their name or directory."""
    entries = _walk(repo_root) if _walked is None else _walked
    return {relative: path for path, relative in entries
            if (PREF_FILE_RE.search(relative) or PREF_DIRS_RE.search(relative))
            and relative.lower().endswith((".js", ".js.example"))}


def pref_files(repo_root, theme_root=None, include=(), source_root=None, _walked=None):
    """Shipped preference files, each with its names and a state guess.

    ``configuration/user.js`` under the theme root is what fxcss applies and
    is reported as "applied". Anything else is "unknown" unless its name or
    folder says required/recommended/example. The guess is a *label* for the
    person; nothing is applied from it.
    """
    repo_root = Path(repo_root)
    theme_root = Path(theme_root) if theme_root else repo_root
    auto_pref = Path("configuration") / "user.js"
    applied = None
    if (theme_root / auto_pref).is_file():
        applied = ((source_root or theme_root) / auto_pref).resolve()
    found = []
    candidates = discovered_pref_paths(repo_root, _walked=_walked)
    # A filename convention helps discovery. A person who names the file
    # explicitly can select any shipped profile preference file.
    for relative in include:
        path = safe_theme_path(repo_root, relative)
        if path is not None and path.is_file() and not path.is_symlink():
            candidates[relative] = path
    for relative, path in sorted(candidates.items()):
        if path.suffix.lower() != ".js" and not relative.lower().endswith(".js.example"):
            continue
        names = pref_names_in(path)
        if not names:
            continue
        if path.resolve() == applied:
            state = "applied"
        elif REQUIRED_WORD_RE.search(relative):
            state = "required"
        elif OPTIONAL_WORD_RE.search(relative):
            state = "optional"
        else:
            state = "unknown"
        found.append({"path": relative, "names": names, "state": state,
                      "count": len(names)})
    return found


def readme_text(repo_root):
    for name in ("README.md", "readme.md", "README", "README.rst", "README.txt"):
        path = Path(repo_root) / name
        if path.is_file():
            return _read(path, MAX_README_BYTES)
    return ""


def _sentences(text):
    return re.split(r"(?<=[.!?\n])\s+", text)


def build(repo_root, theme_root=None, plan=None, applied_pref_files=(),
          throwaway=False):
    """The checklist: [{item, state, evidence, note}], required first.

    `applied_pref_files` are repository-relative preference files the
    person chose with --prefs; those are reported as applied. `throwaway`
    words the preference rows for a test drive, where prefs go into a
    profile that is deleted afterwards rather than into a block of the
    person's own user.js.
    """
    repo_root = Path(repo_root)
    theme_root = Path(theme_root) if theme_root else repo_root
    items = []
    applied = {str(p).replace("\\", "/") for p in applied_pref_files or ()}

    walked = list(_walk(repo_root))
    readme = readme_text(repo_root)
    sentences = _sentences(readme) if readme else []
    # Materialized layouts copy configuration/ from the selected edition.
    # Compare repository paths so that the source and its copy count once.
    edition = (plan or {}).get("selected")
    source_root = repo_root / (edition.get("subpath") or "") if edition else theme_root
    for entry in pref_files(repo_root, theme_root, include=applied,
                            source_root=source_root, _walked=walked):
        state = entry["state"]
        if entry["path"] in applied or state == "applied":
            state = "applied"
        elif state == "unknown" and sentences:
            # A README that tells the reader to copy the file into the
            # profile is an installation step, which makes the file required.
            base = re.escape(Path(entry["path"]).name)
            hits = [s for s in sentences if re.search(rf"(?<![\w.]){base}(?![\w])", s)]
            if any(REQUIRED_WORD_RE.search(s) or INSTALL_VERB_RE.search(s) for s in hits):
                state = "required"
            elif any(OPTIONAL_WORD_RE.search(s) for s in hits):
                state = "optional"
        # What fxcss is about to write into user.js is named in full: five
        # names and an ellipsis would let the sixth change a profile unseen.
        # A throwaway profile has nothing to protect, so its list stays short.
        in_full = state == "applied" and not throwaway
        shown = entry["names"] if in_full else entry["names"][:5]
        preview = ", ".join(shown) + (" …" if len(shown) < entry["count"] else "")
        items.append({
            "item": f"preferences in {_printable(entry['path'])} ({_pl(entry['count'], 'pref')}: {preview})",
            "state": state,
            "evidence": entry["path"],
            "note": (("set in the throwaway profile" if throwaway else
                      "fxcss writes these into its own block of user.js")
                     if state == "applied" else
                     f"not applied; `{prefs_option(entry['path'])}` "
                     + ("sets them in the throwaway profile" if throwaway else
                        "adds them to the managed block")),
            "pref_file": entry["path"],
            "names": entry["names"],
            "where": "in the throwaway profile" if throwaway else "in fxcss's own block",
            "in_full": in_full,
        })

    loaders, ext_configs, fonts = [], [], []
    for path, relative in walked:
        if LOADER_FILE_RE.search(relative):
            loaders.append(relative)
        elif EXTENSION_CONFIG_RE.search(relative):
            ext_configs.append(relative)
        elif FONT_RE.search(relative):
            fonts.append(relative)
    if loaders:
        shown = ", ".join(loaders[:3]) + (" …" if len(loaders) > 3 else "")
        items.append({"item": f"a userChrome.js loader for {_pl(len(loaders), 'script file')}",
                      "state": "required", "evidence": shown,
                      "note": "fxcss copies the files but installs no loader; without "
                              "fx-autoconfig or similar they do nothing"})
    if ext_configs:
        shown = ", ".join(ext_configs[:3]) + (" …" if len(ext_configs) > 3 else "")
        items.append({"item": "extension settings the theme ships (import them in the extension)",
                      "state": "unknown", "evidence": shown,
                      "note": "fxcss does not install extensions or import their settings"})
    if fonts:
        items.append({"item": f"{_pl(len(fonts), 'font file')} shipped with the theme",
                      "state": "unknown", "evidence": fonts[0],
                      "note": "fonts referenced from the stylesheets load from chrome/; "
                              "ones meant to be installed system-wide are not"})

    for pattern, item, note in README_SIGNALS:
        if not readme or not pattern.search(readme):
            continue
        hits = [s for s in sentences if pattern.search(s)]
        if not hits:
            continue
        state = "required" if any(REQUIRED_WORD_RE.search(s) for s in hits) else "unknown"
        if state != "required" and any(OPTIONAL_WORD_RE.search(s) for s in hits):
            state = "optional"
        evidence = re.sub(r"\s+", " ", hits[0]).strip()[:120]
        items.append({"item": item, "state": state, "evidence": f"README: {evidence}",
                      "note": note})

    if readme:
        mentioned = []
        seen_mentioned = {n for i in items for n in i.get("names", [])}
        for name in README_PREF_RE.findall(readme):
            if name not in seen_mentioned and name.count(".") >= 1 \
                    and not name.lower().endswith((".css", ".js", ".json", ".md", ".com", ".org")):
                seen_mentioned.add(name)
                mentioned.append(name)
        if mentioned:
            shown = ", ".join(mentioned[:6]) + (" …" if len(mentioned) > 6 else "")
            items.append({"item": f"{_pl(len(mentioned), 'preference name')} mentioned in the README",
                          "state": "unknown", "evidence": shown,
                          "note": "read the README; fxcss never applies prefs from prose"})

    toggles = set()
    chrome = theme_root / "chrome"
    if chrome.is_dir():
        for path, relative in _walk(chrome, limit=5000):
            if path.suffix.lower() == ".css":
                toggles.update(CSS_PREF_RE.findall(_read(path, MAX_PREF_FILE_BYTES)))
    if toggles:
        shown = ", ".join(sorted(toggles)[:6]) + (" …" if len(toggles) > 6 else "")
        items.append({"item": f"{len(toggles)} -moz-pref() toggle(s) the stylesheets read",
                      "state": "optional", "evidence": shown,
                      "note": "set in about:config to switch features; nothing is set for you"})

    if plan and plan.get("kind") == "content-only":
        items.append({"item": "nothing styles the browser window",
                      "state": "unknown", "evidence": "userContent.css only",
                      "note": "this theme styles web and extension pages"})

    order = {"required": 0, "applied": 1, "optional": 2, "unknown": 3}
    items.sort(key=lambda i: order.get(i["state"], 4))
    return items


_STATES = {
    # state: (role, word shown, phrase in the heading). "applied" is shown
    # as "automatic": try --info and install print this before anything has
    # been applied, and the word must not claim otherwise.
    "required": ("bad", "required", "required"),
    "applied": ("good", "automatic", "automatic"),
    "optional": ("muted", "optional", "optional"),
    "unknown": ("warn", "check", "to check"),
}


def render(items, indent="  "):
    """Lines for a terminal. Empty list when there is nothing to say.

    Each item is a mark and a status word in a fixed column, then the item
    wrapped under itself; `unknown` reads as "check" because that is what
    it asks of the person reading it.
    """
    from . import style
    if not items:
        return []
    order = ("required", "applied", "optional", "unknown")
    counts = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    summary = f" {style.DOT} ".join(f"{counts[state]} {_STATES[state][2]}"
                                    for state in order if state in counts)
    lines = [style.heading_line("Setup beyond the files", summary,
                                indent=len(indent))]
    pad = len(indent) + 2
    width = 13
    for item in items:
        role, word, _ = _STATES[item["state"]]
        head = f"{' ' * pad}{style.status(word, role, width=width)}"
        text_indent = pad + width
        names = item.get("names") if item.get("pref_file") else None
        text = (f"{_pl(len(names), 'pref')} in {_printable(item['pref_file'])}" if names
                else item["item"])
        note = item.get("note")
        if names and item["state"] == "applied":
            # Said once, beside the row, rather than as a line of its own.
            text += "  " + style.muted(item.get("where") or "in fxcss's own block")
            note = None
        wrapped = style.wrap(text, indent=text_indent) if style._visible(text) == text else [text]
        lines.append(head + wrapped[0].lstrip())
        lines.extend(wrapped[1:])
        if names:
            # Every pref fxcss will write into a person's profile is named;
            # files it only reports, or sets for a test drive, are summarised.
            listed = names if item.get("in_full", item["state"] == "applied") else names[:5]
            shown = f" {style.DOT} ".join(listed)
            if len(names) > len(listed):
                shown += f" {style.DOT} {style.ELLIPSIS} and {len(names) - len(listed)} more"
            lines.extend(style.muted(line) for line in style.wrap(shown, indent=text_indent))
        if note:
            lines.extend(style.muted(line) for line in style.wrap(note, indent=text_indent))
    return lines


def complete(items):
    """Can the installation honestly be called complete? Only with no
    required item left unapplied."""
    return not any(i["state"] == "required" for i in items)
