// ダッシュボードの操作と作り方（位置で結合・タブ・計測、右クリックのメニュー、上限と見通し、日付の集計、式）。
import { DAY, HOUR, L, OBS, P, assemble, baseMap, calm, dice, mock, open, pages, report, save, settled, shoot, sleep, stop, template } from "../lib.mjs";

const log = async (page) => { if (process.env.VERBOSE) console.log("  " + await report(page)); };
const VIEW = { view: "viewDashboard", w: 1000, h: 800 };
const count = (patch = {}) => ({ group: "", time: "", measure: "count", of: "", split: "", ...patch });
const chart = (kind, opts) => ({ kind, x: "", ys: [], color: "", ...(opts ? { opts } : {}) });
const ymd = (t) => new Date(t + 9 * HOUR).toISOString().slice(0, 10);

/** 東京湾の海の上に散らした観測記録 420 件。 */
async function spread(m) {
  const d = dice(82), now = Date.now(), adds = [];
  for (let i = 0; i < 420; i++) {
    const kind = d.pick(["船舶 > 貨物船", "船舶 > 貨物船", "船舶 > 漁船", "船舶 > 支援船", "船舶 > 支援船 > 〇〇級"]);
    const t = now - Math.floor(d.between(1, 60) * DAY);
    // 横須賀港のまわりに寄せる（9 件に 1 件）、ほかは湾の全体に
    const [x, y] = i % 9 === 0 ? [d.between(139.70, 139.84), d.between(35.262, 35.345)] : [d.between(139.72, 139.95), d.between(35.20, 35.56)];
    adds.push({ attributes: { OBS_ID: `op-${i}`, OBJECT_ID: `op-${i}`, OBJECT_NAME: `${kind.split(" > ")[1]} ${i + 1}`, KIND: kind, PRESENT: 1, IMAGE_TIME: t, OBSERVER: d.pick(["suzuki", "sato", "tanaka"]), CONFIDENCE: "推定", ACTIVITY: d.pick(["停泊", "航行", "漁労"]) },
      geometry: { x, y } });
  }
  await m.edit("Observations/FeatureServer/0", { adds });
}

/** 模擬サーバーとページを立てて fn を走らせ、最後に止める。 */
async function board(seed, view, fn) {
  const m = await mock({ seed }), s = await pages(m);
  let page;
  try {
    page = await open(s.url, { ...VIEW, ...view });
    await fn(page);
  } finally { await stop(page, s, m); }
}

/** 上限の見通しに使う記録（SQL で作る。1 日 5 件を 400 日より前から。その前の年は 1 日 3 件。前の月の終わり近くに 1 日だけ多い日）。 */
function steady(month) {
  const odd = ymd(+month + 17 * DAY);
  return `WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 3999),
d AS (SELECT i, i / 5 AS b, i % 5 AS k, date('now', '-' || (i / 5) || ' days') AS DAY FROM n)
SELECT i AS ID, DAY || ' 09:00:00' AS DAY, CASE k WHEN 4 THEN '航空機' WHEN 2 THEN '車両' ELSE '船舶' END AS KIND,
  139.62 + ((i * 7) % 40) * 0.0125 AS LON, 35.30 + ((i * 11) % 32) * 0.0125 AS LAT FROM d WHERE b < 320 OR k <> 1 AND k <> 3
UNION ALL SELECT 9000 + i, '${odd} 09:00:00', '船舶', 139.80, 35.62 FROM n WHERE i < 16`;
}
const PORTS = `SELECT '東京港' AS NAME, 'POLYGON ((139.76 35.56, 139.88 35.56, 139.88 35.66, 139.76 35.66, 139.76 35.56))' AS SHAPE
UNION ALL SELECT '横浜港', 'POLYGON ((139.62 35.41, 139.72 35.41, 139.72 35.49, 139.62 35.49, 139.62 35.41))'
UNION ALL SELECT '川崎港', 'POLYGON ((139.72 35.47, 139.82 35.47, 139.82 35.54, 139.72 35.54, 139.72 35.47))'
UNION ALL SELECT '千葉港', 'POLYGON ((139.99 35.54, 140.12 35.54, 140.12 35.64, 139.99 35.64, 139.99 35.54))'
UNION ALL SELECT '横須賀港', 'POLYGON ((139.64 35.27, 139.74 35.27, 139.74 35.35, 139.64 35.35, 139.64 35.27))'`;

