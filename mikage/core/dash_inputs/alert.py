"""
手元用ダッシュボードの入力部品「通報」 (tsudo 2026-12-19, 3 段目): the records chosen on the page
made into the lines of a 通報 format (`alertReports`, core/obs/alerts.py) as 「通報文の作成…」's
「通報に追加」 makes them (manual: whatever the conditions say; their geofences, places,
countries, sensors and score named), then put out as its 「記録してコピー」 does: the clipboard
and the file as the format says, a row per record in the log table (others see them 通報済み),
and, asked, a new mail of them as the 通知 dock's 「メールを作成」 (`alertReports.mail`).

* For those who record (`通報文の作成…`), as in QGIS.
* Records already reported are said (通報済み・訂正), not left out: the person chose them.
* 練習モード: the mail program is not opened (nothing practised leaves the computer).
"""
from __future__ import annotations

from typing import Any, Sequence

from .. import audit, classification
from ..obs.api import (
    AlertItem, AlertLogRepository, LogRow, Moment, RecordQuery, alert_corrected as corrected, alert_item_level as item_level, alert_read_sensors as read_sensors,
    alert_sensor_needs as sensor_needs, alert_write_file as write_file, areas_at, build_lines, build_mail, history_query, load_geofences,
    manual_items, near_countries_in, near_in, new_alert_batch as new_batch, points_of, report_text, reported_times,
)
from .common import Ask, InputError, field_of
from .sats import satellite_names

LABEL = "通報"
FEATURE = "通報文の作成…"
#: Leaves out what is over the 表示の上限 (common.Capped).
CAPPED = True
#: What MIKAGE's 「mail」 command says while practising (練習モード: no mail program opened, ui/dash_inputs_web.py).
PRACTICE = "練習モード"
#: Records made into one 通報 at most (the dialog has no limit; a page's choice should be a handful).
MOST = 500


class AlertInputError(InputError):
    """What the page sent cannot be done (told as it is)."""


def _settings(ask: Ask):
    s = ask.config().alert_reports
    if s is None or not s.formats:
        raise AlertInputError("通報の設定なし（管理者に連絡: alertReports）")
    return s


def _ids(body: Any) -> list[str]:
    ids = body.get("ids") if isinstance(body, dict) else None
    out = list(dict.fromkeys(i.strip() for i in ids if isinstance(i, str) and i.strip())) if isinstance(ids, list) else []
    if not out:
        raise AlertInputError("通報する記録を表・地図などで選択")
    if len(out) > MOST:
        raise AlertInputError(f"一度に通報できるのは {MOST} 件まで（{len(out)} 件選択中）")
    return out


def formats_of(settings) -> list[dict]:
    """The formats offered (name, and where 「記録してコピー」 puts the text)."""
    return [{"name": f.name, "clipboard": f.clipboard, "file": bool(f.file)} for f in settings.formats]


def state(ask: Ask) -> dict:
    s = _settings(ask)
    ask.need(FEATURE, "通報")
    ask.book()
    default = s.format()
    return {"formats": formats_of(s), "default": default.name if default else "", "log": s.table is not None,
            "mail": s.mail is not None}


def _shown(ask: Ask, records: Sequence) -> list:
    """The records within the 表示の上限."""
    return [o for o in records if ask.shows("TBL_OBSERVATION", o.level)]


