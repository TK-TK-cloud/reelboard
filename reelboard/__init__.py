import sys

APP_NAME = "Reelboard"
APP_VERSION = "0.5.0"
BOARD_EXT = ".rboard"
VIDEO_EXTS = (".mp4", ".mov", ".m4v")
IS_MAC = sys.platform == "darwin"


def keytext(s):
    """画面に出すキー名。Mac では Ctrl を ⌘ に、Home を ⌘← のように置き換える。"""
    if not IS_MAC:
        return s
    for a, b in (("Ctrl+Shift+", "⇧⌘"), ("Ctrl+", "⌘"), ("Home", "⌘←"), ("End", "⌘→"), ("F3", "I")):
        s = s.replace(a, b)
    return s
