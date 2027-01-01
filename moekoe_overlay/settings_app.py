# -*- coding: utf-8 -*-
"""设置窗口（独立进程，`moekoe-lyric-overlay --settings` 或托盘菜单打开）。

与运行中的悬浮窗通过会话总线上的 org.moekoe.LyricOverlay.Control 通信：
每次改动立即 SetProperties 实时生效，同时写入配置文件持久化；悬浮窗侧的
改动（如拖动位置）通过 Changed 信号回同步到界面。
悬浮窗未运行时只写配置文件，下次启动生效。
"""

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, Gtk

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
    MARGIN_MAX,
    OVERLAY_BUS_NAME,
    OVERLAY_IFACE,
    OVERLAY_OBJECT_PATH,
    POSITIONS,
    SCALE_MAX,
    SCALE_MIN,
    SETTINGS_KEYS,
    VARIANT_SIG,
)
from moekoe_overlay.util import install_sigint

DEFAULTS = {
    "enabled": True,
    "show_track": False,
    "click_through": DEFAULT_CLICK_THROUGH,
    "opacity": DEFAULT_OPACITY,
    "scale": DEFAULT_SCALE,
    "font_size": DEFAULT_FONT_SIZE,
    "margin": DEFAULT_MARGIN,
    "position": DEFAULT_POSITION,
    "layer": DEFAULT_LAYER,
    "bus_name": DEFAULT_BUS_NAME,
}

POSITION_LABELS = (
    ("top-left", "左上"),
    ("top-center", "中上"),
    ("top-right", "右上"),
    ("bottom-left", "左下"),
    ("bottom-center", "中下"),
    ("bottom-right", "右下"),
)

LAYER_LABELS = (
    ("overlay", "overlay（压住一切窗口）"),
    ("top", "top（普通置顶）"),
)


