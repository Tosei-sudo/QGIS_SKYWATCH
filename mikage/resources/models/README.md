# cleaning.onnx

画像補正「クリーニング（光学）」の復元のモデル（`mikage/core/enhance/cleaning.py`・`mikage/qgis_io/cleaning.py`）。MIKAGE のために `scripts/make_cleaning_model.py` で学習したもの。

- 入力 `x`: 1 × 3 × 256 × 256（0〜1 の float32）、出力 `y`: 1 × 3 × 512 × 512（同じ範囲を 2 倍の画素で）。3 × 3 の畳み込み 32 チャンネル
- 学習に使った画像: Planet Labs PBC の公開 SkySat 画像（Open SkySat data、<https://www.planet.com/data/stac/open-skysat-data/>、[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）7 シーンの 17 か所。2.5 m 相当に粗くし、ぼけとノイズを加えて使用。画像そのものはモデルに含まない
