// ダッシュボードの MIKAGE の部品: 分類・衛星・地域・チーム・イベントのツリー、動静表・個体のカード、基礎情報のカード、
// 重ねるレイヤー、衛星の位置、衛星の状況と画像のカード。
import { settled, sleep } from "../lib.mjs";
import { addMenu, addPanel, arrange, board, dayAgo, finish, loaded, panel, snap, template, thumbnails, tiles, withData } from "../boards.mjs";

const DAY = 86400_000;
/** 木のチェックを入れる（名前はデータのもの）。 */
async function check(page, id, name) {
  await panel(page, id).locator(`[role=checkbox][aria-label="${name}"]`).click();
  await settled(page);
}
/** 表のパネルを足す。 */
const table = (page, id, data, title, text) => page.evaluate(([id, data, title, text]) => {
  const d = window.__analysis.dash;
  d.putPanel({ ...d.blankPanel("table"), id, data, title, build: null, link: "filter", text });
}, [id, data, title, text]);
/** 基礎情報（分類体系・地名・チーム…）の名前の表を読み終わるまで待つ。 */
const named = (page, id, name) => panel(page, id).locator(`[role=checkbox][aria-label="${name}"]`).waitFor({ timeout: 60_000 });

/** 72 行の観測: 種別 6 通り（△△・□□ は個体の ID つき）、衛星の名前 5 通り（OX2・SY1 は別名、WV-3 は衛星カタログにない）。 */
const KINDS = `WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 72)
SELECT i AS OBJECTID,
  CASE i % 6 WHEN 0 THEN '船舶 > 貨物船' WHEN 1 THEN '船舶 > 支援船 > 〇〇級' WHEN 2 THEN '船舶 > 支援船 > 〇〇級' WHEN 3 THEN '航空機 > 輸送機' WHEN 4 THEN '車両' ELSE '船舶 > 貨物船 > コンテナ船' END AS KIND,
  CASE i % 6 WHEN 1 THEN '00000000-0000-0000-0000-000000002328' WHEN 2 THEN '00000000-0000-0000-0000-000000002329' END AS MEMBER_ID,
  CASE i % 6 WHEN 1 THEN '△△' WHEN 2 THEN '□□' ELSE '対象物-' || i END AS OBJECT_NAME,
  strftime('%Y-%m-%d 10:00:00', '${dayAgo(0)}', '-' || (18 - i % 18) || ' days') AS IMAGE_TIME,
  CASE i % 5 WHEN 0 THEN 'OPT-X1' WHEN 1 THEN 'OX2' WHEN 2 THEN 'SY1' WHEN 3 THEN 'SAR-Y2' ELSE 'WV-3' END AS SATELLITE
FROM n`;
/** 60 行の観測: 管理番号 5 通り（1 つは空）、点は横須賀のまわり、記録者 4 人（1 人はどのチームにもいない）、チーム 2 つと空。 */
const PLACES = `WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 60)
SELECT i AS OBJECTID, 'OBS-' || i AS OBS_ID, strftime('%Y-%m-%d 10:00:00', '${dayAgo(0)}', '-' || (18 - i % 19) || ' days') AS IMAGE_TIME,
  CASE i % 5 WHEN 0 THEN 'NA-000001' WHEN 1 THEN 'NA-000101' WHEN 2 THEN 'NA-000102' WHEN 3 THEN 'NA-000103' ELSE NULL END AS NAMED_AREA_ID,
  printf('POINT (%.4f %.4f)', 139.70 + (i % 7) * 0.012, 35.27 + (i % 5) * 0.012) AS SHAPE,
  CASE i % 4 WHEN 0 THEN 'suzuki' WHEN 1 THEN 'yamada' WHEN 2 THEN 'sato' ELSE 'tanaka' END AS OBSERVER,
  CASE i % 3 WHEN 0 THEN '第1班' WHEN 1 THEN '第2班' ELSE NULL END AS REQUEST_GROUP
FROM n`;
/** 8 個体 × 30 日（今日まで）の観測記録 160 件: 在・不在・不可（雲）と、停泊・航行。 */
const MOVES = `WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 239), v AS (SELECT i, i % 8 + 1 AS k, i / 8 AS d FROM n)
SELECT i + 1 AS OBJECTID, 'OBS-' || (i + 1) AS OBS_ID, CASE WHEN k <= 5 THEN 'M-' || k END AS MEMBER_ID, 'T-' || k AS OBJECT_ID,
  CASE k WHEN 1 THEN 'あさひ丸' WHEN 2 THEN 'しらせ' WHEN 3 THEN '第三海洋丸' WHEN 4 THEN 'はやぶさ' WHEN 5 THEN 'みずほ' WHEN 6 THEN '貨物船-6' WHEN 7 THEN '支援船-7' ELSE '哨戒機-8' END AS OBJECT_NAME,
  CASE WHEN k IN (1, 3, 6) THEN '船舶 > 貨物船' WHEN k IN (2, 5, 7) THEN '船舶 > 支援船' ELSE '航空機 > 哨戒機' END AS KIND,
  strftime('%Y-%m-%d 10:00:00', '${dayAgo(0)}', '-' || (29 - d) || ' days') AS IMAGE_TIME,
  CASE WHEN d % 9 = k % 9 THEN NULL WHEN (d + 2 * k) % 7 IN (5, 6) THEN 0 ELSE 1 END AS PRESENT,
  CASE WHEN d % 9 = k % 9 THEN '雲' END AS UNSEEN_REASON,
  CASE WHEN d % 9 = k % 9 OR (d + 2 * k) % 7 IN (5, 6) THEN NULL WHEN (d + k) % 3 = 1 THEN '停泊' ELSE '航行' END AS ACTIVITY,
  60 + k * 15 AS LENGTH_M, 10 + k AS WIDTH_M, (k * 40 + d * 5) % 360 AS HEADING,
  'IMG-' || strftime('%Y%m%d', '${dayAgo(0)}', '-' || (29 - d) || ' days') AS IMAGE_NAME,
  CASE d % 3 WHEN 0 THEN 'WorldView-3' WHEN 1 THEN 'ASNARO-2' ELSE 'Sentinel-1A' END AS SATELLITE,
  printf('POINT (%.5f %.5f)', 139.65 + (k % 4) * 0.006 + (d % 5) * 0.0004, 35.29 + (k / 4) * 0.005 + (d % 3) * 0.0003) AS SHAPE
FROM v WHERE (d + k) % 3 != 0`;

