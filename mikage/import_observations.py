"""
観測記録の取り込み（QGIS なし）: ほかの判読システムの観測記録を、規定形式の JSON
（mikage/resources/schemas/observation-import.schema.json）から MIKAGE の観測記録に書き込む。
Windows のタスクスケジューラから受け口のフォルダを定期的に取り込む（docs/observation-import/README.md）。

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" ^
        "%APPDATA%\\QGIS\\QGIS3\\profiles\\default\\python\\plugins\\mikage\\import_observations.py" ^
        --config "\\\\fileserver\\gis\\mikage\\config.json" --inbox "\\\\fileserver\\gis\\mikage\\inbox"

Python から呼ぶときは関数 import_observations（プラグインのフォルダの親を sys.path に入れて
`from mikage.import_observations import import_observations`）。

QGIS は起動しない（QGIS の Python を使うだけ。NumPy のある Python なら何でもよい）。
中身は mikage/core/observation_import_job.py と mikage/core/obs/external_import.py。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# The plugin's folder's parent, so `mikage` imports as a package (and not the plugin's folder itself:
# its sub-folders are not top-level modules).
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _HERE]
if os.path.dirname(_HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(_HERE))

from mikage.core.observation_import_job import import_observations, main  # noqa: E402

__all__ = ["import_observations", "main"]

if __name__ == "__main__":
    sys.exit(main())
