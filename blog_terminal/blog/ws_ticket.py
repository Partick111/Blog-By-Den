# -*- coding: utf-8 -*-
"""AI 助手 WebSocket 一次性连接票据（ticket）

浏览器 WebSocket 无法自定义请求头，若把长期 JWT 直接拼进连接地址（?token=），
凭证会落进 Nginx 访问日志 / 浏览器历史 / 明文 ws 抓包。因此改为：
  1. 前端先用 Bearer token 调 POST /api/ai/ws-ticket/ 换取短期一次性票据（60 秒）；
  2. 再以 /ws/ai/chat/?ticket=<ticket> 握手，服务端校验后立即删除（用后即焚）。

票据存 Django cache：单进程开发使用默认 LocMem；多进程部署需按
《升级预案-多进程部署改造》切 Redis 后自动共享。
"""

import secrets

from django.core.cache import cache

# 缓存键前缀与有效期（秒）
WS_TICKET_PREFIX = "ai:ws_ticket:"
WS_TICKET_TTL = 60


def issue_ws_ticket(user_id) -> str:
    """签发一次性连接票据：写入 cache（TTL 60 秒），返回 URL 安全随机串"""
    ticket = secrets.token_urlsafe(32)
    cache.set(f"{WS_TICKET_PREFIX}{ticket}", user_id, WS_TICKET_TTL)
    return ticket


def consume_ws_ticket(ticket: str) -> int | None:
    """校验并一次性消费票据：命中后立即删除，返回 user_id；无效 / 过期返回 None"""
    key = f"{WS_TICKET_PREFIX}{ticket}"
    user_id = cache.get(key)
    if user_id is None:
        return None
    cache.delete(key)
    return user_id
