"""
The settings file's `layers` in QGIS: each entry opened as a layer in a
task (WMS capabilities, WFS and Esri service information are read without
holding up the map), then added to the project in order, the first entry
at the bottom; those with `visible: false` unchecked, those with
`pinned: true` 「一番上に固定」. Entries that cannot be opened say why; the
rest are added.

An Esri layer named by its name is looked up in its service's list first,
and one QGIS cannot open is asked again by the plugin's own client, to say
why (no sign-in or right, the URL a service's, …). A feature layer named by
its number gets its own name from the service.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional, Sequence

from qgis.core import QgsMapLayer, QgsProject, QgsRasterLayer, QgsVectorLayer, QgsVectorTileLayer
from qgis.PyQt.QtCore import QCoreApplication, QTimer

from ..core import errors, sign_in
from ..core.esri import EsriClient, EsriError
from ..core.startup_layers import (
    LayerSource, StartupLayer, esri_layer_id, esri_layer_problem, esri_lookup, esri_names, layer_source, resolve_url,
)
from . import pinned_layers, settings
from .network import qgis_transport
from .tasks import error_text, run_task


def make_layer(source: LayerSource) -> QgsMapLayer:
    if source.kind == "vectortile":
        return QgsVectorTileLayer(source.source, source.name)
    if source.kind == "vector":
        layer = QgsVectorLayer(source.source, source.name, source.provider)
        if source.subset and layer.isValid():
            layer.setSubsetString(source.subset)
        return layer
    return QgsRasterLayer(source.source, source.name, source.provider)


def _client() -> EsriClient:
    """The plugin's own client (the sign-in's token in its requests, the person's authcfg otherwise)."""
    return EsriClient(qgis_transport(settings.auth_for), renew=sign_in.renew_for)


def _said(error: EsriError) -> str:
    """An Esri error for the message bar: its text and code, and the server's own words when it refused the request (no such layer, …)."""
    shown = error_text(error)
    words = error.detail.split("：", 1)[1].strip() if error.code == "E104" and "：" in error.detail else ""
    return f"{shown}（{words}）" if words else shown


def _why(layer: QgsMapLayer) -> str:
    """What QGIS says of a layer it could not open: the layer's error, else its provider's ("" when neither says)."""
    for error in (layer.error(), layer.dataProvider().error() if layer.dataProvider() is not None else None):
        if error is not None and not error.isEmpty():
            return error.summary()
    return ""


def _esri_why(client: EsriClient, url: str) -> str:
    """
    Why QGIS could not open an Esri layer, as the plugin's own request finds it:
    the server's refusal (no sign-in, no right, no such layer), the URL a
    service's; "" when the plugin reads it (QGIS's own request was refused).
    """
    try:
        answer = client.ask(url)
    except EsriError as error:
        return _said(error)
    problem = esri_layer_problem(answer)
    if problem:
        return problem
    rule = sign_in.rule_for(url)
    if rule is not None and rule.method in ("iwa", "saml"):
        # The plugin's request had the sign-in, QGIS's own did not (its authentication configuration).
        return str(errors.Failed(code="E204"))
    return ""


def _named(entry: StartupLayer, config_source: str, client: Callable[[], EsriClient]) -> tuple[Optional[StartupLayer], str]:
    """
    An Esri entry with its layer's number for the name it gives (looked up in
    the service), and why it cannot be when it cannot; the entry as it is when
    it needs no looking up.
    """
    service = esri_lookup(entry, config_source)
    if service is None:
        return entry, ""
    try:
        info = client().ask(service)
    except EsriError as error:
        return None, _said(error)
    number = esri_layer_id(info, entry.layer)
    if number is not None:
        return replace(entry, layer=number), ""
    names = esri_names(info)
    there = f"（あるのは {'・'.join(names[:8])}{' ほか' if len(names) > 8 else ''}）" if names else ""
    return None, f"サービスにこの名前のレイヤーなし{there}"


