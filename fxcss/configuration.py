"""Portable Firefox theme configuration. Only apply writes to a profile."""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from argparse import Namespace
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

from . import fetch, install


def add_commands(sub, descriptions):
    for name in ("export", "plan", "apply", "lock"):
        parser = sub.add_parser(name, help=descriptions[name], description=descriptions[name])
        parser.set_defaults(func=run)
        if name == "export":
            parser.add_argument("--out", type=Path, help="new TOML file (default: stdout)")
        else:
            source = parser.add_mutually_exclusive_group()
            source.add_argument("file", nargs="?", type=Path, help="default: ~/.config/fxcss/theme.toml")
            source.add_argument("--config", type=Path, help="use this TOML file")
        if name != "lock":
            parser.add_argument("--profile", help="Firefox profile name or path, overriding the file")
        if name in ("plan", "apply"):
            parser.add_argument("--verbose", action="store_true", help="list every changed file")
        if name == "apply":
            mode = parser.add_mutually_exclusive_group()
            mode.add_argument("--check", action="store_true",
                              help="read only: exit 0 if current, 1 for changes, 2 on error")
            mode.add_argument("--yes", action="store_true", help="skip confirmation")


def _read(path):
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        try:
            import tomli as tomllib
        except ImportError as exc:
            raise RuntimeError("TOML on Python 3.9 and 3.10 requires tomli. "
                               "Install fxcss with its dependencies.") from exc
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def _fields(table, allowed, label):
    if not isinstance(table, dict):
        raise ValueError(f"{label} must be a table")
    unknown = set(table) - set(allowed)
    if unknown:
        raise ValueError(f"unknown {label} setting: {', '.join(sorted(unknown))}")


def _text(value, key):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or not value.isprintable()):
        raise ValueError(f"{key} must be a non-empty string without surrounding whitespace")
    return value


def _relative(name):
    if (Path(name).is_absolute() or PureWindowsPath(name).anchor
            or ".." in PureWindowsPath(name).parts or "\\" in name):
        raise ValueError(f"expected a relative path using / beneath the configuration: {name!r}")
    return name


def _names(table, key):
    values = table.get(key, [])
    if not isinstance(values, list):
        raise ValueError(f"{key} must be an array of strings")
    normalized = []
    for value in values:
        _relative(_text(value, key))
        if key != "stylesheets" and "," in value:
            raise ValueError(f"put each {key} item in a separate string")
        norm = PurePosixPath(value).as_posix()
        if norm == ".":
            raise ValueError(f"expected a relative file path in {key}: {value!r}")
        normalized.append(norm)
    if len(normalized) != len(set(normalized)):
        raise ValueError(f"duplicate item in {key}")
    return normalized


def _config(data):
    _fields(data, ("theme", "firefox", "custom"), "configuration")
    theme = data.get("theme", {})
    firefox = data.get("firefox", {})
    custom = data.get("custom", {})
    _fields(theme, ("repository", "path", "ref", "options", "prefs", "subpath", "entry"), "theme")
    _fields(firefox, ("profile",), "firefox")
    _fields(custom, ("stylesheets",), "custom")
    if ("repository" in theme) == ("path" in theme):
        raise ValueError("set exactly one of theme.repository and theme.path")
    for key in ("repository", "path", "ref", "subpath", "entry"):
        if key in theme:
            _text(theme[key], key)
    for key in ("path", "subpath", "entry"):
        if key in theme:
            _relative(theme[key])
    if "path" in theme and "ref" in theme:
        raise ValueError("theme.ref needs a hosted repository")
    if "profile" in firefox:
        name = _text(firefox["profile"], "firefox.profile")
        if "/" in name or "\\" in name or name in (".", ".."):
            raise ValueError("use a profile name in the file, or pass --profile PATH")
    return Namespace(repo=theme.get("repository"), path=theme.get("path"),
                     ref=theme.get("ref"), subpath=theme.get("subpath"), entry=theme.get("entry"),
                     options=_names(theme, "options"), prefs=_names(theme, "prefs"),
                     overlays=_names(custom, "stylesheets"), profile=firefox.get("profile"))


