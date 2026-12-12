#!/usr/bin/env python3
"""Generate CI workflows for a theme repository: the machinery behind
`fxcss init`.

The templates ship inside the package, so a `pipx install fxcss` user gets
them without ever visiting the repository. Per-theme placeholders are filled in
automatically, avoiding the hand-editing that used to trip people up:

* the fxcss version pin (a PyPI release, or a Git commit via `--toolkit-ref`)
* a bounded filename pattern for optional stylesheet screenshots, including
  variants added after the workflows were generated, next to the standard
  views, their titles and their categories from capture.VIEWS
* the theme directory when generating for a subfolder (`--subpath`)
* the showcase URL, taken from the repository's origin remote
* the PR preview's settings: which optional stylesheets to capture, which
  views to show, the smallest change worth picturing, and the oldest Firefox
  the theme supports (also used by the Firefox watch)
"""

import json
import math
import re
import subprocess
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, capture, core

PREVIEW_DEFAULTS = {"variants": "all", "views": "", "min_changed_percent": "0",
                    "oldest_firefox": "esr"}

PREVIEW_FILES = ("pr-preview.yml", "pr-preview-publish.yml", "pr-preview-cleanup.yml")
WATCH_FILE = "firefox-watch.yml"
SHOWCASE_FILE = "showcase.yml"
PREVIEWS_FILE = "readme-previews.yml"


def variant_alternation(slugs):
    """Admit safe variant slugs, including options introduced by future PRs."""
    return "|variant-[a-z0-9][a-z0-9+-]{0,159}"


def view_alternation():
    """The standard view names, enumerated for the publish allowlist."""
    def keys(views):
        names = [view.key for view in views]
        assert all(re.fullmatch(r"[0-9]{2}-[a-z0-9-]+", name) for name in names)
        return "|".join(names)
    return (f"(?:light|dark)-(?:{keys(capture.SCHEME_VIEWS)})"
            f"|extra-(?:{keys(capture.EXTRA_VIEWS)})")


def view_table():
    """Title and category per view, as a JavaScript object literal."""
    return json.dumps({f"{'scheme' if view.schemes else 'extra'}:{view.key}":
                       [view.title, view.category] for view in capture.VIEWS},
                      ensure_ascii=False, separators=(",", ":"))


def https_repo_url(remote):
    """Normalise a git remote to a browsable https URL, or None."""
    if not remote:
        return None
    remote = remote.strip()
    if re.search(r"[\s\x00-\x1f\x7f]", remote):
        return None
    # Turn the scp spelling into a URL before parsing it as an SSH transport.
    match = re.fullmatch(r"git@([^:]+):(.+)", remote)
    if match:
        remote = f"ssh://git@{match.group(1)}/{match.group(2)}"
    try:
        url = urlsplit(remote)
        host, port = url.hostname, url.port
    except ValueError:
        return None
    path = url.path.rstrip("/").removesuffix(".git").lstrip("/")
    if url.scheme not in ("https", "http", "ssh") or not host or not path:
        return None
    if url.scheme == "ssh" and (url.query or url.fragment):
        return None
    if ":" in host:
        host = f"[{host}]"
    # Rebuild the authority from public components only. HTTP ports can be
    # web ports; SSH usernames and ports belong solely to the transport.
    scheme = "https" if url.scheme == "ssh" else url.scheme
    if port is not None and url.scheme != "ssh":
        host += f":{port}"
    return f"{scheme}://{host}/{path}"


