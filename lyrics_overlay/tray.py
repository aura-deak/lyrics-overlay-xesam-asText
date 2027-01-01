# -*- coding: utf-8 -*-
"""StatusNotifierItem 托盘图标（dbus-python；缺依赖时静默退化为无托盘）。

左键单击打开设置窗口，右键菜单提供「设置…」与「退出」。
"""

import base64
import os
import time

from lyrics_overlay.constants import (
    APP_ID,
    SNI_IFACE,
    SNI_MENU_IFACE,
    SNI_OBJECT_PATH,
    SNI_WATCHER_NAME,
    SNI_WATCHER_PATH,
)

try:
    import dbus
    import dbus.service
    _HAVE_DBUS_PYTHON = True
except ImportError:  # pragma: no cover - 环境相关
    dbus = None
    _HAVE_DBUS_PYTHON = False

# 吉祥物托盘图标（scripts/make-icons.py 从 icons/icon-source.png 生成）。
# 缺该模块时回退主题图标名 media-playback-pause。
try:
    from tray_icons import TRAY_ICONS
except ImportError:  # pragma: no cover - 未生成内嵌图标
    TRAY_ICONS = {}

# 右键菜单项 id：1=退出，2=设置
MENU_QUIT_ID = 1
MENU_SETTINGS_ID = 2

# 根节点 id（dbusmenu 规范根为 id=0 的特殊节点）
MENU_ROOT_ID = 0


def _menu_item(item_id, label):
    return (
        dbus.Int32(item_id),
        dbus.Dictionary(
            {"label": dbus.String(label), "enabled": dbus.Boolean(True)},
            signature="sv"),
        # 叶子节点的 children：空数组，签名 av
        dbus.Array([], signature="av"),
    )


