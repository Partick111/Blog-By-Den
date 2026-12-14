# -*- coding: utf-8 -*-
"""WebSocket 测试：ticket 一次性与 4401/4402、会话归属、消息校验/限流、流式转发

使用 Channels 的 WebsocketCommunicator 走完整 ASGI 应用（含 Origin 校验与票据中间件）；
不访问任何外部服务：问答流以 mock 的异步生成器替身。
"""

from unittest import mock

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings

from blog import ai_rag, consumers, ws_ticket
from blog.models import ChatThread
from blog.tests.helpers import api_client, make_user
from blog_terminal.asgi import application

WS_PATH = "/ws/ai/chat/"
WS_HEADERS = [(b"origin", b"http://127.0.0.1"), (b"host", b"127.0.0.1")]


def _make_comm(ticket=None) -> WebsocketCommunicator:
    path = f"{WS_PATH}?ticket={ticket}" if ticket is not None else WS_PATH
    return WebsocketCommunicator(application, path, headers=WS_HEADERS)


@override_settings(ALLOWED_HOSTS=["127.0.0.1", "localhost"])
class WsTicketAuthTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user(username="reader")

    def test_issue_and_consume_ticket_is_one_time(self):
        ticket = ws_ticket.issue_ws_ticket(self.user.pk)
        self.assertEqual(ws_ticket.consume_ws_ticket(ticket), self.user.pk)
        self.assertIsNone(ws_ticket.consume_ws_ticket(ticket))
        self.assertIsNone(ws_ticket.consume_ws_ticket("not-a-real-ticket"))

    def test_ws_ticket_endpoint_requires_auth_and_writes_cache(self):
        self.assertEqual(api_client().post("/api/ai/ws-ticket/").status_code, 401)
        resp = api_client(self.user).post("/api/ai/ws-ticket/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["expires_in"], ws_ticket.WS_TICKET_TTL)
        self.assertTrue(data["ticket"])
        self.assertEqual(
            cache.get(f"{ws_ticket.WS_TICKET_PREFIX}{data['ticket']}"),
            self.user.pk,
        )

    def _connect_until_close(self, ticket=None):
        async def scenario():
            comm = _make_comm(ticket)
            connected, _ = await comm.connect()
            output = await comm.receive_output(timeout=1)
            await comm.wait(timeout=1)
            return connected, output

        return async_to_sync(scenario)()

    def test_connect_without_ticket_closes_4401(self):
        connected, output = self._connect_until_close(None)
        self.assertTrue(connected)
        self.assertEqual(output["type"], "websocket.close")
        self.assertEqual(output["code"], 4401)

    def test_connect_with_invalid_ticket_closes_4402(self):
        connected, output = self._connect_until_close("invalid-ticket")
        self.assertTrue(connected)
        self.assertEqual(output["type"], "websocket.close")
        self.assertEqual(output["code"], 4402)

    def test_valid_ticket_allows_connection_and_is_rejected_on_reuse(self):
        async def scenario():
            ticket = ws_ticket.issue_ws_ticket(self.user.pk)
            comm = _make_comm(ticket)
            connected, _ = await comm.connect()
            self.assertTrue(connected)
            self.assertTrue(await comm.receive_nothing(timeout=0.15))
            await comm.disconnect()

            comm2 = _make_comm(ticket)
            connected2, _ = await comm2.connect()
            output2 = await comm2.receive_output(timeout=1)
            await comm2.wait(timeout=1)
            return connected2, output2

        connected2, output2 = async_to_sync(scenario)()
        self.assertTrue(connected2)
        self.assertEqual(output2["type"], "websocket.close")
        self.assertEqual(output2["code"], 4402)


@override_settings(ALLOWED_HOSTS=["127.0.0.1", "localhost"])
class WsChatConsumerTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user(username="reader")

    def _run(self, ticket, steps):
        """按 steps 顺序发送/接收（"send", payload）/（"recv", None），返回收到的 JSON 列表"""

        async def scenario():
            comm = _make_comm(ticket)
            connected, _ = await comm.connect()
            self.assertTrue(connected)
            results = []
            for kind, payload in steps:
                if kind == "send":
                    await comm.send_json_to(payload)
                else:
                    results.append(await comm.receive_json_from(timeout=2))
            await comm.disconnect()
            return results

        return async_to_sync(scenario)()

    def test_thread_ownership_and_message_validation(self):
        other = make_user(username="other")
        other_thread = ChatThread.objects.create(user=other, title="他人会话")
        ticket = ws_ticket.issue_ws_ticket(self.user.pk)
        messages = self._run(
            ticket,
            [
                ("send", {"type": "chat", "message": "你好", "thread_id": str(other_thread.thread_id)}),
                ("recv", None),
                ("send", {"type": "chat", "message": "你好", "thread_id": "not-a-uuid"}),
                ("recv", None),
                ("send", {"type": "chat", "message": "   "}),
                ("recv", None),
                ("send", {"type": "chat", "message": "x" * 2001}),
                ("recv", None),
            ],
        )
        self.assertEqual(
            messages[0], {"type": "error", "detail": "会话不存在或不属于当前用户"}
        )
        self.assertEqual(
            messages[1], {"type": "error", "detail": "会话不存在或不属于当前用户"}
        )
        self.assertEqual(messages[2], {"type": "error", "detail": "消息不能为空"})
        self.assertEqual(
            messages[3], {"type": "error", "detail": "消息过长（最多 2000 字）"}
        )

    @override_settings(AI_WS_RATE_LIMIT=2, AI_WS_RATE_WINDOW=60)
    def test_message_rate_limit_per_user(self):
        ticket = ws_ticket.issue_ws_ticket(self.user.pk)
        messages = self._run(
            ticket,
            [
                ("send", {"type": "chat", "message": ""}),
                ("recv", None),
                ("send", {"type": "chat", "message": ""}),
                ("recv", None),
                ("send", {"type": "chat", "message": ""}),
                ("recv", None),
            ],
        )
        self.assertEqual(messages[0], {"type": "error", "detail": "消息不能为空"})
        self.assertEqual(messages[1], {"type": "error", "detail": "消息不能为空"})
        self.assertEqual(
            messages[2], {"type": "error", "detail": "发送太频繁，请稍后再试"}
        )

    def test_streaming_success_creates_thread_and_forwards_events(self):
        calls = []

        async def fake_stream(message, user, thread_id):
            calls.append((message, user.pk, str(thread_id)))
            yield ("token", "你好")
            yield ("token", "，我是助手")
            yield (
                "done",
                {
                    "reply": "你好，我是助手",
                    "sources": [{"type": "blog", "title": "示例", "slug": "demo"}],
                    "used_web": False,
                },
            )

        ticket = ws_ticket.issue_ws_ticket(self.user.pk)
        with mock.patch.object(consumers.ai_graph, "astream_qa", fake_stream):
            messages = self._run(
                ticket,
                [
                    ("send", {"type": "chat", "message": "打个招呼"}),
                    ("recv", None),
                    ("recv", None),
                    ("recv", None),
                    ("recv", None),
                ],
            )

        start = messages[0]
        self.assertEqual(start["type"], "start")
        thread_id = start["thread_id"]
        self.assertEqual(messages[1], {"type": "token", "content": "你好"})
        self.assertEqual(messages[2], {"type": "token", "content": "，我是助手"})
        self.assertEqual(messages[3]["type"], "done")
        self.assertEqual(messages[3]["reply"], "你好，我是助手")
        self.assertFalse(messages[3]["used_web"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "打个招呼")
        self.assertEqual(calls[0][1], self.user.pk)
        self.assertEqual(calls[0][2], thread_id)

        thread = ChatThread.objects.get(thread_id=thread_id)
        self.assertEqual(thread.user_id, self.user.pk)
        self.assertEqual(thread.title, "打个招呼")

    def test_streaming_errors_are_reported(self):
        async def budget_error(message, user, thread_id):
            raise ai_rag.RAGConfigError("今日 AI 检索额度已用完，请明天再试")
            yield  # pragma: no cover

        ticket = ws_ticket.issue_ws_ticket(self.user.pk)
        with mock.patch.object(consumers.ai_graph, "astream_qa", budget_error):
            messages = self._run(
                ticket,
                [
                    ("send", {"type": "chat", "message": "额度测试"}),
                    ("recv", None),
                    ("recv", None),
                ],
            )
        self.assertEqual(messages[0]["type"], "start")
        self.assertEqual(
            messages[1],
            {"type": "error", "detail": "今日 AI 检索额度已用完，请明天再试"},
        )

        async def boom(message, user, thread_id):
            raise RuntimeError("上游超时")
            yield  # pragma: no cover

        ticket2 = ws_ticket.issue_ws_ticket(self.user.pk)
        with mock.patch.object(consumers.ai_graph, "astream_qa", boom):
            with self.assertLogs("blog.consumers", level="ERROR"):
                messages2 = self._run(
                    ticket2,
                    [
                        ("send", {"type": "chat", "message": "异常测试"}),
                        ("recv", None),
                        ("recv", None),
                    ],
                )
        self.assertEqual(messages2[0]["type"], "start")
        self.assertEqual(messages2[1]["type"], "error")
        self.assertEqual(messages2[1]["detail"], "AI 服务暂时不可用：上游超时")
