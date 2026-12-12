#!/usr/bin/env python3
"""Turn two sets of theme screenshots into before/after/diff images.

Reads a base/ and a head/ directory of PNGs produced by `fxcss shot`, compares
each matching view, and writes one stacked comparison image per view that
changed, plus a summary.json describing what changed and by how much.

Views that render identically are reported but not drawn -- the point is to put
the reviewer's eye straight on the difference. --views narrows the comparison
to matching captures, and --min-changed-percent reports a view whose change is
smaller than that share of its pixels without drawing it.

One change usually shows in many views: a restyled tab strip is in nearly
every full-window capture. So the changed regions are also grouped across
views into distinct changes, each drawn once (change-NN.png, cropped to the
change) with the views it appears in listed, and placed in the area of the UI
it is in (capture.CATEGORIES).

Usage:
    fxcss compare --base base/ --head head/ --out out/ --platform macos
"""

import argparse
import concurrent.futures
import fnmatch
import functools
import io
import json
import math
import os
import re
import sys
from collections import Counter, deque
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from . import capture
from .capture import parse_view_patterns, select_views, title_for  # noqa: F401

# Width each panel is normalised to. GitHub renders comment images at roughly
# 800px, so this stays sharp without making the comment enormous.
PANEL_WIDTH = 960
LABEL_HEIGHT = 34
GAP = 10
# Per-channel difference below this is treated as noise (antialiasing, subpixel
# text rendering) rather than a real change, unless it is a flat recolour.
NOISE_THRESHOLD = 24
# A slightly larger delta is noise only at an isolated antialiased edge with
# unchanged foreground/background neighbours, never on a line or a flat fill.
ANTIALIAS_MAX_DELTA = 32
# Noise varies from one pixel to the next. An area this many pixels across in
# which every pixel moved by one same amount is a recolour -- a toolbar a shade
# lighter -- so it counts from a far smaller difference than a lone pixel does.
# "The same" takes in amounts one level apart, which is all rounding does to a
# translucent surface over a backdrop that is not flat.
FLAT_SPAN = 5
FLAT_MIN_DELTA = 3
FLAT_SPREAD = 1
HIGHLIGHT = (255, 0, 128)

# Changes are found on a grid of CELL-pixel squares; two changed squares at
# most REGION_GAP empty squares apart belong to the same region. A view with
# more separate regions than MAX_REGIONS is treated as one change across it
# (a page shifted by a pixel, say) rather than dozens of tiny ones.
CELL = 8
REGION_GAP = 1
MAX_REGIONS = 8
# Two views share a change when the changed pixels in that region mostly
# coincide. Colour is ignored on purpose: the same rule renders in each
# palette's own colours, and every view stays listed with its own image.
SAME_CHANGE = 0.5
CHANGE_IMAGE = re.compile(r"change-\d{2,3}\.png\Z")

# Precomputed 256-entry lookup tables for Image.point(), avoiding Python
# lambda invocations on every threshold pass.
_LUT_NONZERO = [255 if v else 0 for v in range(256)]
_LUT_NOISE = [255 if v >= NOISE_THRESHOLD else 0 for v in range(256)]
_LUT_AA = [255 if NOISE_THRESHOLD <= v <= ANTIALIAS_MAX_DELTA else 0 for v in range(256)]
_LUT_FAINT = [255 if FLAT_MIN_DELTA <= v < NOISE_THRESHOLD else 0 for v in range(256)]
_LUT_MOVED = [255 if v >= FLAT_MIN_DELTA else 0 for v in range(256)]
_LUT_SPREAD = [255 if v <= FLAT_SPREAD else 0 for v in range(256)]
_NEIGHBOUR_KERNEL = ImageFilter.Kernel((3, 3), (1, 1, 1, 1, 0, 1, 1, 1, 1), scale=1)


def _open_rgb(path):
    with Image.open(path) as image:
        return image.convert("RGB")


@functools.lru_cache(maxsize=16)
def load_font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow: default font has no size argument
        return ImageFont.load_default()


def panel_size(size, width=PANEL_WIDTH):
    """The size an image of `size` is drawn at: the comment width, never larger."""
    if size[0] <= width:
        return size
    return (width, max(1, round(size[1] * width / size[0])))


def normalise(im, width=PANEL_WIDTH):
    """Scale down to the comment width; never enlarge a cropped surface."""
    im = im.convert("RGB")
    size = panel_size(im.size, width)
    return im if size == im.size else im.resize(size, Image.LANCZOS)


