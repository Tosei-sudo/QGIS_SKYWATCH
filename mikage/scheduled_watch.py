"""
稼働の確認（QGIS なし）: ArcGIS・画像の取り込み・定期処理・軌道と予報が動いているかを確かめ、結果を共有フォルダに残し、止まったときと
戻ったときに開発者グループへメールを送る。表に書くのは停止のチケットだけで、自動の再起動はしない。1 台の PC の Windows のタスクスケジューラから 5 分おきに
実行する（docs/features/uptime.md「登録（タスクスケジューラ）」）。

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" ^
        "%APPDATA%\\QGIS\\QGIS3\\profiles\\default\\python\\plugins\\mikage\\scheduled_watch.py" ^
        --config "\\\\fileserver\\gis\\mikage\\config.json"

QGIS は起動しない（QGIS の Python を使うだけ。NumPy のある Python なら何でもよい）。
中身は mikage/core/uptime/watch_job.py。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# The plugin's folder's parent, so `mikage` imports as a package (and not the plugin's folder itself:
# its sub-folders are not top-level modules).
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _HERE]
sys.path.insert(0, os.path.dirname(_HERE))

from mikage.core.uptime.api import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
