# -*- coding: utf-8 -*-
"""联网搜索测试：URL 清洗、三家 API 提供商解析、缓存/回退、拒答规则与 web_answer 防御性过滤"""

from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from langchain_core.messages import AIMessage, HumanMessage

from blog import ai_graph, web_search


class FakeResponse:
    """requests 响应替身：支持 json()/text/raise_for_status()"""

    def __init__(self, data=None, text="", error=None):
        self._data = data
        self.text = text
        self._error = error

    def raise_for_status(self):
        if self._error is not None:
            raise self._error

    def json(self):
        return self._data


class FakeLLM:
    """对话模型替身：记录收到的消息并返回固定回答"""

    def __init__(self, reply="基于搜索结果的总结"):
        self.reply = reply
        self.calls: list[list] = []

    def invoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content=self.reply)


class SanitizeTests(TestCase):
    def test_sanitize_url_keeps_only_absolute_http_https(self):
        self.assertEqual(web_search.sanitize_url("  https://example.com/a?b=1  "), "https://example.com/a?b=1")
        self.assertEqual(web_search.sanitize_url("http://example.com"), "http://example.com")
        for bad in (
            "",
            "   ",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "/relative/path",
            "//example.com/protocol-relative",
            "ftp://example.com/file",
            "https://example.com/a b",
            "https://",
        ):
            self.assertEqual(web_search.sanitize_url(bad), "", bad)

    def test_sanitize_results_filters_fills_and_truncates(self):
        raw = [
            {"title": "  A  ", "url": "https://example.com/a", "snippet": "  s1  "},
            "not-a-dict",
            {"title": "Bad", "url": "javascript:alert(1)", "snippet": "x"},
            {"url": "https://example.com/no-title", "snippet": None},
            {"title": "C", "url": "https://example.com/c", "snippet": "s3"},
        ]
        cleaned = web_search.sanitize_results(raw, max_results=5)
        self.assertEqual(
            cleaned,
            [
                {"title": "A", "url": "https://example.com/a", "snippet": "s1"},
                {
                    "title": "https://example.com/no-title",
                    "url": "https://example.com/no-title",
                    "snippet": "",
                },
                {"title": "C", "url": "https://example.com/c", "snippet": "s3"},
            ],
        )
        self.assertEqual(len(web_search.sanitize_results(raw, max_results=1)), 1)
        self.assertEqual(web_search.sanitize_results(None), [])


class ProviderTests(TestCase):
    def test_tavily_provider_request_and_parse(self):
        resp = FakeResponse(
            data={
                "results": [
                    {"title": "T1", "url": "https://example.com/1", "content": "C1"},
                    "bad",
                ]
            }
        )
        with mock.patch.object(web_search.requests, "post", return_value=resp) as post:
            out = web_search.TavilyProvider("key-t").search("测试问题", max_results=3)
        self.assertEqual(
            out, [{"title": "T1", "url": "https://example.com/1", "snippet": "C1"}]
        )
        args, kwargs = post.call_args
        self.assertEqual(args[0], web_search.TAVILY_SEARCH_URL)
        self.assertEqual(
            kwargs["json"],
            {"query": "测试问题", "max_results": 3, "search_depth": "basic"},
        )
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer key-t")
        self.assertEqual(kwargs["timeout"], web_search.WEB_SEARCH_TIMEOUT)

    def test_serper_provider_request_and_parse(self):
        resp = FakeResponse(
            data={
                "organic": [
                    {"title": "S1", "link": "https://example.com/s1", "snippet": "snippet1"}
                ]
            }
        )
        with mock.patch.object(web_search.requests, "post", return_value=resp) as post:
            out = web_search.SerperProvider("key-s").search("q", max_results=2)
        self.assertEqual(
            out,
            [{"title": "S1", "url": "https://example.com/s1", "snippet": "snippet1"}],
        )
        _, kwargs = post.call_args
        self.assertEqual(kwargs["json"], {"q": "q", "num": 2})
        self.assertEqual(kwargs["headers"]["X-API-KEY"], "key-s")

    def test_brave_provider_request_and_parse(self):
        resp = FakeResponse(
            data={
                "web": {
                    "results": [
                        {
                            "title": "B1",
                            "url": "https://example.com/b1",
                            "description": "desc1",
                        }
                    ]
                }
            }
        )
        with mock.patch.object(web_search.requests, "get", return_value=resp) as get:
            out = web_search.BraveProvider("key-b").search("q", max_results=4)
        self.assertEqual(
            out,
            [{"title": "B1", "url": "https://example.com/b1", "snippet": "desc1"}],
        )
        _, kwargs = get.call_args
        self.assertEqual(kwargs["params"], {"q": "q", "count": 4})
        self.assertEqual(kwargs["headers"]["X-Subscription-Token"], "key-b")

    def test_bing_search_parses_html(self):
        html = (
            '<html><body>'
            '<li class="b_algo"><h2><a href="https://example.com/a">Title A</a></h2>'
            '<p>Snippet A</p></li>'
            '<li class="b_algo"><h2><a href="https://example.com/b">Title B</a></h2></li>'
            '</body></html>'
        )
        with mock.patch.object(
            web_search.requests, "get", return_value=FakeResponse(text=html)
        ) as get:
            out = web_search.bing_search("query", max_results=5)
        self.assertEqual(
            out,
            [
                {"title": "Title A", "url": "https://example.com/a", "snippet": "Snippet A"},
                {"title": "Title B", "url": "https://example.com/b", "snippet": ""},
            ],
        )
        args, kwargs = get.call_args
        self.assertEqual(args[0], web_search.BING_SEARCH_URL)
        self.assertEqual(kwargs["params"]["q"], "query")
        self.assertEqual(kwargs["timeout"], web_search.WEB_SEARCH_TIMEOUT)


