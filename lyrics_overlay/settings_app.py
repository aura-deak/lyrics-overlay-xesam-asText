# -*- coding: utf-8 -*-
"""设置窗口（独立进程，`lyrics-overlay-xesam-asText --settings` 或托盘菜单打开）。

libadwaita PreferencesWindow，行式布局。与运行中的悬浮窗通过会话总线上的
org.xesam.LyricOverlay.Control 通信：每次改动立即 SetProperties 实时生效，
同时写入配置文件持久化；悬浮窗侧的改动（如拖动位置）通过 Changed 信号回
同步到界面。悬浮窗未运行时只写配置文件，下次启动生效。
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

Adw.init()

from lyrics_overlay.autostart import desktop_file_path, is_enabled, enable as autostart_enable, disable as autostart_disable
from lyrics_overlay.config import load_config, save_config
from lyrics_overlay.constants import (
    BUS_NAME_AUTO,
    CUSTOM_POSITION,
    DEFAULT_BG_COLOR,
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
from lyrics_overlay.util import install_sigint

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
    "bus_name": BUS_NAME_AUTO,
    "dynamic_size": DEFAULT_DYNAMIC_SIZE,
    "text_color": DEFAULT_TEXT_COLOR,
    "bg_color": DEFAULT_BG_COLOR,
    "font_family": DEFAULT_FONT_FAMILY,
}

POSITION_KEYS = list(POSITIONS)
POSITION_LABELS = {
    "top-left": "左上",
    "top-center": "中上",
    "top-right": "右上",
    "bottom-left": "左下",
    "bottom-center": "中下",
    "bottom-right": "右下",
}

LAYER_KEYS = ["overlay", "top"]
LAYER_LABELS = {"overlay": "overlay（压住一切窗口）", "top": "top（普通置顶）"}


class SettingsApp:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.connected = False
        self.values = {}
        self.widgets = {}
        self._syncing = False          # 回同步刷新控件时抑制再推送
        self._bus_entry_timer = None   # bus_name 输入去抖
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
            # 与 DEFAULTS 合并：旧版悬浮窗可能还没有新增的配置键
            self.values = {k: remote[0].get(k, d) for k, d in DEFAULTS.items()}
            self.values.update(remote[0])
        else:
            cfg = load_config()
            self.values = {k: cfg.get(k, DEFAULTS[k]) for k in SETTINGS_KEYS}
            self.values["x"] = int(cfg.get("x", 0) or 0)
            self.values["y"] = int(cfg.get("y", 0) or 0)
            # 未运行时不知道探测结果；如果配置是 auto，展示成未连接状态
            self.values.setdefault("active_bus", "")

    def _push(self, updates):
        if not updates:
            return
        body = {k: GLib.Variant(VARIANT_SIG[k], v) for k, v in updates.items()}
        self._call("SetProperties", GLib.Variant("(a{sv})", (body,)))
        # 任何设置变更后都让悬浮窗立即按新配置重绘一次
        self._call("Refresh")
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
            if "active_bus" in changed:
                self._update_source_row()
            if "bus_name" in changed:
                self._update_bus_hint()
                self.widgets["bus_name"].set_sensitive(
                    self.values["bus_name"] != BUS_NAME_AUTO)
                mode = self.widgets["source_mode"]
                want = 0 if self.values["bus_name"] == BUS_NAME_AUTO else 1
                if mode.get_selected() != want:
                    mode.set_selected(want)
        finally:
            self._syncing = False

    # ---------------- UI ----------------

    def _build_ui(self):
        self.window = Adw.PreferencesWindow(
            title="悬浮歌词设置",
            default_width=560,
            default_height=640,
        )

        page = Adw.PreferencesPage()

        # ---- 状态 ----
        status_group = Adw.PreferencesGroup(title="状态")
        self.status_row = Adw.ActionRow(title="悬浮歌词进程")
        self.status_group = status_group
        self._update_status()
        refresh_button = Gtk.Button(label="刷新悬浮窗")
        refresh_button.add_css_class("flat")
        refresh_button.set_valign(Gtk.Align.CENTER)
        refresh_button.set_tooltip_text(
            "让悬浮窗按当前设置立即重绘（字体/颜色/尺寸异常时点它）")
        refresh_button.connect("clicked", self._on_refresh_clicked)
        self.status_row.add_suffix(refresh_button)
        status_group.add(self.status_row)
        page.add(status_group)

        # ---- 常规 ----
        general_group = Adw.PreferencesGroup(title="常规")

        sw = Adw.SwitchRow(
            title="开机自启动",
            subtitle="登录图形会话时自动启动悬浮歌词（XDG autostart）")
        sw.set_active(is_enabled())
        sw.connect("notify::active", self._on_autostart_toggle)
        self.widgets["autostart"] = sw
        general_group.add(sw)

        page.add(general_group)

        # ---- 显示 ----
        display_group = Adw.PreferencesGroup(
            title="显示", description="歌词悬浮窗的内容与交互")

        sw = Adw.SwitchRow(title="显示悬浮歌词")
        sw.set_active(bool(self.values["enabled"]))
        sw.connect("notify::active",
                   lambda r, *_p: self._on_change("enabled", r.get_active()))
        self.widgets["enabled"] = sw
        display_group.add(sw)

        sw = Adw.SwitchRow(title="歌词上方显示曲目名")
        sw.set_active(bool(self.values["show_track"]))
        sw.connect("notify::active",
                   lambda r, *_p: self._on_change("show_track", r.get_active()))
        self.widgets["show_track"] = sw
        display_group.add(sw)

        sw = Adw.SwitchRow(
            title="鼠标穿透",
            subtitle="开启后点击直接落到下层窗口；关闭才能拖动悬浮歌词")
        sw.set_active(bool(self.values["click_through"]))
        sw.connect("notify::active",
                   lambda r, *_p: self._on_change("click_through", r.get_active()))
        self.widgets["click_through"] = sw
        display_group.add(sw)

        sw = Adw.SwitchRow(
            title="动态调整窗口大小",
            subtitle="每句歌词变化时窗口跟随伸缩；关闭则保持尺寸稳定"
                     "（长句出现时才扩大，短句不再缩小抖动）")
        sw.set_active(bool(self.values["dynamic_size"]))
        sw.connect("notify::active",
                   lambda r, *_p: self._on_change("dynamic_size", r.get_active()))
        self.widgets["dynamic_size"] = sw
        display_group.add(sw)

        page.add(display_group)

        # ---- 外观 ----
        look_group = Adw.PreferencesGroup(title="外观")

        sc = Gtk.Scale(adjustment=Gtk.Adjustment(
            value=float(self.values["opacity"]), lower=0.0, upper=1.0,
            step_increment=0.01, page_increment=0.1), digits=2)
        sc.set_size_request(220, -1)
        sc.set_hexpand(True)
        sc.connect("value-changed",
                   lambda s: self._on_change("opacity", round(s.get_value(), 2)))
        row = Adw.ActionRow(title="背景不透明度")
        row.add_suffix(sc)
        self.widgets["opacity"] = sc
        look_group.add(row)

        sc = Gtk.Scale(adjustment=Gtk.Adjustment(
            value=float(self.values["scale"]), lower=SCALE_MIN, upper=SCALE_MAX,
            step_increment=0.05, page_increment=0.25), digits=2)
        sc.set_size_request(220, -1)
        sc.set_hexpand(True)
        sc.connect("value-changed",
                   lambda s: self._on_change("scale", round(s.get_value(), 2)))
        row = Adw.ActionRow(title="整体缩放")
        row.add_suffix(sc)
        self.widgets["scale"] = sc
        look_group.add(row)

        spin = Adw.SpinRow(
            title="基础字号（pt）",
            adjustment=Gtk.Adjustment(value=int(self.values["font_size"]),
                                      lower=FONT_SIZE_MIN, upper=FONT_SIZE_MAX,
                                      step_increment=1, page_increment=4),
            digits=0)
        spin.connect("changed",
                     lambda r: self._on_change("font_size", int(r.get_value())))
        self.widgets["font_size"] = spin
        look_group.add(spin)

        # ---- 字体 ----
        font_dialog = Gtk.FontDialog()
        fb = Gtk.FontDialogButton(dialog=font_dialog)
        # 只选字体家族（不带粗细/斜体），字号统一用上面的字号设置
        fb.set_level(Gtk.FontLevel.FAMILY)
        if self.values["font_family"]:
            fb.set_font_desc(Pango.FontDescription.from_string(
                self.values["font_family"]))
        fb.set_valign(Gtk.Align.CENTER)
        fb.connect("notify::font-desc", self._on_font_selected)
        row = Adw.ActionRow(title="字体",
                            subtitle="留空 = 系统默认字体")
        row.add_suffix(fb)
        self.widgets["font_family"] = fb
        look_group.add(row)

        # ---- 颜色 ----
        for key, title, subtitle in (
            ("text_color", "歌词文字颜色", "曲目名会以 55% 不透明度显示同一颜色"),
            ("bg_color", "底部遮罩颜色",
             "悬浮条背景色；实际不透明度 = 所选颜色 × 背景不透明度滑杆"),
        ):
            dlg = Gtk.ColorDialog(title=title)
            cb = Gtk.ColorDialogButton(dialog=dlg)
            rgba = Gdk.RGBA()
            rgba.parse(str(self.values[key]))
            cb.set_rgba(rgba)
            cb.set_valign(Gtk.Align.CENTER)
            cb.connect("notify::rgba", self._on_color_changed, key)
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            row.add_suffix(cb)
            self.widgets[key] = cb
            look_group.add(row)

        page.add(look_group)

        # ---- 位置 ----
        pos_group = Adw.PreferencesGroup(title="位置")

        combo = Adw.ComboRow(title="预设位置")
        combo.set_model(Gtk.StringList.new(
            [POSITION_LABELS[k] for k in POSITION_KEYS]))
        if self.values["position"] in POSITIONS:
            combo.set_selected(POSITION_KEYS.index(self.values["position"]))
        combo.connect("notify::selected",
                      self._on_position_selected)
        self.widgets["position"] = combo
        pos_group.add(combo)

        self.custom_row = Adw.ActionRow(title="自定义位置")
        self._update_custom_note()
        pos_group.add(self.custom_row)

        spin = Adw.SpinRow(
            title="距屏幕边缘（px）",
            subtitle="预设位置时离屏幕边缘的内缩距离",
            adjustment=Gtk.Adjustment(value=int(self.values["margin"]),
                                      lower=0, upper=MARGIN_MAX,
                                      step_increment=1, page_increment=16),
            digits=0)
        spin.connect("changed",
                     lambda r: self._on_change("margin", int(r.get_value())))
        self.widgets["margin"] = spin
        pos_group.add(spin)

        page.add(pos_group)

        # ---- 高级 ----
        adv_group = Adw.PreferencesGroup(title="歌词源")

        combo = Adw.ComboRow(title="层级")
        combo.set_model(Gtk.StringList.new(
            [LAYER_LABELS[k] for k in LAYER_KEYS]))
        combo.set_selected(LAYER_KEYS.index(self.values["layer"]))
        combo.connect("notify::selected", self._on_layer_selected)
        self.widgets["layer"] = combo
        adv_group.add(combo)

        # 当前生效的歌词源（只读，来自 active_bus）
        self.source_row = Adw.ActionRow(title="当前歌词源")
        self._update_source_row()
        adv_group.add(self.source_row)

        combo = Adw.ComboRow(title="选择方式")
        combo.set_model(Gtk.StringList.new(
            ["自动探测（推荐）", "手动指定总线名"]))
        combo.set_selected(0 if self.values["bus_name"] == BUS_NAME_AUTO else 1)
        combo.connect("notify::selected", self._on_source_mode_selected)
        self.widgets["source_mode"] = combo
        adv_group.add(combo)

        entry = Adw.EntryRow(title="MPRIS 播放器总线名")
        entry.set_text(str(self.values["bus_name"]))
        entry.connect("changed", self._on_bus_name_changed)
        entry.set_sensitive(self.values["bus_name"] != BUS_NAME_AUTO)
        self.widgets["bus_name"] = entry
        adv_group.add(entry)

        self.bus_hint = Adw.ActionRow()
        self._update_bus_hint()
        adv_group.add(self.bus_hint)

        page.add(adv_group)

        # ---- 操作 ----
        action_group = Adw.PreferencesGroup()
        reset_row = Adw.ActionRow(title="恢复全部设置为默认值")
        reset_button = Gtk.Button(label="恢复默认")
        reset_button.add_css_class("flat")
        reset_button.set_valign(Gtk.Align.CENTER)
        reset_button.connect("clicked", self._on_reset)
        reset_row.add_suffix(reset_button)
        action_group.add(reset_row)
        page.add(action_group)

        self.window.add(page)

    # ---------------- 控件值 ↔ 配置 ----------------

    def _set_widget(self, key, value):
        widget = self.widgets.get(key)
        if widget is None:
            return
        if isinstance(widget, Adw.SwitchRow):
            widget.set_active(bool(value))
        elif isinstance(widget, Gtk.Scale):
            widget.set_value(float(value))
        elif isinstance(widget, Adw.SpinRow):
            widget.set_value(float(value) if key != "font_size" else int(value))
        elif isinstance(widget, Adw.ComboRow):
            if key == "position" and value in POSITION_KEYS:
                widget.set_selected(POSITION_KEYS.index(value))
            elif key == "layer" and value in LAYER_KEYS:
                widget.set_selected(LAYER_KEYS.index(value))
            elif key == "source_mode":
                widget.set_selected(0 if value == BUS_NAME_AUTO else 1)
        elif isinstance(widget, Adw.EntryRow):
            widget.set_text(str(value))
        elif isinstance(widget, Gtk.ColorDialogButton):
            rgba = Gdk.RGBA()
            if rgba.parse(str(value)):
                widget.set_rgba(rgba)
        elif isinstance(widget, Gtk.FontDialogButton):
            if value:
                widget.set_font_desc(Pango.FontDescription.from_string(
                    str(value)))

    @staticmethod
    def _rgba_hex(rgba):
        """Gdk.RGBA → '#rrggbb'。"""
        return "#%02x%02x%02x" % (
            int(round(rgba.red * 255)),
            int(round(rgba.green * 255)),
            int(round(rgba.blue * 255)))

    def _on_refresh_clicked(self, _button):
        if self.connected:
            self._call("Refresh")
            self._show_toast("已让悬浮窗按当前设置重绘")
        else:
            self._show_toast("悬浮歌词未运行，刷新无效")

    def _on_color_changed(self, button, _param, key):
        self._on_change(key, self._rgba_hex(button.get_rgba()))

    def _on_font_selected(self, button, _param):
        desc = button.get_font_desc()
        family = desc.get_family() if desc is not None else ""
        self._on_change("font_family", family or "")

    def _on_change(self, key, value):
        if self._syncing or value is None:
            return
        if key == "bus_name" and value == self.values.get("bus_name"):
            return
        self.values[key] = value
        self._push({key: value})
        if key == "position":
            self._update_custom_note()

    def _on_position_selected(self, row, *_p):
        self._on_change("position", POSITION_KEYS[row.get_selected()])

    def _on_layer_selected(self, row, *_p):
        self._on_change("layer", LAYER_KEYS[row.get_selected()])

    def _on_autostart_toggle(self, row, *_p):
        ok = autostart_enable() if row.get_active() else autostart_disable()
        if not ok:
            # 写/删失败：回弹开关并提示
            self._syncing = True
            row.set_active(not row.get_active())
            self._syncing = False
            self._show_toast("自启动设置写入失败（%s）" % desktop_file_path())
        elif row.get_active():
            self._show_toast("已开启自启动：" + str(desktop_file_path()))
        else:
            self._show_toast("已关闭自启动")

    def _show_toast(self, message):
        toast = Adw.Toast(title=message, timeout=4)
        self.window.add_toast(toast)

    def _on_source_mode_selected(self, row, *_p):
        if row.get_selected() == 0:
            self._on_change("bus_name", BUS_NAME_AUTO)
            self.widgets["bus_name"].set_sensitive(False)
        else:
            # 切手动：预填当前探测到的源，避免空值
            current = (self.values.get("active_bus")
                       or "org.mpris.MediaPlayer2.MoeKoeMusic")
            self.widgets["bus_name"].set_sensitive(True)
            if self.widgets["bus_name"].get_text() != current:
                self.widgets["bus_name"].set_text(current)
            else:
                self._on_change("bus_name", current)

    def _on_bus_name_changed(self, entry):
        if self._syncing or self.values.get("bus_name") == BUS_NAME_AUTO:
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

    def _update_source_row(self):
        active = self.values.get("active_bus") or ""
        if active:
            self.source_row.set_title("当前歌词源：%s" % active)
            self.source_row.set_subtitle("自动探测 = 第一个歌词非空的 MPRIS 播放器；"
                                         "其下线后自动切换")
        else:
            self.source_row.set_title("当前歌词源：未找到")
            self.source_row.set_subtitle("还没有检测到带歌词的 MPRIS 播放器，"
                                         "等待中")

    def _update_bus_hint(self):
        if self.values.get("bus_name") == BUS_NAME_AUTO:
            self.bus_hint.set_title("自动探测：所有 MPRIS 播放器里第一个"
                                    "带歌词的")
        else:
            self.bus_hint.set_title("手动锁定：%s" % self.values.get("bus_name"))

    def _update_custom_note(self):
        if self.values.get("position") == CUSTOM_POSITION:
            self.custom_row.set_title("自定义位置 (x=%d, y=%d)"
                                      % (int(self.values.get("x", 0) or 0),
                                         int(self.values.get("y", 0) or 0)))
            self.custom_row.set_subtitle(
                "关闭鼠标穿透后拖动悬浮歌词即可调整；选预设位置可切回自动排版")
            self.custom_row.set_visible(True)
        else:
            self.custom_row.set_visible(False)

    def _update_status(self):
        if self.connected:
            self.status_row.set_title("已连接运行中的悬浮歌词")
            self.status_row.set_subtitle("改动实时生效，并已写入配置文件持久化")
        else:
            self.status_row.set_title("未检测到运行中的悬浮歌词")
            self.status_row.set_subtitle("改动已保存到配置文件，下次启动生效")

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
