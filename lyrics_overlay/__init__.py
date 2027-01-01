# -*- coding: utf-8 -*-
"""lyrics-overlay-xesam-asText —— xesam:asText 歌词的 Wayland 悬浮显示端（实现包）。

独立项目，只消费 MPRIS2 接口，不依赖任何私有 D-Bus 接口。
歌词来源是 MPRIS Metadata 里的 xesam:asText（把歌词全文放进该字段是
播放器侧的惯例，非 MPRIS 规范行为；MoeKoe MPRIS 插件即照此推送，
歌词以 LRC 或纯文本随 Metadata 到达）。

模块结构：
  main          进程入口（--settings 时分支到 settings_app）
  cli           命令行参数
  constants     共享常量与默认值
  config        配置文件读写（~/.config/lyrics-overlay-xesam-asText/config.json）
  lrc           LRC 解析与当前行定位
  util          小工具（clamp / deep_unpack / install_sigint）
  layer_shell   gtk4-layer-shell 缺失时的用户级回退加载
  overlay       悬浮窗本体（MPRIS 监听 + layer-shell 窗口 + 控制接口）
  tray          StatusNotifierItem 托盘图标
  settings_app  设置窗口（独立进程，经会话总线实时推送配置）

依赖：python-gobject、gtk4、gtk4-layer-shell（见同目录 README）
"""

from lyrics_overlay.main import main

__all__ = ["main"]
