"""
文章图片资产归位：每篇文章一个目录 media/blogs/<slug>/。

组织方式：
- 编辑器上传（POST /api/blogs/upload/）先落 _drafts/ 临时区（新建文章时 slug 尚未生成）；
- 文章发布 / 编辑保存时，把正文与封面引用的本站图片「归位」到 media/blogs/<slug>/，
  并重写将要入库的 URL（封面字段与正文 HTML）；
- 关于页编辑器插图归位到 _about/（该页没有 slug）；
- 删除文章时连带删除其图片目录（remove_blog_folder）；
- 只处理 MEDIA_URL + BLOGS_DIR 前缀，照片墙 /media/art/、生活记录 /media/life/ 等不受影响。

边界：
- 引用已是目标目录的图片 → 不动（重复保存幂等）；
- 文件不存在（外链 / 已删 / 跨文章复用已被先保存者移走）→ 保留原 URL；
- 目标目录已有同名文件 → 自动改号（_unique_name）并重写 URL。
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from urllib.parse import quote, unquote

from django.conf import settings

from .music import _unique_name

# 编辑器上传的临时落点（保存文章时归位到 <slug>/）
DRAFT_DIR = "_drafts"
# 关于页插图目录（该页无 slug 概念）
ABOUT_DIR = "_about"

# 合法目录名：文章 slug（小写字母 / 数字 / 连字符）与内部目录（下划线开头）
_FOLDER_RE = re.compile(r"[A-Za-z0-9_-]{1,200}")


def blog_assets_root() -> Path:
    return Path(settings.MEDIA_ROOT) / settings.BLOGS_DIR


def blog_assets_prefix() -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{settings.BLOGS_DIR}/"


def _move_into_folder(rel: str, folder: str) -> str | None:
    """把 media/blogs/<rel> 文件移入 media/blogs/<folder>/（rel 为 URL 编码的相对路径）。

    返回新的相对路径（含 folder 前缀，文件名重新 quote）；无需 / 无法移动时返回 None。
    """
    decoded = unquote(rel)
    if not decoded or decoded.startswith("/") or ".." in decoded.split("/"):
        return None
    sub, _, name = decoded.rpartition("/")
    if sub == folder:
        return None  # 已在目标目录
    src = blog_assets_root() / decoded
    if not src.is_file():
        return None  # 外链 / 已删 / 被先保存的文章移动过
    dest_dir = blog_assets_root() / folder
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_name = _unique_name(dest_dir, name)
        shutil.move(str(src), str(dest_dir / final_name))
    except OSError:
        return None
    return f"{folder}/{final_name}"


def settle_blog_url(url: str, folder: str) -> str:
    """单个本站图片 URL 归位到 media/blogs/<folder>/（封面等单值字段用）。

    非本站 blogs 前缀 / 目录名不合法 / 文件不存在时原样返回。
    """
    if not url or not _FOLDER_RE.fullmatch(folder or ""):
        return url
    prefix = blog_assets_prefix()
    if not url.startswith(prefix):
        return url
    new_rel = _move_into_folder(url[len(prefix):], folder)
    return prefix + quote(new_rel) if new_rel else url


def settle_blog_html(html: str, folder: str) -> str:
    """正文 HTML 中引用的本站图片全部归位到 media/blogs/<folder>/ 并重写 URL。"""
    if not html or not _FOLDER_RE.fullmatch(folder or ""):
        return html
    prefix = blog_assets_prefix()
    if prefix not in html:
        return html

    # 匹配 <prefix> 后到引号 / 空白 / 括号为止的相对路径（URL 已 quote，文件名里不会出现裸括号）
    pattern = re.compile(re.escape(prefix) + r"([^\"'\s<>()]+)")

    def repl(matched: re.Match) -> str:
        new_rel = _move_into_folder(matched.group(1), folder)
        return prefix + quote(new_rel) if new_rel else matched.group(0)

    return pattern.sub(repl, html)


def remove_blog_folder(folder: str) -> None:
    """删除一篇文章的图片目录（仅常规目录名；_drafts / _about 等内部目录不受影响）。"""
    if not folder or not _FOLDER_RE.fullmatch(folder) or folder.startswith("_"):
        return
    shutil.rmtree(blog_assets_root() / folder, ignore_errors=True)
