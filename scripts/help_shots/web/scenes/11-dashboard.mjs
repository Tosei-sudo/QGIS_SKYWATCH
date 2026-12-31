// ダッシュボードの全体・機密区分・表示の上限・チュートリアル・大きさと見た目の写真。
import { IMG, L, OBS, P, dashboard, pages, shoot, sleep } from "../lib.mjs";
import { DAY, TOP, board, calm, chartOf, plain, served } from "../board.mjs";

const bar = (x, y, more) => chartOf("bar", x, y, more);
/** 模擬サーバーとページのサーバーを立てて撮る。config: 設定ファイルの文を変える。 */
const scene = (shots, run, options) => ({
  shots,
  run: async ({ want }) => {
    const m = await served(options);
    let s;
    try { s = await pages(m); await run(s, want, m); } finally { s?.close(); m.close(); }
  },
});

// 機密区分の設定（4 段・情報の種類 3 つ）。観測記録は秘密の営業情報、イベントは秘密の技術情報
const LEVELS = {
  levels: [{ code: "0", name: "公開" }, { code: "1", name: "社外秘", mark: "【社外秘】", color: "#1d4ed8" }, { code: "2", name: "秘密", mark: "【秘】", color: "#c2410c", note: "複製・転送は許可制" }, { code: "3", name: "極秘", mark: "【極秘】", color: "#991b1b", note: "取扱者限り" }],
  categories: [{ code: "B", name: "営業情報", mark: "営業" }, { code: "T", name: "技術情報", mark: "技術" }, { code: "P", name: "特許", mark: "特許" }],
  default: "社外秘",
};
const withLevels = (tables) => (text) => plain(text.replaceAll("モック観測記録", "共有")).replace("{", `{\n "classification": ${JSON.stringify({ ...LEVELS, tables })},`);

/** 表示の上限の写真: 区分のある観測記録 62 件（8 件が極秘）。 */
async function levelled(m) {
  const kinds = ["船舶 > 貨物船", "船舶 > 支援船", "航空機 > 輸送機", "車両"], levels = [null, null, "2", null, "3", null, "2", null], sorts = [null, "B", "T", null, "T", null, null];
  await m.edit("Observations/FeatureServer/0", { adds: Array.from({ length: 62 }, (_, i) => {
    const t = Date.now() - ((i * 5) % 28) * DAY;
    return { geometry: { x: 139.75 + ((i * 37) % 23 - 11) * 0.008, y: 35.4 + ((i * 17) % 19 - 9) * 0.008 }, attributes: { OBS_ID: `00000000-0000-0000-0000-${String(700000 + i).padStart(12, "0")}`, OBJECT_ID: `00000000-0000-0000-0000-${String(800000 + i).padStart(12, "0")}`,
      OBJECT_NAME: `対象-${i + 1}`, KIND: kinds[i % 4], PRESENT: 1, CONFIDENCE: "確実", OBSERVER: "suzuki", IMAGE_ID: "x", IMAGE_NAME: "x.tif", IMAGE_TIME: t, CREATED_AT: t, UPDATED_AT: t, SECURITY_LEVEL: levels[(i * 3) % 8], SECURITY_CATEGORY: sorts[(i * 2) % 7] } };
  }) });
}

/** 東京湾の動き（大きさと見た目の 2 枚）。 */
const BAY = [
  P("n1", "number", "観測記録", [0, 0, 3, 2], { data: "観測記録", text: `SELECT COUNT(*) AS "件数", SUM("PRESENT" = 1) AS "在" FROM "観測記録"`, number: { value: "件数", reference: "", unit: "件", icon: "eye", top: "直近 90 日", bottom: "うち在 {在} 件" } }),
  P("n2", "number", "在の船舶", [3, 0, 3, 2], { data: "観測記録", text: `SELECT COUNT(DISTINCT "OBJECT_ID") AS "隻" FROM "観測記録" WHERE "PRESENT" = 1 AND "KIND" LIKE '船舶%'`, number: { value: "隻", reference: "", unit: "隻", icon: "ship", top: "直近 90 日に確認" } }),
  P("g1", "gauge", "確度「確実」の割合", [6, 0, 3, 2], { data: "観測記録", text: `SELECT SUM("CONFIDENCE" = '確実') * 100.0 / COUNT(*) AS "割合" FROM "観測記録" WHERE "PRESENT" = 1`, gauge: { value: "割合", min: 0, max: 100, maxColumn: "", style: "bar", unit: "%", factor: 1, digits: 0, bands: [] } }),
  P("txt", "text", "今日のまとめ", [9, 0, 3, 2], { data: "観測記録", text: `SELECT COUNT(*) AS "件数", COUNT(DISTINCT "OBJECT_ID") AS "個体" FROM "観測記録"`, body: "観測記録 {件数} 件・個体 {個体}\n- 千葉港で大型船の集中入港\n- 羽田の輸送機は平常どおり" }),
  P("m1", "map", "観測記録の地図", [0, 2, 6, 5], { data: "観測記録", text: `SELECT * FROM "観測記録"`, map: [L("観測記録", "point")] }),
  P("c1", "chart", "種別ごとの件数", [6, 2, 6, 3], { data: "観測記録", text: `SELECT ${TOP} AS "大分類", COUNT(*) AS "件数" FROM "観測記録" GROUP BY 1 ORDER BY 2 DESC`, chart: bar("大分類", "件数", { opts: { labels: true } }) }),
  P("t1", "table", "最近の観測記録", [6, 5, 6, 4], { data: "観測記録", text: `SELECT substr("IMAGE_TIME", 1, 16) AS "撮像日時", "OBJECT_NAME" AS "名前", "KIND" AS "種別", "ACTIVITY" AS "活動", "CONFIDENCE" AS "確度" FROM "観測記録" ORDER BY "IMAGE_TIME" DESC` }),
  P("c2", "chart", "日ごとの件数", [0, 7, 6, 2], { data: "観測記録", text: `SELECT substr("IMAGE_TIME", 1, 10) AS "日", COUNT(*) AS "件数" FROM "観測記録" GROUP BY 1 ORDER BY 1`, chart: { kind: "area", x: "日", ys: ["件数"], color: "" } }),
];

