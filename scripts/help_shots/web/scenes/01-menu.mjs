// ☰ メニュー。
import { mock, open, pages, shoot, sleep } from "../lib.mjs";

export const scenes = [{
  shots: ["ana-00-menu"],
  run: async () => {
    const m = await mock(), s = await pages(m);
    try {
      // 承認待ちの版を 1 つ（☰ メニューの「ナレッジ」の赤い数）
      const { features } = await (await fetch(`${m.rest}/Knowledge/FeatureServer/3/query?where=${encodeURIComponent("KNOWLEDGE_KIND='CLASS_RULE'")}&outFields=*&f=json`)).json();
      const { OBJECTID: _id, ...rule } = features[0].attributes;
      await m.edit("Knowledge/FeatureServer/3", { adds: [{ attributes: { ...rule, REVISION_ID: "KR-SHOT0001", STATE: "WAITING", REVISION: 0, BASE_REVISION: 1, NOTE: "例を 1 つ追加", AUTHOR_USER: "yamada", WRITTEN_AT: Date.now() - 7_200_000 } }] });
      const page = await open(s.url, { w: 1360, h: 760, view: "viewKnowledge" });
      await page.getByText("コンテナ船と貨物船の見分け方").first().click();
      await sleep(1500);
      await page.locator("#mainMenu").click();
      await shoot(page, "ana-00-menu", { mouse: null, height: 662 });
    } finally { s.close(); m.close(); }
  },
}];
