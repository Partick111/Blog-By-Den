"""
图片上传通用模块（生活记录配图 / 编辑器插图）：POST 仅博主，multipart 字段名 file。

存储与访问（与 art.py / music.py 同模式）：
- 文件落在 MEDIA_ROOT/<子目录>/，URL 为 /media/<子目录>/<file>
- 开发：DEBUG=True 时 Django 直接 serve media，Vite dev 代理 /media 转发到后端
- 生产：Nginx alias 提供静态文件，daphne 不参与

目录规划（统一在 MEDIA_ROOT 下按用途分目录）：
- music/  音乐文件（music.py 扫描出歌单）
- art/    照片墙上传图（art.py 扫描出照片墙列表）
- life/   生活记录配图（URL 写入 LifeRecord.images）
- blogs/  编辑器插图（文章正文 / 关于页 TinyMCE；URL 内嵌在 HTML 中）

注意：已上传图片的 URL 已存入数据库（生活记录 images / 文章 content / 首页封面），
改目录名会造成存量链接 404，需配套数据迁移，通常不值得。
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .art import IMAGE_EXTS, IMAGE_EXTS_TEXT
from .assets import DRAFT_DIR
from .music import _safe_upload_name, _unique_name
from .permissions import require_superuser


def image_dir_root(dir_name: str) -> Path:
    return Path(settings.MEDIA_ROOT) / dir_name


def image_url(dir_name: str, name: str) -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{dir_name}/{quote(name)}"


class ImageUploadView(APIView):
    """图片上传基类：子类指定目录名、大小上限（settings 属性名）与可选二级目录。"""

    permission_classes = [IsAuthenticated]
    dir_setting = ""
    max_mb_setting = ""
    sub_dir = ""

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

        return Response(
            {"ok": True, "image": {"file": final_name, "url": image_url(dir_name, final_name)}},
            status=201,
        )


class LifeImageUploadView(ImageUploadView):
    """POST /api/life/upload/ — 生活记录配图（存 MEDIA_ROOT/life/）。"""

    dir_setting = "LIFE_DIR"
    max_mb_setting = "LIFE_UPLOAD_MAX_MB"


class BlogImageUploadView(ImageUploadView):
    """POST /api/blogs/upload/ — 编辑器插图（文章正文 / 关于页）。

    先落 media/blogs/_drafts/ 临时区；文章保存时由 assets.settle_blog_html
    归位到 media/blogs/<slug>/（关于页归位到 _about/），库里只存最终 URL。
    """

    dir_setting = "BLOGS_DIR"
    max_mb_setting = "BLOGS_UPLOAD_MAX_MB"
    sub_dir = DRAFT_DIR
