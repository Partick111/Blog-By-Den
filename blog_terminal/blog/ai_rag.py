# -*- coding: utf-8 -*-
"""博客 RAG 知识库模块（LangChain 分块/嵌入 + Milvus 向量库 + 混合检索）

职责：
- 文章索引：结构化 section（article_text.ChunkDraft）经 RecursiveCharacterTextSplitter 分块
  → 固定嵌入模型向量化 → 写入活跃 Milvus 集合（稳定主键 id = "{slug}:{chunk_index}"，
  携带 heading_path / tags / published_at 元数据）；
- 文章删除：按 slug 清除该文章的全部分块；
- 全量重建：先在内存完成全部分块 + 嵌入 → 新建版本化影子集合 → 写入校验 → 原子切换
  活跃集合指针（失败清理新集合、旧集合与旧指针保持不变）；
- 混合检索：BM25（jieba 中文分词）+ 向量检索（COSINE），RRF 融合后取 top-k；
- 状态查询：供 AI 设置弹窗展示知识库概况。

存储：Milvus 数据库 blogRAG（settings.MILVUS_DB_NAME）。
- 活跃集合由 .rag_active_collection.json 指针决定（缺失时回退 .rag_embed_meta.json 的
  collection 字段，再回退 settings.AI_RAG_COLLECTION）；
- 重建创建版本化集合 "{AI_RAG_COLLECTION}_v{unix_ts}"，校验通过后原子替换指针；
- 兼容旧集合（自增 INT64 主键、无元数据字段）的读取 / 检索 / 删除，单篇写入遇到旧
  schema 抛 RAGSchemaOutdatedError，等待「重建知识库」升级后继续。

嵌入模型：全站固定（settings.AI_EMBED_*，openai:text-embedding-3-small，1536 维），用户不可配置；
提供商注册 / 失败冷却 / 主备降级见 ai_embed.py，向量空间一致性由 .rag_embed_meta.json 约束。
"""

import functools
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

import jieba
from django.conf import settings
from django.core.cache import cache
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pymilvus import DataType, MilvusClient
from rank_bm25 import BM25Okapi

from . import ai_embed
from .article_text import PATH_SEP, ChunkDraft

logger = logging.getLogger(__name__)

# Milvus 单次 query 上限（拉全量分块用于 BM25 语料与状态统计）
_QUERY_LIMIT = 16384
# RRF 融合常数（标准取 60）
_RRF_K = 60
# 向量 / BM25 各自召回条数（融合前）
_RECALL_K = 8
# 同一文章最多保留的片段数（避免单篇文章霸榜占满上下文）
_MAX_PER_SLUG = 2
# slug 白名单：本地文章 slug 由前端生成（字母/数字/中划线/下划线），校验以防 Milvus 表达式注入
_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")
# 新 schema 元数据字段（缺其一即视为旧版集合，写入前需重建升级）
_META_FIELDS = frozenset({"heading_path", "tags", "published_at"})
# BM25 停用词（疑问词 / 虚词）：不参与关键词检索，避免「都 / 有 / 哪些」等词命中无关文章，
# 把噪声推到 RRF 融合前列（实测「分块策略都有哪些」靠此类词命中了完全无关的文章）
_BM25_STOPWORDS = frozenset(
    "的 了 是 我 你 他 她 它 这 那 都 有 哪些 哪个 哪里 什么 怎么 为什么 如何 吗 呢 吧 呀 "
    "和 与 或 及 一个 一下 一次 请问 告诉 就是 然后 现在".split()
)
# 嵌入调用全局日预算的 cache key 前缀（按自然日 YYYYMMDD）
EMBED_BUDGET_KEY_PREFIX = "ai:embed_budget:"


class RAGConfigError(Exception):
    """模型 / RAG 配置不完整（视图转为 400，引导用户到 AI 设置页填写）"""


class RAGError(Exception):
    """Milvus / 嵌入服务等运行时错误（视图转为 502）"""


class RAGSchemaOutdatedError(RAGError):
    """活跃集合为旧版 schema（缺元数据字段 / 稳定主键），需要先全量重建知识库"""


def _wrap_rag_errors(action: str):
    """把底层异常（Milvus / 嵌入服务等）统一转为 RAGError，避免冒泡成 Django 500 HTML 响应"""

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (RAGError, RAGConfigError):
                raise
            except Exception as e:  # noqa: BLE001
                raise RAGError(f"{action}失败：{str(e)[:200]}") from e

        return wrapper

    return decorator


# ---------------- 分块（RecursiveCharacterTextSplitter） ----------------

_splitter: RecursiveCharacterTextSplitter | None = None


def _get_splitter() -> RecursiveCharacterTextSplitter:
    global _splitter
    if _splitter is None:
        _splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.AI_RAG_CHUNK_SIZE,
            chunk_overlap=settings.AI_RAG_CHUNK_OVERLAP,
            # 中文分隔符优先：段落 → 句子 → 子句逐级降级切分
            separators=["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""],
            keep_separator="end",
        )
    return _splitter


def _split_plain(text: str) -> list[str]:
    chunks = [c.strip() for c in _get_splitter().split_text(text or "")]
    return [c for c in chunks if c]


# 隐式小节标题（无标题标签的纯文本 / 粘贴文章）：常见中文编号短行，如
# 「一、基本概念」「9. 三大等待」「9.1 基本用法」。仅当独立成行、长度 <= 40 且不含
# 句读标点时视为小节边界（「1. 针对链接：LINK_TEXT」这类正文条目不会误判）；
# 「（1）强制等待」等条目保留在小节内，避免把一个小节拆散。
_IMPLICIT_CHAPTER_RE = re.compile(r"^[一二三四五六七八九十百零]+[、.．]\s*\S")
_IMPLICIT_NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:[、.．]\s*|\s+)(\S.*)$")
_EXPLICIT_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_DECOR_LINE_RE = re.compile(r"^[=\-*#_~·—–]{3,}$")
_IMPLICIT_HEADING_MAX_LEN = 40
_IMPLICIT_HEADING_BANNED = frozenset("：:；;。，,？?=")
# 略超 chunk_size 的完整小节整块保留，避免 500 字符硬上限把「三大等待」这类小节拆散
_SECTION_KEEP_RATIO = 1.5


