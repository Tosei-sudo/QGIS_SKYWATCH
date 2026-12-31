// ダッシュボードの観測記録の部品: 対象物の流れ・分析の 4 つ・可動部の平面図・分類体系の棚卸し・AI教師データの書き出し。
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { P, dashboard, settled, sleep } from "../lib.mjs";
import { addMenu, addPanel, arrange, board, choose, dayAgo, finish, panel, setting, snap, template, withData } from "../boards.mjs";

const DAY = 86400_000;
const TODAY = dayAgo(0);
/** 画像カタログの見本の画像（撮像日時・写っている船）。 */
const plansOf = (m) => JSON.parse(readFileSync(join(m.data, "files", "catalog", "images.json"), "utf-8"));
const rowsOf = async (m, layer, where = "1=1") => (await (await fetch(`${m.rest}/${layer}/query?${new URLSearchParams({ where, outFields: "*", outSR: "4326", resultRecordCount: "5000", f: "json" })}`)).json()).features;

// ---- 対象物の流れ ----------------------------------------------------------------------------------------

const sq = (v) => (v === null ? "NULL" : typeof v === "number" ? String(v) : `'${v.replace(/'/g, "''")}'`);
/** 最初の画像の船 1・2 の記録と、残りの 5 枚の記録（1 つは雲で不可、写っていないものは消失）。 */
function flowSql(plans) {
  const thing = (n) => `00000000-0000-0000-0000-${String(n + 1).padStart(12, "0")}`;
  const jst = (ms) => new Date(ms + 9 * 3600_000).toISOString().slice(0, 19).replace("T", " ");
  const cols = "OBS_ID, OBJECT_ID, OBJECT_NAME, KIND, IMAGE_ID, IMAGE_NAME, IMAGE_TIME, PRESENT, UNSEEN_REASON, ACTIVITY, LENGTH_M, WIDTH_M, HEADING, SATELLITE, SHAPE";
  const parts = [`SELECT ${cols} FROM TBL_OBSERVATION WHERE IMAGE_ID = ${sq(plans[0].id)} AND OBJECT_ID IN (${[thing(0), thing(1)].map(sq).join(", ")})`];
  for (const n of [0, 1]) {
    let last = plans[0].ships.find((s) => s.n === n);
    plans.slice(1).forEach((p, k) => {
      const ship = p.ships.find((s) => s.n === n), cloud = n === 0 && k === 1;
      if (ship && !cloud) last = ship;
      const at = ship ?? last;
      parts.push(`SELECT ${[`F-${n}-${k + 1}`, thing(n), `船舶-${n + 1}`, n === 0 ? "船舶 > 貨物船" : "船舶 > 支援船", p.id, `${p.id}.tif`, jst(p.acquired), cloud ? null : ship ? 1 : 0, cloud ? "雲" : null,
        ship && !cloud ? (k % 2 ? "航行" : "停泊") : null, at.length, at.width, Math.round(at.heading * 10) / 10, p.satellite, `POINT (${at.lon.toFixed(7)} ${at.lat.toFixed(7)})`].map(sq).join(", ")}`);
    });
  }
  return parts.join("\nUNION ALL ");
}

// ---- 分析の 4 つと可動部 ----------------------------------------------------------------------------------

