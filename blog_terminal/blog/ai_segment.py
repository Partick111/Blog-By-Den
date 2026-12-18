"""
AI 智能排版分段：POST /api/ai/segment/ 的提示词构造、模型输出解析与偏移校验。

背景（见 docs/可行性分析-富文本粘贴自动分段与Word图片.md §2.3）：
模型只返回「切分位置 + 段落类型」的 JSON，不重写 HTML；前端按字符偏移
拆分原 DOM，从而保留原有内联样式、链接与代码块。偏移按发送的纯文本计算
（0 基、左闭右开），后端必须严格校验：不越界、不重叠、类型合法、覆盖全部非空白字符。

提供给 AISegmentView 使用：
- build_prompt(text, feedback)：构造中文提示词（重试时附带上次失败原因）；
- parse_llm_reply(raw, text)：从模型回复提取 JSON 并校验，返回 (spans, error)。
"""
from __future__ import annotations

import json
import re

# 单次请求最大输入字符数（与前端 src/utils/tinymce.ts 的 AI_FORMAT_MAX_INPUT 保持一致，
# 超长直接 400 拒绝，不静默截断——截断会让模型漏掉后半篇内容）
MAX_INPUT = 8000

# 允许的片段类型：paragraph 正文段落 / h2~h4 站内标题层级（h1 留给文章标题）
VALID_TYPES = ("paragraph", "h2", "h3", "h4")

# 模型偶尔会用 ```json 代码块包裹输出
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def build_prompt(text: str, feedback: str | None = None) -> str:
    """构造 AI 分段提示词；feedback 非空（重试）时附上一次输出不合法的原因"""
    retry_line = (
        f"\n注意：你上一次的输出不符合要求（{feedback}），请严格按上述格式重新输出完整结果。\n"
        if feedback
        else ""
    )
    return (
        "你是一个中文文章排版助手。请阅读下面的文章正文（段落之间用换行分隔），"
        "按语义把它切分成多个段落，并识别其中自带的小标题。\n"
        "只输出一个 JSON 对象，不要输出解释、前后缀或代码块标记，格式如下：\n"
        '{"paragraphs":[{"start":0,"end":42,"type":"paragraph"},'
        '{"start":42,"end":60,"type":"h2"}]}\n'
        "规则：\n"
        "1. start、end 是下方「正文原文」的字符偏移，从 0 开始、左闭右开（不包含 end 位置），"
        "按原文逐字符计数（中文、标点、空格、换行都各算 1 个字符）。\n"
        "2. 片段按顺序排列、递增且互不重叠；所有非空白字符都必须被片段覆盖；"
        "空格与换行等空白可以归入相邻片段。\n"
        "3. type 只能是 paragraph（正文段落）、h2（一级小标题）、h3（二级小标题）、"
        "h4（三级小标题），不能使用其他值。\n"
        "4. 只依据原文切分和判断标题：不要改写、增删原文文字；只有原文中明显的小标题行"
        "（如「一、」「（一）」「1.」等引导的短行）才标为 h2 / h3 / h4；"
        "没有明显标题时全部使用 paragraph，不要凭空编造标题。\n"
        "5. 切分边界不要切断句子；按自然语义分段，单个段落通常不超过 300 字。\n"
        f"{retry_line}\n"
        f"正文原文：\n{text}"
    )


def extract_json_object(raw: str) -> dict | None:
    """从模型输出中提取 JSON 对象（容忍代码块围栏与前后说明文字）；失败返回 None"""
    content = (raw or "").strip()
    if not content:
        return None
    fence = _FENCE_RE.search(content)
    if fence:
        content = fence.group(1).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(content[start : end + 1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def validate_spans(data, text: str) -> tuple[list[dict] | None, str | None]:
    """校验模型返回的分段偏移。

    合法返回 (规范化片段列表, None)；非法返回 (None, 错误原因)。
    校验项：paragraphs 非空数组 / 偏移为整数且 0 <= start < end <= len(text) /
    按序不重叠 / type 在 VALID_TYPES 内 / 每个片段含非空白文字 / 覆盖全部非空白字符。
    """
    if not isinstance(data, dict):
        return None, "输出不是 JSON 对象"
    paragraphs = data.get("paragraphs")
    if not isinstance(paragraphs, list) or not paragraphs:
        return None, "缺少非空的 paragraphs 数组"
    length = len(text)
    covered = [False] * length
    spans: list[dict] = []
    prev_end = 0
    for index, item in enumerate(paragraphs):
        if not isinstance(item, dict):
            return None, f"第 {index + 1} 个片段不是对象"
        start = item.get("start")
        end = item.get("end")
        kind = item.get("type")
        # bool 是 int 的子类，需显式排除
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
        ):
            return None, f"第 {index + 1} 个片段的 start/end 不是整数"
        if not isinstance(kind, str) or kind not in VALID_TYPES:
            return None, f"第 {index + 1} 个片段的 type 不合法"
        if start < 0 or end > length or start >= end:
            return None, f"第 {index + 1} 个片段的偏移越界"
        if start < prev_end:
            return None, f"第 {index + 1} 个片段与前一个片段重叠或乱序"
        if not text[start:end].strip():
            return None, f"第 {index + 1} 个片段不含正文文字"
        for pos in range(start, end):
            covered[pos] = True
        prev_end = end
        spans.append({"start": start, "end": end, "type": kind})
    for pos, ch in enumerate(text):
        if not ch.isspace() and not covered[pos]:
            return None, "存在未被片段覆盖的正文内容"
    return spans, None


def parse_llm_reply(raw: str, text: str) -> tuple[list[dict] | None, str | None]:
    """解析模型回复：提取 JSON 对象 → 校验偏移。返回 (spans, error)"""
    data = extract_json_object(raw)
    if data is None:
        return None, "模型输出不是合法 JSON"
    spans, err = validate_spans(data, text)
    if err:
        return None, f"分段结果不合法：{err}"
    return spans, None
