# -*- coding: utf-8 -*-
"""命令行参数。

除 --settings / --no-persist / --dump 外，其余项均有同名配置键：
配置文件为底，命令行参数在本次运行中覆盖。
"""

import argparse

from lyrics_overlay.constants import BUS_NAME_AUTO


def parse_args():
    parser = argparse.ArgumentParser(
        prog="lyrics-overlay-xesam-asText",
        description="MPRIS xesam:asText 歌词的 Wayland 悬浮显示端",
    )
    parser.add_argument("--bus-name", default=None,
                        help="MPRIS 播放器总线名（手动锁定歌词源；默认走配置 "
                             "bus_name，配置为 auto 时自动探测带歌词的播放器）")
    parser.add_argument("--anchor", choices=("bottom", "top"), default=None,
                        help="无持久化位置时的悬浮位置（bottom/top）")
    parser.add_argument("--margin", type=int, default=None,
                        help="距屏幕边缘的距离（像素，默认取配置 margin，缺省 64）")
    parser.add_argument("--font-size", type=int, default=None,
                        help="基础字号 pt（默认取配置 font_size，缺省 28）")
    parser.add_argument("--layer", choices=("overlay", "top"), default=None,
                        help="layer-shell 层级（默认取配置 layer，缺省 overlay）")
    parser.add_argument("--show-track", action="store_true", default=None,
                        help="歌词上方显示曲目名")
    parser.add_argument("--no-click-through", action="store_false", dest="click_through",
                        default=None, help="关闭鼠标穿透（默认穿透开）")
    parser.add_argument("--settings", action="store_true",
                        help="打开设置窗口（独立进程；悬浮歌词运行中可实时生效）")
    parser.add_argument("--no-persist", action="store_true",
                        help="不读写本地配置文件（本次运行完全用命令行参数/默认值）")
    parser.add_argument("--dump", action="store_true",
                        help="不创建窗口，把当前歌词行打印到终端（调试）")
    return parser.parse_args()