const box = (w, s, e, n) => ({ rings: [[[w, s], [w, n], [e, n], [e, s], [w, s]]] });
/** 画像の評価 4 件（地名ごと）と、雲で見えない範囲 1 件。 */
async function reviews(m) {
  const at = (n) => Date.now() - n * DAY;
  await m.edit("Work/FeatureServer/2", { adds: [
    ["横須賀港", "NA-000101", "可", 6, box(139.7, 35.26, 139.8, 35.34)], ["横須賀本港", "NA-000102", "可", 9, box(139.735, 35.285, 139.765, 35.315)],
    ["横須賀本港", "NA-000102", "一部", 2, box(139.735, 35.285, 139.765, 35.315)], ["長浦港", "NA-000103", "不可", 1, box(139.735, 35.3, 139.75, 35.312)],
  ].map(([name, id, rating, d, geometry], i) => ({ attributes: { REVIEW_ID: `R-${i}`, IMAGE_ID: `IMG-${i}`, IMAGE_NAME: `OX1_${i}`, IMAGE_TIME: at(d), SATELLITE: "OPT-X1", NAMED_AREA_ID: id, NAMED_AREA_NAME: name,
    RATING: rating, VISIBLE_PCT: rating === "可" ? 95 : rating === "一部" ? 60 : 5, REVIEWED_BY: "sato", REVIEWED_AT: at(d) }, geometry })) });
  await m.edit("Observations/FeatureServer/2", { adds: [{ attributes: { AREA_ID: "U-1", IMAGE_ID: "IMG-3", IMAGE_NAME: "OX1_3", IMAGE_TIME: at(1), UNSEEN_REASON: "雲", SATELLITE: "OPT-X1" }, geometry: box(139.77, 35.27, 139.79, 35.29) }] });
}
/** 衛星の障害情報: 撮像停止・制限あり（1 つは復旧見込みを過ぎた）・これからの点検。 */
async function outages(m) {
  const at = (n, h = 0) => Math.floor((Date.now() + n * DAY) / DAY) * DAY + h * 3600_000;
  await m.edit("Satellites/FeatureServer/3", { adds: [
    { OUTAGE_ID: "OUT-001", SAT_NAME: "OPT-X2", OUTAGE_REASON: "姿勢制御の不具合", START_TIME: at(-2), EXPECTED_END: at(3, 5), STOP_IMAGING: 1 },
    { OUTAGE_ID: "OUT-002", SAT_NAME: "SAR-Y1", OUTAGE_REASON: "電源の制約", START_TIME: at(-6, 5), EXPECTED_END: at(12, 5), LIMIT_OFF_NADIR: 25, LIMIT_PER_DAY: 4 },
    { OUTAGE_ID: "OUT-003", SAT_NAME: "OPT-X1", OUTAGE_REASON: "リアクションホイールの不調", START_TIME: at(-9, 5), EXPECTED_END: at(-1, 2), NO_DESC_LEFT: 1, NO_DESC_RIGHT: 1 },
    { OUTAGE_ID: "OUT-004", SAT_NAME: "SAR-Y2", OUTAGE_REASON: "定期点検", START_TIME: at(2, 14), EXPECTED_END: at(3, 14), STOP_IMAGING: 1 },
  ].map((attributes) => ({ attributes })) });
}

