// ダッシュボードの共有・公開の申請・コメント・変更履歴・提案・合わせて保存・影響範囲の写真。
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { IMG, OBS, P, USER, dashboard, pages, settled, shoot, sleep } from "../lib.mjs";
import { DAY, TOP, at, board, chartOf, editing, kept, people, post, served } from "../board.mjs";

const TITLE = "港の週のまとめ", ABOUT = "毎週月曜の打ち合わせ用";
const TEAM = (role) => ({ kind: "team", name: "第1班", role });

/** 港の観測記録: 撮る日の前の 32 日。はじめの 12 日は 1 日 8〜12 件、そのあとは 15〜19 件。 */
async function port(m) {
  const adds = [];
  for (let day = 32; day >= 1; day--) {
    const many = (day > 20 ? 8 : 15) + ((day * 7) % 5);
    for (let k = 0; k < many; k++) {
      const n = adds.length, t = at(day, 10 + (k % 5), 30), kind = [..."CCFCCTCFCSFC"][(n * 5) % 12];
      adds.push({ geometry: { x: 139.79 + (((n * 37) % 23) - 11) * 0.004, y: 35.6 + (((n * 17) % 19) - 9) * 0.003 }, attributes: {
        OBS_ID: `00000000-0000-0000-0000-${String(500000 + n).padStart(12, "0")}`, OBJECT_ID: `00000000-0000-0000-0000-${String(600000 + (n % 90)).padStart(12, "0")}`, OBJECT_NAME: `船舶-${(n % 90) + 1}`,
        KIND: { C: "船舶 > 貨物船", F: "船舶 > 漁船", T: "船舶 > タンカー", S: "船舶 > 支援船" }[kind], ACTIVITY: ["停泊", "航行", "停泊", "荷役", "停泊", "航行", "停泊"][(n * 3) % 7], PRESENT: 1, CONFIDENCE: "確実",
        OBSERVER: USER, IMAGE_ID: `OPTX1_${day}`, IMAGE_NAME: "x.tif", IMAGE_TIME: t, CREATED_AT: t + DAY / 4, UPDATED_AT: t + DAY / 4 } });
    }
  }
  // サンプルの観測記録は写さない
  await fetch(`${m.rest}/Observations/FeatureServer/0/deleteFeatures`, { method: "POST", body: new URLSearchParams({ where: "1=1", f: "json" }) });
  await m.edit("Observations/FeatureServer/0", { adds });
}

const count = (by, name, more = "") => `SELECT ${by} AS "${name}", COUNT(*) AS "件数" FROM "観測記録" GROUP BY 1 ORDER BY ${more || "2 DESC"}`;
const activity = (kind) => P("act", "chart", "活動ごとの件数", [6, 5, 6, 3], { data: "観測記録", text: count(`"ACTIVITY"`, "活動"), chart: chartOf(kind, "活動", "件数") });
const WEEK = (last = "bar") => [
  P("n1", "number", "観測記録", [0, 0, 3, 2], { data: "観測記録", text: `SELECT COUNT(*) AS "件数" FROM "観測記録"`, number: { value: "件数", reference: "", unit: "件" } }),
  P("n2", "number", "種類の数", [3, 0, 3, 2], { data: "観測記録", text: `SELECT COUNT(DISTINCT "KIND") AS "数" FROM "観測記録"`, number: { value: "数", reference: "", unit: "種類" } }),
  P("day", "chart", "日ごとの件数", [6, 0, 6, 5], { data: "観測記録", text: count(`substr("IMAGE_TIME", 1, 10)`, "日", "1"), chart: chartOf("line", "日", "件数") }),
  P("kind", "chart", "種類ごとの件数", [0, 2, 6, 6], { data: "観測記録", text: count(`"KIND"`, "種類"), chart: chartOf("bar", "種類", "件数") }),
  activity(last),
];
const WEEKLY = (last) => ({ panels: WEEK(last), data: [OBS], extra: { period: "30d", title: TITLE }, title: TITLE, editing: true });
const show = (page, id) => page.evaluate((x) => window.__analysis.dash.open(x), id).then(() => settled(page)).then(() => sleep(1500));
/** ダッシュボードの画面の、いちばん上の帯（☰）より下。 */
const body = async (page, { w, h }) => { const b = await page.locator("#mainMenu").locator("xpath=ancestor::header").boundingBox(); return { x: 0, y: b.y + b.height, width: w, height: h - b.y - b.height }; };

const scene = (shots, run, options) => ({ shots, run: async ({ want }) => { const m = await served(options); try { await run(m, want); } finally { m.close(); } } });