def shrink_mask(mask, size):
    """Scale a change mask down without losing changes thinner than a panel pixel.

    Resampling the images first would blend a 1px border into its neighbours
    until it falls under NOISE_THRESHOLD; any changed pixel under a panel
    pixel marks that panel pixel instead.
    """
    if mask.size == size:
        return mask
    return mask.resize(size, Image.BOX).point(_LUT_NONZERO)


def _without_isolated_antialias(base, head, channel_max, mask):
    """Ignore small coverage changes between the same two surrounding colours.

    Windows can rasterize one glyph-edge pixel differently across sessions
    (observed delta 29). Require all eight neighbours to be byte-identical,
    two contrasting colours repeated at least three times, and both versions
    of the pixel to be blends of those colours. Dots, recolours and adjacent
    changed pixels still count; the general noise threshold stays unchanged.
    """
    if base.mode != "RGB" or min(base.size) < 3:
        return mask
    candidates = channel_max.point(_LUT_AA)
    if not candidates.getbbox():
        return mask
    # Summing only the neighbours excludes even sub-threshold changes there.
    # Pillow leaves border pixels unchanged, which also excludes candidates
    # without a complete neighbourhood.
    neighbours = channel_max.filter(_NEIGHBOUR_KERNEL).point(_LUT_NONZERO)
    candidates = ImageChops.subtract(candidates, neighbours)
    box = candidates.getbbox()
    if box is None:
        return mask
    before, after, pixels = base.load(), head.load(), mask.load()
    width = box[2] - box[0]
    for i, value in enumerate(candidates.crop(box).tobytes()):
        if not value:
            continue
        x, y = box[0] + i % width, box[1] + i // width
        counts = Counter(before[x + dx, y + dy] for dy in (-1, 0, 1)
                         for dx in (-1, 0, 1) if dx or dy)
        colours = sorted(colour for colour, count in counts.items() if count >= 3)
        if len(colours) != 2:
            continue
        first, second = colours
        span = tuple(b - a for a, b in zip(first, second))
        axis = max(range(3), key=lambda c: abs(span[c]))
        if abs(span[axis]) < 4 * NOISE_THRESHOLD:
            continue

        def blended(colour):
            coverage = (colour[axis] - first[axis]) / span[axis]
            return (0 < coverage < 1 and all(
                abs(colour[c] - first[c] - coverage * span[c]) <= 2 for c in range(3)))

        if blended(before[x, y]) and blended(after[x, y]):
            pixels[x, y] = 0
    return mask


def _flat_recolours(base, head, channel_max):
    """Mark the areas that changed colour by less than the noise threshold.

    Making an unfocused window a shade lighter moved its toolbars by 9 levels
    in light and 19 in dark: a quarter of the view, plain to see, and under
    NOISE_THRESHOLD throughout, so it compared as unchanged. The noise seen
    between repeated captures is nothing like that: on the CI runners it is up
    to 3 levels in the antialiasing of a tab label and nowhere else, never one
    amount over an area.

    A pixel is the middle of a recolour when every pixel of the FLAT_SPAN
    square around it moved by at least FLAT_MIN_DELTA, and each channel moved
    by signed amounts no more than FLAT_SPREAD apart across that square. The
    recolour is every pixel of those squares, which takes in the pixels at
    the edge of the area whose own square reaches past it.

    What this leaves to the noise threshold: a line thinner than FLAT_SPAN, a
    difference under FLAT_MIN_DELTA, and a surface whose pixels moved by
    amounts further apart than FLAT_SPREAD within one square (a texture, a
    gradient given a much steeper slope).
    """
    if base.mode != "RGB":
        return None
    faint = channel_max.point(_LUT_FAINT)
    box = faint.getbbox()
    if box is None:
        return None
    reach = FLAT_SPAN // 2
    # Wide enough for the square around every faint pixel. Where that is past
    # the edge of the capture Pillow fills in black on both sides, which is no
    # difference, so an area at the edge is judged as it would be anywhere.
    box = (box[0] - reach, box[1] - reach, box[2] + reach, box[3] + reach)
    moved_enough = channel_max.crop(box).point(_LUT_MOVED)
    flat = ImageChops.darker(faint.crop(box), moved_enough.filter(ImageFilter.MinFilter(FLAT_SPAN)))
    if not flat.getbbox():
        return None
    for before, after in zip(base.crop(box).split(), head.crop(box).split()):
        # Signed, around 128: a difference alone would take one pixel lighter
        # and the next one darker for the same amount.
        moved = ImageChops.subtract(after, before, 1, 128)
        spread = ImageChops.subtract(moved.filter(ImageFilter.MaxFilter(FLAT_SPAN)),
                                     moved.filter(ImageFilter.MinFilter(FLAT_SPAN)))
        flat = ImageChops.darker(flat, spread.point(_LUT_SPREAD))
        if not flat.getbbox():
            return None
    mask = Image.new("L", base.size, 0)
    mask.paste(flat.filter(ImageFilter.MaxFilter(FLAT_SPAN)), box[:2])
    return mask


