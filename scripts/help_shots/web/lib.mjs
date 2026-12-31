// 統合データ分析のヘルプの写真（ana-*・tkt-*・kn-*・dm-*・feed-*）を撮る共通部分。
// 模擬サーバー（scripts/mock_esri）と MIKAGE の analysis_server を立て、同梱のページ（mikage/web/analysis）を Chromium で開いて撮る。
//
//   node shots.mjs [写真の名前の頭 …]      例: node shots.mjs ana-29 tkt-
//
// 場面は scenes/*.mjs に書く（shots.mjs の頭）。Playwright は NODE_PATH か MIKAGE_ANALYSIS（mikage-analysis のフォルダ）の node_modules から読む。
import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO = resolve(HERE, "..", "..", "..");
/** 置く所（OUT で変えられる。試し撮り用）。 */
const IMAGES = process.env.OUT || join(REPO, "mikage", "help", "images");
const PAGE = process.env.PAGE_HTML || join(REPO, "mikage", "web", "analysis", "index.html");
const PY = process.env.PYTHON || "python3";
/** 写真に写る利用者。 */
export const USER = "suzuki";

function playwright() {
  for (const from of [process.env.MIKAGE_ANALYSIS && join(process.env.MIKAGE_ANALYSIS, "/"), import.meta.url, "/opt/node-tools/"]) {
    if (!from) continue;
    try { return createRequire(from)("playwright"); } catch { /* 次を探す */ }
  }
  throw new Error("Playwright が見つからない（MIKAGE_ANALYSIS に mikage-analysis のフォルダを指定）");
}
const { chromium } = playwright();

/** 場面の「今日」も日本時間で数える。 */
process.env.TZ = "Asia/Tokyo";
const freePort = () => new Promise((ok) => { const s = createServer().listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => ok(port)); }); });
const env = { QT_QPA_PLATFORM: "offscreen", ...process.env, USERNAME: USER, USER, TZ: "Asia/Tokyo", LANG: "C.UTF-8", PYTHONPATH: REPO, PYTHONUNBUFFERED: "1" };

const children = new Set();
/** 立てたサーバーは、途中で失敗しても終わるときに必ず止める。 */
const start = (args, options) => { const c = spawn(PY, args, options); children.add(c); c.on("exit", () => children.delete(c)); return c; };
process.on("exit", () => children.forEach((c) => c.kill("SIGKILL")));

/** Python を 1 本走らせて終わるまで待つ（データを足すスクリプト）。 */
export function python(...args) {
  const r = spawnSync(PY, args.map(String), { cwd: REPO, env, encoding: "utf-8" });
  if (r.status) throw new Error(`${args[0]}: ${r.stderr || r.stdout}`);
  return r.stdout;
}

/**
 * 模擬サーバー（毎回サンプルから作り直す）。seed: 足すデータ（seed.py を使うなら true、ほかは port と rest を受け取る関数）。
 * 返り値の edit は applyEdits（例: edit("Observations/FeatureServer/0", { adds: [...] })）。
 */
export async function mock({ seed = true, args = [] } = {}) {
  const data = mkdtempSync(join(tmpdir(), "mikage-shots-"));
  const port = await freePort();
  const server = start([join(REPO, "scripts", "mock_esri", "mock_esri.py"), "--data", data, "--port", String(port), "--reset", "--quiet", ...args], { env, stdio: ["ignore", "ignore", "inherit"] });
  const rest = `http://127.0.0.1:${port}/arcgis/rest/services`;
  for (let i = 0; ; i++) {
    try { if ((await fetch(`${rest}?f=json`)).ok) break; } catch { /* まだ立っていない */ }
    if (i > 150) throw new Error("模擬サーバーが立たない");
    await sleep(200);
  }
  const edit = async (layer, edits) => {
    const body = new URLSearchParams({ f: "json", ...Object.fromEntries(Object.entries(edits).map(([k, v]) => [k, k === "deletes" ? v.join(",") : JSON.stringify(v)])) });
    const r = await (await fetch(`${rest}/${layer}/applyEdits`, { method: "POST", body })).json();
    const bad = r.error || [...(r.addResults ?? []), ...(r.updateResults ?? []), ...(r.deleteResults ?? [])].find((x) => !x.success);
    if (bad) throw new Error(`${layer}: ${JSON.stringify(bad)}`);
    return r;
  };
  const m = { port, rest, data, edit, config: join(data, "config.mock.jsonc"), close: () => { server.kill(); rmSync(data, { recursive: true, force: true }); } };
  if (seed === true) python(join(HERE, "seed.py"), port); else if (seed) await seed(m);
  return m;
}

