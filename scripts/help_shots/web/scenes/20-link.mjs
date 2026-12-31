// ダッシュボードの連動と絞り込み: 選択して絞り込む・地図の範囲・AOI・自動で結合・クロス集計表・分けて並べる・条件の欄。
import { L, IMG, P, dashboard, open, pages, settled, sleep } from "../lib.mjs";
import { addPanel, apply, arrange, board, choose, dayAgo, finish, loaded, panel, setting, snap, tiles, withData } from "../boards.mjs";

const JST = "'now', '+9 hours'";
/** 東京湾・伊勢湾・大阪湾・関門のまわりの船 260 件と、画像 24 枚（作りもの。日付は今日までの 3 週間）。 */
const SHIPS = `WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 260), h(k, x, y, m) AS (VALUES (0,139.78,35.45,1),(1,136.80,34.90,1),(2,135.30,34.55,1),(3,130.90,33.95,1))
SELECT i AS ID, CASE (i * 7) % 5 WHEN 0 THEN '貨物船' WHEN 1 THEN 'タンカー' WHEN 2 THEN '漁船' WHEN 3 THEN 'コンテナ船' ELSE '旅客船' END AS 種類, CASE h.k WHEN 0 THEN '東京湾' WHEN 1 THEN '伊勢湾' WHEN 2 THEN '大阪湾' ELSE '関門' END AS 海域,
 date(${JST}, '-' || ((i * 11) % 21) || ' days') AS 撮像日, h.x + (((i * 7919) % 101) - 50) / 520.0 AS LON, h.y + (((i * 104729) % 103) - 51) / 620.0 AS LAT FROM n JOIN h ON h.k = CASE WHEN i % 9 < 4 THEN 0 WHEN i % 9 < 6 THEN 1 WHEN i % 9 < 8 THEN 2 ELSE 3 END`;
const IMAGES = `WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 24), p AS (SELECT i, (CASE i % 4 WHEN 0 THEN 139.6 WHEN 1 THEN 136.6 WHEN 2 THEN 135.1 ELSE 130.7 END) + (i % 5) * 0.03 AS x, (CASE i % 4 WHEN 0 THEN 35.25 WHEN 1 THEN 34.7 WHEN 2 THEN 34.4 ELSE 33.8 END) + (i % 3) * 0.03 AS y FROM n)
SELECT i AS ID, 'IMG-' || printf('%03d', i) AS 画像ID, CASE i % 3 WHEN 0 THEN 'SAR' ELSE '光学' END AS センサー, date(${JST}, '-' || ((i * 5) % 21) || ' days') AS 撮像日, 'POLYGON ((' || x || ' ' || y || ', ' || (x+0.35) || ' ' || (y+0.06) || ', ' || (x+0.3) || ' ' || (y+0.36) || ', ' || (x-0.05) || ' ' || (y+0.3) || ', ' || x || ' ' || y || '))' AS SHAPE FROM p`;
const def = (name, text) => ({ name, lang: "sql", text, key: "ID", time: "-" });
const SEA = [def("観測", SHIPS), def("画像", IMAGES)];
const seaMap = (at) => P("m", "map", "観測の地図", at, { data: "観測", link: "filter", text: 'SELECT * FROM "観測"',
  map: [L("観測", "point", { place: { kind: "lonlat", lon: "LON", lat: "LAT" }, color: "種類", opacity: 0.9 })], mapOpts: { popup: true, legend: true } });
const seaCount = (at) => P("n", "number", "観測の件数", at, { data: "観測", text: 'SELECT COUNT(*) AS 件数 FROM "観測"', number: { value: "件数", reference: "", unit: "件" } });
const seaKinds = (at) => P("k", "chart", "種類ごと", at, { data: "観測", text: 'SELECT 種類, COUNT(*) AS 件数 FROM "観測" GROUP BY 1 ORDER BY 2 DESC', chart: { kind: "bar", x: "種類", ys: ["件数"], color: "" } });
const seaImages = (at) => P("i", "table", "画像の一覧", at, { data: "画像", text: 'SELECT 画像ID, センサー, 撮像日 FROM "画像" ORDER BY 撮像日 DESC' });

