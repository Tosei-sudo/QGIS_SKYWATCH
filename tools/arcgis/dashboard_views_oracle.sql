-- =============================================================================================
-- MIKAGE ダッシュボード用のビュー（Oracle 19c 以降・ArcSDE（エンタープライズ ジオデータベース）・ST_Geometry）
--
-- ArcGIS Dashboards だけでは数えられないもの（依頼単位の件数・撮像の年間上限の残り・定点の
-- 未撮像の日数・対象物ごとの最新の記録・分担ごとの記録の件数・地名ごとの平常との差・可動部の変化・
-- 地名の内と外の数）を、
-- プラグインが書くテーブルから作る。作り方・ダッシュボードの構成は docs/arcgis-dashboards.md。
--
-- 地名（7 の地名の列と 10〜13・15）は、観測記録の NAMED_AREA_OBJECTID（属性ルールが入れる、記録を含む
-- いちばん小さい地名の OBJECTID。docs/arcgis-setup.md「属性ルール」）で TBL_NAMED_AREA を引く。
-- 空間の結合はしない。ルールを入れる前の記録は地名なし（地名のビューでは数えない）。
--
-- 実行: データ所有者（create_tables.py でテーブルを作ったユーザー、例 MIKAGE）で接続し、
--       SQL*Plus か SQL Developer でこのファイルを流す（何度流してもよい: CREATE OR REPLACE）。
--       ビューはビューを読むので、上から順に作る。
--
-- 決まりごと:
--   * 名前は VW_ で始め、ほかは TBL_ と同じ（大文字・_ 区切り・30 文字以内）。書き込めない表だと
--     名前で分かるようにするため
--   * 日時は UTC で保存されている前提（フィーチャサービスの日付のタイムゾーンが既定の UTC）。
--     日本時間は UTC+9（夏時間なし）。「日」の列（..._DATE）は、その日の日本時間 0 時を UTC で持つ
--     （出力履歴の TARGET_DATE と同じ）。ダッシュボードはブラウザーの日本時間で表示するので、
--     そのまま日本の日になる
--   * 形状のあるビューは、形状と同じテーブルの OBJECTID をそのまま OBJECTID にする（ArcGIS の決まり）。
--     形状のないビューの OBJECTID も、元の行の OBJECTID から作る（重ならず、更新しても変わらない）
--   * 「今日」はデータベースの時計（SYSTIMESTAMP を UTC にして +9 時間）
--   * 列の型: 日付は DATE、数は NUMBER（ArcGIS では Double か Integer）
--   * 文字コード: データベースは AL32UTF8 の前提。文字の列（Oracle のジオデータベースの既定で NVARCHAR2）を
--     文字の定数と CASE・LISTAGG で混ぜるところは TO_CHAR で揃えている（ORA-12704 を避けるため）
--   * チーム: 行の TEAM_ID で TBL_REQUEST_GROUP を引き、いまの名前を REQUEST_GROUP に出す（MIKAGE の画面と同じ。
--     改名しても、前の履歴が別のチームに分かれない）。TEAM_ID のない行は REQUEST_GROUP の名前で引く
--   * 色・透明度（2026-12-03）: 地図やダッシュボードの色を列で持つ。..._COLOR は '#RRGGBB' の文字（ArcGIS Pro の
--     「属性による色」と Dashboards の Arcade の書式設定にそのまま渡せる）。状態の色はプラグインの画面と同じ
--     （撮像予定 = ui/schedule_dock.py の STATE_COLORS、可動部 = core/obs/parts.py の color_of、地名 =
--     core/named_areas.py の area_color）。FADE_PCT は古さの透明度（0〜100、0 = くっきり。1 か月以内 0・
--     1〜3 か月前 30・3〜12 か月前 60・1 年以上前 80 = VW_OBS_THING の AGE_CLASS と同じ区切り）
--
-- 元のテーブルを形状なしで作った場合（create_tables.py --geometry TBL_REQUEST_HISTORY=NONE など）は、
-- そのビューの SHAPE の行を消す。属性が足りない（古い create_tables.py で作った）ときは、
-- create_tables.py をもう一度実行して属性を足してから流す。
--
-- 権限（閲覧用のロール・ユーザーに）:
--   GRANT SELECT ON VW_PLAN_HISTORY TO MIKAGE_VIEWER;  ... 下の 16 本すべて
-- 消すとき:
--   DROP VIEW VW_OBS_CANDIDATE;
--   DROP VIEW VW_NAMED_AREA_INOUT;
--   DROP VIEW VW_OBS_PART;
--   DROP VIEW VW_NAMED_AREA_STATUS; DROP VIEW VW_NAMED_AREA_THING; DROP VIEW VW_NAMED_AREA_WEEK;
--   DROP VIEW VW_ALERT_LOG;
--   DROP VIEW VW_OBS_IMAGE_WORK; DROP VIEW VW_OBS_THING; DROP VIEW VW_OBS_RECORD;
--   DROP VIEW VW_PLAN_FIXED_POINT; DROP VIEW VW_PLAN_QUOTA_MONTH; DROP VIEW VW_PLAN_QUOTA_USAGE;
--   DROP VIEW VW_PLAN_SHOT; DROP VIEW VW_PLAN_REQUEST_DAY; DROP VIEW VW_PLAN_HISTORY;
-- =============================================================================================


-- ---------------------------------------------------------------------------------------------
-- 1. VW_PLAN_HISTORY（撮像予定の行）: 出力履歴 1 行 = 1 行・ポリゴン
--    プラグインの「撮像予定」ドックと同じ状態（PLAN_STATE: 採用・不明・不採用・見送り・要求外。
--    core/request/store.py の state_of）と、今日から何日先か（DAY_OFFSET: 0 = 今日、1 = 明日）。
--    PLAN_COLOR（2026-12-03）: その状態の色（撮像予定ドックと同じ。採用 緑・不明 青・不採用 赤・見送り 灰・要求外 紫）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_PLAN_HISTORY AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
),
shot AS (
    SELECT SHOT_ID, MIN(PASS_TIME) AS PASS_TIME, MAX(REQ_COUNT) AS REQ_COUNT
    FROM TBL_REQUEST_SHOT
    WHERE SHOT_ID IS NOT NULL
    GROUP BY SHOT_ID
),
team AS (
    -- チームの表: 1 チーム 1 行（TEAM_KEY は TEAM_ID。番号のまだない行は名前）
    SELECT NVL(UPPER(TRIM(TEAM_ID)), UPPER(TRIM(GROUP_NAME)))  AS TEAM_KEY,
           MAX(TRIM(GROUP_NAME))                               AS GROUP_NAME,
           MAX(UPPER(TRIM(PARENT_TEAM_ID)))                    AS PARENT_ID,
           MAX(UPPER(TRIM(PARENT_GROUP)))                      AS PARENT_NAME
    FROM TBL_REQUEST_GROUP
    WHERE GROUP_NAME IS NOT NULL
    GROUP BY NVL(UPPER(TRIM(TEAM_ID)), UPPER(TRIM(GROUP_NAME)))
),
team_name AS (
    -- 名前 → チーム（同じ名前のチームが 2 つあれば、番号の小さいほう）
    SELECT UPPER(GROUP_NAME) AS NAME_KEY, MIN(TEAM_KEY) AS TEAM_KEY FROM team GROUP BY UPPER(GROUP_NAME)
),
team_parent AS (
    -- チーム → 親チーム（ID で。ID のない行は名前で）
    SELECT t.TEAM_KEY, t.GROUP_NAME, COALESCE(p.TEAM_KEY, n.TEAM_KEY) AS PARENT_KEY
    FROM team t
    LEFT JOIN team p ON p.TEAM_KEY = t.PARENT_ID
    LEFT JOIN team_name n ON n.NAME_KEY = t.PARENT_NAME
),
grp AS (
    -- チーム → 親チームを 4 段までたどった、いちばん上のチーム TOP_GROUP
    SELECT g1.TEAM_KEY, g1.GROUP_NAME, COALESCE(g4.GROUP_NAME, g3.GROUP_NAME, g2.GROUP_NAME, g1.GROUP_NAME) AS TOP_GROUP
    FROM team_parent g1
    LEFT JOIN team_parent g2 ON g2.TEAM_KEY = g1.PARENT_KEY
    LEFT JOIN team_parent g3 ON g3.TEAM_KEY = g2.PARENT_KEY
    LEFT JOIN team_parent g4 ON g4.TEAM_KEY = g3.PARENT_KEY
)
SELECT
    h.OBJECTID,
    h.SHAPE,
    h.TARGET_DAY,
    h.JST_DAY - 9 / 24                                         AS TARGET_DATE,
    h.JST_DAY - c.TODAY                                        AS DAY_OFFSET,
    h.REQ_ID,
    h.REQ_NAME,
    h.MANAGEMENT_NO,
    h.REQUESTER,
    NVL(gi.GROUP_NAME, h.REQUEST_GROUP)                        AS REQUEST_GROUP,
    NVL(NVL(gi.GROUP_NAME, h.REQUEST_GROUP), '（グループなし）') AS GROUP_LABEL,
    COALESCE(gi.TOP_GROUP, gn.TOP_GROUP, TRIM(h.REQUEST_GROUP)) AS TOP_GROUP,
    h.SYSTEM,
    h.SATELLITE,
    h.PRIORITY_OUT,
    h.CLOUD,
    h.SCENES,
    NVL(h.RESULT, '採用')                                      AS RESULT,
    h.ADOPTION,
    h.CAPTURED,
    h.PLAN_STATE,
    DECODE(h.PLAN_STATE, '採用', '#16a34a', '不明', '#2563eb', '不採用', '#dc2626',
           '見送り', '#9ca3af', '要求外', '#7c3aed')           AS PLAN_COLOR,
    CASE
        WHEN h.RESULT = '要求外' THEN 1
        WHEN NVL(h.RESULT, '採用') = '採用' AND (h.CAPTURED = '撮像済み' OR h.ADOPTION = '採用') THEN 1
        ELSE 0
    END                                                        AS IN_PLAN,
    h.REASON,
    h.ADOPTION_REASON,
    h.PLANNED_AT,
    h.EXTERNAL_ID,
    h.ADOPTION_SOURCE,
    h.IMAGE_ID,
    h.MERGED_INTO,
    h.SHOT_ID,
    h.OCCURRENCE,
    h.PART_NO,
    h.LINK_ID,
    h.RUN_ID,
    h.RUN_DATE,
    h.OUTPUT_FILE,
    s.PASS_TIME,
    s.REQ_COUNT                                                AS SHOT_REQ_COUNT
FROM (
    SELECT x.*, TO_DATE(SUBSTR(x.TARGET_DAY, 1, 10) DEFAULT NULL ON CONVERSION ERROR, 'YYYY-MM-DD') AS JST_DAY,
           CASE
               WHEN x.RESULT = '要求外'                 THEN '要求外'
               WHEN NVL(x.RESULT, '採用') <> '採用'     THEN '見送り'
               WHEN x.CAPTURED = '撮像済み'             THEN '採用'
               WHEN x.ADOPTION IN ('採用', '不採用')    THEN TO_CHAR(x.ADOPTION)
               ELSE '不明'
           END AS PLAN_STATE
    FROM TBL_REQUEST_HISTORY x
) h
CROSS JOIN clock c
LEFT JOIN shot s ON s.SHOT_ID = h.SHOT_ID
LEFT JOIN grp gi ON gi.TEAM_KEY = UPPER(TRIM(h.TEAM_ID))
LEFT JOIN team_name tn ON tn.NAME_KEY = UPPER(TRIM(h.REQUEST_GROUP))
LEFT JOIN grp gn ON gn.TEAM_KEY = tn.TEAM_KEY;


-- ---------------------------------------------------------------------------------------------
-- 2. VW_PLAN_REQUEST_DAY（依頼 × 対象日）: 1 依頼・1 日 1 行・形状なし
--    1 日に何回も撮る依頼（OCCURRENCE）・衛星で分担した依頼（PART_NO）の行を 1 つにまとめ、
--    「依頼が何件計画に入ったか」を数えられるようにする。要求外は 1 計画 1 行のまま。
--    PLAN_STATE は行の中でいちばん良いもの（要求外 > 採用 > 不明 > 不採用 > 見送り）。PLAN_COLOR はその色（VW_PLAN_HISTORY と同じ）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_PLAN_REQUEST_DAY AS
SELECT
    CAST(MIN(v.OBJECTID) AS NUMBER(38))                        AS OBJECTID,
    v.TARGET_DAY,
    MIN(v.TARGET_DATE)                                         AS TARGET_DATE,
    MIN(v.DAY_OFFSET)                                          AS DAY_OFFSET,
    MAX(v.REQ_ID)                                              AS REQ_ID,
    MAX(v.REQ_NAME)                                            AS REQ_NAME,
    MAX(v.MANAGEMENT_NO)                                       AS MANAGEMENT_NO,
    MAX(v.REQUESTER)                                           AS REQUESTER,
    MAX(v.REQUEST_GROUP)                                       AS REQUEST_GROUP,
    NVL(MAX(v.REQUEST_GROUP), '（グループなし）')              AS GROUP_LABEL,
    MAX(v.TOP_GROUP)                                           AS TOP_GROUP,
    DECODE(MIN(DECODE(v.PLAN_STATE, '要求外', 0, '採用', 1, '不明', 2, '不採用', 3, 4)),
           0, '要求外', 1, '採用', 2, '不明', 3, '不採用', '見送り') AS PLAN_STATE,
    DECODE(MIN(DECODE(v.PLAN_STATE, '要求外', 0, '採用', 1, '不明', 2, '不採用', 3, 4)),
           0, '#7c3aed', 1, '#16a34a', 2, '#2563eb', 3, '#dc2626', '#9ca3af') AS PLAN_COLOR,
    MAX(v.IN_PLAN)                                             AS IN_PLAN,
    CASE
        WHEN SUM(CASE WHEN v.CAPTURED = '撮像済み' THEN 1 ELSE 0 END) > 0 THEN '撮像済み'
        WHEN SUM(CASE WHEN v.RESULT IN ('採用', '要求外') THEN 1 ELSE 0 END) = 0 THEN NULL
        WHEN SUM(CASE WHEN v.RESULT IN ('採用', '要求外') AND NVL(v.CAPTURED, '未判定') <> '未撮像' THEN 1 ELSE 0 END) = 0
            THEN '未撮像'
        ELSE '未判定'
    END                                                        AS CAPTURED,
    COUNT(*)                                                   AS N_ROWS,
    SUM(v.IN_PLAN)                                             AS N_IN_PLAN,
    SUM(CASE WHEN v.CAPTURED = '撮像済み' THEN 1 ELSE 0 END)   AS N_CAPTURED,
    LISTAGG(DISTINCT TO_CHAR(v.SYSTEM), '、' ON OVERFLOW TRUNCATE '…' WITHOUT COUNT)
        WITHIN GROUP (ORDER BY TO_CHAR(v.SYSTEM))                     AS SYSTEMS,
    LISTAGG(DISTINCT TO_CHAR(v.SATELLITE), '、' ON OVERFLOW TRUNCATE '…' WITHOUT COUNT)
        WITHIN GROUP (ORDER BY TO_CHAR(v.SATELLITE))                  AS SATELLITES,
    MIN(v.PLANNED_AT)                                          AS PLANNED_AT,
    MAX(v.ADOPTION_REASON)                                     AS ADOPTION_REASON,
    MAX(v.REASON)                                              AS REASON,
    MAX(v.IMAGE_ID)                                            AS IMAGE_ID
FROM VW_PLAN_HISTORY v
GROUP BY
    v.TARGET_DAY,
    CASE WHEN v.RESULT = '要求外' OR v.REQ_ID IS NULL THEN 'OID:' || v.OBJECTID ELSE TO_CHAR(v.REQ_ID) END;


-- ---------------------------------------------------------------------------------------------
-- 3. VW_PLAN_SHOT（撮像）: 撮像の範囲 1 行 = 1 行・ポリゴン
--    年間撮像上限の数え方（core/request/quota.py の shot_state）での状態 QUOTA_STATE:
--      撮像済み（数える）・見込み（出力して結果待ち。残りから引く）・未撮像・不採用・履歴なし（数えない）。
--    SENSOR_KEY などは上限の照合用（英数字だけ・小文字。プラグインの plain() と同じ考え方）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_PLAN_SHOT AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
),
r AS (
    SELECT
        SHOT_ID,
        COUNT(*)                                                                         AS N_ROWS,
        SUM(CASE WHEN RESULT = '採用' THEN 1 ELSE 0 END)                                 AS N_TAKEN,
        SUM(CASE WHEN RESULT = '採用' AND CAPTURED = '撮像済み' THEN 1 ELSE 0 END)       AS N_CAPTURED,
        SUM(CASE WHEN RESULT = '採用' AND CAPTURED = '未撮像' THEN 1 ELSE 0 END)         AS N_MISSED,
        SUM(CASE WHEN RESULT = '採用' AND (CAPTURED = '未撮像' OR ADOPTION = '不採用') THEN 1 ELSE 0 END) AS N_GONE
    FROM TBL_REQUEST_HISTORY
    WHERE SHOT_ID IS NOT NULL
    GROUP BY SHOT_ID
)
SELECT
    s.OBJECTID,
    s.SHAPE,
    s.SHOT_ID,
    s.RUN_ID,
    s.TARGET_DAY,
    s.JST_DAY - 9 / 24                                         AS TARGET_DATE,
    s.JST_DAY - c.TODAY                                        AS DAY_OFFSET,
    s.SYSTEM,
    s.SATELLITE,
    s.SENSOR,
    s.SENSOR_MODE,
    NVL(s.SENSOR, s.SATELLITE) || '（' || NVL(s.SENSOR_MODE, 'モードなし') || '）' AS SENSOR_LABEL,
    s.PASS_TIME,
    s.ORBIT_DIR,
    s.LOOK_SIDE,
    s.OFF_NADIR,
    s.INCIDENCE,
    s.REQ_ID,
    s.REQ_COUNT,
    s.REQ_NAMES,
    s.CAPTURED,
    s.IMAGE_ID,
    GREATEST(NVL(s.SCENES, 0), 0)                              AS SCENES,
    LEAST(GREATEST(NVL(s.SCENES, 0), 0), GREATEST(NVL(s.UNCOUNTED_SCENES, 0), 0)) AS UNCOUNTED_SCENES,
    s.UNCOUNTED_REASON,
    CASE
        WHEN s.CAPTURED = '撮像済み'       THEN '撮像済み'
        WHEN s.CAPTURED = '未撮像'         THEN '未撮像'
        WHEN r.N_ROWS IS NULL              THEN '履歴なし'
        WHEN r.N_TAKEN = 0                 THEN '不採用'
        WHEN r.N_CAPTURED > 0              THEN '撮像済み'
        WHEN r.N_GONE = r.N_TAKEN          THEN CASE WHEN r.N_MISSED > 0 THEN '未撮像' ELSE '不採用' END
        ELSE '見込み'
    END                                                        AS QUOTA_STATE,
    LOWER(REGEXP_REPLACE(s.SENSOR, '[^[:alnum:]]', ''))        AS SENSOR_KEY,
    LOWER(REGEXP_REPLACE(s.SATELLITE, '[^[:alnum:]]', ''))     AS SATELLITE_KEY,
    LOWER(REGEXP_REPLACE(s.SENSOR_MODE, '[^[:alnum:]]', ''))   AS MODE_KEY
