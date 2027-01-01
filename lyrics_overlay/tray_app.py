# -*- coding: utf-8 -*-
"""独立托盘进程：Ayatana AppIndicator（Gtk3）。

libayatana-appindicator 是 SNI 托盘的标准库，StatusNotifierItem 与
dbusmenu 协议全部由库实现；但它的 GI 绑定是 Gtk3 的，与 GTK4 主程序
不能共存于同一进程，故以独立进程运行：

  python3 -m lyrics_overlay.tray_app

点击行为：左键单击打开设置窗口；右键菜单「设置… / 退出」。
退出通过主进程控制接口的 D-Bus Quit 方法；主进程退出（总线名消失）
后本进程自动退出。
"""

import os
import subprocess
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, Gio

# Ayatana 是社区维护版；旧 libappindicator（AppIndicator3）作为回退
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except ValueError:
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3 as AppIndicator

APP_ID = "lyrics-overlay-xesam-asText"
OVERLAY_BUS_NAME = "org.xesam.LyricOverlay"
OVERLAY_OBJECT_PATH = "/org/xesam/LyricOverlay"
OVERLAY_IFACE = "org.xesam.LyricOverlay.Control"

# 启动器把实现包放在 /usr/lib/<name>/lyrics_overlay/，托盘进程 cwd 任意，
# 显式把包根加进 sys.path，保证 import lyrics_overlay.* 可用
_PKG_PARENTS = [
    Path(__file__).resolve().parent.parent,
    Path("/usr/lib/lyrics-overlay-xesam-asText"),
]
for _p in _PKG_PARENTS:
    if (_p / "lyrics_overlay").is_dir():
        sys.path.insert(0, str(_p))
        break


def _icon_name():
    """AppIndicator 接受主题图标名或绝对文件路径，按优先级找吉祥物图。"""
    candidates = [
        Path(__file__).resolve().parent.parent / "icons" / "icon128.png",
        Path("/usr/share/icons/hicolor/128x128/apps/lyrics-overlay-xesam-asText.png"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return "media-playback-pause"  # 主题图标兜底


def _launch_settings():
    """拉起独立的设置窗口进程（与主进程同一实现包）。"""
    env = dict(os.environ)
    for _p in _PKG_PARENTS:
        if (_p / "lyrics_overlay").is_dir():
            env["PYTHONPATH"] = (
                str(_p) + os.pathsep + env["PYTHONPATH"]
                if env.get("PYTHONPATH") else str(_p))
            break
    subprocess.Popen(
        [sys.executable, "-m", "lyrics_overlay.settings_app"], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _quit_overlay():
    """通过控制接口通知主进程退出。"""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            OVERLAY_BUS_NAME, OVERLAY_OBJECT_PATH, OVERLAY_IFACE,
            "Quit", None, None, Gio.DBusCallFlags.NONE, 3000, None)
    except GLib.Error as exc:
        print(f"通知主进程退出失败: {exc}", file=sys.stderr)
        Gtk.main_quit()


def run():
    indicator = AppIndicator.Indicator.new(
        APP_ID, _icon_name(), AppIndicator.IndicatorCategory.APPLICATION_STATUS)
    indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)

    menu = Gtk.Menu()
    settings_item = Gtk.MenuItem(label="设置…")
    settings_item.connect("activate", lambda *_b: _launch_settings())
    quit_item = Gtk.MenuItem(label="退出")
    quit_item.connect("activate", lambda *_b: _quit_overlay())
    menu.append(settings_item)
    menu.append(quit_item)
    menu.show_all()
    indicator.set_menu(menu)

    # 主进程的总线名消失（退出/崩溃）时自动退出，不留孤儿托盘
    def on_vanished(_bus, _name):
        Gtk.main_quit()

    Gio.bus_watch_name(
        Gio.BusType.SESSION, OVERLAY_BUS_NAME, Gio.BusNameWatcherFlags.NONE,
        None, on_vanished)

    Gtk.main()


if __name__ == "__main__":
    run()
