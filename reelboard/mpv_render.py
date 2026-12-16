"""libmpv の描画API（render API）を安全に呼ぶための小さな部品。

python-mpv 1.0.x の MpvRenderContext は、設定値の配列を作るときに中身のメモリを
呼び出し前に解放してしまうことがある（描画先がランダムに壊れて真っ黒になる）。
ここでは設定値を自分で保持したまま libmpv を呼ぶ。
"""
from ctypes import POINTER, c_int, c_void_p, cast, create_string_buffer, pointer, sizeof


def _param_array(M, items):
    params = [M.MpvRenderParam(name, value) for name, value in items]
    params.append(M.MpvRenderParam("invalid"))
    arr = (M.MpvRenderParam * len(params))(*params)
    return arr, params  # params を呼び出し側で保持すること


class RenderContext:
    def __init__(self, M, player, get_proc_address):
        self._M = M
        init = M.MpvOpenGLInitParams(get_proc_address)
        api = create_string_buffer(b"opengl")
        p_api = M.MpvRenderParam("invalid")
        p_api.type_id = 1
        p_api.data = cast(api, c_void_p)
        p_init = M.MpvRenderParam("invalid")
        p_init.type_id = 2
        p_init.data = cast(pointer(init), c_void_p)
        end = M.MpvRenderParam("invalid")
        arr = (M.MpvRenderParam * 3)(p_api, p_init, end)
        buf = cast(create_string_buffer(sizeof(M.MpvRenderCtxHandle)), POINTER(M.MpvRenderCtxHandle))
        M._mpv_render_context_create(buf, player.handle, arr)
        self._keep = (init, api, get_proc_address, buf)
        self._handle = buf.contents
        self._cb = None

    def set_update_callback(self, func):
        M = self._M
        if func is None:
            self._cb = M.RenderUpdateFn(lambda _ud: None)
        else:
            self._cb = M.RenderUpdateFn(lambda _ud: func())
        M._mpv_render_context_set_update_callback(self._handle, self._cb, None)

    def update(self):
        """新しいコマがあれば True。"""
        return bool(self._M._mpv_render_context_update(self._handle) & 1)

    def render(self, fbo, w, h):
        M = self._M
        fbo_s = M.MpvOpenGLFBO(w, h, fbo, 0)
        flip = c_int(0)
        block = c_int(0)  # コマの表示時刻まで待たない（複数本を順に描くため）
        ps = []
        for type_id, obj in ((3, fbo_s), (4, flip), (12, block)):
            p = M.MpvRenderParam("invalid")
            p.type_id = type_id
            p.data = cast(pointer(obj), c_void_p)
            ps.append(p)
        ps.append(M.MpvRenderParam("invalid"))
        arr = (M.MpvRenderParam * len(ps))(*ps)
        M._mpv_render_context_render(self._handle, arr)
        # fbo_s / flip / block はここまで生きている

    def report_swap(self):
        self._M._mpv_render_context_report_swap(self._handle)

    def free(self):
        self._M._mpv_render_context_free(self._handle)