def _items(ask, ids: Sequence[str]) -> tuple[list[AlertItem], set[str], list[str], int]:
    """
    The records of `ids` as manual items (geofences, places, countries, score, sensors read as in the
    dialog), the ids reported before, notes on what could not be read, and how many ids were not found.
    """
    s, client = _settings(ask), ask.client()
    ask.book()

    def read(book) -> tuple:
        # (In the dock's order: the records as saved, their 確度 and the history the score's rarity counts.)
        found = _shown(ask, book.fetch(RecordQuery(ids=tuple(ids))))
        by_id = {o.id: o for o in found if o.deleted_at is None}
        records = [by_id[i] for i in ids if i in by_id]
        notes: list[str] = []
        history = list(book.records)
        if records and book.scoped:
            wanted = history_query(records, s.score)
            try:
                history = book.fetch(wanted) if wanted is not None else records
            except Exception as error:  # noqa: BLE001 (the score's rarity only)
                notes.append(f"珍しさの計算に失敗: {error}")
                history = records
        return records, book.confidences(), _shown(ask, history), notes

    records, levels, history, notes = ask.env.run("通報する記録の取得", read, read=True)
    if not records:
        raise AlertInputError("選んだ記録が MIKAGE の観測記録に見つからない（削除済みか、保存先が別）")
    try:
        fences = load_geofences(client, s.geofences, None) if s.geofences else []
        points = points_of(records)
        named = areas_at(client, s.named_areas, points, None, near_km=s.near_km)
        countries = areas_at(client, s.countries, points, None, near_km=s.near_country_km)
        items = manual_items(records, fences, s, levels, history, named, countries)
    except Exception as error:  # noqa: BLE001 (made all the same: only the names are missing, as the dialog)
        notes.append(f"ジオフェンス・地名・国の確認に失敗: {error}")
        items = manual_items(records, (), s, levels, history)
    times: dict = {}
    if s.table is not None:
        try:
            times = reported_times(client, s, None, ids=[o.id for o in records])
        except Exception as error:  # noqa: BLE001
            notes.append(f"通報済みの確認に失敗: {error}")
    for i in items:
        i.correction = corrected(i.record, times)
    if any(sensor_needs(s)):
        config = ask.config()
        notes += read_sensors(client, items, s, list(config.satellite_catalogs), [*config.image_catalogs, *config.practice_catalogs],
                              lambda: satellite_names(ask, client))
    return items, set(times), notes, len(ids) - len(records)


def _format(s, body: Any):
    name = field_of(body, "format")
    return s.format(name if isinstance(name, str) else "")


def _lines(ask: Ask, body: Any) -> dict:
    s = _settings(ask)
    ask.need(FEATURE, "通報")
    fmt = _format(s, body)
    items, reported, notes, missing = _items(ask, _ids(body))
    at = Moment(now=ask.now, user=ask.user(), count=len(items), names=ask.book().class_names)
    lines = build_lines(items, fmt, at)
    return {
        "format": fmt.name,
        "items": [{"id": i.record.id, "line": line, "name": i.record.object_name, "kind": i.record.kind,
                   "reported": i.record.id in reported, "correction": i.correction,
                   # 近傍で引いた地域 (`nearKm`, 2026-12-25): the page colours the line (the text does not say so).
                   "near": [n.text() for n in near_in(i, fmt, at)],
                   # 国も近傍で引ける (2026-12-28): said without the colour.
                   "nearCountry": [n.text() for n in near_countries_in(i, fmt, at)]}
                  for i, line in zip(items, lines)],
        "text": report_text(lines, fmt, at), "notes": notes, "missing": missing,
    }


