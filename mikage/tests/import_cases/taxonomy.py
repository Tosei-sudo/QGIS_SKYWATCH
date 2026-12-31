"""分類体系の取り込み（core/obs/taxonomy_import.py）: a classification, a table made for it and how it is taken in."""
from __future__ import annotations

from typing import Any

from mikage.core.obs import taxonomy_import as ti
from mikage.core.obs.parts import plan_of
from mikage.core.obs.taxonomy import DEFAULT_SPEC_FIELDS, Member, SpecField, Taxon, kind_of, normalize

from .common import Draw, answer_of, tally

#: The names a level's cells are of (and the same written another way).
TOPS = ("船舶", "航空機", "車両", "建物")
SECOND = ("貨物船", "支援船", "護衛艦", "輸送機", "ＣＨ-47", "C-2", "Type A")
THIRD = ("コンテナ船", "〇〇級", "改良型", "Block 1", "ばら積み船")
OTHERWISE = {"コンテナ船": "ｺﾝﾃﾅ船", "C-2": "ｃ-２", "Type A": "type  a", "Block 1": "BLOCK 1", "ＣＨ-47": "CH-47", "船舶": " 船舶 ",
             "支援船": "支援船", "改良型": "改良型 > A", "〇〇級": "○○級"}
MEMBERS = ("いずも", "かが", "あたご", "DDH-183", "N123")
IDS = tuple(f"c0000000-0000-5000-8000-00000000000{i}" for i in range(8))
PHOTOS = ("https://x/a.jpg", "https://x/b.jpg", "local:p1", "data:image/png;base64,AAA=")
ACTIVITIES = ("停泊、航行", "停止: 停泊、錨泊、移動: 航行", "停泊\n航行", "入港,出港", "停泊")
LEVEL_NAMES = ("大分類、種別、級", "大分類,種別", "分野")
SPECS = {"全長": ("120", "120.5", "1,200", "約 100"), "別名": ("A 号、B 号", "C 号"), "開発国": ("日本", "米国"), "番号": ("183", "184"),
         "拠点": ("横須賀", "呉"), "色": ("灰", "白"), "速力": ("20", "30.5"), "材質": ("鋼", "")}
#: The level columns' names: a table's own, or only numbers.
HEADS = (("大分類", "中分類", "小分類", "細分類"), ("大分類", "種別", "級・型式", "細目"), ("分類1", "分類2", "分類3", "分類4"),
         ("第 1 階層", "第 2 階層", "第 3 階層", "第 4 階層"), ("区分", "名称", "内訳", "備考"))
#: The other columns: the names, and what a cell may hold.
COLUMNS = {
    "既知の個体": ("members", ("いずも", "かが", "いずも、かが", "あたご", "DDH-183", "N123")), "艦名": ("members", MEMBERS),
    "個体名の呼称": ("nameLabel", ("艦名", "機番")), "階層名": ("levels", LEVEL_NAMES), "活動": ("activities", ACTIVITIES),
    "参考写真": ("photos", ("https://x/a.jpg", "https://x/a.jpg https://x/c.jpg", "https://x/d.jpg、https://x/b.jpg", PHOTOS[3])),
    "全長（m）": ("spec:全長", SPECS["全長"]), "別名": ("spec:別名", SPECS["別名"]), "開発国": ("spec:開発国", SPECS["開発国"]),
    "番号": ("memberSpec:番号", SPECS["番号"]), "個体の別名": ("memberAliases", ("AA", "BB、CC")),
    "個体の諸元: 全長（m）": ("memberSpec:全長", SPECS["全長"]), "個体の拠点": ("memberSpec:拠点", SPECS["拠点"]),
    "速力[kt]": ("newSpec", SPECS["速力"]), "材質": ("newSpec", SPECS["材質"]), "個体の色": ("newMemberSpec", SPECS["色"]),
    "分類ID": ("classId", (*IDS, "new-1", "new-2")), "メモ": ("skip", ("x", "y")),
}
#: Ways a script writes what a column is (parse_use).
WORDS = ("階層 1", "level2", "Lv 0", "既知の個体", "諸元: 全長", "spec:全長", "spec：なし", "個体の別名", "memberAliases", "個体の諸元: 番号",
         "memberSpec:なし", "newSpec", "諸元に追加", "class_id", "分類 ID", "使用しない", "", None, "参考写真", "参考写真（URL）", "活動", "階層名",
         "呼称", "個体の諸元に追加（列の名前で）", "なんでも")


