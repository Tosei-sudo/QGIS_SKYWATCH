#!/usr/bin/env bash
# テストの機械に入れる物（apt の QGIS とフォント、requirements-test.txt の Python パッケージ）をそろえる。.github/workflows/tests.yml から使う。
#
# 毎回入れると 1〜2 分かかり、Ubuntu の配布サーバーが遅い日は 10 分を超える。そこで、入れたあとに増えた・変わったファイルを
# 1 つにまとめて GitHub のキャッシュに控えておき、次からはそれを広げるだけにする。控えの鍵は、機械のイメージの版・requirements-test.txt・
# このファイルの中身。同じ版の機械は中身も同じなので、広げれば入れたときと同じになる（イメージの版は 1〜2 週ごとに変わり、そのとき作り直す）。
#
#   env.sh key            控えの鍵を出す
#   env.sh ready <控え>    控えがあれば広げる。ない・使えないときは、はじめから入れる
#   env.sh pack <控え>     はじめから入れたときに、控えを作る
set -euo pipefail
cd "$(dirname "$0")/../.."
PYTHON=${PYTHON:-/usr/bin/python3.12}
MARK=/tmp/ci-env.mark # 入れる直前の時刻

# フォントは Claude が手元で回す環境と同じものにそろえる（ボタンの幅や、文字の入ったアイコンの絵を比べるテストが
# フォントで変わる。既定の文字は Inter、日本語は WenQuanYi Zen Hei。Inter を既定にする設定は install で書く）
PACKAGES=(
  python3-qgis qgis-providers libopenblas0-pthread
  fonts-inter fonts-dejavu-core fonts-dejavu-mono fonts-liberation fonts-liberation2
  fonts-crosextra-caladea fonts-crosextra-carlito fonts-freefont-ttf fonts-jetbrains-mono
  fonts-noto-color-emoji fonts-tlwg-loma-otf fonts-unifont fonts-ipafont-gothic fonts-wqy-zenhei
)

key() {
  echo "env-${ImageOS:-none}-${ImageVersion:-none}-$(cat .github/ci/env.sh requirements-test.txt | sha256sum | cut -c1-12)"
}

# apt の読み込み。時間内に終わらなければ、配布サーバーをもとの archive.ubuntu.com に替えてもう 1 回
apt_get() {
  local limit=$1
  shift
  sudo timeout "$limit" apt-get -q "$@" && return
  echo "::warning::apt-get $1 が $limit 秒で終わらない。配布サーバーを替えてやり直す"
  sudo sed -i -E 's#https?://[a-z0-9.-]*archive\.ubuntu\.com#http://archive.ubuntu.com#g' /etc/apt/apt-mirrors.txt /etc/apt/sources.list.d/*.sources 2> /dev/null || true
  sudo apt-get -q "$@"
}

install() {
  touch "$MARK"
  sleep 1
  sudo rm -f /var/lib/man-db/auto-update # man のデータベースの作り直しを止める
  export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
  apt_get 60 update
  apt_get 180 install -y --download-only "${PACKAGES[@]}"
  sudo -E apt-get install -y -q "${PACKAGES[@]}"
  # 手元の環境と同じく、sans-serif（QGIS の既定の文字）に Inter を選ばせる
  sudo tee /etc/fonts/conf.d/56-prefer-inter.conf > /dev/null <<'XML'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <alias><family>sans-serif</family><prefer><family>Inter</family></prefer></alias>
</fontconfig>
XML
  fc-cache -f > /dev/null
  "$PYTHON" -m pip install --user --break-system-packages -r requirements-test.txt
}

check() {
  "$PYTHON" -c "
from qgis.core import Qgis
import numpy, onnxruntime, pytest, xdist
print('QGIS', Qgis.version(), 'NumPy', numpy.__version__, 'pytest', pytest.__version__)"
}

ready() {
  if [ -f "$1" ]; then
    if sudo tar -I 'zstd -T0' -xpf "$1" -C / && check; then return; fi
    echo "::warning::控えが使えないので、はじめから入れる"
  fi
  install
  check
}

pack() {
  mkdir -p "$HOME/.cache/fontconfig"
  # アカウントの一覧と、機械ごとに違うもの・作り直せるものは入れない
  sudo find /usr /etc /var/lib /var/cache/fontconfig "$HOME/.local" "$HOME/.cache/fontconfig" -xdev \
    \( -path /var/lib/apt -o -path /var/lib/docker -o -path /var/lib/containerd -o -path /var/lib/systemd -o -path /var/lib/waagent \
       -o -path '/etc/passwd*' -o -path '/etc/shadow*' -o -path '/etc/group*' -o -path '/etc/gshadow*' -o -path '/etc/sub[ug]id*' \
       -o -path /usr/share/doc -o -path /usr/share/man -o -path /etc/hosts -o -path /etc/hostname -o -path /etc/resolv.conf -o -path /etc/machine-id \) -prune \
    -o -cnewer "$MARK" ! -type s -print0 |
    sudo tar -C / --no-recursion -I 'zstd -T0 -3' -cf - --null -T - > "$1"
  ls -lh "$1"
}

"$@"
