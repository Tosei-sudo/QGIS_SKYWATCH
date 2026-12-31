// 上限シミュレーション・予定のカレンダー・タイムライン・ガントチャート・撮像依頼の流れ・空間分析とネットワーク図。
import { shoot } from "../lib.mjs";
import { DAY, add, around, arrange, blank, box, calm, dayOf, panel, part, scene, settled, sleep, today } from "../plan-boards.mjs";

const H = 3_600_000, MIN = 60_000;
/** 撮像依頼 1 件（足りない欄は既定）。 */
const request = (id, name, x, y, patch = {}) => ({ attributes: {
  REQ_ID: id, REQ_NAME: name, REQUEST_GROUP: "第1班", CATEGORY: "臨時", ACHIEVE: "期間内1回", REPEAT: "", STATUS: "有効", PRIORITY: 300, BOOST: 0, KIND: "光学", SERIES: "",
  LOOK_SIDE: "任意", ORBIT_DIR: "任意", TIME_OF_DAY: "任意", SHAPE_KIND: "範囲", REQUESTER: "suzuki", CREATED_AT: today() - 20 * DAY, UPDATED_AT: today() - 3 * DAY, ...patch }, geometry: box(x - 0.02, y - 0.02, 0.04) });
/** 「パネルを追加」のタイムラインのメニューから足す。 */
async function addTimeline(page, id) {
  const n = await page.locator("section[data-panel]").count();
  await page.locator("#dashAddPanel").click();
  await page.locator("#addTimeline").hover();
  await page.locator(`#addTimeline-${id}`).click();
  await page.waitForFunction((n) => document.querySelectorAll("section[data-panel]").length > n && !document.querySelector("[role=menu]"), n, { timeout: 60_000 });
  await settled(page);
}
/** パネルを足した順に並べる（[x, y, 幅, 高さ] の並び）。 */
const places = (page, at) => page.evaluate((at) => {
  const d = window.__analysis.dash;
  d.layout.value = { ...d.layout.value, panels: d.layout.value.panels.map((p, i) => { const [x, y, w, h] = at[i]; return { ...p, x, y, w, h }; }) };
}, at);

// 期限の近い「期間内1回」が東京湾・大阪湾・九州に集まり、1 日の件数上限で取り合う: id, 名前, 達成, 経度, 緯度, 優先度, 種類, 班, 期限（今日から何日）[, 時間帯]
const CAPPED = [
  ["千葉港 岸壁", 0, 140.08, 35.58, 520, "光学", 1, 3], ["富津 臨時", 0, 139.82, 35.3, 300, "光学", 2, 2], ["観音崎 定点", 1, 139.74, 35.25, 500, "光学", 2, 14],
  ["館山 定点", 1, 139.85, 34.98, 600, "SAR", 1, 14], ["羽田沖 臨時", 0, 139.8, 35.53, 400, "光学", 2, 3], ["東京湾 夜間 臨時", 0, 139.78, 35.45, 300, "光学", 1, 4, "夜"],
  ["稚内港 臨時", 0, 141.69, 45.41, 450, "光学", 2, 2], ["川崎 臨時", 0, 139.75, 35.5, 500, "光学", 1, 2], ["市原 臨時", 0, 140.05, 35.52, 600, "光学", 2, 2],
  ["横須賀 臨時", 0, 139.67, 35.29, 450, "光学", 1, 4], ["木更津 南 臨時", 0, 139.9, 35.36, 700, "光学", 2, 3], ["大阪港 臨時", 0, 135.43, 34.65, 350, "光学", 1, 5],
  ["神戸港 臨時", 0, 135.2, 34.68, 600, "光学", 2, 6], ["堺泉北 臨時", 0, 135.45, 34.55, 550, "SAR", 1, 4], ["佐世保 臨時", 0, 129.72, 33.16, 250, "光学", 2, 7],
  ["博多港 臨時", 0, 130.4, 33.61, 650, "SAR", 1, 5], ["那覇 臨時", 0, 127.68, 26.21, 800, "光学", 2, 9], ["釧路 定点", 1, 144.38, 42.98, 650, "SAR", 1, 14],
  ["苫小牧 臨時", 0, 141.62, 42.63, 500, "光学", 2, 8], ["新潟港 臨時", 0, 139.05, 37.95, 450, "SAR", 1, 10],
];

