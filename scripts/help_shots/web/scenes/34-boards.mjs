// 撮像依頼の有効・無効、共有の関心地域、撮像計画ファイル出力、年間撮像上限（ドラッグの途中・窓を開いたところも写す）。
import { shoot } from "../lib.mjs";
import { DAY, add, addMap, arrange, blank, box, calm, dayOf, part, scene, settled, sleep, today } from "../plan-boards.mjs";

const REQ = "Requests/FeatureServer";
const HOUR = 3_600_000;
const rows = async (m, layer, where = "1=1") => (await (await fetch(`${m.rest}/${layer}/query?${new URLSearchParams({ where, outFields: "*", returnGeometry: "false", f: "json" })}`)).json()).features.map((f) => f.attributes);
/** カードなどをつかんで (x, y) まで動かす（離すのは呼ぶ側）。 */
async function drag(page, card, x, y) {
  const a = await card.boundingBox(), from = [a.x + a.width / 2, a.y + a.height / 2];
  await page.mouse.move(...from);
  await page.mouse.down();
  await page.mouse.move(from[0] + 10, from[1] + 10, { steps: 3 });
  await page.mouse.move(x, y, { steps: 10 });
}

export const scenes = [
  scene(["ana-19-request-board"], { w: 1500, h: 850 }, async (page, m) => {
    const now = today() + 17 * HOUR + 51 * 60_000 - DAY, team = "第2班", id = { REQUEST_GROUP: team, TEAM_ID: "TEAM-000002" };
    const [g] = await rows(m, `${REQ}/2`, "TEAM_ID = 'TEAM-000002'");
    await m.edit(`${REQ}/2`, { updates: [{ attributes: { OBJECTID: g.OBJECTID, COORDINATORS: "suzuki" } }] });
    const list = [["CAP-1", "千葉港 岸壁", "申請中", 1, 12, 600, "tanaka", -0.2, 139.95, 35.55, ""], ["CAP-2", "富津 臨時", "申請中", 0, 6, 400, "sato", -0.1, 139.82, 35.3, ""],
      ["CAP-3", "横須賀 定点", "有効", -18, 3, 300, "sato", -9, 139.66, 35.28, "suzuki"], ["CAP-4", "観音崎 定点", "有効", -40, 100, 800, "ito", -40, 139.74, 35.25, "suzuki"],
      ["CAP-5", "浦賀 臨時", "停止", -5, 20, 500, "sato", -2, 139.71, 35.24, ""], ["CAP-6", "剱崎 定点", "停止", -30, 60, 700, "ito", -7, 139.67, 35.14, ""],
      ["CAP-7", "館山 定点", "差し戻し", 2, 30, 500, "tanaka", -1, 139.85, 34.98, ""], ["CAP-8", "金谷 臨時", "却下", 1, 5, 400, "sato", -4, 139.82, 35.16, ""]];
    await m.edit(`${REQ}/0`, { adds: list.map(([key, name, status, s, e, pr, who, up, x, y, by]) => ({ attributes: { REQ_ID: key, REQ_NAME: name, ...id, CATEGORY: name.slice(-2), ACHIEVE: name.endsWith("定点") ? "毎回" : "期間内1回",
      REPEAT: name.endsWith("定点") ? "毎日" : "", STATUS: status, START_AT: now + s * DAY, END_AT: now + e * DAY, PRIORITY: pr, BOOST: 0, KIND: "SAR", SATELLITES: "SAR-Y1", REQUESTER: who, CREATED_AT: now + (up - 1) * DAY,
      UPDATED_AT: now + up * DAY, NOTE: key === "CAP-3" ? "停泊の船の入れ替わりを毎日" : "", ...(by ? { APPROVED_BY: by, APPROVED_AT: now + (up + 0.01) * DAY } : {}) }, geometry: box(x, y, 0.04) })) });
    const days = (a, b) => `${dayOf(now + a * DAY)}〜${dayOf(now + b * DAY)}`;
    await m.edit(`${REQ}/5`, { adds: [["CAP-3", "申請", "sato", -11], ["CAP-3", "差し戻し", "suzuki", -10.6, "衛星を絞って"], ["CAP-3", "出し直し", "sato", -10, "", { 衛星: ["", "SAR-Y1"] }], ["CAP-3", "承認", "suzuki", -9],
      ["CAP-1", "申請", "tanaka", -0.2, "承認後の変更", { 期間: [days(1, 7), days(1, 12)] }], ["CAP-2", "申請", "sato", -0.1], ["CAP-5", "停止", "suzuki", -2], ["CAP-6", "停止", "suzuki", -7],
      ["CAP-7", "差し戻し", "suzuki", -1, "範囲が広すぎる"], ["CAP-8", "却下", "suzuki", -4, "横須賀 定点と重複"]]
      .map(([key, action, actor, d, note = "", changes], k) => ({ attributes: { APPROVAL_ID: `AL-${k}`, REQ_ID: key, REQ_NAME: list.find((r) => r[0] === key)[1], ...id, ACTION: action, ACTOR: actor, ACTED_AT: now + d * DAY, NOTE: note,
        CHANGES: changes ? JSON.stringify(changes) : "" } })) });
    await blank(page);
    await add(page, "addInput-request_board", "addInput-request_detail");
    await arrange(page, { request_board: [0, 0, 8, 11], request_detail: [8, 0, 4, 11] }, { title: "撮像依頼の承認（まとめ役）", description: "申請中・差し戻し・有効・無効のボードと依頼の詳細" });
    const board = part(page, "request_board"), card = (key) => board.locator(`.requestCard[data-request=${key}]`);
    await card("CAP-3").click({ timeout: 40_000 });
    await part(page, "request_detail").locator(".detailRecords").waitFor({ timeout: 30_000 });
    await calm(page);
    const lane = await board.locator("[data-lane=active]").first().boundingBox();
    await drag(page, card("CAP-2"), lane.x + lane.width * 0.45, lane.y + lane.height * 0.68);
    await shoot(page, "ana-19-request-board", { mouse: null });
  }),
  scene(["ana-21-org-areas"], { w: 1500, h: 930 }, async (page, m) => {
    // 横須賀港に依頼 2 件（1 件は地域の形に合わせる）、更新の日時を散らし、目印の出る地域を 1 つ
    const areas = await rows(m, "Alerts/FeatureServer/3"), reqs = await rows(m, `${REQ}/0`), at = (key) => areas.find((a) => a.NAMED_AREA_ID === key || a.NAME === key).OBJECTID;
    await m.edit(`${REQ}/0`, { updates: [{ attributes: { OBJECTID: reqs[0].OBJECTID, NAMED_AREA_ID: "NA-000101", AREA_FOLLOW: 1 } }, { attributes: { OBJECTID: reqs[2].OBJECTID, NAMED_AREA_ID: "NA-000101", AREA_FOLLOW: 0, STATUS: "停止" } }] });
    await m.edit("Alerts/FeatureServer/3", { updates: [["NA-000101", 2, "suzuki"], ["NA-000102", 40, "tanaka"], ["長浦港", 420, "tanaka"]].map(([key, d, who]) => ({ attributes: { OBJECTID: at(key), UPDATED_DATE: Date.now() - d * DAY, UPDATED_USER: who } })),
      adds: [{ attributes: { NAME: "富津 沖の泊地", NAMED_AREA_ID: "NA-000104", AREA_USE: "関心地域", ACTIVE: 1, UPDATED_DATE: Date.now() - 5 * DAY, UPDATED_USER: "sato" }, geometry: box(139.78, 35.3, 0.03) }] });
    await blank(page, { base: "none" });
    await add(page, "addInput-org_areas");
    const data = await page.evaluate(() => window.__analysis.dash.layout.value.panels[0].data);
    await arrange(page, { org_areas: [0, 0, 6, 13] });
    await addMap(page, "map", "共有の関心地域の地図", [6, 0, 6, 13], { data, text: `SELECT * FROM "${data}" WHERE AREA_USE <> '地名'`, mapOpts: { legend: false } });
    await arrange(page, {}, { title: "共有の関心地域の見直し", description: "一覧で見直し、地図で範囲を編集" });
    const list = part(page, "org_areas");
    await list.locator(".orgAreaRow").nth(3).waitFor({ timeout: 40_000 });
    await list.locator("select:has(option[value=stale])").selectOption("stale");
    await list.locator(".orgAreaRow").nth(3).locator("button").first().click();
    await list.locator(".orgAreaImages").waitFor({ timeout: 30_000 });
    await calm(page, 1500);
    // もう 1 か所足して（右下の三角）、頂点を直すところ
    const b = await page.locator("section[data-panel=map] .ol-viewport").boundingBox(), p = (x, y) => [b.x + b.width * x, b.y + b.height * y];
    await list.locator(".addPartButton").click();
    await page.mouse.click(...p(0.91, 0.64));
    await page.mouse.click(...p(0.975, 0.68));
    await page.mouse.dblclick(...p(0.94, 0.82));
    await list.locator(".removePartButton").waitFor({ timeout: 20_000 });
    await list.locator(".editVerticesButton").click();
    await page.locator(".mapDrawAsk").waitFor({ timeout: 20_000 });
    await page.mouse.move(...p(0.975, 0.68));
    await sleep(600);
    await shoot(page, "ana-21-org-areas", { mouse: null });
  }),
  scene(["ana-21-plan-files"], { w: 1500, h: 770 }, async (page, m) => {
    const list = [["千葉港 岸壁", 140.08, 35.58, 520, "光学", 3], ["富津 臨時", 139.82, 35.3, 300, "SAR", 2], ["観音崎 定点", 139.74, 35.25, 500, "光学", 2], ["館山 定点", 139.85, 34.98, 600, "SAR", 3],
      ["那覇 臨時", 127.68, 26.21, 800, "光学", 2], ["釧路 定点", 144.38, 42.98, 650, "SAR", 3], ["羽田沖 臨時", 139.8, 35.53, 400, "光学", 2]];
    await m.edit(`${REQ}/0`, { adds: list.map(([name, x, y, pr, kind, team], k) => ({ attributes: { REQ_ID: `CAP-P${k + 1}`, REQ_NAME: name, MANAGEMENT_NO: `M-${k + 11}`, REQUEST_GROUP: `第${team}班`, CATEGORY: name.endsWith("定点") ? "定点" : "臨時",
      ACHIEVE: name.endsWith("定点") ? "毎回" : "期間内1回", REPEAT: name.endsWith("定点") ? "毎日" : "", STATUS: "有効", PRIORITY: pr, BOOST: 0, KIND: kind, SERIES: "", LOOK_SIDE: "任意", ORBIT_DIR: "任意", TIME_OF_DAY: kind === "SAR" ? "夜" : "任意",
      CLOUD_NO_GO: kind === "光学" ? 60 : null, SHAPE_KIND: "範囲", REQUESTER: "suzuki", START_AT: today() - 2 * DAY, END_AT: today() + 14 * DAY, CREATED_AT: today() - 3 * DAY, UPDATED_AT: today() - 3 * DAY }, geometry: box(x - 0.02, y - 0.02, 0.04) })) });
    await blank(page);
    await add(page, "addInput-plan_files");
    await arrange(page, { plan_files: [0, 0, 12, 9] }, { title: "明日の撮像計画", description: "撮像計画ファイル出力（採用・見送りと順番、書き出し）" });
    const plan = part(page, "plan_files"), card = (name) => plan.locator(".planCard", { hasText: name }).first(), ready = () => plan.locator("button.planImprove:not([disabled])").waitFor({ timeout: 40_000 });
    await plan.locator("select:has(option[value=MOCK-OPT])").selectOption("MOCK-OPT");
    await plan.locator("button.planRun").click();
    await card("那覇").waitFor({ timeout: 60_000 });
    // 那覇 を手で見送りにして、千葉港 を 2 番目へ動かしているところ
    const held = await plan.locator("[data-lane=held]").boundingBox();
    await drag(page, card("那覇"), held.x + held.width / 2, held.y + 80);
    await page.mouse.up();
    await plan.locator("[data-lane=held] .planCard", { hasText: "那覇" }).waitFor({ timeout: 40_000 });
    await ready();
    await calm(page);
    const second = await plan.locator("[data-lane=taken] .planCard").nth(1).boundingBox();
    await drag(page, card("千葉港"), second.x + second.width * 0.4, second.y + 6);
    await shoot(page, "ana-21-plan-files", { mouse: null });
  }, { seed: false }, { args: ["--export-folder", "D:/撮像計画"] }),
  scene(["ana-21-quota"], { w: 1400, h: 890 }, async (page, m) => {
    const T = { 1: ["第1班", "TEAM-000001"], 2: ["第2班", "TEAM-000002"], 3: ["第3班", "TEAM-000013"], 11: ["第1班 港湾", "TEAM-000011"] }, of = (n) => (n ? { REQUEST_GROUP: T[n][0], TEAM_ID: T[n][1] } : {}), day = dayOf(today());
    await m.edit(`${REQ}/2`, { adds: [{ attributes: { GROUP_NAME: T[11][0], TEAM_ID: T[11][1], MEMBERS: "tanaka", SORT_ORDER: 1, ACTIVE: 1, PARENT_GROUP: "第1班", PARENT_TEAM_ID: T[1][1] } }, { attributes: { GROUP_NAME: T[3][0], TEAM_ID: T[3][1], MEMBERS: "kato", SORT_ORDER: 3, ACTIVE: 1 } }] });
    const [share] = await rows(m, `${REQ}/7`), year = share.YEAR_START, spot = { SENSOR: "SAR-Y", SENSOR_MODE: "スポットライト", QUOTA_ID: share.QUOTA_ID, YEAR_START: year };
    await m.edit(`${REQ}/7`, { adds: [{ attributes: { ...spot, ...of(3), SHARE_SCENES: 60 } }] });
    // スポットライト: 第1班 150 − 140 − 見込み 5（港湾）= 5、第2班 150 − 126 − 8 = 16、第3班 60 − 37 = 23、未配分 40 − 10 = 30
    const shot = (n, mode, team, scenes, captured = "撮像済み", sensor = "SAR-Y") => ({ attributes: { SHOT_ID: `CAP-${n}`, TARGET_DAY: day, SYSTEM: sensor, SATELLITE: `${sensor}1`, SENSOR: sensor, SENSOR_MODE: mode, SCENES: scenes, SHOT_COUNT: 1, CAPTURED: captured, ...of(team) },
      geometry: box(139.85, 35.35, 0.05) });
    await m.edit(`${REQ}/3`, { adds: [shot(1, "スポットライト", 1, 140), shot(2, "スポットライト", 11, 5, null), shot(3, "スポットライト", 2, 126), shot(4, "スポットライト", 2, 8, null), shot(5, "スポットライト", 3, 37), shot(6, "スポットライト", 0, 10),
      shot(7, "ストリップマップ", 2, 96), shot(8, "ストリップマップ", 3, 41), shot(9, null, 1, 212, "撮像済み", "OPT-X1")] });
    await m.edit(`${REQ}/1`, { adds: [[2, 11], [4, 2]].map(([n, team]) => ({ attributes: { RUN_ID: "cap", TARGET_DAY: day, REQ_ID: `REQ-CAP-${n}`, REQ_NAME: "東京湾", SYSTEM: "SAR-Y", SCENES: 1, RESULT: "採用", SHOT_ID: `CAP-${n}`, ...of(team) }, geometry: box(139.85, 35.35, 0.05) })) });
    await m.edit(`${REQ}/8`, { adds: [{ attributes: { LOG_ID: "CAP-L1", ...spot, ACTION: "設定", SHARES: "第1班 130・第2班 170・第3班 60", REASON: "年度の初め", ACTOR: "suzuki", ACTED_AT: Date.parse(`${year}T09:30:00+09:00`) } },
      { attributes: { LOG_ID: "CAP-L2", ...spot, ACTION: "移す", FROM_GROUP: "第2班", TO_GROUP: "第1班", SCENES: 20, REASON: "臨時の増加", ACTOR: "suzuki", ACTED_AT: today() - DAY + 15 * HOUR + 2 * 60_000 } }] });
    await blank(page);
    await add(page, "addInput-quota");
    await arrange(page, { quota: [0, 0, 12, 12] }, { title: "年間撮像上限とチームの配分", description: "撮像計画の担当" });
    const card = part(page, "quota").locator(".quotaCard", { has: page.locator("[data-team='第3班']") }).filter({ hasText: "スポットライト" }), team = (name) => card.locator(`[data-team='${name}']`);
    await team("第1班").waitFor({ timeout: 40_000 });
    await calm(page);
    const a = await team("第2班").boundingBox(), b = await team("第1班").boundingBox();
    await page.mouse.move(a.x + 30, a.y + a.height / 2);
    await page.mouse.down();
    await page.mouse.move(a.x + 40, a.y + a.height / 2 + 8, { steps: 3 });
    await page.mouse.move(b.x + 30, b.y + b.height / 2, { steps: 10 });
    await page.mouse.up();
    await page.locator("[role=dialog] input").last().fill("撮像の集中");
    await shoot(page, "ana-21-quota");
  }),
];
