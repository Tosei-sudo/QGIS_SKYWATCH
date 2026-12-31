// ダッシュボードの部品（入力・表示）を並べて撮るときの手順（計画と入力の写真で使う）。押す所は id・クラス・data-* で指す。
import { readFileSync, writeFileSync } from "node:fs";
import { mock, open, pages, settled, sleep } from "./lib.mjs";

export const DAY = 86_400_000;
/** 今日の 0 時（日本時間。ms）。 */
export const today = () => { const t = Date.now() + 9 * 3_600_000; return t - (t % DAY) - 9 * 3_600_000; };
const jst = (ms) => new Date(ms + 9 * 3_600_000).toISOString();
/** ms → 日本時間の "YYYY-MM-DD"・"YYYY-MM-DDTHH:MM"。 */
export const dayOf = (ms) => jst(ms).slice(0, 10);
export const minuteOf = (ms) => jst(ms).slice(0, 16);
/** 四角（経度・緯度の左下と一辺）の rings。 */
export const box = (x, y, d) => ({ rings: [[[x, y], [x, y + d], [x + d, y + d], [x + d, y], [x, y]]] });

/** 場面 1 つ: 模擬サーバーとページを立てて撮り、必ず閉じる。 */
export const scene = (shots, size, run, mocked = { seed: false }, served = {}) => ({ shots, run: async (how) => {
  const m = await mock(mocked), s = await pages(m, served);
  let page;
  try { page = await open(s.url, { ...size, view: "viewDashboard" }); await run(page, m, how); }
  catch (e) { if (process.env.RAW) await page?.screenshot({ path: `${process.env.RAW}/_${shots[0] ?? "scene"}.png` }).catch(() => {}); throw e; } // どこで止まったか
  finally { s.close(); m.close(); }
} });
/** 場面の設定ファイルを直してからページを立てる（scene の mocked に渡す）。change: 中身 → 直した中身。 */
export const config = (change) => ({ seed: (m) => writeFileSync(m.config, change(readFileSync(m.config, "utf-8"))) });
/** 右下の知らせは写さない。base: 背景地図（"" は模擬サーバーの設定のまま）。 */
async function ready(page, base) {
  await page.addStyleTag({ content: "#status, [data-sonner-toaster] { display: none !important; }" });
  if (base) await page.evaluate((id) => window.__analysis.map.chooseBaseMap(id, false), base);
}
/** テンプレートからダッシュボードを作る（id: data-template）。 */
export async function fromTemplate(page, id, { base = "" } = {}) {
  await ready(page, base);
  await page.locator("#dashTemplates").click();
  await page.locator(`.dashTemplate[data-template=${id}]`).click();
  await page.locator("section[data-panel]").first().waitFor({ timeout: 60_000 });
}
/** 新しいダッシュボード。base: 背景地図。 */
export async function blank(page, { base = "" } = {}) {
  await ready(page, base);
  await page.locator("#dashNew").click();
}

/** 「パネルを追加」から部品を足す（ids: メニューの項目の id。例 "addView-sat_pass"）。 */
export async function add(page, ...ids) {
  for (const id of ids) {
    const n = await page.locator("section[data-panel]").count();
    await page.locator("#dashAddPanel").click();
    await page.locator(`#${id}`).click();
    await page.waitForFunction((n) => document.querySelectorAll("section[data-panel]").length > n && !document.querySelector("[role=menu]"), n, { timeout: 60_000 });
  }
}

/** 部品の中（data-part）と、部品のパネル（section）。 */
export const part = (page, id) => page.locator(`[data-part=${id}]`);
export const panel = (page, id) => page.locator(`section[data-panel]:has([data-part=${id}])`);

/**
 * パネルを並べる。at: { 部品の id か、部品でなければパネルの種類: [x, y, 幅, 高さ] }。more: { 同じ名前: パネルに足す値 }。
 * editing: 編集中のまま写す。layout: ダッシュボードの設定（clockBar など）。
 */
