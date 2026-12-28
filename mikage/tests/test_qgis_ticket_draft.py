"""
チケットの「文章から仮入力」's model part in QGIS (qgis_io/ticket_draft_io.py) with a model of the test's own: offered only when
チケットの下書き has a model and the person uses the features, the kind picked and then the title written, what of it is taken, the
failure said, and the audit log's line without the text.
"""
import threading

import pytest

pytest.importorskip("qgis.core")

from mikage.core import ticket_draft as td  # noqa: E402
from mikage.qgis_io.ai_runtime import AiError  # noqa: E402
from mikage.qgis_io.text_assist_io import PICK_ROOM  # noqa: E402
from mikage.qgis_io.ticket_draft_io import TASK, WHAT, TicketDraft  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_chat import _config, plugin, records  # noqa: E402, F401 (the fixtures)

ASK = {"text": "地図が 3 回消えました。", "kinds": ["不具合", "要望"]}


class Writer:
    """A model that picks and writes: its answers in turn (an error raised)."""

    params = 3.0

    def __init__(self, answers):
        self.answers, self.asked, self.primed_with = list(answers), [], []

    def _next(self):
        value = self.answers.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def prime(self, messages, room=0):
        self.primed_with.append((list(messages), room))

    def pick(self, messages, begun, options, after="", cancelled=lambda: False):
        self.asked.append(("pick", list(messages), list(options)))
        return self._next()

    def write(self, messages, max_tokens, cancelled=None, wrote=None, one_line=False, until=None, keep=False):
        self.asked.append(("write", list(messages), (max_tokens, one_line)))
        return self._next()


def _model(p, tmp_path, *answers):
    _config(tmp_path, {"models": {"pc": "models/sarashina"}, "tasks": {"ticketDraft": "pc"}})
    a = p.context.text_assist
    a.unload()
    writer = Writer(answers)
    a._writer_of = lambda folder, threads: writer
    a._folder_of = lambda source, base, cancelled=lambda: False: source
    p.context.reload()
    assert wait_for(lambda: a.has(TASK))
    return writer


def _from_the_server(draft, body):
    """`draft(body)` in a thread of its own (as the server asks), QGIS's events run meanwhile: (value, error)."""
    out = []

    def ask():
        try:
            out.append((draft(body), ""))
        except td.DraftError as error:
            out.append((None, str(error)))

    thread = threading.Thread(target=ask)
    thread.start()
    assert wait_for(lambda: out, 20000)
    thread.join(5)
    return out[0]


def test_the_kind_and_the_title_are_the_models(plugin, records):
    p, _iface, _fake, tmp_path = plugin
    draft = TicketDraft(p.context)
    assert TASK == td.TASK and not draft.offered  # (the fixture's settings: ミカゲと話す only)
    value, error = _from_the_server(draft, ASK)
    assert value is None and "「チケットの下書き」の設定なし" in error
    writer = _model(p, tmp_path, "要望", "地図が 3 回消える", "不具合", "地図が 5 回消える", "地図が消える")
    assert draft.offered
    assert _from_the_server(draft, {"kinds": ASK["kinds"], "prime": True}) == ({"ready": True}, "")
    assert wait_for(lambda: writer.primed_with) and writer.primed_with[0][1] == PICK_ROOM
    assert _from_the_server(draft, ASK) == ({"kind": "要望", "title": "地図が 3 回消える"}, "")
    assert [a[0] for a in writer.asked] == ["pick", "write"] and writer.asked[0][2] == ASK["kinds"] and writer.asked[1][2] == (60, True)
    assert writer.asked[0][1][:-1] == writer.primed_with[0][0]
    # A number the text does not have: the title is not taken (the first sentence stays).
    assert _from_the_server(draft, ASK) == ({"kind": "不具合", "title": ""}, "")
    # A mail with a subject: only the kind; a project of one kind: only the title.
    assert _from_the_server(draft, {**ASK, "kinds": ["作業"]}) == ({"kind": "", "title": "地図が消える"}, "")
    assert _from_the_server(draft, {**ASK, "kinds": ["作業"], "title": False}) == ({"kind": "", "title": ""}, "")
    # What was asked is logged, not the text nor the title.
    assert [(k, a, t, kw["result"]) for k, a, t, kw in records] == [("chat", "ticketDraft", WHAT, "ok")] * 4
    assert records[0][3]["detail"]["kind"] == "要望" and "地図" not in str(records)
    # Not for one who does not use the generative AI's features.
    p.context.text_assist.set_enabled(False)
    try:
        assert not draft.offered
    finally:
        p.context.text_assist.set_enabled(True)


def test_a_failure_is_said_and_one_is_asked_at_a_time(plugin, records):
    p, _iface, _fake, tmp_path = plugin
    _model(p, tmp_path, AiError("モデルが壊れている", code="E608"))
    draft = TicketDraft(p.context)
    value, error = _from_the_server(draft, ASK)
    assert value is None and error.startswith("生成 AI で読み取り不可: ") and "E608" in error
    assert records[-1][3]["result"] == "error" and records[-1][3]["detail"]["refused"] == error
    with draft._one:
        with pytest.raises(td.DraftError, match="ほかの文章を読み取り中"):
            draft(ASK)
