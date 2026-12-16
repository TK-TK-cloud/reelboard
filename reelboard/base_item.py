"""ボードに置くもの（動画・画像・ステッカー）の共通部分。

移動、四隅のつまみでの拡大縮小、選択枠、情報表示の箱を受け持つ。
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject

HANDLE_PX = 12          # 角のつまみの大きさ（画面上のピクセル）
BAR_PX = 16             # 時間のバーを操作できる高さ（画面上のピクセル。下の端から）
BAR_DRAW_PX = 6         # 時間のバーの見た目の太さ
NEW_ITEM_WIDTH = 480.0  # 新しく置いた動画・画像のボード上の幅
SELECT_COLOR = QColor(80, 170, 255)


class BoardItem(QGraphicsObject):
    changed = Signal()  # 配置・大きさ・内容が変わった（未保存の印に使う）

    kind = "item"
    playable = False  # 再生／停止・コマ送りができるか
    flippable = False  # 左右反転ができるか（画像・動画）
    VOLATILE_KEYS = ("time", "paused", "frame", "speed")  # 元に戻すの対象にしない（再生の状態）

    def __init__(self, board, w=480.0, h=270.0):
        super().__init__()
        self.board = board
        self._w, self._h = float(w), float(h)
        self.uid = 0  # ボードが付ける番号（元に戻すで使う。保存はしない）
        self._resize = None  # 角をドラッグ中の情報
        self._hover = False
        self._scrubbing = False
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable
                      | QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)

    # ---------------------------------------------------------- 操作（既定は何もしない）
    @property
    def paused(self):
        return True

    def toggle_play(self):
        pass

    def set_paused(self, paused):
        pass

    def frame_step(self, forward=True):
        pass

    def playback_fraction(self):
        """今の再生位置（0〜1）。分からないときは None。時間のバーに使う。"""
        return None

    def seek_fraction(self, f, exact=True):
        pass

    def seek_start(self):
        self.seek_fraction(0.0)

    def seek_end(self):
        pass

    def selection_changed(self, selected):
        """選ばれた／選ぶのをやめたとき（動画は音を出す／消す）。"""

    def release(self):
        """ボードから取り除く前に呼ばれる。"""

    def to_dict(self):
        d = {"type": self.kind, "x": self.pos().x(), "y": self.pos().y(),
             "scale": self.scale(), "z": self.zValue()}
        if self.rotation_deg():
            d["rot"] = self.rotation_deg()
        if self.flipped:
            d["flip"] = True
        return d

    def state(self):
        """元に戻す用の状態（再生の状態は含めない）。"""
        d = {k: v for k, v in self.to_dict().items() if k not in self.VOLATILE_KEYS}
        d["uid"] = self.uid
        return d

    def same_source(self, d):
        """d の内容を、作り直さずにこの項目へ当てはめられるか。"""
        return d.get("type") == self.kind and d.get("path") == getattr(self, "path", None) \
            and d.get("data") is getattr(self, "embedded", None)

    def apply_state(self, d):
        """配置などを当てはめる（元に戻す用）。"""
        self.setScale(float(d.get("scale", 1.0)))
        self.setRotation(float(d.get("rot", 0)) % 360)
        self.set_flipped(bool(d.get("flip", False)), notify=False)
        self.setPos(float(d.get("x", 0.0)), float(d.get("y", 0.0)))
        self.setZValue(float(d.get("z", 0.0)))

    @property
    def speed(self):
        return 1.0

    def set_speed(self, v):
        pass

    def info_lines(self):
        """F3 で表示する情報（選んでいるときだけ出る）。"""
        return []

    # ---------------------------------------------------------- 回転・反転
    flipped = False

    def rotation_deg(self):
        return int(round(self.rotation())) % 360

    def quarter_turned(self):
        """90°か270°回っている（縦横が入れ替わって見える）か。"""
        return self.rotation_deg() % 180 == 90

    def rotate_by(self, deg):
        """中心を動かさずに回す（90°単位）。"""
        c = self.mapToScene(self.boundingRect().center())
        self.setRotation((self.rotation_deg() + deg) % 360)
        self.setPos(self.pos() + c - self.mapToScene(self.boundingRect().center()))
        self.changed.emit()

    def reset_rotation(self):
        if self.rotation_deg():
            self.rotate_by(-self.rotation_deg())

    def set_flipped(self, on, notify=True):
        on = bool(on) and self.flippable
        if on != self.flipped:
            self.flipped = on
            self.update()
            if notify:
                self.changed.emit()

    def device_size(self, painter):
        """この項目の中身が画面上で何ピクセル×何ピクセルか（回転していても中身の向きで）。"""
        t = painter.deviceTransform()
        o = t.map(QPointF(0, 0))
        a, b = t.map(QPointF(self._w, 0)) - o, t.map(QPointF(0, self._h)) - o
        return math.hypot(a.x(), a.y()), math.hypot(b.x(), b.y())

    # ---------------------------------------------------------- 形
    def boundingRect(self):
        return QRectF(0, 0, self._w, self._h)

    def set_size(self, w, h):
        if (float(w), float(h)) != (self._w, self._h):
            self.prepareGeometryChange()
            self._w, self._h = float(w), float(h)
            self.update()

    def _view_scale(self):
        views = self.scene().views() if self.scene() else []
        return views[0].transform().m11() if views else 1.0

    @staticmethod
    def _logical_rect(painter, rect):
        # world transform は高DPI倍率を含まない（論理ピクセル）
        return painter.transform().mapRect(rect)

    # ---------------------------------------------------------- 上に重ねる表示
    def paint_overlay(self, painter):
        """選択枠・つまみ・情報の箱・時間のバーを描く。各項目の paint の最後に呼ぶ。"""
        lr = self._logical_rect(painter, self.boundingRect())
        if (self._hover or self._scrubbing) and self.playable:
            self._paint_bar(painter, lr)
        if not self.isSelected():
            return
        painter.save()
        painter.resetTransform()
        pen = QPen(SELECT_COLOR, 2)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(lr.adjusted(-1, -1, 1, 1))
        painter.setBrush(SELECT_COLOR)
        for c in (lr.topLeft(), lr.topRight(), lr.bottomLeft(), lr.bottomRight()):
            painter.drawRect(QRectF(c.x() - HANDLE_PX / 2, c.y() - HANDLE_PX / 2, HANDLE_PX, HANDLE_PX))

        lines = self.info_lines() if self.board.show_info else []
        if lines and lr.width() > 60:
            font = QFont(painter.font())
            font.setPixelSize(12)
            font.setBold(False)
            painter.setFont(font)
            fm = painter.fontMetrics()
            lh = fm.height()
            bw = min(lr.width(), max(fm.horizontalAdvance(t) for t in lines) + 12)
            bh = lh * len(lines) + 6
            bottom = lr.bottom() - (BAR_PX if (self._hover and self.playable) else 0)
            box = QRectF(lr.left(), bottom - bh, bw, bh)
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(QColor(235, 235, 235))
            painter.setClipRect(box)
            for i, t in enumerate(lines):
                painter.drawText(QPointF(box.left() + 6, box.top() + 3 + fm.ascent() + i * lh), t)
        painter.restore()

    def _paint_bar(self, painter, lr):
        f = self.playback_fraction()
        if f is None or lr.width() < 30:
            return
        f = min(1.0, max(0.0, f))
        painter.save()
        painter.resetTransform()
        h = BAR_DRAW_PX + (3 if self._scrubbing else 0)
        back = QRectF(lr.left(), lr.bottom() - BAR_PX, lr.width(), BAR_PX)
        painter.fillRect(back, QColor(0, 0, 0, 110))
        track = QRectF(lr.left() + 6, lr.bottom() - (BAR_PX + h) / 2, lr.width() - 12, h)
        painter.fillRect(track, QColor(255, 255, 255, 70))
        done = QRectF(track.left(), track.top(), track.width() * f, track.height())
        painter.fillRect(done, SELECT_COLOR)
        x = track.left() + track.width() * f
        painter.fillRect(QRectF(x - 1.5, track.top() - 3, 3, track.height() + 6), QColor(255, 255, 255))
        painter.restore()

    # ---------------------------------------------------------- マウス
    def _local_px(self):
        """画面上の1ピクセルが、この項目の中でどれだけの長さか。"""
        return 1.0 / max(self._view_scale() * self.scale(), 1e-6)

    def _visual(self, pos):
        """項目内の位置を、画面で見た向きの枠（回転後）と、その中の位置に直す。"""
        vr = self.mapRectToScene(self.boundingRect())
        return vr, self.mapToScene(pos)

    def _on_bar(self, pos):
        if not self.playable or self.playback_fraction() is None:
            return False
        vr, p = self._visual(pos)
        bar = BAR_PX / max(self._view_scale(), 1e-6)
        return vr.left() <= p.x() <= vr.right() and vr.bottom() - bar <= p.y() <= vr.bottom()

    def _bar_fraction(self, pos):
        vr, p = self._visual(pos)
        pad = 6 / max(self._view_scale(), 1e-6)
        return min(1.0, max(0.0, (p.x() - vr.left() - pad) / max(vr.width() - 2 * pad, 1e-6)))

    def hoverEnterEvent(self, event):
        self._hover = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hover = False
        self.unsetCursor()
        self.update()
        super().hoverLeaveEvent(event)

    def _corners(self):
        return [QPointF(0, 0), QPointF(self._w, 0), QPointF(0, self._h), QPointF(self._w, self._h)]

    def _corner_at(self, pos):
        """pos（項目内の座標）が角のつまみ上なら角の番号を返す。"""
        if not self.isSelected():
            return None
        s = self._view_scale() * self.scale()
        tol = HANDLE_PX / max(s, 1e-6)
        for i, c in enumerate(self._corners()):
            if abs(pos.x() - c.x()) <= tol and abs(pos.y() - c.y()) <= tol:
                return i
        return None

    def hoverMoveEvent(self, event):
        c = self._corner_at(event.pos())
        if c is not None:
            fdiag = (c in (0, 3)) != self.quarter_turned()
            self.setCursor(Qt.SizeFDiagCursor if fdiag else Qt.SizeBDiagCursor)
        elif self._on_bar(event.pos()):
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()
        if not self._hover:
            self._hover = True
            self.update()
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event):
        self.board.bring_to_front(self)
        if event.button() == Qt.LeftButton:
            c = self._corner_at(event.pos())
            if c is not None:
                opp = {0: 3, 1: 2, 2: 1, 3: 0}[c]
                self._resize = (opp, self.mapToScene(self._corners()[opp]))
                event.accept()
                return
            if self._on_bar(event.pos()):
                # 時間のバー：動画は動かさずに再生位置を動かす
                self._scrubbing = True
                self.seek_fraction(self._bar_fraction(event.pos()), exact=False)
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def drag_corner(self, opp, anchor, scene_pos):
        """角のドラッグ。既定は縦横の比率を保って全体を拡大縮小する。"""
        dx, dy = self._unrotated_extent(anchor, scene_pos)
        new_w = max(dx, dy * self._w / self._h, 16.0)
        s = new_w / self._w
        self.setScale(s)
        self.keep_corner_at(opp, anchor)

    def _unrotated_extent(self, anchor, scene_pos):
        """anchor から scene_pos までの距離を、項目の向き（回転前）の横・縦に分けて返す。"""
        a = math.radians(-self.rotation_deg())
        vx, vy = scene_pos.x() - anchor.x(), scene_pos.y() - anchor.y()
        return abs(vx * math.cos(a) - vy * math.sin(a)), abs(vx * math.sin(a) + vy * math.cos(a))

    def keep_corner_at(self, opp, anchor):
        """角 opp がシーンの anchor の位置に来るように動かす。"""
        self.setPos(self.pos() + anchor - self.mapToScene(self._corners()[opp]))

    def mouseMoveEvent(self, event):
        if self._resize is not None:
            opp, anchor = self._resize
            self.drag_corner(opp, anchor, event.scenePos())
            self.changed.emit()
            event.accept()
            return
        if self._scrubbing:
            self.seek_fraction(self._bar_fraction(event.pos()), exact=False)
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._resize is not None:
            self._resize = None
            event.accept()
            return
        if self._scrubbing:
            self._scrubbing = False
            self.seek_fraction(self._bar_fraction(event.pos()), exact=True)  # 離したら正確なコマに合わせる
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.changed.emit()
        elif change == QGraphicsItem.ItemSelectedHasChanged:
            self.selection_changed(bool(value))
        return super().itemChange(change, value)