def _explicit_md_heading(line: str) -> tuple[int, str] | None:
    """识别 # 标题行 → (级别, 标题)；排除长句 / 含句读标点的代码注释（如 "# 预期该用例失败：..."）"""
    if not line or line[0].isspace():
        return None
    text = line.strip()
    if _DECOR_LINE_RE.match(text):
        return None
    match = _EXPLICIT_HEADING_RE.match(text)
    if not match:
        return None
    title = match.group(2).strip()
    if not title or len(title) > _IMPLICIT_HEADING_MAX_LEN:
        return None
    if any(ch in _IMPLICIT_HEADING_BANNED for ch in title):
        return None
    return len(match.group(1)), title


def _implicit_heading(line: str) -> tuple[int, str] | None:
    """识别隐式小节标题行 → (级别, 标题)；缩进行 / 代码 / 显式标题 / 句子不算"""
    if not line or line[0].isspace():
        return None
    text = line.strip()
    if not text or len(text) > _IMPLICIT_HEADING_MAX_LEN:
        return None
    if _EXPLICIT_HEADING_RE.match(text) or _DECOR_LINE_RE.match(text):
        return None
    match = _IMPLICIT_NUMBER_RE.match(text)
    sub_number = bool(match and "." in match.group(1))
    # 子编号（7.1 / 9.2）允许带冒号（如 "9.2 @unpack 的使用：解包"）；普通整数条目带冒号视为正文
    if not sub_number and any(ch in _IMPLICIT_HEADING_BANNED for ch in text):
        return None
    if _IMPLICIT_CHAPTER_RE.match(text):
        return 2, text
    if match:
        return (4 if sub_number else 3), text
    return None


def _split_structured_section(text: str, base_path: str) -> list[ChunkDraft] | None:
    """无显式标题文章：按隐式小节标题重切 section（无标题行返回 None，沿用原切分）

    - 小节文本保留自己的标题行，heading_path 追加「章 > 小节」路径；
    - 同一章下的短小节合并成块（避免「一、基本概念」被拆成多个几十字的碎块）；
    - 略超 chunk_size（<= 1.5 倍）的小节整块保留，超长小节再递归切分并补回小节标题。
    """
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    heads: list[tuple[int, int, str, str]] = []
    for idx, line in enumerate(lines):
        found = _explicit_md_heading(line) or _implicit_heading(line)
        if found:
            heads.append((idx, found[0], found[1], line.strip()))
    if not heads:
        return None

    base_path = (base_path or "").strip()
    base_parts = [p.strip() for p in base_path.split(PATH_SEP) if p.strip()] if base_path else []

    def clean_lines(raw: list[str]) -> str:
        return "\n".join(ln for ln in raw if not _DECOR_LINE_RE.match(ln.strip())).strip()

    segments: list[dict] = []
    stack: list[tuple[int, str]] = []
    for pos, (line_idx, level, title, heading_line) in enumerate(heads):
        end = heads[pos + 1][0] if pos + 1 < len(heads) else len(lines)
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        path_parts = list(base_parts)
        if level <= 2 and path_parts and _IMPLICIT_CHAPTER_RE.match(path_parts[-1]):
            # base_path 本身是旧章标题（显式 H2），新的隐式章标题替换它，避免路径叠两个章
            path_parts = path_parts[:-1]
        for _, name in stack:
            if name not in path_parts:
                path_parts.append(name)
        body = clean_lines(lines[line_idx + 1 : end])
        if not body:
            # 纯标题行（如「一、基本概念」后面直接跟数字小节）：只入路径栈，不单独成块
            continue
        parent_path = PATH_SEP.join(path_parts[:-1]) or base_path
        group = parent_path if parent_path else (PATH_SEP.join(path_parts) if level <= 2 else "")
        segments.append(
            {
                "title": title,
                "heading_line": heading_line,
                "path": PATH_SEP.join(path_parts),
                "group": group,
                "text": f"{heading_line}\n\n{body}",
            }
        )
    if not segments:
        return None

    result: list[ChunkDraft] = []
    preamble = clean_lines(lines[: heads[0][0]])
    if preamble:
        for chunk in _split_plain(preamble):
            result.append(ChunkDraft(text=chunk, heading_path=base_path))

    chunk_size = int(settings.AI_RAG_CHUNK_SIZE or 500)
    keep_limit = int(chunk_size * _SECTION_KEEP_RATIO)
    buf: list[dict] = []

    def flush() -> None:
        if not buf:
            return
        merged = "\n\n".join(item["text"] for item in buf).strip()
        path = buf[0]["path"] if len(buf) == 1 else buf[0]["group"]
        if merged:
            result.append(ChunkDraft(text=merged, heading_path=path))
        buf.clear()

    for seg in segments:
        seg_text = seg["text"]
        if len(seg_text) > keep_limit:
            flush()
            for idx, part in enumerate(_split_plain(seg_text)):
                if idx > 0 and not part.lstrip().startswith(seg["heading_line"]):
                    part = f"{seg['heading_line']}\n{part}"
                result.append(ChunkDraft(text=part, heading_path=seg["path"]))
        elif len(seg_text) > chunk_size:
            flush()
            result.append(ChunkDraft(text=seg_text, heading_path=seg["path"]))
        else:
            if buf and (
                buf[0]["group"] != seg["group"]
                or len("\n\n".join(item["text"] for item in buf)) + 2 + len(seg_text) > chunk_size
            ):
                flush()
            buf.append(seg)
    flush()
    return result


def _coerce_drafts(value) -> list[ChunkDraft]:
    """把 str / ChunkDraft 列表 / dict 列表统一规范为 ChunkDraft 列表"""
    if value is None:
        return []
    if isinstance(value, str):
        return [ChunkDraft(text=value, heading_path="")]
    if isinstance(value, ChunkDraft):
        return [value]
    result: list[ChunkDraft] = []
    for item in value:
        if isinstance(item, ChunkDraft):
            result.append(item)
        elif isinstance(item, dict):
            result.append(
                ChunkDraft(
                    text=str(item.get("text") or ""),
                    heading_path=str(item.get("heading_path") or ""),
                )
            )
        else:
            result.append(ChunkDraft(text=str(item or ""), heading_path=""))
    return result


def split_text(drafts: list[ChunkDraft] | str) -> list[ChunkDraft]:
    """按 section 内分块并继承 heading_path；传 str 时按单个无标题 section 兼容处理

    无显式标题的文章（纯文本粘贴 / HTML 段落）会先按隐式小节标题（一、 / 9. / 9.1）
    拆出小节路径，再在阈值内保持小节完整，避免「三大等待」这类小节被 500 字符硬切散。
    """
    result: list[ChunkDraft] = []
    for draft in _coerce_drafts(drafts):
        heading_path = (draft.heading_path or "").strip()
        structured = _split_structured_section(draft.text or "", heading_path)
        if structured is not None:
            result.extend(structured)
            continue
        for chunk in _split_plain(draft.text or ""):
            result.append(ChunkDraft(text=chunk, heading_path=heading_path))
    return result


