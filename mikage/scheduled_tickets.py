"""
チケットの定期処理（QGIS なし）: 繰り返しのチケットを作り、時間（期限を過ぎた・しばらく動いていない）と、つないだデータの動き
（撮像済み・判読済み・観測記録・通報など）で始まる自動化を実行する。Windows のタスクスケジューラから定期的に実行する
（docs/features/tickets.md「定期処理（タスクスケジューラ）」）。

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" ^
        "%APPDATA%\\QGIS\\QGIS3\\profiles\\default\\python\\plugins\\mikage\\scheduled_tickets.py" ^
        --config "\\\\fileserver\\gis\\mikage\\config.json"

QGIS は起動しない（QGIS の Python を使うだけ。NumPy のある Python なら何でもよい）。
中身は mikage/core/tickets/ticket_job.py。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# The plugin's folder's parent, so `mikage` imports as a package (and not the plugin's folder itself:
# its sub-folders are not top-level modules).
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _HERE]
sys.path.insert(0, os.path.dirname(_HERE))

from mikage.core.tickets.ticket_job import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
