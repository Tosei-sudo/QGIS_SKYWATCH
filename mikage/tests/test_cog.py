"""
裏で COG に変換して描画を速くする (`localCopy.cog`, core/cog.py; tsudo
2026-12-16): the settings, which images are slow to draw, and how
gdal_translate is told to make the COG.
"""
from mikage.core.cog import (
    MB, Raster, compression, file_name, room_needed, translate_args, why_not, why_slow,
)
from mikage.core.config import parse_config
from mikage.core.local_copy import COG, COPY, CopyInfo, LocalCopyOptions, local_copy_of, meta_of


def raster(driver="GTiff", size=(12000, 12000), bands=3, block=(12000, 1), sample=2, **kw):
    return Raster(driver, size[0], size[1], bands, block, sample, **kw)


def test_settings():
    problems = []
    assert local_copy_of({}, problems) == LocalCopyOptions() and LocalCopyOptions().cog
    assert LocalCopyOptions().cog_min_mb == 300
    got = local_copy_of({"cog": False, "cogMinMB": 50}, problems)
    assert not got.cog and got.cog_min_mb == 50 and not problems
    got = local_copy_of({"cog": "yes", "cogMinMB": -1}, problems)
    assert got.cog and got.cog_min_mb == 300
    assert problems == ["localCopy.cog は true か false で指定", "localCopy.cogMinMB は 0 以上の数（MB）で指定"]
    config, problems = parse_config({"localCopy": {"cog": False}})
    assert not config.local_copy.cog and config.local_copy.enabled and not problems


def test_slow_to_draw():
    # In strips (one row, or a few), a block of the whole image, JPEG 2000, NITF in JPEG / JPEG 2000.
    assert why_slow(raster()) == "帯状（1 行ずつ）"
    assert why_slow(raster(block=(12000, 8))) == "帯状（8 行ずつ）"
    assert why_slow(raster(size=(3000, 3000), block=(3000, 3000))) == "大きなブロック（3,000 × 3,000）"
    assert why_slow(raster("JP2OpenJPEG", block=(1024, 1024))) == "JPEG 2000"
    assert why_slow(raster("NITF", block=(1024, 1024), compression="C8")) == "NITF の JPEG 2000 圧縮"
    assert why_slow(raster("NITF", block=(1024, 1024), compression="c3")) == "NITF の JPEG 圧縮"
    # Tiles, or narrow strips (read whole anyway): fast enough.
    assert why_slow(raster(block=(512, 512))) == ""
    assert why_slow(raster(size=(800, 20000), block=(800, 1))) == ""
    assert why_slow(raster("NITF", block=(1024, 1024), compression="NC")) == ""


def test_which_images():
    assert why_not(raster(), 300) == ""
    assert why_not(raster(size=(4000, 4000)), 300).startswith("小さい（画素 92 MB")
    assert why_not(raster(size=(4000, 4000)), 0) == ""
    assert why_not(raster(block=(512, 512)), 0) == "描画の速い形式（タイル）"
    assert why_not(raster("VRT"), 0) == "VRT（ほかの画像を読む）"
    assert why_not(raster(complex=True, sample=4), 0) == "複素数の画素"
    assert why_not(raster(subdatasets=True), 0) == "複数の画像を含むファイル"
    # A JPEG 2000 file is small, its pixels are not.
    assert why_not(raster("JP2OpenJPEG", block=(1024, 1024)), 300) == ""
    assert room_needed(raster()) == 12000 * 12000 * 3 * 2 * 4 // 3 + MB


def test_how_it_is_made():
    assert compression(["DEFLATE", "ZSTD", "LZW"]) == "ZSTD" and compression(["DEFLATE", "LZW"]) == "DEFLATE"
    args = translate_args("gdal_translate", "source.vrt", "image.part.tif", "ZSTD", "AVERAGE")
    assert args[:3] == ["gdal_translate", "-of", "COG"] and args[-2:] == ["source.vrt", "image.part.tif"]
    text = " ".join(args)
    for part in ("COMPRESS=ZSTD", "LEVEL=1", "PREDICTOR=YES", "NUM_THREADS=1", "OVERVIEW_RESAMPLING=AVERAGE",
                 "GDAL_CACHEMAX 256", "GDAL_NUM_THREADS 1", "GDAL_PAM_ENABLED NO"):
        assert part in text
    assert "LEVEL=1" not in " ".join(translate_args("x", "a", "b", "DEFLATE", "NEAREST"))
    assert file_name("/share/R1C1.TIF") == "R1C1.TIF" and file_name("D:/a/scene.ntf") == "scene.tif"
    assert file_name("/x/画像.jp2") == "画像.tif"


def test_meta_kind():
    info = CopyInfo("/c/cog-1", "/share/a.tif", 10, 1.0, ("a.tif",), 5, 2.0, COG)
    assert info.to_json()["kind"] == "cog" and meta_of("/c/cog-1", info.to_json()) == info
    plain = CopyInfo("/c/1", "/share/a.tif", 10, 1.0, ("a.tif",), 5, 2.0)
    assert "kind" not in plain.to_json() and meta_of("/c/1", plain.to_json()).kind == COPY
    assert meta_of("/c/1", {**plain.to_json(), "kind": "other"}) is None
