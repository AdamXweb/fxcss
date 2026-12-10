#!/usr/bin/env python3
"""Which of a theme's optional stylesheets can be used together.

Themes ship their options as separate sheets in ``custom/``, and installing
two is just two ``@import``s. Nothing warns anyone that some pairs are
alternatives rather than additions: install two colour themes and the later
import silently wins outright, leaving a browser that looks like neither the
one that was picked nor the one before it.

The check here is a measurement, not a guess. Two sheets are alternatives when
they set **the same properties on the same selectors** -- which is provable
from their text and true regardless of what they are called. WhiteSur's colour
themes each redefine the same 118 custom properties on ``:root``; its
``compact-tabs`` shares none of them with any of them.

Deliberately *not* done by name. `theme-blue` and `theme-red` look like a
family, but a prefix is a convention rather than a fact: a theme shipping
`theme-blue` and `theme-compact` would be told those clash when they compose
perfectly well, and a pair named `dark.css` and `nord.css` would be missed.
The same reasoning keeps a hardcoded table of known themes out of `audit`.

**Known limit.** This sees declarations, so it catches sheets that fight over
the same property. Two sheets that rearrange the same area through different
selectors -- WhiteSur's `tabs-swapclose` and `windows-swapclose` both move a
close button, sharing almost no declarations -- are invisible to it, and
`fxcss tweaks --combo a+b` is what proves those: if a+b renders identically to
b alone, a was overridden. This never reports such a pair, and never claims a
pair it passes is safe; it reports what it can prove.
"""

import re
from pathlib import Path
from .style import plural as _pl, rgb as _rgb

# One sheet being ~entirely overridden by another is what "alternatives"
# means. Below this they are reported as overlapping, which is ordinary --
# two options touching one shared variable is not a reason to refuse.
EXCLUSIVE_SHARE = 0.8

WHITESPACE = re.compile(r"\s+")
COMMENT_OR_STRING = re.compile(
    r'/\*.*?(?:\*/|\Z)'
    r'|"[^"\\\n]*(?:\\.[^"\\\n]*)*(?:"|(?=\n)|\\?\Z)'
    r"|\'[^\'\\\n]*(?:\\.[^\'\\\n]*)*(?:\'|(?=\n)|\\?\Z)",
    re.S)


def _strip_comments(text):
    return COMMENT_OR_STRING.sub(
        lambda m: " " if m.group(0).startswith("/*") else m.group(0), text)


def _tidy(text):
    return WHITESPACE.sub(" ", text).strip()


def _tidy_selector(text):
    """A selector in one spelling, so two sheets can be compared at all.

    `.a>.b` and `.a > .b` address the same element, and themes are written by
    different hands; comparing them as text would miss the overlap. Only
    combinators at the top level are spaced out -- the `~=` of an attribute
    selector and the `+` of `:nth-child(2n+1)` are not combinators, and
    pulling those apart would invent selectors that match nothing.
    """
    out, depth = [], 0
    quote = None
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        if quote:
            out.append(char)
            if char == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if char == quote or char == "\n":
                quote = None
            i += 1
            continue
        if char == "\\" and i + 1 < n:
            out.append(char)
            out.append(text[i + 1])
            i += 2
            continue
        if char in "\"'":
            quote = char
        elif char in "([":
            depth += 1
        elif char in ")]":
            depth = max(depth - 1, 0)
        elif char in ">+~" and depth == 0:
            # `~=` never reaches here: it only occurs inside [ ], where depth
            # is above zero.
            out.append(f" {char} ")
            i += 1
            continue
        out.append(char)
        i += 1
    return _tidy("".join(out))


def _split_selectors(rule):
    """Split a selector list on top-level commas, respecting (), [], escapes and strings."""
    parts, buf, depth, quote = [], [], 0, None
    i, n = 0, len(rule)
    while i < n:
        char = rule[i]
        if quote:
            buf.append(char)
            if char == "\\" and i + 1 < n:
                buf.append(rule[i + 1])
                i += 2
                continue
            if char == quote or char == "\n":
                quote = None
        elif char == "\\" and i + 1 < n:
            buf.append(char)
            buf.append(rule[i + 1])
            i += 2
            continue
        elif char in "\"'":
            quote = char
            buf.append(char)
        elif char in "([":
            depth += 1
            buf.append(char)
        elif char in ")]":
            depth = max(depth - 1, 0)
            buf.append(char)
        elif char == "," and depth == 0:
            sel = _tidy_selector("".join(buf))
            if sel:
                parts.append(sel)
            buf = []
        else:
            buf.append(char)
        i += 1
    sel = _tidy_selector("".join(buf))
    if sel:
        parts.append(sel)
    return tuple(parts)


