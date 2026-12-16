"""ボード上の画像1枚（jpg / png / gif / webp / bmp / tiff）。動くGIF・WebP は動かす。"""
import base64
import logging
import math
import os

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QMovie, QPixmap

from .base_item import NEW_ITEM_WIDTH, BoardItem

log = logging.getLogger(__name__)

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff")

# 大きな画像を縮小表示するとき、毎回の縮小でちらつかないよう縮小版を作って使う
_MIN_CACHE_LEVEL_PX = 256

# Qt は既定で 256MB を超える画像を読まないため、上限を上げる（大きなテクスチャ素材など）
QImageReader.setAllocationLimit(2048)


class ImageItem(BoardItem):
    kind = "image"
    flippable = True

    def __init__(self, board, path=None, size=None, paused=False, frame=0, speed=1.0, data=None):
        """path：元のファイル。data：貼り付けた画像の中身（PNG を base64 にした文字列）。"""
        w, h = (float(size[0]), float(size[1])) if size else (480.0, 270.0)
        super().__init__(board, w, h)
        self.embedded = data  # data という名前は Qt の QGraphicsItem.data() と重なるため使わない
        self.path = None if data else os.path.normpath(os.path.abspath(path))
        self.missing = (not data) and not os.path.isfile(self.path)
        self.error = None
        self._speed = float(speed or 1.0)
        self.movie = None
        self.pixmap = None
        self._levels = {}  # 縮小版 {段階: QPixmap}
        self._paused = paused
        self._fit_on_size = size is None
        if self.embedded:
            self._load_data()
        elif not self.missing:
            self._load(paused, frame)

    # ---------------------------------------------------------- 読み込み
    @staticmethod
    def encode_image(img):
        """QImage を、ボードに保存できる文字列（PNG の base64）にする。"""
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        buf.close()
        return base64.b64encode(bytes(ba)).decode("ascii")

    def _load_data(self):
        img = QImage.fromData(base64.b64decode(self.embedded))
        if img.isNull():
            self.error = "貼り付けた画像を読めません"
            return
        self.pixmap = QPixmap.fromImage(img)
        self._apply_size(self.pixmap.size())

    def _load(self, paused, frame):
        reader = QImageReader(self.path)
        reader.setAutoTransform(True)  # 写真の向き（Exif）に合わせる
        if not reader.canRead():
            self.error = reader.errorString() or "読めない形式です"
            log.warning("画像を読めません: %s (%s)", self.path, self.error)
            return
        if reader.supportsAnimation() and reader.imageCount() != 1:
            mv = QMovie(self.path)
            mv.setCacheMode(QMovie.CacheAll)  # 1コマ戻るために全コマを持つ
            if not mv.isValid():
                self.error = "読めない形式です"
                return
            self.movie = mv
            mv.frameChanged.connect(self._on_frame)
            mv.setSpeed(int(round(self._speed * 100)))
            mv.start()
            if frame:
                mv.jumpToFrame(int(frame))
            if paused:
                mv.setPaused(True)
            sz = mv.currentPixmap().size()
            if sz.isEmpty():
                sz = mv.frameRect().size()
            self._apply_size(sz)
        else:
            img = reader.read()
            if img.isNull():
                self.error = reader.errorString() or "読めませんでした"
                log.warning("画像を読めません: %s (%s)", self.path, self.error)
                return
            self.pixmap = QPixmap.fromImage(img)
            self._apply_size(self.pixmap.size())

    def _apply_size(self, sz):
        if sz.isEmpty():
            return
        self.set_size(sz.width(), sz.height())
        if self._fit_on_size:
            self._fit_on_size = False
            self.setScale(NEW_ITEM_WIDTH / self._w)

    def _on_frame(self, _n):
        if self._fit_on_size:
            self._apply_size(self.movie.currentPixmap().size())
        self.update()

    # ---------------------------------------------------------- 操作（動く画像のみ）
    @property
    def playable(self):
        return self.movie is not None

    @property
    def paused(self):
        return self.movie is None or self.movie.state() != QMovie.Running

    def toggle_play(self):
        if self.movie is not None:
            self.set_paused(not self.paused)

    def set_paused(self, paused):
        mv = self.movie
        if mv is None:
            return
        if paused:
            if mv.state() == QMovie.Running:
                mv.setPaused(True)
        else:
            if mv.state() == QMovie.Paused:
                mv.setPaused(False)
            elif mv.state() == QMovie.NotRunning:
                mv.start()
        self.update()

    def frame_step(self, forward=True):
        mv = self.movie
        if mv is None:
            return
        self.set_paused(True)
        n = mv.frameCount()
        cur = mv.currentFrameNumber()
        if forward:
            if n > 0 and cur >= n - 1:
                mv.jumpToFrame(0)
            elif not mv.jumpToNextFrame():
                mv.jumpToFrame(0)
        else:
            target = cur - 1 if cur > 0 else (n - 1 if n > 0 else 0)
            mv.jumpToFrame(target)
        self.update()

    def playback_fraction(self):
        mv = self.movie
        if mv is None or mv.frameCount() <= 1:
            return None
        return max(0, mv.currentFrameNumber()) / (mv.frameCount() - 1)

    def seek_fraction(self, f, exact=True):
        mv = self.movie
        if mv is None or mv.frameCount() <= 1:
            return
        mv.jumpToFrame(int(round(max(0.0, min(1.0, f)) * (mv.frameCount() - 1))))
        self.update()

    def seek_end(self):
        self.seek_fraction(1.0)

    @property
    def speed(self):
        return self._speed

    def set_speed(self, v):
        self._speed = float(v)
        if self.movie is not None:
            self.movie.setSpeed(max(1, int(round(self._speed * 100))))
        self.update()

    def release(self):
        if self.movie is not None:
            self.movie.stop()
            self.movie = None
        self.pixmap = None
        self._levels.clear()

    # ---------------------------------------------------------- 保存
    def to_dict(self):
        d = {**super().to_dict(), "w": int(self._w), "h": int(self._h)}
        if self.embedded:
            d["data"] = self.embedded  # 貼り付けた画像は中身をボードに保存
        else:
            d["path"] = self.path
        if self.movie is not None:
            d["paused"] = bool(self.paused)
            d["frame"] = max(0, self.movie.currentFrameNumber())
            d["speed"] = self._speed
        return d

    def info_lines(self):
        lines = []
        if self.movie is not None:
            n = self.movie.frameCount()
            lines.append(("⏸ " if self.paused else "▶ ")
                         + f"コマ {self.movie.currentFrameNumber()} / {n if n > 0 else '-'}"
                         + (f"  速度 x{self._speed:g}" if self._speed != 1.0 else ""))
        lines.append(f"{int(self._w)} x {int(self._h)}")
        lines.append("貼り付けた画像" if self.embedded else os.path.basename(self.path))
        return lines

    # ---------------------------------------------------------- 描画
    def _pixmap_for(self, dev_w):
        """画面上の幅に合った縮小版を返す（大きく縮小するときのちらつき防止）。"""
        pm = self.pixmap
        if pm is None or dev_w <= 0 or pm.width() <= _MIN_CACHE_LEVEL_PX:
            return pm
        ratio = pm.width() / dev_w
        if ratio < 2.0:
            return pm
        level = int(math.floor(math.log2(ratio)))
        if level not in self._levels:
            w = max(1, pm.width() >> level)
            h = max(1, pm.height() >> level)
            self._levels[level] = pm.scaled(QSize(w, h), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return self._levels[level]

    def paint(self, painter, option, widget=None):
        rect = self.boundingRect()
        if self.movie is not None:
            pm = self.movie.currentPixmap()
        else:
            dev_w = self.device_size(painter)[0]
            pm = self._pixmap_for(dev_w)
        if pm is not None and not pm.isNull():
            if self.flipped:
                painter.save()
                painter.translate(rect.right() + rect.left(), 0)
                painter.scale(-1, 1)
                painter.drawPixmap(rect, pm, QRectF(pm.rect()))
                painter.restore()
            else:
                painter.drawPixmap(rect, pm, QRectF(pm.rect()))
        else:
            painter.fillRect(rect, QColor(45, 45, 48))
            r = self._logical_rect(painter, rect)
            painter.save()
            painter.resetTransform()
            painter.setPen(QColor(220, 120, 120))
            if self.missing:
                msg = "ファイルが見つかりません\n" + self.path + "\n（右クリック →「ファイルの場所を指定」）"
            else:
                msg = "開けません\n" + (self.path or "貼り付けた画像") + ("\n" + self.error if self.error else "")
            painter.drawText(r.adjusted(8, 8, -8, -8), Qt.AlignCenter | Qt.TextWordWrap, msg)
            painter.restore()
        self.paint_overlay(painter)

    def mouseDoubleClickEvent(self, event):
        if not self._on_bar(event.pos()):
            self.toggle_play()
        event.accept()
