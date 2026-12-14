# -*- coding: utf-8 -*-
"""IndexJob 队列测试：入队去重、认领、成功/删除/重试/失败、旧 schema 等待、worker --once"""

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from blog import ai_rag, indexing
from blog.models import IndexJob
from blog.tests.helpers import make_article


class IndexJobQueueTests(TestCase):
    def setUp(self):
        self.published = make_article(slug="demo", title="示例文章", tags=["标签A"])
        self.draft = make_article(
            slug="draft-one", title="草稿", status="draft", content="<p>草稿正文</p>"
        )

    def test_enqueue_dedupes_pending_per_slug_and_validates_args(self):
        first = indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
        self.assertEqual(first.status, IndexJob.STATUS_PENDING)
        indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
        last = indexing.enqueue_index_job("demo", IndexJob.ACTION_DELETE)
        jobs = list(IndexJob.objects.filter(slug="demo"))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].pk, last.pk)
        self.assertEqual(jobs[0].action, IndexJob.ACTION_DELETE)

        with self.assertRaises(ValueError):
            indexing.enqueue_index_job("", IndexJob.ACTION_INDEX)
        with self.assertRaises(ValueError):
            indexing.enqueue_index_job("demo", "unknown")

    def test_claim_next_job_marks_running_and_honors_exclude(self):
        self.assertIsNone(indexing.claim_next_job())
        job1 = indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
        job2 = indexing.enqueue_index_job("draft-one", IndexJob.ACTION_INDEX)

        claimed = indexing.claim_next_job()
        self.assertEqual(claimed.pk, job1.pk)
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, IndexJob.STATUS_RUNNING)

        next_job = indexing.claim_next_job(exclude_ids={claimed.pk})
        self.assertEqual(next_job.pk, job2.pk)
        self.assertIsNone(indexing.claim_next_job(exclude_ids={claimed.pk, next_job.pk}))

    def test_process_index_job_success(self):
        job = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)
        with mock.patch.object(ai_rag, "index_article") as index_article:
            result = indexing.process_job(job)
        result.refresh_from_db()
        self.assertEqual(result.status, IndexJob.STATUS_DONE)
        self.assertIsNotNone(result.finished_at)
        self.assertEqual(result.last_error, "")
        index_article.assert_called_once()
        args, kwargs = index_article.call_args
        self.assertEqual(args[0], "demo")
        self.assertEqual(args[1], "示例文章")
        self.assertIsInstance(args[2], list)
        self.assertTrue(args[2])
        self.assertEqual(kwargs["tags"], ["标签A"])
        self.assertEqual(kwargs["published_at"], "2026-12-01")

    def test_process_index_job_skips_missing_or_draft_article(self):
        with mock.patch.object(ai_rag, "index_article") as index_article:
            for slug in ("draft-one", "ghost"):
                job = IndexJob.objects.create(slug=slug, action=IndexJob.ACTION_INDEX)
                indexing.process_job(job)
                job.refresh_from_db()
                self.assertEqual(job.status, IndexJob.STATUS_DONE)
        index_article.assert_not_called()

    def test_process_delete_job(self):
        job = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_DELETE)
        with mock.patch.object(ai_rag, "delete_article") as delete_article:
            indexing.process_job(job)
        job.refresh_from_db()
        delete_article.assert_called_once_with("demo")
        self.assertEqual(job.status, IndexJob.STATUS_DONE)

    def test_process_job_retries_then_fails_after_max_attempts(self):
        IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)
        with mock.patch.object(ai_rag, "index_article", side_effect=RuntimeError("boom")):
            for expected_attempts in (1, 2):
                job = indexing.claim_next_job()
                self.assertIsNotNone(job)
                indexing.process_job(job)
                job.refresh_from_db()
                self.assertEqual(job.status, IndexJob.STATUS_PENDING)
                self.assertEqual(job.attempts, expected_attempts)
                self.assertIn("boom", job.last_error)
                self.assertIsNone(job.finished_at)

            job = indexing.claim_next_job()
            indexing.process_job(job)
            job.refresh_from_db()
            self.assertEqual(job.status, IndexJob.STATUS_FAILED)
            self.assertEqual(job.attempts, IndexJob.MAX_ATTEMPTS)
            self.assertIsNotNone(job.finished_at)
        self.assertIsNone(indexing.claim_next_job())

    def test_schema_outdated_keeps_pending_without_counting_attempt(self):
        job = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)
        with mock.patch.object(
            ai_rag, "index_article", side_effect=ai_rag.RAGSchemaOutdatedError("旧 schema")
        ):
            indexing.process_job(job)
        job.refresh_from_db()
        self.assertEqual(job.status, IndexJob.STATUS_PENDING)
        self.assertEqual(job.attempts, 0)
        self.assertIn("旧 schema", job.last_error)
        self.assertIsNone(job.finished_at)

    def test_worker_once_consumes_available_jobs_and_exits(self):
        indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
        out = StringIO()
        with mock.patch.object(ai_rag, "index_article") as index_article:
            call_command("run_index_worker", "--once", stdout=out)
        index_article.assert_called_once()
        job = IndexJob.objects.get(slug="demo")
        self.assertEqual(job.status, IndexJob.STATUS_DONE)
