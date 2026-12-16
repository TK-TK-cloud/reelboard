"""Reelboard（仮名）: 動画対応リファレンスボード。

使い方: python main.py [ボードファイル.rboard] [--hwdec=auto-safe|no|...]
"""
import sys

from reelboard.app import run

if __name__ == "__main__":
    sys.exit(run(sys.argv))
