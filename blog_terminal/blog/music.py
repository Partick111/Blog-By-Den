"""
音乐文件管理：歌单列表（公开） / 上传 / 删除（仅博主）。

存储与访问：
- 文件落在 MEDIA_ROOT/<MUSIC_DIR>/（默认 media/music/），URL 为 /media/music/<file>
- 开发：DEBUG=True 时 Django 直接 serve media，Vite dev 代理 /media 转发到后端
- 生产：Nginx alias 提供静态文件（deploy/nginx.conf.example），daphne 不参与

元信息：ID3v2（TIT2/TPE1）> ID3v1 > 文件名 "艺术家 - 歌名"，与前端 vite music-dir 插件保持一致。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .permissions import require_superuser

# 允许的音频扩展名（与 vite.config.ts 的 music-dir 插件一致）
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".oga", ".wav", ".flac"}
AUDIO_EXTS_TEXT = "mp3 / m4a / aac / ogg / wav / flac"


def music_root() -> Path:
    return Path(settings.MEDIA_ROOT) / settings.MUSIC_DIR


def track_url(name: str) -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{settings.MUSIC_DIR}/{quote(name)}"


# -------------------- ID3 元信息解析（零依赖精简版） --------------------


def _syncsafe(buf: bytes, offset: int) -> int:
    return (
        ((buf[offset] & 0x7F) << 21)
        | ((buf[offset + 1] & 0x7F) << 14)
        | ((buf[offset + 2] & 0x7F) << 7)
        | (buf[offset + 3] & 0x7F)
    )


def _decode_id3_text(buf: bytes) -> str:
    """ID3v2 文本帧解码（首字节编码：0=latin1 1=utf16(BOM) 2=utf16be 3=utf8）"""
    if len(buf) < 2:
        return ""
    encoding, body = buf[0], buf[1:]
    if encoding == 0:
        text = body.decode("latin-1", "ignore")
    elif encoding == 1:
        if len(body) >= 2 and body[0] == 0xFE and body[1] == 0xFF:
            text = body[2:].decode("utf-16-be", "ignore")
        elif len(body) >= 2 and body[0] == 0xFF and body[1] == 0xFE:
            text = body[2:].decode("utf-16-le", "ignore")
        else:
            text = body.decode("utf-16-le", "ignore")
    elif encoding == 2:
        text = body.decode("utf-16-be", "ignore")
    else:
        text = body.decode("utf-8", "ignore")
    return text.replace("\ufeff", "").split("\x00")[0].strip()


def _parse_id3v2(head: bytes) -> dict[str, str]:
    """解析 ID3v2 头（TIT2 标题 / TPE1 艺术家）"""
    result: dict[str, str] = {}
    if len(head) < 10 or head[:3] != b"ID3":
        return result
    major = head[3]
    flags = head[5]
    size = _syncsafe(head, 6)
    pos = 10

    # 扩展头（跳过）
    if flags & 0x40 and pos + 4 <= len(head):
        if major >= 4:
            pos += _syncsafe(head, pos)
        else:
            pos += 4 + int.from_bytes(head[pos:pos + 4], "big")

    end = min(10 + size, len(head))
    while pos + 10 <= end:
        frame_id = head[pos:pos + 4].decode("latin-1", "ignore")
        if not re.fullmatch(r"[A-Z0-9]{4}", frame_id):
            break
        frame_size = (
            _syncsafe(head, pos + 4) if major >= 4 else int.from_bytes(head[pos + 4:pos + 8], "big")
        )
        frame_start = pos + 10
        if frame_size <= 0 or frame_start + frame_size > end:
            break
        if frame_id in ("TIT2", "TPE1"):
            text = _decode_id3_text(head[frame_start:frame_start + frame_size])
            if text:
                result["title" if frame_id == "TIT2" else "artist"] = text
        pos = frame_start + frame_size
    return result


def _parse_id3v1(tag: bytes) -> dict[str, str]:
    """解析 ID3v1 尾标签（最后 128 字节，"TAG" 开头）"""
    result: dict[str, str] = {}
    if len(tag) < 128 or tag[:3] != b"TAG":
        return result

    def clean(chunk: bytes) -> str:
        return chunk.decode("latin-1", "ignore").split("\x00")[0].strip()

    title = clean(tag[3:33])
    artist = clean(tag[33:63])
    if title:
        result["title"] = title
    if artist:
        result["artist"] = artist
    return result


def _from_filename(name: str) -> tuple[str, str]:
    """文件名兜底解析："Artist - Title.ext" → (title, artist)"""
    base = os.path.splitext(name)[0]
    matched = re.match(r"^(.+?)\s+-\s+(.+)$", base)
    if matched:
        return matched.group(2).strip(), matched.group(1).strip()
    return base.strip(), ""


def _read_meta(path: Path) -> tuple[str, str]:
    """读取单个音频文件的标题 / 艺术家（ID3v2 > ID3v1 > 文件名）"""
    fallback_title, fallback_artist = _from_filename(path.name)
    title = ""
    artist = ""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            head = fh.read(min(size, 256 * 1024))
            v2 = _parse_id3v2(head)
            v1: dict[str, str] = {}
            if size > 128:
                fh.seek(-128, os.SEEK_END)
                v1 = _parse_id3v1(fh.read(128))
        title = v2.get("title") or v1.get("title") or ""
        artist = v2.get("artist") or v1.get("artist") or ""
    except OSError:
        pass  # 解析失败时仅用文件名
    return (
        title or fallback_title or path.name,
        artist or fallback_artist or "未知艺术家",
    )


# -------------------- 歌单扫描 --------------------


def build_track_list() -> list[dict]:
    root = music_root()
    if not root.is_dir():
        return []
    files = sorted(
        (p for p in root.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS),
        key=lambda p: p.name,
    )
    tracks = []
    for item in files:
        title, artist = _read_meta(item)
        tracks.append(
            {
                "file": item.name,
                "url": track_url(item.name),
                "title": title,
                "artist": artist,
            }
        )
    return tracks


def _unique_name(root: Path, name: str) -> str:
    """重名时追加序号：song.mp3 → song (1).mp3"""
    stem, ext = os.path.splitext(name)
    candidate = name
    n = 1
    while (root / candidate).exists():
        candidate = f"{stem} ({n}){ext}"
        n += 1
    return candidate


def _safe_upload_name(upload) -> str:
    """取 basename 并校验扩展名白名单（防路径穿越 / 非法类型）"""
    raw = (upload.name or "").replace("\\", "/")
    return os.path.basename(raw).strip()


# -------------------- 视图 --------------------


class MusicListView(APIView):
    """GET /api/music/ — 歌单（公开）：扫描 MEDIA_ROOT/music/。"""

    permission_classes = [AllowAny]

    def get(self, request):
        return Response(build_track_list())


class MusicUploadView(APIView):
    """POST /api/music/upload/ — 上传音频（仅博主，multipart 字段名 file）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "缺少文件字段 file"}, status=400)

        name = _safe_upload_name(upload)
        ext = os.path.splitext(name)[1].lower()
        if not name or ext not in AUDIO_EXTS:
            return Response({"detail": f"仅支持音频文件（{AUDIO_EXTS_TEXT}）"}, status=400)

        limit_mb = int(getattr(settings, "MUSIC_UPLOAD_MAX_MB", 100))
        if upload.size > limit_mb * 1024 * 1024:
            return Response({"detail": f"文件过大（上限 {limit_mb}MB）"}, status=413)

        root = music_root()
        try:
            root.mkdir(parents=True, exist_ok=True)
            final_name = _unique_name(root, name)
            with (root / final_name).open("wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)
        except OSError as exc:
            return Response({"detail": f"写入失败：{exc}"}, status=500)

        title, artist = _read_meta(root / final_name)
        return Response(
            {
                "ok": True,
                "track": {
                    "file": final_name,
                    "url": track_url(final_name),
                    "title": title,
                    "artist": artist,
                },
            },
            status=201,
        )


class MusicDeleteView(APIView):
    """DELETE /api/music/<filename>/ — 删除音频（仅博主）。"""

    permission_classes = [IsAuthenticated]

    def delete(self, request, filename: str):
        denied = require_superuser(request)
        if denied:
            return denied

        name = os.path.basename((filename or "").replace("\\", "/")).strip()
        ext = os.path.splitext(name)[1].lower()
        if not name or name != filename or ext not in AUDIO_EXTS:
            return Response({"detail": "文件名不合法"}, status=400)

        target = music_root() / name
        if not target.is_file():
            return Response({"detail": "文件不存在"}, status=404)
        try:
            target.unlink()
        except OSError as exc:
            return Response({"detail": f"删除失败：{exc}"}, status=500)
        return Response({"ok": True, "file": name})
