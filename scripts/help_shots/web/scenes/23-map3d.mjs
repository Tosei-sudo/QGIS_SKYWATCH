// 地図のラベルと 3D マップ（標高は Esri の Terrain3D、背景は地理院タイル。どちらも外の地図なので、つながるときに撮る）。
// ana-30-map3d（街の建物・飛行の記録・空域）の場面はない: 建物台帳に PLATEAU の沼津市の建物を取り込んで撮ったもの。
import { L, P, dashboard, sleep } from "../lib.mjs";
import { board, dayAgo, panel, setting, sheet, snap, tiles } from "../boards.mjs";

const DEM = "https://elevation3d.arcgis.com/arcgis/rest/services/WorldElevation3D/Terrain3D/ImageServer";
const heights = (m) => setting(m, undefined, { dem: DEM });
const ready = async (page, id) => {
  const idle = () => page.waitForFunction((id) => { const m = window.__analysis.open3d?.get(id); return m && !m.state().busy && m.state().frames > 2; }, id, { timeout: 80_000, polling: 300 });
  await idle();
  await sleep(800);
  await idle();
};
const lineZ = (pts) => `LINESTRING Z (${pts.map((r) => r.map((v) => v.toFixed(6)).join(" ")).join(", ")})`;

export const scenes = [{
  shots: ["ana-28-map-labels"],
  run: () => board({ w: 1140, h: 640, seed: true, now: Date.parse(`${dayAgo(0)}T08:33:00+09:00`) }, async (page) => {
    const d = "観測記録", mapOpts = { popup: true, legend: false, scale: true };
    await dashboard(page, { title: "地図のラベル", data: [{ name: d, lang: "sql", text: "SELECT * FROM TBL_OBSERVATION WHERE DELETED_AT IS NULL", key: "OBJECTID", time: "IMAGE_TIME" }], panels: [
      P("m1", "map", "地名ごとの件数", [0, 0, 4, 6], { mapOpts, map: [L("地名", "point", { size: "件数", label: { text: "{地名}\\n{件数} 件", size: 15, color: "#c22b2b" } })],
        text: 'SELECT p."NAME" AS "地名", COUNT(*) AS "件数", p."SHAPE" FROM TBL_PLACE_NAME p JOIN TBL_OBSERVATION o ON ST_DISTANCE_KM(o."SHAPE", p."SHAPE") < 4 WHERE o."DELETED_AT" IS NULL GROUP BY p."NAME", p."SHAPE"' }),
      P("m2", "map", "衛星の軌跡", [4, 0, 4, 6], { mapOpts, map: [L("軌跡", "area", { color: "SAT_NAME", label: { text: "{SAT_NAME}", size: 15 } })],
        text: 'SELECT "SAT_NAME", SAT_TRACK("TLE_LINE1", "TLE_LINE2", 15, 15) AS SHAPE FROM TBL_SATELLITE' }),
      P("m3", "map", "格子ごとの件数", [8, 0, 4, 6], { mapOpts, data: d, text: `SELECT * FROM "${d}" WHERE "PRESENT" = 1`, map: [L("観測記録", "grid", { cell: 4, opacity: 0.8, label: { text: "{値}" } })] }),
    ] });
    for (const id of ["m1", "m3"]) {
      const b = await panel(page, id).boundingBox();
      await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2 + 20);
      await sleep(400);
      await page.mouse.wheel(0, 150);
      await sleep(600);
    }
    await tiles(page);
    const top = (await panel(page, "m1").boundingBox()).y - 6;
    const maps = await page.screenshot({ clip: { x: 0, y: top, width: 1140, height: 640 - top } });
    // 上に、1 枚目の地図の編集の「ラベル」の欄を置く
    await page.evaluate(() => { const x = window.__analysis.dash; x.editing.value = true; x.editorPanel.value = x.layout.value.panels.find((p) => p.id === "m1"); });
    await page.waitForFunction(() => {
      const box = [...document.querySelectorAll("[role=dialog] input")].find((x) => x.value.startsWith("{地名}"));
      box?.closest(".grid").setAttribute("data-shot", "label");
      return Boolean(box);
    }, null, { timeout: 60_000 });
    const row = page.locator("[data-shot=label]");
    await row.scrollIntoViewIfNeeded();
    await sleep(500);
    await page.evaluate(() => document.activeElement?.blur());
    const { width } = await row.boundingBox();
    await sheet(page, "ana-28-map-labels", { w: 1140, h: 613, html: ([a, b]) => `<style>.a { height: 104px; display: flex; align-items: center; justify-content: center } .a img { width: ${width}px } .b img { width: 1140px }</style><div class="a">${a}</div><div class="b">${b}</div>` }, [await row.screenshot(), maps]);
  }),
}, {
  shots: ["ana-30-map3d-globe"],
  run: () => board({ w: 640, h: 730, before: heights }, async (page) => {
    const shots = [];
    for (const [base, view] of [["gsi-std", { lon: 138, lat: 24, dist: 16_500_000, az: 0, el: 90 }], ["gsi-std", { lon: 138, lat: 33, dist: 2_600_000, az: 0, el: 45 }], ["gsi-photo", { lon: 138.73, lat: 35.36, dist: 26_000, az: 0, el: 17 }]]) {
      await dashboard(page, { title: "地球儀", panels: [P("m", "map3d", "3D マップ", [0, 0, 12, 8], { text: "SELECT 'POINT (-40 -30)' AS SHAPE", mapOpts: { popup: true, legend: false, base }, map3d: { buildings: false, view } })] });
      await ready(page, "m");
      await sleep(3000);
      shots.push(await panel(page, "m").locator(".panelMap3d").screenshot());
    }
    await sheet(page, "ana-30-map3d-globe", { w: 1200, h: 360, html: (a) => `<style>body { display: flex; gap: 9px; height: 360px } img { width: 394px; height: auto }</style>${a.join("")}` }, shots);
  }),
}, {
  shots: ["ana-30-map3d-drop"],
  run: () => board({ w: 1180, h: 480, before: heights }, async (page) => {
    const way = lineZ([[138.62, 35.30, 1800], [138.66, 35.315, 2500], [138.70, 35.31, 3300], [138.74, 35.30, 4000], [138.78, 35.315, 3500], [138.82, 35.33, 2600]]);
    const one = (id, x, title, drop) => P(id, "map3d", title, [x, 0, 4, 3], { text: `SELECT '経路' AS 名前, '${way}' AS SHAPE`, mapOpts: { popup: true, legend: false, base: "gsi-photo" },
      map: [L("経路", "area", { icon: { color: "#f97316" }, height: { from: "z", base: "sea", ...(drop ? { drop } : {}) } })], map3d: { view: { lon: 138.722, lat: 35.325, dist: 21000, az: 0, el: 20 } } });
    await dashboard(page, { title: "地面まで下ろす", panels: [one("m", 0, "幕"), one("n", 4, "頂点の縦線", "posts"), one("o", 8, "下ろさない", "none")] });
    for (const id of ["m", "n", "o"]) await ready(page, id);
    await sleep(3000);
    const b = await panel(page, "m").boundingBox();
    await snap(page, "ana-30-map3d-drop", { of: { x: 0, y: b.y - 1, width: 1180, height: b.height + 2 } });
  }),
}];
