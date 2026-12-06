"""
A building's 3D drawn by the plugin itself (QGIS 3.34 has no 3D view to put
in a window from Python; the design 「建物の立体を QGIS で編集する」): faces
sorted far to near and filled with QPainter, a 10 m grid on the ground, the
north and the outline. Dragging turns it, the wheel comes nearer, a right
drag (or Shift + drag) moves it.

In 「立体の編集」 (editable) it also has handles to drag
(tsudo 2026-11-30: つまんで直す): the ridge's height (a circle at the top),
the eaves' (a circle at a low corner of the roof), the way the ridge runs (↻
on a line from the roof's middle; it snaps to the outline's sides) and, on
each door or window, a square to move it along its wall; the one chosen also
has squares at its ends (its width) and at its top and bottom. A double click
on a wall asks for a door there. The handles change the model
(core/building_3d.Model) and say so (`edited`); the window makes the shape
again.

The camera's sums are those of the design's moving mockup.

Faces are drawn pixel by pixel, the nearest at each (core/zbuffer.py; tsudo
2026-12-06 「外部から流し込んだLOD3とかちゃんと表示できない？」, card
「立体タブ＋3D マップ」): filling whole faces far to near put a LOD3's
pillars over its roof. While the view is turned (or a handle dragged) it is
drawn the quick way when the exact one takes long, and again exactly (and
smoothed, at twice the size) once it stays still. Doors and windows are
boards in their holes: open ones dark, a closed or unknown window glass, a
door brown.
"""
from __future__ import annotations

import math
import time
from typing import Optional, Sequence

from qgis.PyQt.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QPolygonF
from qgis.PyQt.QtWidgets import QSizePolicy, QWidget

from ..core import building_3d as b3
from ..core import building_shape as bs
from ..core import zbuffer as zb

#: The colours (light, dark): the ground, the grid, the roof, the walls, floors (on the ground or under a roof), an open
#: hole, a window's glass, a door, the north, the handles, the opening chosen.
COLORS = {
    "light": {"bg": "#dfe6ed", "grid": QColor(55, 78, 102, 51), "roof": "#b5563f", "wall": "#e6e1d6", "floor": "#a9a59c",
              "hole": "#23262a", "glass": "#7fa9cc", "door": "#7a5a3e",
              "north": "#c62828", "handle": "#df7418", "accent": "#1d6bb0", "outline": "#1d6bb0", "label": "#ffffff", "text": "#1d2733"},
    "dark": {"bg": "#1a1f25", "grid": QColor(205, 218, 232, 36), "roof": "#a8533f", "wall": "#cdc7ba", "floor": "#8d897f",
             "hole": "#08090a", "glass": "#6d97ba", "door": "#6e5139",
             "north": "#ef6b6b", "handle": "#f39a48", "accent": "#6aa8de", "outline": "#6aa8de", "label": "#2b323b", "text": "#e3e8ee"},
}
LIGHT = (0.4, -0.5, 0.77)
#: How near (px) a press must be to a handle to take it.
GRAB = 14
#: While turning, drawn exactly when that took at most this long (s), else the quick way; still, drawn at twice the size
#: (smooth edges) when once the size took at most STILL_COST.
MOVE_COST = 0.07
STILL_COST = 0.08
#: How long (ms) after the last turn, wheel or drag the view counts as still.
STILL_MS = 180
#: How much nearer (m) a door's or window's board is than its wall (it fills the wall's hole).
BOARD_BIAS = 0.03


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _inside(x: float, y: float, ring: Sequence) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        a, b = ring[i], ring[j]
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
        j = i
    return inside