export const scenes = [{
  shots: ["ana-12-mikage-parts"],
  run: () => board({ w: 1150, h: 920, base: "" }, async (page) => {
    await withData(page, [{ name: "観測", lang: "sql", text: KINDS, key: "OBJECTID" }]);
    const kind = await addPanel(page, "blankTree", "taxonomy");
    const levels = await addPanel(page, "blankTree", "taxonomy", { title: "分類（段ごとのボタン）", selector: { look: "levels" } });
    const sat = await addPanel(page, "blankTree", "satellite");
    await table(page, "t", "観測", "観測記録", 'SELECT KIND AS 種別, OBJECT_NAME AS 名前, IMAGE_TIME AS 撮像日時, SATELLITE AS 衛星 FROM "観測"');
    await arrange(page, { [kind]: [0, 0, 4, 8], [levels]: [4, 0, 5, 4], [sat]: [9, 0, 3, 8], t: [4, 4, 5, 4] });
    await finish(page, "観測（分類・衛星で絞り込み）");
    await named(page, kind, "コンテナ船");
    await check(page, kind, "支援船");
    await check(page, kind, "コンテナ船");
    const level = (n) => panel(page, levels).locator("[role=group]").nth(n).locator("button");
    for (const [n, name] of [[0, "船舶"], [1, "支援船"], [2, "〇〇級"]]) { await level(n).filter({ hasText: name }).first().click(); await settled(page); }
    await check(page, sat, "SAR");
    await sleep(800);
    await snap(page, "ana-12-mikage-parts");
  }),
}, {
  shots: ["ana-13-mikage-places"],
  run: () => board({ w: 1150, h: 920, base: "" }, async (page) => {
    await withData(page, [{ name: "観測", lang: "sql", text: PLACES, key: "OBJECTID" }]);
    const area = await addPanel(page, "blankTree", "area");
    const team = await addPanel(page, "blankTree", "team", { selector: { column: "OBSERVER", by: "person" } });
    const event = await addPanel(page, "blankTree", "event", { selector: { by: "period", time: "IMAGE_TIME", shape: "SHAPE" } });
    await table(page, "t", "観測", "観測記録", 'SELECT OBS_ID AS 記録ID, IMAGE_TIME AS 撮像日時, NAMED_AREA_ID AS 管理番号, OBSERVER AS 記録者, REQUEST_GROUP AS チーム FROM "観測"');
    await arrange(page, { [area]: [0, 0, 4, 8], [team]: [4, 0, 4, 4], [event]: [8, 0, 4, 4], t: [4, 4, 8, 4] });
    await finish(page, "観測（地域・チーム・イベントで絞り込み）");
    await named(page, area, "横須賀港");
    await named(page, team, "第1班");
    await check(page, area, "横須賀港");
    await check(page, team, "第1班");
    await sleep(800);
    await snap(page, "ana-13-mikage-places");
  }),
}, {
  shots: ["ana-15-mikage-obs"],
  run: () => board({ w: 1150, h: 920 }, async (page) => {
    await withData(page, [{ name: "観測", lang: "sql", text: MOVES, key: "OBS_ID" }]);
    const moves = await addPanel(page, "blankObs", "presence");
    const card = await addPanel(page, "blankObs", "card");
    const map = await addPanel(page, "blankObsMap");
    await arrange(page, { [moves]: [0, 0, 8, 4], [map]: [0, 4, 8, 4], [card]: [8, 0, 4, 8] }, { [map]: { mapOpts: { popup: true, legend: true, scale: true, follow: true } } });
    await finish(page, "観測記録の動静");
    await panel(page, moves).locator(".presenceName", { hasText: "しらせ" }).click();
    await settled(page);
    await sleep(1500);
    for (let i = 0; i < 2; i++) { await panel(page, map).locator(".ol-zoom-in").click(); await sleep(600); }
    await tiles(page, 2000);
    await snap(page, "ana-15-mikage-obs");
  }),
}, {
  shots: ["ana-26-master-cards"],
  run: () => board({ w: 1330, h: 966, base: "" }, async (page) => {
    await page.evaluate(() => window.__analysis.dash.create([], [], [], {}));
    const org = await addMenu(page, "addMasterCard", "addMasterCard-org");
    const area = await addMenu(page, "addMasterCard", "addMasterCard-area");
    await panel(page, area).locator(".masterCard").first().waitFor({ timeout: 60_000 });
    await loaded(page);
    const tree = await addPanel(page, "blankTree", "org");
    await arrange(page, { [tree]: [0, 0, 3, 11], [org]: [3, 0, 9, 4], [area]: [3, 4, 9, 7] });
    await named(page, tree, "サンプル海軍");
    await check(page, tree, "サンプル海軍");
    await sleep(2500);
    await snap(page, "ana-26-master-cards");
  }),
}, {
  shots: ["ana-24-overlays-dialog", "ana-24-overlays"],
  run: ({ want }) => board({ w: 1240, h: 860, base: "", before: reviews }, async (page, m) => {
    await page.evaluate(() => window.__analysis.dash.create([], [], [], {}));
    await page.locator("#dashAddPanel").click();
    await page.locator("#addOverlays").click();
    await page.locator("#overlayPresets").waitFor();
    await page.locator("#overlay-request").click();
    await page.locator("#overlayWebMap").fill(`http://127.0.0.1:${m.port}/arcgis/home/item.html?id=6d1c0f3e2b8a4c7e9f0a1b2c3d4e5f60`);
    await page.locator("#overlayWebMapRead").click();
    await page.locator("#overlayWebLayers").waitFor();
    await sleep(500);
    if (want("ana-24-overlays-dialog")) await snap(page, "ana-24-overlays-dialog", { of: "[role=dialog]", width: 420 });
    if (!want("ana-24-overlays")) return;
    await page.locator("#overlayAdd").click();
    await page.locator("#overlayPresets").waitFor({ state: "detached" });
    const [id] = await page.evaluate(() => window.__analysis.dash.layout.peek().panels.map((p) => p.id));
    await arrange(page, { [id]: [0, 0, 12, 9] });
    await finish(page, "港のまわり");
    await sleep(2500);
    await snap(page, "ana-24-overlays", { of: panel(page, id) });
  }),
}, {
  shots: ["ana-14-satellites"],
  run: () => board({ w: 1500, h: 1200, now: Date.parse(`${dayAgo(0)}T05:20:00+09:00`) }, async (page) => {
    await template(page, "satellites");
    await named(page, "t1", "OPT-X");
    await finish(page, "衛星の今の位置", "衛星カタログの衛星の今の位置・今見える範囲・先 60 分の軌道・TLE の元期");
    await tiles(page, 6000);
    await snap(page, "ana-14-satellites");
  }),
}, {
  shots: ["ana-16-sat-status"],
  run: () => board({ w: 1100, h: 880, base: "", before: async (m) => { thumbnails(m); await outages(m); } }, async (page) => {
    await template(page, "satellites");
    await named(page, "t1", "OPT-X");
    await settled(page);
    const status = await addMenu(page, "addSatStatus");
    await panel(page, status).locator(".satRow").first().waitFor({ timeout: 60_000 });
    const cards = await addMenu(page, "addImageCards");
    await panel(page, cards).locator("article.imageCard").first().waitFor({ timeout: 60_000 });
    await arrange(page, { t1: [0, 0, 5, 3], [status]: [0, 3, 5, 8], [cards]: [5, 0, 7, 11] });
    await finish(page, "衛星の状況と新しい画像", "衛星ごとの稼働・制限あり・撮像停止と、画像カタログの新しい画像");
    const card = panel(page, cards).locator("article.imageCard").nth(2);
    await card.locator("button.markDone").click();
    await card.locator(".doneBadge").waitFor();
    await panel(page, status).locator(".satShots").first().waitFor({ timeout: 60_000 });
    await sleep(2000);
    await snap(page, "ana-16-sat-status");
  }),
}];
