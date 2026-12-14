# -*- coding: utf-8 -*-
"""问答图测试：query rewrite（单轮跳过/多轮改写/快速通道/超时异常回退）、检索与联网使用改写问题、历史不含 search_query"""

import time
import uuid
from unittest import mock

from django.test import TestCase
from langchain_core.messages import AIMessage, HumanMessage

from blog import ai_graph, ai_rag
from blog.checkpointer import get_checkpointer
from blog.models import Article
from blog.tests.helpers import make_article


class FakeLLM:
    """对话模型替身：字符串入参视为改写 prompt，消息列表入参视为生成回答"""

    def __init__(
        self,
        rewrite_replies=None,
        chat_reply="参考《示例文章》的回答",
        rewrite_error=None,
        rewrite_delay=0.0,
    ):
        self.rewrite_replies = (
            list(rewrite_replies) if rewrite_replies is not None else ["改写后的问题"]
        )
        self.chat_reply = chat_reply
        self.rewrite_error = rewrite_error
        self.rewrite_delay = rewrite_delay
        self.rewrite_prompts: list[str] = []
        self.chat_calls: list[list] = []
        self.bind_kwargs: list[dict] = []

    def bind(self, **kwargs):
        self.bind_kwargs.append(kwargs)
        return self

    def _next_rewrite(self) -> str:
        if not self.rewrite_replies:
            return ""
        if len(self.rewrite_replies) == 1:
            return self.rewrite_replies[0]
        return self.rewrite_replies.pop(0)

    def invoke(self, messages):
        if isinstance(messages, str):
            self.rewrite_prompts.append(messages)
            if self.rewrite_delay:
                time.sleep(self.rewrite_delay)
            if self.rewrite_error is not None:
                raise self.rewrite_error
            return AIMessage(content=self._next_rewrite())
        self.chat_calls.append(messages)
        return AIMessage(content=self.chat_reply)


def multi_turn_state(question="它有什么缺点"):
    return {
        "messages": [
            HumanMessage("RAG 检索增强有什么优点"),
            AIMessage("它支持检索与重排。"),
            HumanMessage(question),
        ]
    }


class RewriteNodeTests(TestCase):
    def test_single_turn_skips_llm(self):
        llm = FakeLLM(rewrite_replies=["不应调用"])
        out = ai_graph._rewrite_node(llm)({"messages": [HumanMessage("它有什么缺点")]})
        self.assertEqual(out, {"search_query": "它有什么缺点"})
        self.assertEqual(llm.rewrite_prompts, [])
        self.assertEqual(llm.bind_kwargs, [])

    def test_multi_turn_rewrites_and_logs(self):
        llm = FakeLLM(rewrite_replies=["RAG 检索增强有哪些缺点"])
        with self.assertLogs("blog.ai_graph", level="INFO") as logs:
            out = ai_graph._rewrite_node(llm)(multi_turn_state())
        self.assertEqual(out, {"search_query": "RAG 检索增强有哪些缺点"})
        self.assertEqual(len(llm.rewrite_prompts), 1)
        prompt = llm.rewrite_prompts[0]
        self.assertIn("访客：RAG 检索增强有什么优点", prompt)
        self.assertIn("助手：它支持检索与重排。", prompt)
        self.assertIn("最新问题：它有什么缺点", prompt)
        self.assertEqual(llm.bind_kwargs, [{"max_tokens": 80}])
        self.assertTrue(
            any(
                "rewrite: 它有什么缺点 → RAG 检索增强有哪些缺点" in line
                for line in logs.output
            )
        )

    def test_fast_path_skips_llm_for_long_standalone_question(self):
        llm = FakeLLM(rewrite_replies=["不应调用"])
        question = "Vue3 组合式 API 怎么写组件逻辑"
        self.assertGreaterEqual(len(question), ai_graph.REWRITE_FAST_MIN_LEN)
        state = {
            "messages": [
                HumanMessage("上一个问题"),
                AIMessage("上一个回答"),
                HumanMessage(question),
            ]
        }
        out = ai_graph._rewrite_node(llm)(state)
        self.assertEqual(out, {"search_query": question})
        self.assertEqual(llm.rewrite_prompts, [])

    def test_short_follow_up_without_ref_words_still_rewrites(self):
        llm = FakeLLM(rewrite_replies=["RAG 检索增强的缺点"])
        state = {
            "messages": [
                HumanMessage("介绍 RAG"),
                AIMessage("好的"),
                HumanMessage("怎么用"),
            ]
        }
        out = ai_graph._rewrite_node(llm)(state)
        self.assertEqual(out, {"search_query": "RAG 检索增强的缺点"})
        self.assertEqual(len(llm.rewrite_prompts), 1)

    def test_timeout_falls_back_to_original_question(self):
        llm = FakeLLM(rewrite_delay=0.2)
        with mock.patch.object(ai_graph, "REWRITE_TIMEOUT", 0.02):
            with self.assertLogs("blog.ai_graph", level="WARNING") as logs:
                out = ai_graph._rewrite_node(llm)(multi_turn_state())
        self.assertEqual(out, {"search_query": "它有什么缺点"})
        self.assertTrue(any("超时" in line for line in logs.output))

    def test_error_empty_same_and_multiline_reply_fallbacks(self):
        state = multi_turn_state()

        err_llm = FakeLLM(rewrite_error=RuntimeError("boom"))
        with self.assertLogs("blog.ai_graph", level="WARNING"):
            out_err = ai_graph._rewrite_node(err_llm)(state)
        self.assertEqual(out_err, {"search_query": "它有什么缺点"})

        out_empty = ai_graph._rewrite_node(FakeLLM(rewrite_replies=["   "]))(state)
        self.assertEqual(out_empty, {"search_query": "它有什么缺点"})

        out_same = ai_graph._rewrite_node(FakeLLM(rewrite_replies=["它有什么缺点"]))(state)
        self.assertEqual(out_same, {"search_query": "它有什么缺点"})

        out_quoted = ai_graph._rewrite_node(
            FakeLLM(rewrite_replies=["  「RAG 检索增强有哪些缺点」  "])
        )(state)
        self.assertEqual(out_quoted, {"search_query": "RAG 检索增强有哪些缺点"})

        out_multi = ai_graph._rewrite_node(
            FakeLLM(rewrite_replies=["RAG 检索增强有哪些缺点\n补充解释"])
        )(state)
        self.assertEqual(out_multi, {"search_query": "RAG 检索增强有哪些缺点"})


