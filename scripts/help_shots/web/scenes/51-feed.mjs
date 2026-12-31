// 新着画像（feed-*）。データは seeds/feed.py（画像の評価と、判読済みの履歴）。
import { mock, open, pages, quiet, seedWith, shoot, sleep } from "../lib.mjs";

const idle = (page) => page.waitForFunction(() => window.__analysis.feed.busy.value === false, null, { timeout: 60_000 });

export const scenes = [{
  shots: ["feed-01-card", "feed-02-history", "feed-03-way"],
  run: async ({ want }) => {
    let image = "";
    const m = await mock({ seed: (x) => { image = seedWith("feed.py")(x).trim(); } }), s = await pages(m);
    try {
      const page = await open(`${s.url}#feed`, { w: 1500, h: 1000 });
      page.setDefaultTimeout(20_000);
      const feed = page.locator("#feedView");
      await feed.locator(".emptyList button").click();
      await feed.locator("article.card").first().waitFor();
      await idle(page);
      if (want("feed-01-card")) {
        await page.setViewportSize({ width: 1470, height: 1000 });
        const card = feed.locator("article.card", { has: page.locator(".id", { hasText: image }) });
        await card.scrollIntoViewIfNeeded();
        await card.locator(".review").first().waitFor();
        await card.locator("li[data-area=NA-000102]").waitFor();
        await sleep(1500);
        await quiet(page);
        await card.evaluate((x) => x.scrollIntoView({ block: "end" }));
        await shoot(page, "feed-01-card", { of: card });
      }
      if (want("feed-02-history")) {
        await feed.locator(".historyButton").click();
        await page.locator(".historyDialog .historyDay").nth(2).waitFor();
        await page.evaluate(() => document.activeElement?.blur());
        await sleep(800);
        await shoot(page, "feed-02-history", { of: page.locator(".historyDialog"), width: 672 });
        await page.keyboard.press("Escape");
        await sleep(500);
      }
      if (want("feed-03-way")) {
        await page.setViewportSize({ width: 1390, height: 1000 });
        await feed.locator(".mapWay select").selectOption("look");
        for (const n of [0, 1]) {
          const box = feed.locator(".feedTop [role=checkbox]").nth(n);
          if ((await box.getAttribute("aria-checked")) !== "true") await box.click();
        }
        await feed.locator("article.undone").first().scrollIntoViewIfNeeded();
        await sleep(1500);
        await quiet(page);
        await shoot(page, "feed-03-way", { of: feed.locator(".feedMain"), height: 145, width: 708 });
      }
    } finally { s.close(); m.close(); }
  },
}];