/** 8 個体 × 30 日（今日まで）と、さまよい丸（今日だけ約 23 km 先）・るすばん丸（9 日前から記録なし）・あたらし丸（3 日前から）。 */
const MOVES = `WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 239), e(j) AS (SELECT 0 UNION ALL SELECT j + 1 FROM e WHERE j < 29), v AS (SELECT i, i % 8 + 1 AS k, i / 8 AS d FROM n)
SELECT i + 1 AS OBJECTID, 'OBS-' || (i + 1) AS OBS_ID, CASE WHEN k <= 5 THEN 'M-' || k END AS MEMBER_ID, 'T-' || k AS OBJECT_ID,
  CASE k WHEN 1 THEN 'あさひ丸' WHEN 2 THEN 'しらせ' WHEN 3 THEN '第三海洋丸' WHEN 4 THEN 'はやぶさ' WHEN 5 THEN 'みずほ' WHEN 6 THEN '貨物船-6' WHEN 7 THEN '支援船-7' ELSE '哨戒機-8' END AS OBJECT_NAME,
  CASE WHEN k IN (1, 3, 6) THEN '船舶 > 貨物船' WHEN k IN (2, 5, 7) THEN '船舶 > 支援船' ELSE '航空機 > 哨戒機' END AS KIND,
  strftime('%Y-%m-%d 10:00:00', '${TODAY}', '-' || (29 - d) || ' days') AS IMAGE_TIME,
  CASE WHEN d % 9 = k % 9 THEN NULL WHEN (d + 2 * k) % 7 IN (5, 6) THEN 0 ELSE 1 END AS PRESENT, CASE WHEN d % 9 = k % 9 THEN '雲' END AS UNSEEN_REASON,
  CASE WHEN d % 9 = k % 9 OR (d + 2 * k) % 7 IN (5, 6) THEN NULL WHEN (d + k) % 3 = 1 THEN '停泊' ELSE '航行' END AS ACTIVITY,
  printf('POINT (%.5f %.5f)', 139.65 + (k % 4) * 0.006 + (d % 5) * 0.0004, 35.29 + (k / 4) * 0.005 + (d % 3) * 0.0003) AS SHAPE
FROM v WHERE (d + k) % 3 != 0
UNION ALL SELECT 1000 + j, 'OBS-W' || j, NULL, 'T-W', 'さまよい丸', '船舶 > 貨物船', strftime('%Y-%m-%d 09:00:00', '${TODAY}', '-' || (29 - j) || ' days'), 1, NULL, '停泊', CASE WHEN j = 29 THEN 'POINT (139.95 35.3)' ELSE printf('POINT (%.5f 35.3)', 139.7 + (j % 3) * 0.0005) END FROM e
UNION ALL SELECT 2000 + j, 'OBS-R' || j, NULL, 'T-R', 'るすばん丸', '船舶 > 支援船', strftime('%Y-%m-%d 09:00:00', '${TODAY}', '-' || (29 - j) || ' days'), 1, NULL, '停泊', 'POINT (139.66 35.29)' FROM e WHERE j <= 20
UNION ALL SELECT 3000 + j, 'OBS-N' || j, NULL, 'T-N', 'あたらし丸', '船舶 > 支援船', strftime('%Y-%m-%d 09:00:00', '${TODAY}', '-' || (29 - j) || ' days'), 1, NULL, '航行', 'POINT (139.67 35.29)' FROM e WHERE j >= 27`;
/** 貨物船（k = 1・3・6）の在の記録。d は 0 が 29 日前。 */
const seen = Array.from({ length: 30 }, (_, d) => [1, 3, 6].map((k) => ({ id: `OBS-${d * 8 + k}`, k, d }))).flat()
  .filter(({ k, d }) => !((d + k) % 3 === 0 || d % 9 === k % 9 || [5, 6].includes((d + 2 * k) % 7)));
/** 貨物船の平面図と、記録ごとの可動部の値を書く。 */
async function writeParts(m, plan, values) {
  const [tax] = await rowsOf(m, "Observations/FeatureServer/1", "PATH = '船舶 > 貨物船'");
  await m.edit("Observations/FeatureServer/1", { updates: [{ attributes: { OBJECTID: tax.attributes.OBJECTID, PART_PLAN: JSON.stringify(plan) } }] });
  await m.edit("Observations/FeatureServer/4", { adds: seen.flatMap((x) => values(x).map(([id, name, state, angle = null]) => ({ attributes: { OBS_ID: x.id, PART_ID: id, PART_NAME: name, PART_STATE: state, PART_ANGLE: angle } }))) });
}
const lastOf = (k) => seen.filter((x) => x.k === k).at(-1);
const hatchAndCrane = (m) => writeParts(m, { outline: [[0, 0], [300, 0], [300, 100], [0, 100]], parts: [
  { id: "hatch", name: "ハッチ", states: ["開", "閉"], at: [100, 20, 60, 60] }, { id: "crane", name: "クレーン", shape: "turn", at: [220, 50, 60] },
] }, (x) => [
  ["hatch", "ハッチ", x === lastOf(1) ? "閉" : x.k === 6 ? (x.d % 4 < 2 ? "開" : "閉") : x.d < 20 ? "閉" : "開"],
  ...(x.k !== 3 ? [["crane", "クレーン", null, x === lastOf(1) ? 90 : x.k === 6 ? (x.d % 2) * 45 : 0]] : []),
]);
const cargoShip = (m) => writeParts(m, { outline: [[0, 5], [5, 0], [205, 0], [243, 6], [273, 21], [292, 38], [300, 50], [292, 62], [273, 79], [243, 94], [205, 100], [5, 100], [0, 95]], parts: [
  { id: "house", name: "居住区", at: [8, 22, 30, 56] },
  ...[50, 88, 126, 164].map((x, k) => ({ id: `h${k + 1}`, name: `ハッチ ${k + 1}`, states: ["開", "閉", "半開"], at: [x, 28, 31, 44] })),
  { id: "ramp", name: "ランプ", states: ["上げ", "下げ"], at: [96, 88, 52, 12] }, { id: "crane", name: "クレーン", shape: "turn", states: ["起立", "伏せ"], at: [214, 50, 50] },
] }, ({ k, d }) => {
  const n = d % 6;
  return [
    ...[1, 2, 3, 4].filter((h) => !(k === 3 && h === 3)).map((h) => [`h${h}`, `ハッチ ${h}`, h <= n - 1 ? "開" : h === n && k === 6 ? "半開" : "閉"]),
    ["ramp", "ランプ", n >= 4 ? "下げ" : "上げ"], ...(k !== 3 || n % 2 ? [["crane", "クレーン", n >= 2 ? "起立" : "伏せ", n >= 2 ? n * 35 : 0]] : []),
  ];
});

