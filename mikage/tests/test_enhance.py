"""
core.enhance without QGIS: steps, the saved form, presets, DRA and the raw
stretch. Pixel-for-pixel agreement with the viewer's library is checked by
scripts/compare_viewer/compare_enhance.py.
"""
import re

import numpy as np
import pytest

from mikage.core.enhance import OP_INFO, PRESETS, Pipeline, normalize_op, process
from mikage.core.enhance.pipeline import enhance_of
from mikage.core.enhance.raster import compute_raster_stretch, sample_raster_histogram, stretch_to_rgba, valid_mask, without_border, without_fill
from mikage.core.enhance.srgb import SRGB_TO_LINEAR, quantize
from mikage.core.enhance.stats import count_pixels, resolve_ops


def image(h=40, w=50, seed=0):
    rng = np.random.default_rng(seed)
    rgb = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
    return np.dstack([rgb, np.full((h, w), 255, np.uint8)])


def test_quantize_round_trips_every_code():
    assert np.array_equal(quantize(SRGB_TO_LINEAR), np.arange(256))
    assert quantize(np.array([-1.0, np.nan, 2.0])).tolist() == [0, 0, 255]


def test_out_of_range_values_are_clamped_not_refused():
    assert normalize_op({"op": "contrast", "amount": 3}) == {"op": "contrast", "amount": 1.0}
    assert normalize_op({"op": "gamma"}) == {"op": "gamma", "gamma": 1.0}
    lv = normalize_op({"op": "levels", "inBlack": 0.6, "inWhite": 0.2})
    assert lv["inWhite"] == pytest.approx(0.6 + 1 / 255)
    with pytest.raises(ValueError):
        normalize_op({"op": "blur"})


def test_identity_steps_change_nothing():
    img = image()
    p = Pipeline([{"op": name} for name, info in OP_INFO.items() if not info["auto"] and name != "sharpen"])
    assert p.is_identity
    assert np.array_equal(process(img, p), img)


def test_set_get_remove_and_json():
    p = Pipeline().add("exposure", 0).add("sharpen", {"amount": 0})
    p = p.set("sharpen", {"radius": 2}).set("contrast", 0.3)
    assert p.get("sharpen") == {"op": "sharpen", "amount": 0.0, "radius": 2.0, "threshold": 0.0}
    assert [op["op"] for op in p.ops] == ["exposure", "sharpen", "contrast"]
    assert Pipeline.from_json(p.dumps()) == p
    assert p.remove("exposure").get("exposure") is None
    assert p.margin == 0 and p.set("sharpen", 1).margin == 6
    with pytest.raises(ValueError):
        Pipeline.from_json({"ops": []})


def test_image_rules_enhance_as_the_viewer_reads_it():
    problems = []
    p = enhance_of({"contrast": 0.1, "autoStretch": {"lowPercent": 1}, "blur": 2, "levels": 0.2}, PRESETS["satellite"], problems, "imageRules[0]")
    assert p.get("contrast")["amount"] == 0.1
    assert p.get("autoStretch")["lowPercent"] == 1 and p.get("autoStretch")["highPercent"] == 2
    assert problems == ["imageRules[0] の enhance の「blur」は無視（Unknown correction: blur）",
                        "imageRules[0] の enhance の「levels」は無視（levels takes an object of parameters, not a number.）"]
    saved = enhance_of({"version": 1, "ops": [{"op": "gamma", "gamma": 2}]}, PRESETS["auto"], [], "x")
    assert [op["op"] for op in saved.ops] == ["gamma"]


def test_monochrome_stays_monochrome():
    img = image()
    img[..., 1] = img[..., 0]
    img[..., 2] = img[..., 0]
    out = process(img, PRESETS["vivid"].set("temperature", 0.5))
    assert (out[..., 0] == out[..., 1]).all() and (out[..., 1] == out[..., 2]).all()