/** ページのサーバー（MIKAGE の analysis_server）。args: --roles などの追加の引数。user: 開く人。vars: 足す環境変数。 */
export async function pages(m, { args = [], user = USER, vars = {} } = {}) {
  const server = start(["-m", "mikage.core.analysis_server", "--page", PAGE, "--config", m.config, ...args], { cwd: REPO, env: { ...env, USERNAME: user, USER: user, ...vars }, stdio: ["ignore", "pipe", process.env.VERBOSE ? "inherit" : "ignore"] });
  const url = await new Promise((ok, fail) => {
    let out = "";
    server.stdout.on("data", (b) => { out += b; const u = out.match(/http:\/\/127\.0\.0\.1:\d+\/\S*/); if (u) ok(u[0]); });
    setTimeout(() => fail(new Error("ページのサーバーが立たない")), 30_000);
  });
  return { url, close: () => server.kill() };
}

let browser;
/** ブラウザを 1 つだけ立てる（日付の欄は YYYY/MM/DD）。 */
export const chrome = async () => (browser ??= await chromium.launch({ args: ["--lang=ja"], env: { ...process.env, LANGUAGE: "ja" },
  proxy: process.env.HTTPS_PROXY ? { server: process.env.HTTPS_PROXY, bypass: "127.0.0.1,localhost" } : undefined }));
export const quit = async () => { await browser?.close(); browser = undefined; };

/** ページを開いて、設定ファイルを読み終わるまで待つ。view: 開く画面のボタンの id（viewDashboard・viewSql など。☰ メニューの中のもの）。 */
export async function open(url, { w = 1440, h = 900, dark = false, view = "", now = 0 } = {}) {
  const context = await (await chrome()).newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 2, locale: "ja-JP", timezoneId: "Asia/Tokyo", colorScheme: dark ? "dark" : "light", ignoreHTTPSErrors: true });
  const page = await context.newPage();
  page.on("pageerror", (e) => console.log("  ページのエラー:", e.message));
  if (process.env.VERBOSE) page.on("console", (x) => { if (x.type() === "error") console.log("  console:", x.text().slice(0, 300), x.location().url?.slice(0, 120)); });
  if (now) await page.clock.install({ time: now });
  await page.goto(url);
  await page.waitForFunction(() => window.__analysis?.S.cfg, null, { timeout: 60_000 });
  if (view) await toView(page, view);
  return page;
}

