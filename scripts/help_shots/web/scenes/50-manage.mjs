// データ管理（dm-*）。データは seeds/manage.py（dm-relabel は GDAL のある Python が要る）。
import { mockWithPeople, open, pages, quiet, seedWith, shoot, sleep } from "../lib.mjs";

/** seeds/ships.py が描く自動車運搬船の長さ（m。乱数の種は固定で、ほかの船と重ならない）。 */
const CARS = [174, 176, 186, 193];

/** 模擬サーバーと管理者（tanaka）のページを立て、「データ管理」の画面 at を開く。parts: seeds/manage.py に渡す追加のデータ。 */
async function manage(at, parts, size, work) {
  const m = await mockWithPeople(seedWith("manage.py", ...parts)), s = await pages(m, { user: "tanaka" });
  try {
    const page = await open(`${s.url}#data-manage/${at}`, { w: 1280, ...size });
    page.setDefaultTimeout(20_000);
    await page.locator("#manageRoot").waitFor({ timeout: 60_000 });
    await work(page);
  } finally { s.close(); m.close(); }
}
const go = async (page, at) => { await page.evaluate((x) => { location.hash = `#data-manage/${x}`; }, at); await sleep(1200); };
const pane = (page) => page.locator("#manageRoot > section").last();
/** 「理由」の欄。 */
const why = (page) => pane(page).locator('input[maxlength="500"]');
const enabled = (page, id) => page.waitForFunction((x) => { const b = document.querySelector(x); return b && !b.disabled; }, id);
const working = (page) => page.waitForFunction(() => !document.querySelector("#manageRoot [role=progressbar]"), null, { timeout: 60_000 });
const row = (page, name) => page.locator(".manageRow").getByRole("checkbox", { name, exact: true });
async function shot(page, name) {
  await page.evaluate(() => document.activeElement?.blur());
  await sleep(1200);
  await quiet(page);
  await shoot(page, name);
}

/** 2 つをチェックして残す方と理由を入力し、件数が出るまで待つ。 */
async function pair(page, keep, gone, reason) {
  await row(page, gone).click();
  await row(page, keep).click();
  await pane(page).getByRole("radio", { name: keep, exact: true }).click();
  await enabled(page, "#btnMerge");
  await why(page).fill(reason);
}

/** 条件の札: 分類「船舶 › 貨物船」・活動（あれば）・長さ 150 m 以上。 */
async function conditions(page, activity = "") {
  const popup = page.locator("[data-radix-popper-content-wrapper]");
  /** 「＋ 条件」の残りの n 番目（分類・活動・撮像日時・地域・長さ…の並び）を開いて、中を選ぶ。 */
  const add = async (n, choose) => {
    await page.locator("#manageRoot button[aria-haspopup=menu]").first().click();
    await page.getByRole("menuitem").nth(n).click();
    await sleep(500);
    await choose();
    await page.keyboard.press("Escape");
    await sleep(500);
  };
  await add(0, () => popup.getByRole("option").filter({ has: page.getByTitle("船舶 › 貨物船", { exact: true }) }).click());
  if (activity) await add(0, () => popup.getByRole("option").filter({ hasText: activity }).first().click());
  await add(activity ? 2 : 3, async () => { await popup.locator("input[type=number]").first().fill("150"); await sleep(700); });
  await sleep(2500);
}

