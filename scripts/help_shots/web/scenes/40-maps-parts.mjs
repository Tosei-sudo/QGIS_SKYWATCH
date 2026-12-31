// 部品「建物の立体」「画像のクイックルック」「移動体（AIS・ADS-B）」。
import { createServer } from "node:http";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { calm, configure, dice, mock, open, pages, python, shoot, sleep, stop } from "../lib.mjs";

const part = (name) => `section[data-kind=view]:has([data-part=${name}])`;
/** 部品を 1 つだけ置いて、画面の幅いっぱいにする。 */
async function only(page, add, rows, title = "") {
  await page.click("#dashNew");
  await page.click("#dashAddPanel");
  await page.click(add);
  await sleep(800);
  await page.evaluate(([h, title]) => {
    const d = window.__analysis.dash, l = d.layout.value;
    d.layout.value = { ...l, panels: l.panels.map((p) => ({ ...p, ...(title ? { title } : {}), x: 0, y: 0, w: 12, h })) };
  }, [rows, title]);
}
/** 見ているときの画面にする（編集の枠・つまみを消す）。 */
const look = (page) => page.evaluate(() => { window.__analysis.dash.editing.value = false; window.__analysis.dash.dirty.value = false; });

async function board(view, patch, fn) {
  const plain = await mock({ seed: false }), m = patch ? configure(plain, patch(plain)) : plain, s = await pages(m);
  let page;
  try {
    page = await open(s.url, { view: "viewDashboard", ...view });
    await fn(page, m);
  } finally { await stop(page, s, m); }
}

/** SAR 画像のサムネイルの見本（暗い海・左に陸・白い船の点）を作って、画像カタログの設定に書く。 */
function thumbnail(m) {
  const file = join(m.data, "thumb.png");
  python("-c", `
import math, random, sys
from PIL import Image
random.seed(3)
w, h = 540, 660
img = Image.new("L", (w, h))
px = img.load()
for y in range(h):
    coast = 74 + 22 * math.sin(y / 47) + 11 * math.sin(y / 19 + 1)
    for x in range(w):
        px[x, y] = max(0, min(255, int(random.gauss(96, 13) if x < coast else random.gauss(13, 4))))
for cx, cy, length, turn in ((300, 455, 11, 0.5), (398, 158, 8, -0.3), (468, 545, 6, 1.1)):
    for t in range(-length, length + 1):
        for s in (-1, 0, 1):
            px[int(cx + t * math.cos(turn) - s * math.sin(turn)), int(cy + t * math.sin(turn) + s * math.cos(turn))] = 235
img.save(sys.argv[1])
`, file);
  return (raw) => { for (const c of raw.imageCatalogs) c.thumbnail = file; };
}

// 東京湾の船（北へ・南へ）: [MMSI, 名前, 緯度, 経度, 針路, 速さ（ノット）]
const SHIPS = [
  [431000101, "MIKAGE MARU", 35.20, 139.74, 350, 12], [431000102, "SKYWATCH", 35.45, 139.80, 200, 10], [431000103, "KAIYO", 35.30, 139.72, 20, 9],
  [431000104, "SHINKAI", 35.52, 139.88, 230, 6], [431000105, "HAYATE", 35.12, 139.70, 5, 14], [431000106, "MINATO", 35.38, 139.76, 160, 11], [431000107, "OCEAN STAR", 35.25, 139.82, 340, 8],
];
const PLANES = [["86d4a1", "JAL123", 35.30, 139.95, 315, 180], ["86e7b2", "ANA45", 35.62, 140.05, 250, 200], ["8507c3", "SKY701", 35.40, 139.62, 30, 160]];
const move = ([, , lat, lon, cog, sog], minutes) => {
  const d = ((sog * 1852) / 60) * minutes, a = (cog * Math.PI) / 180;
  return { lat: lat + (d * Math.cos(a)) / 111_320, lon: lon + (d * Math.sin(a)) / (111_320 * Math.cos((lat * Math.PI) / 180)) };
};
/** AIS（SSE）と ADS-B（定期取得、MIKAGE が中継）の見本のフィード。 */
async function feeds() {
  const now = Date.now();
  const ais = createServer((_req, res) => {
    res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*" });
    for (let t = -25; t <= 0; t++) res.write(`data: ${JSON.stringify({ vessels: SHIPS.filter((_s, i) => !(i === 6 && t > -12)).map((s) => ({ mmsi: s[0], name: s[1], ...move(s, t), cog: s[4], sog: s[5], time: new Date(now + t * 60_000).toISOString() })) })}\n\n`);
  });
  const adsb = createServer((_req, res) => {
    const t = Date.now(), aircraft = [];
    for (const p of PLANES) for (let s = -240; s <= 0; s += 20) aircraft.push({ hex: p[0], flight: p[1], ...move(p, s / 60), track: p[4], gs: p[5], seen: (t + s * 1000) / 1000 });
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ aircraft }));
  });
  for (const s of [ais, adsb]) await new Promise((ok) => s.listen(0, "127.0.0.1", ok));
  return {
    movingFeeds: [
      { label: "AIS（東京湾）", type: "sse", url: `http://127.0.0.1:${ais.address().port}/ais` },
      { label: "ADS-B（羽田）", type: "poll", url: `http://127.0.0.1:${adsb.address().port}/adsb.json`, interval: 5, kind: "aircraft", fields: { time: "seen" } },
    ],
    close: () => { ais.closeAllConnections(); ais.close(); adsb.closeAllConnections(); adsb.close(); },
  };
}