if _HAVE_DBUS_PYTHON:

    class TrayItem(dbus.service.Object):
        """SNI 托盘图标 + dbusmenu。

        鼠标穿透开启时悬浮窗收不到点击，托盘是主要入口：
        左键单击图标打开设置窗口；右键弹出「设置… / 退出」菜单。
        """

        def __init__(self, bus_name, path, on_quit, on_settings):
            super().__init__(bus_name, path)
            self._on_quit = on_quit
            self._on_settings = on_settings

        def _props(self):
            # 吉祥物图标：内嵌 ARGB32 位图（就近取托盘尺寸）；
            # 没有内嵌数据时回退主题图标名。
            if TRAY_ICONS:
                size = min(TRAY_ICONS, key=lambda s: abs(s - 24))
                icon_w, icon_h, icon_b64 = TRAY_ICONS[size]
                pixmap = dbus.Array(
                    [dbus.Struct((dbus.Int32(icon_w), dbus.Int32(icon_h),
                                  dbus.ByteArray(base64.b64decode(icon_b64))),
                                 signature="iiay")],
                    signature="(iiay)")
                icon_props = {
                    # IconPixmap 优先；IconName 兜底（个别托盘不认 Pixmap）
                    "IconPixmap": pixmap,
                    "IconName": dbus.String(""),
                }
            else:
                icon_props = {"IconName": dbus.String("media-playback-pause")}
            return dbus.Dictionary(
                {
                    "Category": dbus.String("ApplicationStatus"),
                    "Id": dbus.String(APP_ID),
                    "Title": dbus.String("MPRIS 歌词"),
                    "Status": dbus.String("Active"),
                    # ItemIsMenu=False：左键直接触发 Activate（打开设置），
                    # 右键才弹出下面 GetLayout 的菜单。
                    "ItemIsMenu": dbus.Boolean(False),
                    "Menu": dbus.ObjectPath(SNI_OBJECT_PATH),
                    "ToolTip": dbus.Struct(
                        (
                            dbus.String(APP_ID),
                            dbus.Array([], signature="(iiay)"),
                            dbus.String("MPRIS 歌词"),
                            dbus.String("点击打开设置；右键有设置与退出"),
                        ),
                        signature="sa(iiay)ss",
                    ),
                    **icon_props,
                },
                signature="sv",
            )

        @dbus.service.method(SNI_IFACE, in_signature="ii", out_signature="")
        def Activate(self, x, y):
            # 左键单击托盘图标 → 打开设置窗口
            self._on_settings()

        @dbus.service.method(SNI_IFACE, in_signature="ii", out_signature="")
        def ContextMenu(self, x, y):
            pass

        @dbus.service.method(SNI_IFACE, in_signature="ii", out_signature="")
        def SecondaryActivate(self, x, y):
            pass

        @dbus.service.method(SNI_MENU_IFACE, in_signature="iias",
                             out_signature="u(ia{sv}av)")
        def GetLayout(self, parent_id, depth, names):
            # 规范返回 (revision, 根节点)：根节点是 (id, props, children)
            # 三元组，children 为「设置… / 退出」两个叶子节点（Variant 包装）。
            # 之前返回的是裸数组且签名多写了一个 a（ua(...)），托盘主机
            # 解析不出根节点 → 右键菜单为空。
            def _leaf(item_id, label):
                item = _menu_item(item_id, label)
                return dbus.Struct(item, variant_level=1)

            children = dbus.Array(
                [_leaf(MENU_SETTINGS_ID, "设置…"), _leaf(MENU_QUIT_ID, "退出")],
                signature="v")
            root = (
                dbus.Int32(MENU_ROOT_ID),
                dbus.Dictionary({}, signature="sv"),
                children,
            )
            return (dbus.UInt32(0), root)

        @dbus.service.method(SNI_MENU_IFACE, in_signature="isvu", out_signature="")
        def Event(self, item_id, event_id, data, timestamp):
            if str(event_id) != "clicked":
                return
            item_id = int(item_id)
            if item_id == MENU_QUIT_ID:
                self._on_quit()
            elif item_id == MENU_SETTINGS_ID:
                self._on_settings()

        @dbus.service.method(SNI_MENU_IFACE, in_signature="i", out_signature="b")
        def AboutToShow(self, item_id):
            return True

        @dbus.service.method(SNI_MENU_IFACE, in_signature="ias",
                             out_signature="ua(ia{sv})")
        def GetGroupProperties(self, ids, names):
            # 部分托盘主机（libappindicator 系）会调 GetGroupProperties
            # 拉取节点属性；返回根 + 两个叶子节点的 (id, props) 列表。
            items = [
                (dbus.Int32(MENU_ROOT_ID), dbus.Dictionary({}, signature="sv")),
                (dbus.Int32(MENU_SETTINGS_ID),
                 dbus.Dictionary({"label": dbus.String("设置…"),
                                  "enabled": dbus.Boolean(True)}, signature="sv")),
                (dbus.Int32(MENU_QUIT_ID),
                 dbus.Dictionary({"label": dbus.String("退出"),
                                  "enabled": dbus.Boolean(True)}, signature="sv")),
            ]
            return (dbus.UInt32(0), dbus.Array(items, signature="(ia{sv})"))

        @dbus.service.method("org.freedesktop.DBus.Properties",
                             in_signature="ss", out_signature="v")
        def Get(self, interface, prop):
            table = self._props()
            if prop not in table:
                raise dbus.exceptions.DBusException(
                    "未知属性: %s" % prop,
                    name="org.freedesktop.DBus.Error.UnknownProperty")
            return table[prop]

        @dbus.service.method("org.freedesktop.DBus.Properties",
                             in_signature="s", out_signature="a{sv}")
        def GetAll(self, interface):
            return self._props()


def start_tray(on_quit, on_settings):
    """注册托盘图标，返回 (TrayItem, bus_name) 或 (None, None)。

    缺 dbus-python、无 DBusGMainLoop 桥接或托盘起不来时静默跳过——
    托盘是锦上添花，不影响悬浮窗。
    """
    if not _HAVE_DBUS_PYTHON:
        return (None, None)
    try:
        from dbus.mainloop.glib import DBusGMainLoop

        DBusGMainLoop(set_as_default=True)
    except Exception:  # noqa: BLE001 dbus-python 与 GLib 的桥接，失败就退化成无托盘
        return (None, None)
    try:
        bus = dbus.SessionBus()
        name = "org.kde.StatusNotifierItem-%d-%d" % (
            os.getpid(), int(time.time() * 100))
        bus_name = dbus.service.BusName(name, bus)
        item = TrayItem(bus_name, SNI_OBJECT_PATH, on_quit, on_settings)
        try:
            watcher = bus.get_object(SNI_WATCHER_NAME, SNI_WATCHER_PATH)
            watcher.RegisterStatusNotifierItem(
                name, dbus_interface=SNI_WATCHER_NAME)
        except dbus.exceptions.DBusException:
            pass  # 没有托盘主机也没关系
        return (item, name)
    except Exception:  # noqa: BLE001 托盘是锦上添花，起不来不影响悬浮窗
        return (None, None)
