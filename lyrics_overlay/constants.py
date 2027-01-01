# -*- coding: utf-8 -*-
"""共享常量：D-Bus 名称、显示默认值、配置路径、托盘常量。"""

import os
from pathlib import Path

# ---- MPRIS ----
DEFAULT_BUS_NAME = "org.mpris.MediaPlayer2.MoeKoeMusic"
BUS_NAME_AUTO = "auto"           # bus_name 配置值：自动探测带歌词的播放器
MPRIS_NAME_PREFIX = "org.mpris.MediaPlayer2."
PROBE_DEBOUNCE_MS = 400          # 探测去抖：播放器上下线风暴时只探一次
OBJECT_PATH = "/org/mpris/MediaPlayer2"
IFACE_PLAYER = "org.mpris.MediaPlayer2.Player"
IFACE_PROPS = "org.freedesktop.DBus.Properties"

# ---- 悬浮窗控制接口（设置窗口 ↔ 运行中的悬浮窗）----
# 总线名可用环境变量 LYRICS_OVERLAY_BUS 覆盖（多实例/测试用）
OVERLAY_BUS_NAME = os.environ.get(
    "LYRICS_OVERLAY_BUS", "org.xesam.LyricOverlay")
OVERLAY_OBJECT_PATH = "/org/xesam/LyricOverlay"
OVERLAY_IFACE = "org.xesam.LyricOverlay.Control"

# ---- 显示配置 ----
POSITIONS = (
    "top-left", "top-center", "top-right",
    "bottom-left", "bottom-center", "bottom-right",
)
CUSTOM_POSITION = "custom"   # 拖动后的自由位置（x/y 为像素坐标）
DEFAULT_POSITION = "bottom-center"
DEFAULT_OPACITY = 0.62
DEFAULT_CLICK_THROUGH = True
DEFAULT_SCALE = 1.0
SCALE_MIN = 0.5
SCALE_MAX = 2.0
DEFAULT_FONT_SIZE = 28       # 基础字号（pt），实际字号 = font_size × scale
FONT_SIZE_MIN = 6
FONT_SIZE_MAX = 72
DEFAULT_MARGIN = 64          # 预设位置距屏幕边缘像素
MARGIN_MAX = 1000
DEFAULT_LAYER = "overlay"    # overlay / top
DEFAULT_DYNAMIC_SIZE = True  # 每句歌词变化时窗口跟随内容伸缩
DEFAULT_TEXT_COLOR = "#ffffff"
DEFAULT_BG_COLOR = "#0a0a0e"
DEFAULT_FONT_FAMILY = ""     # 空 = GTK 默认字体
TICK_MS = 250                # 进度轮询周期

# 设置窗口管理的全部配置键（Apply/Reload 按此过滤）
SETTINGS_KEYS = (
    "enabled", "show_track", "click_through", "opacity", "scale",
    "font_size", "margin", "position", "layer", "bus_name",
    "dynamic_size", "text_color", "bg_color", "font_family",
)

# 各键在 D-Bus a{sv} 里的 Variant 签名（x/y / active_bus 为只读展示，同样走该表）
VARIANT_SIG = {
    "enabled": "b", "show_track": "b", "click_through": "b",
    "opacity": "d", "scale": "d",
    "font_size": "i", "margin": "i", "x": "i", "y": "i",
    "position": "s", "layer": "s", "bus_name": "s", "active_bus": "s",
    "dynamic_size": "b", "text_color": "s", "bg_color": "s",
    "font_family": "s",
}

APP_ID = "lyrics-overlay-xesam-asText"
CONFIG_DIR = Path(os.environ.get(
    "XDG_CONFIG_HOME", str(Path.home() / ".config"))) / APP_ID
CONFIG_FILE = CONFIG_DIR / "config.json"

# 纯音乐占位歌词（网易云/KRC 常用）——当前行是这个值时悬浮窗不显示
INSTRUMENTAL_MARKERS = ("纯音乐，请欣赏", "纯音乐，请欣赏。", "纯音乐，请欣赏！")

# StatusNotifierItem 托盘（桌面 shell 提供托盘时可见，用于退出/设置）
SNI_IFACE = "org.kde.StatusNotifierItem"
SNI_MENU_IFACE = "com.canonical.dbusmenu"
SNI_WATCHER_NAME = "org.kde.StatusNotifierWatcher"
SNI_WATCHER_PATH = "/StatusNotifierWatcher"
SNI_OBJECT_PATH = "/StatusNotifierItem"

SYSTEM_TYPELIB = Path("/usr/lib/girepository-1.0/Gtk4LayerShell-1.0.typelib")
LOCAL_LAYER_DIR = Path.home() / ".local/lib/moekoe-layer-shell"
