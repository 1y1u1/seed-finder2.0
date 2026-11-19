# -*- coding: utf-8 -*-
"""生成 resources/icon.ico —— 圆角渐变底 + 白色手写体 "Sf"。

定稿方案（F2）：
    配色   10 号绛紫对角渐变 #2A1146 -> #7B4FD1
    字体   Segoe Print Bold
    比例   S x1.25 / f x0.82，整体包围盒上限 188 x 160（以 256 画布为单位）

每个尺寸都从矢量渲染重新来一遍，不是从 256 缩下去——小尺寸才不会糊。

用法：
    python tools/icon/make_icon.py                     # 覆盖 resources/icon.ico
    python tools/icon/make_icon.py --out some.ico
    python tools/icon/make_icon.py --preview _tmp/icon-preview.png

依赖 Pillow + numpy。
"""
import argparse
import os
import struct
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- 几何参数
# 以 256 画布为单位，是从参考图拟合出来的
INSET = 5.0 / 256.0       # 圆角矩形四周留白
RADIUS = 20.0 / 256.0     # 圆角半径

# 渲染精度：字形先按 1200px 量一遍，再按目标尺寸缩放
FS = 1200
CANVAS = FS * 4           # 画布必须远大于字号，否则字形被裁掉之后量到的就不是原形
SS = 8                    # 最终合成的超级采样倍数

SIZES = [16, 24, 32, 48, 64, 128, 256]

FONTS = {
    "segoeprb": r"C:\Windows\Fonts\segoeprb.ttf",   # Segoe Print Bold（定稿）
    "segoepr":  r"C:\Windows\Fonts\segoepr.ttf",    # Segoe Print
    "segoescb": r"C:\Windows\Fonts\segoescb.ttf",   # Segoe Script Bold
    "segoesc":  r"C:\Windows\Fonts\segoesc.ttf",
    "inkfree":  r"C:\Windows\Fonts\Inkfree.ttf",
    "comicbd":  r"C:\Windows\Fonts\comicbd.ttf",
    "brush":    r"C:\Windows\Fonts\BRUSHSCI.TTF",
    "scriptbl": r"C:\Windows\Fonts\SCRIPTBL.TTF",
}

# 渐变：左上 c0 -> 右下 c1
PALETTES = {
    "violet": ((0x2A, 0x11, 0x46), (0x7B, 0x4F, 0xD1)),   # 绛紫（定稿）
    "blue":   ((0x12, 0x27, 0x5E), (0x2F, 0x6F, 0xED)),
    "teal":   ((0x0B, 0x3A, 0x45), (0x2C, 0x8C, 0x9C)),
    "green":  ((0x0E, 0x3B, 0x2E), (0x2E, 0x9C, 0x74)),
    "amber":  ((0x4A, 0x1C, 0x08), (0xD8, 0x6A, 0x2E)),
    "wine":   ((0x3A, 0x0C, 0x18), (0xA8, 0x27, 0x3C)),
    "ocean":  ((0x0A, 0x2A, 0x54), (0x0E, 0x7A, 0xA8)),
    "graph":  ((0x17, 0x17, 0x17), (0x4C, 0x4C, 0x4C)),
}

# F2 定稿比例
DEFAULT = dict(font="segoeprb", palette="violet",
               s_scale=1.25, f_scale=0.82,
               box_w=188.0, box_h=160.0, ink=(255, 255, 255))


# ---------------------------------------------------------------- 基础绘图
def gradient(size, c0, c1):
    """左上 c0 -> 右下 c1 的对角线性渐变，返回 float RGB 数组。"""
    yy, xx = np.mgrid[0:size, 0:size].astype(float)
    t = (xx + yy) / (2.0 * (size - 1))
    ch = [c0[i] + (c1[i] - c0[i]) * t for i in range(3)]
    return np.stack(ch, -1)


def rounded_mask(size):
    """圆角矩形蒙版（超采样后缩回），float，0~255。"""
    R = size * SS
    m = Image.new("L", (R, R), 0)
    pad = INSET * size * SS
    r = RADIUS * size * SS
    ImageDraw.Draw(m).rounded_rectangle([pad, pad, R - pad, R - pad],
                                        radius=r, fill=255)
    return np.array(m.resize((size, size), Image.LANCZOS)).astype(float)