def open_layers(entries: Sequence[StartupLayer], config_source: str, check: Optional[Callable[[], None]] = None,
                ) -> tuple[list[tuple[QgsMapLayer, StartupLayer]], list[str]]:
    """
    The layers of `entries` (in the calling thread, moved to the main thread),
    each with its entry, and why the others could not be opened.
    """
    layers: list[tuple[QgsMapLayer, StartupLayer]] = []
    problems: list[str] = []
    main = QCoreApplication.instance().thread()
    made: list[EsriClient] = []

    def client() -> EsriClient:
        if not made:
            made.append(_client())
        return made[0]

    for entry in entries:
        if check:
            check()
        opened, why = _named(entry, config_source, client)
        if opened is None:
            problems.append(f"{entry.layer}（{entry.type}）の読み込みに失敗: {why}")
            continue
        url = resolve_url(opened.url, config_source)
        source = layer_source(opened, config_source, settings.auth_for(url))
        if opened is not entry:
            source.name = entry.layer
        layer = make_layer(source)
        if not layer.isValid():
            error = (_esri_why(client(), source.url) if source.url else "") or _why(layer)
            problems.append(f"{source.name}（{entry.type}）の読み込みに失敗" + (f": {error}" if error else ""))
            continue
        if source.url and entry.layer.isdigit() and layer.dataProvider() is not None:
            # Named by its number: the layer's own name in the service, as QGIS's browser shows it.
            own = layer.dataProvider().layerMetadata().title()
            if own:
                layer.setName(own)
        if source.notes:
            problems.append(f"{source.name}: " + "・".join(source.notes))
        layer.moveToThread(main)
        layers.append((layer, entry))
    return layers, problems


#: leave_unchanged() calls still waiting for QGIS's own marks of what the plugin added (two turns of the event loop).
_settling = 0


def was_unchanged(project: QgsProject) -> bool:
    """
    The project not changed before the plugin adds something on its own: not changed, or changed only by QGIS's
    marks of what the plugin added on its own a moment ago (leave_unchanged() puts them back). The base map and the
    startup layers are read in tasks of their own: when one ends while the other's marks are still coming, the
    project looks changed, but by the plugin (it was then left changed, and QGIS asked to save it).
    """
    return _settling > 0 or not project.isDirty()


def leave_unchanged() -> None:
    """
    The project as not changed, now and once QGIS has set up its first layers:
    the layer panel's map bridge sets the project's CRS from the first layer
    a moment later (in the event loop), which marks the project changed
    again. For what the plugin adds on its own to an untitled project, so that
    QGIS does not ask to save it (at its own start, at 「新規プロジェクト」, at
    opening another project or at closing).
    """
    global _settling
    project = QgsProject.instance()
    project.setDirty(False)
    _settling += 1

    def later() -> None:
        global _settling
        _settling -= 1
        if not project.fileName():
            project.setDirty(False)

    # Two turns of the event loop: after the bridge's queued update.
    QTimer.singleShot(0, lambda: QTimer.singleShot(0, later))


def add_startup_layers(entries: Sequence[StartupLayer], config_source: str,
                       finished: Callable[[list[QgsMapLayer], list[str]], None],
                       still_wanted: Callable[[], bool] = lambda: True, unchanged: bool = False) -> None:
    """
    Opens `entries` in a task and adds them to the project (the first at the
    bottom); `finished` hears what was added and the problems. Nothing is
    added when `still_wanted` says no by then (a project opened meanwhile).
    `unchanged`: added by the plugin on its own (at start, in a new project),
    so a project not changed before stays not changed (QGIS does not ask to
    save it when another project is opened or QGIS is closed).
    """
    def done(result) -> None:
        opened, problems = result
        if not still_wanted():
            finished([], [])
            return
        project = QgsProject.instance()
        clean = unchanged and was_unchanged(project)
        root = project.layerTreeRoot()
        pinned = False
        for layer, entry in opened:
            # Each added on top of the ones before: the first entry ends at the bottom, as in the viewer.
            project.addMapLayer(layer)
            node = root.findLayer(layer.id()) if not entry.visible or entry.pinned else None
            if node is not None and not entry.visible:
                node.setItemVisibilityChecked(False)
            if node is not None and entry.pinned:
                pinned_layers.set_pinned(node, True)
                pinned = True
        if pinned:
            # At the top now (in their order, the later entry higher), not a moment later.
            pinned_layers.arrange(root)
        if clean and opened:
            leave_unchanged()
        finished([layer for layer, _ in opened], problems)

    run_task("設定ファイルのレイヤーの読み込み", lambda task: open_layers(entries, config_source, task.check), done,
             lambda message: finished([], [f"設定ファイルのレイヤーの読み込みに失敗: {message}"]))