/** 半年分の観測記録 2,400 件（作りもの）。種別 8・地名 6・活動 3。横浜港だけ後半に増える。 */
const HALF = `WITH RECURSIVE k(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM k WHERE i < 2399), r AS (SELECT i, (i * 7919 + (i / 7) * 104729) % 1000 AS a, (i * 6007 + (i / 11) * 3571) % 1000 AS b0, (i * 4001 + (i / 13) * 911) % 1000 AS c, (i * 175.0 / 2400) AS d FROM k),
q AS (SELECT *, CASE WHEN d > 95 AND c % 5 = 0 THEN 400 WHEN d > 60 AND d < 90 AND c % 7 = 0 THEN 750 ELSE b0 END AS b FROM r)
SELECT i + 1 AS "OBJECTID", CASE WHEN a < 230 THEN '船舶 > 貨物船' WHEN a < 380 THEN '船舶 > タンカー' WHEN a < 470 THEN '船舶 > 支援船' WHEN a < 520 THEN '船舶 > 漁船' WHEN a < 690 THEN '航空機 > 旅客機' WHEN a < 790 THEN '航空機 > 輸送機' WHEN a < 930 THEN '車両 > トラック' ELSE '車両 > 重機' END AS "種別",
CASE WHEN b < 280 THEN '東京港' WHEN b < 500 THEN '横浜港' WHEN b < 660 THEN '川崎港' WHEN b < 800 THEN '千葉港' WHEN b < 910 THEN '木更津港' ELSE '横須賀港' END AS "地名",
CASE WHEN c < 450 THEN '停泊' WHEN c < 750 THEN '航行' ELSE '接岸' END AS "活動", 20 + (a * 3 + c) % 280 AS "全長",
strftime('%Y-%m-%d %H:%M:%S', julianday('${dayAgo(175)}') + d + i % 24 / 24.0) AS "撮像日時" FROM q`;
const HALF_DATA = [{ name: "観測記録", lang: "sql", text: HALF, key: "OBJECTID", time: "撮像日時" }];
const build = (o) => ({ data: "観測記録", build: { group: "", time: "", measure: "count", of: "", split: "", ...o } });
/** putPanel を通す（項目と値から SQL を作る）。 */
async function put(page, panels, data) {
  await page.evaluate(([p, d]) => { const h = window.__analysis.dash; h.create(p, d, [], {}); for (const x of p) h.putPanel(x); h.runAll(); h.editing.value = false; }, [panels, data]);
  await settled(page);
  await sleep(800);
}

/** 船の種別を散らし、撮像依頼に衛星の並びを入れる。 */
async function moreKinds(m) {
  const q = await (await fetch(`${m.rest}/Observations/FeatureServer/0/query?${new URLSearchParams({ where: "KIND LIKE '船舶%'", outFields: "OBJECTID,OBJECT_ID,KIND", returnGeometry: "false", f: "json" })}`)).json();
  const kinds = ["船舶 > 貨物船", "船舶 > 貨物船", "船舶 > 漁船", "船舶 > 貨物船", "船舶 > タンカー", "船舶 > 支援船", "船舶 > 漁船", "船舶 > 曳船", "船舶 > タンカー", "船舶 > 護衛艦", "船舶 > 支援船", "船舶 > 貨物船", "船舶 > タンカー", "船舶 > 漁船", "船舶 > 曳船"];
  const things = [...new Set(q.features.map((f) => f.attributes.OBJECT_ID))];
  await m.edit("Observations/FeatureServer/0", { updates: q.features.map(({ attributes: a }) => ({ attributes: { OBJECTID: a.OBJECTID, KIND: kinds[things.indexOf(a.OBJECT_ID) % kinds.length] } })) });
}

