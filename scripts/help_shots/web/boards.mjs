// ダッシュボードの写真の場面（scenes/2*.mjs）で共通に使う部分。文字ではなく id・data-*・window.__analysis.dash で動かす。
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { mock, open, pages, python, settled, shoot, sleep } from "./lib.mjs";

/** 模擬サーバーとページを立てて開き、run の後に必ず閉じる。before: サーバーを立てた後・ページを開く前にデータを足す。 */
export async function board({ w = 1240, h = 900, view = "viewDashboard", base = "gsi-pale", seed = false, mock: more = {}, args = [], user, before, now = 0 }, run) {
  const m = await mock({ seed, ...more });
  let s;
  try {
    await before?.(m);
    s = await pages(m, { args, ...(user ? { user } : {}) });
    const page = await open(s.url, { w, h, view, now });
    if (base) await page.evaluate((id) => window.__analysis.map.chooseBaseMap(id, false), base);
    await hideToasts(page);
    await run(page, m);
  } finally { s?.close(); m.close(); }
}

/** 設定ファイルを書き換える（ページのサーバーを立てる前。before の中で）。add: 足す項目（{ 名前: 値 }）。 */
export function setting(m, change = (text) => text, add = {}) {
  const more = Object.entries(add).map(([k, v]) => `  ${JSON.stringify(k)}: ${JSON.stringify(v)},\n`).join("");
  writeFileSync(m.config, change(readFileSync(m.config, "utf-8")).replace(/^\{\n/m, (head) => head + more));
}

/** 画像カタログのサムネイルを作る（サンプルの GeoTIFF から。GDAL のある Python で）。before の中で。 */
export function thumbnails(m) {
  const code = "import glob, os, sys\nfrom osgeo import gdal\ngdal.UseExceptions()\nfor f in glob.glob(os.path.join(sys.argv[1], '*.tif')):\n    gdal.Translate(f[:-4] + '.png', f, format='PNG', width=480)";
  python("-c", code, join(m.data, "files", "catalog"));
  setting(m, (text) => text.replace('"label": "モック画像カタログ",', `$& "thumbnail": ${JSON.stringify({ url: join(m.data, "files", "catalog", "{id}.png"), width: 480, height: 480 })},`));
}

/** 右下のメッセージを写さない。 */
export const hideToasts = (page) => page.addStyleTag({ content: "#status { display: none !important; }" });

/** 日本時間の n 日前（0 なら今日）の YYYY-MM-DD。 */
export const dayAgo = (n) => new Date(Date.now() + 9 * 3600_000 - n * 86400_000).toISOString().slice(0, 10);

/** データだけのダッシュボードを作り、読み終わるまで待つ。 */
export async function withData(page, data, links = [], extra = {}) {
  await page.evaluate(([d, l, e]) => window.__analysis.dash.create([], d, l, e), [data, links, extra]);
  await loaded(page);
}
export const loaded = (page) => page.waitForFunction(() => {
  const v = Object.values(window.__analysis.dash.dataResults.value);
  return v.length > 0 && v.every((x) => x.state !== "running");
}, null, { timeout: 90_000 });

/**
 * 「パネルを追加」と同じに、パネルの編集を開いて反映する（列の推定や SQL が付く）。make は blankTree・blankObs・blankPanel・blankObsMap、
 * patch はパネルに上書きするもの（selector・obs・view は中の項目ごと）。返り値はパネルの id。
 */
export async function addPanel(page, make, arg, patch = {}) {
  const id = await page.evaluate(([make, arg, patch]) => {
    const d = window.__analysis.dash;
    const p = d[make](arg);
    for (const [k, v] of Object.entries(patch)) p[k] = v && typeof v === "object" && !Array.isArray(v) ? { ...p[k], ...v } : v;
    d.editorPanel.value = p;
    return p.id;
  }, [make, arg, patch]);
  await page.locator("#panelApply").click();
  await page.waitForFunction(() => !window.__analysis.dash.editorPanel.value, null, { timeout: 30_000 });
  return id;
}

/** すでにあるパネルの編集を開いて、そのまま反映する（条件の候補を読む SQL などが付く）。 */
export async function apply(page, ...ids) {
  for (const id of ids) {
    await page.evaluate((id) => { const d = window.__analysis.dash; d.editorPanel.value = d.layout.peek().panels.find((p) => p.id === id); }, id);
    await page.locator("#panelApply").click();
    await page.waitForFunction(() => !window.__analysis.dash.editorPanel.value, null, { timeout: 30_000 });
  }
  await settled(page);
}

/** メニュー「パネルを追加」の項目（id）でパネルを足す。返り値は足したパネルの id。 */
export async function addMenu(page, ...ids) {
  const now = () => page.evaluate(() => window.__analysis.dash.layout.peek().panels.map((p) => p.id));
  const had = await now();
  await page.locator("#dashAddPanel").click();
  for (const id of ids) await page.locator(`#${id}`).click();
  await page.waitForFunction((n) => window.__analysis.dash.layout.value.panels.length > n, had.length, { timeout: 60_000 });
  return (await now()).find((x) => !had.includes(x));
}

/** 並べる: { id: [x, y, 幅, 高さ] }。patch: { id: 上書き }。書いていないパネルは外す。 */
export async function arrange(page, at, patch = {}) {
  await page.evaluate(([at, patch]) => {
    const d = window.__analysis.dash, l = d.layout.peek();
    d.layout.value = { ...l, panels: l.panels.filter((p) => at[p.id]).map((p) => ({ ...p, ...patch[p.id], x: at[p.id][0], y: at[p.id][1], w: at[p.id][2], h: at[p.id][3] })) };
  }, [at, patch]);
  await sleep(500);
}

/** テンプレートから作り、読み終わるまで待つ。 */
export async function template(page, id) {
  await page.locator("#dashTemplates").click();
  await page.locator(`.dashTemplate[data-template=${id}]`).click();
  await page.waitForFunction(() => window.__analysis.dash.layout.value.panels.length > 0, null, { timeout: 60_000 });
  await loaded(page);
  await settled(page);
}

/** 編集を終えた画面にする（保存はしない）。題名と説明も（title が null ならテンプレートのまま）。 */
export async function finish(page, title, description = "", editing = false) {
  await page.evaluate(([title, description, editing]) => {
    const d = window.__analysis.dash;
    d.editing.value = editing;
    if (d.item.value && title !== null) d.item.value = { ...d.item.value, title, description };
    d.dirty.value = false;
  }, [title, description, editing]);
  await settled(page);
  await sleep(1200);
}

export const panel = (page, id) => page.locator(`section[data-panel="${id}"]`);
/** 条件のパネルの値を選ぶ。 */
export async function choose(page, id, value) {
  await page.evaluate(([id, v]) => { const d = window.__analysis.dash; d.setSelector(d.layout.peek().panels.find((p) => p.id === id), v); }, [id, value]);
  await settled(page);
}
/** 記録を選ぶ（行の番号）。 */
export async function pickRows(page, id, rows) {
  await page.evaluate(([id, r]) => { const d = window.__analysis.dash; d.selectRows(d.layout.peek().panels.find((p) => p.id === id), r); }, [id, rows]);
  await settled(page);
}
/** 地図のタイルを待つ。 */
export const tiles = (page, ms = 4000) => page.waitForLoadState("networkidle", { timeout: 20_000 }).catch(() => {}).then(() => sleep(ms));

/** 押したボタンの枠を消してから撮る。 */
export async function snap(page, name, options) {
  await page.evaluate(() => document.activeElement?.blur());
  await shoot(page, name, options);
}

/** 撮った絵を並べて 1 枚にする。pictures: 画面を撮った PNG（Buffer）の並び。html は絵（<img>）の並びから中身を作る。 */
export async function sheet(page, name, { w, h, html, ...options }, pictures) {
  const one = await page.context().newPage();
  await one.setViewportSize({ width: w, height: h });
  const img = pictures.map((b) => `<img src="data:image/png;base64,${b.toString("base64")}">`);
  await one.setContent(`<style>body { margin: 0; background: #fff; overflow: hidden } img { display: block }</style>${html(img)}`);
  await one.waitForFunction(() => [...document.images].every((x) => x.complete));
  await shoot(one, name, options);
  await one.close();
}