/** 日付の集計に使う画像（SQL で作る。2 年分で、夏に多い。登録までの日数はセンサーごとに違う）。 */
const IMAGES = `WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 1459),
r AS (SELECT i, (i * 7919 + 13) % 1000 / 1000.0 AS u, (i * 104729 + 7) % 997 / 997.0 AS v, datetime('now', '-' || (i / 2) || ' days', '-' || ((i * 37) % 600) || ' minutes') AS t FROM n),
s AS (SELECT *, CAST(strftime('%m', t) AS INTEGER) AS mm, CASE i % 4 WHEN 0 THEN 'OPT-X1' WHEN 1 THEN 'OPT-X2' WHEN 2 THEN 'SAR-Y1' ELSE 'SAR-Y2' END AS SENSOR_NAME FROM r)
SELECT 'IMG-' || i AS IMG_ID, SENSOR_NAME, t AS ACQ_TIME,
  datetime(t, '+' || CAST(1440 * (CASE SENSOR_NAME WHEN 'OPT-X1' THEN 1.5 WHEN 'OPT-X2' THEN 1.0 WHEN 'SAR-Y1' THEN 0.4 ELSE 0.7 END) * (0.2 + 2.6 * v * v * v + 0.6 * v) AS INTEGER) || ' minutes') AS REG_TIME
FROM s WHERE u < CASE WHEN mm BETWEEN 6 AND 9 THEN 0.95 WHEN mm IN (3, 4, 5, 10) THEN 0.55 ELSE 0.25 END`;

