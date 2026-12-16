#!/bin/bash
# Reelboard を起動します（Mac 用）。ダブルクリックで動きます。
cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"

# インターネットから持ってきた印（隔離属性）を、このフォルダの中だけ外す
xattr -dr com.apple.quarantine "$HERE" 2>/dev/null

BASE="$HOME/Library/Application Support/Reelboard"
PYDIR="$BASE/python"
PY="$PYDIR/bin/python3"
STAMP="$BASE/installed.txt"
WANT="$(cat python/REELBOARD-PYTHON.txt requirements-mac.txt 2>/dev/null)"

failed() {
  echo
  echo "準備に失敗しました。インターネットにつながっているか確かめて、もう一度 start.command を開いてください。"
  echo "（この画面は Enter キーで閉じられます）"
  read -r _
  exit 1
}

if [ ! -x "$PY" ] || [ "$(cat "$STAMP" 2>/dev/null)" != "$WANT" ]; then
  echo "はじめての準備をしています（数分かかります）。この画面は閉じずにお待ちください。"
  echo
  rm -rf "$PYDIR" "$STAMP"
  mkdir -p "$BASE" || failed
  ditto python "$PYDIR" || failed
  "$PY" -m pip install --disable-pip-version-check -r requirements-mac.txt || failed
  printf '%s' "$WANT" > "$STAMP"
  echo
  echo "準備ができました。"
fi

# 動画部品（libmpv）の置き場所を教えておく
export DYLD_FALLBACK_LIBRARY_PATH="$HERE/libmpv:/usr/local/lib:/usr/lib"
nohup "$PY" main.py "$@" >/dev/null 2>&1 &
echo "Reelboard を起動しました。この画面は閉じてかまいません。"
