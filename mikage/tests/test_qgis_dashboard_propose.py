"""
ダッシュボードの「どう見せたい？」 in QGIS (qgis_io/dashboard_propose_io.py)
with a model of the test's own: offered only when 部品の提案 has a model, the
parts and data read ahead, asked from the server's thread one at a time, the
failure said, and the audit log's line.
"""
import threading

import pytest

pytest.importorskip("qgis.core")

from mikage.core import dashboard_propose as dp  # noqa: E402
from mikage.qgis_io.ai_runtime import AiError  # noqa: E402
from mikage.qgis_io.dashboard_propose_io import DashboardPropose  # noqa: E402
from mikage.qgis_io.text_assist_io import PICK_ROOM  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_dashboard_propose import _body  # noqa: E402
from mikage.tests.test_qgis_chat import _config, plugin, records  # noqa: E402, F401 (the fixtures)


class PickWriter:
    """A model that chooses: its answers in turn (an error raised)."""

    params = 4.0

    def __init__(self, answers):
        self.answers, self.asked, self.primed_with = list(answers), [], []

    def prime(self, messages, room=0):
        self.primed_with.append((list(messages), room))

    def pick(self, messages, begun, options, after="", cancelled=lambda: False):
        self.asked.append((list(messages), "".join(begun), list(options)))
        value = self.answers.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


def _model(p, tmp_path, *answers):
    _config(tmp_path, {"models": {"pc": "models/gemma"}, "tasks": {"dashboardPart": "pc"}})
    a = p.context.text_assist
    a.unload()
    writer = PickWriter(answers)
    a._writer_of = lambda folder, threads: writer
    a._folder_of = lambda source, base, cancelled=lambda: False: source
    p.context.reload()
    assert wait_for(lambda: a.has("dashboardPart"))
    return writer


def _from_the_server(propose, body):
    """`propose(body)` in a thread of its own (as the server asks), QGIS's events run meanwhile: (value, error)."""
    out = []

    def ask():
        try:
            out.append((propose(body), ""))
        except dp.ProposeError as error:
            out.append((None, str(error)))

    thread = threading.Thread(target=ask)
    thread.start()
    assert wait_for(lambda: out, 20000)
    thread.join(5)
    return out[0]


def test_offered_only_when_the_task_has_a_model(plugin):
    p, _iface, _fake, tmp_path = plugin
    propose = DashboardPropose(p.context)
    assert not propose.offered  # (the fixture's settings: ミカゲと話す only)
    value, error = _from_the_server(propose, _body())
    assert value is None and "「部品の提案」の設定なし" in error
    _model(p, tmp_path)
    assert propose.offered


def test_the_lists_are_read_ahead_and_the_parts_and_settings_chosen(plugin, records):
    p, _iface, _fake, tmp_path = plugin
    writer = _model(p, tmp_path, "棒グラフ", "表", "地図", "観測記録", "種別", "件数", "なし")
    propose = DashboardPropose(p.context)
    assert _from_the_server(propose, _body(question="", prime=True)) == ({"ready": True}, "")
    assert wait_for(lambda: writer.primed_with)
    messages, room = writer.primed_with[0]
    assert room == PICK_ROOM and messages[0]["content"].startswith(dp.PROMPT)
    assert _from_the_server(propose, _body()) == ({"picks": ["棒グラフ", "表", "地図"]}, "")
    # What was read ahead begins the question.
    assert writer.asked[0][0][:-1] == messages
    fields = [{"id": f} for f in ("group", "bin", "measure", "of", "split")]
    value, error = _from_the_server(propose, _body(part="棒グラフ", among=["観測記録", "通報"], fields=fields))
    assert error == "" and value == {"settings": {"data": "観測記録", "group": "種別", "measure": "件数"}}
    assert [(k, a, t, kw["result"]) for k, a, t, kw in records] == [("chat", "dashboardPart", "種別ごとの数", "ok")] * 2
    assert records[0][3]["detail"]["picks"] == ["棒グラフ", "表", "地図"] and records[1][3]["detail"]["part"] == "棒グラフ"
    assert records[0][3]["detail"]["model"] == "pc"


def test_a_failure_is_said_and_one_is_asked_at_a_time(plugin, records):
    p, _iface, _fake, tmp_path = plugin
    _model(p, tmp_path, AiError("モデルが壊れている", code="E608"))
    propose = DashboardPropose(p.context)
    value, error = _from_the_server(propose, _body())
    assert value is None and error.startswith("生成 AI で提案不可: ") and "E608" in error
    assert records[-1][3]["result"] == "error" and records[-1][3]["detail"]["refused"] == error
    with propose._one:
        with pytest.raises(dp.ProposeError, match="ほかの提案を作成中"):
            propose(_body())