/** 個体の確認 240 点（9 個体・60 画像・60 日）。後の 4 週は湾の中ほどに集まる。 */
const SIGHTINGS = `WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 239),
names(k, name) AS (VALUES (0, 'いずも'), (1, 'かが'), (2, 'こんごう'), (3, 'きりしま'), (4, 'くにさき'), (5, 'うらが'), (6, 'おおすみ'), (7, 'しもきた'), (8, 'ときわ')),
r AS (SELECT i, i / 4 AS img, CASE WHEN i % 4 < 3 THEN (i / 4 % 3) * 3 + (i * 7) % 3 ELSE (i / 4 * 7 + 2) % 9 END AS who, (i % 4 < 2 AND i >= 136) AS near FROM n)
SELECT printf('OBS-%03d', i) AS OBS_ID, name AS "個体", printf('画像-%02d', img) AS IMAGE_ID, DATETIME(DATE(NOW()), (img - 60) || ' days', (3 + i % 4) || ' hours') AS IMAGE_TIME,
  139.68 + CASE WHEN near THEN 0.14 + ((i * 13) % 10) * 0.004 ELSE ((i * 37) % 101) * 0.0032 END AS LON,
  35.2 + CASE WHEN near THEN 0.13 + ((i * 7) % 10) * 0.003 ELSE ((i * 61) % 97) * 0.0032 END AS LAT
FROM r JOIN names ON k = who`;