FROM (
    SELECT x.*, TO_DATE(SUBSTR(x.TARGET_DAY, 1, 10) DEFAULT NULL ON CONVERSION ERROR, 'YYYY-MM-DD') AS JST_DAY
    FROM TBL_REQUEST_SHOT x
) s
CROSS JOIN clock c
LEFT JOIN r ON r.SHOT_ID = s.SHOT_ID;


-- ---------------------------------------------------------------------------------------------
-- 4. VW_PLAN_QUOTA_USAGE（年間撮像上限の今年度）: 上限 1 行 = 1 行・形状なし
--    今日が入る年（YEAR_START_MONTH の 1 日から 1 年）の 消費・見込み・残り・ペース。
--    プラグインの「年間撮像上限」の画面（core/request/quota.py の usage_of・Usage）と同じ数え方:
--      消費 = 当初の消費枚数（COUNT_FROM がこの年に入るときだけ）+ 撮像済みの枚数 − 数えない枚数
--      見込み = 出力して結果がまだの撮像の枚数（− 数えない枚数）。残り = 上限 − 消費 − 見込み
--      ペース = 上限に対する（消費 + 見込み）の割合 ÷ 年の過ぎた割合（1/12 以上）。1.1 を超えたら超過
--    撮像は SENSOR（なければ衛星名）と SENSOR_MODE（上限の行が空なら全モード）で照合する。
--    QUOTA_COLOR（2026-12-03）: QUOTA_STATE の色（上限超過 赤・残りわずか 橙・ペース超過 黄・順調 緑・上限なし 灰）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_PLAN_QUOTA_USAGE AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
),
q AS (
    SELECT
        q.OBJECTID,
        q.SENSOR,
        q.SENSOR_MODE,
        q.ANNUAL_LIMIT,
        q.NOTE,
        NVL(q.INITIAL_USED, 0)                                       AS INITIAL_RAW,
        TRUNC(CAST(q.COUNT_FROM AS DATE) + 9 / 24)                   AS COUNT_FROM_DAY,
        CASE WHEN q.YEAR_START_MONTH BETWEEN 1 AND 12 THEN q.YEAR_START_MONTH ELSE 1 END AS START_MONTH,
        LOWER(REGEXP_REPLACE(q.SENSOR, '[^[:alnum:]]', ''))          AS SENSOR_KEY,
        LOWER(REGEXP_REPLACE(q.SENSOR_MODE, '[^[:alnum:]]', ''))     AS MODE_KEY,
        c.TODAY
    FROM TBL_IMAGING_QUOTA q
    CROSS JOIN clock c
    WHERE q.SENSOR IS NOT NULL
),
w AS (
    SELECT
        q.*,
        ADD_MONTHS(TRUNC(q.TODAY, 'YYYY'),
                   q.START_MONTH - 1 - CASE WHEN EXTRACT(MONTH FROM q.TODAY) >= q.START_MONTH THEN 0 ELSE 12 END)
                                                                     AS YEAR_FIRST
    FROM q
),
y AS (
    SELECT
        w.*,
        ADD_MONTHS(w.YEAR_FIRST, 12)                                 AS YEAR_END,
        CASE WHEN w.COUNT_FROM_DAY >= w.YEAR_FIRST AND w.COUNT_FROM_DAY < ADD_MONTHS(w.YEAR_FIRST, 12)
             THEN w.COUNT_FROM_DAY END                               AS COUNT_START
    FROM w
),
u AS (
    SELECT
        y.OBJECTID,
        SUM(CASE WHEN s.QUOTA_STATE = '撮像済み' THEN s.SCENES - s.UNCOUNTED_SCENES ELSE 0 END) AS USED,
        SUM(CASE WHEN s.QUOTA_STATE = '撮像済み' THEN s.UNCOUNTED_SCENES ELSE 0 END)            AS UNCOUNTED,
        SUM(CASE WHEN s.QUOTA_STATE = '見込み' THEN s.SCENES - s.UNCOUNTED_SCENES ELSE 0 END)   AS PENDING,
        COUNT(CASE WHEN s.QUOTA_STATE = '撮像済み' THEN 1 END)                                  AS N_USED_SHOTS,
        COUNT(CASE WHEN s.QUOTA_STATE = '見込み' THEN 1 END)                                    AS N_PENDING_SHOTS
    FROM y
    LEFT JOIN VW_PLAN_SHOT s
        ON y.SENSOR_KEY IN (s.SENSOR_KEY, s.SATELLITE_KEY)
       AND (y.MODE_KEY IS NULL OR y.MODE_KEY = s.MODE_KEY)
       AND s.TARGET_DATE >= y.YEAR_FIRST - 9 / 24
       AND s.TARGET_DATE <  y.YEAR_END - 9 / 24
       AND (y.COUNT_START IS NULL OR s.TARGET_DATE >= y.COUNT_START - 9 / 24)
    GROUP BY y.OBJECTID
),
n AS (
    SELECT
        y.OBJECTID,
        y.SENSOR,
        y.SENSOR_MODE,
        y.SENSOR || '（' || NVL(y.SENSOR_MODE, '全モード') || '）'    AS QUOTA_LABEL,
        y.ANNUAL_LIMIT,
        y.START_MONTH,
        y.NOTE,
        y.TODAY,
        y.YEAR_FIRST,
        y.YEAR_END,
        CASE WHEN y.COUNT_START IS NOT NULL THEN y.INITIAL_RAW ELSE 0 END AS INITIAL_USED,
        NVL(u.USED, 0)                                               AS USED_SCENES,
        NVL(u.UNCOUNTED, 0)                                          AS UNCOUNTED_SCENES,
        NVL(u.PENDING, 0)                                            AS PENDING_SCENES,
        NVL(u.N_USED_SHOTS, 0)                                       AS N_USED_SHOTS,
        NVL(u.N_PENDING_SHOTS, 0)                                    AS N_PENDING_SHOTS,
        LEAST(1, GREATEST(0, (y.TODAY - y.YEAR_FIRST + 1) / (y.YEAR_END - y.YEAR_FIRST))) AS ELAPSED
    FROM y
    LEFT JOIN u ON u.OBJECTID = y.OBJECTID
),
m AS (
    SELECT
        n.*,
        n.INITIAL_USED + n.USED_SCENES                               AS CONSUMED,
        n.ANNUAL_LIMIT - (n.INITIAL_USED + n.USED_SCENES) - n.PENDING_SCENES AS REMAINING,
        (n.INITIAL_USED + n.USED_SCENES + n.PENDING_SCENES) / NULLIF(n.ANNUAL_LIMIT, 0) AS USED_SHARE
    FROM n
)
SELECT
    m.OBJECTID,
    m.SENSOR,
    m.SENSOR_MODE,
    m.QUOTA_LABEL,
    m.ANNUAL_LIMIT,
    m.START_MONTH,
    m.YEAR_FIRST - 9 / 24                                            AS YEAR_START_DATE,
    m.YEAR_END - 1 - 9 / 24                                          AS YEAR_LAST_DATE,
    TO_CHAR(m.YEAR_FIRST, 'FMYYYY/MM/DD') || '〜' || TO_CHAR(m.YEAR_END - 1, 'FMYYYY/MM/DD') AS YEAR_TEXT,
    m.INITIAL_USED,
    m.USED_SCENES,
    m.UNCOUNTED_SCENES,
    m.PENDING_SCENES,
    m.N_USED_SHOTS,
    m.N_PENDING_SHOTS,
    m.CONSUMED,
    m.REMAINING,
    ROUND(100 * m.USED_SHARE, 1)                                     AS USED_PCT,
    ROUND(100 * m.ELAPSED, 1)                                        AS YEAR_PCT,
    ROUND(m.USED_SHARE / GREATEST(m.ELAPSED, 1 / 12), 2)             AS PACE,
    CASE
        WHEN m.ANNUAL_LIMIT IS NULL                                  THEN '上限なし'
        WHEN m.REMAINING < 0                                         THEN '上限超過'
        WHEN m.REMAINING <= m.ANNUAL_LIMIT * 0.1                     THEN '残りわずか'
        WHEN m.USED_SHARE / GREATEST(m.ELAPSED, 1 / 12) > 1.1        THEN 'ペース超過'
        ELSE '順調'
    END                                                              AS QUOTA_STATE,
    CASE
        WHEN m.ANNUAL_LIMIT IS NULL                                  THEN '#9ca3af'
        WHEN m.REMAINING < 0                                         THEN '#dc2626'
        WHEN m.REMAINING <= m.ANNUAL_LIMIT * 0.1                     THEN '#ea580c'
        WHEN m.USED_SHARE / GREATEST(m.ELAPSED, 1 / 12) > 1.1        THEN '#ca8a04'
        ELSE '#16a34a'
    END                                                              AS QUOTA_COLOR,
    CASE
        WHEN m.ANNUAL_LIMIT > 0 AND m.CONSUMED + m.PENDING_SCENES > 0
         AND m.YEAR_FIRST + CEIL(m.ANNUAL_LIMIT / ((m.CONSUMED + m.PENDING_SCENES)
                                 / GREATEST(1, m.TODAY - m.YEAR_FIRST + 1))) - 1 < m.YEAR_END
        THEN m.YEAR_FIRST + CEIL(m.ANNUAL_LIMIT / ((m.CONSUMED + m.PENDING_SCENES)
                                 / GREATEST(1, m.TODAY - m.YEAR_FIRST + 1))) - 1 - 9 / 24
    END                                                              AS RUNS_OUT_DATE,
    m.NOTE
FROM m;


-- ---------------------------------------------------------------------------------------------
-- 5. VW_PLAN_QUOTA_MONTH（年間撮像上限の月ごと）: 上限 × 今年度の 12 か月・形状なし
--    月ごとの消費と、累計（CUM_CONSUMED: 当初の消費枚数から始まる。先の月は空）と、
--    1 年を均等に使ったときの線（PACE_LINE）。系列グラフ（フィーチャごと）でそのまま描ける。
--    OBJECTID = 上限の OBJECTID × 100 + 月の番号（1〜12）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_PLAN_QUOTA_MONTH AS
WITH months AS (
    SELECT LEVEL AS MONTH_NO FROM DUAL CONNECT BY LEVEL <= 12
),
qm AS (
    SELECT
        q.OBJECTID                                                   AS QUOTA_OBJECTID,
        q.QUOTA_LABEL,
        q.SENSOR,
        q.SENSOR_MODE,
        q.ANNUAL_LIMIT,
        q.INITIAL_USED,
        k.MONTH_NO,
        q.YEAR_START_DATE + 9 / 24                                   AS YEAR_FIRST,
        ADD_MONTHS(q.YEAR_START_DATE + 9 / 24, k.MONTH_NO - 1)       AS MONTH_FIRST,
        ADD_MONTHS(q.YEAR_START_DATE + 9 / 24, k.MONTH_NO)           AS MONTH_END,
        TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24)  AS TODAY,
        LOWER(REGEXP_REPLACE(q.SENSOR, '[^[:alnum:]]', ''))          AS SENSOR_KEY,
        LOWER(REGEXP_REPLACE(q.SENSOR_MODE, '[^[:alnum:]]', ''))     AS MODE_KEY,
        TRUNC(CAST(t.COUNT_FROM AS DATE) + 9 / 24)                   AS COUNT_FROM_DAY
    FROM VW_PLAN_QUOTA_USAGE q
    JOIN TBL_IMAGING_QUOTA t ON t.OBJECTID = q.OBJECTID
    CROSS JOIN months k
),
u AS (
    SELECT
        qm.QUOTA_OBJECTID,
        qm.MONTH_NO,
        SUM(CASE WHEN s.QUOTA_STATE = '撮像済み' THEN s.SCENES - s.UNCOUNTED_SCENES ELSE 0 END) AS USED,
        SUM(CASE WHEN s.QUOTA_STATE = '見込み' THEN s.SCENES - s.UNCOUNTED_SCENES ELSE 0 END)   AS PENDING
    FROM qm
    LEFT JOIN VW_PLAN_SHOT s
        ON qm.SENSOR_KEY IN (s.SENSOR_KEY, s.SATELLITE_KEY)
       AND (qm.MODE_KEY IS NULL OR qm.MODE_KEY = s.MODE_KEY)
       AND s.TARGET_DATE >= qm.MONTH_FIRST - 9 / 24
       AND s.TARGET_DATE <  qm.MONTH_END - 9 / 24
       AND (qm.COUNT_FROM_DAY IS NULL
            OR qm.COUNT_FROM_DAY < qm.YEAR_FIRST
            OR qm.COUNT_FROM_DAY >= ADD_MONTHS(qm.YEAR_FIRST, 12)
            OR s.TARGET_DATE >= qm.COUNT_FROM_DAY - 9 / 24)
    GROUP BY qm.QUOTA_OBJECTID, qm.MONTH_NO
)
SELECT
    CAST(qm.QUOTA_OBJECTID * 100 + qm.MONTH_NO AS NUMBER(38))        AS OBJECTID,
    qm.QUOTA_OBJECTID,
    qm.QUOTA_LABEL,
    qm.SENSOR,
    qm.SENSOR_MODE,
    qm.ANNUAL_LIMIT,
    qm.MONTH_NO,
    qm.MONTH_FIRST - 9 / 24                                          AS MONTH_DATE,
    TO_CHAR(qm.MONTH_FIRST, 'YYYY-MM')                               AS MONTH_TEXT,
    NVL(u.USED, 0)                                                   AS USED_SCENES,
    NVL(u.PENDING, 0)                                                AS PENDING_SCENES,
    CASE WHEN qm.MONTH_FIRST <= qm.TODAY THEN
        qm.INITIAL_USED + SUM(NVL(u.USED, 0)) OVER (PARTITION BY qm.QUOTA_OBJECTID ORDER BY qm.MONTH_NO)
    END                                                              AS CUM_CONSUMED,
    CASE WHEN qm.MONTH_FIRST <= qm.TODAY THEN
        qm.INITIAL_USED + SUM(NVL(u.USED, 0) + NVL(u.PENDING, 0)) OVER (PARTITION BY qm.QUOTA_OBJECTID ORDER BY qm.MONTH_NO)
    END                                                              AS CUM_WITH_PENDING,
    ROUND(qm.ANNUAL_LIMIT * (qm.MONTH_END - qm.YEAR_FIRST) / (ADD_MONTHS(qm.YEAR_FIRST, 12) - qm.YEAR_FIRST)) AS PACE_LINE,
    CASE WHEN qm.MONTH_FIRST > qm.TODAY THEN 1 ELSE 0 END            AS IS_FUTURE
FROM qm
LEFT JOIN u ON u.QUOTA_OBJECTID = qm.QUOTA_OBJECTID AND u.MONTH_NO = qm.MONTH_NO;


