"""Run a theme's saved audit, capture and comparison settings together."""

import argparse
import contextlib
import hashlib
import json
import math
import shutil
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from . import capture, compare, core, __version__
from .fetch import VARIANT_DIRS


DEFAULTS = {
    "firefox": ["stable"],
    "variants": "all",
    "toolbar": None,
    "out": ".fxcss/checks",
    "baseline": None,
    "strict": True,
    "strict_vars": False,
    "max_changed_percent": None,
    "views": None,
    "min_changed_percent": None,
}


def overlaps(first, second):
    return first == second or first in second.parents or second in first.parents


def load_settings(args):
    theme = args.theme.resolve()
    if not (theme / "chrome/userChrome.css").is_file():
        raise ValueError(f"no chrome/userChrome.css under {theme}")
    config = args.config.resolve() if args.config else theme / ".fxcss.json"
    settings = dict(DEFAULTS)
    if args.config or config.exists():
        data = json.loads(config.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("check configuration must be a JSON object")
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise ValueError("unknown check setting(s): " + ", ".join(sorted(unknown)))
        settings.update(data)
    for key in DEFAULTS:
        value = getattr(args, key, None)
        if value is not None:
            settings[key] = str(value) if isinstance(value, Path) else value
    browsers = settings["firefox"]
    if isinstance(browsers, str):
        browsers = [browsers]
    if (not isinstance(browsers, list) or not browsers
            or any(not isinstance(v, str) or not v.strip() or "\n" in v or "\r" in v
                   for v in browsers) or len(set(browsers)) != len(browsers)):
        raise ValueError("firefox must be a browser name/path or a non-empty list of unique names/paths")
    settings["firefox"] = browsers
    if len({browser_key(v) for v in browsers}) != len(browsers):
        raise ValueError("firefox contains duplicate channel aliases")
    for key in ("strict", "strict_vars"):
        if not isinstance(settings[key], bool):
            raise ValueError(f"{key} must be true or false")
    for key in ("variants", "toolbar"):
        if settings[key] is not None and not isinstance(settings[key], str):
            raise ValueError(f"{key} must be a string or null")
    variants = core.parse_variant_spec(settings["variants"], core.find_variant_sheets(theme))
    if settings["toolbar"]:
        core.parse_toolbar_spec(settings["toolbar"])
    # Checked against the views this run will capture, before Firefox starts.
    settings["views"] = capture.parse_view_patterns(settings["views"])
    capture.select_views(capture.expected_views(variants), settings["views"])
    for key in ("max_changed_percent", "min_changed_percent"):
        value = settings[key]
        if value is not None and (type(value) not in (int, float)
                                  or not math.isfinite(value) or not 0 <= value <= 100):
            raise ValueError(f"{key} must be a number from 0 to 100, or null")
    threshold = settings["max_changed_percent"]
    if (threshold is not None and settings["min_changed_percent"] is not None
            and settings["min_changed_percent"] > threshold):
        raise ValueError("min_changed_percent must not exceed max_changed_percent: "
                         "a view could fail the check without being pictured")
    for key in ("out", "baseline"):
        value = settings[key]
        if key == "baseline" and value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} must be a non-empty path")
        value = Path(value).expanduser()
        value = (theme / value).resolve()
        if value == theme or value in theme.parents:
            raise ValueError(f"{key} must not contain or replace the theme directory")
        for folder in ("chrome", "configuration", *VARIANT_DIRS):
            if overlaps(value, theme / folder):
                raise ValueError(f"{key} must be separate from theme source directories")
        settings[key] = value
    if settings["baseline"] and overlaps(settings["baseline"], settings["out"]):
        raise ValueError("baseline and out must be separate directories")
    if args.update_baseline and settings["baseline"] is None:
        raise ValueError("--update-baseline requires a baseline path in .fxcss.json or --baseline")
    if threshold is not None and settings["baseline"] is None:
        raise ValueError("max_changed_percent requires a baseline path")
    return theme, settings


def browser_key(browser):
    # Paths can name two binaries with the same basename; never share their baseline.
    name = core.CHANNEL_ALIASES.get(browser.lower(), browser.lower())
    if name in core.CHANNEL_ORDER:
        return name
    return "firefox-" + hashlib.sha256(browser.encode("utf-8")).hexdigest()[:12]


