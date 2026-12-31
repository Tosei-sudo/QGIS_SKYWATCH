// 空間 ETL（組み立てと試し実行・Web ツールとして公開）。ArcGIS Pro は analysis_server の --etl-fake、公開先のポータルは mikage-analysis の e2e の模擬（tests/e2e/etl-portal.ts）。
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { configure, mock, open, pages, shoot, sleep, stop, tidy } from "../lib.mjs";

/** 直近の観測に地域と種類を付けて SDE に入れ替え、CSV でも返す組み立て（9 部品・実行時の値 2 つ。日時は --etl-fake のデータに合わせる）。 */
const SAMPLE = {
  format: "mikage-spatial-etl", version: 1, name: "Weekly obs areas", description: "直近の観測に地域と種類を付けて書き出す",
  params: [{ name: "基準日時", type: "date", default: "2026-12-20 09:00:00", key: "base_time" }, { name: "日数", type: "number", default: 7, key: "days" }],
  nodes: [
    { id: "obs", kind: "read", label: "観測記録", source: { type: "sde", connection: "本番", name: "TBL_OBSERVATION" }, pos: { x: 40, y: 40 } },
    { id: "recent", kind: "filter", label: "直近", inputs: { in: "obs" }, where: "OBSERVED_AT >= {基準日時-日数d}", pos: { x: 380, y: 40 } },
    { id: "uniq", kind: "dedupe", inputs: { in: "recent" }, fields: ["OBS_ID"], pos: { x: 720, y: 40 } },
    { id: "area", kind: "read", label: "地域", source: { type: "sde", connection: "本番", name: "TBL_AREA" }, pos: { x: 380, y: 220 } },
    { id: "sj", kind: "spatialjoin", label: "地域を付ける", inputs: { target: "uniq", join: "area" }, relation: "within", mode: "one", keepAll: true, fields: [{ name: "AREA_NAME" }], count: true, pos: { x: 1060, y: 110 } },
    { id: "kinds", kind: "read", label: "種類", source: { type: "sde", connection: "本番", name: "TBL_KIND" }, pos: { x: 1060, y: 330 } },
    { id: "jn", kind: "join", label: "種類の名前", inputs: { target: "sj", join: "kinds" }, targetKey: "KIND", joinKey: "KIND", fields: [{ name: "KIND_NAME" }], mode: "one", keepAll: true, pos: { x: 1400, y: 180 } },
    { id: "out", kind: "write", label: "SDE に入れ替え", inputs: { in: "jn" }, target: { type: "sde", connection: "本番", name: "TBL_OUT" }, mode: "replace", pos: { x: 1740, y: 90 } },
    { id: "res", kind: "write", label: "CSV で返す", inputs: { in: "jn" }, target: { type: "result", format: "csv" }, pos: { x: 1740, y: 290 } },
  ],
};

export const scenes = [
  {
    shots: ["ana-25-etl", "ana-25-publish"],
    run: async () => {
      if (!process.env.MIKAGE_ANALYSIS) throw new Error("MIKAGE_ANALYSIS に mikage-analysis のフォルダを指定（公開先のポータルの模擬を使う）");
      const { startPortal } = await import(pathToFileURL(join(process.env.MIKAGE_ANALYSIS, "tests", "e2e", "etl-portal.ts")));
      const portal = await startPortal(8793);
      const plain = await mock({ seed: false });
      const m = configure(plain, { spatialEtl: { python: "C:\\fake\\python.exe", connections: { 本番: "C:/gis/owner.sde" }, portal: portal.portal } });
      const s = await pages(m, { args: ["--etl-fake"] });
      let page;
      try {
        page = await open(`${s.url}#etl`, { w: 1280, h: 760 });
        page.on("dialog", (d) => void d.accept());
        await page.waitForFunction(() => window.__analysis?.etl?.places.value?.ready === true, null, { timeout: 30_000 });
        const file = join(m.data, "sample.etl.json");
        writeFileSync(file, JSON.stringify(SAMPLE), "utf-8");
        await page.locator("input[type=file]").first().setInputFiles(file);
        await page.waitForFunction((n) => window.__analysis.etl.pipeline.value.nodes.length === n, SAMPLE.nodes.length, { timeout: 15_000 });
        await page.locator("[role=toolbar] button:has(.lucide-circle-play)").click();
        await page.waitForFunction(() => window.__analysis.etl.lastTry.value?.answer, null, { timeout: 60_000 });
        await page.locator('[data-node="sj"]').click();
        await sleep(1200);
        await tidy(page);
        await shoot(page, "ana-25-etl");
        // 1 回公開してから、もう 1 度公開したところ（同じ名前の上書き）
        const dialog = page.locator("[role=dialog]"), go = dialog.locator("[data-slot=dialog-footer] button").last();
        for (const again of [false, true]) {
          await page.locator("[role=toolbar] button:has(.lucide-cloud-upload)").click();
          await dialog.getByText("ETL 実行").waitFor({ timeout: 30_000 });
          if (!again) await dialog.getByText("ETL 実行").click();
          await sleep(800);
          await go.click();
          // .sd のアップロード・公開・グループへの共有で 3 回
          for (let i = 0; portal.writes.length < (again ? 6 : 3); i++) { if (i > 200) throw new Error("公開が終わらない"); await sleep(200); }
          await sleep(1500);
          if (!again) { await page.keyboard.press("Escape"); await dialog.waitFor({ state: "hidden" }); }
        }
        await tidy(page);
        await shoot(page, "ana-25-publish", { of: dialog });
      } finally {
        await stop(page, s, plain);
        await portal.close();
      }
    },
  },
];
