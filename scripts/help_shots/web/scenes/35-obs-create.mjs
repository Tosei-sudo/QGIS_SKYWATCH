// 観測記録の作成（画像を見る と並べて）: クリックで測った新しい記録・前後の画像の対象物・AI の一致・点検して完了。画像を読むので GDAL の入った Python で。
import { shoot } from "../lib.mjs";
import { add, around, arrange, blank, calm, config, part, scene, sleep } from "../plan-boards.mjs";

const SIZE = { w: 1220, h: 820 };
const query = async (m, layer, where) => (await (await fetch(`${m.rest}/${layer}/query?${new URLSearchParams({ where, outFields: "*", returnGeometry: "true", f: "json" })}`)).json()).features;

/** 画像を見る と 観測記録の作成 を並べ、SAR の画像を開いて クリック記録 にする。 */
async function openImage(page, m) {
  const [image] = await query(m, "Catalog/FeatureServer/0", "SENSOR_NAME = 'SAR-Y1'"), id = image.attributes.IMG_ID;
  await blank(page);
  await add(page, "addView-image_view", "addInput-obs_new");
  await arrange(page, { image_view: [0, 0, 7, 9], obs_new: [7, 0, 5, 9] });
  const pick = page.locator("section[data-panel]:has([data-part=image_view]) select").first();
  await pick.locator(`option[value='${id}']`).waitFor({ state: "attached", timeout: 40_000 });
  await pick.selectOption(id);
  const view = part(page, "image_view"), box = part(page, "obs_new");
  await view.locator(".imageInfo").waitFor({ timeout: 40_000 });
  await view.locator("[role=radio]").nth(1).click(); // クリック記録
  await box.locator(".obsNewCarriedTab").waitFor({ timeout: 40_000 });
  await calm(page);
  return { id, view, box };
}
/** 画像の地図の上の場所（経度・緯度 → 画面の位置）。view を渡すと、そこへ動かす（[経度, 緯度, 倍率]）。 */
const onMap = (page, points, view = null) => page.evaluate(([points, view]) => {
  const el = document.querySelector("[data-part=image_view] .ol-viewport"), key = (n) => Object.keys(n).find((k) => k.startsWith("__reactFiber$"));
  let node = el, map = null;
  while (node && !key(node)) node = node.parentElement;
  const isMap = (v) => typeof v?.getView === "function" && typeof v?.getPixelFromCoordinate === "function";
  for (let f = node[key(node)], n = 0; f && n < 60 && !map; n++, f = f.return)
    for (let h = f.memoizedState; h && !map && typeof h === "object"; h = h.next) { const v = h.memoizedState?.current; map = isMap(v) ? v : isMap(v?.map) ? v.map : null; }
  if (!map) throw new Error("画像の地図が見つからない");
  const flat = map.getView().getProjection().getUnits() === "degrees";
  const to = ([x, y]) => (flat ? [x, y] : [(x * 20037508.34) / 180, Math.log(Math.tan(((90 + y) * Math.PI) / 360)) * 6378137]);
  if (view) { map.getView().setCenter(to(view)); map.getView().setResolution(map.getView().getResolution() / view[2]); map.renderSync(); }
  const b = el.getBoundingClientRect();
  return points.map((p) => { const q = map.getPixelFromCoordinate(to(p)); return [b.left + q[0], b.top + q[1]]; });
}, [points, view]);
const both = (page) => around(page, ["section[data-panel]:has([data-part=image_view])", "section[data-panel]:has([data-part=obs_new])"]);

