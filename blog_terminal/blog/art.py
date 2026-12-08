"""
照片墙图片管理：列表（公开） / 上传 / 删除（仅博主）。

存储与访问（与 music.py 同模式）：
- 文件落在 MEDIA_ROOT/<ART_DIR>/（默认 media/art/），URL 为 /media/art/<file>
- 开发：DEBUG=True 时 Django 直接 serve media，Vite dev 代理 /media 转发到后端
- 生产：Nginx alias 提供静态文件（deploy/nginx.conf.example），daphne 不参与

前端使用：首页 art 卡片点击打开全屏照片墙（ArtWallModal），
服务端图片与本在 site-content 登记的 public 图片合并展示。
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .music import _safe_upload_name, _unique_name
from .views import _require_superuser

# 允许的图片扩展名（不含 svg：SVG 可内嵌脚本，静态直出存在 XSS 风险）
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
IMAGE_EXTS_TEXT = "jpg / png / webp / gif"


def art_root() -> Path:
    return Path(settings.MEDIA_ROOT) / settings.ART_DIR


def art_url(name: str) -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{settings.ART_DIR}/{quote(name)}"


def _valid_name(name: str) -> bool:
    return bool(name) and os.path.splitext(name)[1].lower() in IMAGE_EXTS


def build_art_list() -> list[dict]:
    """扫描照片墙目录，按修改时间倒序（新上传的在前）"""
    root = art_root()
    if not root.is_dir():
        return []
    files = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"file": p.name, "url": art_url(p.name)} for p in files]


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
        denied = _require_superuser(request)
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

        return Response(
            {"ok": True, "image": {"file": final_name, "url": art_url(final_name)}},
            status=201,
        )


class ArtDeleteView(APIView):
    """DELETE /api/art/<filename>/ — 删除图片（仅博主）。"""

    permission_classes = [IsAuthenticated]

    def delete(self, request, filename: str):
        denied = _require_superuser(request)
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
        return Response({"ok": True, "file": name})
