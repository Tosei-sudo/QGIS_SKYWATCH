"""
観測記録の取り込み（外部判読）の例: 外部の判読システムの CSV を規定形式に直して、関数 import_observations で
MIKAGE の観測記録に流し込む。説明は python.md、規定形式は README.md。

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" example_from_csv.py example.csv --dry-run
    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" example_from_csv.py example.csv

上の 4 つの定数（PLUGINS・CONFIG・SYSTEM・KIND_OF）と to_data の列名を、外部システムに合わせて書き換えて使う。
終了コード: 0 すべて入った（変更なし・人が変更・削除済みを含む）、1 エラーの記録がある、2 取り込めなかった（後で送り直す）。
"""
import argparse
import csv
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

# MIKAGE のプラグインのフォルダ（mikage）の親。
PLUGINS = r"%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins"
# MIKAGE の設定ファイル（パスか http(s) の URL）。"" ならプラグインのフォルダの config.json。
CONFIG = r"\\fileserver\gis\mikage\config.json"
# 外部システムの名前。記録 ID の元になるので、決めたら変えない。
SYSTEM = "判読システムA"
# 外部システムの種別 → MIKAGE の分類のパス（大分類から " > " でつなぐ）。分類 ID（classId）で書いてもよい。
KIND_OF = {
    "DDH": "船舶 > 艦艇 > 護衛艦",
    "CARGO": "船舶 > 貨物船",
    "AIRCRAFT": "航空機",
}
# CSV の日時に時差がないときの時差（日本時間）。
LOCAL = timezone(timedelta(hours=9))


def to_time(text: str) -> str:
    """CSV の日時（"2026/12/03 09:12:00" など、時差なしは日本時間）を時差つきの ISO 8601 に。"""
    text = text.strip()
    for form in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, form).replace(tzinfo=LOCAL).isoformat()
        except ValueError:
            pass
    # 時差まで書いてあればそのまま（2026-12-03T09:12:00+09:00、…Z）。
    return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat()


def _number(text: str):
    text = (text or "").strip()
    return float(text) if text else None


def to_data(csv_path: str) -> tuple[dict, list[str]]:
    """CSV を規定形式の辞書に。種別に対応のない行は入れず、その記録 ID を返す。"""
    records, skipped = [], []
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            kind = KIND_OF.get(row["種別"].strip())
            if kind is None:
                # 送っても「分類体系にない種別」のエラーで返るので、ここで外して知らせる。
                skipped.append(row["記録ID"])
                continue
            record = {
                "id": row["記録ID"].strip(),
                "time": to_time(row["日時"]),
                "lon": float(row["経度"]),
                "lat": float(row["緯度"]),
                "kind": kind,
            }
            # 任意の項目は、値があるときだけ書く（書かない項目は空になる）。
            if row.get("艦名", "").strip():
                record["name"] = row["艦名"].strip()
            if row.get("追跡ID", "").strip():
                record["thing"] = row["追跡ID"].strip()
            length = _number(row.get("全長", ""))
            if length:
                record["length"] = length
            if row.get("備考", "").strip():
                record["note"] = row["備考"].strip()
            if row.get("画像ID", "").strip():
                record["image"] = {"id": row["画像ID"].strip()}
                if row.get("衛星", "").strip():
                    record["image"]["satellite"] = row["衛星"].strip()
            records.append(record)
    data = {
        "format": "mikage-observations",
        "version": 1,
        "system": SYSTEM,
        "defaults": {"confidence": "推定"},
        "records": records,
    }
    return data, skipped


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="外部の判読システムの CSV を MIKAGE の観測記録に取り込む（例）")
    p.add_argument("csv", help="外部システムの CSV（UTF-8）")
    p.add_argument("--dry-run", action="store_true", help="書かずに判定だけ（試行）")
    p.add_argument("--json", default="", help="規定形式の JSON をこのパスにも書く（確かめる用）")
    args = p.parse_args(argv)

    sys.path.insert(0, os.path.expandvars(PLUGINS))
    from mikage.core.job_tools import UsageError
    from mikage.import_observations import import_observations

    # 設定ファイルの問題・サインインの注意を画面に出す。
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    data, skipped = to_data(args.csv)
    for rid in skipped:
        print(f"種別の対応がないため送らない: {rid}")
    if not data["records"]:
        print("送る記録がない")
        return 1 if skipped else 0
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)

    try:
        result = import_observations(data, CONFIG, save=not args.dry_run, name=os.path.basename(args.csv))
    except UsageError as error:
        # 設定ファイルがない・保存先のラベルが違う・パスワードがないなど。何も書いていない。
        print(f"取り込めない: {error}")
        return 2

    print(result.text())
    for note in result.notes:
        print(f"注意: {note}")
    for o in result.outcomes:
        if o.reason:
            print(f"  {o.index + 1} 件目 {o.id}: {o.action}（{o.reason}）")
    if result.problems or result.stopped:
        # 形が違う（problems）か、サーバーに届かず止まった（stopped）。同じデータを後で送り直す。
        return 2
    return 0 if result.ok and not skipped else 1


if __name__ == "__main__":
    sys.exit(main())
