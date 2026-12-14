# -*- coding: utf-8 -*-
"""Channels WebSocket 认证中间件（一次性 ticket）

浏览器 WebSocket API 无法自定义请求头，前端先通过带 Bearer 的
POST /api/ai/ws-ticket/ 换取一次性 ticket（60 秒有效，用后即删），再连接：
    ws://host/ws/ai/chat/?ticket=<ticket>
不复用长期 JWT，避免凭证落进访问日志 / 浏览器历史 / 明文抓包。

ticket 缺失 / 无效 / 过期 / 已使用均注入 AnonymousUser，由消费器拒绝连接：
带过 ticket 以 4402 关闭（前端自动重取重连），完全未带凭证以 4401 关闭。
"""

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth.models import AnonymousUser, User

from .ws_ticket import consume_ws_ticket


@database_sync_to_async
def _get_user(user_id):
    return User.objects.filter(id=user_id, is_active=True).first() or AnonymousUser()


@database_sync_to_async
def _consume_ws_ticket(ticket):
    return consume_ws_ticket(ticket)


class WSTicketAuthMiddleware(BaseMiddleware):
    """从 ?ticket= 校验并一次性消费票据，通过后向 scope 注入 user"""

    async def __call__(self, scope, receive, send):
        scope["user"] = await self._resolve_user(scope)
        return await super().__call__(scope, receive, send)

    @staticmethod
    async def _resolve_user(scope):
        query = parse_qs(scope.get("query_string", b"").decode())
        ticket = (query.get("ticket") or [""])[0]
        # 标记是否携带过 ticket：消费器据此区分 4402（票据失效，前端自动重取重连）
        # 与 4401（未携带凭证，前端按未登录处理）
        scope["ws_ticket_present"] = bool(ticket)
        if not ticket:
            return AnonymousUser()
        user_id = await _consume_ws_ticket(ticket)
        if user_id is None:
            return AnonymousUser()
        return await _get_user(user_id)