@override_settings(
    WEB_SEARCH_PROVIDER="",
    WEB_SEARCH_API_KEY="",
    WEB_SEARCH_FALLBACK_BING=True,
    WEB_SEARCH_CACHE_TTL=600,
)
class SearchEntryTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_configured_api_provider_used_without_bing(self):
        resp = FakeResponse(
            data={
                "results": [
                    {"title": "T", "url": "https://example.com/t", "content": "C"},
                    {"title": "Bad", "url": "javascript:alert(1)", "content": "x"},
                ]
            }
        )
        with override_settings(
            WEB_SEARCH_PROVIDER="Tavily", WEB_SEARCH_API_KEY="key-t"
        ):
            with mock.patch.object(
                web_search.requests, "post", return_value=resp
            ) as post, mock.patch.object(web_search, "bing_search") as bing:
                out = web_search.search("  Test   Query ")
        # 传给 API 的查询已规范化（去空白 + 小写）
        self.assertEqual(post.call_args.kwargs["json"]["query"], "test query")
        self.assertEqual(
            out, [{"title": "T", "url": "https://example.com/t", "snippet": "C"}]
        )
        bing.assert_not_called()

    def test_api_failure_falls_back_to_bing_with_warning(self):
        bing_results = [{"title": "B", "url": "https://example.com/b", "snippet": "s"}]
        with override_settings(
            WEB_SEARCH_PROVIDER="serper", WEB_SEARCH_API_KEY="key-s"
        ):
            with mock.patch.object(
                web_search.requests,
                "post",
                return_value=FakeResponse(error=RuntimeError("timeout")),
            ), mock.patch.object(
                web_search, "bing_search", return_value=bing_results
            ) as bing:
                with self.assertLogs("blog.web_search", level="WARNING") as logs:
                    out = web_search.search("question")
        self.assertEqual(out, bing_results)
        bing.assert_called_once_with("question", web_search.WEB_MAX_RESULTS)
        self.assertTrue(any("联网搜索 API（serper）失败" in line for line in logs.output))

    def test_no_api_config_uses_bing_and_sanitizes_results(self):
        raw = [
            {"title": "OK", "url": "https://example.com/ok", "snippet": "s"},
            {"title": "Bad", "url": "javascript:alert(1)", "snippet": "x"},
            {"title": "Rel", "url": "/relative", "snippet": "x"},
        ]
        with mock.patch.object(web_search, "bing_search", return_value=raw) as bing:
            out = web_search.search("Question")
        bing.assert_called_once_with("question", web_search.WEB_MAX_RESULTS)
        self.assertEqual(
            out, [{"title": "OK", "url": "https://example.com/ok", "snippet": "s"}]
        )

    def test_fallback_disabled_returns_empty_without_request(self):
        with override_settings(WEB_SEARCH_FALLBACK_BING=False):
            with mock.patch.object(web_search.requests, "get") as get, mock.patch.object(
                web_search.requests, "post"
            ) as post, mock.patch.object(web_search, "bing_search") as bing:
                out = web_search.search("question")
        self.assertEqual(out, [])
        get.assert_not_called()
        post.assert_not_called()
        bing.assert_not_called()

    def test_bing_exception_returns_empty(self):
        with mock.patch.object(
            web_search, "bing_search", side_effect=RuntimeError("network down")
        ):
            with self.assertLogs("blog.web_search", level="WARNING") as logs:
                out = web_search.search("question")
        self.assertEqual(out, [])
        self.assertTrue(any("Bing 联网搜索失败" in line for line in logs.output))

    def test_cache_hit_by_normalized_query(self):
        results = [{"title": "T", "url": "https://example.com/t", "snippet": "s"}]
        with mock.patch.object(web_search, "bing_search", return_value=results) as bing:
            first = web_search.search("Vue3 Deploy")
            with self.assertLogs("blog.web_search", level="INFO") as logs:
                second = web_search.search("  vue3   deploy ")
        self.assertEqual(first, results)
        self.assertEqual(second, results)
        bing.assert_called_once_with("vue3 deploy", web_search.WEB_MAX_RESULTS)
        self.assertTrue(any("web_search 缓存命中：vue3 deploy" in line for line in logs.output))

    def test_cache_disabled_when_ttl_zero(self):
        with override_settings(WEB_SEARCH_CACHE_TTL=0):
            with mock.patch.object(
                web_search, "bing_search", return_value=[]
            ) as bing:
                web_search.search("q")
                web_search.search("q")
        self.assertEqual(bing.call_count, 2)

    def test_empty_query_returns_empty_without_cache(self):
        with mock.patch.object(web_search, "bing_search") as bing:
            self.assertEqual(web_search.search("   "), [])
            self.assertEqual(web_search.search(None), [])
        bing.assert_not_called()


