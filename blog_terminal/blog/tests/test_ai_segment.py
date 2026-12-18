# -*- coding: utf-8 -*-
"""AI 智能排版分段接口测试：权限 / 入参校验 / 模型配置 / 输出校验与重试 / 解析单测"""

import json
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings

from blog import ai_segment
from blog.tests.helpers import (
    OTHER_FERNET_KEY,
    TEST_FERNET_KEY,
    api_client,
    make_superuser,
    make_user,
)

SEGMENT_URL = "/api/ai/segment/"
CONFIG_URL = "/api/ai/config/"
PLAIN_KEY = "sk-1234567890abcdef"


def _llm_payload() -> dict:
    return {
        "llm": {
            "provider": "deepseek",
            "model": "deepseek-chat",
            "base_url": "https://api.deepseek.com",
            "api_key": PLAIN_KEY,
        }
    }


def _reply(paragraphs: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(content=json.dumps({"paragraphs": paragraphs}, ensure_ascii=False))


class ParseLlmReplyTests(SimpleTestCase):
    def test_accepts_plain_and_fenced_json(self):
        text = "标题\n第一段。"
        spans = [
            {"start": 0, "end": 2, "type": "h2"},
            {"start": 3, "end": 7, "type": "paragraph"},
        ]
        raw = json.dumps({"paragraphs": spans}, ensure_ascii=False)
        parsed, err = ai_segment.parse_llm_reply(raw, text)
        self.assertIsNone(err)
        self.assertEqual(parsed, spans)

        fenced, err = ai_segment.parse_llm_reply(f"```json\n{raw}\n```", text)
        self.assertIsNone(err)
        self.assertEqual(fenced, spans)

        prefixed, err = ai_segment.parse_llm_reply(f"结果如下：\n{raw}\n完毕", text)
        self.assertIsNone(err)
        self.assertEqual(prefixed, spans)

    def test_gaps_on_whitespace_are_allowed(self):
        text = "  第一句。 第二句。"
        spans = [
            {"start": 2, "end": 6, "type": "paragraph"},
            {"start": 7, "end": 11, "type": "paragraph"},
        ]
        parsed, err = ai_segment.validate_spans({"paragraphs": spans}, text)
        self.assertIsNone(err)
        self.assertEqual(parsed, spans)

    def test_rejects_non_json_output(self):
        text = "第一句。第二句。"
        for raw in ("", "   ", "抱歉，我无法输出", "null", "[]"):
            with self.subTest(raw=raw):
                parsed, err = ai_segment.parse_llm_reply(raw, text)
                self.assertIsNone(parsed)
                self.assertIn("不是合法 JSON", err)

    def test_validate_spans_rejects_bad_structure(self):
        text = "第一句。第二句。"
        ok_span = {"start": 0, "end": 8, "type": "paragraph"}
        cases = [
            (None, "不是 JSON 对象"),
            ({"paragraphs": []}, "缺少非空的 paragraphs 数组"),
            ({"paragraphs": "x"}, "缺少非空的 paragraphs 数组"),
            ({"paragraphs": ["x"]}, "不是对象"),
            ({"paragraphs": [{**ok_span, "type": "h1"}]}, "type 不合法"),
            ({"paragraphs": [{**ok_span, "end": 4}]}, "未被片段覆盖"),
            (
                {
                    "paragraphs": [
                        {**ok_span, "end": 5},
                        {**ok_span, "start": 4},
                    ]
                },
                "重叠或乱序",
            ),
            ({"paragraphs": [ok_span, {**ok_span, "start": 6}]}, "重叠或乱序"),
            ({"paragraphs": [{**ok_span, "end": 99}]}, "偏移越界"),
            ({"paragraphs": [{**ok_span, "start": 3, "end": 3}]}, "偏移越界"),
            ({"paragraphs": [{**ok_span, "start": -1}]}, "偏移越界"),
            ({"paragraphs": [{**ok_span, "start": "0"}]}, "不是整数"),
            ({"paragraphs": [{**ok_span, "start": False}]}, "不是整数"),
        ]
        for payload, expected in cases:
            with self.subTest(expected=expected, payload=payload):
                parsed, err = ai_segment.validate_spans(payload, text)
                self.assertIsNone(parsed)
                self.assertIn(expected, err)

    def test_rejects_blank_only_span(self):
        text = "第一句。 第二句。"
        parsed, err = ai_segment.validate_spans(
            {
                "paragraphs": [
                    {"start": 0, "end": 4, "type": "paragraph"},
                    {"start": 4, "end": 5, "type": "paragraph"},
                    {"start": 5, "end": 9, "type": "paragraph"},
                ]
            },
            text,
        )
        self.assertIsNone(parsed)
        self.assertIn("不含正文文字", err)

    def test_validate_spans_requires_covering_trailing_text(self):
        text = "第一句。第二句。"
        parsed, err = ai_segment.validate_spans(
            {"paragraphs": [{"start": 0, "end": 4, "type": "paragraph"}]}, text
        )
        self.assertIsNone(parsed)
        self.assertIn("未被片段覆盖", err)

    def test_build_prompt_includes_text_and_feedback(self):
        prompt = ai_segment.build_prompt("正文内容")
        self.assertIn("正文内容", prompt)
        self.assertIn("paragraphs", prompt)
        self.assertNotIn("上一次的输出不符合要求", prompt)

        retry = ai_segment.build_prompt("正文内容", feedback="偏移越界")
        self.assertIn("偏移越界", retry)
        self.assertIn("上一次的输出不符合要求", retry)


@override_settings(
    AI_CONFIG_ENCRYPTION_KEY=TEST_FERNET_KEY,
    AI_LLM_ALLOW_PRIVATE_HOSTS=False,
    AI_LLM_ALLOWED_HOSTS=["api.deepseek.com"],
)
class AISegmentViewTests(TestCase):
    def setUp(self):
        self.owner = make_superuser(username="owner")
        self.reader = make_user(username="reader")
        self.owner_client = api_client(self.owner)
        self.reader_client = api_client(self.reader)
        self.guest = api_client()
        self.owner_client.put(CONFIG_URL, _llm_payload(), format="json")

    def _post(self, data, client=None):
        return (client or self.owner_client).post(SEGMENT_URL, data, format="json")

    def test_permissions(self):
        with mock.patch("blog.views.make_llm") as make_llm_fn:
            guest = self._post({"text": "hello"}, client=self.guest)
            reader = self._post({"text": "hello"}, client=self.reader_client)
            make_llm_fn.assert_not_called()
        self.assertEqual(guest.status_code, 401)
        self.assertEqual(reader.status_code, 403)

    def test_rejects_empty_or_too_long_input(self):
        with mock.patch("blog.views.make_llm") as make_llm_fn:
            for text in ("", "   \n\t ", None):
                resp = self._post({"text": text})
                self.assertEqual(resp.status_code, 400)
                self.assertIn("正文为空", resp.json()["detail"])
            too_long = self._post({"text": "字" * (ai_segment.MAX_INPUT + 1)})
            make_llm_fn.assert_not_called()
        self.assertEqual(too_long.status_code, 400)
        self.assertIn("仅支持 8000 字以内", too_long.json()["detail"])

    def test_requires_configured_llm(self):
        fresh_owner = make_superuser(username="fresh-owner")
        with mock.patch("blog.views.make_llm") as make_llm_fn:
            resp = self._post({"text": "第一句。"}, client=api_client(fresh_owner))
            make_llm_fn.assert_not_called()
        self.assertEqual(resp.status_code, 400)
        self.assertIn("请先在 AI 设置中配置大模型", resp.json()["detail"])

    def test_decrypt_failure_returns_400(self):
        with self.settings(AI_CONFIG_ENCRYPTION_KEY=OTHER_FERNET_KEY):
            resp = self._post({"text": "第一句。"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("API Key 解密失败", resp.json()["detail"])

    def test_returns_validated_spans(self):
        # "小标题" 0..3 / "\n" (空白不覆盖) / "第一段内容。" 4..10 / "第二段内容。" 10..16
        text = "小标题\n第一段内容。第二段内容。"
        spans = [
            {"start": 0, "end": 3, "type": "h2"},
            {"start": 4, "end": 10, "type": "paragraph"},
            {"start": 10, "end": 16, "type": "paragraph"},
        ]
        fake_llm = mock.Mock()
        fake_llm.invoke.return_value = SimpleNamespace(
            content="```json\n" + json.dumps({"paragraphs": spans}, ensure_ascii=False) + "\n```"
        )
        with mock.patch("blog.views.make_llm", return_value=fake_llm) as make_llm_fn:
            resp = self._post({"text": text})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["paragraphs"], spans)
        make_llm_fn.assert_called_once_with(
            "https://api.deepseek.com", "deepseek-chat", PLAIN_KEY, timeout=45
        )
        fake_llm.invoke.assert_called_once()
        prompt = fake_llm.invoke.call_args[0][0]
        self.assertIn(text, prompt)

    def test_retries_once_with_feedback_when_reply_invalid(self):
        text = "第一句。第二句。"
        spans = [
            {"start": 0, "end": 4, "type": "paragraph"},
            {"start": 4, "end": 8, "type": "paragraph"},
        ]
        fake_llm = mock.Mock()
        fake_llm.invoke.side_effect = [
            SimpleNamespace(content="抱歉，我无法输出 JSON"),
            _reply(spans),
        ]
        with mock.patch("blog.views.make_llm", return_value=fake_llm):
            resp = self._post({"text": text})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["paragraphs"], spans)
        self.assertEqual(fake_llm.invoke.call_count, 2)
        second_prompt = fake_llm.invoke.call_args_list[1][0][0]
        self.assertIn("上一次的输出不符合要求", second_prompt)
        self.assertIn("不是合法 JSON", second_prompt)

    def test_gives_up_after_two_invalid_replies(self):
        text = "第一句。第二句。"
        partial = [{"start": 0, "end": 4, "type": "paragraph"}]
        fake_llm = mock.Mock()
        fake_llm.invoke.side_effect = [_reply(partial), _reply(partial)]
        with mock.patch("blog.views.make_llm", return_value=fake_llm):
            resp = self._post({"text": text})
        self.assertEqual(resp.status_code, 502)
        detail = resp.json()["detail"]
        self.assertIn("分段结果不合法", detail)
        self.assertIn("整理段落", detail)
        self.assertEqual(fake_llm.invoke.call_count, 2)

    def test_llm_exception_returns_502(self):
        fake_llm = mock.Mock()
        fake_llm.invoke.side_effect = RuntimeError("boom")
        with mock.patch("blog.views.make_llm", return_value=fake_llm):
            resp = self._post({"text": "第一句。"})
        self.assertEqual(resp.status_code, 502)
        detail = resp.json()["detail"]
        self.assertIn("AI 排版失败", detail)
        self.assertIn("RuntimeError", detail)

    def test_make_llm_error_returns_502(self):
        with mock.patch("blog.views.make_llm", side_effect=RuntimeError("bad url")):
            resp = self._post({"text": "第一句。"})
        self.assertEqual(resp.status_code, 502)
        self.assertIn("AI 排版失败", resp.json()["detail"])

    def test_throttle_scope_registered(self):
        rates = settings.REST_FRAMEWORK.get("DEFAULT_THROTTLE_RATES", {})
        self.assertEqual(rates.get("ai-format"), "10/min")
