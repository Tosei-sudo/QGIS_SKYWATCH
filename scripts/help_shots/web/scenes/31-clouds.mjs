// 雲量マップ・ページの時刻・天気アイコン・天気ボード（NOAA GFS の予報を読むので、外につながる所で撮る）。
import { shoot } from "../lib.mjs";
import { DAY, add, addMap, around, arrange, blank, box, calm, fromTemplate, look, part, scene, settled, sleep, today } from "../plan-boards.mjs";

/** 雲量の予報を使う（模擬サーバーの設定は「使わない」）。ページを開いてすぐ、予報を読む前に。 */
const useForecast = (page) => page.evaluate(() => {
  window.__analysis.S.cfg.raw.cloudForecast = { url: "https://api.open-meteo.com/v1/forecast", label: "Open-Meteo" };
});
const drawn = (page) => page.locator(".cloudTime[data-drawn='1']").waitFor({ timeout: 120_000 });
const CITIES = [["札幌", 141.35, 43.06], ["仙台", 140.87, 38.27], ["新潟", 139.04, 37.9], ["東京", 139.69, 35.69], ["名古屋", 136.91, 35.18], ["大阪", 135.5, 34.69], ["広島", 132.46, 34.39],
  ["高知", 133.53, 33.56], ["福岡", 130.4, 33.59], ["鹿児島", 130.56, 31.6], ["那覇", 127.68, 26.21]];

/** 天気アイコンの SQL（表と地図）のパネル。 */
function skyPanels() {
  const from = `(${CITIES.slice(1, -1).map(([n, x, y], i) => `SELECT ${i} AS "番", '${n}' AS "地名", ${x} AS "経度", ${y} AS "緯度"`).join(" UNION ALL ")})`;
  const day = (n) => (n ? `DATE(NOW(), '+${n} day')` : "DATE(NOW())");
  const base = { lang: "sql", chart: null, map: [], number: null, body: "", script: "", pick: null, build: null, data: "", link: "none", y: 0, h: 7 };
  const spec = { name: "天気", draw: "point", place: { kind: "lonlat", lon: "経度", lat: "緯度" }, place2: null, time: "", group: "", color: "天気", colorMode: "category", size: "", weight: "",
    radius: 16, cell: 1, cellShape: "hex", agg: "count", cluster: false, opacity: 1, visible: true, icon: {}, label: { text: "{地名}", from: 0 } };
  return [
    { ...base, id: "t", kind: "table", title: "天気（日中の雲量から）", x: 0, w: 5,
      text: `SELECT "地名", ${["今日", "明日", "明後日", "3 日後", "4 日後", "5 日後", "6 日後"].map((n, i) => `CLOUD_ICON(CLOUD_COVER("経度", "緯度", ${day(i)})) AS "${n}"`).join(", ")} FROM ${from} ORDER BY "番"` },
    { ...base, id: "m", kind: "map", title: "明日の天気", x: 5, w: 7, map: [spec], mapOpts: { popup: true, legend: true, base: "gsi-pale" },
      text: `SELECT "地名", "経度", "緯度", ROUND(CLOUD_COVER("経度", "緯度", ${day(1)})) AS "雲量", CLOUD_ICON(CLOUD_COVER("経度", "緯度", ${day(1)})) AS "天気" FROM ${from}` },
  ];
}