/** 撮像依頼に衛星の並び・別名・シリーズを入れ、依頼の履歴に撮像した画像を入れる（画像はカタログの新しい順）。 */
async function requestsBySatellite(m) {
  const REQ = "Requests/FeatureServer/0", DAY = 86400_000, now = Date.now();
  const query = async (layer, order = "") => (await (await fetch(`${m.rest}/${layer}/query?${new URLSearchParams({ where: "1=1", outFields: "*", returnGeometry: "false", orderByFields: order, f: "json" })}`)).json()).features.map((f) => f.attributes);
  const all = await query(REQ), of = (n) => all.find((a) => a.REQ_NAME === n);
  await m.edit(REQ, { updates: [{ attributes: { OBJECTID: of("横須賀 定点").OBJECTID, SATELLITES: "OPT-X1,OX2" } }, { attributes: { OBJECTID: of("木更津 臨時").OBJECTID, SERIES: "SAR-Y" } }] });
  const add = [["GL-1", "千葉港 岸壁", "光学", "OPT-X1,SAR-Y1", 139.95, 35.55], ["GL-2", "館山 定点", "光学", "OPT-X2", 139.85, 34.98], ["GL-3", "富津 臨時", "SAR", "SY1", 139.82, 35.3]];
  await m.edit(REQ, { adds: add.map(([id, name, kind, sats, x, y]) => ({ attributes: { REQ_ID: id, REQ_NAME: name, REQUEST_GROUP: "第1班", CATEGORY: name.includes("定点") ? "定点" : "臨時", STATUS: "有効", KIND: kind, SATELLITES: sats, SERIES: "",
    START_AT: now - 10 * DAY, END_AT: now + 20 * DAY, PRIORITY: 500, CREATED_AT: now - 11 * DAY, UPDATED_AT: now - 10 * DAY }, geometry: { rings: [[[x, y], [x, y + 0.04], [x + 0.04, y + 0.04], [x + 0.04, y], [x, y]]] } })) });
  const images = await query("Catalog/FeatureServer/0", "ACQ_TIME DESC");
  const shots = [["横須賀 定点", "OPT-X1"], ["千葉港 岸壁", "SAR-Y1"], ["館山 定点", "OPT-X2"], ["木更津 臨時", "SAR-Y2"]];
  await m.edit("Requests/FeatureServer/1", { adds: shots.flatMap(([n, sat]) => { const i = images.find((x) => x.SENSOR_NAME === sat); return i ? [{ attributes: { RUN_ID: "capture", REQ_ID: of(n)?.REQ_ID ?? add.find((a) => a[1] === n)[0], IMAGE_ID: i.IMG_ID, CAPTURED: "撮像済み" } }] : []; }) });
}

/** 5 人の保存したダッシュボード（テンプレートから）。false は共有しないもの。 */
async function ownBoards(m) {
  const own = { tanaka: [["captureRate"]], sato: [["shotPlan"], ["quotaYear", false]], yamada: [["requestFlow"], ["requestDesk"]], suzuki: [["weekly"], ["adoption"], ["images"]], kato: [["captureRate", false], ["adoption", false]] };
  const list = { title: "依頼の履歴を見る", shared: true, layout: { format: "mikage-dashboard", version: 1, panels: [{ id: "p", kind: "table", title: "履歴の一覧", x: 0, y: 0, w: 12, h: 8, lang: "sql", text: "SELECT * FROM TBL_REQUEST_HISTORY" }] } };
  await Promise.all(Object.entries(own).map(async ([user, templates]) => {
    const s = await pages(m, { user });
    const page = await open(s.url, { view: "viewDashboard" });
    const save = (b) => page.evaluate(async (b) => { const r = await fetch("mikage/dashboards/save", { method: "POST", body: JSON.stringify(b), headers: { "Content-Type": "application/json" } }); if (!r.ok) throw new Error(await r.text()); }, b);
    for (const [t, shared = true] of templates) {
      await page.locator("#dashTemplates").click();
      await page.locator(`.dashTemplate[data-template=${t}]`).click();
      await page.locator("#dashSave").waitFor();
      await save(await page.evaluate((shared) => { const d = window.__analysis.dash; return { title: d.item.value.title, layout: d.layout.value, shared }; }, shared));
      await page.evaluate(() => window.__analysis.dash.close(true));
      await page.locator("#dashTemplates").waitFor();
    }
    if (user === "suzuki") await save(list);
    await page.context().close();
    s.close();
  }));
}