-- ---------------------------------------------------------------------------------------------
-- 6. VW_PLAN_FIXED_POINT（定点の撮れ具合）: 有効な定点の依頼 1 件 = 1 行・ポリゴン（台帳の範囲）
--    台帳は計画立案の材料なので属性は足さず、出力履歴から「最後に撮れた日」と直近 30 日を数える。
--    EVERY_DAYS: 繰り返し（REPEAT）から見た撮る間隔の目安（毎日 1、間隔:3 は 3、曜日:月水金 は 7/3）。
--    LATE_TURNS: 最後に撮れてから、間隔で数えて何回分あいたか（前日に撮れた毎日の依頼は 0）。
--    GAP_COLOR（2026-12-03）: GAP_CLASS の色（間隔どおり 緑・1〜2 回分あき 黄・3 回分以上あき 赤・まだ撮れていない 紫）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_PLAN_FIXED_POINT AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY,
           CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE)                AS NOW_UTC
    FROM DUAL
),
h AS (
    SELECT v.REQ_ID, v.TARGET_DATE + 9 / 24 AS JST_DAY, v.PLAN_STATE, v.CAPTURED
    FROM VW_PLAN_HISTORY v
    WHERE v.REQ_ID IS NOT NULL AND v.RESULT <> '要求外'
),
x AS (
    SELECT
        h.REQ_ID,
        MAX(CASE WHEN h.CAPTURED = '撮像済み' THEN h.JST_DAY END)                         AS LAST_CAPTURED,
        MAX(CASE WHEN h.PLAN_STATE = '採用' THEN h.JST_DAY END)                           AS LAST_IN_PLAN,
        COUNT(DISTINCT CASE WHEN h.JST_DAY > c.TODAY - 30 AND h.JST_DAY <= c.TODAY
                             AND h.PLAN_STATE <> '見送り' THEN h.JST_DAY END)             AS HANDED_30,
        COUNT(DISTINCT CASE WHEN h.JST_DAY > c.TODAY - 30 AND h.JST_DAY <= c.TODAY
                             AND h.PLAN_STATE = '採用' THEN h.JST_DAY END)                AS IN_PLAN_30,
        COUNT(DISTINCT CASE WHEN h.JST_DAY > c.TODAY - 30 AND h.JST_DAY <= c.TODAY
                             AND h.PLAN_STATE = '不採用' THEN h.JST_DAY END)              AS DECLINED_30,
        COUNT(DISTINCT CASE WHEN h.JST_DAY > c.TODAY - 30 AND h.JST_DAY <= c.TODAY
                             AND h.PLAN_STATE = '見送り' THEN h.JST_DAY END)              AS HELD_30,
        COUNT(DISTINCT CASE WHEN h.JST_DAY > c.TODAY - 30 AND h.JST_DAY <= c.TODAY
                             AND h.CAPTURED = '撮像済み' THEN h.JST_DAY END)              AS CAPTURED_30
    FROM h
    CROSS JOIN clock c
    GROUP BY h.REQ_ID
),
r AS (
    SELECT
        q.*,
        CASE
            WHEN REGEXP_LIKE(q.REPEAT, '^\s*曜日\s*[:：]')
             AND LENGTH(REGEXP_REPLACE(REGEXP_REPLACE(q.REPEAT, '^\s*曜日\s*[:：]', ''), '[^月火水木金土日]', '')) > 0
                THEN ROUND(7 / LENGTH(REGEXP_REPLACE(REGEXP_REPLACE(q.REPEAT, '^\s*曜日\s*[:：]', ''),
                                                     '[^月火水木金土日]', '')), 2)
            WHEN REGEXP_LIKE(q.REPEAT, '^\s*間隔\s*[:：]\s*[0-9]+\s*$')
                THEN GREATEST(1, TO_NUMBER(REGEXP_SUBSTR(q.REPEAT, '[0-9]+')))
            ELSE 1
        END                                                                AS EVERY_DAYS,
        TRUNC(CAST(q.START_AT AS DATE) + 9 / 24)                           AS START_DAY
    FROM TBL_IMAGING_REQUEST q
    WHERE q.CATEGORY = '定点' AND NVL(q.STATUS, '有効') = '有効'
),
g AS (
    SELECT
        r.*,
        x.LAST_CAPTURED,
        x.LAST_IN_PLAN,
        x.HANDED_30, x.IN_PLAN_30, x.DECLINED_30, x.HELD_30, x.CAPTURED_30,
        c.TODAY,
        c.NOW_UTC,
        c.TODAY - NVL(x.LAST_CAPTURED, r.START_DAY)                        AS DAYS_SINCE
    FROM r
    CROSS JOIN clock c
    LEFT JOIN x ON x.REQ_ID = r.REQ_ID
),
team AS (
    -- チームの表: 1 チーム 1 行（TEAM_KEY は TEAM_ID。番号のまだない行は名前）
    SELECT NVL(UPPER(TRIM(TEAM_ID)), UPPER(TRIM(GROUP_NAME)))  AS TEAM_KEY,
           MAX(TRIM(GROUP_NAME))                               AS GROUP_NAME,
           MAX(UPPER(TRIM(PARENT_TEAM_ID)))                    AS PARENT_ID,
           MAX(UPPER(TRIM(PARENT_GROUP)))                      AS PARENT_NAME
    FROM TBL_REQUEST_GROUP
    WHERE GROUP_NAME IS NOT NULL
    GROUP BY NVL(UPPER(TRIM(TEAM_ID)), UPPER(TRIM(GROUP_NAME)))
),
team_name AS (
    -- 名前 → チーム（同じ名前のチームが 2 つあれば、番号の小さいほう）
    SELECT UPPER(GROUP_NAME) AS NAME_KEY, MIN(TEAM_KEY) AS TEAM_KEY FROM team GROUP BY UPPER(GROUP_NAME)
),
team_parent AS (
    -- チーム → 親チーム（ID で。ID のない行は名前で）
    SELECT t.TEAM_KEY, t.GROUP_NAME, COALESCE(p.TEAM_KEY, n.TEAM_KEY) AS PARENT_KEY
    FROM team t
    LEFT JOIN team p ON p.TEAM_KEY = t.PARENT_ID
    LEFT JOIN team_name n ON n.NAME_KEY = t.PARENT_NAME
),
grp AS (
    -- チーム → 親チームを 4 段までたどった、いちばん上のチーム TOP_GROUP
    SELECT g1.TEAM_KEY, g1.GROUP_NAME, COALESCE(g4.GROUP_NAME, g3.GROUP_NAME, g2.GROUP_NAME, g1.GROUP_NAME) AS TOP_GROUP
    FROM team_parent g1
    LEFT JOIN team_parent g2 ON g2.TEAM_KEY = g1.PARENT_KEY
    LEFT JOIN team_parent g3 ON g3.TEAM_KEY = g2.PARENT_KEY
    LEFT JOIN team_parent g4 ON g4.TEAM_KEY = g3.PARENT_KEY
)
SELECT
    g.OBJECTID,
    g.SHAPE,
    g.REQ_ID,
    g.REQ_NAME,
    g.MANAGEMENT_NO,
    NVL(gi.GROUP_NAME, g.REQUEST_GROUP)                                AS REQUEST_GROUP,
    NVL(NVL(gi.GROUP_NAME, g.REQUEST_GROUP), '（グループなし）')       AS GROUP_LABEL,
    COALESCE(gi.TOP_GROUP, gn.TOP_GROUP, TRIM(g.REQUEST_GROUP))        AS TOP_GROUP,
    g.REQUESTER,
    g.PRIORITY,
    g.KIND,
    g.REPEAT,
    g.START_AT,
    g.END_AT,
    CASE WHEN (g.START_AT IS NULL OR CAST(g.START_AT AS DATE) <= g.NOW_UTC)
          AND (g.END_AT IS NULL OR CAST(g.END_AT AS DATE) >= g.NOW_UTC) THEN 1 ELSE 0 END AS IN_PERIOD,
    g.EVERY_DAYS,
    g.LAST_CAPTURED - 9 / 24                                           AS LAST_CAPTURED_DATE,
    g.LAST_IN_PLAN - 9 / 24                                            AS LAST_IN_PLAN_DATE,
    g.DAYS_SINCE                                                       AS DAYS_SINCE_CAPTURED,
    CASE WHEN g.DAYS_SINCE IS NOT NULL
         THEN GREATEST(0, FLOOR(g.DAYS_SINCE / g.EVERY_DAYS) - 1) END  AS LATE_TURNS,
    CASE
        WHEN g.LAST_CAPTURED IS NULL                                   THEN 'まだ撮れていない'
        WHEN GREATEST(0, FLOOR(g.DAYS_SINCE / g.EVERY_DAYS) - 1) = 0  THEN '間隔どおり'
        WHEN GREATEST(0, FLOOR(g.DAYS_SINCE / g.EVERY_DAYS) - 1) <= 2 THEN '1〜2 回分あき'
        ELSE '3 回分以上あき'
    END                                                                AS GAP_CLASS,
    CASE
        WHEN g.LAST_CAPTURED IS NULL                                   THEN '#7c3aed'
        WHEN GREATEST(0, FLOOR(g.DAYS_SINCE / g.EVERY_DAYS) - 1) = 0  THEN '#16a34a'
        WHEN GREATEST(0, FLOOR(g.DAYS_SINCE / g.EVERY_DAYS) - 1) <= 2 THEN '#d97706'
        ELSE '#dc2626'
    END                                                                AS GAP_COLOR,
    NVL(g.HANDED_30, 0)                                                AS HANDED_30,
    NVL(g.IN_PLAN_30, 0)                                               AS IN_PLAN_30,
    NVL(g.DECLINED_30, 0)                                              AS DECLINED_30,
    NVL(g.HELD_30, 0)                                                  AS HELD_30,
    NVL(g.CAPTURED_30, 0)                                              AS CAPTURED_30
FROM g
LEFT JOIN grp gi ON gi.TEAM_KEY = UPPER(TRIM(g.TEAM_ID))
LEFT JOIN team_name tn ON tn.NAME_KEY = UPPER(TRIM(g.REQUEST_GROUP))
LEFT JOIN grp gn ON gn.TEAM_KEY = tn.TEAM_KEY;


