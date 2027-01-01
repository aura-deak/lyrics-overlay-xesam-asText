# -*- coding: utf-8 -*-
"""gtk4-layer-shell 加载：系统未装时回退到用户级安装目录。"""

import ctypes
import os

from lyrics_overlay.constants import LOCAL_LAYER_DIR, SYSTEM_TYPELIB


def prepare_layer_shell():
    if SYSTEM_TYPELIB.exists() or not LOCAL_LAYER_DIR.exists():
        return
    typelib_dir = LOCAL_LAYER_DIR / "typelib"
    if not (typelib_dir / "Gtk4LayerShell-1.0.typelib").exists():
        return
    os.environ.setdefault("GI_TYPELIB_PATH", str(typelib_dir))
    # typelib 里的动态库按 SONAME 走 dlopen，先预加载让它命中已加载模块
    for name in ("libgtk4-layer-shell.so.0", "libgtk4-layer-shell.so.1"):
        candidate = LOCAL_LAYER_DIR / name
        if candidate.exists():
            ctypes.CDLL(str(candidate.resolve()), mode=ctypes.RTLD_GLOBAL)
            break
