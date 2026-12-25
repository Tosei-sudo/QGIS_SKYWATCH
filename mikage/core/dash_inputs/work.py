"""
入力「判読済み・分担」: of the images chosen on the dashboard, the person's
判読済み (core/image_done.py, TBL_IMAGE_DONE: as 新着画像's cards mark them) and
分担 (core/obs/assignments.py, TBL_ASSIGNMENT: who holds each image). Marked
and taken back; an image taken (担当にする), put aside (保留) or given back
(解除) as 観測記録's 分担 line does. 完了 stays in QGIS (its 点検 of the
records first, 観測記録's 「完了」).
"""
from __future__ import annotations

from typing import Any

from ..image_done import Done, done_of, mark, unmark
from ..obs.api import AssignmentRepository, TakenError, holders_of, is_shared, own_row, same_person, with_status
from .common import Ask, InputError, field_of, image_of, text, whole, wrote

LABEL = "判読済み・分担"
#: The roles that take images (観測記録's 分担).
FEATURE = "observations.record"
#: Only of the images the page sends (a dashboard with a 表示の上限 sends those within it; common.image_of).
CAPPED = True
#: Images asked at a time.
MOST = 200
WORKING, ON_HOLD = "作業中", "保留"


def _sources(ask: Ask) -> tuple[Any, Any]:
    c = ask.config()
    done, assign = getattr(c, "image_done", None), getattr(c, "assignments", None)
    if done is None and assign is None:
        raise InputError("判読済みの表（imageDone）も分担の表（assignments）も未設定（管理者に連絡）［E703］")
    return done, assign


def state(ask: Ask) -> dict[str, Any]:
    done, assign = _sources(ask)
    return {"done": done is not None, "assignments": assign is not None, "shared": assign is not None and is_shared(assign),
            "canTake": assign is not None and ask.env.allows(FEATURE)}


def _items(body: Any) -> list[dict[str, Any]]:
    """The images sent ({id, catalog?, sensor?, time?} each; ids alone too), each id once."""
    given = field_of(body, "images")
    if not isinstance(given, list):
        raise InputError("画像の一覧なし")
    out: dict[str, dict[str, Any]] = {}
    for item in given[:MOST]:
        item = {"id": item} if isinstance(item, str) else item
        image_id = text(field_of(item, "id"), 500)
        if image_id and image_id not in out:
            out[image_id] = {"id": image_id, "catalog": text(field_of(item, "catalog"), 300), "sensor": text(field_of(item, "sensor"), 200),
                             "time": whole(field_of(item, "time"))}
    if not out:
        raise InputError("画像 ID なし（画像 ID の列のある行を選ぶ）")
    return list(out.values())


def _state_of(ask: Ask, ids: list[str]) -> dict[str, Any]:
    """Each image's 判読済み (when, or None) and its 担当 (who holds it; those who finished it)."""
    done_source, assign = _sources(ask)
    client, user = ask.client(), ask.env.user()
    marks = done_of(client, done_source, user, ids) if done_source is not None and user else {}
    rows = AssignmentRepository(client, assign, None).assignments_of_images(ids) if assign is not None else {}
    items = {}
    for image_id in ids:
        mine = rows.get(image_id, [])
        held = holders_of(mine, image_id)
        own = own_row(mine, image_id, user) if user else None
        items[image_id] = {
            "done": marks.get(image_id) if image_id in marks else None, "marked": image_id in marks,
            "holders": [{"who": x.assignee, "status": x.status, "mine": bool(user) and same_person(x.assignee, user), "since": x.taken_at,
                         "note": x.note} for x in held],
            "finished": [{"who": x.assignee, "at": x.done_at} for x in mine if x.done],
            "mine": own.status if own is not None else "",
        }
    return {"items": items, "user": user}


def status(ask: Ask, body: Any) -> dict[str, Any]:
    """The images' 判読済み and 担当 ({images})."""
    return _state_of(ask, [i["id"] for i in _items(body)])


def set_done(ask: Ask, body: Any) -> dict[str, Any]:
    """「判読済み」 ({images, done: true}) or its 取消 (done: false), the person's own marks."""
    source, _assign = _sources(ask)
    if source is None:
        raise InputError("判読済みの表が未設定（管理者に連絡: imageDone）［E703］")
    items, user = _items(body), ask.user()
    ids = [i["id"] for i in items]
    if field_of(body, "done") is not False:
        mark(ask.client(), source, user, [Done(image_id=i["id"], catalog=i["catalog"], sensor=i["sensor"], image_time=i["time"])
                                          for i in items], ask.now)
    else:
        unmark(ask.client(), source, user, ids)
    ask.env.changed("work", ids)
    return {**_state_of(ask, ids), "wrote": wrote(source)}


def _repository(ask: Ask) -> AssignmentRepository:
    _done, assign = _sources(ask)
    if assign is None:
        raise InputError("分担の表が未設定（管理者に連絡: assignments）［E703］")
    return AssignmentRepository(ask.client(), assign, None)


def take(ask: Ask, body: Any) -> dict[str, Any]:
    """「担当にする」 ({image}): refused when someone else holds it (画像ごとに 1 人)."""
    repo = _repository(ask)
    ask.need(FEATURE, "分担")
    user = ask.user()
    image = image_of(ask, field_of(body, "image"))
    try:
        repo.take(image.id, user, ask.now, image.name, image.time)
    except TakenError as error:
        raise InputError(str(error)) from None
    ask.env.changed("work", [image.id])
    return {**_state_of(ask, [image.id]), "wrote": wrote(repo.source)}


def _own(ask: Ask, repo: AssignmentRepository, image_id: str):
    user = ask.user()
    x = own_row(repo.assignments_of_images([image_id]).get(image_id, []), image_id, user)
    if x is None:
        raise InputError("この画像に自分の担当なし（最新を取得）")
    return x


def release(ask: Ask, body: Any) -> dict[str, Any]:
    """「解除」 ({image}): one's own 担当 of the image given back (its row deleted: anyone may take it)."""
    repo = _repository(ask)
    ask.need(FEATURE, "分担")
    image_id = image_of(ask, field_of(body, "image")).id
    repo.release(_own(ask, repo, image_id))
    ask.env.changed("work", [image_id])
    return {**_state_of(ask, [image_id]), "wrote": wrote(repo.source)}


def hold(ask: Ask, body: Any) -> dict[str, Any]:
    """「保留」 ({image, hold: true}) or back to 作業中 (hold: false), of one's own 担当."""
    repo = _repository(ask)
    ask.need(FEATURE, "分担")
    image_id = image_of(ask, field_of(body, "image")).id
    x = _own(ask, repo, image_id)
    repo.update(with_status(x, ON_HOLD if field_of(body, "hold") is not False else WORKING, ask.now), x)
    ask.env.changed("work", [image_id])
    return {**_state_of(ask, [image_id]), "wrote": wrote(repo.source)}


ROUTES = {("POST", "/status"): status, ("POST", "/done"): set_done, ("POST", "/take"): take, ("POST", "/release"): release,
          ("POST", "/hold"): hold}