export const scenes = [
  scene(["ana-25-cloud-map"], { w: 1100, h: 640 }, async (page) => {
    await useForecast(page);
    await blank(page, { base: "gsi-pale" });
    await add(page, "addView-cloud_map");
    await arrange(page, { cloud_map: [0, 0, 4, 5] });
    await addMap(page, "map", "地図", [4, 0, 8, 9]);
    await arrange(page, {});
    await look(page, "map", 136, 33, 4);
    await drawn(page);
    await calm(page);
    // 海の上の値の吹き出し
    const b = await page.locator("section[data-panel=map] .ol-viewport").boundingBox();
    await page.mouse.move(b.x + b.width * 0.62, b.y + b.height * 0.62);
    await page.mouse.move(b.x + b.width * 0.64, b.y + b.height * 0.6);
    await sleep(1200);
    await shoot(page, "ana-25-cloud-map", { of: await around(page, ["section[data-kind=view]", "section[data-panel=map]"], 6), mouse: null });
  }),
  scene(["ana-44-page-clock"], { w: 1180, h: 760 }, async (page) => {
    await useForecast(page);
    await blank(page, { base: "gsi-pale" });
    await add(page, "addView-plan_access", "addView-cloud_map");
    // 撮像の機会で選んだ回の日時へ、ページの時刻を動かす。一覧の雲量は見ない（地点の予報は Open-Meteo で、1 日の回数に上限がある。地図の雲は NOAA）
    await arrange(page, { plan_access: [0, 0, 6, 8], cloud_map: [0, 8, 6, 4] }, { editing: true, more: { plan_access: { clockFrom: "*", view: { opts: { days: 3, clouds: false } } } }, layout: { clockBar: true } });
    await addMap(page, "map", "地図", [6, 0, 6, 12]);
    await drawn(page);
    const aim = page.locator(".planAccess .planTarget input");
    await aim.fill("135.50, 34.69");
    await aim.press("Enter");
    await page.locator(".planCount").waitFor({ timeout: 90_000 });
    await arrange(page, {}, { title: "明日の撮像の機会と雲" });
    const rows = await page.locator("tr.planRow").evaluateAll((all) => all.map((r) => [Number(r.dataset.time), r.dataset.sat]));
    await page.locator("tr.planRow").nth(rows.findIndex(([t, sat]) => t >= today() + DAY && sat.startsWith("OPT"))).click();
    await sleep(2500);
    await drawn(page);
    await calm(page, 2000);
    await shoot(page, "ana-44-page-clock");
  }),
  { shots: ["ana-31-weather-icons", "ana-31-weather-steps"], run: async (how) => {
    if (how.want("ana-31-weather-icons")) await icons.run(how);
    if (how.want("ana-31-weather-steps")) await steps.run(how);
  } },
  scene(["ana-32-weather-board"], { w: 1400, h: 960 }, async (page, m) => {
    // 共有の関心地域を、都市だけにする
    const layer = "Alerts/FeatureServer/3";
    await fetch(`${m.rest}/${layer}/deleteFeatures`, { method: "POST", body: new URLSearchParams({ where: "1=1", f: "json" }) });
    await m.edit(layer, { adds: CITIES.map(([n, x, y], i) => ({ attributes: { NAMED_AREA_ID: `NA-9${String(i).padStart(5, "0")}`, NAME: n, AREA_USE: "関心地域", ACTIVE: 1, COUNTRY_CODE: "JP" }, geometry: box(x - 0.05, y - 0.05, 0.1) })) });
    await useForecast(page);
    await fromTemplate(page, "weather", { base: "gsi-pale" });
    await page.locator("section[data-panel=t4]").waitFor({ timeout: 60_000 });
    await settled(page);
    await arrange(page, {});
    await drawn(page);
    await settled(page);
    await calm(page, 2000);
    await shoot(page, "ana-32-weather-board");
  }),
];

const sky = async (page) => {
  await useForecast(page);
  await blank(page);
  await page.evaluate((p) => window.__analysis.dash.create(p, [], [], {}), skyPanels());
  await settled(page);
};
/** 「設定…」の「天気アイコン」の画面。段の組は 2 つ目（天気の絵）。 */
async function openSteps(page) {
  await page.evaluate(() => { window.__analysis.dash.settingsOpen.value = true; });
  await page.locator("#dashSky").click();
  await page.locator(".skySet").nth(1).click();
  await sleep(400);
}
const icons = scene([], { w: 1200, h: 560 }, async (page) => {
  await sky(page);
  await openSteps(page);
  await page.locator("#skyApply").click();
  await page.locator(".skyDialog").waitFor({ state: "detached" });
  await page.locator("[role=dialog] [data-slot=dialog-footer] button").last().click();
  await settled(page);
  await arrange(page, {});
  await look(page, "m", 135, 35, 5.3);
  await calm(page);
  await shoot(page, "ana-31-weather-icons", { of: await around(page, ["section[data-panel=t]", "section[data-panel=m]"], 6) });
});
const steps = scene([], { w: 1200, h: 800 }, async (page) => {
  await sky(page);
  await openSteps(page);
  await page.addStyleTag({ content: ".skyDialog { border-radius: 0 !important; }" }); // 角に後ろの画面を写さない
  await shoot(page, "ana-31-weather-steps", { of: ".skyDialog", width: 560 });
});
