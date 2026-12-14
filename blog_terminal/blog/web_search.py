# -*- coding: utf-8 -*-
"""联网搜索统一入口：搜索 API 优先 + Bing HTML 回退 + 结果缓存 + URL 清洗

AI 问答在博客知识库未命中时调用 search(query)：
1. 若配置了 WEB_SEARCH_PROVIDER（tavily / serper / brave）与 WEB_SEARCH_API_KEY，
   优先调用对应官方搜索 API；
2. API 未配置或调用失败时，在 WEB_SEARCH_FALLBACK_BING=True 下回退 Bing 网页抓取；
3. 结果按规范化查询（去空白 + 转小写 + SHA1）缓存 WEB_SEARCH_CACHE_TTL 秒（默认 600）；
4. 所有结果 URL 经 sanitize_url 清洗，仅保留 http/https 且 host 非空的绝对链接，
   其余条目丢弃（防止 javascript: / data: / 相对路径进入回答来源）。
"""

import hashlib
import logging
import re
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.core.cache import cache
from lxml import html as lxml_html

logger = logging.getLogger(__name__)

WEB_MAX_RESULTS = 5
WEB_SEARCH_TIMEOUT = 10
WEB_SEARCH_CACHE_PREFIX = "web_search:"

# Bing 网页搜索（免 Key 降级；duckduckgo 系在当前网络环境不可达）
BING_SEARCH_URL = "https://www.bing.com/search"
_BING_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# 官方搜索 API 端点
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
SERPER_SEARCH_URL = "https://google.serper.dev/search"
BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"


# ---------------- URL 清洗 ----------------

def sanitize_url(url: str) -> str:
    """清洗搜索结果 URL：只保留 http/https 且 host 非空的绝对地址

    过滤 javascript: / data: / 相对路径 / 协议相对地址（//host/path）等非法链接，
    不合法返回空串。
    """
    raw = str(url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    if not parsed.netloc or not parsed.hostname:
        return ""
    return raw


def sanitize_results(raw_results: list[dict], max_results: int = WEB_MAX_RESULTS) -> list[dict]:
    """规范化并过滤搜索结果：丢弃 URL 非法的条目，补齐字段并截断到 max_results"""
    cleaned: list[dict] = []
    for item in raw_results or []:
        if not isinstance(item, dict):
            continue
        url = sanitize_url(item.get("url") or "")
        if not url:
            continue
        cleaned.append(
            {
                "title": str(item.get("title") or "").strip() or url,
                "url": url,
                "snippet": str(item.get("snippet") or "").strip(),
            }
        )
        if len(cleaned) >= max_results:
            break
    return cleaned


# ---------------- 搜索提供商 ----------------

class WebSearchProvider:
    """搜索 API 提供商抽象：子类实现 search() 返回原始 [{title, url, snippet}]"""

    name = ""

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, max_results: int = WEB_MAX_RESULTS) -> list[dict]:
        raise NotImplementedError