-- ---------------------------------------------------------------------------------------------
-- 7. VW_OBS_RECORD（観測記録）: 削除していない観測記録 1 件 = 1 行・ポイント
--    分類のパス（船舶 > 貨物船 > コンテナ船）を大分類・2 段目・いちばん下に分け、
--    見た日（画像の撮像日時、なければ記録した日時。プラグインの「流れ」と同じ）と地名を付ける。
--    地名は観測記録の NAMED_AREA_OBJECTID（属性ルールで入れる）で TBL_NAMED_AREA を引く。
--    PLACE_STATE（地名の点検用）: 地名あり・地名なし（値が空: どの地名にも入らないか、ルールを入れる前の記録）・
--    地名が見つからない（値の OBJECTID の地名がない: 地名を入れ直した）・無効な地名（後から ACTIVE を 0 にした）。
--    色・透明度（2026-12-03）: PLACE_COLOR は記録の地名の色（プラグインの area_color と同じ: 地名の COLOR、なければ
--    地域のカテゴリー（TBL_AREA_CATEGORY）とその上位を順にたどって最初の色、なければ既定 #0ea5e9。地名のない記録は空）。
--    色は台帳に書いたまま（#RRGGBB・#RGB・#RRGGBBAA か色の名前。それ以外の書き方は無視）。
--    FADE_PCT は見た日の古さの透明度（1 か月以内 0・1〜3 か月前 30・3〜12 か月前 60・1 年以上前 80）。
--    不可（2026-11-19）: 雲などで見えなかった記録は UNSEEN_REASON に理由が入り PRESENT は空。PRESENT_LABEL は
--    「不可」、LOOKED は 0（見て在・消失を記録したものは 1）。TBL_OBSERVATION に UNSEEN_REASON を足してから作る。
--    衛星名（2026-11-20）: SATELLITE は画像を撮った衛星（画像カタログのセンサーの書き方。カタログ外の画像も）。
--    SATELLITE_LABEL は空なら「（衛星不明）」（足す前の記録。docs/arcgis-setup.md「前からある記録に衛星名を入れる」）。
--    数量（2026-11-24）: QUANTITY はその記録が表す見えた対象物の数。在の記録は TBL_OBSERVATION の QUANTITY（空は 1:
--    1 つずつの記録と、足す前の記録）、消失・不可の記録は 0。台数・隻数などは COUNT(*) でなく SUM(QUANTITY) で数える。
--    TBL_OBSERVATION に QUANTITY を足してから作る（docs/arcgis-setup.md「観測記録に数量の列を足す」）。
--    出どころ（2026-11-27）: SOURCE は AI の結果から取り込んだ記録の出どころ（AI検出・外部AI）、人の記録は空。
--    ほかの判読システムから取り込んだ記録は 外部判読（2026-12-03。AI_LAYER はそのシステム、AI_RESULT_ID はその記録の ID）。
--    SOURCE_LABEL は空なら「人」。AI_LAYER・AI_RESULT_ID でどの AI の結果（転記先・外部 AI の表の行）かが分かり、
--    AI_SCORE・AI_MODEL・AI_DETECTED_AT はその結果の確信度・モデル・検出日時、AI_CONTINUATION は継続の判定。
--    TBL_OBSERVATION に AI の列を足してから作る（docs/arcgis-setup.md「観測記録に AI の出どころの列を足す」）。
--    組織（2026-12-02）: 記録の組織（組織台帳 TBL_ORG_LINK の紐付け）。プラグインの記録のフォームの「組織」と同じ決め方
--    （core/organizations.py の resolve）で、見た日時（撮像日時、なければ記録した日時）に有効な紐付けのうち、
--    記録そのもの（例外）→ 対象物（OBJECT_ID）→ 既知の個体（MEMBER_ID）→ 分類（2026-12-03。種別 KIND の分類か、
--    いちばん近い上位の分類。TBL_TAXONOMY の PATH と CLASS_ID で引く）の最初に当たる段のもの。関係（所属・使用など）は問わない。
--    有効 = いつから（START_AT）が空かその後、いつまで（END_AT）が空かその日のうち。
--    ORG_NAME はその組織の名前（同じ段に 2 つ以上あれば名前の順に「、」でつなぐ）、ORG_ID はその最初の組織の ID。
--    ORG_LABEL は空なら「（組織なし）」。ROOT_ORG_LABEL はいちばん上の組織（PARENT_ID をたどった先。
--    「海軍 ▸ 艦隊 ▸ 護衛隊群」の「海軍」。上位が台帳にない組織は自分）。ORG_FROM はどこから（記録・対象物・個体・分類）。
--    台帳から消した組織は組織 ID のまま出る。TBL_ORGANIZATION・TBL_ORG_LINK と、TBL_OBSERVATION の MEMBER_ID・
--    TBL_TAXONOMY の CLASS_ID を作ってから作る（create_tables.py をもう一度実行。docs/arcgis-dashboards.md「組織の列を足す」）。
--    確認の状態（2026-12-05）: REVIEW_STATE は記録の確認の状態（作業中・確認待ち・差し戻し・確認済み。空は確認の流れを
--    入れる前の記録）。REVIEW_LABEL は空なら「確認済み」。SUBMITTED は作業中（担当が完了していない記録）なら 0、ほかは 1。
--    ダッシュボードの要素は既定で SUBMITTED = 1 に絞る（書き出しと同じ「確認待ち以降」。docs/arcgis-dashboards.md「確認の状態」）。
--    TBL_OBSERVATION に REVIEW_STATE を足してから作る（create_tables.py をもう一度実行）。
--    候補の種別（2026-12-10）: 「A か B」と判読した記録の候補（KIND_CANDIDATES の JSON）。KIND はその共通の上位。
--    CANDIDATES_TEXT は候補の名前（個体はその名前、分類はいちばん下の名前）を「・」でつないだもの、CANDIDATE_COUNT はその数
--    （候補のない記録は 0）。候補の分類は分類 ID（TBL_TAXONOMY の CLASS_ID）で今のパスを引く（名前を変えた分類も）。
--    CANDIDATE_STATE はプラグインの candidate_state（core/obs/candidates.py）と同じ: 種別がどれかの候補（かその下。個体の候補は
--    個体 ID か対象物の名前も合う）なら 決着、種別がまだ候補の上なら 未決着、どちらでもなければ 候補外。候補のない記録は空。
--    候補 1 つ = 1 行で数えるときは VW_OBS_CANDIDATE（16）。TBL_OBSERVATION に KIND_CANDIDATES を足してから作る。
--    消失・不在（2026-12-18）: ABSENCE は「いない」記録（PRESENT = 0）が 消失 か 不在 か。その対象物の記録を見た日時の順に
--    並べ（不可の記録はとばす）、すぐ前の記録が在なら 消失（いなくなった 1 回）、前がない・前もいないなら 不在（まだ来て
--    いない、または消失のあとも続けていない）。在・不可の記録は空。プラグインの flows.away_ids と同じ。保存した値から
--    毎回求めるので、あとから間に画像が登録されても記録を書き換えずに合う。消失の件数（いなくなった回数）は
--    ABSENCE = '消失' で数える（PRESENT_LABEL の 消失 は不在も含む「いない」記録すべて。前からの絞り込みのため変えない）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_OBS_RECORD AS
WITH clock AS (
    -- 今日と、1 か月前の同じ日（VW_OBS_THING の MONTH_AGO と同じ）
    SELECT
        d.TODAY,
        TRUNC(ADD_MONTHS(d.TODAY, -1), 'MM')
            + LEAST(EXTRACT(DAY FROM d.TODAY), EXTRACT(DAY FROM LAST_DAY(ADD_MONTHS(d.TODAY, -1)))) - 1 AS MONTH_AGO
    FROM (SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL) d
),
area_cat AS (
    -- 地域のカテゴリーごとの色: 自分の色、なければ上位のカテゴリーをたどって最初に色のあるもの（ID は大文字・小文字を区別しない）
    SELECT k.CAT_KEY, MIN(k.COLOR) KEEP (DENSE_RANK FIRST ORDER BY k.LVL) AS COLOR
    FROM (
        SELECT CONNECT_BY_ROOT UPPER(g.CATEGORY_ID) AS CAT_KEY, LEVEL AS LVL, TRIM(TO_CHAR(g.COLOR)) AS COLOR
        FROM TBL_AREA_CATEGORY g
        START WITH g.CATEGORY_ID IS NOT NULL
        CONNECT BY NOCYCLE UPPER(g.CATEGORY_ID) = UPPER(PRIOR g.PARENT_ID)
    ) k
    WHERE REGEXP_LIKE(k.COLOR, '^(#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})|[A-Za-z]{3,30})$')
    GROUP BY k.CAT_KEY
),
org_link AS (
    -- 記録と、その記録・対象物・既知の個体・分類の紐付けの組（段 1 = 記録そのもの、2 = 対象物、3 = 既知の個体、4 = 分類）。
    -- 紐付けの表（小さい）から記録を ID・種別（属性インデックスあり）で引く。SEEN_AT は下の o と同じ見た日時。
    -- CLASS_DEPTH: 分類のパスの長さ（同じ記録の分類の段では、長いほど記録の種別に近い。ほかの段は 0）
    SELECT x.OBJECTID AS REC_OID, 1 AS ORG_LEVEL, l.ORG_ID, l.START_AT, l.END_AT,
           CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE) AS SEEN_AT, 0 AS CLASS_DEPTH
    FROM TBL_ORG_LINK l
    JOIN TBL_OBSERVATION x ON x.OBS_ID = l.ITEM_ID
    WHERE l.ITEM_TYPE = 'observation' AND x.DELETED_AT IS NULL
    UNION ALL
    SELECT x.OBJECTID, 2, l.ORG_ID, l.START_AT, l.END_AT, CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE), 0
    FROM TBL_ORG_LINK l
    JOIN TBL_OBSERVATION x ON x.OBJECT_ID = l.ITEM_ID
    WHERE l.ITEM_TYPE = 'thing' AND x.DELETED_AT IS NULL
    UNION ALL
    SELECT x.OBJECTID, 3, l.ORG_ID, l.START_AT, l.END_AT, CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE), 0
    FROM TBL_ORG_LINK l
    JOIN TBL_OBSERVATION x ON x.MEMBER_ID = l.ITEM_ID
    WHERE l.ITEM_TYPE = 'member' AND x.DELETED_AT IS NULL
    UNION ALL
    -- 分類: 種別がその分類のもの
    SELECT x.OBJECTID, 4, l.ORG_ID, l.START_AT, l.END_AT, CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE), LENGTH(t.PATH)
    FROM TBL_ORG_LINK l
    JOIN TBL_TAXONOMY t ON t.CLASS_ID = l.ITEM_ID
    JOIN TBL_OBSERVATION x ON x.KIND = t.PATH
    WHERE l.ITEM_TYPE = 'class' AND x.DELETED_AT IS NULL
    UNION ALL
    -- 分類: 種別がその分類の下のもの（「航空機 > 哨戒機」なら「航空機 > 哨戒機 > P-1」。SUBSTR で % _ を文字どおりに比べる）
    SELECT x.OBJECTID, 4, l.ORG_ID, l.START_AT, l.END_AT, CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE), LENGTH(t.PATH)
    FROM TBL_ORG_LINK l
    JOIN TBL_TAXONOMY t ON t.CLASS_ID = l.ITEM_ID
    JOIN TBL_OBSERVATION x ON x.KIND LIKE t.PATH || ' > %' AND SUBSTR(x.KIND, 1, LENGTH(t.PATH) + 3) = t.PATH || ' > '
    WHERE l.ITEM_TYPE = 'class' AND x.DELETED_AT IS NULL
),
org_tree AS (
    -- 組織ごとのいちばん上の組織（組織 ID は大文字・小文字を区別しない。上位が空・自分・台帳にない組織が木の頂点。プラグインと同じ）
    SELECT UPPER(g.ORG_ID) AS ORG_KEY, CONNECT_BY_ROOT g.ORG_NAME AS ROOT_NAME
    FROM TBL_ORGANIZATION g
    START WITH g.PARENT_ID IS NULL
            OR UPPER(g.PARENT_ID) = UPPER(g.ORG_ID)
            OR UPPER(g.PARENT_ID) NOT IN (SELECT UPPER(p.ORG_ID) FROM TBL_ORGANIZATION p WHERE p.ORG_ID IS NOT NULL)
    CONNECT BY NOCYCLE UPPER(g.PARENT_ID) = UPPER(PRIOR g.ORG_ID) AND UPPER(g.PARENT_ID) <> UPPER(g.ORG_ID)
),
org_name AS (
    -- 組織 ID 1 つ = 1 行（同じ ID の行が 2 つあっても記録の行を増やさない）
    SELECT UPPER(g.ORG_ID) AS ORG_KEY, MIN(g.ORG_NAME) AS ORG_NAME, MIN(r.ROOT_NAME) AS ROOT_NAME
    FROM TBL_ORGANIZATION g
    LEFT JOIN org_tree r ON r.ORG_KEY = UPPER(g.ORG_ID)
    WHERE g.ORG_ID IS NOT NULL
    GROUP BY UPPER(g.ORG_ID)
),
rec_org AS (
    -- 記録 1 件 = 1 行: いちばん前の段（分類の段では記録の種別にいちばん近い分類）の組織
    SELECT
        h.REC_OID,
        MIN(h.ORG_LEVEL)                                                                     AS ORG_LEVEL,
        MIN(h.ORG_ID) KEEP (DENSE_RANK FIRST ORDER BY TO_CHAR(NVL(n.ORG_NAME, h.ORG_ID)), h.ORG_ID) AS ORG_ID,
        LISTAGG(DISTINCT TO_CHAR(NVL(n.ORG_NAME, h.ORG_ID)), '、' ON OVERFLOW TRUNCATE '…' WITHOUT COUNT)
            WITHIN GROUP (ORDER BY TO_CHAR(NVL(n.ORG_NAME, h.ORG_ID)))                       AS ORG_NAME,
        LISTAGG(DISTINCT TO_CHAR(COALESCE(n.ROOT_NAME, n.ORG_NAME, h.ORG_ID)), '、' ON OVERFLOW TRUNCATE '…' WITHOUT COUNT)
            WITHIN GROUP (ORDER BY TO_CHAR(COALESCE(n.ROOT_NAME, n.ORG_NAME, h.ORG_ID)))     AS ROOT_ORG_NAME
    FROM (
        -- 見た日時に有効な紐付け（いつから が空かその後、いつまで が空かその日のうち）と、記録ごとのいちばん前の段
        SELECT k.REC_OID, k.ORG_LEVEL, k.ORG_ID, k.ORG_LEVEL * 10000 - k.CLASS_DEPTH AS ORG_RANK,
               MIN(k.ORG_LEVEL * 10000 - k.CLASS_DEPTH) OVER (PARTITION BY k.REC_OID) AS FIRST_RANK
        FROM org_link k
        WHERE (k.START_AT IS NULL OR k.SEEN_AT >= k.START_AT) AND (k.END_AT IS NULL OR k.SEEN_AT < k.END_AT + 1)
    ) h
    LEFT JOIN org_name n ON n.ORG_KEY = UPPER(h.ORG_ID)
    WHERE h.ORG_RANK = h.FIRST_RANK
    GROUP BY h.REC_OID
),
cand_raw AS (
    -- 候補の種別（2026-12-10）: 記録の候補 1 つ = 1 行（JSON の配列 [{"kind", "classId", "member", "memberId"}…]）。
    -- 候補の JSON は長い文字の属性なので、NVARCHAR2 でも NCLOB でも読めるよう CLOB にする
    SELECT x.REC_OID, x.REC_KIND, x.REC_MEMBER_ID, x.REC_NAME, j.CAND_NO, TRIM(j.CAND_KIND) AS CAND_KIND,
           TRIM(j.CAND_CLASS_ID) AS CAND_CLASS_ID, TRIM(j.CAND_MEMBER) AS CAND_MEMBER, TRIM(j.CAND_MEMBER_ID) AS CAND_MEMBER_ID
    FROM (
        SELECT y.OBJECTID AS REC_OID,
               REGEXP_REPLACE(TRIM(TO_CHAR(y.KIND)), '\s*[>›＞]\s*', ' > ') AS REC_KIND,
               TRIM(TO_CHAR(y.MEMBER_ID)) AS REC_MEMBER_ID,
               UPPER(TRIM(TO_CHAR(y.OBJECT_NAME))) AS REC_NAME,
               TO_CLOB(y.KIND_CANDIDATES) AS CAND_TEXT
        FROM TBL_OBSERVATION y
        WHERE y.DELETED_AT IS NULL AND y.KIND_CANDIDATES IS NOT NULL
    ) x,
         JSON_TABLE(x.CAND_TEXT, '$[*]' COLUMNS (
             CAND_NO FOR ORDINALITY,
             CAND_KIND VARCHAR2(1000) PATH '$.kind',
             CAND_CLASS_ID VARCHAR2(64) PATH '$.classId',
             CAND_MEMBER VARCHAR2(255) PATH '$.member',
             CAND_MEMBER_ID VARCHAR2(64) PATH '$.memberId')) j
),
cand AS (
    -- 候補の分類は分類 ID の分類の今のパス（なければ書いてあるパス）。CAND_ANSWER: その候補が記録の種別の答えなら 1
    -- （種別がその分類かその下で、個体の候補は個体 ID か、なければ対象物の名前も合う）。CAND_OPEN: 種別がまだその候補の上なら 1
    SELECT k.REC_OID, k.CAND_NO, k.CAND_KIND, k.CAND_CLASS_ID, k.CAND_MEMBER, k.CAND_MEMBER_ID,
           CASE WHEN (k.REC_KIND = k.CAND_KIND OR SUBSTR(k.REC_KIND, 1, LENGTH(k.CAND_KIND) + 3) = k.CAND_KIND || ' > ')
                 AND (k.CAND_MEMBER IS NULL
                      OR (k.CAND_MEMBER_ID IS NOT NULL AND k.REC_MEMBER_ID IS NOT NULL AND k.CAND_MEMBER_ID = k.REC_MEMBER_ID)
                      OR ((k.CAND_MEMBER_ID IS NULL OR k.REC_MEMBER_ID IS NULL) AND UPPER(k.CAND_MEMBER) = k.REC_NAME))
                THEN 1 ELSE 0 END                                      AS CAND_ANSWER,
           CASE WHEN (k.CAND_MEMBER IS NOT NULL AND k.CAND_KIND = k.REC_KIND)
                  OR SUBSTR(k.CAND_KIND, 1, LENGTH(k.REC_KIND) + 3) = k.REC_KIND || ' > '
                THEN 1 ELSE 0 END                                      AS CAND_OPEN
    FROM (
        SELECT r.REC_OID, r.REC_KIND, r.REC_MEMBER_ID, r.REC_NAME, r.CAND_NO, r.CAND_CLASS_ID, r.CAND_MEMBER, r.CAND_MEMBER_ID,
               REGEXP_REPLACE(COALESCE(TRIM(TO_CHAR(t.PATH)), r.CAND_KIND), '\s*[>›＞]\s*', ' > ') AS CAND_KIND
        FROM cand_raw r
        LEFT JOIN (SELECT tx.CLASS_ID, MIN(TO_CHAR(tx.PATH)) AS PATH FROM TBL_TAXONOMY tx
                   WHERE tx.CLASS_ID IS NOT NULL GROUP BY tx.CLASS_ID) t ON t.CLASS_ID = r.CAND_CLASS_ID
    ) k
),
rec_cand AS (
    -- 記録 1 件 = 1 行: 候補の名前（「・」区切り、候補の順）と数、決着の状態の材料
    SELECT c.REC_OID,
           COUNT(*)                                                    AS CANDIDATE_COUNT,
           LISTAGG(NVL(c.CAND_MEMBER, TRIM(REGEXP_SUBSTR(c.CAND_KIND, '[^>]+$'))), '・' ON OVERFLOW TRUNCATE '…' WITHOUT COUNT)
               WITHIN GROUP (ORDER BY c.CAND_NO)                       AS CANDIDATES_TEXT,
           MAX(c.CAND_ANSWER)                                               AS SETTLED,
           MAX(c.CAND_OPEN)                                                 AS STILL_OPEN
    FROM cand c
    GROUP BY c.REC_OID
)
SELECT
    o.OBJECTID,
    o.SHAPE,
    o.OBS_ID,
    o.OBJECT_ID,
    o.OBJECT_NAME,
    o.KIND,
    NVL(TRIM(REGEXP_SUBSTR(o.KIND, '[^>]+', 1, 1)), '（分類なし）')    AS ROOT_KIND,
    TRIM(REGEXP_SUBSTR(o.KIND, '[^>]+', 1, 2))                         AS KIND_2,
    TRIM(REGEXP_SUBSTR(o.KIND, '[^>]+$'))                              AS LEAF_KIND,
    o.ACTIVITY,
    o.PRESENT,
    CASE
        WHEN o.UNSEEN_REASON IS NOT NULL THEN '不可'
        WHEN o.PRESENT = 1               THEN '在'
        WHEN o.PRESENT = 0               THEN '消失'
    END                                                                AS PRESENT_LABEL,
    CASE
        WHEN o.UNSEEN_REASON IS NOT NULL OR NVL(o.PRESENT, 1) <> 0 THEN NULL
        WHEN o.PREV_PRESENT = 1                                      THEN '消失'
        ELSE '不在'
    END                                                                AS ABSENCE,
    o.UNSEEN_REASON,
    CASE WHEN o.UNSEEN_REASON IS NULL THEN 1 ELSE 0 END               AS LOOKED,
    CASE WHEN o.UNSEEN_REASON IS NULL AND NVL(o.PRESENT, 1) <> 0
         THEN NVL(o.QUANTITY, 1) ELSE 0 END                            AS QUANTITY,
    o.CONFIDENCE,
    o.NOTE,
    o.LENGTH_M,
    o.WIDTH_M,
    o.HEADING,
    o.IMAGE_ID,
    o.IMAGE_NAME,
    o.IMAGE_TIME,
    o.SATELLITE,
    NVL(TO_CHAR(o.SATELLITE), '（衛星不明）')                          AS SATELLITE_LABEL,
    o.SOURCE,
    NVL(TO_CHAR(o.SOURCE), '人')                                       AS SOURCE_LABEL,
    o.AI_LAYER,
    o.AI_RESULT_ID,
    o.AI_SCORE,
    o.AI_MODEL,
    o.AI_DETECTED_AT,
    o.AI_CONTINUATION,
    o.REVIEW_STATE,
    NVL(TO_CHAR(o.REVIEW_STATE), '確認済み')                           AS REVIEW_LABEL,
    CASE WHEN o.REVIEW_STATE = '作業中' THEN 0 ELSE 1 END              AS SUBMITTED,
    o.SEEN_AT,
    o.JST_DAY - 9 / 24                                                 AS SEEN_DATE,
    TO_CHAR(o.JST_DAY, 'YYYY-MM')                                      AS SEEN_MONTH,
    c.TODAY - o.JST_DAY                                                AS DAYS_AGO,
    o.OBSERVER,
    o.CREATED_USER,
    o.CREATED_AT,
    o.UPDATED_AT,
    o.NAMED_AREA_OBJECTID,
    a.NAME                                                             AS PLACE_NAME,
    a.KIND                                                             AS PLACE_KIND,
    a.NAMED_AREA_ID,
    NVL(a.NAME, '（地名なし）')                                        AS PLACE_LABEL,
    CASE
        WHEN o.NAMED_AREA_OBJECTID IS NULL THEN '地名なし'
        WHEN a.OBJECTID IS NULL            THEN '地名が見つからない'
        WHEN a.ACTIVE = 0                  THEN '無効な地名'
        ELSE '地名あり'
    END                                                                AS PLACE_STATE,
    CASE WHEN a.OBJECTID IS NOT NULL THEN COALESCE(
        CASE WHEN REGEXP_LIKE(TRIM(TO_CHAR(a.COLOR)), '^(#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})|[A-Za-z]{3,30})$')
             THEN TRIM(TO_CHAR(a.COLOR)) END,
        ac.COLOR, '#0ea5e9') END                                       AS PLACE_COLOR,
    CASE
        WHEN o.JST_DAY >= c.MONTH_AGO                 THEN 0
        WHEN o.JST_DAY >= ADD_MONTHS(c.TODAY, -3)     THEN 30
        WHEN o.JST_DAY >= ADD_MONTHS(c.TODAY, -12)    THEN 60
        ELSE 80
    END                                                                AS FADE_PCT,
    og.ORG_ID,
    og.ORG_NAME,
    NVL(og.ORG_NAME, '（組織なし）')                                   AS ORG_LABEL,
    NVL(og.ROOT_ORG_NAME, '（組織なし）')                              AS ROOT_ORG_LABEL,
    CASE og.ORG_LEVEL WHEN 1 THEN '記録' WHEN 2 THEN '対象物' WHEN 3 THEN '個体' WHEN 4 THEN '分類' END AS ORG_FROM,
    rc.CANDIDATES_TEXT,
    NVL(rc.CANDIDATE_COUNT, 0)                                         AS CANDIDATE_COUNT,
    CASE
        WHEN rc.REC_OID IS NULL  THEN NULL
        WHEN rc.SETTLED = 1      THEN '決着'
        WHEN rc.STILL_OPEN = 1   THEN '未決着'
        ELSE '候補外'
    END                                                                AS CANDIDATE_STATE
FROM (
    SELECT x.*,
           CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE)                    AS SEEN_AT,
           TRUNC(CAST(NVL(x.IMAGE_TIME, x.CREATED_AT) AS DATE) + 9 / 24)    AS JST_DAY,
           -- すぐ前の見た記録の在・いない（不可の記録はとばす。ABSENCE）
           LAG(CASE WHEN x.UNSEEN_REASON IS NULL THEN x.PRESENT END IGNORE NULLS) OVER (
               PARTITION BY x.OBJECT_ID ORDER BY NVL(x.IMAGE_TIME, x.CREATED_AT), x.CREATED_AT, x.OBJECTID) AS PREV_PRESENT
    FROM TBL_OBSERVATION x
    WHERE x.DELETED_AT IS NULL
) o
CROSS JOIN clock c
LEFT JOIN TBL_NAMED_AREA a ON a.OBJECTID = o.NAMED_AREA_OBJECTID
LEFT JOIN area_cat ac ON ac.CAT_KEY = UPPER(a.CATEGORY_ID)
LEFT JOIN rec_org og ON og.REC_OID = o.OBJECTID
LEFT JOIN rec_cand rc ON rc.REC_OID = o.OBJECTID;