export const scenes = [{
  shots: ["dm-merge", "dm-words", "dm-members", "dm-changes"],
  run: ({ want }) => manage("merge", [], { h: 680 }, async (page) => {
    await row(page, "船舶 › 貨物").waitFor();
    if (want("dm-merge")) {
      await pair(page, "船舶 › 貨物船", "船舶 › 貨物", "同じ意味の分類が分かれていたため");
      await shot(page, "dm-merge");
    }
    if (want("dm-words")) {
      await page.setViewportSize({ width: 1280, height: 620 });
      await go(page, "activities");
      await pair(page, "入港", "入航", "「入港」にそろえるため");
      await shot(page, "dm-words");
    }
    if (want("dm-members")) {
      await page.setViewportSize({ width: 1280, height: 672 });
      await go(page, "individuals");
      await page.locator("#manageRoot > section").first().getByRole("tab").nth(1).click();
      await page.locator(".manageGroup", { hasText: "ひかり丸" }).click();
      await enabled(page, "#btnMerge");
      await why(page).fill("同じ船が 2 つ登録されていたため");
      await shot(page, "dm-members");
    }
    if (want("dm-changes")) {  // 3 組を統合し、最後の 1 つを元に戻す
      for (const [keep, gone, reason] of [["船舶 › 貨物船", "船舶 › 貨物", "同じ意味の分類が分かれていたため"], ["航空機 › 輸送ヘリコプター", "航空機 › 輸送ヘリ", "表記の違い"], ["船舶 › タンカー", "船舶 › 油槽船", "表記の違い"]]) {
        await go(page, "merge");
        await page.reload();
        await row(page, gone).waitFor({ timeout: 60_000 });
        await pair(page, keep, gone, reason);
        await page.locator("#btnMerge").click();
        await page.locator("#btnMerge").waitFor({ state: "detached", timeout: 60_000 });
        await working(page);
        await sleep(800);
      }
      await page.setViewportSize({ width: 1280, height: 404 });
      await go(page, "changes");
      const lines = page.locator(".manageChanges tbody tr");
      await lines.first().getByRole("button").last().click();
      await page.getByRole("dialog").getByRole("button").nth(1).click();
      await lines.first().locator("button[data-slot=button]").waitFor({ state: "detached", timeout: 30_000 });
      await shot(page, "dm-changes");
    }
  }),
}, {
  shots: ["dm-relabel"],
  run: () => manage("relabel", ["ships"], { h: 826 }, async (page) => {
    await conditions(page);
    await page.locator("#manageRoot select + button, #manageRoot button[aria-pressed]").first().click();  // 並びを逆に（短い順）
    const cards = page.locator(".thingCard");
    await cards.nth(12).waitFor();
    await sleep(6000);
    // 白い自動車運搬船（seeds/ships.py。長さで見分ける）を 6 つ選択する
    const lengths = await cards.allInnerTexts();
    const cars = lengths.flatMap((t, n) => (CARS.includes(Number(/(\d+) m/.exec(t)?.[1])) ? [n] : [])).slice(0, 6);
    for (const n of cars) await cards.nth(n).getByRole("checkbox").click();
    await page.locator("#to-make").click();
    await pane(page).locator('input[maxlength="64"]').fill("自動車運搬船");
    await enabled(page, "#btnRelabel");
    await why(page).fill("自動車運搬船を貨物船から分けたため");
    await shot(page, "dm-relabel");
  }),
}, {
  shots: ["dm-relabel-words"],
  run: () => manage("relabel/activity", ["ships"], { h: 720 }, async (page) => {
    await conditions(page, "停泊");
    const lines = page.locator(".thingRow");
    await lines.nth(6).waitFor();
    await sleep(5000);
    for (const n of [1, 2, 4, 5]) await lines.nth(n).getByRole("checkbox").click();
    await pane(page).locator("button[aria-haspopup=dialog]").first().click();
    await page.getByRole("option", { name: "沖待ち", exact: true }).click();
    await enabled(page, "#btnRelabel");
    await why(page).fill("錨地で待っていた船のため");
    await shot(page, "dm-relabel-words");
  }),
}, {
  shots: ["dm-news"],
  run: () => manage("news", ["news"], { h: 640 }, async (page) => {
    const rows = page.locator(".newsRow"), days = page.locator("[id^=since-]");
    await days.or(rows).first().waitFor({ timeout: 60_000 });
    if (await days.count()) await pane(page).getByRole("button").last().click();
    await rows.filter({ hasText: "入航" }).waitFor();
    await rows.filter({ hasText: /船舶 › 貨物(?!船)/ }).first().getByRole("button").click();
    await sleep(2500);
    await shot(page, "dm-news");
  }),
}, {
  shots: ["dm-check"],
  run: () => manage("check", ["check"], { w: 1140, h: 640 }, async (page) => {
    await pane(page).getByRole("button").first().click();
    const items = page.locator(".checkItem");
    await items.first().waitFor({ timeout: 60_000 });
    await working(page);
    await items.first().click();
    for (const name of ["船舶 > 測量船", "船舶 > 調査船"]) await page.locator(".checkRows").getByRole("checkbox", { name, exact: true }).click();
    await shot(page, "dm-check");
  }),
}, {
  shots: ["dm-deleted"],
  run: () => manage("deleted", ["deleted"], { h: 640 }, async (page) => {
    await page.locator(".deletedRow").first().getByRole("button").click();
    await page.locator(".goneRow").first().waitFor();
    await shot(page, "dm-deleted");
  }),
}];
