// 入力の部品（ana-17-inputs・ana-18-inputs-2・ana-17-inputs-3）。欄は部品の中の順番で指す（言葉は変わるため）。
import { python, shoot } from "../lib.mjs";
import { DAY, add, addMap, arrange, blank, calm, choose, look, minuteOf, panel, part, scene, settled, sleep, today } from "../plan-boards.mjs";

/** 確認待ちの記録（提出したのは sato と tanaka）を、MIKAGE の書き方で足す。 */
const REVIEWS = `
import sys
from mikage.core.analysis_server import _ask_directly
from mikage.core.config import load_jsonc
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.obs.api import reviews as rv
config = load_jsonc(open(sys.argv[1], encoding="utf-8").read())
e = PlainInputEnv(lambda: {"config": config}, _ask_directly)
ids = tuple(str(r["attributes"]["OBS_ID"]) for r in e.client().query_all(config["observationStores"][0]["url"], "1=1", None, geometry=False, limit=3, cut=True))
first, second = sys.argv[2:4]
e.book().reviews.save([
    rv.new_review(state=rv.WAITING, image_id=second, image_name=second, area_name="浦賀水道", subjects=("tanaka",), record_ids=ids[:1]),
    rv.new_review(state=rv.WAITING, image_id=first, image_name=first, area_name="横須賀本港", subjects=("sato",), record_ids=ids, check_notes="点検: 向きなし 1 件")])
`;
/** 模擬サーバーの画像の ID（衛星の名前の頭で）。 */
async function imageOf(m, sat) {
  const q = new URLSearchParams({ where: `SENSOR_NAME = '${sat}'`, outFields: "IMG_ID", orderByFields: "ACQ_TIME", returnGeometry: "false", f: "json" });
  return (await (await fetch(`${m.rest}/Catalog/FeatureServer/0/query?${q}`)).json()).features[0].attributes.IMG_ID;
}
const input = (p, n) => p.locator("input:not([type=checkbox]):not([type=radio])").nth(n);
/** 地図のパネルの中の点（0〜1 の割合）を押す。 */
export async function press(page, fx, fy, { double = false, id = "map" } = {}) {
  const b = await page.locator(`section[data-panel="${id}"] .ol-viewport`).boundingBox();
  const at = [b.x + b.width * fx, b.y + b.height * fy];
  if (double) await page.mouse.dblclick(...at); else await page.mouse.click(...at);
}

