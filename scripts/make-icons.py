#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从源图生成本项目图标：托盘 PNG icons/icon{16,22,24,48,128}.png，
并把托盘尺寸内嵌为根目录 tray_icons.py（SNI IconPixmap 的 ARGB32 数据，
运行时无需 Pillow）。

与上游 moekoe-mpris 的 make-icons.py 同源：同样的猫头取景框与圆角参数，
额外增加 22/24 两个托盘常用尺寸。

用法: python3 scripts/make-icons.py [源图路径]
默认源图: icons/icon-source.png
"""

import base64
import os
import sys

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ICONS = os.path.join(ROOT, "icons")
DEFAULT_SOURCE = os.path.join(ICONS, "icon-source.png")

# 猫头 + 耳机特写在源图中的取景框（相对宽高的分数坐标），
# 上移底部边界以避开原图右下角的水印。（与上游一致）
CROP = (0.171, 0.020, 0.664, 0.513)
SIZES = (16, 22, 24, 48, 128)
# 内嵌进 tray_icons.py 的托盘尺寸（128 太大，会让模块膨胀几十 KB，不内嵌）
TRAY_SIZES = (16, 22, 24, 48)
RADIUS_RATIO = 0.16
SHARPEN_SIZES = {16, 22, 24}


def build(size, crop):
    image = crop.resize((size, size), Image.LANCZOS)
    if size in SHARPEN_SIZES:
        # 小尺寸先锐化，小到 16px 仍能认出主体轮廓
        image = image.filter(ImageFilter.UnsharpMask(radius=1.2, percent=110, threshold=2))
    image = image.convert("RGBA")

    # 圆角遮罩走 4 倍超采样，缩小后边缘抗锯齿
    scale = 4
    side = size * scale
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, side - 1, side - 1],
        radius=int(size * RADIUS_RATIO * scale),
        fill=255,
    )
    image.putalpha(mask.resize((size, size), Image.LANCZOS))
    return image


def argb32_bytes(image):
    """把 RGBA 图转成 SNI IconPixmap 需要的 ARGB32 字节序（网络序大端）。"""
    flat = bytearray(image.convert("RGBA").tobytes())
    data = bytearray()
    for i in range(0, len(flat), 4):
        data += bytes((flat[i + 3], flat[i], flat[i + 1], flat[i + 2]))
    return bytes(data)


def main():
    source_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SOURCE
    if not os.path.exists(source_path):
        raise SystemExit(f"找不到源图: {source_path}")

    source = Image.open(source_path).convert("RGB")
    width, height = source.size
    crop = source.crop(
        (
            int(CROP[0] * width),
            int(CROP[1] * height),
            int(CROP[2] * width),
            int(CROP[3] * height),
        )
    )

    os.makedirs(ICONS, exist_ok=True)
    rendered = {}
    for size in SIZES:
        image = build(size, crop)
        out = os.path.join(ICONS, f"icon{size}.png")
        image.save(out)
        print(f"生成 {out}")
        if size in TRAY_SIZES:
            rendered[size] = image

    # 内嵌托盘图标：base64(ARGB32) + 宽高，运行时直接用，无需 Pillow
    lines = [
        '"""托盘图标（由 scripts/make-icons.py 从 icons/icon-source.png 生成，勿手改）。',
        "",
        "SNI IconPixmap 用 ARGB32 数据：key 为尺寸，value 为 (width, height, base64)。",
        '"""',
        "TRAY_ICONS = {",
    ]
    for size in sorted(rendered):
        b64 = base64.b64encode(argb32_bytes(rendered[size])).decode("ascii")
        lines.append(f"    {size}: ({size}, {size},\n        \"{b64}\"),")
    lines.append("}")
    out_py = os.path.join(ROOT, "tray_icons.py")
    with open(out_py, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"生成 {out_py}")


if __name__ == "__main__":
    main()