/** ☰ メニューで画面を切り替える。 */
export async function toView(page, id) {
  const button = page.locator(`#${id}`);
  if (!(await button.isVisible().catch(() => false))) await page.locator("#mainMenu").click();
  await button.click();
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** ダッシュボードのすべてのパネルの読み込みが終わるまで待つ。 */
export const settled = (page) => page.waitForFunction(() => {
  const v = Object.values(window.__analysis.dash.results.value);
  return v.length > 0 && v.every((x) => x.state !== "running");
}, null, { timeout: 90_000 });

/** パネル 1 枚（足りない欄は既定）。at は [x, y, 幅, 高さ]。 */
export function P(id, kind, title, [x, y, w, h], patch = {}) {
  return {
    id, kind, title, x, y, w, h, lang: "sql", text: "", chart: null, map: [], number: null, body: "", script: "", pick: null, data: "",
    link: kind === "map" ? "highlight" : "filter", build: null,
    ...(kind === "gauge" ? { gauge: { value: "", min: 0, max: 100, maxColumn: "", style: "meter", unit: "", factor: 1, digits: null, bands: [] } } : {}),
    ...(kind === "list" ? { list: { line: "", sub: "", search: true } } : {}),
    ...patch,
  };
}
export const OBS = { name: "観測記録", lang: "sql", text: "SELECT * FROM TBL_OBSERVATION WHERE DELETED_AT IS NULL", key: "OBJECTID", time: "IMAGE_TIME" };
export const IMG = { name: "画像", lang: "sql", text: "SELECT * FROM TBL_IMAGE_CATALOG", key: "IMG_ID", time: "ACQ_TIME" };
export const REQ = { name: "撮像依頼", lang: "sql", text: "SELECT * FROM TBL_IMAGING_REQUEST", key: "REQ_ID", time: "-" };
/** 地図のレイヤーの描き方。 */
export const L = (name, draw, patch = {}) => ({ name, draw, place: { kind: "wkt", col: "SHAPE" }, place2: null, time: "", group: "", color: "", colorMode: "category", size: "", weight: "",
  radius: 16, cell: 1, cellShape: "hex", agg: "count", cluster: false, opacity: 1, visible: true, ...patch });

/** ダッシュボードを作り、結果がそろうまで待つ（保存はしない）。editing: 編集中のまま写す。 */
export async function dashboard(page, { panels, data = [], links = [], extra = {}, title = "", description = "", editing = false }) {
  await page.evaluate(([panels, data, links, extra]) => window.__analysis.dash.create(panels, data, links, extra), [panels, data, links, extra]);
  await settled(page);
  await page.evaluate(([title, description, editing]) => {
    const d = window.__analysis.dash;
    d.editing.value = editing;
    if (d.item?.value) d.item.value = { ...d.item.value, title, description };
    d.dirty.value = false;
  }, [title, description, editing]);
  await settled(page);
  await sleep(1500);
}

const RAW = process.env.RAW || join(tmpdir(), "mikage-web-shots");
/**
 * 1 枚撮って mikage/help/images/<name>.png に置く。
 * of: 写す場所（セレクター・locator・{x, y, width, height}。なければ画面全体）。height: 上から何 px まで。width: ヘルプでの幅（既定 760）。
 * mark: 赤い枠を付けるもの（セレクターか locator の並び）。1 つなら枠だけ、2 つ以上なら ①②… も付ける。
 */
export async function shoot(page, name, { of = null, height = 0, width = 760, mark = [], mouse = [2, 2] } = {}) {
  if (mouse) await page.mouse.move(...mouse);
  const loc = (x) => (typeof x === "string" ? page.locator(x).first() : x);
  const boxes = [];
  for (const m of mark) boxes.push(await loc(m).boundingBox());
  if (boxes.length) await page.evaluate((boxes) => boxes.forEach((b, i) => {
    const d = document.createElement("div");
    d.className = "shotMark";
    d.style.cssText = `position:fixed;z-index:99999;pointer-events:none;border:2px solid #dc2626;border-radius:4px;left:${b.x - 4}px;top:${b.y - 4}px;width:${b.width + 8}px;height:${b.height + 8}px`;
    if (boxes.length > 1) d.innerHTML = `<span style="position:absolute;left:-12px;top:-14px;width:20px;height:20px;border-radius:50%;background:#dc2626;color:#fff;font:bold 13px/20px sans-serif;text-align:center">${i + 1}</span>`;
    document.body.append(d);
  }), boxes);
  await page.waitForTimeout(400);
  mkdirSync(RAW, { recursive: true });
  const raw = join(RAW, `${name}.png`);
  const view = page.viewportSize();
  let clip = of && !(typeof of === "string" || of.boundingBox) ? of : of ? await loc(of).boundingBox() : { x: 0, y: 0, ...view };
  if (height) clip = { ...clip, height: Math.min(height, clip.height) };
  await page.screenshot({ path: raw, clip });
  await page.evaluate(() => document.querySelectorAll(".shotMark").forEach((x) => x.remove()));
  console.log("  " + python(join(HERE, "shrink.py"), raw, join(IMAGES, `${name}.png`), width).trim());
}

/** レイヤーの全件を読む（返り値は地物の並び。位置は経度・緯度）。 */
export async function rows(m, layer, where = "1=1") {
  const q = new URLSearchParams({ f: "json", where, outFields: "*", returnGeometry: "true", outSR: "4326", resultRecordCount: "5000" });
  const r = await (await fetch(`${m.rest}/${layer}/query?${q}`)).json();
  if (r.error) throw new Error(`${layer}: ${JSON.stringify(r.error)}`);
  return r.features;
}

/** 決まった順の乱数（0〜1）。撮るたびに変わらない。 */
export function dice(seed) {
  let s = seed;
  const next = () => ((s = (s * 16807) % 2147483647) / 2147483647);
  next();
  return { next, pick: (list) => list[Math.floor(next() * list.length)], between: (a, b) => a + next() * (b - a) };
}
export const DAY = 86_400_000;
export const HOUR = 3_600_000;
/** 四角（経度・緯度の西・南・東・北）。 */
export const box = (w, s, e, n) => ({ rings: [[[w, s], [w, n], [e, n], [e, s], [w, s]]] });

/** 背景地図を選ぶ（gsi-pale など。設定ファイルの既定に戻るのは、ページを開き直したとき）。 */
export const baseMap = (page, id) => page.evaluate((id) => window.__analysis.map.chooseBaseMap(id, false), id);

/** テンプレートからダッシュボードを作り、結果がそろうまで待つ（保存はしない）。 */
export async function template(page, id, { editing = false } = {}) {
  await page.evaluate(() => window.__analysis.dash.close(true));
  await page.click("#dashTemplates");
  await page.click(`.dashTemplate[data-template=${id}]`);
  await page.waitForFunction(() => { const v = Object.values(window.__analysis.dash.dataResults.value); return v.length > 0 && v.every((x) => x.state !== "running"); }, null, { timeout: 60_000 });
  await page.waitForTimeout(800);
  await settled(page);
  await page.evaluate((editing) => { const d = window.__analysis.dash; d.editing.value = editing; d.dirty.value = false; }, editing);
  await settled(page);
}

/** 結果のまとめ（パネルごとの行の数か、エラーの文）。場面を作るときの確認用。 */
export const report = (page) => page.evaluate(() => Object.entries(window.__analysis.dash.results.value).map(([k, v]) => `${k}:${v.error ? `ERR ${v.error}` : v.answer?.rows?.length ?? v.state}`).join(" "));

/** 地図のタイルと動きが落ち着くまで待つ。 */
export const calm = async (page, ms = 3000) => { await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {}); await page.waitForTimeout(ms); await tidy(page); };
/** 右下の知らせを閉じ、キーボードの選択の枠を外す。 */
export async function tidy(page) {
  for (let i = 0; i < 4 && await page.locator("#status .msg button").count(); i++) await page.locator("#status .msg button").first().click({ timeout: 1000 }).catch(() => {});
  await page.evaluate(() => document.activeElement?.blur?.());
}

