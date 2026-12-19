# -*- coding: utf-8 -*-
"""清扫生活记录配图目录（MEDIA_ROOT/<LIFE_DIR>/）中的孤儿文件（原图 + 缩略图）。

孤儿来源：
- 旧版本删除记录 / 移除配图时不清理文件（历史遗留）；
- 上传后在弹窗取消 / 浏览器异常关闭：上传接口已落盘但记录从未保存
  （弹窗关闭时会即时调用 /api/life/cleanup/ 回收，本命令作为兜底）。

判定规则：
- 被任一 LifeRecord.images 引用的文件一律保留；
- 仅处理平铺在 life/ 下的图片（跳过 thumbs/ 等子目录与其他文件）；
- 默认只清理修改时间早于 --hours（默认 24 小时）前的文件，避免误删正在编辑中的上传；
- 原图被删后，thumbs/ 下不再有对应保留原图的缩略图一并清理（同样受宽限期约束）。

用法：
    python manage.py cleanup_orphan_life_images              # 清理（宽限期 24 小时）
    python manage.py cleanup_orphan_life_images --dry-run    # 仅列出将删除的文件
    python manage.py cleanup_orphan_life_images --hours 1    # 自定义宽限期
"""
from __future__ import annotations

import time

from django.core.management.base import BaseCommand

from blog.art import IMAGE_EXTS
from blog.thumbnails import THUMB_DIR, thumb_name
from blog.uploads import delete_life_image, life_root, referenced_life_image_names


class Command(BaseCommand):
    help = "清理生活记录配图目录中已不被任何记录引用的孤儿文件（原图 + 缩略图）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--hours",
            type=float,
            default=24.0,
            help="宽限期（小时，默认 24）：早于此时间的未引用文件才会被清理",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只列出将删除的文件，不实际删除",
        )

    def handle(self, *args, **options):
        root = life_root()
        if not root.is_dir():
            self.stdout.write(self.style.SUCCESS("生活记录配图目录不存在，无需清理"))
            return

        cutoff = time.time() - max(float(options["hours"]), 0.0) * 3600
        dry = bool(options["dry_run"])
        in_use = referenced_life_image_names()

        originals = [
            p for p in sorted(root.iterdir()) if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        ]
        orphans = [
            p for p in originals if p.name not in in_use and p.stat().st_mtime <= cutoff
        ]
        # 本次清理后仍保留的原图（已引用 / 未超宽限期），其缩略图必须保留
        orphan_set = {p.name for p in orphans}
        kept_after = {p.name for p in originals if p.name not in orphan_set}
        kept_thumbs = {thumb_name(name) for name in kept_after}

        thumbs_dir = root / THUMB_DIR
        orphan_thumbs = []
        if thumbs_dir.is_dir():
            orphan_thumbs = [
                p
                for p in sorted(thumbs_dir.iterdir())
                if p.is_file()
                and p.name not in kept_thumbs
                and p.stat().st_mtime <= cutoff
            ]

        if not orphans and not orphan_thumbs:
            self.stdout.write(self.style.SUCCESS("未发现可清理的孤儿文件"))
            return

        if dry:
            for p in orphans:
                self.stdout.write(f"[原图] {p.name}")
            for p in orphan_thumbs:
                self.stdout.write(f"[缩略图] {p.name}")
            self.stdout.write(
                self.style.WARNING(
                    f"dry-run：将清理孤儿原图 {len(orphans)} 张、孤儿缩略图 {len(orphan_thumbs)} 张"
                )
            )
            return

        removed_originals = 0
        for p in orphans:
            # delete_life_image 同时删对应缩略图（被其他保留原图共用时保留）
            if delete_life_image(p.name, keep=kept_after):
                removed_originals += 1

        removed_thumbs = 0
        if thumbs_dir.is_dir():
            for p in orphan_thumbs:
                if not p.exists():
                    continue  # 已随原图连带删除
                try:
                    p.unlink()
                    removed_thumbs += 1
                except OSError as exc:
                    self.stderr.write(self.style.WARNING(f"缩略图删除失败：{p.name}（{exc}）"))

        self.stdout.write(
            self.style.SUCCESS(
                f"已清理孤儿原图 {removed_originals} 张、孤儿缩略图 {removed_thumbs} 张"
            )
        )
