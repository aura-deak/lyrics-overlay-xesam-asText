# -*- coding: utf-8 -*-
"""与 UI 无关的小工具。"""

import signal


def clamp(value, lo, hi):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return lo
    return min(max(value, lo), hi)


def deep_unpack(value, GLib):
    """把 GLib.Variant 一路解包到普通 Python 值。"""
    while isinstance(value, GLib.Variant):
        value = value.unpack()
    return value


def install_sigint(loop):
    """让 Ctrl+C 能退出 GLib 主循环（悬浮窗与设置窗口共用）。"""
    from gi.repository import GLib

    def _quit():
        loop.quit()
        return GLib.SOURCE_REMOVE

    try:
        from gi.repository import GLibUnix
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _quit)
    except (ImportError, AttributeError, TypeError):
        try:
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _quit)
        except (AttributeError, TypeError):
            signal.signal(
                signal.SIGINT,
                lambda *_s: GLib.idle_add(lambda: (loop.quit(), False)[1]))
