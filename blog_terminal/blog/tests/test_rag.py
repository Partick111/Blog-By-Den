# -*- coding: utf-8 -*-
"""RAG 测试：结构化提取/分块、专名门、多信号命中融合、嵌入日预算、eval_rag 评测命令"""

import json
import tempfile
import time
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from blog import ai_embed, ai_rag
from blog.article_text import PATH_SEP, ChunkDraft, article_to_text
from blog.management.commands.eval_rag import DEFAULT_EVAL_FILE, _load_cases
from blog.models import Article
from blog.tests.helpers import api_client, make_user

DOCS = [
    {
        "slug": "model-x",
        "title": "型号 X200-Pro 使用指南",
        "chunk_index": 0,
        "text": "X200-Pro 接线与参数配置说明，包含参数配置步骤与常见故障排查。",
        "heading_path": "使用说明",
        "tags": "[\"硬件\"]",
        "published_at": "2026-11-01",
    },
    {
        "slug": "davinci-basics",
        "title": "DaVinci Resolve 调色基础",
        "chunk_index": 0,
        "text": "DaVinci Resolve 节点式调色流程与一级校色。",
        "heading_path": "调色",
        "tags": "[\"视频\"]",
        "published_at": "2026-11-02",
    },
    {
        "slug": "rag-notes",
        "title": "RAG 检索增强入门笔记",
        "chunk_index": 0,
        "text": "RAG 的召回、重排与分块策略。",
        "heading_path": "检索",
        "tags": "[]",
        "published_at": "2026-11-03",
    },
]


def _hit(doc: dict, sim: float) -> dict:
    entity = {
        key: doc.get(key)
        for key in (
            "slug",
            "title",
            "text",
            "chunk_index",
            "heading_path",
            "tags",
            "published_at",
        )
    }
    return {"distance": sim, "entity": entity}


class FakeMilvus:
    """内存 Milvus 替身：query 返回固定行，search 返回固定命中"""

    def __init__(self, rows=None, hits=None, exists=True):
        self.rows = list(rows or [])
        self.hits = list(hits or [])
        self.exists = exists
        self.search_calls = []

    def has_collection(self, collection_name):
        return self.exists

    def query(self, **kwargs):
        return list(self.rows)

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return [list(self.hits)]


class TextExtractionTests(TestCase):
    def test_html_extraction_keeps_structure_and_drops_script(self):
        content = (
            "<h2>标题二</h2><p>段落一</p>"
            "<pre><code class=\"language-python\">def f():\n    return 1</code></pre>"
            "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
            "<p><img src=\"x.png\" alt=\"示意图\"></p>"
            "<script>alert(1)</script>"
        )
        drafts = article_to_text(Article(slug="t", title="T", content=content, format="html"))
        self.assertEqual(len(drafts), 1)
        draft = drafts[0]
        self.assertEqual(draft.heading_path, "标题二")
        self.assertIn("## 标题二", draft.text)
        self.assertIn("段落一", draft.text)
        self.assertIn("```python\ndef f():\n    return 1\n```", draft.text)
        self.assertIn("A | B\n1 | 2", draft.text)
        self.assertIn("[图片：示意图]", draft.text)
        self.assertNotIn("alert(1)", draft.text)

    def test_markdown_extraction_keeps_code_math_table_and_heading_path(self):
        content = (
            "# 一级\n\n## 二级\n\n正文 $E=mc^2$ 结束\n\n"
            "```python\ndef f():\n    return 1\n```\n\n"
            "$$\n\\sum_{i=1}^n i\n$$\n\n"
            "| A | B |\n| - | - |\n| 1 | 2 |\n\n"
            "![图](a.png)\n"
        )
        drafts = article_to_text(Article(slug="m", title="M", content=content, format="markdown"))
        self.assertEqual(len(drafts), 1)
        draft = drafts[0]
        self.assertEqual(draft.heading_path, f"一级{PATH_SEP}二级")
        self.assertIn("正文 $E=mc^2$ 结束", draft.text)
        self.assertIn("```python\ndef f():\n    return 1\n```", draft.text)
        self.assertIn("$$\n\\sum_{i=1}^n i\n$$", draft.text)
        self.assertIn("A | B\n1 | 2", draft.text)
        self.assertIn("[图片：图]", draft.text)

    def test_split_text_inherits_heading_path_and_accepts_string(self):
        chunks = ai_rag.split_text([ChunkDraft("第一段内容。", "标题 > 小节")])
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].heading_path, "标题 > 小节")
        self.assertEqual(chunks[0].text, "第一段内容。")

        plain = ai_rag.split_text("纯文本内容")
        self.assertEqual(len(plain), 1)
        self.assertEqual(plain[0].heading_path, "")
        self.assertEqual(plain[0].text, "纯文本内容")


