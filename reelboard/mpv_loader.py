"""libmpv の読み込み。Windows / Mac では同梱の libmpv フォルダを探してから mpv を import する。"""
import os
import sys


def _candidate_dirs():
    base = os.path.dirname(os.path.abspath(sys.argv[0] or __file__))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for root in dict.fromkeys([base, here, getattr(sys, "_MEIPASS", here)]):
        yield os.path.join(root, "libmpv")
        yield root


def load_mpv():
    if sys.platform == "win32":
        for d in _candidate_dirs():
            if any(os.path.exists(os.path.join(d, n)) for n in ("libmpv-2.dll", "mpv-2.dll", "mpv-1.dll")):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(d)
                except (AttributeError, OSError):
                    pass
                break
    elif sys.platform == "darwin":
        for d in _candidate_dirs():
            main = os.path.join(d, "libmpv.dylib")
            if os.path.exists(main):
                return _load_mpv_darwin(d, main)
    import mpv  # noqa: E402  (python-mpv)
    return mpv


def _dylib_deps(path):
    """Mach-O の LC_LOAD_DYLIB から @rpath/xxx.dylib の名前だけを拾う（簡易）。"""
    import re
    with open(path, "rb") as f:
        data = f.read()
    return set(m.decode() for m in re.findall(rb"@rpath/([A-Za-z0-9_.+-]+\.dylib)\x00", data))


def _load_mpv_darwin(d, main):
    """同梱の libmpv.dylib と、その部品（@rpath で参照）を先に読み込んでおく。
    部品は依存の少ないものから順に読み込むので、@rpath が解決できなくても動く。"""
    import ctypes
    import ctypes.util
    names = [n for n in os.listdir(d) if n.endswith(".dylib")]
    deps = {n: _dylib_deps(os.path.join(d, n)) & set(names) - {n} for n in names}
    loaded, order = set(), []
    while len(order) < len(names):
        ready = [n for n in sorted(names) if n not in loaded and deps[n] <= loaded]
        if not ready:  # 循環などがあれば残りをそのまま
            ready = [n for n in sorted(names) if n not in loaded]
        for n in ready:
            loaded.add(n)
            order.append(n)
    for n in order:
        try:
            ctypes.CDLL(os.path.join(d, n), mode=ctypes.RTLD_GLOBAL)
        except OSError:
            if n == "libmpv.dylib":
                raise
    orig = ctypes.util.find_library
    ctypes.util.find_library = lambda name: main if name == "mpv" else orig(name)
    try:
        import mpv  # noqa: E402  (python-mpv)
    finally:
        ctypes.util.find_library = orig
    return mpv
