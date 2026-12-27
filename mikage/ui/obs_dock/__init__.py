"""
観測記録ドック (ui/observation_dock.py) の担当ごとの部分 (docs/architecture.md 大きなドックの部分): each module one part
(通報, 画像, 記録のしかた, 地図での操作, 入力欄, 記録の操作, 書き出しと連携, 一覧, 送信待ち, 表示, 地図の印…), an object with
its own states and widgets (part.py); doors.py and outside.py what others call on the dock, common.py what the parts share.
"""
