# -*- coding: utf-8 -*-
"""进程入口：默认起悬浮窗，--settings 时起设置窗口。"""

import sys

from lyrics_overlay.cli import parse_args
from lyrics_overlay.layer_shell import prepare_layer_shell
from lyrics_overlay.util import install_sigint


def main():
    args = parse_args()

    if args.settings:
        from lyrics_overlay.settings_app import run

        return run()

    prepare_layer_shell()

    import gi
    from gi.repository import GLib

    use_ui = not args.dump
    if use_ui:
        try:
            gi.require_version("Gtk4LayerShell", "1.0")
        except ValueError:
            sys.exit(
                "错误：未找到 gtk4-layer-shell。\n"
                "  推荐安装： sudo pacman -S gtk4-layer-shell\n"
                "  免 root 安装方法见 README.md")
        # Gtk/Gdk/Gtk4LayerShell 的导入在 overlay._build_ui 里完成

    loop = GLib.MainLoop()
    if args.dump:
        print("监听 MPRIS xesam:asText 歌词（--dump，Ctrl+C 退出）", flush=True)

    from lyrics_overlay.overlay import Overlay

    Overlay(args, loop, use_ui)
    install_sigint(loop)
    loop.run()
    return 0