def detect_repo_url(theme: Path):
    try:
        raw = subprocess.run(
            ["git", "-C", str(theme), "config", "--get", "remote.origin.url"],
            capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        raw = ""
    return https_repo_url(raw)


def preview_settings(theme: Path, variants="all", views="", min_changed_percent=0.0,
                     oldest_firefox="esr"):
    """Validate PR preview settings now, not on the first pull request.

    Returns the strings written into the workflows' env blocks.
    """
    from .support import parse_oldest
    variants = (variants or "").strip()
    chosen = core.parse_variant_spec(variants, core.find_variant_sheets(theme))
    patterns = capture.parse_view_patterns(views or "")
    capture.select_views(capture.expected_views(chosen), patterns)
    if not math.isfinite(min_changed_percent) or not 0 <= min_changed_percent <= 100:
        raise ValueError("--min-changed-percent must be a number from 0 to 100")
    oldest = (oldest_firefox or "").strip()
    return {"variants": variants, "views": ",".join(patterns or []),
            "min_changed_percent": f"{min_changed_percent:g}",
            "oldest_firefox": str(parse_oldest(oldest)) if oldest else ""}


def _yaml_quoted(value):
    """Body of a single-quoted YAML scalar, which the template supplies the quotes for."""
    if "\n" in value or "\r" in value:
        raise ValueError("workflow settings must be a single line")
    return value.replace("'", "''")


def _theme_commands(text, theme_dir):
    """Point every fxcss command in a template at a nested theme folder.

    Workflows check the repository out as `head`, `base` or `.`; a theme
    that lives at `<repo>/<theme_dir>` needs each of those followed by the
    folder. Done by targeted substitution rather than a template variable so
    the templates stay readable YAML when the theme is at the root.
    """
    if not theme_dir:
        return text
    if any(ord(c) < 32 for c in theme_dir) or "${{" in theme_dir:
        raise ValueError("theme path cannot contain control characters or Actions expressions")
    def quote(value):
        return "'" + value.replace("'", "'\\''") + "'"
    def target(match):
        option, checkout = match.group(1), match.group(2)
        path = theme_dir if checkout == "." else f"{checkout}/{theme_dir}"
        return f"--{option} {quote(path)}"
    text = re.sub(r"--(theme|head|base) (head|base|\.)(?=\s|$)", target, text)
    text = text.replace('--base "$before"', '--base "$before"/' + quote(theme_dir))
    text = text.replace("fxcss audit --no-colour", f"fxcss audit --theme {quote(theme_dir)} --no-colour")
    text = text.replace("fxcss shot --out", f"fxcss shot --theme {quote(theme_dir)} --out")
    # Shell quoting alone does not protect a YAML plain scalar containing
    # ": ". Give inline commands their own block before inserting such paths.
    text = re.sub(r"(?m)^([ \t]*)run: (fxcss[^\n]*)$",
                  lambda m: f"{m[1]}run: |\n{m[1]}  {m[2]}", text)
    return text


def render_template(text, version, variant_alt, repo_url, preview=None, theme_dir="",
                    toolkit_ref=None):
    preview = {**PREVIEW_DEFAULTS, **(preview or {})}
    text = text.replace("__FXCSS_PREVIEW_VARIANTS__", _yaml_quoted(preview["variants"]))
    text = text.replace("__FXCSS_PREVIEW_VIEWS__", _yaml_quoted(preview["views"]))
    text = text.replace("__FXCSS_PREVIEW_MIN_PERCENT__",
                        _yaml_quoted(preview["min_changed_percent"]))
    text = text.replace("__FXCSS_PREVIEW_OLDEST__", _yaml_quoted(preview["oldest_firefox"]))
    text = text.replace("__FXCSS_VERSION__", version)
    text = text.replace("__FXCSS_VIEW_ALT__", view_alternation())
    text = text.replace("__FXCSS_VARIANT_ALT__", variant_alt)
    text = text.replace("__FXCSS_VIEW_TABLE__", view_table())
    text = text.replace("__FXCSS_CATEGORIES__", json.dumps(list(capture.CATEGORIES)))
    repo_url = repo_url or "https://example.com"
    # Quote scalar defaults separately from the folded DEFAULT_URLS block.
    text = text.replace("'__FXCSS_REPO_URL__'", f"'{_yaml_quoted(repo_url)}'")
    text = text.replace("__FXCSS_REPO_URL__", repo_url)
    if toolkit_ref:
        if not re.fullmatch(r"[0-9a-fA-F]{40}", toolkit_ref):
            raise ValueError("--toolkit-ref must be a full 40-character commit SHA")
        text = text.replace('fxcss[images]==${{ env.FXCSS_VERSION }}',
                            f"fxcss[images] @ git+https://github.com/AdamXweb/fxcss.git@{toolkit_ref.lower()}")
    return _theme_commands(text, theme_dir)


def _template(name):
    return (resources.files("fxcss") / "templates" / name).read_text(encoding="utf-8")


def repository_root(theme: Path):
    """The git top level `theme` sits in, or `theme` itself outside git.

    Workflows only run from `.github/workflows` at the repository root, so
    a theme kept in a subfolder (NewFox/profile, firefox/) must have its
    workflows written there and pointed back at the folder.
    """
    try:
        raw = subprocess.run(
            ["git", "-C", str(theme), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return Path(theme)
    top = raw.stdout.strip()
    if raw.returncode != 0 or not top:
        return Path(theme)
    top = Path(top)
    try:
        Path(theme).resolve().relative_to(top.resolve())
    except ValueError:
        return Path(theme)
    return top


def write_workflows(theme: Path, variant_slugs, watch=False, showcase=False,
                    previews=False, force=False, version=None, preview=None,
                    repo_root=None, toolkit_ref=None):
    """Write the chosen workflows into <repo_root>/.github/workflows.

    `repo_root` defaults to the theme itself; when the theme is a folder
    inside the repository, the workflows go to the repository root and every
    fxcss command in them is pointed at the folder. Preview triggers cover all
    repository changes, including dependencies outside the theme folder.

    Returns (written, skipped) lists of paths relative to `repo_root`.
    Existing files are never overwritten unless force is set -- a repo's
    workflows may carry local edits, and clobbering them silently would be
    worse than making someone pass --force.
    """
    version = version or __version__
    alt = variant_alternation(variant_slugs)
    repo_url = detect_repo_url(theme)
    theme = Path(theme)
    repo_root = Path(repo_root) if repo_root else theme
    try:
        theme_dir = theme.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        theme_dir = ""
    theme_dir = "" if theme_dir == "." else theme_dir

    wanted = list(PREVIEW_FILES)
    if watch:
        wanted.append(WATCH_FILE)
    if showcase:
        wanted.append(SHOWCASE_FILE)
    if previews:
        wanted.append(PREVIEWS_FILE)

    outdir = repo_root / ".github" / "workflows"
    outdir.mkdir(parents=True, exist_ok=True)

    written, skipped = [], []
    for name in wanted:
        target = outdir / name
        rel = target.relative_to(repo_root)
        if target.exists() and not force:
            skipped.append(rel)
            continue
        target.write_text(render_template(_template(name), version, alt, repo_url, preview,
                                          theme_dir=theme_dir, toolkit_ref=toolkit_ref),
                          encoding="utf-8")
        written.append(rel)
    return written, skipped


def new_theme(target: Path):
    """Copy the starter theme into target. Returns the files created.

    The starter is the same theme this repo's CI renders on every push, so a
    scaffold is never something that "should" work -- it is the exact tree the
    determinism and sensitivity checks run against.
    """
    root = resources.files("fxcss") / "templates" / "starter"
    if target.exists():
        if not target.is_dir():
            raise FileExistsError(f"{target} exists and is not a directory")
        if any(target.iterdir()):
            raise FileExistsError(f"{target} exists and is not empty")
    created = []

    def copy_dir(source, prefix):
        for entry in source.iterdir():
            rel = prefix / entry.name
            if entry.is_dir():
                copy_dir(entry, rel)
            elif entry.is_file():
                dest = target / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(entry.read_text(encoding="utf-8"), encoding="utf-8")
                created.append(rel)

    copy_dir(root, Path())
    return sorted(created)


BADGE = ("[![theme previews by fxcss]"
         "(https://img.shields.io/badge/theme%20previews-fxcss-ff7139)]"
         "(https://github.com/AdamXweb/fxcss)")


def next_steps(written, skipped, variant_slugs, watch, showcase, previews=False,
               preview=None):
    """Human instructions for what was generated. Returned, not printed, so it
    is unit-testable and the CLI owns all output."""
    cfg = {**PREVIEW_DEFAULTS, **(preview or {})}
    pr_preview_skipped = any(Path(p).name == "pr-preview.yml" for p in skipped)
    lines = []
    if written:
        lines.append("Wrote:")
        lines += [f"  {p}" for p in written]
    if skipped:
        lines.append("Left alone (already exist; rerun with --force to replace):")
        lines += [f"  {p}" for p in skipped]
    if pr_preview_skipped:
        lines.append("Existing pr-preview.yml settings were kept; variant filenames "
                     "and PNG headers are validated before publishing.")
    else:
        variants_cfg = (cfg.get("variants") or "").strip()
        if variants_cfg.lower() == "all":
            lines.append("New optional stylesheets are included automatically; variant filenames "
                         "and PNG headers are validated before publishing.")
        elif variants_cfg:
            lines.append(f"PR previews capture only the selected optional stylesheets "
                         f"({variants_cfg}); variant filenames and PNG headers are "
                         f"validated before publishing.")
        else:
            lines.append("Optional stylesheet captures are disabled in pr-preview.yml "
                         "(FXCSS_VARIANTS=''); PNG headers are validated before publishing.")
    lines += [
        "",
        "Worth knowing before the first pull request:",
        "  - The preview comment only starts appearing once these files are on",
        "    your default branch: workflow_run always uses the default-branch copy.",
        "  - A first-time contributor's run waits for your 'Approve and run",
        "    workflows' click. That is GitHub policy, not a misconfiguration.",
        "  - Images are published to an orphan ci-previews branch and cleaned up",
        "    on pushes to main/master (and weekly for PRs closed without merging).",
        "  - What the preview captures and shows (optional stylesheets, views and",
        "    the smallest change worth picturing) is set at the top of",
        "    pr-preview.yml; edit it there or rerun init with --force.",
    ]
    if pr_preview_skipped:
        lines += [
            "  - If FXCSS_OLDEST_FIREFOX is set in pr-preview.yml, each comment",
            "    opens by saying whether merging drops styling for an older Firefox.",
        ]
    elif (oldest := (cfg.get("oldest_firefox") or "").strip()):
        label = "default: the current ESR" if oldest.lower() == "esr" else oldest
        lines += [
            "  - Each comment opens by saying whether merging drops styling for an",
            f"    older Firefox, back to FXCSS_OLDEST_FIREFOX ({label}).",
        ]
    if watch:
        lines += [
            "  - firefox-watch runs Mondays. Enable 'Allow GitHub Actions to create",
            "    and approve pull requests' in Settings -> Actions -> General so",
            "    confident fixes can open PRs.",
        ]
    if showcase:
        lines.append("  - showcase publishes to a `showcase` branch on each release.")
    if previews:
        lines += [
            "  - readme-previews renders every view and variant on pushes to",
            "    main/master and force-pushes them to a `previews` branch,",
            "    for a README that keeps its own screenshots current. Embed them as",
            "    https://raw.githubusercontent.com/<owner>/<repo>/previews/<view>.png",
        ]
    lines += [
        "",
        "If you would like to say so in your README:",
        f"  {BADGE}",
    ]
    return "\n".join(lines)
