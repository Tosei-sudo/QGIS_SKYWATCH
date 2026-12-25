"""
Esri layers QGIS edits itself (ArcGIS feature service layers opened from the
settings file's `layers`, a web map, or the data source manager): when an
edit is saved, the features added get every tracking field and the features
changed the "updated" ones (core/edit_stamp.py), and a name that points at
another table's row the ID beside it (core/name_links.py), as the plugin's own
writes do. A save that went through is recorded in the audit log (how many
features were added, changed and deleted: core/audit.py).
"""
from __future__ import annotations

from typing import Any, Optional

from qgis.core import QgsMapLayer, QgsVectorLayer
from qgis.PyQt.QtCore import QDateTime, Qt, QVariant

from ..core import audit, edit_stamp, name_links
from ..core.time_zone import UTC, TimeShift, rule_for, write_instant
from .time_zone_fields import layer_url

PROVIDER = "arcgisfeatureserver"

_TYPES = {
    QVariant.DateTime: "esriFieldTypeDate", QVariant.Date: "esriFieldTypeDate", QVariant.String: "esriFieldTypeString",
    QVariant.Double: "esriFieldTypeDouble", QVariant.LongLong: "esriFieldTypeBigInteger", QVariant.Int: "esriFieldTypeInteger",
}


def is_esri(layer: QgsMapLayer) -> bool:
    return isinstance(layer, QgsVectorLayer) and layer.providerType() == PROVIDER


def _field_types(layer: QgsVectorLayer) -> dict[str, str]:
    fields = layer.fields()
    out = {}
    for i, f in enumerate(fields):
        if fields.fieldOrigin(i) != fields.OriginProvider:
            continue
        out[f.name()] = _TYPES.get(f.type(), "")
    return out


def _qt_value(value: Any, kind: str, url: Optional[str]) -> Any:
    if kind == "esriFieldTypeDate" and isinstance(value, (int, float)):
        rule = rule_for(url)
        ms = write_instant(value, TimeShift(rule.zone, rule.service or UTC)) if rule else value
        return QDateTime.fromMSecsSinceEpoch(int(round(ms)), Qt.TimeSpec.UTC)
    return value


def buffer_counts(layer: QgsVectorLayer) -> dict[str, int]:
    """How many features the edit buffer adds, changes and deletes (counted, nothing read)."""
    buffer = layer.editBuffer()
    if buffer is None:
        return {}
    added = set(buffer.addedFeatures().keys())
    changed = (set(buffer.changedAttributeValues().keys()) | set(buffer.changedGeometries().keys())) - added
    return {"added": len(added), "changed": len(changed), "deleted": len(buffer.deletedFeatureIds())}


def stamp_buffer(layer: QgsVectorLayer, when: Optional[int] = None, user: Optional[str] = None) -> int:
    """Sets the tracking fields of the features added or changed in the edit buffer; how many features got them."""
    buffer = layer.editBuffer()
    if buffer is None:
        return 0
    fields = edit_stamp.tracked_fields(_field_types(layer))
    if not fields:
        return 0
    when = edit_stamp.now_ms() if when is None else when
    user = edit_stamp.user_name() if user is None else user
    url = layer_url(layer)
    added = set(buffer.addedFeatures().keys())
    changed = (set(buffer.changedAttributeValues().keys()) | set(buffer.changedGeometries().keys())) - added
    count = 0
    for fids, adding in ((sorted(added), True), (sorted(changed), False)):
        values = edit_stamp.stamp_values(fields, adding, when, user)
        if not values:
            continue
        for fid in fids:
            for name, value in values.items():
                index = layer.fields().indexOf(name)
                kind = next((k for n, k in fields.values() if n == name), "")
                layer.changeAttributeValue(fid, index, _qt_value(value, kind, url))
            count += 1
    return count


def link_buffer(layer: QgsVectorLayer) -> int:
    """Sets the ID beside each name written in the edit buffer that points at another table's row; how many features got one."""
    buffer, url = layer.editBuffer(), layer_url(layer) or ""
    if buffer is None or not name_links.links_at(url):
        return 0
    fields = layer.fields()
    names = [f.name() for f in fields]
    written = {fid: dict(zip(names, f.attributes())) for fid, f in buffer.addedFeatures().items()}
    for fid, values in buffer.changedAttributeValues().items():
        written.setdefault(fid, {names[i]: v for i, v in values.items() if 0 <= i < len(names)})
    count = 0
    for fid, values in written.items():
        # (An empty value of QGIS's own is no text: core knows None.)
        ids = name_links.known_ids(url, {k: v if isinstance(v, str) else None for k, v in values.items()})
        ids = {k: v for k, v in ids.items() if k in names and values.get(k) != v}
        for name, value in ids.items():
            layer.changeAttributeValue(fid, fields.indexOf(name), value)
        count += bool(ids)
    return count


class EditStampLayers:
    """Watches the Esri layers added to the project and stamps their edits before they are saved."""

    def __init__(self):
        #: The ids of the layers watched (so none is connected twice).
        self.watched: set[str] = set()
        #: False once the plugin is unloaded (the layers' connections stay, doing nothing).
        self.active = True
        #: Layer id → what its save being committed changes (recorded once it went through).
        self._saving: dict[str, dict[str, int]] = {}

    def layers_added(self, layers) -> None:
        for layer in layers:
            if not is_esri(layer) or layer.id() in self.watched:
                continue
            self.watched.add(layer.id())
            layer.beforeCommitChanges.connect(lambda *_, lay=layer: self._before_commit(lay))
            layer.afterCommitChanges.connect(lambda *_, lay=layer: self._after_commit(lay))

    def layers_removed(self, ids) -> None:
        self.watched.difference_update(ids)
        for i in ids:
            self._saving.pop(i, None)

    def _before_commit(self, layer: QgsVectorLayer) -> None:
        if not self.active:
            return
        try:
            counts = buffer_counts(layer)
            if counts:
                self._saving[layer.id()] = counts
            link_buffer(layer)
            stamp_buffer(layer)
        except RuntimeError:
            # The layer was deleted under the signal.
            pass

    def _after_commit(self, layer: QgsVectorLayer) -> None:
        """The save went through: recorded in the audit log (QGIS's own edit of an Esri layer)."""
        if not self.active:
            return
        try:
            counts = self._saving.pop(layer.id(), None)
            if counts and any(counts.values()):
                audit.record("edit", "save", layer_url(layer) or "", count=sum(counts.values()),
                             detail={"layer": layer.name(), "by": "qgis", **counts})
        except RuntimeError:
            pass