/** 模擬サーバーの設定ファイルに項目を足す。patch: 足す項目か、設定を受け取って直す関数。返り値は、その設定ファイルを使う m。 */
export function configure(m, patch) {
  const raw = JSON.parse(python("-c", 'import json, sys; from mikage.core.config import load_jsonc; print(json.dumps(load_jsonc(open(sys.argv[1], encoding="utf-8-sig").read())))', m.config));
  if (typeof patch === "function") patch(raw); else Object.assign(raw, patch);
  const config = join(m.data, `config.shot${++configs}.json`);
  writeFileSync(config, JSON.stringify(raw), "utf-8");
  return { ...m, config };
}
let configs = 0;

/** 開いたページを閉じてから、ページのサーバーと模擬サーバーを止める（読みかけの通信が断られないように）。 */
export async function stop(page, ...servers) {
  await page?.context().close().catch(() => {});
  for (const s of servers) s?.close();
}

/**
 * ダッシュボードを作り、項目と値を選ぶ決め方（build）のパネルの SQL とグラフをページに作らせる（保存はしない）。
 * props: 期間・帯・知らせなど、ダッシュボード全体の決め方（setLayoutProps）。
 */
export async function assemble(page, { panels, data = [], links = [], props = {}, title = "", description = "" }) {
  await page.evaluate(([panels, data, links, props]) => {
    const d = window.__analysis.dash;
    d.create(panels.map((p) => (p.build && !p.text ? { ...p, text: "SELECT 1" } : p)), data, links, { period: props.period });
    for (const p of panels) if (p.build && !p.text) d.putPanel(p);
    d.setLayoutProps(props);
  }, [panels, data, links, props]);
  await page.waitForFunction(() => { const v = Object.values(window.__analysis.dash.dataResults.value); return v.every((x) => x.state !== "running"); }, null, { timeout: 60_000 });
  await sleep(500);
  await settled(page);
  await page.evaluate(([title, description]) => {
    const d = window.__analysis.dash;
    d.item.value = { ...d.item.value, title, description };
    d.editing.value = false;
    d.dirty.value = false;
  }, [title, description]);
  await settled(page);
}

