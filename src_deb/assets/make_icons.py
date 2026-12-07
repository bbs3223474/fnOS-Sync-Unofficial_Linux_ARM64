#!/usr/bin/env python3
"""生成 hicolor 图标（PNG）。依赖 Pillow。

    python3 assets/make_icons.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "icons"

START = (0x3B, 0x82, 0xF6)
END = (0x0E, 0xA5, 0xE9)
WHITE = (255, 255, 255, 255)


def gradient(size: int):
    try:
        import numpy as np

        ys, xs = np.mgrid[0:size, 0:size]
        t = (xs + ys).astype("float32") / float(max(1, 2 * size - 2))
        t = t[..., None]
        start = np.array(START, dtype="float32")
        end = np.array(END, dtype="float32")
        rgb = (start * (1.0 - t) + end * t).astype("uint8")
        alpha = np.full((size, size, 1), 255, dtype="uint8")
        return Image.fromarray(np.concatenate([rgb, alpha], axis=2), mode="RGBA")
    except ImportError:  # 退化为纯色
        return Image.new("RGBA", (size, size), START + (255,))


def draw_icon(size: int) -> Image.Image:
    scale = 4 if size <= 128 else 2
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    mask = Image.new("L", (canvas, canvas), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, canvas - 1, canvas - 1], radius=int(canvas * 0.219), fill=255
    )
    image.paste(gradient(canvas), (0, 0), mask)

    draw = ImageDraw.Draw(image)

    def unit(value: float) -> int:
        return int(round(value * canvas / 256.0))

    # 上箭头（向右）
    draw.rounded_rectangle(
        [unit(62), unit(91), unit(154), unit(109)], radius=unit(9), fill=WHITE
    )
    draw.polygon(
        [(unit(192), unit(100)), (unit(150), unit(68)), (unit(150), unit(132))], fill=WHITE
    )
    # 下箭头（向左）
    draw.rounded_rectangle(
        [unit(102), unit(147), unit(194), unit(165)], radius=unit(9), fill=WHITE
    )
    draw.polygon(
        [(unit(64), unit(156)), (unit(106), unit(124)), (unit(106), unit(188))], fill=WHITE
    )
    return image.resize((size, size), Image.LANCZOS)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        icon = draw_icon(size)
        path = OUT / ("fnos-sync-%d.png" % size)
        icon.save(str(path), format="PNG", optimize=True)
        print("生成 %s" % path.relative_to(ROOT))
    # 供文档与商店展示使用的大图
    big = draw_icon(512)
    big.save(str(OUT / "fnos-sync.png"), format="PNG", optimize=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
