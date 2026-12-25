"""
A stand-in for what MIKAGE gives the dashboards' 入力 parts (core/dash_inputs/common.InputEnv), for the
parts' own tests: the settings, the client and the book given, the roles a set of features (None: all),
the dock's queue run at once, and what the parts asked of MIKAGE kept.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from mikage.core.dash_inputs.alert import PRACTICE
from mikage.core.dash_inputs.common import Ask, InputError


class FakeInputEnv:
    def __init__(self, config: Any = None, client: Any = None, book: Any = None, user: str = "tester",
                 features: Optional[set] = None, practice: bool = False, opens: bool = True):
        self._config, self._client, self._book, self._user = config, client, book, user
        self.features, self.practising, self.opens = features, practice, opens
        self.runs: list[tuple[str, bool]] = []
        self.changes: list[tuple[str, list]] = []
        self.copied: list[str] = []
        self.mails: list[str] = []
        self.outages: list[list] = []
        self.commands: list[tuple[str, dict]] = []
        #: The 表示の窓口 (core/dash_views.Views) when the test gives one; the joined images by a scene's id.
        self.dash_views: Any = None
        self.joined: dict[str, Any] = {}

    def ask(self, now: float) -> Ask:
        return Ask(self, int(now))

    def ready(self) -> Optional[str]:
        return None

    def config(self) -> Any:
        return self._config

    def client(self) -> Any:
        return self._client

    def user(self) -> str:
        return self._user

    def names(self) -> list[str]:
        return [self._user]

    def allows(self, feature: str) -> bool:
        return self.features is None or feature in self.features

    def book(self) -> Any:
        return self._book

    def run(self, label: str, work: Callable[[Any], Any], read: bool = False) -> Any:
        self.runs.append((label, read))
        try:
            return work(self._book)
        except InputError:
            raise
        except Exception as error:  # noqa: BLE001 (as QGIS's dock says a task's failure)
            raise InputError(f"{label}に失敗: {error}") from None

    def changed(self, part: str, ids: Sequence[str]) -> None:
        self.changes.append((part, list(ids)))

    def command(self, name: str, value: dict) -> dict:
        """As QGIS's COMMANDS (ui/dash_inputs_web.py): the clipboard, the mail program (練習モード, or not opened), the outages."""
        self.commands.append((name, dict(value)))
        if name == "copy":
            self.copied.append(value["text"])
        elif name == "mail":
            if self.practising:
                return {"message": PRACTICE}
            if not self.opens:
                raise InputError("メールソフトの起動に失敗")
            self.mails.append(value["url"])
        elif name == "outages":
            self.outages.append(list(value["outages"]))
        return {"message": ""}

    def views(self) -> Any:
        return self.dash_views

    def listed(self, record: Any) -> Any:
        from mikage.core.catalog.api import listed_image

        return self.joined.get(record.id) or listed_image(record)

    def finishing(self) -> tuple:
        return None, None