def _toml(table):
    # The schema contains only strings and arrays of strings. Their JSON
    # representation is also TOML for printable Unicode (checked on input).
    return "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
                   for key, value in table.items() if value is not None)


def _profile(spec, managed=False, name=None):
    from . import cli
    if not spec and name:
        # A directory named "work" in the caller's cwd must never override
        # the profile named "work" in a shared configuration.
        hits = [p for p in install.discover_profiles() if p["name"].casefold() == name.casefold()]
        if len(hits) != 1:
            raise ValueError(f"expected one Firefox profile named {name!r}, found {len(hits)}. "
                             "Use fxcss profiles and pass --profile NAME-OR-PATH")
        return hits[0]
    try:
        return cli._choose_profile(spec, False, prefer="managed" if managed else None)
    except SystemExit as exc:
        msg = str(exc).removeprefix("error: ")
        msg = msg.replace("fxcss install --list-profiles shows them", "fxcss profiles shows them")
        msg = msg.replace("--list-profiles shows them", "fxcss profiles shows them")
        raise ValueError(msg) from exc


def _export(args):
    picked = _profile(args.profile, managed=True)
    manifest = install.read_manifest(picked["path"])
    if not manifest:
        raise ValueError("no managed theme here. Install or adopt one before exporting")
    source = manifest["source"]
    out = args.out.expanduser() if args.out else None
    if source.get("kind") == "local":
        root = Path(_text(source.get("path"), "installed source")).resolve()
        base = out.parent.resolve() if out else Path.cwd().resolve()
        if not root.is_relative_to(base):
            raise ValueError("local theme outside the export folder. Use --out beside the "
                             "theme directory to keep the path portable")
        theme = {"path": root.relative_to(base).as_posix()}
    elif source.get("kind") in fetch.REMOTE_KINDS:
        host = source.get("host") or "github.com"
        owner = _text(source.get("owner"), "installed owner")
        name = _text(source.get("name"), "installed repository")
        slug = f"{owner}/{name}"
        repo = slug if host == "github.com" else f"https://{host}/{slug}"
        fetch.parse_repo_spec(repo)
        revision = source.get("resolved")
        pin = revision if re.fullmatch("[0-9a-fA-F]{40}", str(revision)) else source.get("ref")
        theme = {"repository": repo, "ref": _text(pin, "installed ref")}
    else:
        raise ValueError("no portable theme source recorded for this install")
    layout = manifest.get("layout") or {}
    for key in ("subpath", "entry"):
        if isinstance(layout, dict) and layout.get(key):
            theme[key] = layout[key]
    paths = manifest.get("sheet_paths") or {}
    if not isinstance(paths, dict):
        raise ValueError("invalid stylesheet paths in install manifest")
    theme["options"] = manifest.get("sheet_ids") or [
        paths.get(_text(name, "installed option"), name) for name in manifest["sheets"]]
    theme["prefs"] = manifest.get("pref_files", [])
    custom = {"stylesheets": manifest.get("overlays", [])}
    _config({"theme": theme, "custom": custom})
    result = "[theme]\n" + _toml(theme)
    if custom["stylesheets"]:
        result += "\n[custom]\n" + _toml(custom)
        print("Keep your personal stylesheets beside the exported file at the same "
              "relative paths.", file=sys.stderr)
    if manifest.get("configuration_locked"):
        print("This profile was applied with a lockfile. Run fxcss lock on the exported "
              "file to recreate it.", file=sys.stderr)
    if out:
        with out.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(result)
        print(f"Exported {out}")
    else:
        sys.stdout.write(result)
    return 0


