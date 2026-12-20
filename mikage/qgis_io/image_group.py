"""
An image of several files chosen as its group in the layer panel (tsudo 2026-12-08: 「複数の画像を開いたとき、いま
最後に追加されたラスターが選択されているから、これをグループを選択にしてほしい」). A catalog image whose folder's
files open together goes into a group of its own (catalog_io.add_record_layers). Once it opens, and when 観測記録
goes to it (◀ ▶), that group is chosen rather than one of its files, so 画像補正 and 位置ずらし take all of its files
(they take the rasters under the group chosen: enhance_group, ui/shift.py).

Its first layer is made the active one just before: what follows the active layer (観測記録, AI 結果) goes to the
image as before, and stays on it while the group is chosen (QGIS has no active layer then). Without the layer panel
(tests' stand-in for QGIS), the first layer stays the one chosen.

A group chosen in the layer panel by hand (tsudo 2026-12-21: 「レイヤーパネルで選択したら観測記録の方も切り替わってた」)
takes 観測記録 to the image it holds when it holds one (chosen_group_layers): an image's group, a joined image's, or a
group of one's own with one image in it.
"""
from __future__ import annotations

from typing import Optional, Sequence

from qgis.core import QgsLayerTreeGroup, QgsMapLayer, QgsProject, QgsRasterLayer

from .obs_images import IMAGE_ID, is_map_layer


def _rasters(group: QgsLayerTreeGroup) -> list:
    """The image rasters under a group (nested groups too, hidden ones too), top first: not a map a server draws."""
    out = []
    for node in group.findLayers():
        layer = node.layer()
        if isinstance(layer, QgsRasterLayer) and layer.isValid() and not is_map_layer(layer):
            out.append(layer)
    return out


def group_of(layers: Sequence[QgsMapLayer], project: Optional[QgsProject] = None) -> Optional[QgsLayerTreeGroup]:
    """
    The group that stands for an image of several files: the one its layers are all directly in (not the layer
    tree's root), with no other image under it (its AI results and other vector layers beside them are fine). None
    for an image of one file, or files in different groups.
    """
    project = project or QgsProject.instance()
    ids = list(dict.fromkeys(layer.id() for layer in layers if layer is not None))
    if len(ids) < 2:
        return None
    root = project.layerTreeRoot()
    parent: Optional[QgsLayerTreeGroup] = None
    for layer_id in ids:
        node = root.findLayer(layer_id)
        group = node.parent() if node is not None else None
        if not isinstance(group, QgsLayerTreeGroup) or group is root or group.parent() is None:
            return None
        if parent is not None and group is not parent:
            return None
        parent = group
    mine = set(ids)
    if parent is None or any(layer.id() not in mine for layer in _rasters(parent)):
        return None
    return parent


def layer_panel(iface):
    """QGIS's layer panel, None without one (tests' stand-in for QGIS, QGIS closing)."""
    try:
        return iface.layerTreeView() if iface is not None and hasattr(iface, "layerTreeView") else None
    except RuntimeError:
        return None


def chosen_group(iface) -> Optional[QgsLayerTreeGroup]:
    """The group chosen in the layer panel (its current node, not the root), None when a layer or nothing is."""
    view = layer_panel(iface)
    try:
        node = view.currentNode() if view is not None else None
    except RuntimeError:
        return None
    return node if isinstance(node, QgsLayerTreeGroup) and node.parent() is not None else None


def group_chosen(iface, layers: Sequence[QgsMapLayer]) -> bool:
    """Whether the group that stands for an image's layers (group_of) is the one chosen in the layer panel."""
    group = chosen_group(iface)
    return group is not None and group is group_of(layers)


def chosen_image_layers(iface) -> list:
    """The layers of the image whose group is chosen in the layer panel (top first), [] when no such group is."""
    group = chosen_group(iface)
    rasters = _rasters(group) if group is not None else []
    ids = {str(layer.customProperty(IMAGE_ID) or "") for layer in rasters}
    if len(ids) != 1 or "" in ids or group_of(rasters) is not group:
        return []
    return rasters


def chosen_group_layers(iface) -> list:
    """
    The image rasters under the group chosen in the layer panel (nested groups too, top first), [] when a layer or
    nothing is chosen: whatever the group is (an image's of several files, a joined image's, one of one's own).
    """
    group = chosen_group(iface)
    return _rasters(group) if group is not None else []


def chosen_above(iface, layer: Optional[QgsMapLayer]) -> Optional[int]:
    """How many groups up from a layer the group chosen in the layer panel is (1: the group it is in), None when it does not hold it."""
    group = chosen_group(iface)
    node = QgsProject.instance().layerTreeRoot().findLayer(layer.id()) if group is not None and layer is not None else None
    steps = 0
    while node is not None and node is not group:
        node = node.parent()
        steps += 1
    return steps if node is not None else None


def choose_above(iface, layer: Optional[QgsMapLayer], steps: int) -> bool:
    """
    The group `steps` up from a layer (chosen_above) chosen in the layer panel: after the branch holding it moved
    (image_order.bring_up puts a copy in its place), the copy. False when there is no such group (or no panel).
    """
    view = layer_panel(iface)
    node = QgsProject.instance().layerTreeRoot().findLayer(layer.id()) if view is not None and layer is not None else None
    for _ in range(steps):
        node = node.parent() if node is not None else None
    if not isinstance(node, QgsLayerTreeGroup) or node.parent() is None:
        return False
    view.setCurrentIndex(view.node2index(node))
    return True


def choose_group(iface, layers: Sequence[QgsMapLayer]) -> bool:
    """The group that stands for an image's layers chosen in the layer panel; False when it has none (or no panel)."""
    group = group_of(layers)
    view = layer_panel(iface)
    if group is None or view is None:
        return False
    view.setCurrentIndex(view.node2index(group))
    return True


def choose(iface, layers: Sequence[QgsMapLayer]) -> None:
    """
    An image's layers chosen in the layer panel: its first layer made the active one (what follows the active
    layer goes to the image), then the group that stands for it (group_of) when it has one.
    """
    layers = [layer for layer in layers if layer is not None]
    if iface is None or not layers or not hasattr(iface, "setActiveLayer"):
        return
    iface.setActiveLayer(layers[0])
    choose_group(iface, layers)