class SettingsApp:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.connected = False
        self.values = {}
        self.widgets = {}
        self._syncing = False          # 回同步刷新控件时抑制再推送
        self._bus_entry_timer = None   # bus_name 输入去抖
        self._grid_row = 0
        self._load_values()
        self._build_ui()
        self._subscribe_changed()

    # ---------------- 远端取值 / 推送 ----------------

    def _call(self, method, params=None, reply_type=None):
        try:
            result = self.bus.call_sync(
                OVERLAY_BUS_NAME, OVERLAY_OBJECT_PATH, OVERLAY_IFACE,
                method, params,
                GLib.VariantType(reply_type) if reply_type else None,
                Gio.DBusCallFlags.NONE, 1500, None)
            return result.unpack() if reply_type else None
        except GLib.Error:
            return None

    def _load_values(self):
        # 运行中的悬浮窗优先（它带着命令行覆盖和最新拖动坐标）
        remote = self._call("GetProperties", reply_type="(a{sv})")
        if remote is not None:
            self.connected = True
            self.values = dict(remote[0])
        else:
            cfg = load_config()
            self.values = {k: cfg.get(k, DEFAULTS[k]) for k in SETTINGS_KEYS}
            self.values["x"] = int(cfg.get("x", 0) or 0)
            self.values["y"] = int(cfg.get("y", 0) or 0)

    def _push(self, updates):
        if not updates:
            return
        body = {k: GLib.Variant(VARIANT_SIG[k], v) for k, v in updates.items()}
        self._call("SetProperties", GLib.Variant("(a{sv})", (body,)))
        cfg = load_config()
        cfg.update(updates)
        save_config(cfg)

    def _subscribe_changed(self):
        self.bus.signal_subscribe(
            OVERLAY_BUS_NAME, OVERLAY_IFACE, "Changed",
            OVERLAY_OBJECT_PATH, None, Gio.DBusSignalFlags.NONE,
            self._on_overlay_changed, None)

    def _on_overlay_changed(self, _bus, _sender, _path, _iface, _signal,
                            params, _user):
        changed = params.unpack()[0]
        self._syncing = True
        try:
            for key, value in changed.items():
                self.values[key] = value
                self._set_widget(key, value)
            if "position" in changed:
                self._update_custom_note()
        finally:
            self._syncing = False

    # ---------------- UI ----------------

    def _build_ui(self):
        self.window = Gtk.Window(
            title="悬浮歌词设置",
            default_width=460,
            resizable=False,
        )
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_top(16)
        page.set_margin_bottom(16)
        page.set_margin_start(18)
        page.set_margin_end(18)
        self.window.set_child(page)

        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("dim-label")
        self._update_status()
        page.append(self.status)

        grid = Gtk.Grid(row_spacing=10, column_spacing=12)
        page.append(grid)

        def add_row(title, widget, hint=None):
            label = Gtk.Label(label=title, xalign=0, hexpand=True)
            grid.attach(label, 0, self._grid_row, 1, 1)
            grid.attach(widget, 1, self._grid_row, 1, 1)
            self._grid_row += 1
            if hint:
                hint_label = Gtk.Label(label=hint, xalign=0, hexpand=True)
                hint_label.add_css_class("dim-label")
                hint_label.set_wrap(True)
                grid.attach(hint_label, 0, self._grid_row, 2, 1)
                self._grid_row += 1

        # 显示开关
        sw = Gtk.Switch(active=bool(self.values["enabled"]))
        sw.connect("state-set",
                   lambda _s, state: self._on_change("enabled", state))
        self.widgets["enabled"] = sw
        add_row("显示悬浮歌词", sw)

        # 曲目名
        sw = Gtk.Switch(active=bool(self.values["show_track"]))
        sw.connect("state-set",
                   lambda _s, state: self._on_change("show_track", state))
        self.widgets["show_track"] = sw
        add_row("歌词上方显示曲目名", sw)

        # 鼠标穿透
        sw = Gtk.Switch(active=bool(self.values["click_through"]))
        sw.connect("state-set",
                   lambda _s, state: self._on_change("click_through", state))
        self.widgets["click_through"] = sw
        add_row("鼠标穿透", sw,
                "开启后点击直接落到下层窗口；关闭才能拖动悬浮歌词")

        # 透明度
        adj = Gtk.Adjustment(value=float(self.values["opacity"]),
                             lower=0.0, upper=1.0, step_increment=0.01)
        sc = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL,
                       adjustment=adj, digits=2, hexpand=True)
        sc.set_size_request(180, -1)
        sc.connect("value-changed",
                   lambda s: self._on_change("opacity", round(s.get_value(), 2)))
        self.widgets["opacity"] = sc
        add_row("背景不透明度", sc)

        # 字号缩放
        adj = Gtk.Adjustment(value=float(self.values["scale"]),
                             lower=SCALE_MIN, upper=SCALE_MAX,
                             step_increment=0.05)
        sc = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL,
                       adjustment=adj, digits=2, hexpand=True)
        sc.set_size_request(180, -1)
        sc.connect("value-changed",
                   lambda s: self._on_change("scale", round(s.get_value(), 2)))
        self.widgets["scale"] = sc
        add_row("整体缩放", sc)

        # 基础字号
        adj = Gtk.Adjustment(value=int(self.values["font_size"]),
                             lower=FONT_SIZE_MIN, upper=FONT_SIZE_MAX,
                             step_increment=1)
        spin = Gtk.SpinButton(adjustment=adj, digits=0)
        spin.connect("value-changed",
                     lambda s: self._on_change("font_size", int(s.get_value())))
        self.widgets["font_size"] = spin
        add_row("基础字号（pt）", spin)

        # 边距
        adj = Gtk.Adjustment(value=int(self.values["margin"]),
                             lower=0, upper=MARGIN_MAX, step_increment=1)
        spin = Gtk.SpinButton(adjustment=adj, digits=0)
        spin.connect("value-changed",
                     lambda s: self._on_change("margin", int(s.get_value())))
        self.widgets["margin"] = spin
        add_row("距屏幕边缘（px）", spin)

        # 位置
        combo = Gtk.ComboBoxText()
        for key, label in POSITION_LABELS:
            combo.append(key, label)
        if self.values["position"] in POSITIONS:
            combo.set_active_id(self.values["position"])
        combo.connect("changed",
                      lambda c: self._on_change("position", c.get_active_id()))
        self.widgets["position"] = combo
        add_row("位置", combo)

        # 拖动自定义位置的提示（x/y 来自 GetProperties）
        self.custom_note = Gtk.Label(xalign=0)
        self.custom_note.add_css_class("dim-label")
        self.custom_note.set_wrap(True)
        grid.attach(self.custom_note, 0, self._grid_row, 2, 1)
        self._grid_row += 1
        self._update_custom_note()

        # 层级
        combo = Gtk.ComboBoxText()
        for key, label in LAYER_LABELS:
            combo.append(key, label)
        combo.set_active_id(self.values["layer"])
        combo.connect("changed",
                      lambda c: self._on_change("layer", c.get_active_id()))
        self.widgets["layer"] = combo
        add_row("层级", combo)

        # 播放器总线名
        entry = Gtk.Entry(hexpand=True)
        entry.set_text(str(self.values["bus_name"]))
        entry.set_size_request(240, -1)
        entry.connect("changed", self._on_bus_name_changed)
        self.widgets["bus_name"] = entry
        add_row("MPRIS 播放器总线名", entry,
                "改动自动生效；接其他播放器时改这里（如 org.mpris.MediaPlayer2.spotify）")

        # 底部按钮
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        reset_button = Gtk.Button(label="恢复默认")
        reset_button.connect("clicked", self._on_reset)
        buttons.append(reset_button)
        close_button = Gtk.Button(label="关闭")
        close_button.add_css_class("suggested-action")
        buttons.append(close_button)
        page.append(buttons)
        self._close_button = close_button

    # ---------------- 控件值 ↔ 配置 ----------------

    def _set_widget(self, key, value):
        widget = self.widgets.get(key)
        if widget is None:
            return
        if isinstance(widget, Gtk.Switch):
            widget.set_active(bool(value))
        elif isinstance(widget, Gtk.Scale):
            widget.set_value(float(value))
        elif isinstance(widget, Gtk.SpinButton):
            widget.set_value(int(value))
        elif isinstance(widget, Gtk.ComboBoxText):
            if value in POSITIONS:
                widget.set_active_id(value)
        elif isinstance(widget, Gtk.Entry):
            widget.set_text(str(value))

    def _on_change(self, key, value):
        if self._syncing or value is None:
            return
        if key == "bus_name" and value == self.values.get("bus_name"):
            return
        self.values[key] = value
        self._push({key: value})
        if key == "position":
            self._update_custom_note()

    def _on_bus_name_changed(self, entry):
        if self._syncing:
            return
        if self._bus_entry_timer is not None:
            GLib.source_remove(self._bus_entry_timer)
        self._bus_entry_timer = GLib.timeout_add(600, self._push_bus_name)

    def _push_bus_name(self):
        self._bus_entry_timer = None
        name = self.widgets["bus_name"].get_text().strip()
        if name and name != self.values.get("bus_name"):
            self._on_change("bus_name", name)
        return GLib.SOURCE_REMOVE

    def _update_custom_note(self):
        if self.values.get("position") == CUSTOM_POSITION:
            self.custom_note.set_text(
                "当前为拖动自定义位置 (x=%d, y=%d)；选预设位置可切回自动排版"
                % (int(self.values.get("x", 0) or 0),
                   int(self.values.get("y", 0) or 0)))
            self.custom_note.set_visible(True)
        else:
            self.custom_note.set_visible(False)

    def _update_status(self):
        if self.connected:
            self.status.set_text("已连接运行中的悬浮歌词，改动实时生效")
        else:
            self.status.set_text(
                "未检测到运行中的悬浮歌词，改动已保存，下次启动生效")

    def _on_reset(self, _button):
        self._syncing = True
        try:
            for key in SETTINGS_KEYS:
                self.values[key] = DEFAULTS[key]
                self._set_widget(key, DEFAULTS[key])
        finally:
            self._syncing = False
        self._push(dict(DEFAULTS))
        self._update_custom_note()

    def run(self):
        loop = GLib.MainLoop()
        self.window.connect(
            "close-request", lambda *_a: (loop.quit(), False)[1])
        self._close_button.connect(
            "clicked", lambda *_a: self.window.close())
        install_sigint(loop)
        self.window.present()
        loop.run()


def run():
    """入口：建窗口 + 主循环，阻塞直到窗口关闭。"""
    app = SettingsApp()
    app.run()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(run())
