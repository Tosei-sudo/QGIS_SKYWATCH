"""MIKAGE の Esri テーブル定義（ArcGIS 側で作るテーブル・フィーチャクラスの一覧）。

docs/admin/esri-tables.md 「Esri 側のテーブル定義」と同じ内容をコードにしたもの。`create_tables.py`（ArcPy）と
`publish_service.py`（ポータルへの公開）が読む。ArcGIS Pro の Python（3.9 以降）でも、
プラグインのテスト（`mikage/tests/test_arcgis_tools.py`）でも読めるよう、標準ライブラリだけを使う。

テーブル・属性を足すときはここに書き、`python3 scripts/sync_tables.py` で docs/admin/esri-tables.md の表などを書き直す（テストが食い違いを見つける）。
"""
from __future__ import annotations

from typing import NamedTuple, Optional


class F(NamedTuple):
    """1 属性。`type` は ArcPy の AddField の型（TEXT・DATE・DOUBLE・LONG・SHORT）。"""
    name: str
    alias: str
    type: str
    length: Optional[int] = None
    #: 設定ファイルの `fields` での役割（README の表の「役割」）。
    role: str = ""


class Table(NamedTuple):
    name: str
    title: str
    #: "POLYGON"・"POINT"・"POLYLINE"・"MULTIPATCH"、形状なしのテーブルは None。
    geometry: Optional[str]
    #: プラグイン（か tools/satellite_editor.html）が書き込むテーブル（作成者・更新者の 4 属性を足す）。
    writable: bool
    #: README の「設定ファイルの項目」。
    setting: str
    fields: tuple = ()
    #: 属性インデックスを張る属性（ID で引く属性）。
    indexes: tuple = ()
    #: 書き込みのテーブルでも作成者・更新者の 4 属性を足さない（False）: 機能の使われ方（利用者名を入れない表）。
    stamped: bool = True
    #: 行の識別符号を ArcGIS のグローバル ID にするテーブル（ほかの表から指さない行。`GLOBAL_ID_TABLES`）。
    global_id: bool = False
    #: 行にファイルを添付できるようにするテーブル（ArcGIS の添付。中身は別の表 `〈表の名前〉__ATTACH`）。
    attachments: bool = False


#: 作成者・更新者の 4 属性（設定ファイルの `editTracking` の既定）。書き込みのテーブルの最後に足す。
EDIT_FIELDS = (
    F("CREATED_DATE", "作成日時", "DATE", None, "createdAt"),
    F("CREATED_USER", "作成者", "TEXT", 255, "createdBy"),
    F("UPDATED_DATE", "更新日時", "DATE", None, "updatedAt"),
    F("UPDATED_USER", "更新者", "TEXT", 255, "updatedBy"),
)

