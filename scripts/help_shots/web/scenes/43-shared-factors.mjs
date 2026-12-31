// 共通の指標（指標の画面・パネルの共通の印）と、増減の要因。
import { DAY, HOUR, OBS, P, assemble, calm, dice, mock, open, pages, python, HERE, rows, settled, shoot, sleep, stop, template } from "../lib.mjs";

const count = (patch = {}) => ({ group: "", time: "", measure: "count", of: "", split: "", ...patch });

/** 撮像依頼の出力履歴 64 件（結果待ち 5 件・未撮像 11 件・撮像済み 48 件）と、画像の評価 24 件。 */
async function history(m) {
  const now = Date.now(), pick = (a, i) => a[i % a.length];
  const cap = (i) => (i < 5 ? null : (i * 7) % 11 < 2 ? "未撮像" : "撮像済み");
  await m.edit("Requests/FeatureServer/1", { adds: Array.from({ length: 64 }, (_, i) => ({ attributes: { RUN_ID: "R", REQ_ID: `R${i}`, REQ_NAME: pick(["東埠頭", "南防波堤", "第 2 ヤード", "造船所 A", "燃料施設"], i), REQUEST_GROUP: pick(["第1班", "第2班", "第3班"], i * 5 + (i % 4)),
    RESULT: "採用", CAPTURED: cap(i), REASON: cap(i) === "未撮像" ? pick(["雲", "他の依頼を優先"], i) : null, TARGET_DATE: now - (i % 29) * DAY - HOUR, RUN_DATE: now - (i % 29) * DAY - DAY, SATELLITE: pick(["OPT-X1", "OPT-X2", "SAR-Y1", "SAR-Y2"], i * 3 + (i % 5)), PRIORITY_OUT: "1", SYSTEM: "OPT" } })) });
  await m.edit("Work/FeatureServer/2", { adds: Array.from({ length: 24 }, (_, i) => ({ attributes: { REVIEW_ID: `V${i}`, IMAGE_ID: `G${i}`, IMAGE_NAME: `G${i}`, IMAGE_TIME: now - i * DAY, SATELLITE: pick(["OPT-X1", "SAR-Y1"], i), NAMED_AREA_NAME: "東埠頭", RATING: pick(["可", "可", "一部", "可", "不可"], i),
    VISIBLE_PCT: pick([100, 80, 45, 90, 5], i), REVIEWED_BY: "suzuki", REVIEWED_AT: now - i * DAY } })) });
}

/** テンプレートを保存する（共有するか）。返り値は ID。 */
async function board(page, id, title, shared = true) {
  await template(page, id, { editing: true });
  await page.evaluate(([title, shared]) => { const d = window.__analysis.dash; d.setItemProps({ title, shared }); d.dirty.value = true; }, [title, shared]);
  await page.click("#dashSave");
  await page.waitForFunction(() => { const d = window.__analysis.dash; return d.item.value?.id && !d.editing.value; }, null, { timeout: 30_000 });
  const got = await page.evaluate(() => window.__analysis.dash.item.value.id);
  await page.evaluate(() => window.__analysis.dash.close(true));
  await page.waitForSelector("#dashNew");
  return got;
}
/** 同じ名前で式が違う指標を持つダッシュボード。 */
const apart = (page) => page.evaluate(async () => {
  const layout = { format: "mikage-dashboard", version: 1, period: "30d", links: [], data: [{ name: "履歴", lang: "sql", text: "SELECT * FROM TBL_REQUEST_HISTORY", key: "OBJECTID", time: "TARGET_DATE" }],
    metrics: [{ name: "撮像率", data: "履歴", expr: "SUM(CASE WHEN CAPTURED = '撮像済み' THEN 1 ELSE 0 END) * 100.0 / COUNT(*)", unit: "%", digits: 1, note: "" }],
    panels: [{ id: "p1", kind: "number", title: "撮像率", x: 0, y: 0, w: 4, h: 3, lang: "sql", data: "履歴", link: "filter", text: 'SELECT 指標(撮像率) AS "撮像率" FROM "履歴"', build: { group: "", time: "", measure: "count", of: "", split: "", metric: "撮像率" } }] };
  const r = await fetch("mikage/dashboards/save", { method: "POST", body: JSON.stringify({ title: "衛星ごとの実績", shared: true, layout }), headers: { "Content-Type": "application/json" } });
  if (!r.ok) throw new Error(await r.text());
});