// ---- 分類体系の棚卸し ------------------------------------------------------------------------------------

const PEOPLE = [["suzuki", "鈴木", "海上班"], ["sato", "佐藤", "海上班"], ["tanaka", "田中", "航空班"], ["ito", "伊藤", "陸上班"], ["mori", "森", "施設班"]];
const [SEA, AIR, LAND, SITE] = [["鈴木", "佐藤"], ["田中"], ["伊藤"], ["森"]];
/** 分類, 追加した人, 追加から何日, 記録の数, 最後の記録は何日前, 使う人。増えて散らかった分類体系の見本。 */
const CLASSES = [
  ["船舶", "suzuki", 640, 0, 0, SEA], ["船舶 > 貨物船", "suzuki", 640, 210, 0, [...SEA, ...LAND]], ["船舶 > 貨物船 > コンテナ船", "suzuki", 640, 92, 1, SEA], ["船舶 > 貨物船 > ばら積み船", "sato", 500, 41, 6, SEA],
  ["船舶 > コンテナー船", "ito", 95, 7, 30, LAND], ["船舶 > 貨物船（一般）", "tanaka", 120, 5, 48, AIR], ["船舶 > 支援船", "suzuki", 640, 88, 2, SEA], ["船舶 > 支援船 > 〇〇級", "suzuki", 640, 34, 4, SEA],
  ["船舶 > 作業支援船", "mori", 70, 3, 41, SITE], ["船舶 > タンカー", "suzuki", 610, 77, 1, SEA], ["船舶 > LNG タンカー", "sato", 210, 12, 18, SEA], ["船舶 > 漁船", "sato", 560, 19, 410, SEA], ["船舶 > 遊漁船", "ito", 160, 0, 0, SEA],
  ["船舶 > 台船", "mori", 180, 14, 22, SITE], ["船舶 > 横須賀の船", "tanaka", 150, 2, 133, AIR], ["船舶 > その他", "suzuki", 640, 16, 9, SEA],
  ["航空機", "suzuki", 640, 0, 0, AIR], ["航空機 > 輸送機", "tanaka", 620, 96, 1, [...AIR, ...SEA]], ["航空機 > 大型輸送機", "tanaka", 330, 28, 12, AIR], ["航空機 > 回転翼機", "tanaka", 620, 61, 3, AIR], ["航空機 > ヘリコプター", "ito", 140, 22, 15, LAND],
  ["航空機 > ヘリコプタ", "mori", 60, 4, 21, SITE], ["航空機 > 哨戒機", "tanaka", 620, 37, 5, AIR], ["航空機 > グライダー", "tanaka", 400, 0, 0, AIR], ["航空機 > 無人機", "sato", 25, 0, 0, SEA], ["航空機 > 不明機", "ito", 300, 6, 380, LAND],
  ["車両", "ito", 640, 0, 0, LAND], ["車両 > 大型車両", "ito", 600, 120, 0, [...LAND, ...SITE]], ["車両 > トラック", "ito", 600, 84, 2, LAND], ["車両 > 大型トラック", "mori", 200, 31, 8, SITE], ["車両 > トラック（大型）", "sato", 110, 9, 37, SEA],
  ["車両 > クレーン車", "mori", 420, 26, 11, SITE], ["車両 > トレーラー", "ito", 580, 18, 118, LAND], ["車両 > バス", "ito", 580, 3, 520, LAND], ["車両 > 作業中の車両", "sato", 130, 1, 102, SEA], ["車両 > その他", "ito", 600, 12, 14, LAND],
  ["建物", "mori", 640, 0, 0, SITE], ["建物 > 倉庫", "mori", 600, 58, 4, SITE], ["建物 > 大型倉庫", "mori", 240, 8, 95, SITE], ["建物 > 格納庫", "tanaka", 540, 40, 7, [...AIR, ...SITE]], ["建物 > クレーン", "sato", 320, 0, 0, SITE], ["建物 > 仮設の建物", "ito", 90, 0, 0, LAND],
  ["その他", "suzuki", 640, 5, 60, [...SEA, ...AIR, ...LAND, ...SITE]],
];
const LISTED = { 船舶: "停止: 停泊、錨泊、接岸、移動: 航行、入港、出港、作業: 荷役、補給、漂泊", 航空機: "駐機,離陸,着陸,整備,給油", 車両: "駐車,移動,集積,積込み,積み下ろし", 建物: "工事,完成,解体" };
/** 記録の活動と重み（「停泊中」などは手入力の言葉）。 */
const USED = { 船舶: { 停泊: 40, 航行: 22, 荷役: 14, 入港: 8, 出港: 8, 接岸: 5, 停泊中: 6, 荷役中: 3, 係留: 4, 錨泊: 3 }, 航空機: { 駐機: 50, 離陸: 8, 着陸: 7, 整備: 9, 駐機中: 5, エンジン始動: 1 },
  車両: { 駐車: 40, 移動: 20, 集積: 12, 積込み: 6, 積込: 3, 移動中: 4, 待機: 5 }, 建物: { 工事: 12, 完成: 14, 工事中: 6, 増築: 2 }, その他: { "": 1 } };