class GraphNodeTests(TestCase):
    def setUp(self):
        make_article(slug="alive", title="示例文章")
        make_article(
            slug="draft-one",
            title="草稿",
            status=Article.STATUS_DRAFT,
            content="<p>草稿正文</p>",
        )

    def test_retrieve_uses_search_query_and_filters_orphans(self):
        docs = [
            {"slug": "alive", "title": "示例文章", "text": "正文", "vector_sim": 0.8},
            {"slug": "draft-one", "title": "草稿", "text": "草稿正文", "vector_sim": 0.7},
            {"slug": "ghost", "title": "已删除", "text": "旧向量", "vector_sim": 0.9},
        ]
        with mock.patch.object(
            ai_rag, "hybrid_search", return_value={"docs": docs, "has_content": True}
        ) as search:
            out = ai_graph._retrieve_node(
                {
                    "messages": [HumanMessage("它有什么缺点")],
                    "search_query": "RAG 检索增强有哪些缺点",
                }
            )
        search.assert_called_once_with("RAG 检索增强有哪些缺点")
        self.assertTrue(out["has_context"])
        self.assertEqual([doc["slug"] for doc in out["docs"]], ["alive"])

        with mock.patch.object(
            ai_rag, "hybrid_search", return_value={"docs": docs[1:], "has_content": True}
        ):
            orphan = ai_graph._retrieve_node({"messages": [HumanMessage("原问题")]})
        self.assertEqual(orphan, {"docs": [], "has_context": False})

        with mock.patch.object(
            ai_rag, "hybrid_search", return_value={"docs": [docs[0]], "has_content": True}
        ) as fallback_search:
            ai_graph._retrieve_node(
                {"messages": [HumanMessage("原问题")], "search_query": "  "}
            )
        fallback_search.assert_called_once_with("原问题")

    def test_web_search_node_uses_search_query(self):
        results = [{"title": "t", "url": "https://example.com", "snippet": "s"}]
        with mock.patch.object(ai_graph.web_search, "search", return_value=results) as web:
            out = ai_graph._web_search_node(
                {
                    "messages": [HumanMessage("它怎么部署")],
                    "search_query": "Vue3 项目怎么部署",
                }
            )
        web.assert_called_once_with("Vue3 项目怎么部署")
        self.assertEqual(out["web_results"], results)

        with mock.patch.object(ai_graph.web_search, "search", return_value=[]) as fallback_web:
            ai_graph._web_search_node({"messages": [HumanMessage("原问题")]})
        fallback_web.assert_called_once_with("原问题")

    def test_notice_and_generate_use_original_question(self):
        notice = ai_graph._no_content_node(
            {"messages": [HumanMessage("它有什么缺点")], "search_query": "改写问题"}
        )
        self.assertEqual(
            notice, {"notice": "关于「它有什么缺点」，博客中没有找到相应内容。"}
        )

        llm = FakeLLM(chat_reply="根据《示例文章》，它有几个缺点。")
        docs = [{"slug": "alive", "title": "示例文章", "text": "正文内容", "vector_sim": 0.8}]
        out = ai_graph._generate_node(llm)(
            {
                "messages": [HumanMessage("它有什么缺点")],
                "search_query": "改写问题",
                "docs": docs,
            }
        )
        self.assertEqual(out["answer"], "根据《示例文章》，它有几个缺点。")
        self.assertEqual(
            out["sources"], [{"type": "blog", "title": "示例文章", "slug": "alive"}]
        )
        self.assertFalse(out["used_web"])
        human_content = llm.chat_calls[0][-1].content
        self.assertIn("访客的问题：它有什么缺点", human_content)
        self.assertNotIn("改写问题", human_content)


