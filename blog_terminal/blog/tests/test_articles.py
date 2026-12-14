# -*- coding: utf-8 -*-
"""文章接口测试：CRUD、草稿隔离、slug 唯一、删除清理统计/点赞、权限 403、索引入队"""

from django.test import TestCase

from blog.models import Article, ArticleLike, ArticleStats, IndexJob
from blog.tests.helpers import api_client, make_article, make_superuser, make_user

LIST_URL = "/api/blogs/"


class ArticleReadTests(TestCase):
    def setUp(self):
        self.owner = make_superuser(username="owner")
        self.reader = make_user(username="reader")
        self.published = make_article(
            slug="hello",
            title="Hello World",
            summary="公开摘要",
            content="<p>公开正文</p>",
            tags=["公开"],
        )
        self.draft = make_article(
            slug="secret",
            title="草稿文章",
            summary="",
            content="<p>草稿正文</p>",
            status=Article.STATUS_DRAFT,
        )
        self.guest = api_client()

    def test_list_returns_only_published_and_supports_keyword(self):
        resp = self.guest.get(LIST_URL)
        self.assertEqual(resp.status_code, 200)
        slugs = [item["slug"] for item in resp.json()]
        self.assertEqual(slugs, ["hello"])

        found = self.guest.get(f"{LIST_URL}?q=Hello")
        self.assertEqual([item["slug"] for item in found.json()], ["hello"])
        miss = self.guest.get(f"{LIST_URL}?q=nothing-matches")
        self.assertEqual(miss.json(), [])

    def test_draft_list_requires_superuser(self):
        for client in (self.guest, api_client(self.reader)):
            resp = client.get(f"{LIST_URL}?status=draft")
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(resp.json()["detail"], "仅博主可查看草稿")
            all_resp = client.get(f"{LIST_URL}?status=all")
            self.assertEqual(all_resp.status_code, 403)
            self.assertEqual(all_resp.json()["detail"], "仅博主可查看全部文章")

        owner_client = api_client(self.owner)
        drafts = owner_client.get(f"{LIST_URL}?status=draft").json()
        self.assertEqual([item["slug"] for item in drafts], ["secret"])
        all_items = owner_client.get(f"{LIST_URL}?status=all").json()
        self.assertEqual(sorted(item["slug"] for item in all_items), ["hello", "secret"])

    def test_draft_detail_hidden_from_guest_and_reader(self):
        self.assertEqual(self.guest.get("/api/blogs/secret/").status_code, 404)
        self.assertEqual(api_client(self.reader).get("/api/blogs/secret/").status_code, 404)
        ok = api_client(self.owner).get("/api/blogs/secret/")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["config"]["title"], "草稿文章")
        self.assertEqual(self.guest.get("/api/blogs/missing/").status_code, 404)


