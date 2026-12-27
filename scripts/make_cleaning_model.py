"""
Makes the network of 画像補正「クリーニング（光学）」 (mikage/resources/models/cleaning.onnx; mikage/core/enhance/cleaning.py
says what it does). Run once by whoever changes it; the plugin carries only the file it makes.

    python3 scripts/make_cleaning_model.py fetch  --folder DIR            # 17 parts of 7 scenes, 800 MB
    python3 scripts/make_cleaning_model.py train  --folder DIR [--minutes 40] [--threads 3]
    python3 scripts/make_cleaning_model.py export --folder DIR            # writes mikage/resources/models/cleaning.onnx

Needs PyTorch and onnx (in an environment of their own, not QGIS's), and GDAL for `fetch`.

The pictures: Planet's open SkySat scenes of about 0.5 m (https://www.planet.com/data/stac/open-skysat-data/, CC BY 4.0),
averaged to 0.625 m. Walvis Bay is not among them: it is what the network is judged on. From each a pair is made: the
truth at 1.25 m, and what a 2.5 m camera would have seen of it: the blur of its optics (a Gaussian of 0.45–1.05 pixels),
each 2.5 m pixel the mean of what it covers, the sensor's noise (shot and read noise, from hardly any to that of a dark
PlanetScope scene; in part grainy, as in resampled products, and in part common to the bands). Contrast and brightness
vary, and a quarter of the pairs is one band (panchromatic).

What it is taught: the difference from the truth, of the pixels and of their steps to the next (L1). No adversarial or
perceptual loss: those reward a picture that looks sharp, and draw detail the image does not have.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import time
import urllib.request

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(ROOT, "mikage", "resources", "models", "cleaning.onnx")
SOURCE = "https://www.planet.com/data/stac/open-skysat-data/"
#: Name -> (its folder there, how many parts of 5000² pixels are taken: those with the most detail).
SCENES = {
    "sf2": ("san-francisco/20210101_184738_ssc13_u0001", 4), "ang": ("angkor-wat/20201214_032228_ssc3_u0001", 1),
    "sp": ("sp-crater/20201214_180159_ssc12_u0001", 1), "coc": ("cocabamba-peru/20201230_151832_ssc13_u0001", 1), "tar": ("20201211_223832_ssc4_u0001", 3),
    "mop": ("20201211_103040_ssc12_u0001", 3), "kam": ("20201213_083452_ssc1_u0001", 4),
}
#: The network: its layers' channels and how many there are (0.6 s a megapixel on 4 cores), and what it takes at once.
CHANNELS, LAYERS, TILE = 32, 10, 256
#: Pixels a side of the training pairs, and pairs a step.
PATCH, BATCH = 48, 16


# ---- the pictures -------------------------------------------------------------------------------------------

def fetch(folder: str) -> None:
    from osgeo import gdal

    gdal.UseExceptions()
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    os.makedirs(folder, exist_ok=True)
    side = 5000
    for name, (path, count) in SCENES.items():
        with urllib.request.urlopen(f"{SOURCE}{path}/{path.split('/')[-1]}.json", timeout=60) as answer:
            assets = json.load(answer)["assets"]
        image = gdal.Open("/vsicurl/" + assets["visual:ortho_visual"]["href"])
        f = max(1, image.RasterXSize // 500)
        light = image.ReadAsArray(buf_xsize=image.RasterXSize // f, buf_ysize=image.RasterYSize // f)[:3].astype(np.float32).mean(0)
        n, found = side // f, []
        for y in range(0, light.shape[0] - n, n // 2):
            for x in range(0, light.shape[1] - n, n // 2):
                part = light[y:y + n, x:x + n]
                if (part < 2).mean() < 0.02:  # (not the black border)
                    found.append((np.abs(np.diff(part, axis=1)).mean() * (1 - (part > 250).mean()), x * f, y * f))
        taken: list = []
        for _detail, x, y in sorted(found, reverse=True):
            if len(taken) < count and all(abs(x - a) >= 0.7 * side or abs(y - b) >= 0.7 * side for a, b in taken):
                taken.append((x, y))
        for i, (x, y) in enumerate(taken):
            part = image.ReadAsArray(x, y, side, side, buf_xsize=4000, buf_ysize=4000, resample_alg=gdal.GRIORA_Average)[:3]
            np.save(os.path.join(folder, f"{name}_{i}.npy"), part)
            print(name, i, x, y, flush=True)


# ---- the pairs ----------------------------------------------------------------------------------------------

def _gauss(sigma):
    import torch

    x = torch.arange(-9, 10).float()
    k = torch.exp(-x * x / (2 * sigma * sigma))
    return k / k.sum()


def blurred(a, sigma):
    """B × C × H × W, each picture with its own `sigma` (pixels)."""
    import torch
    import torch.nn.functional as fn

    b, c, h, w = a.shape
    kernels = torch.stack([_gauss(s) for s in torch.as_tensor(sigma).float().expand(b)]).repeat_interleave(c, 0)
    a = fn.pad(a.reshape(1, b * c, h, w), (9, 9, 9, 9), "reflect")
    a = fn.conv2d(a, kernels[:, None, :, None], groups=b * c)
    return fn.conv2d(a, kernels[:, None, None, :], groups=b * c).reshape(b, c, h, w)


def coarse(a, sigma):
    """What a 2.5 m camera sees of 0.625 m pictures: its optics' blur (`sigma` of its pixels), then its pixels."""
    b = blurred(a, sigma * 4)
    return (b[:, :, 1::4, 1::4] + b[:, :, 2::4, 1::4] + b[:, :, 1::4, 2::4] + b[:, :, 2::4, 2::4]) / 4