@override_settings(
    AI_RAG_SCORE_THRESHOLD=0.35,
    AI_RAG_SCORE_THRESHOLD_LOW=0.22,
    AI_RAG_BM25_COVERAGE_MIN=0.5,
    AI_RAG_TOP_K=4,
)
class HybridSearchTests(TestCase):
    def setUp(self):
        ai_rag._invalidate_bm25()

    def tearDown(self):
        ai_rag._invalidate_bm25()

    @contextmanager
    def _patched(self, fake_client):
        with (
            mock.patch.object(ai_rag, "_client", return_value=fake_client),
            mock.patch.object(ai_rag, "active_collection", return_value="test_collection"),
            mock.patch.object(ai_rag, "_ensure_loaded"),
            mock.patch.object(ai_rag, "_supports_metadata", return_value=True),
            mock.patch.object(
                ai_rag,
                "_with_embed",
                side_effect=lambda action, fn, space=None: [0.1, 0.2, 0.3],
            ),
        ):
            yield

    def test_bm25_precise_keyword_hit_with_low_vector_counts_as_hit(self):
        client = FakeMilvus(
            rows=DOCS,
            hits=[_hit(DOCS[0], 0.26), _hit(DOCS[1], 0.18)],
        )
        with self._patched(client):
            res = ai_rag.hybrid_search("X200-Pro 参数配置")
        self.assertTrue(res["has_content"])
        self.assertEqual(res["docs"][0]["slug"], "model-x")
        self.assertGreater(res["bm25_best"], 0.0)
        self.assertGreaterEqual(res["bm25_coverage"], 0.5)
        self.assertAlmostEqual(res["best_sim"], 0.26)
        self.assertGreater(res["rrf_best"], 0.0)

    def test_strong_vector_hits_without_keyword_evidence(self):
        client = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[1], 0.61)])
        with self._patched(client):
            res = ai_rag.hybrid_search("怎么给视频调色")
        self.assertTrue(res["has_content"])
        self.assertEqual(res["docs"][0]["slug"], "davinci-basics")
        self.assertAlmostEqual(res["best_sim"], 0.61)

    def test_proper_noun_gate_rejects_unknown_ascii_at_high_vector(self):
        # cubase 不在知识库主题区：即使向量相似度 0.47 也直接判未命中
        client = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[0], 0.47)])
        with self._patched(client):
            res = ai_rag.hybrid_search("cubase 的基本使用")
        self.assertFalse(res["has_content"])
        self.assertEqual(res["docs"], [])
        self.assertAlmostEqual(res["best_sim"], 0.47)

    def test_unrelated_question_with_low_vector_rejected(self):
        client = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[2], 0.10)])
        with self._patched(client):
            res = ai_rag.hybrid_search("如何申请澳大利亚旅游签证")
        self.assertFalse(res["has_content"])
        self.assertEqual(res["bm25_best"], 0.0)
        self.assertAlmostEqual(res["best_sim"], 0.10)

    def test_keyword_hit_below_weak_vector_lower_bound_rejected(self):
        client = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[0], 0.10)])
        with self._patched(client):
            res = ai_rag.hybrid_search("X200-Pro 参数配置")
        self.assertFalse(res["has_content"])
        self.assertGreater(res["bm25_best"], 0.0)
        self.assertGreaterEqual(res["bm25_coverage"], 0.5)
        self.assertAlmostEqual(res["best_sim"], 0.10)
        self.assertEqual(res["docs"][0]["slug"], "model-x")

    def test_proper_noun_gate_at_0_36_and_chinese_threshold_boundary_reproducible(self):
        # 未知英文专名 + 向量恰 0.36：专名门判未命中
        client = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[1], 0.36)])
        with self._patched(client):
            gated = ai_rag.hybrid_search("foobar 怎么用")
        self.assertFalse(gated["has_content"])
        self.assertEqual(gated["docs"], [])
        self.assertAlmostEqual(gated["best_sim"], 0.36)

        # 中文无关问题 + 向量恰 0.36：默认阈值 0.35 下会判命中（边界误判可复现，靠评测集/调阈值约束）
        client2 = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[1], 0.36)])
        with self._patched(client2):
            hit = ai_rag.hybrid_search("如何申请澳大利亚旅游签证")
        self.assertTrue(hit["has_content"])
        with self.settings(AI_RAG_SCORE_THRESHOLD=0.4):
            client3 = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[1], 0.36)])
            with self._patched(client3):
                stricter = ai_rag.hybrid_search("如何申请澳大利亚旅游签证")
        self.assertFalse(stricter["has_content"])

    def test_empty_question_and_missing_collection_return_full_signal_fields(self):
        empty = ai_rag.hybrid_search("   ")
        self.assertEqual(
            empty,
            {
                "docs": [],
                "has_content": False,
                "best_sim": 0.0,
                "bm25_best": 0.0,
                "bm25_coverage": 0.0,
                "rrf_best": 0.0,
            },
        )
        client = FakeMilvus(rows=[], hits=[], exists=False)
        with self._patched(client):
            missing = ai_rag.hybrid_search("X200-Pro 参数配置")
        self.assertFalse(missing["has_content"])
        self.assertEqual(missing["docs"], [])
        for key in ("best_sim", "bm25_best", "bm25_coverage", "rrf_best"):
            self.assertIn(key, missing)


