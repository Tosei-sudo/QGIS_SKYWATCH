// MIKAGE と連動・接続の状態、分担の状況と通知の流れ、AI 結果。
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { shoot } from "../lib.mjs";
import { DAY, add, addMap, arrange, blank, calm, config, panel, part, scene, settled, sleep, today } from "../plan-boards.mjs";

const MIN = 60_000, HOUR = 60 * MIN;
/** QGIS の今（MIKAGE と連動が読む）のファイル。 */
const NOW = join(mkdtempSync(join(tmpdir(), "mikage-now-")), "qgis-now.json");
const rows = async (m, layer, order = "OBJECTID") => (await (await fetch(`${m.rest}/${layer}/query?${new URLSearchParams({ where: "1=1", outFields: "*", orderByFields: order, returnGeometry: "false", f: "json" })}`)).json()).features.map((f) => f.attributes);

export const scenes = [
  scene(["ana-23-link"], { w: 1500, h: 950 }, async (page, m) => {
    // Detections は 4 秒あまりかかる（Glossary は、設定ファイルの URL をないレイヤーにして応答なし）
    await page.route("**/Detections/FeatureServer/**", async (r) => { await sleep(4250); await r.continue().catch(() => {}); });
    const records = (await rows(m, "Observations/FeatureServer/0")).slice(0, 2);
    const image = records[0].IMAGE_ID;
    await blank(page, { base: "none" });
    await add(page, "addView-follow", "addView-connections");
    await page.evaluate(() => {
      const d = window.__analysis.dash, l = d.layout.value;
      d.setDataDefs([...l.data, { name: "観測記録", lang: "sql", text: "SELECT * FROM TBL_OBSERVATION", key: "OBS_ID" }], l.links);
      d.putPanel({ ...d.blankPanel("table"), id: "list", title: "選択した観測記録", data: "観測記録", x: 0, y: 4, w: 4, h: 9, link: "filter", text: 'SELECT OBJECT_NAME AS "対象物", KIND AS "種別", ACTIVITY AS "活動", IMAGE_ID AS "画像" FROM "観測記録"' });
    });
    await arrange(page, { follow: [0, 0, 4, 4], connections: [8, 0, 4, 13] });
    await addMap(page, "map", "観測記録の地図", [4, 0, 4, 13], { data: "観測記録", text: 'SELECT * FROM "観測記録"', mapOpts: { legend: false } });
    await settled(page);
    writeFileSync(NOW, JSON.stringify({ follow: { image: { id: image, name: `${image}（OPT-X1）` }, records: records.map((r) => ({ id: r.OBS_ID, image: r.IMAGE_ID })), extent: [139.725, 35.28, 139.77, 35.322] } }));
    await page.waitForFunction(() => window.__analysis.dash.selections.value.length > 0, null, { timeout: 40_000 });
    await arrange(page, {}, { title: "手元の判読（MIKAGE と連動）", description: "QGIS で開いた画像・選択した記録・地図の範囲に連動。右は設定ファイルの表の接続の状態" });
    await part(page, "connections").locator(".connRow[data-state=slow]").first().waitFor({ timeout: 60_000 });
    await page.waitForFunction(() => !document.querySelector("[data-part=connections] .connRow[data-state=wait]"), null, { timeout: 60_000 });
    await settled(page);
    await sleep(1500); // QGIS の今を待つ問い合わせが開いたままなので、通信の切れ目は待たない
    await shoot(page, "ana-23-link");
  }, config((text) => text.replace("/Glossary/FeatureServer/0", "/Glossary/FeatureServer/99")), { args: ["--qgis-now", NOW] }),
  scene(["ana-25-work-notices"], { w: 1500, h: 790 }, async (page, m) => {
    const now = Date.now(), ids = (await rows(m, "Catalog/FeatureServer/0", "ACQ_TIME")).map((r) => r.IMG_ID);
    const work = (who, image, status, taken, updated, done = null) => ({ attributes: { IMAGE_ID: ids[image], IMAGE_NAME: ids[image], ASSIGNEE: who, STATUS: status, TAKEN_AT: now - taken, UPDATED_DATE: now - updated, CREATED_DATE: now - taken, DONE_AT: done } });
    await m.edit("Work/FeatureServer/0", { adds: [work("suzuki", 1, "保留", 3 * DAY, 2.3 * DAY), work("suzuki", 5, "作業中", 3.2 * HOUR, 3.2 * HOUR), work("sato", 4, "保留", 9 * HOUR, 4.2 * HOUR), work("sato", 5, "作業中", 5.2 * HOUR, 5.2 * HOUR),
      work("tanaka", 4, "作業中", 50 * MIN, 50 * MIN), ...[["suzuki", 0, 5], ["sato", 0, 4], ["yamada", 2, 3]].map(([who, k, d]) => work(who, k, "完了", d * DAY, (d - 0.2) * DAY, now - (d - 0.2) * DAY))] });
    const seen = [["suzuki", 5, 2], ["sato", 4, 3], ["sato", 5, 4], ["tanaka", 4, 1]].flatMap(([who, k, n]) => Array.from({ length: n }, (_x, i) => ({ attributes: { OBS_ID: `WK-${who}-${k}-${i}`, IMAGE_ID: ids[k], IMAGE_TIME: now - DAY, OBJECT_ID: `WK-${who}-${k}-${i}`,
      OBJECT_NAME: `船舶-${i + 3}`, KIND: "船舶 > 貨物船", ACTIVITY: "停泊", PRESENT: 1, CONFIDENCE: "推定", OBSERVER: who, CREATED_AT: now - 10 * MIN, UPDATED_AT: now - 10 * MIN }, geometry: { x: 139.72 + i * 0.01, y: 35.28 } })));
    await m.edit("Observations/FeatureServer/0", { adds: seen });
    await m.edit("Alerts/FeatureServer/2", { adds: [{ attributes: { OBS_ID: "NT-1", REPORT_NAME: "定時報", TEXT: "横須賀港 船舶 3 隻", REPORTED_AT: now - 5 * HOUR, REPORTED_BY: "sato", MANUAL: 0 } }] });
    await m.edit("Requests/FeatureServer/5", { adds: [{ attributes: { APPROVAL_ID: "NT-A", REQ_ID: "NT-R", REQ_NAME: "浦賀水道 夜間", ACTION: "承認", ACTOR: "tanaka", REQUEST_GROUP: "第1班", ACTED_AT: now - 7 * HOUR } }] });
    await m.edit("Sight/FeatureServer/5", { adds: [{ attributes: { CHANGE_ID: "NT-C", BUILDING_ID: "BLD-0002", FIELD_NAME: "状態", OLD_VALUE: "建設中", NEW_VALUE: "完成", CHANGE_SOURCE: "画像", CREATED_DATE: now - 1.1 * DAY, CREATED_USER: "suzuki" } }] });
    await blank(page);
    await add(page, "addView-assignments", "addView-notices");
    await part(page, "assignments").locator(".workPerson").first().waitFor({ timeout: 40_000 });
    await part(page, "assignments").locator("button[data-slot=button]").last().click(); // 記録の数も（編集中だけのボタン）
    await arrange(page, { assignments: [0, 0, 7, 11], notices: [7, 0, 5, 11] }, { title: "判読の分担と通知", description: "判読の分担（人ごと）と、MIKAGE の通知の流れ" });
    await settled(page);
    const flow = part(page, "notices"), buttons = flow.locator(".noticeCounts button[data-slot=button]");
    await flow.locator(".noticeItem").first().waitFor({ timeout: 40_000 });
    // ここまで見た のあとに、通報と撮像の予定が 1 件ずつ入ったところ
    await buttons.nth(0).click();
    await sleep(1500);
    const later = Date.now();
    await m.edit("Alerts/FeatureServer/2", { adds: [{ attributes: { OBS_ID: "NT-2", REPORT_NAME: "速報", TEXT: "浦賀水道 船舶 1 隻 南下", REPORTED_AT: later, REPORTED_BY: "tanaka", MANUAL: 1 } }] });
    await m.edit("Requests/FeatureServer/3", { adds: [{ attributes: { SHOT_ID: "NT-S", RUN_DATE: later + 1000, SATELLITE: "OPT-X1", PASS_TIME: today() + DAY + 10.2 * HOUR, REQ_NAMES: "横須賀 定点", REQUEST_GROUP: "第1班" } }] });
    await sleep(1500);
    await buttons.nth(1).click();
    await page.waitForFunction(() => document.querySelectorAll("[data-part=notices] .noticeItem .bg-primary").length >= 2, null, { timeout: 30_000 });
    await calm(page);
    await arrange(page, {}, { title: "判読の分担と通知", description: "判読の分担（人ごと）と、MIKAGE の通知の流れ" });
    await shoot(page, "ana-25-work-notices");
  }),
  scene(["ana-23-ai-results"], { w: 792, h: 800 }, async (page) => {
    await blank(page);
    await add(page, "addView-ai_results");
    await page.locator("#aiAddTruth").click({ timeout: 40_000 });
    await arrange(page, { ai_results: [0, 0, 12, 9] });
    await settled(page);
    await part(page, "ai_results").locator("[role=radio]").nth(1).click(); // 照合
    await part(page, "ai_results").locator("figure svg").waitFor({ timeout: 40_000 });
    await calm(page);
    await shoot(page, "ana-23-ai-results", { of: panel(page, "ai_results") });
  }),
];
