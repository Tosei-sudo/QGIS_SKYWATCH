// ☰ メニュー。
import { mock, open, pages, shoot, sleep } from "../lib.mjs";

export const scenes = [{
  shots: ["ana-00-menu"],
  run: async () => {
    const m = await mock(), s = await pages(m);
    try {
      const page = await open(s.url, { w: 1360, h: 760, view: "viewKnowledge" });
      await page.getByText("コンテナ船と貨物船の見分け方").first().click();
      await sleep(1500);
      await page.locator("#mainMenu").click();
      await shoot(page, "ana-00-menu", { mouse: null, height: 662 });
    } finally { s.close(); m.close(); }
  },
}];
