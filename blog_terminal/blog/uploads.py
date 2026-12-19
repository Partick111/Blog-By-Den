"""
图片上传通用模块（生活记录配图 / 编辑器插图）：POST 仅博主，multipart 字段名 file。

存储与访问（与 art.py / music.py 同模式）：
- 文件落在 MEDIA_ROOT/<子目录>/，URL 为 /media/<子目录>/<file>
- 开发：DEBUG=True 时 Django 直接 serve media，Vite dev 代理 /media 转发到后端
- 生产：Nginx alias 提供静态文件，daphne 不参与

目录规划（统一在 MEDIA_ROOT 下按用途分目录）：
- music/  音乐文件（music.py 扫描出歌单）
- art/    照片墙上传图（art.py 扫描出照片墙列表；thumbs/ 存 Pillow 缩略图）
- life/   生活记录配图（URL 写入 LifeRecord.images；thumbs/ 存 Pillow 缩略图）
- blogs/  编辑器插图（文章正文 / 关于页 TinyMCE；URL 内嵌在 HTML 中，不生成缩略图）

生活记录配图生命周期（含缩略图）：
- 编辑记录移除配图 / 删除记录时由 purge_unused_life_images 清理不再被任何记录引用的文件；
- 弹窗内移除刚上传的图 / 取消未保存时由 POST /api/life/cleanup/ 即时回收；
- 浏览器异常关闭等遗留的孤儿文件用 cleanup_orphan_life_images 管理命令兜底清扫。

注意：已上传图片的 URL 已存入数据库（生活记录 images / 文章 content / 首页封面），
改目录名会造成存量链接 404，需配套数据迁移，通常不值得。
"""
from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote, unquote

from django.conf import settings
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .art import IMAGE_EXTS, IMAGE_EXTS_TEXT
from .assets import DRAFT_DIR
from .models import LifeRecord
from .music import _safe_upload_name, _unique_name
from .permissions import require_superuser
from .thumbnails import THUMB_DIR, ensure_thumbnail, thumb_name
from .thumbnails import thumb_url as media_thumb_url

logger = logging.getLogger(__name__)


def image_dir_root(dir_name: str) -> Path:
    return Path(settings.MEDIA_ROOT) / dir_name


def image_url(dir_name: str, name: str) -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{dir_name}/{quote(name)}"


def life_root() -> Path:
    return image_dir_root(settings.LIFE_DIR)


def _valid_life_name(name: str) -> bool:
    """生活记录配图文件名是否合法：平铺（无路径分隔符）且扩展名在白名单内。"""
    return (
        bool(name)
        and "/" not in name
        and "\\" not in name
        and os.path.splitext(name)[1].lower() in IMAGE_EXTS
    )


def life_image_name(url: str) -> str:
    """生活记录配图 URL → 文件名（仅 media/<LIFE_DIR>/ 下的合法平铺图片，否则返回空串）。"""
    if not isinstance(url, str):
        return ""
    prefix = f"{settings.MEDIA_URL.rstrip('/')}/{settings.LIFE_DIR}/"
    if not url.startswith(prefix):
        return ""
    name = unquote(url[len(prefix):])
    return name if _valid_life_name(name) else ""


def life_image_thumb(url: str) -> str:
    """由生活记录配图 URL 取缩略图地址（仅处理 media/<LIFE_DIR>/ 下的原图）。

    - 上传接口保存前已生成缩略图；存量记录首次列表时按需补生成；
    - 内置静态图（/images/...）或其他地址返回空串，由前端回退原图；
    - GIF / 文件不存在 / 生成失败同样返回空串。
    """
    name = life_image_name(url)
    if not name:
        return ""
    if not ensure_thumbnail(life_root(), name):
        return ""
    return media_thumb_url(settings.LIFE_DIR, name)


def referenced_life_image_names() -> set[str]:
    """全部生活记录当前引用的本站配图文件名集合（已解码，兼容 URL 编码差异）。"""
    names: set[str] = set()
    for images in LifeRecord.objects.values_list("images", flat=True):
        if not isinstance(images, list):
            continue
        for url in images:
            name = life_image_name(url)
            if name:
                names.add(name)
    return names


def _unlink_quietly(path: Path) -> bool:
    """删除单个文件：实际删除返回 True；不存在 / 失败返回 False（失败仅记录警告，不抛出）。"""
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        logger.warning("生活记录配图文件删除失败：%s", path, exc_info=True)
        return False


def delete_life_image(name: str, keep: Iterable[str] = frozenset()) -> bool:
    """删除 media/<LIFE_DIR>/ 下的一张原图及对应缩略图（不存在的文件忽略）。

    - 只接受合法平铺文件名（防路径穿越）；
    - keep 为仍需保留引用的文件名集合：若其中还有原图映射到同一缩略图
      （如 a.png 与 a.jpg 共用 thumbs/a.jpg），则保留缩略图，只删原图；
    - 返回是否实际删除了文件（原图 / 缩略图至少其一；两者本就不存在时为 False）。
    """
    if not _valid_life_name(name):
        return False
    root = life_root()
    removed = _unlink_quietly(root / name)
    thumb = thumb_name(name)
    if not any(thumb_name(other) == thumb for other in keep):
        removed = _unlink_quietly(root / THUMB_DIR / thumb) or removed
    return removed