class BuildingView(QWidget):
    """A building's faces, turned with the mouse; with handles to drag when `editable`."""

    #: The model changed by a handle: "drag" while dragging, "done" when let go, "select" when an opening was chosen.
    edited = pyqtSignal(str)
    #: A double click on a wall: its edge and where along it (0–1).
    add_requested = pyqtSignal(int, float)

    def __init__(self, editable: bool = False, parent=None):
        super().__init__(parent)
        self.editable = editable
        self.yaw, self.pitch, self.dist = 35.0, 30.0, 120.0
        self.target = [0.0, 0.0, 5.0]
        self.model: Optional[b3.Model] = None
        self.made: Optional[bs.Made] = None
        #: The faces drawn ({"kind", "rings", "holes"?}) and the outline on the ground (local x, y).
        self.faces: list = []
        self.outline: list = []
        #: The opening chosen (its id).
        self.selected: Optional[str] = None
        self.empty_text = ""
        self.handles: list[dict] = []
        self.drag: Optional[dict] = None
        #: The faces' version (each set_faces / set_model), the exact picture drawn and its key, the faces cut into
        #: triangles (per version and palette), and how long the last exact picture at its size took (s).
        self._version = 0
        self._picture: Optional[QImage] = None
        self._picture_key: Optional[tuple] = None
        self._scene_key: Optional[tuple] = None
        self._scene: Optional[tuple] = None
        self.cost: Optional[float] = None
        self._still = QTimer(self)
        self._still.setSingleShot(True)
        self._still.setInterval(STILL_MS)
        self._still.timeout.connect(self.update)
        self.setMouseTracking(True)
        self.setMinimumSize(160, 120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    # ---- what is shown -------------------------------------------------------------------------

    def set_model(self, model: Optional[b3.Model], made: Optional[bs.Made], fit: bool = False) -> None:
        """The building being edited and the shape made from it."""
        self.model, self.made = model, made
        self.faces = [f for f in made.faces if f["kind"] != "floor"] if made is not None else []
        self.outline = list(model.outer) if model is not None else []
        self._version += 1
        if fit:
            self.fit()
        self.update()

    def set_faces(self, faces: Sequence, outline: Sequence, fit: bool = False, empty_text: str = "") -> None:
        """Faces to show as they are (the dock's 「立体」)."""
        self.model, self.made = None, None
        self.faces = list(faces)
        self.outline = list(outline)
        self.empty_text = empty_text
        self._version += 1
        self.cost = None
        if fit:
            self.fit()
        self.update()

    def fit(self) -> None:
        pts = [p for f in self.faces for p in f["rings"][0]]
        xy = [p[:2] for p in pts] or [tuple(p[:2]) for p in self.outline]
        if not xy:
            return
        lo = (min(p[0] for p in xy), min(p[1] for p in xy))
        hi = (max(p[0] for p in xy), max(p[1] for p in xy))
        top = max([p[2] for p in pts] or [0.0])
        self.target = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, top / 3]
        self.dist = max(30.0, math.hypot(hi[0] - lo[0], hi[1] - lo[1], top) * 1.45)

    def look(self, kind: str) -> None:
        """「上から」「横から」「斜め」."""
        if kind == "top":
            self.pitch = 89.0
        elif kind == "side":
            self.pitch = 4.0
            frame = (self.made.frame if self.made is not None else None) or (bs.frame_of(self.outline) if len(self.outline) >= 3 else None)
            if frame is not None:
                n = frame.n
                self.yaw = math.degrees(math.atan2(-n[0], -n[1]))
        else:
            self.pitch, self.yaw = 30.0, 35.0
        self.fit()
        self.update()

    def facing_edge(self) -> int:
        """The wall that faces the camera most (a door added with 「開口部を追加」 goes there)."""
        if self.model is None:
            return 0
        cam = self.camera()
        best, score = 0, -math.inf
        for i in range(len(self.model.outer)):
            _p, _q, length, _e, n = self.model.wall(i)
            d = -(n[0] * cam["f"][0] + n[1] * cam["f"][1]) * length
            if d > score:
                best, score = i, d
        return best

    # ---- the camera ----------------------------------------------------------------------------

    def camera(self) -> dict:
        w, h = max(1, self.width()), max(1, self.height())
        cp, sp = math.cos(math.radians(self.pitch)), math.sin(math.radians(self.pitch))
        sy, cy = math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))
        t = self.target
        eye = (t[0] - self.dist * cp * sy, t[1] - self.dist * cp * cy, t[2] + self.dist * sp)
        f = tuple((t[i] - eye[i]) / self.dist for i in range(3))
        r = (f[1], -f[0], 0.0)
        rl = math.hypot(r[0], r[1]) or 1.0
        r = (r[0] / rl, r[1] / rl, 0.0)
        u = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
        return {"eye": eye, "f": f, "r": r, "u": u, "fpx": min(w, h) * 1.25, "w": w, "h": h}

    @staticmethod
    def project(p, cam) -> Optional[tuple]:
        d = (p[0] - cam["eye"][0], p[1] - cam["eye"][1], p[2] - cam["eye"][2])
        zc = _dot(d, cam["f"])
        if zc < 0.5:
            return None
        return (cam["w"] / 2 + _dot(d, cam["r"]) * cam["fpx"] / zc, cam["h"] / 2 - _dot(d, cam["u"]) * cam["fpx"] / zc, zc)

    def hit_plane(self, x: float, y: float, point, normal) -> Optional[tuple]:
        """Where the ray under (x, y) meets a plane (a point on it and its normal)."""
        cam = self.camera()
        dx, dy = (x - cam["w"] / 2) / cam["fpx"], -(y - cam["h"] / 2) / cam["fpx"]
        d = [cam["f"][i] + cam["r"][i] * dx + cam["u"][i] * dy for i in range(3)]
        length = math.sqrt(_dot(d, d)) or 1.0
        d = [v / length for v in d]
        den = _dot(d, normal)
        if abs(den) < 1e-6:
            return None
        eye = cam["eye"]
        t = ((point[0] - eye[0]) * normal[0] + (point[1] - eye[1]) * normal[1] + (point[2] - eye[2]) * normal[2]) / den
        if t <= 0:
            return None
        return eye[0] + d[0] * t, eye[1] + d[1] * t, eye[2] + d[2] * t

    # ---- the handles ---------------------------------------------------------------------------

    def make_handles(self, cam) -> list[dict]:
        m, made = self.model, self.made
        if not self.editable or m is None or made is None:
            return []
        out: list[dict] = []
        roofs = [p for f in made.faces if f["kind"] == "roof" for p in f["rings"][0]]
        if not roofs:
            return out
        top = max(p[2] for p in roofs)
        low = min(p[2] for p in roofs)
        tops = [p for p in roofs if p[2] >= top - 0.01]
        out.append({"key": "ridge", "p": tuple(sum(p[i] for p in tops) / len(tops) for i in range(3)),
                    "label": f"棟 {m.height:.1f} m"})
        if made.shape != "flat":
            best = None
            for p in (p for p in roofs if p[2] <= low + 0.01):
                q = self.project(p, cam)
                if q is not None and (best is None or q[2] < best[1][2]):
                    best = (p, q)
            if best is not None:
                out.append({"key": "eave", "p": best[0], "label": f"軒 {m.eave_used:.1f} m"})
            frame = made.frame
            if frame is not None and made.shape != "pyramidal":
                az = m.direction if m.direction is not None else m.auto_direction(made)
                if made.slope is not None:
                    up, s0, s1 = made.slope
                    way, reach, z = (-up[0], -up[1]), (s1 - s0) / 2 + 4, m.eave_used
                else:
                    way, reach, z = frame.a, frame.hu + max(4.0, frame.hu * 0.12), m.height
                c = frame.c
                ends = [(c[0] + way[0] * reach * s, c[1] + way[1] * reach * s, z) for s in (1, -1)]
                if made.slope is not None:
                    end = ends[0]
                else:
                    seen = [(p, self.project(p, cam)) for p in ends]
                    seen = [x for x in seen if x[1] is not None]
                    # The far end: clear of the doors and the eaves' handle in front.
                    end = max(seen, key=lambda x: x[1][2])[0] if seen else None
                if end is not None:
                    what = "下る向き" if made.slope is not None else "棟の向き"
                    auto = "（自動）" if m.direction is None else ""
                    out.append({"key": "dir", "p": end, "centre": (c[0], c[1], z), "ring": True,
                                "label": f"{what} {round(az or 0) % 360}°{auto}"})
        for pl in made.placed:
            o = m.find(pl.id)
            # Not on a wall turned away (its handles would show through the building).
            if o is None or pl.normal[0] * cam["f"][0] + pl.normal[1] * cam["f"][1] > 0.02:
                continue
            mid = ((pl.a[0] + pl.b[0]) / 2, (pl.a[1] + pl.b[1]) / 2)
            chosen = o.id == self.selected
            out.append({"key": "o-move", "id": o.id, "p": (mid[0], mid[1], (pl.bottom_z + pl.top_z) / 2), "square": True,
                        "label": f"{m.label(o)} 幅 {o.width:.1f} m" if chosen else ""})
            if chosen:
                z = (pl.bottom_z + pl.top_z) / 2
                out.append({"key": "o-width", "id": o.id, "p": (pl.a[0], pl.a[1], z), "square": True, "small": True})
                out.append({"key": "o-width", "id": o.id, "p": (pl.b[0], pl.b[1], z), "square": True, "small": True})
                out.append({"key": "o-top", "id": o.id, "p": (mid[0], mid[1], pl.top_z), "square": True, "small": True,
                            "dragged": f"上端 {o.top:.1f} m"})
                out.append({"key": "o-bottom", "id": o.id, "p": (mid[0], mid[1], pl.bottom_z), "square": True, "small": True,
                            "dragged": f"下端 {o.bottom:.1f} m"})
        return out

    def handle_at(self, x: float, y: float) -> Optional[dict]:
        best = None
        for h in self.handles:
            d = math.hypot(h["s"][0] - x, h["s"][1] - y)
            if d < GRAB and (best is None or d < best[0]):
                best = (d, h)
        return best[1] if best else None

    def along_wall(self, edge: int, x: float, y: float) -> Optional[tuple]:
        """Where the pointer is on a wall's plane: along it from its start (m), its height, and the wall."""
        wall = self.model.wall(edge)
        p, _q, _length, e, n = wall
        hit = self.hit_plane(x, y, (p[0], p[1], 0.0), (n[0], n[1], 0.0))
        if hit is None:
            return None
        return (hit[0] - p[0]) * e[0] + (hit[1] - p[1]) * e[1], hit[2], wall

    def apply_handle(self, h: dict, x: float, y: float) -> None:
        m = self.model
        cam = self.camera()
        if h["key"] in ("ridge", "eave"):
            nh = (cam["f"][0], cam["f"][1])
            length = math.hypot(*nh) or 1.0
            hit = self.hit_plane(x, y, h["p"], (nh[0] / length, nh[1] / length, 0.0))
            if hit is None:
                return
            if h["key"] == "ridge":
                m.set_height(b3.round1(_clamp(hit[2], b3.LOWEST, 150.0)))
            else:
                m.set_eave(b3.round1(hit[2]))
        elif h["key"] == "dir":
            c = h["centre"]
            hit = self.hit_plane(x, y, c, (0.0, 0.0, 1.0))
            if hit is None:
                return
            span = 360 if self.made is not None and self.made.slope is not None else 180
            az = math.degrees(math.atan2(hit[0] - c[0], hit[1] - c[1])) % span
            if span == 180 and self.drag.get("flip"):
                az = (az + 180) % 180
            for i in range(len(m.outer)):
                for e in (m.edge_azimuth(i), (m.edge_azimuth(i) + 90) % 360):
                    t = e % span
                    if min(abs(az - t), span - abs(az - t)) < 4:
                        az = t
                        break
            m.direction = float(round(az) % span)
        else:
            o = m.find(h.get("id"))
            if o is None:
                return
            got = self.along_wall(o.edge, x, y)
            if got is None:
                return
            s, z, (_p, _q, length, _e, _n) = got
            if h["key"] == "o-move":
                half = o.width / 2
                o.t = _clamp((s - self.drag.get("offset", 0.0)) / length, half / length, 1 - half / length)
            elif h["key"] == "o-width":
                o.width = b3.round1(_clamp(2 * abs(s - o.t * length), 0.5, max(0.5, length - 0.2)))
                half = o.width / 2 / length
                o.t = _clamp(o.t, half, 1 - half)
            elif h["key"] == "o-top":
                o.top = b3.round1(_clamp(z, o.bottom + 0.3, m.height))
            elif h["key"] == "o-bottom":
                o.bottom = b3.round1(_clamp(z, 0.0, o.top - 0.3))
        self.edited.emit("drag")

    # ---- events --------------------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        x, y = event.pos().x(), event.pos().y()
        h = self.handle_at(x, y) if self.editable and event.button() == Qt.MouseButton.LeftButton else None
        if h is not None:
            drag = {"h": h}
            if h["key"] == "o-move":
                self.selected = h["id"]
                o = self.model.find(h["id"])
                got = self.along_wall(o.edge, x, y) if o is not None else None
                drag["offset"] = got[0] - o.t * got[2][2] if got else 0.0
                self.edited.emit("select")
            if h["key"] == "dir" and self.made is not None and self.made.slope is None:
                c = h["centre"]
                drag["flip"] = math.degrees(math.atan2(h["p"][0] - c[0], h["p"][1] - c[1])) % 360 >= 180
            self.drag = drag
        else:
            pan = event.button() == Qt.MouseButton.RightButton or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.drag = {"mode": "pan" if pan else "turn", "x": x, "y": y, "yaw": self.yaw, "pitch": self.pitch, "target": list(self.target)}
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        x, y = event.pos().x(), event.pos().y()
        if self.drag is None:
            h = self.handle_at(x, y) if self.editable else None
            if h is None:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            elif h["key"] == "dir":
                self.setCursor(Qt.CursorShape.CrossCursor)
            elif h.get("square"):
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            return
        self._still.start()
        if "h" in self.drag:
            self.apply_handle(self.drag["h"], x, y)
            return
        dx, dy = x - self.drag["x"], y - self.drag["y"]
        if self.drag["mode"] == "turn":
            self.yaw = self.drag["yaw"] - dx * 0.4
            self.pitch = _clamp(self.drag["pitch"] + dy * 0.3, 2.0, 89.0)
        else:
            k = self.dist / (min(self.width(), self.height()) * 1.25)
            sy, cy = math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))
            t = self.drag["target"]
            self.target = [t[0] - (dx * cy - dy * sy) * k, t[1] - (-dx * sy - dy * cy) * k, t[2]]
        self.update()

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        done = self.drag is not None and "h" in self.drag
        self.drag = None
        self._still.start()
        if done:
            self.edited.emit("done")
        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        steps = event.angleDelta().y() / 120.0
        self.dist = _clamp(self.dist * math.exp(-steps * 0.15), 10.0, 900.0)
        self._still.start()
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if not self.editable or self.model is None or self.made is None:
            return
        x, y = event.pos().x(), event.pos().y()
        cam = self.camera()
        best = None
        for f in self.made.faces:
            if f["kind"] != "wall" or f.get("ring", 0) != 0:
                continue
            ring = [self.project(p, cam) for p in f["rings"][0]]
            if any(p is None for p in ring) or not _inside(x, y, ring):
                continue
            depth = sum(p[2] for p in ring) / len(ring)
            if best is None or depth < best[1]:
                best = (f["edge"], depth)
        if best is None:
            return
        got = self.along_wall(best[0], x, y)
        if got is None:
            return
        self.add_requested.emit(best[0], _clamp(got[0] / got[2][2], 0.05, 0.95))

    # ---- drawing -------------------------------------------------------------------------------

    def colors(self) -> dict:
        return COLORS["dark" if self.palette().window().color().lightness() < 128 else "light"]

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors()
        painter.fillRect(self.rect(), QColor(c["bg"]))
        cam = self.camera()
        if not self.faces and not self.outline:
            painter.setPen(QColor(c["text"]))
            painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.empty_text)
            self.handles = []
            painter.end()
            return
        self._ground(painter, cam, c)
        picture = self.exact_picture(cam, c) if self.faces else None
        if picture is not None:
            painter.drawImage(QPointF(0, 0), picture)
            self._chosen(painter, cam, c)
        else:
            self._faces(painter, cam, c)
        self.handles = [dict(h, s=s) for h in self.make_handles(cam) for s in [self.project(h["p"], cam)] if s is not None]
        self._handles(painter, cam, c)
        if self.empty_text and not self.faces:
            painter.setPen(QColor(c["text"]))
            painter.drawText(self.rect().adjusted(8, 8, -8, -8), int(Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap), self.empty_text)
        painter.end()

    def _ground(self, painter: QPainter, cam: dict, c: dict) -> None:
        radius = max([math.hypot(p[0] - self.target[0], p[1] - self.target[1]) for p in self.outline] or [20.0])
        radius = math.ceil((radius + 10) / 10) * 10
        cx, cy = round(self.target[0] / 10) * 10, round(self.target[1] / 10) * 10
        painter.setPen(QPen(c["grid"], 1))
        k = -radius
        while k <= radius:
            for a, b in (((cx + k, cy - radius, 0), (cx + k, cy + radius, 0)), ((cx - radius, cy + k, 0), (cx + radius, cy + k, 0))):
                pa, pb = self.project(a, cam), self.project(b, cam)
                if pa and pb:
                    painter.drawLine(QPointF(pa[0], pa[1]), QPointF(pb[0], pb[1]))
            k += 10
        n0 = self.project((cx - radius + 4, cy - radius + 4, 0), cam)
        n1 = self.project((cx - radius + 4, cy - radius + 14, 0), cam)
        if n0 and n1:
            painter.setPen(QPen(QColor(c["north"]), 2))
            painter.drawLine(QPointF(n0[0], n0[1]), QPointF(n1[0], n1[1]))
            font = QFont(painter.font())
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(QPointF(n1[0] + 4, n1[1]), "北")
            painter.setFont(self.font())
        if len(self.outline) >= 3:
            ring = [self.project((p[0], p[1], 0.0), cam) for p in self.outline]
            if all(ring):
                pen = QPen(QColor(c["outline"]), 1.5, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolygon(QPolygonF([QPointF(p[0], p[1]) for p in ring]))

    def _faces(self, painter: QPainter, cam: dict, c: dict) -> None:
        listed = []
        for f in self.faces:
            ring = f["rings"][0]
            if len(ring) < 3:
                continue
            centre = [sum(p[i] for p in ring) / len(ring) for i in range(3)]
            depth = _dot([centre[i] - cam["eye"][i] for i in range(3)], cam["f"])
            if depth > 0.5:
                listed.append((depth, f))
        listed.sort(key=lambda x: -x[0])
        states = {o.id: o.state for o in self.model.openings} if self.model is not None else {}
        for _depth, f in listed:
            rings = [[self.project(p, cam) for p in r] for r in f["rings"]]
            if any(p is None for r in rings for p in r):
                continue
            n = bs.newell(f["rings"][0])
            shade = 0.58 + 0.42 * abs(_dot(n, LIGHT))
            base = self.base_color(f, c)
            fill = QColor(int(base.red() * shade), int(base.green() * shade), int(base.blue() * shade))
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for r in rings:
                path.addPolygon(QPolygonF([QPointF(p[0], p[1]) for p in r]))
                path.closeSubpath()
            painter.setPen(QPen(QColor(30, 30, 30, 90), 1))
            painter.setBrush(fill)
            painter.drawPath(path)
            for k, hole_id in enumerate(f.get("holes") or []):
                if k + 1 >= len(rings):
                    break
                poly = QPolygonF([QPointF(p[0], p[1]) for p in rings[k + 1]])
                state = states.get(hole_id)
                if state == "閉":
                    painter.setBrush(QColor(int(base.red() * shade * 0.72), int(base.green() * shade * 0.72), int(base.blue() * shade * 0.72)))
                    painter.setPen(QPen(QColor(30, 30, 30, 140), 1))
                else:
                    hole = QColor(c["hole"])
                    hole.setAlpha(225)
                    painter.setBrush(hole)
                    painter.setPen(QPen(QColor(255, 255, 255, 180), 1, Qt.PenStyle.DashLine) if state == "不明"
                                   else QPen(QColor(30, 30, 30, 140), 1))
                painter.drawPolygon(poly)
                if self.editable and hole_id == self.selected:
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(QColor(c["accent"]), 2.5))
                    painter.drawPolygon(poly)

    def base_color(self, f: dict, c: dict) -> QColor:
        """A face's colour before shading: by its kind; a door's or window's board by its state and kind."""
        if f["kind"] == "opening":
            return self.board_color(f.get("what", ""), f.get("state", ""), c)
        return QColor(c.get(f["kind"]) or c["wall"])

    def board_color(self, what: str, state: str, c: dict) -> QColor:
        """An opening's board: open, the dark of a hole; else a window's glass, a door's brown, the wall's darker for the rest."""
        if state == b3.sd.OPEN:
            return QColor(c["hole"])
        if what == "窓":
            return QColor(c["glass"])
        if what == "扉":
            return QColor(c["door"])
        wall = QColor(c["wall"])
        return QColor(int(wall.red() * 0.72), int(wall.green() * 0.72), int(wall.blue() * 0.72))

    # ---- the exact picture ---------------------------------------------------------------------

    def moving(self) -> bool:
        """Being turned, wheeled or dragged (or just let go)."""
        return self.drag is not None or self._still.isActive()

    def scene(self, c: dict) -> tuple:
        """The faces to draw exactly (the holes of the faces made from the numbers as boards), their shaded colours and nearness, cut into triangles."""
        key = (self._version, id(c))
        if self._scene_key == key and self._scene is not None:
            return self._scene
        faces, colors, bias = [], [], []
        what = {o.id: o.kind for o in self.model.openings} if self.model is not None else {}
        states = {o.id: o.state for o in self.model.openings} if self.model is not None else {}
        for f in self.faces:
            rings = f["rings"]
            if not rings or len(rings[0]) < 3:
                continue
            n = bs.newell(rings[0])
            shade = 0.58 + 0.42 * abs(_dot(n, LIGHT))
            base = self.base_color(f, c)
            faces.append({"rings": rings})
            colors.append((base.red() * shade, base.green() * shade, base.blue() * shade))
            bias.append(BOARD_BIAS if f["kind"] == "opening" else 0.0)
            for k, hole_id in enumerate(f.get("holes") or []):
                if k + 1 >= len(rings):
                    break
                board = self.board_color(what.get(hole_id, ""), states.get(hole_id, ""), c)
                faces.append({"rings": [rings[k + 1]]})
                colors.append((board.red() * shade, board.green() * shade, board.blue() * shade))
                bias.append(BOARD_BIAS)
        self._scene_key, self._scene = key, (faces, colors, bias, zb.triangles_of(faces))
        return self._scene

    def exact_picture(self, cam: dict, c: dict) -> Optional[QImage]:
        """
        The faces drawn pixel by pixel (None: drawn the quick way, while
        moving when that takes long): once at the size to know how long it
        takes, and still and quick enough at twice the size (smooth).
        """
        moving = self.moving()
        if moving and self.cost is not None and self.cost > MOVE_COST:
            return None
        ratio = max(1.0, float(self.devicePixelRatioF()))
        twice = not moving and self.cost is not None and self.cost <= STILL_COST
        key = (self._version, id(c), round(self.yaw, 4), round(self.pitch, 4), round(self.dist, 4), tuple(round(t, 4) for t in self.target),
               cam["w"], cam["h"], ratio, twice)
        if key == self._picture_key and self._picture is not None:
            return self._picture
        faces, colors, bias, triangles = self.scene(c)
        seen = dict(cam, w=int(round(cam["w"] * ratio)), h=int(round(cam["h"] * ratio)), fpx=cam["fpx"] * ratio)
        start = time.perf_counter()
        drawn = zb.render(faces, colors, seen, scale=2 if twice else 1, bias=bias, triangles=triangles)
        if not twice:
            self.cost = time.perf_counter() - start
            if not moving and self.cost <= STILL_COST:
                # Quick enough: smooth at once (the first picture only told how long it takes).
                drawn = zb.render(faces, colors, seen, scale=2, bias=bias, triangles=triangles)
                key = key[:-1] + (True,)
        h, w = drawn.rgba.shape[:2]
        picture = QImage(drawn.rgba.tobytes(), w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()
        picture.setDevicePixelRatio(ratio)
        self._picture_key, self._picture = key, picture
        return picture

    def _chosen(self, painter: QPainter, cam: dict, c: dict) -> None:
        """The opening chosen (in 「立体の編集」), outlined over the exact picture."""
        if not self.editable or not self.selected:
            return
        for f in self.faces:
            holes = f.get("holes") or []
            if self.selected not in holes:
                continue
            k = holes.index(self.selected) + 1
            if k >= len(f["rings"]):
                continue
            ring = [self.project(p, cam) for p in f["rings"][k]]
            if any(p is None for p in ring):
                continue
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(c["accent"]), 2.5))
            painter.drawPolygon(QPolygonF([QPointF(p[0], p[1]) for p in ring]))

    def _handles(self, painter: QPainter, cam: dict, c: dict) -> None:
        fm = QFontMetrics(self.font())
        for h in self.handles:
            s = h["s"]
            if h.get("ring"):
                centre = self.project(h["centre"], cam)
                if centre:
                    painter.setPen(QPen(QColor(c["handle"]), 1.5, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(centre[0], centre[1]), QPointF(s[0], s[1]))
            active = self.drag is not None and self.drag.get("h") is not None and self.drag["h"]["key"] == h["key"] \
                and self.drag["h"].get("id") == h.get("id")
            rad = 5 if h.get("small") else 7
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.setBrush(QColor(c["handle"]))
            if h.get("square"):
                painter.drawRect(QRectF(s[0] - rad, s[1] - rad, rad * 2, rad * 2))
            else:
                r = rad + (2 if active else 0)
                painter.drawEllipse(QPointF(s[0], s[1]), r, r)
            if h["key"] == "dir":
                painter.setPen(QColor("#ffffff"))
                painter.drawText(QRectF(s[0] - rad, s[1] - rad, rad * 2, rad * 2), int(Qt.AlignmentFlag.AlignCenter), "↻")
            label = h.get("dragged") if active else h.get("label")
            if label:
                w = fm.horizontalAdvance(label) + 10
                x = min(s[0] + 12, self.width() - w - 4)
                y = s[1] - 24
                box = QRectF(x, y, w, fm.height() + 4)
                back = QColor(c["label"])
                back.setAlpha(235)
                painter.setPen(QPen(QColor(c["grid"]).darker(150), 1))
                painter.setBrush(back)
                painter.drawRect(box)
                painter.setPen(QColor(c["text"]))
                painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)
