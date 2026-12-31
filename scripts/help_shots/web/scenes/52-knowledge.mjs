// ナレッジの画面（kn-page-*）。GDAL・QGIS のある Python が要る（船の画像を描いて、観測記録の位置で切り抜く）。
import { join } from "node:path";
import { mockWithPeople, open, pages, python, quiet, REPO, seedWith, shoot, sleep } from "../lib.mjs";

const icon = (at, name) => at.locator(`button:has(svg.lucide-${name})`).first();
async function shot(page, name, options = {}) {
  await sleep(500);
  if (!(await page.getByRole("dialog").count())) await quiet(page);
  await shoot(page, name, options);
}
async function article(url, id = "") {
  const page = await open(`${url}#knowledge${id && `/${id}`}`, { w: 1280, h: 800 });
  page.setDefaultTimeout(20_000);
  await page.locator("#knowledgeRoot").waitFor();
  if (id) await page.locator("#knowledgeRoot article h1").waitFor();
  return page;
}
/** 編集を始めて、本文の欄と「変更のひとこと」の欄を返す。 */
async function edit(page) {
  await icon(page.locator("#knowledgeRoot article"), "pencil").click();
  const body = page.locator("#knowledgeRoot [role=textbox][aria-multiline=true]");
  await body.waitFor();
  return { body, note: page.locator("#knowledgeRoot aside input[maxlength='400']") };
}
/** 編集画面の右上の「公開」（承認が要る記事では「承認を依頼」）。 */
const publish = (page) => page.locator("#knowledgeRoot header button").last().click();

export const scenes = [{
  shots: ["kn-page-records", "kn-page-write", "kn-page-read", "kn-page-approve"],
  run: async ({ want }) => {
    const m = await mockWithPeople((x) => { python(join(REPO, "scripts", "help_shots", "scenes.py"), x.data); seedWith("knowledge.py")(x); });
    const writer = await pages(m, { user: "sato", args: ["--roles", "OBSERVER"] }), manager = await pages(m, { user: "tanaka" });
    try {
      const page = await article(writer.url, "KN-SAMPLE01");
      const { body, note } = await edit(page);
      await body.locator("p, li").last().click();
      await page.keyboard.press("Control+End");
      await page.keyboard.type("実例");
      await page.locator("#knowledgeRoot [role=toolbar] button[aria-haspopup=menu]").first().click();
      await page.getByRole("menuitem").nth(1).click();
      await page.keyboard.press("End");
      await page.keyboard.press("Enter");
      await icon(page.locator("#knowledgeRoot [role=toolbar]"), "satellite").click();
      const box = page.getByRole("dialog");
      await box.locator("button[aria-haspopup]").first().click();
      await page.locator("[data-radix-popper-content-wrapper] input").fill("貨物船");
      await page.getByRole("option").filter({ hasText: /^船舶 › 貨物船$/ }).first().click();
      const cards = box.locator("button[aria-pressed]");
      await cards.locator("img").nth(9).waitFor({ timeout: 60_000 });
      const optical = cards.filter({ hasText: "OPT" });
      await optical.nth(0).click();
      await optical.nth(1).click();
      if (want("kn-page-records")) await shot(page, "kn-page-records", { of: box });
      await box.locator("button").filter({ hasText: /\d/ }).last().click(); // 2 枚を追加
      const captions = body.locator("input");
      await captions.nth(1).waitFor();
      await captions.nth(0).fill("コンテナ船: 荷が格子に並ぶ");
      await captions.nth(1).fill("貨物船: 船橋が船尾");
      await note.fill("実例を 2 枚追加");
      await sleep(3000); // 下書きの保存
      if (want("kn-page-write")) {
        await captions.nth(1).scrollIntoViewIfNeeded();
        await page.evaluate(() => document.activeElement?.blur());
        await shot(page, "kn-page-write");
      }
      await publish(page);
      await page.locator("#knowledgeRoot article figure img, #knowledgeRoot article button img").nth(1).waitFor();
      if (want("kn-page-read")) {
        await page.setViewportSize({ width: 1280, height: 1080 });
        await sleep(2500);
        await shot(page, "kn-page-read");
        await page.setViewportSize({ width: 1280, height: 800 });
      }
      if (want("kn-page-approve")) {
        // ルールの変更は承認待ちになる
        await page.evaluate(() => { location.hash = "#knowledge/KN-SAMPLE04"; });
        await page.locator("#knowledgeRoot article").getByText("KN-SAMPLE04").waitFor();
        const rule = await edit(page);
        await rule.body.getByText("活動で表す").click();
        await page.keyboard.press("End");
        await page.keyboard.press("Enter");
        await page.keyboard.type("級を足すのは、写真 2 枚と諸元がそろってから");
        await rule.note.fill("級を足す条件を追加");
        await sleep(2500);
        await publish(page);
        await page.locator("#knowledgeRoot article .knowledgeBand").waitFor();
        const boss = await article(manager.url);
        await boss.locator("#knowledgeRoot nav > button").nth(6).click(); // 種類 5 つ・自分の下書きの次（承認待ち）
        await boss.locator(".knowledgeRow").first().click();
        await boss.locator("#knowledgeRoot .knowledgeDiff").waitFor();
        await boss.setViewportSize({ width: 1280, height: 559 });
        await shot(boss, "kn-page-approve");
      }
    } finally { writer.close(); manager.close(); m.close(); }
  },
}];
