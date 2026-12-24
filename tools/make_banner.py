#!/usr/bin/env python3
"""生成 westbar.cn 首页横幅背景图（浅色 / 暗色两版 WebP）。

用法：
  python tools/make_banner.py "原始照片路径"

设计要点：
  - 不裁切人物：将 3:2 原图左右延展为 16:9 宽屏画布，边缘用原图边缘像素自然过渡；
  - 降饱和 + 柔焦 + 极淡松墨绿薄雾，让照片退为「背景」而非抢眼主体；
  - 左侧叠加柔和渐变蒙版，配合左侧排版的深/浅色标题，保证可读性；
  - 输出 2400x1350 WebP 到 source/images/，供 Redefine 的 home_banner.image 使用。
"""
import sys
from pathlib import Path
from PIL import Image, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "source" / "images"
OUT_W, OUT_H = 2400, 1350


def extend_to_16_9(im: Image.Image) -> Image.Image:
    w, h = im.size
    target_w = round(h * 16 / 9)
    if w >= target_w:
        # 已经足够宽：居中裁切上下不需要，直接按比例裁左右（极少触发）
        left = (w - target_w) // 2
        return im.crop((left, 0, left + target_w, h))
    pad = (target_w - w) // 2
    canvas_h = h
    # 用左右边缘 12px 拉伸成渐变过渡带，避免生硬接缝
    left_strip = im.crop((0, 0, 12, h)).resize((pad, canvas_h), Image.Resampling.BICUBIC)
    right_strip = im.crop((w - 12, 0, w, h)).resize((pad, canvas_h), Image.Resampling.BICUBIC)
    # 羽化过渡带靠近原图一侧的接缝
    left_strip = left_strip.filter(ImageFilter.GaussianBlur(6))
    right_strip = right_strip.filter(ImageFilter.GaussianBlur(6))
    canvas = Image.new("RGB", (target_w, canvas_h))
    canvas.paste(left_strip, (0, 0))
    canvas.paste(im, (pad, 0))
    canvas.paste(right_strip, (pad + w, 0))
    return canvas


def left_gradient_overlay(im: Image.Image, color: tuple, max_alpha: float, reach: float = 0.48) -> Image.Image:
    """左侧渐变蒙版：从 max_alpha 衰减到 0，覆盖宽度 reach*W。"""
    w, h = im.size
    span = int(w * reach)
    row = Image.new("L", (span, 1))
    row.putdata([int(255 * max_alpha * (1 - x / span) ** 1.6) for x in range(span)])
    alpha = Image.new("L", (w, h), 0)
    alpha.paste(row.resize((span, h), Image.Resampling.NEAREST), (0, 0))
    overlay = Image.new("RGBA", (w, h), (*color, 0))
    overlay.putalpha(alpha)
    return Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB")


def make_light(im: Image.Image) -> Image.Image:
    im = ImageEnhance.Color(im).enhance(0.82)
    im = ImageEnhance.Brightness(im).enhance(1.02)
    im = ImageEnhance.Contrast(im).enhance(0.95)
    # 轻雾：与松墨绿主题呼应，降低照片的锐利感
    mist = Image.new("RGB", im.size, (228, 233, 229))
    im = Image.blend(im, mist, 0.07)
    im = Image.blend(im, im.filter(ImageFilter.GaussianBlur(1.2)), 0.30)
    im = left_gradient_overlay(im, (246, 247, 244), 0.60)
    return im.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def make_warm(im: Image.Image) -> Image.Image:
    im = ImageEnhance.Color(im).enhance(0.88)
    im = ImageEnhance.Brightness(im).enhance(1.02)
    im = ImageEnhance.Contrast(im).enhance(0.96)
    # 色温：微提暖红、轻压冷蓝，保留肤色温度
    r, g, b = im.split()
    r = r.point([min(255, int(i * 1.04 + 2)) for i in range(256)])
    b = b.point([int(i * 0.93) for i in range(256)])
    im = Image.merge("RGB", (r, g, b))
    cream = Image.new("RGB", im.size, (246, 226, 204))
    im = Image.blend(im, cream, 0.12)
    im = Image.blend(im, im.filter(ImageFilter.GaussianBlur(1.2)), 0.30)
    im = left_gradient_overlay(im, (252, 244, 233), 0.60)
    return im.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def make_dark(im: Image.Image) -> Image.Image:
    im = ImageEnhance.Brightness(im).enhance(0.68)
    im = ImageEnhance.Color(im).enhance(0.78)
    ink = Image.new("RGB", im.size, (26, 36, 32))
    im = Image.blend(im, ink, 0.22)
    im = Image.blend(im, im.filter(ImageFilter.GaussianBlur(1.0)), 0.25)
    im = left_gradient_overlay(im, (18, 26, 22), 0.45)
    return im.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: python tools/make_banner.py <image-path>")
    src = Path(sys.argv[1])
    if not src.is_file():
        raise SystemExit(f"file not found: {src}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    im = Image.open(src)
    im = ImageOps_exif(im).convert("RGB")
    wide = extend_to_16_9(im)
    light = make_light(wide)
    warm = make_warm(wide)
    dark = make_dark(wide)
    light_path = OUT_DIR / "westbar-banner-light.webp"
    warm_path = OUT_DIR / "westbar-banner-warm.webp"
    dark_path = OUT_DIR / "westbar-banner-dark.webp"
    light.save(light_path, "WEBP", quality=88, method=6)
    warm.save(warm_path, "WEBP", quality=88, method=6)
    dark.save(dark_path, "WEBP", quality=88, method=6)
    print(f"light: {light_path} ({light_path.stat().st_size} bytes)")
    print(f"warm:  {warm_path} ({warm_path.stat().st_size} bytes)")
    print(f"dark:  {dark_path} ({dark_path.stat().st_size} bytes)")


def ImageOps_exif(im: Image.Image) -> Image.Image:
    from PIL import ImageOps
    return ImageOps.exif_transpose(im)


if __name__ == "__main__":
    main()
