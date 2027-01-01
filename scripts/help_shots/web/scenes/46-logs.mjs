// ログ分析（失敗の原因・Web のエラー・MIKAGE のバージョン・稼働状況）。見本は seeds の logs.py・uptime.py。
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { HERE, demo, open, pages, python, shoot, sleep, stop, tidy } from "../lib.mjs";

/** 「最新を取得」が終わるまで待つ（取得中は中止のボタンに変わる）。 */
const ready = async (page) => { await sleep(300); await page.waitForFunction(() => document.querySelectorAll("[role=toolbar] button:has(.lucide-refresh-cw)").length > 0, null, { timeout: 30_000 }); await sleep(500); };
/** 選択した失敗の欄だけ（下の「詳細をコピー」まで）。 */
async function side(page) {
  const box = await page.locator("aside:visible").boundingBox(), last = await page.locator("aside:visible button:has(.lucide-copy)").last().boundingBox();
  return { x: box.x, y: box.y, width: box.width, height: last.y + last.height + 14 - box.y };
}

/** ログ分析を、この PC（PC-01・sato）で開いて fn を走らせる。 */
async function logs(view, fn, ...args) {
  const m = await demo("logs.py", ...args), s = await pages(m, { user: "sato", vars: { COMPUTERNAME: "PC-01" }, args: ["--audit-folder", join(m.data, "here")] });
  let page;
  try {
    page = await open(`${s.url}#logs`, view);
    await ready(page);
    await fn(page);
  } finally { await stop(page, s, m); }
}

export const scenes = [
  {
    shots: ["ana-39-logs", "ana-39-logs-detail", "ana-39-logs-web"],
    run: () => logs({ w: 1500, h: 965 }, async (page) => {
      await page.locator("[role=toolbar] select").first().selectOption("yesterday");
      await ready(page);
      await page.locator("[role=toolbar] [role=checkbox], [role=toolbar] input[type=checkbox]").last().click();
      await ready(page);
      const pick = async (code) => { await page.locator("section tr", { hasText: code }).first().click(); await sleep(600); await tidy(page); };
      await pick("ORA-01438");
      await shoot(page, "ana-39-logs");
      await page.setViewportSize({ width: 1500, height: 1400 });
      await sleep(400);
      await shoot(page, "ana-39-logs-detail", { of: await side(page), width: 520 });
      await pick("ORA-01653");
      await shoot(page, "ana-39-logs-web", { of: await side(page), width: 520 });
    }),
  },
  {
    shots: ["ana-39-logs-versions"],
    run: () => logs({ w: 1280, h: 520 }, async (page) => {
      await page.locator("[role=toolbar] [role=radio]").nth(1).click();
      await page.waitForSelector("section tbody tr[data-state]");
      await ready(page);
      await tidy(page);
      await shoot(page, "ana-39-logs-versions");
    }, "--versions"),
  },
  {
    shots: ["ana-39-logs-uptime"],
    run: async () => {
      const data = mkdtempSync(join(tmpdir(), "mikage-shots-"));
      python(join(HERE, "seeds", "uptime.py"), join(data, "up"));
      // チケットの表はつながらない（「チケットを開く」を出すためだけ）
      const tickets = Object.fromEntries(["url", "projects", "options", "comments", "changes", "links", "watches", "works", "plans", "settings"].map((k, i) => [k, `http://127.0.0.1:9/arcgis/rest/services/Tickets/FeatureServer/${i}`]));
      const m = { config: join(data, "config.json"), close: () => rmSync(data, { recursive: true, force: true }) };
      writeFileSync(m.config, JSON.stringify({ editTracking: { user: "sato" }, uptime: { folder: join(data, "up") }, tickets }), "utf-8");
      const s = await pages(m, { user: "sato", args: ["--audit-folder", join(data, "audit")] });
      let page;
      try {
        page = await open(`${s.url}#logs/uptime`, { w: 1180, h: 914 });
        await page.waitForSelector("tr[data-level=stop]", { timeout: 30_000 });
        await sleep(1000);
        await tidy(page);
        await shoot(page, "ana-39-logs-uptime");
      } finally { await stop(page, s, m); }
    },
  },
];