// 「共通の条件」の :種類（空ならすべて）
const KIND = `(:種類 = '' OR KIND LIKE '%' || :種類 || '%')`;
const SHIP = `FROM TBL_OBSERVATION WHERE KIND LIKE '船舶%' AND PRESENT = 1 AND ${KIND}`;
const since = (days) => `IMAGE_TIME >= datetime(NOW(), '-${days} days')`;
const PORT = [
  P("a", "number", "観測記録（直近 30 日）", [0, 0, 3, 2], { text: `SELECT SUM(${since(30)}) AS 今, SUM(NOT (${since(30)})) AS 前 ${SHIP} AND ${since(60)}`, number: { value: "今", reference: "前", unit: "件", bottom: "前の 30 日 {比べる値}（{差}）" } }),
  P("b", "number", "平均の長さ", [3, 0, 3, 2], { text: `SELECT AVG(LENGTH_M) AS 長さ ${SHIP}`, number: { value: "長さ", reference: "", unit: "m", digits: 0 } }),
  P("c", "number", "航行中（直近 7 日）", [6, 0, 3, 2], { text: `SELECT COUNT(*) AS 件数 ${SHIP} AND ACTIVITY = '航行' AND ${since(7)}`, number: { value: "件数", reference: "", unit: "件", rules: [{ on: "value", op: ">=", value: 1, color: "#b91c1c", background: "" }] } }),
  P("d", "text", "見方", [9, 0, 3, 2], { body: "棒を押すと絞り込み（再び押すと解除）" }),
  P("e", "chart", "種類ごとの件数", [0, 2, 4, 6], { text: `SELECT KIND AS 種類, COUNT(*) AS 件数 ${SHIP} GROUP BY 1 ORDER BY 2 DESC`, chart: bar("種類", "件数"), pick: { column: "種類", param: "種類" } }),
  P("f", "map", "場所（直近 21 日。赤は航行中）", [4, 2, 8, 6], { text: `SELECT CASE ACTIVITY WHEN '航行' THEN '航行中' ELSE 'その他' END AS 状態, OBJECT_NAME, IMAGE_TIME, SHAPE ${SHIP} AND ${since(21)} ORDER BY 1`,
    map: [L("船舶", "point", { color: "状態", icons: { 航行中: { color: "#dc2626" }, その他: { color: "#2563eb" } } })] }),
  P("g", "chart", "日ごとの件数", [0, 8, 6, 5], { text: `SELECT substr(IMAGE_TIME, 1, 10) AS 日, COUNT(*) AS 件数 ${SHIP} GROUP BY 1 ORDER BY 1`, chart: { kind: "line", x: "日", ys: ["件数"], color: "" } }),
  P("h", "table", "最近の観測記録", [6, 8, 6, 5], { text: `SELECT substr(IMAGE_TIME, 1, 16) AS 撮像日時, KIND AS 種類, ACTIVITY AS 活動, LENGTH_M AS 長さ, OBSERVER AS 記録者 ${SHIP} ORDER BY IMAGE_TIME DESC LIMIT 50` }),
];

