"""ボード上の動画1本。mpv の描画API（render API）でGPU上の画像に描き、ボードへ貼り付ける。"""
import collections
import logging
import sys
import os
import time

from PySide6.QtCore import QObject, QRect, Qt, Signal
from PySide6.QtGui import QColor, QMatrix4x4, QOffscreenSurface, QOpenGLContext, QTransform
from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLTextureBlitter

from .base_item import NEW_ITEM_WIDTH, BoardItem
from .mpv_render import RenderContext

log = logging.getLogger(__name__)

GL_FRAMEBUFFER = 0x8D40
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_LINEAR = 0x2601
GL_RENDERER = 0x1F01

FBO_STEP = 32           # 描画先の大きさの刻み（ズーム中の作り直しを減らす）

_mpv = None  # app.py が設定する（python-mpv モジュール）
HWDEC = "auto-safe"
FRAMEDROP = "vo"
EXTRA_OPTS = {}  # 起動時の --mpv-xxx=yyy で追加される mpv の設定


def set_mpv_module(mod, hwdec, extra=None):
    global _mpv, HWDEC
    _mpv = mod
    HWDEC = hwdec
    EXTRA_OPTS.update(extra or {})


class _Bridge(QObject):
    """mpv のスレッドから GUI スレッドへ知らせるための中継。"""
    frameReady = Signal()
    sizeKnown = Signal(int, int)
    stateChanged = Signal()


def _missing_option(e):
    """「mpv option does not exist」の例外から設定名を取り出す（例：'osc'）。"""
    try:
        if "does not exist" in str(e.args[0]):
            name = e.args[2][1]
            name = name.decode() if isinstance(name, bytes) else str(name)
            return name.replace("-", "_")
    except Exception:  # noqa: BLE001
        pass
    return None


