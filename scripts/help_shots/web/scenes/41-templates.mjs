// テンプレートから作るダッシュボード（選ぶ画面・イベント対応・撮像依頼の状況・個体カルテ・建物の状態・週のまとめ・画像と判読の鮮度）。
import { DAY, HOUR, baseMap, box, calm, configure, dice, mock, open, pages, report, rows, settled, shoot, sleep, stop, template } from "../lib.mjs";

const PEOPLE = ["suzuki", "tanaka", "sato"];
const OBS = "Observations/FeatureServer/0";

/** 判読済み・通報・撮像依頼の出力履歴（週のまとめ）。前の週より通報と撮像済みが少し多い。 */
async function quality(m) {
  const d = dice(1222);
  const images = (await rows(m, "Catalog/FeatureServer/0")).map((f) => f.attributes).filter((a) => a.ACQ_TIME);
  const done = images.filter(() => d.next() < 0.85).map((a) => ({ attributes: { IMAGE_ID: a.IMG_ID, CATALOG_NAME: "画像カタログ", SENSOR: a.SENSOR_NAME, IMAGE_TIME: a.ACQ_TIME, DONE_USER: d.pick(PEOPLE), DONE_AT: a.ACQ_TIME + Math.round(d.between(5, 30)) * HOUR } }));
  await m.edit("Work/FeatureServer/3", { adds: done.filter((x) => x.attributes.DONE_AT < Date.now()) });
  const obs = (await rows(m, OBS)).map((f) => f.attributes).filter((a) => a.IMAGE_TIME && a.PRESENT === 1);
  await m.edit("Alerts/FeatureServer/2", { adds: obs.filter(() => d.next() < 0.14).map((a, i) => ({ attributes: { OBS_ID: a.OBS_ID, REPORT_NAME: d.pick(["定時報", "速報"]), TEXT: `${a.OBJECT_NAME}（${a.ACTIVITY || "在"}）を確認`,
    REPORTED_AT: a.IMAGE_TIME + Math.round(d.between(3, 20)) * HOUR, REPORTED_BY: d.pick(PEOPLE), BATCH_ID: `B${i}`, KIND: a.KIND } })) });
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const reqs = (await rows(m, "Requests/FeatureServer/0")).slice(0, 12);
  const hist = [];
  for (let k = 1; k <= 40; k++) for (const r of reqs) {
    if (d.next() < 0.5) continue;
    hist.push({ attributes: { RUN_ID: `R${k}`, RUN_DATE: +today - k * DAY - 10 * HOUR, TARGET_DATE: +today - k * DAY + 10 * HOUR, REQ_ID: r.attributes.REQ_ID, REQ_NAME: r.attributes.REQ_NAME, REQUEST_GROUP: r.attributes.REQUEST_GROUP, SYSTEM: "OPT",
      SATELLITE: d.pick(["OPT-X1", "OPT-X2", "SAR-Y1"]), RESULT: d.next() < 0.8 ? "採用" : "不採用", CAPTURED: d.next() < (k <= 7 ? 0.74 : 0.6) ? "撮像済み" : "未撮像" } });
  }
  await m.edit("Requests/FeatureServer/1", { adds: hist });
}

/** 横須賀の港のまわりの建物 24 棟と、その変更記録。 */
async function buildings(m) {
  const d = dice(5);
  const states = ["使用中", "使用中", "使用中", "使用中", "使用中", "使用中", "建設中", "建設中", "建設中", "解体済み", "解体済み", ""];
  const day = new Date(); day.setHours(10, 0, 0, 0);
  const list = [], changes = [];
  for (let i = 0; i < 24; i++) {
    const x = 139.6615 + 0.0011 * (i % 6) + d.between(-1e-4, 1e-4), y = 35.2905 + 0.0009 * Math.floor(i / 6) + d.between(-1e-4, 1e-4);
    const a = { BUILDING_ID: `BLD-${String(i + 10).padStart(4, "0")}`, BUILDING_NAME: `建物 ${i + 1}`, CATEGORY_ID: d.pick(["WAREHOUSE", "BUILDING", "HANGAR"]), BUILDING_STATE: d.pick(states),
      STATE_DATE: +day - Math.ceil(d.between(0, 60)) * DAY, HEIGHT_M: Math.round(d.between(6, 28)), LEVELS: Math.ceil(d.between(1, 7)) };
    list.push({ attributes: a, geometry: box(x, y, x + d.between(3e-4, 6e-4), y + d.between(2e-4, 5e-4)) });
    if (!["建設中", "解体済み"].includes(a.BUILDING_STATE) && d.next() > 0.2) continue;
    const [field, before] = d.pick([["BUILDING_STATE", a.BUILDING_STATE === "使用中" ? "建設中" : "使用中"], ["BUILDING_STATE", a.BUILDING_STATE === "使用中" ? "建設中" : "使用中"], ["HEIGHT_M", String(a.HEIGHT_M - 3)], ["LEVELS", String(a.LEVELS + 1)]]);
    changes.push({ attributes: { CHANGE_ID: `CH-${i}`, BUILDING_ID: a.BUILDING_ID, FIELD_NAME: field, OLD_VALUE: before, NEW_VALUE: String(a[field] ?? ""), CHANGE_SOURCE: "画像の判読", CREATED_USER: d.pick(PEOPLE), CREATED_DATE: a.STATE_DATE } });
  }
  // 見本の建物（海の上の 3 棟）は写さない
  for (const layer of ["Sight/FeatureServer/2", "Sight/FeatureServer/5"]) await m.edit(layer, { deletes: (await rows(m, layer)).map((f) => f.attributes.OBJECTID) });
  await m.edit("Sight/FeatureServer/2", { adds: list });
  await m.edit("Sight/FeatureServer/5", { adds: changes });
}