export const scenes = [
  scene(["ana-36-share", "ana-36-shared-list"], async (m, want) => {
    const { of, close } = await people(m, [USER, "yamada"], 1320, 742);
    try {
      const page = of[USER], ids = {};
      for (const [title, description, role] of [["空港の動き", "", "edit"], ["月次の報告", "月初に更新", "view"], [TITLE, ABOUT, "edit"]]) {
        await dashboard(page, { ...WEEKLY(), extra: { period: "30d", title }, title, description });
        ids[title] = await kept(page);
        await post(page, "share", { id: ids[title], shared: false, members: [TEAM(role), ...(title === TITLE ? [{ kind: "user", name: "sato", role: "edit" }, { kind: "team", name: "第2班", role: "view" }] : [])] });
      }
      if (want("ana-36-share")) {
        await show(page, ids[TITLE]);
        await page.locator("#dashPeople").click();
        await page.waitForSelector("#shareDialog");
        await sleep(800);
        await shoot(page, "ana-36-share");
      }
      if (want("ana-36-shared-list")) {
        const other = of.yamada;
        await other.evaluate(() => { const d = window.__analysis.dash; d.listTab.value = "shared"; return d.refreshList(); });
        await other.waitForFunction(() => document.querySelectorAll(".dashItem").length === 3);
        await sleep(800);
        const list = await other.locator(".dashList").boundingBox(), card = await other.locator(".dashItem").first().boundingBox();
        await shoot(other, "ana-36-shared-list", { of: { x: list.x, y: list.y, width: list.width, height: card.y + card.height + 14 - list.y } });
      }
    } finally { close(); }
  }, { seed: port }),

  scene(["ana-38-publish-review"], async (m) => {
    const size = { w: 1240, h: 810 };
    const { of, close } = await people(m, [USER, "yamada"], size.w, size.h);
    try {
      const page = of[USER], other = of.yamada;
      const sensors = `SELECT "SENSOR_NAME" AS "センサー", COUNT(*) AS "件数" FROM "画像" GROUP BY 1 ORDER BY 2 DESC`;
      await dashboard(page, { title: TITLE, description: ABOUT, editing: true, data: [IMG], extra: { period: "30d", title: TITLE }, panels: [
        P("n1", "number", "画像の件数", [0, 0, 4, 4], { data: "画像", text: `SELECT COUNT(*) AS "枚数" FROM "画像"`, number: { value: "枚数", reference: "", unit: "枚" } }),
        P("c1", "chart", "センサーごとの画像", [4, 0, 8, 4], { data: "画像", text: sensors, chart: chartOf("bar", "センサー", "件数") }),
      ] });
      const id = await kept(page);
      await post(page, "share", { id, shared: true, members: [TEAM("edit")] });
      await post(page, "mode", { id, publishing: "review" });
      // yamada: 題を直し、表を 1 枚足して公開を申請
      const list = `SELECT "IMG_ID" AS "画像", "SENSOR_NAME" AS "センサー", substr("ACQ_TIME", 1, 16) AS "撮像" FROM "画像" ORDER BY "ACQ_TIME" DESC`;
      await editing(other, id, (d, add) => { d.putPanel({ ...d.layout.value.panels.find((p) => p.id === "n1"), title: "画像の枚数" }); d.putPanel(add); }, P("t1", "table", "新しい画像", [0, 4, 12, 5], { data: "画像", text: list }));
      const draft = await kept(other);
      await other.locator("#reviewAsk").click();
      await other.locator("#reviewDialog textarea, [role=dialog] textarea").first().fill("新しい画像の一覧を足しました");
      await other.locator("#reviewGo").click();
      await other.waitForSelector("#reviewUnask");
      await show(page, draft);
      await page.waitForSelector(".reviewPane .reviewChecks li");
      await sleep(1500);
      await shoot(page, "ana-38-publish-review", { of: await body(page, size) });
    } finally { close(); }
  }),

  scene(["ana-34-comments", "ana-34-revisions"], async (m, want) => {
    const { of, close } = await people(m, [USER, "tanaka"], 1160, 800);
    try {
      const page = of[USER];
      await dashboard(page, WEEKLY("pie"));
      const id = await kept(page);
      if (want("ana-34-comments")) {
        const say = async (who, c, when) => {
          const { items } = await post(who, "comment", { dashboard: id, newId: `DC-${String(when).slice(-8)}`, ...c });
          const c1 = items.find((x) => x.body === c.body);
          const { features } = await (await fetch(`${m.rest}/Dashboards/FeatureServer/1/query?where=${encodeURIComponent(`COMMENT_ID='${c1.id}'`)}&outFields=*&f=json`)).json();
          const a = features[0].attributes, oid = Object.keys(a).find((k) => k.toUpperCase() === "OBJECTID");
          await m.edit("Dashboards/FeatureServer/1", { updates: [{ attributes: { [oid]: a[oid], COMMENTED_AT: when } }] });
          return c1.id;
        };
        const day = new Date(at(9, 0) + 9 * 3600_000), date = `${day.getUTCMonth() + 1}/${day.getUTCDate()}`;
        await say(page, { body: "月曜の打ち合わせで使う予定。期間は「今月」で開く" }, at(5, 16, 5));
        const first = await say(page, { panel: "day", panelTitle: "日ごとの件数", body: "途中から件数が急増。荷役の画像を確認してほしい", state: { period: "30d", values: {}, sels: [], words: [] } }, at(3, 10, 12));
        await say(of.tanaka, { panel: "day", panelTitle: "日ごとの件数", parent: first, body: `${date} の画像で 3 隻が同時に接岸。定期便の重なりとみられる` }, at(3, 11, 40));
        await show(page, id);
        await page.locator("#dashComments").click();
        await sleep(1500);
        await shoot(page, "ana-34-comments", { of: { x: 400, y: 150, width: 760, height: 650 } });
        await page.locator("#dashComments").click();
      }
      if (!want("ana-34-revisions")) return;
      await page.setViewportSize({ width: 1320, height: 800 });
      for (const change of [
        (d) => d.putPanel({ ...d.layout.value.panels.find((p) => p.id === "act"), chart: { kind: "bar", x: "活動", ys: ["件数"], color: "" } }),
        (d) => { d.setItemProps({ description: "毎週月曜の打ち合わせ用" }); d.setLayoutProps({ refresh: 5 }); },
        (d) => d.setLayoutProps({ period: "90d" }),
      ]) { await editing(page, id, change); await kept(page); }
      const when = { 1: at(13, 9, 30), 2: at(11, 15, 48), 3: at(10, 13, 5), 4: at(8, 9, 10) };
      const { features } = await (await fetch(`${m.rest}/Dashboards/FeatureServer/2/query?where=1%3D1&outFields=*&f=json`)).json();
      const oid = Object.keys(features[0].attributes).find((k) => k.toUpperCase() === "OBJECTID");
      await m.edit("Dashboards/FeatureServer/2", { updates: features.map(({ attributes: a }) => ({ attributes: { [oid]: a[oid], SAVED_AT: when[a.REVISION] } })) });
      await page.reload();
      await page.waitForFunction(() => window.__analysis?.S.cfg, null, { timeout: 60_000 });
      await page.addStyleTag({ content: "#status{display:none!important}" });
      await show(page, id);
      await page.locator("#dashHistory").click();
      await page.locator(".versionRow[data-revision='2'] button").first().click();
      await sleep(1000);
      await settled(page);
      await sleep(1500);
      await shoot(page, "ana-34-revisions");
    } finally { close(); }
  }, { seed: port }),

  {
    shots: ["ana-36-propose"],
    run: async () => {
      // 生成 AI の決まった答え（部品と欄の名前は画面の言葉）
      const words = "月ごとの観測記録の件数の推移を地名で色分け";
      const dir = mkdtempSync(join(tmpdir(), "mikage-shots-")), file = join(dir, "propose.json");
      writeFileSync(file, JSON.stringify({ [words]: { picks: ["折れ線グラフ", "面グラフ", "棒グラフ"], settings: { 折れ線グラフ: { data: "観測記録", group: "撮像日時", bin: "月ごと", measure: "件数", split: "地名" } } } }));
      const m = await served();
      let s;
      try {
        s = await pages(m, { args: ["--propose", file] });
        const page = await board(s, 1320, 860);
        await page.locator("#dashNew").click();
        await page.locator("#dashAddPanel").click();
        await page.locator("#dashPropose").click();
        await page.locator("#proposeText").fill(words);
        await page.locator("#proposeAsk").click();
        await page.waitForSelector("#proposePut:not([disabled])");
        await page.evaluate(() => document.activeElement?.blur());
        await shoot(page, "ana-36-propose", { of: "[role=dialog]", width: 660 });
      } finally { s?.close(); m.close(); rmSync(dir, { recursive: true, force: true }); }
    },
  },

  scene(["ana-35-merge"], async (m) => {
    const { of, close } = await people(m, [USER, "yamada"], 1320, 900);
    try {
      const hers = of[USER], page = of.yamada;
      await dashboard(hers, { title: TITLE, description: ABOUT, editing: true, data: [OBS], extra: { title: TITLE }, panels: [
        P("kind", "chart", "種類ごとの件数", [0, 0, 6, 5], { data: "観測記録", text: count(TOP, "種類"), chart: chartOf("bar", "種類", "件数") }),
        P("place", "chart", "地名ごとの件数", [6, 0, 6, 5], { data: "観測記録", text: count(`"PLACE_NAME"`, "地名"), chart: chartOf("bar", "地名", "件数") }),
      ] });
      const id = await kept(hers);
      await post(hers, "share", { id, shared: true, members: [TEAM("edit")] });
      await editing(page, id, (d) => {
        d.putPanel({ ...d.layout.value.panels.find((p) => p.id === "kind"), chart: { kind: "bar", x: "種類", ys: ["件数"], color: "", opts: { orient: "h", sort: "value" } } });
        d.setLayoutProps({ refresh: 5 });
      });
      await editing(hers, id, (d, add) => {
        const of = (x) => d.layout.value.panels.find((p) => p.id === x);
        d.putPanel({ ...of("kind"), chart: { kind: "pie", x: "種類", ys: ["件数"], color: "" } });
        d.putPanel({ ...of("place"), title: "港ごとの件数" });
        d.putPanel(add);
      }, P("sure", "chart", "確からしさ", [0, 5, 6, 4], { data: "観測記録", text: count(`"CONFIDENCE"`, "確度"), chart: chartOf("bar", "確度", "件数") }));
      await kept(hers);
      await page.locator("#dashSave").click();
      await page.waitForFunction(() => document.querySelectorAll("#dashMerge .mergePreview canvas, #dashMerge .mergePreview svg").length >= 2, null, { timeout: 30_000 });
      await sleep(2000);
      await page.evaluate(() => document.activeElement?.blur());
      await shoot(page, "ana-35-merge", { of: "[role=dialog]:has(#dashMerge), #dashMerge" });
    } finally { close(); }
  }),

  scene(["ana-36-impact"], async (m) => {
    // 作成者ごとのダッシュボード（テンプレートから。ns は自分だけ）
    const OWN = { tanaka: ["captureRate"], sato: ["shotPlan", "quotaYear ns"], yamada: ["requestFlow", "requestDesk"], [USER]: ["weekly", "adoption", "images"], kato: ["captureRate ns", "adoption ns"] };
    const { of, close } = await people(m, Object.keys(OWN), 1120, 900);
    try {
      await Promise.all(Object.entries(OWN).map(async ([user, list]) => {
        const page = of[user];
        for (const [name, ns] of list.map((x) => x.split(" "))) {
          await page.locator("#dashTemplates").click();
          await page.locator(`[data-template=${name}]`).first().click();
          await page.waitForSelector("#dashSave");
          const made = await page.evaluate(() => { const d = window.__analysis.dash; return { title: d.item.value.title, layout: d.layout.value }; });
          await post(page, "save", { ...made, shared: !ns });
          await page.reload();
          await page.waitForFunction(() => window.__analysis?.S.cfg, null, { timeout: 60_000 });
          await page.waitForSelector("#dashNew");
        }
        if (user !== USER) return;
        const layout = (panels, data) => ({ format: "mikage-dashboard", version: 1, panels, ...(data ? { data } : {}) });
        await post(page, "save", { title: "依頼の履歴を見る", layout: layout([P("p", "table", "履歴の一覧", [0, 0, 12, 8], { text: "SELECT * FROM TBL_REQUEST_HISTORY" })]) });
        await post(page, "save", { title: "古い集計", layout: layout([P("p", "number", "記録の数", [0, 0, 4, 3], { data: "記録", text: "SELECT COUNT(*) AS n FROM 記録" })], [{ name: "記録", lang: "sql", text: "SELECT OBS_ID, OLD_KIND FROM TBL_OBSERVATION", key: "OBS_ID" }]) });
      }));
      const page = of.tanaka;
      await page.addStyleTag({ content: "#status{display:none!important}" });
      await page.evaluate(() => window.__analysis.dash.refreshList());
      await page.locator("#dashImpact").click();
      await page.locator(".impactTarget select").first().selectOption("TBL_REQUEST_HISTORY");
      await page.waitForFunction(() => { const x = document.querySelectorAll(".impactTarget select")[1]; return x && !x.disabled; });
      await page.locator(".impactTarget select").nth(1).selectOption("CAPTURED");
      await page.waitForSelector(".impactTable");
      await page.waitForFunction(() => !document.querySelector(".impactBusy"));
      await sleep(1000);
      await page.evaluate(() => document.activeElement?.blur());
      const box = await page.evaluate(() => { const v = document.querySelector(".impactView"), r = v.getBoundingClientRect(), last = [...v.children].pop().getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: last.bottom - r.y + 14 }; });
      await shoot(page, "ana-36-impact", { of: { ...box, height: Math.min(box.height, 900 - box.y) } });
    } finally { close(); }
  }),
];