export async function arrange(page, at, { title = "", description = "", editing = false, more = {}, layout = {} } = {}) {
  await page.evaluate(([at, title, description, editing, more, layout]) => {
    const d = window.__analysis.dash;
    const key = (p) => p.input?.part ?? p.view?.part ?? (at[p.id] ? p.id : p.kind);
    const l = d.layout.value;
    d.layout.value = { ...l, ...layout, panels: l.panels.map((p) => {
      const k = key(p), [x, y, w, h] = at[k] ?? [p.x, p.y, p.w, p.h];
      return { ...p, x, y, w, h, ...more[k], ...(more[k]?.view ? { view: { ...p.view, ...more[k].view } } : {}) };
    }) };
    if (title && d.item?.value) d.item.value = { ...d.item.value, title, description };
    d.editing.value = editing;
    d.dirty.value = false;
  }, [at, title, description, editing, more, layout]);
  await sleep(400);
}

/** 地図のパネルを足す（部品が重ねるものを見せる地図・データのない地図）。 */
export async function addMap(page, id, title, [x, y, w, h], patch = {}) {
  await page.evaluate(([id, title, x, y, w, h, patch]) => window.__analysis.dash.putPanel({
    id, kind: "map", title, x, y, w, h, lang: "sql", chart: null, map: [], number: null, body: "", script: "", pick: null, build: null, data: "", link: "highlight", text: "",
    ...patch, mapOpts: { legend: true, ...patch.mapOpts },
  }), [id, title, x, y, w, h, patch]);
  await page.locator(`section[data-panel="${id}"] .ol-viewport`).waitFor({ timeout: 60_000 });
}

/** 地図のパネルの中心と縮尺（React の中の地図を探す）。 */
export async function look(page, id, lon, lat, zoom) {
  await page.evaluate(([id, lon, lat, zoom]) => {
    const el = document.querySelector(`section[data-panel="${id}"] .ol-viewport`).parentElement;
    let map = null;
    for (let f = el[Object.keys(el).find((k) => k.startsWith("__reactFiber$"))], n = 0; f && n < 40 && !map; n++, f = f.return)
      for (let h = f.memoizedState; h && !map; h = h.next) { const v = h.memoizedState?.current; if (typeof v?.map?.getView === "function") map = v.map; }
    if (!map) throw new Error(`地図が見つからない: ${id}`);
    map.getView().setCenter([(lon * 20037508.34) / 180, Math.log(Math.tan(((90 + lat) * Math.PI) / 360)) * 6378137]);
    map.getView().setZoom(zoom);
  }, [id, lon, lat, zoom]);
}

/** ページの時刻（日本時間の YYYY-MM-DDTHH:MM）。 */
export const pageTime = async (page, text) => {
  const field = page.locator(".clockBar input[type=datetime-local]");
  await field.fill(text);
  await field.press("Enter");
  await field.evaluate((e) => e.blur());
};

/** 地図の背景（タイル）・問い合わせが落ち着くまで待つ（ms の間、新しい通信がない）。 */
export async function calm(page, ms = 1200, most = 45_000) {
  let last = Date.now(), open = 0;
  const on = () => { open++; last = Date.now(); }, off = () => { open--; last = Date.now(); };
  page.on("request", on); page.on("requestfinished", off); page.on("requestfailed", off);
  const end = Date.now() + most;
  await sleep(ms);
  while (Date.now() < end && (open > 0 || Date.now() - last < ms)) await sleep(150);
  page.off("request", on); page.off("requestfinished", off); page.off("requestfailed", off);
}

/** 何番目かの選択肢を選ぶ（中身が読めるまで待つ。文字ではなく順番か値で）。 */
export async function choose(select, n) {
  await select.locator("option").nth(n).waitFor({ state: "attached", timeout: 60_000 });
  await select.selectOption(await select.locator("option").nth(n).getAttribute("value"));
}

/** パネルを囲む四角（pad: まわり）。 */
export async function around(page, sections, pad = 4) {
  const b = [];
  for (const s of sections) b.push(await (typeof s === "string" ? page.locator(s).first() : s).boundingBox());
  const x = Math.max(0, Math.min(...b.map((q) => q.x)) - pad), y = Math.max(0, Math.min(...b.map((q) => q.y)) - pad);
  return { x, y, width: Math.max(...b.map((q) => q.x + q.width)) + pad - x, height: Math.max(...b.map((q) => q.y + q.height)) + pad - y };
}

export { settled, sleep };