def _push_rule(stack, header):
    if not header or header.startswith("@"):
        stack.append([_tidy(header) if header else "", (), None])
        return
    stack.append(["style " + _tidy_selector(header), _split_selectors(header), None])


def _record(out, stack, buffer):
    """File one declaration under every selector the open rule names.

    Only inside a style rule: a `;` directly inside an @media block is a
    stray, and one at the top level is an @import or @namespace.
    """
    if not stack:
        return
    frame = stack[-1]
    selectors = frame[1]
    if not selectors:
        return
    text = _tidy("".join(buffer))
    if not text or ":" not in text:
        return
    prop, _, value = text.partition(":")
    prop, value = _tidy(prop), _tidy(value)
    if not prop or not value:
        return
    context = frame[2]
    if context is None:
        context = tuple(entry[0] for entry in stack[:-1])
        frame[2] = context
    for selector in selectors:
        out[(context, selector, prop)] = value


def declarations(text):
    """Every declaration in a stylesheet, keyed by where it lands.

    Returns {(ancestor context, selector, property): value}. Parent selectors
    are retained without expanding nesting, so equivalent flattened rules
    may not compare equal. Hand-rolled rather than a CSS parser: the answer
    needed is "does this sheet set that, there",
    which needs brace and quote tracking and nothing else. Anything it cannot
    make sense of is skipped rather than guessed at -- a missed declaration
    weakens a warning, an invented one produces a false refusal.
    """
    text = _strip_comments(text)
    out, stack, buffer = {}, [], []
    quote = None
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        if quote:
            buffer.append(char)
            if char == "\\" and i + 1 < n:
                buffer.append(text[i + 1])
                i += 2
                continue
            if char == quote or char == "\n":
                quote = None
            i += 1
            continue
        if char == "\\" and i + 1 < n:
            buffer.append(char)
            buffer.append(text[i + 1])
            i += 2
            continue
        if char in "\"'":
            quote = char
            buffer.append(char)
        elif char == "{":
            _push_rule(stack, _tidy("".join(buffer)))
            buffer = []
        elif char == "}":
            _record(out, stack, buffer)      # a last declaration may have no ;
            buffer = []
            if stack:
                stack.pop()
        elif char == ";":
            _record(out, stack, buffer)
            buffer = []
        else:
            buffer.append(char)
        i += 1
    return out


def read_declarations(path):
    """`declarations` for a file, empty when it cannot be read."""
    try:
        return declarations(Path(path).read_text(encoding="utf-8",
                                                 errors="replace"))
    except OSError:
        return {}


def overlap(first, second):
    """How much two sheets fight over the same ground.

    `first` and `second` are (name, declarations) pairs. Returns a dict with
    the shared and conflicting counts, what share of each sheet that is, and
    a few examples worth printing.

    Declarations both sheets set *identically* are shared but not conflicting:
    two options that happen to set the same border radius the same way are
    not alternatives, they simply agree.
    """
    (name_a, decls_a), (name_b, decls_b) = first, second
    shared = set(decls_a) & set(decls_b)
    conflicting = sorted(key for key in shared if decls_a[key] != decls_b[key])
    return {
        "a": name_a,
        "b": name_b,
        "shared": len(shared),
        "conflicting": len(conflicting),
        "declarations_a": len(decls_a),
        "declarations_b": len(decls_b),
        # How much of each sheet the other one covers. Shared ground, not
        # differing values: two palettes that both set all 122 of the same
        # properties are alternatives even where a few colours coincide, and
        # dividing by the conflicting count would rank the pair as mild
        # precisely when the two designs happen to agree.
        "share_a": len(shared) / (len(decls_a) or 1),
        "share_b": len(shared) / (len(decls_b) or 1),
        "examples": [
            {"selector": selector, "property": prop,
             "a": decls_a[key], "b": decls_b[key]}
            for key in conflicting[:3]
            for (_, selector, prop) in [key]
        ],
    }


HEX_COLOUR = re.compile(r"(#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8}))(?:\s*!important)?",
                        re.I)