/** 2 年分の観測記録と分類体系に入れ替え、利用者の表を足す（乱数は毎回同じ）。 */
async function messyTaxonomy(m) {
  let seed = 12;
  const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  const oneOf = (list, weight) => { let x = rnd() * list.reduce((a, _, i) => a + weight(i), 0); return list.find((_, i) => (x -= weight(i)) < 0) ?? list[0]; };
  const now = Date.now(), idOf = (i) => `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`;
  const [TAX, OBS] = ["Observations/FeatureServer/1", "Observations/FeatureServer/0"];
  const [old, had] = [await rowsOf(m, TAX), await rowsOf(m, OBS)];
  const clear = async (layer, rows) => { await fetch(`${m.rest}/${layer}/applyEdits`, { method: "POST", body: new URLSearchParams({ f: "json", deletes: rows.map((f) => f.attributes.OBJECTID).join(",") }) }); };
  await clear(TAX, old);
  await m.edit(TAX, { adds: CLASSES.map(([path, by, ago], i) => ({ attributes: { PATH: path, CLASS_ID: idOf(i), LEVELS: ["船舶", "航空機"].includes(path) ? "大分類,種別,級" : "", ACTIVITIES: LISTED[path] ?? "", SORT_ORDER: i, CREATED_USER: by, CREATED_DATE: now - ago * DAY } })) });
  await clear(OBS, had);
  const adds = CLASSES.flatMap(([path, , ago, n, last, who], i) => Array.from({ length: n }, (_, k) => {
    const acts = Object.entries(USED[path.split(" > ")[0]]);
    const t = Math.round(now - (k === 0 ? last : last + rnd() ** 1.6 * Math.max(1, Math.min(ago, 700) - last)) * DAY - rnd() * DAY / 3);
    return { attributes: { OBS_ID: `R-${i}-${k}`, IMAGE_ID: `IMG-${Math.floor(t / DAY)}`, IMAGE_NAME: `IMG-${Math.floor(t / DAY)}.tif`, IMAGE_TIME: t - DAY / 6, CREATED_AT: t, UPDATED_AT: t, OBJECT_ID: `O-${i}-${k}`, OBJECT_NAME: `${path.split(" > ").at(-1)} ${k % 9 + 1}`,
      KIND: path, CLASS_ID: idOf(i), ACTIVITY: oneOf(acts, (a) => acts[a][1])[0], PRESENT: 1, CONFIDENCE: rnd() < 0.5 ? "確定" : "推定", OBSERVER: oneOf(who, (a) => (a ? 1 : 4)), LENGTH_M: Math.round(80 + rnd() * 1200) / 10, HEADING: Math.floor(rnd() * 360),
      SATELLITE: rnd() < 0.5 ? "OPT-X1" : "SAR-Y1" }, geometry: { x: 139.6 + rnd() * 0.3, y: 35.2 + rnd() * 0.4 } };
  }));
  for (let i = 0; i < adds.length; i += 500) await m.edit(OBS, { adds: adds.slice(i, i + 500) });
  setting(m, undefined, { users: `${m.rest}/Users/FeatureServer/0` });
}
/** 利用者の表（主たるチーム・記録者名）の定義のファイル。 */
function usersFile() {
  const path = join(process.env.TMPDIR || "/tmp", "mikage-shots-users.json");
  const fields = Object.fromEntries(["USER_NAME", "PRIMARY_TEAM", "PRIMARY_TEAM_ID", "RECORDER_NAME", "CREATED_USER", "UPDATED_USER"].map((x) => [x, "string"]).concat([["CREATED_DATE", "date"], ["UPDATED_DATE", "date"]]));
  writeFileSync(path, JSON.stringify({ services: [{ name: "Users", layers: [{ id: 0, name: "利用者", fields, features: PEOPLE.map(([u, n, t]) => ({ attributes: { USER_NAME: u, RECORDER_NAME: n, PRIMARY_TEAM: t } })) }] }] }));
  return path;
}

