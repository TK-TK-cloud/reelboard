"""ボード（パン・ズームできる広い作業面）。"""
import logging
import os

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter
from PySide6.QtOpenGL import QOpenGLTextureBlitter
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QApplication, QColorDialog, QFileDialog, QGraphicsScene, QGraphicsView,
                               QInputDialog, QMenu, QMessageBox)

from . import IS_MAC, VIDEO_EXTS, keytext
from .base_item import NEW_ITEM_WIDTH, BoardItem
from .image_item import IMAGE_EXTS, ImageItem
from .note_item import NoteItem
from .video_item import VideoItem

log = logging.getLogger(__name__)

MIN_ZOOM, MAX_ZOOM = 0.02, 40.0
UNDO_LIMIT = 200
SPEEDS = (0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 4.0)
SCENE_HALF = 1_000_000


class BoardView(QGraphicsView):
    modified = Signal()
    historyChanged = Signal()
    statsUpdated = Signal(str)
    addFilesRequested = Signal(QPointF)  # 右クリックの「画像・動画を追加…」
    flashMessage = Signal(str)  # 画面下に少しの間だけ出す知らせ

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setSceneRect(-SCENE_HALF, -SCENE_HALF, 2 * SCENE_HALF, 2 * SCENE_HALF)
        self._scene.setBackgroundBrush(QColor(38, 38, 40))
        self._scene.setItemIndexMethod(QGraphicsScene.NoIndex)
        self.setScene(self._scene)

        self._gl = QOpenGLWidget()
        self.setViewport(self._gl)
        self._gl.frameSwapped.connect(self._on_swapped)
        self._blitter = None
        self._render_scheduled = False

        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setAcceptDrops(True)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.centerOn(0, 0)

        self.show_info = False  # F3 で切り替え。選んでいるものにだけ情報を出す
        self._pan_last = None
        self._pan_start = None
        self._pan_moved = False
        self._z_top = 0.0
        self._uid = 0
        # 元に戻す／やり直す（状態の写しを積む）
        self._undo, self._redo = [], []
        self._last = {}
        self._restoring = False

        # 計測：画面の更新回数
        self._paint_count = 0
        self.ui_fps = 0.0
        self._stats_timer = QTimer(self)
        self._stats_timer.timeout.connect(self._tick_stats)
        self._stats_timer.start(1000)

    # ------------------------------------------------------------ GL関係
    def viewport_widget(self):
        return self._gl

    def blitter(self):
        if self._blitter is None:
            self._blitter = QOpenGLTextureBlitter()
            self._blitter.create()
        return self._blitter

    def request_repaint(self):
        self._gl.update()

    def schedule_render(self):
        """新しいコマが来た・大きさが変わったときに呼ぶ。少し後にまとめて描く。"""
        if not self._render_scheduled:
            self._render_scheduled = True
            QTimer.singleShot(0, self._render_pass)

    def _render_pass(self):
        self._render_scheduled = False
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        dpr = self._gl.devicePixelRatioF()
        z = self.zoom()
        any_drawn = False
        for it in self.video_items():
            r = it.sceneBoundingRect()
            visible = r.intersects(vis)
            rw, rh = (r.height(), r.width()) if it.quarter_turned() else (r.width(), r.height())
            try:
                drawn = it.render_offscreen(rw * z * dpr, rh * z * dpr, visible)
            except Exception as e:  # noqa: BLE001
                log.exception("動画の描画に失敗")
                it.error = str(e)
                drawn = True
            any_drawn = any_drawn or drawn
        if any_drawn:
            self._gl.update()

    def _on_swapped(self):
        for it in self.video_items():
            it.report_swap()

    def drawForeground(self, painter, rect):
        self._paint_count += 1

    def _tick_stats(self):
        self.ui_fps = float(self._paint_count)
        self._paint_count = 0
        items = self.video_items()
        vo = dec = 0
        playing = 0
        for it in items:
            it.poll_stats()
            vo += it.stats["vo_drop"]
            dec += it.stats["dec_drop"]
            playing += 0 if it.paused else 1
        self.statsUpdated.emit(
            f"動画 {len(items)} 本（再生中 {playing}）｜画面更新 {self.ui_fps:.0f} 回/秒｜落ちたコマ 表示:{vo} 読込:{dec}")
        if self.show_info:
            self.request_repaint()

    # ------------------------------------------------------------ 項目
    def board_items(self):
        return [i for i in self._scene.items() if isinstance(i, BoardItem)]

    def video_items(self):
        return [i for i in self._scene.items() if isinstance(i, VideoItem)]

    def selected_items(self):
        return [i for i in self._scene.selectedItems() if isinstance(i, BoardItem)]

    def bring_to_front(self, item):
        if item.zValue() < self._z_top:
            self._z_top += 1
            item.setZValue(self._z_top)
            self.modified.emit()

    def _place(self, item, pos, scale, z):
        if scale is not None:
            item.setScale(scale)
        if z is None:
            self._z_top += 1
            z = self._z_top
        else:
            self._z_top = max(self._z_top, z)
        item.setZValue(z)
        item.setPos(pos if pos is not None else QPointF(0, 0))
        self._uid += 1
        item.uid = self._uid
        item.changed.connect(self.modified)
        self._scene.addItem(item)
        self.modified.emit()
        return item

    def add_video(self, path, pos=None, size=None, scale=None, z=None, paused=False, start_time=0.0, speed=1.0,
                  volume=100):
        item = VideoItem(self, path, size=size, paused=paused, start_time=start_time, speed=speed, volume=volume)
        if scale is None and size is not None:
            scale = NEW_ITEM_WIDTH / size[0]
        # 大きさが分からないときは仮の大きさ（480x270）。実寸が分かったら幅480に揃える
        self._place(item, pos, scale, z)
        self._init_item_gl(item)
        return item

    def add_image(self, path, pos=None, size=None, scale=None, z=None, paused=False, frame=0,
                  speed=1.0, data=None):
        item = ImageItem(self, path, size=size, paused=paused, frame=frame, speed=speed, data=data)
        return self._place(item, pos, scale, z)

    def add_note(self, pos=None, text="", scale=None, z=None, edit=False, **style):
        item = NoteItem(self, text=text, **style)
        self._place(item, pos, scale, z)
        if edit:
            self._scene.clearSelection()
            item.setSelected(True)
            item.start_edit(select_all=True)
        return item

    def add_from_dict(self, d, offset=(0.0, 0.0)):
        """保存した内容から1つ作る。知らない種類は None。"""
        t = d.get("type")
        pos = QPointF(float(d.get("x", 0)) + offset[0], float(d.get("y", 0)) + offset[1])
        scale = float(d.get("scale", 1.0))
        z = d.get("z")
        z = None if z is None else float(z)
        size = (d["w"], d["h"]) if "w" in d and "h" in d else None
        speed = float(d.get("speed", 1.0) or 1.0)
        if t == "video":
            item = self.add_video(d["path"], pos, size=size, scale=scale, z=z, speed=speed,
                                  paused=bool(d.get("paused", False)), start_time=float(d.get("time", 0.0)),
                                  volume=int(d.get("volume", 100)))
        elif t == "image":
            item = self.add_image(d.get("path"), pos, size=size, scale=scale, z=z, speed=speed,
                                  paused=bool(d.get("paused", False)), frame=int(d.get("frame", 0)),
                                  data=d.get("data"))
        elif t == "note":
            item = self.add_note(pos, text=d.get("text", ""), scale=scale, z=z,
                                 color=d.get("color", "#ffd84d"), font_size=int(d.get("font_size", 28)),
                                 bold=bool(d.get("bold", False)),
                                 box_w=d.get("box_w"), box_h=d.get("box_h"))
        else:
            return None
        if d.get("rot"):
            item.setRotation(float(d["rot"]) % 360)
        if d.get("flip"):
            item.set_flipped(True, notify=False)
        if d.get("uid"):
            item.uid = int(d["uid"])
            self._uid = max(self._uid, item.uid)
        return item

    # ------------------------------------------------------------ 元に戻す／やり直す
    def snapshot(self):
        return {i.uid: i.state() for i in self.board_items()}

    def commit(self):
        """操作の区切りで呼ぶ。前と変わっていれば「元に戻す」に積む。"""
        if self._restoring or self.editing_note() is not None:
            return
        cur = self.snapshot()
        if cur != self._last:
            self._undo.append(self._last)
            del self._undo[:-UNDO_LIMIT]
            self._redo.clear()
            self._last = cur
            self.historyChanged.emit()

    def reset_history(self):
        self._undo.clear()
        self._redo.clear()
        self._last = self.snapshot()
        self.historyChanged.emit()

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def undo(self):
        ed = self.editing_note()
        if ed is not None:
            ed.finish_edit()
        if not self._undo:
            return
        self._redo.append(self.snapshot())
        self._restore(self._undo.pop())

    def redo(self):
        if not self._redo:
            return
        self._undo.append(self.snapshot())
        self._restore(self._redo.pop())

    def _restore(self, snap):
        self._restoring = True
        try:
            items = {i.uid: i for i in self.board_items()}
            self.remove_items([i for u, i in items.items() if u not in snap])
            for uid, d in snap.items():
                it = items.get(uid)
                if it is not None and it.same_source(d):
                    it.apply_state(d)
                else:
                    if it is not None:  # ファイルが差し替わったものは作り直す
                        self.remove_items([it])
                    self.add_from_dict(d)
            self._z_top = max([i.zValue() for i in self.board_items()] + [0.0])
        finally:
            self._restoring = False
        self._last = self.snapshot()
        self.historyChanged.emit()
        self.modified.emit()

    def _init_item_gl(self, item):
        """動画専用の描画環境を用意する（用意できると再生が始まる）。"""
        if item.player is None or item.error:
            return
        share = self._gl.context()
        if share is None:
            # ボードの描画環境がまだ無い（ウィンドウ表示前）。後でもう一度試す
            QTimer.singleShot(50, lambda: self._init_item_gl(item) if item.scene() else None)
            return
        try:
            item.init_gl(share)
        except Exception as e:  # noqa: BLE001
            log.exception("描画先の用意に失敗")
            item.error = str(e)
            item.update()

    def add_files_at(self, paths, scene_pos):
        x = scene_pos.x()
        added = []
        for p in paths:
            ext = os.path.splitext(p)[1].lower()
            pos = QPointF(x, scene_pos.y())
            if ext in VIDEO_EXTS:
                added.append(self.add_video(p, pos))
            elif ext in IMAGE_EXTS:
                added.append(self.add_image(p, pos))
            else:
                continue
            x += NEW_ITEM_WIDTH + 20
        self._scene.clearSelection()
        for it in added:
            it.setSelected(True)
        return added

    def remove_items(self, items):
        if not items:
            return
        for it in items:
            it.release()
            self._scene.removeItem(it)
        self.modified.emit()

    def clear_board(self):
        self.remove_items(self.board_items())
        self._z_top = 0.0
        self.resetTransform()
        self.centerOn(0, 0)

    def duplicate_selected(self):
        src = sorted(self.selected_items(), key=lambda i: i.zValue())
        new = [self.add_from_dict({**it.to_dict(), "z": None}, offset=(30.0, 30.0)) for it in src]
        new = [n for n in new if n is not None]
        if new:
            self._scene.clearSelection()
            for n in new:
                n.setSelected(True)

    def shutdown(self):
        self._stats_timer.stop()
        for it in self.board_items():
            it.release()
        self._gl.makeCurrent()
        try:
            if self._blitter is not None:
                self._blitter.destroy()
            self._blitter = None
        finally:
            self._gl.doneCurrent()

    # ------------------------------------------------------------ 選んでいるものへの操作
    def toggle_play_selected(self):
        ts = [t for t in self.selected_items() if t.playable]
        if not ts:
            return
        # 1つでも止まっていればすべて再生、全部再生中ならすべて停止
        any_paused = any(t.paused for t in ts)
        for t in ts:
            t.set_paused(not any_paused)

    def step_selected(self, forward):
        for t in self.selected_items():
            if t.playable:
                t.frame_step(forward)

    def set_all_paused(self, paused):
        for t in self.board_items():
            if t.playable:
                t.set_paused(paused)

    def toggle_info(self):
        self.show_info = not self.show_info
        self.request_repaint()

    def rotate_selected(self, deg):
        for t in self.selected_items():
            t.rotate_by(deg)

    def reset_rotation_selected(self):
        for t in self.selected_items():
            t.reset_rotation()
            t.set_flipped(False)

    def flip_selected(self):
        items = [t for t in self.selected_items() if t.flippable]
        on = not all(t.flipped for t in items)
        for t in items:
            t.set_flipped(on)

    def set_volume_selected(self, v):
        for t in self.selected_items():
            if hasattr(t, "set_volume"):
                t.set_volume(v)

    def seek_start_selected(self):
        for t in self.selected_items():
            if t.playable:
                t.seek_start()

    def seek_end_selected(self):
        for t in self.selected_items():
            if t.playable:
                t.seek_end()

    # ---- 再生速度
    def set_speed_selected(self, v):
        for t in self.selected_items():
            if t.playable:
                t.set_speed(v)
        self.modified.emit()

    def step_speed_selected(self, up):
        ts = [t for t in self.selected_items() if t.playable]
        if not ts:
            return
        cur = ts[0].speed
        if up:
            nxt = next((v for v in SPEEDS if v > cur + 1e-6), SPEEDS[-1])
        else:
            nxt = next((v for v in reversed(SPEEDS) if v < cur - 1e-6), SPEEDS[0])
        self.set_speed_selected(nxt)
        self.flashMessage.emit(f"再生速度 x{nxt:g}")

    # ---- 貼り付け
    def paste(self, scene_pos=None):
        """コピーしたものを貼る。ファイル→そのまま置く、画像→ボードに保存、文字→ステッカー。"""
        if scene_pos is None:
            vp = self.viewport()
            p = vp.mapFromGlobal(QCursor.pos())
            scene_pos = self.mapToScene(p if vp.rect().contains(p) else vp.rect().center())
        md = QApplication.clipboard().mimeData()
        if md is None:
            return
        files = self._media_paths(md)
        if files:
            self.add_files_at(files, scene_pos)
            return
        if md.hasImage():
            img = md.imageData()
            if isinstance(img, QImage) and not img.isNull():
                img = img.convertToFormat(QImage.Format_ARGB32) if img.hasAlphaChannel() else img
                data = ImageItem.encode_image(img)
                item = self.add_image(None, scene_pos, size=(img.width(), img.height()),
                                      scale=NEW_ITEM_WIDTH / max(1, img.width()), data=data)
                self._scene.clearSelection()
                item.setSelected(True)
                return
        if md.hasText() and md.text().strip():
            item = self.add_note(scene_pos, text=md.text())
            self._scene.clearSelection()
            item.setSelected(True)
            return
        self.flashMessage.emit("貼り付けられるもの（画像・ファイル・文字）がありません")

    # ---- 見つからないファイルの探し直し
    def relink(self, item):
        old = item.path
        exts = VIDEO_EXTS if isinstance(item, VideoItem) else IMAGE_EXTS
        pats = " ".join("*" + e for e in exts)
        start_dir = os.path.dirname(old)
        if not os.path.isdir(start_dir):
            start_dir = ""
        new, _ = QFileDialog.getOpenFileName(self, f"「{os.path.basename(old)}」の場所を指定", start_dir,
                                             f"ファイル ({pats})")
        if not new:
            return
        self._replace_path(item, new)
        # 同じフォルダにあった、ほかの見つからないファイルもまとめて直す
        old_dir, new_dir = os.path.dirname(old), os.path.dirname(os.path.abspath(new))
        others = []
        for it in self.board_items():
            p = getattr(it, "path", None)
            if getattr(it, "missing", False) and p and os.path.dirname(p) == old_dir:
                cand = os.path.join(new_dir, os.path.basename(p))
                if os.path.isfile(cand):
                    others.append((it, cand))
        if others:
            r = QMessageBox.question(
                self, "ファイルの場所",
                f"同じフォルダにあった、ほかの見つからないファイルも {len(others)} 個見つかりました。\n"
                "まとめて直しますか？")
            if r == QMessageBox.Yes:
                for it, cand in others:
                    self._replace_path(it, cand)

    def _replace_path(self, item, new_path):
        d = item.state()
        d["path"] = os.path.normpath(os.path.abspath(new_path))
        sel = item.isSelected()
        self.remove_items([item])
        n = self.add_from_dict(d)
        if n is not None and sel:
            n.setSelected(True)

    def selected_notes(self):
        return [i for i in self.selected_items() if isinstance(i, NoteItem)]

    def choose_note_color(self):
        notes = self.selected_notes()
        if not notes:
            return
        c = QColorDialog.getColor(notes[0].color, self, "ステッカーの色")
        if c.isValid():
            for n in notes:
                n.set_color(c)

    def choose_note_font_size(self):
        notes = self.selected_notes()
        if not notes:
            return
        v, ok = QInputDialog.getInt(self, "文字の大きさ", "文字の大きさ（ピクセル）", notes[0].font_size, 4, 1000, 2)
        if ok:
            for n in notes:
                n.set_font_size(v)

    def change_note_font_size(self, factor):
        for n in self.selected_notes():
            n.set_font_size(max(4, round(n.font_size * factor)) if factor > 1 else max(4, int(n.font_size * factor)))

    def toggle_note_bold(self):
        notes = self.selected_notes()
        if notes:
            b = not all(n.bold for n in notes)
            for n in notes:
                n.set_bold(b)

    def editing_note(self):
        fi = self._scene.focusItem()
        while fi is not None and not isinstance(fi, NoteItem):
            fi = fi.parentItem()
        return fi if (fi is not None and fi.editing) else None

    # ------------------------------------------------------------ 表示
    def zoom(self):
        return self.transform().m11()

    def zoom_at(self, factor, view_pos=None):
        z = self.zoom()
        factor = max(MIN_ZOOM / z, min(MAX_ZOOM / z, factor))
        if view_pos is None:
            view_pos = self.viewport().rect().center()
        before = self.mapToScene(view_pos)
        self.scale(factor, factor)
        # カーソルの下の点が動かないように表示位置をずらす
        self._pan_scene(before - self.mapToScene(view_pos))

    def _pan_scene(self, scene_delta):
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        z = self.zoom()
        h.setValue(int(round(h.value() + scene_delta.x() * z)))
        v.setValue(int(round(v.value() + scene_delta.y() * z)))

    def fit_all(self):
        items = self.board_items()
        if not items:
            self.resetTransform()
            self.centerOn(0, 0)
            return
        r = QRectF()
        for it in items:
            r = r.united(it.sceneBoundingRect())
        r = r.adjusted(-40, -40, 40, 40)
        self.fitInView(r, Qt.KeepAspectRatio)
        z = self.zoom()
        if z > MAX_ZOOM or z < MIN_ZOOM:
            c = max(MIN_ZOOM, min(MAX_ZOOM, z)) / z
            self.scale(c, c)
        self.centerOn(r.center())

    def view_state(self):
        c = self.mapToScene(self.viewport().rect().center())
        return {"zoom": self.zoom(), "center": [c.x(), c.y()]}

    def set_view_state(self, st):
        self.resetTransform()
        z = max(MIN_ZOOM, min(MAX_ZOOM, float(st.get("zoom", 1.0))))
        self.scale(z, z)
        cx, cy = st.get("center", [0, 0])
        self.centerOn(QPointF(float(cx), float(cy)))

    # ------------------------------------------------------------ 入力
    def wheelEvent(self, event):
        # Mac のトラックパッド（2本指スクロール）はボードを動かす。⌘ を押しながらなら拡大縮小。
        # マウスのホイールはこれまでどおり拡大縮小。
        trackpad = IS_MAC and event.phase() != Qt.NoScrollPhase
        if trackpad and not (event.modifiers() & Qt.ControlModifier):
            d = event.pixelDelta()
            if d.isNull():
                d = event.angleDelta() / 8
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(int(round(h.value() - d.x())))
            v.setValue(int(round(v.value() - d.y())))
            event.accept()
            return
        steps = event.angleDelta().y() / 120.0
        if trackpad and not steps:
            steps = event.pixelDelta().y() / 60.0
        if steps:
            self.zoom_at(1.15 ** steps, event.position().toPoint())
        event.accept()

    def viewportEvent(self, event):
        # Mac のトラックパッドのピンチ（2本指で広げる・縮める）で拡大縮小
        if event.type() == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:
            self.zoom_at(1.0 + event.value(), event.position().toPoint())
            event.accept()
            return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        ed = self.editing_note()
        if ed is not None and self._item_at(event.position().toPoint()) is not ed:
            ed.finish_edit()  # ステッカーの外をクリックしたら書き直しを終える
        if event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_last = event.position()
            self._pan_start = event.position()
            self._pan_moved = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan_last is not None:
            if not self._pan_moved and (event.position() - self._pan_start).manhattanLength() > 4:
                self._pan_moved = True
                self.viewport().setCursor(Qt.ClosedHandCursor)
            d = event.position() - self._pan_last
            self._pan_last = event.position()
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(int(round(h.value() - d.x())))
            v.setValue(int(round(v.value() - d.y())))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pan_last is not None and event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_last = None
            self.viewport().unsetCursor()
            if event.button() == Qt.RightButton and not self._pan_moved:
                self._show_menu(event.position().toPoint())  # 動かさずに離したらメニュー
            event.accept()
            return
        super().mouseReleaseEvent(event)
        self.commit()  # 移動・拡大縮小などが終わったら「元に戻す」の1区切りにする

    def _item_at(self, view_pos):
        it = self.itemAt(view_pos)
        while it is not None and not isinstance(it, BoardItem):
            it = it.parentItem()
        return it

    def _show_menu(self, view_pos):
        scene_pos = self.mapToScene(view_pos)
        item = self._item_at(view_pos)
        if item is not None and not item.isSelected():
            self._scene.clearSelection()
            item.setSelected(True)
        sel = self.selected_items() if item is not None else []
        m = QMenu(self)
        if sel:
            if len(sel) == 1 and getattr(sel[0], "missing", False):
                m.addAction("ファイルの場所を指定…", lambda: self.relink(sel[0]))
                m.addSeparator()
            notes = [i for i in sel if isinstance(i, NoteItem)]
            if notes:
                if len(notes) == 1 and len(sel) == 1:
                    m.addAction("文字を書き直す", lambda: notes[0].start_edit())
                m.addAction("色を変える…", self.choose_note_color)
                m.addAction("文字の大きさ…", self.choose_note_font_size)
                m.addAction(keytext("文字を大きく\tCtrl+]"), lambda: self.change_note_font_size(1.25))
                m.addAction(keytext("文字を小さく\tCtrl+["), lambda: self.change_note_font_size(0.8))
                a = m.addAction(keytext("太字\tCtrl+B"), self.toggle_note_bold)
                a.setCheckable(True)
                a.setChecked(all(n.bold for n in notes))
                m.addSeparator()
            plays = [i for i in sel if i.playable]
            if plays:
                m.addAction("再生／停止\tSpace", self.toggle_play_selected)
                m.addAction(keytext("頭出し\tHome"), self.seek_start_selected)
                sm = m.addMenu("再生速度")
                cur = plays[0].speed
                for v in SPEEDS:
                    a = sm.addAction(f"x{v:g}", lambda v=v: self.set_speed_selected(v))
                    a.setCheckable(True)
                    a.setChecked(abs(v - cur) < 1e-6)
                sm.addSeparator()
                sm.addAction("速く\t]", lambda: self.step_speed_selected(True))
                sm.addAction("遅く\t[", lambda: self.step_speed_selected(False))
                m.addSeparator()
            vids = [i for i in sel if hasattr(i, "set_volume")]
            if vids:
                vm = m.addMenu("音量")
                cur = vids[0].volume
                for v, label in ((100, "100%"), (75, "75%"), (50, "50%"), (25, "25%"), (0, "音を消す")):
                    a = vm.addAction(label, lambda v=v: self.set_volume_selected(v))
                    a.setCheckable(True)
                    a.setChecked(cur == v)
                m.addSeparator()
            m.addAction("右に90°回す\tR", lambda: self.rotate_selected(90))
            m.addAction("左に90°回す\tShift+R", lambda: self.rotate_selected(-90))
            flips = [i for i in sel if i.flippable]
            if flips:
                a = m.addAction("左右反転", self.flip_selected)
                a.setCheckable(True)
                a.setChecked(all(i.flipped for i in flips))
            if any(i.rotation_deg() or i.flipped for i in sel):
                m.addAction("回転・反転を元に戻す", self.reset_rotation_selected)
            m.addSeparator()
            m.addAction(keytext("複製\tCtrl+D"), self.duplicate_selected)
            m.addAction("削除\tDelete", lambda: self.remove_items(self.selected_items()))
        else:
            self._scene.clearSelection()
            m.addAction("ここにステッカーを貼る", lambda: self.add_note(scene_pos, edit=True))
            m.addAction(keytext("ここに貼り付け\tCtrl+V"), lambda: self.paste(scene_pos))
            m.addAction("画像・動画を追加…", lambda: self.addFilesRequested.emit(scene_pos))
            m.addSeparator()
            m.addAction("全体を表示\tF", self.fit_all)
        m.exec(self.viewport().mapToGlobal(view_pos))
        self.commit()

    def keyPressEvent(self, event):
        if self.editing_note() is not None:
            super().keyPressEvent(event)  # ステッカーの文字入力中はそちらへ渡す
            return
        key = event.key()
        ctrl = bool(event.modifiers() & Qt.ControlModifier)
        if key == Qt.Key_Space:
            self.toggle_play_selected()
        elif key in (Qt.Key_Right, Qt.Key_Period) and not ctrl:
            self.step_selected(True)
        elif key in (Qt.Key_Left, Qt.Key_Comma) and not ctrl:
            self.step_selected(False)
        elif key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove_items(self.selected_items())
        elif key == Qt.Key_F and not ctrl:
            self.fit_all()
        elif key == Qt.Key_Home or (ctrl and key == Qt.Key_Left):
            self.seek_start_selected()
        elif key == Qt.Key_End or (ctrl and key == Qt.Key_Right):
            self.seek_end_selected()
        elif ctrl and key == Qt.Key_Z:
            if event.modifiers() & Qt.ShiftModifier:
                self.redo()
            else:
                self.undo()
            event.accept()
            return
        elif ctrl and key == Qt.Key_Y:
            self.redo()
            event.accept()
            return
        elif ctrl and key == Qt.Key_V:
            self.paste()
        elif not ctrl and key == Qt.Key_BracketRight:
            self.step_speed_selected(True)
        elif not ctrl and key == Qt.Key_BracketLeft:
            self.step_speed_selected(False)
        elif key == Qt.Key_R and not ctrl:
            self.rotate_selected(-90 if event.modifiers() & Qt.ShiftModifier else 90)
        elif key == Qt.Key_F3 or (key == Qt.Key_I and not ctrl):
            self.toggle_info()
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2) and len(self.selected_notes()) == 1:
            self.selected_notes()[0].start_edit()
        elif ctrl and key == Qt.Key_A:
            for i in self.board_items():
                i.setSelected(True)
        elif ctrl and key == Qt.Key_D:
            self.duplicate_selected()
        elif ctrl and key == Qt.Key_B:
            self.toggle_note_bold()
        elif ctrl and key == Qt.Key_BracketRight:
            self.change_note_font_size(1.25)
        elif ctrl and key == Qt.Key_BracketLeft:
            self.change_note_font_size(0.8)
        else:
            super().keyPressEvent(event)
            return
        event.accept()
        self.commit()

    # ------------------------------------------------------------ ドロップ
    @staticmethod
    def _media_paths(mime):
        if not mime.hasUrls():
            return []
        out = []
        for u in mime.urls():
            p = u.toLocalFile()
            if p and os.path.splitext(p)[1].lower() in VIDEO_EXTS + IMAGE_EXTS:
                out.append(p)
        return out

    def dragEnterEvent(self, event):
        if self._media_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._media_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = self._media_paths(event.mimeData())
        if paths:
            self.add_files_at(paths, self.mapToScene(event.position().toPoint()))
            event.acceptProposedAction()
            self.commit()
