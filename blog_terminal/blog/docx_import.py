"""
Word `.docx` 导入：POST /api/blogs/import-docx/（仅博主，multipart 字段 name=file）。

流程：
1. 校验扩展名 / 大小 / zip 结构（条目数、解压后总大小上限，防 zip 炸弹）；
2. docx_structure 预先解析 document.xml + styles.xml + numbering.xml 生成段落计划
   （标题样式 / 自动编号 / 代码块 / 手动视觉标题），再经 mammoth 的
   transform_document 按计划重建段落：标题层级整体下沉一级（Title→h1、
   Heading1/2/3→h2/h3/h4），多级编号保留文本，连续代码段合并为 `<pre><code>`；
   其余列表 / 表格由 mammoth 默认转换；
3. 公式：docx_math 预处理 OMML（Word 原生公式）→ $...$ / $$...$$ 文本，
   前端阅读页由 KaTeX 渲染；MathType / 公式编辑器 3.0 等以 EMF / WMF 预览图
   保存的公式图片，优先用 Pillow（Windows）或本机 soffice / inkscape 转 PNG 导入；
4. 内嵌图片经 convert_image 回调校验真实格式，按现有图片上传命名规则写入
   MEDIA_ROOT/blogs/_drafts/，HTML 中 img src 为 /media/blogs/_drafts/...；
   SVG 等不支持的格式、损坏图片与无法转换的公式图片跳过，HTML 中保留文字占位并计入 warnings；
5. 返回 { ok, html, warnings }；前端再经 preparePastedHtml 清洗后插入编辑器，
   文章保存时由 assets.settle_blog_html 照常归位到 media/blogs/<slug>/。

安全注意：不按 zip 内的原始文件名落盘（图片统一重新命名），避免路径穿越；
文档 XML 与图片均在内存中读取，落盘前用 Pillow 校验真实图片格式。
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import warnings
import zipfile
from pathlib import Path

import mammoth
import mammoth.images
from django.conf import settings
from lxml import etree, html as lxml_html
from PIL import Image, UnidentifiedImageError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .assets import DRAFT_DIR
from .docx_math import prepare_docx_math
from .docx_structure import (
    CODE_STYLE_NAME,
    HEADING_STYLE_NAMES,
    PLAIN_STYLE_NAME,
    analyze_docx,
    transform_mammoth_document,
)
from .music import _safe_upload_name, _unique_name
from .permissions import require_superuser
from .uploads import image_dir_root, image_url

# 声明 MIME 白名单（与编辑器图片上传接受格式一致；SVG 不在内，EMF / WMF 见 METAFILE_MIMES）
MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}

# Pillow 识别出的真实格式 → 扩展名（不信任扩展名 / MIME，防止伪装文件）
FORMAT_TO_EXT = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "GIF": ".gif",
    "WEBP": ".webp",
}

MAX_ZIP_ENTRIES = 2000
MAX_IMAGE_BYTES = 30 * 1024 * 1024  # 单张图片解压后上限，防超大图片耗尽内存
SKIPPED_IMAGE_PLACEHOLDER = "【图片格式不支持或已损坏，已跳过】"
# 公式图片常见格式（MathType / 旧版公式编辑器对象的预览图）：转 PNG 后导入
METAFILE_MIMES = {"image/x-emf", "image/emf", "image/x-wmf", "image/wmf"}
METAFILE_TIMEOUT_SECONDS = 20

# mammoth 标题映射：Word 标题层级整体下沉一级（Title→h1，Heading1→h2…），
# 与站内正文标题 / TOC 层级协调；4 级及以下统一收束到 h4（编辑器仅提供 h1~h4）。
# 前几行是 docx_structure 结构分析生成的内部样式名（标题 / 普通编号段落 / 代码块），
# 其后保留按样式名的兜底映射（结构计划未命中时仍按原样式规则输出）。
STYLE_MAP = "\n".join(
    [
        f"p[style-name='{HEADING_STYLE_NAMES['h1']}'] => h1:fresh",
        f"p[style-name='{HEADING_STYLE_NAMES['h2']}'] => h2:fresh",
        f"p[style-name='{HEADING_STYLE_NAMES['h3']}'] => h3:fresh",
        f"p[style-name='{HEADING_STYLE_NAMES['h4']}'] => h4:fresh",
        f"p[style-name='{PLAIN_STYLE_NAME}'] => p:fresh",
        f"p[style-name='{CODE_STYLE_NAME}'] => pre > code",
        "p[style-name='Title'] => h1:fresh",
        "p[style-name='Heading 1'] => h2:fresh",
        "p[style-name='Heading 2'] => h3:fresh",
        "p[style-name='Heading 3'] => h4:fresh",
        "p[style-name='Heading 4'] => h4:fresh",
        "p[style-name='Heading 5'] => h4:fresh",
        "p[style-name='Heading 6'] => h4:fresh",
        "p[style-name='标题'] => h1:fresh",
        "p[style-name='标题 1'] => h2:fresh",
        "p[style-name='标题 2'] => h3:fresh",
        "p[style-name='标题 3'] => h4:fresh",
        "p[style-name='标题 4'] => h4:fresh",
    ]
)


class EmptyDocxError(ValueError):
    """文档解析后没有任何可用内容（无文字且无图片）"""


def _docx_stem(upload_name: str) -> str:
    """由上传文件名生成图片名前缀：去路径 / 非法字符，限长 40"""
    base = os.path.basename((upload_name or "").replace("\\", "/"))
    stem = os.path.splitext(base)[0]
    stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", stem).strip("-_")[:40]
    return stem or "docx"


def _metafile_suffix(data: bytes) -> str:
    """按魔数区分 EMF / WMF（EMF 头 4 字节 1 且偏移 40 处有 ' EMF'）"""
    if len(data) >= 44 and data[:4] == b"\x01\x00\x00\x00" and data[40:44] == b" EMF":
        return ".emf"
    return ".wmf"


def _wmf_to_emf_windows(data: bytes) -> bytes | None:
    """非 placeable WMF（无 22 字节占位头）在 Windows 下用 GDI 转 EMF

    Pillow 的 WMF 解码器只接受带 placeable 头或 EMF；SetWinMetaFileBits 可以
    按 WMF 内容自动计算边界并输出 EMF 字节。非 Windows 或失败时返回 None。
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        gdi32 = ctypes.windll.gdi32
        gdi32.SetWinMetaFileBits.restype = wt.HANDLE
        gdi32.SetWinMetaFileBits.argtypes = [wt.UINT, ctypes.c_void_p, wt.HDC, ctypes.c_void_p]
        gdi32.GetEnhMetaFileBits.restype = wt.UINT
        gdi32.GetEnhMetaFileBits.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p]
        gdi32.DeleteEnhMetaFile.argtypes = [wt.HANDLE]

        buf = ctypes.create_string_buffer(data)
        hemf = gdi32.SetWinMetaFileBits(len(data), buf, None, None)
        if not hemf:
            return None
        try:
            size = gdi32.GetEnhMetaFileBits(hemf, 0, None)
            if not size:
                return None
            out = ctypes.create_string_buffer(size)
            written = gdi32.GetEnhMetaFileBits(hemf, size, out)
            if not written:
                return None
            return out.raw[:written]
        finally:
            gdi32.DeleteEnhMetaFile(hemf)
    except Exception:  # noqa: BLE001
        return None


