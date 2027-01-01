# -*- coding: utf-8 -*-
"""悬浮窗本体：MPRIS 监听 + layer-shell 窗口 + D-Bus 控制接口 + 托盘。

歌词源：bus_name 配置为 "auto"（默认）时探测会话总线上的 MPRIS 播放器，
选第一个 xesam:asText 非空的作为歌词源（active_bus）；播放器上线/下线
自动重探（去抖）。手动指定总线名则锁定该源不做探测。

设置窗口（settings_app，独立进程）通过会话总线上 OVERLAY_IFACE 的
SetProperties/GetProperties 实时读写这里的运行状态；每次改动写回本地
配置文件（拖动悬浮窗也一样），并用 Changed 信号通知设置窗口回同步。
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from lyrics_overlay.config import load_config, save_config
from lyrics_overlay.constants import (
    BUS_NAME_AUTO,
    CUSTOM_POSITION,
    DEFAULT_BG_COLOR,
    DEFAULT_BUS_NAME,
    DEFAULT_CLICK_THROUGH,
    DEFAULT_DYNAMIC_SIZE,
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_LAYER,
    DEFAULT_MARGIN,
    DEFAULT_OPACITY,
    DEFAULT_POSITION,
    DEFAULT_SCALE,
    DEFAULT_TEXT_COLOR,
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    IFACE_PLAYER,
    IFACE_PROPS,
    INSTRUMENTAL_MARKERS,
    MARGIN_MAX,
    MPRIS_NAME_PREFIX,
    OBJECT_PATH,
    OVERLAY_BUS_NAME,
    OVERLAY_IFACE,
    OVERLAY_OBJECT_PATH,
    POSITIONS,
    PROBE_DEBOUNCE_MS,
    SCALE_MAX,
    SCALE_MIN,
    SETTINGS_KEYS,
    TICK_MS,
    VARIANT_SIG,
)
from lyrics_overlay.lrc import current_index, parse_lrc
from lyrics_overlay.util import clamp, deep_unpack

# 设置窗口 ↔ 悬浮窗的控制接口
CONTROL_XML = f"""
<node>
  <interface name='{OVERLAY_IFACE}'>
    <method name='GetProperties'>
      <arg type='a{{sv}}' direction='out'/>
    </method>
    <method name='SetProperties'>
      <arg type='a{{sv}}' direction='in'/>
    </method>
    <method name='Ping'>
      <arg type='s' direction='out'/>
    </method>
    <method name='Quit'/>
    <method name='Refresh'/>
    <signal name='Changed'>
      <arg type='a{{sv}}'/>
    </signal>
  </interface>