class VideoItem(BoardItem):
    kind = "video"
    playable = True
    flippable = True
    paused = False  # mpv の状態を写す（基底クラスの読み取り専用の paused を上書き）

    def __init__(self, board, path, size=None, paused=False, start_time=0.0, speed=1.0, volume=100):
        w, h = (float(size[0]), float(size[1])) if size else (16.0 * 30, 9.0 * 30)
        super().__init__(board, w, h)
        self._speed = float(speed or 1.0)
        self._volume = int(volume)
        self.path = os.path.normpath(os.path.abspath(path))
        self._size_known = size is not None
        self._fit_on_size = size is None  # 新規配置のときは大きさが分かったら幅を揃える
        self.missing = not os.path.isfile(self.path)
        self.error = None

        self.player = None
        self.ctx = None
        self.fbo = None
        self._fbo_size = None
        self._need_render = True
        self._has_image = False
        self.glc = None
        self.surf = None
        self._started = False

        # 計測
        self._render_times = collections.deque(maxlen=240)
        self.stats = {"fps": 0.0, "src_fps": 0.0, "vo_drop": 0, "dec_drop": 0}
        self.paused = paused
        self.time_pos = start_time

        self._fps = None
        self._duration = None

        self.bridge = _Bridge()
        self.bridge.frameReady.connect(self._on_frame_ready)
        self.bridge.sizeKnown.connect(self._on_size_known)
        self.bridge.stateChanged.connect(self.update)

        if not self.missing:
            try:
                self._create_player(paused, start_time)
            except Exception as e:  # noqa: BLE001
                log.exception("mpv の起動に失敗: %s", self.path)
                self.error = str(e)

    # ------------------------------------------------------------------ mpv
    def _create_player(self, paused, start_time):
        opts = dict(
            vo="libmpv",
            hwdec=HWDEC,
            loop_file="inf",
            keep_open="yes",
            hr_seek="yes",
            hr_seek_framedrop="no",
            framedrop=FRAMEDROP,
            mute="no" if self.isSelected() else "yes",  # 音は選んでいる動画だけ
            volume=str(self._volume),
            audio_fallback_to_null="yes",  # 音を出す装置がなくても再生は続ける
            osc="no",
            input_default_bindings="no",
            input_vo_keyboard="no",
            pause="yes" if paused else "no",
            speed="%.4f" % self._speed,
        )
        if start_time:
            opts["start"] = "%.6f" % start_time
        opts.update(EXTRA_OPTS)
        # 部品の作り方によっては無い設定がある（Mac 用は osc が無い）。無い設定は外して作り直す。
        optional = {"osc", "input_default_bindings", "input_vo_keyboard", "audio_fallback_to_null"}
        if sys.platform == "darwin":
            opts.pop("osc", None)  # Mac 用の部品には無い
        while True:
            try:
                p = _mpv.MPV(log_handler=self._mpv_log, loglevel=os.environ.get("RB_MPV_LOGLEVEL", "warn"), **opts)
                break
            except Exception as e:  # noqa: BLE001
                bad = _missing_option(e)
                if bad is None or bad not in optional or bad not in opts:
                    raise
                log.info("mpv にない設定を外します: %s", bad)
                opts.pop(bad)
        self.player = p

        @p.property_observer("dwidth")
        def _w(_n, v):
            h = p.dheight if v else None
            if v and h:
                self.bridge.sizeKnown.emit(int(v), int(h))

        @p.property_observer("dheight")
        def _h(_n, v):
            w = p.dwidth if v else None
            if v and w:
                self.bridge.sizeKnown.emit(int(w), int(v))

        @p.property_observer("time-pos")
        def _tp(_n, v):
            if v is not None:
                self.time_pos = v
                self.bridge.stateChanged.emit() if self.paused else None

        @p.property_observer("container-fps")
        def _fps(_n, v):
            self._fps = v

        @p.property_observer("duration")
        def _dur(_n, v):
            self._duration = v

        @p.property_observer("pause")
        def _pause(_n, v):
            self.paused = bool(v)
            self.bridge.stateChanged.emit()


    def _mpv_log(self, level, prefix, text):
        log.warning("mpv[%s] %s: %s", os.path.basename(self.path), prefix, text.rstrip())

    def _on_size_known(self, w, h):
        self._need_render = True
        self.board.schedule_render()
        if (w, h) == (int(self._w), int(self._h)) and self._size_known:
            return
        self.prepareGeometryChange()
        self._w, self._h = float(w), float(h)
        self._size_known = True
        if self._fit_on_size:
            self._fit_on_size = False
            self.setScale(NEW_ITEM_WIDTH / self._w)
        self._need_render = True
        self.update()

    def _on_frame_ready(self):
        self._need_render = True
        self.board.schedule_render()

    # ---------------------------------------------------------- 専用GL環境
    def init_gl(self, share_ctx):
        """この動画専用のGLコンテキストを作り、mpv の描画先を用意する。

        ボードの描画環境とテクスチャを共有するが、GLの状態は別々なので
        mpv 同士や Qt の描画と干渉しない。
        """
        if self.glc is not None or self.player is None or self.error:
            return
        glc = QOpenGLContext()
        glc.setFormat(share_ctx.format())
        glc.setShareContext(share_ctx)
        if not glc.create():
            raise RuntimeError("OpenGL コンテキストを作れません")
        surf = QOffscreenSurface()
        surf.setFormat(glc.format())
        surf.create()
        self.glc, self.surf = glc, surf
        if not glc.makeCurrent(surf):
            raise RuntimeError("OpenGL コンテキストを有効にできません")
        try:
            renderer = (glc.functions().glGetString(GL_RENDERER) or "").lower()
            if any(k in renderer for k in ("llvmpipe", "softpipe", "software", "gdi generic")) \
                    and "gpu_dumb_mode" not in EXTRA_OPTS:
                # ソフトウェア描画（GPUなし）では mpv の通常の描画が黒や緑になることがあるため簡易描画にする
                log.info("ソフトウェア描画を検出（%s）: mpv を簡易描画モードにします", renderer)
                self.player["gpu-dumb-mode"] = "yes"
            get_proc = _mpv.MpvGlGetProcAddressFn(
                lambda _ctx, name: glc.getProcAddress(name) or 0)
            self._get_proc = get_proc  # GC 防止
            self.ctx = RenderContext(_mpv, self.player, get_proc)
            self.ctx.set_update_callback(self.bridge.frameReady.emit)
        finally:
            glc.doneCurrent()
        # 描画先が決まってから読み込みを始める（先に始めると映像出力の初期化に失敗する）
        if not self._started:
            self._started = True
            self.player.play(self.path)

    def target_size(self, dev_w, dev_h):
        """画面に出る大きさ（元の解像度が上限）から描画先の大きさを決める。"""
        tw = min(int(dev_w) + FBO_STEP, int(self._w))
        th = min(int(dev_h) + FBO_STEP, int(self._h))
        tw = max(16, tw - tw % FBO_STEP if tw > FBO_STEP else tw)
        th = max(16, th - th % FBO_STEP if th > FBO_STEP else th)
        aspect = self._w / self._h
        if tw / th > aspect:
            tw = max(16, int(round(th * aspect)))
        else:
            th = max(16, int(round(tw / aspect)))
        return tw, th

    def render_offscreen(self, dev_w, dev_h, visible):
        """ボードの描画の前に呼ぶ。新しいコマがあれば専用の描画先に描く。描いたら True。"""
        if self.ctx is None:
            return False
        if not self.glc.makeCurrent(self.surf):
            return False
        try:
            has_frame = self.ctx.update()
            if not visible:
                # 見えていない動画は描かない。見えたときに今のコマを描く
                self._need_render = self._need_render or has_frame
                return False
            size = self.target_size(dev_w, dev_h)
            f = self.glc.functions()
            if self.fbo is None or self._fbo_size != size:
                self.fbo = QOpenGLFramebufferObject(size[0], size[1])
                self._fbo_size = size
                f.glBindTexture(GL_TEXTURE_2D, self.fbo.texture())
                f.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
                f.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                self._need_render = True
            if not (has_frame or self._need_render):
                return False
            self.ctx.render(self.fbo.handle(), size[0], size[1])
            f.glFinish()  # ボード側で使う前に描き終えておく（コンテキスト間の同期）
            self._need_render = False
            self._has_image = True
            if has_frame:
                self._render_times.append(time.perf_counter())
            return True
        finally:
            self.glc.doneCurrent()

    def release(self):
        if self.glc is not None and self.glc.makeCurrent(self.surf):
            try:
                if self.ctx is not None:
                    self.ctx.set_update_callback(None)
                    self.ctx.free()
                self.fbo = None
            except Exception:  # noqa: BLE001
                log.exception("描画先の解放に失敗")
            finally:
                self.glc.doneCurrent()
        self.ctx = None
        self.fbo = None
        if self.player is not None:
            try:
                self.player.terminate()
            except Exception:  # noqa: BLE001
                log.exception("mpv の終了に失敗")
            self.player = None
        self.glc = None
        if self.surf is not None:
            self.surf.destroy()
            self.surf = None

    def report_swap(self):
        if self.ctx is not None:
            self.ctx.report_swap()

    # ------------------------------------------------------------- 操作
    def toggle_play(self):
        if self.player is not None:
            self.player.pause = not self.player.pause

    def set_paused(self, paused):
        if self.player is not None:
            self.player.pause = paused

    def frame_step(self, forward=True):
        if self.player is not None:
            self.player.command("frame-step" if forward else "frame-back-step")

    def playback_fraction(self):
        if self.player is None or not self._duration:
            return None
        return (self.time_pos or 0.0) / self._duration

    def seek_fraction(self, f, exact=True):
        if self.player is None or not self._duration:
            return
        t = max(0.0, min(1.0, f)) * self._duration
        if self._fps:
            t = min(t, max(0.0, self._duration - 1.0 / self._fps))  # 最後のコマより先へ行かない
        self.time_pos = t
        try:
            # ドラッグ中は近いキーフレームへ素早く、離したら正確なコマへ
            self.player.command("seek", t, "absolute+exact" if exact else "absolute+keyframes")
        except Exception:  # noqa: BLE001
            log.exception("シークに失敗")

    def seek_end(self):
        self.seek_fraction(1.0)

    @property
    def speed(self):
        return self._speed

    def set_speed(self, v):
        self._speed = float(v)
        if self.player is not None:
            self.player.speed = self._speed
        self.update()

    def current_time(self):
        if self.player is not None:
            try:
                t = self.player.time_pos
                if t is not None:
                    return float(t)
            except Exception:  # noqa: BLE001
                pass
        return float(self.time_pos or 0.0)

    def poll_stats(self):
        """1秒ごとに呼ばれる。計測値を更新する。"""
        now = time.perf_counter()
        while self._render_times and now - self._render_times[0] > 1.0:
            self._render_times.popleft()
        self.stats["fps"] = float(len(self._render_times))
        p = self.player
        if p is None:
            return
        try:
            self.stats["src_fps"] = float(p.container_fps or 0.0)
            self.stats["vo_drop"] = int(p.frame_drop_count or 0)
            self.stats["dec_drop"] = int(p.decoder_frame_drop_count or 0)
        except Exception:  # noqa: BLE001
            pass

    def to_dict(self):
        return {
            **super().to_dict(),
            "path": self.path,
            "w": int(self._w),
            "h": int(self._h),
            "paused": bool(self.paused),
            "time": round(self.current_time(), 6),
            "speed": self._speed,
            "volume": self._volume,
        }

    # ------------------------------------------------------------- 音
    @property
    def volume(self):
        return self._volume

    def set_volume(self, v):
        self._volume = max(0, min(100, int(v)))
        if self.player is not None:
            try:
                self.player.volume = self._volume
            except Exception:  # noqa: BLE001
                log.exception("音量を変えられません")
        self.changed.emit()
        self.update()

    def selection_changed(self, selected):
        if self.player is not None:
            try:
                self.player.mute = not selected
            except Exception:  # noqa: BLE001
                pass

    def apply_state(self, d):
        super().apply_state(d)
        if int(d.get("volume", 100)) != self._volume:
            self.set_volume(int(d.get("volume", 100)))

    # ------------------------------------------------------------- 描画
    def paint(self, painter, option, widget=None):
        rect = self.boundingRect()
        drew_video = False
        if self.fbo is not None and self._has_image and not self.error:
            try:
                drew_video = self._blit(painter, rect)
            except Exception as e:  # noqa: BLE001
                log.exception("描画エラー")
                self.error = str(e)
        if not drew_video:
            self._paint_placeholder(painter, rect)
        if self._need_render and self.ctx is not None:
            self.board.schedule_render()  # 画面に入ってきた動画を描く
        self.paint_overlay(painter)

    def _blit(self, painter, rect):
        dev_w, dev_h = self.device_size(painter)
        if dev_w < 1 or dev_h < 1:
            return True
        if self._fbo_size != self.target_size(dev_w, dev_h):
            self.board.schedule_render()  # 拡大縮小に合わせて描画先の大きさを変える
        glctx = QOpenGLContext.currentContext()
        painter.beginNativePainting()
        try:
            f = glctx.functions()
            target = self.board.viewport_widget()
            f.glBindFramebuffer(GL_FRAMEBUFFER, target.defaultFramebufferObject())
            dpr = target.devicePixelRatioF()
            vw, vh = int(round(target.width() * dpr)), int(round(target.height() * dpr))
            f.glViewport(0, 0, vw, vh)
            blitter = self.board.blitter()
            blitter.bind()
            m = self._blit_matrix(painter, rect, vw, vh)
            blitter.blit(self.fbo.texture(), m, QOpenGLTextureBlitter.OriginTopLeft)
            blitter.release()
        finally:
            painter.endNativePainting()
        return True

    def _blit_matrix(self, painter, rect, vw, vh):
        """描く四角（-1〜1）→ 画面の位置。回転・左右反転もここで反映する。"""
        fx = -1.0 if self.flipped else 1.0
        # 頂点 (x, y) は -1〜1。y=+1 が上。項目内の座標へ
        to_item = QTransform(fx * rect.width() / 2, 0, 0, -rect.height() / 2,
                             rect.center().x(), rect.center().y())
        # 画面のピクセル → OpenGL の座標（-1〜1、上が+1）
        to_ndc = QTransform(2.0 / vw, 0, 0, -2.0 / vh, -1.0, 1.0)
        return QMatrix4x4(to_item * painter.deviceTransform() * to_ndc)

    def _paint_placeholder(self, painter, rect):
        painter.fillRect(rect, QColor(45, 45, 48))
        r = self._logical_rect(painter, rect)
        painter.save()
        painter.resetTransform()
        painter.setPen(QColor(220, 120, 120) if (self.missing or self.error) else QColor(160, 160, 160))
        if self.missing:
            msg = "ファイルが見つかりません\n" + self.path + "\n（右クリック →「ファイルの場所を指定」）"
        elif self.error:
            msg = "再生できません\n" + self.path + "\n" + self.error
        else:
            msg = "読み込み中…\n" + os.path.basename(self.path)
        painter.drawText(r.adjusted(8, 8, -8, -8), Qt.AlignCenter | Qt.TextWordWrap, msg)
        painter.restore()

    def info_lines(self):
        fps = self._fps or 0
        fn = str(int(round((self.time_pos or 0) * fps))) if fps else "-"
        fc = str(int(round(self._duration * fps))) if (fps and self._duration) else "-"
        st = self.stats
        return [
            ("⏸ " if self.paused else "▶ ") + f"コマ {fn} / {fc}"
            + (f"  速度 x{self._speed:g}" if self._speed != 1.0 else ""),
            f"表示 {st['fps']:.0f} / 元 {st['src_fps']:.2f} fps",
            f"落ち 表示:{st['vo_drop']}  読込:{st['dec_drop']}",
            f"音量 {self._volume}%" + ("（選んでいる間だけ鳴ります）" if self._volume else "（消音）"),
            os.path.basename(self.path),
        ]

    def mouseDoubleClickEvent(self, event):
        if not self._on_bar(event.pos()):
            self.toggle_play()
        event.accept()