def comparison_status(summary, threshold):
    if summary["only_in_base"]:
        return 1
    if threshold is not None:
        # A theme cannot add a standard view; one missing from the baseline was
        # made by an older fxcss, so there is nothing to compare it with yet.
        added = [v for v in summary["only_in_head"] if not capture.is_standard_view(v)]
        # Percent is rounded for display; even one changed pixel must exceed a
        # zero limit. Older summaries may have only the displayed percentage.
        # Use the configured decimal limit as a ratio so equality also survives
        # binary float rounding (e.g. 57/10000 pixels at a 0.57% limit).
        numerator, denominator = Decimal(str(threshold)).as_integer_ratio()

        def exceeds(view):
            if ("changed_pixels" in view and "total_pixels" in view
                    and view["total_pixels"] > 0):
                return (100 * view["changed_pixels"] * denominator
                        > numerator * view["total_pixels"])
            return view["percent"] > threshold

        if added or any(exceeds(v) for v in summary["views"]):
            return 1
    return 0


class CaptureProgress:
    """Keep the full capture log while showing completed views in the terminal."""

    def __init__(self, log, terminal, total):
        self.log, self.terminal, self.total = log, terminal, total
        self.count = 0
        self.pending = ""

    def write(self, data):
        written = self.log.write(data)
        self.pending += data
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if line.startswith("  captured "):
                self.count += 1
                name = line.removeprefix("  captured ").split(".png", 1)[0]
                print(f"  view {self.count}/{self.total}: {name} captured",
                      file=self.terminal, flush=True)
            elif line.startswith("  unsupported "):
                self.count += 1
                name, _, reason = line.removeprefix("  unsupported ").partition(": ")
                print(f"  view {self.count}/{self.total}: {name} unsupported ({reason})",
                      file=self.terminal, flush=True)
            elif line.startswith("  failed "):
                self.count += 1
                name, _, reason = line.removeprefix("  failed ").partition(": ")
                print(f"  view {self.count}/{self.total}: {name} failed ({reason})",
                      file=self.terminal, flush=True)
            elif line.startswith(("  note:", "  warning:")):
                print(line, file=self.terminal, flush=True)
        return written

    def flush(self):
        self.log.flush()


def read_coverage(path):
    if not path.is_file():
        return None
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) and isinstance(report.get("views"), dict) else None


def last_capture_error(path):
    if not path.is_file():
        return None
    for line in reversed(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        if line.strip().startswith("error:"):
            return line.strip().removeprefix("error:").strip()
    return None


def result_label(result):
    if result.get("interrupted"):
        return "interrupted"
    status = result["exit_code"]
    if status:
        return ("findings", "error")[status - 1]
    if result.get("comparison", {}).get("any_change"):
        return "passed; visual changes to review"
    if result.get("comparison_note") == "no baseline configured":
        return "passed; visual comparison not run"
    return "passed"


def environment_label(info):
    """Describe a capture with the fields that explain visual differences."""
    if not isinstance(info, dict):
        return "unknown environment"
    label = f"Firefox {info.get('version', 'unknown')} on {info.get('os', 'unknown')}"
    details = []
    if info.get("dpr") is not None:
        details.append(f"DPR {info['dpr']}")
    outer = info.get("outer")
    if isinstance(outer, (list, tuple)) and len(outer) == 2:
        details.append(f"window {outer[0]}×{outer[1]}")
    return label + (f" ({', '.join(details)})" if details else "")


def environment_differences(baseline, current):
    if not isinstance(baseline, dict) or not isinstance(current, dict):
        return []
    fields = (("version", "Firefox version"), ("os", "OS"),
              ("dpr", "DPR"), ("outer", "window size"))
    return [label for key, label in fields
            if baseline.get(key) is not None and current.get(key) is not None
            and baseline[key] != current[key]]


BASELINE_MARKER = ".fxcss-baseline.json"


def update_baseline(baseline, captures):
    """Stage a complete update and restore the previous baseline if activation fails."""
    if baseline.exists() and any(baseline.iterdir()):
        marker = baseline / BASELINE_MARKER
        data = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None
        if not isinstance(data, dict) or data.get("format") != 1:
            raise ValueError(f"refusing to replace an unmanaged baseline: {baseline}")
    baseline.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".fxcss-baseline-", dir=baseline.parent))
    stage, previous = work / "next", work / "previous"
    preserve_recovery = False
    try:
        if baseline.exists():
            shutil.copytree(baseline, stage)
        else:
            stage.mkdir()
        for key, source in captures.items():
            target = stage / key
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
        (stage / BASELINE_MARKER).write_text(
            json.dumps({"format": 1, "fxcss": __version__}) + "\n", encoding="utf-8")
        moved = False
        try:
            if baseline.exists():
                baseline.rename(previous)
                moved = True
            stage.rename(baseline)
        except BaseException:
            if moved:
                try:
                    previous.rename(baseline)
                except OSError as exc:
                    preserve_recovery = True
                    raise RuntimeError(f"restore failed; previous baseline kept at {previous}") from exc
            raise
    finally:
        if not preserve_recovery:
            shutil.rmtree(work)