def _write_lock(path, lock):
    text = "# Generated by fxcss lock\n" + _toml(lock)
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symbolic link: {path}")
    if path.exists():
        old = path.read_text(encoding="utf-8")
        if not old.startswith("# Generated by fxcss lock\n"):
            raise ValueError(f"refusing to overwrite an unrelated file: {path}")
        if old == text:
            print(f"Lock is current: {path}")
            return
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fxcss-lock-") as td:
        new = Path(td) / "lock"
        new.write_bytes(text.encode("utf-8"))
        new.replace(path)
    print(f"Locked {path}  {lock.get('commit') or lock['sha256']}")


def _remote(config, lock):
    """A lock never re-resolves a moving ref. Download by full commit only."""
    parsed = fetch.parse_repo_spec(config.repo)
    host, owner, name = parsed["host"], parsed["owner"], parsed["name"]
    if parsed["ref"] or parsed["subpath"]:
        raise ValueError("use the repository root and set theme.ref and theme.subpath separately")
    if lock is not None:
        if (lock.get("repository") != config.repo or lock.get("requested") != config.ref
                or set(lock) - {"repository", "requested", "ref", "commit"}):
            raise ValueError("lock does not match this source. Run fxcss lock again")
        ref = _text(lock.get("ref"), "locked ref")
        sha = fetch.require_commit(lock.get("commit"), ref)
        if config.ref and ref != config.ref:
            raise ValueError("lock ref differs from theme.ref")
        if re.fullmatch("[0-9a-fA-F]{40}", ref) and sha != ref.lower():
            raise ValueError("lock disagrees with the configured commit")
    else:
        ref = config.ref
        if not ref:
            info = fetch.resolve(owner, name, host=host)
            owner = info.get("owner") or owner
            name = info.get("name") or name
            ref, _ = fetch.choose_ref(info, "release")
        sha = fetch.resolve_commit(host, owner, name, ref)
    return {"repository": config.repo, "requested": config.ref, "ref": ref, "commit": sha}, (owner, name)


def _acquire(config, base, work, lock, target=None):
    if config.path:
        root = (base / config.path).resolve()
        if not root.is_relative_to(base) or not root.is_dir():
            raise ValueError(f"expected a local theme folder inside {base}: {config.path}")
        return root, str(root), install.parse_theme_id(str(root))
    parsed = fetch.parse_repo_spec(config.repo)
    host, owner, name = parsed["host"], parsed["owner"], parsed["name"]
    fetch_owner, fetch_name = target or (owner, name)
    source = {"host": host, "kind": parsed["kind"], "owner": owner, "name": name,
              "ref": lock["ref"], "ref_kind": "explicit", "resolved": lock["commit"],
              "path": None}
    root = fetch.download(fetch_owner, fetch_name, lock["commit"], work / "src", host=host)
    prefix = "" if host == "github.com" else host + "/"
    return root, f"{prefix}{owner}/{name}@{lock['ref']}", source


def _is_same_or_inside(child, parent):
    """True when `child` is `parent` or inside it, even across case aliases."""
    if child.is_relative_to(parent):
        return True
    if not parent.exists():
        return False
    for candidate in (child, *child.parents):
        if candidate.exists():
            try:
                if os.path.samefile(candidate, parent):
                    return True
            except OSError:
                pass
    return False


def _overlay_files(base, names):
    """Resolved paths for personal stylesheets and their in-base dependencies."""
    files, queue = set(), []
    for name in names:
        sheet = install.safe_theme_path(base, name)
        if sheet and sheet.is_file():
            resolved = sheet.resolve()
            if resolved not in files:
                files.add(resolved)
                queue.append(sheet)
    while queue:
        origin_sheet = queue.pop(0)
        if origin_sheet.suffix.lower() != ".css":
            continue
        try:
            text = origin_sheet.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for kind, target in install.css_references(text):
            relative = install._local_reference(target)
            if relative is None:
                continue
            origin = Path(os.path.normpath(origin_sheet.parent / relative))
            if not origin.exists():
                continue
            resolved = origin.resolve()
            if resolved.is_relative_to(base) and resolved.is_file() and resolved not in files:
                files.add(resolved)
                if kind == "import" or resolved.suffix.lower() == ".css":
                    queue.append(origin)
    return files


