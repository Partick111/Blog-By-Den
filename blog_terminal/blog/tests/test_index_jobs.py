# -*- coding: utf-8 -*-
"""IndexJob 队列测试：入队去重、认领、成功/删除/重试/失败、旧 schema 等待、worker --once、重建后 pending 任务置 done"""

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from blog import ai_rag, indexing
from blog.models import Article, IndexJob
from blog.tests.helpers import api_client, make_article, make_superuser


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


REBUILD_URL = "/api/ai/rag/rebuild/"


class RebuildIndexJobCleanupTests(TestCase):
    """重建知识库成功后：已覆盖文章的 pending index 任务置 done，其余任务与新任务不受影响"""

    def setUp(self):
        self.owner = make_superuser(username="rebuild-owner")
        self.client = api_client(self.owner)
        make_article(slug="demo", title="示例文章")
        make_article(slug="other", title="另一篇", content="<p>另一篇正文内容。</p>")
        make_article(
            slug="secret",
            title="草稿",
            status=Article.STATUS_DRAFT,
            content="<p>草稿正文</p>",
        )
        self.stats = {"indexed": 2, "chunks": 4, "failed": []}

    def test_rebuild_success_completes_matching_pending_index_jobs(self):
        job_demo = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)
        job_other = IndexJob.objects.create(slug="other", action=IndexJob.ACTION_INDEX)
        job_draft = IndexJob.objects.create(slug="secret", action=IndexJob.ACTION_INDEX)
        delete_job = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_DELETE)
        running_job = IndexJob.objects.create(
            slug="demo", action=IndexJob.ACTION_INDEX, status=IndexJob.STATUS_RUNNING
        )
        done_job = IndexJob.objects.create(
            slug="demo", action=IndexJob.ACTION_INDEX, status=IndexJob.STATUS_DONE
        )

        with mock.patch.object(ai_rag, "rebuild", return_value=self.stats) as rebuild:
            resp = self.client.post(REBUILD_URL)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, **self.stats})
        rebuild.assert_called_once()
        payload_slugs = sorted(item["slug"] for item in rebuild.call_args.args[0])
        self.assertEqual(payload_slugs, ["demo", "other"])

        for job in (job_demo, job_other):
            job.refresh_from_db()
            self.assertEqual(job.status, IndexJob.STATUS_DONE)
            self.assertEqual(job.last_error, "")
            self.assertIsNotNone(job.finished_at)

        # 草稿任务、delete 任务、已运行 / 已完成任务均不受影响
        for job, expected in (
            (job_draft, IndexJob.STATUS_PENDING),
            (delete_job, IndexJob.STATUS_PENDING),
            (running_job, IndexJob.STATUS_RUNNING),
            (done_job, IndexJob.STATUS_DONE),
        ):
            job.refresh_from_db()
            self.assertEqual(job.status, expected)

    def test_rebuild_error_or_failed_result_leaves_pending_jobs(self):
        job_demo = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)

        with mock.patch.object(ai_rag, "rebuild", side_effect=ai_rag.RAGError("重建失败")):
            resp = self.client.post(REBUILD_URL)
        self.assertEqual(resp.status_code, 502)
        job_demo.refresh_from_db()
        self.assertEqual(job_demo.status, IndexJob.STATUS_PENDING)

        failed_stats = {
            "indexed": 0,
            "chunks": 0,
            "failed": [{"slug": "demo", "error": "嵌入失败"}],
        }
        with mock.patch.object(ai_rag, "rebuild", return_value=failed_stats):
            resp = self.client.post(REBUILD_URL)
        self.assertEqual(resp.status_code, 200)
        job_demo.refresh_from_db()
        self.assertEqual(job_demo.status, IndexJob.STATUS_PENDING)

        # 无可分块文章时重建未切换集合，同样不能把任务置 done
        empty_stats = {"indexed": 0, "chunks": 0, "failed": []}
        with mock.patch.object(ai_rag, "rebuild", return_value=empty_stats):
            resp = self.client.post(REBUILD_URL)
        self.assertEqual(resp.status_code, 200)
        job_demo.refresh_from_db()
        self.assertEqual(job_demo.status, IndexJob.STATUS_PENDING)

    def test_rebuild_does_not_swallow_new_job_from_edit_during_rebuild(self):
        old_job = indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
        holder = {}

        def fake_rebuild(payloads):
            # 模拟重建期间文章再次编辑：旧 pending 被删除、新任务入队
            holder["job"] = indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
            return self.stats

        with mock.patch.object(ai_rag, "rebuild", side_effect=fake_rebuild):
            resp = self.client.post(REBUILD_URL)

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(IndexJob.objects.filter(pk=old_job.pk).exists())
        new_job = holder["job"]
        new_job.refresh_from_db()
        self.assertEqual(new_job.status, IndexJob.STATUS_PENDING)
        self.assertIsNone(new_job.finished_at)

    def test_rebuild_keeps_job_for_article_published_during_rebuild(self):
        holder = {}

        def fake_rebuild(payloads):
            make_article(slug="late", title="重建期间发布")
            holder["job"] = indexing.enqueue_index_job("late", IndexJob.ACTION_INDEX)
            return self.stats

        with mock.patch.object(ai_rag, "rebuild", side_effect=fake_rebuild):
            resp = self.client.post(REBUILD_URL)

        self.assertEqual(resp.status_code, 200)
        late_job = holder["job"]
        late_job.refresh_from_db()
        self.assertEqual(late_job.status, IndexJob.STATUS_PENDING)
        self.assertIsNone(late_job.finished_at)

    def test_rebuild_keeps_delete_job_when_article_unpublished_during_rebuild(self):
        old_job = indexing.enqueue_index_job("demo", IndexJob.ACTION_INDEX)
        holder = {}

        def fake_rebuild(payloads):
            # 模拟重建期间文章下架：旧 pending index 被删除并新建 delete 任务
            Article.objects.filter(slug="demo").update(status=Article.STATUS_DRAFT)
            holder["job"] = indexing.enqueue_index_job("demo", IndexJob.ACTION_DELETE)
            return self.stats

        with mock.patch.object(ai_rag, "rebuild", side_effect=fake_rebuild):
            resp = self.client.post(REBUILD_URL)

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(IndexJob.objects.filter(pk=old_job.pk).exists())
        delete_job = holder["job"]
        delete_job.refresh_from_db()
        self.assertEqual(delete_job.action, IndexJob.ACTION_DELETE)
        self.assertEqual(delete_job.status, IndexJob.STATUS_PENDING)
        self.assertIsNone(delete_job.finished_at)

    def test_rebuild_success_prevents_worker_from_reindexing(self):
        job_demo = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)
        job_other = IndexJob.objects.create(slug="other", action=IndexJob.ACTION_INDEX)

        with mock.patch.object(ai_rag, "rebuild", return_value=self.stats):
            resp = self.client.post(REBUILD_URL)
        self.assertEqual(resp.status_code, 200)

        out = StringIO()
        with mock.patch.object(ai_rag, "index_article") as index_article, mock.patch.object(
            ai_rag, "delete_article"
        ) as delete_article:
            call_command("run_index_worker", "--once", stdout=out)

        index_article.assert_not_called()
        delete_article.assert_not_called()
        for job in (job_demo, job_other):
            job.refresh_from_db()
            self.assertEqual(job.status, IndexJob.STATUS_DONE)
        self.assertIsNone(indexing.claim_next_job())

    def test_rebuild_cleanup_failure_keeps_pending_without_failing_response(self):
        job_demo = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)

        with mock.patch.object(ai_rag, "rebuild", return_value=self.stats), mock.patch.object(
            indexing, "complete_index_jobs", side_effect=RuntimeError("db unavailable")
        ) as complete:
            with self.assertLogs("blog.views", level="WARNING") as logs:
                resp = self.client.post(REBUILD_URL)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, **self.stats})
        complete.assert_called_once()
        job_demo.refresh_from_db()
        self.assertEqual(job_demo.status, IndexJob.STATUS_PENDING)
        self.assertIsNone(job_demo.finished_at)
        self.assertTrue(any("清理 pending index 任务失败" in line for line in logs.output))

    def test_complete_index_jobs_empty_and_idempotent(self):
        self.assertEqual(indexing.complete_index_jobs([]), 0)
        self.assertEqual(indexing.complete_index_jobs([], ["demo"]), 0)

        job = IndexJob.objects.create(slug="demo", action=IndexJob.ACTION_INDEX)
        self.assertEqual(indexing.complete_index_jobs([job.pk], []), 0)
        job.refresh_from_db()
        self.assertEqual(job.status, IndexJob.STATUS_PENDING)

        self.assertEqual(indexing.complete_index_jobs([job.pk], ["demo"]), 1)
        job.refresh_from_db()
        self.assertEqual(job.status, IndexJob.STATUS_DONE)
        self.assertIsNotNone(job.finished_at)

        first_finished_at = job.finished_at
        self.assertEqual(indexing.complete_index_jobs([job.pk], ["demo"]), 0)
        job.refresh_from_db()
        self.assertEqual(job.finished_at, first_finished_at)
