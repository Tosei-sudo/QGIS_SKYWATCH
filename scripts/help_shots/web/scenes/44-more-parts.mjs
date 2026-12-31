// 時計・ミカゲと話す・観測記録の報告書・記録をそのまま描くグラフ。
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { DAY, HOUR, L, OBS, P, REQ, assemble, baseMap, box, calm, chrome, configure, dice, mock, open, pages, report, save, settled, shoot, sleep, stop, tidy } from "../lib.mjs";

const log = async (page) => { if (process.env.VERBOSE) console.log("  " + await report(page)); };
const count = (patch = {}) => ({ group: "", time: "", measure: "count", of: "", split: "", ...patch });
const VIEW = { view: "viewDashboard", w: 1000, h: 800 };
const midnight = () => new Date().setHours(0, 0, 0, 0);

/** 模擬サーバーとページを立てて fn を走らせ、最後に止める。args: ページのサーバーの引数を作る関数。 */
async function board(seed, view, fn, { args = () => [], config = null } = {}) {
  const plain = await mock({ seed }), m = config ? configure(plain, config) : plain, s = await pages(m, { args: args(m) });
  let page;
  try {
    page = await open(s.url, { ...VIEW, ...view });
    await fn(page, m);
  } finally { await stop(page, s, m); }
}

/** 3 つのチームの撮像依頼 24 件と、撮像・判読の進み（未判読の画像が残る）。 */
async function teams(m) {
  const now = midnight();
  const plan = [4, 4, 3, 3, 3, 2, 2, 1, 1, 0, 3, 2, 4, 3, 2, 1, 1, 0, 0, 3, 3, 2, 0, 4];
  const team = (i) => (i < 12 ? "第1班" : i < 19 ? "第2班" : "第3班");
  const old = await rowsOf(m, "Requests/FeatureServer/0");
  await m.edit("Requests/FeatureServer/0", { deletes: old });
  await m.edit("Requests/FeatureServer/0", { adds: plan.map((_, i) => ({ attributes: { REQ_ID: `REQ-${i + 1}`, REQ_NAME: `定点 ${i + 1}`, REQUEST_GROUP: team(i), CATEGORY: i % 3 ? "定点" : "臨時", STATUS: "有効", KIND: "光学", PRIORITY: 300,
    START_AT: now - (5 + (i % 7)) * DAY, END_AT: now + 10 * DAY, CREATED_AT: now - 20 * DAY, UPDATED_AT: now - 20 * DAY }, geometry: box(139.6 + (i % 6) * 0.05, 35.2 + Math.floor(i / 6) * 0.05, 139.63 + (i % 6) * 0.05, 35.23 + Math.floor(i / 6) * 0.05) })) });
  await m.edit("Requests/FeatureServer/1", { adds: plan.map((n, i) => ({ attributes: { RUN_ID: "talk", REQ_ID: `REQ-${i + 1}`, REQ_NAME: `定点 ${i + 1}`, REQUEST_GROUP: team(i), RESULT: "採用", TARGET_DATE: now - 3 * DAY, CAPTURED: n >= 1 ? "撮像済み" : "未撮像", IMAGE_ID: n >= 2 ? `IMG_${i + 1}` : null } })) });
  await m.edit("Work/FeatureServer/3", { adds: plan.map((n, i) => [n, i]).filter(([n]) => n >= 3).map(([, i]) => ({ attributes: { IMAGE_ID: `IMG_${i + 1}`, CATALOG_NAME: "画像カタログ", DONE_USER: "suzuki", DONE_AT: now - DAY } })) });
}
const rowsOf = async (m, layer) => (await (await fetch(`${m.rest}/${layer}/query?f=json&where=1%3D1&outFields=OBJECTID&returnGeometry=false`)).json()).features.map((f) => f.attributes.OBJECTID);

/** 質問と答えの SQL（生成 AI の代わり。2 つ並べたものは、1 つ目がエラーになって書き直す）。 */
const WORDS = {
  "撮像依頼は何件": "SELECT COUNT(*) AS 件数 FROM TBL_IMAGING_REQUEST",
  "チームごとの撮像依頼の数": "SELECT REQUEST_GROUP AS チーム, COUNT(*) AS 件数 FROM TBL_IMAGING_REQUEST GROUP BY 1 ORDER BY 2 DESC",
  "未判読の画像は": ["SELECT IMAGE_ID, SENSOR, ACQ_TIME FROM TBL_IMAGE_DONE WHERE DONE = 0", "SELECT h.IMAGE_ID AS 画像, h.REQ_NAME AS 依頼 FROM TBL_REQUEST_HISTORY h WHERE h.IMAGE_ID IS NOT NULL AND h.IMAGE_ID NOT IN (SELECT IMAGE_ID FROM TBL_IMAGE_DONE)"],
};