/** 撮像依頼 27 件（チーム・区分・状態・期限を散らす）と、その出力の履歴。 */
async function requests(m) {
  const d = dice(27);
  const today = new Date(); today.setHours(23, 0, 0, 0);
  const places = [["横須賀", 139.72, 35.29], ["東京港", 139.80, 35.61], ["千葉港", 140.05, 35.58], ["川崎", 139.75, 35.50], ["木更津", 139.89, 35.37], ["羽田", 139.78, 35.55]];
  const states = ["有効", "有効", "有効", "有効", "完了", "有効", "申請中", "有効", "差し戻し", "有効", "停止"];
  const due = [1, 1, 1, 2, 2, 2, 5, 5, 5, 6, 6, 6, 9, 11, 12, 14, 18, 20, 21, 25, 26, 28, 30, 33, 35, 38, 40];
  const reqs = [], hist = [];
  due.forEach((n, i) => {
    const [name, x, y] = places[i % places.length], st = n <= 6 ? "有効" : states[i % states.length], temp = i % 3 === 1;
    const [dx, dy] = [d.between(-0.02, 0.02), d.between(-0.02, 0.02)], id = `REQ-SHOT-${i + 1}`;
    reqs.push({ attributes: { REQ_ID: id, REQ_NAME: `${name} ${temp ? "臨時" : "定点"} ${i + 1}`, MANAGEMENT_NO: `M-${String(i + 10).padStart(4, "0")}`, REQUEST_GROUP: d.pick(["第1班", "第1班", "第2班", "第3班"]), CATEGORY: temp ? "臨時" : "定点",
      ACHIEVE: temp ? "期間内1回" : "毎回", REPEAT: temp ? "" : "毎日", STATUS: st, PRIORITY: 300, BOOST: 0, KIND: "光学", REQUESTER: d.pick(PEOPLE),
      START_AT: +today - 30 * DAY, END_AT: +today + n * DAY, CREATED_AT: +today - 32 * DAY, UPDATED_AT: +today - 30 * DAY }, geometry: box(x + dx, y + dy, x + dx + 0.03, y + dy + 0.03) });
    if (!["有効", "完了"].includes(st) || i % 5 === 1) return;
    hist.push({ attributes: { RUN_ID: "R1", REQ_ID: id, REQ_NAME: reqs.at(-1).attributes.REQ_NAME, REQUEST_GROUP: reqs.at(-1).attributes.REQUEST_GROUP, RUN_DATE: +today - 3 * DAY, TARGET_DATE: +today - 2 * DAY, SYSTEM: "OPT", SATELLITE: "OPT-X1",
      RESULT: i % 4 === 3 ? "不採用" : "採用", CAPTURED: i % 4 === 3 ? null : i % 3 ? "撮像済み" : "未撮像" } });
  });
  const old = await rows(m, "Requests/FeatureServer/0");
  await m.edit("Requests/FeatureServer/0", { deletes: old.map((f) => f.attributes.OBJECTID) });
  await m.edit("Requests/FeatureServer/0", { adds: reqs });
  await m.edit("Requests/FeatureServer/1", { adds: hist });
}

/** 東京湾のまわりの地名と、日数をずらした画像・判読済み（画像・判読の鮮度）。 */
async function fresh(m) {
  const now = Date.now();
  await m.edit("Alerts/FeatureServer/3", { adds: [["千葉港", "港", 140.02, 35.55, 140.12, 35.63], ["木更津港", "港", 139.86, 35.35, 139.94, 35.41], ["館山湾", "海域", 139.78, 34.96, 139.87, 35.02],
    ["浦賀水道", "海域", 139.70, 35.16, 139.80, 35.24], ["横浜港", "港", 139.60, 35.42, 139.70, 35.48], ["川崎港", "港", 139.70, 35.48, 139.80, 35.53]]
    .map(([NAME, KIND, ...b], i) => ({ attributes: { NAME, KIND, ACTIVE: 1, NAMED_AREA_ID: `NA-9${i}` }, geometry: box(...b) })) });
  const shots = [["F-1", 12, 140.0, 35.54, 140.14, 35.65], ["F-2", 45, 139.85, 35.34, 139.95, 35.42], ["F-3", 3, 139.58, 35.40, 139.72, 35.50],
    ["F-4", 20, 139.69, 35.15, 139.81, 35.25], ["F-5", 60, 139.69, 35.15, 139.81, 35.25], ["F-6", 75, 139.69, 35.47, 139.81, 35.54]];
  await m.edit("Catalog/FeatureServer/0", { adds: shots.map(([id, n, ...b]) => ({ attributes: { IMG_ID: id, ACQ_TIME: now - n * DAY, REG_TIME: now - n * DAY, SYS_TIME: now - n * DAY, SENSOR_NAME: n % 2 ? "SAR-Z1" : "OPT-X1", STATUS: "PUBLISHED" }, geometry: box(...b) })) });
  const images = (await rows(m, "Catalog/FeatureServer/0")).map((f) => f.attributes).sort((a, b) => b.ACQ_TIME - a.ACQ_TIME);
  const done = images.filter((a, i) => (a.IMG_ID.startsWith("F-") ? ["F-1", "F-3", "F-5", "F-6"].includes(a.IMG_ID) : i % 2 === 1));
  await m.edit("Work/FeatureServer/3", { adds: done.map((a) => ({ attributes: { IMAGE_ID: a.IMG_ID, CATALOG_NAME: "画像カタログ", SENSOR: a.SENSOR_NAME, IMAGE_TIME: a.ACQ_TIME, DONE_USER: "suzuki", DONE_AT: Math.min(now - HOUR, a.ACQ_TIME + 1.5 * DAY) } })) });
}

