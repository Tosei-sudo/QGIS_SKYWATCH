// 衛星パス・天空図・日照域（衛星カタログの軌道から）。
import { shoot } from "../lib.mjs";
import { DAY, add, addMap, around, arrange, blank, calm, choose, fromTemplate, look, minuteOf, pageTime, part, scene, settled, sleep, today } from "../plan-boards.mjs";

export const scenes = [
  scene(["ana-25-sat-pass"], { w: 1120, h: 700 }, async (page) => {
    await blank(page, { base: "gsi-pale" });
    await add(page, "addView-sat_pass");
    await arrange(page, { sat_pass: [0, 0, 6, 6] });
    await part(page, "sat_pass").locator(".passRow").first().waitFor({ timeout: 60_000 });
    await addMap(page, "map", "地図", [6, 0, 6, 9]);
    const at = part(page, "sat_pass").locator(".passTime input[type=datetime-local]");
    await at.fill(minuteOf(today() + DAY + (10 * 60 + 9) * 60_000));
    await at.evaluate((e) => e.blur());
    await arrange(page, {});
    await calm(page);
    await look(page, "map", 30, 15, 0.6);
    await sleep(1500);
    await calm(page);
    await shoot(page, "ana-25-sat-pass", { of: await around(page, ["section[data-panel=map]", "section[data-kind=view]"], 6) });
  }),
  scene(["ana-25-sky"], { w: 980, h: 715 }, async (page) => {
    await blank(page);
    await add(page, "addView-sky");
    await arrange(page, { sky: [0, 0, 12, 9] }, { title: "天空図", more: { sky: { view: { opts: { days: 14, outside: true } } } } });
    const target = page.locator("section[data-kind=view] select").first();
    await choose(target, 1);
    await part(page, "sky").locator(".skySummary").waitFor({ timeout: 60_000 });
    await part(page, "sky").locator("tr.skyRow").nth(4).click();
    await calm(page);
    await shoot(page, "ana-25-sky");
  }),
  scene(["ana-52-daylight"], { w: 1400, h: 800 }, async (page) => {
    await fromTemplate(page, "satellites", { base: "gsi-pale" });
    await settled(page);
    await page.evaluate(() => {
      const d = window.__analysis.dash;
      for (const p of d.layout.value.panels) {
        if (p.id === "t2") d.putPanel({ ...p, x: 0, w: 7, h: 11, mapOpts: { ...p.mapOpts, scale: false } });
        if (p.id === "t4") d.putPanel({ ...p, x: 7, w: 5, h: 11, map3d: { view: { lon: 150, lat: 20, dist: 1.75e7, az: 0, el: 90 } } });
      }
      d.removePanel("t1"); d.removePanel("t3");
    });
    await arrange(page, {}, { layout: { clockBar: true } });
    await settled(page);
    await sleep(1500);
    await look(page, "t2", 135, 25, 2.2);
    await pageTime(page, minuteOf(today() + DAY + (15 * 60 + 50) * 60_000));
    await sleep(2500);
    await calm(page, 2000);
    await page.waitForFunction(() => { const m = window.__analysis.open3d?.get("t4"); return m && !m.state().busy; }, null, { timeout: 60_000, polling: 300 });
    await sleep(1000);
    await shoot(page, "ana-52-daylight");
  }),
];