-- ---------------------------------------------------------------------------------------------
-- 8. VW_OBS_THING（対象物の台帳）: 対象物（OBJECT_ID）1 つ = 1 行・ポイント（最後の記録の位置）
--    観測記録ドックに対象物の一覧はない（一覧は開いている画像の記録だけ）ので、対象物全体を最後にいつ・どこで
--    見たかで並べる。見た日時は画像の撮像日時、なければ記録した日時（core/obs/flows.py の time_key）。
--    最後の記録 = 見た日時の新しい順（同じなら記録した日時・OBJECTID）。名前・分類は最後に書かれたもの
--    （プラグインは同じ系統でより細かい分類があればそれを使う。ここは最後に書かれたものだけ）。
--    IN_LAST_MONTH: 直近 1 か月（今日の 1 か月前の同じ日から）に見ていれば 1。
--    LAST_NAMED_AREA_OBJECTID: 最後の記録の地名（地名の台帳 VW_NAMED_AREA_THING・VW_NAMED_AREA_STATUS が使う）。
--    不可の記録（雲など、LOOKED = 0）は「最後の記録」にしない（見て記録した最後のもの。プラグインの流れの「最新」と同じ）。
--    LAST_UNSEEN_AT・LAST_UNSEEN_REASON: それより後に見えなかった画像があれば、その最後の日時と理由（なければ空）。
--    UNSEEN_COUNT: 不可の記録の数。
--    LAST_QUANTITY（2026-11-24）: 最後の記録の数量（まとめて記録した対象物の数。1 つずつの記録は 1、最後が消失なら 0）。
--    MAX_QUANTITY: これまでの記録でいちばん多かった数量。
--    LAST_ORG_*（2026-12-02）: 最後の記録の組織（その画像の撮像日時の時点。VW_OBS_RECORD の ORG_* と同じ決め方）。
--    群を移った艦は、最後に見たときの群になる。
--    色・透明度（2026-12-03）: FADE_PCT は最後の記録の古さの透明度（VW_OBS_RECORD の FADE_PCT。AGE_CLASS と同じ区切り）、
--    AGE_COLOR は AGE_CLASS の色（1 か月以内 緑・1〜3 か月前 黄・3〜12 か月前 橙・1 年以上前 茶）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_OBS_THING AS
WITH clock AS (
    SELECT
        d.TODAY,
        TRUNC(ADD_MONTHS(d.TODAY, -1), 'MM')
            + LEAST(EXTRACT(DAY FROM d.TODAY), EXTRACT(DAY FROM LAST_DAY(ADD_MONTHS(d.TODAY, -1)))) - 1 AS MONTH_AGO
    FROM (SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL) d
),
r AS (
    SELECT
        v.OBJECTID,
        v.SHAPE,
        v.OBJECT_ID,
        v.SEEN_AT,
        v.SEEN_DATE,
        v.ACTIVITY,
        v.PRESENT,
        v.PRESENT_LABEL,
        v.QUANTITY,
        v.PLACE_NAME,
        v.PLACE_LABEL,
        v.NAMED_AREA_OBJECTID,
        v.NAMED_AREA_ID,
        v.IMAGE_ID,
        v.IMAGE_NAME,
        v.OBSERVER,
        v.FADE_PCT,
        v.ORG_ID,
        v.ORG_NAME,
        v.ORG_LABEL,
        v.ROOT_ORG_LABEL,
        ROW_NUMBER() OVER (PARTITION BY v.OBJECT_ID
                           ORDER BY v.LOOKED DESC, v.SEEN_AT DESC, v.CREATED_AT DESC, v.OBJECTID DESC) AS RN,
        MAX(v.QUANTITY) OVER (PARTITION BY v.OBJECT_ID)                                       AS MAX_QUANTITY,
        MAX(CASE WHEN v.LOOKED = 0 THEN v.SEEN_AT END) OVER (PARTITION BY v.OBJECT_ID)         AS UNSEEN_AT,
        FIRST_VALUE(CASE WHEN v.LOOKED = 0 THEN v.UNSEEN_REASON END IGNORE NULLS) OVER (
            PARTITION BY v.OBJECT_ID ORDER BY v.SEEN_AT DESC, v.CREATED_AT DESC, v.OBJECTID DESC
            ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)                         AS UNSEEN_REASON,
        SUM(1 - v.LOOKED) OVER (PARTITION BY v.OBJECT_ID)                                     AS UNSEEN_COUNT,
        FIRST_VALUE(v.OBJECT_NAME IGNORE NULLS) OVER (
            PARTITION BY v.OBJECT_ID ORDER BY v.SEEN_AT DESC, v.CREATED_AT DESC, v.OBJECTID DESC
            ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)                         AS LAST_NAME,
        FIRST_VALUE(v.KIND IGNORE NULLS) OVER (
            PARTITION BY v.OBJECT_ID ORDER BY v.SEEN_AT DESC, v.CREATED_AT DESC, v.OBJECTID DESC
            ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)                         AS LAST_KIND,
        MIN(v.SEEN_AT) OVER (PARTITION BY v.OBJECT_ID)                                        AS FIRST_SEEN_AT,
        COUNT(*) OVER (PARTITION BY v.OBJECT_ID)                                              AS RECORD_COUNT,
        SUM(CASE WHEN v.PRESENT = 1 THEN 1 ELSE 0 END) OVER (PARTITION BY v.OBJECT_ID)        AS SEEN_COUNT,
        COUNT(DISTINCT v.IMAGE_ID) OVER (PARTITION BY v.OBJECT_ID)                            AS IMAGE_COUNT
    FROM VW_OBS_RECORD v
    WHERE v.OBJECT_ID IS NOT NULL
)
SELECT
    r.OBJECTID,
    r.SHAPE,
    r.OBJECT_ID,
    NVL(r.LAST_NAME, r.OBJECT_ID)                                      AS THING_NAME,
    r.LAST_KIND                                                        AS KIND,
    NVL(TRIM(REGEXP_SUBSTR(r.LAST_KIND, '[^>]+', 1, 1)), '（分類なし）') AS ROOT_KIND,
    TRIM(REGEXP_SUBSTR(r.LAST_KIND, '[^>]+$'))                         AS LEAF_KIND,
    r.ACTIVITY                                                         AS LAST_ACTIVITY,
    r.PRESENT                                                          AS LAST_PRESENT,
    r.PRESENT_LABEL                                                    AS LAST_PRESENT_LABEL,
    r.QUANTITY                                                         AS LAST_QUANTITY,
    r.MAX_QUANTITY,
    r.SEEN_AT                                                          AS LAST_SEEN_AT,
    r.SEEN_DATE                                                        AS LAST_SEEN_DATE,
    r.FIRST_SEEN_AT,
    TRUNC(r.FIRST_SEEN_AT + 9 / 24) - 9 / 24                           AS FIRST_SEEN_DATE,
    r.RECORD_COUNT,
    r.SEEN_COUNT,
    r.IMAGE_COUNT,
    r.PLACE_NAME                                                       AS LAST_PLACE_NAME,
    r.PLACE_LABEL                                                      AS LAST_PLACE_LABEL,
    r.NAMED_AREA_OBJECTID                                              AS LAST_NAMED_AREA_OBJECTID,
    r.NAMED_AREA_ID                                                    AS LAST_NAMED_AREA_ID,
    r.IMAGE_ID                                                         AS LAST_IMAGE_ID,
    r.IMAGE_NAME                                                       AS LAST_IMAGE_NAME,
    r.OBSERVER                                                         AS LAST_OBSERVER,
    r.ORG_ID                                                           AS LAST_ORG_ID,
    r.ORG_NAME                                                         AS LAST_ORG_NAME,
    r.ORG_LABEL                                                        AS LAST_ORG_LABEL,
    r.ROOT_ORG_LABEL                                                   AS LAST_ROOT_ORG_LABEL,
    CASE WHEN r.UNSEEN_AT > r.SEEN_AT THEN r.UNSEEN_AT END             AS LAST_UNSEEN_AT,
    CASE WHEN r.UNSEEN_AT > r.SEEN_AT THEN r.UNSEEN_REASON END         AS LAST_UNSEEN_REASON,
    r.UNSEEN_COUNT,
    c.TODAY - (r.SEEN_DATE + 9 / 24)                                   AS DAYS_SINCE_SEEN,
    CASE WHEN r.SEEN_DATE + 9 / 24 >= c.MONTH_AGO THEN 1 ELSE 0 END    AS IN_LAST_MONTH,
    CASE
        WHEN r.SEEN_DATE + 9 / 24 >= c.MONTH_AGO                 THEN '1 か月以内'
        WHEN r.SEEN_DATE + 9 / 24 >= ADD_MONTHS(c.TODAY, -3)     THEN '1〜3 か月前'
        WHEN r.SEEN_DATE + 9 / 24 >= ADD_MONTHS(c.TODAY, -12)    THEN '3〜12 か月前'
        ELSE '1 年以上前'
    END                                                                AS AGE_CLASS,
    DECODE(r.FADE_PCT, 0, '#16a34a', 30, '#ca8a04', 60, '#ea580c', '#8d6e63') AS AGE_COLOR,
    r.FADE_PCT
FROM r
CROSS JOIN clock c
WHERE r.RN = 1;


-- ---------------------------------------------------------------------------------------------
-- 9. VW_OBS_IMAGE_WORK（判読の進み具合）: 分担 1 行 = 1 行・形状なし
--    分担（だれがどの画像を担当したか）に、その画像の記録・不可範囲の件数と、担当者が書いた記録の
--    件数（作成者 CREATED_USER か記録者 OBSERVER が担当者と同じ名前。大文字・小文字は区別しない）を付ける。
--    DONE_EMPTY: 完了なのに記録も不可範囲も 0 件（何もなかったのか、付け忘れかの確認用）。
--    UNSEEN_AREAS は不可範囲（雲など。TBL_OBSERVATION_AREA の UNSEEN_REASON あり）の件数。確認範囲は 2026-12-05 に
--    廃止（担当の完了 = 画像全体を見た）。UNSEEN_REASON のない行（AI の誤検出、前からある確認範囲）は数えない。
--    SATELLITE: その画像の記録・不可範囲に書かれた衛星名（どれにもなければ空）。衛星ごとの不可範囲の
--    割合（UNSEEN_AREAS を SATELLITE で集計）などに使う。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_OBS_IMAGE_WORK AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY,
           CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE)                AS NOW_UTC
    FROM DUAL
),
img AS (
    SELECT IMAGE_ID, COUNT(*) AS N, MAX(CREATED_AT) AS LAST_AT, MAX(TO_CHAR(SATELLITE)) AS SATELLITE
    FROM VW_OBS_RECORD
    WHERE IMAGE_ID IS NOT NULL
    GROUP BY IMAGE_ID
),
area AS (
    SELECT IMAGE_ID,
           COUNT(*)                AS UNSEEN_N,
           MAX(TO_CHAR(SATELLITE)) AS SATELLITE
    FROM TBL_OBSERVATION_AREA
    WHERE DELETED_AT IS NULL AND IMAGE_ID IS NOT NULL AND UNSEEN_REASON IS NOT NULL
    GROUP BY IMAGE_ID
),
mine AS (
    SELECT a.OBJECTID, COUNT(v.OBJECTID) AS N
    FROM TBL_ASSIGNMENT a
    JOIN VW_OBS_RECORD v
      ON v.IMAGE_ID = a.IMAGE_ID
     AND (UPPER(v.CREATED_USER) = UPPER(a.ASSIGNEE) OR UPPER(v.OBSERVER) = UPPER(a.ASSIGNEE))
    GROUP BY a.OBJECTID
)
SELECT
    a.OBJECTID,
    a.IMAGE_ID,
    a.IMAGE_NAME,
    a.IMAGE_TIME,
    TRUNC(CAST(a.IMAGE_TIME AS DATE) + 9 / 24) - 9 / 24                AS IMAGE_DATE,
    a.ASSIGNEE,
    NVL(a.STATUS, '作業中')                                            AS STATUS,
    a.NOTE,
    a.TAKEN_AT,
    a.DONE_AT,
    TRUNC(CAST(a.TAKEN_AT AS DATE) + 9 / 24) - 9 / 24                  AS TAKEN_DATE,
    TRUNC(CAST(a.DONE_AT AS DATE) + 9 / 24) - 9 / 24                   AS DONE_DATE,
    ROUND((NVL(CAST(a.DONE_AT AS DATE), c.NOW_UTC) - CAST(a.TAKEN_AT AS DATE)) * 24, 1) AS HOURS,
    c.TODAY - TRUNC(CAST(a.TAKEN_AT AS DATE) + 9 / 24)                 AS DAYS_SINCE_TAKEN,
    NVL(mine.N, 0)                                                     AS MY_RECORDS,
    NVL(img.N, 0)                                                      AS IMAGE_RECORDS,
    NVL(area.UNSEEN_N, 0)                                              AS UNSEEN_AREAS,
    NVL(img.SATELLITE, area.SATELLITE)                                 AS SATELLITE,
    img.LAST_AT                                                        AS LAST_RECORD_AT,
    CASE WHEN a.STATUS = '完了' AND NVL(img.N, 0) = 0 AND NVL(area.UNSEEN_N, 0) = 0 THEN 1 ELSE 0 END AS DONE_EMPTY
FROM TBL_ASSIGNMENT a
CROSS JOIN clock c
LEFT JOIN img  ON img.IMAGE_ID = a.IMAGE_ID
LEFT JOIN area ON area.IMAGE_ID = a.IMAGE_ID
LEFT JOIN mine ON mine.OBJECTID = a.OBJECTID;


-- ---------------------------------------------------------------------------------------------
-- 10. VW_ALERT_LOG（通報記録）: 通報記録 1 行 = 1 行・形状なし
--     通報した記録（OBS_ID）の地名・対象物・分類を付ける。記録を後で消したものは地名なし。
--     1 つの記録は通報記録に 1 回だけ入る（プラグインは通報済みの記録を選び直さない）ので、
--     件数 = 通報した記録の数。BATCH_ID は 1 回の送信（まとめて送った記録は同じ）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_ALERT_LOG AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
)
SELECT
    l.OBJECTID,
    l.OBS_ID,
    l.REPORT_NAME,
    l.TEXT                                                             AS REPORT_TEXT,
    l.REPORTED_AT,
    TRUNC(CAST(l.REPORTED_AT AS DATE) + 9 / 24) - 9 / 24               AS REPORTED_DATE,
    c.TODAY - TRUNC(CAST(l.REPORTED_AT AS DATE) + 9 / 24)              AS DAYS_AGO,
    l.REPORTED_BY,
    l.BATCH_ID,
    l.MANUAL,
    CASE WHEN l.MANUAL = 1 THEN '手動' ELSE '条件' END                 AS MANUAL_LABEL,
    v.OBJECT_ID,
    v.OBJECT_NAME,
    v.ROOT_KIND,
    v.LEAF_KIND,
    v.ACTIVITY,
    v.CONFIDENCE,
    v.SEEN_AT,
    v.IMAGE_NAME,
    v.NAMED_AREA_OBJECTID,
    v.NAMED_AREA_ID,
    v.PLACE_NAME,
    v.PLACE_KIND,
    NVL(v.PLACE_LABEL, '（記録なし）')                                 AS PLACE_LABEL
FROM TBL_ALERT_LOG l
CROSS JOIN clock c
LEFT JOIN VW_OBS_RECORD v ON v.OBS_ID = l.OBS_ID;