def _send(ask, body: Any) -> dict:
    """
    「記録してコピー」 (`record` true, the default): the clipboard and the file as the format says, then the
    log table; 「記録せずにコピー」 (`record` false): the clipboard only. `mail`: a new mail of them too.
    `lines`: the lines as the person edited them (one per id, in order), else made again.
    """
    s = _settings(ask)
    ask.need(FEATURE, "通報")
    v = body if isinstance(body, dict) else {}
    fmt = _format(s, v)
    items, _reported, notes, missing = _items(ask, _ids(v))
    at = Moment(now=ask.now, user=ask.user(), count=len(items), names=ask.book().class_names)
    lines = build_lines(items, fmt, at)
    edited = v.get("lines")
    if isinstance(edited, list) and len(edited) == len(items) and all(isinstance(x, str) for x in edited):
        lines = [x.replace("\r", " ").replace("\n", " ") for x in edited]
    text = report_text(lines, fmt, at)
    level = classification.of_items("alert-text", (item_level(i) for i in items))
    said: list[str] = []
    wrote: list[str] = []
    if v.get("record") is False:
        ask.env.command("copy", {"text": text})
        audit.record("copy", "alert-text", count=len(items), detail=classification.detail(level), text=text)
        return {"said": f"{len(items)} 件をクリップボードへコピー（通報の表には記録せず）", "text": text, "wrote": [], "notes": notes}
    if fmt.clipboard:
        ask.env.command("copy", {"text": text})
        audit.record("copy", "alert-text", count=len(items), detail=classification.detail(level), text=text)
        said.append("クリップボードへコピー")
    went = ask.made(lambda: {"batch": new_batch(), "file": False})
    batch = went["batch"]
    if fmt.file and not went["file"]:
        try:
            path, replaced = write_file(text, fmt, at)
            went["file"] = True
            audit.record("export", "alert-text", path, count=len(items), detail=classification.detail(level), file=path)
            said.append(f"ファイル {path}")
            if replaced:
                said.append(f"{fmt.file.encoding} で書き込み不可の文字を ? に置き換え")
        except (OSError, ValueError) as error:
            said.append(f"ファイルの書き込みに失敗: {error}")
    if s.table is not None:
        try:
            repo = AlertLogRepository(ask.client(), s, None)
            # (Sent again after its rows could not be told written, as 「再記録」: those that went in are not added twice, nor the file's lines.)
            n = (repo.write_log_again if ask.again else repo.write_log)(fmt, items, lines, at, batch=batch)
            said.insert(0, f"通報の表に {n} 件")
            wrote.append(s.table.url)
            ask.env.changed("alert", [i.record.id for i in items])
        except Exception as error:  # noqa: BLE001 (put out already; told, as the dialog's 「再記録」 case)
            ask.unfinished = True
            said.append(f"通報の表への記録に失敗: {error}（記録するまで他の人には通報済みと表示されない）")
    out: dict = {"text": text, "wrote": wrote, "notes": notes}
    if v.get("mail") is True:
        out["mail"] = _mail(ask, s, fmt, items, lines, at, batch)
        said.append(out["mail"]["said"])
    out["said"] = f"{len(items)} 件を通報: " + "・".join(said or ["出力先なし"]) + (f"（見つからない記録 {missing} 件）" if missing else "")
    return out


def _mail(ask, s, fmt, items: Sequence[AlertItem], lines: Sequence[str], at: Moment, batch: str) -> dict:
    """A new mail of the lines put out (the 通知 dock's 「メールを作成」 on them); what became of it."""
    if s.mail is None:
        return {"opened": False, "said": "メールの設定なし（管理者に連絡: alertReports.mail）"}
    rows = [LogRow(obs_id=i.record.id, format=fmt.name, text=line, reported_at=int(at.now), reported_by=at.user, batch=batch, level=item_level(i))
            for i, line in zip(items, lines)]
    draft = build_mail(s, rows, Moment(now=at.now, user=at.user))
    m = s.mail
    try:
        opened = ask.env.command("mail", {"url": draft.url}).get("message") != PRACTICE
    except InputError:
        opened = False
    else:
        if not opened:
            return {"opened": False, "practice": True, "subject": draft.subject, "body": draft.text, "to": list(m.to),
                    "said": "練習モードなので、メールソフトは開かない（中身はここに表示）"}
    if draft.cut or not opened:
        ask.env.command("copy", {"text": draft.text})
    audit.record("mail", "alert-dashboard", ", ".join(m.to), result="ok" if opened else "error", count=len(rows),
                 detail=classification.detail(classification.of_items("alert-dashboard", (r.level for r in rows)), {
                     "cc": ", ".join(m.cc), "bcc": ", ".join(m.bcc), "subject": draft.subject, "inBody": draft.shown,
                     "linkLength": len(draft.url)}),
                 error="" if opened else "メールソフトの起動に失敗", text=draft.text)
    if not opened:
        said = f"メールソフトの起動に失敗。本文 {draft.total} 件をクリップボードへコピー（メールに貼り付けて送信）"
    elif draft.cut:
        said = f"本文が長いので {draft.total} 件のうち {draft.shown} 件だけ入力。全文をクリップボードへコピー"
    else:
        said = "メールソフトにメールを作成（送信はメールソフトで）"
    return {"opened": opened, "cut": draft.cut, "said": said}


ROUTES = {
    ("POST", "/lines"): _lines,
    ("POST", "/send"): _send,
}
