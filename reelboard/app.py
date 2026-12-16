"""メインウィンドウと起動処理。"""
import locale
import logging
import os
import sys

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence, QSurfaceFormat
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow, QMessageBox, QToolBar

from . import APP_NAME, APP_VERSION, BOARD_EXT, IS_MAC, VIDEO_EXTS, keytext
from .image_item import IMAGE_EXTS
from .mpv_loader import load_mpv
from .storage import load_board, save_board

log = logging.getLogger(__name__)

if IS_MAC:
    HELP_TEXT = (
        "2本指スクロール：ボードを動かす　ピンチ／⌘+スクロール：拡大縮小　右クリック：メニュー　"
        "Space：再生／停止　左右キー：コマ送り　⌘←：頭出し（選んでいるもの）　F：全体を表示　I：情報"
    )
else:
    HELP_TEXT = (
        "ホイール：拡大縮小　右／中ボタンでドラッグ：ボードを動かす　右クリック：メニュー　"
        "Space：再生／停止　左右キー：コマ送り　Home：頭出し（選んでいるもの）　F：全体を表示　F3：情報"
    )


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        from .board import BoardView  # QApplication 作成後に読み込む
        self.board = BoardView(self)
        self.setCentralWidget(self.board)
        self.board.modified.connect(self._mark_dirty)
        self.path = None
        self.dirty = False
        self._loading = False

        self.stats_label = QLabel()
        self.statusBar().addPermanentWidget(self.stats_label)
        self.help_label = QLabel(HELP_TEXT)
        self.statusBar().addWidget(self.help_label, 1)
        self.board.statsUpdated.connect(self.stats_label.setText)
        self.board.flashMessage.connect(self.flash)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(lambda: self.help_label.setText(HELP_TEXT))

        tb = QToolBar("操作", self)
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)

        def act(text, slot, shortcut=None, tip=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(keytext(tip))

            def run(*_):
                slot()
                self.board.commit()  # ボタンでの操作も「元に戻す」の1区切りにする
                self.board.setFocus()
            a.triggered.connect(run)
            tb.addAction(a)
            return a

        act("新規", self.new_board, "Ctrl+N")
        act("開く", self.open_board_dialog, "Ctrl+O")
        act("保存", self.save, "Ctrl+S")
        act("名前を付けて保存", self.save_as, "Ctrl+Shift+S")
        tb.addSeparator()
        # Ctrl+Z / Ctrl+Y / Ctrl+V はボード側のキー操作で受ける（ステッカーの文字入力中はそちらを優先するため）
        self.undo_act = act("元に戻す", self.board.undo, tip="元に戻す（Ctrl+Z）")
        self.redo_act = act("やり直す", self.board.redo, tip="やり直す（Ctrl+Y）")
        tb.addSeparator()
        act("画像・動画を追加", self.add_files_dialog, "Ctrl+I")
        act("ステッカー", self.add_note_at_center, "Ctrl+T")
        act("貼り付け", self.board.paste, tip="コピーした画像・ファイル・文字を貼る（Ctrl+V）")
        tb.addSeparator()
        act("頭出し", self.board.seek_start_selected, tip="選んでいる動画を最初のコマへ（Home）")
        act("すべて再生", lambda: self.board.set_all_paused(False))
        act("すべて停止", lambda: self.board.set_all_paused(True))
        tb.addSeparator()
        act("全体を表示", self.board.fit_all)
        act(keytext("情報（F3）"), self.board.toggle_info)
        self.top_act = QAction("最前面", self)
        self.top_act.setCheckable(True)
        self.top_act.setToolTip("このウィンドウを常にいちばん手前に表示")
        self.top_act.toggled.connect(self.set_on_top)
        tb.addAction(self.top_act)
        self.board.addFilesRequested.connect(self.add_files_dialog)
        self.board.historyChanged.connect(self._update_history_buttons)
        self._update_history_buttons()

        self.resize(1400, 860)
        self._update_title()

    # ------------------------------------------------------------ 状態
    def flash(self, text, ms=2500):
        self.help_label.setText(text)
        self._flash_timer.start(ms)

    def _update_history_buttons(self):
        self.undo_act.setEnabled(self.board.can_undo())
        self.redo_act.setEnabled(self.board.can_redo())

    def set_on_top(self, on):
        """常にいちばん手前に表示。Windows ではウィンドウを作り直さない方法を使う
        （作り直すと動画の描画環境が失われるため）。"""
        if sys.platform == "win32":
            import ctypes
            HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
            SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
            ctypes.windll.user32.SetWindowPos(
                ctypes.c_void_p(int(self.winId())), ctypes.c_void_p(HWND_TOPMOST if on else HWND_NOTOPMOST),
                0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        elif IS_MAC and _mac_set_floating(self, on):
            pass
        else:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
            self.show()
        self.flash("いちばん手前に表示します" if on else "いちばん手前の表示をやめました")

    def _mark_dirty(self):
        if not self._loading and not self.dirty:
            self.dirty = True
            self._update_title()

    def _update_title(self):
        name = os.path.basename(self.path) if self.path else "無題"
        self.setWindowTitle(f"{'*' if self.dirty else ''}{name} - {APP_NAME} {APP_VERSION}")

    def _confirm_discard(self):
        if not self.dirty:
            return True
        r = QMessageBox.question(
            self, APP_NAME, "変更が保存されていません。保存しますか？",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    # ------------------------------------------------------------ ファイル
    def new_board(self):
        if not self._confirm_discard():
            return
        self.board.clear_board()
        self.board.reset_history()
        self.path = None
        self.dirty = False
        self._update_title()

    def _view_center(self):
        return self.board.mapToScene(self.board.viewport().rect().center())

    def add_files_dialog(self, scene_pos=None):
        pats = " ".join("*" + e for e in VIDEO_EXTS + IMAGE_EXTS)
        paths, _ = QFileDialog.getOpenFileNames(self, "画像・動画を追加", "", f"画像・動画 ({pats})")
        if paths:
            pos = scene_pos if isinstance(scene_pos, QPointF) else self._view_center()
            self.board.add_files_at(paths, pos)

    def add_note_at_center(self):
        self.board.add_note(self._view_center(), edit=True)

    def open_board_dialog(self):
        if not self._confirm_discard():
            return
        p, _ = QFileDialog.getOpenFileName(self, "ボードを開く", "", f"ボード (*{BOARD_EXT})")
        if p:
            self.open_board(p)

    def open_board(self, path):
        try:
            data = load_board(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"開けませんでした。\n{path}\n{e}")
            return False
        self._loading = True
        try:
            self.board.clear_board()
            missing = 0
            for d in sorted(data.get("items", []), key=lambda d: d.get("z", 0)):
                it = self.board.add_from_dict(d)
                missing += 1 if getattr(it, "missing", False) else 0
            self.board.set_view_state(data.get("view", {}))
        finally:
            self._loading = False
        self.board.reset_history()
        self.path = os.path.abspath(path)
        self.dirty = False
        self._update_title()
        if missing:
            QMessageBox.information(self, APP_NAME, f"見つからないファイルが {missing} 個あります（赤い文字の枠です）。\n"
                                    "枠を右クリックして「ファイルの場所を指定」を選ぶと直せます。")
        return True

    def board_data(self):
        items = sorted(self.board.board_items(), key=lambda i: i.zValue())
        return {"view": self.board.view_state(), "items": [i.to_dict() for i in items]}

    def save(self):
        if not self.path:
            return self.save_as()
        return self._write(self.path)

    def save_as(self):
        p, _ = QFileDialog.getSaveFileName(self, "名前を付けて保存", self.path or "", f"ボード (*{BOARD_EXT})")
        if not p:
            return False
        if not p.lower().endswith(BOARD_EXT):
            p += BOARD_EXT
        return self._write(p)

    def _write(self, path):
        try:
            save_board(path, self.board_data())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"保存できませんでした。\n{path}\n{e}")
            return False
        self.path = os.path.abspath(path)
        self.dirty = False
        self._update_title()
        self.statusBar().showMessage("保存しました：" + self.path, 4000)
        return True

    def closeEvent(self, event):
        if not self._confirm_discard():
            event.ignore()
            return
        self.board.shutdown()
        event.accept()


def _mac_set_floating(widget, on):
    """Mac: ウィンドウを作り直さずに「常に手前」にする（NSWindow の level を変える）。"""
    try:
        import ctypes
        import ctypes.util
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_ptr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        get_obj = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(send_ptr)
        set_long = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(send_ptr)
        view = int(widget.winId())  # Mac では NSView
        win = get_obj(view, objc.sel_registerName(b"window"))
        if not win:
            return False
        set_long(win, objc.sel_registerName(b"setLevel:"), 3 if on else 0)  # 3 = NSFloatingWindowLevel
        return True
    except Exception:  # noqa: BLE001
        log.exception("最前面の切り替えに失敗")
        return False


def _setup_logging():
    base = os.path.dirname(os.path.abspath(sys.argv[0] or "."))
    path = os.path.join(base, "reelboard.log")
    handlers = [logging.StreamHandler()] if sys.stderr else []  # pythonw では画面出力なし
    try:
        handlers.append(logging.FileHandler(path, mode="w", encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)


def run(argv):
    _setup_logging()
    hwdec = "auto-safe"
    files = []
    extra = {}
    for a in argv[1:]:
        if a.startswith("--hwdec="):
            hwdec = a.split("=", 1)[1]
        elif a.startswith("--mpv-") and "=" in a:
            k, v = a[len("--mpv-"):].split("=", 1)
            extra[k.replace("-", "_")] = v
        else:
            files.append(a)

    fmt = QSurfaceFormat()
    fmt.setDepthBufferSize(0)
    fmt.setStencilBufferSize(8)
    fmt.setSwapInterval(1)
    if IS_MAC or os.environ.get("REELBOARD_GL_CORE"):
        # Mac の OpenGL は「コアプロファイル」を明示しないと古い版（2.1）になる
        fmt.setVersion(4, 1)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    QApplication.setAttribute(Qt.AA_UseDesktopOpenGL)
    if sys.platform == "win32":
        # タスクバーで Python ではなくこのアプリのアイコンを出すため
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Reelboard.App")
        except Exception:  # noqa: BLE001
            pass

    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    icon_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    for name in (("reelboard.png", "reelboard.ico") if IS_MAC else ("reelboard.ico", "reelboard.png")):
        ip = os.path.join(icon_dir, name)
        if os.path.isfile(ip):
            app.setWindowIcon(QIcon(ip))
            break
    locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv の必須条件（Qt が変えるため戻す）

    try:
        mpv = load_mpv()
    except Exception as e:  # noqa: BLE001
        log.exception("libmpv を読み込めません")
        QMessageBox.critical(None, APP_NAME,
                             "libmpv を読み込めませんでした。\n"
                             "libmpv フォルダに" + ("libmpv.dylib" if IS_MAC else "libmpv-2.dll")
                             + " があるか確認してください。\n\n" + str(e))
        return 1
    from .video_item import set_mpv_module
    set_mpv_module(mpv, hwdec, extra)
    log.info("%s %s / hwdec=%s / mpv追加設定=%s", APP_NAME, APP_VERSION, hwdec, extra)

    w = MainWindow()
    w.show()
    for f in files:
        if f.lower().endswith(BOARD_EXT):
            w.open_board(f)
            break
    else:
        vids = [f for f in files if os.path.isfile(f)]
        if vids:
            w.board.add_files_at(vids, QPointF(0, 0))
            w.board.fit_all()
    return app.exec()