TABLES = (
    Table("TBL_IMAGE_CATALOG", "画像カタログ", "POLYGON", writable=False, setting="imageCatalogs[].url", fields=(
        F("IMAGE_ID", "画像ID", "TEXT", 255, "id"),
        F("ACQUIRED_AT", "撮像日時", "DATE", None, "acquired"),
        F("REGISTERED_AT", "登録日時", "DATE", None, "registered"),
        F("SYSTEM_REGISTERED_AT", "システム登録日時", "DATE", None, "systemRegistered"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("OFF_NADIR", "オフナディア角", "DOUBLE", None, "angle"),
        F("SAT_AZIMUTH", "衛星方位角", "DOUBLE", None, "azimuth"),
        F("FILE_PATH", "ファイルパス", "TEXT", 1000, "source"),
        F("COG_URL", "画像URL", "TEXT", 1000, "source"),
        # 機密区分 (2026-12-23 tsudo): the image's own level by its name (`classification.levels`), empty: the table's.
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_SATELLITE", "衛星カタログ", None, writable=True, setting="satelliteCatalogs[].url", fields=(
        F("SAT_NAME", "衛星名", "TEXT", 255, "name"),
        F("NORAD_ID", "NORAD番号", "TEXT", 64, "id"),
        F("TLE_LINE1", "TLE1行目", "TEXT", 255, "tle1"),
        F("TLE_LINE2", "TLE2行目", "TEXT", 255, "tle2"),
        F("MAX_OFF_NADIR", "最大オフナディア角", "DOUBLE", None, "maxOffNadir"),
        F("MIN_OFF_NADIR", "最小オフナディア角", "DOUBLE", None, "minOffNadir"),
        F("SWATH", "観測幅", "DOUBLE", None, "swath"),
        F("SCENE_LENGTH", "シーン長", "DOUBLE", None, "length"),
        F("LOOK_SIDE", "観測方向", "TEXT", 16, "lookSide"),
        F("SENSOR_TYPE", "センサー種別", "TEXT", 64, "kind"),
        F("SCENES_PER_PASS", "1パスのシーン数", "LONG", None, "scenesPerPass"),
        F("MIN_INTERVAL_MIN", "最小撮像間隔", "DOUBLE", None, "minInterval"),
        F("MAX_PER_DAY", "1日の上限", "LONG", None, "maxPerDay"),
        F("SHOTS_PER_PASS", "1パスの撮像回数", "LONG", None, "shotsPerPass"),
        F("SERIES", "シリーズ", "TEXT", 255, "series"),
        F("LEAD_TIME_H", "発注リードタイム", "DOUBLE", None, "leadTime"),
        F("MIN_SUN_ELEVATION", "太陽高度の下限", "DOUBLE", None, "minSunElevation"),
        F("MAX_SQUINT", "前後の傾きの上限", "DOUBLE", None, "maxSquint"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("RESOLUTION_M", "分解能", "DOUBLE", None, "resolution"),
        F("SAT_SYSTEM", "衛星システム", "TEXT", 255, "system"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
        # 変わらない ID（SAT-000001。2026-12-25 tsudo、assign_ids.py が振る）: TLE のない衛星も、名前を変えた衛星も指せる。
        F("SAT_ID", "衛星ID", "TEXT", 64, "satId"),
    )),
    Table("TBL_SENSOR_MODE", "センサーモード", None, writable=True, setting="sensorCatalogs[].url", fields=(
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("SENSOR_TYPE", "センサー種別", "TEXT", 64, "kind"),
        F("MAX_OFF_NADIR", "最大オフナディア角", "DOUBLE", None, "maxOffNadir"),
        F("MIN_OFF_NADIR", "最小オフナディア角", "DOUBLE", None, "minOffNadir"),
        F("SWATH", "観測幅", "DOUBLE", None, "swath"),
        F("SCENE_LENGTH", "シーン長", "DOUBLE", None, "length"),
        F("LOOK_SIDE", "観測方向", "TEXT", 16, "lookSide"),
        F("SCENES_PER_PASS", "1パスのシーン数", "LONG", None, "scenesPerPass"),
        F("MIN_INTERVAL_MIN", "最小撮像間隔", "DOUBLE", None, "minInterval"),
        F("MAX_PER_DAY", "1日の上限", "LONG", None, "maxPerDay"),
        F("SHOTS_PER_PASS", "1パスの撮像回数", "LONG", None, "shotsPerPass"),
        F("LEAD_TIME_H", "発注リードタイム", "DOUBLE", None, "leadTime"),
        F("MIN_SUN_ELEVATION", "太陽高度の下限", "DOUBLE", None, "minSunElevation"),
        F("MAX_SQUINT", "前後の傾きの上限", "DOUBLE", None, "maxSquint"),
        F("RESOLUTION_M", "分解能", "DOUBLE", None, "resolution"),
        F("IS_DEFAULT", "既定モード", "SHORT", None, "primary"),
        # 変わらない ID（MODE-000001。2026-12-25 tsudo、assign_ids.py が振る）。
        F("MODE_ID", "モードID", "TEXT", 64, "modeId"),
    )),
    Table("TBL_SATELLITE_ALIAS", "衛星名の対応表", None, writable=True, setting="satelliteAliases.url", fields=(
        F("SAT_NAME", "衛星名", "TEXT", 255, "satellite"),
        F("SAT_ID", "衛星ID", "TEXT", 64, "satId"),
        F("ALIAS", "別名", "TEXT", 1000, "alias"),
        # 光学と IR の両方を積む衛星（2026-12-25 tsudo）: その別名の画像の種別。空なら衛星カタログの種別。
        F("SENSOR_TYPE", "種別", "TEXT", 64, "kind"),
    )),
    Table("TBL_IMAGING_REQUEST", "撮像依頼台帳", "POLYGON", writable=True, setting="requestStores[].url", fields=(
        F("REQ_ID", "依頼ID", "TEXT", 64, "id"),
        F("REQ_NAME", "名称", "TEXT", 255, "name"),
        F("MANAGEMENT_NO", "管理番号", "TEXT", 255, "managementNo"),
        F("IDENTIFICATION_NO", "識別番号", "TEXT", 255, "identificationNo"),
        F("REQUEST_GROUP", "チーム", "TEXT", 255, "group"),
        F("TEAM_ID", "チームID", "TEXT", 64, "groupId"),
        F("CATEGORY", "区分", "TEXT", 16, "category"),
        F("ACHIEVE", "達成条件", "TEXT", 16, "achieve"),
        F("START_AT", "開始", "DATE", None, "start"),
        F("END_AT", "終了", "DATE", None, "end"),
        F("REPEAT", "繰り返し", "TEXT", 64, "repeat"),
        F("STATUS", "状態", "TEXT", 16, "status"),
        F("PRIORITY", "優先度", "LONG", None, "priority"),
        F("BOOST", "繰り上げ量", "LONG", None, "boost"),
        F("KIND", "種別", "TEXT", 16, "kind"),
        F("SERIES", "衛星シリーズ", "TEXT", 1000, "series"),
        F("SATELLITES", "衛星", "TEXT", 1000, "satellites"),
        F("SENSOR_MODES", "センサーモード", "TEXT", 1000, "modes"),
        F("OFF_NADIR_MIN", "オフナディア角下限", "DOUBLE", None, "offNadirMin"),
        F("OFF_NADIR_MAX", "オフナディア角上限", "DOUBLE", None, "offNadirMax"),
        F("INCIDENCE_MIN", "入射角下限", "DOUBLE", None, "incidenceMin"),
        F("INCIDENCE_MAX", "入射角上限", "DOUBLE", None, "incidenceMax"),
        F("LOOK_SIDE", "観測方向", "TEXT", 16, "lookSide"),
        F("ORBIT_DIR", "軌道方向", "TEXT", 16, "orbitDir"),
        F("RESOLUTION_MAX", "分解能", "DOUBLE", None, "resolution"),
        F("TIME_OF_DAY", "時間帯", "TEXT", 16, "timeOfDay"),
        F("TIME_FROM", "時刻（から）", "TEXT", 5, "timeFrom"),
        F("TIME_TO", "時刻（まで）", "TEXT", 5, "timeTo"),
        F("CLOUD_NO_GO", "実施しない雲量", "LONG", None, "cloudNoGo"),
        F("TIMES_MIN", "1日の回数下限", "LONG", None, "timesMin"),
        F("TIMES_MAX", "1日の回数上限", "LONG", None, "timesMax"),
        F("TIMES_GAP", "回の間隔", "DOUBLE", None, "timesGap"),
        F("SYSTEMS", "優先システム", "TEXT", 1000, "systems"),
        F("SHAPE_KIND", "範囲の種類", "TEXT", 16, "shapeKind"),
        F("NAMED_AREA_ID", "地域の管理番号", "TEXT", 255, "namedAreaId"),
        F("AREA_FOLLOW", "地域の形に合わせる", "SHORT", None, "areaFollow"),
        F("REQUESTER", "依頼者", "TEXT", 255, "requester"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
        F("CREATED_AT", "登録日時", "DATE", None, "created"),
        F("UPDATED_AT", "更新日時", "DATE", None, "updated"),
        # 2026-12-05 に追加（撮像依頼の承認制）: まとめ役が承認した人と日時。
        F("APPROVED_BY", "承認者", "TEXT", 255, "approvedBy"),
        F("APPROVED_AT", "承認日時", "DATE", None, "approvedAt"),
    )),
    Table("TBL_REQUEST_HISTORY", "撮像依頼の出力履歴", "POLYGON", writable=True, setting="requestStores[].history", fields=(
        F("HISTORY_ID", "履歴ID", "TEXT", 64),
        F("RUN_ID", "出力ID", "TEXT", 64, "runId"),
        F("RUN_DATE", "出力日時", "DATE", None, "runDate"),
        F("TARGET_DAY", "対象日", "TEXT", 16, "day"),
        F("TARGET_DATE", "対象日（日付）", "DATE", None, "targetDate"),
        F("REQ_ID", "依頼ID", "TEXT", 64, "requestId"),
        F("REQ_NAME", "名称", "TEXT", 255, "name"),
        F("MANAGEMENT_NO", "管理番号", "TEXT", 255, "managementNo"),
        F("REQUESTER", "依頼者", "TEXT", 255, "requester"),
        F("REQUEST_GROUP", "チーム", "TEXT", 255, "group"),
        F("TEAM_ID", "チームID", "TEXT", 64, "groupId"),
        F("SYSTEM", "システム", "TEXT", 255, "system"),
        F("SATELLITE", "衛星", "TEXT", 255, "satellite"),
        F("PRIORITY_OUT", "出力優先度", "TEXT", 64, "priority"),
        F("CLOUD", "雲量予報", "DOUBLE", None, "cloud"),
        F("SCENES", "シーン数", "LONG", None, "scenes"),
        F("RESULT", "結果", "TEXT", 64, "result"),
        F("REASON", "理由", "TEXT", 1000, "reason"),
        F("OUTPUT_FILE", "出力ファイル", "TEXT", 1000, "file"),
        F("CAPTURED", "撮像結果", "TEXT", 16, "captured"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("BOOST_DONE", "繰り上げ済み", "LONG", None, "boostDone"),
        F("ADOPTION", "採否", "TEXT", 16, "adoption"),
        F("ADOPTION_REASON", "採否の理由", "TEXT", 1000, "adoptionReason"),
        F("PLANNED_AT", "撮像予定日時", "DATE", None, "plannedAt"),
        F("EXTERNAL_ID", "システム側の番号", "TEXT", 255, "externalId"),
        F("ADOPTION_SOURCE", "採否の入力元", "TEXT", 1000, "adoptionSource"),
        F("MERGED_INTO", "まとめ先の依頼ID", "TEXT", 255, "mergedInto"),
        F("SHOT_ID", "撮像ID", "TEXT", 64, "shotId"),
        F("OCCURRENCE", "その日の回", "LONG", None, "occurrence"),
        F("LINK_ID", "外部連携ID", "TEXT", 32, "linkId"),
        F("PART_NO", "分担の番号", "LONG", None, "part"),
        F("NAMED_AREA_ID", "地域の管理番号", "TEXT", 255, "namedAreaId"),
    )),
    Table("TBL_OBSERVATION", "観測記録", "POINT", writable=True, setting="observationStores[].url", fields=(
        F("OBS_ID", "記録ID", "TEXT", 64, "id"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("IMAGE_NAME", "画像名", "TEXT", 255, "imageName"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("OBJECT_ID", "モノID", "TEXT", 64, "objectId"),
        F("OBJECT_NAME", "モノの名前", "TEXT", 255, "objectName"),
        F("KIND", "種別", "TEXT", 1000, "kind"),
        F("ACTIVITY", "活動", "TEXT", 255, "activity"),
        F("PRESENT", "在不在", "SHORT", None, "present"),
        F("NOTE", "備考", "TEXT", 4000, "note"),
        F("LENGTH_M", "長さ", "DOUBLE", None, "length"),
        F("HEADING", "向き", "DOUBLE", None, "heading"),
        F("WIDTH_M", "幅", "DOUBLE", None, "width"),
        F("PIXEL_X", "画素X", "DOUBLE", None, "pixelX"),
        F("PIXEL_Y", "画素Y", "DOUBLE", None, "pixelY"),
        F("IMAGE_FILE", "画像ファイル", "TEXT", 255, "imageFile"),
        F("SATELLITE", "衛星名", "TEXT", 255, "satellite"),
        F("QUANTITY", "数量", "LONG", None, "quantity"),
        F("BUILDING_ID", "建物ID", "TEXT", 64, "buildingId"),
        # 分類 ID・個体 ID (2026-12-01 tsudo「やりましょうか」): the class and the known individual by id, kept across a rename.
        F("CLASS_ID", "分類ID", "TEXT", 64, "classId"),
        F("MEMBER_ID", "個体ID", "TEXT", 64, "memberId"),
        # 判読の種別 (2026-12-05 tsudo, 判読と同定): the kind as read in that image; KIND is the thing's (同定), rewritten later.
        F("READ_KIND", "判読の種別", "TEXT", 255, "readKind"),
        # 確認の状態 (2026-12-05 tsudo, 観測記録の品質保証): 作業中・確認待ち・差し戻し・確認済み（空は前からの記録で確認済み扱い）.
        F("REVIEW_STATE", "確認の状態", "TEXT", 20, "reviewState"),
        # 候補の種別 (2026-12-10 tsudo「候補の種別の方針を決めて」): 「A か B」の候補（JSON）。KIND はその共通の上位.
        F("KIND_CANDIDATES", "候補の種別", "TEXT", 2000, "candidates"),
        F("CONFIDENCE", "確度", "TEXT", 64, "confidence"),
        F("OBSERVER", "記録者", "TEXT", 255, "recordedBy"),
        F("UPDATED_BY", "更新者名", "TEXT", 255, "updatedBy"),
        F("CREATED_AT", "記録日時", "DATE", None, "created"),
        F("UPDATED_AT", "修正日時", "DATE", None, "updated"),
        F("DELETED_AT", "削除日時", "DATE", None, "deleted"),
        F("UNSEEN_REASON", "不可の理由", "TEXT", 40, "unseen"),
        F("NAMED_AREA_OBJECTID", "地名のOBJECTID", "LONG", None, "namedAreaObjectId"),
        F("SOURCE", "出どころ", "TEXT", 20, "aiSource"),
        F("AI_LAYER", "AI結果のレイヤー", "TEXT", 255, "aiLayer"),
        F("AI_RESULT_ID", "AI結果ID", "TEXT", 64, "aiResultId"),
        F("AI_SCORE", "AI確信度", "DOUBLE", None, "aiScore"),
        F("AI_MODEL", "AIモデル", "TEXT", 255, "aiModel"),
        F("AI_DETECTED_AT", "AI検出日時", "DATE", None, "aiDetectedAt"),
        F("AI_CONTINUATION", "継続の判定", "TEXT", 255, "aiContinuation"),
        # 機密区分 (2026-12-23 tsudo「観測記録にも」): its image's, or raised by hand.
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_OBSERVATION_AREA", "不可範囲・誤検出", "POLYGON", writable=True, setting="observationStores[].areas", fields=(
        F("AREA_ID", "範囲ID", "TEXT", 64, "id"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("IMAGE_NAME", "画像名", "TEXT", 255, "imageName"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("NOTE", "備考", "TEXT", 4000, "note"),
        F("OBSERVER", "記録者", "TEXT", 255, "recordedBy"),
        F("CREATED_AT", "記録日時", "DATE", None, "created"),
        F("UPDATED_AT", "修正日時", "DATE", None, "updated"),
        F("DELETED_AT", "削除日時", "DATE", None, "deleted"),
        F("UNSEEN_REASON", "不可の理由", "TEXT", 40, "unseen"),
        F("SATELLITE", "衛星名", "TEXT", 255, "satellite"),
        F("SOURCE", "出どころ", "TEXT", 20, "aiSource"),
        F("AI_LAYER", "AI結果のレイヤー", "TEXT", 255, "aiLayer"),
        F("AI_RESULT_ID", "AI結果ID", "TEXT", 64, "aiResultId"),
        F("AI_SCORE", "AI確信度", "DOUBLE", None, "aiScore"),
        F("AI_MODEL", "AIモデル", "TEXT", 255, "aiModel"),
        F("AI_DETECTED_AT", "AI検出日時", "DATE", None, "aiDetectedAt"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_TAXONOMY", "分類体系", None, writable=True, setting="observationStores[].taxonomyTable", fields=(
        F("PATH", "分類", "TEXT", 1000, "path"),
        F("CLASS_ID", "分類ID", "TEXT", 64, "id"),
        F("LEVELS", "階層名", "TEXT", 1000, "levels"),
        # 上の分類名も表示する階層 (2026-12-26。LEVELS の中の名前: 派生型の「改良型」を「〇〇級 改良型」と呼ぶ)。
        F("PARENT_NAME_LEVELS", "上の分類名も表示する階層", "TEXT", 1000, "parentNameLevels"),
        F("NAME_LABEL", "名前の見出し", "TEXT", 255, "nameLabel"),
        F("MEMBERS", "個体", "TEXT", 8000, "members"),
        F("SPECS", "諸元", "TEXT", 16000, "specs"),
        # 諸元の全長を数値で（2026-12-02。SPECS にも書く。ここに値があれば読むときはこちら）。
        F("LENGTH_M", "全長（m）", "DOUBLE", None, "length"),
        F("PHOTOS", "参考写真", "TEXT", 8000, "photos"),
        F("ACTIVITIES", "活動", "TEXT", 2000, "activities"),
        # 可動部の平面図 (2026-12-01 作り直し, JSON: core/obs/parts.py).
        F("PART_PLAN", "可動部の平面図", "TEXT", 4000, "plan"),
        # その分類（以下）の諸元の項目 (2026-12-02, JSON: specFields と同じ形 + {"name", "off": true})。
        F("SPEC_FIELDS", "諸元の項目", "TEXT", 4000, "fields"),
        F("SORT_ORDER", "並び順", "LONG", None, "order"),
    )),
    Table("TBL_ALERT_RULE", "通報の条件", None, writable=False, setting="alertReports.rules", fields=(
        F("ALERT_RULE_ID", "条件ID", "TEXT", 64),
        F("KIND", "分類", "TEXT", 1000, "kind"),
        F("ACTIVITIES", "活動", "TEXT", 2000, "activities"),
        F("MIN_CONFIDENCE", "確度の下限", "TEXT", 64, "minConfidence"),
        F("GEOFENCE_NAME", "ジオフェンス", "TEXT", 255, "area"),
        F("GEOFENCE_ID", "ジオフェンスID", "TEXT", 64, "areaId"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
        F("NOTE", "備考", "TEXT", 1000, "note"),
        F("WEIGHT", "重み", "DOUBLE", None, "weight"),
        F("PART_NAME", "可動部", "TEXT", 100, "part"),
        F("PART_STATES", "可動部の状態", "TEXT", 1000, "partStates"),
        F("PART_CHANGE", "状態が変わった", "SHORT", None, "partChange"),
        F("PART_TURN_DEG", "角度の変化（度）", "DOUBLE", None, "partTurn"),
    )),
    Table("TBL_ALERT_GEOFENCE", "ジオフェンス", "POLYGON", writable=False, setting="alertReports.geofences", fields=(
        F("GEOFENCE_ID", "ジオフェンスID", "TEXT", 64, "id"),
        F("NAME", "名前", "TEXT", 255, "name"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
        F("WEIGHT", "重み", "DOUBLE", None, "weight"),
        F("NAME_EN", "英語名", "TEXT", 255, "nameEn"),
    )),
    Table("TBL_NAMED_AREA", "地名のポリゴン", "POLYGON", writable=True, setting="namedAreas・alertReports.namedAreas", fields=(
        F("NAME", "地名", "TEXT", 255, "name"),
        F("KIND", "種類", "TEXT", 64, "kind"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
        F("NAME_EN", "英語名", "TEXT", 255, "nameEn"),
        F("KIND_EN", "種類（英語）", "TEXT", 64, "kindEn"),
        F("NAMED_AREA_ID", "管理番号", "TEXT", 255, "id"),
        F("AREA_USE", "用途", "TEXT", 16, "use"),
        F("NAME_KANA", "よみがな", "TEXT", 255, "kana"),
        F("NAME_ALIAS", "別名", "TEXT", 1000, "alias"),
        F("COUNTRY_CODE", "国", "TEXT", 8, "country"),
        F("CATEGORY_ID", "カテゴリー", "TEXT", 64, "category"),
        F("PARENT_ID", "上位の管理番号", "TEXT", 255, "parent"),
        F("OWNER_GROUP", "担当チーム", "TEXT", 255, "ownerGroup"),
        F("OWNER_TEAM_ID", "担当チームID", "TEXT", 64, "ownerGroupId"),
        F("PRIORITY", "重要度", "LONG", None, "priority"),
        F("COLOR", "色", "TEXT", 32, "color"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
    )),
    Table("TBL_ALERT_LOG", "通報記録", None, writable=True, setting="alertReports.table", fields=(
        F("REPORT_ID", "通報記録ID", "TEXT", 64),
        F("OBS_ID", "記録ID", "TEXT", 64, "obsId"),
        F("REPORT_NAME", "フォーマット名", "TEXT", 255, "report"),
        F("TEXT", "通報文", "TEXT", 4000, "text"),
        F("REPORTED_AT", "通報日時", "DATE", None, "reportedAt"),
        F("REPORTED_BY", "通報者", "TEXT", 255, "reportedBy"),
        F("BATCH_ID", "通報ID", "TEXT", 64, "batch"),
        F("MANUAL", "手動", "SHORT", None, "manual"),
        F("ITEM_TYPE", "項目の種類", "TEXT", 32, "itemType"),
        # 機密区分 (2026-12-23): of what the row was made of, written by MIKAGE.
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_ASSIGNMENT", "分担", None, writable=True, setting="assignments", fields=(
        F("ASSIGNMENT_ID", "分担ID", "TEXT", 64),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("IMAGE_NAME", "画像名", "TEXT", 255, "imageName"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("ASSIGNEE", "担当者", "TEXT", 255, "assignee"),
        F("STATUS", "状態", "TEXT", 16, "status"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
        F("TAKEN_AT", "担当開始", "DATE", None, "takenAt"),
        F("DONE_AT", "完了日時", "DATE", None, "doneAt"),
    )),
    Table("TBL_HANDOVER_MEMO", "引き継ぎメモ", None, writable=True, setting="handover.table", fields=(
        F("MEMO_ID", "メモID", "TEXT", 64),
        F("TEXT", "本文", "TEXT", 100000, "text"),
        F("MEMO", "申し送り", "TEXT", 4000, "memo"),
        F("PERIOD_START", "期間開始", "DATE", None, "start"),
        F("PERIOD_END", "期間終了", "DATE", None, "end"),
        F("WRITTEN_AT", "作成日時", "DATE", None, "writtenAt"),
        F("WRITTEN_BY", "作成者名", "TEXT", 255, "writtenBy"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_EVENT", "イベント", "POLYGON", writable=True, setting="events.layer", fields=(
        F("EVENT_ID", "イベントID", "TEXT", 64, "id"),
        F("EVENT_NAME", "イベント名", "TEXT", 255, "name"),
        F("EVENT_KIND", "種類", "TEXT", 64, "kind"),
        F("STATUS", "状態", "TEXT", 16, "status"),
        F("START_AT", "開始", "DATE", None, "start"),
        F("END_AT", "終了", "DATE", None, "end"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
    )),
    Table("TBL_EVENT_LINK", "イベントの紐付け", None, writable=True, setting="events.links", fields=(
        F("EVENT_ID", "イベントID", "TEXT", 64, "event"),
        F("ITEM_TYPE", "項目の種類", "TEXT", 16, "type"),
        F("ITEM_ID", "項目ID", "TEXT", 128, "item"),
        F("ITEM_LABEL", "項目名", "TEXT", 1000, "label"),
        F("ITEM_TIME", "項目の日時", "DATE", None, "time"),
        F("SOURCE", "出典", "TEXT", 1000, "source"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_AI_RESULT", "外部 AI の結果", "POLYGON", writable=False, setting="aiResultSources[].url", fields=(
        F("RESULT_ID", "結果ID", "TEXT", 128, "id"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("CLASS", "クラス", "TEXT", 255, "class"),
        F("SCORE", "確信度", "DOUBLE", None, "score"),
        F("MODEL", "モデル", "TEXT", 255, "model"),
        F("JOB_ID", "ジョブID", "TEXT", 128, "jobId"),
        F("DETECTED_AT", "検出日時", "DATE", None, "detectedAt"),
        F("OBJECT_NAME", "モノの名前", "TEXT", 255, "name"),
        F("KIND", "種別", "TEXT", 1000, "kind"),
        F("ACTIVITY", "活動", "TEXT", 255, "activity"),
        F("LENGTH_M", "長さ", "DOUBLE", None, "length"),
        F("HEADING", "向き", "DOUBLE", None, "heading"),
        F("WIDTH_M", "幅", "DOUBLE", None, "width"),
        F("NOTE", "備考", "TEXT", 4000, "note"),
    )),
    Table("TBL_DETECTION", "検出結果の転記先", "POLYGON", writable=True, setting="detectionOutputs[].url", fields=(
        F("DETECTION_ID", "検出ID", "TEXT", 64),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("FILE_NAME", "ファイル名", "TEXT", 255, "fileName"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("DETECTED_AT", "検出日時", "DATE", None, "detectedAt"),
        F("SENT_AT", "転記日時", "DATE", None, "sentAt"),
        F("CLASS", "クラス", "TEXT", 255, "class"),
        F("CLASS_ID", "クラス番号", "LONG", None, "classId"),
        F("SCORE", "確信度", "DOUBLE", None, "score"),
        F("MODEL", "モデル", "TEXT", 255, "model"),
        F("STATUS", "状態", "TEXT", 16, "status"),
        F("LON", "経度", "DOUBLE", None, "lon"),
        F("LAT", "緯度", "DOUBLE", None, "lat"),
        F("AREA_M2", "面積", "DOUBLE", None, "area"),
        F("LENGTH_M", "長辺", "DOUBLE", None, "length"),
        F("WIDTH_M", "短辺", "DOUBLE", None, "width"),
        F("HEADING", "向き", "DOUBLE", None, "angle"),
        F("NOTE", "備考", "TEXT", 4000, "note"),
    )),
    Table("TBL_PLACE_NAME", "地名検索", "POINT", writable=False, setting="geocoders[]", fields=(
        F("PLACE_NAME", "地名", "TEXT", 255, ""),
        F("PLACE_NAME_KANA", "読み", "TEXT", 255, ""),
        F("PLACE_ALIAS", "別名", "TEXT", 255, ""),
    )),
    Table("TBL_COUNTRY", "国", "POLYGON", writable=False, setting="alertReports.countries", fields=(
        F("COUNTRY_CODE", "国コード", "TEXT", 8, "code"),
        F("COUNTRY_NAME", "国名", "TEXT", 255, "name"),
        F("COUNTRY_NAME_EN", "国名（英語）", "TEXT", 255, "nameEn"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
    )),
    # 一覧の最後に足した（既に公開したサービスのレイヤー番号を変えないため）。
    Table("TBL_REQUEST_GROUP", "チーム", None, writable=True, setting="requestStores[].groups", fields=(
        F("TEAM_ID", "チームID", "TEXT", 64, "id"),
        F("GROUP_NAME", "チーム名", "TEXT", 255, "name"),
        F("MEMBERS", "メンバー", "TEXT", 4000, "users"),
        F("SORT_ORDER", "表示順", "LONG", None, "order"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
        # 2026-12-05 に追加（撮像依頼の承認制）: 上のグループ（部の下の課など）と、メンバーを持つポータルのグループ。
        F("PARENT_GROUP", "親チーム", "TEXT", 255, "parent"),
        F("PARENT_TEAM_ID", "親チームID", "TEXT", 64, "parentId"),
        F("PORTAL_GROUP", "ポータルのグループ", "TEXT", 64, "portalGroup"),
        # まとめ役（依頼を承認する人）: まとめ役用のポータルのグループ、なければ利用者名のカンマ区切り。
        F("COORDINATOR_GROUP", "まとめ役のポータルのグループ", "TEXT", 64, "coordinatorGroup"),
        F("COORDINATORS", "まとめ役", "TEXT", 4000, "coordinators"),
        # 2026-12-07 に追加（観測記録の二重確認をチームごとのオプトインに）: 1 でこのチームと下のチームの人の記録を確認に回す。
        F("DOUBLE_CHECK", "二重確認", "SHORT", None, "doubleCheck"),
        # 2026-12-09 に追加（結合画像の結合ルール）: このチームと下のチームの人が使う結合ルールの名前のカンマ区切り。
        F("JOIN_RULES", "結合ルール", "TEXT", 1000, "joinRules"),
        F("JOIN_RULE_IDS", "結合ルールID", "TEXT", 1000, "joinRuleIds"),
    )),
    # 2026-11-11 に追加（一覧の最後: 既に公開したサービスのレイヤー番号を変えないため）。
    Table("TBL_REQUEST_SHOT", "撮像の範囲", "POLYGON", writable=True, setting="requestStores[].shots", fields=(
        F("SHOT_ID", "撮像ID", "TEXT", 64, "shotId"),
        F("RUN_ID", "出力ID", "TEXT", 64, "runId"),
        F("RUN_DATE", "出力日時", "DATE", None, "runDate"),
        F("TARGET_DAY", "対象日", "TEXT", 16, "day"),
        F("TARGET_DATE", "対象日（日付）", "DATE", None, "targetDate"),
        F("SYSTEM", "システム", "TEXT", 255, "system"),
        F("SATELLITE", "衛星", "TEXT", 255, "satellite"),
        F("PASS_TIME", "撮像時刻", "DATE", None, "passTime"),
        F("OFF_NADIR", "オフナディア角", "DOUBLE", None, "offNadir"),
        F("INCIDENCE", "入射角", "DOUBLE", None, "incidence"),
        F("ORBIT_DIR", "軌道方向", "TEXT", 16, "orbitDir"),
        F("LOOK_SIDE", "観測方向", "TEXT", 16, "lookSide"),
        F("SCENES", "シーン数", "LONG", None, "scenes"),
        F("SHOT_COUNT", "撮像回数", "LONG", None, "shots"),
        F("COVERAGE", "範囲の割合", "DOUBLE", None, "coverage"),
        F("REQ_ID", "依頼ID", "TEXT", 64, "requestId"),
        F("REQ_IDS", "まとめた依頼ID", "TEXT", 4000, "requestIds"),
        F("REQ_NAMES", "まとめた依頼の名称", "TEXT", 4000, "names"),
        F("REQ_COUNT", "依頼件数", "LONG", None, "count"),
        F("OUTPUT_FILE", "出力ファイル", "TEXT", 1000, "file"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("CAPTURED", "撮像結果", "TEXT", 16, "captured"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("UNCOUNTED_SCENES", "数えない枚数", "LONG", None, "uncounted"),
        F("UNCOUNTED_REASON", "数えない理由", "TEXT", 1000, "uncountedReason"),
        F("USE_START", "使用開始", "DATE", None, "useStart"),
        F("USE_END", "使用終了", "DATE", None, "useEnd"),
        F("PASS_ID", "パス番号", "TEXT", 20, "passId"),
        # 2026-12-19 に追加（年間撮像上限のチームの配分）: ファイルの行になった依頼のチーム（まとめは先頭の依頼のチーム）。
        F("REQUEST_GROUP", "チーム", "TEXT", 255, "team"),
        F("TEAM_ID", "チームID", "TEXT", 64, "teamId"),
    )),
    Table("TBL_IMAGING_QUOTA", "年間撮像上限", None, writable=True, setting="requestStores[].quotas", fields=(
        F("QUOTA_ID", "上限ID", "TEXT", 64, "id"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("ANNUAL_LIMIT", "年間上限", "LONG", None, "limit"),
        F("YEAR_START_MONTH", "年の始まりの月", "SHORT", None, "startMonth"),
        F("INITIAL_USED", "当初の消費枚数", "LONG", None, "initialUsed"),
        F("COUNT_FROM", "数え始める日", "DATE", None, "countFrom"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    Table("TBL_INTEREST_POINT", "関心地点", "POINT", writable=True, setting="interests.points", fields=(
        F("INTEREST_ID", "関心ID", "TEXT", 64, "id"),
        F("INTEREST_NAME", "名前", "TEXT", 255, "name"),
        F("OWNER_USER", "持ち主", "TEXT", 255, "owner"),
        F("COLOR", "色", "TEXT", 32, "color"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
    )),
    Table("TBL_INTEREST_AREA", "関心地域", "POLYGON", writable=True, setting="interests.areas", fields=(
        F("INTEREST_ID", "関心ID", "TEXT", 64, "id"),
        F("INTEREST_NAME", "名前", "TEXT", 255, "name"),
        F("OWNER_USER", "持ち主", "TEXT", 255, "owner"),
        F("COLOR", "色", "TEXT", 32, "color"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
    )),
    Table("TBL_SATELLITE_OUTAGE", "衛星の障害情報", None, writable=True, setting="satelliteOutages", fields=(
        F("OUTAGE_ID", "障害ID", "TEXT", 64, "id"),
        F("SAT_NAME", "衛星名", "TEXT", 255, "satellite"),
        F("SAT_ID", "衛星ID", "TEXT", 64, "satId"),
        F("SYSTEM_NAME", "システム名", "TEXT", 255, "system"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("OUTAGE_REASON", "理由", "TEXT", 1000, "reason"),
        F("START_TIME", "発生日時", "DATE", None, "start"),
        F("EXPECTED_END", "復旧見込み", "DATE", None, "expected"),
        F("RECOVERED_AT", "復旧日時", "DATE", None, "recovered"),
        F("STOP_IMAGING", "撮像停止", "SHORT", None, "stop"),
        F("NO_ASC_RIGHT", "昇交右不可", "SHORT", None, "noAscRight"),
        F("NO_ASC_LEFT", "昇交左不可", "SHORT", None, "noAscLeft"),
        F("NO_DESC_RIGHT", "降交右不可", "SHORT", None, "noDescRight"),
        F("NO_DESC_LEFT", "降交左不可", "SHORT", None, "noDescLeft"),
        F("LIMIT_OFF_NADIR", "オフナディア角の上限", "DOUBLE", None, "maxOffNadir"),
        F("LIMIT_PER_DAY", "1日の撮像回数の上限", "LONG", None, "maxPerDay"),
        F("LIMIT_SCENES_PER_PASS", "1パスのシーン数の上限", "LONG", None, "scenesPerPass"),
        F("LIMIT_INTERVAL_MIN", "撮像間隔の下限", "DOUBLE", None, "minInterval"),
        F("NO_NIGHT", "夜間不可", "SHORT", None, "noNight"),
        F("LIMIT_ORDERS_PER_DAY", "1日の件数の上限", "LONG", None, "ordersPerDay"),
        F("LIMIT_SCENES_PER_DAY", "1日の枚数の上限", "LONG", None, "scenesPerDay"),
        F("OTHER_IMPACT", "その他の影響", "TEXT", 1000, "other"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
    )),
    Table("TBL_GLOSSARY", "備考の単語集", None, writable=False, setting="glossary", fields=(
        F("TERM_ID", "語ID", "TEXT", 64),
        F("TERM", "語", "TEXT", 255, "term"),
        F("VARIANTS", "表記ゆれ", "TEXT", 1000, "variants"),
        F("READING", "よみ", "TEXT", 255, "reading"),
        F("ROOT_KIND", "大分類", "TEXT", 1000, "kinds"),
        F("DESCRIPTION", "説明", "TEXT", 1000, "description"),
        F("SORT_ORDER", "並び順", "LONG", None, "order"),
    )),
    # 判読の練習（練習モード）。属性名は決まり（`fields` では変えない）なので役割は空。
    Table("TBL_TRAINING_EXERCISE", "判読の練習の問題", "POLYGON", writable=True, setting="training.exercises.exercises", fields=(
        F("EXERCISE_ID", "問題ID", "TEXT", 64),
        F("TITLE", "題名", "TEXT", 255),
        F("INSTRUCTION", "指示文", "TEXT", 4000),
        F("EXERCISE_TYPE", "種類", "TEXT", 32),
        F("IMAGE_ID", "画像ID", "TEXT", 255),
        F("IMAGE_SOURCE", "画像のファイル", "TEXT", 1000),
        F("BEFORE_IMAGE_ID", "前の画像ID", "TEXT", 255),
        F("BEFORE_IMAGE_SOURCE", "前の画像のファイル", "TEXT", 1000),
        F("TARGET_KINDS", "対象の種別", "TEXT", 1000),
        F("DIFFICULTY", "難しさ", "TEXT", 32),
        F("TIME_LIMIT_MIN", "制限時間", "DOUBLE"),
        F("EXERCISE_MODE", "形式", "TEXT", 16),
        F("SHOW_ANSWERS", "答えを見せる", "SHORT"),
        F("PASS_SCORE", "合格点", "DOUBLE"),
        F("SCORING", "採点の決まり", "TEXT", 4000),
        F("COURSE_NAME", "コース", "TEXT", 255),
        F("COURSE_ORDER", "コースの中の順番", "LONG"),
        F("ROLES", "対象の担当", "TEXT", 1000),
        F("ACTIVE", "出す", "SHORT"),
    )),
    Table("TBL_TRAINING_ANSWER", "判読の練習の正解", "POINT", writable=True, setting="training.exercises.answers", fields=(
        F("ANSWER_ID", "正解ID", "TEXT", 64),
        F("EXERCISE_ID", "問題ID", "TEXT", 64),
        F("ANSWER_NO", "番号", "LONG"),
        F("KIND", "種別", "TEXT", 1000),
        F("ACTIVITY", "活動", "TEXT", 255),
        F("LENGTH_M", "長さ", "DOUBLE"),
        F("WIDTH_M", "幅", "DOUBLE"),
        F("HEADING", "向き", "DOUBLE"),
        F("CHANGE_KIND", "変化", "TEXT", 16),
        F("ANSWER_POINTS", "配点", "DOUBLE"),
        F("TOLERANCE_M", "位置の許容", "DOUBLE"),
        F("REQUIRED", "必ず見つける", "SHORT"),
        F("EXPLANATION", "解説", "TEXT", 4000),
        F("REFERENCE_IMAGE", "参考写真", "TEXT", 1000),
    )),
    Table("TBL_TRAINING_RESULT", "判読の練習の結果", None, writable=True, setting="training.exercises.results", fields=(
        F("TRAINING_RESULT_ID", "結果ID", "TEXT", 64),
        F("EXERCISE_ID", "問題ID", "TEXT", 64),
        F("TITLE", "題名", "TEXT", 255),
        F("COURSE_NAME", "コース", "TEXT", 255),
        F("USER_NAME", "解いた人", "TEXT", 255),
        F("EXERCISE_MODE", "形式", "TEXT", 16),
        F("ATTEMPT", "何回目", "LONG"),
        F("STARTED", "始めた日時", "DATE"),
        F("FINISHED", "提出した日時", "DATE"),
        F("SECONDS", "かかった秒数", "LONG"),
        F("SCORE", "点", "DOUBLE"),
        F("PASSED", "合格", "SHORT"),
        F("FOUND", "見つけた数", "LONG"),
        F("MISSED", "見落とした数", "LONG"),
        F("EXTRA", "誤りの数", "LONG"),
        F("KIND_SCORE", "種別の正しさ", "DOUBLE"),
        F("HINTS", "ヒントを見た回数", "LONG"),
        F("DETAIL", "答えごとの結果", "TEXT", 30000),
    )),
    Table("TBL_IMAGE_CORRECTION", "画像の幾何補正", None, writable=True, setting="imageCorrections", fields=(
        F("CORRECTION_ID", "補正ID", "TEXT", 64),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("IMAGE_FILE", "画像のファイル", "TEXT", 1000, "imageFile"),
        F("TIE_POINTS", "目印の点", "TEXT", 4000, "points"),
        F("USE_DEM", "地形の補正", "SHORT", None, "terrain"),
        F("LOOK_AZIMUTH", "衛星の方角", "DOUBLE", None, "toward"),
        F("INCIDENCE_ANGLE", "入射角", "DOUBLE", None, "incidence"),
        F("RESIDUAL_M", "残差", "DOUBLE", None, "residual"),
        F("CORRECTED_BY", "補正した人", "TEXT", 255, "by"),
        F("CORRECTED_AT", "補正した日時", "DATE", None, "at"),
    )),
    Table("TBL_AREA_CATEGORY", "地域のカテゴリー", None, writable=True, setting="namedAreas.categories", fields=(
        F("CATEGORY_ID", "カテゴリーID", "TEXT", 64, "id"),
        F("CATEGORY_NAME", "カテゴリー名", "TEXT", 255, "name"),
        F("CATEGORY_NAME_EN", "カテゴリー名（英語）", "TEXT", 255, "nameEn"),
        F("PARENT_ID", "上位のカテゴリー", "TEXT", 64, "parent"),
        F("SORT_ORDER", "表示順", "LONG", None, "order"),
        F("COLOR", "色", "TEXT", 32, "color"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    # 地域の形に合わせる (2026-11-24): what MIKAGE did to a request made from an area when the area's shape changed, with
    # the request's area before (the polygon; 元に戻す: before it was undone). Rows are only added (a log).
    Table("TBL_REQUEST_AREA_CHANGE", "依頼の範囲の変更記録", "POLYGON", writable=True, setting="requestStores[].areaChanges", fields=(
        F("CHANGE_ID", "変更ID", "TEXT", 64, "id"),
        F("NAMED_AREA_ID", "地域の管理番号", "TEXT", 255, "areaId"),
        F("REQ_ID", "依頼ID", "TEXT", 64, "requestId"),
        F("REQ_NAME", "依頼の名称", "TEXT", 255, "name"),
        F("CHANGE_ACTION", "結果", "TEXT", 16, "action"),
        F("REASON", "理由", "TEXT", 1000, "reason"),
    )),
    Table("TBL_IMAGE_REVIEW", "画像の評価", "POLYGON", writable=True, setting="imageReviews", fields=(
        F("REVIEW_ID", "評価ID", "TEXT", 64, "id"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("IMAGE_NAME", "画像名", "TEXT", 255, "imageName"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("SATELLITE", "衛星", "TEXT", 255, "satellite"),
        F("NAMED_AREA_ID", "地名の管理番号", "TEXT", 255, "areaId"),
        F("NAMED_AREA_NAME", "地名", "TEXT", 255, "areaName"),
        F("RATING", "評価", "TEXT", 16, "rating"),
        F("VISIBLE_PCT", "可視率（%）", "DOUBLE", None, "visible"),
        F("REASONS", "理由", "TEXT", 1000, "reasons"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
        F("REVIEWED_BY", "評価者", "TEXT", 255, "reviewedBy"),
        F("REVIEWED_AT", "評価日時", "DATE", None, "reviewedAt"),
    )),
    # 出典つきの参考情報 (2026-11-24): what was learnt from outside the images, at a place (the point) and a time.
    Table("TBL_REFERENCE_INFO", "参考情報", "POINT", writable=True, setting="referenceInfo.layer", fields=(
        F("INFO_ID", "情報ID", "TEXT", 64, "id"),
        F("TITLE", "題名", "TEXT", 255, "title"),
        F("INFO_TIME", "出来事の日時", "DATE", None, "time"),
        F("PUBLISHED_AT", "発表日時", "DATE", None, "published"),
        F("SOURCE", "出典", "TEXT", 255, "source"),
        F("SOURCE_REF", "文書番号・URL", "TEXT", 1000, "sourceRef"),
        F("RELIABILITY", "確からしさ", "TEXT", 64, "reliability"),
        F("SUMMARY", "要旨", "TEXT", 4000, "summary"),
        F("KIND", "分類", "TEXT", 1000, "kind"),
        F("NAMED_AREA_ID", "地名の管理番号", "TEXT", 255, "areaId"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_REFERENCE_LINK", "参考情報の紐付け", None, writable=True, setting="referenceInfo.links", fields=(
        F("INFO_ID", "情報ID", "TEXT", 64, "info"),
        F("ITEM_TYPE", "項目の種類", "TEXT", 16, "type"),
        F("ITEM_ID", "項目ID", "TEXT", 255, "item"),
        F("LABEL", "項目名", "TEXT", 255, "label"),
    )),
    Table("TBL_TAXONOMY_MEMBER", "分類の既知の個体", None, writable=True, setting="observationStores[].taxonomyTable.members", fields=(
        F("MEMBER_ID", "個体ID", "TEXT", 64, "id"),
        F("CLASS_PATH", "分類", "TEXT", 1000, "path"),
        F("MEMBER_NAME", "個体名", "TEXT", 255, "name"),
        F("ALIASES", "別名", "TEXT", 1000, "aliases"),
        F("SPECS", "諸元", "TEXT", 16000, "specs"),
        F("LENGTH_M", "全長（m）", "DOUBLE", None, "length"),
        F("PHOTOS", "参考写真", "TEXT", 8000, "photos"),
        F("NOTE", "備考", "TEXT", 4000, "note"),
        # この個体だけの諸元の項目 (2026-12-02)。
        F("SPEC_FIELDS", "諸元の項目", "TEXT", 4000, "fields"),
        # この個体の平面図 (2026-12-23): 分類の平面図 (TBL_TAXONOMY.PART_PLAN) と同じ形。空なら分類のものを使う。
        F("PART_PLAN", "可動部の平面図", "TEXT", 4000, "plan"),
        F("SORT_ORDER", "並び順", "LONG", None, "order"),
    )),
    Table("TBL_FEATURE_USE", "機能の使われ方", None, writable=True, setting="featureUse", stamped=False, fields=(
        F("USE_DATE", "日", "DATE", None, "date"),
        F("USER_KEY", "利用者の符号", "TEXT", 32, "user"),
        F("ROLE_NAMES", "担当", "TEXT", 255, "roles"),
        F("DOCK_NAME", "ドック", "TEXT", 255, "dock"),
        F("FEATURE_NAME", "機能", "TEXT", 255, "feature"),
        F("PLACE_KIND", "どこから", "TEXT", 16, "place"),
        F("USE_COUNT", "回数", "LONG", None, "count"),
        F("USE_MINUTES", "時間（分）", "DOUBLE", None, "minutes"),
        F("PLUGIN_VERSION", "プラグインの版", "TEXT", 32, "version"),
        F("SEND_ID", "送信ID", "TEXT", 32, "send"),
    )),
    # 見通し (2026-11-29): the openings on the walls and the points to see inside, the buildings that make the window, and
    # which named areas each building is linked to (a building in several: tsudo 2026-11-29).
    Table("TBL_BUILDING_OPENING", "開口部", "POLYLINE", writable=True, setting="buildings.openings", fields=(
        F("OPENING_ID", "開口部ID", "TEXT", 64, "id"),
        F("OPENING_NAME", "口の名前", "TEXT", 255, "name"),
        F("OPENING_KIND", "口の種類", "TEXT", 16, "kind"),
        F("BUILDING_ID", "建物ID", "TEXT", 64, "building"),
        F("FACING_AZIMUTH", "口の向き", "DOUBLE", None, "facing"),
        F("BOTTOM_HEIGHT_M", "下端の高さ（m）", "DOUBLE", None, "bottom"),
        F("TOP_HEIGHT_M", "上端の高さ（m）", "DOUBLE", None, "top"),
        F("OPEN_STATE", "開閉", "TEXT", 8, "state"),
        F("STATE_DATE", "開閉の確認日時", "DATE", None, "stateDate"),
        F("STATE_SOURCE", "開閉の確認のもと", "TEXT", 255, "stateSource"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    Table("TBL_SIGHT_TARGET", "見通しの対象", "POINT", writable=True, setting="sight.targets", fields=(
        F("TARGET_ID", "対象ID", "TEXT", 64, "id"),
        F("TARGET_NAME", "対象名", "TEXT", 255, "name"),
        F("TARGET_HEIGHT_M", "点の高さ（m）", "DOUBLE", None, "height"),
        F("OPENING_ID", "開口部ID", "TEXT", 64, "opening"),
        F("BLOCK_DISTANCE_M", "遮蔽物の距離（m）", "DOUBLE", None, "blockDistance"),
        F("BLOCK_HEIGHT_M", "遮蔽物の高さ（m）", "DOUBLE", None, "blockHeight"),
        F("NAMED_AREA_ID", "地名の管理番号", "TEXT", 255, "namedArea"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    # 建物台帳 (2026-11-29 tsudo「ミカゲとして汎用的に建物を管理したい」): TBL_BUILDING_FOOTPRINT made the ledger, written
    # from the plugin too (outlines as well); its use is a category of TBL_AREA_CATEGORY (the named areas' own source), and
    # each change a row of TBL_BUILDING_CHANGE (the outline before a change of it as its shape).
    Table("TBL_BUILDING", "建物台帳", "POLYGON", writable=True, setting="buildings", fields=(
        F("BUILDING_ID", "建物ID", "TEXT", 64, "id"),
        F("BUILDING_NAME", "建物名", "TEXT", 255, "name"),
        F("CATEGORY_ID", "用途（カテゴリー）", "TEXT", 64, "category"),
        F("BUILDING_STATE", "状態", "TEXT", 16, "state"),
        F("STATE_DATE", "状態の確認日", "DATE", None, "stateDate"),
        F("HEIGHT_M", "高さ（m）", "DOUBLE", None, "height"),
        F("EAVE_HEIGHT_M", "軒の高さ（m）", "DOUBLE", None, "eave"),
        F("LEVELS", "階数", "SHORT", None, "levels"),
        F("BASE_ELEVATION", "地面の標高（m）", "DOUBLE", None, "base"),
        F("HEIGHT_SOURCE", "高さのもと", "TEXT", 255, "heightSource"),
        F("MANUAL_FIELDS", "手で直した項目", "TEXT", 255, "manual"),
        F("SOURCE", "出典", "TEXT", 255, "source"),
        F("SOURCE_DATE", "出典の日付", "DATE", None, "sourceDate"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
        # The roof's shape and the way its ridge runs: the 3D made from the numbers (2026-11-30 tsudo「じゃおすすめで」).
        F("ROOF_SHAPE", "屋根の形", "TEXT", 16, "roofShape"),
        F("ROOF_DIRECTION", "棟の向き（度）", "DOUBLE", None, "roofDirection"),
    )),
    Table("TBL_BUILDING_3D", "建物の 3D", "MULTIPATCH", writable=True, setting="buildings.threeD", fields=(
        F("BUILDING_3D_ID", "3D ID", "TEXT", 64),
        F("BUILDING_ID", "建物ID", "TEXT", 64, "id"),
        F("BUILDING_NAME", "建物名", "TEXT", 255, "name"),
        F("LOD", "詳細度", "SHORT", None, "lod"),
        F("BASE_ELEVATION", "地面の標高（m）", "DOUBLE", None, "base"),
        F("SOURCE", "出典", "TEXT", 255, "source"),
        F("SOURCE_DATE", "出典の日付", "DATE", None, "sourceDate"),
    )),
    Table("TBL_BUILDING_AREA_LINK", "建物と地名の紐付け", None, writable=True, setting="buildings.areaLinks", fields=(
        F("BUILDING_ID", "建物ID", "TEXT", 64, "building"),
        F("NAMED_AREA_ID", "地名の管理番号", "TEXT", 255, "namedArea"),
        F("LINK_KIND", "関係", "TEXT", 16, "kind"),
        F("SOURCE", "出典", "TEXT", 255, "source"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    Table("TBL_BUILDING_CHANGE", "建物の変更記録", "POLYGON", writable=True, setting="buildings.changes", fields=(
        F("CHANGE_ID", "変更ID", "TEXT", 64, "id"),
        F("BUILDING_ID", "建物ID", "TEXT", 64, "building"),
        F("FIELD_NAME", "項目", "TEXT", 64, "field"),
        F("OLD_VALUE", "前の値", "TEXT", 2000, "old"),
        F("NEW_VALUE", "新しい値", "TEXT", 2000, "new"),
        F("CHANGE_SOURCE", "確認のもと", "TEXT", 255, "source"),
        F("IMAGE_ID", "確認した画像", "TEXT", 255, "image"),
    )),
    # 組織台帳 (2026-11-30 tsudo「組織を管理したい」): the other side's organisations (a tree by PARENT_ID), and what each is linked
    # to (known individuals, things, records, named areas, buildings, events, reference infos), how and since/until when.
    Table("TBL_ORGANIZATION", "組織台帳", None, writable=True, setting="organizations", fields=(
        F("ORG_ID", "組織ID", "TEXT", 64, "id"),
        F("ORG_NAME", "組織名", "TEXT", 255, "name"),
        F("ORG_NAME_EN", "組織名（英語）", "TEXT", 255, "nameEn"),
        F("NAME_KANA", "よみがな", "TEXT", 255, "kana"),
        F("NAME_ALIAS", "別名", "TEXT", 1000, "alias"),
        F("PARENT_ID", "上位の組織", "TEXT", 64, "parent"),
        F("ORG_KIND", "種類", "TEXT", 64, "kind"),
        F("COUNTRY_CODE", "国", "TEXT", 8, "country"),
        F("ACTIVE", "有効", "SHORT", None, "active"),
        F("SORT_ORDER", "表示順", "LONG", None, "order"),
        F("NOTE", "メモ", "TEXT", 4000, "note"),
    )),
    Table("TBL_ORG_LINK", "組織の紐付け", None, writable=True, setting="organizations.links", fields=(
        F("LINK_ID", "紐付けID", "TEXT", 64, "id"),
        F("ORG_ID", "組織ID", "TEXT", 64, "org"),
        F("ITEM_TYPE", "項目の種類", "TEXT", 16, "type"),
        F("ITEM_ID", "項目ID", "TEXT", 255, "item"),
        F("ITEM_LABEL", "項目名", "TEXT", 255, "label"),
        F("LINK_KIND", "関係", "TEXT", 32, "kind"),
        F("START_AT", "いつから", "DATE", None, "start"),
        F("END_AT", "いつまで", "DATE", None, "end"),
        F("SOURCE", "出典", "TEXT", 255, "source"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    # 可動部 (2026-12-01 tsudo: ドアの開閉・ブームなどの状態を構造的に; 「子テーブル（1 可動部 1 行）」、地図には出さない):
    # one row a part of a record (a table: no shape), joined to TBL_OBSERVATION by OBS_ID.
    Table("TBL_OBS_PART", "観測記録の可動部", None, writable=True, setting="observationStores[].parts", fields=(
        F("OBS_ID", "記録ID", "TEXT", 64, "recordId"),
        F("PART_ID", "可動部ID", "TEXT", 64, "partId"),
        F("PART_NAME", "可動部", "TEXT", 100, "name"),
        F("PART_STATE", "状態", "TEXT", 100, "state"),
        F("PART_ANGLE", "角度", "DOUBLE", None, "angle"),
        F("PART_VALUE", "数値", "DOUBLE", None, "value"),
        # 移動部品 (2026-12-23): how far along its rail, 0–100 % from the rail's first end.
        F("PART_POS", "レール上の位置（%）", "DOUBLE", None, "pos"),
    )),
    # 確認の流れ (2026-12-05 tsudo, 観測記録の品質保証): 画像 × 地域の確認待ち、確認者・指摘（目先の画像だけ: 統合・同定・あとの修正は確認しない）.
    Table("TBL_OBS_REVIEW", "観測記録の確認", None, writable=True, setting="observationStores[].reviews", fields=(
        F("REVIEW_ID", "確認ID", "TEXT", 64, "id"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("IMAGE_NAME", "画像名", "TEXT", 255, "imageName"),
        F("AREA_ID", "地域ID", "TEXT", 255, "areaId"),
        F("AREA_NAME", "地域名", "TEXT", 255, "areaName"),
        F("AREA_SHAPE", "地域の範囲", "TEXT", 4000, "areaShape"),
        F("SUBJECT_USER", "対象者", "TEXT", 1000, "subject"),
        F("STATE", "状態", "TEXT", 20, "state"),
        F("SUBMITTED_AT", "確認待ちの日時", "DATE", None, "submittedAt"),
        F("REVIEWER", "確認者", "TEXT", 255, "reviewer"),
        F("TAKEN_AT", "確認の開始日時", "DATE", None, "takenAt"),
        F("DONE_AT", "確認の終了日時", "DATE", None, "doneAt"),
        F("RECORD_IDS", "記録ID", "TEXT", 4000, "records"),
        F("FINDINGS", "指摘", "TEXT", 4000, "findings"),
        F("CHECK_NOTES", "点検の結果", "TEXT", 1000, "checkNotes"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
        F("PREVIOUS_ID", "前の確認ID", "TEXT", 1000, "previous"),
        F("SELF_REVIEW", "本人の確認", "SHORT", None, "selfReview"),
    )),
    # 管理番号リスト (2026-12-04 tsudo: 画像カタログの範囲「管理番号リスト」; 公開範囲は全員・チーム・個人): one row a list,
    # and one row a 管理番号 of a list (TBL_NAMED_AREA's NAMED_AREA_ID), in its order. Tables: no shape.
    Table("TBL_NAMED_AREA_LIST", "管理番号リスト", None, writable=True, setting="namedAreas.lists", fields=(
        F("LIST_ID", "リストID", "TEXT", 64, "id"),
        F("LIST_NAME", "リスト名", "TEXT", 255, "name"),
        F("SHARE_LEVEL", "公開範囲", "TEXT", 16, "share"),
        F("TEAM_NAME", "チーム", "TEXT", 255, "team"),
        F("TEAM_ID", "チームID", "TEXT", 64, "teamId"),
        F("OWNER_USER", "作成者", "TEXT", 255, "owner"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    Table("TBL_NAMED_AREA_LIST_ITEM", "管理番号リストの中身", None, writable=True, setting="namedAreas.listItems", fields=(
        F("LIST_ID", "リストID", "TEXT", 64, "list"),
        F("NAMED_AREA_ID", "地名の管理番号", "TEXT", 255, "areaId"),
        F("SORT_ORDER", "並び順", "LONG", None, "order"),
    )),
    # 撮像依頼の承認制 (2026-12-05 tsudo): 申請・承認・差し戻し・却下… one row an action on a request (CHANGES: the items
    # changed, before and after, as JSON). Rows are only added (a log).
    Table("TBL_REQUEST_APPROVAL", "撮像依頼の承認の記録", None, writable=True, setting="requestStores[].approvals", fields=(
        F("APPROVAL_ID", "記録ID", "TEXT", 64, "id"),
        F("REQ_ID", "依頼ID", "TEXT", 64, "requestId"),
        F("REQ_NAME", "依頼の名称", "TEXT", 255, "name"),
        F("REQUEST_GROUP", "チーム", "TEXT", 255, "group"),
        F("TEAM_ID", "チームID", "TEXT", 64, "groupId"),
        F("ACTION", "操作", "TEXT", 32, "action"),
        F("ACTOR", "操作した人", "TEXT", 255, "actor"),
        F("ACTED_AT", "操作日時", "DATE", None, "at"),
        F("NOTE", "理由・メモ", "TEXT", 1000, "note"),
        F("CHANGES", "変更した項目", "TEXT", 4000, "changes"),
    )),
    Table("TBL_IMAGE_JOIN", "結合画像", None, writable=True, setting="imageJoins", fields=(
        F("JOIN_ID", "結合画像ID", "TEXT", 255, "joinId"),
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
    )),
    # 2026-12-09: 一人ひとりの行（1 人 1 行）。担当はポータルのグループ（roleGroups、create_role_groups.py）。
    Table("TBL_USERS", "利用者", None, writable=True, setting="users", fields=(
        F("USER_NAME", "利用者名", "TEXT", 255, "user"),
        F("PRIMARY_TEAM", "主たるチーム", "TEXT", 255, "team"),
        F("PRIMARY_TEAM_ID", "主たるチームID", "TEXT", 64, "teamId"),
        F("RECORDER_NAME", "記録者名", "TEXT", 255, "recorder"),
        F("EMAIL", "メールアドレス", "TEXT", 255, "email"),
        F("NOTICE_READ_AT", "通知を読んだ日時", "DATE", None, "noticeReadAt"),
    )),
    # 2026-12-09 に追加: 分割されたシーンを自動で 1 枚の画像にまとめるルール（管理者が「結合ルール…」で編集）。
    Table("TBL_IMAGE_JOIN_RULE", "結合ルール", None, writable=True, setting="imageJoinRules", fields=(
        F("JOIN_RULE_ID", "結合ルールID", "TEXT", 64, "id"),
        F("RULE_NAME", "名前", "TEXT", 255, "name"),
        F("CATALOG", "カタログ", "TEXT", 255, "catalog"),
        F("SENSORS", "センサー", "TEXT", 1000, "sensors"),
        F("SAME_KEYS", "同じ属性", "TEXT", 1000, "same"),
        F("CONSECUTIVE", "連続する属性", "TEXT", 255, "consecutive"),
        F("STEP", "連続の差", "DOUBLE", None, "step"),
        F("WITHIN_MIN", "隣のシーンとの差（分）", "DOUBLE", None, "within"),
        F("OVERLAP_ONLY", "範囲が重なるシーンだけ", "SHORT", None, "overlap"),
        F("ACTIVE", "使用中", "SHORT", None, "active"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    # 2026-12-17 に追加: 統合データ分析のダッシュボード（パネルの並びと問い・見せ方の JSON。MIKAGE が書く）。
    Table("TBL_DASHBOARD", "ダッシュボード", None, writable=True, setting="dashboards", fields=(
        F("DASHBOARD_ID", "ダッシュボードID", "TEXT", 64, "id"),
        F("TITLE", "題名", "TEXT", 255, "title"),
        F("DESCRIPTION", "説明", "TEXT", 1000, "description"),
        F("LAYOUT", "構成", "TEXT", 100000, "layout"),
        F("OWNER_USER", "作成者", "TEXT", 255, "owner"),
        F("SHARED", "全員の一覧に表示", "SHORT", None, "shared"),
        F("REVISION", "版", "LONG", None, "revision"),
        F("SHARED_WITH", "共有の相手", "TEXT", 4000, "members"),
        F("PUBLISH_MODE", "公開の仕方", "TEXT", 16, "mode"),
        F("ASKED_BY", "公開を申請した人", "TEXT", 255, "askedBy"),
        F("ASKED_AT", "公開の申請日時", "DATE", None, "askedAt"),
        F("RETURNED_BY", "差し戻した人", "TEXT", 255, "returnedBy"),
        F("RETURNED_AT", "差し戻し日時", "DATE", None, "returnedAt"),
        F("REVIEW_NOTE", "申請のメモ・差し戻しの理由", "TEXT", 1000, "note"),
    )),
    # 判読済み (2026-12-18): 新着画像で自分が判読を終えた画像（1 人 1 画像 1 行、自分の進捗・判読の履歴）。
    Table("TBL_IMAGE_DONE", "判読済み", None, writable=True, setting="imageDone", fields=(
        F("IMAGE_ID", "画像ID", "TEXT", 255, "imageId"),
        F("CATALOG_NAME", "カタログ", "TEXT", 255, "catalog"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("DONE_USER", "判読者", "TEXT", 255, "user"),
        F("DONE_AT", "判読済みの日時", "DATE", None, "at"),
    )),
    # 2026-12-19 に追加（年間撮像上限のチームの配分。統合データ分析のダッシュボードの部品「年間撮像上限」で MIKAGE が書く）。
    Table("TBL_QUOTA_SHARE", "チームの配分", None, writable=True, setting="requestStores[].quotaShares", fields=(
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("QUOTA_ID", "上限ID", "TEXT", 64, "quotaId"),
        F("YEAR_START", "年の始まりの日", "TEXT", 16, "yearStart"),
        F("REQUEST_GROUP", "チーム", "TEXT", 255, "team"),
        F("TEAM_ID", "チームID", "TEXT", 64, "teamId"),
        F("SHARE_SCENES", "配分の枚数", "LONG", None, "share"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    Table("TBL_QUOTA_SHARE_LOG", "配分の記録", None, writable=True, setting="requestStores[].quotaShareLog", fields=(
        F("LOG_ID", "記録ID", "TEXT", 64, "id"),
        F("SENSOR", "センサー", "TEXT", 255, "sensor"),
        F("SENSOR_MODE", "センサーモード", "TEXT", 255, "mode"),
        F("QUOTA_ID", "上限ID", "TEXT", 64, "quotaId"),
        F("YEAR_START", "年の始まりの日", "TEXT", 16, "yearStart"),
        F("ACTION", "操作", "TEXT", 16, "action"),
        F("FROM_GROUP", "移したチーム", "TEXT", 255, "fromTeam"),
        F("FROM_TEAM_ID", "移したチームID", "TEXT", 64, "fromTeamId"),
        F("TO_GROUP", "移した先のチーム", "TEXT", 255, "toTeam"),
        F("TO_TEAM_ID", "移した先のチームID", "TEXT", 64, "toTeamId"),
        F("SCENES", "枚数", "LONG", None, "scenes"),
        F("SHARES", "設定した配分", "TEXT", 4000, "shares"),
        F("REASON", "理由", "TEXT", 1000, "reason"),
        F("ACTOR", "操作した人", "TEXT", 255, "actor"),
        F("ACTED_AT", "操作日時", "DATE", None, "at"),
    )),
    # 2026-12-23 に追加: 統合データ分析のダッシュボードのコメントと変更履歴（MIKAGE が書く）。
    Table("TBL_DASHBOARD_COMMENT", "ダッシュボードのコメント", None, writable=True, setting="dashboardComments", fields=(
        F("COMMENT_ID", "コメントID", "TEXT", 64, "id"),
        F("DASHBOARD_ID", "ダッシュボードID", "TEXT", 64, "dashboard"),
        F("PANEL_ID", "パネルID", "TEXT", 64, "panel"),
        F("PANEL_TITLE", "パネルの題", "TEXT", 255, "panelTitle"),
        F("PARENT_ID", "返信先のコメントID", "TEXT", 64, "parent"),
        F("BODY", "本文", "TEXT", 2000, "body"),
        F("VIEW_STATE", "書いたときの表示", "TEXT", 20000, "state"),
        F("AUTHOR_USER", "書いた人", "TEXT", 255, "author"),
        F("COMMENTED_AT", "書いた日時", "DATE", None, "at"),
        F("RESOLVED_USER", "対応済みにした人", "TEXT", 255, "doneBy"),
        F("RESOLVED_AT", "対応済みの日時", "DATE", None, "doneAt"),
    )),
    Table("TBL_DASHBOARD_REVISION", "ダッシュボードの変更履歴", None, writable=True, setting="dashboardRevisions", fields=(
        F("DASHBOARD_ID", "ダッシュボードID", "TEXT", 64, "dashboard"),
        F("REVISION", "版", "LONG", None, "revision"),
        F("TITLE", "題名", "TEXT", 255, "title"),
        F("DESCRIPTION", "説明", "TEXT", 1000, "description"),
        F("LAYOUT", "構成", "TEXT", 100000, "layout"),
        F("CHANGES", "変更点", "TEXT", 2000, "changes"),
        F("SAVED_USER", "保存した人", "TEXT", 255, "user"),
        F("SAVED_AT", "保存した日時", "DATE", None, "at"),
        F("APPROVED_BY", "承認した人", "TEXT", 255, "approved"),
    )),
    # 2026-12-23 に追加: ダッシュボードの共通の指標と、その元のデータ（MIKAGE が書く。保存ごとに 1 行足す）。
    Table("TBL_DASHBOARD_METRIC", "ダッシュボードの共通の指標", None, writable=True, setting="dashboardMetrics", fields=(
        F("METRIC_ID", "指標ID", "TEXT", 64, "id"),
        F("REVISION", "版", "LONG", None, "revision"),
        F("ITEM_KIND", "種類", "TEXT", 16, "kind"),
        F("METRIC_NAME", "名前", "TEXT", 64, "name"),
        F("SOURCE_ID", "元のデータのID", "TEXT", 64, "source"),
        F("DEFINITION", "SQL・式", "TEXT", 100000, "definition"),
        F("KEY_COLUMN", "IDの列", "TEXT", 255, "key"),
        F("TIME_COLUMN", "期間で使う日時の列", "TEXT", 255, "time"),
        F("UNIT_NAME", "単位", "TEXT", 64, "unit"),
        F("DECIMAL_PLACES", "小数の桁", "LONG", None, "digits"),
        F("DESCRIPTION", "説明", "TEXT", 1000, "note"),
        F("STATUS", "状態", "TEXT", 16, "status"),
        F("REASON", "変更の理由", "TEXT", 1000, "reason"),
        F("SAVED_USER", "保存した人", "TEXT", 255, "user"),
        F("SAVED_AT", "保存した日時", "DATE", None, "at"),
    )),
    # 2026-12-23 に追加: ダッシュボードを編集中の人（MIKAGE が書く。編集をやめると消える）。
    Table("TBL_DASHBOARD_EDITING", "ダッシュボードの編集中の人", None, writable=True, setting="dashboardEditing", fields=(
        F("EDITING_ID", "編集中の画面のID", "TEXT", 64, "id"),
        F("DASHBOARD_ID", "ダッシュボードID", "TEXT", 64, "dashboard"),
        F("EDIT_USER", "編集中の人", "TEXT", 255, "user"),
        F("STARTED_AT", "編集を始めた日時", "DATE", None, "since"),
        F("SEEN_AT", "最後に確かめた日時", "DATE", None, "seen"),
    )),
    # 2026-12-25 に追加: 衛星とモードの紐付け（tools/satellite_editor.html が書く。行のある衛星はその行のモードだけ）。
    Table("TBL_SATELLITE_MODE_LINK", "衛星とモードの紐付け", None, writable=True, setting="satelliteModes", fields=(
        F("LINK_ID", "紐付けID", "TEXT", 64, "id"),
        F("SAT_ID", "衛星ID", "TEXT", 64, "satellite"),
        F("MODE_ID", "モードID", "TEXT", 64, "mode"),
        F("IS_DEFAULT", "既定モード", "SHORT", None, "primary"),
    )),
    # 2026-12-25 に追加（tsudo「地上局に関する情報を増強したいから、SDEテーブルに移そうか」）: 地上局、下ろせる衛星・システム、
    # 受信から登録までの処理の工程。衛星・センサー編集ツールで直し、プラグインは読むだけ（入手時間の試算）。
    Table("TBL_GROUND_STATION", "地上局", "POINT", writable=True, setting="groundStations", fields=(
        F("STATION_ID", "地上局ID", "TEXT", 64, "id"),
        F("STATION_NAME", "地上局名", "TEXT", 255, "name"),
        F("OPERATOR_NAME", "運用者", "TEXT", 255, "operator"),
        F("MIN_ELEVATION", "最低仰角", "DOUBLE", None, "minElevation"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    Table("TBL_GROUND_STATION_LINK", "地上局の紐付け", None, writable=True, setting="groundStations.links", fields=(
        F("LINK_ID", "紐付けID", "TEXT", 64, "id"),
        F("STATION_ID", "地上局ID", "TEXT", 64, "station"),
        F("SAT_ID", "衛星ID", "TEXT", 64, "satellite"),
        F("SYSTEM_NAME", "システム名", "TEXT", 255, "system"),
        F("RECEIVE_MIN", "受信にかかる分", "DOUBLE", None, "receive"),
        F("WAIT_MIN", "撮像から受信までの分", "DOUBLE", None, "wait"),
        F("WAIT_LONG_MIN", "撮像から受信までの長めの分", "DOUBLE", None, "waitLong"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    Table("TBL_PROCESS_STEP", "処理の工程", None, writable=True, setting="groundStations.steps", fields=(
        F("STEP_ID", "工程ID", "TEXT", 64, "id"),
        F("STEP_NAME", "工程名", "TEXT", 255, "name"),
        F("STEP_ORDER", "順番", "LONG", None, "order"),
        F("SAT_ID", "衛星ID", "TEXT", 64, "satellite"),
        F("SYSTEM_NAME", "システム名", "TEXT", 255, "system"),
        F("STATION_ID", "地上局ID", "TEXT", 64, "station"),
        F("SENSOR_TYPE", "センサー種別", "TEXT", 64, "kind"),
        F("TYPICAL_MIN", "標準の分", "DOUBLE", None, "typical"),
        F("LONG_MIN", "長めの分", "DOUBLE", None, "long"),
        F("TIME_FROM", "稼働の始まり", "TEXT", 8, "from"),
        F("TIME_TO", "稼働の終わり", "TEXT", 8, "to"),
        F("WEEKDAYS_ONLY", "平日だけ", "SHORT", None, "weekdays"),
        F("SOURCE", "統計の出典", "TEXT", 255, "source"),
        F("NOTE", "メモ", "TEXT", 2000, "note"),
    )),
    # 2026-12-27 に追加: チケット管理（統合データ分析の画面「チケット」と「不具合・要望の連絡」ドック。MIKAGE が書く）。
    # プロジェクトごとに、作れる人・進める人・見られる人・状態・種類を決める。表どうしは ID で結ぶ。人に見せる番号は TICKET_NO。
    Table("TBL_TICKET_PROJECT", "チケットのプロジェクト", None, writable=True, setting="tickets.projects", fields=(
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "id"),
        F("PROJECT_NAME", "プロジェクト名", "TEXT", 255, "name"),
        F("DESCRIPTION", "説明", "TEXT", 2000, "description"),
        F("COLOR_CODE", "色", "TEXT", 16, "color"),
        F("TEMPLATE_KIND", "作ったときのテンプレート", "TEXT", 16, "template"),
        F("CREATE_ALL", "全員が作れる", "SHORT", None, "createAll"),
        F("CREATE_TEAM_IDS", "作れるチームのID", "TEXT", 4000, "createTeams"),
        F("WORK_ALL", "全員が進められる", "SHORT", None, "workAll"),
        F("WORK_TEAM_IDS", "進めるチームのID", "TEXT", 4000, "workTeams"),
        F("VIEW_MODE", "見られる人", "TEXT", 16, "viewMode"),
        F("MANAGER_USERS", "管理者", "TEXT", 4000, "managers"),
        F("OWNER_USER", "作成者", "TEXT", 255, "owner"),
        F("SECURITY_LEVEL_MAX", "機密区分の上限", "TEXT", 64, "maxLevel"),
        F("ARCHIVED", "終了", "SHORT", None, "archived"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
        F("REVISION", "版", "LONG", None, "revision"),
    )),
    Table("TBL_TICKET_OPTION", "チケットの状態・種類・部品", None, writable=True, setting="tickets.options", fields=(
        F("OPTION_ID", "選択肢ID", "TEXT", 64, "id"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("OPTION_TYPE", "何の選択肢か", "TEXT", 16, "type"),
        F("OPTION_NAME", "名前", "TEXT", 255, "name"),
        F("COLOR_CODE", "色", "TEXT", 16, "color"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
        F("STATE_CLASS", "状態の区分", "TEXT", 16, "stateClass"),
        F("ITEM_LIMIT", "件数の上限", "LONG", None, "limit"),
        F("PAUSES_CLOCK", "目標の時間を止める", "SHORT", None, "pauses"),
        F("ACTIVE", "使用中", "SHORT", None, "active"),
    )),
    Table("TBL_TICKET", "チケット", None, writable=True, setting="tickets.url", attachments=True, fields=(
        F("TICKET_ID", "チケットID", "TEXT", 64, "id"),
        F("TICKET_NO", "番号", "TEXT", 64, "no"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("TITLE", "題名", "TEXT", 255, "title"),
        F("BODY", "内容", "TEXT", 20000, "body"),
        F("KIND_ID", "種類のID", "TEXT", 64, "kind"),
        F("STATE_ID", "状態のID", "TEXT", 64, "state"),
        F("STATE_CLASS", "状態の区分", "TEXT", 16, "stateClass"),
        F("PRIORITY", "優先度", "TEXT", 16, "priority"),
        F("IMPACT", "影響", "TEXT", 16, "impact"),
        F("ASSIGNEE_USER", "担当", "TEXT", 255, "assignee"),
        F("REPORTER_USER", "報告者", "TEXT", 255, "reporter"),
        F("REPORTED_AT", "報告日時", "DATE", None, "reportedAt"),
        F("PART_ID", "部品のID", "TEXT", 64, "part"),
        F("LABELS", "ラベル", "TEXT", 1000, "labels"),
        F("START_AT", "開始", "DATE", None, "start"),
        F("DUE_AT", "期限", "DATE", None, "due"),
        F("FOUND_VERSION", "発生バージョン", "TEXT", 64, "foundVersion"),
        F("FIXED_VERSION", "修正バージョン", "TEXT", 64, "fixedVersion"),
        F("PARENT_TICKET_ID", "親のチケットID", "TEXT", 64, "parent"),
        F("SPRINT_ID", "スプリントのID", "TEXT", 64, "sprint"),
        F("RELEASE_ID", "リリースのID", "TEXT", 64, "release"),
        F("ESTIMATE_HOURS", "見積もりの時間", "DOUBLE", None, "estimate"),
        F("SPENT_HOURS", "作業した時間", "DOUBLE", None, "spent"),
        F("RANK_ORDER", "並び順", "DOUBLE", None, "rank"),
        F("RESPONSE_DUE_AT", "初動の目標", "DATE", None, "responseDue"),
        F("RESPONDED_AT", "初動の日時", "DATE", None, "respondedAt"),
        F("RESOLVE_DUE_AT", "解決の目標", "DATE", None, "resolveDue"),
        F("CLOSED_AT", "完了した日時", "DATE", None, "closedAt"),
        F("PAUSED_AT", "時計を止めた日時", "DATE", None, "pausedAt"),
        F("PAUSED_MIN", "時計を止めていた分", "DOUBLE", None, "pausedMinutes"),
        F("APPROVAL_STATE", "承認の状態", "TEXT", 16, "approval"),
        F("ERROR_CODE", "エラーコード", "TEXT", 16, "errorCode"),
        F("ERROR_KEY", "同じエラーの印", "TEXT", 64, "errorKey"),
        F("SAME_COUNT", "同じエラーの件数", "LONG", None, "sameCount"),
        F("CONTEXT_INFO", "自動で付いた情報", "TEXT", 100000, "context"),
        F("CUSTOM_VALUES", "独自の項目", "TEXT", 20000, "custom"),
        F("ACTIVITY_AT", "最後の動き", "DATE", None, "activityAt"),
        F("REVISION", "版", "LONG", None, "revision"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_TICKET_COMMENT", "チケットのコメント", None, writable=True, setting="tickets.comments", fields=(
        F("COMMENT_ID", "コメントID", "TEXT", 64, "id"),
        F("TICKET_ID", "チケットID", "TEXT", 64, "ticket"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("BODY", "本文", "TEXT", 10000, "body"),
        F("AUTHOR_USER", "書いた人", "TEXT", 255, "author"),
        F("COMMENTED_AT", "書いた日時", "DATE", None, "at"),
        F("EDITED_AT", "直した日時", "DATE", None, "editedAt"),
        F("MENTIONS", "指名した人", "TEXT", 4000, "mentions"),
        F("ATTACHMENT_IDS", "添付のID", "TEXT", 1000, "files"),
    )),
    Table("TBL_TICKET_CHANGE", "チケットの変更の記録", None, writable=True, setting="tickets.changes", fields=(
        F("CHANGE_ID", "記録ID", "TEXT", 64, "id"),
        F("TICKET_ID", "チケットID", "TEXT", 64, "ticket"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("ACTION", "操作", "TEXT", 16, "action"),
        F("ACTOR_USER", "操作した人", "TEXT", 255, "actor"),
        F("ACTED_AT", "操作日時", "DATE", None, "at"),
        F("FROM_STATE_ID", "前の状態のID", "TEXT", 64, "fromState"),
        F("TO_STATE_ID", "後の状態のID", "TEXT", 64, "toState"),
        F("CHANGES", "変更した項目", "TEXT", 20000, "changes"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    Table("TBL_TICKET_LINK", "チケットのつながり", None, writable=True, setting="tickets.links", fields=(
        F("LINK_ID", "つながりID", "TEXT", 64, "id"),
        F("TICKET_ID", "チケットID", "TEXT", 64, "ticket"),
        F("LINK_TYPE", "つながりの種類", "TEXT", 16, "type"),
        F("TO_TICKET_ID", "相手のチケットID", "TEXT", 64, "to"),
        F("ITEM_KIND", "データの種類", "TEXT", 16, "itemKind"),
        F("ITEM_ID", "データのID", "TEXT", 255, "itemId"),
        F("ITEM_NAME", "データの名前", "TEXT", 1000, "itemName"),
        F("LINKED_USER", "つないだ人", "TEXT", 255, "user"),
        F("LINKED_AT", "つないだ日時", "DATE", None, "at"),
    )),
    Table("TBL_TICKET_WATCH", "チケットのウォッチ", None, writable=True, setting="tickets.watches", fields=(
        F("WATCH_ID", "ウォッチID", "TEXT", 64, "id"),
        F("TICKET_ID", "チケットID", "TEXT", 64, "ticket"),
        F("USER_NAME", "利用者名", "TEXT", 255, "user"),
        F("WATCHING", "ウォッチ中", "SHORT", None, "watching"),
        F("SAME_ERROR", "自分も同じ", "SHORT", None, "same"),
        F("READ_AT", "読んだ日時", "DATE", None, "readAt"),
    )),
    Table("TBL_TICKET_WORK", "チケットの作業時間", None, writable=True, setting="tickets.works", fields=(
        F("WORK_ID", "作業ID", "TEXT", 64, "id"),
        F("TICKET_ID", "チケットID", "TEXT", 64, "ticket"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("USER_NAME", "作業した人", "TEXT", 255, "user"),
        F("WORKED_AT", "作業した日", "DATE", None, "at"),
        F("WORK_HOURS", "時間", "DOUBLE", None, "hours"),
        F("NOTE", "メモ", "TEXT", 1000, "note"),
    )),
    Table("TBL_TICKET_PLAN", "スプリント・リリース", None, writable=True, setting="tickets.plans", fields=(
        F("PLAN_ID", "計画ID", "TEXT", 64, "id"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("PLAN_TYPE", "計画の種類", "TEXT", 16, "type"),
        F("PLAN_NAME", "名前", "TEXT", 255, "name"),
        F("GOAL", "目標", "TEXT", 2000, "goal"),
        F("START_AT", "開始", "DATE", None, "start"),
        F("END_AT", "終了", "DATE", None, "end"),
        F("STATUS", "状態", "TEXT", 16, "status"),
        F("RELEASE_NOTE", "リリースノート", "TEXT", 20000, "notes"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
    )),
    Table("TBL_TICKET_SETTING", "チケットの設定", None, writable=True, setting="tickets.settings", fields=(
        F("SETTING_ID", "設定ID", "TEXT", 64, "id"),
        F("PROJECT_ID", "プロジェクトID", "TEXT", 64, "project"),
        F("SETTING_TYPE", "設定の種類", "TEXT", 16, "type"),
        F("SETTING_NAME", "名前", "TEXT", 255, "name"),
        F("OWNER_USER", "作成者", "TEXT", 255, "owner"),
        F("SHARED", "全員で使う", "SHORT", None, "shared"),
        F("ACTIVE", "使用中", "SHORT", None, "active"),
        F("DEFINITION", "中身", "TEXT", 100000, "body"),
        F("LAST_RUN_AT", "最後に動いた日時", "DATE", None, "ranAt"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
        F("REVISION", "版", "LONG", None, "revision"),
    )),
    # 2026-12-28: 汎用通知（1 つの出来事 × 1 つの宛先で 1 行。宛先は人・チーム・ポータルのグループ。30 日より古い行は消える）。
    Table("TBL_NOTICE", "通知", None, writable=True, setting="notices", fields=(
        F("NOTICE_ID", "通知ID", "TEXT", 64, "id"),
        F("EVENT_KEY", "出来事のキー", "TEXT", 255, "event"),
        F("NOTICE_KIND", "通知の種類", "TEXT", 32, "kind"),
        F("TARGET_KIND", "宛先の種類", "TEXT", 16, "targetKind"),
        F("TARGET_ID", "宛先", "TEXT", 255, "target"),
        F("TITLE", "題名", "TEXT", 500, "title"),
        F("BODY", "内容", "TEXT", 2000, "body"),
        F("ITEM_KIND", "データの種類", "TEXT", 32, "itemKind"),
        F("ITEM_ID", "データのID", "TEXT", 255, "item"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
        F("ACTOR_USER", "した人", "TEXT", 255, "by"),
        F("NOTICED_AT", "知らせた日時", "DATE", None, "at"),
        F("MAILED_AT", "メールを送った日時", "DATE", None, "mailedAt"),
    )),
    # 2026-12-30: ナレッジ（見分け方・判読の要領・分類のルール・運用のルールの記事）。記事の表には公開した中身だけを置き、下書きと
    # 承認待ちは版の表に置く。写真は 1 枚 1 行で、行の添付に入る。
    Table("TBL_KNOWLEDGE", "ナレッジの記事", None, writable=True, setting="knowledge.url", fields=(
        F("KNOWLEDGE_ID", "記事ID", "TEXT", 64, "id"),
        F("KNOWLEDGE_KIND", "種類", "TEXT", 16, "kind"),
        F("TITLE", "題名", "TEXT", 255, "title"),
        F("SUMMARY", "ひと目で", "TEXT", 500, "summary"),
        F("BODY", "本文", "TEXT", 100000, "body"),
        F("MANAGER_USER", "管理人", "TEXT", 255, "manager"),
        F("FIRST_AUTHOR_USER", "最初に書いた人", "TEXT", 255, "firstBy"),
        F("FIRST_WRITTEN_AT", "最初に公開した日時", "DATE", None, "firstAt"),
        F("AUTHOR_USER", "今の版を書いた人", "TEXT", 255, "by"),
        F("WRITTEN_AT", "今の版の日時", "DATE", None, "at"),
        F("REVIEW_MONTHS", "見直しの間隔（月）", "LONG", None, "reviewMonths"),
        F("REVIEW_AT", "見直しの時期", "DATE", None, "reviewAt"),
        F("CHECKED_USER", "確かめた人", "TEXT", 255, "checkedBy"),
        F("CHECKED_AT", "確かめた日時", "DATE", None, "checkedAt"),
        F("ARCHIVED", "しまった", "SHORT", None, "archived"),
        F("REVISION", "版", "LONG", None, "revision"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_KNOWLEDGE_LINK", "ナレッジの記事と分類", None, writable=True, setting="knowledge.links", fields=(
        F("LINK_ID", "つながりID", "TEXT", 64, "id"),
        F("KNOWLEDGE_ID", "記事ID", "TEXT", 64, "article"),
        F("TARGET_KIND", "つなぐもの", "TEXT", 16, "targetKind"),
        F("TARGET_ID", "分類・個体のID", "TEXT", 64, "target"),
        F("TARGET_NAME", "書いた時の名前", "TEXT", 500, "name"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
    )),
    Table("TBL_KNOWLEDGE_FIGURE", "ナレッジの写真", None, writable=True, setting="knowledge.figures", attachments=True, fields=(
        F("FIGURE_ID", "写真ID", "TEXT", 64, "id"),
        F("KNOWLEDGE_ID", "記事ID", "TEXT", 64, "article"),
        F("FILE_NAME", "ファイル名", "TEXT", 255, "file"),
        F("OBS_ID", "元の観測記録のID", "TEXT", 64, "obs"),
        F("IMAGE_ID", "元の画像のID", "TEXT", 255, "image"),
        F("IMAGE_TIME", "撮像日時", "DATE", None, "imageTime"),
        F("SATELLITE", "衛星", "TEXT", 255, "satellite"),
        F("SENSOR_TYPE", "センサー種別", "TEXT", 64, "sensorType"),
        F("PLACE_NAME", "場所", "TEXT", 255, "place"),
        F("KIND", "種別", "TEXT", 500, "kind"),
        F("ADDED_USER", "足した人", "TEXT", 255, "by"),
        F("ADDED_AT", "足した日時", "DATE", None, "at"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    Table("TBL_KNOWLEDGE_REVISION", "ナレッジの版", None, writable=True, setting="knowledge.revisions", fields=(
        F("REVISION_ID", "版ID", "TEXT", 64, "id"),
        F("KNOWLEDGE_ID", "記事ID", "TEXT", 64, "article"),
        F("STATE", "状態", "TEXT", 16, "state"),
        F("REVISION", "版", "LONG", None, "revision"),
        F("BASE_REVISION", "書き始めたときの版", "LONG", None, "base"),
        F("KNOWLEDGE_KIND", "種類", "TEXT", 16, "kind"),
        F("TITLE", "題名", "TEXT", 255, "title"),
        F("SUMMARY", "ひと目で", "TEXT", 500, "summary"),
        F("BODY", "本文", "TEXT", 100000, "body"),
        F("LINKS", "つなぐ分類・個体", "TEXT", 20000, "links"),
        F("REVIEW_MONTHS", "見直しの間隔（月）", "LONG", None, "reviewMonths"),
        F("NOTE", "変更のひとこと", "TEXT", 500, "note"),
        F("AUTHOR_USER", "書いた人", "TEXT", 255, "by"),
        F("WRITTEN_AT", "書いた日時", "DATE", None, "at"),
        F("DECIDED_USER", "承認・差し戻しをした人", "TEXT", 255, "decidedBy"),
        F("DECIDED_AT", "承認・差し戻しの日時", "DATE", None, "decidedAt"),
        F("DECIDED_NOTE", "差し戻しの理由", "TEXT", 1000, "decidedNote"),
        F("SECURITY_LEVEL", "機密区分", "TEXT", 64, "securityLevel"),
        F("SECURITY_CATEGORY", "情報の種類", "TEXT", 255, "securityCategory"),
    )),
    # 2026-12-30: データ管理（分類の統合など）。変更 1 つで 1 行と、書き換えた行の前と後の値（元に戻すときに読む。何行分かを 1 行に）。
    # 前の名前（NAME_PAIRS）は、統合・名前の変更のあとに前の名前で届いたものを、今の分類として読むのに使う。
    Table("TBL_DATA_CHANGE", "データの変更の記録", None, writable=True, setting="dataChanges.url", fields=(
        F("CHANGE_ID", "変更ID", "TEXT", 64, "id"),
        F("CHANGE_KIND", "したこと", "TEXT", 32, "kind"),
        F("STATE", "状態", "TEXT", 16, "state"),
        F("BEFORE_NAMES", "変える前の名前", "TEXT", 2000, "before"),
        F("AFTER_NAME", "変えたあとの名前", "TEXT", 1000, "after"),
        F("NAME_PAIRS", "前の名前と今の名前", "TEXT", 100000, "names"),
        F("DETAIL", "中身", "TEXT", 100000, "detail"),
        F("REASON", "理由", "TEXT", 1000, "reason"),
        F("ROW_COUNT", "書き換えた件数", "LONG", None, "rows"),
        F("TOTAL_COUNT", "書き換える件数", "LONG", None, "total"),
        F("CHANGED_USER", "した人", "TEXT", 255, "by"),
        F("CHANGED_AT", "した日時", "DATE", None, "at"),
        F("PROGRESS_AT", "最後に進んだ日時", "DATE", None, "beat"),
        F("FINISHED_AT", "終わった日時", "DATE", None, "doneAt"),
        F("UNDONE_USER", "元に戻した人", "TEXT", 255, "undoneBy"),
        F("UNDONE_AT", "元に戻した日時", "DATE", None, "undoneAt"),
    )),
    Table("TBL_DATA_CHANGE_ITEM", "データの変更の中身", None, writable=True, setting="dataChanges.items", fields=(
        F("ITEM_ID", "中身ID", "TEXT", 64, "id"),
        F("CHANGE_ID", "変更ID", "TEXT", 64, "change"),
        F("SORT_ORDER", "順番", "LONG", None, "order"),
        F("TABLE_NAME", "書き換えたデータ", "TEXT", 64, "table"),
        F("ROW_COUNT", "件数", "LONG", None, "rows"),
        F("ROW_VALUES", "前と後の値", "TEXT", 100000, "values"),
    )),
)

#: 属性インデックス（テーブル → 属性）。ID で引く・紐付ける属性と、日時の範囲で引く属性（2026-11-18: 200 人規模の点検で
#: 撮像日時・修正日時・記録日時・通報日時を足した）。README「推奨のインデックス」の表と同じ（test_arcgis_tools.py）。
INDEXES = {
    "TBL_IMAGE_CATALOG": ("IMAGE_ID", "REGISTERED_AT", "ACQUIRED_AT"),
    "TBL_SATELLITE": ("SAT_NAME", "SAT_ID"),
    "TBL_SENSOR_MODE": ("MODE_ID",),
    "TBL_SATELLITE_MODE_LINK": ("SAT_ID", "MODE_ID"),
    "TBL_SATELLITE_ALIAS": ("SAT_NAME",),
    "TBL_IMAGING_REQUEST": ("REQ_ID", "NAMED_AREA_ID"),
    "TBL_REQUEST_HISTORY": ("REQ_ID", "TARGET_DAY", "TARGET_DATE", "SHOT_ID", "NAMED_AREA_ID"),
    "TBL_REQUEST_SHOT": ("SHOT_ID", "TARGET_DAY"),
    "TBL_OBSERVATION": ("OBS_ID", "OBJECT_ID", "IMAGE_ID", "NAMED_AREA_OBJECTID", "UPDATED_AT", "CREATED_AT", "IMAGE_TIME", "OBJECT_NAME",
                        "KIND", "BUILDING_ID", "CLASS_ID", "MEMBER_ID"),
    "TBL_OBSERVATION_AREA": ("AREA_ID", "IMAGE_ID", "UPDATED_AT", "IMAGE_TIME"),
    "TBL_NAMED_AREA": ("NAMED_AREA_ID", "CATEGORY_ID"),
    "TBL_ALERT_LOG": ("OBS_ID", "REPORTED_AT"),
    "TBL_ASSIGNMENT": ("IMAGE_ID",),
    "TBL_IMAGE_REVIEW": ("REVIEW_ID", "IMAGE_ID", "NAMED_AREA_ID"),
    "TBL_REFERENCE_INFO": ("INFO_ID", "INFO_TIME", "NAMED_AREA_ID"),
    "TBL_REFERENCE_LINK": ("INFO_ID", "ITEM_ID"),
    "TBL_EVENT": ("EVENT_ID",),
    "TBL_EVENT_LINK": ("EVENT_ID", "ITEM_ID"),
    "TBL_AI_RESULT": ("IMAGE_ID",),
    "TBL_DETECTION": ("IMAGE_ID",),
    "TBL_PLACE_NAME": ("PLACE_NAME",),
    "TBL_INTEREST_POINT": ("OWNER_USER",),
    "TBL_INTEREST_AREA": ("OWNER_USER",),
    "TBL_SATELLITE_OUTAGE": ("OUTAGE_ID", "SAT_NAME", "SYSTEM_NAME"),
    "TBL_GLOSSARY": ("TERM",),
    "TBL_TRAINING_EXERCISE": ("EXERCISE_ID",),
    "TBL_TRAINING_ANSWER": ("EXERCISE_ID",),
    "TBL_TRAINING_RESULT": ("USER_NAME", "EXERCISE_ID"),
    "TBL_IMAGE_CORRECTION": ("IMAGE_ID",),
    "TBL_IMAGE_JOIN": ("JOIN_ID", "IMAGE_ID"),
    "TBL_USERS": ("USER_NAME",),
    "TBL_IMAGE_JOIN_RULE": ("RULE_NAME",),
    "TBL_DASHBOARD": ("DASHBOARD_ID", "OWNER_USER"),
    "TBL_IMAGE_DONE": ("IMAGE_ID", "DONE_USER", "DONE_AT"),
    "TBL_QUOTA_SHARE": ("YEAR_START",),
    "TBL_QUOTA_SHARE_LOG": ("YEAR_START",),
    "TBL_DASHBOARD_COMMENT": ("DASHBOARD_ID", "COMMENTED_AT"),
    "TBL_DASHBOARD_REVISION": ("DASHBOARD_ID",),
    "TBL_DASHBOARD_METRIC": ("METRIC_ID",),
    "TBL_DASHBOARD_EDITING": ("DASHBOARD_ID",),
    "TBL_AREA_CATEGORY": ("CATEGORY_ID",),
    "TBL_REQUEST_AREA_CHANGE": ("REQ_ID", "NAMED_AREA_ID"),
    "TBL_REQUEST_APPROVAL": ("REQ_ID", "ACTED_AT"),
    "TBL_TAXONOMY_MEMBER": ("CLASS_PATH", "MEMBER_NAME"),
    "TBL_TAXONOMY": ("CLASS_ID",),
    "TBL_OBS_PART": ("OBS_ID", "PART_ID"),
    "TBL_OBS_REVIEW": ("REVIEW_ID", "IMAGE_ID", "STATE"),
    "TBL_FEATURE_USE": ("USE_DATE", "SEND_ID"),
    "TBL_BUILDING_OPENING": ("OPENING_ID", "BUILDING_ID"),
    "TBL_SIGHT_TARGET": ("TARGET_ID", "OPENING_ID"),
    "TBL_BUILDING": ("BUILDING_ID", "CATEGORY_ID"),
    "TBL_BUILDING_CHANGE": ("BUILDING_ID",),
    "TBL_BUILDING_3D": ("BUILDING_ID",),
    "TBL_BUILDING_AREA_LINK": ("BUILDING_ID", "NAMED_AREA_ID"),
    "TBL_ORGANIZATION": ("ORG_ID", "PARENT_ID"),
    "TBL_ORG_LINK": ("ORG_ID", "ITEM_ID"),
    "TBL_NAMED_AREA_LIST": ("LIST_ID", "OWNER_USER"),
    "TBL_NAMED_AREA_LIST_ITEM": ("LIST_ID", "NAMED_AREA_ID"),
    "TBL_GROUND_STATION": ("STATION_ID",),
    "TBL_GROUND_STATION_LINK": ("STATION_ID", "SAT_ID"),
    "TBL_PROCESS_STEP": ("STEP_ID",),
    "TBL_TICKET_PROJECT": ("PROJECT_ID",),
    "TBL_TICKET_OPTION": ("OPTION_ID", "PROJECT_ID"),
    "TBL_TICKET": ("TICKET_ID", "TICKET_NO", "PROJECT_ID", "STATE_CLASS", "ACTIVITY_AT", "ERROR_KEY"),
    "TBL_TICKET_COMMENT": ("COMMENT_ID", "TICKET_ID", "COMMENTED_AT"),
    "TBL_TICKET_CHANGE": ("TICKET_ID", "PROJECT_ID", "ACTED_AT"),
    "TBL_TICKET_LINK": ("LINK_ID", "TICKET_ID", "TO_TICKET_ID"),
    "TBL_TICKET_WATCH": ("TICKET_ID", "USER_NAME"),
    "TBL_TICKET_WORK": ("TICKET_ID", "PROJECT_ID"),
    "TBL_TICKET_PLAN": ("PLAN_ID", "PROJECT_ID"),
    "TBL_TICKET_SETTING": ("SETTING_ID", "PROJECT_ID"),
    "TBL_NOTICE": ("TARGET_ID", "NOTICED_AT"),
    "TBL_KNOWLEDGE": ("KNOWLEDGE_ID",),
    "TBL_KNOWLEDGE_LINK": ("KNOWLEDGE_ID",),
    "TBL_KNOWLEDGE_FIGURE": ("FIGURE_ID", "KNOWLEDGE_ID"),
    "TBL_KNOWLEDGE_REVISION": ("REVISION_ID", "KNOWLEDGE_ID", "STATE"),
    "TBL_DATA_CHANGE": ("CHANGE_ID", "STATE"),
    "TBL_DATA_CHANGE_ITEM": ("ITEM_ID", "CHANGE_ID"),
}

#: 行の識別符号の属性（1 行を指す ID。国は国コード、利用者はユーザー名。共通の指標は `REVISION`（版）と合わせて 1 行）。
#: ここにないテーブルはグローバル ID（`GLOBAL_ID_TABLES`）。表を足すときはどちらかに入れる（テストが漏れを見つける）。
ROW_CODES = {
    "TBL_IMAGE_CATALOG": "IMAGE_ID",
    "TBL_SATELLITE": "SAT_ID",
    "TBL_SENSOR_MODE": "MODE_ID",
    "TBL_IMAGING_REQUEST": "REQ_ID",
    "TBL_REQUEST_HISTORY": "HISTORY_ID",
    "TBL_OBSERVATION": "OBS_ID",
    "TBL_OBSERVATION_AREA": "AREA_ID",
    "TBL_TAXONOMY": "CLASS_ID",
    "TBL_ALERT_RULE": "ALERT_RULE_ID",
    "TBL_ALERT_GEOFENCE": "GEOFENCE_ID",
    "TBL_NAMED_AREA": "NAMED_AREA_ID",
    "TBL_ALERT_LOG": "REPORT_ID",
    "TBL_ASSIGNMENT": "ASSIGNMENT_ID",
    "TBL_HANDOVER_MEMO": "MEMO_ID",
    "TBL_EVENT": "EVENT_ID",
    "TBL_AI_RESULT": "RESULT_ID",
    "TBL_DETECTION": "DETECTION_ID",
    "TBL_COUNTRY": "COUNTRY_CODE",
    "TBL_REQUEST_GROUP": "TEAM_ID",
    "TBL_REQUEST_SHOT": "SHOT_ID",
    "TBL_IMAGING_QUOTA": "QUOTA_ID",
    "TBL_INTEREST_POINT": "INTEREST_ID",
    "TBL_INTEREST_AREA": "INTEREST_ID",
    "TBL_SATELLITE_OUTAGE": "OUTAGE_ID",
    "TBL_GLOSSARY": "TERM_ID",
    "TBL_TRAINING_EXERCISE": "EXERCISE_ID",
    "TBL_TRAINING_ANSWER": "ANSWER_ID",
    "TBL_TRAINING_RESULT": "TRAINING_RESULT_ID",
    "TBL_IMAGE_CORRECTION": "CORRECTION_ID",
    "TBL_AREA_CATEGORY": "CATEGORY_ID",
    "TBL_REQUEST_AREA_CHANGE": "CHANGE_ID",
    "TBL_IMAGE_REVIEW": "REVIEW_ID",
    "TBL_REFERENCE_INFO": "INFO_ID",
    "TBL_TAXONOMY_MEMBER": "MEMBER_ID",
    "TBL_BUILDING_OPENING": "OPENING_ID",
    "TBL_SIGHT_TARGET": "TARGET_ID",
    "TBL_BUILDING": "BUILDING_ID",
    "TBL_BUILDING_3D": "BUILDING_3D_ID",
    "TBL_BUILDING_CHANGE": "CHANGE_ID",
    "TBL_ORGANIZATION": "ORG_ID",
    "TBL_ORG_LINK": "LINK_ID",
    "TBL_OBS_REVIEW": "REVIEW_ID",
    "TBL_NAMED_AREA_LIST": "LIST_ID",
    "TBL_REQUEST_APPROVAL": "APPROVAL_ID",
    "TBL_USERS": "USER_NAME",
    "TBL_IMAGE_JOIN_RULE": "JOIN_RULE_ID",
    "TBL_DASHBOARD": "DASHBOARD_ID",
    "TBL_QUOTA_SHARE_LOG": "LOG_ID",
    "TBL_DASHBOARD_COMMENT": "COMMENT_ID",
    "TBL_DASHBOARD_METRIC": "METRIC_ID",
    "TBL_DASHBOARD_EDITING": "EDITING_ID",
    "TBL_SATELLITE_MODE_LINK": "LINK_ID",
    "TBL_GROUND_STATION": "STATION_ID",
    "TBL_GROUND_STATION_LINK": "LINK_ID",
    "TBL_PROCESS_STEP": "STEP_ID",
    "TBL_TICKET_PROJECT": "PROJECT_ID",
    "TBL_TICKET_OPTION": "OPTION_ID",
    "TBL_TICKET": "TICKET_ID",
    "TBL_TICKET_COMMENT": "COMMENT_ID",
    "TBL_TICKET_CHANGE": "CHANGE_ID",
    "TBL_TICKET_LINK": "LINK_ID",
    "TBL_TICKET_WATCH": "WATCH_ID",
    "TBL_TICKET_WORK": "WORK_ID",
    "TBL_TICKET_PLAN": "PLAN_ID",
    "TBL_TICKET_SETTING": "SETTING_ID",
    "TBL_NOTICE": "NOTICE_ID",
    "TBL_KNOWLEDGE": "KNOWLEDGE_ID",
    "TBL_KNOWLEDGE_LINK": "LINK_ID",
    "TBL_KNOWLEDGE_FIGURE": "FIGURE_ID",
    "TBL_KNOWLEDGE_REVISION": "REVISION_ID",
    "TBL_DATA_CHANGE": "CHANGE_ID",
    "TBL_DATA_CHANGE_ITEM": "ITEM_ID",
}

#: 行の識別符号が ArcGIS のグローバル ID のテーブル（2026-12-25 tsudo「ミカゲで管理するデータは全て識別符号があるべき」）:
#: 紐付け・明細・利用の記録など、ほかの表から指さない行。指す行は `…_ID` の属性を持つ（docs/admin/esri-tables.md「識別符号」）。
GLOBAL_ID_TABLES = frozenset({
    "TBL_FEATURE_USE",
    "TBL_IMAGE_DONE",
    "TBL_DASHBOARD_REVISION",
    "TBL_EVENT_LINK",
    "TBL_REFERENCE_LINK",
    "TBL_BUILDING_AREA_LINK",
    "TBL_OBS_PART",
    "TBL_NAMED_AREA_LIST_ITEM",
    "TBL_IMAGE_JOIN",
    "TBL_QUOTA_SHARE",
    "TBL_SATELLITE_ALIAS",
    "TBL_PLACE_NAME",
})

TABLES = tuple(t._replace(indexes=INDEXES.get(t.name, ()), global_id=t.name in GLOBAL_ID_TABLES) for t in TABLES)
BY_NAME = {t.name: t for t in TABLES}

#: なくした表のレイヤー番号（空けておき、ほかの表の番号を変えない）: 26 は担当の表（2026-12-24 にポータルのグループへ）。
RETIRED_LAYER_IDS = frozenset({26})

#: 担当ごとのポータルのグループ（`create_role_groups.py` が作る）: 担当の値 → 担当の名前。プラグインの core/roles.py と同じ
#: （test_arcgis_tools.py が食い違いを見つける）。
ROLE_NAMES = {
    "PLANNER": "撮像計画の担当",
    "REQUESTER": "撮像を依頼する人",
    "OBSERVER": "観測記録の担当",
    "INTERPRETER": "画像判読",
    "TRAINER": "AI 学習の担当",
    "INSTRUCTOR": "判読練習の指導者",
    "ADMIN": "管理者",
}


def layer_ids(tables=TABLES) -> dict:
    """テーブル名 → サービスのレイヤー番号。一覧の順で、すべての表を公開するときは RETIRED_LAYER_IDS を空ける。"""
    names = [t.name for t in tables]
    skipped = RETIRED_LAYER_IDS if len(names) == len(TABLES) else frozenset()
    numbers = [i for i in range(len(names) + len(skipped)) if i not in skipped]
    return dict(zip(names, numbers))


def all_fields(table: Table, edit_tracking: bool = True) -> tuple:
    """そのテーブルに作る属性（書き込みのテーブルは作成者・更新者の 4 属性も。機能の使われ方は除く）。"""
    return table.fields + (EDIT_FIELDS if edit_tracking and table.writable and table.stamped else ())


def index_name(table: str, field: str) -> str:
    """属性インデックスの名前（30 文字以内。Oracle 12.1 以前の上限）。"""
    return ("IX_" + table[len("TBL_"):] + "_" + field)[:30]


#: 設定ファイルの `tickets` のキー → チケット管理の表（プラグインの core/tickets/tables.py と同じ）。
TICKET_KEYS = (
    ("url", "TBL_TICKET"), ("projects", "TBL_TICKET_PROJECT"), ("options", "TBL_TICKET_OPTION"), ("comments", "TBL_TICKET_COMMENT"),
    ("changes", "TBL_TICKET_CHANGE"), ("links", "TBL_TICKET_LINK"), ("watches", "TBL_TICKET_WATCH"), ("works", "TBL_TICKET_WORK"),
    ("plans", "TBL_TICKET_PLAN"), ("settings", "TBL_TICKET_SETTING"),
)

#: 設定ファイルの `knowledge` のキー → ナレッジの表（プラグインの core/knowledge/tables.py と同じ）。
KNOWLEDGE_KEYS = (
    ("url", "TBL_KNOWLEDGE"), ("links", "TBL_KNOWLEDGE_LINK"), ("figures", "TBL_KNOWLEDGE_FIGURE"), ("revisions", "TBL_KNOWLEDGE_REVISION"),
)

#: 設定ファイルの `dataChanges` のキー → データの変更の記録の表（プラグインの core/obs/data_changes.py と同じ）。
DATA_CHANGE_KEYS = (("url", "TBL_DATA_CHANGE"), ("items", "TBL_DATA_CHANGE_ITEM"))

#: 既定の属性名がない項目で、同じ役割に属性が複数あるときの順（先に書いたものから使う）。
_ROLE_ORDER = {"source": ("COG_URL", "FILE_PATH")}


def _fields_of(table: str) -> dict:
    """既定の属性名がないテーブルの `fields`（役割 → 属性名。同じ役割が複数なら配列）。"""
    out: dict = {}
    for f in BY_NAME[table].fields:
        if f.role in _ROLE_ORDER:
            out[f.role] = list(_ROLE_ORDER[f.role])
        elif f.role:
            out[f.role] = f.name
    return out


def plugin_config(urls: dict) -> dict:
    """公開したサービスの URL（テーブル名 → `…/FeatureServer/n`）から、プラグインの設定ファイルの中身を作る。

    既定の属性名のある項目は URL だけ、既定のない項目は `fields` も書く（README 「上の表の名前で作ったときの設定」と同じ形）。
    URL のないテーブルの項目は書かない。
    """
    def has(*names):
        return all(n in urls for n in names)

    config: dict = {}
    if has("TBL_IMAGE_CATALOG"):
        config["imageCatalogs"] = [{"label": "衛星画像", "url": urls["TBL_IMAGE_CATALOG"], "fields": _fields_of("TBL_IMAGE_CATALOG")}]
    if has("TBL_SATELLITE"):
        config["satelliteCatalogs"] = [{"label": "衛星", "url": urls["TBL_SATELLITE"], "fields": _fields_of("TBL_SATELLITE")}]
    if has("TBL_SENSOR_MODE"):
        config["sensorCatalogs"] = [{"url": urls["TBL_SENSOR_MODE"], "fields": _fields_of("TBL_SENSOR_MODE")}]
    if has("TBL_SATELLITE", "TBL_SENSOR_MODE", "TBL_SATELLITE_MODE_LINK"):
        config["satelliteModes"] = urls["TBL_SATELLITE_MODE_LINK"]
    if has("TBL_SATELLITE_ALIAS"):
        config["satelliteAliases"] = {"url": urls["TBL_SATELLITE_ALIAS"], "fields": _fields_of("TBL_SATELLITE_ALIAS")}
    if has("TBL_IMAGING_REQUEST"):
        store = {"url": urls["TBL_IMAGING_REQUEST"]}
        if has("TBL_REQUEST_HISTORY"):
            store["history"] = urls["TBL_REQUEST_HISTORY"]
        if has("TBL_REQUEST_GROUP"):
            store["groups"] = urls["TBL_REQUEST_GROUP"]
        if has("TBL_REQUEST_SHOT"):
            store["shots"] = urls["TBL_REQUEST_SHOT"]
        if has("TBL_IMAGING_QUOTA"):
            store["quotas"] = urls["TBL_IMAGING_QUOTA"]
        if has("TBL_QUOTA_SHARE"):
            store["quotaShares"] = urls["TBL_QUOTA_SHARE"]
        if has("TBL_QUOTA_SHARE_LOG"):
            store["quotaShareLog"] = urls["TBL_QUOTA_SHARE_LOG"]
        if has("TBL_REQUEST_AREA_CHANGE"):
            store["areaChanges"] = urls["TBL_REQUEST_AREA_CHANGE"]
        if has("TBL_REQUEST_APPROVAL"):
            store["approvals"] = urls["TBL_REQUEST_APPROVAL"]
        config["requestStores"] = [store]
    if has("TBL_OBSERVATION"):
        store = {"url": urls["TBL_OBSERVATION"]}
        if has("TBL_OBSERVATION_AREA"):
            store["areas"] = urls["TBL_OBSERVATION_AREA"]
        if has("TBL_TAXONOMY", "TBL_TAXONOMY_MEMBER"):
            store["taxonomyTable"] = {"url": urls["TBL_TAXONOMY"], "members": urls["TBL_TAXONOMY_MEMBER"]}
        elif has("TBL_TAXONOMY"):
            store["taxonomyTable"] = urls["TBL_TAXONOMY"]
        if has("TBL_OBS_PART"):
            store["parts"] = urls["TBL_OBS_PART"]
        if has("TBL_OBS_REVIEW"):
            store["reviews"] = urls["TBL_OBS_REVIEW"]
        config["observationStores"] = [store]
    alerts = {key: urls[t] for key, t in (("rules", "TBL_ALERT_RULE"), ("geofences", "TBL_ALERT_GEOFENCE"),
                                          ("namedAreas", "TBL_NAMED_AREA"), ("table", "TBL_ALERT_LOG"),
                                          ("countries", "TBL_COUNTRY")) if t in urls}
    if alerts:
        alerts["formats"] = [{"name": "既定"}]
        config["alertReports"] = alerts
    if has("TBL_ASSIGNMENT"):
        config["assignments"] = urls["TBL_ASSIGNMENT"]
    if has("TBL_IMAGE_REVIEW"):
        config["imageReviews"] = urls["TBL_IMAGE_REVIEW"]
    if has("TBL_REFERENCE_INFO"):
        config["referenceInfo"] = {"layer": urls["TBL_REFERENCE_INFO"],
                                   **({"links": urls["TBL_REFERENCE_LINK"]} if has("TBL_REFERENCE_LINK") else {})}
    if has("TBL_HANDOVER_MEMO"):
        config["handover"] = {"table": urls["TBL_HANDOVER_MEMO"]}
    if has("TBL_EVENT"):
        events = {"layer": urls["TBL_EVENT"]}
        if has("TBL_EVENT_LINK"):
            events["links"] = urls["TBL_EVENT_LINK"]
        config["events"] = events
    interests = {key: urls[t] for key, t in (("points", "TBL_INTEREST_POINT"), ("areas", "TBL_INTEREST_AREA")) if t in urls}
    if interests:
        config["interests"] = interests
    if has("TBL_FEATURE_USE"):
        config["featureUse"] = urls["TBL_FEATURE_USE"]
    if has("TBL_SATELLITE_OUTAGE"):
        config["satelliteOutages"] = urls["TBL_SATELLITE_OUTAGE"]
    if has("TBL_GROUND_STATION"):
        # 地上局・下ろせる衛星とシステム・処理の工程 (2026-12-25): 入手時間の試算.
        config["groundStations"] = {"url": urls["TBL_GROUND_STATION"], **{key: urls[t] for key, t in (
            ("links", "TBL_GROUND_STATION_LINK"), ("steps", "TBL_PROCESS_STEP")) if t in urls}}
    if has("TBL_GLOSSARY"):
        config["glossary"] = urls["TBL_GLOSSARY"]
    if has("TBL_TRAINING_EXERCISE", "TBL_TRAINING_ANSWER"):
        exercises = {"exercises": urls["TBL_TRAINING_EXERCISE"], "answers": urls["TBL_TRAINING_ANSWER"]}
        if has("TBL_TRAINING_RESULT"):
            exercises["results"] = urls["TBL_TRAINING_RESULT"]
        config["training"] = {"exercises": exercises}
    if has("TBL_IMAGE_CORRECTION"):
        config["imageCorrections"] = urls["TBL_IMAGE_CORRECTION"]
    if has("TBL_IMAGE_JOIN"):
        config["imageJoins"] = urls["TBL_IMAGE_JOIN"]
    if has("TBL_USERS"):
        config["users"] = urls["TBL_USERS"]
    if has("TBL_IMAGE_JOIN_RULE"):
        config["imageJoinRules"] = urls["TBL_IMAGE_JOIN_RULE"]
    if has("TBL_DASHBOARD"):
        config["dashboards"] = urls["TBL_DASHBOARD"]
    if has("TBL_DASHBOARD_COMMENT"):
        config["dashboardComments"] = urls["TBL_DASHBOARD_COMMENT"]
    if has("TBL_DASHBOARD_REVISION"):
        config["dashboardRevisions"] = urls["TBL_DASHBOARD_REVISION"]
    if has("TBL_DASHBOARD_METRIC"):
        config["dashboardMetrics"] = urls["TBL_DASHBOARD_METRIC"]
    if has("TBL_DASHBOARD_EDITING"):
        config["dashboardEditing"] = urls["TBL_DASHBOARD_EDITING"]
    if has("TBL_IMAGE_DONE"):
        config["imageDone"] = urls["TBL_IMAGE_DONE"]
    if has("TBL_NAMED_AREA"):
        # 共有の関心地域 (2026-11-24): the same layer, edited in 「関心地域・地点」 ▸ 「組織」 (countries: alertReports').
        config["namedAreas"] = {"url": urls["TBL_NAMED_AREA"], **({"categories": urls["TBL_AREA_CATEGORY"]} if has("TBL_AREA_CATEGORY") else {})}
        if has("TBL_NAMED_AREA_LIST") and has("TBL_NAMED_AREA_LIST_ITEM"):
            # 管理番号リスト (2026-12-04): the image catalog's 範囲「管理番号リスト」.
            config["namedAreas"].update(lists=urls["TBL_NAMED_AREA_LIST"], listItems=urls["TBL_NAMED_AREA_LIST_ITEM"])
    if has("TBL_AI_RESULT"):
        config["aiResultSources"] = [{"url": urls["TBL_AI_RESULT"], "fields": _fields_of("TBL_AI_RESULT")}]
    if has("TBL_DETECTION"):
        config["detectionOutputs"] = [{"url": urls["TBL_DETECTION"], "fields": _fields_of("TBL_DETECTION")}]
    if has("TBL_BUILDING"):
        # 建物台帳 (2026-11-29): the ledger and the tables pointing at it; 見通し reads them from here.
        config["buildings"] = {"url": urls["TBL_BUILDING"], **{key: urls[t] for key, t in (
            ("threeD", "TBL_BUILDING_3D"), ("areaLinks", "TBL_BUILDING_AREA_LINK"), ("changes", "TBL_BUILDING_CHANGE"),
            ("openings", "TBL_BUILDING_OPENING")) if t in urls}}
        sight = {key: urls[t] for key, t in (("targets", "TBL_SIGHT_TARGET"),) if t in urls}
    else:
        sight = {key: urls[t] for key, t in (("openings", "TBL_BUILDING_OPENING"), ("targets", "TBL_SIGHT_TARGET"),
                                             ("buildings3d", "TBL_BUILDING_3D"), ("areaLinks", "TBL_BUILDING_AREA_LINK")) if t in urls}
    if sight:
        config["sight"] = sight
    if has("TBL_ORGANIZATION"):
        # 組織台帳 (2026-11-30): the organisations and their links.
        config["organizations"] = {"url": urls["TBL_ORGANIZATION"], **({"links": urls["TBL_ORG_LINK"]} if has("TBL_ORG_LINK") else {})}
    tickets = {key: urls[t] for key, t in TICKET_KEYS if t in urls}
    if len(tickets) == len(TICKET_KEYS):
        # チケット管理 (2026-12-27): all ten or none. `feedbackProject` is written by hand once a project is made.
        config["tickets"] = tickets
    if has("TBL_NOTICE"):
        config["notices"] = urls["TBL_NOTICE"]
    knowledge = {key: urls[t] for key, t in KNOWLEDGE_KEYS if t in urls}
    if len(knowledge) == len(KNOWLEDGE_KEYS):
        # ナレッジ (2026-12-30): all four or none.
        config["knowledge"] = knowledge
    changes = {key: urls[t] for key, t in DATA_CHANGE_KEYS if t in urls}
    if len(changes) == len(DATA_CHANGE_KEYS):
        # データ管理 (2026-12-30): both or none.
        config["dataChanges"] = changes
    if has("TBL_PLACE_NAME"):
        config["geocoders"] = [{"type": "features", "label": "地名", "url": urls["TBL_PLACE_NAME"],
                                "field": [f.name for f in BY_NAME["TBL_PLACE_NAME"].fields]}]
    return config
