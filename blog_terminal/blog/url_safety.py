# -*- coding: utf-8 -*-
"""大模型接口地址安全校验（SSRF 防护）

用户在 AI 设置中可填写自定义 base_url，服务端会主动请求该地址（对话生成 / 连通性测试 / 摘要）。
仅校验 http(s) 前缀不足以防止服务端请求伪造（SSRF）：攻击者可填入本机（127.0.0.1）、
内网（10.x / 192.168.x）、云元数据（169.254.169.254）等地址，借服务器探测内网服务。

校验规则（validate_llm_base_url；保存 / 测试 / make_llm 三处统一调用）：
1. 仅允许 http:// 或 https://；
2. 未放行私有主机时（生产默认）强制 HTTPS；
3. 厂商域名白名单（settings.AI_LLM_ALLOWED_HOSTS）直接放行，不解析 DNS；
4. 开发 / 显式开启私有主机放行（settings.AI_LLM_ALLOW_PRIVATE_HOSTS，本地 Ollama、局域网自建）
   时不做地址限制；
5. 其余地址：解析 DNS，拒绝任何私有 / 回环 / 链路本地 / 保留 / 组播 / 未指定等非公网 IP。

配合 ai_graph.make_llm 的 httpx.Client(follow_redirects=False) 防止 302 跳转绕回内网。
说明：校验与实际连接之间存在 DNS 解析窗口（rebinding），个人站点场景可接受，未做固定 IP 直连。
"""

import ipaddress
import socket
from urllib.parse import urlparse

from django.conf import settings


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """私有 / 回环 / 链路本地 / 保留 / 组播 / 未指定等非公网地址一律禁止"""
    # IPv4 映射的 IPv6（::ffff:127.0.0.1）先还原成 IPv4 再判断
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or not ip.is_global
    )


def validate_llm_base_url(url: str) -> str | None:
    """校验大模型接口地址；返回 None 表示通过，否则返回中文错误信息"""
    url = (url or "").strip()
    if not url:
        return "接口地址不能为空"
    try:
        parsed = urlparse(url)
    except ValueError:
        return "接口地址格式不正确"
    if parsed.scheme not in ("http", "https"):
        return "接口地址需以 http:// 或 https:// 开头"
    host = (parsed.hostname or "").lower()
    if not host:
        return "接口地址格式不正确"

    allow_private = bool(settings.AI_LLM_ALLOW_PRIVATE_HOSTS)
    # 生产（未放行私有主机）强制 HTTPS；开发 / 本地场景放宽为 http
    if not allow_private and parsed.scheme != "https":
        return "接口地址必须使用 HTTPS"

    # 1) 厂商域名白名单：直接放行（不解析 DNS）
    if host in settings.AI_LLM_ALLOWED_HOSTS:
        return None

    # 2) 开发 / 显式开启私有主机放行（本地 Ollama、局域网自建服务）：不做地址限制
    if allow_private:
        return None

    # 3) 其余地址：解析 DNS 并拒绝任何非公网 IP（防内网 / 本机 / 云元数据地址）
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError):
        return "接口地址域名无法解析"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return "接口地址不允许指向内网或本机地址"
        if _is_forbidden_ip(ip):
            return "接口地址不允许指向内网或本机地址"
    return None