def _rasterize_with_pillow(data: bytes) -> bytes | None:
    """Windows 下 Pillow 自带 GDI WMF/EMF 渲染器（Image.core.drawwmf）"""
    if not hasattr(Image.core, "drawwmf"):
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format not in ("WMF", "EMF"):
                return None
            im.load()
            if im.mode != "RGB":
                im = im.convert("RGB")
            out = io.BytesIO()
            im.save(out, format="PNG")
            return out.getvalue()
    except Exception:  # noqa: BLE001
        pass
    # 非 placeable WMF：Pillow 无法直接打开，Windows 下先经 GDI 转 EMF 再渲染
    if _metafile_suffix(data) == ".wmf" and data[:4] != b"\xd7\xcd\xc6\x9a":
        emf = _wmf_to_emf_windows(data)
        if emf is not None:
            return _rasterize_with_pillow(emf)
    return None


def _rasterize_with_external(data: bytes) -> bytes | None:
    """Linux 等无 GDI 环境：尝试本机 LibreOffice / Inkscape 转 PNG（可选依赖）"""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    inkscape = shutil.which("inkscape")
    if not soffice and not inkscape:
        return None
    suffix = _metafile_suffix(data)
    with tempfile.TemporaryDirectory(prefix="docx-math-") as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / f"formula{suffix}"
        src.write_bytes(data)
        if soffice:
            out_png = tmp_path / "formula.png"
            profile = (tmp_path / "lo-profile").as_uri()
            try:
                subprocess.run(
                    [
                        soffice,
                        "--headless",
                        f"-env:UserInstallation={profile}",
                        "--convert-to",
                        "png",
                        "--outdir",
                        str(tmp_path),
                        str(src),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=METAFILE_TIMEOUT_SECONDS,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            if out_png.is_file() and out_png.stat().st_size > 0:
                return out_png.read_bytes()
        if inkscape:
            out_png = tmp_path / "formula-inkscape.png"
            try:
                subprocess.run(
                    [
                        inkscape,
                        str(src),
                        "--export-type=png",
                        f"--export-filename={out_png}",
                        "--export-dpi=192",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=METAFILE_TIMEOUT_SECONDS,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            if out_png.is_file() and out_png.stat().st_size > 0:
                return out_png.read_bytes()
    return None


def _rasterize_metafile(data: bytes) -> bytes | None:
    """EMF / WMF 公式图片转 PNG 字节；失败返回 None（调用方计入警告）"""
    png = _rasterize_with_pillow(data)
    if png is not None:
        return png
    return _rasterize_with_external(data)


class _DocxImageWriter:
    """mammoth convert_image 回调：校验图片、写入草稿区并统计跳过原因。"""

    def __init__(self, upload_name: str, max_images: int):
        self.dir_name = f"{settings.BLOGS_DIR}/{DRAFT_DIR}"
        self.root = image_dir_root(self.dir_name)
        self.stem = _docx_stem(upload_name)
        self.max_images = max(1, max_images)
        self.seen = 0
        self.saved = 0
        self.unsupported = 0
        self.invalid = 0
        self.metafile_failed = 0
        self.overflow = 0
        self.saved_paths: list = []

    def _store(self, data: bytes, ext: str) -> dict[str, str]:
        name = f"{self.stem}-{uuid.uuid4().hex[:8]}{ext}"
        self.root.mkdir(parents=True, exist_ok=True)
        final_name = _unique_name(self.root, name)
        target = self.root / final_name
        target.write_bytes(data)
        self.saved_paths.append(target)
        self.saved += 1
        return {"src": image_url(self.dir_name, final_name)}

    def _read_image_bytes(self, image) -> bytes | None:
        try:
            with image.open() as fileobj:
                data = fileobj.read()
        except Exception:  # noqa: BLE001
            return None
        if len(data) > MAX_IMAGE_BYTES:
            return None
        return data

    def _handle_metafile(self, image) -> dict[str, str]:
        data = self._read_image_bytes(image)
        if data is None:
            self.invalid += 1
            return {"src": ""}
        png = _rasterize_metafile(data)
        if png is None or len(png) > MAX_IMAGE_BYTES:
            self.metafile_failed += 1
            return {"src": ""}
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(png)) as im:
                    fmt = im.format
                    im.verify()
        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ):
            fmt = None
        if fmt != "PNG":
            self.metafile_failed += 1
            return {"src": ""}
        return self._store(png, ".png")

    def __call__(self, image) -> dict[str, str]:
        self.seen += 1
        if self.seen > self.max_images:
            self.overflow += 1
            return {"src": ""}
        content_type = (image.content_type or "").split(";")[0].strip().lower()
        if content_type in METAFILE_MIMES:
            return self._handle_metafile(image)
        if content_type not in MIME_TO_EXT:
            self.unsupported += 1
            return {"src": ""}
        data = self._read_image_bytes(image)
        if data is None:
            self.invalid += 1
            return {"src": ""}
        fmt = None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as im:
                    fmt = im.format
                    im.verify()
        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ):
            fmt = None
        if fmt not in FORMAT_TO_EXT:
            self.invalid += 1
            return {"src": ""}
        return self._store(data, FORMAT_TO_EXT[fmt])

    def warnings(self) -> list[str]:
        out: list[str] = []
        if self.unsupported:
            out.append(
                f"有 {self.unsupported} 张图片格式不受支持（如 SVG），已跳过；"
                "请转为 PNG / JPEG 后手动插入"
            )
        if self.metafile_failed:
            out.append(
                f"有 {self.metafile_failed} 张公式图片（EMF / WMF）无法转换，已跳过；"
                "可在 Word 中转为 PNG 图片后重新插入"
            )
        if self.invalid:
            out.append(f"有 {self.invalid} 张图片无法识别、格式不受支持或体积过大，已跳过")
        if self.overflow:
            out.append(
                f"文档图片超过 {self.max_images} 张上限，超出部分已跳过（{self.overflow} 张）"
            )
        return out

    def cleanup(self) -> None:
        """解析失败 / 文档为空时清理本次已写入的图片"""
        for path in self.saved_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _check_docx_zip(data: bytes) -> str | None:
    """预检 zip 结构（在交给 mammoth 解析前拦截损坏包 / zip 炸弹）；通过返回 None"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile:
        return "文件不是有效的 .docx（无法解压）"
    if len(infos) > MAX_ZIP_ENTRIES:
        return "文档内部文件数量异常，无法导入"
    if "word/document.xml" not in {info.filename for info in infos}:
        return "文件不是有效的 Word .docx 文档"
    limit_mb = int(getattr(settings, "BLOGS_IMPORT_DOCX_MAX_UNZIPPED_MB", 150))
    if sum(info.file_size for info in infos) > limit_mb * 1024 * 1024:
        return f"文档解压后体积过大（上限 {limit_mb}MB）"
    return None


def _replace_skipped_images(html: str) -> str:
    """把 convert_image 返回空 src 的 <img> 替换为文字占位（mammoth 输出 <img src="" />）"""
    if not html or "<img" not in html:
        return html
    try:
        fragment = lxml_html.fragment_fromstring(html, create_parent="div")
    except Exception:  # noqa: BLE001
        return re.sub(
            r'<img\b[^>]*\bsrc=""[^>]*>', SKIPPED_IMAGE_PLACEHOLDER, html, flags=re.IGNORECASE
        )
    changed = False
    for img in list(fragment.xpath(".//img")):
        if (img.get("src") or "").strip():
            continue
        placeholder = etree.Element("span")
        placeholder.text = SKIPPED_IMAGE_PLACEHOLDER
        parent = img.getparent()
        if parent is not None:
            parent.replace(img, placeholder)
            changed = True
    if not changed:
        return html
    return (fragment.text or "") + "".join(
        etree.tostring(child, encoding="unicode", method="html") for child in fragment
    )


def _has_importable_content(html: str) -> bool:
    """导入结果是否含可见文字或图片（空文档 / 仅空白段落视为无内容）"""
    if "<img" in html:
        return True
    try:
        root = lxml_html.fragment_fromstring(html, create_parent="div")
        text = (root.text_content() or "").replace("\xa0", " ").strip()
        return bool(text)
    except Exception:  # noqa: BLE001
        return bool(re.sub(r"<[^>]+>", "", html or "").replace("&nbsp;", " ").strip())


def convert_docx_to_html(data: bytes, upload_name: str) -> tuple[str, list[str]]:
    """解析 .docx 字节为 HTML（图片写入草稿区），返回 (html, warnings)。

    失败时清理已写入的图片并抛出异常（OSError 表示写入失败，其余为解析失败）。
    """
    max_images = int(getattr(settings, "BLOGS_IMPORT_DOCX_MAX_IMAGES", 50))
    writer = _DocxImageWriter(upload_name, max_images)
    math_warnings: list[str] = []
    try:
        # OMML 公式预处理只做增强：失败时按原文档继续，mammoth 会忽略公式
        try:
            prepared = prepare_docx_math(data)
            data = prepared.data
            math_warnings = prepared.warnings
        except Exception:  # noqa: BLE001
            math_warnings = ["Word 公式解析失败，公式可能未导入"]
        # 结构分析只做增强：失败（如文档 XML 损坏）时降级为 mammoth 默认转换
        try:
            analysis = analyze_docx(data)
        except Exception:  # noqa: BLE001
            analysis = None
        transform = None
        if analysis is not None:
            transform = lambda document: transform_mammoth_document(document, analysis)
        result = mammoth.convert_to_html(
            io.BytesIO(data),
            convert_image=mammoth.images.img_element(writer),
            style_map=STYLE_MAP,
            transform_document=transform,
        )
        html = _replace_skipped_images(result.value or "")
    except Exception:
        writer.cleanup()
        raise
    if not _has_importable_content(html):
        writer.cleanup()
        raise EmptyDocxError("文档内容为空")
    return html, math_warnings + writer.warnings()


class BlogDocxImportView(APIView):
    """POST /api/blogs/import-docx/ — 导入 Word .docx（仅博主，multipart 字段 file）

    响应：{ ok, html, warnings }；html 中图片 URL 已指向 /media/blogs/_drafts/...，
    前端经 preparePastedHtml 清洗后插入编辑器，保存文章时照常归位到 media/blogs/<slug>/。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "缺少文件字段 file"}, status=400)

        name = _safe_upload_name(upload)
        if not name or os.path.splitext(name)[1].lower() != ".docx":
            return Response(
                {"detail": "仅支持 .docx 文件（旧版 .doc 请先在 Word 中另存为 .docx）"},
                status=400,
            )

        max_mb = int(getattr(settings, "BLOGS_IMPORT_DOCX_MAX_MB", 20))
        if (getattr(upload, "size", 0) or 0) > max_mb * 1024 * 1024:
            return Response({"detail": f"文件过大（上限 {max_mb}MB）"}, status=413)
        data = upload.read()
        if len(data) > max_mb * 1024 * 1024:
            return Response({"detail": f"文件过大（上限 {max_mb}MB）"}, status=413)

        zip_err = _check_docx_zip(data)
        if zip_err:
            return Response({"detail": zip_err}, status=400)

        try:
            html, doc_warnings = convert_docx_to_html(data, name)
        except EmptyDocxError:
            return Response({"detail": "文档内容为空，未解析到可用正文"}, status=400)
        except OSError as exc:
            return Response({"detail": f"写入图片失败：{exc}"}, status=500)
        except Exception as exc:  # noqa: BLE001
            return Response(
                {"detail": f"文档解析失败，请确认文件为有效的 .docx（{type(exc).__name__}）"},
                status=400,
            )
        return Response({"ok": True, "html": html, "warnings": doc_warnings})