def _add_overlays(base, names, chrome, profile=None):
    """Keep personal sheets in a separate tree, after all upstream options."""
    from .core import layer_stylesheets
    target = chrome / "userChrome.css"
    directory = chrome / "fxcss-personal"
    if not target.is_file():
        raise ValueError("personal stylesheets require a userChrome.css theme")
    if directory.exists():
        raise ValueError("the theme already uses chrome/fxcss-personal")
    budget = {"files": install.MAX_SHEET_DEPENDENCIES,
              "bytes": install.MAX_SHEET_DEPENDENCY_BYTES, "written": set()}
    imports = []
    for name in names:
        sheet = install.safe_theme_path(base, name)
        if not sheet or not sheet.is_file() or sheet.suffix.lower() != ".css":
            raise ValueError(f"expected a .css file inside the configuration folder: {name}")
        resolved_sheet = sheet.resolve()
        if profile is not None and _is_same_or_inside(resolved_sheet, profile):
            raise ValueError(f"personal stylesheet cannot live inside the target profile: {name}")
        budget["files"] -= 1
        budget["bytes"] -= resolved_sheet.stat().st_size
        if budget["files"] < 0 or budget["bytes"] < 0:
            raise ValueError(
                f"personal stylesheets exceed the copy limit ({install.MAX_SHEET_DEPENDENCIES} "
                f"files, {install.MAX_SHEET_DEPENDENCY_BYTES // (1024 * 1024)} MB)")
        dest = directory / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sheet, dest)
        notes = install._copy_sheet_dependencies(sheet, dest, directory, base, budget,
                                                 require_files=True)
        if notes:
            raise ValueError("cannot copy personal stylesheet dependencies: " + ", ".join(notes))
        imports.append(quote(dest.relative_to(chrome).as_posix()))
    layer_stylesheets(target, imports)


def _check_local_tree(root, base, profile=None):
    """Verify local theme symlinks stay inside `base`, outside `profile`, and acyclic."""
    from . import layout
    ancestors, checked = set(), set()
    entries = 0

    def walk(directory, depth):
        nonlocal entries
        if depth > layout.MAX_DEPTH:
            raise ValueError(f"local theme directory is nested too deeply: {directory}")
        try:
            resolved = directory.resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"cannot resolve theme link: {directory}") from exc
        if not resolved.is_relative_to(base):
            raise ValueError(f"theme link points outside the configuration folder: {directory}")
        if profile is not None and _is_same_or_inside(resolved, profile):
            raise ValueError(f"theme link points inside the target profile: {directory}")
        if resolved in ancestors:
            raise ValueError(f"theme link creates a cycle: {directory}")
        if resolved in checked:
            return
        ancestors.add(resolved)
        try:
            for entry in os.scandir(resolved):
                entries += 1
                if entries > layout.MAX_WALK_ENTRIES:
                    raise ValueError("local theme contains too many files to check")
                item = Path(entry.path)
                if entry.is_symlink():
                    try:
                        target = item.resolve()
                    except (OSError, RuntimeError) as exc:
                        raise ValueError(f"cannot resolve theme link: {item}") from exc
                    if not target.is_relative_to(base):
                        raise ValueError(
                            f"theme link points outside the configuration folder: {item}")
                    if profile is not None and _is_same_or_inside(target, profile):
                        raise ValueError(f"theme link points inside the target profile: {item}")
                    if not item.exists():
                        raise ValueError(f"broken theme link: {item}")
                    if target.is_dir():
                        walk(item, depth + 1)
                elif entry.is_dir(follow_symlinks=False):
                    if depth == 0 and entry.name in layout.PRUNED_DIRS:
                        continue
                    walk(item, depth + 1)
        finally:
            ancestors.remove(resolved)
        checked.add(resolved)

    walk(root, 0)


