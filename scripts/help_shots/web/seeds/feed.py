"""新着画像（feed-*）の撮影のデータ: カタログの名前・画像の評価・判読済みの履歴。使い方: feed.py <データのフォルダ> <サービスのアドレス>"""
import sys

from common import CATALOG, DAY, HOUR, NOW, Server, ago

REVIEWS, DONE = "Work/FeatureServer/2", "Work/FeatureServer/3"


def main(data: str, rest: str) -> None:
    server = Server(data, rest)
    config = server.settings()
    config["imageCatalogs"][0]["label"] = "衛星画像"
    server.settings(imageCatalogs=config["imageCatalogs"])
    images = sorted(server.rows(CATALOG), key=lambda r: -r["ACQ_TIME"])
    seen = next(r for r in images if r["SENSOR_NAME"].startswith("OPT") and r["REG_TIME"] < NOW - HOUR)
    sar = next(r for r in images if r["SENSOR_NAME"].startswith("SAR") and r["ACQ_TIME"] < seen["ACQ_TIME"])
    server.update(CATALOG, [{"OBJECTID": seen["OBJECTID"], "NOTE": "横須賀港 定期観測"}])
    at = seen["REG_TIME"] + 24 * 60_000  # 登録されてから判読済みにする
    review = {"IMAGE_ID": seen["IMG_ID"], "IMAGE_NAME": seen["IMG_ID"], "IMAGE_TIME": seen["ACQ_TIME"], "SATELLITE": seen["SENSOR_NAME"], "REVIEWED_BY": "佐藤", "REVIEWED_AT": at}
    server.add(REVIEWS, [
        {**review, "REVIEW_ID": "{A0000000-0000-4000-8000-000000000001}", "NAMED_AREA_ID": "NA-000101", "NAMED_AREA_NAME": "横須賀港", "RATING": "可", "VISIBLE_PCT": 90},
        {**review, "REVIEW_ID": "{A0000000-0000-4000-8000-000000000002}", "NAMED_AREA_ID": "NA-000102", "NAMED_AREA_NAME": "横須賀本港", "RATING": "不可", "VISIBLE_PCT": 20, "REASONS": "雲"}])
    done = [(r["IMG_ID"], r["SENSOR_NAME"], r["ACQ_TIME"], read) for r, read in ((seen, at), (sar, at - 7 * 60_000))]
    for days, clock, sensor in ((1, "14:32", "SAR-Y1"), (1, "10:15", "OPT-X2"), (2, "16:48", "OPT-X1")):
        at = ago(days, clock)
        taken = (at - DAY) // HOUR * HOUR + 13 * 60_000
        done.append((image_id(sensor, taken), sensor, taken, at))
    server.add(DONE, [{"IMAGE_ID": i, "CATALOG_NAME": "衛星画像", "SENSOR": s, "IMAGE_TIME": t, "DONE_USER": "suzuki", "DONE_AT": at} for i, s, t, at in done])
    print(seen["IMG_ID"])  # カードを写す画像


def image_id(sensor: str, taken: int) -> str:
    """模擬サーバーの画像と同じ形の ID（日時は UTC）。"""
    from datetime import datetime, timezone
    return f"{sensor.replace('-', '')}_{datetime.fromtimestamp(taken / 1000, timezone.utc):%Y%m%d_%H%M}"


if __name__ == "__main__":
    main(*sys.argv[1:3])