export const scenes = [
  scene(["ana-42-obs-new", "ana-42-obs-carried"], SIZE, async (page, m) => {
    const { id, view, box } = await openImage(page, m);
    // 記録のない船（見本の 3 隻目）を、後端 → 前端 → 側面 の順に押す
    const ships = await query(m, "AI/FeatureServer/0", `IMAGE_ID = '${id}' AND CLASS = 'ship'`);
    const middle = (f) => { const r = f.geometry.rings[0], at = (k) => (Math.min(...r.map((p) => p[k])) + Math.max(...r.map((p) => p[k]))) / 2; return [at(0), at(1)]; };
    const all = ships.map(middle), ship = ships.at(-1), [x, y] = all.at(-1), t = (ship.attributes.HEADING * Math.PI) / 180;
    const move = (along, side) => [x + (Math.sin(t) * along + Math.cos(t) * side) / (111_320 * Math.cos((y * Math.PI) / 180)), y + (Math.cos(t) * along - Math.sin(t) * side) / 111_320];
    const half = ship.attributes.LENGTH_M / 2;
    await onMap(page, [], [(x + all[0][0]) / 2, (y + all[0][1]) / 2, 2.6]);
    // 拡大した範囲だけで自動レンジにすると、海のざらつきが強く出る: 補正の DRA を切る
    await view.locator("button:has(svg.lucide-sliders-horizontal)").click();
    const dra = page.locator("[data-radix-popper-content-wrapper] [role=switch]").first();
    if ((await dra.getAttribute("aria-checked")) === "true") await dra.click();
    await page.keyboard.press("Escape");
    await calm(page);
    for (const p of await onMap(page, [move(-half, 0), move(half, 0), move(0, ship.attributes.WIDTH_M / 2)])) { await page.mouse.move(...p); await page.mouse.click(...p); await sleep(500); }
    const form = box.locator(".obsNewForm");
    await form.waitFor({ timeout: 20_000 });
    await form.locator(".obsNewKind [role=group]").nth(0).locator("button").nth(0).click(); // 船舶
    await form.locator(".obsNewKind [role=group]").nth(1).locator("button").nth(0).click(); // 貨物船
    const groups = form.locator("[role=group]");
    await sleep(300);
    const n = await groups.count();
    await groups.nth(n - 2).locator("button").nth(2).click(); // 活動
    await groups.nth(n - 1).locator("button").nth(1).click(); // 確度
    await calm(page);
    await shoot(page, "ana-42-obs-new", { of: await both(page) });
    await box.locator(".saveObsNew").click();
    await form.waitFor({ state: "detached", timeout: 30_000 }).catch(() => {});
    await view.locator("button:has(svg.lucide-expand)").click();
    await box.locator(".obsNewCarriedTab").click();
    await page.waitForFunction(() => document.querySelectorAll("[data-part=obs_new] .obsNewCut img").length >= 4, null, { timeout: 40_000 });
    await calm(page);
    await shoot(page, "ana-42-obs-carried", { of: await both(page) });
  }, config((text) => text.replace(/"aiResultSources": \[[\s\S]*?\n {2}\],/, ""))),
  scene(["ana-42-obs-ai", "ana-42-obs-settled"], SIZE, async (page, m) => {
    const { box } = await openImage(page, m);
    await box.locator(".obsNewAiSum").waitFor({ timeout: 40_000 });
    await box.locator(".obsNewCarriedTab").click();
    await page.waitForFunction(() => document.querySelectorAll("[data-part=obs_new] .obsNewCut img").length >= 4, null, { timeout: 40_000 });
    await calm(page);
    await shoot(page, "ana-42-obs-ai", { of: await both(page) });
    // 陸の上の誤りは 誤検出、新しい 1 隻は記録してから、点検して完了
    await box.locator(".obsNewFoundTab").click();
    const found = (end) => box.locator(`.obsNewFound li[data-tag$='-${end}]']`);
    await found("fp").locator("button.text-destructive").click();
    await found("fp").waitFor({ state: "detached", timeout: 30_000 });
    await found("2").locator("button[data-slot=button]").first().click();
    await found("2").waitFor({ state: "detached", timeout: 30_000 });
    await box.locator(".finishObsNew:not([disabled])").click({ timeout: 30_000 });
    await box.locator(".obsNewSettled").waitFor({ timeout: 30_000 });
    await calm(page);
    await shoot(page, "ana-42-obs-settled", { of: await both(page) });
  }, config((text) => text.replace("{", '{\n  "aiContinuation": { "checkScore": 0.6 },'))),
];