// ---- AI教師データの書き出し ------------------------------------------------------------------------------

/** 残りの画像の船も記録し、衛星の名前を画像に合わせる。 */
async function moreRecords(m) {
  const OBS = "Observations/FeatureServer/0", plans = plansOf(m), had = await rowsOf(m, OBS);
  const { OBJECTID: _, ...base } = had.find((f) => f.attributes.IMAGE_ID === plans[0].id && f.attributes.PRESENT === 1).attributes;
  const kinds = ["船舶 > 貨物船", "船舶 > 支援船", "船舶 > タンカー", "航空機 > 輸送機", "船舶 > 貨物船", "車両 > 大型車両"];
  await m.edit(OBS, {
    adds: plans.slice(1).flatMap((p, k) => p.ships.map((s) => ({ attributes: { ...base, OBS_ID: `T-${k}-${s.n}`, OBJECT_ID: `TO-${s.n}`, OBJECT_NAME: "", KIND: kinds[s.n % kinds.length], CLASS_ID: null, MEMBER_ID: null, IMAGE_ID: p.id, IMAGE_NAME: `${p.id}.tif`,
      IMAGE_TIME: p.acquired, SATELLITE: p.satellite, LENGTH_M: s.length, WIDTH_M: s.width, HEADING: s.heading, PIXEL_X: null, PIXEL_Y: null, IMAGE_FILE: null, IMAGE_FILE_NAME: null }, geometry: { x: s.lon, y: s.lat } }))),
    updates: had.map((f) => ({ attributes: { OBJECTID: f.attributes.OBJECTID, SATELLITE: plans.find((p) => p.id === f.attributes.IMAGE_ID)?.satellite ?? "OPT-X1" } })),
  });
}

