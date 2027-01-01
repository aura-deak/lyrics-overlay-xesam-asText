# Maintainer: aura-deak <aura-deak@users.noreply.github.com>
pkgname=lyrics-overlay-xesam-asText
pkgver=1.0
pkgrel=1
pkgdesc="MPRIS xesam:asText 歌词的 Wayland 悬浮显示端（layer-shell 悬浮歌词）"
arch=("any")
url="https://github.com/aura-deak/lyrics-overlay-xesam-asText"
license=("GPL-2.0-or-later")
depends=(
    "python"
    "python-gobject"
    "python-cairo"
    "gtk4"
    "gtk4-layer-shell"
    "python-dbus"
)
source=("$pkgname-$pkgver.tar.gz::https://github.com/aura-deak/$pkgname/archive/refs/tags/v$pkgver.tar.gz")
sha256sums=("SKIP")

package() {
    cd "$srcdir/$pkgname-$pkgver"

    # 启动器与实现包
    install -Dm755 "lyrics-overlay-xesam-asText" \
        "$pkgdir/usr/bin/lyrics-overlay-xesam-asText"
    install -d "$pkgdir/usr/lib/$pkgname"
    cp -a lyrics_overlay/*.py "$pkgdir/usr/lib/$pkgname/lyrics_overlay/"
    install -Dm644 lyrics_overlay/__init__.py \
        "$pkgdir/usr/lib/$pkgname/lyrics_overlay/__init__.py"

    # 托盘内嵌图标数据（运行时 import，无需 Pillow）
    if [ -f tray_icons.py ]; then
        install -Dm644 tray_icons.py "$pkgdir/usr/lib/$pkgname/tray_icons.py"
    fi

    # 图标与文档
    install -Dm644 icons/icon128.png \
        "$pkgdir/usr/share/icons/hicolor/128x128/apps/$pkgname.png"
    install -Dm644 README.md "$pkgdir/usr/share/doc/$pkgname/README.md"
    install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
