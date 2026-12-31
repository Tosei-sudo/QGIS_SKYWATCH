// 統合データ分析のヘルプの写真を撮り直す。
//
//   node scripts/help_shots/web/shots.mjs            すべて
//   node scripts/help_shots/web/shots.mjs ana-29 tkt- 名前の頭が合うものだけ
//   node scripts/help_shots/web/shots.mjs --list     どの場面がどの写真を撮るか
//
// 場面は scenes/*.mjs に 1 つずつ書く:
//   export const scenes = [{ shots: ["ana-29-look-panel", …], run: async ({ want }) => { … } }];
// run の中では lib.mjs の mock・pages・open・dashboard・shoot を使う。want(名前) は、その写真を撮るか。
// 撮った写真は、すべて目で見て確かめる（alt の文と合っているか・読み込み中や英語が写っていないか）。
import { readdirSync } from "node:fs";
import { join } from "node:path";
import { HERE, quit } from "./lib.mjs";

const args = process.argv.slice(2);
const heads = args.filter((a) => !a.startsWith("--"));
const want = (name) => !heads.length || heads.some((h) => name.startsWith(h));
let failed = 0;
for (const f of readdirSync(join(HERE, "scenes")).filter((x) => x.endsWith(".mjs")).sort()) {
  const { scenes } = await import(join(HERE, "scenes", f));
  for (const s of scenes) {
    const names = s.shots.filter(want);
    if (!names.length) continue;
    console.log(`${f}: ${names.join("・")}`);
    if (args.includes("--list")) continue;
    try { await s.run({ want }); } catch (e) { failed++; console.log("  失敗:", e.message); }
  }
}
await quit();
process.exit(failed ? 1 : 0);
