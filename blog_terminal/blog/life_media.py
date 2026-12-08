"""
生活记录配图上传：POST /api/life/upload/（仅博主，multipart 字段名 file）。

存储与访问（与 art.py 同模式）：
- 文件落在 MEDIA_ROOT/<LIFE_DIR>/（默认 media/life/），URL 为 /media/life/<file>
- 开发：DEBUG=True 时 Django 直接 serve media，Vite dev 代理 /media 转发到后端
- 生产：Nginx alias 提供静态文件（deploy/nginx.conf.example），daphne 不参与

与照片墙分开目录：生活记录配图只随记录展示，不进入照片墙列表；
记录本身（含 images URL 数组）由 content.py 的生活记录接口维护。
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .art import IMAGE_EXTS, IMAGE_EXTS_TEXT
from .music import _safe_upload_name, _unique_name
from .views import _require_superuser


def life_image_root() -> Path:
    return Path(settings.MEDIA_ROOT) / settings.LIFE_DIR


def life_image_url(name: str) -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{settings.LIFE_DIR}/{quote(name)}"


class LifeImageUploadView(APIView):
    """POST /api/life/upload/ — 上传生活记录配图（仅博主，multipart 字段名 file）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        denied = _require_superuser(request)
        if denied:
            return denied

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "缺少文件字段 file"}, status=400)

        name = _safe_upload_name(upload)
        ext = os.path.splitext(name)[1].lower()
        if not name or ext not in IMAGE_EXTS:
            return Response({"detail": f"仅支持图片文件（{IMAGE_EXTS_TEXT}）"}, status=400)

        limit_mb = int(getattr(settings, "LIFE_UPLOAD_MAX_MB", 10))
        if upload.size > limit_mb * 1024 * 1024:
            return Response({"detail": f"文件过大（上限 {limit_mb}MB）"}, status=413)

        root = life_image_root()
        try:
            root.mkdir(parents=True, exist_ok=True)
            final_name = _unique_name(root, name)
            with (root / final_name).open("wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)
        except OSError as exc:
            return Response({"detail": f"写入失败：{exc}"}, status=500)

        return Response(
            {"ok": True, "image": {"file": final_name, "url": life_image_url(final_name)}},
            status=201,
        )