-- ---------------------------------------------------------------------------------------------
-- 11. VW_NAMED_AREA_WEEK（地名 × 週）: 地名 1 つ・7 日 1 区間 = 1 行（直近 26 区間）・形状なし
--     区間は今日で終わる 7 日ずつ（WEEKS_AGO 0 = 今日までの 7 日、1 = その前の 7 日 …）。暦の週にしないのは、
--     月曜の朝に「今週」が少なく見えないようにするため。
--     数えるのは「消失」以外の記録（RECORDS）と、その中の対象物の数（THINGS）。記録は 1 つの地名
--     （含むうちいちばん小さいもの）にだけ数える: 湾の中の港の記録は港に数え、湾には足さない。
--     平常との差はプラグインの「活動の推移」（core/dashboard.py の trends）と同じ決め方:
--       NORMAL = 前の 8 区間の平均、ばらつき = 標準偏差（平均の平方根・1 より小さければそちら）、
--       SCORE = (RECORDS - NORMAL) / ばらつき、急に増えた = SCORE が 2 以上・3 件以上・平常より多い。
--     急に減った（SCORE が -2 以下・平常が 3 件以上）はダッシュボード用に足したもの（プラグインにはない）。
--     UPPER_LINE: これを超えると「急に増えた」になる目安（NORMAL + 2 × ばらつき。系列グラフの線用）。
--     USUAL_RECORDS・SURGE_RECORDS: RECORDS を「急に増えた」区間とそれ以外に分けたもの（積み上げると、
--     急に増えた区間の棒だけ別の色になる）。
--     OBJECTID = 地名の OBJECTID × 100 + WEEKS_AGO。
--     QUANTITY_TOTAL（2026-11-24）: その区間に見えた対象物の数量の合計（まとめて記録した対象物は数量、1 つずつの記録は 1。
--     同じ対象物を区間内に何度か見たときは、いちばん多かった数量）。急に増えた・減ったの判定は今まで通り RECORDS で決める。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_NAMED_AREA_WEEK AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
),
weeks AS (
    SELECT LEVEL - 1 AS WEEKS_AGO FROM DUAL CONNECT BY LEVEL <= 26 + 8
),
one AS (
    SELECT
        v.NAMED_AREA_OBJECTID,
        FLOOR(v.DAYS_AGO / 7)                                          AS WEEKS_AGO,
        v.OBJECT_ID,
        COUNT(*)                                                       AS RECORDS,
        MAX(v.QUANTITY)                                                AS MOST
    FROM VW_OBS_RECORD v
    WHERE v.NAMED_AREA_OBJECTID IS NOT NULL
      AND NVL(v.PRESENT, 1) <> 0
      AND v.LOOKED = 1
      AND v.DAYS_AGO BETWEEN 0 AND (26 + 8) * 7 - 1
    GROUP BY v.NAMED_AREA_OBJECTID, FLOOR(v.DAYS_AGO / 7), v.OBJECT_ID
),
n AS (
    SELECT
        one.NAMED_AREA_OBJECTID,
        one.WEEKS_AGO,
        SUM(one.RECORDS)                                               AS RECORDS,
        COUNT(one.OBJECT_ID)                                           AS THINGS,
        SUM(one.MOST)                                                  AS QUANTITY_TOTAL
    FROM one
    GROUP BY one.NAMED_AREA_OBJECTID, one.WEEKS_AGO
),
g AS (
    SELECT
        a.OBJECTID                                                     AS AREA_OBJECTID,
        a.NAMED_AREA_ID,
        a.NAME,
        a.KIND,
        a.ACTIVE,
        w.WEEKS_AGO,
        c.TODAY - 7 * w.WEEKS_AGO                                      AS LAST_DAY,
        NVL(n.RECORDS, 0)                                              AS RECORDS,
        NVL(n.THINGS, 0)                                               AS THINGS,
        NVL(n.QUANTITY_TOTAL, 0)                                       AS QUANTITY_TOTAL,
        AVG(NVL(n.RECORDS, 0)) OVER (
            PARTITION BY a.OBJECTID ORDER BY w.WEEKS_AGO DESC ROWS BETWEEN 8 PRECEDING AND 1 PRECEDING) AS NORMAL,
        VARIANCE(NVL(n.RECORDS, 0)) OVER (
            PARTITION BY a.OBJECTID ORDER BY w.WEEKS_AGO DESC ROWS BETWEEN 8 PRECEDING AND 1 PRECEDING) AS VAR
    FROM TBL_NAMED_AREA a
    CROSS JOIN weeks w
    CROSS JOIN clock c
    LEFT JOIN n ON n.NAMED_AREA_OBJECTID = a.OBJECTID AND n.WEEKS_AGO = w.WEEKS_AGO
),
s AS (
    SELECT
        g.AREA_OBJECTID,
        g.NAMED_AREA_ID,
        g.NAME,
        g.KIND,
        g.ACTIVE,
        g.WEEKS_AGO,
        g.LAST_DAY,
        g.RECORDS,
        g.THINGS,
        g.QUANTITY_TOTAL,
        g.NORMAL,
        SQRT(GREATEST(NVL(g.VAR, 0), g.NORMAL, 1))                     AS SPREAD
    FROM g
    WHERE g.WEEKS_AGO < 26
),
t AS (
    SELECT
        s.*,
        (s.RECORDS - s.NORMAL) / s.SPREAD                              AS SCORE,
        CASE WHEN s.RECORDS >= 3 AND s.RECORDS > s.NORMAL
                  AND (s.RECORDS - s.NORMAL) / s.SPREAD >= 2 THEN 1 ELSE 0 END AS IS_SURGE
    FROM s
)
SELECT
    CAST(t.AREA_OBJECTID * 100 + t.WEEKS_AGO AS NUMBER(38))            AS OBJECTID,
    t.AREA_OBJECTID                                                    AS NAMED_AREA_OBJECTID,
    t.NAMED_AREA_ID,
    t.NAME                                                             AS PLACE_NAME,
    t.KIND                                                             AS PLACE_KIND,
    t.ACTIVE,
    t.WEEKS_AGO,
    t.LAST_DAY - 6 - 9 / 24                                            AS WEEK_START_DATE,
    t.LAST_DAY - 9 / 24                                                AS WEEK_END_DATE,
    TO_CHAR(t.LAST_DAY - 6, 'MM/DD') || '〜' || TO_CHAR(t.LAST_DAY, 'MM/DD') AS WEEK_TEXT,
    t.RECORDS,
    t.THINGS,
    t.QUANTITY_TOTAL,
    CASE WHEN t.IS_SURGE = 1 THEN 0 ELSE t.RECORDS END                 AS USUAL_RECORDS,
    CASE WHEN t.IS_SURGE = 1 THEN t.RECORDS ELSE 0 END                 AS SURGE_RECORDS,
    ROUND(t.NORMAL, 1)                                                 AS NORMAL,
    ROUND(t.NORMAL + 2 * t.SPREAD, 1)                                  AS UPPER_LINE,
    ROUND(t.RECORDS - t.NORMAL, 1)                                     AS CHANGE,
    ROUND(t.SCORE, 2)                                                  AS SCORE,
    CASE
        WHEN t.RECORDS = 0 AND t.NORMAL = 0          THEN '記録なし'
        WHEN t.IS_SURGE = 1                          THEN '急に増えた'
        WHEN t.NORMAL >= 3 AND t.SCORE <= -2         THEN '急に減った'
        ELSE '平常'
    END                                                                AS TREND_CLASS
FROM t;


-- ---------------------------------------------------------------------------------------------
-- 12. VW_NAMED_AREA_THING（地名 × 対象物）: 地名 1 つ・対象物 1 つ = 1 行・ポイント（その地名での最後の記録）
--     その地名で見た対象物を、そこで最初・最後に見た日時と回数で並べる。対象物の名前・分類は VW_OBS_THING
--     （最後に書かれたもの）。WHERE_NOW: 対象物の最後の記録（どの地名でも）がこの地名か。
--       ここ（1 か月以内）・ここ（1 か月より前）・消失を確認（最後の記録がここの「消失」）・その後ほかで見た
--     （「ほか」には地名の外も入る）。
--     LAST_QUANTITY（2026-11-24）: その地名での最後の記録の数量（1 つずつの記録は 1、消失は 0）。
--     FADE_PCT（2026-12-03）: その地名での最後の記録の古さの透明度（VW_OBS_RECORD の FADE_PCT）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_NAMED_AREA_THING AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
),
r AS (
    SELECT
        v.OBJECTID,
        v.SHAPE,
        v.NAMED_AREA_OBJECTID,
        v.OBJECT_ID,
        v.SEEN_AT,
        v.SEEN_DATE,
        v.ACTIVITY,
        v.PRESENT_LABEL,
        v.QUANTITY,
        v.FADE_PCT,
        ROW_NUMBER() OVER (PARTITION BY v.NAMED_AREA_OBJECTID, v.OBJECT_ID
                           ORDER BY v.LOOKED DESC, v.SEEN_AT DESC, v.CREATED_AT DESC, v.OBJECTID DESC) AS RN,
        MIN(v.SEEN_AT) OVER (PARTITION BY v.NAMED_AREA_OBJECTID, v.OBJECT_ID)                 AS FIRST_SEEN_AT,
        COUNT(*) OVER (PARTITION BY v.NAMED_AREA_OBJECTID, v.OBJECT_ID)                       AS RECORD_COUNT,
        SUM(CASE WHEN v.PRESENT = 1 THEN 1 ELSE 0 END)
            OVER (PARTITION BY v.NAMED_AREA_OBJECTID, v.OBJECT_ID)                            AS SEEN_COUNT,
        COUNT(DISTINCT CASE WHEN v.PRESENT = 1 THEN v.SEEN_DATE END)
            OVER (PARTITION BY v.NAMED_AREA_OBJECTID, v.OBJECT_ID)                            AS SEEN_DAYS
    FROM VW_OBS_RECORD v
    WHERE v.NAMED_AREA_OBJECTID IS NOT NULL
      AND v.OBJECT_ID IS NOT NULL
)
SELECT
    r.OBJECTID,
    r.SHAPE,
    r.NAMED_AREA_OBJECTID,
    a.NAMED_AREA_ID,
    a.NAME                                                             AS PLACE_NAME,
    a.KIND                                                             AS PLACE_KIND,
    r.OBJECT_ID,
    t.THING_NAME,
    t.ROOT_KIND,
    t.LEAF_KIND,
    r.FIRST_SEEN_AT,
    TRUNC(r.FIRST_SEEN_AT + 9 / 24) - 9 / 24                           AS FIRST_SEEN_DATE,
    r.SEEN_AT                                                          AS LAST_SEEN_AT,
    r.SEEN_DATE                                                        AS LAST_SEEN_DATE,
    c.TODAY - (r.SEEN_DATE + 9 / 24)                                   AS DAYS_SINCE_SEEN,
    r.RECORD_COUNT,
    r.SEEN_COUNT,
    r.SEEN_DAYS,
    r.ACTIVITY                                                         AS LAST_ACTIVITY,
    r.PRESENT_LABEL                                                    AS LAST_PRESENT_LABEL,
    r.QUANTITY                                                         AS LAST_QUANTITY,
    t.LAST_SEEN_AT                                                     AS THING_LAST_SEEN_AT,
    t.LAST_PLACE_LABEL                                                 AS THING_LAST_PLACE,
    CASE WHEN t.LAST_NAMED_AREA_OBJECTID = r.NAMED_AREA_OBJECTID THEN 1 ELSE 0 END AS IS_LAST_PLACE,
    CASE
        WHEN NVL(t.LAST_NAMED_AREA_OBJECTID, -1) <> r.NAMED_AREA_OBJECTID THEN 'その後ほかで見た'
        WHEN t.LAST_PRESENT = 0                                            THEN '消失を確認'
        WHEN t.IN_LAST_MONTH = 1                                           THEN 'ここ（1 か月以内）'
        ELSE 'ここ（1 か月より前）'
    END                                                                AS WHERE_NOW,
    r.FADE_PCT
FROM r
JOIN TBL_NAMED_AREA a ON a.OBJECTID = r.NAMED_AREA_OBJECTID
JOIN VW_OBS_THING t ON t.OBJECT_ID = r.OBJECT_ID
CROSS JOIN clock c
WHERE r.RN = 1;


-- ---------------------------------------------------------------------------------------------
-- 13. VW_NAMED_AREA_STATUS（地名の様子）: 地名 1 つ = 1 行・ポリゴン（TBL_NAMED_AREA の範囲）
--     直近 7 日と平常との差（VW_NAMED_AREA_WEEK の WEEKS_AGO = 0）、30 日の件数・対象物の数・多い大分類、
--     最後に見た日、いまいそうな対象物の数（THINGS_LAST_HERE: 最後に見たのがここで 1 か月以内・消失でない）、
--     30 日の通報（通報した記録の数）。無効の地名（ACTIVE = 0）も出す（ACTIVE_LABEL で絞る）。
--     PLACE_LABEL は「地名（管理番号）」: 同じ名前の地名があっても選び分けられるように。
--     数量の合計（2026-11-24）: QUANTITY_7D・QUANTITY_30D は直近 7 日・30 日に見えた対象物の数量の合計（同じ対象物は期間内で
--     いちばん多かった数量）、QUANTITY_LAST_HERE はいまいそうな対象物の最後の数量の合計。件数・対象物の数は今まで通り。
--     色（2026-12-03）: PLACE_COLOR は地名の色（VW_OBS_RECORD の PLACE_COLOR と同じ決め方）、TREND_COLOR は TREND_CLASS の色
--     （急に増えた 赤・急に減った 青・平常 灰・記録なし 空 = 塗らない）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_NAMED_AREA_STATUS AS
WITH clock AS (
    SELECT TRUNC(CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + 9 / 24) AS TODAY FROM DUAL
),
area_cat AS (
    -- 地域のカテゴリーごとの色（VW_OBS_RECORD の area_cat と同じ）
    SELECT k.CAT_KEY, MIN(k.COLOR) KEEP (DENSE_RANK FIRST ORDER BY k.LVL) AS COLOR
    FROM (
        SELECT CONNECT_BY_ROOT UPPER(g.CATEGORY_ID) AS CAT_KEY, LEVEL AS LVL, TRIM(TO_CHAR(g.COLOR)) AS COLOR
        FROM TBL_AREA_CATEGORY g
        START WITH g.CATEGORY_ID IS NOT NULL
        CONNECT BY NOCYCLE UPPER(g.CATEGORY_ID) = UPPER(PRIOR g.PARENT_ID)
    ) k
    WHERE REGEXP_LIKE(k.COLOR, '^(#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})|[A-Za-z]{3,30})$')
    GROUP BY k.CAT_KEY
),
rec AS (
    SELECT
        v.NAMED_AREA_OBJECTID,
        COUNT(*)                                                       AS RECORDS_TOTAL,
        SUM(CASE WHEN v.DAYS_AGO BETWEEN 0 AND 29 AND NVL(v.PRESENT, 1) <> 0 AND v.LOOKED = 1 THEN 1 ELSE 0 END) AS RECORDS_30D,
        COUNT(DISTINCT CASE WHEN v.DAYS_AGO BETWEEN 0 AND 29 AND NVL(v.PRESENT, 1) <> 0 AND v.LOOKED = 1 THEN v.OBJECT_ID END) AS THINGS_30D,
        STATS_MODE(CASE WHEN v.DAYS_AGO BETWEEN 0 AND 29 AND NVL(v.PRESENT, 1) <> 0 AND v.LOOKED = 1 THEN v.ROOT_KIND END) AS TOP_KIND_30D,
        MIN(CASE WHEN v.LOOKED = 1 THEN v.SEEN_AT END)                 AS FIRST_SEEN_AT,
        MAX(CASE WHEN v.LOOKED = 1 THEN v.SEEN_AT END)                 AS LAST_SEEN_AT
    FROM VW_OBS_RECORD v
    WHERE v.NAMED_AREA_OBJECTID IS NOT NULL
    GROUP BY v.NAMED_AREA_OBJECTID
),
q30 AS (
    SELECT x.NAMED_AREA_OBJECTID, SUM(x.MOST) AS QUANTITY_30D
    FROM (
        SELECT v.NAMED_AREA_OBJECTID, v.OBJECT_ID, MAX(v.QUANTITY) AS MOST
        FROM VW_OBS_RECORD v
        WHERE v.NAMED_AREA_OBJECTID IS NOT NULL
          AND v.DAYS_AGO BETWEEN 0 AND 29 AND NVL(v.PRESENT, 1) <> 0 AND v.LOOKED = 1
        GROUP BY v.NAMED_AREA_OBJECTID, v.OBJECT_ID
    ) x
    GROUP BY x.NAMED_AREA_OBJECTID
),
here AS (
    SELECT t.LAST_NAMED_AREA_OBJECTID AS NAMED_AREA_OBJECTID, COUNT(*) AS THINGS_LAST_HERE,
           SUM(t.LAST_QUANTITY) AS QUANTITY_LAST_HERE
    FROM VW_OBS_THING t
    WHERE t.LAST_NAMED_AREA_OBJECTID IS NOT NULL
      AND t.IN_LAST_MONTH = 1
      AND NVL(t.LAST_PRESENT, 1) <> 0
    GROUP BY t.LAST_NAMED_AREA_OBJECTID
),
alert AS (
    SELECT
        l.NAMED_AREA_OBJECTID,
        COUNT(DISTINCT CASE WHEN l.DAYS_AGO BETWEEN 0 AND 29 THEN l.OBS_ID END) AS ALERTS_30D,
        MAX(l.REPORTED_AT)                                             AS LAST_ALERT_AT
    FROM VW_ALERT_LOG l
    WHERE l.NAMED_AREA_OBJECTID IS NOT NULL
    GROUP BY l.NAMED_AREA_OBJECTID
),
wk AS (
    SELECT w.NAMED_AREA_OBJECTID, w.RECORDS, w.THINGS, w.QUANTITY_TOTAL, w.NORMAL, w.UPPER_LINE, w.CHANGE, w.SCORE, w.TREND_CLASS
    FROM VW_NAMED_AREA_WEEK w
    WHERE w.WEEKS_AGO = 0
)
SELECT
    a.OBJECTID,
    a.SHAPE,
    a.NAMED_AREA_ID,
    a.NAME                                                             AS PLACE_NAME,
    a.NAME_EN,
    a.KIND                                                             AS PLACE_KIND,
    TO_CHAR(a.NAME) || CASE WHEN a.NAMED_AREA_ID IS NOT NULL
                            THEN '（' || TO_CHAR(a.NAMED_AREA_ID) || '）' END AS PLACE_LABEL,
    a.ACTIVE,
    CASE WHEN a.ACTIVE = 0 THEN '無効' ELSE '有効' END                 AS ACTIVE_LABEL,
    COALESCE(
        CASE WHEN REGEXP_LIKE(TRIM(TO_CHAR(a.COLOR)), '^(#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})|[A-Za-z]{3,30})$')
             THEN TRIM(TO_CHAR(a.COLOR)) END,
        ac.COLOR, '#0ea5e9')                                           AS PLACE_COLOR,
    NVL(wk.RECORDS, 0)                                                 AS LAST_7D,
    NVL(wk.THINGS, 0)                                                  AS THINGS_7D,
    NVL(wk.QUANTITY_TOTAL, 0)                                          AS QUANTITY_7D,
    NVL(wk.NORMAL, 0)                                                  AS NORMAL_7D,
    wk.UPPER_LINE                                                      AS UPPER_7D,
    NVL(wk.CHANGE, 0)                                                  AS CHANGE_7D,
    NVL(wk.SCORE, 0)                                                   AS TREND_SCORE,
    NVL(wk.TREND_CLASS, '記録なし')                                    AS TREND_CLASS,
    DECODE(wk.TREND_CLASS, '急に増えた', '#dc2626', '急に減った', '#2563eb', '平常', '#9ca3af') AS TREND_COLOR,
    NVL(rec.RECORDS_TOTAL, 0)                                          AS RECORDS_TOTAL,
    NVL(rec.RECORDS_30D, 0)                                            AS RECORDS_30D,
    NVL(rec.THINGS_30D, 0)                                             AS THINGS_30D,
    NVL(q30.QUANTITY_30D, 0)                                           AS QUANTITY_30D,
    rec.TOP_KIND_30D,
    NVL(here.THINGS_LAST_HERE, 0)                                      AS THINGS_LAST_HERE,
    NVL(here.QUANTITY_LAST_HERE, 0)                                    AS QUANTITY_LAST_HERE,
    rec.FIRST_SEEN_AT,
    rec.LAST_SEEN_AT,
    TRUNC(rec.LAST_SEEN_AT + 9 / 24) - 9 / 24                          AS LAST_SEEN_DATE,
    c.TODAY - TRUNC(rec.LAST_SEEN_AT + 9 / 24)                         AS DAYS_SINCE_SEEN,
    NVL(alert.ALERTS_30D, 0)                                           AS ALERTS_30D,
    alert.LAST_ALERT_AT