# ---------------------------------------------------------------- 字形合成
def _render_one(ch, font_key):
    """在基线原点画单个字符，返回 (字形蒙版, 相对基线原点的 bbox, font)。"""
    font = ImageFont.truetype(FONTS[font_key], FS)
    img = Image.new("L", (CANVAS, CANVAS), 0)
    ImageDraw.Draw(img).text((CANVAS // 2, CANVAS // 2), ch,
                             font=font, fill=255, anchor="ls")
    a = np.array(img)
    ys, xs = np.where(a > 8)
    if len(xs) == 0:
        raise RuntimeError("empty glyph: " + ch)
    box = Image.fromarray(a[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    rel = (int(xs.min()) - CANVAS // 2, int(ys.min()) - CANVAS // 2,
           int(xs.max()) - CANVAS // 2, int(ys.max()) - CANVAS // 2)
    return box, rel, font


def compose_sf(size, font_key, s_scale, f_scale,
               f_dy=0.0, gap_scale=1.0, box_w=None, box_h=None):
    """把 S 与 f 分别缩放后按基线重新拼回去，返回 size×size 灰度蒙版。

    Pillow 按「基线 + advance」排版：
      - S 从 x=0 的基线起点开始画；
      - f 在整串 "Sf" 里的起点正好是 S 的 advance 宽度。
    分开渲染再按 "f 起点 = advance(S) × S 比例" 拼回，字距还是原字体的味道，
    只是两者大小可以独立调——这就是「大 S 小 f」而不破坏排版的做法。

    单位约定：s_scale / f_scale / gap_scale 无单位；box_w / box_h / f_dy
    以 256 画布像素为单位。
    """
    boxS, relS, font = _render_one("S", font_key)
    boxf, relf, _ = _render_one("f", font_key)
    adv_S = font.getlength("S")

    wS = max(1, int(round(boxS.width * s_scale)))
    hS = max(1, int(round(boxS.height * s_scale)))
    boxS = boxS.resize((wS, hS), Image.LANCZOS)

    wf = max(1, int(round(boxf.width * f_scale)))
    hf = max(1, int(round(boxf.height * f_scale)))
    boxf = boxf.resize((wf, hf), Image.LANCZOS)

    sx0 = relS[0] * s_scale
    sy0 = relS[1] * s_scale
    fx0 = adv_S * s_scale * gap_scale + relf[0] * f_scale
    fy0 = relf[1] * f_scale + f_dy * FS

    allx0 = min(sx0, fx0)
    allx1 = max(sx0 + wS, fx0 + wf)
    ally0 = min(sy0, fy0)
    ally1 = max(sy0 + hS, fy0 + hf)

    mask = Image.new("L", (CANVAS, CANVAS), 0)
    mask.paste(boxS, (int(round(sx0 - allx0)), int(round(sy0 - ally0))))
    mask.paste(boxf, (int(round(fx0 - allx0)), int(round(fy0 - ally0))))

    bbox = mask.getbbox()
    if bbox is None:
        raise RuntimeError("empty compose")
    mask = mask.crop(bbox)
    bw, bh = mask.size

    # box_w / box_h 的单位是「256 画布像素」，要折算到当前尺寸。
    # 注意别写成 box_w * SS——在 size=256 时数值恰好相同，只有大尺寸是对的，
    # 小尺寸会被放大到画布之外、paste 时裁成左上角一小块。
    if box_w is not None and box_h is not None:
        target_w = box_w / 256.0 * size * SS
        target_h = box_h / 256.0 * size * SS
        k = min(target_w / bw, target_h / bh)
        bw, bh = max(1, int(round(bw * k))), max(1, int(round(bh * k)))
        mask = mask.resize((bw, bh), Image.LANCZOS)

    R = size * SS
    canvas = Image.new("L", (R, R), 0)
    canvas.paste(mask, ((R - bw) // 2, (R - bh) // 2))
    return np.array(canvas.resize((size, size), Image.LANCZOS)).astype(float)


def make_icon(size, out, font="segoeprb", palette="violet",
              s_scale=1.25, f_scale=0.82, f_dy=0.0, gap_scale=1.0,
              box_w=188.0, box_h=160.0, ink=(255, 255, 255)):
    """渲染一张 size×size 的 RGBA 图标并写到 out。"""
    g = (compose_sf(size, font, s_scale, f_scale, f_dy, gap_scale,
                    box_w, box_h) / 255.0)[..., None]
    c0, c1 = PALETTES[palette]
    rgb = gradient(size, c0, c1)
    alpha = rounded_mask(size)[..., None]
    inkv = np.array(ink, dtype=float).reshape(1, 1, 3)
    rgb = rgb * (1 - g) + inkv * g
    Image.fromarray(np.dstack([rgb, alpha]).round().astype(np.uint8),
                    "RGBA").save(out)
    return out


# ---------------------------------------------------------------- ICO 封装
def write_ico(png_paths, out):
    """手写 ICO 容器：每帧都是 PNG（Vista 以后都支持）。"""
    blobs = []
    for p in png_paths:
        with open(p, "rb") as f:
            blobs.append(f.read())

    n = len(blobs)
    header = struct.pack("<HHH", 0, 1, n)
    offset = 6 + 16 * n
    entries = b""
    for p, data in zip(png_paths, blobs):
        with Image.open(p) as im:
            w, h = im.size
        # 256 在 ICO 目录里必须写 0
        entries += struct.pack("<BBBBHHII", 0 if w >= 256 else w,
                               0 if h >= 256 else h, 0, 0, 1, 32,
                               len(data), offset)
        offset += len(data)

    with open(out, "wb") as f:
        f.write(header + entries + b"".join(blobs))
    return out


# ---------------------------------------------------------------- 入口
def main(argv=None):
    ap = argparse.ArgumentParser(description="生成 resources/icon.ico")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--out", default=os.path.join(here, "..", "..",
                                                  "resources", "icon.ico"))
    ap.add_argument("--font", default=DEFAULT["font"], choices=sorted(FONTS))
    ap.add_argument("--palette", default=DEFAULT["palette"],
                    choices=sorted(PALETTES))
    ap.add_argument("--s-scale", type=float, default=DEFAULT["s_scale"])
    ap.add_argument("--f-scale", type=float, default=DEFAULT["f_scale"])
    ap.add_argument("--box", type=float, nargs=2,
                    default=[DEFAULT["box_w"], DEFAULT["box_h"]],
                    metavar=("W", "H"), help="整体包围盒上限（256 画布单位）")
    ap.add_argument("--preview", help="额外把 48px 帧单独存成这张 png")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        pngs = []
        for s in SIZES:
            p = os.path.join(tmp, "icon_%d.png" % s)
            make_icon(s, p, font=args.font, palette=args.palette,
                      s_scale=args.s_scale, f_scale=args.f_scale,
                      box_w=args.box[0], box_h=args.box[1])
            pngs.append(p)
            if args.preview and s == 48:
                with open(p, "rb") as src, open(args.preview, "wb") as dst:
                    dst.write(src.read())

        write_ico(pngs, out)

    print("wrote %s (%d bytes, %d frames)"
          % (out, os.path.getsize(out), len(SIZES)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
