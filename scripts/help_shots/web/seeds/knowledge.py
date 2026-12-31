"""ナレッジ（kn-page-*）の撮影のデータ: 貨物船・コンテナ船の観測記録。使い方: knowledge.py <データのフォルダ> <サービスのアドレス>

船の位置と長さは、scripts/help_shots/scenes.py が描いた画像の一覧（files/catalog/images.json）から取る。
光学の画像は、ファイルの色のまま切り抜く（imageRules）。
"""
import json
import os
import sys
import uuid
from datetime import datetime, timezone

from common import RECORDS, Server


def main(data: str, rest: str) -> None:
    server = Server(data, rest)
    server.settings(users=f"{rest}/People/FeatureServer/0", imageRules=[{"match": "^OPT", "enhance": {"contrast": 0}}])
    rows = server.rows(RECORDS)
    known, first = {r["IMAGE_ID"] for r in rows}, {k: v for k, v in rows[0].items() if k != "OBJECTID"}
    with open(os.path.join(data, "files", "catalog", "images.json"), encoding="utf-8") as f:
        images = json.load(f)
    adds = []
    for image in images:
        name = image["id"]
        at = int(datetime.strptime("".join(name.split("_")[1:]), "%Y%m%d%H%M").replace(tzinfo=timezone.utc).timestamp() * 1000)
        for ship in image["ships"]:
            n = ship["n"]
            if n not in (0, 2) or name in known and n < 2:  # 見本の記録がある船と、ほかの船は除く
                continue
            row = {**first, "OBS_ID": str(uuid.uuid4()), "IMAGE_ID": name, "IMAGE_NAME": f"{name}.tif", "IMAGE_TIME": at, "KIND": "船舶 > 貨物船" if n == 0 else "船舶 > 貨物船 > コンテナ船",
                   "OBJECT_ID": f"00000000-0000-0000-0000-{n + 1:012d}", "OBJECT_NAME": f"船舶-{n + 1}", "LENGTH_M": float(ship["length"]), "HEADING": None, "NOTE": "", "CONFIDENCE": "確実",
                   "SATELLITE": f"{name[:3]}-{name[3:5]}", "CREATED_AT": at + 5_400_000, "UPDATED_AT": at + 5_400_000}
            adds.append({"attributes": row, "geometry": {"x": ship["lon"], "y": ship["lat"]}})
    server.add(RECORDS, adds)


if __name__ == "__main__":
    main(*sys.argv[1:3])