FROM TBL_NAMED_AREA a
CROSS JOIN clock c
LEFT JOIN area_cat ac ON ac.CAT_KEY = UPPER(a.CATEGORY_ID)
LEFT JOIN wk    ON wk.NAMED_AREA_OBJECTID = a.OBJECTID
LEFT JOIN rec   ON rec.NAMED_AREA_OBJECTID = a.OBJECTID
LEFT JOIN q30   ON q30.NAMED_AREA_OBJECTID = a.OBJECTID
LEFT JOIN here  ON here.NAMED_AREA_OBJECTID = a.OBJECTID
LEFT JOIN alert ON alert.NAMED_AREA_OBJECTID = a.OBJECTID;


-- ---------------------------------------------------------------------------------------------
-- 14. VW_OBS_PART（可動部）: 削除していない観測記録の可動部 1 つ = 1 行（形状なしのテーブル）
--    （2026-12-01。同じ日に平面図で記録する形に作り直し）TBL_OBS_PART（観測記録の可動部。1 記録・1 可動部 1 行）に
--    記録の対象物・分類・見た日時・地名を付ける。削除した記録の可動部の行は残るが、VW_OBS_RECORD と結ぶので出ない。
--    STATE_LABEL: 状態（空は「状態の記録なし」）。
--    PART_ANGLE: 回る部品（ブームなど）の角度。対象物の前から時計回り（右 90°なら 90）。ANGLE_LABEL: 「前」「右 30°」「左 45°」「後ろ」。
--    PART_POS（2026-12-23）: 移動部品のレール上の位置（レールの端から 0〜100%）。POS_LABEL: 「65%」（空は位置の記録なし）。
--    同じ対象物の同じ可動部の前の記録（見た日時の順。状態・角度・位置を記録したもののうち最新）と比べて:
--      PREV_STATE・STATE_CHANGED（前と違えば 1。前がなければ 0）・CHANGE_LABEL（「閉→開」）、
--      PREV_ANGLE・TURN_DEG（前からの角度の変化。0〜180°）、PREV_POS・MOVE_PCT（前から動いた分。0〜100%。10 以上がプラグインの「変わった」）。
--    IS_LATEST: その対象物のその可動部の最新の行なら 1（いまの状態の数・一覧に使う）。
--    TBL_OBS_PART を create_tables.py で作ってから流す（docs/admin/esri-tables.md「TBL_OBS_PART」）。
--    STATE_COLOR（2026-12-03）: 状態の色。プラグインの「可動部の状態」と同じ決め方（core/obs/parts.py の color_of）:
--      記録の個体（MEMBER_ID）が自分の平面図（TBL_TAXONOMY_MEMBER の PART_PLAN。2026-12-23 に追加）を持てばそれ、なければ
--      記録の分類（なければいちばん近い上の分類）の平面図（TBL_TAXONOMY の PART_PLAN）で、行の可動部（可動部 ID が合うもの、
--      なければ名前が合うもの）にその状態があれば、平面図で付けた色 → 決まった状態の色（開 緑・閉 灰など） → 状態の並び順の
--      既定の色（5 つ目まで） → 灰。平面図にない状態は、決まった状態の色か灰。状態の記録なしは空。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_OBS_PART AS
WITH taxon AS (
    -- 平面図のある分類（PLAN_KEY は 'C' と行の番号）と、自分の平面図のある個体（'M' と行の番号）。
    -- パスの区切り > › ＞ と前後の空白を「 > 」にそろえる。平面図は長い文字の属性なので、NVARCHAR2 でも NCLOB でも読めるよう CLOB にする
    SELECT 'C' || TO_CHAR(t.OBJECTID) AS PLAN_KEY,
           REGEXP_REPLACE(TRIM(TO_CHAR(t.PATH)), '\s*[>›＞]\s*', ' > ') AS CLASS_PATH,
           CAST(NULL AS VARCHAR2(64)) AS MEMBER_ID,
           TO_CLOB(t.PART_PLAN) AS PLAN_TEXT
    FROM TBL_TAXONOMY t
    WHERE t.PATH IS NOT NULL AND t.PART_PLAN IS NOT NULL
    UNION ALL
    SELECT 'M' || TO_CHAR(m.OBJECTID) AS PLAN_KEY,
           CAST(NULL AS VARCHAR2(4000)) AS CLASS_PATH,
           TRIM(TO_CHAR(m.MEMBER_ID)) AS MEMBER_ID,
           TO_CLOB(m.PART_PLAN) AS PLAN_TEXT
    FROM TBL_TAXONOMY_MEMBER m
    WHERE m.MEMBER_ID IS NOT NULL AND m.PART_PLAN IS NOT NULL
),
plan_row AS (
    -- 平面図の JSON（{"parts": [{"id", "name", "states": [...], "colors": [...]}…]}）を、状態 1 つ・色 1 つ = 1 行に。
    -- 状態と色は並んだ 2 つの配列なので、別々の行（STATE_NO か COLOR_NO の片方だけが入る）で出し、下で番号で結ぶ
    SELECT x.PLAN_KEY, j.PART_NO, j.PART_ID, j.PART_NAME, j.STATE_NO, TRIM(j.STATE) AS STATE,
           j.COLOR_NO, TRIM(j.COLOR) AS COLOR
    FROM taxon x,
         JSON_TABLE(x.PLAN_TEXT, '$.parts[*]' COLUMNS (
             PART_NO FOR ORDINALITY,
             PART_ID VARCHAR2(64) PATH '$.id',
             PART_NAME VARCHAR2(100) PATH '$.name',
             NESTED PATH '$.states[*]' COLUMNS (STATE_NO FOR ORDINALITY, STATE VARCHAR2(100) PATH '$'),
             NESTED PATH '$.colors[*]' COLUMNS (COLOR_NO FOR ORDINALITY, COLOR VARCHAR2(32) PATH '$'))) j
),
plan_state AS (
    -- 可動部の状態 1 つ = 1 行: 並び順（1 から）と、平面図で付けた色（#RRGGBB だけ。プラグインと同じ）
    SELECT s.PLAN_KEY, s.PART_NO, TRIM(s.PART_ID) AS PART_ID, TRIM(s.PART_NAME) AS PART_NAME, s.STATE_NO, s.STATE,
           c.COLOR AS OWN_COLOR
    FROM plan_row s
    LEFT JOIN plan_row c
           ON c.PLAN_KEY = s.PLAN_KEY AND c.PART_NO = s.PART_NO AND c.COLOR_NO = s.STATE_NO
          AND REGEXP_LIKE(c.COLOR, '^#[0-9A-Fa-f]{6}$')
    WHERE s.STATE_NO IS NOT NULL AND s.STATE IS NOT NULL
),
part_hit AS (
    -- 可動部の行ごとに使う平面図: 記録の個体のもの、なければ記録の分類にいちばん近い分類（自分か上の分類）のもの（プラグインの plan_at）
    SELECT h.PART_OID, MIN(h.PLAN_KEY) KEEP (DENSE_RANK LAST ORDER BY h.CLOSENESS) AS PLAN_KEY
    FROM (
        SELECT p.OBJECTID AS PART_OID, x.PLAN_KEY, LENGTH(x.CLASS_PATH) AS CLOSENESS
        FROM TBL_OBS_PART p
        JOIN TBL_OBSERVATION o ON o.OBS_ID = p.OBS_ID
        JOIN taxon x
          ON x.CLASS_PATH = REGEXP_REPLACE(TRIM(TO_CHAR(o.KIND)), '\s*[>›＞]\s*', ' > ')
          OR x.CLASS_PATH || ' > ' = SUBSTR(REGEXP_REPLACE(TRIM(TO_CHAR(o.KIND)), '\s*[>›＞]\s*', ' > '), 1, LENGTH(x.CLASS_PATH) + 3)
        WHERE o.DELETED_AT IS NULL AND p.PART_STATE IS NOT NULL
        UNION ALL
        SELECT p.OBJECTID AS PART_OID, x.PLAN_KEY, 100000 AS CLOSENESS
        FROM TBL_OBS_PART p
        JOIN TBL_OBSERVATION o ON o.OBS_ID = p.OBS_ID
        JOIN taxon x ON x.MEMBER_ID = TRIM(TO_CHAR(o.MEMBER_ID))
        WHERE o.DELETED_AT IS NULL AND p.PART_STATE IS NOT NULL
    ) h
    GROUP BY h.PART_OID
),
part_def AS (
    -- その平面図の中の、行の可動部（可動部 ID が合うもの、なければ名前が合うもの。プラグインの match）
    SELECT h.PART_OID, h.PLAN_KEY,
           MIN(s.PART_NO) KEEP (DENSE_RANK FIRST ORDER BY
               CASE WHEN s.PART_ID = TO_CHAR(p.PART_ID) THEN 0 ELSE 1 END, s.PART_NO) AS PART_NO
    FROM part_hit h
    JOIN TBL_OBS_PART p ON p.OBJECTID = h.PART_OID
    JOIN plan_state s
      ON s.PLAN_KEY = h.PLAN_KEY
     AND (s.PART_ID = TO_CHAR(p.PART_ID) OR s.PART_NAME = TRIM(TO_CHAR(p.PART_NAME)))
    GROUP BY h.PART_OID, h.PLAN_KEY
),
part_color AS (
    -- 行の状態が、その可動部の状態の何番目か（1 から）と、平面図で付けた色
    SELECT d.PART_OID, MIN(s.STATE_NO) AS STATE_NO,
           MIN(s.OWN_COLOR) KEEP (DENSE_RANK FIRST ORDER BY s.STATE_NO) AS OWN_COLOR
    FROM part_def d
    JOIN TBL_OBS_PART p ON p.OBJECTID = d.PART_OID
    JOIN plan_state s
      ON s.PLAN_KEY = d.PLAN_KEY AND s.PART_NO = d.PART_NO AND s.STATE = TRIM(TO_CHAR(p.PART_STATE))
    GROUP BY d.PART_OID
),
r AS (
    SELECT
        p.OBJECTID,
        p.OBS_ID,
        p.PART_ID,
        p.PART_NAME,
        p.PART_STATE,
        p.PART_ANGLE,
        p.PART_VALUE,
        p.PART_POS,
        v.OBJECT_ID,
        v.OBJECT_NAME,
        v.KIND,
        v.ROOT_KIND,
        v.LEAF_KIND,
        v.ACTIVITY,
        v.IMAGE_ID,
        v.IMAGE_NAME,
        v.IMAGE_TIME,
        v.SATELLITE_LABEL,
        v.SEEN_AT,
        v.SEEN_DATE,
        v.SEEN_MONTH,
        v.DAYS_AGO,
        v.OBSERVER,
        v.PLACE_NAME,
        v.PLACE_LABEL,
        v.NAMED_AREA_ID,
        v.CREATED_AT,
        LAG(p.PART_STATE IGNORE NULLS) OVER (
            PARTITION BY NVL(v.OBJECT_ID, v.OBS_ID), NVL(p.PART_ID, p.PART_NAME)
            ORDER BY v.SEEN_AT, v.CREATED_AT, p.OBJECTID)                                     AS PREV_STATE,
        LAG(p.PART_ANGLE IGNORE NULLS) OVER (
            PARTITION BY NVL(v.OBJECT_ID, v.OBS_ID), NVL(p.PART_ID, p.PART_NAME)
            ORDER BY v.SEEN_AT, v.CREATED_AT, p.OBJECTID)                                     AS PREV_ANGLE,
        LAG(p.PART_POS IGNORE NULLS) OVER (
            PARTITION BY NVL(v.OBJECT_ID, v.OBS_ID), NVL(p.PART_ID, p.PART_NAME)
            ORDER BY v.SEEN_AT, v.CREATED_AT, p.OBJECTID)                                     AS PREV_POS,
        ROW_NUMBER() OVER (
            PARTITION BY NVL(v.OBJECT_ID, v.OBS_ID), NVL(p.PART_ID, p.PART_NAME)
            ORDER BY v.SEEN_AT DESC, v.CREATED_AT DESC, p.OBJECTID DESC)                      AS RN
    FROM TBL_OBS_PART p
    JOIN VW_OBS_RECORD v ON v.OBS_ID = p.OBS_ID
)
SELECT
    r.OBJECTID,
    r.OBS_ID,
    r.PART_ID,
    r.PART_NAME,
    r.PART_STATE,
    NVL(TO_CHAR(r.PART_STATE), '状態の記録なし')                       AS STATE_LABEL,
    CASE WHEN r.PART_STATE IS NOT NULL THEN COALESCE(
        pc.OWN_COLOR,
        DECODE(TRIM(TO_CHAR(r.PART_STATE)),
               '開', '#2f9e44', '開放', '#2f9e44', '閉', '#868e96', '閉鎖', '#868e96', '半開', '#f08c00',
               '起立', '#d9480f', '伏せ', '#0a9396', '格納', '#7048e8', '展開', '#d9480f',
               '上げ', '#1971c2', '下げ', '#e8590c', '下ろし', '#e8590c',
               '点灯', '#f59f00', '消灯', '#495057', 'あり', '#2f9e44', 'なし', '#868e96',
               '稼働', '#d9480f', '停止', '#868e96'),
        DECODE(pc.STATE_NO, 1, '#d9480f', 2, '#0a9396', 3, '#7048e8', 4, '#b08800', 5, '#c2255c'),
        '#6b7280') END                                                 AS STATE_COLOR,
    r.PART_ANGLE,
    CASE
        WHEN r.PART_ANGLE IS NULL THEN NULL
        WHEN ROUND(MOD(MOD(r.PART_ANGLE, 360) + 360, 360)) IN (0, 360) THEN '前'
        WHEN ROUND(MOD(MOD(r.PART_ANGLE, 360) + 360, 360)) = 180 THEN '後ろ'
        WHEN ROUND(MOD(MOD(r.PART_ANGLE, 360) + 360, 360)) < 180
            THEN '右 ' || TO_CHAR(ROUND(MOD(MOD(r.PART_ANGLE, 360) + 360, 360))) || '°'
        ELSE '左 ' || TO_CHAR(360 - ROUND(MOD(MOD(r.PART_ANGLE, 360) + 360, 360))) || '°'
    END                                                                AS ANGLE_LABEL,
    r.PART_VALUE,
    r.PART_POS,
    CASE WHEN r.PART_POS IS NOT NULL THEN TO_CHAR(ROUND(r.PART_POS)) || '%' END AS POS_LABEL,
    r.OBJECT_ID,
    r.OBJECT_NAME,
    r.KIND,
    r.ROOT_KIND,
    r.LEAF_KIND,
    r.ACTIVITY,
    r.IMAGE_ID,
    r.IMAGE_NAME,
    r.IMAGE_TIME,
    r.SATELLITE_LABEL,
    r.SEEN_AT,
    r.SEEN_DATE,
    r.SEEN_MONTH,
    r.DAYS_AGO,
    r.OBSERVER,
    r.PLACE_NAME,
    r.PLACE_LABEL,
    r.NAMED_AREA_ID,
    r.PREV_STATE,
    CASE WHEN r.PART_STATE IS NOT NULL AND r.PREV_STATE IS NOT NULL
              AND TO_CHAR(r.PART_STATE) <> TO_CHAR(r.PREV_STATE) THEN 1 ELSE 0 END AS STATE_CHANGED,
    CASE WHEN r.PART_STATE IS NOT NULL AND r.PREV_STATE IS NOT NULL
              AND TO_CHAR(r.PART_STATE) <> TO_CHAR(r.PREV_STATE)
         THEN TO_CHAR(r.PREV_STATE) || '→' || TO_CHAR(r.PART_STATE) END AS CHANGE_LABEL,
    r.PREV_ANGLE,
    CASE WHEN r.PART_ANGLE IS NOT NULL AND r.PREV_ANGLE IS NOT NULL
         THEN LEAST(MOD(MOD(r.PART_ANGLE - r.PREV_ANGLE, 360) + 360, 360),
                    360 - MOD(MOD(r.PART_ANGLE - r.PREV_ANGLE, 360) + 360, 360)) END AS TURN_DEG,
    r.PREV_POS,
    CASE WHEN r.PART_POS IS NOT NULL AND r.PREV_POS IS NOT NULL
         THEN ABS(r.PART_POS - r.PREV_POS) END                         AS MOVE_PCT,
    CASE WHEN r.RN = 1 THEN 1 ELSE 0 END                               AS IS_LATEST
