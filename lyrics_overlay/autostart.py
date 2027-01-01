# -*- coding: utf-8 -*-
"""freedesktop 自启动项管理（XDG autostart）。

开关即写/删 ~/.config/autostart/lyrics-overlay-xesam-asText.desktop：
登录图形会话时由符合该规范的桌面环境（GNOME/KDE/niri+session 层等）
自动拉起悬浮歌词。
"""

import os
import sys
from pathlib import Path

DESKTOP_NAME = "lyrics-overlay-xesam-asText.desktop"


def _autostart_dir():
    return Path(os.environ.get(
        "XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "autostart"


def desktop_file_path():
    return _autostart_dir() / DESKTOP_NAME


def _launcher_path():
    """悬浮歌词启动器的绝对路径。

    优先取项目根目录的 lyrics-overlay-xesam-asText 薄壳脚本（相对本包固定）；
    兜底用 sys.argv[0]（按当初启动的方式解析）。
    """
    project_launcher = (Path(__file__).resolve().parent.parent
                        / "lyrics-overlay-xesam-asText")
    if project_launcher.is_file():
        return project_launcher
    return Path(sys.argv[0] or "lyrics-overlay-xesam-asText").resolve()


def _desktop_content():
    exec_path = _launcher_path()
    # Exec 里的路径按规范要转义反斜杠并加引号，防路径含空格
    quoted = '"%s"' % str(exec_path).replace("\\", "\\\\")
    icon = ""
    icon_path = (Path(__file__).resolve().parent.parent
                 / "icons" / "icon128.png")
    if icon_path.is_file():
        icon = "Icon=%s\n" % icon_path
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Moekoe Lyric Overlay\n"
        "Comment=MPRIS 歌词悬浮显示\n"
        "Exec=%s\n"
        "%s"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    ) % (quoted, icon)


def is_enabled():
    """自启动项是否存在且未被 Hidden 禁用。"""
    try:
        text = desktop_file_path().read_text(encoding="utf-8")
    except OSError:
        return False
    return "Hidden=true" not in text


def enable():
    """写入自启动项，返回是否成功。"""
    try:
        desktop_file_path().parent.mkdir(parents=True, exist_ok=True)
        desktop_file_path().write_text(_desktop_content(), encoding="utf-8")
        return True
    except OSError:
        return False


def disable():
    """删除自启动项，返回是否成功（不存在也算成功）。"""
    return _remove(desktop_file_path())


def _remove(path):
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False