def diff_stats(base, head):
    """Return (changed_pixel_count, total, mask) ignoring sub-threshold noise.

    Thresholds the per-channel *maximum* difference, not the luminance of the
    difference. Luminance averages the channels, so a chroma-only shift -- a
    toolbar tinted from blue-grey to peach, say -- can slide under the
    threshold while being plainly visible. Recolouring is exactly the kind of
    change a theme differ exists to catch, which is also why a flat area that
    moved by less than the threshold still counts (see _flat_recolours).
    """
    delta = ImageChops.difference(base, head)
    if delta.getbbox(alpha_only=False) is None:
        return 0, base.width * base.height, Image.new("L", base.size, 0)
    channels = delta.split()
    channel_max = channels[0]
    for channel in channels[1:]:
        channel_max = ImageChops.lighter(channel_max, channel)
    mask = channel_max.point(_LUT_NOISE)
    mask = _without_isolated_antialias(base, head, channel_max, mask)
    recoloured = _flat_recolours(base, head, channel_max)
    if recoloured is not None:
        mask = ImageChops.lighter(mask, recoloured)
    changed = mask.histogram()[255]
    return changed, base.width * base.height, mask


def render_diff_panel(base, mask):
    """Faded base image with changed regions painted in a hot highlight."""
    faded = Image.blend(base, Image.new("RGB", base.size, (255, 255, 255)), 0.72)
    overlay = Image.new("RGB", base.size, HIGHLIGHT)
    # Grow the mask slightly so single-pixel changes stay visible once scaled.
    grown = mask.filter(ImageFilter.MaxFilter(5))
    return Image.composite(overlay, faded, grown)