export const scenes = [{
  shots: ["ana-06-link"],
  run: () => board({ w: 1040, h: 860, seed: true, before: moreKinds }, async (page) => {
    const obs = { name: "観測記録", lang: "sql", key: "OBJECTID", time: "撮像日時",
      text: "SELECT OBJECTID, IMAGE_TIME AS 撮像日時, KIND AS 種類, ACTIVITY AS 活動, LENGTH_M AS 長さ, IMAGE_ID AS 画像ID, SHAPE FROM TBL_OBSERVATION WHERE DELETED_AT IS NULL AND PRESENT = 1 AND KIND LIKE '船舶%'" };
    const images = { ...IMG, text: "SELECT IMG_ID, SENSOR_NAME AS センサー, ACQ_TIME FROM TBL_IMAGE_CATALOG" };
    const o = { data: "観測記録" };
    await dashboard(page, {
      title: "東京湾の船舶と画像（連動の例）", description: "棒・地図・表を押すと、他のパネルを絞り込み",
      data: [obs, images], links: [{ from: "観測記録", fromColumn: "画像ID", to: "画像", toColumn: "IMG_ID" }],
      panels: [
        P("n1", "number", "観測記録", [0, 0, 3, 1.5], { ...o, text: 'SELECT COUNT(*) AS 件数 FROM "観測記録"', number: { value: "件数", reference: "", unit: "件" } }),
        P("n2", "number", "画像", [3, 0, 3, 1.5], { data: "画像", text: 'SELECT COUNT(*) AS 枚数 FROM "画像"', number: { value: "枚数", reference: "", unit: "枚" } }),
        P("k", "chart", "種類ごとの件数", [0, 1.5, 6, 4.5], { ...o, text: 'SELECT 種類, COUNT(*) AS 件数 FROM "観測記録" GROUP BY 1 ORDER BY 2 DESC', chart: { kind: "bar", x: "種類", ys: ["件数"], color: "" } }),
        P("d", "chart", "日ごとの件数", [0, 6, 6, 6], { ...o, text: 'SELECT substr(撮像日時, 1, 10) AS 日, 活動, COUNT(*) AS 件数 FROM "観測記録" GROUP BY 1, 2 ORDER BY 1', chart: { kind: "line", x: "日", ys: ["件数"], color: "活動" } }),
        P("s", "chart", "センサーごとの画像", [6, 0, 6, 3], { data: "画像", text: 'SELECT センサー, COUNT(*) AS 枚数 FROM "画像" GROUP BY 1 ORDER BY 2 DESC', chart: { kind: "bar", x: "センサー", ys: ["枚数"], color: "" } }),
        P("m", "map", "場所", [6, 3, 6, 5.25], { ...o, text: 'SELECT * FROM "観測記録"', map: [L("観測記録", "point", { color: "活動" })], mapOpts: { popup: true, legend: false } }),
        P("t", "table", "観測記録の一覧", [6, 8.25, 6, 3.75], { ...o, text: 'SELECT OBJECTID, 撮像日時, 種類, 活動, 長さ, 画像ID FROM "観測記録" ORDER BY 撮像日時 DESC' }),
      ],
    });
    await page.evaluate(() => window.__analysis.dash.readWhole("画像"));
    await loaded(page);
    await settled(page);
    // 種類の 2 本と、センサーの 1 本を選ぶ
    await page.evaluate(() => {
      const d = window.__analysis.dash, of = (id) => d.layout.peek().panels.find((p) => p.id === id);
      const row = (id, v) => d.results.peek()[id].answer.rows.findIndex((r) => r[0] === v);
      d.selectRows(of("k"), [row("k", "船舶 > 漁船"), row("k", "船舶 > タンカー")]);
      d.selectRows(of("s"), [row("s", "SAR-Y1")]);
    });
    await settled(page);
    await tiles(page);
    await snap(page, "ana-06-link");
  }),
}, {
  shots: ["ana-28-map-range"],
  run: () => board({ w: 1150, h: 920 }, async (page) => {
    await dashboard(page, { title: "船の観測", data: SEA, panels: [
      { ...seaMap([0, 0, 6, 8]), mapOpts: { popup: true, legend: true, extent: true } }, seaCount([6, 0, 3, 2]), seaKinds([9, 0, 3, 5]), seaImages([6, 5, 6, 3]),
      P("s", "table", "海域ごと", [6, 2, 3, 3], { data: "観測", text: 'SELECT 海域, COUNT(*) AS 件数 FROM "観測" GROUP BY 1 ORDER BY 2 DESC' }),
    ] });
    await page.evaluate(() => { window.__analysis.followExtent.value = { box: [139.45, 35.1, 140.15, 35.75], at: 1 }; });
    await settled(page);
    await tiles(page);
    await snap(page, "ana-28-map-range");
  }),
}, {
  shots: ["ana-33-aoi-dashboard"],
  run: () => board({ w: 1200, h: 760 }, async (page) => {
    const aoi = { mode: "area", column: "", param: "", param2: "", style: "checks", multiple: true, values: [], by: "aoi", group: "parent",
      initial: { list: ["東京湾", "POLYGON ((136.55 34.6, 137.05 34.6, 137.05 35.1, 136.55 35.1, 136.55 34.6))"], lo: "2" } };
    await dashboard(page, { title: "船の観測", data: SEA, panels: [
      P("a", "selector", "AOI", [0, 0, 3, 8], { data: "観測", selector: aoi }),
      seaMap([3, 0, 5, 8]), seaCount([8, 0, 4, 2]), seaKinds([8, 2, 4, 3]), seaImages([8, 5, 4, 3]),
    ] });
    await tiles(page);
    await snap(page, "ana-33-aoi-dashboard");
  }),
}, {
  shots: ["ana-34-cross-table", "ana-35-small-charts"],
  run: ({ want }) => board({ w: 1100, h: 850, base: "" }, async (page) => {
    const D = (column, more = {}) => ({ column, time: "", ...more });
    const clip = { x: 0, y: 98, width: 1100, height: 752 };
    if (want("ana-34-cross-table")) {
      await put(page, [
        P("x", "cross", "種別 × 地名（件数）", [0, 0, 12, 5], { data: "観測記録", cross: { rows: [D("種別", { depth: 1 }), D("種別")], cols: [D("地名")], values: [{ measure: "count", of: "" }], subtotal: true, total: true, heat: true, sort: "total", show: "value", how: "prev" } }),
        P("m", "chart", "月ごとの件数", [0, 5, 6, 3], { ...build({ group: "撮像日時", time: "month" }), chart: { kind: "bar", x: "", ys: [], color: "" } }),
        P("a", "chart", "活動ごとの件数", [6, 5, 6, 3], { ...build({ group: "活動" }), chart: { kind: "bar", x: "", ys: [], color: "" } }),
      ], HALF_DATA);
      await panel(page, "x").locator("tbody tr", { hasText: "タンカー" }).locator("td").nth(1).click();
      await settled(page);
      await snap(page, "ana-34-cross-table", { of: clip });
    }
    if (want("ana-35-small-charts")) {
      const facet = (column, more = {}) => ({ facet: { column, sort: "total", axis: "same", max: 12, ...more } });
      await put(page, [
        P("f", "chart", "地名ごとの、週ごとの件数", [0, 0, 12, 4], { ...build({ group: "撮像日時", time: "week" }), chart: { kind: "line", x: "", ys: [], color: "" }, ...facet("地名") }),
        P("g", "chart", "活動ごとの件数（種別ごと）", [0, 4, 12, 4], { ...build({ group: "活動" }), chart: { kind: "bar", x: "", ys: [], color: "" }, ...facet("種別", { max: 8 }) }),
      ], HALF_DATA);
      await snap(page, "ana-35-small-charts", { of: clip });
    }
  }),
}, {
  shots: ["ana-07-arcgis"],
  run: () => board({ w: 1140, h: 912 }, async (page) => {
    // 東京湾の観測記録 422 件（作りもの。今日までの 64 日）
    const text = `WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 422), r AS (SELECT i, (i * i * 31 + i * 7919) % 1009 AS a, (i * i * 57 + i * 607) % 997 AS b, (i * i * 83 + i * 401) % 991 AS c FROM n)
SELECT i AS OBJECTID, CASE WHEN a < 330 THEN '船舶 > 貨物船' WHEN a < 560 THEN '船舶 > 支援船' WHEN a < 720 THEN '船舶 > 漁船' WHEN a < 890 THEN '車両 > トラック' ELSE '航空機 > 輸送機' END AS KIND,
 CASE WHEN c < 400 THEN '停泊' WHEN c < 790 THEN '接岸' ELSE '航行' END AS ACTIVITY, strftime('%Y-%m-%d %H:%M:%S', 'now', '+9 hours', 'start of day', '-' || (i * 64 / 422) || ' days', '-' || (i * 37 % 800) || ' minutes') AS IMAGE_TIME,
 CASE i % 4 WHEN 0 THEN 'suzuki' WHEN 1 THEN 'sato' WHEN 2 THEN 'yamada' ELSE 'tanaka' END AS OBSERVER, round(CASE WHEN a < 330 THEN 120 + b * 0.18 WHEN a < 560 THEN 40 + b * 0.09 ELSE 6 + b * 0.05 END, 1) AS LENGTH_M, round(c * 0.36, 1) AS HEADING,
 'OPTX' || (1 + i % 2) || strftime('_%Y%m%d_0130', 'now', '+9 hours', '-' || (i * 64 / 422 + 1) || ' days') AS IMAGE_ID,
 printf('POINT (%.5f %.5f)', 139.69 + b * 0.00026 + (c - 500) * 0.00019, 35.26 + b * 0.00034 - (c - 500) * 0.00013) AS SHAPE FROM r`;
    const o = { data: "観測記録" };
    const pick = (id, title, dock, selector) => P(id, "selector", title, [0, 0, 3, 2], { ...o, dock, selector: { mode: "list", column: "", param: "", param2: "", style: "buttons", multiple: false, values: [], initial: null, ...selector } });
    const title = "東京湾の観測（条件・ゲージ・リスト・詳細の例）", description = "上の欄で種類、左の欄で撮像日・長さを絞り込み";
    await dashboard(page, { title, description, data: [{ name: "観測記録", lang: "sql", text, key: "OBJECTID", time: "IMAGE_TIME" }], panels: [
      pick("c1", "種類", "top", { column: "KIND" }),
      pick("c2", "撮像日", "side", { mode: "date", column: "IMAGE_TIME" }),
      pick("c3", "長さ（m）", "side", { mode: "number", column: "LENGTH_M" }),
      P("n", "number", "観測記録", [0, 0, 4, 2], { ...o, text: 'SELECT COUNT(*) AS 件数 FROM "観測記録"', number: { value: "件数", reference: "", unit: "件", icon: "ship", top: "選択した条件の記録", rules: [{ on: "value", op: ">=", value: 1, color: "#c02020", background: "#fde2e1" }] } }),
      P("g", "gauge", "長さの平均", [4, 0, 4, 2], { ...o, text: 'SELECT AVG(LENGTH_M) AS 平均 FROM "観測記録"', gauge: { value: "平均", min: 0, max: 300, maxColumn: "", style: "meter", unit: "m", factor: 1, digits: 0, bands: [{ to: 80, color: "#1b9e77" }, { to: 160, color: "#f97316" }, { to: 300, color: "#dc2626" }] } }),
      P("p", "chart", "活動の割合", [8, 0, 4, 2], { ...o, text: 'SELECT ACTIVITY, COUNT(*) AS 件数 FROM "観測記録" GROUP BY 1 ORDER BY 2 DESC', chart: { kind: "pie", x: "ACTIVITY", ys: ["件数"], color: "", opts: { donut: 50 } } }),
      P("w", "chart", "週ごとの件数", [0, 2, 7, 3], { ...o, text: `SELECT date(IMAGE_TIME, 'weekday 0', '-6 days') AS 週, KIND, COUNT(*) AS 件数 FROM "観測記録" GROUP BY 1, 2 ORDER BY 1`, chart: { kind: "area", x: "週", ys: ["件数"], color: "KIND", opts: { stack: "stack", guides: [{ value: 20, label: "目安", color: "#c02020" }] } } }),
      P("l", "list", "記録の一覧", [7, 2, 5, 3], { ...o, text: 'SELECT * FROM "観測記録" ORDER BY IMAGE_TIME DESC', list: { line: "{KIND}（{ACTIVITY}）", sub: "{IMAGE_TIME}・{OBSERVER}", search: true } }),
      P("m", "map", "位置", [0, 5, 7, 4], { ...o, text: 'SELECT * FROM "観測記録"', map: [L("観測記録", "point", { color: "KIND" })], mapOpts: { popup: true, legend: true } }),
      P("d", "details", "選択した記録", [7, 5, 5, 4], { ...o, text: 'SELECT OBJECTID, KIND, ACTIVITY, IMAGE_TIME, OBSERVER, LENGTH_M, HEADING, IMAGE_ID FROM "観測記録" ORDER BY IMAGE_TIME DESC' }),
    ] });
    await apply(page, "c1", "c2", "c3");
    await finish(page, title, description);
    await choose(page, "c1", { list: ["船舶 > 貨物船"] });
    await choose(page, "c2", { preset: "30d" });
    await tiles(page);
    await snap(page, "ana-07-arcgis");
  }),
}, {
  shots: ["ana-20-generic-link"],
  run: () => board({ w: 1040, h: 620, base: "", before: requestsBySatellite }, async (page) => {
    await withData(page, [{ name: "衛星", lang: "sql", text: "SELECT * FROM TBL_SATELLITE", key: "SAT_NAME" }]);
    // 「データ…」の「追加」と同じ: 読み終わると、決まった列で自動で結合する
    for (const [n, t, k] of [["撮像依頼", "SELECT * FROM TBL_IMAGING_REQUEST", "REQ_ID"], ["画像", "SELECT * FROM TBL_IMAGE_CATALOG", "IMG_ID"]]) {
      await page.evaluate(([n, t, k]) => { const d = window.__analysis.dash, l = d.layout.peek(); d.setDataDefs([...l.data, { name: n, lang: "sql", text: t, key: k }], l.links); }, [n, t, k]);
      await loaded(page);
    }
    await page.waitForFunction(() => window.__analysis.dash.layout.value.data.length === 4, null, { timeout: 60_000 });
    await loaded(page);
    const sat = await addPanel(page, "blankTree", "satellite", { data: "衛星" });
    const table = (id, data, text) => page.evaluate(([id, data, text]) => { const d = window.__analysis.dash; d.putPanel({ ...d.blankPanel("table"), id, data, title: data, build: null, link: "filter", text }); }, [id, data, text]);
    await table("req", "撮像依頼", 'SELECT REQ_NAME AS "依頼", KIND AS "種別", SATELLITES AS "衛星", SERIES AS "シリーズ" FROM "撮像依頼" ORDER BY REQ_NAME');
    await table("img", "画像", 'SELECT IMG_ID, SENSOR_NAME FROM "画像" ORDER BY ACQ_TIME DESC');
    await page.evaluate(() => window.__analysis.dash.readWhole("画像"));
    await loaded(page);
    await arrange(page, { [sat]: [0, 0, 3, 11], req: [3, 0, 5, 11], img: [8, 0, 4, 11] });
    await sleep(2000);
    await choose(page, sat, { list: ["衛星:SAR-Y1"] });
    await finish(page, "衛星で撮像依頼と画像を絞り込み");
    await snap(page, "ana-20-generic-link", { of: { x: 0, y: 98, width: 1040, height: 304 } });
  }),
}, {
  shots: ["ana-36-impact-tell"],
  run: () => board({ w: 1120, h: 900, base: "", user: "tanaka", before: async (m) => { setting(m, (x) => x.replace(/"label":\s*"モック[^"]*"/g, '"label": ""')); await ownBoards(m); } }, async (page) => {
    await page.locator("#dashImpact").click();
    const idle = () => page.waitForFunction(() => !document.querySelector(".impactBusy") && document.querySelector(".impactSummary"), null, { timeout: 60_000 });
    const choice = (n) => page.locator(".impactView select").nth(n);
    await choice(0).locator("option[value=TBL_REQUEST_HISTORY]").waitFor({ state: "attached", timeout: 60_000 });
    await choice(0).selectOption("TBL_REQUEST_HISTORY");
    await choice(1).locator("option[value=CAPTURED]").waitFor({ state: "attached", timeout: 60_000 });
    await choice(1).selectOption("CAPTURED");
    await page.locator(".impactTable").waitFor();
    await idle();
    await page.locator("#impactTell").click();
    await page.locator(".impactTell").waitFor();
    await sleep(600);
    await snap(page, "ana-36-impact-tell", { of: "[role=dialog]", width: 560 });
  }),
}];
