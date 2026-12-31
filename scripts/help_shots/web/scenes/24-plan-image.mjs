// ダッシュボードの画像と撮像計画の部品: 画像を見る・撮像の機会と次に撮れる日・入手時間の試算。
import { P, settled, sleep } from "../lib.mjs";
import { addMenu, arrange, board, finish, panel, snap, tiles } from "../boards.mjs";

const empty = (page) => page.evaluate(() => window.__analysis.dash.create([], [], [], {}));
/** 対象の地点を経度・緯度で入れる。 */
async function aim(page, id, text) {
  const box = panel(page, id).locator("input:not([type=checkbox]):not([type=time])").first();
  await box.fill(text);
  await box.press("Enter");
}
const viewOf = (page, id) => page.evaluate((id) => window.__analysis.dash.layout.peek().panels.find((p) => p.id === id).view, id);
const POINT = "139.66, 35.29";

export const scenes = [{
  shots: ["ana-24-image-view"],
  run: () => board({ w: 1280, h: 935 }, async (page) => {
    await empty(page);
    const id = await addMenu(page, "addView-image_view");
    await arrange(page, { [id]: [0, 0, 12, 9] });
    const box = panel(page, id), select = (n) => box.locator("select").nth(n);
    await select(0).locator("option").nth(3).waitFor({ state: "attached", timeout: 60_000 });
    // いちばん新しい画像と、同じ衛星の 1 つ前の画像
    const ids = await select(0).locator("option").evaluateAll((os) => os.map((o) => o.value).filter(Boolean));
    const now = ids[0], before = ids.slice(1).find((x) => x.slice(0, 5) === now.slice(0, 5));
    for (const x of [before, now]) {
      await select(0).selectOption(x);
      await page.waitForFunction((x) => document.querySelector(".imageInfo")?.textContent.includes(x), x, { timeout: 60_000 });
      await sleep(1000);
    }
    await select(2).selectOption(`image:${before}`);
    await box.locator("[role=slider]").waitFor({ timeout: 60_000 });
    const map = box.locator(".imageMap"), tool = (icon) => box.locator(`button:has(svg.lucide-${icon})`).click();
    await box.locator(".ol-zoom-in").click();
    await sleep(1500);
    // 陸の点・海の点・海の範囲
    await tool("crosshair");
    await sleep(500);
    for (const [fx, fy] of [[0.17, 0.5], [0.4, 0.62]]) {
      const m = await map.boundingBox();
      await page.mouse.click(m.x + m.width * fx, m.y + m.height * fy);
      await sleep(1200);
    }
    await tool("square-dashed");
    const m = await map.boundingBox();
    await page.mouse.move(m.x + m.width * 0.55, m.y + m.height * 0.5);
    await page.mouse.down();
    await page.mouse.move(m.x + m.width * 0.7, m.y + m.height * 0.75, { steps: 8 });
    await page.mouse.up();
    await sleep(2500);
    await tool("hand");
    await finish(page, "画像を見る", "", true);
    await snap(page, "ana-24-image-view", { of: box });
  }),
}, {
  shots: ["ana-24-plan-views"],
  run: () => board({ w: 1330, h: 953 }, async (page) => {
    await empty(page);
    const access = await addMenu(page, "addView-plan_access");
    const next = await addMenu(page, "addView-next_shot");
    await page.evaluate((map) => { const d = window.__analysis.dash; d.putPanel(map); }, P("map", "map", "地図", [7, 0, 5, 14], { data: "関心地域", text: 'SELECT * FROM "関心地域"', mapOpts: { popup: true, legend: true } }));
    await arrange(page, { [access]: [0, 0, 7, 8], [next]: [0, 8, 7, 6], map: [7, 0, 5, 14] }, { [access]: { view: { ...await viewOf(page, access), opts: { days: 7 } } } });
    await settled(page);
    await aim(page, access, POINT);
    await panel(page, access).locator("tr[data-op]").first().waitFor({ timeout: 60_000 });
    await panel(page, next).locator("tr[data-area]").first().waitFor({ timeout: 60_000 });
    await sleep(1000);
    await panel(page, access).locator("tr[data-op][data-sat^=OPT]").first().click();
    await panel(page, "map").locator(".ol-zoom-out").click();
    await tiles(page);
    await snap(page, "ana-24-plan-views");
  }),
}, {
  shots: ["ana-43-delivery-trial"],
  run: () => board({ w: 1200, h: 720, base: "" }, async (page) => {
    await empty(page);
    const id = await addMenu(page, "addView-delivery_trial");
    await arrange(page, { [id]: [0, 0, 12, 8] });
    await panel(page, id).locator("tr.trialFlow").first().waitFor({ timeout: 60_000 });
    await aim(page, id, POINT);
    await finish(page, "入手時間の試算");
    await panel(page, id).locator("tr[data-time][data-sat='SAR-Y2']").first().click({ timeout: 60_000 });
    await sleep(1000);
    await snap(page, "ana-43-delivery-trial", { of: panel(page, id) });
  }),
}];
