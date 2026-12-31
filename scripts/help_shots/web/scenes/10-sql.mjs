// SQL・地図 とネットワーク図の写真。
// データは模擬サーバーのサンプルに、東京湾の船舶の観測記録 180 件（撮る日の前の 25 日）を足す。関心地域はサンプルの 4 つ（東京湾・横須賀港・横須賀本港・長浦港）。
import { tmpdir } from "node:os";
import { join } from "node:path";
import { open, pages, python, shoot, sleep } from "../lib.mjs";
import { DAY, served } from "../board.mjs";

/** 撮る日の n 日前の 0 時（日本時間）。 */
const before = (n) => Math.floor((Date.now() + 9 * 3600_000) / DAY) * DAY - 9 * 3600_000 - n * DAY;
const ymd = (ms) => new Date(ms + 9 * 3600_000).toISOString().slice(0, 10);
const SINCE = ymd(before(25));

/** いつも同じ乱数（撮るたびに変えない）。 */
function dice(seed) {
  let a = seed;
  const next = () => { a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  return { next, pick: (list) => list[Math.floor(next() * list.length)], gauss: () => Math.sqrt(-2 * Math.log(1 - next())) * Math.cos(2 * Math.PI * next()) };
}
const KINDS = [["船舶 > 貨物船", 150, 0.42], ["船舶 > 貨物船 > コンテナ船", 290, 0.2], ["船舶 > 支援船", 45, 0.18], ["船舶 > タンカー", 240, 0.2]];
// 船のいる所（経度・緯度・散らばり）
const SPOTS = [[139.835, 35.585, 0.02], [139.8, 35.44, 0.03], [139.955, 35.52, 0.03], [139.7, 35.41, 0.012], [139.765, 35.275, 0.02], [139.86, 35.4, 0.012], [139.775, 35.35, 0.02], [140.05, 35.57, 0.012]];
const uuid = (n) => `00000000-0000-0000-0000-${n.toString(16).padStart(12, "0")}`;
/** hot: 最後の 6 日に横浜の沖へ集める数（時空間ホットスポットの写真）。 */
async function ships(m, hot = 0) {
  const r = dice(4);
  const adds = [];
  const put = (i, x, y, t) => {
    const roll = r.next();
    let sum = 0;
    const [kind, length] = KINDS.find(([, , p]) => roll < (sum += p)) ?? KINDS[0];
    adds.push({ attributes: { OBS_ID: uuid(5000 + i), IMAGE_ID: `OPTX1_${String(i).padStart(4, "0")}`, IMAGE_NAME: "x.tif", IMAGE_TIME: t, OBJECT_ID: uuid(9000 + i), OBJECT_NAME: `船舶-${i + 3}`, KIND: kind,
      ACTIVITY: r.pick(["停泊", "停泊", "航行", "荷役", "入港"]), PRESENT: 1, LENGTH_M: Math.round(length * (0.8 + 0.4 * r.next())), HEADING: Math.floor(r.next() * 360), CONFIDENCE: r.pick(["確実", "推定"]),
      OBSERVER: "suzuki", CREATED_AT: t + DAY / 4, UPDATED_AT: t + DAY / 4 }, geometry: { x, y } });
  };
  const at = (day) => before(day) + r.pick([10.5, 13.5, 14.5]) * 3600_000;
  for (let i = 0; i < 180; i++) {
    const [x, y, s] = r.pick(SPOTS);
    put(i, x + r.gauss() * s * 0.6, y + r.gauss() * s * 0.6, at(1 + Math.floor(r.next() * 25)));
  }
  for (let i = 0; i < hot; i++) put(180 + i, 139.69 + r.gauss() * 0.018, 35.42 + r.gauss() * 0.018, at(1 + Math.floor(r.next() * 5)));
  await m.edit("Observations/FeatureServer/0", { adds });
}

/** SQL・地図 の画面を開く（背景地図は地理院の淡色）。 */
async function sqlView(s, w, h, view = "viewSql") {
  const page = await open(s.url, { w, h, view });
  await page.addStyleTag({ content: "#status{display:none!important}" });
  if (view === "viewSql") await page.waitForSelector(".editor textarea");
  await sleep(300);
  await page.evaluate(() => { document.activeElement?.blur(); window.__analysis.map.chooseBaseMap("gsi-pale", false); });
  return page;
}
const mode = (page, m) => page.evaluate((x) => { window.__analysis.sql.mode.value = x; }, m);
/** 入力欄に問いを入れて実行する。結果の行数を返す（失敗は fails のときだけ許す）。 */
async function ask(page, text, { show = "", fails = false } = {}) {
  await page.evaluate((x) => { const s = window.__analysis.sql; s[s.lang.value === "sparql" ? "sparql" : "sql"].value = x; }, text);
  await sleep(200);
  const [error, rows] = await page.evaluate(async () => { const s = window.__analysis.sql; await s.run(); return [s.error.value, s.result.value?.rows.length]; });
  if (Boolean(error) !== fails) throw new Error(`${text.slice(0, 60)}: ${error || "失敗するはずの問いが通った"}`);
  if (show) await page.evaluate((x) => window.__analysis.sql.showResult(x), show);
  await sleep(1200);
  return rows;
}
const BY_KIND = `SELECT KIND AS 種別, COUNT(*) AS 件数\nFROM TBL_OBSERVATION\nWHERE IMAGE_TIME >= '${SINCE}'\nGROUP BY KIND\nORDER BY 件数 DESC`;
const SHIPS = (name, more = "") => `-- ${name}\nSELECT OBJECT_NAME, KIND, ACTIVITY, IMAGE_TIME, LENGTH_M, SHAPE\nFROM TBL_OBSERVATION\nWHERE KIND LIKE '船舶%'${more} AND IMAGE_TIME >= '${SINCE}'`;

/** 組み立ての図を読み込んで実行し、カードごとの件数を数える。 */
async function flow(page, nodes, links, picked) {
  await mode(page, "flow");
  await page.waitForSelector(".flowCanvas .react-flow__pane");
  const file = { format: "mikage-sql-flow", version: 2, savedAt: "", out: null, nodes: nodes.map(([id, kind, x, y, set]) => ({ id, kind, pos: { x, y }, ...set })), links: links.map(([from, to, port]) => ({ from, to, port })) };
  await page.locator(".flowShelf input[type=file]").setInputFiles({ name: "図.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(file)) });
  await page.waitForSelector(`[data-node=${nodes.at(-1)[0]}]`);
  await sleep(1500);
  await page.evaluate(() => window.__analysis.sql.run());
  await page.locator(".flowCanvas > button").click();
  await page.waitForFunction(() => !document.querySelector(".flowCanvas > button").disabled, null, { timeout: 60_000 });
  await sleep(1000);
  await page.locator(`[data-node=${picked}]`).click();
  await sleep(500);
}

/** 模擬サーバーとページのサーバーを立てて撮る。 */
const scene = (shots, run, { hot = 0, args = [] } = {}) => ({
  shots,
  run: async ({ want }) => {
    const m = await served({ seed: (x) => ships(x, hot) }), s = await pages(m, { args });
    try { await run(s, want); } finally { s.close(); m.close(); }
  },
});

const HISTORY = join(tmpdir(), `mikage-shots-history-${process.pid}.sqlite`);
const db = (sql) => python("-c", "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);c.executescript(sys.argv[2]);c.commit()", HISTORY, sql);

export const scenes = [
  scene(["ana-01-sql", "ana-49-sql-map", "ana-53-flow", "ana-54-flow-parts", "ana-50-nearest-area"], async (s, want) => {
    if (want("ana-01-sql")) {
      const page = await sqlView(s, 1200, 780);
      await ask(page, BY_KIND, { show: "chart" });
      await shoot(page, "ana-01-sql");
    }
    if (want("ana-49-sql-map")) {
      const page = await sqlView(s, 1200, 780);
      await ask(page, SHIPS("停泊している船舶", " AND ACTIVITY = '停泊'"), { show: "map" });
      await page.locator(".mlayer button.keep").click();
      await sleep(500);
      await ask(page, SHIPS("荷役の船舶", " AND ACTIVITY = '荷役'"), { show: "map" });
      // 現在の結果は青、残したレイヤーは灰色の 1 色に
      await page.evaluate(() => {
        const m = window.__analysis.map;
        for (const l of m.layers.value) m.updateSpec(l.id, l.id === m.follow.value ? { color: "" } : { color: "", icon: { color: "#8a94a6" } });
        m.editing.value = null;
      });
      await page.evaluate(() => { window.__analysis.sql.folded.value = true; });
      await sleep(500);
      await page.locator(".mapTools button").first().click();
      await sleep(6000);
      await shoot(page, "ana-49-sql-map");
    }
    if (want("ana-53-flow")) {
      const page = await sqlView(s, 1240, 950);
      await flow(page, [
        ["table1", "table", 0, 0, { table: "TBL_OBSERVATION" }],
        ["filter1", "filter", 230, 0, { rules: [{ column: "KIND", op: "starts", value: "船舶" }, { column: "IMAGE_TIME", op: "ge", value: SINCE }] }],
        ["table2", "table", 230, 130, { table: "TBL_NAMED_AREA" }],
        ["near1", "near", 470, 50, { relation: "intersects", km: "10", columns: [{ name: "NAME", as: "地域" }] }],
        ["group1", "group", 700, 50, { group: [{ column: "地域", bin: "" }], figures: [{ function: "count", column: "", name: "" }] }],
      ], [["table1", "filter1", "in"], ["filter1", "near1", "left"], ["table2", "near1", "right"], ["near1", "group1", "in"]], "near1");
      await page.evaluate(() => { document.querySelector(".flowBuilder").style.height = "390px"; window.__analysis.sql.showResult("chart"); });
      await sleep(1500);
      await shoot(page, "ana-53-flow");
    }
    if (want("ana-54-flow-parts")) {
      const page = await sqlView(s, 1240, 860);
      await flow(page, [
        ["table1", "table", 230, 0, { table: "TBL_NAMED_AREA" }],
        ["table2", "table", 0, 110, { table: "TBL_OBSERVATION" }],
        ["class1", "class", 230, 110, { column: "KIND", paths: ["船舶 > 貨物船"] }],
        ["around1", "around", 480, 50, { how: "intersects", figures: [{ function: "count", column: "", name: "件数" }, { function: "max", column: "IMAGE_TIME", name: "最新" }] }],
        ["columns1", "columns", 730, 50, { columns: [{ name: "NAME", as: "地域" }, { name: "件数" }, { name: "最新" }] }],
      ], [["table1", "around1", "left"], ["table2", "class1", "in"], ["class1", "around1", "right"], ["around1", "columns1", "in"]], "around1");
      await shoot(page, "ana-54-flow-parts");
    }
    if (want("ana-50-nearest-area")) {
      const page = await sqlView(s, 1200, 780);
      // 例の題ではなく、中身（10 km の設定）で選ぶ
      const examples = page.locator(".sqlNav .example");
      for (let i = 0; i < await examples.count(); i++) {
        await examples.nth(i).click();
        if (await page.evaluate(() => window.__analysis.sql.sql.value.includes("近さkm"))) break;
      }
      await page.evaluate(() => window.__analysis.sql.run());
      await sleep(2500);
      // ID の列を送って、種別から距離までを写す
      await page.evaluate(() => { const x = document.querySelector(".resultTable"); const kind = [...x.querySelectorAll("th")].find((h) => h.textContent.trim() === "KIND"); x.scrollLeft += kind.getBoundingClientRect().left - x.getBoundingClientRect().left; });
      await shoot(page, "ana-50-nearest-area");
    }
  }),

  scene(["ana-02-hotspot"], async (s) => {
    const page = await sqlView(s, 1200, 960);
    await ask(page, SHIPS("東京湾の船舶"), { show: "map" });
    await page.evaluate(() => {
      window.__analysis.sql.showSide("analysis");
      window.__analysis.an.setParams({ kind: "hotspot", cellKm: 5, shape: "hex", step: 3, stepUnit: "day", nearKm: 0, back: 1 });
    });
    await sleep(500);
    await page.locator(".anForm button.primary").click();
    await page.waitForSelector(".anResult");
    await sleep(6000);
    await shoot(page, "ana-02-hotspot");
  }, { hot: 70 }),

  scene(["ana-40-history"], async (s) => {
    let page = await sqlView(s, 1200, 760);
    await mode(page, "sparql");
    await ask(page, "SELECT ?地域 ?名前 WHERE {\n  ?地域 a 種類:地域 ; rdfs:label ?名前\n}");
    await mode(page, "sql");
    await ask(page, `-- 対象物ごとの記録（月次の報告用）\nSELECT OBJECT_NAME, COUNT(*) AS 件数 FROM TBL_OBSERVATION WHERE IMAGE_TIME >= '${ymd(before(55))}' GROUP BY OBJECT_NAME ORDER BY 件数 DESC`);
    await ask(page, "SELECT STATUS, COUNT(*) AS 件数 FROM TBL_IMAGING_REQUEST GROUP BY STATUS ORDER BY 件数 DESC");
    await ask(page, `SELECT KIND, COUNT(*) AS 件数 FROM TBL_OBSERVATION WHERE IMAGE_TIM >= '${SINCE}' GROUP BY KIND`, { fails: true });
    const last = `-- 種類ごとの観測記録の数\n${BY_KIND.replace("KIND AS 種別", "KIND")}`;
    await ask(page, last);
    await page.close();
    // 固定・回数・昨日の分（ページを開いてからでは作れない）
    db("UPDATE queries SET pinned=1, times=4 WHERE text LIKE '-- 対象物ごと%'; UPDATE queries SET at=at-86400000, times=2 WHERE text LIKE 'SELECT STATUS%' OR lang='sparql';");
    page = await sqlView(s, 1200, 760);
    await ask(page, last, { show: "chart" });
    await page.locator("#btnHistory").click();
    await sleep(1200);
    await shoot(page, "ana-40-history");
  }, { args: ["--query-history", HISTORY] }),

  scene(["ana-48-reference", "ana-48-reference-sparql"], async (s, want) => {
    if (want("ana-48-reference-sparql")) {
      const page = await sqlView(s, 1240, 800);
      await mode(page, "sparql");
      await ask(page, "# 地域ごとの観測記録の件数\nSELECT ?地域名 (COUNT(?記録) AS ?件数)\nWHERE {\n  ?記録 a 種類:観測記録\n  ?記録 関係:地域/rdfs:label ?地域名\n}\nGROUP BY ?地域名\nORDER BY DESC(?件数)", { fails: true });
      await page.locator(".refFix").click();
      await sleep(1200);
      await shoot(page, "ana-48-reference-sparql", { of: { x: 300, y: 50, width: 940, height: 690 } });
    }
    if (want("ana-48-reference")) {
      const page = await sqlView(s, 1240, 800);
      await page.locator(".sqlBar .refButton").click();
      await page.waitForSelector(".refPane");
      await page.locator(".refPane input[type=search]").fill("月ごと");
      await page.locator(".refRow[data-id=howto_month]").click();
      await sleep(500);
      await page.locator(".refPane .refInsert").first().click();
      await sleep(400);
      await page.evaluate(() => window.__analysis.sql.run());
      await sleep(2000);
      await shoot(page, "ana-48-reference", { of: { x: 300, y: 50, width: 940, height: 750 } });
    }
  }),

  scene(["ana-33-aoi-sql", "ana-33-aoi-draw"], async (s, want) => {
    const page = await sqlView(s, 1200, 760);
    await page.evaluate((x) => { window.__analysis.sql.sql.value = x; }, "SELECT KIND, COUNT(*) AS 件数\nFROM TBL_OBSERVATION\nWHERE IN_AOI(SHAPE, '横須賀港, 個人:サンプルの岸壁', 2)\nGROUP BY KIND\nORDER BY 件数 DESC");
    await page.locator(".editor textarea").first().evaluate((t) => { t.focus(); const i = t.value.indexOf("IN_AOI") + 9; t.setSelectionRange(i, i); });
    await page.locator(".aoiInsert").click();
    await page.waitForSelector(".aoiList [role=treeitem]");
    await sleep(2500);
    if (want("ana-33-aoi-sql")) await shoot(page, "ana-33-aoi-sql");
    if (!want("ana-33-aoi-draw")) return;
    // 一覧の 1 つ目のアイコン付きのボタン（地図で描く）
    await page.locator(".aoiList button:has(svg.lucide-map-pinned), .aoiList button:has(svg.lucide-pencil)").first().click();
    await page.waitForSelector(".aoiMapBox canvas");
    await sleep(2500);
    const box = await page.locator(".aoiMapBox").boundingBox();
    for (const [x, y] of [[0.3, 0.3], [0.52, 0.22], [0.68, 0.42], [0.6, 0.72]]) { await page.mouse.click(box.x + box.width * x, box.y + box.height * y); await sleep(380); }
    await page.mouse.dblclick(box.x + box.width * 0.38, box.y + box.height * 0.66);
    await sleep(3000);
    await shoot(page, "ana-33-aoi-draw", { of: ".aoiMap" });
  }),

  scene(["ana-03-icons"], async (s) => {
    const page = await sqlView(s, 1200, 820, "viewGraph");
    await page.locator("#btnIcons").click();
    // 種類の一覧の中の「撮像依頼」
    await page.locator(".icoRow button[aria-label^=撮像依頼の]").first().click();
    await page.locator(".icoPick").waitFor();
    await page.locator(".icoPick .icoChoices").first().locator("button").nth(2).click(); // ひし形
    await page.locator(".icoPick .icoChoices .swatch").nth(1).click();
    await page.locator(".icoChoices.glyphs button").nth(37).click(); // カメラ
    const box = await page.locator("dialog.modal", { has: page.locator(".icoPick") }).boundingBox();
    await shoot(page, "ana-03-icons", { of: { x: box.x - 100, y: box.y - 68, width: box.width + 200, height: box.height + 135 } });
  }),
];