export const scenes = [{
  shots: ["ana-25-obs-flow"],
  run: () => board({ w: 1280, h: 640, base: "" }, async (page, m) => {
    await dashboard(page, { title: "対象物の流れ", editing: true, data: [{ name: "観測", lang: "sql", text: flowSql(plansOf(m).slice(0, 6)), key: "OBS_ID" }], panels: [
      P("names", "table", "対象物", [0, 0, 4, 9], { data: "観測", text: 'SELECT OBJECT_NAME, KIND, COUNT(*) AS 記録 FROM "観測" GROUP BY 1, 2 ORDER BY 1' }),
    ] });
    const flow = await addMenu(page, "addView-obs_flow");
    await arrange(page, { names: [0, 0, 4, 9], [flow]: [4, 0, 8, 9] });
    await finish(page, "対象物の流れ");
    const row = (n) => panel(page, "names").locator("tbody tr[data-row]").nth(n);
    await row(0).click();
    await settled(page);
    await row(1).click({ modifiers: ["Control"] });
    await page.waitForFunction(() => document.querySelectorAll("[data-part=obs_flow] .flowChip img").length >= 11, null, { timeout: 60_000 }).catch(() => {});
    await sleep(1000);
    await panel(page, flow).locator(".flowThing").last().locator(".flowChip[data-state=消失]").first().click({ modifiers: ["Control"] });
    await sleep(1200);
    await snap(page, "ana-25-obs-flow", { of: { x: 0, y: 48, width: 1280, height: 592 } });
  }),
}, {
  shots: ["ana-23-obs-analysis"],
  run: () => board({ w: 1120, h: 950, base: "", before: hatchAndCrane }, async (page) => {
    await withData(page, [{ name: "観測", lang: "sql", text: MOVES, key: "OBS_ID" }]);
    const ids = [];
    for (const k of ["obsTrend", "obsChange", "obsUnusual", "obsParts"]) ids.push(await addPanel(page, "blankObs", k));
    await arrange(page, { [ids[0]]: [0, 0, 6, 5], [ids[1]]: [6, 0, 6, 5], [ids[2]]: [0, 5, 5, 5], [ids[3]]: [5, 5, 7, 5] });
    await finish(page, "観測記録の分析");
    await page.locator(".partsNow").waitFor({ timeout: 30_000 });
    await sleep(1500);
    await snap(page, "ana-23-obs-analysis", { of: ".dashGrid" });
  }),
}, {
  shots: ["ana-32-parts-plan"],
  run: () => board({ w: 1000, h: 1000, base: "", before: cargoShip }, async (page) => {
    await withData(page, [{ name: "観測", lang: "sql", text: MOVES, key: "OBS_ID" }]);
    const moves = await addPanel(page, "blankObs", "presence");
    const parts = await addPanel(page, "blankObs", "obsParts", { obs: { parts: { kind: "", part: "", unit: "day", view: "plan" } } });
    await arrange(page, { [moves]: [0, 0, 12, 5], [parts]: [0, 5, 12, 6] });
    await finish(page, "可動部の平面図");
    await panel(page, parts).locator(".planGrid").waitFor({ timeout: 30_000 });
    await panel(page, moves).locator("tr[data-who]", { hasText: "あさひ丸" }).locator("td button").nth(-5).click();
    await settled(page);
    await sleep(1000);
    await snap(page, "ana-32-parts-plan", { of: panel(page, parts) });
  }),
}, {
  shots: ["ana-47-taxonomy-review"],
  run: () => board({ w: 1240, h: 913, base: "", mock: { args: ["--services", usersFile()] }, before: messyTaxonomy }, async (page) => {
    await template(page, "taxonomyReview");
    const { title, description } = await page.evaluate(() => { const i = window.__analysis.dash.item.value; return { title: i.title, description: i.description }; });
    await finish(page, title, description);
    await snap(page, "ana-47-taxonomy-review", { of: { x: 0, y: 48, width: 1240, height: 786 } });
  }),
}, {
  shots: ["ana-46-teach-export"],
  run: () => board({ w: 1230, h: 980, base: "", before: moreRecords }, async (page) => {
    await template(page, "teachData");
    const { title, description } = await page.evaluate(() => { const i = window.__analysis.dash.item.value; return { title: i.title, description: i.description }; });
    await finish(page, title, description);
    await choose(page, "t1", { list: ["船舶"] });
    await panel(page, "t2").locator("[role=checkbox]").first().click();
    await settled(page);
    const list = panel(page, "t3");
    await list.locator("[role=checkbox]").first().click();
    await list.locator(".teachImage td:nth-child(2)").first().click();
    await sleep(3500);
    const [file] = await Promise.all([page.waitForEvent("download", { timeout: 60_000 }), list.locator(".teachSave").click()]);
    await file.delete();
    await list.locator(".teachDone").waitFor();
    await sleep(1500);
    await snap(page, "ana-46-teach-export");
  }),
}];
