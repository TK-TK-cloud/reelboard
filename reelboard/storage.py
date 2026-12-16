"""ボードの保存と読み込み（JSON）。動画はパスのみを保存する。"""
import json
import os

FORMAT = "reelboard"
VERSION = 1


def save_board(path, data):
    data = {"format": FORMAT, "version": VERSION, **data}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_board(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("format") != FORMAT:
        raise ValueError("このアプリのボードファイルではありません")
    if int(data.get("version", 0)) > VERSION:
        raise ValueError("新しい版のアプリで保存されたファイルです")
    return data
