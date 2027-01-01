// 外形の入力（ol-*）。画像を読むので GDAL の入った Python で（seeds/outline.py が駐機場の絵と、旅客機の 1 点・2 点の記録を足す）。
import { mock, open, pages, seedWith, shoot, sleep } from "../lib.mjs";

/** 機体（名前 → 向き・大きさの倍率）。倍率 1 で長さ 60 m・幅 56 m（seeds/outline.py の PLANES）。 */
const PLANES = { "旅客機 01": [242, 1], "旅客機 02": [242, 0.72], "旅客機 03": [240, 1.06] };

/** 今の記録の機体の上の場所（後端・前端・翼の先）→ 画面の位置。reach: 短い方の辺の広さ（m）。 */
async function spots(page, reach) {
  const b = await page.locator(".outlineStage").boundingBox();
  const [heading, k] = PLANES[await page.locator(".outlineName").innerText()];
  const t = (heading * Math.PI) / 180, per = Math.min(b.width, b.height) / reach;
  return [[-30, 0], [30, 0], [-10, 28]].map(([along, side]) => {
    const [e, n] = [Math.sin(t) * along + Math.cos(t) * side, Math.cos(t) * along - Math.sin(t) * side].map((v) => v * k * per);
    return [b.x + b.width / 2 + e, b.y + b.height / 2 - n];
  });
}
const shown = async (page, name) => {
  await page.waitForFunction((n) => document.querySelector(".outlineName")?.textContent === n && document.querySelector(".outlineStage[data-ready=true]"), name, { timeout: 30_000 });
  await sleep(700);
};
/** 知らせを消す。 */
const quiet = (page) => page.evaluate(() => document.querySelectorAll("#status button").forEach((b) => b.click()));

export const scenes = [{
  shots: ["ol-before", "ol-side"],
  run: async () => {
    const m = await mock({ seed: seedWith("outline.py") }), s = await pages(m);
    try {
      const page = await open(`${s.url}#outline`, { w: 1280, h: 800 });
      await page.getByRole("button", { name: /^分類:/ }).click();
      await page.getByRole("option", { name: /^航空機/ }).first().click();
      await page.keyboard.press("Escape");
      for (const name of ["旅客機 01", "旅客機 02"]) {
        await shown(page, name);
        for (const p of await spots(page, 200)) { await page.mouse.move(...p); await page.mouse.click(...p); }
      }
      await shown(page, "旅客機 03");
      await sleep(1500);
      await quiet(page);
      await shoot(page, "ol-before", { mouse: [640, 400] });
      // 前回の長さに合わせた広さで出ている
      const [rear, front, side] = await spots(page, 60 * 1.06 * 1.7);
      for (const p of [rear, front]) { await page.mouse.move(...p); await page.mouse.click(...p); await sleep(300); }
      await page.mouse.move(...side);
      await shoot(page, "ol-side", { mouse: null });
    } finally { s.close(); m.close(); }
  },
}];