def truth(a):
    import torch.nn.functional as fn

    return fn.avg_pool2d(blurred(a, 0.55), 2)


def noisy(a, k, grain, common: float):
    """`a` (0–255) with a sensor's noise `k` times the usual; `grain`: how wide its grain is; `common`: the bands' share."""
    import torch

    n = torch.randn(a.shape)
    g = blurred(n, torch.clamp(grain, min=0.05))
    n = g / g.std((1, 2, 3), keepdim=True)
    if common:
        n = n * (1 - common) ** 0.5 + n.mean(1, keepdim=True) * 3 ** 0.5 * common ** 0.5
    k = k.reshape(-1, 1, 1, 1)
    return a + n * torch.sqrt((0.8 * k) ** 2 + (0.16 * k) ** 2 * a.clamp(min=0))


def pairs(scenes: list, rng):
    """One step's pairs, 0–1: (B × 3 × PATCH², the truth at twice its pixels)."""
    import torch

    side, parts = PATCH * 4 + 48, []
    while len(parts) < BATCH:
        scene = scenes[rng.integers(len(scenes))]
        y, x = rng.integers(0, scene.shape[1] - side, 2)
        p = scene[:, y:y + side, x:x + side]
        if (p == 0).mean() > 0.05 or p.std() < 6 and rng.random() < 0.5:  # (the border; half of the flat ones)
            continue
        p = p[:, ::rng.choice([1, -1]), ::rng.choice([1, -1])]
        parts.append((p.transpose(0, 2, 1) if rng.random() < 0.5 else p).copy())
    a = torch.from_numpy(np.stack(parts)).float()

    def some(low, high):
        return torch.empty(BATCH).uniform_(low, high)
    mean = a.mean((1, 2, 3), keepdim=True)
    a = ((a - mean) * torch.exp(some(-0.7, 0.8)).reshape(-1, 1, 1, 1) + mean + some(-25, 25).reshape(-1, 1, 1, 1)).clamp(-10, 265)
    gray = torch.rand(BATCH) < 0.25
    a[gray] = a[gray].mean(1, keepdim=True).expand(-1, 3, -1, -1)
    seen = coarse(a, some(0.45, 1.05))
    k = torch.where(torch.rand(BATCH) < 0.65, some(0.2, 3.5), some(3, 8))
    grain = torch.where(torch.rand(BATCH) < 0.6, some(0, 1.3), torch.zeros(BATCH))
    given = noisy(seen, k, grain, float(rng.random() * 0.5 * (rng.random() < 0.6)))
    given[gray] = seen[gray] + (given[gray] - seen[gray])[:, :1]
    return given[:, :, 6:-6, 6:-6] / 255, truth(a)[:, :, 12:-12, 12:-12] / 255