/** 模擬サーバーとページを立てて fn を走らせ、最後に止める。 */
async function board(seed, view, fn, config = null) {
  const plain = await mock();
  if (seed) await seed(plain);
  const m = config ? configure(plain, config) : plain, s = await pages(m);
  let page;
  try {
    page = await open(s.url, { view: "viewDashboard", ...view });
    await fn(page, m);
  } finally { await stop(page, s, m); }
}
const log = async (page) => { if (process.env.VERBOSE) console.log("  " + await report(page)); };

export const scenes = [
  {
    shots: ["ana-27-templates"],
    run: () => board(null, { w: 1300, h: 1230 }, async (page) => {
      await page.click("#dashTemplates");
      await sleep(700);
      const b = await page.locator("[role=dialog]").boundingBox();
      await shoot(page, "ana-27-templates", { of: { x: b.x - 10, y: b.y - 10, width: b.width + 20, height: b.height + 20 } });
    }),
  },
  {
    shots: ["ana-27-event-desk"],
    run: () => board(null, { w: 1600, h: 1280 }, async (page) => {
      await baseMap(page, "gsi-pale");
      await template(page, "eventDesk");
      await calm(page);
      await log(page);
      await shoot(page, "ana-27-event-desk");
    }),
  },
  {
    shots: ["ana-27-request-flow"],
    run: () => board(requests, { w: 1600, h: 950 }, async (page) => {
      await template(page, "requestFlow");
      await calm(page);
      await log(page);
      await shoot(page, "ana-27-request-flow");
    }),
  },
  {
    shots: ["ana-27-member-sheet"],
    run: () => board(null, { w: 1600, h: 950 }, async (page) => {
      await baseMap(page, "gsi-pale");
      await template(page, "memberSheet");
      await page.locator("[data-panel=t1] [role=treeitem]", { hasText: /^△△/ }).locator("[role=checkbox], input").first().click();
      await sleep(800);
      await settled(page);
      await calm(page);
      await log(page);
      await shoot(page, "ana-27-member-sheet");
    }),
  },
  {
    shots: ["ana-31-building-state"],
    run: () => board(buildings, { w: 1600, h: 1280 }, async (page) => {
      await baseMap(page, "gsi-photo");
      await template(page, "buildingState");
      const host = page.locator("[data-panel=t3]");
      await host.locator("[role=tab]").nth(1).click();
      await page.waitForFunction(() => { const m = window.__analysis.open3d.get("t6"); return m && !m.state().busy && m.state().frames > 2; }, null, { timeout: 60_000, polling: 300 });
      // 南西から、港のほうへ見下ろす
      await page.evaluate(() => { const m = window.__analysis.open3d.get("t6"); m.place({ ...m.view(), dist: 640, az: 25, el: 34 }, true); });
      await page.locator("[data-part=building_3d] select").first().selectOption("BLD-0010");
      await calm(page, 5000);
      await log(page);
      await shoot(page, "ana-31-building-state");
    }, { dem: "https://elevation3d.arcgis.com/arcgis/rest/services/WorldElevation3D/Terrain3D/ImageServer" }),
  },
  {
    shots: ["ana-27-weekly"],
    run: () => board(quality, { w: 1200, h: 960 }, async (page) => {
      await baseMap(page, "gsi-pale");
      await template(page, "weekly");
      await calm(page);
      await log(page);
      await shoot(page, "ana-27-weekly");
    }),
  },
  {
    shots: ["ana-25-freshness"],
    run: async () => {
      const m = await mock({ seed: fresh }), s = await pages(m);
      let page;
      try {
        page = await open(s.url, { view: "viewDashboard", w: 1240, h: 1000 });
        await template(page, "freshness");
        await calm(page, 1000);
        await log(page);
        await shoot(page, "ana-25-freshness");
      } finally { await stop(page, s, m); }
    },
  },
];