def contested(sheets, _decls=None):
    """{sheet: {key: value}}: each sheet's declarations that some other sheet
    among `sheets` sets differently -- the part of it that the others would
    replace, or that would replace theirs."""
    decls = ({sheet: _decls[sheet] if sheet in _decls else read_declarations(sheet)
              for sheet in sheets}
             if _decls is not None else
             {sheet: read_declarations(sheet) for sheet in sheets})
    keys = set()
    for i, first in enumerate(sheets):
        for second in sheets[i + 1:]:
            a, b = decls[first], decls[second]
            keys |= {key for key in set(a) & set(b) if a[key] != b[key]}
    return {sheet: {k: v for k, v in decls[sheet].items() if k in keys} for sheet in sheets}


def is_colour(value):
    return bool(HEX_COLOUR.fullmatch(value))


def palettes(sheets, limit=4, apart=48, _decls=None, _contested=None):
    """Each sheet's most-used colours where it clashes with the others.

    `sheets` are paths; returns {path: [hex, ...]}, most-used first, at most
    `limit` each, from the declarations in `contested`. A colour within
    `apart` (RGB distance) of one already taken is skipped, so a palette's
    three near-identical background shades do not crowd out its text and
    accent colours. Only plain hex values are read: a preview that misread
    `var(--x)` or `color-mix()` would show a colour the theme never uses.
    """
    out = {}
    apart_sq = apart ** 2
    clashes = _contested if _contested is not None else contested(sheets, _decls=_decls)
    for sheet, decls in clashes.items():
        counts, order = {}, []
        for value in decls.values():
            match = HEX_COLOUR.fullmatch(value)
            if match:
                colour = match.group(1).lower()
                if colour not in counts:
                    order.append(colour)
                counts[colour] = counts.get(colour, 0) + 1
        taken, taken_rgb = [], []
        for colour in sorted(order, key=lambda c: -counts[c]):
            rgb = _rgb(colour)
            if all(sum((a - b) ** 2 for a, b in zip(rgb, t)) >= apart_sq for t in taken_rgb):
                taken.append(colour)
                taken_rgb.append(rgb)
            if len(taken) == limit:
                break
        out[sheet] = taken
    return out


def verdict(report):
    """What this pair is: "alternatives", "subsumed", "overlap" or "".

    alternatives  each sheet covers what the other does, so installing both
                  means the later one replaces the earlier one wholesale
    subsumed      one sheet is entirely inside the other, which keeps doing
                  its other work -- the smaller one is what stops mattering
    overlap       they disagree somewhere, but each still does its own job
    ""            nothing measurable between them

    Identical values are not a conflict: two options that set the same border
    radius the same way agree rather than compete, and combining them changes
    nothing.
    """
    if not report["conflicting"]:
        return ""
    big = max(report["share_a"], report["share_b"])
    small = min(report["share_a"], report["share_b"])
    if small >= EXCLUSIVE_SHARE:
        return "alternatives"
    if big >= EXCLUSIVE_SHARE:
        return "subsumed"
    return "overlap"


def exclusive(report):
    """Is this pair a choice rather than a combination?"""
    return verdict(report) == "alternatives"


def overridden(report):
    """For a `subsumed` pair, the sheet that stops mattering."""
    return report["a"] if report["share_a"] >= report["share_b"] else report["b"]


def conflicts(sheets, _decls=None):
    """Every overlapping pair among these sheets, worst first.

    `sheets` are paths. Pairs with nothing in common are left out entirely,
    so an empty result means "nothing to say", which is the common case.
    """
    parsed = [(Path(sheet).stem,
               _decls[sheet] if (_decls is not None and sheet in _decls)
               else read_declarations(sheet))
              for sheet in sheets]
    found = []
    for i, first in enumerate(parsed):
        for second in parsed[i + 1:]:
            report = overlap(first, second)
            if report["conflicting"]:
                found.append(report)
    return sorted(found, key=lambda r: (-max(r["share_a"], r["share_b"]),
                                        r["a"], r["b"]))


def describe(report):
    """One line saying what this pair does to each other."""
    kind = verdict(report)
    if kind == "alternatives":
        return (f"{report['a']} and {report['b']} are alternatives, not "
                f"additions: both set the same {report['shared']} "
                "declaration(s), so whichever loads last replaces the other "
                "entirely")
    if kind == "subsumed":
        loser = overridden(report)
        other = report["b"] if loser == report["a"] else report["a"]
        return (f"{loser} does nothing alongside {other}: every declaration "
                f"it makes is also made by {other}, which sets them "
                "differently")
    return (f"{report['a']} and {report['b']} disagree on "
            f"{_pl(report['conflicting'], 'declaration')}; the later one wins those")