class TavilyProvider(WebSearchProvider):
    """Tavily Search API（POST /search，Authorization: Bearer）"""

    name = "tavily"

    def search(self, query: str, max_results: int = WEB_MAX_RESULTS) -> list[dict]:
        resp = requests.post(
            TAVILY_SEARCH_URL,
            json={"query": query, "max_results": max_results, "search_depth": "basic"},
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=WEB_SEARCH_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json() or {}
        return [
            {
                "title": item.get("title") or "",
                "url": item.get("url") or "",
                "snippet": item.get("content") or "",
            }
            for item in (data.get("results") or [])
            if isinstance(item, dict)
        ]


class SerperProvider(WebSearchProvider):
    """Serper.dev Google Search API（POST /search，X-API-KEY 头）"""

    name = "serper"

    def search(self, query: str, max_results: int = WEB_MAX_RESULTS) -> list[dict]:
        resp = requests.post(
            SERPER_SEARCH_URL,
            json={"q": query, "num": max_results},
            headers={"X-API-KEY": self.api_key, "Content-Type": "application/json"},
            timeout=WEB_SEARCH_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json() or {}
        return [
            {
                "title": item.get("title") or "",
                "url": item.get("link") or "",
                "snippet": item.get("snippet") or "",
            }
            for item in (data.get("organic") or [])
            if isinstance(item, dict)
        ]


class BraveProvider(WebSearchProvider):
    """Brave Web Search API（GET /res/v1/web/search，X-Subscription-Token 头）"""

    name = "brave"

    def search(self, query: str, max_results: int = WEB_MAX_RESULTS) -> list[dict]:
        resp = requests.get(
            BRAVE_SEARCH_URL,
            params={"q": query, "count": max_results},
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": self.api_key,
            },
            timeout=WEB_SEARCH_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json() or {}
        web = data.get("web") or {}
        return [
            {
                "title": item.get("title") or "",
                "url": item.get("url") or "",
                "snippet": item.get("description") or "",
            }
            for item in (web.get("results") or [])
            if isinstance(item, dict)
        ]


_PROVIDERS: dict[str, type[WebSearchProvider]] = {
    TavilyProvider.name: TavilyProvider,
    SerperProvider.name: SerperProvider,
    BraveProvider.name: BraveProvider,
}


def get_api_provider() -> WebSearchProvider | None:
    """按 settings.WEB_SEARCH_PROVIDER / WEB_SEARCH_API_KEY 构造 API 提供商

    未配置、未知名称或缺少 Key 时返回 None（后续按回退开关决定是否走 Bing）。
    """
    name = (settings.WEB_SEARCH_PROVIDER or "").strip().lower()
    key = (settings.WEB_SEARCH_API_KEY or "").strip()
    cls = _PROVIDERS.get(name)
    if not cls or not key:
        return None
    return cls(key)


def bing_search(query: str, max_results: int = WEB_MAX_RESULTS) -> list[dict]:
    """Bing 网页搜索（免 Key 降级）：解析 b_algo 结果块 → [{title, url, snippet}]"""
    resp = requests.get(
        BING_SEARCH_URL,
        params={"q": query, "setlang": "zh-hans", "mkt": "zh-CN"},
        headers=_BING_HEADERS,
        timeout=WEB_SEARCH_TIMEOUT,
    )
    resp.raise_for_status()
    tree = lxml_html.fromstring(resp.text)
    results: list[dict] = []
    for node in tree.xpath('//li[contains(@class,"b_algo")]'):
        if len(results) >= max_results:
            break
        link = node.xpath(".//h2/a")
        if not link:
            continue
        snippet = node.xpath(".//p")
        results.append(
            {
                "title": link[0].text_content().strip(),
                "url": link[0].get("href") or "",
                "snippet": snippet[0].text_content().strip() if snippet else "",
            }
        )
    return results


# ---------------- 统一入口（缓存 + 回退） ----------------

def _normalize_query(query: str) -> str:
    """查询规范化：去首尾空白、折叠连续空白、转小写"""
    return re.sub(r"\s+", " ", str(query or "").strip().lower())


def _cache_key(normalized_query: str) -> str:
    digest = hashlib.sha1(normalized_query.encode("utf-8")).hexdigest()
    return f"{WEB_SEARCH_CACHE_PREFIX}{digest}"


def _search_uncached(normalized_query: str, max_results: int) -> list[dict]:
    provider = get_api_provider()
    raw: list[dict] = []
    if provider is not None:
        try:
            raw = provider.search(normalized_query, max_results)
        except Exception as e:  # noqa: BLE001
            logger.warning("联网搜索 API（%s）失败：%s", provider.name, e)
            raw = []
    if not raw and settings.WEB_SEARCH_FALLBACK_BING:
        try:
            raw = bing_search(normalized_query, max_results)
        except Exception as e:  # noqa: BLE001
            logger.warning("Bing 联网搜索失败：%s", e)
            raw = []
    cleaned = sanitize_results(raw, max_results)
    if not cleaned:
        source = provider.name if provider is not None else "none"
        logger.info("联网搜索无有效结果（provider=%s）：%s", source, normalized_query)
    return cleaned


def search(query: str, max_results: int = WEB_MAX_RESULTS) -> list[dict]:
    """统一联网搜索入口：API 优先、Bing 回退、按规范化查询缓存、URL 清洗"""
    normalized = _normalize_query(query)
    if not normalized:
        return []
    ttl = int(settings.WEB_SEARCH_CACHE_TTL or 0)
    key = _cache_key(normalized)
    if ttl > 0:
        cached = cache.get(key)
        if cached is not None:
            logger.info("web_search 缓存命中：%s", normalized)
            return list(cached)
    results = _search_uncached(normalized, max_results)
    if ttl > 0:
        try:
            cache.set(key, results, ttl)
        except Exception as e:  # noqa: BLE001
            logger.warning("web_search 缓存写入失败：%s", e)
    return results