export const scenes = [
  scene(["ana-24-limit-sim"], { w: 784, h: 1200 }, async (page, m) => {
    await m.edit("Requests/FeatureServer/0", { adds: CAPPED.map(([name, fixed, x, y, pr, kind, team, due, time = "任意"], k) => request(`CAP-L${k + 1}`, name, x, y, {
      MANAGEMENT_NO: `M-${k + 21}`, CATEGORY: fixed ? "定点" : "臨時", ACHIEVE: fixed ? "毎回" : "期間内1回", REPEAT: fixed ? "毎日" : "", PRIORITY: pr, KIND: kind, REQUEST_GROUP: `第${team}班`,
      TIME_OF_DAY: time, CLOUD_NO_GO: kind === "光学" ? 60 : null, START_AT: today() - 2 * DAY, END_AT: today() + due * DAY + 23 * H })) });
    await blank(page);
    await add(page, "addView-limit_sim", "addView-hard_requests");
    await arrange(page, { limit_sim: [0, 0, 12, 8], hard_requests: [0, 8, 12, 4] });
    await page.locator(".hardStatus").waitFor({ timeout: 90_000 });
    await page.locator(".limitSystems tr[data-system=MOCK-OPT] input[inputmode=numeric]").first().fill("1");
    await page.locator(".hardRequests input[type=checkbox]").check();
    await page.locator(".limitSim button[data-act=run]").click();
    await page.locator(".limitSimStatus").waitFor({ timeout: 90_000 });
    await calm(page);
    await shoot(page, "ana-24-limit-sim", { of: await around(page, [panel(page, "limit_sim"), panel(page, "hard_requests")]) });
  }),
  // 週の見え方は、撮る日の曜日によらず同じ並びにする（日曜からの日数で置く）
  { shots: ["ana-22-calendar"], run: async (how) => calendar.run(how) },
  scene(["ana-23-timeline"], { w: 1000, h: 800 }, async (page, m) => {
    const now = today();
    const reqs = [["千葉港 岸壁", "定点", "有効", -12, 20], ["館山 定点", "定点", "有効", -5, 25], ["富津 臨時", "臨時", "申請中", 1, 6], ["大洗 臨時", "臨時", "完了", -20, -3], ["勝浦 定点", "定点", "停止", -15, 12],
      ["下田 臨時", "臨時", "有効", -2, 3]];
    await m.edit("Requests/FeatureServer/0", { adds: reqs.map(([name, cat, st, a, b], k) => request(`TL-${k + 1}`, name, 139.8 + k * 0.1, 35.3, { CATEGORY: cat, STATUS: st, START_AT: now + a * DAY, END_AT: now + b * DAY })) });
    const sats = ["OPT-X1", "OPT-X2", "SAR-Y1"], shots = [];
    for (let d = -3; d <= 4; d++) for (const [i, p] of ["横須賀 定点", "千葉港 岸壁", "館山 定点", "木更津 臨時", "富津 臨時"].entries()) {
      if ((d + i) % 2) continue;
      const s = sats[(d + i + 9) % 3];
      shots.push({ attributes: { SHOT_ID: `SH-${shots.length + 1}`, RUN_ID: "capture", SATELLITE: s, PASS_TIME: now + d * DAY + (s.startsWith("SAR") ? 20.8 : 10.5) * H + i * 0.1 * H,
        REQ_NAMES: p, REQ_ID: `R${i}`, TARGET_DAY: "", SCENES: 1, CAPTURED: d < 0 ? "撮像済み" : "" } });
    }
    await m.edit("Requests/FeatureServer/3", { adds: shots });
    await m.edit("Satellites/FeatureServer/3", { adds: [["OPT-X1", "姿勢制御の不具合", -9, -6, null], ["SAR-Y1", "地上局の保守", -3, null, 2], ["OPT-X2", "センサーの温度異常", -1, null, null], ["SAR-Y2", "軌道制御", -14, -12, null]]
      .map(([s, r, a, rec, exp], k) => ({ attributes: { OUTAGE_ID: `OUT-${k + 1}`, SAT_NAME: s, OUTAGE_REASON: r, START_TIME: now + a * DAY + 3 * H, RECOVERED_AT: rec === null ? null : now + rec * DAY + 15 * H,
        EXPECTED_END: exp === null ? null : now + exp * DAY + 12 * H } })) });
    await blank(page);
    for (const id of ["shot", "outage", "request"]) await addTimeline(page, id);
    await places(page, [[0, 0, 12, 6], [0, 6, 6, 5], [6, 6, 6, 5]]);
    await settled(page);
    await calm(page);
    await shoot(page, "ana-23-timeline");
  }),
  scene(["ana-51-gantt"], { w: 800, h: 900 }, async (page, m) => {
    // 名前, 状態, 始まり・終わり（今日から何日）, [[日, 撮像済み, 判読済み], …]
    const plan = [
      ["羽田 臨時", "完了", -19, -7, [[-18, 0, 0], [-16, 1, 1], [-12, 1, 1]]],
      ["東京港 コンテナ埠頭", "有効", -17, 4, [[-16, 1, 1], [-13, 1, 1], [-9, 1, 1], [-5, 1, 0], [-1, 0, 0]]],
      ["千葉港 岸壁", "有効", -13, 9, [[-11, 1, 1], [-7, 1, 0], [-3, 0, 0], [2, 0, 0]]],
      ["横須賀 夜間", "有効", -7, 16, [[-4, 1, 0], [1, 0, 0], [8, 0, 0]]],
      ["羽田 駐機場", "申請中", 0, 19, []],
      ["羽田 駐機場", "有効", -5, 20, [[-2, 1, 1], [3, 0, 0]]],
    ];
    const reqs = [], runs = [], done = [];
    plan.forEach(([name, st, a, b, shots], n) => {
      const id = `GT-${n + 1}`, no = `M-${String(n + 10).padStart(4, "0")}`;
      reqs.push(request(id, name, 139.7 + n * 0.05, 35.3 + n * 0.05, { MANAGEMENT_NO: no, CATEGORY: "定点", STATUS: st, KIND: "任意", START_AT: today() + a * DAY, END_AT: today() + b * DAY }));
      shots.forEach(([d, cap, read], k) => {
        const t = today() + d * DAY, img = `IMG_${n}_${k}`;
        const base = { RUN_DATE: t - DAY, TARGET_DAY: dayOf(t), TARGET_DATE: t, REQ_ID: id, REQ_NAME: name, MANAGEMENT_NO: no, REQUEST_GROUP: "第1班", SCENES: 1 };
        runs.push({ attributes: { ...base, RUN_ID: `RUN-${n}-${k}`, SYSTEM: "MOCK-OPT", SATELLITE: "OPT-X1", RESULT: "採用", CAPTURED: cap ? "撮像済み" : d <= 0 ? "未撮像" : null, IMAGE_ID: cap ? img : null } });
        if (!k) runs.push({ attributes: { ...base, RUN_ID: `RUN-${n}-${k}-S`, SYSTEM: "MOCK-SAR", SATELLITE: "SAR-Y1", RESULT: "見送り", REASON: "順位" } });
        if (read) done.push({ attributes: { IMAGE_ID: img, SENSOR: "OPT-X1", IMAGE_TIME: t, DONE_USER: "suzuki", DONE_AT: t + DAY + 10 * H } });
      });
    });
    await m.edit("Requests/FeatureServer/0", { adds: reqs });
    await m.edit("Requests/FeatureServer/1", { adds: runs });
    await m.edit("Work/FeatureServer/3", { adds: done });
    await blank(page);
    await addTimeline(page, "steps");
    await places(page, [[0, 0, 12, 9]]);
    await settled(page);
    await arrange(page, {});
    await calm(page);
    await shoot(page, "ana-51-gantt", { of: "section[data-panel]" });
  }),
  scene(["ana-25-funnel"], { w: 1000, h: 800 }, async (page, m) => {
    // 依頼 24 件の進み: 0 依頼だけ、1 撮像、2 画像、3 判読、4 通報
    const stages = [4, 4, 3, 3, 3, 2, 2, 1, 1, 0, 3, 2, 4, 3, 2, 1, 1, 0, 0, 3, 3, 2, 0, 4];
    const spots = ["千葉港", "東京港", "羽田", "川崎", "館山", "富津", "勝浦", "大洗"];
    const reqs = [], runs = [], done = [], obs = [], sent = [];
    stages.forEach((stage, i) => {
      const id = `FN-${String(i + 1).padStart(2, "0")}`, cat = i % 3 ? "定点" : "臨時", name = `${spots[i % 8]} ${cat} ${Math.floor(i / 8) + 1}`, team = i < 12 ? "第1班" : i < 19 ? "第2班" : "第3班", img = `FNIMG_${i + 1}`, t = today() - 3 * DAY;
      reqs.push(request(id, name, 139.6 + (i % 6) * 0.05, 35.2 + Math.floor(i / 6) * 0.05, { CATEGORY: cat, REQUEST_GROUP: team, START_AT: today() - (5 + (i % 7)) * DAY, END_AT: today() + 10 * DAY }));
      runs.push({ attributes: { RUN_ID: "funnel", REQ_ID: id, REQ_NAME: name, REQUEST_GROUP: team, RESULT: "採用", TARGET_DATE: t, CAPTURED: stage >= 1 ? "撮像済み" : "未撮像", IMAGE_ID: stage >= 2 ? img : null } });
      if (stage >= 3) done.push({ attributes: { IMAGE_ID: img, CATALOG_NAME: "モック画像カタログ", DONE_USER: "suzuki", DONE_AT: today() - DAY } });
      if (stage < 4) return;
      obs.push({ attributes: { OBS_ID: `fn-obs-${i + 1}`, IMAGE_ID: img, IMAGE_TIME: t, OBJECT_ID: `fn-${i}`, OBJECT_NAME: `貨物船-${i}`, KIND: "船舶 > 貨物船", ACTIVITY: "航行", PRESENT: 1, CONFIDENCE: "確実", OBSERVER: "suzuki",
        CREATED_AT: today() - DAY, UPDATED_AT: today() - DAY, PROJECT: "A" }, geometry: { x: 139.7, y: 35.3 } });
      sent.push({ attributes: { OBS_ID: `fn-obs-${i + 1}`, REPORT_NAME: "速報", TEXT: "通報", REPORTED_AT: today() - DAY, REPORTED_BY: "suzuki" } });
    });
    await m.edit("Requests/FeatureServer/0", { adds: reqs });
    await m.edit("Requests/FeatureServer/1", { adds: runs });
    await m.edit("Work/FeatureServer/3", { adds: done });
    await m.edit("Observations/FeatureServer/0", { adds: obs });
    await m.edit("Alerts/FeatureServer/2", { adds: sent });
    await blank(page);
    await add(page, "addRequestFunnel");
    await settled(page);
    await page.evaluate(() => {
      const d = window.__analysis.dash, p = d.layout.value.panels[0], data = `"${p.data}"`;
      d.putPanel({ ...p, x: 0, y: 0, w: 12, h: 7 });
      d.putPanel({ ...d.blankPanel("table"), id: "list", title: "撮像依頼の一覧", data: p.data, x: 0, y: 7, w: 12, h: 4, text: `SELECT REQ_ID, REQ_NAME, REQUEST_GROUP, "撮像", "画像", "判読", "通報" FROM ${data}`, link: "filter" });
    });
    await settled(page);
    await calm(page);
    await shoot(page, "ana-25-funnel");
  }),
  scene(["ana-24-analysis-network"], { w: 1000, h: 800 }, async (page) => {
    await blank(page, { base: "none" });
    await page.evaluate((text) => {
      const d = window.__analysis.dash, name = "個体の確認";
      const view = (id, title, x, w, link, part, opts) => ({ ...d.blankPanel("view"), id, title, x, y: 0, w, h: 7, data: name, text: `SELECT * FROM "${name}"`, build: null, link, view: { part, opts } });
      d.create([view("sp", "時空間ホットスポット", 0, 6, "highlight", "spatial", { kind: "hotspot", cellKm: 4, step: 7 }), view("net", "個体と画像のネットワーク", 6, 6, "filter", "network", { cols: ["個体", "IMAGE_ID"] }),
        { ...d.blankPanel("table"), id: "list", title: "確認の一覧", x: 0, y: 7, w: 12, h: 3, data: name, build: null, link: "filter", text: `SELECT OBS_ID, "個体", IMAGE_ID, IMAGE_TIME FROM "${name}" ORDER BY IMAGE_TIME DESC` }],
      [{ name, lang: "sql", text, key: "OBS_ID", time: "IMAGE_TIME" }], [], {});
    }, SIGHTINGS);
    await settled(page);
    await page.locator(".spatialView[data-state=done] .anMap").waitFor({ timeout: 90_000 });
    await arrange(page, {}, { title: "個体の確認の分析" });
    const at = async () => {
      await page.waitForFunction(() => { const c = document.querySelector(".netView canvas"); return c?.__net && !c.__net.running(); }, null, { timeout: 60_000 });
      return page.evaluate(() => document.querySelector(".netView canvas").__net.point("いずも"));
    };
    const p = await at();
    await page.mouse.click(p.x, p.y);
    await settled(page);
    await at();
    await calm(page);
    await shoot(page, "ana-24-analysis-network");
  }),
];