/** 編集を終えて保存する（ヘッダーに、保存したダッシュボードのボタンが並ぶ）。title がなければ今の題で。 */
export async function save(page, title = "", description = "") {
  await page.evaluate(([title, description]) => {
    const d = window.__analysis.dash;
    if (title) d.item.value = { ...d.item.value, title, description };
    d.editing.value = true;
    d.dirty.value = true;
  }, [title, description]);
  await page.click("#dashSave");
  await page.waitForFunction(() => { const d = window.__analysis.dash; return d.item.value?.id && !d.editing.value; }, null, { timeout: 30_000 });
  await settled(page);
}

/** 見本を作って動き続ける Python のサーバーを立て、「準備完了」を待つ（seeds/logs.py。ログ分析）。返り値は、作業フォルダを data に、設定ファイルを config に持つ m。 */
export async function demo(script, ...args) {
  const data = mkdtempSync(join(tmpdir(), "mikage-shots-"));
  const server = start([join(HERE, "seeds", script), data, ...args], { cwd: REPO, env, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((ok, fail) => {
    server.stdout.on("data", (b) => { if (String(b).includes("準備完了")) ok(); });
    server.on("exit", (code) => fail(new Error(`${script} が終わった（${code}）`)));
    setTimeout(() => fail(new Error(`${script} の準備が終わらない`)), 60_000).unref();
  });
  return { data, config: join(data, "config.json"), close: () => { server.kill(); rmSync(data, { recursive: true, force: true }); } };
}

// ---- チケット・ナレッジ・データ管理・新着画像（scenes/5*.mjs） ----

/** 撮影のデータを追加する Python（seeds/<file>）を、模擬サーバーのデータのフォルダとサービスのアドレスを渡して流す。 */
export const seedWith = (file, ...args) => (m) => python(join(HERE, "seeds", file), m.data, m.rest, ...args);
/** 利用者の表（seeds/common.py の PEOPLE）を持つ模擬サーバー。設定ファイルの users は、データを追加する Python が書く。 */
export async function mockWithPeople(seed, options = {}) {
  const folder = mkdtempSync(join(tmpdir(), "mikage-people-"));
  try {
    python(join(HERE, "seeds", "common.py"), join(folder, "people.json"));
    return await mock({ ...options, seed, args: ["--services", join(folder, "people.json"), ...(options.args ?? [])] });
  } finally { rmSync(folder, { recursive: true, force: true }); }
}
/** 右下の一時のメッセージを閉じる。 */
export async function quiet(page) {
  const x = page.locator("#status button");
  for (let i = 0; i < 10 && (await x.count()); i++) await x.first().click({ timeout: 1000 }).catch(() => {});
}