def _classification(d: Draw) -> list[Taxon]:
    """A classification as it is now: some classes with ids, individuals, specifications…, some with nothing."""
    out = []
    ids = d.mixed(IDS)
    paths = [[t] for t in d.some(TOPS, 0.7)]
    paths += [[*p, s] for p in list(paths) for s in d.some(SECOND, 0.3)]
    paths += [[*p, s] for p in list(paths) if len(p) == 2 for s in d.some(THIRD, 0.25)]
    for path in paths:
        t = Taxon(path)
        if ids and d.chance(0.5):
            t.id = ids.pop()
        if len(path) == 1 and d.chance(0.5):
            t.levels = ["大分類", "種別", "級"]
        if d.chance(0.2):
            t.name_label = d.one(("艦名", "機番"))
        if d.chance(0.35):
            t.members = d.some(MEMBERS, 0.5) or None
            for name in t.members or []:
                if d.chance(0.5):
                    plan = plan_of({"parts": [{"name": "扉", "states": ["開", "閉"]}]}) if d.chance(0.2) else None
                    fields = [SpecField("色", "text")] if d.chance(0.2) else None
                    t.member_info = {**(t.member_info or {}), name: Member(
                        name, {k: SPECS[k][0] for k in d.some(("別名", "番号", "全長", "色"), 0.4)} or None,
                        id=f"m-{name}" if d.chance(0.5) else None, note=d.maybe(0.2, ("覚え",), None), fields=fields, plan=plan)}
        if d.chance(0.4):
            t.specs = {k: d.one(SPECS[k][:2]) for k in d.some(("全長", "別名", "開発国", "速力"), 0.5)} or None
        if d.chance(0.25):
            t.photos = d.some(PHOTOS, 0.5) or None
        if d.chance(0.25):
            t.activities = d.one((["停泊", "航行"], ["停止: 停泊", "錨泊", "移動: 航行"], ["入港"]))
        if d.chance(0.15):
            t.fields = [d.one((SpecField("速力", "number", "kt"), SpecField("全長", off=True), SpecField("材質")))]
        out.append(t)
    return normalize(out)


def _cell(d: Draw, name: str) -> str:
    return OTHERWISE.get(name, name) if d.chance(0.15) else name


def _table(d: Draw) -> tuple[list[str], list[str], int]:
    """The columns, what each is as a script says it, and how many are levels."""
    depth = d.number(1, 4)
    head = list(d.one(HEADS))[:depth]
    others = d.mixed(d.some(COLUMNS, d.one((0.15, 0.3, 0.6))))
    if "艦名" in others and "既知の個体" in others:
        others.remove(d.one(("艦名", "既知の個体")))
    if any(c.startswith("個体の") for c in others) and not {"艦名", "既知の個体"} & {*others} and d.chance(0.9):
        others.append("既知の個体")
    columns = [*head, *others]
    return columns, [*(f"階層 {i + 1}" for i in range(depth)), *(COLUMNS[c][0] for c in others)], depth


