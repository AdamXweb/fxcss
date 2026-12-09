"""Comparisons measure changes at capture resolution, not at the panel width."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops
from fxcss import compare


GREY = (128, 128, 128)


class AntialiasNoiseTests(unittest.TestCase):
    @staticmethod
    def glyph():
        # A 5x5 crop of the first letter in the Windows CI modal prompt.
        # Only its centre pixel varies between otherwise identical captures.
        ink, paper = (24, 14, 48), (247, 246, 251)
        edge, mid, pale = (72, 63, 91), (155, 151, 168), (216, 213, 222)
        base = Image.new("RGB", (5, 5))
        base.putdata([
            pale, mid, (98, 92, 116), paper, paper,
            paper, paper, ink, paper, paper,
            paper, paper, edge, mid, paper,
            ink, ink, ink, edge, paper,
            paper, paper, paper, ink, pale,
        ])
        head = base.copy()
        head.putpixel((2, 2), (98, 92, 116))
        return base, head

    def test_windows_dialog_coverage_noise_is_identical_in_both_directions(self):
        base, head = self.glyph()
        for before, after in ((base, head), (head, base)):
            changed, total, mask = compare.diff_stats(before, after)
            self.assertEqual((changed, total, mask.getbbox()), (0, 25, None))

    def test_a_single_pixel_dot_on_a_flat_background_is_a_change(self):
        base = Image.new("RGB", (5, 5), GREY)
        head = base.copy()
        head.putpixel((2, 2), (158, 158, 158))
        self.assertEqual(compare.diff_stats(base, head)[0], 1)

    def test_recoloured_or_high_contrast_edge_pixels_are_changes(self):
        for colour in ((72, 92, 91), (200, 199, 208), (24, 14, 48)):
            with self.subTest(colour=colour):
                base, head = self.glyph()
                head.putpixel((2, 2), colour)
                self.assertEqual(compare.diff_stats(base, head)[0], 1)

    def test_neighbour_changes_keep_the_edge_pixel_in_the_diff(self):
        for delta in (1, 30):
            with self.subTest(delta=delta):
                base, head = self.glyph()
                head.putpixel((1, 2), tuple(c - delta for c in base.getpixel((1, 2))))
                changed, _, mask = compare.diff_stats(base, head)
                self.assertEqual(changed, 1 if delta == 1 else 2)
                self.assertEqual(mask.getpixel((2, 2)), 255)

    def test_adding_a_solid_foreground_pixel_is_a_change(self):
        base, head = self.glyph()
        base.putpixel((2, 2), (49, 40, 70))
        head.putpixel((2, 2), (24, 14, 48))
        self.assertEqual(compare.diff_stats(base, head)[0], 1)

    def test_small_images_and_boundary_pixels_remain_changes(self):
        for size, point in (((1, 1), (0, 0)), ((2, 2), (1, 1)), ((5, 5), (0, 2))):
            with self.subTest(size=size):
                base = Image.new("RGB", size, GREY)
                head = base.copy()
                head.putpixel(point, (158, 158, 158))
                self.assertEqual(compare.diff_stats(base, head)[0], 1)


class FlatRecolourTests(unittest.TestCase):
    """A flat area that moved by less than the noise threshold is a change."""

    SIZE = (200, 120)
    BAR = (0, 20, 200, 60)  # a toolbar across the capture
    PATCH = (40, 20, 160, 60)

    def recoloured(self, delta, box=None, base=GREY):
        before = Image.new("RGB", self.SIZE, base)
        after = before.copy()
        after.paste(tuple(c + delta for c in base), box or self.BAR)
        return before, after

    def patched(self, colour):
        """A grey capture whose head has colour(x, y) at each pixel of PATCH."""
        before = Image.new("RGB", self.SIZE, GREY)
        after = before.copy()
        for y in range(self.PATCH[1], self.PATCH[3]):
            for x in range(self.PATCH[0], self.PATCH[2]):
                after.putpixel((x, y), colour(x, y))
        return before, after

    def area(self, box):
        return (box[2] - box[0]) * (box[3] - box[1])

    def test_a_toolbar_a_shade_lighter_or_darker_counts_in_full(self):
        # 9 and 19 are what a slightly lighter unfocused window moved by.
        for delta in (9, 19, -9, compare.FLAT_MIN_DELTA, compare.NOISE_THRESHOLD - 1):
            with self.subTest(delta=delta):
                changed, total, mask = compare.diff_stats(*self.recoloured(delta))
                self.assertEqual((changed, total), (self.area(self.BAR), 200 * 120))
                self.assertEqual(mask.getbbox(), self.BAR)

    def test_a_whole_capture_recoloured_counts_to_its_edges(self):
        before, after = self.recoloured(9, (0, 0) + self.SIZE)
        self.assertEqual(compare.diff_stats(before, after)[0], 200 * 120)

    def test_a_tint_moves_each_channel_by_its_own_amount(self):
        before = Image.new("RGB", self.SIZE, GREY)
        after = before.copy()
        after.paste((128 + 7, 128, 128 - 5), self.BAR)
        self.assertEqual(compare.diff_stats(before, after)[0], self.area(self.BAR))

    def test_a_shift_too_small_to_see_is_still_noise(self):
        changed, _, mask = compare.diff_stats(*self.recoloured(compare.FLAT_MIN_DELTA - 1))
        self.assertEqual((changed, mask.getbbox()), (0, None))

    def test_a_faint_line_thinner_than_an_area_is_still_noise(self):
        thin = compare.FLAT_SPAN - 1
        # At the edge of the capture as much as in the middle of it.
        for box in ((0, 20, 200, 20 + thin), (90, 0, 90 + thin, 120), (0, 0, thin, 120),
                    (0, 0, 200, thin), (200 - thin, 0, 200, 120), (0, 120 - thin, 200, 120)):
            with self.subTest(box=box):
                self.assertEqual(compare.diff_stats(*self.recoloured(9, box))[0], 0)

    def test_an_area_just_wide_enough_counts(self):
        for corner in ((90, 40), (0, 0), (200 - compare.FLAT_SPAN, 120 - compare.FLAT_SPAN)):
            with self.subTest(corner=corner):
                box = corner + (corner[0] + compare.FLAT_SPAN, corner[1] + compare.FLAT_SPAN)
                changed, _, mask = compare.diff_stats(*self.recoloured(9, box))
                self.assertEqual((changed, mask.getbbox()), (self.area(box), box))

    def test_faint_differences_that_vary_from_pixel_to_pixel_are_noise(self):
        # What repeated captures of a tab label differ by: a few levels,
        # never the same amount on neighbouring pixels.
        cases = {
            "here and there": lambda x, y: 3 + (x * 7 + y * 13) % 4 if (x + y) % 2 else 0,
            "darker by varying amounts": lambda x, y: -(5 + (x * 7 + y * 13) % 4),
            "two levels apart": lambda x, y: 9 + 2 * ((x + y) % 2),
            # The same size either way: only the direction tells it from a recolour.
            "lighter then darker": lambda x, y: 9 if (x + y) % 2 else -9,
            "much lighter then much darker": lambda x, y: 22 if (x + y) % 2 else -22,
        }
        for name, amount in cases.items():
            with self.subTest(name):
                before, after = self.patched(
                    lambda x, y: tuple(c + amount(x, y) for c in GREY))
                changed, _, mask = compare.diff_stats(before, after)
                self.assertEqual((changed, mask.getbbox()), (0, None))

    def test_one_even_channel_does_not_hide_another_that_varies(self):
        for channel in range(3):
            with self.subTest(channel=channel):
                def colour(x, y):
                    rgb = [137, 137, 137]
                    rgb[channel] = 128 + (x * 7 + y * 13) % 4
                    return tuple(rgb)
                self.assertEqual(compare.diff_stats(*self.patched(colour))[0], 0)

    def test_a_shift_too_small_to_see_does_not_count_for_holding_one_larger_pixel(self):
        # Every pixel of the square has to have moved enough, not only its middle.
        before, after = self.recoloured(compare.FLAT_MIN_DELTA - 1, (0, 0) + self.SIZE)
        after.putpixel((100, 60), tuple(c + compare.FLAT_MIN_DELTA for c in GREY))
        changed, _, mask = compare.diff_stats(before, after)
        self.assertEqual((changed, mask.getbbox()), (0, None))

    def test_an_image_that_is_not_rgb_is_left_to_the_threshold(self):
        # Every caller converts to RGB first; a palette image cannot be
        # filtered at all, and must not raise here.
        before, after = [image.convert("P") for image in self.recoloured(9)]
        self.assertEqual(compare.diff_stats(before, after)[1], 200 * 120)
        before, after = [image.convert("L") for image in self.recoloured(9)]
        self.assertEqual(compare.diff_stats(before, after)[0], 0)

    def test_amounts_a_level_apart_are_one_recolour(self):
        before, after = self.patched(lambda x, y: tuple(c + 9 + (x + y) % 2 for c in GREY))
        changed, _, mask = compare.diff_stats(before, after)
        self.assertEqual((changed, mask.getbbox()), (self.area(self.PATCH), self.PATCH))

    def test_a_translucent_bar_over_a_gradient_is_a_recolour(self):
        # 85% of a ten-level change is 8.5, which rounds to 8 on one pixel and
        # 9 on the next depending on what is behind it.
        backdrop = Image.linear_gradient("L").resize(self.SIZE)
        before, after = [
            Image.merge("RGB", [backdrop.point(lambda v, c=colour: round(0.85 * c + 0.15 * v))] * 3)
            for colour in (200, 210)]
        deltas = ImageChops.difference(before, after).getextrema()[0]
        self.assertEqual(deltas, (8, 9))
        self.assertEqual(compare.diff_stats(before, after)[0], 200 * 120)

    def test_opposite_shifts_side_by_side_are_both_recolours(self):
        before = Image.new("RGB", self.SIZE, GREY)
        after = before.copy()
        after.paste(tuple(c + 9 for c in GREY), (0, 20, 100, 60))
        after.paste(tuple(c - 9 for c in GREY), (100, 20, 200, 60))
        self.assertEqual(compare.diff_stats(before, after)[0], self.area(self.BAR))

    def test_unchanged_text_on_a_recoloured_bar_stays_out_of_the_change(self):
        before, after = self.recoloured(9)
        for image in (before, after):
            image.paste((20, 20, 20), (60, 36, 140, 44))  # a label, same in both
        changed, _, mask = compare.diff_stats(before, after)
        self.assertEqual(changed, self.area(self.BAR) - 80 * 8)
        self.assertEqual(mask.getpixel((100, 40)), 0)
        self.assertEqual(mask.getpixel((59, 40)), 255)

    def test_faint_noise_beside_a_recolour_is_not_swept_in(self):
        before, after = self.recoloured(9)
        for y in range(60, 66):  # a jittery fringe right under the bar
            for x in range(40, 160):
                after.putpixel((x, y), tuple(c + 4 + (x * 7 + y * 13) % 5 for c in GREY))
        changed, _, mask = compare.diff_stats(before, after)
        self.assertEqual((changed, mask.getbbox()), (self.area(self.BAR), self.BAR))

    def test_a_recolour_beside_a_strong_change_adds_to_it(self):
        before, after = self.recoloured(9)
        after.paste((255, 255, 255), (0, 60, 200, 80))
        self.assertEqual(compare.diff_stats(before, after)[0], self.area(self.BAR) + 200 * 20)

    def test_a_gradient_that_shifts_evenly_is_a_recolour(self):
        before = Image.linear_gradient("L").resize(self.SIZE).point(lambda v: v // 2).convert("RGB")
        after = before.point(lambda v: v + 9)
        self.assertEqual(compare.diff_stats(before, after)[0], 200 * 120)

    def test_a_gradient_whose_slope_changed_counts_only_while_it_is_gentle(self):
        def sloped(amount, rows):
            before = Image.new("RGB", self.SIZE, GREY)
            after = before.copy()
            for y in range(rows):
                after.paste(tuple(c + amount(y) for c in GREY), (0, 20 + y, 200, 21 + y))
            return before, after

        # A level more every four rows: no square holds amounts two apart.
        self.assertEqual(compare.diff_stats(*sloped(lambda y: 3 + y // 4, 40))[0], 200 * 40)
        # Two levels more every row is further apart than FLAT_SPREAD allows.
        self.assertEqual(compare.diff_stats(*sloped(lambda y: 2 * y, 10))[0], 0)

    def test_a_capture_that_grew_is_compared_over_its_new_area(self):
        # compare_view pads the shorter capture with white before measuring.
        near_white = (249, 249, 251)
        before, after = compare._pad([Image.new("RGB", (200, 100), near_white),
                                      Image.new("RGB", (200, 120), near_white)])
        changed, _, mask = compare.diff_stats(before, after)
        self.assertEqual((changed, mask.getbbox()), (200 * 20, (0, 100, 200, 120)))


class MoveOrRecolourTests(unittest.TestCase):
    """detect_shift calls a region moved only when moving explains the change."""

    SIZE = (1280, 400)
    BAND = (0, 40, 1280, 200)

    def gradient(self, lighter=0):
        image = Image.new("RGB", self.SIZE, GREY)
        band = Image.linear_gradient("L").resize((1280, 160)).point(
            lambda v: 60 + v * 160 // 255 + lighter)
        image.paste(Image.merge("RGB", [band] * 3), self.BAND[:2])
        return image

    def test_a_gradient_made_lighter_has_not_moved(self):
        # Lighter by five levels is, row for row, the same gradient five rows up.
        self.assertIsNone(compare.detect_shift(self.gradient(), self.gradient(5), self.BAND))

    def test_a_label_added_to_a_recoloured_gradient_does_not_make_it_a_move(self):
        head = self.gradient(5)
        head.paste((255, 255, 255), (600, 110, 660, 123))
        self.assertIsNone(compare.detect_shift(self.gradient(), head, self.BAND))

    def test_a_block_that_moved_is_a_move_whatever_its_colour(self):
        # Pale yellow on white differs by 65 in blue and by 7 in brightness.
        for colour in ((0, 0, 0), (255, 255, 190)):
            with self.subTest(colour=colour):
                base = Image.new("RGB", (320, 160), "white")
                base.paste(colour, (40, 60, 200, 80))
                head = Image.new("RGB", (320, 160), "white")
                head.paste(colour, (40, 62, 200, 82))
                self.assertEqual(compare.detect_shift(base, head, (0, 30, 320, 160)), (0, 2))

    def test_a_block_that_moved_and_changed_colour_is_not_only_a_move(self):
        base = Image.new("RGB", (320, 160), "white")
        base.paste((0, 0, 0), (40, 60, 200, 80))
        head = Image.new("RGB", (320, 160), "white")
        head.paste((200, 0, 0), (40, 62, 200, 82))
        self.assertIsNone(compare.detect_shift(base, head, (0, 30, 320, 160)))


class CaptureResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base, self.head, self.out = [self.root / n for n in ("base", "head", "out")]
        self.base.mkdir()
        self.head.mkdir()

    def run_compare(self, **options):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(compare.run(self.base, self.head, self.out, "test", **options), 0)
        return json.loads((self.out / "summary.json").read_text())

    def border(self, size, top, thickness, delta, name="light-01-window", dpr=1):
        """A plain capture whose head gains a faint horizontal border."""
        Image.new("RGB", size, GREY).save(self.base / f"{name}.png")
        head = Image.new("RGB", size, GREY)
        head.paste(tuple(c + delta for c in GREY), (0, top, size[0], top + thickness))
        head.save(self.head / f"{name}.png")
        (self.head / "render-info.json").write_text(json.dumps({"dpr": dpr}))

    def assert_border_reported(self, report, size, top, thickness):
        view, = report["views"]
        self.assertEqual(view["changed_pixels"], size[0] * thickness)
        self.assertEqual(view["total_pixels"], size[0] * size[1])
        self.assertAlmostEqual(view["percent"], 100 * thickness / size[1], places=3)
        self.assertEqual(view["image"], "light-01-window.png")
        self.assertTrue(report["any_change"])
        change, = report["changes"]
        self.assertEqual(change["views"], ["light-01-window"])
        self.assertNotIn("moved", change)
        # Box and frame share the panel's coordinates, and the box holds the line.
        scale = change["frame"][0] / size[0]
        self.assertEqual(change["frame"], [960, round(size[1] * scale)])
        self.assertLessEqual(change["box"][1], top * scale)
        self.assertGreaterEqual(change["box"][3], (top + thickness) * scale)

        with Image.open(self.out / view["image"]) as picture:
            panels = self.panels(picture)
        self.assertEqual({p.size for p in panels}, {(960, round(size[1] * scale))})
        self.assertTrue(self.highlighted(panels[2]), "the changed panel must show the border")
        with Image.open(self.out / change["image"]) as picture:
            self.assertTrue(self.highlighted(self.panels(picture)[2]))

    def panels(self, picture):
        """The before, after and changed panels of a stacked comparison."""
        rgb = picture.convert("RGB")
        height = (rgb.height - compare.GAP) // 3 - compare.LABEL_HEIGHT - compare.GAP
        tops = [compare.GAP + i * (compare.LABEL_HEIGHT + height + compare.GAP) + compare.LABEL_HEIGHT
                for i in range(3)]
        return [rgb.crop((0, t, rgb.width, t + height)) for t in tops]

    def highlighted(self, panel):
        hot = Image.new("RGB", panel.size, compare.HIGHLIGHT)
        delta = ImageChops.difference(panel, hot).convert("L")
        return delta.point(lambda v: 255 if v < 8 else 0).getbbox() is not None

    def red(self, panel):
        r, g, b = panel.split()
        bright = r.point(lambda v: 255 if v > 200 else 0)
        dark = ImageChops.multiply(g.point(lambda v: 255 if v < 60 else 0),
                                   b.point(lambda v: 255 if v < 60 else 0))
        return ImageChops.multiply(bright, dark).getbbox()

    def test_a_one_pixel_border_on_a_wide_capture_is_a_change(self):
        size = (1280, 400)
        self.border(size, top=101, thickness=1, delta=30)
        self.assert_border_reported(self.run_compare(), size, 101, 1)

    def test_isolated_dialog_noise_does_not_produce_a_change_report(self):
        before, after = AntialiasNoiseTests.glyph()
        for folder, patch in ((self.base, before), (self.head, after)):
            image = Image.new("RGB", (1280, 400), GREY)
            image.paste(patch, (480, 172))
            image.save(folder / "light-04-dialog.png")
        report = self.run_compare()
        self.assertFalse(report["any_change"])
        self.assertEqual(report["changed_views"], [])
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["views"][0]["changed_pixels"], 0)

    def test_a_one_css_pixel_border_at_dpr_2_is_a_change(self):
        size = (2560, 800)
        for delta in (30, 40):
            with self.subTest(delta=delta):
                self.border(size, top=202, thickness=2, delta=delta, dpr=2)
                self.assert_border_reported(self.run_compare(), size, 202, 2)

    def test_a_faint_line_is_still_measured_against_the_minimum(self):
        size = (1280, 400)
        self.border(size, top=101, thickness=1, delta=30)
        report = self.run_compare(min_changed_percent=0.5)
        self.assertEqual([v["view"] for v in report["below_threshold"]], ["light-01-window"])
        self.assertFalse(report["any_change"])
        self.assertEqual(report["changes"], [])
        self.assertFalse((self.out / "light-01-window.png").exists())

    def test_sub_threshold_noise_is_still_identical(self):
        size = (1280, 400)
        self.border(size, top=101, thickness=1, delta=compare.NOISE_THRESHOLD - 1)
        view, = self.run_compare()["views"]
        self.assertEqual((view["changed_pixels"], view["image"]), (0, None))

    def test_a_faint_recolour_of_a_bar_is_reported_and_pictured(self):
        size = (1280, 400)
        self.border(size, top=40, thickness=60, delta=9)
        self.assert_border_reported(self.run_compare(), size, 40, 60)

    def test_a_gradient_made_lighter_is_not_reported_as_moved(self):
        # Lighter by five levels is, row for row, the same gradient five rows
        # up; nothing about it says it moved.
        base = Image.new("RGB", (1280, 400), GREY)
        band = Image.linear_gradient("L").resize((1280, 160)).point(lambda v: 60 + v * 160 // 255)
        base.paste(Image.merge("RGB", [band] * 3), (0, 120))
        head = base.copy()
        head.paste(Image.merge("RGB", [band.point(lambda v: v + 5)] * 3), (0, 120))
        base.save(self.base / "light-01-window.png")
        head.save(self.head / "light-01-window.png")
        report = self.run_compare()
        view, = report["views"]
        self.assertEqual(view["changed_pixels"], 1280 * 160)
        change, = report["changes"]
        self.assertNotIn("moved", change)

    def test_differently_sized_captures_share_their_unchanged_region(self):
        content = Image.new("RGB", (1200, 600), "white")
        for x in range(0, 1200, 40):  # fine detail a rescale would smear
            content.paste("black", (x, 100, x + 3, 500))
        content.save(self.base / "light-01-window.png")
        content.crop((0, 0, 1160, 600)).save(self.head / "light-01-window.png")
        report = self.run_compare()
        view, = report["views"]
        # Only the strip the narrower head no longer covers has changed.
        self.assertEqual(view["total_pixels"], 1200 * 600)
        self.assertEqual(view["changed_pixels"], 3 * 400)
        change, = report["changes"]
        scale = 960 / 1200
        self.assertEqual(change["frame"], [960, round(600 * scale)])
        self.assertGreaterEqual(change["box"][0], 1160 * scale - compare.CELL)
        self.assertGreaterEqual(change["box"][2], 1163 * scale)

        with Image.open(self.out / view["image"]) as picture:
            before, after, changed = self.panels(picture)
        self.assertEqual(before.size, after.size)
        # Both sides are scaled alike, so their shared region still matches.
        shared = (0, 0, round(1160 * scale) - 2, before.height)
        delta = ImageChops.difference(before.crop(shared), after.crop(shared))
        self.assertLess(max(hi for _, hi in delta.getextrema()), compare.NOISE_THRESHOLD)
        self.assertFalse(self.highlighted(changed.crop((0, 0, round(1160 * scale) - 8, changed.height))))
        self.assertTrue(self.highlighted(changed))

        # The change picture differs only where the head stops.
        with Image.open(self.out / change["image"]) as picture:
            before, after, _ = self.panels(picture)
        left = ImageChops.difference(before, after).convert("L").point(
            lambda v: 255 if v >= compare.NOISE_THRESHOLD else 0).getbbox()
        self.assertIsNotNone(left)
        self.assertGreater(left[0], before.width * 0.8)

    def test_a_narrower_head_with_its_own_change_is_cropped_in_place(self):
        Image.new("RGB", (1200, 600), GREY).save(self.base / "light-01-window.png")
        head = Image.new("RGB", (1160, 600), GREY)
        head.paste("red", (500, 300, 540, 340))
        head.save(self.head / "light-01-window.png")
        report = self.run_compare()
        view, = report["views"]
        # The red block, and the strip past the narrower head's edge.
        self.assertEqual(view["changed_pixels"], 40 * 40 + 40 * 600)
        change, = report["changes"]
        scale = 960 / 1200
        self.assertLessEqual(change["box"][0], 500 * scale)
        self.assertGreaterEqual(change["box"][2], 540 * scale)
        with Image.open(self.out / change["image"]) as picture:
            before, after, _ = self.panels(picture)
        self.assertIsNone(self.red(before))
        self.assertIsNotNone(self.red(after))


if __name__ == "__main__":
    unittest.main()
