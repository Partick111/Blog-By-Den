"""扫描全站文章正文 / 封面中的本站图片引用，列出文件已丢失的「悬空引用」。

背景：图片目录随文章删除、或曾因旧版归位缺陷被搬走时，数据库正文里的
/media/... URL 仍然保留，但文件已不存在（页面表现为裂图）。
本命令只读、不改数据，输出报告供人工决定重新上传替换或清理引用。

用法：
    python manage.py check_dangling_images            # 汇总 + 逐条明细
    python manage.py check_dangling_images --summary  # 仅汇总
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

from django.conf import settings
from django.core.management.base import BaseCommand

from blog.models import Article

# <img ... src="...">（兼容单双引号；src 可出现在任意属性位置）
IMG_SRC_RE = re.compile(r"<img[^>]*?src=[\"']([^\"']+)[\"']", re.IGNORECASE)


def media_file_exists(url: str) -> bool:
    """判断图片 URL 指向的文件是否真实存在。

    - 外链 / base64（非本站 MEDIA_URL 前缀）→ 视为正常，不归本命令管；
    - 本站 URL 去除查询串 / 锚点、unquote 后映射到 MEDIA_ROOT 检查。
    """
    media_url = str(settings.MEDIA_URL or "/media/")
    if not url.startswith(media_url):
        return True
    rel = unquote(url[len(media_url):].split("?")[0].split("#")[0])
    root = Path(settings.MEDIA_ROOT).resolve()
    try:
        target = (root / rel).resolve()
    except OSError:
        return False
    if target != root and root not in target.parents:
        return False  # 路径穿越，按不存在处理
    return target.is_file()


class Command(BaseCommand):
    help = "扫描文章正文/封面中已丢失的本站图片引用（只读报告）"

    def add_arguments(self, parser):
        parser.add_argument("--summary", action="store_true", help="只输出汇总，不列明细")

    def handle(self, *args, **options):
        total_refs = 0
        rows: list[tuple[str, str, int, list[str]]] = []

        for article in Article.objects.all().order_by("slug"):
            urls = IMG_SRC_RE.findall(article.content or "")
            if article.cover:
                urls.append(article.cover)
            total_refs += len(urls)
            missing = [u for u in urls if not media_file_exists(u)]
            if missing:
                rows.append((article.slug, article.status, len(urls), missing))

        if not rows:
            self.stdout.write(
                self.style.SUCCESS(f"共检查 {total_refs} 个图片引用，未发现悬空引用")
            )
            return

        missing_total = sum(len(m) for _, _, _, m in rows)
        self.stdout.write(
            self.style.WARNING(
                f"共 {total_refs} 个图片引用，发现 {missing_total} 个悬空引用"
                f"（涉及 {len(rows)} 篇文章）："
            )
        )
        for slug, article_status, refs, missing in rows:
            self.stdout.write("")
            self.stdout.write(f"[{article_status}] {slug}：{len(missing)}/{refs} 张缺失")
            if options["summary"]:
                continue
            for url in missing:
                self.stdout.write(f"  - {url}")

        self.stdout.write("")
        self.stdout.write(
            "处理建议：本地仍有原图的重新上传替换；无法找回的删除对应 <img> 引用；"
            "已删除文章的图片备份见 media/blogs/_backup/。"
        )