class GraphEndToEndTests(TestCase):
    def setUp(self):
        make_article(
            slug="alive",
            title="示例文章",
            content="<p>RAG 检索增强优点与缺点介绍。</p>",
        )

    def test_single_turn_does_not_call_rewrite_llm(self):
        llm = FakeLLM(rewrite_replies=["不应调用"])
        docs = [{"slug": "alive", "title": "示例文章", "text": "正文内容", "vector_sim": 0.8}]
        with mock.patch.object(
            ai_rag, "hybrid_search", return_value={"docs": docs, "has_content": True}
        ) as search:
            app = ai_graph.build_graph(llm)
            state = app.invoke({"messages": [HumanMessage("单轮问题")]})
        self.assertEqual(llm.rewrite_prompts, [])
        self.assertEqual(len(llm.chat_calls), 1)
        search.assert_called_once_with("单轮问题")
        self.assertEqual(state["answer"], "参考《示例文章》的回答")
        self.assertFalse(state["used_web"])

    def test_multi_turn_rewrite_hits_topic_and_history_excludes_search_query(self):
        llm = FakeLLM(
            rewrite_replies=["RAG 检索增强有哪些缺点"],
            chat_reply="参考《示例文章》的回答",
        )
        docs = [
            {
                "slug": "alive",
                "title": "示例文章",
                "text": "RAG 检索增强优点与缺点介绍。",
                "vector_sim": 0.8,
            }
        ]
        queries: list[str] = []

        def fake_search(question, top_k=None):
            queries.append(question)
            return {"docs": docs, "has_content": True}

        thread_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}}
        with mock.patch.object(ai_rag, "hybrid_search", side_effect=fake_search):
            app = ai_graph.build_graph(llm, checkpointer=get_checkpointer())
            app.invoke(
                {"messages": [HumanMessage("RAG 检索增强有什么优点")]}, config
            )
            with self.assertLogs("blog.ai_graph", level="INFO") as logs:
                second = app.invoke({"messages": [HumanMessage("它有什么缺点")]}, config)

        self.assertEqual(queries, ["RAG 检索增强有什么优点", "RAG 检索增强有哪些缺点"])
        self.assertEqual(len(llm.rewrite_prompts), 1)
        self.assertIn("访客：RAG 检索增强有什么优点", llm.rewrite_prompts[0])
        self.assertTrue(
            any(
                "rewrite: 它有什么缺点 → RAG 检索增强有哪些缺点" in line
                for line in logs.output
            )
        )
        self.assertTrue(second["has_context"])
        self.assertEqual(second["sources"][0]["slug"], "alive")

        messages = ai_graph.load_thread_messages(thread_id)
        self.assertEqual([msg["role"] for msg in messages], ["user", "ai", "user", "ai"])
        self.assertEqual(messages[0]["content"], "RAG 检索增强有什么优点")
        self.assertEqual(messages[1]["content"], "参考《示例文章》的回答")
        self.assertEqual(messages[2]["content"], "它有什么缺点")
        self.assertEqual(messages[3]["content"], "参考《示例文章》的回答")
        for msg in messages:
            self.assertNotIn("RAG 检索增强有哪些缺点", msg["content"])
