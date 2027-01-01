# -*- coding: utf-8 -*-
"""悬浮窗本体：MPRIS 监听 + layer-shell 窗口 + D-Bus 控制接口 + 托盘。

设置窗口（settings_app，独立进程）通过会话总线上 OVERLAY_IFACE 的
SetProperties/GetProperties 实时读写这里的运行状态；每次改动写回本地
配置文件（拖动悬浮窗也一样），并用 Changed 信号通知设置窗口回同步。
"""

import os
import subprocess
import sys
import time
from pathlib import Path

from moekoe_overlay.config import load_config, save_config
from moekoe_overlay.constants import (
    CUSTOM_POSITION,
    DEFAULT_BUS_NAME,
    DEFAULT_CLICK_THROUGH,
    DEFAULT_FONT_SIZE,
    DEFAULT_LAYER,
    DEFAULT_MARGIN,
    DEFAULT_OPACITY,
    DEFAULT_POSITION,
    DEFAULT_SCALE,
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    IFACE_PLAYER,
    IFACE_PROPS,
    INSTRUMENTAL_MARKERS,
    MARGIN_MAX,
    OBJECT_PATH,
    OVERLAY_BUS_NAME,
    OVERLAY_IFACE,
    OVERLAY_OBJECT_PATH,
    POSITIONS,
    SCALE_MAX,
    SCALE_MIN,
    SETTINGS_KEYS,
    TICK_MS,
    VARIANT_SIG,
)
from moekoe_overlay.lrc import current_index, parse_lrc
from moekoe_overlay.tray import start_tray
from moekoe_overlay.util import clamp, deep_unpack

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
        self.bus_name = str(cfg.get("bus_name") or DEFAULT_BUS_NAME)
        # 命令行参数覆盖同名配置
        if args.bus_name:
            self.bus_name = args.bus_name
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
        self.pos_x = int(cfg.get("x", 0) or 0)
        self.pos_y = int(cfg.get("y", 0) or 0)
        self._drag_origin = None     # 拖动开始时窗口的绝对左上角
        self._render_key = None      # 上次实际渲染的内容（去重，防 tick 闪烁）
        self._sig_ids = []           # MPRIS 订阅 id（换 bus_name 时退订重订）
        self.css_provider = None
        self.window = None
        self.tray = None
        self.tray_name = None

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
            self.tray, self.tray_name = start_tray(self.quit, self._launch_settings)

        self._subscribe_player()

        self.fetch_initial()
        self.render()

        # 心跳：定期读 Position 推进当前行（MPRIS Position 是属性不是信号，
        # 播放中的进度只能靠轮询；行未变化时 render 内部去重，不产生重绘）
        GLib.timeout_add(TICK_MS, self._tick)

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
            if key in ("enabled", "show_track", "click_through"):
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
            else:
                continue
            applied[key] = value

        if not applied:
            return applied

        for key, value in applied.items():
            setattr(self, key, value)

        if any(k in applied for k in ("opacity", "scale", "font_size")):
            self._reload_css()
        if "layer" in applied and self.use_ui:
            from gi.repository import Gtk4LayerShell

            Gtk4LayerShell.set_layer(
                self.window,
                Gtk4LayerShell.Layer.OVERLAY if self.layer == "overlay"
                else Gtk4LayerShell.Layer.TOP)
        if "show_track" in applied and self.use_ui:
            self._apply_show_track()
        if "margin" in applied or "position" in applied:
            self._apply_position()
        if "click_through" in applied:
            self._apply_input_region()
        if "enabled" in applied:
            self.render()
        if "bus_name" in applied:
            self._rebind_player()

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
            [sys.executable, "-m", "moekoe_overlay.settings_app"],
            cwd=proj_root, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---------------- MPRIS 订阅 ----------------

    def _subscribe_player(self):
        # 订阅 Player 属性变化：Metadata（含歌词全文）/ PlaybackStatus
        self._sig_ids.append(self.bus.signal_subscribe(
            self.bus_name, IFACE_PROPS, "PropertiesChanged",
            OBJECT_PATH, IFACE_PLAYER, 0, self._on_player_props, None))
        # 拖动/seek 不一定触发 PropertiesChanged，单独订阅 Seeked 信号
        self._sig_ids.append(self.bus.signal_subscribe(
            self.bus_name, IFACE_PLAYER, "Seeked",
            OBJECT_PATH, None, 0, self._on_seeked, None))
        self._sig_ids.append(self.bus.signal_subscribe(
            None, "org.freedesktop.DBus", "NameOwnerChanged",
            "/org/freedesktop/DBus", self.bus_name, 0,
            self._on_name_owner, None))

    def _rebind_player(self):
        """播放器总线名变更：退订旧订阅，重新拉初始状态。"""
        for sig_id in self._sig_ids:
            try:
                self.bus.signal_unsubscribe(sig_id)
            except Exception:  # noqa: BLE001 - 已失效的订阅直接忽略
                pass
        self._sig_ids = []
        self._subscribe_player()
        self.fetch_initial()
        self.render()

    # ---------------- D-Bus 读取 ----------------

    def _get_all(self, iface):
        from gi.repository import Gio, GLib

        result = self.bus.call_sync(
            self.bus_name, OBJECT_PATH, IFACE_PROPS,
            "GetAll", GLib.Variant("(s)", (iface,)),
            GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 3000, None)
        return {k: deep_unpack(v, GLib) for k, v in result.unpack()[0].items()}

    def _get_position(self):
        """读 Player.Position（微秒）；播放器不在时返回 None。"""
        from gi.repository import Gio, GLib

        try:
            result = self.bus.call_sync(
                self.bus_name, OBJECT_PATH, IFACE_PROPS,
                "Get", GLib.Variant("(ss)", (IFACE_PLAYER, "Position")),
                GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 1000, None)
        except GLib.Error:
            return None
        try:
            return max(int(result.unpack()[0]), 0) / 1_000_000.0
        except (TypeError, ValueError, IndexError):
            return None

    def fetch_initial(self):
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
        _name, _old_owner, new_owner = params.unpack()
        if not new_owner:
            self.lyrics_lines = None
            self.lyrics_plain = ""
            self._raw_as_text = ""
            self.playback = "Stopped"
            self.render()
        elif not _old_owner:
            self.fetch_initial()
            self.render()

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
        if self.playback == "Playing" and (self.lyrics_lines or self.lyrics_plain):
            position = self._get_position()
            if position is not None:
                self.position_s = position
            self.render()
        return True  # GLib.SOURCE_CONTINUE 的布尔等价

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
        self.window.set_visible(visible)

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

    def _build_css(self):
        alpha = clamp(self.opacity, 0.0, 1.0)
        scale = clamp(self.scale, SCALE_MIN, SCALE_MAX)
        font = max(6, int(round(self.font_size * scale)))
        radius = max(4, int(round(16 * scale)))
        pad_v = max(2, int(round(12 * scale)))
        pad_h = max(4, int(round(26 * scale)))
        return (
            "window { background: transparent; }"
            ".pill { background-color: rgba(10,10,14,%.3f); border-radius: %dpx;"
            " padding: %dpx %dpx; }"
            ".orig { color: #ffffff; font-weight: bold; font-size: %dpt; }"
            ".track { color: rgba(255,255,255,0.55); font-size: %dpt; margin-bottom: 5px; }"
        ) % (
            alpha, radius, pad_v, pad_h,
            font,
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

        GLib.idle_add(lambda: (self.loop.quit(), False)[1])
