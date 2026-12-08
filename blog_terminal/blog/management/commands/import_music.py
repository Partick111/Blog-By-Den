"""把前端 blog/public/music/ 下的现有音频导入服务端音乐库（MEDIA_ROOT/music/）。

历史上音乐放在前端 public/music/（dev 由 vite 插件扫描），服务端化后统一存
MEDIA_ROOT/music/。本命令用于一次性迁移，也可在换机 / 重建媒体目录后复用。

用法：
    python manage.py import_music              # 复制缺失的文件（同名跳过）
    python manage.py import_music --overwrite  # 覆盖同名文件
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from blog.music import AUDIO_EXTS, music_root


class Command(BaseCommand):
    help = "把 blog/public/music/ 的音频导入 MEDIA_ROOT/music/（已存在默认跳过）"

    def add_arguments(self, parser):
        parser.add_argument("--overwrite", action="store_true", help="覆盖同名文件")

    def handle(self, *args, **options):
        # BASE_DIR 为 blog_terminal/，前端工程与它同级
        source = Path(settings.BASE_DIR).parent / "blog" / "public" / "music"
        if not source.is_dir():
            self.stdout.write(self.style.WARNING(f"源目录不存在：{source}"))
            return

        target = music_root()
        target.mkdir(parents=True, exist_ok=True)

        added = skipped = 0
        for item in sorted(source.iterdir()):
            if not item.is_file() or item.suffix.lower() not in AUDIO_EXTS:
                continue
            dest = target / item.name
            if dest.exists() and not options["overwrite"]:
                skipped += 1
                continue
            dest.write_bytes(item.read_bytes())
            added += 1

        self.stdout.write(self.style.SUCCESS(f"完成：导入 {added}，跳过 {skipped}"))
