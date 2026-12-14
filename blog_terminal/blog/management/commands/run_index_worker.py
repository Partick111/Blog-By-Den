# -*- coding: utf-8 -*-
"""知识库索引后台 worker：消费 IndexJob 队列

用法：
    python manage.py run_index_worker            # 常驻循环，空队列时每 --sleep 秒轮询一次
    python manage.py run_index_worker --once     # 处理完当前可认领任务后退出（幂等，适合 cron / timer）
    python manage.py run_index_worker --sleep 3  # 自定义轮询间隔（秒）

说明：
- 通过 indexing.claim_next_job 的行锁 + skip_locked 认领任务，可安全多实例部署（单实例即可）；
- index 任务直接读取数据库当前已发布文章原文（article_to_text 结构化提取）后写入向量库；
- delete 任务清理该 slug 的全部向量；
- 失败累计 attempts，达到上限（IndexJob.MAX_ATTEMPTS）置 failed，否则回到 pending 等待重试；
- 活跃集合仍为旧版 schema 时不计失败次数、保持 pending，待博主重建知识库后自动继续；
- --once 模式对同一轮中已处理的失败任务不重复认领，避免空转。
"""

import time

from django.core.management.base import BaseCommand

from blog import indexing
from blog.models import IndexJob


class Command(BaseCommand):
    help = "消费 IndexJob：index → 从数据库原文提取并写入向量库；delete → 删除文章向量"

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="一次性处理当前可认领任务后退出（幂等）",
        )
        parser.add_argument(
            "--sleep",
            type=int,
            default=5,
            help="常驻模式空队列 / 重试等待间隔（秒，默认 5）",
        )

    def handle(self, *args, **options):
        once = bool(options.get("once"))
        sleep_seconds = max(int(options.get("sleep") or 5), 1)
        handled: set[int] = set()
        while True:
            job = indexing.claim_next_job(exclude_ids=handled if once else None)
            if job is None:
                if once:
                    return
                time.sleep(sleep_seconds)
                continue

            job = indexing.process_job(job)
            if job.status == IndexJob.STATUS_FAILED:
                self.stderr.write(
                    self.style.WARNING(
                        f"IndexJob#{job.pk} 失败（{job.slug} / {job.action}，"
                        f"attempts={job.attempts}）：{job.last_error}"
                    )
                )
            if once:
                handled.add(job.pk)
                continue
            # 常驻模式：任务回到 pending（失败重试 / 等待 schema 重建）时稍作等待，避免忙等
            if job.status == IndexJob.STATUS_PENDING:
                time.sleep(sleep_seconds)