/** 横須賀のあたりの対象物 4 つの 6 日分（停泊・航行・消失・不在・不可）と、不可範囲 2 つ。 */
async function week(m) {
  const now = new Date().setHours(10, 0, 0, 0);
  const things = [
    { id: "rp-1", name: "あさひ丸", kind: "船舶 > 貨物船", x: 139.700, y: 35.290, plan: ["停泊", "停泊", "航行", "航行", null, "停泊"], dx: 0.010 },
    { id: "rp-2", name: "第三はやせ", kind: "船舶 > 支援船", x: 139.715, y: 35.281, plan: ["停泊", "停泊", "停泊", "不可", "停泊", "停泊"], dx: 0 },
    { id: "rp-3", name: "うみかぜ", kind: "船舶 > 貨物船", x: 139.728, y: 35.298, plan: [null, "入港", "停泊", "停泊", "出港", null], dx: 0.004 },
    { id: "rp-4", name: "はまかぜ", kind: "船舶 > 支援船", x: 139.738, y: 35.272, plan: ["停泊", "停泊", null, "停泊", "航行", "停泊"], dx: 0.002 },
  ];
  await m.edit("Observations/FeatureServer/0", { deletes: await rowsOf(m, "Observations/FeatureServer/0") });
  await m.edit("Observations/FeatureServer/2", { deletes: await rowsOf(m, "Observations/FeatureServer/2") });
  await m.edit("Observations/FeatureServer/0", { adds: things.flatMap((t, k) => t.plan.map((act, d) => {
    const time = now - (6 - d) * DAY, unseen = act === "不可";
    return { attributes: { OBS_ID: `rp-${k}-${d}`, IMAGE_ID: `RPIMG_${d + 1}`, IMAGE_NAME: `横須賀_${d + 1}`, IMAGE_TIME: time, OBJECT_ID: t.id, OBJECT_NAME: t.name, KIND: t.kind, ACTIVITY: unseen ? null : act, PRESENT: act && !unseen ? 1 : 0, UNSEEN_REASON: unseen ? "雲" : null,
      CONFIDENCE: d % 3 ? "確実" : "推定", OBSERVER: "sato", NOTE: d === 4 && k === 0 ? "沖へ移動" : null, CREATED_AT: time + HOUR, UPDATED_AT: time + HOUR }, geometry: { x: t.x + t.dx * (act === "航行" ? d : 0), y: t.y } };
  })) });
  await m.edit("Observations/FeatureServer/2", { adds: [["rp-a1", 4, "雲", "港の北側", "sato", 139.705, 35.292], ["rp-a2", 6, "霞", null, "suzuki", 139.735, 35.275]].map(([id, n, why, note, who, x, y]) => ({ attributes: { AREA_ID: id, IMAGE_ID: `RPIMG_${n}`, IMAGE_NAME: `横須賀_${n}`,
    IMAGE_TIME: now - (7 - n) * DAY, UNSEEN_REASON: why, NOTE: note, OBSERVER: who, CREATED_AT: now - (7 - n) * DAY, UPDATED_AT: now - (7 - n) * DAY }, geometry: box(x, y, x + 0.02, y + 0.015) })) });
}

