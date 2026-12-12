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
- 引用其他文章目录的图片 → 复制一份独立副本进当前文章目录并重写 URL：
  既不搬走源文章的图，也不与其共享文件，删除任一方都互不影响；
- 文件不存在（外链 / 已删 / 被先保存者移走）→ 保留原 URL；
- 目标目录已有同名文件 → 自动改号（_unique_name）并重写 URL；
- 同一请求内封面与正文引用同一张图：共用 moves 缓存只搬一次，两处 URL 同步重写。
"""
from __future__ import annotations

import logging
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

from django.conf import settings

from .music import _unique_name

logger = logging.getLogger(__name__)

# 编辑器上传的临时落点（保存文章时归位到 <slug>/）
DRAFT_DIR = "_drafts"
# 关于页插图目录（该页无 slug 概念）
ABOUT_DIR = "_about"
# 删除文章时的图片备份目录（<slug>-<时间戳>.tar.gz）
BACKUP_DIR = "_backup"

# 合法目录名：文章 slug（小写字母 / 数字 / 连字符）与内部目录（下划线开头）
_FOLDER_RE = re.compile(r"[A-Za-z0-9_-]{1,200}")


def blog_assets_root() -> Path:
    return Path(settings.MEDIA_ROOT) / settings.BLOGS_DIR


def blog_assets_prefix() -> str:
    return f"{settings.MEDIA_URL.rstrip('/')}/{settings.BLOGS_DIR}/"


def _settle_into_folder(rel: str, folder: str) -> str | None:
    """把引用中的图片归位到 media/blogs/<folder>/（rel 为 URL 编码的相对路径）。

    按来源区分处理：
    - _drafts/<name>（平铺临时区）/ _drafts/<folder>/<name>（本文章草稿迁移目录）
      → 移动（临时区用完即清）；
    - 其他文章目录（复制正文 / 跨文章引用）→ 复制独立副本，保留源文章的文件，
      此后删除任一方都互不影响；
    - 已在目标目录 / 他人临时区 / 文件不存在 → 不动，返回 None。
    返回新的相对路径（含 folder 前缀，文件名重新 quote）；无需 / 无法处理时返回 None。
    """
    decoded = unquote(rel)
    if not decoded or decoded.startswith("/") or ".." in decoded.split("/"):
        return None
    sub, _, name = decoded.rpartition("/")
    if sub == folder:
        return None  # 已在目标目录
    draft_prefix = f"{DRAFT_DIR}/"
    from_drafts = decoded.startswith(draft_prefix)
    if from_drafts:
        draft_sub = sub[len(draft_prefix):] if sub.startswith(draft_prefix) else ""
        if draft_sub and draft_sub != folder:
            return None  # _drafts/<其他目录>/：不属于本文章的临时区
    src = blog_assets_root() / decoded
    if not src.is_file():
        return None  # 外链 / 已删 / 被先保存的文章移动过
    dest_dir = blog_assets_root() / folder
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_name = _unique_name(dest_dir, name)
        if from_drafts:
            shutil.move(str(src), str(dest_dir / final_name))
        else:
            shutil.copy2(src, dest_dir / final_name)  # 跨文章引用：独立副本，不搬源文件
    except OSError:
        return None
    return f"{folder}/{final_name}"


def settle_blog_url(
    url: str, folder: str, moves: dict[str, str | None] | None = None
) -> str:
    """单个本站图片 URL 归位到 media/blogs/<folder>/（封面等单值字段用）。

    非本站 blogs 前缀 / 目录名不合法 / 文件不存在时原样返回。
    moves 为同一保存请求内共享的「原相对路径 → 新相对路径」缓存：
    同一源文件只搬移一次，后续引用（封面 / 正文重复引用）直接复用结果，
    避免先处理的一方搬走文件后，另一方因找不到源文件而保留失效 URL。
    """
    if not url or not _FOLDER_RE.fullmatch(folder or ""):
        return url
    prefix = blog_assets_prefix()
    if not url.startswith(prefix):
        return url
    rel = url[len(prefix):]
    if moves is not None and rel in moves:
        new_rel = moves[rel]
    else:
        new_rel = _settle_into_folder(rel, folder)
        if moves is not None:
            moves[rel] = new_rel
    return prefix + quote(new_rel) if new_rel else url


def settle_blog_html(
    html: str, folder: str, moves: dict[str, str | None] | None = None
) -> str:
    """正文 HTML 中引用的本站图片全部归位到 media/blogs/<folder>/ 并重写 URL。"""
    if not html or not _FOLDER_RE.fullmatch(folder or ""):
        return html
    prefix = blog_assets_prefix()
    if prefix not in html:
        return html

    # 匹配 <prefix> 后到引号 / 空白 / 括号为止的相对路径（URL 已 quote，文件名里不会出现裸括号）
    pattern = re.compile(re.escape(prefix) + r"([^\"'\s<>()]+)")

    def repl(matched: re.Match) -> str:
        rel = matched.group(1)
        if moves is not None and rel in moves:
            new_rel = moves[rel]
        else:
            new_rel = _settle_into_folder(rel, folder)
            if moves is not None:
                moves[rel] = new_rel
        return prefix + quote(new_rel) if new_rel else matched.group(0)

    return pattern.sub(repl, html)


def remove_blog_folder(folder: str) -> None:
    """删除一篇文章的图片目录（仅常规目录名；_drafts / _about 等内部目录不受影响）。

    删除前先打包备份到 media/blogs/_backup/<slug>-<时间戳>.tar.gz：
    数据库可回滚而图片不能，压缩包可在「删除文章后恢复数据」时回迁图片，
    也避免其他文章共享引用（历史数据）的图片被连带删除后无法找回。
    备份失败不阻断删除（保持删除可用性），仅记录警告。
    """
    if not folder or not _FOLDER_RE.fullmatch(folder) or folder.startswith("_"):
        return
    src = blog_assets_root() / folder
    if not src.is_dir():
        return
    try:
        backup_root = blog_assets_root() / BACKUP_DIR
        backup_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.make_archive(
            str(backup_root / f"{folder}-{stamp}"),
            "gztar",
            root_dir=blog_assets_root(),
            base_dir=folder,
        )
    except OSError:
        logger.warning("图片目录备份失败：%s", src, exc_info=True)
    shutil.rmtree(src, ignore_errors=True)