class EmbedBudgetTests(TestCase):
    def setUp(self):
        cache.clear()
        ai_rag._invalidate_bm25()

    def tearDown(self):
        ai_rag._invalidate_bm25()

    @staticmethod
    def _provider():
        return SimpleNamespace(
            key="primary",
            label="主嵌入",
            model="openai:test-model",
            model_name="test-model",
            display="主嵌入 test-model",
        )

    @staticmethod
    def _budget_key():
        return f"{ai_rag.EMBED_BUDGET_KEY_PREFIX}{time.strftime('%Y%m%d')}"

    def test_with_embed_rejects_over_daily_budget_without_external_call(self):
        provider = self._provider()
        fn = mock.Mock(return_value="ok")
        with (
            override_settings(AI_EMBED_DAILY_BUDGET=1),
            mock.patch.object(ai_embed, "providers", return_value=[provider]),
            mock.patch.object(ai_embed, "candidates", return_value=[provider]),
            mock.patch.object(ai_embed, "client", return_value=object()) as client_fn,
            mock.patch.object(ai_embed, "mark_success"),
            mock.patch.object(ai_rag, "current_space", return_value="test-model"),
        ):
            self.assertEqual(ai_rag._with_embed("嵌入模型调用", fn), "ok")
            self.assertEqual(fn.call_count, 1)
            self.assertEqual(client_fn.call_count, 1)
            with self.assertRaises(ai_rag.RAGConfigError) as ctx:
                ai_rag._with_embed("嵌入模型调用", fn)
            self.assertEqual(str(ctx.exception), "今日 AI 检索额度已用完，请明天再试")
            self.assertEqual(fn.call_count, 1)
            self.assertEqual(client_fn.call_count, 1)

    def test_hybrid_search_over_budget_raises_before_embedding(self):
        cache.set(self._budget_key(), 1, timeout=3600)
        provider = self._provider()
        client = FakeMilvus(rows=DOCS, hits=[_hit(DOCS[0], 0.5)])
        embed_client = mock.Mock()
        with (
            override_settings(AI_EMBED_DAILY_BUDGET=1),
            mock.patch.object(ai_rag, "_client", return_value=client),
            mock.patch.object(ai_rag, "active_collection", return_value="test_collection"),
            mock.patch.object(ai_rag, "_ensure_loaded"),
            mock.patch.object(ai_rag, "_supports_metadata", return_value=True),
            mock.patch.object(ai_rag, "current_space", return_value="test-model"),
            mock.patch.object(ai_embed, "providers", return_value=[provider]),
            mock.patch.object(ai_embed, "client", embed_client),
        ):
            with self.assertRaises(ai_rag.RAGConfigError) as ctx:
                ai_rag.hybrid_search("X200-Pro 参数配置")
        self.assertEqual(str(ctx.exception), "今日 AI 检索额度已用完，请明天再试")
        embed_client.assert_not_called()
        self.assertEqual(client.search_calls, [])

    def test_chat_view_returns_400_with_budget_message(self):
        user = make_user(username="reader")
        with mock.patch(
            "blog.views.run_qa",
            side_effect=ai_rag.RAGConfigError("今日 AI 检索额度已用完，请明天再试"),
        ):
            resp = api_client(user).post("/api/ai/chat/", {"message": "你好"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "今日 AI 检索额度已用完，请明天再试")


class EvalRagCommandTests(TestCase):
    @staticmethod
    def _write_cases(directory: str, cases: list[dict], name: str = "cases.jsonl") -> Path:
        path = Path(directory) / name
        lines = [json.dumps(case, ensure_ascii=False) for case in cases]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    @staticmethod
    def _result(has_content: bool, slugs: list[str]) -> dict:
        return {
            "docs": [{"slug": slug} for slug in slugs],
            "has_content": has_content,
            "best_sim": 0.5 if has_content else 0.1,
            "bm25_best": 0.0,
            "bm25_coverage": 0.0,
            "rrf_best": 0.0,
        }

    def test_outputs_tp_fp_fn_tn_and_slug_mismatch(self):
        cases = [
            {"question": "命中且文章正确", "expect_slugs": ["a"], "note": "正例"},
            {"question": "命中但文章不符", "expect_slugs": ["a"], "note": ""},
            {"question": "漏召回", "expect_slugs": ["a"], "note": ""},
            {"question": "正确拒答", "expect_slugs": [], "note": ""},
            {"question": "误召回", "expect_slugs": [], "note": ""},
        ]
        results = {
            "命中且文章正确": self._result(True, ["a"]),
            "命中但文章不符": self._result(True, ["b"]),
            "漏召回": self._result(False, []),
            "正确拒答": self._result(False, []),
            "误召回": self._result(True, ["a", "a"]),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_cases(tmp, cases)
            out = StringIO()
            with mock.patch.object(ai_rag, "hybrid_search", side_effect=lambda q: results[q]):
                call_command("eval_rag", file=str(path), stdout=out)
            text = out.getvalue()
            self.assertIn("TP=2 FP=1 FN=1 TN=1", text)
            self.assertIn("文章不符 1", text)
            self.assertIn("[漏召回]", text)
            self.assertIn("[文章不符]", text)
            self.assertIn("[误召回]", text)

            with mock.patch.object(ai_rag, "hybrid_search", side_effect=lambda q: results[q]):
                with self.assertRaises(CommandError):
                    call_command("eval_rag", file=str(path), strict=True, stdout=StringIO())

    def test_strict_passes_when_all_cases_correct(self):
        cases = [
            {"question": "q1", "expect_slugs": ["a"], "note": ""},
            {"question": "q2", "expect_slugs": [], "note": ""},
        ]
        results = {"q1": self._result(True, ["a"]), "q2": self._result(False, [])}
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_cases(tmp, cases)
            out = StringIO()
            with mock.patch.object(ai_rag, "hybrid_search", side_effect=lambda q: results[q]):
                call_command("eval_rag", file=str(path), strict=True, stdout=out)
            self.assertIn("TP=1 FP=0 FN=0 TN=1", out.getvalue())

    def test_invalid_or_missing_eval_file_raises_command_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.jsonl"
            bad.write_text('{"expect_slugs": []}\n', encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("eval_rag", file=str(bad), stdout=StringIO())
            broken = Path(tmp) / "broken.jsonl"
            broken.write_text("{not json}\n", encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("eval_rag", file=str(broken), stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command("eval_rag", file=str(Path(tmp) / "missing.jsonl"), stdout=StringIO())

    def test_default_eval_set_has_hits_and_rejects(self):
        cases = _load_cases(DEFAULT_EVAL_FILE)
        positives = [case for case in cases if case["expect"]]
        negatives = [case for case in cases if not case["expect"]]
        self.assertGreaterEqual(len(positives), 5)
        self.assertGreaterEqual(len(negatives), 3)
