# lyrics-overlay-xesam-asText

<table border="0" cellspacing="0" cellpadding="0">
  <tr>
    <td><img src="icons/icon-source.png" alt="吉祥物" width="128"></td>
    <td>
      <a href="https://vibescale.github.io/#5"><img src="https://vibescale.github.io/badge/5.svg" alt="5/6 Vibes Rising | Vibescale"></a>
    </td>
  </tr>
</table>

MPRIS `xesam:asText` 歌词的 Wayland 悬浮显示端。

从 [moekoe-mpris](https://github.com/aura-deak/moekoe-mpris) 历史版本中的
`extras/lyrics-overlay-xesam-asText` 拆分而来，改为独立项目：不再依赖插件宿主的
私有 D-Bus 接口（`org.moekoe.MPRIS.Lyrics` / `org.moekoe.MPRIS.Overlay`），
只消费 MPRIS2 标准接口。

## 歌词来源

任何把歌词全文放进 MPRIS Metadata `xesam:asText` 字段的播放器都能接
（把歌词写进该字段是播放器侧惯例，非 MPRIS 规范强制行为；
[MoeKoe MPRIS 插件](https://github.com/aura-deak/moekoe-mpris) 即照此推送，
歌词以 LRC 或纯文本形式随 `Metadata` 到达，不联网取词）。

**歌词源探测（默认）**：`bus_name` 配置为 `auto` 时，自动扫描会话总线上
所有 `org.mpris.MediaPlayer2.*`，选第一个歌词非空的播放器作为歌词源；
其下线、或有新播放器上线时自动重新探测（去抖 400ms），无需手动指定。
手动在设置界面或 `--bus-name` 锁定某个总线名则不做探测，固定接该播放器。：

| `xesam:asText` 内容 | 悬浮层行为 |
| --- | --- |
| LRC（带 `[mm:ss.xx]` 时间戳） | 按 `Position` 逐行高亮当前行 |
| 纯文本 | 整段常驻显示 |
| 空 / 纯音乐占位 | 隐藏 |

进度定位走 MPRIS 的 `Position` 属性（播放中每 250ms 轮询）与 `Seeked`
信号，全部为 MPRIS2 规范接口。

兼容 niri、Hyprland、Sway 等支持 layer-shell 的合成器。

## 依赖

- `python-gobject`（PyGObject，含 GTK4 绑定）
- `gtk4`
- `gtk4-layer-shell`
- `libayatana-appindicator`（托盘图标；缺失时只是没有托盘，不影响悬浮显示）

Arch 系一行装齐：

```bash
sudo pacman -S python-gobject gtk4 gtk4-layer-shell libayatana-appindicator
```

也可以直接从 AUR 安装（发布 tag 后 CI 自动同步）：

```bash
yay -S lyrics-overlay-xesam-astext
```

### 克隆直接运行

不想装包的话，克隆仓库后即可直接跑（无需安装、无需构建，启动器会
自动把同目录的 `lyrics_overlay/` 包加进导入路径；托盘与设置窗口等
子进程也已处理好）：

```bash
git clone https://github.com/aura-deak/lyrics-overlay-xesam-asText.git
cd lyrics-overlay-xesam-asText
./lyrics-overlay-xesam-asText            # 起悬浮歌词
./lyrics-overlay-xesam-asText --settings # 打开设置窗口
```

依赖仍需满足（上面 pacman 一行）；没有 root 时按下方用户级装法补齐
gtk4-layer-shell 即可。开机自启动可指向仓库里的启动器绝对路径，
或用 systemd user service（见下文）。

没有 root 时可免密装到用户目录（脚本会自动回退到 `~/.local/lib/moekoe-layer-shell`）：

```bash
mkdir -p /tmp/g4ls ~/.local/lib/moekoe-layer-shell/typelib
curl -fsSL -o /tmp/g4ls/p.pkg.tar.zst \
  https://mirrors.tuna.tsinghua.edu.cn/archlinux/extra/os/x86_64/gtk4-layer-shell-1.3.0-1-x86_64.pkg.tar.zst
bsdtar -xf /tmp/g4ls/p.pkg.tar.zst -C /tmp/g4ls
cp -a /tmp/g4ls/usr/lib/libgtk4-layer-shell.so* ~/.local/lib/moekoe-layer-shell/
cp -a /tmp/g4ls/usr/lib/girepository-1.0/Gtk4LayerShell-1.0.typelib \
  ~/.local/lib/moekoe-layer-shell/typelib/
```

## 用法

```bash
./lyrics-overlay-xesam-asText                 # 底部居中悬浮显示
./lyrics-overlay-xesam-asText --settings      # 打开图形化设置窗口
./lyrics-overlay-xesam-asText --show-track    # 歌词上方加一行曲目名
./lyrics-overlay-xesam-asText --dump          # 不开窗口，把当前歌词行打进终端（调试）
./lyrics-overlay-xesam-asText --help          # 全部选项
```

| 选项 | 默认 | 说明 |
| --- | --- | --- |
| `--bus-name` | 配置 `bus_name`（`auto`） | 手动锁定 MPRIS 总线名；默认自动探测带歌词的播放器 |
| `--anchor` | `bottom` | 无持久化位置时的悬浮位置（`bottom` / `top`） |
| `--margin` | 配置 `margin` | 距屏幕边缘像素 |
| `--font-size` | 配置 `font_size` | 基础字号（pt） |
| `--layer` | 配置 `layer` | `overlay`（压住一切窗口）/ `top`（普通置顶） |
| `--show-track` | 关 | 歌词上方显示曲目名 |
| `--no-click-through` | 穿透开 | 关闭鼠标穿透，让悬浮窗可接收右键菜单与拖动 |
| `--settings` | 关 | 打开设置窗口（独立进程） |
| `--no-persist` | 关 | 不读写本地配置文件 |
| `--dump` | 关 | 调试：不建窗口，逐行打印当前歌词 |

## 图形化设置

```bash
./lyrics-overlay-xesam-asText --settings
```

设置窗口是独立进程（libadwaita），也能从**托盘右键菜单**或**悬浮窗右键
菜单**的「设置…」打开。可调项：开机自启动（XDG autostart，写入
`~/.config/autostart/lyrics-overlay-xesam-asText.desktop`）、显示开关、曲目名、
鼠标穿透、背景不透明度、整体缩放、基础字号、边距、预设位置、层级、
歌词源（自动探测 / 手动锁定总线名，界面显示当前探测到的源）。

- **悬浮歌词运行中**：设置窗口顶部显示「已连接」，每次改动通过会话总线
  接口 `org.xesam.LyricOverlay.Control` 实时生效（含切换播放器总线名），
  并写入配置文件持久化；拖动悬浮窗改位置也会回同步到设置界面。
- **未运行**：只写配置文件，下次启动生效，窗口顶部有提示。
- **恢复默认**：底部「恢复全部设置为默认值」一键复位全部设置项。

## 显示配置

配置存在 `~/.config/lyrics-overlay-xesam-asText/config.json`（本程序是唯一写入口）：

- **鼠标穿透**（默认开）：悬浮窗不接收鼠标事件，点击直接落到下层窗口。
- **拖动改位置**：关闭穿透后可直接拖动悬浮文字，松手把坐标写入配置文件
  持久化（`position` 变为 `custom`）；删掉配置文件或加 `--no-persist`
  即可回到默认贴边/居中。
- **退出**：右键单击桌面托盘里的悬浮歌词图标 → 「退出」；左键单击图标
  打开设置窗口。也可先关闭穿透，再在悬浮文字上点右键 → “退出”。
  命令行调试可用 `pkill -f lyrics-overlay-xesam-asText`。
- **纯音乐抑制**：当前行为「纯音乐，请欣赏」时，悬浮窗自动隐藏。
- 单实例：重复启动会提示“已有另一个悬浮歌词实例在运行”后退出。

没有自动启动逻辑时想要自启，可在设置界面打开「开机自启动」（即下方
所述的 XDG autostart 项）；也可以自行写 systemd
user service 或桌面自启动项，例如
`~/.config/systemd/user/lyrics-overlay-xesam-asText.service`：

```ini
[Unit]
Description=Lyric overlay (MPRIS xesam:asText)
After=graphical-session.target

[Service]
ExecStart=%h/PATH-TO/lyrics-overlay-xesam-asText/lyrics-overlay-xesam-asText
Restart=on-failure

[Install]
WantedBy=graphical-session.target
```

## 工作原理

1. 连接会话 D-Bus，`GetAll org.mpris.MediaPlayer2.Player` 拉初始状态；
2. 订阅 `PropertiesChanged`（`Metadata` / `PlaybackStatus`）：`Metadata` 里的
   `xesam:asText` 变化时重新解析歌词（LRC → 按时间排序的行表）；
3. 订阅 `Seeked` 信号并每 250ms 轮询 `Position` 属性，二分查找当前行；
4. 播放器退出（`NameOwnerChanged`）即隐藏，重新启动后自动恢复；
5. 当前行为纯音乐占位或开关关闭时不显示窗口；
6. 拉起独立托盘进程，用 libayatana-appindicator 注册 SNI 托盘图标
   （`org.kde.StatusNotifierItem`），图标为本项目吉祥物（戴耳机的橘猫）：
   左键单击打开设置窗口，右键弹出「设置… / 退出」菜单；主进程退出后托盘自动消失。

## 故障排查

```bash
# 1. 播放器是否在 D-Bus 上、歌词是否已进 Metadata
busctl --user get-property org.mpris.MediaPlayer2.MoeKoeMusic \
  /org/mpris/MediaPlayer2 org.mpris.MediaPlayer2.Player Metadata | grep -a asText

# 2. 不开窗口看当前行是否在流动
./lyrics-overlay-xesam-asText --dump
```

- 没有歌词：确认播放器已把歌词放进 `xesam:asText`（MoeKoe 需开启 API 模式
  并重启过、MPRIS 插件已启用且正在播放），且弹窗里歌词传输格式已配置。
- `错误：未找到 gtk4-layer-shell`：按上面的依赖章节安装（有 root 用 pacman，没 root 用用户级装法）。
- `错误：需要 Wayland 会话`：本程序基于 wlr-layer-shell，仅支持 Wayland（X11 请改用其他客户端）。

## 图标

托盘与文档图标来自项目吉祥物（`icons/icon-source.png`）。改动源图或取景后
重新生成（需要 Pillow）：

```bash
python3 scripts/make-icons.py
```

会更新 `icons/icon{16,22,24,48,128}.png` 并把托盘尺寸内嵌进根目录的
`tray_icons.py`（ARGB32 位图，运行时读取它，无需 Pillow）。

## 与上游 moekoe-mpris 的关系

上游 moekoe-mpris v3 起移除了全部私有歌词接口，只通过 `xesam:asText`
惯例字段暴露歌词全文；此前由宿主完成的行定位、逐行推送等工作全部移到
本项目本地完成，两边除该字段外无任何耦合。