FROM r
LEFT JOIN part_color pc ON pc.PART_OID = r.OBJECTID;


-- ---------------------------------------------------------------------------------------------
-- 15. VW_NAMED_AREA_INOUT（地名の内と外）: 画像 1 枚 × 地名 1 つ × 種別 1 つ = 1 行・形状なし
--     その画像の在の記録（見えたもの）を「この地名の中」「ほかの地名の中」「地名なし（どの地名にも入らない）」の 3 つに
--     分けた件数（..._RECORDS）と数量の合計（..._QUANTITY）。3 つを足すと、その画像のその種別の記録の全体
--     （ALL_RECORDS・ALL_QUANTITY）になる（2026-12-06 tsudo「NAMED_AREA_OBJECTID内の数、そのほかのNAMED_AREA_OBJECTID内の数、
--     NAMED_AREA_OBJECTIDがNULLの数の３列」「1画像、1NAMED_AREA、1種別で1行」）。
--     行になるのは、その画像に記録のある地名（その画像の記録の NAMED_AREA_OBJECTID）× その画像に記録のある種別。
--     地名にその種別の記録がなくても行があり（この地名の中 0）、その画像のほかの場所の数が抜けない。
--     その地名に記録が 1 件もない画像は、その地名の行にならない（地名の行で足すのは、その地名に記録のある画像の数）。
--     ほかの地名・地名なしの列は、同じ画像のどの地名の行にも同じ記録が入るので、ダッシュボードでは地名を 1 つに絞って見る
--     （地名をまたいで足すと二重に数える）。
--     この地名の中 = 記録の NAMED_AREA_OBJECTID がこの地名（属性ルールが入れる、記録を含むいちばん小さい地名）。
--     下位の地名（湾の中の港）の記録は湾の行では「ほかの地名」に入る（tsudo 2026-12-06「その地名だけ数える」。
--     地名系のほかのビューと同じく、上位の地名には足さない）。地名系のほかのビューと同じく空間の結合はしない。
--     行にする地名: 記録に入っている NAMED_AREA_OBJECTID すべて。用途（AREA_USE）・有効（ACTIVE）にかかわらず数える
--     （tsudo 2026-12-06「用途にかかわらず、NAMED_AREA_OBJECTIDが入っていたら集計してほしい」）。地名の台帳にない値
--     （地名を入れ直した: VW_OBS_RECORD の PLACE_STATE が地名が見つからない）も行にし、PLACE_LABEL を
--     「（台帳にない地名 OBJECTID）」にする。AREA_USE・ACTIVE は列に出すので、ダッシュボードで絞れる。
--     docs/arcgis-setup.md の属性ルールの式は用途が関心地域だけの地名を記録に付けないので、その中の記録を数えたい地名は
--     用途を両方にしてからフィールド演算で入れ直す。
--     画像: 記録の画像 ID（IMAGE_ID）ごと。画像 ID のない記録は 1 件ずつ別の画像として扱う。画像の列（画像名・撮像日時・
--     衛星名・見た日）はその画像の記録のもの（同じ画像なら同じ）。
--     数える記録: 在（LOOKED = 1 で消失でないもの。地名系のほかのビューと同じ）で、作業中でないもの（SUBMITTED = 1。
--     ダッシュボードの既定の「確認待ち以降」）。数量は VW_OBS_RECORD の QUANTITY（まとめて記録した対象物はその数量、
--     1 つずつの記録は 1）の合計。
--     OBJECTID: 行の通し番号（画像と種別の組の順 × 地名の OBJECTID の順）。ほかの形状のないビューと違い、記録が増えると
--     変わる（元の行の OBJECTID からは 32 ビットに収まる重ならない番号を作れないため。ダッシュボードの集計には使わないので、
--     表示は変わらない）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_NAMED_AREA_INOUT AS
WITH rec AS (
    -- 数える記録と、その画像の目印・画像と種別の組の目印（どちらも中でいちばん小さい記録の OBJECTID。種別が空の記録も 1 つの組）
    SELECT
        v.OBJECTID,
        v.NAMED_AREA_OBJECTID,
        v.IMAGE_ID,
        v.IMAGE_NAME,
        v.IMAGE_TIME,
        v.SATELLITE_LABEL,
        v.SEEN_DATE,
        v.SEEN_MONTH,
        v.DAYS_AGO,
        v.KIND,
        v.ROOT_KIND,
        v.KIND_2,
        v.LEAF_KIND,
        v.QUANTITY,
        MIN(v.OBJECTID) OVER (PARTITION BY v.IMAGE_KEY)                AS IMAGE_OID,
        MIN(v.OBJECTID) OVER (PARTITION BY v.IMAGE_KEY, v.KIND)        AS PAIR_OID
    FROM (
        SELECT x.*, NVL(TO_CHAR(x.IMAGE_ID), 'OBJECTID:' || TO_CHAR(x.OBJECTID)) AS IMAGE_KEY
        FROM VW_OBS_RECORD x
        WHERE x.SUBMITTED = 1
          AND x.LOOKED = 1
          AND NVL(x.PRESENT, 1) <> 0
    ) v
),
pair AS (
    -- 画像と種別の組 1 つ = 1 行: どれかの地名の中・地名なしの件数と数量
    SELECT
        r.PAIR_OID,
        MIN(r.IMAGE_OID)                                               AS IMAGE_OID,
        MIN(r.IMAGE_ID)                                                AS IMAGE_ID,
        MIN(r.IMAGE_NAME)                                              AS IMAGE_NAME,
        MIN(r.IMAGE_TIME)                                              AS IMAGE_TIME,
        MIN(r.SATELLITE_LABEL)                                         AS SATELLITE_LABEL,
        MIN(r.SEEN_DATE)                                               AS SEEN_DATE,
        MIN(r.SEEN_MONTH)                                              AS SEEN_MONTH,
        MAX(r.DAYS_AGO)                                                AS DAYS_AGO,
        MIN(r.KIND)                                                    AS KIND,
        MIN(r.ROOT_KIND)                                               AS ROOT_KIND,
        MIN(r.KIND_2)                                                  AS KIND_2,
        MIN(r.LEAF_KIND)                                               AS LEAF_KIND,
        SUM(CASE WHEN r.NAMED_AREA_OBJECTID IS NOT NULL THEN 1 ELSE 0 END)          AS IN_ANY_RECORDS,
        SUM(CASE WHEN r.NAMED_AREA_OBJECTID IS NOT NULL THEN r.QUANTITY ELSE 0 END) AS IN_ANY_QUANTITY,
        SUM(CASE WHEN r.NAMED_AREA_OBJECTID IS NULL THEN 1 ELSE 0 END)              AS NONE_RECORDS,
        SUM(CASE WHEN r.NAMED_AREA_OBJECTID IS NULL THEN r.QUANTITY ELSE 0 END)     AS NONE_QUANTITY
    FROM rec r
    GROUP BY r.PAIR_OID
),
here AS (
    -- 地名 1 つ・画像と種別の組 1 つ = 1 行: その地名の中の件数と数量（記録のあるものだけ）
    SELECT
        r.NAMED_AREA_OBJECTID,
        r.PAIR_OID,
        COUNT(*)                                                       AS RECORDS,
        SUM(r.QUANTITY)                                                AS QUANTITY
    FROM rec r
    WHERE r.NAMED_AREA_OBJECTID IS NOT NULL
    GROUP BY r.NAMED_AREA_OBJECTID, r.PAIR_OID
),
seen AS (
    -- 画像 1 枚・地名 1 つ = 1 行: その画像に記録のある地名
    SELECT DISTINCT r.IMAGE_OID, r.NAMED_AREA_OBJECTID
    FROM rec r
    WHERE r.NAMED_AREA_OBJECTID IS NOT NULL
)
SELECT
    CAST(ROW_NUMBER() OVER (ORDER BY p.PAIR_OID, s.NAMED_AREA_OBJECTID) AS NUMBER(38)) AS OBJECTID,
    s.NAMED_AREA_OBJECTID,
    g.NAMED_AREA_ID,
    g.NAME                                                             AS PLACE_NAME,
    g.KIND                                                             AS PLACE_KIND,
    g.AREA_USE,
    g.ACTIVE,
    CASE WHEN g.OBJECTID IS NULL
         THEN '（台帳にない地名 ' || TO_CHAR(s.NAMED_AREA_OBJECTID) || '）'
         ELSE TO_CHAR(g.NAME) || CASE WHEN g.NAMED_AREA_ID IS NOT NULL
                                      THEN '（' || TO_CHAR(g.NAMED_AREA_ID) || '）' END
    END                                                                AS PLACE_LABEL,
    p.IMAGE_ID,
    p.IMAGE_NAME,
    p.IMAGE_TIME,
    p.SATELLITE_LABEL,
    p.SEEN_DATE,
    p.SEEN_MONTH,
    p.DAYS_AGO,
    p.KIND,
    p.ROOT_KIND,
    p.KIND_2,
    p.LEAF_KIND,
    NVL(h.RECORDS, 0)                                                  AS THIS_AREA_RECORDS,
    p.IN_ANY_RECORDS - NVL(h.RECORDS, 0)                               AS OTHER_AREA_RECORDS,
    p.NONE_RECORDS                                                     AS NO_AREA_RECORDS,
    p.IN_ANY_RECORDS + p.NONE_RECORDS                                  AS ALL_RECORDS,
    NVL(h.QUANTITY, 0)                                                 AS THIS_AREA_QUANTITY,
    p.IN_ANY_QUANTITY - NVL(h.QUANTITY, 0)                             AS OTHER_AREA_QUANTITY,
    p.NONE_QUANTITY                                                    AS NO_AREA_QUANTITY,
    p.IN_ANY_QUANTITY + p.NONE_QUANTITY                                AS ALL_QUANTITY
FROM seen s
JOIN pair p ON p.IMAGE_OID = s.IMAGE_OID
LEFT JOIN TBL_NAMED_AREA g ON g.OBJECTID = s.NAMED_AREA_OBJECTID
LEFT JOIN here h ON h.NAMED_AREA_OBJECTID = s.NAMED_AREA_OBJECTID AND h.PAIR_OID = p.PAIR_OID;


-- ---------------------------------------------------------------------------------------------
-- 16. VW_OBS_CANDIDATE（候補の種別）: 「A か B」と判読した記録の候補 1 つ = 1 行（形状なしのテーブル）
--    （2026-12-10）「あさぎり型の可能性がある記録」「まだ決着していない候補」を数える。記録の種別（KIND）は候補の共通の上位で、
--    分類ごとの数（VW_OBS_RECORD）にはその上位で 1 件として入る。ここでは候補ごとに 1 行なので、候補をまたいで足すと
--    同じ記録を二重に数える（候補 1 つに絞って見る）。
--    CANDIDATE_KIND は候補の分類の今のパス（分類 ID で引く。なければ書いてあるパス）、CANDIDATE_NAME は個体の名前か
--    分類のいちばん下の名前、CANDIDATE_NO は記録の中の順（1 から）。
--    同定で種別が決まると、プラグインは記録の候補を消す（tsudo 2026-12-10「同定したら候補は消すよ」。消した候補は監査ログ）
--    ので、ここに出るのはまだ決まっていない記録の候補。CANDIDATE_STATE は記録の状態（VW_OBS_RECORD と同じ。ほぼ未決着）。
--    削除した記録は出ない。記録の列（見た日・地名・確認の状態など）は VW_OBS_RECORD のもの。
--    OBJECTID: 記録の OBJECTID × 10 + 候補の順（プラグインは候補を 5 つまでしか書かない。10 個目からは出さない）。
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW VW_OBS_CANDIDATE AS
WITH cand_raw AS (
    -- 候補の種別（2026-12-10）: 記録の候補 1 つ = 1 行（JSON の配列 [{"kind", "classId", "member", "memberId"}…]）。
    -- 候補の JSON は長い文字の属性なので、NVARCHAR2 でも NCLOB でも読めるよう CLOB にする
    SELECT x.REC_OID, x.REC_KIND, x.REC_MEMBER_ID, x.REC_NAME, j.CAND_NO, TRIM(j.CAND_KIND) AS CAND_KIND,
           TRIM(j.CAND_CLASS_ID) AS CAND_CLASS_ID, TRIM(j.CAND_MEMBER) AS CAND_MEMBER, TRIM(j.CAND_MEMBER_ID) AS CAND_MEMBER_ID
    FROM (
        SELECT y.OBJECTID AS REC_OID,
               REGEXP_REPLACE(TRIM(TO_CHAR(y.KIND)), '\s*[>›＞]\s*', ' > ') AS REC_KIND,
               TRIM(TO_CHAR(y.MEMBER_ID)) AS REC_MEMBER_ID,
               UPPER(TRIM(TO_CHAR(y.OBJECT_NAME))) AS REC_NAME,
               TO_CLOB(y.KIND_CANDIDATES) AS CAND_TEXT
        FROM TBL_OBSERVATION y
        WHERE y.DELETED_AT IS NULL AND y.KIND_CANDIDATES IS NOT NULL
    ) x,
         JSON_TABLE(x.CAND_TEXT, '$[*]' COLUMNS (
             CAND_NO FOR ORDINALITY,
             CAND_KIND VARCHAR2(1000) PATH '$.kind',
             CAND_CLASS_ID VARCHAR2(64) PATH '$.classId',
             CAND_MEMBER VARCHAR2(255) PATH '$.member',
             CAND_MEMBER_ID VARCHAR2(64) PATH '$.memberId')) j
),
cand AS (
    -- 候補の分類は分類 ID の分類の今のパス（なければ書いてあるパス）。CAND_ANSWER: その候補が記録の種別の答えなら 1
    -- （種別がその分類かその下で、個体の候補は個体 ID か、なければ対象物の名前も合う）。CAND_OPEN: 種別がまだその候補の上なら 1
    SELECT k.REC_OID, k.CAND_NO, k.CAND_KIND, k.CAND_CLASS_ID, k.CAND_MEMBER, k.CAND_MEMBER_ID,
           CASE WHEN (k.REC_KIND = k.CAND_KIND OR SUBSTR(k.REC_KIND, 1, LENGTH(k.CAND_KIND) + 3) = k.CAND_KIND || ' > ')
                 AND (k.CAND_MEMBER IS NULL
                      OR (k.CAND_MEMBER_ID IS NOT NULL AND k.REC_MEMBER_ID IS NOT NULL AND k.CAND_MEMBER_ID = k.REC_MEMBER_ID)
                      OR ((k.CAND_MEMBER_ID IS NULL OR k.REC_MEMBER_ID IS NULL) AND UPPER(k.CAND_MEMBER) = k.REC_NAME))
                THEN 1 ELSE 0 END                                      AS CAND_ANSWER,
           CASE WHEN (k.CAND_MEMBER IS NOT NULL AND k.CAND_KIND = k.REC_KIND)
                  OR SUBSTR(k.CAND_KIND, 1, LENGTH(k.REC_KIND) + 3) = k.REC_KIND || ' > '
                THEN 1 ELSE 0 END                                      AS CAND_OPEN
    FROM (
        SELECT r.REC_OID, r.REC_KIND, r.REC_MEMBER_ID, r.REC_NAME, r.CAND_NO, r.CAND_CLASS_ID, r.CAND_MEMBER, r.CAND_MEMBER_ID,
               REGEXP_REPLACE(COALESCE(TRIM(TO_CHAR(t.PATH)), r.CAND_KIND), '\s*[>›＞]\s*', ' > ') AS CAND_KIND
        FROM cand_raw r
        LEFT JOIN (SELECT tx.CLASS_ID, MIN(TO_CHAR(tx.PATH)) AS PATH FROM TBL_TAXONOMY tx
                   WHERE tx.CLASS_ID IS NOT NULL GROUP BY tx.CLASS_ID) t ON t.CLASS_ID = r.CAND_CLASS_ID
    ) k
)
SELECT
    CAST(r.OBJECTID * 10 + c.CAND_NO AS NUMBER(38))                    AS OBJECTID,
    r.OBS_ID,
    r.OBJECT_ID,
    r.OBJECT_NAME,
    r.KIND,
    r.ROOT_KIND,
    r.LEAF_KIND,
    c.CAND_NO                                                          AS CANDIDATE_NO,
    c.CAND_KIND                                                        AS CANDIDATE_KIND,
    c.CAND_CLASS_ID                                                    AS CANDIDATE_CLASS_ID,
    c.CAND_MEMBER                                                      AS CANDIDATE_MEMBER,
    NVL(c.CAND_MEMBER, TRIM(REGEXP_SUBSTR(c.CAND_KIND, '[^>]+$')))     AS CANDIDATE_NAME,
    r.CANDIDATES_TEXT,
    r.CANDIDATE_COUNT,
    r.CANDIDATE_STATE,
    r.PRESENT_LABEL,
    r.QUANTITY,
    r.CONFIDENCE,
    r.IMAGE_ID,
    r.IMAGE_NAME,
    r.IMAGE_TIME,
    r.SATELLITE_LABEL,
    r.SEEN_AT,
    r.SEEN_DATE,
    r.SEEN_MONTH,
    r.DAYS_AGO,
    r.OBSERVER,
    r.REVIEW_LABEL,
    r.SUBMITTED,
    r.NAMED_AREA_OBJECTID,
    r.PLACE_NAME,
    r.PLACE_LABEL
FROM cand c
JOIN VW_OBS_RECORD r ON r.OBJECTID = c.REC_OID
WHERE c.CAND_NO <= 9;