class ArticleWriteTests(TestCase):
    def setUp(self):
        self.owner = make_superuser(username="owner")
        self.reader = make_user(username="reader")
        self.owner_client = api_client(self.owner)
        self.guest = api_client()
        self.published = make_article(
            slug="hello",
            title="Hello World",
            content="<p>公开正文</p>",
            tags=["公开"],
        )
        self.draft = make_article(
            slug="secret",
            title="草稿文章",
            summary="",
            content="<p>草稿正文</p>",
            status=Article.STATUS_DRAFT,
        )

    def _published_payload(self, **overrides):
        payload = {
            "title": "New Post",
            "category": "tech",
            "content": "<p>这是一篇新发布的文章正文。</p>",
            "format": Article.FORMAT_HTML,
        }
        payload.update(overrides)
        return payload

    def test_create_published_article_enqueues_index_job(self):
        resp = self.owner_client.post(LIST_URL, self._published_payload(), format="json")
        self.assertEqual(resp.status_code, 201)
        slug = resp.json()["slug"]
        self.assertEqual(slug, "new-post")
        article = Article.objects.get(slug=slug)
        self.assertEqual(article.status, Article.STATUS_PUBLISHED)
        self.assertEqual(article.author_id, self.owner.pk)
        self.assertEqual(article.summary, "这是一篇新发布的文章正文。")
        job = IndexJob.objects.get(slug=slug)
        self.assertEqual(job.action, IndexJob.ACTION_INDEX)
        self.assertEqual(job.status, IndexJob.STATUS_PENDING)

    def test_explicit_duplicate_slug_rejected(self):
        resp = self.owner_client.post(
            LIST_URL, self._published_payload(slug="hello"), format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "slug「hello」已存在")
        self.assertEqual(IndexJob.objects.count(), 0)

    def test_create_draft_only_needs_title_and_no_index_job(self):
        resp = self.owner_client.post(
            LIST_URL, {"title": "仅标题草稿", "status": Article.STATUS_DRAFT}, format="json"
        )
        self.assertEqual(resp.status_code, 201)
        article = Article.objects.get(slug=resp.json()["slug"])
        self.assertEqual(article.status, Article.STATUS_DRAFT)
        self.assertEqual(article.summary, "")
        self.assertEqual(article.content, "")
        self.assertEqual(IndexJob.objects.count(), 0)

    def test_published_validation_errors(self):
        no_content = self.owner_client.post(
            LIST_URL, self._published_payload(content=""), format="json"
        )
        self.assertEqual(no_content.status_code, 400)
        self.assertEqual(no_content.json()["detail"], "请填写文章正文")

        no_category = self.owner_client.post(
            LIST_URL, self._published_payload(category=""), format="json"
        )
        self.assertEqual(no_category.status_code, 400)
        self.assertEqual(no_category.json()["detail"], "请选择所属分类")

    def test_non_superuser_write_operations_forbidden(self):
        reader_client = api_client(self.reader)
        self.assertEqual(
            self.guest.post(LIST_URL, self._published_payload(), format="json").status_code, 401
        )
        self.assertEqual(
            reader_client.post(LIST_URL, self._published_payload(), format="json").status_code, 403
        )
        self.assertEqual(
            reader_client.put("/api/blogs/hello/", self._published_payload(), format="json").status_code,
            403,
        )
        self.assertEqual(reader_client.delete("/api/blogs/hello/").status_code, 403)
        self.assertEqual(reader_client.post("/api/blogs/hello/publish/").status_code, 403)

    def test_update_published_then_unpublish_enqueues_jobs(self):
        resp = self.owner_client.put(
            "/api/blogs/hello/",
            self._published_payload(title="更新后的标题"),
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        article = Article.objects.get(slug="hello")
        self.assertEqual(article.title, "更新后的标题")
        self.assertEqual(article.status, Article.STATUS_PUBLISHED)
        self.assertEqual(str(article.date), "2026-12-01")
        job = IndexJob.objects.get(slug="hello")
        self.assertEqual(job.action, IndexJob.ACTION_INDEX)

        unpublish = self.owner_client.put(
            "/api/blogs/hello/",
            self._published_payload(status=Article.STATUS_DRAFT),
            format="json",
        )
        self.assertEqual(unpublish.status_code, 200)
        article.refresh_from_db()
        self.assertEqual(article.status, Article.STATUS_DRAFT)
        jobs = list(IndexJob.objects.filter(slug="hello"))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].action, IndexJob.ACTION_DELETE)

    def test_update_draft_without_status_keeps_draft_and_allows_minimal_payload(self):
        resp = self.owner_client.put(
            "/api/blogs/secret/", {"title": "草稿改名"}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        article = Article.objects.get(slug="secret")
        self.assertEqual(article.title, "草稿改名")
        self.assertEqual(article.status, Article.STATUS_DRAFT)
        self.assertEqual(article.categories, [])
        self.assertEqual(article.summary, "")
        self.assertEqual(IndexJob.objects.count(), 0)

    def test_delete_cleans_stats_likes_and_enqueues_delete_job(self):
        ArticleStats.objects.create(slug="hello", views=5)
        ArticleLike.objects.create(user=self.reader, slug="hello")
        resp = self.owner_client.delete("/api/blogs/hello/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, "slug": "hello"})
        self.assertFalse(Article.objects.filter(slug="hello").exists())
        self.assertFalse(ArticleStats.objects.filter(slug="hello").exists())
        self.assertFalse(ArticleLike.objects.filter(slug="hello").exists())
        job = IndexJob.objects.get(slug="hello")
        self.assertEqual(job.action, IndexJob.ACTION_DELETE)

    def test_publish_draft_fills_summary_and_is_idempotent(self):
        resp = self.owner_client.post("/api/blogs/secret/publish/")
        self.assertEqual(resp.status_code, 200)
        article = Article.objects.get(slug="secret")
        self.assertEqual(article.status, Article.STATUS_PUBLISHED)
        self.assertEqual(article.summary, "草稿正文")
        jobs = list(IndexJob.objects.filter(slug="secret"))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].action, IndexJob.ACTION_INDEX)

        again = self.owner_client.post("/api/blogs/secret/publish/")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(IndexJob.objects.filter(slug="secret").count(), 1)

    def test_publish_missing_article_404(self):
        resp = self.owner_client.post("/api/blogs/missing/publish/")
        self.assertEqual(resp.status_code, 404)


class ArticleStatsTests(TestCase):
    def setUp(self):
        self.reader = make_user(username="reader")
        self.owner = make_superuser(username="owner")
        self.guest = api_client()
        make_article(slug="hello")

    def test_view_count_and_stats(self):
        first = self.guest.post("/api/articles/hello/view/")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["views"], 1)
        self.guest.post("/api/articles/hello/view/")
        stats = self.guest.get("/api/articles/hello/stats/").json()
        self.assertEqual(stats, {"slug": "hello", "views": 2, "likes": 0, "liked": False})

    def test_like_requires_login_and_is_idempotent(self):
        self.assertEqual(self.guest.post("/api/articles/hello/like/").status_code, 401)
        reader_client = api_client(self.reader)
        first = reader_client.post("/api/articles/hello/like/")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["likes"], 1)
        self.assertTrue(first.json()["liked"])
        again = reader_client.post("/api/articles/hello/like/")
        self.assertEqual(again.json()["likes"], 1)

        owner_stats = api_client(self.owner).get("/api/articles/hello/stats/").json()
        self.assertFalse(owner_stats["liked"])

    def test_batch_stats_fills_zero_for_missing(self):
        self.guest.post("/api/articles/hello/view/")
        api_client(self.reader).post("/api/articles/hello/like/")
        resp = self.guest.get("/api/articles/stats/?slugs=hello,missing")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json(),
            [
                {"slug": "hello", "views": 1, "likes": 1},
                {"slug": "missing", "views": 0, "likes": 0},
            ],
        )
