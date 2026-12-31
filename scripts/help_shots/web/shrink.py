"""撮った写真（2 倍）をヘルプの大きさにして置く。

    python3 shrink.py <元の PNG> <置く PNG> [幅（既定 760）]

色を 256 に減らして軽くする（200 KB より大きいときは知らせる）。
"""
import os
import sys

from PIL import Image

source, target = sys.argv[1:3]
width = int(sys.argv[3]) if len(sys.argv) > 3 else 760
image = Image.open(source).convert("RGB")
if image.width > width:
    image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
image.quantize(256, method=Image.Quantize.MAXCOVERAGE, kmeans=3, dither=0).save(target, optimize=True)
size = os.path.getsize(target)
print(f"{os.path.basename(target)} {image.width}×{image.height} {size // 1024} KB" + ("（大きい）" if size > 200 * 1024 else ""))
