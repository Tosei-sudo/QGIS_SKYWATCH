// ダッシュボードの写真の共通部分（場面 11・12）。
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { mock, open, pages, sleep } from "./lib.mjs";

export const DAY = 86_400_000;
/** 分類の道の 1 段目（船舶 > 貨物船 → 船舶）。 */
export const TOP = `CASE WHEN INSTR("KIND", ' > ') > 0 THEN SUBSTR("KIND", 1, INSTR("KIND", ' > ') - 1) ELSE "KIND" END`;
export const chartOf = (kind, x, y, more = {}) => ({ kind, x, ys: [y], color: "", ...more });
/** 撮る日の n 日前の h 時 mi 分（日本時間）。 */
export const at = (n, h, mi = 0) => Math.floor((Date.now() + 9 * 3600_000) / DAY) * DAY - 9 * 3600_000 - n * DAY + h * 3600_000 + mi * 60_000;

/** 設定ファイルの表の名前に付く「（モック…）」を外す。 */
export const plain = (text) => text.replace(/"label":\s*"モック[^"]*"/g, '"label": ""');
/** 模擬サーバーを立て、設定ファイルの文を変える（config）。 */
export async function served({ seed = true, config = plain } = {}) {
  const m = await mock({ seed });
  const file = join(dirname(m.config), "config.shots.jsonc");
  writeFileSync(file, config(readFileSync(m.config, "utf-8")));
  m.config = file;
  return m;
}

/** 右下の知らせと、押したボタンの枠を写さない（ページを読み直したら、もう一度）。背景地図は地理院の淡色。 */
export async function calm(page) {
  await page.addStyleTag({ content: "#status{display:none!important}" });
  await sleep(300);
  await page.evaluate(() => { document.activeElement?.blur(); window.__analysis.map.chooseBaseMap("gsi-pale", false); });
}
/** ダッシュボードの画面を開く。 */
export async function board(s, w, h) {
  const page = await open(s.url, { w, h, view: "viewDashboard" });
  await page.waitForSelector("#dashNew");
  await calm(page);
  return page;
}
/** 利用者ごとにページのサーバーを立てて、ダッシュボードの画面を開く。 */
export async function people(m, users, w, h) {
  const servers = await Promise.all(users.map((user) => pages(m, { user })));
  const opened = await Promise.all(servers.map((s) => board(s, w, h)));
  return { of: Object.fromEntries(users.map((u, i) => [u, opened[i]])), close: () => servers.forEach((s) => s.close()) };
}

/** MIKAGE の窓口（mikage/dashboards/…）に頼む。 */
export const post = (page, path, body) => page.evaluate(async ([p, b]) => {
  const r = await fetch(`mikage/dashboards/${p}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
  const v = await r.json();
  if (!r.ok || v.error) throw new Error(`${p}: ${JSON.stringify(v.error ?? v)}`);
  return v;
}, [path, body]);
/** 作っているダッシュボードを「保存」で保存し、ID を返す。 */
export async function kept(page) {
  await page.evaluate(() => { window.__analysis.dash.dirty.value = true; });
  await page.locator("#dashSave").click();
  await page.waitForSelector("#dashEdit");
  return page.evaluate(() => window.__analysis.dash.item.value.id);
}
/** 開いて編集を始め、change（ページの中で動く関数。dash と arg を受け取る）で変える。 */
export async function editing(page, id, change, arg) {
  await page.evaluate((x) => window.__analysis.dash.open(x), id);
  await page.locator("#dashEdit").click();
  await page.waitForSelector("#dashSave");
  await page.evaluate(`(${change})(window.__analysis.dash, ${JSON.stringify(arg ?? null)})`);
}
