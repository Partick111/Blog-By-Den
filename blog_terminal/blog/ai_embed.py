# -*- coding: utf-8 -*-
"""博客 RAG 嵌入层：多提供商注册 + 自动降级

职责：
- 提供商注册：主嵌入（settings.AI_EMBED_*）+ 备用嵌入（settings.AI_EMBED_FALLBACK_*），
  全站固定、用户不可配置（备用未配置 Key 时自动忽略）；
- 健康与冷却：某提供商调用失败后进入冷却期，期间不再尝试（避免每次问答都等超时），
  冷却结束后自动重试，调用成功即恢复正常；
- 向量空间约束：不同嵌入模型产出的向量不可比较，只有「模型名与知识库一致」的提供商
  才能用于检索 / 写入；知识库当前空间由调用方（ai_rag）记录并传入；
- 实测探活：probe_all() 逐个请求提供商（忽略冷却），供「连接测试」与状态排查使用。

全链路不可用时由 ai_rag 把检索降级为纯 BM25 关键词检索（问答不中断）。
注意：更换嵌入模型 = 更换向量空间，必须重建知识库（见 ai_rag.rebuild）。
"""

import logging
import threading
import time
from dataclasses import dataclass

from django.conf import settings
from langchain.embeddings import init_embeddings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmbedProvider:
    """一个嵌入提供商（模型 + 凭证 + 请求参数）"""

    key: str  # primary / fallback
    label: str  # 展示名（错误信息 / 状态接口）
    model: str  # LangChain 形式："openai:<模型名>"
    api_key: str
    base_url: str
    # 显式传给服务商的 dimensions（None 表示不传，用模型默认维度）
    dimensions: int | None = None
    # 是否让 LangChain 用 tiktoken 把文本切成 token 数组再发（第三方兼容接口须关）
    ctx_length: bool = True

    @property
    def model_name(self) -> str:
        """去掉 provider 前缀的模型名，同时用作知识库「向量空间签名」"""
        return self.model.split(":", 1)[-1]

    @property
    def display(self) -> str:
        return f"{self.label} {self.model_name}"


# 提供商健康状态：key -> {fail_until, last_error, last_ok}
_lock = threading.Lock()
_health: dict[str, dict] = {}
_clients: dict[str, object] = {}


def providers() -> list[EmbedProvider]:
    """按优先级返回已配置的提供商（主 → 备）；备用未填 Key 或已关闭时自动忽略"""
    items: list[EmbedProvider] = []
    if settings.AI_EMBED_MODEL and settings.AI_EMBED_API_KEY and settings.AI_EMBED_BASE_URL:
        items.append(
            EmbedProvider(
                key="primary",
                label="主嵌入",
                model=settings.AI_EMBED_MODEL,
                api_key=settings.AI_EMBED_API_KEY,
                base_url=settings.AI_EMBED_BASE_URL,
                ctx_length=settings.AI_EMBED_CTX_LENGTH,
            )
        )
    if settings.AI_EMBED_FALLBACK_ENABLED and settings.AI_EMBED_FALLBACK_API_KEY:
        items.append(
            EmbedProvider(
                key="fallback",
                label="备用嵌入",
                model=settings.AI_EMBED_FALLBACK_MODEL,
                api_key=settings.AI_EMBED_FALLBACK_API_KEY,
                base_url=settings.AI_EMBED_FALLBACK_BASE_URL,
                dimensions=settings.AI_EMBED_FALLBACK_DIMENSIONS,
                ctx_length=False,
            )
        )
    return items


def default_space() -> str | None:
    """知识库默认向量空间 = 主嵌入模型名（无元数据的历史知识库按此认定）"""
    items = providers()
    return items[0].model_name if items else None


def client(provider: EmbedProvider):
    """构建（并缓存）某提供商的 LangChain 嵌入客户端；初始化失败抛原始异常"""
    with _lock:
        cached = _clients.get(provider.key)
    if cached is not None:
        return cached

    kwargs = {"model": provider.model, "api_key": provider.api_key, "base_url": provider.base_url}
    if provider.dimensions:
        # 显式维度：与既有集合保持一致（维度不同的向量无法写入同一集合）
        kwargs["dimensions"] = provider.dimensions
    if not provider.ctx_length:
        # 百炼等兼容接口不接受 tiktoken 切出的 token 数组，直接传原文本
        kwargs["check_embedding_ctx_length"] = False
    built = init_embeddings(**kwargs)
    with _lock:
        _clients[provider.key] = built
    return built


# ---------------- 健康状态（失败冷却，避免反复等超时） ----------------


def _state(key: str) -> dict:
    return _health.setdefault(key, {"fail_until": 0.0, "last_error": "", "last_ok": 0.0})


def mark_success(provider: EmbedProvider) -> None:
    """调用成功：立即恢复正常，清掉冷却与错误"""
    with _lock:
        state = _state(provider.key)
        recovered = bool(state["last_error"])
        state.update({"fail_until": 0.0, "last_error": "", "last_ok": time.time()})
    if recovered:
        logger.info("嵌入提供商恢复正常：%s", provider.display)


def mark_failure(provider: EmbedProvider, error: Exception | str) -> None:
    """调用失败：写入冷却期，冷却期内不再尝试该提供商"""
    cooldown = max(int(settings.AI_EMBED_COOLDOWN_SECONDS), 0)
    with _lock:
        _state(provider.key).update(
            {"fail_until": time.time() + cooldown, "last_error": str(error)[:300]}
        )
    logger.warning("嵌入提供商进入冷却（%ds）：%s：%s", cooldown, provider.display, str(error)[:200])


def last_error(key: str) -> str:
    with _lock:
        return str((_health.get(key) or {}).get("last_error") or "")


def candidates(space: str | None = None) -> list[EmbedProvider]:
    """当前可用的提供商（按优先级）：space 给定时只保留与知识库向量空间一致的"""
    now = time.time()
    picked: list[EmbedProvider] = []
    with _lock:
        for provider in providers():
            if space is not None and provider.model_name != space:
                continue
            if float(_state(provider.key)["fail_until"]) > now:
                continue
            picked.append(provider)
    return picked


def health() -> list[dict]:
    """各提供商健康快照（不发起网络请求），供状态接口 / 排查降级原因"""
    now = time.time()
    snapshot: list[dict] = []
    with _lock:
        for provider in providers():
            state = _health.get(provider.key) or {}
            fail_until = float(state.get("fail_until") or 0.0)
            snapshot.append(
                {
                    "key": provider.key,
                    "display": provider.display,
                    "model": provider.model_name,
                    "available": fail_until <= now,
                    "cooldown_left": int(max(fail_until - now, 0)),
                    "last_error": str(state.get("last_error") or ""),
                }
            )
    return snapshot


def probe_all() -> list[dict]:
    """逐个实测提供商（忽略冷却；测试结果同步刷新健康状态）

    返回 [{key, display, ok, dim|error, ms}]，顺序与 providers() 一致。
    """
    results: list[dict] = []
    for provider in providers():
        started = time.time()
        try:
            vector = client(provider).embed_query("连接测试")
        except Exception as e:  # noqa: BLE001
            mark_failure(provider, e)
            results.append(
                {
                    "key": provider.key,
                    "display": provider.display,
                    "ok": False,
                    "error": f"{type(e).__name__}: {str(e)[:200]}",
                    "ms": int((time.time() - started) * 1000),
                }
            )
            continue
        mark_success(provider)
        results.append(
            {
                "key": provider.key,
                "display": provider.display,
                "ok": True,
                "dim": len(vector),
                "ms": int((time.time() - started) * 1000),
            }
        )
    return results