class WebAnswerNodeTests(TestCase):
    def test_web_system_contains_refusal_rule(self):
        self.assertIn("不要编造", ai_graph.WEB_SYSTEM)
        self.assertIn("宁可拒答", ai_graph.WEB_SYSTEM)

    def test_empty_results_refuses_without_calling_llm(self):
        llm = FakeLLM()
        out = ai_graph._web_answer_node(llm)(
            {
                "messages": [HumanMessage("问题")],
                "notice": "关于「问题」，博客中没有找到相应内容。",
                "web_results": [],
            }
        )
        self.assertEqual(llm.calls, [])
        self.assertIn("联网搜索也暂时没有找到有效信息", out["answer"])
        self.assertEqual(out["sources"], [])
        self.assertTrue(out["used_web"])

    def test_all_invalid_urls_treated_as_no_results(self):
        llm = FakeLLM()
        out = ai_graph._web_answer_node(llm)(
            {
                "messages": [HumanMessage("问题")],
                "web_results": [
                    {"title": "X", "url": "javascript:alert(1)", "snippet": "x"},
                    {"title": "Y", "url": "/relative", "snippet": "y"},
                ],
            }
        )
        self.assertEqual(llm.calls, [])
        self.assertIn("联网搜索也暂时没有找到有效信息", out["answer"])
        self.assertEqual(out["sources"], [])

    def test_valid_results_generate_answer_and_filter_sources(self):
        llm = FakeLLM(reply="总结内容")
        out = ai_graph._web_answer_node(llm)(
            {
                "messages": [HumanMessage("问题")],
                "notice": "关于「问题」，博客中没有找到相应内容。",
                "web_results": [
                    {"title": "Good", "url": "https://example.com/good", "snippet": "good"},
                    {"title": "Bad", "url": "javascript:alert(1)", "snippet": "bad"},
                ],
            }
        )
        self.assertEqual(len(llm.calls), 1)
        human_content = llm.calls[0][-1].content
        self.assertIn("https://example.com/good", human_content)
        self.assertNotIn("javascript:", human_content)
        self.assertIn("总结内容", out["answer"])
        self.assertEqual(
            out["sources"],
            [{"type": "web", "title": "Good", "url": "https://example.com/good"}],
        )
        self.assertTrue(out["used_web"])