def _prepare(config, path, lock_path, work, root, profile=None):
    from . import cli, layout
    base = path.parent
    if config.path:
        # The standard layout is copied wholesale. A link (including a chained
        # link through a directory inside `base`) must not silently pull
        # unrelated files into a profile during an unattended apply.
        _check_local_tree(root, base, profile=profile)
    plan = layout.discover(root, subpath=config.subpath, entry=config.entry, workdir=work / "layout")
    # When theme.path is ".", a flat theme would otherwise include the config,
    # its lock, or personal stylesheets in its own checksum and chrome/ copy.
    exclude_overlays = _overlay_files(base, config.overlays) if config.path and config.overlays else ()
    theme = layout.materialize(plan, work / "layout", exclude_files=(path, lock_path),
                               exclude_unreferenced=exclude_overlays)
    repo = plan["repo_root"]
    facts = fetch.describe(repo, theme, plan)
    if cli._inventory_report(theme, facts, strict=True, force=False, quiet=True, hint=False) is None:
        raise ValueError("incomplete theme")
    sheets = cli._match_sheets(",".join(config.options), facts)
    if sheets is None or any(row["conflicting"] for row in cli._sheet_conflicts(sheets)):
        raise ValueError("unknown, ambiguous or conflicting theme options")
    prefs = cli._choose_prefs(",".join(config.prefs), repo, theme, announce=False)
    if prefs is None:
        raise ValueError("check theme.prefs")
    prepared = install.prepare_theme(theme, work / "chrome", sheets, prefs, repo)
    if config.overlays:
        _add_overlays(base, config.overlays, prepared.chrome, profile=profile)
    extra = {"layout": cli._layout_record(plan), "pref_files": prefs,
             "sheet_paths": cli._sheet_paths(sheets, facts), "sheet_ids": cli._sheet_ids(sheets, facts),
             "overlays": config.overlays}
    digests = {}
    for path in sorted(prepared.chrome.rglob("*")):
        if path.is_file() and path != prepared.chrome / install.MANIFEST_NAME:
            digest = install._digest(path)
            if not digest:
                raise ValueError(f"could not read {path}")
            digests[path.relative_to(work).as_posix()] = digest
    return prepared, extra, digests