export const scenes = [
  scene(["ana-17-inputs"], { w: 1600, h: 1000 }, async (page, m) => {
    python("-c", REVIEWS, m.config, await imageOf(m, "OPT-X1"), await imageOf(m, "SAR-Y1"));
    await blank(page);
    await add(page, "addImageCards", "addInput-review", "addInput-work", "addInput-check", "addInput-handover");
    await page.locator("article.imageCard").first().waitFor({ timeout: 20_000 });
    await arrange(page, { imageCards: [0, 0, 4, 12], review: [4, 0, 5, 7], handover: [4, 7, 5, 5], work: [9, 0, 3, 5], check: [9, 5, 3, 7] },
      { title: "手元の判読（入力）", description: "画像を選んで評価・判読済み・分担、記録の確認、引き継ぎメモ" });
    await page.locator("article.imageCard").nth(1).click();
    // 画像の評価: 画像全体を 一部・70%・理由 1 つで保存し、次の地名を 可 に（保存前）
    const review = part(page, "review"), whole = review.locator(".reviewRow[data-key='']");
    await whole.waitFor({ timeout: 20_000 });
    await whole.locator(".rating").nth(1).click();
    await whole.locator("select").first().selectOption("70");
    await whole.locator("button.reason").first().click();
    await review.locator(".saveReview").click();
    await page.waitForFunction(() => document.querySelector("[data-part=review] .saveReview")?.disabled, null, { timeout: 30_000 });
    await review.locator(".reviewRow").nth(1).locator(".rating").first().click();
    await part(page, "work").locator(".workRow .take").click();
    await part(page, "work").locator(".holder.mine").waitFor({ timeout: 30_000 });
    // 観測記録の確認: 1 件目を引き受けて、記録に一言
    const row = part(page, "check").locator(".checkRow").first();
    await row.locator("button").first().click();
    await row.locator(".takeReview").click();
    await row.locator(".finishReview").waitFor({ timeout: 30_000 });
    await row.locator("[data-record] input").first().fill("向きを確認");
    const memo = part(page, "handover");
    await memo.locator("textarea").first().fill("浦賀水道の SAR は明朝の撮像を優先");
    await memo.locator(".makeMemo").click();
    await memo.locator("textarea.memoText").waitFor({ timeout: 20_000 });
    await calm(page);
    await shoot(page, "ana-17-inputs");
  }),
  scene(["ana-18-inputs-2"], { w: 1400, h: 1230 }, async (page, m) => {
    // 承認待ちの依頼 2 件（第2班のまとめ役は suzuki）
    const { features: [team] } = await (await fetch(`${m.rest}/Requests/FeatureServer/2/query?${new URLSearchParams({ where: "TEAM_ID = 'TEAM-000002'", outFields: "OBJECTID", f: "json" })}`)).json();
    await m.edit("Requests/FeatureServer/2", { updates: [{ attributes: { OBJECTID: team.attributes.OBJECTID, COORDINATORS: "suzuki" } }] });
    const ring = (x, y, d = 0.04) => ({ rings: [[[x, y], [x, y + d], [x + d, y + d], [x + d, y], [x, y]]] });
    await m.edit("Requests/FeatureServer/0", { adds: [["木更津 臨時（追加）", 400, 139.875, 35.36], ["千葉港 岸壁", 600, 140.06, 35.56]].map(([n, pr, x, y], i) => ({ attributes: {
      REQ_ID: `AP-${i + 1}`, REQ_NAME: n, REQUEST_GROUP: "第2班", TEAM_ID: "TEAM-000002", CATEGORY: "臨時", ACHIEVE: "期間内1回", STATUS: "申請中", PRIORITY: pr, BOOST: 0, KIND: "光学", REQUESTER: "sato",
      START_AT: today() + DAY, END_AT: today() + 6 * DAY, CREATED_AT: today(), UPDATED_AT: today() + i * 20_000 }, geometry: ring(x, y) })) });
    await blank(page, { base: "none" });
    await add(page, "addInput-reference", "addInput-events", "addInput-approval", "addInput-interests");
    await arrange(page, { reference: [0, 0, 4, 9], events: [4, 0, 4, 9], approval: [0, 9, 8, 5], interests: [8, 5, 4, 9] }, { editing: true, layout: { height: "scroll" } });
    await page.evaluate(() => {
      const d = window.__analysis.dash;
      d.setDataDefs([...d.layout.value.data, { name: "観測記録", lang: "sql", text: "SELECT * FROM TBL_OBSERVATION", key: "OBS_ID" }], d.layout.value.links);
    });
    await addMap(page, "map", "地図", [8, 0, 4, 5], { data: "観測記録", text: 'SELECT * FROM "観測記録"' });
    await settled(page);
    await arrange(page, {}, { editing: true });
    await choose(panel(page, "events").locator("select").first(), 1); // イベントに入れる画像
    await look(page, "map", 139.746, 35.3, 12.4);
    await sleep(800);
    const at = today() + 16 * 3_600_000 + 24 * 20_000, ref = part(page, "reference").locator(".referenceForm");
    await ref.waitFor({ timeout: 20_000 });
    for (const [n, v] of [[0, "〇〇港で大型クレーン 2 基の設置"], [1, minuteOf(at).replace("T", " ")], [3, "〇〇新聞"], [4, `${minuteOf(at).slice(0, 10)} 朝刊 3 面`]]) await input(ref, n).fill(v);
    await choose(ref.locator("select").first(), 2);
    await ref.locator("textarea").first().fill("港の東岸壁に大型クレーン 2 基を設置。来月から稼働の見込み");
    await ref.locator(".drawButton").click();
    await page.locator(".mapDrawAsk").waitFor();
    await press(page, 0.4, 0.62);
    const ev = part(page, "events").locator(".eventForm");
    await input(ev, 0).fill("〇〇沖 地震");
    await ev.locator("select").first().selectOption("地震").catch(() => choose(ev.locator("select").first(), 1));
    await input(ev, 1).fill(minuteOf(at).replace("T", " "));
    await ev.locator(".drawButton").click();
    await page.locator(".mapDrawAsk").waitFor();
    for (const [x, y] of [[0.26, 0.38], [0.74, 0.26], [0.8, 0.76]]) await press(page, x, y);
    await press(page, 0.34, 0.86, { double: true });
    const ask = part(page, "approval");
    await ask.locator(".requestRow, [data-request]").first().locator("[role=checkbox], input[type=checkbox]").first().click();
    await ask.locator("textarea").first().fill("範囲を確認済み");
    await part(page, "interests").locator(".interestRow button").first().click();
    await calm(page);
    const top = await panel(page, "reference").boundingBox(), end = await panel(page, "interests").boundingBox();
    await shoot(page, "ana-18-inputs-2", { of: { x: top.x - 6, y: top.y - 6, width: end.x + end.width - top.x + 12, height: end.y + end.height - top.y + 12 } });
  }),
  scene(["ana-17-inputs-3"], { w: 1600, h: 920 }, async (page) => {
    await blank(page);
    await add(page, "addInput-obs_edit", "addInput-alert", "addInput-request", "addInput-outage");
    await arrange(page, { obs_edit: [0, 0, 4, 9], alert: [4, 0, 4, 5], outage: [4, 5, 4, 4], request: [8, 0, 4, 9] }, { title: "手元の作業（入力 3 段目）", description: "観測記録の編集・通報・撮像依頼・衛星の障害情報" });
    // 衛星の障害情報: 1 件登録して一覧に
    const out = part(page, "outage");
    await out.locator(".addOutage").click();
    await choose(out.locator("select").nth(1), 2);
    await input(out, 0).fill("姿勢制御の不具合");
    await input(out, 2).fill(minuteOf(today() + 3 * DAY + 18 * 3_600_000).replace("T", " "));
    await out.locator("label.check").nth(1).click();
    await out.locator(".saveOutage").click();
    await out.locator("[data-outage]").first().waitFor({ timeout: 30_000 });
    // 観測記録の編集: 1 件目の活動と確度を変え、備考を書き換える（保存前）
    const fix = part(page, "obs_edit");
    await choose(panel(page, "obs_edit").locator("select").first(), 1);
    await fix.locator(".obsEditRecords li").first().waitFor({ timeout: 20_000 });
    const marks = fix.locator("select"); // 対象・種別・活動・確度
    await choose(marks.nth(2), 1);
    await choose(marks.nth(3), 1);
    await fix.locator("label.check").last().click();
    await fix.locator("textarea").first().fill("SAR で再確認。停泊位置は前回と同じ");
    // 通報: 2 件目を記録してコピー
    const alert = part(page, "alert");
    await choose(panel(page, "alert").locator("select").first(), 2);
    await alert.locator(".alertLine").first().waitFor({ timeout: 20_000 });
    await alert.locator(".sendAlert").click();
    await alert.locator(".reportedMark").first().waitFor({ timeout: 20_000 });
    // 撮像依頼（簡易）: 共有の関心地域で
    const ask = part(page, "request");
    await ask.locator("select:has(option[value=area])").selectOption("area");
    await page.waitForFunction(() => document.querySelectorAll("[data-part=request] datalist option, datalist option").length > 0, null, { timeout: 20_000 });
    await ask.locator("input[list]").fill(await page.evaluate(() => [...document.querySelectorAll("datalist option")].map((o) => o.value).find((v) => v.includes("NA-000001")) ?? ""));
    await input(ask, 0).fill("東京湾 臨時（光学）");
    await ask.locator("[data-sat] [role=checkbox]").nth(1).click();
    await ask.locator("textarea").first().fill("入港の確認。期間内に 1 回");
    await page.evaluate(() => document.activeElement?.blur());
    await calm(page);
    await shoot(page, "ana-17-inputs-3");
  }),
];