# ---------------- 元数据 / 版本指针（原子文件写入） ----------------

# 知识库向量空间元数据：记录建库时使用的嵌入模型名与活跃集合名。
# 不同模型产出的向量不可比较，索引与检索只允许使用与之一致的提供商。
_META_PATH = Path(settings.BASE_DIR) / ".rag_embed_meta.json"
# 活跃集合指针（影子集合重建完成后原子替换；优先于元数据中的 collection 字段）
_POINTER_PATH = Path(settings.BASE_DIR) / ".rag_active_collection.json"
_space_warned: set[str] = set()


def _read_json_dict(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_text_atomic(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + os.replace 原子写入（跨平台）"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_json_atomic(path: Path, data: dict) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False))


def _read_space() -> str | None:
    """读取知识库当前向量空间（模型名）；文件缺失 / 损坏 / 模型已不在配置中均视为未知"""
    model = str(_read_json_dict(_META_PATH).get("model") or "").strip()
    if not model:
        return None
    # 元数据可能来自已移除的配置：模型不在当前提供商列表里时视为过期，回落到默认空间
    if model not in {p.model_name for p in ai_embed.providers()}:
        if model not in _space_warned:
            _space_warned.add(model)
            logger.warning("忽略过期的向量空间元数据：%s（当前提供商不含该模型）", model)
        return None
    return model


def current_space() -> str | None:
    """知识库当前向量空间：优先元数据，无元数据的历史库按主嵌入模型认定"""
    return _read_space() or ai_embed.default_space()


def _read_pointer() -> str | None:
    name = str(_read_json_dict(_POINTER_PATH).get("collection") or "").strip()
    return name or None


def active_collection() -> str:
    """当前活跃集合名：指针文件 → 元数据 collection → settings.AI_RAG_COLLECTION"""
    return (
        _read_pointer()
        or str(_read_json_dict(_META_PATH).get("collection") or "").strip()
        or settings.AI_RAG_COLLECTION
    )


def _switch_active(new_collection: str, model: str) -> None:
    """切换活跃集合：先写元数据（model + collection），再原子替换指针文件。

    任一步失败时回滚元数据并抛异常（旧指针 / 旧集合保持原样），由调用方清理新集合。
    """
    old_meta_raw: str | None
    try:
        old_meta_raw = Path(_META_PATH).read_text(encoding="utf-8")
    except OSError:
        old_meta_raw = None
    updated_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        _write_json_atomic(
            _META_PATH,
            {"model": model, "collection": new_collection, "updated_at": updated_at},
        )
        _write_json_atomic(
            _POINTER_PATH,
            {"collection": new_collection, "updated_at": updated_at},
        )
    except Exception:
        try:
            if old_meta_raw is not None:
                _write_text_atomic(_META_PATH, old_meta_raw)
            else:
                Path(_META_PATH).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        raise


def make_embedder():
    """构建当前空间下第一个可用提供商的嵌入客户端（连接测试等单次调用场景）"""
    candidates = ai_embed.candidates(current_space())
    if not candidates:
        raise RAGConfigError(
            "嵌入模型不可用：请检查 .env 中的 AI_EMBED_API_KEY，或等待提供商冷却结束"
        )
    try:
        return ai_embed.client(candidates[0])
    except Exception as e:  # noqa: BLE001
        raise RAGError(f"嵌入模型初始化失败：{e}") from e


def _consume_embed_budget() -> None:
    """全局嵌入日预算（防全站唯一 Key 被批量注册滥用）：0 表示不限

    计数存 Django cache（key 按自然日区分）；超限抛 RAGConfigError，
    在调用外部嵌入前就拦截，不消耗额度。多进程精确计数需共享 cache（Redis）。
    """
    budget = int(getattr(settings, "AI_EMBED_DAILY_BUDGET", 0) or 0)
    if budget <= 0:
        return
    key = f"{EMBED_BUDGET_KEY_PREFIX}{time.strftime('%Y%m%d')}"
    used = int(cache.get(key) or 0)
    if used >= budget:
        raise RAGConfigError("今日 AI 检索额度已用完，请明天再试")
    cache.set(key, used + 1, timeout=2 * 24 * 3600)


def _with_embed(action: str, fn, space: str | None = None):
    """按优先级调用嵌入提供商，失败自动切换下一个（仅限同一向量空间）

    - 失败即标记冷却（ai_embed.mark_failure），冷却期内不再被选中；
    - 成功即解除冷却（mark_success）；
    - 全局嵌入日预算（settings.AI_EMBED_DAILY_BUDGET）超限时直接拒绝，不外呼；
    - 全部不可用时抛 RAGError，附带最后一个错误便于排查。
    """
    space = space or current_space()
    if not ai_embed.providers():
        raise RAGConfigError("嵌入模型未配置：请先在 .env 填写 AI_EMBED_API_KEY")
    _consume_embed_budget()
    last_error: Exception | None = None
    for provider in ai_embed.candidates(space):
        try:
            result = fn(ai_embed.client(provider))
        except Exception as e:  # noqa: BLE001
            logger.warning("嵌入提供商失败（%s）：%s", provider.display, str(e)[:200])
            ai_embed.mark_failure(provider, e)
            last_error = e
            continue
        ai_embed.mark_success(provider)
        return result
    detail = f"：{str(last_error)[:200]}" if last_error else "（全部提供商处于冷却中，请稍后重试）"
    raise RAGError(f"{action}失败{detail}")


_client_lock = threading.Lock()
_lite_client: MilvusClient | None = None


def _connect() -> MilvusClient:
    """建立到 Milvus 的连接（HTTP 模式切到 blogRAG 库，Lite 模式跳过）"""
    try:
        client = MilvusClient(uri=settings.MILVUS_URI, timeout=10)
        if settings.MILVUS_URI.startswith("http"):
            if settings.MILVUS_DB_NAME not in client.list_databases():
                client.create_database(db_name=settings.MILVUS_DB_NAME)
            client.use_database(db_name=settings.MILVUS_DB_NAME)
    except Exception as e:  # noqa: BLE001
        raise RAGError(f"Milvus 向量库连接失败（请确认 Milvus 已启动）：{str(e)[:160]}") from e
    return client


def _client() -> MilvusClient:
    """获取 Milvus 客户端

    URI 以 http(s):// 开头时连接 Milvus 服务（Standalone / 云端），每次新建；
    其余情况视为本地文件路径，走 Milvus Lite（内嵌子进程服务，低内存部署用，
    只有 default 库，不支持多 database，见 .env.example 的 MILVUS_URI 说明）。
    Lite 模式用锁 + 进程级单例复用客户端：daphne 线程池并发调用时，
    并发创建会竞争启动内嵌服务，表现为随机「Fail connecting to server
    on 127.0.0.1:<随机端口>」。
    """
    global _lite_client
    if settings.MILVUS_URI.startswith("http"):
        return _connect()
    with _client_lock:
        if _lite_client is None:
            _lite_client = _connect()
        return _lite_client


def _safe_slug(slug: str) -> str:
    slug = (slug or "").strip()
    if not slug or not _SLUG_RE.match(slug):
        raise RAGError(f"非法的文章 slug：{slug!r}")
    return slug


def _truncate_utf8(value: str, max_bytes: int) -> str:
    """按 UTF-8 字节上限截断字符串（Milvus VARCHAR max_length 以字节计）"""
    text = value or ""
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    out: list[str] = []
    used = 0
    for ch in text:
        size = len(ch.encode("utf-8"))
        if used + size > max_bytes:
            break
        out.append(ch)
        used += size
    return "".join(out)


# ---------------- 集合管理 ----------------

def _describe_fields(client: MilvusClient, collection: str) -> set[str]:
    try:
        info = client.describe_collection(collection_name=collection)
    except Exception:  # noqa: BLE001
        return set()
    return {
        str(field.get("name"))
        for field in (info.get("fields") or [])
        if isinstance(field, dict) and field.get("name")
    }


def _supports_metadata(client: MilvusClient, collection: str) -> bool:
    """判断集合是否为新版 schema（带 heading_path / tags / published_at 元数据字段）"""
    return _META_FIELDS <= _describe_fields(client, collection)


def _collection_dim(client: MilvusClient, collection: str) -> int | None:
    """读取现有集合的向量维度（集合不存在返回 None）"""
    if not client.has_collection(collection_name=collection):
        return None
    info = client.describe_collection(collection_name=collection)
    for field in info.get("fields", []) or []:
        if field.get("name") != "vector":
            continue
        params = field.get("params") or {}
        dim = params.get("dim") or field.get("dim")
        return int(dim) if dim else None
    return None


def _new_collection_name(client: MilvusClient) -> str:
    """生成版本化影子集合名：{base}_v{unix_ts}（同秒冲突追加序号）"""
    base = str(settings.AI_RAG_COLLECTION or "blog_chunks")
    ts = int(time.time())
    name = f"{base}_v{ts}"
    n = 2
    while client.has_collection(collection_name=name):
        name = f"{base}_v{ts}_{n}"
        n += 1
    return name


def _create_v2_collection(client: MilvusClient, collection: str, dim: int) -> None:
    """创建新版 schema 集合（VARCHAR 稳定主键 + 结构化元数据字段，COSINE + AUTOINDEX）"""
    schema = MilvusClient.create_schema(auto_id=False, enable_dynamic_field=False)
    schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=255)
    schema.add_field("slug", DataType.VARCHAR, max_length=200)
    schema.add_field("title", DataType.VARCHAR, max_length=500)
    schema.add_field("chunk_index", DataType.INT64)
    schema.add_field("text", DataType.VARCHAR, max_length=8192)
    schema.add_field("heading_path", DataType.VARCHAR, max_length=500)
    schema.add_field("tags", DataType.VARCHAR, max_length=500)
    schema.add_field("published_at", DataType.VARCHAR, max_length=32)
    schema.add_field("vector", DataType.FLOAT_VECTOR, dim=dim)
    index_params = client.prepare_index_params()
    # Milvus Lite 仅内置 FLAT 索引；HTTP 服务端用 AUTOINDEX（自动选优）
    index_type = "AUTOINDEX" if settings.MILVUS_URI.startswith("http") else "FLAT"
    index_params.add_index(field_name="vector", index_type=index_type, metric_type="COSINE")
    client.create_collection(
        collection_name=collection, schema=schema, index_params=index_params
    )
    # 新建集合默认已加载；显式一次确保后续立即写入/检索可见（幂等）
    client.load_collection(collection_name=collection)


def _drop_collection_best_effort(client: MilvusClient, collection: str) -> None:
    try:
        if collection and client.has_collection(collection_name=collection):
            client.drop_collection(collection_name=collection)
    except Exception as e:  # noqa: BLE001
        logger.warning("Milvus 集合清理失败（%s）：%s", collection, str(e)[:160])


def _ensure_loaded(client: MilvusClient, collection: str) -> None:
    """确保集合已加载进内存（幂等），读（search/query）前必须调用。

    Milvus 服务重启后，已持久化的集合会变为 released 状态，此时
    search/query 报 code=101（Collection ... is in state 'released'），
    数据并未丢失，重新 load 即可恢复检索。
    """
    if not client.has_collection(collection_name=collection):
        return
    try:
        client.load_collection(collection_name=collection)
    except Exception as e:  # noqa: BLE001
        # load 失败不阻断读路径（Milvus Lite 常驻已加载；HTTP 服务端失败时由后续查询报出具体错误）
        logger.warning("Milvus 集合加载失败（%s）：%s", collection, str(e)[:160])


def _delete_slug(client: MilvusClient, collection: str, slug: str) -> None:
    """删除某文章的全部分块（slug 已通过白名单校验）"""
    if not client.has_collection(collection_name=collection):
        return
    client.delete(collection_name=collection, filter=f'slug == "{slug}"')


# ---------------- 索引 / 删除 ----------------

def _cosine(a: list[float], b: list[float]) -> float:
    """两向量余弦相似度（纯 Python 实现，不额外引入 numpy 依赖）"""
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def _embed_input(title: str, chunk: str, heading_path: str = "") -> str:
    """嵌入输入：块首拼《标题》/ 小节路径，增强主题相关性召回（落库文本仍为原块）"""
    prefix = f"《{title}》" if title else ""
    if heading_path:
        prefix = f"{prefix}/{heading_path}" if prefix else heading_path
    return f"{prefix}\n{chunk}" if prefix else chunk


def _embed_chunk_texts(
    space: str | None,
    title: str,
    chunks: list[str],
    headings: list[str] | None = None,
) -> list[list[float]]:
    """分块文本向量化（标题 / 小节路径拼入块首，增强主题相关性召回）

    抽样校验：acedata 偶发整批返回异常向量（与真实结果近乎正交，实测 16 条批量整批异常），
    每次批嵌入后重嵌首条比对（cos > 0.9 视为正常），异常则整批重试；
    仍异常时交给 _with_embed 切换到下一个提供商，全部不可用才报错中止，
    避免坏向量写入知识库。
    """
    heading_list = list(headings or [""] * len(chunks))
    inputs = [
        _embed_input(title, chunk, heading_path)
        for chunk, heading_path in zip(chunks, heading_list)
    ]

    def run(client):
        for attempt in range(3):
            vectors = client.embed_documents(inputs)
            if not vectors:
                return vectors
            again = client.embed_documents([inputs[0]])[0]
            if _cosine(vectors[0], again) > 0.9:
                return vectors
            logger.warning("嵌入抽样校验未通过（第 %d 次），整批重试", attempt + 1)
        raise RAGError("嵌入服务连续返回异常向量（acedata 偶发问题），请稍后重试")

    return _with_embed("分块向量化", run, space)


def _normalize_tags(tags) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = tags.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = [part.strip() for part in raw.split(",")]
        tags = parsed
    if isinstance(tags, (list, tuple)):
        out: list[str] = []
        for item in tags:
            text = str(item).strip()
            if text and text not in out:
                out.append(text)
        return out
    text = str(tags).strip()
    return [text] if text else []


def _tags_json(tags) -> str:
    """标签列表 → JSON 字符串（控制 UTF-8 字节数不超过 Milvus VARCHAR(500)）"""
    items = _normalize_tags(tags)
    while items:
        encoded = json.dumps(items, ensure_ascii=False)
        if len(encoded.encode("utf-8")) <= 500:
            return encoded
        items.pop()
    return "[]"


def _build_rows(
    slug: str,
    title: str,
    chunks: list[ChunkDraft],
    vectors: list[list[float]],
    tags_json: str,
    published_at: str,
) -> list[dict]:
    display_title = _truncate_utf8(title or slug, 500)
    date_text = _truncate_utf8(str(published_at or ""), 32)
    rows: list[dict] = []
    for idx, (chunk, vector) in enumerate(zip(chunks, vectors)):
        rows.append(
            {
                "id": f"{slug}:{idx}",
                "slug": slug,
                "title": display_title,
                "chunk_index": idx,
                "text": chunk.text,
                "heading_path": _truncate_utf8(chunk.heading_path or "", 500),
                "tags": tags_json,
                "published_at": date_text,
                "vector": vector,
            }
        )
    return rows


@_wrap_rag_errors("文章索引")
def index_article(
    slug: str,
    title: str,
    content,
    *,
    tags=None,
    published_at: str = "",
) -> int:
    """索引单篇文章（由 IndexJob worker 调用，直接使用数据库原文结构化 section）

    - content 可为 ChunkDraft 列表（推荐，article_to_text 输出）或纯文本字符串（兼容）；
    - 先完成分块与嵌入，再以稳定主键 id = "{slug}:{chunk_index}" upsert 覆盖（无 delete 窗口），
      并补删文章变短后的尾部残留块（filter: slug == X and chunk_index >= new_count）；
    - 活跃集合为旧版 schema 时抛 RAGSchemaOutdatedError（不写旧集合，等待重建升级）；
    - 活跃集合不存在时自动创建版本化新集合并原子切换指针；
    - 内容为空时清除该 slug 的旧分块，返回 0。
    """
    slug = _safe_slug(slug)
    title = (title or "").strip()
    chunks = split_text(_coerce_drafts(content))
    client = _client()
    collection = active_collection()

    if not chunks:
        if client.has_collection(collection_name=collection):
            _ensure_loaded(client, collection)
            _delete_slug(client, collection, slug)
            client.flush(collection_name=collection)
        _invalidate_bm25()
        return 0

    existed = client.has_collection(collection_name=collection)
    dim: int | None = None
    if existed:
        if not _supports_metadata(client, collection):
            raise RAGSchemaOutdatedError(
                "知识库集合为旧版结构（缺少结构化元数据字段 / 稳定主键），"
                "请先在 AI 设置中点击「重建知识库」升级后重试"
            )
        dim = _collection_dim(client, collection)

    space = current_space()
    texts = [chunk.text for chunk in chunks]
    headings = [chunk.heading_path for chunk in chunks]
    vectors = _embed_chunk_texts(space, title, texts, headings)
    if len(vectors) != len(chunks):
        raise RAGError("嵌入服务返回的向量数量与分块数不一致")
    if dim is not None and len(vectors[0]) != dim:
        raise RAGError(
            f"当前嵌入模型向量维度（{len(vectors[0])}）与知识库集合（{dim}）不一致，"
            "请点击「重建知识库」后重试"
        )

    if not existed:
        dim = len(vectors[0])
        new_name = _new_collection_name(client)
        created_new = False
        rows = _build_rows(
            slug, title or slug, chunks, vectors, _tags_json(tags), published_at
        )
        try:
            _create_v2_collection(client, new_name, dim)
            created_new = True
            # 先写入并 flush，再原子切换指针：切换前任一步失败都不会暴露空集合
            client.upsert(collection_name=new_name, data=rows)
            client.flush(collection_name=new_name)
            _switch_active(new_name, space)
        except Exception as e:  # noqa: BLE001
            if created_new:
                _drop_collection_best_effort(client, new_name)
            if isinstance(e, (RAGError, RAGConfigError)):
                raise
            raise RAGError(f"知识库集合初始化失败：{str(e)[:160]}") from e
        collection = new_name
    else:
        _ensure_loaded(client, collection)
        rows = _build_rows(
            slug, title or slug, chunks, vectors, _tags_json(tags), published_at
        )
        # 稳定主键 upsert：同 id 直接覆盖，避免「先 delete 再 insert」的丢失窗口
        client.upsert(collection_name=collection, data=rows)
        client.flush(collection_name=collection)
        # 文章变短时清理旧尾部块（新块 0..n-1 已覆盖，仅需删除 >= n 的残留）
        client.delete(
            collection_name=collection,
            filter=f'slug == "{slug}" and chunk_index >= {len(rows)}',
        )
        client.flush(collection_name=collection)
    _invalidate_bm25()
    logger.info("RAG 索引文章 %s：%d 个分块（集合 %s）", slug, len(rows), collection)
    return len(rows)


@_wrap_rag_errors("文章向量删除")
def delete_article(slug: str) -> int:
    """删除文章的全部向量（IndexJob delete 任务调用）；返回清理的分块数"""
    slug = _safe_slug(slug)
    client = _client()
    collection = active_collection()
    count = 0
    if client.has_collection(collection_name=collection):
        _ensure_loaded(client, collection)
        rows = client.query(
            collection_name=collection,
            filter=f'slug == "{slug}"',
            output_fields=["chunk_index"],
            limit=_QUERY_LIMIT,
        )
        count = len(rows)
        _delete_slug(client, collection, slug)
        client.flush(collection_name=collection)
    _invalidate_bm25()
    logger.info("RAG 删除文章 %s：清理 %d 个分块", slug, count)
    return count


def _row_dict(row) -> dict:
    """Milvus query 行 → 普通 dict（兼容不同返回形态）"""
    if isinstance(row, dict):
        return dict(row)
    try:
        return dict(row)
    except Exception:  # noqa: BLE001
        return {}


def _count_rows(client: MilvusClient, collection: str) -> int:
    """统计新版集合行数：优先 query count(*)（get_collection_stats 在 upsert 后不准确）"""
    try:
        rows = client.query(
            collection_name=collection,
            filter="chunk_index >= 0",
            output_fields=["count(*)"],
        )
        if rows:
            row = _row_dict(rows[0])
            if "count(*)" in row:
                return int(row["count(*)"])
    except Exception as e:  # noqa: BLE001
        logger.warning("集合 count(*) 查询失败，回退全量 query 统计：%s", str(e)[:120])
    rows = client.query(
        collection_name=collection,
        filter="chunk_index >= 0",
        output_fields=["id"],
        limit=_QUERY_LIMIT,
    )
    return len(rows)


def _get_attr(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _verify_sample_search(client: MilvusClient, collection: str, row: dict) -> bool:
    """重建校验：用首条向量做一次 search，确认命中新集合自身内容"""
    try:
        res = client.search(
            collection_name=collection,
            data=[row["vector"]],
            limit=1,
            output_fields=["id"],
        )
        hits = list(res[0]) if res and len(res) > 0 and res[0] is not None else []
        if not hits:
            return False
        hit = hits[0]
        hit_id = _get_attr(hit, "id")
        if hit_id is None:
            entity = _get_attr(hit, "entity") or {}
            hit_id = _get_attr(entity, "id")
        return str(hit_id) == str(row["id"])
    except Exception as e:  # noqa: BLE001
        logger.warning("重建抽样检索校验异常：%s", str(e)[:160])
        return False


@_wrap_rag_errors("知识库重建")
def rebuild(articles: list[dict]) -> dict:
    """全量重建知识库（影子集合 + 原子指针切换）

    步骤：
    1. 嵌入模型探活；内存中完成全部分块 + 向量化（任一篇失败即中止，不触碰 Milvus）；
    2. 新建版本化影子集合 {AI_RAG_COLLECTION}_v{unix_ts}，写入 + flush；
    3. 校验：query count(*) 数量与预期一致 + 抽样 search 命中自身；
    4. 元数据（model + collection）与指针文件原子切换，使新集合生效；
    5. 失效 BM25 缓存，best-effort 删除旧集合。

    失败时清理新集合，旧集合与旧指针保持不变。
    articles: [{slug, title, drafts|content, tags, published_at}]
    返回 {indexed, chunks, failed: [{slug, error}]}；failed 非空时 indexed 恒为 0。
    """
    # ① 真实调用一次嵌入 API 提前验证可用（key 失效时快速失败，不触碰 Milvus）
    # 重建允许切换向量空间：新集合按主嵌入模型的维度重新创建，成功后写入元数据
    space = ai_embed.default_space()
    if not space:
        raise RAGConfigError("嵌入模型未配置：请先在 .env 填写 AI_EMBED_API_KEY")
    try:
        probe_vec = _with_embed("嵌入模型探活", lambda c: c.embed_query("维度探测"), space)
    except RAGError as e:
        raise RAGError(f"嵌入模型当前不可用（现有知识库未改动）：{e}") from e
    probe_dim = len(probe_vec)

    # ② 内存中完成全部文章的分块 + 向量化（此阶段不接触 Milvus）
    prepared: list[dict] = []
    failed: list[dict] = []
    for raw in articles or []:
        item = raw if isinstance(raw, dict) else {}
        raw_slug = str(item.get("slug") or "").strip()
        try:
            slug = _safe_slug(raw_slug)
            title = str(item.get("title") or "").strip()
            source = item.get("drafts") if "drafts" in item else item.get("content")
            chunks = split_text(_coerce_drafts(source))
            if not chunks:
                continue
            texts = [chunk.text for chunk in chunks]
            headings = [chunk.heading_path for chunk in chunks]
            vectors = _embed_chunk_texts(space, title, texts, headings)
            if len(vectors) != len(chunks):
                raise RAGError("嵌入服务返回的向量数量与分块数不一致")
            if vectors and len(vectors[0]) != probe_dim:
                raise RAGError(
                    f"向量维度不一致（{len(vectors[0])} != {probe_dim}），"
                    "该提供商不可用于本次重建"
                )
            prepared.append(
                {
                    "slug": slug,
                    "title": title or slug,
                    "chunks": chunks,
                    "vectors": vectors,
                    "tags": _tags_json(item.get("tags")),
                    "published_at": str(item.get("published_at") or ""),
                }
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("RAG 重建准备文章 %s 失败：%s", raw_slug, e)
            failed.append({"slug": raw_slug, "error": str(e)[:160]})

    # ③ 任一篇失败即中止：旧集合原样保留，避免被清空或写入半新半旧数据
    if failed or not prepared:
        return {"indexed": 0, "chunks": 0, "failed": failed}

    rows: list[dict] = []
    for entry in prepared:
        rows.extend(
            _build_rows(
                entry["slug"],
                entry["title"],
                entry["chunks"],
                entry["vectors"],
                entry["tags"],
                entry["published_at"],
            )
        )

    # ④ 影子集合：独立创建并写入，全部校验通过后才切换指针
    client = _client()
    old_collection = active_collection()
    old_exists = client.has_collection(collection_name=old_collection)
    new_name = _new_collection_name(client)
    created = False
    try:
        _create_v2_collection(client, new_name, probe_dim)
        created = True
        client.insert(collection_name=new_name, data=rows)
        client.flush(collection_name=new_name)
        actual = _count_rows(client, new_name)
        if actual != len(rows):
            raise RAGError(f"重建校验失败：集合行数（{actual}）与预期（{len(rows)}）不一致")
        if not _verify_sample_search(client, new_name, rows[0]):
            raise RAGError("重建校验失败：抽样检索未命中新集合自身内容")
        _switch_active(new_name, space)
    except Exception as e:  # noqa: BLE001
        if created:
            _drop_collection_best_effort(client, new_name)
        if isinstance(e, (RAGError, RAGConfigError)):
            raise
        raise RAGError(f"知识库重建失败：{str(e)[:200]}") from e

    _invalidate_bm25()
    if old_exists and old_collection and old_collection != new_name:
        _drop_collection_best_effort(client, old_collection)
    logger.info(
        "RAG 知识库重建完成：%d 篇文章 / %d 个分块，活跃集合 %s",
        len(prepared),
        len(rows),
        new_name,
    )
    return {"indexed": len(prepared), "chunks": len(rows), "failed": []}


# ---------------- BM25 语料（内存缓存，索引变更 / 集合切换后失效） ----------------

_bm25_lock = threading.Lock()
_bm25_state: dict = {"collection": None, "bm25": None, "docs": None}


def _invalidate_bm25() -> None:
    with _bm25_lock:
        _bm25_state["collection"] = None
        _bm25_state["bm25"] = None
        _bm25_state["docs"] = None


def _all_chunks(client: MilvusClient) -> list[dict]:
    collection = active_collection()
    if not client.has_collection(collection_name=collection):
        return []
    _ensure_loaded(client, collection)
    if _supports_metadata(client, collection):
        filter_expr = "chunk_index >= 0"
        output_fields = [
            "slug",
            "title",
            "chunk_index",
            "text",
            "heading_path",
            "tags",
            "published_at",
        ]
    else:
        # 旧版集合：自增 INT64 主键（id >= 0 匹配全部行），无元数据字段
        filter_expr = "id >= 0"
        output_fields = ["slug", "title", "chunk_index", "text"]
    rows = client.query(
        collection_name=collection,
        filter=filter_expr,
        output_fields=output_fields,
        limit=_QUERY_LIMIT,
    )
    return [_row_dict(r) for r in rows]


def _get_bm25(client: MilvusClient):
    """构建（或复用缓存）BM25 索引：语料 = jieba 分词后的「标题 + 分块文本」"""
    collection = active_collection()
    with _bm25_lock:
        if _bm25_state["bm25"] is not None and _bm25_state.get("collection") == collection:
            return _bm25_state["bm25"], _bm25_state["docs"]
    docs = _all_chunks(client)
    if not docs:
        return None, []
    corpus = [
        list(
            jieba.cut(
                f"{d.get('title') or ''} {d.get('heading_path') or ''} {d.get('text') or ''}"
            )
        )
        for d in docs
    ]
    bm25 = BM25Okapi(corpus)
    with _bm25_lock:
        _bm25_state["collection"] = collection
        _bm25_state["bm25"] = bm25
        _bm25_state["docs"] = docs
    return bm25, docs


# ---------------- 混合检索（BM25 + 向量，RRF 融合） ----------------

def _hit_to_doc(hit) -> dict:
    """Milvus 检索命中 → {slug,title,text,chunk_index,heading_path,tags,published_at,vector_sim}"""
    entity = _get_attr(hit, "entity") or {}

    def pick(key, default=None):
        return (
            _get_attr(entity, key, None)
            if _get_attr(entity, key, None) is not None
            else _get_attr(hit, key, default)
        )

    return {
        "slug": pick("slug"),
        "title": pick("title"),
        "text": pick("text"),
        "chunk_index": pick("chunk_index", 0) or 0,
        "heading_path": pick("heading_path", "") or "",
        "tags": pick("tags", "") or "",
        "published_at": pick("published_at", "") or "",
        "vector_sim": float(_get_attr(hit, "distance", 0.0) or 0.0),
    }


def _empty_search_result(
    best_sim: float = 0.0, bm25_best: float = 0.0, bm25_coverage: float = 0.0
) -> dict:
    """检索无结果时的统一返回（保留全部信号字段，便于评测与调试）"""
    return {
        "docs": [],
        "has_content": False,
        "best_sim": round(best_sim, 4),
        "bm25_best": round(bm25_best, 4),
        "bm25_coverage": round(bm25_coverage, 4),
        "rrf_best": 0.0,
    }


def _bm25_signal(
    scores, order: list[int], corpus_docs: list[dict], tokens: list[str]
) -> tuple[float, float]:
    """BM25 信号：最高正向分 + 查询有效 token 在最高分 chunk 中的覆盖比例"""
    top_positive = [idx for idx in order if float(scores[idx]) > 0]
    if not top_positive or not tokens:
        return 0.0, 0.0
    best_idx = top_positive[0]
    best_score = float(scores[best_idx])
    row = corpus_docs[best_idx]
    # 与 _get_bm25 语料分词完全一致：标题 + 小节路径 + 正文
    doc_tokens = set(
        jieba.cut(
            f"{row.get('title') or ''} {row.get('heading_path') or ''} {row.get('text') or ''}"
        )
    )
    unique_tokens = list(dict.fromkeys(tokens))
    matched = sum(1 for token in unique_tokens if token in doc_tokens)
    return best_score, matched / len(unique_tokens)


def hybrid_search(question: str, top_k: int | None = None) -> dict:
    """混合检索：向量（COSINE）+ BM25（jieba），RRF 融合

    返回 {"docs": [{slug,title,text,heading_path,tags,published_at,score,vector_sim}],
          "has_content": bool, "best_sim": float,
          "bm25_best": float, "bm25_coverage": float, "rrf_best": float}
    命中判定（多信号融合，参数见 settings）：
    - strong_vector：向量最高相似度 >= AI_RAG_SCORE_THRESHOLD（高置信）；
    - keyword_hit：BM25 最高分 > 0 且查询 token 覆盖比例 >= AI_RAG_BM25_COVERAGE_MIN；
    - weak_vector_ok：向量最高相似度 >= AI_RAG_SCORE_THRESHOLD_LOW（补充置信下限）；
    - has_content = strong_vector or (weak_vector_ok and keyword_hit)；
    专名门（英文 / 数字专名未出现在主题区）保留在最前，直接判未命中。
    """
    question = (question or "").strip()
    top_k = top_k or settings.AI_RAG_TOP_K
    if not question:
        return _empty_search_result()

    client = _client()
    collection = active_collection()
    if not client.has_collection(collection_name=collection):
        return _empty_search_result()
    _ensure_loaded(client, collection)

    query_vec = _with_embed("嵌入模型调用", lambda c: c.embed_query(question))

    output_fields = ["slug", "title", "text", "chunk_index"]
    if _supports_metadata(client, collection):
        output_fields += ["heading_path", "tags", "published_at"]

    # ① 向量检索（COSINE 相似度，越大越相关；索引写入时已 flush，直接检索可见）
    vec_docs: list[dict] = []
    try:
        raw = client.search(
            collection_name=collection,
            data=[query_vec],
            limit=_RECALL_K,
            output_fields=output_fields,
        )
        first = list(raw[0]) if raw and len(raw) > 0 and raw[0] is not None else []
        vec_docs = [_hit_to_doc(h) for h in first]
    except Exception as e:  # noqa: BLE001
        raise RAGError(f"向量检索失败：{str(e)[:160]}") from e

    # ② BM25 关键词检索（jieba 分词；过滤疑问词/虚词与纯标点，避免噪声命中无关文章）
    bm25_docs: list[dict] = []
    tokens = [
        t
        for t in jieba.cut(question)
        if t.strip() and t not in _BM25_STOPWORDS and re.search(r"\w", t)
    ]
    corpus_docs: list[dict] = []
    bm25_best = 0.0
    bm25_coverage = 0.0
    try:
        bm25, corpus_docs = _get_bm25(client)
        if bm25 is not None and tokens:
            scores = bm25.get_scores(tokens)
            order = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)[:_RECALL_K]
            bm25_best, bm25_coverage = _bm25_signal(scores, order, corpus_docs, tokens)
            for idx in order:
                if float(scores[idx]) <= 0:
                    continue
                row = corpus_docs[idx]
                bm25_docs.append(
                    {
                        "slug": row.get("slug"),
                        "title": row.get("title"),
                        "text": row.get("text"),
                        "chunk_index": row.get("chunk_index", 0),
                        "heading_path": row.get("heading_path", ""),
                        "tags": row.get("tags", ""),
                        "published_at": row.get("published_at", ""),
                        "vector_sim": None,
                    }
                )
    except RAGError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("BM25 检索失败（已跳过关键词通道）：%s", e)

    # ③ 英文/数字专名覆盖检查：查询中的英文/数字词（如软件名 cubase）未出现在知识库
    #    「主题区」（标题 + 块首 80 字）时，直接判「博客没有相应内容」——即使向量偶然相似
    #    （实测 "cubase的基本使用" 与剪映文章相似度 0.47，属音视频工具的笼统相似）；
    #    仅正文深处顺带提及的词不算主题（如 hello-world 正文一句「后续对接 Django」）；
    #    中文词存在同义表达（如「分块」≈「切分」），不做此检查，交给相似度 / BM25 融合判定。
    ascii_tokens = [t for t in tokens if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", t)]
    if ascii_tokens and corpus_docs:
        corpus_head = " ".join(
            f"{d.get('title') or ''} {(d.get('text') or '')[:80]}" for d in corpus_docs
        ).lower()
        if not any(t.lower() in corpus_head for t in ascii_tokens):
            best_sim = max((float(d.get("vector_sim") or 0.0) for d in vec_docs), default=0.0)
            return _empty_search_result(
                best_sim=best_sim, bm25_best=bm25_best, bm25_coverage=bm25_coverage
            )

    # ④ RRF 融合（slug + chunk_index 相同视为同一条分块）
    def _key(doc: dict) -> tuple:
        return (str(doc.get("slug")), int(doc.get("chunk_index") or 0))

    fused: dict[tuple, dict] = {}
    for rank, doc in enumerate(vec_docs):
        item = fused.setdefault(_key(doc), {**doc, "score": 0.0})
        item["vector_sim"] = doc.get("vector_sim")
        item["score"] += 1.0 / (_RRF_K + rank + 1)
    for rank, doc in enumerate(bm25_docs):
        item = fused.setdefault(_key(doc), {**doc, "score": 0.0})
        item["score"] += 1.0 / (_RRF_K + rank + 1)

    ranked = sorted(fused.values(), key=lambda d: d["score"], reverse=True)
    rrf_best = float(ranked[0]["score"]) if ranked else 0.0

    # 同一文章最多取 _MAX_PER_SLUG 条，避免单篇霸榜
    picked: list[dict] = []
    per_slug: Counter = Counter()
    for doc in ranked:
        slug_key = str(doc.get("slug"))
        if per_slug[slug_key] >= _MAX_PER_SLUG:
            continue
        per_slug[slug_key] += 1
        picked.append(doc)
        if len(picked) >= top_k:
            break

    # ⑤ 命中判定：多信号融合（高置信向量 或 中低向量 + BM25 关键词强证据）
    best_sim = max((d.get("vector_sim") or 0.0 for d in vec_docs), default=0.0)
    strong_vector = best_sim >= settings.AI_RAG_SCORE_THRESHOLD
    keyword_hit = bm25_best > 0 and bm25_coverage >= settings.AI_RAG_BM25_COVERAGE_MIN
    weak_vector_ok = best_sim >= settings.AI_RAG_SCORE_THRESHOLD_LOW
    has_content = bool(strong_vector or (weak_vector_ok and keyword_hit))
    return {
        "docs": picked,
        "has_content": has_content,
        "best_sim": round(best_sim, 4),
        "bm25_best": round(bm25_best, 4),
        "bm25_coverage": round(bm25_coverage, 4),
        "rrf_best": round(rrf_best, 4),
    }


# ---------------- 状态 ----------------

def get_status() -> dict:
    """知识库状态（供 AI 设置弹窗展示）：文章数 / 分块数 / 已索引 slug 列表 / 活跃集合名"""
    collection = active_collection()
    try:
        client = _client()
    except RAGError as e:
        return {
            "milvus_ok": False,
            "collection_exists": False,
            "collection": collection,
            "chunks": 0,
            "articles": 0,
            "slugs": [],
            "detail": str(e),
        }
    if not client.has_collection(collection_name=collection):
        return {
            "milvus_ok": True,
            "collection_exists": False,
            "collection": collection,
            "chunks": 0,
            "articles": 0,
            "slugs": [],
        }
    try:
        _ensure_loaded(client, collection)
        filter_expr = "chunk_index >= 0" if _supports_metadata(client, collection) else "id >= 0"
        rows = client.query(
            collection_name=collection,
            filter=filter_expr,
            output_fields=["slug"],
            limit=_QUERY_LIMIT,
        )
    except Exception as e:  # noqa: BLE001
        return {
            "milvus_ok": False,
            "collection_exists": True,
            "collection": collection,
            "chunks": 0,
            "articles": 0,
            "slugs": [],
            "detail": str(e)[:160],
        }
    counter = Counter(str(_row_dict(r).get("slug")) for r in rows)
    return {
        "milvus_ok": True,
        "collection_exists": True,
        "collection": collection,
        "chunks": len(rows),
        "articles": len(counter),
        "slugs": sorted(counter.keys()),
    }