def purge_unused_life_images(urls: Iterable[str]) -> list[str]:
    """删除候选配图中已不被任何生活记录引用的文件（原图 + 缩略图），返回被删文件名。

    用于：编辑 / 删除记录后清理被移除的配图；弹窗取消 / 移除时即时回收未保存的上传。
    安全边界：仅处理 media/<LIFE_DIR>/ 下的合法图片；任意记录仍引用的文件一律保留；
    重复调用幂等；IO 失败仅记录警告，不影响主请求。
    """
    candidates = {life_image_name(url) for url in urls} - {""}
    if not candidates:
        return []
    in_use = referenced_life_image_names()
    removed: list[str] = []
    for name in sorted(candidates - in_use):
        if delete_life_image(name, keep=in_use):
            removed.append(name)
    return removed


class ImageUploadView(APIView):
    """图片上传基类：子类指定目录名、大小上限（settings 属性名）与可选二级目录。"""

    permission_classes = [IsAuthenticated]
    dir_setting = ""
    max_mb_setting = ""
    sub_dir = ""
    # 是否生成缩略图并在响应中附带 thumb（生活记录配图用；编辑器插图不生成）
    with_thumb = False

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "缺少文件字段 file"}, status=400)

        name = _safe_upload_name(upload)
        ext = os.path.splitext(name)[1].lower()
        if not name or ext not in IMAGE_EXTS:
            return Response({"detail": f"仅支持图片文件（{IMAGE_EXTS_TEXT}）"}, status=400)

        # 唯一文件名：编辑器粘贴的截图重名率高（每次都是 mceclip0.png / mceclip1.png…），
        # 临时区保存后会被清空，同名再次可用 → 新图与历史缓存共用同一 URL，
        # 在 Nginx expires 7d / 浏览器缓存下会直接显示旧图（表现为「插入的图片变成另一张图」）。
        # 保留原名前缀以便排查，尾部追加随机短 id 保证 URL 永不复用。
        stem = os.path.splitext(name)[0][:60]
        name = f"{stem}-{uuid.uuid4().hex[:8]}{ext}"

        max_mb = int(getattr(settings, self.max_mb_setting, 10))
        if upload.size > max_mb * 1024 * 1024:
            return Response({"detail": f"文件过大（上限 {max_mb}MB）"}, status=413)

        dir_name = getattr(settings, self.dir_setting)
        if self.sub_dir:
            dir_name = f"{dir_name}/{self.sub_dir}"
        root = image_dir_root(dir_name)
        try:
            root.mkdir(parents=True, exist_ok=True)
            final_name = _unique_name(root, name)
            with (root / final_name).open("wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)
        except OSError as exc:
            return Response({"detail": f"写入失败：{exc}"}, status=500)

        image = {"file": final_name, "url": image_url(dir_name, final_name)}
        if self.with_thumb:
            image["thumb"] = (
                media_thumb_url(dir_name, final_name)
                if ensure_thumbnail(root, final_name)
                else ""
            )
        return Response({"ok": True, "image": image}, status=201)


class LifeImageUploadView(ImageUploadView):
    """POST /api/life/upload/ — 生活记录配图（存 MEDIA_ROOT/life/，同时生成缩略图）。"""

    dir_setting = "LIFE_DIR"
    max_mb_setting = "LIFE_UPLOAD_MAX_MB"
    with_thumb = True


class LifeImageCleanupView(APIView):
    """POST /api/life/cleanup/ — 清理未被任何记录引用的生活记录配图（仅博主）。

    请求体：{images: [url, ...]}。用于弹窗内移除刚上传的图 / 取消未保存时即时回收，
    以及保存 / 删除记录后的兜底清理：只删不在任何 LifeRecord.images 中的
    media/<LIFE_DIR>/ 文件（含缩略图），其余地址忽略，重复调用幂等。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        payload = request.data if isinstance(request.data, dict) else {}
        images = payload.get("images")
        if not isinstance(images, list):
            return Response({"detail": "images 需为数组"}, status=400)
        return Response({"ok": True, "deleted": purge_unused_life_images(images)})


class BlogImageUploadView(ImageUploadView):
    """POST /api/blogs/upload/ — 编辑器插图（文章正文 / 关于页）。

    先落 media/blogs/_drafts/ 临时区；文章保存时由 assets.settle_blog_html
    归位到 media/blogs/<slug>/（关于页归位到 _about/），库里只存最终 URL。
    """

    dir_setting = "BLOGS_DIR"
    max_mb_setting = "BLOGS_UPLOAD_MAX_MB"
    sub_dir = DRAFT_DIR
