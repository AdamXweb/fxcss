"""Offline diagnostics for theme preference files."""

import re
import sys
import unicodedata
from bisect import bisect_right

from .checklist import discovered_pref_paths
from .install import PREF_STRING, _printable, _strip_js_comments
from .style import plural


# Consume standalone strings too, so examples embedded in a string value
# cannot be reported as declarations. Comments have already been masked.
PREF_CALL = re.compile(
    rf"(?P<call>(?<![\w.$])user_pref\s*\(\s*(?:{PREF_STRING})\s*,\s*"
    rf"(?:(?:{PREF_STRING})|true|false|(?:[+-]\s*)?[0-9]+)\s*\))"
    rf"\s*(?P<semicolon>;)?|(?:{PREF_STRING})", re.S)


def missing_semicolons(text):
    """Yield the line number, column and original source line of each insertion."""
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    for match in PREF_CALL.finditer(_strip_js_comments(text)):
        if match["call"] is None or match["semicolon"] is not None:
            continue
        offset = match.end("call")
        number = bisect_right(starts, offset)
        start = starts[number - 1]
        end = starts[number] - 1 if number < len(starts) else len(text)
        yield number, offset - start + 1, text[start:end]


def _preview(text):
    """Escape terminal controls and measure the printed line in display cells."""
    parts = []
    width = 0
    for char in text:
        if char == "\t":
            part = " " * (4 - width % 4)
        else:
            part = _printable(char)
        parts.append(part)
        if len(part) == 1 and unicodedata.east_asian_width(part) in ("W", "F"):
            width += 2
        elif not unicodedata.combining(char):
            width += len(part)
    return "".join(parts), width


def run(args):
    root = args.theme
    if not root.is_dir():
        print(f"error: theme directory does not exist: {_printable(str(root))}", file=sys.stderr)
        return 2
    paths = (dict.fromkeys(root / name for name in args.files)
             if args.files else discovered_pref_paths(root).values())
    count = 0
    errors = False
    for path in paths:
        label = _printable(str(path))
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            print(f"error: cannot read {label}: {_printable(str(exc))}", file=sys.stderr)
            errors = True
            continue
        for number, column, line in missing_semicolons(text):
            count += 1
            print(f"{label}:{number}:{column}: missing semicolon after user_pref")
            print(f"  {path.absolute().as_uri()}")
            preview, _ = _preview(line)
            _, indent = _preview(line[:column - 1])
            print(f"  {number} | {preview}")
            print(f"  {' ' * len(str(number))} | {' ' * indent}^ add ; here")
    if errors:
        return 2
    if not paths:
        print("No preference files found.")
    elif not count:
        print(f"No missing semicolons in {plural(len(paths), 'preference file')}.")
    return 1 if count else 0
