// チケット（tkt-*。QGIS のドックの写真は scripts/help_shots/docks.py）。データは seeds/tickets.py。
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { mockWithPeople, open, pages, quiet, seedWith, shoot, sleep } from "../lib.mjs";

/** 模擬サーバーと、須藤のページを立てる。work(at, ids): at(アドレスの続き, {w, h}) でページを開く。 */
async function tickets(parts, args, work) {
  let ids = {};
  const m = await mockWithPeople((x) => { ids = JSON.parse(seedWith("tickets.py", ...parts)(x)); }), s = await pages(m, { user: "sudo", args: args(m) });
  try {
    await work(async (at, size = {}) => {
      const page = await open(`${s.url}#tickets/${at}`, { w: 1180, h: 760, ...size });
      page.setDefaultTimeout(20_000);
      await page.locator("#ticketsRoot [role=toolbar]").first().waitFor();
      await sleep(2500);
      await quiet(page);
      return page;
    }, ids);
  } finally { s.close(); m.close(); }
}
/** 画面をそのまま撮る。part: 上から何割まで。 */
async function shot(page, name, options = {}) {
  await page.evaluate(() => document.activeElement?.blur());
  await sleep(1200);
  await quiet(page);
  await shoot(page, name, options);
  await page.context().close();
}
/** プロジェクトの設定のタブ（n: 左から。目標の時間 3・自動化 6）。 */
const tab = (page, n) => page.locator("#ticketsRoot [role=tablist] [role=tab]").nth(n).click();

export const scenes = [{
  shots: ["tkt-list", "tkt-board", "tkt-project", "tkt-plan", "tkt-report", "tkt-roadmap", "tkt-links", "tkt-bulk", "tkt-sla", "tkt-rules"],
  run: ({ want }) => tickets([], () => [], async (at, ids) => {
    if (want("tkt-list")) await shot(await at(ids.hot, { w: 1440 }), "tkt-list");
    if (want("tkt-board")) await shot(await at(`${ids.dev}/board`), "tkt-board");
    if (want("tkt-project")) await shot(await at(`${ids.dev}/settings`), "tkt-project");
    if (want("tkt-plan")) await shot(await at(`${ids.dev}/plan`), "tkt-plan");
    if (want("tkt-report")) await shot(await at(`${ids.dev}/report`), "tkt-report");
    if (want("tkt-roadmap")) await shot(await at("all/roadmap", { w: 1280 }), "tkt-roadmap");
    if (want("tkt-links")) {
      const page = await at(ids.hot, { w: 1360, h: 820 });
      await page.locator("#ticketsRoot article section").filter({ hasText: "保存ボタン: " }).first().evaluate((x) => x.scrollIntoView({ block: "center" }));
      await shot(page, "tkt-links");
    }
    if (want("tkt-bulk")) {
      const page = await at(`${ids.dev}/list`, { w: 1280, h: 800 });
      for (const n of [2, 3, 4]) await page.locator(".ticketRow").nth(n).getByRole("checkbox").click();
      const bar = page.locator("#ticketsRoot [role=toolbar]:has(svg.lucide-chevron-down)").last();
      for (const n of [2, 0]) { // 優先度・状態の、上から 2 つ目
        await bar.locator("button[aria-haspopup]").nth(n).click();
        await page.getByRole("option").nth(1).click();
        await sleep(400);
      }
      await shot(page, "tkt-bulk", { height: 496 });
    }
    if (want("tkt-sla")) {
      const page = await at(`${ids.dev}/settings`, { w: 1280, h: 800 });
      await tab(page, 3);
      await shot(page, "tkt-sla", { height: 672 });
    }
    if (want("tkt-rules")) {
      const page = await at(`${ids.work}/settings`);
      await tab(page, 6);
      await page.locator("#ticketsRoot li", { hasText: "判読が済んだら上長確認へ" }).getByRole("button").first().click();
      await sleep(700);
      await shot(page, "tkt-rules", { of: page.getByRole("dialog") });
    }
  }),
}, {
  shots: ["tkt-level", "tkt-from-text"],
  run: ({ want }) => tickets(["levels"], (m) => {
    const draft = join(m.data, "draft.json");
    writeFileSync(draft, JSON.stringify({ 観測記録ドック: { kind: "不具合", title: "観測記録ドックで E305 が表示され保存できない" } }));
    return ["--ticket-draft", draft];
  }, async (at, ids) => {
    if (want("tkt-level")) {
      const page = await at(ids.marks, { w: 1440, h: 860 });
      await page.locator("#ticketsRoot article section button[aria-haspopup=dialog]", { hasText: "注意" }).first().click();
      await page.getByRole("radio").filter({ hasText: "秘密" }).click();
      await shot(page, "tkt-level", { height: 602 });
    }
    if (want("tkt-from-text")) {
      const page = await at(`${ids.dev}/list`, { w: 1000, h: 1160 });
      await page.locator("#ticketsRoot button:has(svg.lucide-plus)").first().click();
      const box = page.getByRole("dialog");
      await box.locator("button.ml-auto").first().click();
      const text = box.locator("textarea[maxlength='15000']");
      await text.fill(`お疲れ様です。佐藤です。\n昨日の夕方から、観測記録ドックで保存を押すと E305 が出て保存できません。再起動しても同じです。舞鶴の画像で 3 件とも出ました。${ids.until} までに急ぎでお願いします。`);
      await text.press("Control+Enter");
      await page.waitForFunction(() => /E305/.test(document.querySelector("[role=dialog] input[maxlength='200']")?.value ?? ""));
      await sleep(1500);
      const all = await box.boundingBox(), end = await box.locator("button[aria-haspopup]", { hasText: "観測記録" }).first().boundingBox();
      await shot(page, "tkt-from-text", { of: { ...all, height: end.y + end.height + 8 - all.y } });
    }
  }),
}];
