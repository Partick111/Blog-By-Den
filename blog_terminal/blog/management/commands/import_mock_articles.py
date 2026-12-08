# -*- coding: utf-8 -*-
"""把前端 mock 文章导入数据库（服务端内容初始化）

背景：文章正文已从「前端 mock + localStorage」迁移到 Article 表，
本命令把 blog/src/mocks 下的演示文章一次性写入数据库，作为上线初始数据。

数据来源：
- blog/src/mocks/blog-index.json：列表元信息（title / date / summary / categories / cover）
- blog/src/mocks/posts/<slug>.md：正文（Markdown）

用法：
    python manage.py import_mock_articles              # 仅导入库中不存在的文章
    python manage.py import_mock_articles --overwrite  # 同 slug 已存在时用 mock 内容覆盖
    python manage.py import_mock_articles --author admin

作者归属：--author 指定用户名；缺省取第一个超级管理员（没有则留空）。
"""

import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_date

from blog.models import Article
from blog.serializers import make_summary


class Command(BaseCommand):
    help = "导入前端 mock 文章到数据库（服务端内容初始化）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--overwrite", action="store_true", help="覆盖已存在的同 slug 文章"
        )
        parser.add_argument(
            "--author", default="", help="作者用户名（缺省取第一个超级管理员）"
        )

    def handle(self, *args, **options):
        base = Path(settings.BASE_DIR).parent / "blog" / "src" / "mocks"
        index_path = base / "blog-index.json"
        posts_dir = base / "posts"
        if not index_path.exists():
            raise CommandError(f"未找到 mock 索引：{index_path}")

        index = json.loads(index_path.read_text(encoding="utf-8"))
        items = index.get("list") if isinstance(index, dict) else None
        if not isinstance(items, list) or not items:
            raise CommandError("mock 索引中没有文章列表")

        author = None
        if options["author"]:
            author = User.objects.filter(username=options["author"]).first()
            if author is None:
                raise CommandError(f"用户不存在：{options['author']}")
        else:
            author = User.objects.filter(is_superuser=True).order_by("id").first()
        if author is None:
            self.stderr.write(self.style.WARNING("未找到超级管理员，导入的文章将没有作者"))

        created = updated = skipped = 0
        for item in items:
            slug = str(item.get("slug") or "").strip()
            if not slug:
                skipped += 1
                continue

            md_path = posts_dir / f"{slug}.md"
            content = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
            if not content:
                content = f"# {item.get('title') or slug}\n\n{item.get('summary') or ''}\n"

            date = parse_date(str(item.get("date") or "")) or timezone.localdate()
            defaults = {
                "title": str(item.get("title") or slug)[:120],
                "summary": str(item.get("summary") or "")[:300]
                or make_summary(content, Article.FORMAT_MARKDOWN),
                "content": content,
                "format": Article.FORMAT_MARKDOWN,
                "categories": item.get("categories") or [],
                "tags": item.get("tags") or [],
                "cover": str(item.get("cover") or ""),
                "date": date,
                "author": author,
            }

            obj = Article.objects.filter(slug=slug).first()
            if obj is None:
                Article.objects.create(slug=slug, **defaults)
                created += 1
            elif options["overwrite"]:
                for key, value in defaults.items():
                    setattr(obj, key, value)
                obj.save()
                updated += 1
            else:
                skipped += 1

        self.stdout.write(
            self.style.SUCCESS(f"完成：新增 {created}，覆盖 {updated}，跳过 {skipped}")
        )
