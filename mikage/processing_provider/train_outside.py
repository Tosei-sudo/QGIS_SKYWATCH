"""
「AI 学習（物体検出）」 by a trainer another plugin brings (qgis_io/outside_trainers.py): the same images,
records and datasets as the tool's own training, written as files (qgis_io/train_files.py), trained in the
other plugin, and its ONNX file given the classes' names and the history as the tool's own models have them.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np
from qgis.core import QgsProcessingException
from qgis.PyQt.QtCore import QCoreApplication

from ..core.ai.api import (
    MODEL_FORMAT, MODEL_KEY, DatasetError, InputSpec, TrainOptions, TrainRun, class_order, history_entry, names_text, read_meta, training_state,
    with_meta,
)
from ..qgis_io.ai_io import grid_of, render_rgba
from ..qgis_io.ai_runtime import AiError
from ..qgis_io.dataset_io import image_grid, open_image, whole_image
from ..qgis_io.outside_trainers import trainer_of
from ..qgis_io.tasks import error_text
from ..qgis_io.train_files import TileFolder, Turned, turned_labels, turned_rows
from ..qgis_io.train_io import unsure_shapes


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


@dataclass
class Plan:
    """What is to be trained: by whom, from which model on, with which classes."""
    trainer: object
    tile: int
    size: str
    classes: list[str]
    base: str = ""
    history: list = field(default_factory=list)
    new: list[str] = field(default_factory=list)


def state_of_model(path: str) -> Optional[dict]:
    """What the model at `path` says of its training here; None for another model (or none)."""
    try:
        with open(path, "rb") as f:
            return training_state(read_meta(f.read()))
    except Exception:  # noqa: BLE001 (not a model: said by whoever reads it to train it)
        return None


def trainer_for(chosen: Optional[object], base: str) -> Optional[object]:
    """
    The trainer to use (None: the tool's own training): the one that made `base` when a model is trained
    further, whatever the network chosen, as the tool's own networks are; else the one chosen.
    """
    if not base:
        return chosen
    arch = ((state_of_model(base) or {}).get("arch") or {}).get("name", "")
    made_by = trainer_of(arch) if arch else None
    if made_by is None and chosen is not None:
        raise QgsProcessingException(tr("追加学習の元のモデルは「{net}」で学習したものではない。元のモデルを空にするか、元と同じネットワークを選択").format(
            net=chosen.label))
    return made_by


def check(trainer, bands: list, base: str) -> None:
    """Refuses what the trainer cannot do, before anything is read."""
    problem = trainer.problem()
    if problem:
        raise QgsProcessingException(tr("「{net}」は使用不可: {why}").format(net=trainer.label, why=problem))
    if bands:
        raise QgsProcessingException(tr("「{net}」の学習は表示と同じ（RGB）画像のみ。バンドの欄を空にして実行").format(net=trainer.label))
    if base and not trainer.continues(base):
        raise QgsProcessingException(tr("追加学習に必要なファイルが元のモデルの隣になし（学習時に保存された {name}）").format(
            name=os.path.splitext(os.path.basename(base))[0] + ".pt"))


def plan(trainer, base: str, tile: int, size: str, found: list, taxonomy, feedback) -> Plan:
    if base:
        state = state_of_model(base) or {}
        known = [str(c) for c in state.get("classes", [])]
        classes = class_order(found, taxonomy, known)
        out = Plan(trainer, int(state.get("tile", 0)) or trainer.tiles[0], (state.get("arch") or {}).get("size", size), classes, base,
                   list(state.get("history", [])), [c for c in classes if c not in known])
        if tile != out.tile:
            feedback.pushInfo(tr("入力の大きさは元のモデルの {t} 画素を維持").format(t=out.tile))
        feedback.pushInfo(tr("追加学習: {base}（{n} クラス{new}）").format(
            base=os.path.basename(base), n=len(classes), new=tr("、新しいクラス {c}").format(c="・".join(out.new)) if out.new else ""))
        return out
    fits = tile if tile in trainer.tiles else next((t for t in sorted(trainer.tiles) if t >= tile), max(trainer.tiles))
    if fits != tile:
        feedback.pushInfo(tr("入力の大きさ: {was} → {t} 画素（このネットワークは {all}）").format(was=tile, t=fits, all="・".join(map(str, trainer.tiles))))
    return Plan(trainer, fits, size, class_order(found, taxonomy))


@dataclass
class Outcome:
    """What the training gave, as the tool's own gives it."""
    stopped: bool
    accuracy: str
    #: (image, grid, objects as turned rectangles) of each image, for 「学習に使用した枠」.
    boxes: list


class OutsideTraining:
    """
    One run. `images`: the map's images (the layer's copy, what TrainAlgorithm knows of it); `labels_of(image)`
    gives what reads their labels in a grid's pixels, the objects as turned rectangles.
    """

    def __init__(self, images: list[tuple], labels_of: Callable, plan_: Plan, options: TrainOptions, context, feedback, depth: int,
                 pixel_size: float):
        self.images, self.labels_of, self.plan, self.options = images, labels_of, plan_, options
        self.context, self.feedback, self.depth, self.pixel_size = context, feedback, depth, pixel_size
        self.counts: dict[str, int] = {}
        self.names: list[str] = []
        self.boxes: list = []

    def run(self, external, source: str, path: str) -> Optional[Outcome]:
        """Trains and writes the model to `path`; None when stopped before there was anything to keep."""
        folder = tempfile.mkdtemp(prefix="mikage_train_")
        try:
            return self._run(external, source, path, folder)
        finally:
            self.images = []  # (the layers' copies: a refused run lives on in QGIS's exception until exit, after GDAL)
            # (the images are the person's work: they never stay behind, also where the log is told of)
            for kind in ("images", "labels"):
                shutil.rmtree(os.path.join(folder, kind), ignore_errors=True)
            if not self._failed:
                shutil.rmtree(folder, ignore_errors=True)

    #: The training itself failed: its folder stays, with its log.
    _failed = False

    def _run(self, external, source: str, path: str, folder: str) -> Optional[Outcome]:
        feedback, p = self.feedback, self.plan
        feedback.pushInfo(tr("クラス: {c}").format(c="・".join(p.classes)))
        feedback.pushInfo(tr("ネットワーク: {net}").format(net=p.trainer.label))
        feedback.pushInfo(tr("入力: 表示と同じ（RGB）・{t}×{t} 画素").format(t=p.tile))
        tiles = TileFolder(folder, p.tile, self.context, np.random.default_rng(self.options.seed))
        refused = ""
        try:
            self._write_images(tiles, external)
        except Exception as error:  # noqa: BLE001 (raised again below, without the frames that hold a layer)
            refused = error_text(error)
        if refused:
            raise QgsProcessingException(refused)
        if feedback.isCanceled():
            return None
        if not any(self.counts.values()):
            raise QgsProcessingException(tr("学習可能な範囲なし。観測記録なら、記録した画像（同じ画像 ID）を指定"))
        train, held = tiles.divide(self.options.validation)
        feedback.pushInfo(tr("学習 {t} 範囲・検証 {c} 範囲（場所で分割）・{e} エポック").format(t=train, c=held, e=self.options.epochs))
        job = {"folder": folder, "out": path, "base": p.base, "size": p.size, "classes": len(p.classes), "epochs": self.options.epochs,
               "tile": p.tile, "batch": self.options.batch, "lr": self.options.lr, "seed": self.options.seed}
        try:
            result = p.trainer.train(job, self._progress, feedback.pushInfo, feedback.isCanceled)
        except Exception as error:  # noqa: BLE001 (the other plugin's: its text is for the person)
            self._failed = True
            raise QgsProcessingException(tr("学習に失敗: {e}").format(e=error_text(error)))
        return self._finish(result, path, source)

    def _progress(self, text: str, done: float) -> None:
        self.feedback.setProgressText(text)
        self.feedback.setProgress(10 + 88 * done)

    def _write_images(self, tiles: TileFolder, external) -> None:
        """Every image's tiles into the folder: the map's, then the datasets'."""
        feedback, classes, context = self.feedback, self.plan.classes, self.context
        total = len(self.images) + len(external.images)
        for i, (layer, image) in enumerate(self.images):
            if feedback.isCanceled():
                return
            feedback.setProgressText(tr("画像を書き出し中… {name}").format(name=image["name"]))
            try:
                grid = grid_of(image["extent"], image["pixel"])
            except AiError as error:
                raise QgsProcessingException(tr("{name}: {e}").format(name=image["name"], e=error))
            objects, areas, hard, blank = self.labels_of(image)(grid, classes)
            self._add(tiles, layer, image, grid, objects, areas, hard, blank)
            feedback.setProgress(10 * (i + 1) / total)
        for i, item in enumerate(external.images):
            if feedback.isCanceled():
                return
            feedback.setProgressText(tr("画像を書き出し中… {name}").format(name=item.name))
            try:
                layer = open_image(item.item.image)
                native, grid = image_grid(layer, self.pixel_size)
            except (DatasetError, AiError) as error:
                feedback.pushWarning(tr("{name}: {e}（除外）").format(name=item.name, e=error))
                continue
            image = {"name": item.name, "crs": layer.crs(), "pixel": grid.size_x, "background": True}
            if item.labels is not None:
                objects = turned_labels(item.labels.labels, grid, layer.crs(), context, classes, None)
                blank = unsure_shapes(item.labels.unsure, grid, layer.crs(), context, None)
            else:
                objects, blank = turned_rows(item.boxes, native, grid, classes), []
            self._add(tiles, layer, image, grid, objects, [whole_image(grid)], [], blank)
            del layer
            feedback.setProgress(10 * (len(self.images) + i + 1) / total)

    def _add(self, tiles: TileFolder, layer, image: dict, grid, objects: list[Turned], areas: list, hard: list, blank: list) -> None:
        feedback, name = self.feedback, image["name"]
        if not objects and not image.get("background") and not hard:
            feedback.pushWarning(tr("{name}: 物体なし（この画像の記録・地物なし）").format(name=name))
            return
        read: Callable = lambda extent, w, h: render_rgba(layer, extent, w, h, image["crs"], self.context)  # noqa: E731
        done = tiles.add(read, grid, image["crs"], name, objects, areas, hard, blank, feedback.isCanceled)
        if done.too_big:
            feedback.pushWarning(tr("{name}: 入力より大きな物体 {n} 件を除外（画素を大きく、または入力を大きく）").format(name=name, n=done.too_big))
        feedback.pushInfo(tr("{name}: 物体 {objects} 件・範囲 {windows}（背景のみ {neg}）・画素 {px:g}").format(
            name=name, objects=len(done.objects), windows=done.tiles, neg=done.negatives + done.hard, px=image["pixel"]))
        if done.hard:
            feedback.pushInfo(tr("{name}: 誤検出として確認した {n} 件の周囲を背景として学習").format(name=name, n=done.hard))
        for o in done.objects:
            cls = self.plan.classes[o.cls]
            self.counts[cls] = self.counts.get(cls, 0) + 1
        self.names.append(name)
        if image["crs"].isValid():
            self.boxes.append((image, grid, done.objects))

    def _finish(self, result: dict, path: str, source: str) -> Optional[Outcome]:
        """The model's own words written into it, and what is told of it."""
        p, feedback = self.plan, self.feedback
        if result["stopped"] and not result["epochs"]:
            return None
        if result["stopped"]:
            feedback.pushWarning(tr("中止。エポック {n} までの学習結果を保存").format(n=result["epochs"]))
        run = TrainRun(epochs=result["epochs"], seconds=float(result.get("seconds") or 0), stopped=result["stopped"])
        entry = history_entry(run, self.names, self.counts, self.options, os.path.basename(p.base) if p.base else "", p.new)
        entry["options"].update({"tile": p.tile, **{k: result[k] for k in ("batch", "lr", "device") if k in result}})
        if result.get("loss") is not None:
            entry["loss"] = round(result["loss"], 4)
        entry["source"] = source
        best = result.get("best")
        if best:
            entry["check"] = {"mAP50": round(best["map50"], 3), "mAP50-95": round(best["map"], 3)}
        state = {"format": MODEL_FORMAT, "version": 1, "outside": p.trainer.label, "arch": {"name": p.trainer.key, "size": p.size},
                 "input": InputSpec().to_json(), "tile": p.tile, "classes": p.classes, "depth": self.depth, "history": [*p.history, entry]}
        meta = {"names": names_text(p.classes), "imgsz": f"[{p.tile}, {p.tile}]", "author": "mikage",
                "description": f"mikage で学習した物体検出モデル（{p.trainer.label}）", MODEL_KEY: json.dumps(state, ensure_ascii=False)}
        try:
            with open(path, "rb") as f:
                data = with_meta(f.read(), meta)
            with open(path, "wb") as f:
                f.write(data)
        except OSError as error:
            raise QgsProcessingException(tr("モデルの保存に失敗: {e}").format(e=error_text(error)))
        if best:
            feedback.pushInfo(tr("検証（エポック {e}）: mAP50 {m50:.3f}・mAP50-95 {m:.3f}").format(e=best["epoch"], m50=best["map50"], m=best["map"]))
        else:
            feedback.pushInfo(tr("検証なし（検証の前に中止、検証に使用する割合が 0、または範囲が少ない）"))
        accuracy = f"mAP50 {best['map50']:.3f}・mAP50-95 {best['map']:.3f}" if best else ""
        return Outcome(result["stopped"], accuracy, self.boxes)