/** 種類ごとに全長・幅のばらつく観測記録 36 件と、区分・状態のいろいろな撮像依頼。 */
async function shapes(m) {
  const d = dice(7), t = midnight() - DAY, adds = [];
  await m.edit("Observations/FeatureServer/0", { deletes: await rowsOf(m, "Observations/FeatureServer/0") });
  for (const [k, len, sd, wid] of [["船舶 > 貨物船", 170, 30, 26], ["船舶 > 支援船", 110, 20, 16], ["船舶 > 護衛艦", 150, 15, 18], ["船舶 > 補給艦", 200, 18, 25]]) for (let i = 0; i < 9; i++) {
    const n = adds.length + 1;
    adds.push({ attributes: { OBS_ID: `sh-${n}`, IMAGE_ID: "IMG_1", IMAGE_TIME: t - (n % 6) * DAY, OBJECT_ID: `sh-${n}`, OBJECT_NAME: `${k.split(" > ")[1]}-${i + 1}`, KIND: k, ACTIVITY: ["停泊", "航行", "接岸", "錨泊"][n % 4 === 1 && n % 3 ? 0 : n % 4], PRESENT: 1,
      LENGTH_M: Math.round(len + d.between(-1, 1) * sd + (i === 8 && k.includes("貨物") ? 90 : 0)), WIDTH_M: Math.round(wid + d.between(-3, 3)), HEADING: Math.round(d.between(0, 360)), CONFIDENCE: ["確実", "推定", "可能性"][n % 3], OBSERVER: "suzuki", CREATED_AT: t, UPDATED_AT: t }, geometry: { x: 139.74 + d.next() * 0.05, y: 35.28 + d.next() * 0.04 } });
  }
  await m.edit("Observations/FeatureServer/0", { adds });
  await m.edit("Requests/FeatureServer/0", { adds: [["千葉港 岸壁", "定点", "有効"], ["館山 定点", "定点", "有効"], ["富津 臨時", "臨時", "申請中"], ["大洗 臨時", "臨時", "完了"], ["勝浦 定点", "定点", "停止"], ["下田 緊急", "緊急", "有効"]].map(([name, cat, st], i) => ({ attributes: { REQ_ID: `SH-${i}`, REQ_NAME: name, REQUEST_GROUP: "第1班", CATEGORY: cat, STATUS: st, KIND: "光学", PRIORITY: 300,
    START_AT: t - 5 * DAY, END_AT: t + 20 * DAY, CREATED_AT: t - 6 * DAY, UPDATED_AT: t - 5 * DAY }, geometry: box(139.8 + i * 0.05, 35.2, 139.84 + i * 0.05, 35.24) })) });
}