</node>
"""


class Overlay:
    def __init__(self, args, loop, use_ui):
        from gi.repository import Gio, GLib

        self.args = args
        self.loop = loop
        self.use_ui = use_ui
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

        # ---- 歌词状态（全部来自 MPRIS xesam:asText 惯例）----
        self.lyrics_lines = None     # parse_lrc 结果；None = 纯文本模式
        self.lyrics_plain = ""       # 纯文本模式下的整段歌词
        self._raw_as_text = ""       # 上次见到的 xesam:asText 原文（变化检测）
        self.playback = "Stopped"
        self.track_text = ""
        self.trackid = None
        self.position_s = 0.0        # 最近一次读到的播放进度（秒）

        # ---- 显示配置：配置文件为底，命令行参数覆盖 ----
        cfg = {} if args.no_persist else load_config()
        self.enabled = bool(cfg.get("enabled", True))
        self.opacity = clamp(cfg.get("opacity", DEFAULT_OPACITY), 0.0, 1.0)
        self.scale = clamp(cfg.get("scale", DEFAULT_SCALE), SCALE_MIN, SCALE_MAX)
        self.font_size = int(clamp(
            cfg.get("font_size", DEFAULT_FONT_SIZE), FONT_SIZE_MIN, FONT_SIZE_MAX))
        self.margin = int(clamp(cfg.get("margin", DEFAULT_MARGIN), 0, MARGIN_MAX))
        self.layer = (cfg.get("layer") if cfg.get("layer") in ("overlay", "top")
                      else DEFAULT_LAYER)
        # bus_name: "auto" = 探测带歌词的播放器；否则手动锁定一个总线名。
        # self.bus_name 存配置值，self.active_bus 存实际使用的总线名。
        cfg_bus = str(cfg.get("bus_name") or BUS_NAME_AUTO).strip()
        if args.bus_name:            # 命令行参数覆盖同名配置
            cfg_bus = args.bus_name.strip()
        self.bus_name = cfg_bus or BUS_NAME_AUTO
        self.active_bus = self.bus_name  # 探测后更新；手动模式等于 bus_name
        if args.margin is not None:
            self.margin = int(clamp(args.margin, 0, MARGIN_MAX))
        if args.font_size is not None:
            self.font_size = int(clamp(args.font_size, FONT_SIZE_MIN, FONT_SIZE_MAX))
        if args.layer is not None:
            self.layer = args.layer

        position = cfg.get("position")
        if not position:
            position = ("%s-center" % args.anchor if args.anchor
                        else DEFAULT_POSITION)
        self.position = (position if position in POSITIONS or position == CUSTOM_POSITION
                         else DEFAULT_POSITION)
        self.click_through = (DEFAULT_CLICK_THROUGH if args.click_through is None
                              else args.click_through)
        self.show_track = bool(args.show_track) or bool(cfg.get("show_track", False))
        self.dynamic_size = bool(cfg.get("dynamic_size", DEFAULT_DYNAMIC_SIZE))
        self.text_color = self._valid_color(
            cfg.get("text_color"), DEFAULT_TEXT_COLOR)
        self.bg_color = self._valid_color(
            cfg.get("bg_color"), DEFAULT_BG_COLOR)
        self.font_family = str(cfg.get("font_family", DEFAULT_FONT_FAMILY) or "")
        self.pos_x = int(cfg.get("x", 0) or 0)
        self.pos_y = int(cfg.get("y", 0) or 0)
        self._drag_origin = None     # 拖动开始时窗口的绝对左上角
        self._render_key = None      # 上次实际渲染的内容（去重，防 tick 闪烁）
        self._fixed_w = 0            # 非动态尺寸时锁定的窗口最小宽/高
        self._fixed_h = 0
        self._sig_ids = []           # MPRIS 订阅 id（换歌词源时退订重订）
        self._probe_timer = None     # 探测去抖定时器
        self.css_provider = None
        self.window = None
        self._tray_proc = None       # 独立托盘进程（Ayatana AppIndicator）

        # 单实例：重复启动时直接退出
        try:
            result = self.bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "RequestName",
                GLib.Variant("(su)", (OVERLAY_BUS_NAME, 0)),
                GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 3000, None)
            # 1 = DBUS_REQUEST_NAME_REPLY_PRIMARY_OWNER
            if result.unpack()[0] != 1:
                print("已有另一个悬浮歌词实例在运行", file=sys.stderr)
                raise SystemExit(1)
        except GLib.Error as exc:
            print(f"提示: 申请 {OVERLAY_BUS_NAME} 失败: {exc}", file=sys.stderr)

        if use_ui:
            self._register_control()
            self._build_ui()
            self._start_tray_process()

        self._subscribe_watchers()

        self._probe_source()   # 探测歌词源（auto 模式）或锁定手动总线名
        self.render()

        # 心跳：定期读 Position 推进当前行（MPRIS Position 是属性不是信号，
        # 播放中的进度只能靠轮询；行未变化时 render 内部去重，不产生重绘）
        GLib.timeout_add(TICK_MS, self._tick)

    def _start_tray_process(self):
        """拉起独立托盘进程（Ayatana AppIndicator，Gtk3 不能进本进程）。"""
        env = dict(os.environ)
        proj_root = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = (
            proj_root + os.pathsep + env["PYTHONPATH"]
            if env.get("PYTHONPATH") else proj_root)
        self._tray_proc = subprocess.Popen(
            [sys.executable, "-m", "lyrics_overlay.tray_app"], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _stop_tray_process(self):
        proc, self._tray_proc = self._tray_proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    # ---------------- 配置持久化 ----------------

    def _persist(self, **updates):
        if self.args.no_persist:
            return
        cfg = load_config()
        cfg.update(updates)
        save_config(cfg)

    # ---------------- 控制接口（设置窗口 → 悬浮窗） ----------------

    def _register_control(self):
        from gi.repository import Gio

        self._control_info = Gio.DBusNodeInfo.new_for_xml(CONTROL_XML)
        self.bus.register_object(
            OVERLAY_OBJECT_PATH, self._control_info.interfaces[0],
            self._on_control_method, None, None)

    def _on_control_method(self, _conn, _sender, _path, _iface, method, params,
                           invocation):
        from gi.repository import GLib

        if method == "Ping":
            invocation.return_value(GLib.Variant("(s)", ("pong",)))
        elif method == "Quit":
            invocation.return_value(GLib.Variant("()", ()))
            self.quit()
        elif method == "Refresh":
            invocation.return_value(GLib.Variant("()", ()))
            self.refresh()
        elif method == "GetProperties":
            invocation.return_value(
                GLib.Variant("(a{sv})", (self._props_var(),)))
        elif method == "SetProperties":
            self._apply_updates(params.unpack()[0])
            invocation.return_value(GLib.Variant("()", ()))

    def _props_var(self):
        from gi.repository import GLib

        values = {
            "enabled": self.enabled,
            "show_track": self.show_track,
            "click_through": self.click_through,
            "opacity": self.opacity,
            "scale": self.scale,
            "font_size": self.font_size,
            "margin": self.margin,
            "position": self.position,
            "layer": self.layer,
            "bus_name": self.bus_name,
            "dynamic_size": self.dynamic_size,
            "text_color": self.text_color,
            "bg_color": self.bg_color,
            "font_family": self.font_family,
            "active_bus": self.active_bus or "",   # 只读展示：当前歌词源
            "x": self.pos_x,   # 只读展示：拖动自定义位置的坐标
            "y": self.pos_y,
        }
        return {k: GLib.Variant(VARIANT_SIG[k], v) for k, v in values.items()}

    def _apply_updates(self, updates):
        """应用设置窗口推来的键值（类型校验 + 夹取），持久化并广播。"""
        applied = {}
        for key, value in updates.items():
            if key not in SETTINGS_KEYS:
                continue  # x/y 只读，外部改不了
            if key in ("enabled", "show_track", "click_through",
                       "dynamic_size"):
                value = bool(value)
            elif key == "opacity":
                value = clamp(value, 0.0, 1.0)
            elif key == "scale":
                value = clamp(value, SCALE_MIN, SCALE_MAX)
            elif key == "font_size":
                value = int(clamp(value, FONT_SIZE_MIN, FONT_SIZE_MAX))
            elif key == "margin":
                value = int(clamp(value, 0, MARGIN_MAX))
            elif key in ("position", "layer", "bus_name"):
                value = str(value)
                if (key == "position" and value not in POSITIONS
                        and value != CUSTOM_POSITION):
                    continue
                if key == "layer" and value not in ("overlay", "top"):
                    continue
                if key == "bus_name" and not value.strip():
                    continue
                value = value.strip()
            elif key in ("text_color", "bg_color"):
                fallback = getattr(
                    self, "text_color" if key == "text_color" else "bg_color")
                value = self._valid_color(value, fallback)
            elif key == "font_family":
                value = str(value or "").strip()[:80]
            else:
                continue
            applied[key] = value

        if not applied:
            return applied

        for key, value in applied.items():
            setattr(self, key, value)

        if any(k in applied for k in ("opacity", "scale", "font_size",
                                      "text_color", "bg_color",
                                      "font_family")):
            self._reload_css()
        if "layer" in applied and self.use_ui:
            from gi.repository import Gtk4LayerShell

            Gtk4LayerShell.set_layer(
                self.window,
                Gtk4LayerShell.Layer.OVERLAY if self.layer == "overlay"
                else Gtk4LayerShell.Layer.TOP)
        if "show_track" in applied and self.use_ui:
            self._apply_show_track()
        if "dynamic_size" in applied and self.use_ui:
            self._apply_dynamic_size()
        if "margin" in applied or "position" in applied:
            self._apply_position()
        if "click_through" in applied:
            self._apply_input_region()
        if "enabled" in applied:
            self.render()
        if "bus_name" in applied:
            # auto ⇄ 手动切换或手动改名：立即重新探测/锁定歌词源
            self._probe_source()

        self._persist(**applied)
        self._emit_changed(applied)
        return applied

    def _emit_changed(self, applied):
        from gi.repository import GLib

        body = {k: GLib.Variant(VARIANT_SIG[k], v) for k, v in applied.items()}
        try:
            self.bus.emit_signal(
                None, OVERLAY_OBJECT_PATH, OVERLAY_IFACE, "Changed",
                GLib.Variant("(a{sv})", (body,)))
        except GLib.Error:
            pass

    def _launch_settings(self):
        """拉起独立的设置窗口进程。"""
        proj_root = str(Path(__file__).resolve().parent.parent)
        env = dict(os.environ)
        env["PYTHONPATH"] = (
            proj_root + os.pathsep + env["PYTHONPATH"]
            if env.get("PYTHONPATH") else proj_root)
        subprocess.Popen(
            [sys.executable, "-m", "lyrics_overlay.settings_app"],
            cwd=proj_root, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---------------- MPRIS 订阅与歌词源探测 ----------------

    def _subscribe_player(self):
        """按当前生效总线名（self.active_bus）订阅 MPRIS 信号。"""
        # 订阅 Player 属性变化：Metadata（含歌词全文）/ PlaybackStatus
        self._sig_ids.append(self.bus.signal_subscribe(
            self.active_bus, IFACE_PROPS, "PropertiesChanged",
            OBJECT_PATH, IFACE_PLAYER, 0, self._on_player_props, None))
        # 拖动/seek 不一定触发 PropertiesChanged，单独订阅 Seeked 信号
        self._sig_ids.append(self.bus.signal_subscribe(
            self.active_bus, IFACE_PLAYER, "Seeked",
            OBJECT_PATH, None, 0, self._on_seeked, None))

    def _subscribe_watchers(self):
        """一次性订阅：MPRIS 名字上下线（探测触发器）。

        走 DBus 自身的 NameOwnerChanged，不按 bus_name 过滤（auto 模式要
        看见任何 MPRIS 播放器上线）。回调里自行过滤前缀。
        """
        self._sig_ids.append(self.bus.signal_subscribe(
            None, "org.freedesktop.DBus", "NameOwnerChanged",
            "/org/freedesktop/DBus", None, 0,
            self._on_name_owner, None))

    def _probe_has_lyrics(self, bus_name):
        """探测一个 MPRIS 播放器当前是否有歌词（xesam:asText 非空）。"""
        from gi.repository import Gio, GLib

        try:
            result = self.bus.call_sync(
                bus_name, OBJECT_PATH, IFACE_PROPS,
                "Get", GLib.Variant("(ss)", (IFACE_PLAYER, "Metadata")),
                GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 800, None)
            meta = deep_unpack(result.unpack()[0], GLib)
            if not isinstance(meta, dict):
                return False
            return bool(str(meta.get("xesam:asText") or "").strip())
        except Exception:  # noqa: BLE001 - 不在线/不支持就当没有
            return False

    def _list_mpris_names(self):
        """列出会话总线上所有 MPRIS 播放器总线名。"""
        from gi.repository import Gio, GLib

        try:
            result = self.bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "ListNames", None,
                GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE, 2000, None)
            names = result.unpack()[0]
        except GLib.Error:
            return []
        return [n for n in names if n.startswith(MPRIS_NAME_PREFIX)]

    def _probe_source(self):
        """探测带歌词的播放器并切换 active_bus；找不到时置空等待。

        手动模式（bus_name != auto）只锁定该总线名本身，不探测。
        """
        from gi.repository import GLib

        if self.bus_name != BUS_NAME_AUTO:
            chosen = self.bus_name
        else:
            chosen = None
            # 先记住已知的 MPRIS 播放器，逐个问有没有歌词
            for name in sorted(self._list_mpris_names()):
                if self._probe_has_lyrics(name):
                    chosen = name
                    break
        if chosen == self.active_bus:
            return
        self.active_bus = chosen
        self._rebind_player()

    def _schedule_probe(self):
        """探测去抖：播放器上下线风暴时只探一次。"""
        from gi.repository import GLib

        if self._probe_timer is not None:
            return
        self._probe_timer = GLib.timeout_add(PROBE_DEBOUNCE_MS, self._do_probe)

    def _do_probe(self):
        from gi.repository import GLib

        self._probe_timer = None
        self._probe_source()
        return GLib.SOURCE_REMOVE

    def _rebind_player(self):
        """歌词源变更：退订旧订阅，重新拉初始状态。

        active_bus 为 None（auto 模式下暂时没有带歌词的播放器）时只清空
        歌词状态并隐藏，不订阅。
        """
        for sig_id in self._sig_ids:
            try:
                self.bus.signal_unsubscribe(sig_id)
            except Exception:  # noqa: BLE001 - 已失效的订阅直接忽略
                pass
        self._sig_ids = []
        self.lyrics_lines = None
        self.lyrics_plain = ""
        self._raw_as_text = ""
        self.playback = "Stopped"
        self.track_text = ""
        self.trackid = None
        self.position_s = 0.0
        self._emit_changed({"active_bus": self.active_bus or ""})
        if self.active_bus is None:
            self.render()
            return
        self._subscribe_player()
        self.fetch_initial()
        self.render()

    # ---------------- D-Bus 读取 ----------------

    def _get_all(self, iface):
        from gi.repository import Gio, GLib

        result = self.bus.call_sync(
            self.active_bus, OBJECT_PATH, IFACE_PROPS,
            "GetAll", GLib.Variant("(s)", (iface,)),
            GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 3000, None)
        return {k: deep_unpack(v, GLib) for k, v in result.unpack()[0].items()}

    def _get_position(self):
        """读 Player.Position（微秒）；播放器不在时返回 None。"""
        from gi.repository import Gio, GLib

        try:
            result = self.bus.call_sync(
                self.active_bus, OBJECT_PATH, IFACE_PROPS,
                "Get", GLib.Variant("(ss)", (IFACE_PLAYER, "Position")),
                GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 1000, None)
        except GLib.Error:
            return None
        try:
            return max(int(result.unpack()[0]), 0) / 1_000_000.0
        except (TypeError, ValueError, IndexError):
            return None

    def fetch_initial(self):
        if self.active_bus is None:
            return
        try:
            player = self._get_all(IFACE_PLAYER)
        except Exception:  # noqa: BLE001 - 播放器还没起，等 NameOwnerChanged
            return
        self.playback = str(player.get("PlaybackStatus") or "Stopped")
        if "Metadata" in player:
            self._apply_metadata(player["Metadata"])
        position = self._get_position()
        if position is not None:
            self.position_s = position

    # ---------------- D-Bus 信号 ----------------

    def _on_player_props(self, _bus, _sender, _path, _iface, _signal, params, _user):
        from gi.repository import GLib

        _iface_name, changed, _invalidated = params.unpack()
        dirty = False
        if "Metadata" in changed:
            self._apply_metadata(changed["Metadata"])
            dirty = True
        if "PlaybackStatus" in changed:
            self.playback = str(deep_unpack(changed["PlaybackStatus"], GLib))
            dirty = True
        if dirty:
            self.render()

    def _on_seeked(self, _bus, _sender, _path, _iface, _signal, _params, _user):
        # Seeked 信号不带位置，按 MPRIS 规范从 Position 属性读新进度
        position = self._get_position()
        if position is not None:
            self.position_s = position
            self.render()

    def _on_name_owner(self, _bus, _sender, _path, _iface, _signal, params, _user):
        name, old_owner, new_owner = params.unpack()
        # 只关心 MPRIS 播放器（探测触发器）；非 MPRIS 名字直接忽略
        if not name.startswith(MPRIS_NAME_PREFIX):
            return
        if not new_owner:
            if name == self.active_bus:
                # 当前歌词源下线 → 清空并重新探测
                self.lyrics_lines = None
                self.lyrics_plain = ""
                self._raw_as_text = ""
                self.playback = "Stopped"
                self.render()
                self._schedule_probe()
            # 非当前源的播放器下线不影响
        elif not old_owner:
            # 有播放器上线 → 去抖后重探（auto 模式）；手动模式也探一次
            # （如果锁定的源恰好这时才上线，正好接上）
            self._schedule_probe()

    def _apply_metadata(self, variant):
        """从 Metadata 取歌词全文与曲目名；歌词内容变化时重新解析。"""
        from gi.repository import GLib

        meta = deep_unpack(variant, GLib)
        if not isinstance(meta, dict):
            return
        meta = {k: deep_unpack(v, GLib) for k, v in meta.items()}

        title = str(meta.get("xesam:title") or "")
        artists = meta.get("xesam:artist") or []
        if isinstance(artists, str):
            artists = [artists]
        names = [str(a) for a in artists if str(a)]
        if title and names:
            self.track_text = " - ".join([title] + names)
        else:
            self.track_text = title or ", ".join(names)

        as_text = str(meta.get("xesam:asText") or "")
        # 内容未变（如同曲目的进度型更新）→ 保留已有解析结果
        if as_text == self._raw_as_text:
            return
        self._raw_as_text = as_text
        self.position_s = 0.0  # 换歌后从头定位
        parsed = parse_lrc(as_text)
        if parsed:
            self.lyrics_lines = parsed
            self.lyrics_plain = ""
        else:
            self.lyrics_lines = None
            self.lyrics_plain = as_text.strip()

    # ---------------- 当前行计算 ----------------

    def _current_line(self):
        """计算当前应显示的文本；不显示时返回 None。"""
        if self.playback == "Stopped":
            return None
        if self.lyrics_lines:
            idx = current_index(self.lyrics_lines, self.position_s)
            if idx < 0:
                return None
            return self.lyrics_lines[idx][1]
        # 纯文本模式：没有时间轴，整段常驻显示
        return self.lyrics_plain or None

    def _tick(self):
        """心跳：播放中定期读 Position，重定位当前行。"""
        if (self.active_bus and self.playback == "Playing"
                and (self.lyrics_lines or self.lyrics_plain)):
            position = self._get_position()
            if position is not None:
                self.position_s = position
            self.render()
        return True  # GLib.SOURCE_CONTINUE 的布尔等价

    def refresh(self):
        """强制重绘悬浮窗（清去重键，重建文本与尺寸）。"""
        if not self.use_ui:
            return
        self._render_key = None
        self.render()

    def render(self):
        if not self.use_ui:
            self._dump_line()
            return

        primary = self._current_line()
        # 纯音乐占位 → 不显示；开关关闭 → 不显示
        suppressed = primary in INSTRUMENTAL_MARKERS
        visible = (bool(primary) and not suppressed and self.enabled)
        if visible:
            key = (primary, self.track_text if self.show_track else "")
            if self._render_key == key and self.window.get_visible():
                return  # 同一行重复渲染（tick 心跳）→ 跳过，防闪烁
            self._render_key = key
            self.label_orig.set_text(primary)
            if self.show_track:
                self.label_track.set_text(self.track_text)
                self.label_track.set_visible(bool(self.track_text))
            self._update_window_size()
        self.window.set_visible(visible)

    def _update_window_size(self):
        """窗口尺寸策略：动态 = 随每句歌词伸缩；固定 = 只扩大不缩小。"""
        if self.dynamic_size:
            return
        # set_size_request 是「最小尺寸」：自然尺寸小于它时窗口保持不变，
        # 长句出现时才扩大——等效于取到过的最大尺寸，短句不再缩窗抖动
        self._fixed_w = max(self._fixed_w, self.window.get_width())
        self._fixed_h = max(self._fixed_h, self.window.get_height())
        self.window.set_size_request(self._fixed_w, self._fixed_h)

    def _apply_dynamic_size(self):
        """开关切换时应用尺寸策略（设置窗口实时推送）。"""
        if self.window is None:
            return
        if self.dynamic_size:
            self._fixed_w = self._fixed_h = 0
            self.window.set_size_request(-1, -1)   # 释放锁定，回到自然尺寸
        else:
            self._fixed_w = self.window.get_width()
            self._fixed_h = self.window.get_height()
            self.window.set_size_request(self._fixed_w, self._fixed_h)

    def _dump_line(self):
        primary = self._current_line()
        idx = (current_index(self.lyrics_lines, self.position_s)
               if self.lyrics_lines else -1)
        body = primary or "(无当前行)"
        print(f"[{time.strftime('%H:%M:%S')}] #{idx} pos={self.position_s:6.1f}s {body}",
              flush=True)

    # ---------------- UI ----------------

    def _build_ui(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gtk, Gtk4LayerShell

        if not os.environ.get("WAYLAND_DISPLAY"):
            sys.exit("错误：需要 Wayland 会话（本程序基于 wlr-layer-shell），"
                     "未检测到 WAYLAND_DISPLAY")
        if not Gtk.is_initialized():
            Gtk.init()

        provider = Gtk.CssProvider()
        self.css_provider = provider
        self._reload_css()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        window = Gtk.Window(title="Moekoe Lyrics")
        window.set_decorated(False)
        # 悬浮窗尺寸严格跟随内容：GTK 默认 resizable=True 时窗口一旦被
        # 内容撑大就不缩回，「动态调整窗口大小」会失效（实测探针确认）
        window.set_resizable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.add_css_class("pill")

        self.label_track = Gtk.Label(halign=Gtk.Align.CENTER)
        self.label_track.add_css_class("track")
        self.label_orig = Gtk.Label(halign=Gtk.Align.CENTER)
        self.label_orig.set_wrap(True)
        self.label_orig.add_css_class("orig")
        if self.show_track:
            box.append(self.label_track)
        box.append(self.label_orig)
        window.set_child(box)

        # 层/键盘模式：窗口未建好时先设好；锚定与穿透在 _apply_position 里
        Gtk4LayerShell.init_for_window(window)
        Gtk4LayerShell.set_layer(
            window,
            Gtk4LayerShell.Layer.OVERLAY if self.layer == "overlay"
            else Gtk4LayerShell.Layer.TOP)
        Gtk4LayerShell.set_exclusive_zone(window, -1)  # 不给面板留位，纯覆盖
        try:
            Gtk4LayerShell.set_keyboard_mode(window, Gtk4LayerShell.KeyboardMode.NONE)
        except (AttributeError, TypeError):
            try:
                Gtk4LayerShell.set_keyboard_interactivity(window, False)
            except Exception:  # noqa: BLE001 旧版本 API 不同，忽略
                pass

        # 右键菜单：设置 / 退出
        popover = Gtk.Popover()
        popover.set_parent(window)
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        menu.set_margin_top(8)
        menu.set_margin_bottom(8)
        menu.set_margin_start(10)
        menu.set_margin_end(10)
        menu.append(Gtk.Label(label="MPRIS 歌词"))
        settings_button = Gtk.Button(label="设置…")
        settings_button.connect(
            "clicked", lambda *_b: (popover.popdown(), self._launch_settings()))
        menu.append(settings_button)
        quit_button = Gtk.Button(label="退出")
        quit_button.connect("clicked", lambda *_b: self.quit())
        menu.append(quit_button)
        popover.set_child(menu)

        gesture = Gtk.GestureClick.new()
        gesture.set_button(Gdk.BUTTON_SECONDARY)

        def on_press(_gesture, _n_press, x, y):
            rect = Gdk.Rectangle(x=int(x), y=int(y), width=1, height=1)
            popover.set_pointing_to(rect)
            popover.popup()

        gesture.connect("pressed", on_press)
        window.add_controller(gesture)

        # 拖动改位置：鼠标穿透关闭时窗口才收得到事件，拖动即切到自由位置，
        # 松手写入本地配置文件持久化（穿透开启时输入区域为空，收不到拖动）。
        drag = Gtk.GestureDrag.new()

        def on_drag_begin(_gesture, _start_x, _start_y):
            self._drag_origin = self._current_absolute_position()

        def on_drag_update(_gesture, offset_x, offset_y):
            if self._drag_origin is None:
                return
            self.position = CUSTOM_POSITION
            self.pos_x, self.pos_y = self._clamp_position(
                self._drag_origin[0] + offset_x, self._drag_origin[1] + offset_y)
            self._apply_position()

        def on_drag_end(_gesture, _offset_x, _offset_y):
            if self._drag_origin is None:
                return
            self._drag_origin = None
            self._persist(position=CUSTOM_POSITION, x=self.pos_x, y=self.pos_y)
            self._emit_changed({"position": CUSTOM_POSITION,
                                "x": self.pos_x, "y": self.pos_y})

        drag.connect("drag-begin", on_drag_begin)
        drag.connect("drag-update", on_drag_update)
        drag.connect("drag-end", on_drag_end)
        window.add_controller(drag)

        self.window = window
        # 窗口 realize/map 之后才有 GdkSurface，穿透要等那时再设一次
        window.connect("map", lambda *_a: self._apply_input_region())
        self._apply_position()

    def _apply_show_track(self):
        """按开关重建「曲目名在上、歌词在下」的排布。"""
        box = self.window.get_child()
        if self.label_orig.get_parent() is not None:
            box.remove(self.label_orig)
        if self.label_track.get_parent() is not None:
            box.remove(self.label_track)
        if self.show_track:
            box.append(self.label_track)
            self.label_track.set_text(self.track_text)
            self.label_track.set_visible(bool(self.track_text))
        box.append(self.label_orig)

    # ---------------- 样式 / 锚定 / 穿透 ----------------

    @staticmethod
    def _valid_color(value, fallback):
        """校验 #rrggbb 颜色串，非法时回退默认值。"""
        value = str(value or "").strip()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return value.lower()
        return fallback

    @classmethod
    def _hex_rgba(cls, hex_color, alpha):
        """'#rrggbb' → 'rgba(r,g,b,a)' CSS 片段（非法值回退黑）。"""
        m = re.fullmatch(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})",
                         hex_color or "")
        if not m:
            r, g, b = 0, 0, 0
        else:
            r, g, b = (int(x, 16) for x in m.groups())
        return "rgba(%d,%d,%d,%.3f)" % (r, g, b, clamp(alpha, 0.0, 1.0))

    def _build_css(self):
        alpha = clamp(self.opacity, 0.0, 1.0)
        scale = clamp(self.scale, SCALE_MIN, SCALE_MAX)
        font = max(6, int(round(self.font_size * scale)))
        radius = max(4, int(round(16 * scale)))
        pad_v = max(2, int(round(12 * scale)))
        pad_h = max(4, int(round(26 * scale)))
        # 自定义字体：合法简单字体名才写进 CSS（防注入破坏样式）
        font_line = ""
        if self.font_family and re.fullmatch(
                r"[\w\u4e00-\u9fff ,.\-]{1,80}", self.font_family):
            font_line = "window { font-family: %s; }" % self.font_family
        return (
            "window { background: transparent; }"
            "%s"
            ".pill { background-color: %s; border-radius: %dpx;"
            " padding: %dpx %dpx; }"
            ".orig { color: %s; font-weight: bold; font-size: %dpt; }"
            ".track { color: %s; font-size: %dpt; margin-bottom: 5px; }"
        ) % (
            font_line,
            self._hex_rgba(self.bg_color, alpha), radius, pad_v, pad_h,
            self._valid_color(self.text_color, DEFAULT_TEXT_COLOR), font,
            self._hex_rgba(self.text_color, 0.55),
            max(7, int(round(font * 0.48))),
        )

    def _reload_css(self):
        if self.css_provider is None:
            return
        css = self._build_css()
        try:
            self.css_provider.load_from_data(css.encode("utf-8"))
        except TypeError:
            self.css_provider.load_from_data(css)

    def _apply_position(self):
        """按 position 设置锚定与边距，并应用鼠标穿透。

        layer-shell 只锚定一条竖直边时，水平方向按规范自然居中；水平边锚定时
        贴边并按 margin 内缩。position == "custom"（拖动过）时改为左上角锚定，
        用 x/y 作为相对当前输出的像素坐标。
        """
        from gi.repository import Gtk4LayerShell

        win = self.window
        if win is None:
            return

        if self.position == CUSTOM_POSITION:
            top = Gtk4LayerShell.Edge.TOP
            bottom = Gtk4LayerShell.Edge.BOTTOM
            left = Gtk4LayerShell.Edge.LEFT
            right = Gtk4LayerShell.Edge.RIGHT
            Gtk4LayerShell.set_anchor(win, top, True)
            Gtk4LayerShell.set_anchor(win, bottom, False)
            Gtk4LayerShell.set_anchor(win, left, True)
            Gtk4LayerShell.set_anchor(win, right, False)
            Gtk4LayerShell.set_margin(win, top, max(0, int(self.pos_y)))
            Gtk4LayerShell.set_margin(win, bottom, 0)
            Gtk4LayerShell.set_margin(win, left, max(0, int(self.pos_x)))
            Gtk4LayerShell.set_margin(win, right, 0)
            self._apply_input_region()
            return

        position = self.position if self.position in POSITIONS else DEFAULT_POSITION
        vertical, _, horizontal = position.partition("-")
        edge = (Gtk4LayerShell.Edge.TOP if vertical == "top"
                else Gtk4LayerShell.Edge.BOTTOM)
        opposite = (Gtk4LayerShell.Edge.BOTTOM if edge == Gtk4LayerShell.Edge.TOP
                    else Gtk4LayerShell.Edge.TOP)
        left, right = Gtk4LayerShell.Edge.LEFT, Gtk4LayerShell.Edge.RIGHT

        # 竖直：只锚定所选边，另一侧松开
        Gtk4LayerShell.set_anchor(win, edge, True)
        Gtk4LayerShell.set_anchor(win, opposite, False)
        Gtk4LayerShell.set_margin(win, edge, self.margin)
        Gtk4LayerShell.set_margin(win, opposite, 0)
        # 水平：center = 两边都松开（自然居中）；left/right = 贴对应边
        Gtk4LayerShell.set_anchor(win, left, horizontal == "left")
        Gtk4LayerShell.set_anchor(win, right, horizontal == "right")
        Gtk4LayerShell.set_margin(
            win, left, self.margin if horizontal == "left" else 0)
        Gtk4LayerShell.set_margin(
            win, right, self.margin if horizontal == "right" else 0)

        self._apply_input_region()

    def _output_size(self):
        """当前输出（显示器）的宽高，用于把预设位置换算成绝对坐标。"""
        fallback = (1920, 1080)
        win = self.window
        if win is None:
            return fallback
        try:
            display = win.get_display()
            surface = win.get_surface()
            monitor = None
            if surface is not None:
                monitor = display.get_monitor_at_surface(surface)
            if monitor is None:
                monitor = display.get_primary_monitor() or display.get_monitor(0)
            if monitor is None:
                return fallback
            geom = monitor.get_geometry()
            return (max(1, int(geom.width)), max(1, int(geom.height)))
        except Exception:  # noqa: BLE001 - 拿不到就退回常见分辨率
            return fallback

    def _clamp_position(self, x, y):
        """把自由坐标限制在当前输出内，避免拖出屏幕后找不回来。"""
        win = self.window
        mw, mh = self._output_size()
        ww = max(1, win.get_width()) if win is not None else 1
        wh = max(1, win.get_height()) if win is not None else 1
        x = max(0, min(int(round(x)), max(0, mw - ww)))
        y = max(0, min(int(round(y)), max(0, mh - wh)))
        return (x, y)

    def _current_absolute_position(self):
        """拖动开始时窗口左上角的绝对坐标：custom 用存值，预设按锚定换算。"""
        win = self.window
        if win is None:
            return (0, 0)
        if self.position == CUSTOM_POSITION:
            return (int(self.pos_x), int(self.pos_y))
        position = self.position if self.position in POSITIONS else DEFAULT_POSITION
        vertical, _, horizontal = position.partition("-")
        mw, mh = self._output_size()
        ww = max(1, win.get_width())
        wh = max(1, win.get_height())
        margin = int(self.margin)
        if horizontal == "left":
            x = margin
        elif horizontal == "right":
            x = mw - margin - ww
        else:
            x = (mw - ww) // 2
        if vertical == "top":
            y = margin
        else:
            y = mh - margin - wh
        return self._clamp_position(x, y)

    def _apply_input_region(self):
        """鼠标穿透：把窗口输入区域设为空 → 点击直接落到下层窗口。

        走 GdkSurface.set_input_region（gtk4-layer-shell 不一定导出该函数）。
        窗口还没 realize 时先跳过，等 map 信号再设。
        """
        win = self.window
        if win is None:
            return
        surface = win.get_surface()
        if surface is None:
            return
        try:
            import cairo
        except ImportError:  # pragma: no cover - pycairo 一般随 GTK 安装
            return
        try:
            if self.click_through:
                surface.set_input_region(cairo.Region())  # 空区域 → 不接收输入
            else:
                surface.set_input_region(None)  # 恢复默认（整窗接收）
        except (AttributeError, TypeError):
            pass  # 旧版 GTK 没有该 API，忽略

    # ---------------- 生命周期 ----------------

    def quit(self):
        from gi.repository import GLib

        self._stop_tray_process()
        GLib.idle_add(lambda: (self.loop.quit(), False)[1])
