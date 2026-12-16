"""文字のステッカー。色・文字の大きさ・太字を変えられる。ダブルクリックで書き直す。"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPen, QTextCursor
from PySide6.QtWidgets import QGraphicsTextItem

from .base_item import BoardItem

PAD = 14
MIN_W, MIN_H = 120.0, 56.0
DEFAULT_COLOR = "#ffd84d"
DEFAULT_FONT_SIZE = 28


def _text_color_for(bg):
    """背景の明るさに合わせて文字色（黒か白）を決める。"""
    lum = 0.2126 * bg.redF() + 0.7152 * bg.greenF() + 0.0722 * bg.blueF()
    return QColor(20, 20, 20) if lum > 0.55 else QColor(250, 250, 250)


class _NoteText(QGraphicsTextItem):
    def __init__(self, note):
        super().__init__(note)
        self.note = note

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.note.finish_edit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.note.finish_edit()
            event.accept()
            return
        super().keyPressEvent(event)


class NoteItem(BoardItem):
    kind = "note"

    def __init__(self, board, text="", color=DEFAULT_COLOR, font_size=DEFAULT_FONT_SIZE, bold=False,
                 box_w=None, box_h=None):
        super().__init__(board, MIN_W, MIN_H)
        # 枠の大きさ（角のドラッグで決めたもの）。None のときは文字に合わせて自動
        self.box_w = float(box_w) if box_w else None
        self.box_h = float(box_h) if box_h else None
        self._fitting = False
        self.color = QColor(color)
        if not self.color.isValid():
            self.color = QColor(DEFAULT_COLOR)
        self.font_size = int(font_size)
        self.bold = bool(bold)

        self.text_item = _NoteText(self)
        self.text_item.setPos(PAD, PAD)
        self.text_item.setTextInteractionFlags(Qt.NoTextInteraction)
        self.text_item.setAcceptedMouseButtons(Qt.NoButton)
        self.text_item.setPlainText(text)
        self.text_item.document().contentsChanged.connect(self._on_text_changed)
        self._apply_style()

    # ---------------------------------------------------------- 見た目
    def _apply_style(self):
        f = QFont()
        f.setPixelSize(max(4, self.font_size))
        f.setBold(self.bold)
        self.text_item.setFont(f)
        self.text_item.setDefaultTextColor(_text_color_for(self.color))
        self._fit()

    def _fit(self):
        if self._fitting:
            return
        self._fitting = True
        try:
            t = self.text_item
            if self.box_w:
                t.setTextWidth(max(10.0, self.box_w - 2 * PAD))  # 枠の幅で折り返す
            else:
                t.setTextWidth(-1)  # 枠を変えるまでは、改行した位置だけで折り返す
            br = t.boundingRect()
            w = self.box_w if self.box_w else max(MIN_W, br.width() + 2 * PAD)
            h = max(MIN_H, br.height() + 2 * PAD, self.box_h or 0.0)  # 文字が隠れる高さにはしない
            self.set_size(w, h)
            self.update()
        finally:
            self._fitting = False

    def drag_corner(self, opp, anchor, scene_pos):
        """角のドラッグ：枠の幅と高さを自由に変える（文字の大きさはそのまま）。"""
        s = self.scale()
        dx, dy = self._unrotated_extent(anchor, scene_pos)
        self.box_w = max(MIN_W, dx / s)
        self.box_h = max(MIN_H, dy / s)
        self._fit()
        self.keep_corner_at(opp, anchor)

    def _on_text_changed(self):
        self._fit()
        self.changed.emit()

    def set_color(self, color):
        self.color = QColor(color)
        self._apply_style()
        self.changed.emit()

    def set_font_size(self, size):
        self.font_size = max(4, int(size))
        self._apply_style()
        self.changed.emit()

    def set_bold(self, bold):
        self.bold = bool(bold)
        self._apply_style()
        self.changed.emit()

    @property
    def text(self):
        return self.text_item.toPlainText()

    # ---------------------------------------------------------- 書き直し
    @property
    def editing(self):
        return bool(self.text_item.textInteractionFlags() & Qt.TextEditorInteraction)

    def start_edit(self, select_all=False):
        t = self.text_item
        t.setTextInteractionFlags(Qt.TextEditorInteraction)
        t.setAcceptedMouseButtons(Qt.LeftButton)
        t.setFocus(Qt.MouseFocusReason)
        c = t.textCursor()
        if select_all:
            c.select(QTextCursor.Document)
        else:
            c.movePosition(QTextCursor.End)
        t.setTextCursor(c)
        self.setFlag(BoardItem.ItemIsMovable, False)
        self.update()

    def finish_edit(self):
        t = self.text_item
        if not self.editing:
            return
        c = t.textCursor()
        c.clearSelection()
        t.setTextCursor(c)
        t.setTextInteractionFlags(Qt.NoTextInteraction)
        t.setAcceptedMouseButtons(Qt.NoButton)
        if t.hasFocus():
            t.clearFocus()
        self.setFlag(BoardItem.ItemIsMovable, True)
        self.update()
        self.board.commit()  # 書き終えたら「元に戻す」の1区切りにする

    def mouseDoubleClickEvent(self, event):
        self.start_edit()
        event.accept()

    def same_source(self, d):
        return d.get("type") == self.kind

    def apply_state(self, d):
        """元に戻す用：文字・色・大きさ・枠も当てはめる。"""
        self.color = QColor(d.get("color", DEFAULT_COLOR))
        self.font_size = int(d.get("font_size", DEFAULT_FONT_SIZE))
        self.bold = bool(d.get("bold", False))
        self.box_w = float(d["box_w"]) if d.get("box_w") else None
        self.box_h = float(d["box_h"]) if d.get("box_h") else None
        text = d.get("text", "")
        if text != self.text:
            self.text_item.document().blockSignals(True)
            self.text_item.setPlainText(text)
            self.text_item.document().blockSignals(False)
        self._apply_style()
        super().apply_state(d)

    # ---------------------------------------------------------- 保存
    def to_dict(self):
        d = {**super().to_dict(), "text": self.text, "color": self.color.name(),
             "font_size": self.font_size, "bold": self.bold}
        if self.box_w:
            d["box_w"] = round(self.box_w, 3)
            d["box_h"] = round(self.box_h or 0.0, 3)
        return d

    def info_lines(self):
        return [f"文字 {self.font_size}" + ("  太字" if self.bold else "")]

    # ---------------------------------------------------------- 描画
    def paint(self, painter, option, widget=None):
        rect = self.boundingRect()
        painter.save()
        painter.setPen(QPen(self.color.darker(135), 0))
        painter.setBrush(self.color)
        painter.drawRoundedRect(rect, 6, 6)
        if self.editing:
            pen = QPen(QColor(255, 255, 255, 200), 2, Qt.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(rect).adjusted(3, 3, -3, -3), 4, 4)
        painter.restore()
        self.paint_overlay(painter)