export const scenes = [
  {
    shots: ["ana-08-operate"],
    run: () => board(spread, {}, async (page) => {
      await baseMap(page, "gsi-pale");
      await assemble(page, {
        title: "地名ごとの観測（位置で結合・タブ・計測の例）", description: "地名を押すと、その中の観測記録に絞り込む",
        data: [OBS, { name: "地名", lang: "sql", text: "SELECT NAMED_AREA_ID, NAME, KIND, SHAPE FROM TBL_NAMED_AREA", key: "NAMED_AREA_ID", time: "-" }],
        links: [{ from: "観測記録", fromColumn: "SHAPE", to: "地名", toColumn: "SHAPE", spatial: true }],
        panels: [
          P("a1", "list", "地名（{行数}）", [0, 0, 4, 7], { data: "地名", text: 'SELECT * FROM "地名" ORDER BY NAMED_AREA_ID', list: { line: "{NAME}", sub: "{KIND}", search: false } }),
          P("a2", "table", "観測の表", [0, 0, 4, 7], { data: "観測記録", stack: "a1", text: 'SELECT KIND, OBJECT_NAME, IMAGE_TIME FROM "観測記録" ORDER BY IMAGE_TIME DESC' }),
          P("a3", "number", "地名の中の観測記録", [0, 7, 4, 5], { data: "観測記録", build: count(), number: { value: "", reference: "", unit: "件" }, note: "左上の地名を押すと、その範囲に入る観測記録の数（位置で結合）" }),
          P("a4", "map", "観測記録", [4, 0, 8, 12], { data: "観測記録", build: count(), map: [L("観測記録", "point", { color: "KIND" })], mapOpts: { popup: true, legend: false, scale: true, follow: true } }),
        ],
      });
      await page.evaluate(() => {
        const d = window.__analysis.dash, p = d.panelById("a1"), a = d.results.value.a1.answer;
        d.selectRows(p, [a.rows.findIndex((r) => r[a.columns.indexOf("NAMED_AREA_ID")] === "NA-000101")]);
      });
      await settled(page);
      await calm(page);
      await log(page);
      const map = page.locator("[data-panel=a4]");
      await map.locator("button:has(.lucide-ruler)").click();
      await page.locator("[role=menuitemradio]").first().click();
      await sleep(400);
      const b = await map.locator("canvas").first().boundingBox();
      await page.mouse.click(b.x + b.width * 0.30, b.y + b.height * 0.75);
      await sleep(500);
      await page.mouse.move(b.x + b.width * 0.5, b.y + b.height * 0.6);
      await page.mouse.dblclick(b.x + b.width * 0.62, b.y + b.height * 0.45);
      await sleep(400);
      await page.locator("[data-panel=a3] .panelInfo").click();
      await sleep(400);
      await shoot(page, "ana-08-operate", { mouse: null });
    }),
  },
  {
    shots: ["ana-09-easy"],
    run: () => board(true, { h: 900 }, async (page) => {
      await baseMap(page, "gsi-pale");
      await template(page, "observations");
      await page.evaluate(() => { const d = window.__analysis.dash; d.putPanel({ ...d.panelById("t8"), text: 'SELECT KIND, ACTIVITY, IMAGE_TIME FROM "観測記録" ORDER BY IMAGE_TIME DESC', build: null, rules: [{ column: "KIND", op: "contains", value: "貨物船", color: "", background: "#fde68a", row: true }] }); });
      await settled(page);
      await save(page, "観測の件数", "観測記録の件数（日ごと・種類ごと・活動ごと）");
      await page.evaluate(() => {
        const d = window.__analysis.dash, a = d.results.value.t5.answer;
        d.excludeRows(d.panelById("t5"), [a.rows.findIndex((r) => r.includes("船舶 > 支援船"))]);
      });
      await settled(page);
      await calm(page);
      await log(page);
      // 貨物船の棒を右クリック
      const at = await page.evaluate(() => {
        const d = window.__analysis.dash, a = d.results.value.t5.answer, i = a.rows.findIndex((r) => r.includes("船舶 > 貨物船"));
        return window.__analysis.chart.markAt(document.querySelector("[data-panel=t5]"), "v0", i);
      });
      if (process.env.VERBOSE) console.log("  ", JSON.stringify(at));
      await page.mouse.click(at.x, at.y, { button: "right" });
      await page.waitForSelector(".valueMenu, [role=menu]");
      await sleep(500);
      await shoot(page, "ana-09-easy", { mouse: null });
    }),
  },
  {
    shots: ["ana-10-advanced"],
    run: () => board(null, { h: 860 }, async (page) => {
      const now = new Date(), month = new Date(now.getFullYear(), now.getMonth() - 1, 1), end = new Date(now.getFullYear(), now.getMonth(), 0);
      const april = new Date(now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1, 3, 1);
      // 今年度の件数が、ひと月ほど先に上限を超える
      const target = Math.round((5 * ((+now - +april) / DAY + 30)) / 100) * 100;
      const at = { records: "記録", at: { kind: "lonlat", lon: "LON", lat: "LAT" }, how: "inside", km: 1, shape: "SHAPE" };
      await assemble(page, {
        data: [{ name: "記録", lang: "sql", text: steady(month), key: "ID", time: "DAY" }, { name: "港", lang: "sql", text: PORTS, key: "NAME", time: "-" }],
        props: { period: "30d", timebar: { step: "month", cumulative: false, ms: 1000 }, alerts: [{ id: "a1", panel: "b2", on: "projected", column: "", op: ">", value: 100, level: "bad", text: "年間上限を超える見通し（見通しは上限の {値}）" }] },
        panels: [
          P("b1", "number", "この期間の記録", [0, 0, 3, 2.25], { data: "記録", build: count(), number: { value: "", reference: "", unit: "件" }, compare: "prev" }),
          P("b2", "goal", `今年度の観測（上限 ${target.toLocaleString("ja-JP")} 件）`, [3, 0, 4, 5.5], { data: "記録", build: count(), text: 'SELECT * FROM "記録"', goal: { kind: "limit", time: "DAY", value: "", target, targetColumn: "", span: "fiscal", method: "linear", unit: "件", digits: 0 } }),
          P("b3", "chart", "日ごとの記録（いつもと違う日に印）", [7, 0, 5, 5.5], { data: "記録", build: count({ group: "DAY", time: "day" }), chart: chart("line", { unusual: { by: "all", k: 2 } }) }),
          P("b4", "chart", "種類ごと（前の年と）", [0, 2.25, 3, 3.25], { data: "記録", build: count({ group: "KIND" }), chart: chart("bar"), compare: "year" }),
          P("b5", "map", "港ごとの記録（面の中）", [0, 5.5, 6, 4.5], { data: "港", build: count({ group: "NAME", spatial: at }), map: [L("港", "polygon", { color: "件数", colorMode: "number" })] }),
          P("b6", "table", "港ごと（前の期間と）", [6, 5.5, 6, 4.5], { data: "港", build: count({ group: "NAME", spatial: at }), compare: "prev" }),
        ],
      });
      await page.evaluate((p) => window.__analysis.dash.setPeriod(p), `${ymd(+month)}~${ymd(+end)}`);
      await settled(page);
      await save(page, "観測の見通し");
      await calm(page, 1500);
      await log(page);
      await shoot(page, "ana-10-advanced");
    }),
  },
  {
    shots: ["ana-11-dates"],
    run: () => board(null, { h: 860 }, async (page) => {
      await assemble(page, {
        data: [{ name: "画像", lang: "sql", text: IMAGES, key: "IMG_ID", time: "ACQ_TIME", calc: [{ name: "登録までの日数", kind: "diff", from: "ACQ_TIME", to: "REG_TIME", by: "", unit: "day" }] }],
        panels: [
          P("c1", "chart", "センサーごとの登録までの日数（平均）", [0, 0, 6, 6], { data: "画像", build: count({ group: "SENSOR_NAME", measure: "avg", of: "登録までの日数" }), chart: chart("bar") }),
          P("c2", "chart", "登録までの日数の分布", [6, 0, 6, 6], { data: "画像", build: count({ group: "登録までの日数", width: 1 }), chart: chart("bar") }),
          P("c3", "chart", "撮像の月（1〜12 月）", [0, 6, 6, 6], { data: "画像", build: count({ group: "ACQ_TIME", time: "monthOfYear" }), chart: chart("bar") }),
          P("c4", "chart", "撮像日ごとの画像", [6, 6, 6, 6], { data: "画像", build: count({ group: "ACQ_TIME", time: "day" }), chart: chart("bar") }),
        ],
      });
      await save(page, "画像の撮像と登録の日付");
      await page.evaluate(() => {
        const d = window.__analysis.dash, a = d.results.value.c3.answer;
        d.selectRows(d.panelById("c3"), [a.rows.findIndex((r) => r.includes("7 月"))]);
      });
      await settled(page);
      await calm(page, 1500);
      await log(page);
      await shoot(page, "ana-11-dates");
    }),
  },
  {
    shots: ["ana-05-script"],
    run: () => board(null, { h: 806 }, async (page) => {
      await page.evaluate(() => {
        const d = window.__analysis.dash;
        d.create([], [], [], { params: [{ name: "種類", value: "" }] });
        d.editing.value = true;
        d.editorPanel.value = { ...d.blankPanel("number"), title: "航行中（直近 7 日）", number: { value: "件数", reference: "", unit: "件" },
          text: "SELECT COUNT(*) AS 件数\nFROM TBL_OBSERVATION\nWHERE ACTIVITY = '航行' AND IMAGE_TIME >= date('now', '-7 days')\n  AND (:種類 = '' OR KIND = :種類)",
          script: '// 10 件を超えたら赤く\nfunction style(x) {\n  if (x.value > 10) return { color: "#c22b2b", sub: "いつもより多い" };\n  return { sub: "いつもどおり" };\n}' };
      });
      const dialog = page.locator("[role=dialog]").first();
      await dialog.waitFor();
      // 題・問いまでが上に入り切らないので、式の欄まで送る
      await dialog.locator("textarea").last().scrollIntoViewIfNeeded();
      await page.evaluate(() => { document.activeElement?.blur(); });
      await dialog.evaluate((el) => { for (const x of [el, ...el.querySelectorAll("*")]) if (x.scrollHeight > x.clientHeight + 40 && getComputedStyle(x).overflowY !== "visible" && x.tagName !== "TEXTAREA") x.scrollTop = x.scrollHeight; });
      await sleep(1000);
      await shoot(page, "ana-05-script", { of: dialog, width: 672 });
    }),
  },
];