def write_report(directory, settings, results, status, baseline_updated):
    interrupted = any(result.get("interrupted") for result in results)
    report = {
        "fxcss": __version__, "exit_code": status,
        "baseline_updated": baseline_updated,
        "interrupted": interrupted,
        "settings": {k: str(v) if isinstance(v, Path) else v for k, v in settings.items()},
        "browsers": results,
    }
    (directory / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if interrupted:
        overall = "interrupted"
    elif status == 0 and any(r.get("comparison", {}).get("any_change") for r in results):
        overall = "passed; visual changes to review"
    elif status == 0 and baseline_updated:
        overall = "passed; baseline updated"
    elif status == 0 and settings["baseline"] is None:
        overall = "passed; visual comparison not run"
    else:
        overall = ("passed", "findings", "error")[status]
    lines = ["# Theme check", "", f"Result: **{overall}**", ""]
    for result in results:
        label = result["firefox"].replace("|", "\\|").replace("<", "&lt;")
        lines += [f"## {label}", "", f"Result: **{result_label(result)}**", ""]
        key = result["key"]
        audit_code = result.get("audit_exit_code")
        audit_state = "not completed" if audit_code is None else ("passed", "findings", "error")[audit_code]
        coverage = result.get("coverage", {}).get("views", {})
        info = result.get("render_info") or result.get("coverage", {}).get("browser", {})
        baseline_info = result.get("baseline_info")
        if baseline_info is not None:
            lines += [f"Baseline: {environment_label(baseline_info)}  ",
                      f"Current: {environment_label(info)}", ""]
            differences = environment_differences(baseline_info, info or {})
            if differences:
                lines += ["Capture environments differ in " + ", ".join(differences)
                          + "; consider this when reviewing visual changes.", ""]
        elif info:
            lines += [environment_label(info), ""]
        captured_count = sum(isinstance(v, dict) and v.get("status") == "captured"
                             for v in coverage.values())
        unfinished_count = sum(isinstance(v, dict) and v.get("status") == "not_completed"
                               for v in coverage.values())
        partial_counts = [f"{captured_count} captured"]
        if unfinished_count:
            partial_counts.append(f"{unfinished_count} unfinished")
        capture_state = "complete" if result.get("captured") else (
            f"partial ({', '.join(partial_counts)})"
            if captured_count or unfinished_count else "not completed")
        lines += [f"Selector audit: **{audit_state}**", "",
                  f"Screenshot capture: **{capture_state}**", ""]
        if result.get("error"):
            lines += ["Error: " + result["error"].replace("<", "&lt;"), ""]
        if unfinished_count:
            lines += [f"{unfinished_count} views did not finish before the interruption.", ""]
        coverage_path = directory / key / "shots" / capture.REPORT
        if coverage_path.is_file():
            lines += [f"- [Screenshot coverage]({key}/shots/{capture.REPORT})"]
        for name, view in coverage.items():
            if isinstance(view, dict) and view.get("status") in ("unsupported", "failed"):
                lines += [f"- {view['status'].capitalize()} view `{name}`: "
                          f"{view.get('reason', 'no reason recorded')}"]
        for name in ("audit.txt", "capture.txt", "comparison.txt"):
            if (directory / key / name).exists():
                lines.append(f"- [{name}]({key}/{name})")
        if (directory / key / "fix.diff").exists():
            lines.append(f"- [Suggested selector patch]({key}/fix.diff)")
        image_paths = {path.stem: path for path in (directory / key / "shots").glob("*.png")}
        images = [image_paths.pop(name) for name in coverage if name in image_paths]
        images += sorted(image_paths.values())
        if images:
            partial = ", partial run" if not result.get("captured") else ""
            lines += [f"Captured views ({len(images)}{partial}):", ""]
            for path in images:
                title, mode = compare.title_for(path.stem)
                label = f"{title} ({mode})" if mode in ("light", "dark") else title
                lines += [f"- [{label} (`{path.stem}`)]({key}/shots/{path.name})"]
            lines.append("")
        if "comparison" in result:
            summary = result["comparison"]
            advisory = (summary["any_change"] and result["exit_code"] == 0)
            note = " (advisory; no configured limit was exceeded)" if advisory else ""
            shared = "selected" if settings["views"] else "shared"
            lines += [f"Visual comparison: **{len(summary['changed_views'])} changed "
                      f"of {len(summary['views'])} {shared} views{note}**.", ""]
            standard = [v for v in summary["only_in_head"] if capture.is_standard_view(v)]
            added = [v for v in summary["only_in_head"] if v not in standard]
            for heading, names in (("Added", added), ("Missing", summary["only_in_base"])):
                if names:
                    lines += [f"{heading} views: " + ", ".join(f"`{v}`" for v in names), ""]
            if standard:
                lines += ["Not in the baseline yet, so not compared: "
                          + ", ".join(f"`{v}`" for v in standard)
                          + ". Update the baseline with `--update-baseline` to include them.", ""]
            changes = summary.get("changes", [])
            if changes:
                lines += [f"Distinct changes: **{len(changes)}**, each pictured once:", ""]
                for change in changes:
                    views = change["views"]
                    shown = ", ".join(f"{compare.title_for(v)[0]} (`{v}`)" for v in views[:6])
                    more = f" and {len(views) - 6} more" if len(views) > 6 else ""
                    lines += [f"- {change['category']}: [{change['image']}]({key}/diff/{change['image']}) "
                              f"in {len(views)} view{'s' * (len(views) != 1)}: {shown}{more}"]
                lines += ["", "Every changed view:", ""]
            for view in summary["changed_views"]:
                title = view.get("title") or view["view"]
                lines += [f"- [{title} (`{view['view']}`): {view['percent']:.3f}% changed]"
                          f"({key}/diff/{view['image']})"]
            below = summary.get("below_threshold", [])
            if below:
                lines += ["", f"Changed by less than {summary['min_changed_percent']:g}% "
                          "and not pictured: " + ", ".join(
                              f"{v.get('title') or v['view']} (`{v['view']}`, {v['percent']:.3f}%)"
                              for v in below)]
            lines.append("")
        else:
            note = result.get("comparison_note", "not completed")
            if note in ("no baseline configured", "baseline update requested"):
                note = f"not run ({note})"
            lines += ["Visual comparison: **" + note + "**.", ""]
    if baseline_updated:
        lines += ["Baseline updated from this run's captures.", ""]
    elif settings["baseline"]:
        if any(r.get("error") == "check interrupted during baseline update" for r in results):
            lines += ["The baseline update was interrupted. Inspect the baseline directory "
                      "before running another update.", ""]
        elif interrupted:
            lines += ["The baseline was left unchanged. Run `fxcss check` again to finish the check.", ""]
        elif status == 2 and any("capture-coverage.json" in r.get("error", "")
                                 and str(settings["baseline"]) in r.get("error", "")
                                 for r in results):
            lines += ["The baseline was left unchanged. Create it with "
                      "`fxcss check --update-baseline` after reviewing these captures.", ""]
        elif status:
            lines += ["The baseline was left unchanged. Resolve the reported issue before updating it.", ""]
        else:
            lines += ["The baseline was left unchanged. Use `--update-baseline` to accept a successful capture run.", ""]
    (directory / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run(args):
    from . import cli, compare

    theme, settings = load_settings(args)
    settings["out"].mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="run-", dir=settings["out"]))
    results, captures = [], {}
    expected = capture.expected_views(core.parse_variant_spec(
        settings["variants"], core.find_variant_sheets(theme)))
    for browser in settings["firefox"]:
        key = browser_key(browser)
        dest = directory / key
        dest.mkdir()
        result = {"firefox": browser, "key": key, "exit_code": 0}
        results.append(result)
        print(f"Checking {browser}…", flush=True)
        phase = "browser setup"
        try:
            selected = browser
            if "/" in browser or "\\" in browser or browser.startswith("~"):
                selected = str((theme / Path(browser).expanduser()).resolve())
            binary = core.find_firefox(selected)
            result["binary"] = str(binary)
            phase = "selector audit"
            print("  selector audit: running", flush=True)
            with (dest / "audit.txt").open("w", encoding="utf-8") as log:
                with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                    result["audit_exit_code"] = cli.cmd_audit(argparse.Namespace(
                        theme=theme, firefox=str(binary), no_unused=False, all=False,
                        no_colour=True, patch=dest / "fix.diff", strict=settings["strict"],
                        strict_vars=settings["strict_vars"]))
            result["exit_code"] = result["audit_exit_code"]
            print(f"  selector audit: {('passed', 'findings', 'error')[result['audit_exit_code']]}",
                  flush=True)
            phase = "screenshot capture"
            print(f"  screenshot capture: {len(expected)} views requested", flush=True)
            with (dest / "capture.txt").open("w", encoding="utf-8") as log:
                progress = CaptureProgress(log, sys.stdout, len(expected))
                with contextlib.redirect_stdout(progress), contextlib.redirect_stderr(log):
                    code = cli.cmd_shot(argparse.Namespace(
                        theme=theme, firefox=str(binary), out=dest / "shots", url=[],
                        only_live=False, variants=settings["variants"], toolbar=settings["toolbar"]))
            coverage_path = dest / "shots" / capture.REPORT
            available_coverage = read_coverage(coverage_path)
            if available_coverage:
                result["coverage"] = available_coverage
            if code:
                cause = last_capture_error(dest / "capture.txt")
                raise RuntimeError("capture failed: " + (cause or "see capture.txt"))
            result["coverage"] = capture.validate_coverage(dest / "shots", expected)
            compare._captures(dest / "shots")
            result["captured"] = True
            view_states = [view["status"] for view in result["coverage"]["views"].values()]
            captured_count = view_states.count("captured")
            unsupported_count = view_states.count("unsupported")
            summary = f"{len(view_states)}/{len(expected)} views accounted for; {captured_count} captured"
            if unsupported_count:
                summary += f", {unsupported_count} unsupported"
            print(f"  screenshot capture: complete ({summary})", flush=True)
            info = dest / "shots/render-info.json"
            if info.exists():
                result["render_info"] = json.loads(info.read_text(encoding="utf-8"))
            captures[key] = dest / "shots"
            baseline = settings["baseline"]
            if args.update_baseline:
                result["comparison_note"] = "baseline update requested"
            elif baseline is None:
                result["comparison_note"] = "no baseline configured"
            else:
                phase = "visual comparison"
                print("  visual comparison: running", flush=True)
                result["baseline_info"] = capture.validate_coverage(baseline / key)["browser"]
                with (dest / "comparison.txt").open("w", encoding="utf-8") as log:
                    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                        code = compare.run(baseline / key, dest / "shots", dest / "diff", browser,
                                           settings["views"], settings["min_changed_percent"])
                if code:
                    raise RuntimeError("comparison failed; check the baseline path and comparison.txt. "
                                       "Use --update-baseline to create or replace a baseline")
                summary = json.loads((dest / "diff/summary.json").read_text(encoding="utf-8"))
                result["comparison"] = summary
                result["exit_code"] = max(result["exit_code"], comparison_status(
                    summary, settings["max_changed_percent"]))
                print(f"  visual comparison: {len(summary['changed_views'])} shared views changed",
                      flush=True)
        except KeyboardInterrupt:
            available_coverage = read_coverage(dest / "shots" / capture.REPORT)
            if available_coverage:
                result["coverage"] = available_coverage
            result.update(exit_code=2, interrupted=True,
                          error=f"check interrupted during {phase}; completed files are retained")
        except (OSError, ValueError, RuntimeError, SystemExit) as exc:
            result.update(exit_code=2, error=str(exc))
        print(f"  {browser}: {result_label(result)}", flush=True)
        if result.get("error"):
            print(f"  {result['error']}", flush=True)
        if result.get("interrupted"):
            break
    status = max(r["exit_code"] for r in results)
    updated = False
    if args.update_baseline and status == 0:
        try:
            update_baseline(settings["baseline"], captures)
            updated = True
        except KeyboardInterrupt:
            status = 2
            results[-1].update(exit_code=2, interrupted=True,
                               error="check interrupted during baseline update")
        except (OSError, ValueError, RuntimeError) as exc:
            status = 2
            results[-1].update(exit_code=2, error=f"baseline update failed: {exc}")
    write_report(directory, settings, results, status, updated)
    print(f"\nReport: {directory / 'report.md'}")
    print(f"Summary: {directory / 'summary.json'}")
    return status