export const scenes = [
  scene(["ana-04-dashboard"], async (s) => {
    const page = await board(s, 1000, 860);
    await dashboard(page, { panels: PORT, title: "東京湾の船舶（例）", description: "観測記録の種類・推移・場所をまとめて見る" });
    await sleep(3000);
    await shoot(page, "ana-04-dashboard");
  }),

  scene(["ana-29-look-panel", "ana-29-look-board"], async (s, want) => {
    for (const name of ["ana-29-look-panel", "ana-29-look-board"].filter(want)) {
      const page = await board(s, 1500, 900);
      await dashboard(page, { panels: BAY, data: [OBS, IMG], title: "東京湾の動き", description: "ダミーデータ", editing: true });
      await page.evaluate((all) => {
        const d = window.__analysis.dash;
        if (all) {
          d.lookPanel.value = "";
          d.openLook();
          d.applyPreset("navy");
        } else {
          d.setPanelLook("c1", { text: 140, head: 120, bg: "#16324f", chart: "distinct" });
          d.openLook("c1");
        }
        d.dirty.value = false;
      }, name === "ana-29-look-board");
      await sleep(4000);
      await shoot(page, name);
    }
  }),

  scene(["ana-38-level"], async (s) => {
    const page = await board(s, 1360, 640);
    await dashboard(page, { title: "週の観測のまとめ", panels: [
      P("a", "chart", "種別ごとの件数", [0, 0, 6, 8], { text: `SELECT KIND AS 種別, COUNT(*) AS 件数 FROM TBL_OBSERVATION WHERE ${since(7)} GROUP BY 1 ORDER BY 2 DESC`, chart: bar("種別", "件数") }),
      P("b", "chart", "日ごとの件数", [6, 0, 6, 5], { text: `SELECT substr(IMAGE_TIME, 1, 10) AS 日, COUNT(*) AS 件数 FROM TBL_OBSERVATION WHERE ${since(28)} GROUP BY 1 ORDER BY 1`, chart: { kind: "line", x: "日", ys: ["件数"], color: "" } }),
      P("c", "table", "イベント", [6, 5, 6, 3], { text: "SELECT substr(START_AT, 1, 10) AS 開始, EVENT_NAME AS イベント, STATUS AS 状態 FROM TBL_EVENT ORDER BY 1 DESC" }),
    ] });
    await page.locator("#dashLevel").click();
    await page.waitForSelector(".levelWhy");
    await shoot(page, "ana-38-level");
  }, { config: withLevels({ TBL_OBSERVATION: { level: "秘密", categories: ["営業情報"] }, TBL_EVENT: { level: "秘密", categories: ["技術情報"] } }) }),

  scene(["ana-41-limit"], async (s) => {
    const page = await board(s, 1400, 860);
    await dashboard(page, { title: "港の週報", editing: true, data: [{ name: "観測記録", lang: "sql", text: "SELECT * FROM TBL_OBSERVATION", key: "" }], panels: [
      P("a", "chart", "種別ごとの件数", [0, 0, 6, 5], { data: "観測記録", text: "SELECT KIND AS 種別, COUNT(*) AS 件数 FROM 観測記録 GROUP BY 1 ORDER BY 2 DESC", chart: bar("種別", "件数") }),
      P("b", "table", "イベント", [6, 0, 6, 5], { text: "SELECT EVENT_NAME AS イベント FROM TBL_EVENT" }),
      P("c", "input", "引き継ぎメモ", [0, 5, 6, 5], { input: { part: "handover" } }),
    ] });
    await page.evaluate(() => { window.__analysis.dash.settingsOpen.value = true; });
    // 表示の上限の選択肢（なし・公開・社外秘・秘密・極秘）のある欄は、機密区分の欄の次
    await page.locator("[role=dialog] select", { has: page.locator("option[value='2']") }).last().selectOption("2");
    await page.locator(".capHidden").scrollIntoViewIfNeeded();
    await sleep(800);
    const box = await page.locator("[role=dialog]").boundingBox(), row = await page.locator(".capHidden").locator("xpath=../..").boundingBox();
    await shoot(page, "ana-41-limit", { of: { x: box.x + 1, y: row.y - 8, width: box.width - 2, height: row.height + 14 } });
  }, { seed: levelled, config: withLevels({ TBL_EVENT: "極秘" }) }),

  scene(["ana-45-tutorial-courses", "ana-45-tutorial-step"], async (s, want) => {
    const page = await board(s, 1360, 790);
    if (want("ana-45-tutorial-courses")) {
      await page.locator("#dashTutorial").click();
      // 進み具合: コース 1 は済み、コース 2 は手順 3 まで
      const second = await page.locator("[data-course]").nth(1).getAttribute("data-course");
      await page.evaluate((id) => localStorage.setItem("mikage.analysis.tutorial", JSON.stringify({ first: { at: 0, done: true }, [id]: { at: 3, done: false } })), second);
      await page.reload();
      await page.waitForFunction(() => window.__analysis?.S.cfg, null, { timeout: 60_000 });
      await calm(page);
      await page.locator("#dashTutorial").click();
      await page.locator("[data-course]").first().waitFor();
      await shoot(page, "ana-45-tutorial-courses", { of: "[role=dialog]", width: 660 });
      await page.keyboard.press("Escape");
    }
    if (!want("ana-45-tutorial-step")) return;
    await page.locator("#dashTutorial").click(); // コースの部品は、使うときに読む
    await page.locator("[data-course]").first().waitFor();
    await page.keyboard.press("Escape");
    await page.evaluate(() => { const a = window.__analysis; return a.tutorial.start(a.courses[0], 4); });
    await page.waitForSelector("#guideSpot");
    await sleep(1500);
    await shoot(page, "ana-45-tutorial-step");
  }),
];