export const scenes = [
  {
    shots: ["ana-23-building-3d"],
    run: () => board({ w: 792, h: 708 }, null, async (page) => {
      await only(page, "#addView-building_3d", 9);
      const box = page.locator(part("building_3d"));
      await box.locator("select").first().selectOption("BLD-0002", { timeout: 60_000 });
      await sleep(2500);
      // 変化の前後（最後の選択）で、高さが変わったとき
      await box.locator("select").last().selectOption("0");
      await look(page);
      await calm(page);
      await shoot(page, "ana-23-building-3d", { of: page.locator("section[data-panel]").first() });
    }),
  },
  {
    shots: ["ana-23-quicklook"],
    run: () => board({ w: 792, h: 666 }, thumbnail, async (page) => {
      await only(page, "#addQuicklook", 8);
      await sleep(3000);
      await look(page);
      await page.locator("section[data-kind=map] .mapTools button:has(.lucide-house)").click();
      await calm(page);
      await shoot(page, "ana-23-quicklook", { of: page.locator("section[data-panel]").first() });
    }),
  },
  {
    shots: ["ana-23-moving"],
    run: async () => {
      const f = await feeds();
      try {
        await board({ w: 792, h: 702 }, () => ({ movingFeeds: f.movingFeeds }), async (page) => {
          await only(page, "#addView-moving", 9);
          await look(page);
          await sleep(6000);
          const box = page.locator(part("moving")), pick = box.locator("select").first();
          // いちばん新しい画像の範囲を出す
          await pick.selectOption(await pick.locator("option").nth(1).getAttribute("value"));
          await sleep(3000);
          // MINATO（青い船の記号）にマウスポインタを合わせる: 青い点を順に試す
          const spots = await page.evaluate(() => {
            const out = [];
            for (const c of document.querySelectorAll("section[data-kind=view]:has([data-part=moving]) .ol-layer canvas")) {
              const d = c.getContext("2d")?.getImageData(0, 0, c.width, c.height).data;
              if (!d) continue;
              const r = c.getBoundingClientRect();
              for (let i = 0, last = -999; i < d.length; i += 4) {
                if (!(d[i + 3] > 200 && Math.abs(d[i] - 0x19) + Math.abs(d[i + 1] - 0x71) + Math.abs(d[i + 2] - 0xc2) < 30)) continue;
                const k = i / 4;
                if (k - last > c.width * 6 || Math.abs((k % c.width) - (last % c.width)) > 24) { out.push([r.left + ((k % c.width) * r.width) / c.width, r.top + (Math.floor(k / c.width) * r.height) / c.height]); last = k; }
              }
            }
            return out;
          });
          let at = null;
          for (const [x, y] of spots) {
            await page.mouse.move(x + 1, y + 3);
            await page.waitForTimeout(60);
            if (await page.getByText("MINATO").count()) { at = [x + 1, y + 3]; break; }
          }
          if (!at) throw new Error("MINATO の記号が見つからない");
          await shoot(page, "ana-23-moving", { of: page.locator("section[data-panel]").first(), mouse: at });
        });
      } finally { f.close(); }
    },
  },
];
