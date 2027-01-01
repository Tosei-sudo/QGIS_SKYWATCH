"""
The columns of MIKAGE's Esri tables, for the services of the 練習モード (sample.py): the type of each, a text with its length.

Made by scripts/sync_tables.py from tools/arcgis/mikage_schema.py: a column is added there, not here.
"""
from __future__ import annotations

from typing import Any

S, I, D, T, F = "string", "integer", "double", "date", "smallinteger"


def _s(length: int) -> dict[str, Any]:
    return {"type": S, "length": length}


COLUMNS: dict[str, dict[str, Any]] = {
    # 画像カタログ
    "TBL_IMAGE_CATALOG": {
        "IMAGE_ID": _s(255), "ACQUIRED_AT": T, "REGISTERED_AT": T, "SYSTEM_REGISTERED_AT": T, "SENSOR": _s(255), "OFF_NADIR": D,
        "SAT_AZIMUTH": D, "FILE_PATH": _s(1000), "COG_URL": _s(1000), "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # 衛星カタログ
    "TBL_SATELLITE": {
        "SAT_NAME": _s(255), "NORAD_ID": _s(64), "TLE_LINE1": _s(255), "TLE_LINE2": _s(255), "MAX_OFF_NADIR": D, "MIN_OFF_NADIR": D,
        "SWATH": D, "SCENE_LENGTH": D, "LOOK_SIDE": _s(16), "SENSOR_TYPE": _s(64), "SCENES_PER_PASS": I, "MIN_INTERVAL_MIN": D,
        "MAX_PER_DAY": I, "SHOTS_PER_PASS": I, "SERIES": _s(255), "LEAD_TIME_H": D, "MIN_SUN_ELEVATION": D, "MAX_SQUINT": D,
        "SENSOR": _s(255), "SENSOR_MODE": _s(255), "RESOLUTION_M": D, "SAT_SYSTEM": _s(255), "SECURITY_LEVEL": _s(64),
        "SECURITY_CATEGORY": _s(255), "SAT_ID": _s(64),
    },
    # センサーモード
    "TBL_SENSOR_MODE": {
        "SENSOR": _s(255), "SENSOR_MODE": _s(255), "SENSOR_TYPE": _s(64), "MAX_OFF_NADIR": D, "MIN_OFF_NADIR": D, "SWATH": D,
        "SCENE_LENGTH": D, "LOOK_SIDE": _s(16), "SCENES_PER_PASS": I, "MIN_INTERVAL_MIN": D, "MAX_PER_DAY": I, "SHOTS_PER_PASS": I,
        "LEAD_TIME_H": D, "MIN_SUN_ELEVATION": D, "MAX_SQUINT": D, "RESOLUTION_M": D, "IS_DEFAULT": F, "MODE_ID": _s(64),
    },
    # 衛星名の対応表
    "TBL_SATELLITE_ALIAS": {
        "SAT_NAME": _s(255), "SAT_ID": _s(64), "ALIAS": _s(1000), "SENSOR_TYPE": _s(64),
    },
    # 撮像依頼台帳
    "TBL_IMAGING_REQUEST": {
        "REQ_ID": _s(64), "REQ_NAME": _s(255), "MANAGEMENT_NO": _s(255), "IDENTIFICATION_NO": _s(255), "REQUEST_GROUP": _s(255),
        "TEAM_ID": _s(64), "CATEGORY": _s(16), "ACHIEVE": _s(16), "START_AT": T, "END_AT": T, "REPEAT": _s(64), "STATUS": _s(16),
        "PRIORITY": I, "BOOST": I, "KIND": _s(16), "SERIES": _s(1000), "SATELLITES": _s(1000), "SENSOR_MODES": _s(1000), "OFF_NADIR_MIN": D,
        "OFF_NADIR_MAX": D, "INCIDENCE_MIN": D, "INCIDENCE_MAX": D, "LOOK_SIDE": _s(16), "ORBIT_DIR": _s(16), "RESOLUTION_MAX": D,
        "TIME_OF_DAY": _s(16), "TIME_FROM": _s(5), "TIME_TO": _s(5), "CLOUD_NO_GO": I, "TIMES_MIN": I, "TIMES_MAX": I, "TIMES_GAP": D,
        "SYSTEMS": _s(1000), "SHAPE_KIND": _s(16), "NAMED_AREA_ID": _s(255), "AREA_FOLLOW": F, "REQUESTER": _s(255), "NOTE": _s(4000),
        "CREATED_AT": T, "UPDATED_AT": T, "APPROVED_BY": _s(255), "APPROVED_AT": T,
    },
    # 撮像依頼の出力履歴
    "TBL_REQUEST_HISTORY": {
        "HISTORY_ID": _s(64), "RUN_ID": _s(64), "RUN_DATE": T, "TARGET_DAY": _s(16), "TARGET_DATE": T, "REQ_ID": _s(64),
        "REQ_NAME": _s(255), "MANAGEMENT_NO": _s(255), "REQUESTER": _s(255), "REQUEST_GROUP": _s(255), "TEAM_ID": _s(64), "SYSTEM": _s(255),
        "SATELLITE": _s(255), "PRIORITY_OUT": _s(64), "CLOUD": D, "SCENES": I, "RESULT": _s(64), "REASON": _s(1000),
        "OUTPUT_FILE": _s(1000), "CAPTURED": _s(16), "IMAGE_ID": _s(255), "BOOST_DONE": I, "ADOPTION": _s(16), "ADOPTION_REASON": _s(1000),
        "PLANNED_AT": T, "EXTERNAL_ID": _s(255), "ADOPTION_SOURCE": _s(1000), "MERGED_INTO": _s(255), "SHOT_ID": _s(64), "OCCURRENCE": I,
        "LINK_ID": _s(32), "PART_NO": I, "NAMED_AREA_ID": _s(255),
    },
    # 観測記録
    "TBL_OBSERVATION": {
        "OBS_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_NAME": _s(255), "IMAGE_TIME": T, "OBJECT_ID": _s(64), "OBJECT_NAME": _s(255),
        "KIND": _s(1000), "ACTIVITY": _s(255), "PRESENT": F, "NOTE": _s(4000), "LENGTH_M": D, "HEADING": D, "WIDTH_M": D, "PIXEL_X": D,
        "PIXEL_Y": D, "IMAGE_FILE": _s(255), "SATELLITE": _s(255), "QUANTITY": I, "BUILDING_ID": _s(64), "CLASS_ID": _s(64),
        "MEMBER_ID": _s(64), "READ_KIND": _s(255), "REVIEW_STATE": _s(20), "KIND_CANDIDATES": _s(2000), "CONFIDENCE": _s(64),
        "OBSERVER": _s(255), "UPDATED_BY": _s(255), "CREATED_AT": T, "UPDATED_AT": T, "DELETED_AT": T, "UNSEEN_REASON": _s(40),
        "NAMED_AREA_OBJECTID": I, "SOURCE": _s(20), "AI_LAYER": _s(255), "AI_RESULT_ID": _s(64), "AI_SCORE": D, "AI_MODEL": _s(255),
        "AI_DETECTED_AT": T, "AI_CONTINUATION": _s(255), "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # 不可範囲・誤検出
    "TBL_OBSERVATION_AREA": {
        "AREA_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_NAME": _s(255), "IMAGE_TIME": T, "NOTE": _s(4000), "OBSERVER": _s(255),
        "CREATED_AT": T, "UPDATED_AT": T, "DELETED_AT": T, "UNSEEN_REASON": _s(40), "SATELLITE": _s(255), "SOURCE": _s(20),
        "AI_LAYER": _s(255), "AI_RESULT_ID": _s(64), "AI_SCORE": D, "AI_MODEL": _s(255), "AI_DETECTED_AT": T, "SECURITY_LEVEL": _s(64),
        "SECURITY_CATEGORY": _s(255),
    },
    # 分類体系
    "TBL_TAXONOMY": {
        "PATH": _s(1000), "CLASS_ID": _s(64), "LEVELS": _s(1000), "PARENT_NAME_LEVELS": _s(1000), "NAME_LABEL": _s(255),
        "MEMBERS": _s(8000), "SPECS": _s(16000), "LENGTH_M": D, "PHOTOS": _s(8000), "ACTIVITIES": _s(2000), "PART_PLAN": _s(4000),
        "SPEC_FIELDS": _s(4000), "SORT_ORDER": I,
    },
    # 通報の条件
    "TBL_ALERT_RULE": {
        "ALERT_RULE_ID": _s(64), "KIND": _s(1000), "ACTIVITIES": _s(2000), "MIN_CONFIDENCE": _s(64), "GEOFENCE_NAME": _s(255),
        "GEOFENCE_ID": _s(64), "ACTIVE": F, "NOTE": _s(1000), "WEIGHT": D, "PART_NAME": _s(100), "PART_STATES": _s(1000), "PART_CHANGE": F,
        "PART_TURN_DEG": D,
    },
    # ジオフェンス
    "TBL_ALERT_GEOFENCE": {
        "GEOFENCE_ID": _s(64), "NAME": _s(255), "ACTIVE": F, "WEIGHT": D, "NAME_EN": _s(255),
    },
    # 地名のポリゴン
    "TBL_NAMED_AREA": {
        "NAME": _s(255), "KIND": _s(64), "ACTIVE": F, "NAME_EN": _s(255), "KIND_EN": _s(64), "NAMED_AREA_ID": _s(255), "AREA_USE": _s(16),
        "NAME_KANA": _s(255), "NAME_ALIAS": _s(1000), "COUNTRY_CODE": _s(8), "CATEGORY_ID": _s(64), "PARENT_ID": _s(255),
        "OWNER_GROUP": _s(255), "OWNER_TEAM_ID": _s(64), "PRIORITY": I, "COLOR": _s(32), "NOTE": _s(4000),
    },
    # 通報記録
    "TBL_ALERT_LOG": {
        "REPORT_ID": _s(64), "OBS_ID": _s(64), "REPORT_NAME": _s(255), "TEXT": _s(4000), "REPORTED_AT": T, "REPORTED_BY": _s(255),
        "BATCH_ID": _s(64), "MANUAL": F, "ITEM_TYPE": _s(32), "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # 分担
    "TBL_ASSIGNMENT": {
        "ASSIGNMENT_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_NAME": _s(255), "IMAGE_TIME": T, "ASSIGNEE": _s(255), "STATUS": _s(16),
        "NOTE": _s(2000), "TAKEN_AT": T, "DONE_AT": T,
    },
    # 引き継ぎメモ
    "TBL_HANDOVER_MEMO": {
        "MEMO_ID": _s(64), "TEXT": _s(100000), "MEMO": _s(4000), "PERIOD_START": T, "PERIOD_END": T, "WRITTEN_AT": T, "WRITTEN_BY": _s(255),
        "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # イベント
    "TBL_EVENT": {
        "EVENT_ID": _s(64), "EVENT_NAME": _s(255), "EVENT_KIND": _s(64), "STATUS": _s(16), "START_AT": T, "END_AT": T, "NOTE": _s(4000),
    },
    # イベントの紐付け
    "TBL_EVENT_LINK": {
        "EVENT_ID": _s(64), "ITEM_TYPE": _s(16), "ITEM_ID": _s(128), "ITEM_LABEL": _s(1000), "ITEM_TIME": T, "SOURCE": _s(1000),
        "NOTE": _s(4000), "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # 外部 AI の結果
    "TBL_AI_RESULT": {
        "RESULT_ID": _s(128), "IMAGE_ID": _s(255), "CLASS": _s(255), "SCORE": D, "MODEL": _s(255), "JOB_ID": _s(128), "DETECTED_AT": T,
        "OBJECT_NAME": _s(255), "KIND": _s(1000), "ACTIVITY": _s(255), "LENGTH_M": D, "HEADING": D, "WIDTH_M": D, "NOTE": _s(4000),
    },
    # 検出結果の転記先
    "TBL_DETECTION": {
        "DETECTION_ID": _s(64), "IMAGE_ID": _s(255), "FILE_NAME": _s(255), "IMAGE_TIME": T, "DETECTED_AT": T, "SENT_AT": T,
        "CLASS": _s(255), "CLASS_ID": I, "SCORE": D, "MODEL": _s(255), "STATUS": _s(16), "LON": D, "LAT": D, "AREA_M2": D, "LENGTH_M": D,
        "WIDTH_M": D, "HEADING": D, "NOTE": _s(4000),
    },
    # 地名検索
    "TBL_PLACE_NAME": {
        "PLACE_NAME": _s(255), "PLACE_NAME_KANA": _s(255), "PLACE_ALIAS": _s(255),
    },
    # 国
    "TBL_COUNTRY": {
        "COUNTRY_CODE": _s(8), "COUNTRY_NAME": _s(255), "COUNTRY_NAME_EN": _s(255), "ACTIVE": F,
    },
    # チーム
    "TBL_REQUEST_GROUP": {
        "TEAM_ID": _s(64), "GROUP_NAME": _s(255), "MEMBERS": _s(4000), "SORT_ORDER": I, "ACTIVE": F, "NOTE": _s(1000),
        "PARENT_GROUP": _s(255), "PARENT_TEAM_ID": _s(64), "PORTAL_GROUP": _s(64), "COORDINATOR_GROUP": _s(64), "COORDINATORS": _s(4000),
        "DOUBLE_CHECK": F, "JOIN_RULES": _s(1000), "JOIN_RULE_IDS": _s(1000),
    },
    # 撮像の範囲
    "TBL_REQUEST_SHOT": {
        "SHOT_ID": _s(64), "RUN_ID": _s(64), "RUN_DATE": T, "TARGET_DAY": _s(16), "TARGET_DATE": T, "SYSTEM": _s(255), "SATELLITE": _s(255),
        "PASS_TIME": T, "OFF_NADIR": D, "INCIDENCE": D, "ORBIT_DIR": _s(16), "LOOK_SIDE": _s(16), "SCENES": I, "SHOT_COUNT": I,
        "COVERAGE": D, "REQ_ID": _s(64), "REQ_IDS": _s(4000), "REQ_NAMES": _s(4000), "REQ_COUNT": I, "OUTPUT_FILE": _s(1000),
        "SENSOR": _s(255), "SENSOR_MODE": _s(255), "CAPTURED": _s(16), "IMAGE_ID": _s(255), "UNCOUNTED_SCENES": I,
        "UNCOUNTED_REASON": _s(1000), "USE_START": T, "USE_END": T, "PASS_ID": _s(20), "REQUEST_GROUP": _s(255), "TEAM_ID": _s(64),
    },
    # 年間撮像上限
    "TBL_IMAGING_QUOTA": {
        "QUOTA_ID": _s(64), "SENSOR": _s(255), "SENSOR_MODE": _s(255), "ANNUAL_LIMIT": I, "YEAR_START_MONTH": F, "INITIAL_USED": I,
        "COUNT_FROM": T, "NOTE": _s(1000),
    },
    # 関心地点
    "TBL_INTEREST_POINT": {
        "INTEREST_ID": _s(64), "INTEREST_NAME": _s(255), "OWNER_USER": _s(255), "COLOR": _s(32), "NOTE": _s(4000),
    },
    # 関心地域
    "TBL_INTEREST_AREA": {
        "INTEREST_ID": _s(64), "INTEREST_NAME": _s(255), "OWNER_USER": _s(255), "COLOR": _s(32), "NOTE": _s(4000),
    },
    # 衛星の障害情報
    "TBL_SATELLITE_OUTAGE": {
        "OUTAGE_ID": _s(64), "SAT_NAME": _s(255), "SAT_ID": _s(64), "SYSTEM_NAME": _s(255), "SENSOR": _s(255), "SENSOR_MODE": _s(255),
        "OUTAGE_REASON": _s(1000), "START_TIME": T, "EXPECTED_END": T, "RECOVERED_AT": T, "STOP_IMAGING": F, "NO_ASC_RIGHT": F,
        "NO_ASC_LEFT": F, "NO_DESC_RIGHT": F, "NO_DESC_LEFT": F, "LIMIT_OFF_NADIR": D, "LIMIT_PER_DAY": I, "LIMIT_SCENES_PER_PASS": I,
        "LIMIT_INTERVAL_MIN": D, "NO_NIGHT": F, "LIMIT_ORDERS_PER_DAY": I, "LIMIT_SCENES_PER_DAY": I, "OTHER_IMPACT": _s(1000),
        "NOTE": _s(4000),
    },
    # 備考の単語集
    "TBL_GLOSSARY": {
        "TERM_ID": _s(64), "TERM": _s(255), "VARIANTS": _s(1000), "READING": _s(255), "ROOT_KIND": _s(1000), "DESCRIPTION": _s(1000),
        "SORT_ORDER": I,
    },
    # 判読の練習の問題
    "TBL_TRAINING_EXERCISE": {
        "EXERCISE_ID": _s(64), "TITLE": _s(255), "INSTRUCTION": _s(4000), "EXERCISE_TYPE": _s(32), "IMAGE_ID": _s(255),
        "IMAGE_SOURCE": _s(1000), "BEFORE_IMAGE_ID": _s(255), "BEFORE_IMAGE_SOURCE": _s(1000), "TARGET_KINDS": _s(1000),
        "DIFFICULTY": _s(32), "TIME_LIMIT_MIN": D, "EXERCISE_MODE": _s(16), "SHOW_ANSWERS": F, "PASS_SCORE": D, "SCORING": _s(4000),
        "COURSE_NAME": _s(255), "COURSE_ORDER": I, "ROLES": _s(1000), "ACTIVE": F,
    },
    # 判読の練習の正解
    "TBL_TRAINING_ANSWER": {
        "ANSWER_ID": _s(64), "EXERCISE_ID": _s(64), "ANSWER_NO": I, "KIND": _s(1000), "ACTIVITY": _s(255), "LENGTH_M": D, "WIDTH_M": D,
        "HEADING": D, "CHANGE_KIND": _s(16), "ANSWER_POINTS": D, "TOLERANCE_M": D, "REQUIRED": F, "EXPLANATION": _s(4000),
        "REFERENCE_IMAGE": _s(1000),
    },
    # 判読の練習の結果
    "TBL_TRAINING_RESULT": {
        "TRAINING_RESULT_ID": _s(64), "EXERCISE_ID": _s(64), "TITLE": _s(255), "COURSE_NAME": _s(255), "USER_NAME": _s(255),
        "EXERCISE_MODE": _s(16), "ATTEMPT": I, "STARTED": T, "FINISHED": T, "SECONDS": I, "SCORE": D, "PASSED": F, "FOUND": I, "MISSED": I,
        "EXTRA": I, "KIND_SCORE": D, "HINTS": I, "DETAIL": _s(30000),
    },
    # 画像の幾何補正
    "TBL_IMAGE_CORRECTION": {
        "CORRECTION_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_FILE": _s(1000), "TIE_POINTS": _s(4000), "USE_DEM": F, "LOOK_AZIMUTH": D,
        "INCIDENCE_ANGLE": D, "RESIDUAL_M": D, "CORRECTED_BY": _s(255), "CORRECTED_AT": T,
    },
    # 地域のカテゴリー
    "TBL_AREA_CATEGORY": {
        "CATEGORY_ID": _s(64), "CATEGORY_NAME": _s(255), "CATEGORY_NAME_EN": _s(255), "PARENT_ID": _s(64), "SORT_ORDER": I, "COLOR": _s(32),
        "ACTIVE": F, "NOTE": _s(1000),
    },
    # 依頼の範囲の変更記録
    "TBL_REQUEST_AREA_CHANGE": {
        "CHANGE_ID": _s(64), "NAMED_AREA_ID": _s(255), "REQ_ID": _s(64), "REQ_NAME": _s(255), "CHANGE_ACTION": _s(16), "REASON": _s(1000),
    },
    # 画像の評価
    "TBL_IMAGE_REVIEW": {
        "REVIEW_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_NAME": _s(255), "IMAGE_TIME": T, "SATELLITE": _s(255), "NAMED_AREA_ID": _s(255),
        "NAMED_AREA_NAME": _s(255), "RATING": _s(16), "VISIBLE_PCT": D, "REASONS": _s(1000), "NOTE": _s(2000), "REVIEWED_BY": _s(255),
        "REVIEWED_AT": T,
    },
    # 参考情報
    "TBL_REFERENCE_INFO": {
        "INFO_ID": _s(64), "TITLE": _s(255), "INFO_TIME": T, "PUBLISHED_AT": T, "SOURCE": _s(255), "SOURCE_REF": _s(1000),
        "RELIABILITY": _s(64), "SUMMARY": _s(4000), "KIND": _s(1000), "NAMED_AREA_ID": _s(255), "NOTE": _s(2000), "SECURITY_LEVEL": _s(64),
        "SECURITY_CATEGORY": _s(255),
    },
    # 参考情報の紐付け
    "TBL_REFERENCE_LINK": {
        "INFO_ID": _s(64), "ITEM_TYPE": _s(16), "ITEM_ID": _s(255), "LABEL": _s(255),
    },
    # 分類の既知の個体
    "TBL_TAXONOMY_MEMBER": {
        "MEMBER_ID": _s(64), "CLASS_PATH": _s(1000), "MEMBER_NAME": _s(255), "ALIASES": _s(1000), "SPECS": _s(16000), "LENGTH_M": D,
        "PHOTOS": _s(8000), "NOTE": _s(4000), "SPEC_FIELDS": _s(4000), "PART_PLAN": _s(4000), "SORT_ORDER": I,
    },
    # 機能の使われ方
    "TBL_FEATURE_USE": {
        "USE_DATE": T, "USER_KEY": _s(32), "ROLE_NAMES": _s(255), "DOCK_NAME": _s(255), "FEATURE_NAME": _s(255), "PLACE_KIND": _s(16),
        "USE_COUNT": I, "USE_MINUTES": D, "PLUGIN_VERSION": _s(32), "SEND_ID": _s(32),
    },
    # 開口部
    "TBL_BUILDING_OPENING": {
        "OPENING_ID": _s(64), "OPENING_NAME": _s(255), "OPENING_KIND": _s(16), "BUILDING_ID": _s(64), "FACING_AZIMUTH": D,
        "BOTTOM_HEIGHT_M": D, "TOP_HEIGHT_M": D, "OPEN_STATE": _s(8), "STATE_DATE": T, "STATE_SOURCE": _s(255), "NOTE": _s(2000),
    },
    # 見通しの対象
    "TBL_SIGHT_TARGET": {
        "TARGET_ID": _s(64), "TARGET_NAME": _s(255), "TARGET_HEIGHT_M": D, "OPENING_ID": _s(64), "BLOCK_DISTANCE_M": D, "BLOCK_HEIGHT_M": D,
        "NAMED_AREA_ID": _s(255), "NOTE": _s(2000),
    },
    # 建物台帳
    "TBL_BUILDING": {
        "BUILDING_ID": _s(64), "BUILDING_NAME": _s(255), "CATEGORY_ID": _s(64), "BUILDING_STATE": _s(16), "STATE_DATE": T, "HEIGHT_M": D,
        "EAVE_HEIGHT_M": D, "LEVELS": F, "BASE_ELEVATION": D, "HEIGHT_SOURCE": _s(255), "MANUAL_FIELDS": _s(255), "SOURCE": _s(255),
        "SOURCE_DATE": T, "NOTE": _s(2000), "ROOF_SHAPE": _s(16), "ROOF_DIRECTION": D,
    },
    # 建物の 3D
    "TBL_BUILDING_3D": {
        "BUILDING_3D_ID": _s(64), "BUILDING_ID": _s(64), "BUILDING_NAME": _s(255), "LOD": F, "BASE_ELEVATION": D, "SOURCE": _s(255),
        "SOURCE_DATE": T,
    },
    # 建物と地名の紐付け
    "TBL_BUILDING_AREA_LINK": {
        "BUILDING_ID": _s(64), "NAMED_AREA_ID": _s(255), "LINK_KIND": _s(16), "SOURCE": _s(255), "NOTE": _s(2000),
    },
    # 建物の変更記録
    "TBL_BUILDING_CHANGE": {
        "CHANGE_ID": _s(64), "BUILDING_ID": _s(64), "FIELD_NAME": _s(64), "OLD_VALUE": _s(2000), "NEW_VALUE": _s(2000),
        "CHANGE_SOURCE": _s(255), "IMAGE_ID": _s(255),
    },
    # 組織台帳
    "TBL_ORGANIZATION": {
        "ORG_ID": _s(64), "ORG_NAME": _s(255), "ORG_NAME_EN": _s(255), "NAME_KANA": _s(255), "NAME_ALIAS": _s(1000), "PARENT_ID": _s(64),
        "ORG_KIND": _s(64), "COUNTRY_CODE": _s(8), "ACTIVE": F, "SORT_ORDER": I, "NOTE": _s(4000),
    },
    # 組織の紐付け
    "TBL_ORG_LINK": {
        "LINK_ID": _s(64), "ORG_ID": _s(64), "ITEM_TYPE": _s(16), "ITEM_ID": _s(255), "ITEM_LABEL": _s(255), "LINK_KIND": _s(32),
        "START_AT": T, "END_AT": T, "SOURCE": _s(255), "NOTE": _s(2000),
    },
    # 観測記録の可動部
    "TBL_OBS_PART": {
        "OBS_ID": _s(64), "PART_ID": _s(64), "PART_NAME": _s(100), "PART_STATE": _s(100), "PART_ANGLE": D, "PART_VALUE": D, "PART_POS": D,
    },
    # 観測記録の確認
    "TBL_OBS_REVIEW": {
        "REVIEW_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_NAME": _s(255), "AREA_ID": _s(255), "AREA_NAME": _s(255), "AREA_SHAPE": _s(4000),
        "SUBJECT_USER": _s(1000), "STATE": _s(20), "SUBMITTED_AT": T, "REVIEWER": _s(255), "TAKEN_AT": T, "DONE_AT": T,
        "RECORD_IDS": _s(4000), "FINDINGS": _s(4000), "CHECK_NOTES": _s(1000), "NOTE": _s(2000), "PREVIOUS_ID": _s(1000), "SELF_REVIEW": F,
    },
    # 管理番号リスト
    "TBL_NAMED_AREA_LIST": {
        "LIST_ID": _s(64), "LIST_NAME": _s(255), "SHARE_LEVEL": _s(16), "TEAM_NAME": _s(255), "TEAM_ID": _s(64), "OWNER_USER": _s(255),
        "NOTE": _s(1000),
    },
    # 管理番号リストの中身
    "TBL_NAMED_AREA_LIST_ITEM": {
        "LIST_ID": _s(64), "NAMED_AREA_ID": _s(255), "SORT_ORDER": I,
    },
    # 撮像依頼の承認の記録
    "TBL_REQUEST_APPROVAL": {
        "APPROVAL_ID": _s(64), "REQ_ID": _s(64), "REQ_NAME": _s(255), "REQUEST_GROUP": _s(255), "TEAM_ID": _s(64), "ACTION": _s(32),
        "ACTOR": _s(255), "ACTED_AT": T, "NOTE": _s(1000), "CHANGES": _s(4000),
    },
    # 結合画像
    "TBL_IMAGE_JOIN": {
        "JOIN_ID": _s(255), "IMAGE_ID": _s(255), "SORT_ORDER": I,
    },
    # 利用者
    "TBL_USERS": {
        "USER_NAME": _s(255), "PRIMARY_TEAM": _s(255), "PRIMARY_TEAM_ID": _s(64), "RECORDER_NAME": _s(255), "EMAIL": _s(255),
        "NOTICE_READ_AT": T,
    },
    # 結合ルール
    "TBL_IMAGE_JOIN_RULE": {
        "JOIN_RULE_ID": _s(64), "RULE_NAME": _s(255), "CATALOG": _s(255), "SENSORS": _s(1000), "SAME_KEYS": _s(1000),
        "CONSECUTIVE": _s(255), "STEP": D, "WITHIN_MIN": D, "OVERLAP_ONLY": F, "ACTIVE": F, "SORT_ORDER": I, "NOTE": _s(1000),
    },
    # ダッシュボード
    "TBL_DASHBOARD": {
        "DASHBOARD_ID": _s(64), "TITLE": _s(255), "DESCRIPTION": _s(1000), "LAYOUT": _s(100000), "OWNER_USER": _s(255), "SHARED": F,
        "REVISION": I, "SHARED_WITH": _s(4000), "PUBLISH_MODE": _s(16), "ASKED_BY": _s(255), "ASKED_AT": T, "RETURNED_BY": _s(255),
        "RETURNED_AT": T, "REVIEW_NOTE": _s(1000),
    },
    # 判読済み
    "TBL_IMAGE_DONE": {
        "IMAGE_ID": _s(255), "CATALOG_NAME": _s(255), "SENSOR": _s(255), "IMAGE_TIME": T, "DONE_USER": _s(255), "DONE_AT": T,
    },
    # チームの配分
    "TBL_QUOTA_SHARE": {
        "SENSOR": _s(255), "SENSOR_MODE": _s(255), "QUOTA_ID": _s(64), "YEAR_START": _s(16), "REQUEST_GROUP": _s(255), "TEAM_ID": _s(64),
        "SHARE_SCENES": I, "NOTE": _s(1000),
    },
    # 配分の記録
    "TBL_QUOTA_SHARE_LOG": {
        "LOG_ID": _s(64), "SENSOR": _s(255), "SENSOR_MODE": _s(255), "QUOTA_ID": _s(64), "YEAR_START": _s(16), "ACTION": _s(16),
        "FROM_GROUP": _s(255), "FROM_TEAM_ID": _s(64), "TO_GROUP": _s(255), "TO_TEAM_ID": _s(64), "SCENES": I, "SHARES": _s(4000),
        "REASON": _s(1000), "ACTOR": _s(255), "ACTED_AT": T,
    },
    # ダッシュボードのコメント
    "TBL_DASHBOARD_COMMENT": {
        "COMMENT_ID": _s(64), "DASHBOARD_ID": _s(64), "PANEL_ID": _s(64), "PANEL_TITLE": _s(255), "PARENT_ID": _s(64), "BODY": _s(2000),
        "VIEW_STATE": _s(20000), "AUTHOR_USER": _s(255), "COMMENTED_AT": T, "RESOLVED_USER": _s(255), "RESOLVED_AT": T,
    },
    # ダッシュボードの変更履歴
    "TBL_DASHBOARD_REVISION": {
        "DASHBOARD_ID": _s(64), "REVISION": I, "TITLE": _s(255), "DESCRIPTION": _s(1000), "LAYOUT": _s(100000), "CHANGES": _s(2000),
        "SAVED_USER": _s(255), "SAVED_AT": T, "APPROVED_BY": _s(255),
    },
    # ダッシュボードの共通の指標
    "TBL_DASHBOARD_METRIC": {
        "METRIC_ID": _s(64), "REVISION": I, "ITEM_KIND": _s(16), "METRIC_NAME": _s(64), "SOURCE_ID": _s(64), "DEFINITION": _s(100000),
        "KEY_COLUMN": _s(255), "TIME_COLUMN": _s(255), "UNIT_NAME": _s(64), "DECIMAL_PLACES": I, "DESCRIPTION": _s(1000), "STATUS": _s(16),
        "REASON": _s(1000), "SAVED_USER": _s(255), "SAVED_AT": T,
    },
    # ダッシュボードの編集中の人
    "TBL_DASHBOARD_EDITING": {
        "EDITING_ID": _s(64), "DASHBOARD_ID": _s(64), "EDIT_USER": _s(255), "STARTED_AT": T, "SEEN_AT": T,
    },
    # 衛星とモードの紐付け
    "TBL_SATELLITE_MODE_LINK": {
        "LINK_ID": _s(64), "SAT_ID": _s(64), "MODE_ID": _s(64), "IS_DEFAULT": F,
    },
    # 地上局
    "TBL_GROUND_STATION": {
        "STATION_ID": _s(64), "STATION_NAME": _s(255), "OPERATOR_NAME": _s(255), "MIN_ELEVATION": D, "NOTE": _s(2000),
    },
    # 地上局の紐付け
    "TBL_GROUND_STATION_LINK": {
        "LINK_ID": _s(64), "STATION_ID": _s(64), "SAT_ID": _s(64), "SYSTEM_NAME": _s(255), "RECEIVE_MIN": D, "WAIT_MIN": D,
        "WAIT_LONG_MIN": D, "NOTE": _s(2000),
    },
    # 処理の工程
    "TBL_PROCESS_STEP": {
        "STEP_ID": _s(64), "STEP_NAME": _s(255), "STEP_ORDER": I, "SAT_ID": _s(64), "SYSTEM_NAME": _s(255), "STATION_ID": _s(64),
        "SENSOR_TYPE": _s(64), "TYPICAL_MIN": D, "LONG_MIN": D, "TIME_FROM": _s(8), "TIME_TO": _s(8), "WEEKDAYS_ONLY": F, "SOURCE": _s(255),
        "NOTE": _s(2000),
    },
    # チケットのプロジェクト
    "TBL_TICKET_PROJECT": {
        "PROJECT_ID": _s(64), "PROJECT_NAME": _s(255), "DESCRIPTION": _s(2000), "COLOR_CODE": _s(16), "TEMPLATE_KIND": _s(16),
        "CREATE_ALL": F, "CREATE_TEAM_IDS": _s(4000), "WORK_ALL": F, "WORK_TEAM_IDS": _s(4000), "VIEW_MODE": _s(16),
        "MANAGER_USERS": _s(4000), "OWNER_USER": _s(255), "SECURITY_LEVEL_MAX": _s(64), "ARCHIVED": F, "SORT_ORDER": I, "REVISION": I,
    },
    # チケットの状態・種類・部品
    "TBL_TICKET_OPTION": {
        "OPTION_ID": _s(64), "PROJECT_ID": _s(64), "OPTION_TYPE": _s(16), "OPTION_NAME": _s(255), "COLOR_CODE": _s(16), "SORT_ORDER": I,
        "STATE_CLASS": _s(16), "ITEM_LIMIT": I, "PAUSES_CLOCK": F, "ACTIVE": F,
    },
    # チケット
    "TBL_TICKET": {
        "TICKET_ID": _s(64), "TICKET_NO": _s(64), "PROJECT_ID": _s(64), "TITLE": _s(255), "BODY": _s(20000), "KIND_ID": _s(64),
        "STATE_ID": _s(64), "STATE_CLASS": _s(16), "PRIORITY": _s(16), "IMPACT": _s(16), "ASSIGNEE_USER": _s(255), "REPORTER_USER": _s(255),
        "REPORTED_AT": T, "PART_ID": _s(64), "LABELS": _s(1000), "START_AT": T, "DUE_AT": T, "FOUND_VERSION": _s(64),
        "FIXED_VERSION": _s(64), "PARENT_TICKET_ID": _s(64), "SPRINT_ID": _s(64), "RELEASE_ID": _s(64), "ESTIMATE_HOURS": D,
        "SPENT_HOURS": D, "RANK_ORDER": D, "RESPONSE_DUE_AT": T, "RESPONDED_AT": T, "RESOLVE_DUE_AT": T, "CLOSED_AT": T, "PAUSED_AT": T,
        "PAUSED_MIN": D, "APPROVAL_STATE": _s(16), "ERROR_CODE": _s(16), "ERROR_KEY": _s(64), "SAME_COUNT": I, "CONTEXT_INFO": _s(100000),
        "CUSTOM_VALUES": _s(20000), "ACTIVITY_AT": T, "REVISION": I, "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # チケットのコメント
    "TBL_TICKET_COMMENT": {
        "COMMENT_ID": _s(64), "TICKET_ID": _s(64), "PROJECT_ID": _s(64), "BODY": _s(10000), "AUTHOR_USER": _s(255), "COMMENTED_AT": T,
        "EDITED_AT": T, "MENTIONS": _s(4000), "ATTACHMENT_IDS": _s(1000),
    },
    # チケットの変更の記録
    "TBL_TICKET_CHANGE": {
        "CHANGE_ID": _s(64), "TICKET_ID": _s(64), "PROJECT_ID": _s(64), "ACTION": _s(16), "ACTOR_USER": _s(255), "ACTED_AT": T,
        "FROM_STATE_ID": _s(64), "TO_STATE_ID": _s(64), "CHANGES": _s(20000), "NOTE": _s(1000),
    },
    # チケットのつながり
    "TBL_TICKET_LINK": {
        "LINK_ID": _s(64), "TICKET_ID": _s(64), "LINK_TYPE": _s(16), "TO_TICKET_ID": _s(64), "ITEM_KIND": _s(16), "ITEM_ID": _s(255),
        "ITEM_NAME": _s(1000), "LINKED_USER": _s(255), "LINKED_AT": T,
    },
    # チケットのウォッチ
    "TBL_TICKET_WATCH": {
        "WATCH_ID": _s(64), "TICKET_ID": _s(64), "USER_NAME": _s(255), "WATCHING": F, "SAME_ERROR": F, "READ_AT": T,
    },
    # チケットの作業時間
    "TBL_TICKET_WORK": {
        "WORK_ID": _s(64), "TICKET_ID": _s(64), "PROJECT_ID": _s(64), "USER_NAME": _s(255), "WORKED_AT": T, "WORK_HOURS": D,
        "NOTE": _s(1000),
    },
    # スプリント・リリース
    "TBL_TICKET_PLAN": {
        "PLAN_ID": _s(64), "PROJECT_ID": _s(64), "PLAN_TYPE": _s(16), "PLAN_NAME": _s(255), "GOAL": _s(2000), "START_AT": T, "END_AT": T,
        "STATUS": _s(16), "RELEASE_NOTE": _s(20000), "SORT_ORDER": I,
    },
    # チケットの設定
    "TBL_TICKET_SETTING": {
        "SETTING_ID": _s(64), "PROJECT_ID": _s(64), "SETTING_TYPE": _s(16), "SETTING_NAME": _s(255), "OWNER_USER": _s(255), "SHARED": F,
        "ACTIVE": F, "DEFINITION": _s(100000), "LAST_RUN_AT": T, "SORT_ORDER": I, "REVISION": I,
    },
    # 通知
    "TBL_NOTICE": {
        "NOTICE_ID": _s(64), "EVENT_KEY": _s(255), "NOTICE_KIND": _s(32), "TARGET_KIND": _s(16), "TARGET_ID": _s(255), "TITLE": _s(500),
        "BODY": _s(2000), "ITEM_KIND": _s(32), "ITEM_ID": _s(255), "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
        "ACTOR_USER": _s(255), "NOTICED_AT": T, "MAILED_AT": T,
    },
    # ナレッジの記事
    "TBL_KNOWLEDGE": {
        "KNOWLEDGE_ID": _s(64), "KNOWLEDGE_KIND": _s(16), "TITLE": _s(255), "SUMMARY": _s(500), "BODY": _s(100000), "MANAGER_USER": _s(255),
        "FIRST_AUTHOR_USER": _s(255), "FIRST_WRITTEN_AT": T, "AUTHOR_USER": _s(255), "WRITTEN_AT": T, "REVIEW_MONTHS": I, "REVIEW_AT": T,
        "CHECKED_USER": _s(255), "CHECKED_AT": T, "ARCHIVED": F, "REVISION": I, "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # ナレッジの記事と分類
    "TBL_KNOWLEDGE_LINK": {
        "LINK_ID": _s(64), "KNOWLEDGE_ID": _s(64), "TARGET_KIND": _s(16), "TARGET_ID": _s(64), "TARGET_NAME": _s(500), "SORT_ORDER": I,
    },
    # ナレッジの写真
    "TBL_KNOWLEDGE_FIGURE": {
        "FIGURE_ID": _s(64), "KNOWLEDGE_ID": _s(64), "FILE_NAME": _s(255), "OBS_ID": _s(64), "IMAGE_ID": _s(255), "IMAGE_TIME": T,
        "SATELLITE": _s(255), "SENSOR_TYPE": _s(64), "PLACE_NAME": _s(255), "KIND": _s(500), "ADDED_USER": _s(255), "ADDED_AT": T,
        "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # ナレッジの版
    "TBL_KNOWLEDGE_REVISION": {
        "REVISION_ID": _s(64), "KNOWLEDGE_ID": _s(64), "STATE": _s(16), "REVISION": I, "BASE_REVISION": I, "KNOWLEDGE_KIND": _s(16),
        "TITLE": _s(255), "SUMMARY": _s(500), "BODY": _s(100000), "LINKS": _s(20000), "REVIEW_MONTHS": I, "NOTE": _s(500),
        "AUTHOR_USER": _s(255), "WRITTEN_AT": T, "DECIDED_USER": _s(255), "DECIDED_AT": T, "DECIDED_NOTE": _s(1000),
        "SECURITY_LEVEL": _s(64), "SECURITY_CATEGORY": _s(255),
    },
    # データの変更の記録
    "TBL_DATA_CHANGE": {
        "CHANGE_ID": _s(64), "CHANGE_KIND": _s(32), "STATE": _s(16), "BEFORE_NAMES": _s(2000), "AFTER_NAME": _s(1000),
        "NAME_PAIRS": _s(100000), "DETAIL": _s(100000), "REASON": _s(1000), "ROW_COUNT": I, "TOTAL_COUNT": I, "CHANGED_USER": _s(255),
        "CHANGED_AT": T, "PROGRESS_AT": T, "FINISHED_AT": T, "UNDONE_USER": _s(255), "UNDONE_AT": T,
    },
    # データの変更の中身
    "TBL_DATA_CHANGE_ITEM": {
        "ITEM_ID": _s(64), "CHANGE_ID": _s(64), "SORT_ORDER": I, "TABLE_NAME": _s(64), "ROW_COUNT": I, "ROW_VALUES": _s(100000),
    },
}
