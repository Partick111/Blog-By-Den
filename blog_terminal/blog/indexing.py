# -*- coding: utf-8 -*-
"""知识库索引队列编排（IndexJob 入队 / 认领 / 消费）

职责拆分为可复用函数，供视图（事务内入队）、管理命令（worker）与重建接口共用：
- enqueue_index_job：同 slug 的旧 pending 任务合并去重后写入最新动作；
- article_payload / published_article_payloads：从数据库 Article 原文结构化提取索引载荷；
- claim_next_job：select_for_update(skip_locked=True) 认领一条 pending 任务并置 running；
- process_job：执行 index / delete，失败累计 attempts（3 次后 failed，否则回到 pending）；
  活跃集合仍为旧版 schema 时不计失败次数，保持 pending 等待重建完成后继续。
"""

from __future__ import annotations

from django.db import connection, transaction
from django.utils import timezone

from . import ai_rag
from .article_text import article_to_text
from .models import Article, IndexJob


def enqueue_index_job(slug: str, action: str) -> IndexJob:
    """写入一条索引任务（同 slug 旧 pending 任务删除，保留最新动作）"""
    slug = (slug or "").strip()
    if not slug:
        raise ValueError("slug 不能为空")
    if action not in (IndexJob.ACTION_INDEX, IndexJob.ACTION_DELETE):
        raise ValueError(f"未知索引动作：{action}")
    IndexJob.objects.filter(slug=slug, status=IndexJob.STATUS_PENDING).delete()
    return IndexJob.objects.create(slug=slug, action=action)


def article_payload(article: Article) -> dict:
    """把 Article 转为 rebuild / 单篇索引共用的载荷（结构化 section + 元数据）"""
    return {
        "slug": article.slug,
        "title": article.title,
        "drafts": article_to_text(article),
        "tags": article.tags or [],
        "published_at": article.date.isoformat() if article.date else "",
    }


def published_article_payloads() -> list[dict]:
    """读取全部已发布文章并构建重建载荷（按发布日期倒序）"""
    qs = Article.objects.filter(status=Article.STATUS_PUBLISHED).order_by("-date", "-created_at")
    return [article_payload(article) for article in qs]


def claim_next_job(exclude_ids: set[int] | None = None) -> IndexJob | None:
    """认领下一条待处理任务（行锁 + skip_locked，多 worker 互不阻塞）"""
    with transaction.atomic():
        qs = IndexJob.objects.filter(status=IndexJob.STATUS_PENDING)
        if exclude_ids:
            qs = qs.exclude(pk__in=exclude_ids)
        qs = qs.order_by("created_at", "id")
        if connection.features.has_select_for_update:
            if connection.features.has_select_for_update_skip_locked:
                qs = qs.select_for_update(skip_locked=True)
            else:
                qs = qs.select_for_update()
        job = qs.first()
        if job is None:
            return None
        job.status = IndexJob.STATUS_RUNNING
        job.save(update_fields=["status"])
        return job


def process_job(job: IndexJob) -> IndexJob:
    """执行单条任务并更新状态（异常不向上抛出，结果体现在 job 状态/错误字段）"""
    try:
        if job.action == IndexJob.ACTION_INDEX:
            article = Article.objects.filter(
                slug=job.slug, status=Article.STATUS_PUBLISHED
            ).first()
            if article is not None:
                drafts = article_to_text(article)
                ai_rag.index_article(
                    job.slug,
                    article.title,
                    drafts,
                    tags=article.tags,
                    published_at=article.date.isoformat() if article.date else "",
                )
            # 文章已删 / 已下架：视为无需索引，直接成功（残留向量由 delete 任务或检索过滤兜底）
        else:
            ai_rag.delete_article(job.slug)
        job.status = IndexJob.STATUS_DONE
        job.last_error = ""
        job.finished_at = timezone.now()
    except ai_rag.RAGSchemaOutdatedError as e:
        # 活跃集合还是旧版 schema（缺元数据字段 / 稳定主键）：等待博主重建知识库后继续，不计失败次数
        job.status = IndexJob.STATUS_PENDING
        job.last_error = str(e)[:500]
        job.finished_at = None
    except Exception as e:  # noqa: BLE001
        job.attempts += 1
        job.last_error = str(e)[:500]
        if job.attempts >= IndexJob.MAX_ATTEMPTS:
            job.status = IndexJob.STATUS_FAILED
            job.finished_at = timezone.now()
        else:
            job.status = IndexJob.STATUS_PENDING
            job.finished_at = None
    job.save(update_fields=["status", "attempts", "last_error", "finished_at"])
    return job
