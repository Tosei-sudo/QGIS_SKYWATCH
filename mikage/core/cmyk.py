"""
CMYK を RGB に (tsudo 2026-12-10, 「CMYKのジオTIFFを、RGBバンドに変換するプロセッシングツール」):
the simple formula, without an ICC profile (tsudo chose it over the ICC one)

    R = (1 − C)(1 − K),  G = (1 − M)(1 − K),  B = (1 − Y)(1 − K)

with the inks 0–1 of their 100 % value (`full`: 255 for 8 bits, 65535 for
16 bits, 1 or 100 for floats, by what the file holds). The output's no-data
value is kept for the pixels without a value (all four inks at the input's
no-data value, or transparent): a real pixel's band that happens to equal it
moves by one step (QGIS hides a pixel when any one of its bands is no data,
and a pure colour has a 0 band).

No QGIS or GDAL here (qgis_io/cmyk_io.py reads and writes the files).
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

#: The 100 % ink value of an integer type (numpy's names).
INTEGER_FULL = {"uint8": 255, "uint16": 65535, "int16": 32767, "uint32": 4294967295, "int32": 2147483647}
#: The ranges a float image's inks are in: the first its largest value fits (0–1, %, 8 bits, 16 bits).
FLOAT_FULLS = (1.0, 100.0, 255.0, 65535.0)
#: What a band is marked as (GDAL's colour interpretation names): the CMYK ones in their order, and the RGB ones.
CMYK_NAMES = ("Cyan", "Magenta", "Yellow", "Black")
RGB_NAMES = ("Red", "Green", "Blue")


def full_of(dtype, largest: Optional[float] = None, nbits: Optional[int] = None) -> float:
    """
    The 100 % ink value of an image of `dtype`: its bits' largest value (`nbits`
    for a 12-bit image in 16 bits), or for floats the first of 1, 100, 255 and
    65535 that holds `largest` (the largest value seen).
    """
    name = np.dtype(dtype).name
    if name in INTEGER_FULL:
        if nbits and 0 < nbits < np.dtype(dtype).itemsize * 8:
            return float(2 ** nbits - 1)
        return float(INTEGER_FULL[name])
    if largest is not None and np.isfinite(largest):
        for full in FLOAT_FULLS:
            if largest <= full:
                return full
    return FLOAT_FULLS[-1] if largest is not None and np.isfinite(largest) else FLOAT_FULLS[0]


def band_order(interpretations: Sequence[str], alphas: Sequence[int] = ()) -> tuple[Optional[tuple[int, int, int, int]], str]:
    """
    The bands (1-based) of C, M, Y and K by how they are marked
    (`interpretations`: GDAL's colour interpretation names, band 1 first;
    `alphas`: the alpha bands), and how they were found: "marked" (each of
    Cyan・Magenta・Yellow・Black once), "guessed" (the first four value bands:
    a 4-band image written as RGB, as GDAL does by default, may well hold CMYK;
    the tool is chosen for it), or (None, "rgb") / (None, "few") when there are
    fewer than four value bands (RGB or RGBA; others).
    """
    names = [str(n or "") for n in interpretations]
    found = [names.index(n) + 1 if names.count(n) == 1 else 0 for n in CMYK_NAMES]
    if all(found):
        return (found[0], found[1], found[2], found[3]), "marked"
    values = [i + 1 for i in range(len(names)) if i + 1 not in set(alphas)]
    if len(values) < 4:
        return None, "rgb" if any(n in RGB_NAMES for n in names) else "few"
    return (values[0], values[1], values[2], values[3]), "guessed"


def out_no_data(in_no_data: Optional[float], transparent: bool, out_dtype) -> Optional[float]:
    """
    The output's no-data value: the input's when the output type holds it,
    else (or for transparent pixels without one) 0, or NaN for floats; None
    when the input has neither.
    """
    kind = np.dtype(out_dtype)
    if in_no_data is not None and np.isfinite(in_no_data):
        if kind.kind == "f":
            return float(in_no_data)
        info = np.iinfo(kind)
        if float(in_no_data).is_integer() and info.min <= in_no_data <= info.max:
            return float(in_no_data)
        return 0.0
    if in_no_data is not None or transparent:  # NaN, or only an alpha band / a mask
        return float("nan") if kind.kind == "f" else 0.0
    return None


def to_rgb(c: np.ndarray, m: np.ndarray, y: np.ndarray, k: np.ndarray, full: float, out_dtype, out_full: float,
           valid: Optional[np.ndarray] = None, no_data: Optional[float] = None) -> np.ndarray:
    """
    The RGB (3 × rows × columns of `out_dtype`, 0–`out_full`) of the inks
    (each 0–`full`, clipped), with `no_data` where `valid` is False; a valid
    pixel's band equal to `no_data` moves one step toward the middle.
    """
    kind = np.dtype(out_dtype)
    inks = [np.clip(np.asarray(a, np.float32) / np.float32(full), 0, 1) for a in (c, m, y, k)]
    paper = 1 - inks[3]
    rgb = np.stack([(1 - ink) * paper for ink in inks[:3]]) * np.float32(out_full)
    if kind.kind != "f":
        rgb = np.rint(rgb)
    out = rgb.astype(kind)
    if no_data is not None:
        if valid is None:
            valid = np.ones(out.shape[1:], bool)
        if kind.kind != "f" or np.isfinite(no_data):
            step = 1 if no_data < out_full / 2 else -1
            same = (out == kind.type(no_data)) & valid[None]
            if same.any():
                out[same] = kind.type(no_data + step)
        out[:, ~valid] = kind.type(no_data)
    return out
