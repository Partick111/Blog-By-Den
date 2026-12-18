"""
图片缩略图生成（照片墙 / 生活记录配图共用）：Pillow 长边 ≤960px 的 JPEG。

- 原图保持不变（点开大图预览仍加载原图），缩略图存 <原图目录>/thumbs/<stem>.jpg；
- 统一转 JPEG 体积更小，透明背景铺白底；兼容手机照片 EXIF 旋转；
- GIF 可能是动图，不生成静态截图缩略图（返回 False，由调用方回退原图）；
- 缩略图已存在且不旧于原图时直接复用（ms 级开销）；
- 生成失败不影响原图使用（返回 False）。
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from PIL import Image, ImageOps

# 缩略图子目录名与参数：长边 960px / JPEG 质量 78（列表列宽约 200-400px，两倍屏足够清晰）
THUMB_DIR = "thumbs"
THUMB_MAX_SIDE = 960
THUMB_QUALITY = 78


def thumb_name(name: str) -> str:
    """缩略图文件名：统一转 .jpg（原图可能是 png/webp，统一 JPEG 体积更小）"""
    return f"{os.path.splitext(name)[0]}.jpg"


def thumb_url(dir_name: str, name: str) -> str:
    """缩略图访问地址：/media/<dir_name>/thumbs/<stem>.jpg"""
    url = f"{settings.MEDIA_URL.rstrip('/')}/{dir_name}/{THUMB_DIR}/{quote(thumb_name(name))}"
    return url


def ensure_thumbnail(dir_root: Path, name: str) -> bool:
    """生成（或复用）dir_root 下原图 name 的缩略图，返回缩略图是否可用。"""
    src = dir_root / name
    if not src.is_file() or src.suffix.lower() == ".gif":
        return False
    dest = dir_root / THUMB_DIR / thumb_name(name)
    try:
        if dest.is_file() and dest.stat().st_mtime >= src.stat().st_mtime:
            return True
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((THUMB_MAX_SIDE, THUMB_MAX_SIDE))
            if im.mode in ("RGBA", "LA", "P"):
                # 透明背景铺白底，避免 JPEG 保存变黑
                rgba = im.convert("RGBA")
                im = Image.new("RGB", rgba.size, (255, 255, 255))
                im.paste(rgba, mask=rgba.split()[3])
            elif im.mode != "RGB":
                im = im.convert("RGB")
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".tmp")
            im.save(tmp, "JPEG", quality=THUMB_QUALITY, optimize=True)
            os.replace(tmp, dest)
        return True
    except Exception:  # noqa: BLE001
        # 缩略图失败不影响原图使用（前端会回退原图）
        return False