def _check_profile(profile):
    chrome = profile / "chrome"
    if chrome.is_symlink() or (profile / "user.js").is_symlink() or any(
            path.is_symlink() for path in chrome.rglob("*")):
        raise ValueError("profile chrome/ or user.js uses symbolic links. "
                         "Keep one tool in charge of these files")
    manifest = install.read_manifest(profile)
    if chrome.exists() and not manifest and (
            not chrome.is_dir()
            or any(p.name.lower() not in install.OS_LITTER for p in chrome.iterdir())):
        raise ValueError("unmanaged chrome/ found. Review it and use fxcss adopt or install first")
    if manifest and (not manifest["files"] or
                     any(not isinstance(name, str) or not name.startswith("chrome/")
                         or install.safe_theme_path(profile, name) is None
                         or not re.fullmatch("[0-9a-f]{64}", str(manifest["digests"].get(name)))
                         for name in manifest["files"])):
        raise ValueError("incomplete install manifest. Cannot verify local edits")
    if manifest:
        for key in ("sheet_ids", "pref_files", "overlays"):
            values = manifest.get(key, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError(f"invalid {key} in install manifest")
        if not isinstance(manifest.get("user_js_block", ""), str):
            raise ValueError("invalid user.js block in install manifest")
        source = manifest.get("source")
        if not isinstance(source, dict) or any(
                source.get(k) is not None and not isinstance(source.get(k), str)
                for k in ("kind", "host", "owner", "name", "ref", "ref_kind", "resolved", "path")):
            raise ValueError("invalid source in install manifest")
        adopted = manifest.get("adopted")
        if adopted is not None:
            if not isinstance(adopted, dict):
                raise ValueError("invalid adopted record in install manifest")
            differing = adopted.get("differing")
            if differing is not None and (not isinstance(differing, list)
                                          or not all(isinstance(v, str) for v in differing)):
                raise ValueError("invalid adopted record in install manifest")
        layout_rec = manifest.get("layout")
        if layout_rec is not None and not isinstance(layout_rec, dict):
            raise ValueError("invalid layout in install manifest")
    return manifest or {}


def _layout_text(record):
    if not isinstance(record, dict) or not record.get("kind"):
        return "(none)"
    bits = [str(record["kind"])]
    for key in ("subpath", "entry"):
        if record.get(key):
            bits.append(f"{key}={record[key]}")
    return ", ".join(bits)


def _diff(profile, prepared, source, extra, digests):
    """Return the actual changes and anything that blocks a safe swap."""
    old = _check_profile(profile)
    changes, blocked = [], []
    old_source = old.get("source", {})

    def label(src):
        if src.get("kind") == "local":
            return _text(src.get("path"), "installed source")
        if not src:
            return "(none)"
        if src.get("kind") not in fetch.REMOTE_KINDS:
            return str(src.get("kind") or "(unknown)")
        return (f"{src.get('host') or 'github.com'}/{src.get('owner')}/{src.get('name')}"
                f"@{src.get('ref')} ({src.get('resolved')})")

    def change(field, before, after):
        if before != after:
            changes.append(f"~ {field}: {before} -> {after}")

    new_resolved = (source.get("resolved") or "").lower()
    old_resolved = (old_source.get("resolved") or "").lower()
    same_remote_repo = (
        old_source.get("kind") in fetch.REMOTE_KINDS
        and old_source.get("kind") == source.get("kind")
        and (old_source.get("host") or "github.com") == (source.get("host") or "github.com")
        and old_source.get("owner") == source.get("owner")
        and old_source.get("name") == source.get("name")
    )
    same_commit_pin = (
        same_remote_repo
        and bool(re.fullmatch("[0-9a-f]{40}", new_resolved))
        and old_resolved == new_resolved
        and (source.get("ref") or "").lower() == new_resolved
    )
    if old and not same_commit_pin:
        change("theme", label(old_source), label(source))
    if old and same_remote_repo:
        change("tracking", old_source.get("ref_kind"), source.get("ref_kind"))
    for key, title in (("sheet_ids", "options"), ("pref_files", "preferences"),
                       ("overlays", "personal CSS")):
        change(title, ", ".join(old.get(key, [])) or "(none)", ", ".join(extra[key]) or "(none)")
    change("lock", "on" if old.get("configuration_locked") else "off",
           "on" if extra["configuration_locked"] else "off")
    if old:
        change("layout", _layout_text(old.get("layout")), _layout_text(extra["layout"]))

    moved = install.drift(profile, old)
    additions = install.user_additions(profile, old, moved=moved)
    keep = install.preservation_plan(profile, additions["files"], prepared.chrome)
    for name in keep["collisions"] + additions["skipped"]:
        blocked.append(f"cannot preserve {name}")
    for name in install.local_changes(profile, old, moved=moved):
        blocked.append(f"edited locally: {name}")
    existing = set(old.get("files", []))
    for name in sorted(existing | set(digests)):
        path = profile / name
        if name in keep["carry"]:
            continue
        if name not in digests:
            changes.append(f"- {name}")
        elif name not in existing or not path.is_file():
            changes.append(f"+ {name}")
        elif install._digest(path) != digests[name]:
            changes.append(f"~ {name}")
    user_js = profile / "user.js"
    current = install.read_prefs(user_js) if user_js.exists() else ""
    before = old.get("user_js_block")
    if install.user_js_with_block(current, prepared.block) != current:
        names = install.pref_names(prepared.block)
        removed = [key for key in install.pref_names(before or "") if key not in names]
        changes.append("~ user.js (fxcss block): " + ", ".join(names))
        if removed:
            changes.append("- user.js preferences: " + ", ".join(removed))
        # Never replace a hand-edited block during unattended setup. Text
        # outside the block belongs to the user and survives the install.
        markers = [line.strip() for line in current.splitlines()
                   if line.strip() in (install.BLOCK_BEGIN, install.BLOCK_END)]
        if markers and (markers != [install.BLOCK_BEGIN, install.BLOCK_END] or
                        not before or install.user_js_with_block("", before).rstrip("\n")
                        not in current.replace("\r\n", "\n")):
            remedy = " (remove the block or run fxcss uninstall first)" if not before else ""
            blocked.append(f"edited or unrecognised fxcss block in user.js{remedy}")
    return changes, blocked


def _show_changes(changes, verbose):
    files = [line for line in changes if line[2:].startswith("chrome/")]
    if verbose or len(files) <= 12:
        for line in changes:
            print("  " + install._printable(line))
        return
    for line in changes:
        if not line[2:].startswith("chrome/"):
            print("  " + install._printable(line))
    counts = [sum(line.startswith(op) for line in files) for op in "+~-"]
    print(f"  chrome/  {counts[0]} added, {counts[1]} changed, {counts[2]} removed "
          "(--verbose lists all files)")


def _reconcile(args, config, path, work):
    from . import cli
    base = path.parent
    lock_path = path.with_name(path.name + ".lock")
    locking = args.cmd == "lock"
    if lock_path.is_symlink() and not lock_path.exists():
        raise ValueError(f"broken lockfile link: {lock_path}")
    lock = None if locking or not lock_path.exists() else _read(lock_path)
    profile = None
    if not locking:
        picked = _profile(args.profile, name=config.profile)
        profile = Path(picked["path"]).resolve()
        if not profile.is_dir():
            raise ValueError(f"Firefox profile directory does not exist: {profile}")
    if config.repo:
        remote, target = _remote(config, lock)
        if locking:
            _write_lock(lock_path, remote)
            return 0
    else:
        remote, target = None, None
    root, theme_id, source = _acquire(config, base, work, remote, target)
    if not locking and (_is_same_or_inside(path, profile)
                        or _is_same_or_inside(root, profile)
                        or _is_same_or_inside(profile, root)):
        raise ValueError("keep the configuration and source outside the target profile")
    prepared, extra, digests = _prepare(config, path, lock_path, work, root, profile=profile)
    if config.path and (locking or lock is not None):
        snapshot = json.dumps([digests, prepared.block, extra], sort_keys=True).encode()
        local = {"path": config.path, "sha256": hashlib.sha256(snapshot).hexdigest()}
        if locking:
            _write_lock(lock_path, local)
            return 0
        if lock != local:
            raise ValueError("local theme differs from its lock. Review changes and run fxcss lock")
    extra["configuration_locked"] = lock is not None
    print(f"Profile  {install._printable(picked['name'])}")
    print(f"Theme    {install._printable(theme_id)}")
    if config.repo:
        print(f"Commit   {source['resolved']}")
    changes, blocked = _diff(profile, prepared, source, extra, digests)
    _show_changes(changes, args.verbose)
    for note in prepared.notes:
        print("  ! " + install._printable(note))
    if blocked:
        for reason in blocked:
            print("  ! " + install._printable(reason), file=sys.stderr)
        raise ValueError("resolve the conflicts before applying")
    if not changes:
        print("Already configured. No changes.")
        return 0
    if args.cmd == "plan":
        print("Profile unchanged. Run fxcss apply with this configuration to proceed.")
        return 0
    if args.check:
        return 1
    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("CI")
    if not cli._confirm("Apply these changes?", interactive, args.yes):
        print("Nothing changed.")
        return 1
    if _diff(profile, prepared, source, extra, digests) != (changes, []):
        raise ValueError("profile changed during review. Run fxcss plan again")
    installed = install.install_theme(root, profile, theme_id, source=source, extra=extra,
                                      prepared=prepared)
    if installed["backup"]:
        print(f"Backup   {installed['backup']}")
    print("Applied. Restart Firefox to see the changes.")
    return 0


def run(args):
    try:
        if args.cmd == "export":
            return _export(args)
        home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        path = (args.file or args.config or home / "fxcss" / "theme.toml").expanduser().resolve()
        config = _config(_read(path))
        with tempfile.TemporaryDirectory(prefix="fxcss-config-") as td:
            return _reconcile(args, config, path, Path(td))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
