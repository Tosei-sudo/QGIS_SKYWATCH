"""
What the rest of MIKAGE and scripts call on the observation dock: the other features' docks through the
port (ui/ports.ObservationsPort), scripts (`plugin.api.observation_dock`, core/api_reference.py), the
shortcuts and mikage-pen (with outside.py). Each goes to the part that does it (part.py).
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from ...core.obs.api import Observation, ObservedImage


class DoorsPart:
    """観測記録ドックの、ほかの機能とスクリプトからの入口."""

    # ---- the images

    def list_catalog_images(self, images: list, replacing: Sequence[str] = ()) -> Optional[ObservedImage]:
        """Images of a catalog without their files, listed to record on; those of `replacing` listed before go off the list."""
        return self.images_part.list_catalog_images(images, replacing)

    def unlist_catalog_images(self, image_ids: Sequence[str]) -> int:
        """Images listed without their files taken off the list, their records kept: how many were on it."""
        return self.images_part.unlist_catalog_images(image_ids)

    def listed_layer(self, image_id: str) -> Any:
        """The footprint's layer of an image listed without its file, None for none."""
        return self.images_part.listed_layer(image_id)

    def open_image(self, image_id: str, name: str = "", image_time: Optional[int] = None, then: Optional[Callable[[], Any]] = None) -> bool:
        """A record's image recorded on: gone to when open, else opened; `then` once it is."""
        return self.records_part.open_image(image_id, name, image_time, then)

    def step(self, by: int) -> Optional[ObservedImage]:
        """The next (1) or the previous (-1) image."""
        return self.images_part.step(by)

    # ---- the records

    def open_record(self, o: Observation) -> None:
        """The record shown in the form."""
        self.records_part.open_record(o)

    def open_record_id(self, record_id: str) -> None:
        """The record of an id (read first when not here) shown in the form, the dock in front."""
        self.organization_part.open_record_id(record_id)

    def open_thing(self, object_id: str) -> None:
        """A thing's flow shown under the list, the dock in front."""
        self.organization_part.open_thing(object_id)

    def open_member(self, member_id: str) -> bool:
        """A known individual opened in 「分類体系の編集」; False when it is not in the classification."""
        return self.organization_part.open_member(member_id)

    def open_class(self, class_id: str) -> bool:
        """A class opened in 「分類体系の編集」; False when it is not in the classification."""
        return self.organization_part.open_class(class_id)

    def go_to_record(self, o: Observation, quiet: bool = False) -> bool:
        """The map on a record of the image shown."""
        return self.records_part.go_to_record(o, quiet)

    def selected_records(self) -> list[Observation]:
        """The living records of the rows chosen in the list (a thing's row: all its records), each once."""
        return self.table_part.selected_records()

    def records_of_building(self, building_id: str, then: Callable[[list], Any], failed: Callable[[str], Any]) -> bool:
        """The records at a building, not deleted, the newest image first; False without a store."""
        return self.building_part.records_of_building(building_id, then, failed)

    def bulk_edit(self, records: Optional[list[Observation]] = None) -> Any:
        """「まとめて変更」 of those records (None: the rows chosen): its window, None with nothing to change."""
        return self.table_part.bulk_edit(records)

    def my_names(self) -> list[str]:
        """Oneself: the 「記録者」 name and the user name."""
        return self.view_part.my_names()

    # ---- 通報

    def mark_reported(self, ids) -> None:
        """Records reported highlighted."""
        self.alerts_part.mark_reported(ids)

    def refresh_reported(self) -> None:
        """The highlights of the reported records again (one was taken back)."""
        self.alerts_part.refresh_reported()

    def open_alerts(self, tab: int = 0) -> Any:
        """「通報文の作成」 (0) or 「通報記録の確認」 (1)."""
        return self.outputs_part.open_alerts(tab)

    # ---- outputs

    def save_csv(self, path: Optional[str] = None) -> Optional[str]:
        """The records saved as CSV (`path` None: asked)."""
        return self.outputs_part.save_csv(path)

    def to_layers(self) -> list:
        """The records as layers of the project."""
        return self.outputs_part.to_layers()

    def open_export(self) -> Any:
        """「書き出し」."""
        return self.outputs_part.open_export()

    def open_import(self) -> Any:
        """「記録の取り込み」: its window."""
        return self.outputs_part.open_import()

    # ---- its chosen things for the other docks

    def event_items(self, records: Optional[list] = None) -> list:
        """The chosen records (or `records`) as items of an event (core/events.LinkItem)."""
        return self.outputs_part.event_items(records)

    def image_event_items(self) -> list:
        """The image shown as an item of an event ([] for none)."""
        return self.outputs_part.image_event_items()

    def reference_targets(self, type_: str, records: Optional[list] = None) -> list:
        """The chosen records, or their things, to link infos to (core/reference_info.LinkTarget)."""
        return self.outputs_part.reference_targets(type_, records)

    # ---- recording

    def set_active(self, on: bool, quiet: bool = False, claimed: bool = False, keep_form: bool = False) -> None:
        """「クリック記録」 on or off."""
        self.modes_part.set_active(on, quiet, claimed, keep_form)

    def toggle_recording(self) -> None:
        """「クリック記録」 turned the other way (the shortcut)."""
        self.images_part.toggle_recording()

    # ---- the screen

    def render(self) -> None:
        """The dock shown as its book is now."""
        self.view_part.render()