/** 千葉港にコンテナ船 11 隻が、直近 30 日だけ入る。観測記録には、入っている地名も付ける。 */
async function ships(m) {
  python(`${HERE}/seed.py`, m.port);
  const d = dice(34), now = Date.now();
  const images = (await rows(m, "Catalog/FeatureServer/0")).map((f) => f.attributes).filter((a) => (a.NOTE ?? "").startsWith("千葉港") && a.ACQ_TIME > now - 30 * DAY);
  const fleet = Array.from({ length: 11 }, (_, i) => ({ id: `ship-${i}`, x: 140.06 + d.between(-0.02, 0.02), y: 35.585 + d.between(-0.02, 0.02), n: Math.round(d.between(180, 330)) }));
  const adds = [];
  for (const im of images) for (const s of fleet) if (d.next() < 0.9) adds.push({ attributes: { OBS_ID: `${im.IMG_ID}-${s.id}`, IMAGE_ID: im.IMG_ID, IMAGE_NAME: `${im.IMG_ID}.tif`, IMAGE_TIME: im.ACQ_TIME, OBJECT_ID: s.id, OBJECT_NAME: `千葉港 コンテナ船-${s.id.slice(5)}`, KIND: "船舶 > 貨物船 > コンテナ船",
    PRESENT: 1, ACTIVITY: d.pick(["停泊", "停泊", "入港", "荷役"]), SATELLITE: im.SENSOR_NAME, OBSERVER: d.pick(["suzuki", "sato", "yamada", "tanaka"]), CONFIDENCE: d.pick(["確実", "確実", "推定", "推定", "推定", "可能性"]), PROJECT: "A", LENGTH_M: s.n, WIDTH_M: Math.round(s.n / 7), CREATED_AT: im.ACQ_TIME + 6 * HOUR, UPDATED_AT: im.ACQ_TIME + 6 * HOUR }, geometry: { x: s.x, y: s.y } });
  await m.edit("Observations/FeatureServer/0", { adds });
  // 地名: 入っている面のうち、いちばん小さいもの
  const areas = (await rows(m, "Alerts/FeatureServer/3")).map((f) => { const xs = f.geometry.rings[0].map((p) => p[0]), ys = f.geometry.rings[0].map((p) => p[1]); return { id: f.attributes.OBJECTID, name: f.attributes.NAME, w: Math.min(...xs), e: Math.max(...xs), s: Math.min(...ys), n: Math.max(...ys) }; })
    .filter((a) => a.name !== "東京湾").sort((a, b) => (b.e - b.w) - (a.e - a.w));
  const updates = [];
  for (const f of await rows(m, "Observations/FeatureServer/0")) {
    const a = f.geometry && areas.find((a) => f.geometry.x >= a.w && f.geometry.x <= a.e && f.geometry.y >= a.s && f.geometry.y <= a.n);
    if (a) updates.push({ attributes: { OBJECTID: f.attributes.OBJECTID, NAMED_AREA_OBJECTID: a.id } });
  }
  await m.edit("Observations/FeatureServer/0", { updates });
}