const sunday = () => today() - new Date(today() + 9 * H).getUTCDay() * DAY;
const calendar = { run: (how) => scene([], { w: 1140, h: 890, now: sunday() + 9 * H + 6 * MIN }, async (page, m) => {
  const t = (d, h = 0, min = 0) => sunday() + d * DAY + h * H + min * MIN;
  // 見本のイベントと依頼（撮る日の 2 日前から）は消して、週の並びで置き直す
  for (const layer of ["Events/FeatureServer/0", "Requests/FeatureServer/0"]) await fetch(`${m.rest}/${layer}/deleteFeatures`, { method: "POST", body: new URLSearchParams({ where: "1=1", f: "json" }) });
  await m.edit("Requests/FeatureServer/0", { adds: [["浦賀水道 夜間", "定点", "SAR"], ["横須賀 定点", "定点", "光学"], ["木更津 臨時", "臨時", "光学"]]
    .map(([n, cat, kind], i) => request(`CR-${i + 1}`, n, 139.7, 35.3, { CATEGORY: cat, KIND: kind, START_AT: t(-3 + i), END_AT: t(12) })) });
  await m.edit("Events/FeatureServer/0", { adds: [
    ["台風の接近", "気象", t(2), t(4, 23, 59)], ["観閲式", "行事", t(1, 10), t(1, 15)], ["港内の衝突", "事故", t(3, 14), t(3, 17)], ["合同の訓練", "訓練", t(5, 8), t(5, 16)],
  ].map(([n, k, a, b], i) => ({ attributes: { EVENT_ID: `EV-${i + 1}`, EVENT_NAME: n, EVENT_KIND: k, STATUS: "対応中", START_AT: a, END_AT: b }, geometry: box(139.7, 35.3, 0.1) })) });
  const shots = [[1, 10, 25, "OPT-X1", "木更津 臨時"], [2, 10, 5, "OPT-X2", "木更津 臨時, 横須賀 定点"], [3, 9, 50, "OPT-X1", "横須賀 定点"], [5, 10, 10, "OPT-X2", "横須賀 定点"], [1, 20, 48, "SAR-Y1", "浦賀水道 夜間"],
    [2, 18, 9, "SAR-Y2", "浦賀水道 夜間"], [3, 20, 48, "SAR-Y1", "浦賀水道 夜間"], [4, 18, 9, "SAR-Y2", "浦賀水道 夜間"], [5, 20, 48, "SAR-Y1", "浦賀水道 夜間"], [6, 10, 25, "OPT-X1", "横須賀 定点"], [0, 20, 48, "SAR-Y1", "浦賀水道 夜間"]];
  await m.edit("Requests/FeatureServer/3", { adds: shots.map(([d, h, min, s, req], i) => ({ attributes: { SHOT_ID: `CS-${i + 1}`, RUN_ID: "week", SATELLITE: s, PASS_TIME: t(d, h, min), REQ_NAMES: req, SCENES: 1, CAPTURED: "" } })) });
  await m.edit("Satellites/FeatureServer/3", { adds: [["SAR-Y2", "姿勢制御の点検", t(0), t(2, 23)], ["OPT-X2", "地上局の保守", t(4, 13), t(4, 18)]]
    .map(([s, r, a, b], i) => ({ attributes: { OUTAGE_ID: `CO-${i + 1}`, SAT_NAME: s, OUTAGE_REASON: r, START_TIME: a, EXPECTED_END: b } })) });
  await m.edit("Work/FeatureServer/1", { adds: [{ attributes: { TEXT: "夜間の判読を引き継ぎ", MEMO: "夜間の判読を引き継ぎ", PERIOD_START: t(1, 8, 30), PERIOD_END: t(1, 17), WRITTEN_AT: t(1, 8, 30), WRITTEN_BY: "当直A" } }] });
  await blank(page);
  await page.evaluate(() => window.__analysis.dash.addCalendar(["event", "request", "shot", "outage", "handover"]));
  await settled(page);
  await places(page, [[0, 0, 12, 12]]);
  await arrange(page, {}, { title: "今週の予定" });
  await page.locator(".calViews button").nth(1).click();
  await calm(page);
  await shoot(page, "ana-22-calendar");
}).run(how) };