def _rows(d: Draw, taxa: list[Taxon], columns: list[str], depth: int) -> list[ti.TableRow]:
    """The table's rows: classes there and new ones, blanks on the left, below and between, the same class again."""
    rows = []
    paths = [t.path for t in taxa]
    path: list[str] = []
    for number in range(2, 2 + d.number(1, 16)):
        if not path or not d.chance(0.35):
            path = list(d.one(paths)) if paths and d.chance(0.5) else [d.one(TOPS), *d.maybe(0.8, ([d.one(SECOND)], [d.one(SECOND), d.one(THIRD)]), [])]
            if depth == 4 and len(path) == 3 and d.chance(0.4):
                path.append("改")
        cells: list[Any] = [_cell(d, n) for n in path[:depth]] + [""] * (depth - len(path))
        same = d.chance(0.35)
        for i in range(depth):
            if same and i < len(path) - 1 or d.chance(0.05):
                cells[i] = d.one(("", None, " "))
        values: dict[str, Any] = dict(zip(columns, cells))
        for c in columns[depth:]:
            share = 0.5 if c != "分類ID" else 0.7
            own = next((t.id for t in taxa if t.path == path and t.id), None)
            values[c] = own if c == "分類ID" and own and d.chance(0.5) else d.maybe(share, COLUMNS[c][1], d.one(("", None)))
            if c == "全長（m）" and d.chance(0.2):
                values[c] = d.one((120.0, 98.5, 7, float("nan")))
            if c == "既知の個体" and d.chance(0.02):
                values[c] = "、".join(f"艦{n:04d}" for n in range(1700))
            if c in ("材質", "個体の色") and d.chance(0.02):
                values[c] = "長" * 16500
        if d.chance(0.01):
            values[columns[0]] = "長" * 1001
        if d.chance(0.04):
            values = {c: "" for c in columns}
        rows.append(ti.TableRow(number, values))
    return rows


def _uses(d: Draw, columns: list[str], said: list[str], guessed: list[ti.Use], fields: list[SpecField]) -> list[ti.Use]:
    """What the columns are: as said, as guessed, or one of them changed by hand."""
    if d.chance(0.3):
        return guessed
    uses = [ti.parse_use(s, fields) if not s.startswith(("spec:", "memberSpec:")) or s.split(":")[1] in {f.name for f in fields}
            else ti.Use(ti.NEW_SPEC) for s in said]
    if d.chance(0.12):
        uses[d.number(0, len(uses) - 1)] = d.one(ti.use_choices(len(columns), fields))
    return uses


def case(seed: int) -> dict[str, Any]:
    d = Draw("taxonomy", seed)
    taxa = _classification(d)
    fields = d.one((DEFAULT_SPEC_FIELDS, DEFAULT_SPEC_FIELDS, [SpecField("全長", "number", "m"), SpecField("番号", use="member")], []))
    columns, said, depth = _table(d)
    rows = _rows(d, taxa, columns, depth)
    guessed = ti.guess_uses(columns, taxa, fields)
    uses = _uses(d, columns, said, guessed, fields)
    request = ti.ImportRequest(columns, rows, uses, d.one((ti.ADD, ti.REPLACE)), d.chance(0.85), d.chance(0.8))
    used = d.some([kind_of(t.path) for t in taxa], 0.1) + d.maybe(0.2, ([""], ["船舶 > なし"]), [])
    word = d.one(WORDS)

    def work() -> dict[str, Any]:
        out: dict[str, Any] = {"guessed": [u.label for u in guessed], "uses": [u.label for u in uses], "problem": ti.check_uses(uses)}
        try:
            out["word"] = ti.parse_use(word, fields)
        except ValueError as error:
            out["word"] = str(error)
        try:
            plan = ti.plan_request(request, taxa, fields, used)
        except ValueError as error:
            return {**out, "refused": str(error)}
        out["rows"] = [(r.number, r.path, r.error, {f"{u.kind}:{u.arg or ''}": v for u, v in r.values.items()})
                       for r in ti.read_rows(rows, columns, uses, request.fill_down)]
        plan.records_moved = len(plan.kind_moves)
        out.update(plan=plan, texts=[c.text() for c in plan.classes], summary=plan.summary(), counts=plan.counts(), changed=plan.changed,
                   moves=plan.moves(), moved=[plan.moved_kind(kind_of(t.path)) for t in taxa], signature=plan.signature(),
                   tops=plan.removed_tops(), table=ti.taxonomy_table(plan.taxa, plan.spec_fields or fields))
        return out

    return answer_of(work, (taxa, fields, request, used))


def summary(answer: dict[str, Any]) -> str:
    """What the case comes to, in a few words (beside its mark)."""
    if "plan" not in answer:
        return "refused"
    return tally([c["status"] for c in answer["plan"]["classes"]] + ["error"] * len(answer["plan"]["errors"]))