export const scenes = [
  {
    shots: ["ana-37-shared-metric", "ana-37-shared-info"],
    run: async () => {
      const m = await mock({ seed: history });
      const servers = await Promise.all(["tanaka", "sato", "yamada"].map((user) => pages(m, { user })));
      const view = { view: "viewDashboard", w: 1300, h: 780 };
      const pagesOpen = [];
      try {
        const tanaka = await open(servers[0].url, view);
        pagesOpen.push(tanaka);
        const sql = tanaka.locator("[data-shared-sql]"), reason = tanaka.locator(".sharedForm input").last();
        const revise = async (text, why) => { await sql.fill(text); await sleep(300); await reason.fill(why); };
        const version = (n) => tanaka.waitForFunction((n) => new RegExp(`版 ?${n}`).test(document.querySelector(".sharedForm")?.textContent ?? ""), n, { timeout: 30_000 });
        await tanaka.click("#dashShared");
        await tanaka.click(".sharedFirst button");
        await tanaka.waitForSelector(".sharedForm");
        await tanaka.click("[data-shared=撮像率]");
        const right = await sql.inputValue();
        // 版 2: すべての件数で割る式（あとで直す）
        await revise(`SUM(CASE WHEN "CAPTURED" = '撮像済み' THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(*), 0)`, "割合の数え方を変更");
        await tanaka.click("#sharedSave");
        await version(2);
        await tanaka.locator(".sharedPage button").first().click();
        const [sato, yamada] = await Promise.all([open(servers[1].url, view), open(servers[2].url, view)]);
        pagesOpen.push(sato, yamada);
        const mine = await board(tanaka, "captureRate", "撮像の成績");
        await Promise.all([board(sato, "captureRate", "第2班の撮像率"), board(yamada, "weekly", "週のまとめ")]);
        await board(yamada, "captureRate", "山田の下書き", false);
        await apart(sato);
        await tanaka.click("#dashShared");
        await tanaka.click("[data-shared=撮像率]");
        await tanaka.waitForSelector("[data-board]");
        await tanaka.waitForSelector(".sharedClash");
        await tanaka.waitForFunction(() => /%/.test(document.querySelector(".sharedValue")?.textContent ?? ""));
        await revise(right, "結果待ちの依頼を分母から除外");
        await tanaka.waitForFunction(() => /%.*%/s.test(document.querySelector(".sharedValue")?.textContent ?? ""));
        await tanaka.evaluate(() => document.activeElement.blur());
        await sleep(6000);
        await shoot(tanaka, "ana-37-shared-metric", { of: ".sharedPage" });
        await tanaka.click("#sharedSave");
        await version(3);
        await tanaka.locator(".sharedPage button").first().click();
        await tanaka.evaluate((id) => window.__analysis.dash.open(id), mine);
        await tanaka.waitForSelector("section[data-panel=t1] .panelInfo");
        await settled(tanaka);
        await calm(tanaka, 5000);
        await tanaka.click("section[data-panel=t5] .panelInfo");
        await tanaka.waitForSelector(".sharedInfo");
        await sleep(400);
        const top = await tanaka.locator(".dashBar").boundingBox();
        await shoot(tanaka, "ana-37-shared-info", { of: { x: 0, y: top.y, width: 1300, height: 627 }, mouse: null });
      } finally {
        for (const p of pagesOpen) await p.context().close().catch(() => {});
        await stop(null, ...servers, m);
      }
    },
  },
  {
    shots: ["ana-34-factors", "ana-34-factors-in"],
    run: async () => {
      const m = await mock({ seed: ships }), s = await pages(m);
      let page;
      try {
        page = await open(s.url, { view: "viewDashboard", w: 1500, h: 950 });
        await assemble(page, {
          title: "観測の件数", props: { period: "30d" }, data: [OBS],
          panels: [
            P("n", "number", "観測記録", [0, 0, 3, 2], { data: "観測記録", build: count(), number: { value: "", reference: "", unit: "件" }, compare: "prev" }),
            P("k", "chart", "種別ごとの件数", [3, 0, 5, 5], { data: "観測記録", build: count({ group: "KIND" }), chart: { kind: "bar", x: "", ys: [], color: "" } }),
          ],
        });
        const ready = async () => { await page.waitForSelector(".factorSentence", { timeout: 20_000 }); await page.waitForFunction(() => !document.querySelector(".factors[aria-busy=true]")); await sleep(600); };
        await page.locator("[data-panel=n] .number").click({ button: "right" });
        await page.waitForSelector("[role=menu]");
        const items = page.locator("[role=menuitem]");
        for (let i = 0; i < await items.count(); i++) if ((await items.nth(i).textContent()).includes("要因")) { await items.nth(i).click(); break; }
        await ready();
        await shoot(page, "ana-34-factors", { of: ".dashFactors" });
        await page.locator(".factorRow", { hasText: "コンテナ船" }).click();
        await ready();
        // コンテナ船の中を、地名で分ける
        await page.locator(".factorColumn[title^=NAMED_AREA]").click();
        await ready();
        await shoot(page, "ana-34-factors-in", { of: ".dashFactors" });
      } finally { await stop(page, s, m); }
    },
  },
];