def label_bar(width, text, bg, fg=(255, 255, 255)):
    bar = Image.new("RGB", (width, LABEL_HEIGHT), bg)
    draw = ImageDraw.Draw(bar)
    draw.text((12, LABEL_HEIGHT // 2), text, fill=fg, font=load_font(20), anchor="lm")
    return bar


def stack(panels, width):
    """Vertically stack (label, image) pairs onto one canvas."""
    height = sum(LABEL_HEIGHT + im.height + GAP for _, im in panels) + GAP
    canvas = Image.new("RGB", (width, height), (240, 241, 243))
    y = GAP
    for (text, bg), im in panels:
        canvas.paste(label_bar(width, text, bg), (0, y))
        y += LABEL_HEIGHT
        canvas.paste(im, (0, y))
        y += im.height + GAP
    return canvas


def _pad(images):
    """Pad images to a common size with white, so a resized surface still diffs."""
    width = max(im.width for im in images)
    height = max(im.height for im in images)

    def pad(im):
        if im.size == (width, height):
            return im
        padded = Image.new("RGB", (width, height), (255, 255, 255))
        padded.paste(im, (0, 0))
        return padded

    return [pad(im) for im in images]


def compare_view(name, base_path, head_path, outdir, min_percent=0.0, _keep=None,
                 _full_dir=None):
    # Measured at capture resolution: scaled to the panel width first, a thin
    # border blends under the noise threshold, and two captures of different
    # widths would each scale differently and differ everywhere.
    title, mode = title_for(name)
    base_bytes = Path(base_path).read_bytes()
    head_bytes = Path(head_path).read_bytes()
    with Image.open(io.BytesIO(head_bytes)) as head_im:
        head_rgb = head_im.convert("RGB")
    head_norm = None
    if _full_dir is not None:
        head_norm = normalise(head_rgb)
        head_norm.save(_full_dir / f"{name}.png", optimize=True)

    if base_bytes == head_bytes:
        total = head_rgb.width * head_rgb.height
        return {
            "view": name,
            "title": title,
            "mode": mode,
            "category": capture.category_for(name),
            "changed_pixels": 0,
            "total_pixels": total,
            "percent": 0.0,
            "image": None,
        }

    with Image.open(io.BytesIO(base_bytes)) as base_im:
        base_rgb = base_im.convert("RGB")
    base, head = _pad([base_rgb, head_rgb])

    changed, total, mask = diff_stats(base, head)
    pct = 100.0 * changed / total if total else 0.0

    result = {
        "view": name,
        "title": title,
        "mode": mode,
        "category": capture.category_for(name),
        "changed_pixels": changed,
        "total_pixels": total,
        "percent": round(pct, 4),
        "image": None,
    }
    # Below the threshold the change is still counted, just not drawn.
    if changed == 0 or pct < min_percent:
        return result

    # Both sides share one scale, so the panels and the mask line up.
    size = panel_size(base.size)
    if size != base.size:
        base_scaled = base.resize(size, Image.LANCZOS)
        head_scaled = (head_norm if head_norm is not None and head is head_rgb
                       and head_norm.size == size else head.resize(size, Image.LANCZOS))
        mask_scaled = shrink_mask(mask, size)
    else:
        base_scaled, head_scaled, mask_scaled = base, head, mask
    comparison = stack(
        [
            (("BEFORE  ·  baseline", (90, 96, 104)), base_scaled),
            (("AFTER  ·  current capture", (32, 113, 62)), head_scaled),
            ((f"CHANGED  ·  {pct:.2f}% of pixels", (176, 21, 92)),
             render_diff_panel(base_scaled, mask_scaled)),
        ],
        base_scaled.width,
    )
    out_path = outdir / f"{name}.png"
    comparison.save(out_path, optimize=True)
    result["image"] = out_path.name
    if _keep is not None:
        _keep[name] = (mask_scaled, base_path, head_path)
    return result


def change_regions(mask):
    """Boxes (x0, y0, x1, y1) around the separate changed regions of a mask."""
    cols, rows = -(-mask.width // CELL), -(-mask.height // CELL)
    grid = mask.reduce(CELL) if mask.width >= CELL and mask.height >= CELL else None
    if grid is None or grid.size != (cols, rows):
        padded = Image.new("L", (cols * CELL, rows * CELL), 0)
        padded.paste(mask, (0, 0))
        grid = padded.reduce(CELL)
    values = grid.tobytes()
    cells = {(i % cols, i // cols) for i, v in enumerate(values) if v}
    reach = REGION_GAP + 1
    regions, seen = [], set()
    for start in sorted(cells, key=lambda c: (c[1], c[0])):
        if start in seen:
            continue
        seen.add(start)
        queue, members = deque([start]), [start]
        while queue:
            x, y = queue.popleft()
            for dy in range(-reach, reach + 1):
                for dx in range(-reach, reach + 1):
                    cell = (x + dx, y + dy)
                    if cell in cells and cell not in seen:
                        seen.add(cell)
                        queue.append(cell)
                        members.append(cell)
        xs, ys = [c[0] for c in members], [c[1] for c in members]
        regions.append((min(xs) * CELL, min(ys) * CELL,
                        min(mask.width, (max(xs) + 1) * CELL), min(mask.height, (max(ys) + 1) * CELL)))
    if len(regions) > MAX_REGIONS:
        return [(min(r[0] for r in regions), min(r[1] for r in regions),
                 max(r[2] for r in regions), max(r[3] for r in regions))]
    return regions


def _area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _box_iou(a, b):
    inter = _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))
    union = _area(a) + _area(b) - inter
    return inter / union if union else 0.0


def _same_change(change, mask, box):
    """Whether `box` of `mask` holds the same change as an existing group."""
    if change["mask"].width != mask.width or _box_iou(change["box"], box) < 0.3:
        return False
    union = (min(change["box"][0], box[0]), min(change["box"][1], box[1]),
             max(change["box"][2], box[2]), max(change["box"][3], box[3]))
    a, b = change["mask"].crop(union), mask.crop(union)
    both = ImageChops.multiply(a, b).histogram()[255]
    either = ImageChops.lighter(a, b).histogram()[255]
    return bool(either) and both / either >= SAME_CHANGE


def _load_layout(directory):
    path = Path(directory) / capture.LAYOUT
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def locate(name, box, frame, layout):
    """(category, landmark box) for a changed region.

    The landmark is the element in the view's recorded layout holding most of
    the region; nested ones (the address bar inside the toolbar) resolve to the
    smallest, unless one of them lies over the others (see
    capture.LAYOUT_OVERLAYS), which wins. A cropped surface has no layout: the
    whole image is its landmark.
    """
    entry = layout.get(name)
    whole = (0, 0, frame[0], frame[1])
    best = (capture.category_for(name), whole)
    if not isinstance(entry, dict) or not entry.get("width") or not isinstance(entry.get("boxes"), list):
        return best
    scale = frame[0] / entry["width"]
    best_key = None
    for item in entry["boxes"]:
        over = isinstance(item, list) and item[5:] == ["over"]
        if not (isinstance(item, list) and len(item) == 5 + over and item[0] in capture.CATEGORIES
                and all(isinstance(v, (int, float)) for v in item[1:5])):
            continue
        category, x, y, w, h = item[:5]
        landmark = (round(x * scale), round(y * scale), round((x + w) * scale), round((y + h) * scale))
        inside = _area((max(box[0], landmark[0]), max(box[1], landmark[1]),
                        min(box[2], landmark[2]), min(box[3], landmark[3]))) / max(1, _area(box))
        key = (round(inside, 2), over, -_area(landmark))
        if inside >= 0.3 and (best_key is None or key > best_key):
            best, best_key = (category, landmark), key
    return best


def _profile(image, axis):
    """Mean brightness per row (axis 1) or column (axis 0)."""
    size = (1, image.height) if axis else (image.width, 1)
    return image.resize(size, Image.BOX).tobytes()


def _best_offset(a, b, limit):
    """The offset of profile b that best matches a, preferring the smallest.

    A region uniform along the axis (a solid bar, a horizontal line) matches
    at every offset, and then it has not moved along that axis at all.
    """
    best, best_score = 0, None
    min_len = max(8, len(a) // 2)
    for offset in sorted(range(-limit, limit + 1), key=lambda o: (abs(o), o)):
        lo = max(0, offset)
        hi = min(len(a), len(b) + offset)
        count = hi - lo
        if count < min_len:
            continue
        score = sum(abs(x - y) for x, y in zip(a[lo:hi], b[lo - offset:hi - offset])) / count
        if best_score is None or score < best_score - 0.01:
            best, best_score = offset, score
    return best


def _strong_changes(before, after):
    """How many pixels of two same-sized images differ by the noise threshold or more."""
    delta = ImageChops.difference(before, after)
    if delta.getbbox(alpha_only=False) is None:
        return 0
    channels = delta.split()
    channel_max = channels[0]
    for channel in channels[1:]:
        channel_max = ImageChops.lighter(channel_max, channel)
    return channel_max.point(_LUT_NOISE).histogram()[255]


def detect_shift(base, head, box, limit=8):
    """(dx, dy) in pixels when the head region is the base region moved, else None.

    A toolbar a pixel taller pushes the whole page down in every view. As a
    pixel diff that is text edges everywhere, different in each view; as a
    move it is one change, whatever page the view happens to show.
    """
    before, after = base.crop(box), head.crop(box)
    b, h = before.convert("L"), after.convert("L")
    if min(b.size) < 16:
        return None
    # What moves leaves strong differences at its edges. Without any, the
    # region was recoloured: that passes the check below at every offset, and
    # a gradient made lighter has the very profile of one that slid.
    changed = _strong_changes(before, after)
    if not changed:
        return None
    dy = _best_offset(_profile(h, 1), _profile(b, 1), limit)
    dx = _best_offset(_profile(h, 0), _profile(b, 0), limit)
    if not dx and not dy:
        return None
    # Rows and columns at the region's edge are where the move starts or ends
    # (a border that went, a strip that grew), so only the inside must match.
    margin = 2 * max(abs(dx), abs(dy)) + 2
    inner = (margin, margin, b.width - margin, b.height - margin)
    if inner[2] <= inner[0] or inner[3] <= inner[1]:
        return None
    source = (inner[0] - dx, inner[1] - dy, inner[2] - dx, inner[3] - dy)
    moved = b.crop(source)
    left = ImageChops.difference(h.crop(inner), moved).point(_LUT_NOISE)
    if left.histogram()[255] > 0.002 * moved.width * moved.height:
        return None
    # The move has to account for most of what changed. A label added to a bar
    # that was also made a shade lighter is not that bar having moved.
    if 2 * _strong_changes(before.crop(source), after.crop(inner)) >= changed:
        return None
    return dx, dy


def _change_box(box, frame, pad=12, min_size=(360, 40)):
    """The change's box with some context around it, inside the frame."""
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    for lo, hi, least, limit in ((0, 2, min_size[0], frame[0]), (1, 3, min_size[1], frame[1])):
        coords = [x0, y0, x1, y1]
        short = least - (coords[hi] - coords[lo])
        if short > 0:
            coords[lo] -= short // 2
            coords[hi] += short - short // 2
        if coords[lo] < 0:
            coords[hi] -= coords[lo]
            coords[lo] = 0
        if coords[hi] > limit:
            coords[lo] = max(0, coords[lo] - (coords[hi] - limit))
            coords[hi] = limit
        x0, y0, x1, y1 = coords
    return (int(x0), int(y0), int(x1), int(y1))


def render_change(base_path, head_path, frame, box, views, outdir, number, moved=None,
                  _images=None):
    """One picture of a change, cropped from the full-resolution captures.

    Small changes are shown at up to twice the scale of a full comparison so a
    one-pixel edge is visible, never more, so pictures stay comparable.
    """
    base, head = _images if _images is not None else _pad([_open_rgb(base_path), _open_rgb(head_path)])
    scale = base.width / frame[0] if frame[0] else 1.0
    x0, y0, x1, y1 = _change_box(box, frame)
    crop = (round(x0 * scale), round(y0 * scale), round(x1 * scale), round(y1 * scale))
    before, after = base.crop(crop), head.crop(crop)
    _, _, mask = diff_stats(before, after)
    width = min(before.width, (x1 - x0) * 2, PANEL_WIDTH)
    if before.width > width:
        size = (width, max(1, round(before.height * width / before.width)))
        before, after = before.resize(size, Image.LANCZOS), after.resize(size, Image.LANCZOS)
        mask = shrink_mask(mask, size)
    label = f"{len(views)} view{'s' * (len(views) != 1)}"
    if moved:
        label = f"{moved}  ·  {label}"
    picture = stack(
        [
            (("BEFORE", (90, 96, 104)), before),
            (("AFTER", (32, 113, 62)), after),
            ((f"CHANGED  ·  {label}", (176, 21, 92)), render_diff_panel(before, mask)),
        ],
        before.width,
    )
    name = f"change-{number:02d}.png"
    picture.save(outdir / name, optimize=True)
    return name, picture.size


def _moved_words(shift, dpr):
    """'moved up 1px' for a (dx, dy) in device pixels."""
    words = []
    for amount, (minus, plus) in ((shift[1], ("up", "down")), (shift[0], ("left", "right"))):
        if amount:
            css = abs(amount) / dpr
            words.append(f"{minus if amount < 0 else plus} {css:g}px")
    return "moved " + " and ".join(words)


def group_changes(kept, layout, outdir, dpr=1):
    """Distinct changes across views, each drawn once, in category order.

    Within a view, changed regions in the same landmark are one change. Across
    views, a region joins an existing change when it is the same move, or when
    its changed pixels mostly coincide with that change's.
    """
    changes = []
    for name in sorted(kept, key=capture.view_order):
        mask, base_path, head_path = kept[name]
        frame = mask.size
        regions = {}
        for box in change_regions(mask):
            category, landmark = locate(name, box, frame, layout)
            if landmark in regions:
                merged = regions[landmark][1]
                box = (min(merged[0], box[0]), min(merged[1], box[1]),
                       max(merged[2], box[2]), max(merged[3], box[3]))
            regions[landmark] = (category, box)
        base = head = None
        for category, box in regions.values():
            if base is None:
                # Moves are measured at full resolution: a 1px move is a
                # fractional, resampled one once scaled to the panel width.
                base, head = _pad([_open_rgb(base_path), _open_rgb(head_path)])
                device = base.width / frame[0] if frame[0] else 1.0
            shift = detect_shift(base, head, tuple(round(v * device) for v in box),
                                 limit=max(8, round(4 * device)))
            for change in changes:
                if shift is not None or change["shift"] is not None:
                    same = (shift is not None and change["shift"] is not None
                            and change["category"] == category and change["shift"] == shift)
                else:
                    same = _same_change(change, mask, box)
                if same:
                    if name not in change["views"]:
                        change["views"].append(name)
                    break
            else:
                changes.append({"view": name, "box": box, "mask": mask, "views": [name],
                                "category": category, "shift": shift})
    changes.sort(key=lambda c: (capture.CATEGORIES.index(c["category"]),
                                capture.view_order(c["view"]), c["box"][1], c["box"][0]))
    records = []
    cached_view, cached_images = None, None
    for number, change in enumerate(changes, 1):
        view_name = change["view"]
        _, base_path, head_path = kept[view_name]
        if view_name != cached_view:
            cached_images = _pad([_open_rgb(base_path), _open_rgb(head_path)])
            cached_view = view_name
        frame = change["mask"].size
        moved = _moved_words(change["shift"], dpr) if change["shift"] else None
        image, size = render_change(base_path, head_path, frame, change["box"],
                                    change["views"], outdir, number, moved,
                                    _images=cached_images)
        record = {"id": number, "category": change["category"], "view": change["view"],
                  "views": change["views"], "box": list(change["box"]), "frame": list(frame),
                  "image": image, "width": size[0], "height": size[1]}
        if moved:
            record["moved"] = moved
            record["shift"] = [round(v / dpr, 2) for v in change["shift"]]
        records.append(record)
    return records


def _captures(directory):
    if not directory.is_dir():
        raise ValueError(f"screenshot directory does not exist: {directory}")
    shots = {p.stem: p for p in sorted(directory.glob("*.png"))}
    if not shots:
        raise ValueError(f"no PNG screenshots in {directory}")
    for path in shots.values():
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError(f"not a PNG screenshot: {path}")
            image.verify()
    return shots


def _clear_previous(out):
    """Remove only files named by our previous report, preserving other files."""
    previous = out / "summary.json"
    if not previous.exists():
        return
    data = json.loads(previous.read_text(encoding="utf-8"))
    # Every current view has a full/ copy. Only pictured changes have
    # a panel in the output root. A missing view creates neither.
    full = {v["view"] for v in data["views"]} | set(data["only_in_head"])
    panels = {v["view"] for v in data["views"] if v.get("image") == f'{v["view"]}.png'}
    if "changed_views" not in data:
        # Legacy reports could include panels and copies for removed views.
        full.update(data.get("only_in_base", []))
        panels.update(data.get("only_in_base", []))
    for name in full | panels:
        if not isinstance(name, str) or Path(name).name != name or "\\" in name:
            raise ValueError("invalid filename in previous comparison summary")
    changes = {c.get("image") for c in data.get("changes", []) if isinstance(c, dict)}
    for image in changes:
        if isinstance(image, str) and CHANGE_IMAGE.fullmatch(image):
            path = out / image
            if path.is_file() or path.is_symlink():
                path.unlink()
    for folder, names in ((out, panels), (out / "full", full)):
        for name in names:
            path = folder / f"{name}.png"
            if path.is_file() or path.is_symlink():
                path.unlink()
    previous.unlink()


def run(base_dir: Path, head_dir: Path, out: Path, platform: str, views=None,
        min_changed_percent=0.0):
    try:
        return _run(base_dir.resolve(), head_dir.resolve(), out.resolve(), platform,
                    views, min_changed_percent)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: cannot compare screenshots: {exc}", file=sys.stderr)
        return 2


def _run(base_dir, head_dir, out, platform, views=None, min_changed_percent=0.0):
    for source in (base_dir, head_dir):
        if out == source or out in source.parents or source in out.parents:
            raise ValueError("comparison output must be separate from the input directories")
    minimum = min_changed_percent or 0.0
    if (type(minimum) not in (int, float) or not math.isfinite(minimum)
            or not 0 <= minimum <= 100):
        raise ValueError("--min-changed-percent must be a number from 0 to 100")
    patterns = parse_view_patterns(views)

    base_shots = _captures(base_dir)
    head_shots = _captures(head_dir)
    if patterns:
        # Matched against both sides, so selecting a view that one revision
        # lacks still reports it as added or missing.
        selected = set(select_views(set(base_shots) | set(head_shots), patterns))
        base_shots = {k: v for k, v in base_shots.items() if k in selected}
        head_shots = {k: v for k, v in head_shots.items() if k in selected}
    if (out / "full").is_symlink():
        raise ValueError("comparison full/ directory must not be a symlink")
    shared = sorted(set(base_shots) & set(head_shots))
    out.mkdir(parents=True, exist_ok=True)
    _clear_previous(out)

    summary = {
        "platform": platform,
        "views_filter": patterns,
        "min_changed_percent": minimum,
        "views": [],
        "only_in_base": sorted(set(base_shots) - set(head_shots)),
        "only_in_head": sorted(set(head_shots) - set(base_shots)),
    }

    # Always ship the head screenshots too, so a reviewer can see the whole UI
    # even when a change is subtle or when nothing differs at all. Shared views
    # write their normalised copy during compare_view to avoid decoding twice.
    full_dir = out / "full"
    full_dir.mkdir(exist_ok=True)
    kept = {}
    workers = min(4, os.cpu_count() or 4)
    if len(shared) > 1 and workers > 1:
        def _run_one(name):
            local_keep = {}
            res = compare_view(name, base_shots[name], head_shots[name], out,
                               minimum, local_keep, _full_dir=full_dir)
            return name, res, local_keep.get(name)

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            for name, result, kept_entry in pool.map(_run_one, shared):
                summary["views"].append(result)
                if kept_entry is not None:
                    kept[name] = kept_entry
                state = ("changed" if result["image"] else
                         "below threshold" if result["changed_pixels"] else "identical")
                print(f"  {name}: {state} ({result['percent']:.3f}%)", flush=True)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
    else:
        for name in shared:
            result = compare_view(name, base_shots[name], head_shots[name], out,
                                  minimum, kept, _full_dir=full_dir)
            summary["views"].append(result)
            state = ("changed" if result["image"] else
                     "below threshold" if result["changed_pixels"] else "identical")
            print(f"  {name}: {state} ({result['percent']:.3f}%)", flush=True)

    head_only = [(name, head_shots[name]) for name in summary["only_in_head"]]
    if len(head_only) > 1 and workers > 1:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            list(pool.map(
                lambda pair: normalise(_open_rgb(pair[1])).save(
                    full_dir / f"{pair[0]}.png", optimize=True),
                head_only))
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
    else:
        for name, path in head_only:
            normalise(_open_rgb(path)).save(full_dir / f"{name}.png", optimize=True)

    summary["changed_views"] = [v for v in summary["views"] if v["image"]]
    render_info = None
    src = head_dir / "render-info.json"
    if src.exists():
        try:
            render_info = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"  note: could not read {src.name}: {exc}", flush=True)
            render_info = None
    try:
        dpr = float((render_info or {})["dpr"]) or 1
    except (ValueError, KeyError, TypeError):
        dpr = 1
    summary["changes"] = group_changes(kept, _load_layout(head_dir), out, dpr)
    for view in summary["views"]:
        view["changes"] = [c["id"] for c in summary["changes"] if view["view"] in c["views"]]
    summary["categories"] = list(capture.CATEGORIES)
    # Views the head capture could not take in this environment (see
    # capture.VIEWS), so a reader knows they were not compared at all.
    try:
        coverage = json.loads((head_dir / capture.REPORT).read_text(encoding="utf-8"))
        summary["unsupported"] = sorted(
            name for name, record in coverage.get("views", {}).items()
            if isinstance(record, dict) and record.get("status") == "unsupported"
            and (not patterns or any(fnmatch.fnmatchcase(name, p) for p in patterns)))
    except (OSError, ValueError, AttributeError):
        summary["unsupported"] = []
    summary["below_threshold"] = [v for v in summary["views"]
                                  if v["changed_pixels"] and not v["image"]]
    # A view with no base-side counterpart -- a variant this PR adds, say -- is
    # a visual change too, even though there was nothing to diff it against.
    summary["any_change"] = bool(summary["changed_views"] or summary["only_in_head"]
                                 or summary["only_in_base"])

    if render_info is not None:
        summary["render_info"] = render_info

    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n{len(summary['changed_views'])} of {len(shared)} views changed on {platform}")
    if summary["changes"]:
        print(f"{len(summary['changes'])} distinct change"
              f"{'s' * (len(summary['changes']) != 1)}:")
        for change in summary["changes"]:
            print(f"  {change['image']}: {change['category']}"
                  + (f", {change['moved']}" if change.get("moved") else "")
                  + f", in {len(change['views'])} "
                  f"view{'s' * (len(change['views']) != 1)} ({', '.join(change['views'])})")
    if summary["below_threshold"]:
        print(f"{len(summary['below_threshold'])} more changed by less than "
              f"{minimum:g}% and are not drawn")
    if summary["only_in_head"]:
        print(f"{len(summary['only_in_head'])} more exist only on the head side")
    if summary["only_in_base"]:
        print("Missing from the head captures: " + ", ".join(summary["only_in_base"]))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", required=True, type=Path)
    ap.add_argument("--head", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--platform", required=True)
    ap.add_argument("--views", default=None)
    ap.add_argument("--min-changed-percent", type=float, default=0.0)
    args = ap.parse_args()
    return run(args.base, args.head, args.out, args.platform, args.views,
               args.min_changed_percent)


if __name__ == "__main__":
    sys.exit(main())
