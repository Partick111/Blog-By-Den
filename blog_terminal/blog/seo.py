# -*- coding: utf-8 -*-
"""SEO 端点：sitemap.xml / robots.txt / 分享预渲染页（SEO 阶段 A，见《修复方案-安全与架构审视12项》第 11 项）

- 域名占位：站点绝对地址优先取 settings.SITE_URL（环境变量 SITE_URL），留空时按
  request.build_absolute_uri("/")（Nginx 透传的 Host / X-Forwarded-*）动态拼装，
  域名确定后只需填写 SITE_URL，无需改代码；
- /sitemap.xml：仅收录已发布文章（草稿不出现）+ 首页 / 文章列表 / 关于页；
- /robots.txt：禁止抓取 /admin 与 /api/，声明 Sitemap 地址；
- /share/blog/<slug>：不执行 JS 的社交爬虫 / 搜索引擎拿到的最小 HTML 预渲染页
  （title / description / Open Graph / Twitter Card / canonical / BlogPosting JSON-LD），
  草稿与不存在的 slug 返回 404；生产由 Nginx 对指定爬虫 UA 内部重写到该路径。
"""

import json
from xml.sax.saxutils import escape as xml_escape

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render

from .models import Article
from .serializers import plain_text

# 站点标题后缀（与前端 usePageMeta / router 保持一致）与作者名
SITE_TITLE = "Partick"
AUTHOR_NAME = "Patrick"
# 分享页描述：未手填摘要时取正文纯文本截断长度
SHARE_DESCRIPTION_LIMIT = 150


def _site_base(request) -> str:
    """站点绝对地址（不带末尾斜杠）：优先 SITE_URL，留空按请求 Host 动态拼装"""
    configured = (settings.SITE_URL or "").strip().rstrip("/")
    if configured:
        return configured
    return request.build_absolute_uri("/").rstrip("/")


def _absolute(request, path: str) -> str:
    """站内相对路径拼成绝对 URL；已是 http(s) 外链原样返回，空值返回空串"""
    raw = str(path or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith(("http://", "https://")):
        return raw
    if not raw.startswith("/"):
        raw = f"/{raw}"
    return f"{_site_base(request)}{raw}"


def _json_for_script(data: dict) -> str:
    """序列化 JSON-LD 并转义 < > &，防止标题 / 摘要中的 </script> 逃逸脚本块"""
    return (
        json.dumps(data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _article_description(article: Article) -> str:
    """分享页描述：优先手填摘要，缺省取正文纯文本截断"""
    summary = (article.summary or "").strip()
    if summary:
        return summary
    text = plain_text(article.content, article.format)
    if len(text) > SHARE_DESCRIPTION_LIMIT:
        return f"{text[:SHARE_DESCRIPTION_LIMIT]}…"
    return text


def sitemap(request):
    """GET /sitemap.xml：站点地图（仅已发布文章，按发布日期倒序）"""
    base = _site_base(request)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]

    def add_url(loc: str, changefreq: str, priority: str, lastmod: str = "") -> None:
        lines.append("  <url>")
        lines.append(f"    <loc>{xml_escape(loc)}</loc>")
        if lastmod:
            lines.append(f"    <lastmod>{xml_escape(lastmod)}</lastmod>")
        lines.append(f"    <changefreq>{changefreq}</changefreq>")
        lines.append(f"    <priority>{priority}</priority>")
        lines.append("  </url>")

    add_url(f"{base}/", "daily", "1.0")
    add_url(f"{base}/blog", "daily", "0.9")
    add_url(f"{base}/about", "monthly", "0.6")
    published = Article.objects.filter(status=Article.STATUS_PUBLISHED).order_by(
        "-date", "-created_at"
    )
    for article in published:
        lastmod = (
            article.updated_at.date().isoformat()
            if article.updated_at
            else article.date.isoformat()
        )
        add_url(f"{base}/blog/{article.slug}", "weekly", "0.8", lastmod)
    lines.append("</urlset>")
    return HttpResponse("\n".join(lines) + "\n", content_type="application/xml; charset=utf-8")


def robots(request):
    """GET /robots.txt：禁止 /admin 与 /api/，声明 Sitemap 绝对地址"""
    base = _site_base(request)
    body = "\n".join(
        [
            "User-agent: *",
            "Disallow: /admin",
            "Disallow: /api/",
            "",
            f"Sitemap: {base}/sitemap.xml",
            "",
        ]
    )
    return HttpResponse(body, content_type="text/plain; charset=utf-8")


def article_share(request, slug: str):
    """GET /share/blog/<slug>：分享 / 爬虫预渲染页（草稿与不存在返回 404）"""
    article = get_object_or_404(
        Article.objects.filter(status=Article.STATUS_PUBLISHED), slug=slug
    )
    description = _article_description(article)
    cover = _absolute(request, article.cover) if article.cover else ""
    page_url = _absolute(request, f"/blog/{article.slug}")
    page_title = f"{article.title} - {SITE_TITLE}"
    date_published = article.date.isoformat()
    json_ld: dict = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": article.title,
        "description": description,
        "datePublished": date_published,
        "dateModified": article.updated_at.date().isoformat() if article.updated_at else date_published,
        "author": {"@type": "Person", "name": AUTHOR_NAME},
        "mainEntityOfPage": page_url,
    }
    if cover:
        json_ld["image"] = cover
    context = {
        "page_title": page_title,
        "title": article.title,
        "slug": article.slug,
        "description": description,
        "cover": cover,
        "page_url": page_url,
        "json_ld": _json_for_script(json_ld),
    }
    return render(request, "blog/share_article.html", context)
