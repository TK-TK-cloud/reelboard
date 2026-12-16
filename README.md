# Reelboard（仮名）

画像・動画を1枚のボードに並べて見るためのアプリです（Windows / Mac）。
Qt（PySide6）と mpv（libmpv）で作っています。

- 動画：mp4 / mov（ProRes 含む）。ボード上で再生・1コマ送り・速度変更ができます
- 画像：jpg / png / gif / webp / bmp / tiff
- ステッカー（文字のメモ）、回転・左右反転、選んでいる動画だけ音を出す
- 保存形式：`.rboard`（JSON。動画・画像は場所だけを保存）

## ダウンロード

`download` フォルダから、お使いのパソコン用の ZIP をダウンロードしてください。

- Windows：[reelboard-0.5.0.zip](download/reelboard-0.5.0.zip)（展開して `start.bat`）
- Mac（Appleの部品のMac、macOS 14 以降）：[reelboard-mac-0.5.0.zip](download/reelboard-mac-0.5.0.zip)（展開して `start.command`）

ファイルを開いたら、右上の「ダウンロード」ボタン（下向き矢印）で保存できます。

使い方は `README.txt`（Windows）、`mac/README.txt`（Mac）、`Reelboard_マニュアル.docx` を見てください。

## このリポジトリに入っていないもの

大きすぎるので、次の部品はコードとしては置かず、`download` の ZIP にだけ入れています。

| 部品 | 置き場所 | 入手元 |
|---|---|---|
| libmpv（Windows） | `libmpv/libmpv-2.dll` | shinchiro の mpv-dev ビルド（mpv 0.42.0） |
| libmpv（Mac） | `libmpv/*.dylib` | media-kit/libmpv-darwin-build v0.7.3（macos-arm64-video-full） |
| Python（Mac） | `python/` | astral-sh/python-build-standalone（CPython 3.12.16） |

ライセンスは `THIRD_PARTY.txt` と `mac/THIRD_PARTY.txt` を見てください。
