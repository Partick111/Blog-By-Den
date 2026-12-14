# -*- coding: utf-8 -*-
"""SEO 端点测试：sitemap.xml（草稿隔离 / SITE_URL 占位）、robots.txt、分享预渲染页（meta / JSON-LD / 404 / XSS 转义）"""

import json
import re
from datetime import date
from xml.etree import ElementTree

from django.test import TestCase, override_settings

from blog.models import Article
from blog.tests.helpers import api_client, make_article

SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
JSON_LD_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


class SeoBaseTests(TestCase):
    def setUp(self):
        self.client = api_client()
        self.published = make_article(
            slug="pub-one",
            title="已发布文章",
            summary="这是摘要",
            cover="/media/blogs/cover.png",
            date=date(2026, 12, 1),
        )
        make_article(
            slug="draft-secret",
            title="草稿文章",
            summary="草稿摘要",
            status=Article.STATUS_DRAFT,
            date=date(2026, 12, 2),
        )


@override_settings(SITE_URL="https://blog.example.com")
class SitemapAndRobotsWithSiteUrlTests(SeoBaseTests):
    def test_sitemap_lists_static_pages_and_published_only(self):
        resp = self.client.get("/sitemap.xml")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/xml; charset=utf-8")
        root = ElementTree.fromstring(resp.content)
        url_nodes = root.findall("sm:url", SITEMAP_NS)
        locs = [node.find("sm:loc", SITEMAP_NS).text for node in url_nodes]
        self.assertEqual(
            locs,
            [
                "https://blog.example.com/",
                "https://blog.example.com/blog",
                "https://blog.example.com/about",
                "https://blog.example.com/blog/pub-one",
            ],
        )
        body = resp.content.decode("utf-8")
        self.assertNotIn("draft-secret", body)
        article = Article.objects.get(slug="pub-one")
        lastmod = url_nodes[-1].find("sm:lastmod", SITEMAP_NS).text
        self.assertEqual(lastmod, article.updated_at.date().isoformat())
        self.assertEqual(url_nodes[-1].find("sm:priority", SITEMAP_NS).text, "0.8")

    def test_robots_declares_disallow_and_sitemap(self):
        resp = self.client.get("/robots.txt")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/plain; charset=utf-8")
        text = resp.content.decode("utf-8")
        self.assertIn("User-agent: *", text)
        self.assertIn("Disallow: /admin", text)
        self.assertIn("Disallow: /api/", text)
        self.assertIn("Sitemap: https://blog.example.com/sitemap.xml", text)


@override_settings(SITE_URL="")
class SeoFallbackHostTests(SeoBaseTests):
    def test_sitemap_and_robots_use_request_host_when_site_url_empty(self):
        sitemap = self.client.get("/sitemap.xml")
        self.assertEqual(sitemap.status_code, 200)
        self.assertIn(b"<loc>http://127.0.0.1/</loc>", sitemap.content)
        self.assertIn(b"<loc>http://127.0.0.1/blog/pub-one</loc>", sitemap.content)
        self.assertNotIn(b"draft-secret", sitemap.content)

        robots = self.client.get("/robots.txt")
        self.assertEqual(robots.status_code, 200)
        self.assertIn(
            "Sitemap: http://127.0.0.1/sitemap.xml", robots.content.decode("utf-8")
        )

    def test_share_page_uses_request_host_without_site_url(self):
        resp = self.client.get("/share/blog/pub-one")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn(
            '<link rel="canonical" href="http://127.0.0.1/blog/pub-one" />', html
        )
        self.assertIn(
            '<meta property="og:image" content="http://127.0.0.1/media/blogs/cover.png" />',
            html,
        )


@override_settings(SITE_URL="https://blog.example.com")
class SharePageTests(SeoBaseTests):
    def test_share_page_meta_and_json_ld(self):
        resp = self.client.get("/share/blog/pub-one")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("<title>已发布文章 - Partick</title>", html)
        self.assertIn('<meta name="description" content="这是摘要" />', html)
        self.assertIn(
            '<link rel="canonical" href="https://blog.example.com/blog/pub-one" />',
            html,
        )
        self.assertIn('<meta property="og:type" content="article" />', html)
        self.assertIn('<meta property="og:title" content="已发布文章" />', html)
        self.assertIn('<meta property="og:description" content="这是摘要" />', html)
        self.assertIn(
            '<meta property="og:url" content="https://blog.example.com/blog/pub-one" />',
            html,
        )
        self.assertIn(
            '<meta property="og:image" content="https://blog.example.com/media/blogs/cover.png" />',
            html,
        )
        self.assertIn('<meta name="twitter:card" content="summary_large_image" />', html)
        self.assertIn(
            '<meta name="twitter:image" content="https://blog.example.com/media/blogs/cover.png" />',
            html,
        )
        self.assertIn('<a href="/blog/pub-one">阅读全文</a>', html)

        match = JSON_LD_RE.search(html)
        self.assertIsNotNone(match)
        data = json.loads(match.group(1))
        self.assertEqual(data["@context"], "https://schema.org")
        self.assertEqual(data["@type"], "BlogPosting")
        self.assertEqual(data["headline"], "已发布文章")
        self.assertEqual(data["description"], "这是摘要")
        self.assertEqual(data["datePublished"], "2026-12-01")
        self.assertEqual(data["image"], "https://blog.example.com/media/blogs/cover.png")
        self.assertEqual(data["author"], {"@type": "Person", "name": "Patrick"})
        self.assertEqual(
            data["mainEntityOfPage"], "https://blog.example.com/blog/pub-one"
        )

    def test_draft_and_missing_slug_return_404(self):
        self.assertEqual(
            self.client.get("/share/blog/draft-secret").status_code, 404
        )
        self.assertEqual(
            self.client.get("/share/blog/not-exist").status_code, 404
        )

    def test_share_page_without_cover_and_summary_fallback(self):
        make_article(
            slug="no-cover",
            title="无封面文章",
            summary="",
            cover="",
            content=f"<p>{'长' * 200}</p>",
            date=date(2026, 12, 3),
        )
        resp = self.client.get("/share/blog/no-cover")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertNotIn("og:image", html)
        self.assertNotIn("twitter:image", html)
        self.assertIn('<meta name="twitter:card" content="summary" />', html)
        self.assertIn("长" * 150 + "…", html)
        self.assertNotIn("长" * 151, html)

    def test_share_page_escapes_title_and_summary(self):
        make_article(
            slug="xss-post",
            title='<script>alert("t")</script>',
            summary='"><img src=x onerror=alert(1)>',
            cover="",
        )
        resp = self.client.get("/share/blog/xss-post")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertNotIn('<script>alert("t")</script>', html)
        self.assertIn("&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;", html)
        self.assertNotIn("<img src=x onerror=alert(1)>", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        # JSON-LD 中的 < > 已转义为 \u003c / \u003e，不会提前闭合 script 标签
        self.assertIn("\\u003cscript\\u003e", html)
        self.assertEqual(html.count("</script>"), 1)
