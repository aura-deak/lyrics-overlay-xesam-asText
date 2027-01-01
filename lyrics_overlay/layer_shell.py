# -*- coding: utf-8 -*-
"""gtk4-layer-shell 加载。

必须在 import gi（加载 GTK/libwayland）之前把 libgtk4-layer-shell.so 以
RTLD_GLOBAL 预加载：GTK4 加载后 libwayland 已在进程里，layer-shell 无法
再注入自己的协议实现，init_for_window 会静默失败
（"GtkWindow is not a layer surface"），窗口被合成器当普通窗口平铺。
见 https://github.com/wmww/gtk4-layer-shell/blob/main/linking.md
"""

import ctypes

from lyrics_overlay.constants import LOCAL_LAYER_DIR, SYSTEM_TYPELIB


def prepare_layer_shell():
    # 系统没装 typelib 时，回退到用户级安装目录（设 GI_TYPELIB_PATH）
    if not SYSTEM_TYPELIB.exists() and LOCAL_LAYER_DIR.exists():
        typelib_dir = LOCAL_LAYER_DIR / "typelib"
        if (typelib_dir / "Gtk4LayerShell-1.0.typelib").exists():
            import os
            os.environ.setdefault("GI_TYPELIB_PATH", str(typelib_dir))

    # 预加载动态库：RTLD_GLOBAL 使其先于 libwayland 被 dlopen，
    # gtk4-layer-shell 才能拦截 wl_proxy 创建，layer surface 正常生效
    candidates = []
    if SYSTEM_TYPELIB.exists():
        # 系统包：按常见 SONAME 依次尝试
        candidates.extend(["libgtk4-layer-shell.so",
                           "libgtk4-layer-shell.so.1",
                           "libgtk4-layer-shell.so.0"])
    if LOCAL_LAYER_DIR.exists():
        # 免 root 安装布局：本地目录里的具体文件
        candidates.extend([str(LOCAL_LAYER_DIR / "libgtk4-layer-shell.so.0"),
                           str(LOCAL_LAYER_DIR / "libgtk4-layer-shell.so.1")])
    for candidate in candidates:
        try:
            ctypes.CDLL(candidate, mode=ctypes.RTLD_GLOBAL)
            return
        except OSError:
            continue
