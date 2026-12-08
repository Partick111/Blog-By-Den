"""
照片墙图片管理：列表（公开） / 上传 / 删除（仅博主）。

存储与访问（与 music.py 同模式）：
- 文件落在 MEDIA_ROOT/<ART_DIR>/（默认 media/art/），URL 为 /media/art/<file>
- 开发：DEBUG=True 时 Django 直接 serve media，Vite dev 代理 /media 转发到后端
- 生产：Nginx alias 提供静态文件（deploy/nginx.conf.example），daphne 不参与

缩略图（加载性能）：
- 上传时（及首次列表扫描时对存量图补生成）用 Pillow 生成长边 ≤960px 的 JPEG 缩略图，
  存 media/art/thumbs/<stem>.jpg；列表接口同时返回原图 url 与缩略图 thumb，
  前端瀑布流用 thumb 展示、点开预览才加载原图——大幅减少首屏流量（原图动辄数 MB）。
- GIF（可能是动图）不生成截图缩略图，thumb 为空时前端回退原图。

前端使用：首页 art 卡片点击打开全屏照片墙（ArtWallModal），
服务端图片与本在 site-content 登记的 public 图片合并展示。
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote, unquote

from django.conf import settings
from PIL import Image, ImageOps
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ArtCover
from .music import _safe_upload_name, _unique_name
from .permissions import require_superuser

# 允许的图片扩展名（不含 svg：SVG 可内嵌脚本，静态直出存在 XSS 风险）
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
IMAGE_EXTS_TEXT = "jpg / png / webp / gif"

# 缩略图参数：长边 960px / JPEG 质量 78（照片墙列宽约 200-400px，两倍屏足够清晰）
THUMB_DIR = "thumbs"
THUMB_MAX_SIDE = 960
THUMB_QUALITY = 78


def art_root() -> Path:
    return Path(settings.MEDIA_ROOT) / settings.ART_DIR


def art_url(name: str) -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{settings.ART_DIR}/{quote(name)}"


def thumbs_root() -> Path:
    return art_root() / THUMB_DIR


def thumb_name(name: str) -> str:
    """缩略图文件名：统一转 .jpg（原图可能是 png/webp，统一 JPEG 体积更小）"""
    return f"{os.path.splitext(name)[0]}.jpg"


def thumb_url(name: str) -> str:
    return (
        f"{settings.MEDIA_URL.rstrip('/')}/{settings.ART_DIR}/{THUMB_DIR}/{quote(thumb_name(name))}"
    )


def ensure_thumb(name: str) -> bool:
    """生成（或复用）一张图的缩略图，返回缩略图是否可用。

    - 缩略图已存在且不旧于原图时直接复用（ms 级开销）；
    - GIF 可能是动图，不生成静态截图缩略图（返回 False，前端回退原图）；
    - 兼容手机照片的 EXIF 旋转（exif_transpose），透明图转白底 RGB。
    """
    src = art_root() / name
    if not src.is_file() or src.suffix.lower() == ".gif":
        return False
    dest = thumbs_root() / thumb_name(name)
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


def _valid_name(name: str) -> bool:
    return bool(name) and os.path.splitext(name)[1].lower() in IMAGE_EXTS


def _valid_cover_url(url: str) -> bool:
    """校验首页封面地址：仅允许本站内置图（/images/art/）或上传图（/media/art/）"""
    if url.startswith("/images/art/"):
        name = url[len("/images/art/"):]
        return _valid_name(name) and name == os.path.basename(name)
    media_prefix = f"{settings.MEDIA_URL.rstrip('/')}/{settings.ART_DIR}/"
    if url.startswith(media_prefix):
        name = unquote(url[len(media_prefix):])
        return _valid_name(name) and name == os.path.basename(name) and (art_root() / name).is_file()
    return False


def build_art_list() -> list[dict]:
    """扫描照片墙目录，按修改时间倒序（新上传的在前）；顺带为存量图补生成缩略图"""
    root = art_root()
    if not root.is_dir():
        return []
    files = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    items = []
    for p in files:
        item = {"file": p.name, "url": art_url(p.name), "thumb": ""}
        if ensure_thumb(p.name):
            item["thumb"] = thumb_url(p.name)
        items.append(item)
    return items


# -------------------- 视图 --------------------


class ArtListView(APIView):
    """GET /api/art/ — 照片墙列表（公开）：扫描 MEDIA_ROOT/art/。"""

    permission_classes = [AllowAny]

    def get(self, request):
        return Response(build_art_list())


class ArtUploadView(APIView):
    """POST /api/art/upload/ — 上传图片（仅博主，multipart 字段名 file）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "缺少文件字段 file"}, status=400)

        name = _safe_upload_name(upload)
        if not _valid_name(name):
            return Response({"detail": f"仅支持图片文件（{IMAGE_EXTS_TEXT}）"}, status=400)

        limit_mb = int(getattr(settings, "ART_UPLOAD_MAX_MB", 10))
        if upload.size > limit_mb * 1024 * 1024:
            return Response({"detail": f"文件过大（上限 {limit_mb}MB）"}, status=413)

        root = art_root()
        try:
            root.mkdir(parents=True, exist_ok=True)
            final_name = _unique_name(root, name)
            with (root / final_name).open("wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)
        except OSError as exc:
            return Response({"detail": f"写入失败：{exc}"}, status=500)

        thumb = thumb_url(final_name) if ensure_thumb(final_name) else ""
        return Response(
            {"ok": True, "image": {"file": final_name, "url": art_url(final_name), "thumb": thumb}},
            status=201,
        )


class ArtDeleteView(APIView):
    """DELETE /api/art/<filename>/ — 删除图片（仅博主）。"""

    permission_classes = [IsAuthenticated]

    def delete(self, request, filename: str):
        denied = require_superuser(request)
        if denied:
            return denied

        name = os.path.basename((filename or "").replace("\\", "/")).strip()
        if not _valid_name(name) or name != filename:
            return Response({"detail": "文件名不合法"}, status=400)

        target = art_root() / name
        if not target.is_file():
            return Response({"detail": "文件不存在"}, status=404)
        try:
            target.unlink()
        except OSError as exc:
            return Response({"detail": f"删除失败：{exc}"}, status=500)
        # 连带删除缩略图（不存在时忽略）
        (thumbs_root() / thumb_name(name)).unlink(missing_ok=True)

        # 被删的若是当前首页封面，一并清空，避免首页展示裂图
        cover = ArtCover.objects.first()
        if cover and cover.image_url == art_url(name):
            cover.image_url = ""
            cover.save(update_fields=["image_url", "updated_at"])
        return Response({"ok": True, "file": name})


class ArtCoverView(APIView):
    """GET /api/art/cover/ — 当前首页封面（公开）；PUT — 设置封面（仅博主，字段 url）。

    PUT 传空串表示清除封面（前端回退到内置默认封面）。
    """

    def get_permissions(self):
        # 读取公开（首页封面所有人可见）；设置需登录（并在视图内二次校验博主身份）
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get(self, request):
        return Response({"url": ArtCover.load().image_url})

    def put(self, request):
        denied = require_superuser(request)
        if denied:
            return denied

        url = str(request.data.get("url") or "").strip()
        if url and not _valid_cover_url(url):
            return Response({"detail": "封面地址不合法（仅支持照片墙内的图片）"}, status=400)

        cover = ArtCover.load()
        cover.image_url = url
        cover.save(update_fields=["image_url", "updated_at"])
        return Response({"ok": True, "url": url})