def test_dra_after_exposure_uses_the_exposed_values():
    img = image()
    img[..., :3] = np.clip(img[..., :3] // 2 + 40, 0, 255)
    ops = resolve_ops(Pipeline().add("exposure", 1).add("autoStretch", {"method": "minMax"}).ops, count_pixels(img, "rgb"))
    out = process(img, ops)
    for c in range(3):
        assert out[..., c].min() == 0 and out[..., c].max() == 255


def test_transparent_pixels_are_left_alone_and_not_counted():
    img = image()
    img[:10, :, :3] = 255
    img[:10, :, 3] = 0
    out = process(img, Pipeline().add("autoStretch", {"method": "minMax"}).add("sharpen", 2))
    assert np.array_equal(out[:10], img[:10])


def test_sharpen_on_tiles_with_margin_equals_the_whole():
    img = image(64, 64)
    p = Pipeline().add("contrast", 0.2).add("sharpen", {"amount": 1, "radius": 1.5})
    whole = process(img, p)
    m = p.margin
    tile = process(img[:32 + m, :32 + m], p, mode="rgb")[:32, :32]
    assert np.array_equal(tile, whole[:32, :32])


def test_raw_stretch_leaves_out_an_untagged_fill_value():
    rng = np.random.default_rng(5)
    band = rng.normal(300, 30, (60, 60))
    band[:, :15] = -9999   # a quarter of fill: more than a 2 % clip
    stats = sample_raster_histogram([band], valid_mask([band]))
    s = compute_raster_stretch(stats, {"lowPercent": 2, "highPercent": 2})
    assert 200 < s["black"][0] < 300 < s["white"][0] < 400
    rgba = stretch_to_rgba([band], valid_mask([band]), s["black"], s["white"])
    assert (rgba[:, :15, :3] == 0).all() and rgba[:, 15:, 0].mean() > 100



def test_a_border_of_one_value_is_left_out_of_the_range():
    a = np.full((200, 200), 0, np.uint16)
    valid = np.ones(a.shape, dtype=bool)
    assert without_fill([a], valid) is None  # (one colour: no range)
    a[:, 195:] = np.arange(1000, 2000).reshape(200, 5)
    assert (without_fill([a], valid) == (a > 0)).all()
    assert (without_fill([65535 - a], valid) == (a > 0)).all()
    a[:, 150:] = 1500
    assert without_fill([a], valid) is valid  # (three quarters only: part of the picture)
    a[:] = 0
    a[0, :10] = np.arange(10) + 1000
    assert without_fill([a], valid) is None  # (a few stray pixels)
    assert without_fill([a], np.zeros(a.shape, dtype=bool)) is None


def sar_db(size=1600, fill=-9999.0, turned=0.2, beside=0):
    """
    A SAR image in dB turned in its north-up box, `fill` around it not declared as no data, and that averaged 8 × 8 as a
    pyramid's level is: (the level, where it is the image alone, where it holds any of it).
    """
    y, x = np.mgrid[0:size, 0:size] - size / 2
    inside = (abs(x * np.cos(turned) + y * np.sin(turned)) < size * 0.4) & (abs(y * np.cos(turned) - x * np.sin(turned)) < size * 0.4)
    power = np.random.default_rng(3).exponential(np.where(x < 0, 0.004, 0.08))
    a = np.where(inside, 10 * np.log10(power + 1e-6), fill)
    mean = lambda v: v.reshape(size // 8, 8, size // 8, 8).mean(axis=(1, 3))  # noqa: E731
    share = mean(inside.astype(np.float64))
    return mean(a).astype(np.float32), share == 1, share > 0


@pytest.mark.parametrize("fill", [-9999.0, -999.0, -3.4028234663852886e38, 65535.0])
@pytest.mark.parametrize("method", ["percentClip", "minMax", "standardDeviation"])
def test_a_border_and_the_pixels_a_pyramid_mixed_with_it_are_left_out(fill, method):
    a, image, some = sar_db(fill=fill)
    valid = np.ones(a.shape, dtype=bool)
    assert 0.005 < (some & ~image).mean() < 0.02  # (more than DRA leaves out: with them the image was white)
    seen = without_border([a], valid)
    assert not (seen & ~image).any() and (seen & image).sum() > 0.9 * image.sum()
    s = compute_raster_stretch(sample_raster_histogram([a], seen), {"method": method})
    assert -60 < s["black"][0] < -20 and -15 < s["white"][0] < 5
    # Three bands are left out together.
    assert (without_border([a, a, a], valid) == seen).all()


def test_a_border_thinner_than_a_pyramid_s_pixel_is_left_out():
    a, _image, _some = sar_db(fill=-15.0)
    a[0] = a[:, 0] = a[0] * 0.8 - 9999 * 0.2  # (two of the ten rows and columns)
    seen = without_border([a], np.ones(a.shape, dtype=bool))
    assert not seen[0].any() and not seen[:, 0].any() and seen[1:, 1:].all()


def test_what_is_not_a_border_stays():
    rng = np.random.default_rng(4)
    valid = np.ones((200, 200), dtype=bool)
    # Dark pixels all over calm water, and bright targets (saturated) as large as they may be.
    sea = np.where(rng.random(valid.shape) < 0.3, 0, rng.integers(1, 60, valid.shape)).astype(np.uint8)
    assert without_border([sea], valid).mean() > 0.99
    city = rng.gamma(2, 60, valid.shape).clip(0, 255).astype(np.uint8)
    city[50:60, 50:60] = 255
    assert without_border([city], valid)[50:60, 50:60].all()
    # Classes and masks.
    classes = np.repeat(np.repeat(rng.integers(0, 5, (10, 10)), 20, 0), 20, 1).astype(np.uint8)
    assert without_border([classes], valid).all()
    # What the file says is no data already, one colour, nothing at all, and several images' pixels in one row.
    for a, v in ((sea, ~valid), (np.zeros_like(sea), valid), (sea[:1], valid[:1])):
        assert (without_border([a], v) == v).all()


def test_the_border_does_not_brighten_the_little_image_in_view():
    """Standard deviation: 0 over most of the view made half of the image white."""
    a = np.zeros((200, 200), dtype=np.uint16)
    a[:, 175:] = np.random.default_rng(6).rayleigh(500, (200, 25)) + 1
    valid = np.ones(a.shape, dtype=bool)

    def white_share(seen):
        s = compute_raster_stretch(sample_raster_histogram([a], seen), {"method": "standardDeviation"})
        return (stretch_to_rgba([a], valid, s["black"], s["white"])[:, 175:, 0] >= 250).mean()

    assert white_share(valid) > 0.3 and white_share(without_border([a], valid)) < 0.05


def test_image_rules_by_file_name():
    from mikage.core.enhance.rules import file_name_of, image_rule_for, image_rules_of, resolve_bands

    problems = []
    rules = image_rules_of([
        {"label": "Landsat", "match": r"^LC0[89]_.*\.tif$", "preset": "satellite", "enhance": {"contrast": 0.1}, "bands": [4, 3, 2]},
        {"match": r"_MS\.tif$", "bands": ["NIR", "Red", "Green"]},
        {"match": r"_warp\.tif$", "noData": {"auto": False, "values": [0, "x"]}},
        {"match": r"_PAN\.tif$", "caseSensitive": True, "enhance": {"gamma": 1.2}},
        {"match": "(", "preset": "vivid"},
        {"match": "only_label", "label": "何もなし"},
        {"match": "x", "bands": [1, 2]},
    ], problems)
    assert [r.label for r in rules] == ["Landsat", r"_MS\.tif$", r"_warp\.tif$", r"_PAN\.tif$"]
    assert len(problems) == 4 and problems[0].startswith("imageRules[4] の match は正規表現として読み込み不可")
    landsat = rules[0]
    assert landsat.bands == [4, 3, 2]
    assert landsat.pipeline.get("contrast")["amount"] == 0.1
    assert rules[2].no_data == {"auto": False, "values": [0.0]}

    assert file_name_of("https://h/a/LC08_x.tif?sig=1") == "LC08_x.tif"
    assert file_name_of("C:\\img\\lc09_y.TIF") == "lc09_y.TIF"
    assert file_name_of("/data/a%20b_MS.tif") == "a b_MS.tif"
    assert image_rule_for(rules, "C:\\img\\lc09_y.TIF") is landsat      # case ignored
    assert image_rule_for(rules, "/d/s_pan.tif") is None                # caseSensitive
    assert image_rule_for(rules, "/d/s_PAN.tif") is rules[3]

    assert resolve_bands([4, 3, 2], 4, []) == (4, 3, 2)
    assert resolve_bands(["nir ", "RED", "green"], 4, ["Blue", "Green", "Red", "NIR"]) == (4, 3, 2)
    for bands, count, why in [([4, 3, 2], 3, "バンド 4 なし（3 バンドの画像）"), ([1, 2, 3], 1, "バンドが 1 つのみ"),
                              (["SWIR", "Red", "Green"], 4, "「SWIR」という名前のバンドなし")]:
        with pytest.raises(ValueError, match=re.escape(why)):
            resolve_bands(bands, count, ["Blue", "Green", "Red", "NIR"])


def test_histogram_stats_and_bars_as_the_viewer_s_panel():
    from mikage.core.enhance.histogram import bar_heights, channel_bins, channel_stats

    rgba = np.zeros((2, 4, 4), np.uint8)
    rgba[..., 0] = [[0, 10, 10, 99], [255, 255, 255, 99]]
    rgba[..., 3] = [[255, 255, 255, 0], [255, 255, 255, 0]]   # the last column is transparent
    bins = channel_bins(rgba, gray=False)
    assert len(bins) == 3 and bins[0][10] == 2 and bins[0][255] == 3 and bins[0].sum() == 6
    assert channel_stats(bins[0]) == {"min": 0, "max": 255, "mean": pytest.approx(785 / 6), "median": 10, "count": 6}
    assert channel_stats(np.zeros(256)) is None
    # Linear: the ends do not set the scale (they are cut at 1); logarithmic: they do.
    linear = bar_heights(bins, log=False)
    assert linear[0][10] == 1 and linear[0][0] == 0.5 and linear[0][255] == 1
    log = bar_heights(bins, log=True)
    # (G and B are all 0 here: 6 at 0 is the peak of the three.)
    assert log[1][0] == 1 and log[0][255] == pytest.approx(np.log(4) / np.log(7))
    assert all((h == 0).all() for h in bar_heights([np.zeros(256)], log=False))


def test_color_scales_as_the_library_s():
    from mikage.core.enhance.color_scale import apply_palette, color_scale_palette

    red = color_scale_palette("red")
    assert red.shape == (256, 4) and list(red[0]) == [0, 0, 0, 255] and list(red[128]) == [128, 0, 0, 255]
    assert list(color_scale_palette("red", reverse=True)[0]) == [255, 0, 0, 255]
    fade = color_scale_palette("cyan", fade=True)
    assert fade[0, 3] == 0 and fade[255, 3] == 255 and fade[128, 3] == 128
    custom = color_scale_palette([[1, [0, 0, 255]], [0, [255, 0, 0]]])     # sorted by position
    assert list(custom[0][:3]) == [255, 0, 0] and list(custom[255][:3]) == [0, 0, 255]
    with pytest.raises(ValueError):
        color_scale_palette("rainbow")

    rgba = np.array([[[100, 100, 100, 255], [255, 0, 0, 128], [0, 0, 0, 0]]], np.uint8)
    out = apply_palette(rgba, red)
    assert list(out[0, 0]) == [100, 0, 0, 255]            # gray: its own value
    assert list(out[0, 1]) == [54, 0, 0, 128]             # colour: its luminance (0.2126 × 255)
    assert out[0, 2, 3] == 0


def test_color_classes_and_editing_them():
    from mikage.core.enhance.color_classes import (
        class_palette, class_range, class_shares, color_classes, format_class_value, recolor, resize_classes, set_bound,
    )
    from mikage.core.enhance.raster import RasterHistogram

    values = np.repeat([0.0, 10.0, 20.0, 30.0, 40.0], [10, 20, 30, 20, 20])
    hist = RasterHistogram((0.0, 40.0), [np.bincount((values / 10).astype(int), minlength=5).astype(float)], values.size)
    equal = color_classes(hist, method="equal", count=4)
    assert equal["kind"] == "range" and [c["value"] for c in equal["classes"]] == [10, 20, 30, 40]
    assert [c["label"] for c in equal["classes"]] == ["0 – 10", "10 – 20", "20 – 30", "30 – 40"]
    assert class_shares(hist, equal) == pytest.approx([0.3, 0.3, 0.2, 0.2])
    assert class_range(equal) == (0.0, 40.0)
    palette = class_palette(equal)
    assert list(palette[0]) == equal["classes"][0]["color"] and list(palette[255]) == equal["classes"][3]["color"]

    unique = color_classes(hist, method="unique", scale="red")
    assert unique["kind"] == "exact" and [c["label"] for c in unique["classes"]] == ["0", "10", "20", "30", "40"]
    assert unique["classes"][0]["color"] == [0, 0, 0, 255] and unique["classes"][-1]["color"] == [255, 0, 0, 255]
    assert color_classes(hist, method="unique", max_values=3) is None
    assert color_classes(RasterHistogram((0.0, 1.0), [np.zeros(4)], 0)) is None

    # By hand: a bound moves (names that followed the bounds follow), the count grows at the top.
    moved = set_bound(equal, 1, 25)
    assert moved["method"] == "manual" and moved["classes"][1]["label"] == "10 – 25" and moved["classes"][2]["label"] == "25 – 30"
    named = set_bound(dict(equal, classes=[dict(equal["classes"][0], label="低い")] + equal["classes"][1:]), 0, 5)
    assert named["classes"][0]["label"] == "低い"
    grown = resize_classes(equal, 5)
    assert [c["value"] for c in grown["classes"]] == [10, 20, 30, 35, 40]
    assert [c["value"] for c in resize_classes(equal, 2)["classes"]] == [10, 40]
    assert recolor(equal, "red")["classes"][0]["color"] == [0, 0, 0, 255]
    assert format_class_value(0.125, 0.1) == "0.125" and format_class_value(2.5, 100) == "3" and format_class_value(-2.5, 100) == "-3"


def test_per_channel_corrections_are_one_lookup_as_process_gives_them():
    from mikage.core.enhance.process import channel_tables

    img = image(30, 40, seed=4)
    gray = img.copy()
    gray[..., 1] = gray[..., 2] = gray[..., 0]
    per_channel = [
        Pipeline(),
        Pipeline().add("contrast", 0.3).add("gamma", 1.4),
        Pipeline().add("exposure", -0.6).add("levels", {"inBlack": 0.1, "inWhite": 0.8, "gamma": 1.2}).add("temperature", 0.4),
        Pipeline().add("shadows", 0.5).add("highlights", -0.4).add("tint", -0.3).add("brightness", 0.1),
        Pipeline().add("curve", {"points": [[0, 0], [0.4, 0.6], [1, 1]]}),
        Pipeline().add("stretch", {"black": [10, 20, 30], "white": [200, 210, 220]}),
    ]
    for p in per_channel:
        for mode, picture in (("rgb", img), ("gray", gray)):
            tables = channel_tables(p, mode)
            assert tables is not None and all(t.dtype == np.uint8 and t.shape == (256,) for t in tables)
            got = picture.copy()
            for c in range(3):
                got[..., c] = tables[c if mode == "rgb" else 0][picture[..., c]]
            assert np.array_equal(got, process(picture, p, mode=mode)), (p.ops, mode)
    # Steps mixing channels or pixels, and DRA not resolved yet: no tables.
    for p in (Pipeline().add("saturation", 0.2), Pipeline().add("sharpen", {"amount": 1, "radius": 1}),
              Pipeline().add("autoStretch", {})):
        assert channel_tables(p, "rgb") is None
    # Gray drops the colour-only steps, as process does.
    assert channel_tables(Pipeline().add("saturation", 0.2), "gray") is not None


def test_integer_values_are_counted_once_for_the_same_raw_histogram():
    rng = np.random.default_rng(11)
    for dtype, lo, hi in ((np.uint16, 0, 65535), (np.int16, -32768, 32767), (np.uint8, 0, 255)):
        bands = [np.clip(rng.normal((hi + lo) / 2 + 40 * c, (hi - lo) / 40, (70, 60)), lo, hi).astype(dtype) for c in range(3)]
        bands[0][0, :20] = hi  # an untagged fill value far from the rest
        bands[1][3, :5] = lo
        valid = valid_mask(bands)
        valid[10:14] = False
        got = sample_raster_histogram(bands, valid)
        want = sample_raster_histogram([b.astype(np.float64) for b in bands], valid)
        assert got.range == want.range and got.count == want.count
        assert all(np.array_equal(a, b) for a, b in zip(got.bins, want.bins))
        assert compute_raster_stretch(got, {"lowPercent": 1, "highPercent": 1}) == \
            compute_raster_stretch(want, {"lowPercent": 1, "highPercent": 1})


def test_raw_codes_come_from_a_kept_table_for_8_and_16_bit():
    from mikage.core.enhance.raster import code_table, to_codes

    v = np.array([[0, 999, 1000, 1500, 2000, 65535]], dtype=np.uint16)
    assert to_codes(v, 1000, 2000).tolist() == [[0, 0, 0, 128, 255, 255]]
    assert code_table(np.uint16, 1000, 2000)[0] is code_table(np.uint16, 1000.0, 2000.0)[0]
    s = np.array([[-32768, -100, 0, 100]], dtype=np.int16)
    assert to_codes(s, -100, 100).tolist() == to_codes(s.astype(np.float64), -100, 100).tolist() == [[0, 0, 127, 255]]
    assert code_table(np.float32, 0, 1) is None
