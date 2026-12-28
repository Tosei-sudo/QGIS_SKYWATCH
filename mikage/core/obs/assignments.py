"""
分担 (work assignments): who is looking over which image, so that no image
is worked twice. Each person takes (取得) the images they will look over
themselves; an image someone else holds is not taken again.

The assignments change every shift, so they are data kept in an Esri table
(one row per image taken); the settings file (`assignments`) only says
where it is and its attribute names. Who someone is comes from
editTracking's user name (core/edit_stamp.py, the environment variable
USERNAME by default), as the records' 記録者.

Taking checks twice, as the stores' conflict checks (#72–#74): before
adding, whether a row of the image is held by someone else; after adding,
whether someone else added one at the same moment — the first row (by its
object id) keeps the image and the later one is deleted again.

By default (`mode: "shared"`, 協業) the image is not held by one person: anyone
may take it beside the others (e.g. one organisation per 大分類), so
taking never fails for someone else's row; each person still has their
own row (状態, メモ), and who works which 大分類 is read from the
records they made (roots_by_person()).

Progress is the holder's own 状態 (作業中・完了・保留) and, read from the
observation records, how many records were made in the image since it was
taken.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields as dataclass_fields, replace
from typing import Any, Iterable, Optional, Sequence

from ..esri import ConflictError, EsriClient, EsriError, fit_value, quote
from .. import sql
from ..util import is_number, js_string, ms_of
from ..sources import EsriSource, esri_source_of
from .model import Observation
from .self_check import CheckSettings, check_settings_of

#: The states of an assignment; 完了 is done (the image no longer held: anyone may take it again, e.g. a second look).
STATUSES = ("作業中", "保留", "完了")
DONE = "完了"
#: The table's attributes by role.
DEFAULT_ASSIGNMENT_FIELDS = {
    "imageId": "IMAGE_ID", "imageName": "IMAGE_NAME", "imageTime": "IMAGE_TIME", "assignee": "ASSIGNEE", "status": "STATUS",
    "note": "NOTE", "takenAt": "TAKEN_AT", "doneAt": "DONE_AT",
}


@dataclass
class Assignment:
    """One row of the assignment table: an image someone took."""
    image_id: str
    assignee: str
    image_name: str = ""
    image_time: Optional[int] = None
    status: str = STATUSES[0]
    note: str = ""
    taken_at: Optional[int] = None
    done_at: Optional[int] = None
    oid: Optional[int] = None

    @property
    def done(self) -> bool:
        return self.status == DONE

    @property
    def label(self) -> str:
        return self.image_name or self.image_id


class TakenError(EsriError):
    """The image is held by someone else."""

    code = "E303"

    def __init__(self, holder: Assignment):
        super().__init__(f"{holder.label} は {holder.assignee or '（名前なし）'} さんが担当中（{holder.status}）")
        self.holder = holder


#: `assignments.staleHours`'s default (tsudo 2026-12-05: QGIS closed half way, a 担当 left 作業中).
STALE_HOURS = 12.0


@dataclass
class AssignmentSource(EsriSource):
    """`assignments`: the table, and whether starting 「クリック記録」 takes the image."""
    #: `claimOnRecord`: starting 「クリック記録」 on an image takes it (refused when someone else holds it).
    claim_on_record: bool = True
    #: `mode: "shared"` (協業): several people may take the same image (nobody is refused for someone else's row).
    shared: bool = True
    #: `staleHours`: a 作業中 row with no new record of its holder for this long is shown as 「止まっている」 (0: never).
    stale_hours: float = STALE_HOURS
    #: `checks`: the 点検 before 完了 (core/obs/self_check.py): which checks, how near is 「重なる」.
    checks: CheckSettings = field(default_factory=CheckSettings)


#: `assignments.mode`: several people together (協業, the default), or one person per image.
MODES = ("shared", "exclusive")


def assignment_source_of(value: Any, problems: list[str]) -> Optional[AssignmentSource]:
    """`assignments`: the URL of an editable table, or { url, fields, where, token, claimOnRecord, mode, staleHours, checks }."""
    source = esri_source_of(value, "assignments", DEFAULT_ASSIGNMENT_FIELDS, problems, editable=True)
    if source is None:
        return None
    claim = value.get("claimOnRecord", True) if isinstance(value, dict) else True
    if not isinstance(claim, bool):
        problems.append("assignments.claimOnRecord は true か false で指定")
        claim = True
    mode = value.get("mode", MODES[0]) if isinstance(value, dict) else MODES[0]
    if mode not in MODES:
        problems.append("assignments.mode は \"shared\"（協業: 何人でも）か \"exclusive\"（画像ごとに 1 人）で指定")
        mode = MODES[0]
    stale = value.get("staleHours", STALE_HOURS) if isinstance(value, dict) else STALE_HOURS
    if isinstance(stale, bool) or not isinstance(stale, (int, float)) or stale < 0:
        problems.append("assignments.staleHours は 0 以上の数（時間、0 で目立たせない）で指定")
        stale = STALE_HOURS
    checks = check_settings_of(value.get("checks") if isinstance(value, dict) else None, problems)
    return AssignmentSource(**{f.name: getattr(source, f.name) for f in dataclass_fields(EsriSource)}, claim_on_record=claim,
                            shared=mode == "shared", stale_hours=float(stale), checks=checks)


def is_shared(source: Any) -> bool:
    """Whether the assignments are 協業 (`mode: "shared"`)."""
    return bool(getattr(source, "shared", True))


def same_person(a: str, b: str) -> bool:
    """Whether two user names are the same person (case and spaces aside, as Windows' USERNAME)."""
    return bool(a.strip()) and a.strip().casefold() == b.strip().casefold()


# ---- reading and writing ---------------------------------------------------------


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def assignment_of(a: dict[str, Any], f: dict[str, str], oid: str) -> Assignment:
    status = _text(a.get(f["status"]))
    return Assignment(
        image_id=_text(a.get(f["imageId"])), assignee=_text(a.get(f["assignee"])), image_name=_text(a.get(f["imageName"])),
        image_time=ms_of(a.get(f["imageTime"])), status=status if status in STATUSES else (status or STATUSES[0]),
        note=_text(a.get(f["note"])), taken_at=ms_of(a.get(f["takenAt"])), done_at=ms_of(a.get(f["doneAt"])),
        oid=int(a[oid]) if is_number(a.get(oid)) else None,
    )


def attributes_of(x: Assignment, f: dict[str, str]) -> dict[str, Any]:
    return {
        f["imageId"]: x.image_id, f["imageName"]: x.image_name, f["imageTime"]: x.image_time, f["assignee"]: x.assignee,
        f["status"]: x.status, f["note"]: x.note, f["takenAt"]: x.taken_at, f["doneAt"]: x.done_at,
    }


def _types(client: EsriClient, source: EsriSource, token: Optional[str]) -> dict[str, str]:
    types = client.layer(source.url, token, refresh=True).field_types
    for role in ("imageId", "assignee"):
        if source.fields[role] not in types:
            raise EsriError(f"分担の表に必要な項目なし（管理者に連絡: {source.fields[role]}）", code="E704")
    return types


def _where(source: EsriSource, extra: str) -> str:
    return " AND ".join(f"({c})" for c in (source.where, extra) if c) or "1=1"


def load_assignments(client: EsriClient, source: EsriSource, token: Optional[str] = None, where: str = "",
                     done_since: Optional[float] = None) -> list[Assignment]:
    """
    The assignments (held first, then the newest taken). `done_since`: of
    the 完了 rows (which only grow), only those done since then (when the
    table has the state and done-time attributes).
    """
    types = _types(client, source, token)
    oid = client.layer(source.url, token).object_id_field
    f = source.fields
    if done_since is not None and f["status"] in types and f["doneAt"] in types:
        # UTC literal: the client shifts it for services keeping local times.
        recent = (f"{f['status']} IS NULL OR {f['status']} <> {quote(DONE)} OR {f['doneAt']} IS NULL"
                  f" OR {f['doneAt']} >= {sql.timestamp(done_since)}")
        where = " AND ".join(f"({c})" for c in (where, recent) if c)
    rows = client.query_all(source.url, _where(source, where), token, geometry=False, limit=100_000)
    out = [assignment_of(r.get("attributes") or {}, source.fields, oid) for r in rows]
    return sorted(out, key=lambda x: (x.done, -(x.taken_at or 0), -(x.oid or 0)))


def holders(client: EsriClient, source: EsriSource, image_id: str, token: Optional[str] = None) -> list[Assignment]:
    """The rows holding an image (not 完了), first taken first."""
    f = source.fields
    rows = load_assignments(client, source, token, f"{f['imageId']} = {quote(image_id)}")
    return sorted((x for x in rows if not x.done), key=lambda x: x.oid if x.oid is not None else 0)


def holders_of(items: Iterable[Assignment], image_id: str) -> list[Assignment]:
    """Who holds an image, of rows already read (not 完了), first taken first."""
    return sorted((x for x in items if x.image_id == image_id and not x.done), key=lambda x: x.oid if x.oid is not None else 0)


def holder_of(items: Iterable[Assignment], image_id: str) -> Optional[Assignment]:
    """Who holds an image, of rows already read (the first taken)."""
    held = holders_of(items, image_id)
    return held[0] if held else None


def own_row(items: Iterable[Assignment], image_id: str, user: str) -> Optional[Assignment]:
    """`user`'s row holding an image, of rows already read."""
    return next((x for x in holders_of(items, image_id) if same_person(x.assignee, user)), None)


def open_elsewhere(items: Iterable[Assignment], user: str, image_id: str = "") -> list[Assignment]:
    """
    `user`'s 担当 not 完了 (作業中 or 保留) on images other than `image_id`, of
    rows already read, the oldest first: what has to be closed before
    recording on another image (tsudo 2026-12-05: 完了・渡す・手放す, 保留 is
    still open).
    """
    rows = [x for x in items if not x.done and same_person(x.assignee, user) and x.image_id != image_id]
    seen: set[str] = set()
    out = []
    for x in sorted(rows, key=lambda x: (x.taken_at or 0, x.oid or 0)):
        if x.image_id not in seen:
            seen.add(x.image_id)
            out.append(x)
    return out


def is_stale(x: Assignment, last_record: Optional[int], now: int, hours: float) -> bool:
    """
    A 担当 not moving: 作業中 or 保留, and neither taken nor recorded on by its
    holder for `hours` (the last record's time, None when none): QGIS closed
    half way, or forgotten (tsudo 2026-12-05). 0 hours: never.
    """
    if x.done or hours <= 0:
        return False
    since = max(x.taken_at or 0, last_record or 0)
    return bool(since) and now - since > hours * 3_600_000


def take(client: EsriClient, source: EsriSource, image_id: str, user: str, now: int, image_name: str = "",
         image_time: Optional[int] = None, note: str = "", token: Optional[str] = None) -> Assignment:
    """
    Takes an image for `user`: a TakenError when someone else holds it (also
    when they took it at the same moment); the row held when `user` holds it
    already. 協業 (`mode: "shared"`): others' rows do not stop it; `user`
    gets a row of their own beside them.
    """
    shared = is_shared(source)
    for x in holders(client, source, image_id, token):
        if same_person(x.assignee, user):
            return x
        if not shared:
            raise TakenError(x)
    types = _types(client, source, token)
    mine = Assignment(image_id=image_id, assignee=user, image_name=image_name, image_time=image_time, note=note, taken_at=now)
    values = {k: fit_value(v, types[k]) for k, v in attributes_of(mine, source.fields).items() if k in types}
    r = (client.apply_edits(source.url, adds=[{"attributes": values}], token=token).add_results or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail="担当の開始: " + ((r.get("error") or {}).get("description") or ""))
    mine = replace(mine, oid=int(r["objectId"]) if is_number(r.get("objectId")) else None)
    rows = holders(client, source, image_id, token)
    # Taken twice at the same moment (two PCs of the same person), or the add sent again by Qt with its answer lost
    # (core/added_rows.py): the person's first row is kept.
    own = [x for x in rows if same_person(x.assignee, user)]
    twice = [x.oid for x in own[1:] if x.oid is not None]
    if twice and mine.oid is not None:
        client.delete_features(source.url, twice, token)
        rows = [x for x in rows if x.oid not in twice]
        mine = own[0]
    if shared:
        return mine
    # Someone else may have taken it between the check and the add: the first row keeps it.
    first = rows[0] if rows else mine
    if first.oid != mine.oid and not same_person(first.assignee, user):
        if mine.oid is not None:
            client.delete_features(source.url, [mine.oid], token)
        raise TakenError(first)
    return mine


def update(client: EsriClient, source: EsriSource, x: Assignment, before: Assignment, token: Optional[str] = None) -> Assignment:
    """
    Writes what changed since `before` (the row as read), so the holder's
    state and someone's note do not undo each other. Handing an image to
    someone else (a new assignee) fails when the row is no longer theirs
    to hand: it was handed or finished meanwhile.
    """
    types = _types(client, source, token)
    f = source.fields
    old, new = attributes_of(before, f), attributes_of(x, f)
    values = {k: fit_value(v, types[k]) for k, v in new.items() if old.get(k) != v and k in types}
    if not values or x.oid is None:
        return x
    if f["assignee"] in values:
        now = [r for r in load_assignments(client, source, token, f"{client.layer(source.url, token).object_id_field} = {int(x.oid)}")]
        if not now or not same_person(now[0].assignee, before.assignee) or now[0].done != before.done:
            raise ConflictError(f"{x.label} の分担はほかの人が先に変更。「最新を取得」を押して確認")
    oid = client.layer(source.url, token).object_id_field
    r = (client.apply_edits(source.url, updates=[{"attributes": {**values, oid: x.oid}}], token=token).update_results or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail="分担の保存: " + ((r.get("error") or {}).get("description") or ""))
    return x


def release(client: EsriClient, source: EsriSource, x: Assignment, token: Optional[str] = None) -> None:
    """Gives an image back (its row deleted): anyone may take it."""
    if x.oid is None:
        return
    results = client.delete_features(source.url, [x.oid], token)
    if not results or not all(r.get("success") for r in results):
        raise EsriError(code="E305", detail="分担の解除: " + (((results or [{}])[0].get("error") or {}).get("description") or ""))


def with_status(x: Assignment, status: str, now: int) -> Assignment:
    """The assignment in a new state (完了 notes when; leaving 完了 forgets it)."""
    return replace(x, status=status, done_at=(x.done_at or now) if status == DONE else None)


# ---- progress ----------------------------------------------------------------


@dataclass
class Progress:
    """What the records say of an assignment."""
    #: Living records of the image made since it was taken.
    records: int = 0
    #: Of those, by the holder.
    by_assignee: int = 0
    #: The last one's time (ms).
    last: Optional[int] = None
    #: The holder's records by 大分類 (who works what, in 協業).
    roots: dict[str, int] = field(default_factory=dict)


def progress_of(x: Assignment, records: Iterable[Observation]) -> Progress:
    p = Progress()
    for o in records:
        if o.deleted_at is not None or o.image_id != x.image_id or (x.taken_at is not None and o.created_at < x.taken_at):
            continue
        p.records += 1
        if same_person(o.recorded_by, x.assignee):
            p.by_assignee += 1
            root = root_of(o.kind) or "分類なし"
            p.roots[root] = p.roots.get(root, 0) + 1
        p.last = max(p.last or 0, o.created_at)
    return p


def root_of(kind: str) -> str:
    """The 大分類 of a kind (`船舶 > 貨物船` → `船舶`)."""
    from .taxonomy import path_of

    path = path_of(kind or "")
    return path[0] if path else ""


def roots_by_person(records: Iterable[Observation], image_id: str, since: Optional[int] = None) -> dict[str, dict[str, int]]:
    """
    Of an image's living records (made since `since`, ms), how many each
    person made of each 大分類: {記録者 (as written): {大分類: 件数}}, both in
    the order first met. Who works which 大分類 in 協業.
    """
    out: dict[str, dict[str, int]] = {}
    for o in sorted(records, key=lambda o: o.created_at or 0):
        if o.deleted_at is not None or o.image_id != image_id or (since is not None and (o.created_at or 0) < since):
            continue
        who = next((k for k in out if same_person(k, o.recorded_by)), o.recorded_by or "")
        root = root_of(o.kind) or "分類なし"
        counts = out.setdefault(who, {})
        counts[root] = counts.get(root, 0) + 1
    return out


def roots_text(counts: Optional[dict[str, int]]) -> str:
    """`船舶 3・航空機 1`; "" with none."""
    return "・".join(f"{k} {n}" for k, n in (counts or {}).items())


def progress_text(p: Progress) -> str:
    """`記録 5 件・うち担当者 3 件`."""
    if not p.records:
        return "記録なし"
    roots = f"（{roots_text(p.roots)}）" if p.roots else ""
    if p.by_assignee == p.records:
        return f"記録 {p.records} 件{roots}"
    return f"記録 {p.records} 件・うち担当者 {p.by_assignee} 件{roots}"


def assignees(items: Sequence[Assignment]) -> list[str]:
    """The people assigned, in the order first met."""
    return list(dict.fromkeys(x.assignee for x in items if x.assignee))


# ---- 画像カタログの「分担」列 ------------------------------------------------------------------------

#: An image nobody has taken yet (no row in the table).
UNWORKED = "未着手"


def assignments_of_images(client: EsriClient, source: EsriSource, image_ids: Iterable[str], token: Optional[str] = None,
                          chunk: int = 200) -> dict[str, list[Assignment]]:
    """The rows of each image (by id; images without a row left out), asked in chunks of `chunk` ids."""
    f = source.fields
    ids = list(dict.fromkeys(i for i in image_ids if i))
    out: dict[str, list[Assignment]] = {}
    for i in range(0, len(ids), chunk):
        part = ids[i:i + chunk]
        where = f"{f['imageId']} IN ({', '.join(quote(x) for x in part)})"
        for x in load_assignments(client, source, token, where):
            out.setdefault(x.image_id, []).append(x)
    return out


def work_state(rows: Sequence[Assignment]) -> tuple[str, str]:
    """
    An image's state for the catalog's list, of its rows: (UNWORKED, '')
    with none, (作業中 or 保留, who) while held — 作業中 when anyone of
    those holding it (協業: several) is at work, everyone named — else
    (完了, who finished last).
    """
    held = holders_of(rows, rows[0].image_id) if rows else []
    if held:
        working = [x for x in held if (x.status or STATUSES[0]) == STATUSES[0]]
        return (STATUSES[0] if working else held[0].status or STATUSES[0]), "・".join(assignees(held))
    if not rows:
        return UNWORKED, ""
    last = max(rows, key=lambda x: (x.done_at or 0, x.oid or 0))
    return DONE, last.assignee


def work_text(state: tuple[str, str]) -> str:
    """`未着手`, `作業中（鈴木）`, `完了（鈴木）`."""
    status, who = state
    return f"{status}（{who}）" if who else status
