# -*- coding: utf-8 -*-
"""
MIKAGE「SAR シミュレーション」をサーバーで計算する Web ツール（ArcGIS Enterprise 11.3 / ArcGIS Pro 3.3）。

MIKAGE（QGIS）は建物と地形を読み、範囲を区画に分けて、区画ごとのジョブ（.zip）をこのツールへ
送る（アップロード → submitJob）。ツールは区画を計算して結果（.zip）を返すだけで、SDE や DEM は
読まない。計算は MIKAGE の mikage/core/sar_sim.py と同じもの（numpy だけ）。

公開のしかたは docs/arcgis-setup.md「SAR シミュレーションの Web ツールを公開する」。

- このフォルダを MIKAGE のリポジトリの中で開くと、mikage/core/sar_sim.py をこのファイルの横に
  コピーしてから読む（Web ツールとして共有すると、横の sar_sim.py もサーバーへ行く）。
  リポジトリの外に置くときは、sar_sim.py を手でこの横にコピーする。
- MIKAGE を新しくして sar_sim.py の VERSION が変わったら、Web ツールを公開し直す
  （版が違うと MIKAGE が「サーバーの計算の版が違う」と出す）。
"""
import os
import shutil
import sys

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
_IN_REPOSITORY = os.path.normpath(os.path.join(HERE, "..", "..", "..", "mikage", "core", "sar_sim.py"))
_BESIDE = os.path.join(HERE, "sar_sim.py")


def _same(a, b):
    with open(a, "rb") as f, open(b, "rb") as g:
        return f.read() == g.read()


if os.path.exists(_IN_REPOSITORY) and (not os.path.exists(_BESIDE) or not _same(_IN_REPOSITORY, _BESIDE)):
    shutil.copyfile(_IN_REPOSITORY, _BESIDE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import sar_sim  # noqa: E402


class Toolbox(object):
    def __init__(self):
        self.label = "MIKAGE SAR シミュレーション"
        self.alias = "mikagesarsim"
        self.tools = [SarSimulate]


class SarSimulate(object):
    def __init__(self):
        self.label = "SarSimulate"
        self.description = ("MIKAGE の SAR シミュレーションの区画を 1 つ計算する。入力は MIKAGE が作る区画のジョブ（.zip）、"
                            "出力はその区画の結果（.zip）。")
        self.canRunInBackground = True

    def getParameterInfo(self):
        job = arcpy.Parameter(displayName="区画のジョブ（.zip）", name="job", datatype="DEFile",
                              parameterType="Required", direction="Input")
        job.filter.list = ["zip"]
        result = arcpy.Parameter(displayName="結果（.zip）", name="result", datatype="DEFile",
                                 parameterType="Derived", direction="Output")
        return [job, result]

    def isLicensed(self):
        return True

    def execute(self, parameters, messages):
        path = parameters[0].valueAsText
        out = os.path.join(arcpy.env.scratchFolder, "sar_sim_result.zip")
        arcpy.SetProgressor("step", "SAR シミュレーション", 0, 100, 1)

        def progress(fraction, text):
            arcpy.SetProgressorLabel(text)
            arcpy.SetProgressorPosition(int(max(0.0, min(1.0, fraction)) * 100))

        arcpy.AddMessage(f"計算の版 {sar_sim.VERSION}、numpy {sar_sim.np.__version__}")
        try:
            part = sar_sim.serve(path, out, progress)
        except sar_sim.SarSimError as error:
            arcpy.AddError(f"エラー: {error}")
            raise arcpy.ExecuteError(str(error))
        except MemoryError:
            arcpy.AddError("エラー: サーバーのメモリーが足りない（区画を小さくするか、分解能を粗くする）")
            raise
        arcpy.AddMessage(f"光線 {part.rays:,} 本、{part.seconds:.1f} 秒")
        parameters[1].value = out