# ---- the network --------------------------------------------------------------------------------------------

def network():
    import torch.nn as nn
    import torch.nn.functional as fn

    class Net(nn.Module):
        """LAYERS plain 3 × 3 convolutions with skips, their result added to the picture enlarged (bilinear)."""

        def __init__(self):
            super().__init__()
            layers = [nn.Conv2d(3, CHANNELS, 3, padding=1), nn.PReLU(CHANNELS)]
            for _ in range(LAYERS):
                layers += [nn.Conv2d(CHANNELS, CHANNELS, 3, padding=1), nn.PReLU(CHANNELS)]
            self.b = nn.Sequential(*layers)
            self.o = nn.Conv2d(CHANNELS, 12, 3, padding=1)
            nn.init.zeros_(self.o.weight)
            nn.init.zeros_(self.o.bias)

        def forward(self, x):
            f = x
            for i in range(0, len(self.b), 2):
                g = self.b[i + 1](self.b[i](f))
                f = g + f if i and i % 4 == 0 else g
            return fn.pixel_shuffle(self.o(f), 2) + fn.interpolate(x, scale_factor=2, mode="bilinear", align_corners=False)

    return Net()


def train(folder: str, minutes: float, threads: int) -> None:
    import torch

    torch.set_num_threads(threads)
    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    scenes = [np.load(path) for path in sorted(glob.glob(os.path.join(folder, "*.npy")))]
    net = network().to(memory_format=torch.channels_last)
    steps = torch.optim.Adam(net.parameters(), 1.5e-3)
    mean = {k: v.clone() for k, v in net.state_dict().items()}  # (of the last steps' weights: what is kept)
    target, start, i, shown = os.path.join(folder, "cleaning.pt"), time.time(), 0, 0.0
    while (done := (time.time() - start) / (60 * minutes)) < 1:
        for group in steps.param_groups:
            group["lr"] = 1.5e-3 * (0.5 + 0.5 * np.cos(np.pi * done)) + 1e-6
        given, wanted = pairs(scenes, rng)
        off = net(given.to(memory_format=torch.channels_last)) - wanted
        level = torch.sqrt(off ** 2 + 1e-6).mean()
        slope = (off[..., 1:] - off[..., :-1]).abs().mean() + (off[..., 1:, :] - off[..., :-1, :]).abs().mean()
        steps.zero_grad()
        (level + 0.5 * slope).backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
        steps.step()
        with torch.no_grad():
            for k, v in net.state_dict().items():
                mean[k].mul_(0.995).add_(v, alpha=0.005)
        i, shown = i + 1, 0.98 * shown + 0.02 * float(level)
        if i % 250 == 0:
            print(i, round(time.time() - start), f"{255 * shown:.3f}", flush=True)
            torch.save(mean, target)
    torch.save(mean, target)


def export(folder: str, target: str = MODEL) -> None:
    import torch

    net = network()
    net.load_state_dict(torch.load(os.path.join(folder, "cleaning.pt")))
    net.eval()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    # One size (core/enhance/cleaning.TILE): DirectML prepares the network for it once.
    torch.onnx.export(net, torch.rand(1, 3, TILE, TILE), target, input_names=["x"], output_names=["y"], opset_version=17, dynamo=False)
    print(target, os.path.getsize(target))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("fetch", "train", "export"))
    parser.add_argument("--folder", required=True, help="where the pictures and the weights are kept")
    parser.add_argument("--minutes", type=float, default=40)
    parser.add_argument("--threads", type=int, default=3)
    chosen = parser.parse_args()
    if chosen.step == "fetch":
        fetch(chosen.folder)
    elif chosen.step == "train":
        train(chosen.folder, chosen.minutes, chosen.threads)
    else:
        export(chosen.folder)