export const scenes = [
  {
    shots: ["ana-27-clock"],
    run: async () => {
      // 今日の 10:08:36（日本時間）で止める
      const at = midnight() + 10 * HOUR + 8 * 60_000 + 36_000;
      const cities = [{ zone: "Asia/Tokyo" }, { zone: "UTC" }, { zone: "Asia/Shanghai" }, { zone: "Europe/Moscow" }, { zone: "Europe/London" }, { zone: "America/New_York", name: "ワシントン" }];
      await board(null, { w: 1100, h: 700, now: at - 600_000 }, async (page) => {
        await page.evaluate((list) => {
          const d = window.__analysis.dash;
          d.create([], []);
          list.forEach(([title, x, y, w, h, opts], i) => d.putPanel({ ...d.blankPanel("view"), id: `c${i}`, title, x, y, w, h, data: "", text: "", build: null, view: { part: "clock", opts } }));
          d.item.value = { ...d.item.value, title: "当直の時計" };
          d.editing.value = false;
          d.dirty.value = false;
        }, [["世界時計", 0, 0, 12, 5, { clocks: cities }], ["世界時計（デジタル）", 0, 5, 5, 7, { face: "digital", clocks: cities, arrange: "list" }], ["東京と UTC", 5, 5, 7, 7, { face: "digital", clocks: cities.slice(0, 2) }]]);
        await sleep(1500);
        await page.clock.pauseAt(at);
        await tidy(page);
        await sleep(500);
        await shoot(page, "ana-27-clock");
      });
    },
  },
  {
    shots: ["ana-25-talk"],
    run: () => board(teams, {}, async (page) => {
      await page.click("#dashNew");
      await page.click("#dashAddPanel");
      await page.click("#addView-talk");
      const id = await page.evaluate(() => { const d = window.__analysis.dash, p = d.layout.value.panels.at(-1); d.putPanel({ ...p, x: 0, y: 0, w: 7, h: 12 }); return p.id; });
      const talk = `section[data-panel="${id}"]`;
      const answers = [".talkNumber", ".talkChart canvas", ".talkTable"];
      for (const [i, q] of Object.keys(WORDS).entries()) {
        await page.fill(`${talk} .talkText`, q);
        await page.press(`${talk} .talkText`, "Enter");
        await page.waitForSelector(`${talk} .talkTurn:nth-child(${i + 1}) ${answers[i]}`, { timeout: 60_000 });
      }
      await page.click(`${talk} .talkTurn:nth-child(2) .talkKeep`);
      await page.evaluate(() => { const d = window.__analysis.dash, p = d.layout.value.panels.at(-1); d.putPanel({ ...p, x: 7, y: 0, w: 5, h: 6 }); });
      await settled(page);
      await page.evaluate((talk) => { document.querySelector(`${talk} .talkTurns`).scrollTop = 0; }, talk);
      await calm(page, 6000);
      await shoot(page, "ana-25-talk");
    }, { args: (m) => { const file = join(m.data, "words.json"); writeFileSync(file, JSON.stringify(WORDS), "utf-8"); return ["--words", file]; } }),
  },
  {
    shots: ["ana-25-report"],
    run: () => board(week, {}, async (page, m) => {
      await baseMap(page, "gsi-pale");
      await assemble(page, { title: "観測記録の地図", data: [OBS], panels: [P("map", "map", "観測記録の地図", [0, 0, 12, 10], { data: "観測記録", build: count(), map: [] })] });
      await save(page, "観測記録の地図");
      await calm(page);
      await page.click("#dashExport");
      await page.click("#dashReport");
      await page.waitForSelector(".reportCount", { timeout: 60_000 });
      const day = (ms) => new Date(ms + 9 * HOUR).toISOString().slice(0, 10);
      await page.fill("#reportFrom", day(Date.now() - 7 * DAY));
      await page.fill("#reportTo", day(Date.now()));
      await page.fill("#reportTitle", "横須賀 週報");
      await page.selectOption("#reportKind", "船舶");
      await sleep(600);
      const [file] = await Promise.all([page.waitForEvent("download"), page.click("#reportSave")]);
      const html = join(m.data, "report.html");
      await file.saveAs(html);
      const paper = await (await (await chrome()).newContext({ viewport: { width: 1000, height: 1180 }, deviceScaleFactor: 2, locale: "ja-JP" })).newPage();
      await paper.setContent(readFileSync(html, "utf8"));
      await sleep(800);
      await shoot(paper, "ana-25-report");
      await paper.context().close();
    }, { config: (c) => { for (const x of Array.isArray(c.observationServices) ? c.observationServices : Object.values(c).filter(Array.isArray).flat()) if (x?.label) x.label = x.label.replace(/^モック ?/, ""); } }),
  },
  {
    shots: ["ana-23-chart-shapes"],
    run: () => board(shapes, {}, async (page) => {
      const records = count({ records: true });
      const chart = (kind, x, levels, patch = {}) => ({ kind, x, ys: [""], color: "", ...(levels ? { levels } : {}), ...patch });
      await assemble(page, {
        title: "観測と依頼の内訳", data: [{ ...OBS, time: "-" }, REQ],
        panels: [
          P("flow", "chart", "観測記録の流れ（種類 → 活動 → 確度）", [0, 0, 7, 5], { data: "観測記録", build: records, chart: chart("sankey", "KIND", ["ACTIVITY", "CONFIDENCE"]) }),
          P("tree", "chart", "種類と活動の内訳", [7, 0, 5, 5], { data: "観測記録", build: records, chart: chart("treemap", "KIND", ["ACTIVITY"]) }),
          P("sun", "chart", "撮像依頼の区分と状態", [0, 5, 4, 5], { data: "撮像依頼", build: records, chart: chart("sunburst", "CATEGORY", ["STATUS"]) }),
          P("box", "chart", "全長のばらつき", [4, 5, 4, 5], { data: "観測記録", build: records, chart: chart("box", "LENGTH_M", null, { ys: [], color: "KIND" }) }),
          P("radar", "chart", "種類ごとの諸元の比較", [8, 5, 4, 5], { data: "観測記録", text: 'SELECT OBJECTID, KIND AS "種類", LENGTH_M AS "全長", WIDTH_M AS "幅", ROUND(LENGTH_M / WIDTH_M, 1) AS "縦横比" FROM "観測記録" WHERE LENGTH_M IS NOT NULL AND WIDTH_M > 0', chart: chart("radar", "種類", null, { ys: ["全長", "幅", "縦横比"] }) }),
        ],
      });
      await calm(page, 1500);
      await log(page);
      await shoot(page, "ana-23-chart-shapes");
    }),
  },
];
