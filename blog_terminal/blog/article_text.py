# -*- coding: utf-8 -*-
"""文章正文结构化提取（后端 RAG 索引入口，替代前端折叠纯文本）

将 Article 的原始正文按格式提取为若干 section（ChunkDraft）：
- HTML（lxml）：保留标题层级（heading_path 栈）、代码块缩进与换行、表格行列、图片 alt、
  段落 / 列表 / 引用换行，丢弃 script/style；
- Markdown（markdown-it-py）：解析 token 流，保留标题层级、围栏代码块原文、表格、
  行内 / 块级公式（$...$ / $$...$$）原文与图片 alt；
- 每个 section 记录 text（该小节正文）与 heading_path（标题路径），供 ai_rag 分块时继承。
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from typing import Any

from lxml import html as lxml_html
from markdown_it import MarkdownIt

_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_TAGS = frozenset(
    {
        *_HEADING_TAGS,
        "pre",
        "table",
        "p",
        "li",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "aside",
        "figure",
        "figcaption",
        "blockquote",
        "ul",
        "ol",
        "dl",
        "dt",
        "dd",
        "hr",
        "form",
        "fieldset",
    }
)
# 容器标签：进入后按子节点顺序继续遍历
_CONTAINER_TAGS = frozenset(
    {
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "aside",
        "figure",
        "figcaption",
        "ul",
        "ol",
        "dl",
        "dt",
        "dd",
        "form",
        "fieldset",
    }
)
# 标题路径分隔符
PATH_SEP = " > "
# Markdown 公式占位符（纯字母数字，避免被 Markdown 强调 / 链接等规则改写）
_MATH_PLACEHOLDER = "RAGFORMULAPLACEHOLDER{}END"
# 块级 $$...$$ 优先于行内 $...$
_MATH_RE = re.compile(r"(?<!\\)\$\$[\s\S]+?(?<!\\)\$\$|(?<!\\)\$(?!\$)[^$\n]+?(?<!\\)\$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_LANG_RE = re.compile(r"(?:language|lang)-([A-Za-z0-9_+#.-]+)", re.IGNORECASE)


@dataclass(frozen=True)
class ChunkDraft:
    """结构化正文片段：text 为原文块，heading_path 为其所属标题路径（可空）"""

    text: str
    heading_path: str = ""


# ---------------- 公共工具 ----------------


def _tag(el: Any) -> str:
    tag = getattr(el, "tag", None)
    return tag.lower() if isinstance(tag, str) else ""


def _clean_inline(text: str) -> str:
    """行内文本清理：统一换行、折叠行内多余空白，但保留 <br> 产生的换行"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for raw in text.split("\n"):
        line = re.sub(r"[ \t\f\v\u00a0]+", " ", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _img_marker(alt: str | None) -> str:
    alt_text = (alt or "").strip()
    return f"[图片：{alt_text}]" if alt_text else "[图片]"


def _format_code_block(code: str, lang: str = "") -> str:
    """代码块保留原始缩进与换行，输出围栏块（围栏长度自动避让内部反引号）"""
    code = (code or "").replace("\r\n", "\n").replace("\r", "\n")
    if not code.strip():
        return ""
    code = code.strip("\n")
    fence = "```"
    while fence in code:
        fence += "`"
    info = (lang or "").strip().split()[0] if (lang or "").strip() else ""
    return f"{fence}{info}\n{code}\n{fence}"


class _SectionBuilder:
    """按文档顺序收集 section：遇到标题更新 heading_path 栈，块之间以空行分隔"""

    def __init__(self) -> None:
        self.sections: list[ChunkDraft] = []
        self._blocks: list[str] = []
        self._body_count = 0
        self._stack: list[tuple[int, str]] = []
        self._path = ""

    def heading(self, level: int, text: str) -> None:
        text = _clean_inline(text)
        # 过滤 setext 装饰线等无意义标题行（"====" / "----" 被 Markdown 误判为标题时）
        text = " ".join(
            part
            for part in text.split("\n")
            if part.strip() and not re.fullmatch(r"[=\-*#_~]{3,}", part.strip())
        ).strip()
        if not text:
            return
        self._flush()
        while self._stack and self._stack[-1][0] >= level:
            self._stack.pop()
        self._stack.append((level, text))
        self._path = PATH_SEP.join(item for _, item in self._stack)
        self._blocks = ["#" * level + " " + text]
        self._body_count = 0

    def add_block(self, text: str, prefix: str = "") -> None:
        text = (text or "").strip()
        if not text:
            return
        if prefix:
            text = "\n".join(prefix + line for line in text.splitlines())
        self._blocks.append(text)
        self._body_count += 1

    def _flush(self) -> None:
        if self._body_count > 0 and self._blocks:
            self.sections.append(
                ChunkDraft(text="\n\n".join(self._blocks).strip(), heading_path=self._path)
            )
        self._blocks = []
        self._body_count = 0

    def finish(self) -> list[ChunkDraft]:
        self._flush()
        return [s for s in self.sections if s.text.strip()]


# ---------------- HTML 提取（lxml） ----------------


def _render_html_inline(node: Any) -> str:
    """行内渲染：保留 <br> 换行、图片标记；丢弃 script/style/注释"""
    tag = _tag(node)
    if not tag or tag in _SKIP_TAGS:
        return ""
    if tag == "br":
        return "\n"
    if tag == "img":
        return _img_marker(node.get("alt"))
    parts: list[str] = []
    if node.text:
        parts.append(node.text)
    for child in node:
        parts.append(_render_html_inline(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _pre_text(el: Any) -> str:
    """提取 <pre> 内文本：保留文本节点自带换行，<br> 转 \\n（text_content 会丢失 <br> 换行）"""
    parts: list[str] = []

    def walk(node: Any) -> None:
        tag = _tag(node)
        if tag in _SKIP_TAGS:
            return
        if tag == "br":
            parts.append("\n")
        else:
            block = tag in _BLOCK_TAGS and tag not in ("pre",)
            if block and parts and not parts[-1].endswith("\n"):
                parts.append("\n")
            if node.text:
                parts.append(node.text)
            for child in node:
                walk(child)
                if child.tail:
                    parts.append(child.tail)
            if block:
                parts.append("\n")

    walk(el)
    return "".join(parts).replace("\r\n", "\n").replace("\r", "\n").strip("\n")


def _pre_language(el: Any) -> str:
    classes = [el.get("class") or ""]
    data_lang = (el.get("data-language") or "").strip()
    if data_lang:
        return data_lang
    for code in el.iter("code"):
        classes.append(code.get("class") or "")
    for cls in classes:
        match = _LANG_RE.search(cls)
        if match:
            return match.group(1)
    return ""


def _table_text(el: Any) -> str:
    rows: list[str] = []
    for tr in el.xpath(".//tr"):
        cells = []
        for cell in tr.xpath("./th|./td"):
            cell_text = _clean_inline(_render_html_inline(cell)).replace("\n", " ").strip()
            cells.append(cell_text)
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


class _HtmlExtractor:
    def __init__(self) -> None:
        self.builder = _SectionBuilder()

    def _walk_children(self, el: Any, prefix: str = "") -> None:
        buf: list[str] = []

        def flush() -> None:
            if not buf:
                return
            text = _clean_inline("".join(buf))
            buf.clear()
            self.builder.add_block(text, prefix=prefix)

        if el.text:
            buf.append(el.text)
        for child in el:
            tag = _tag(child)
            if not tag or tag in _SKIP_TAGS:
                pass
            elif tag in _BLOCK_TAGS:
                flush()
                self._walk(child, prefix=prefix)
            else:
                buf.append(_render_html_inline(child))
            if child.tail:
                buf.append(child.tail)
        flush()

    def _walk(self, el: Any, prefix: str = "") -> None:
        tag = _tag(el)
        if not tag or tag in _SKIP_TAGS:
            return
        if tag in _HEADING_TAGS:
            self.builder.heading(int(tag[1]), _render_html_inline(el))
        elif tag == "pre":
            self.builder.add_block(
                _format_code_block(_pre_text(el), _pre_language(el))
            )
        elif tag == "table":
            self.builder.add_block(_table_text(el))
        elif tag == "img":
            self.builder.add_block(_img_marker(el.get("alt")), prefix=prefix)
        elif tag == "p":
            self.builder.add_block(_clean_inline(_render_html_inline(el)), prefix=prefix)
        elif tag == "li":
            self._walk_children(el, prefix=prefix + "- ")
        elif tag == "blockquote":
            self._walk_children(el, prefix=prefix + "> ")
        elif tag in _CONTAINER_TAGS:
            self._walk_children(el, prefix=prefix)
        elif tag in ("br", "hr"):
            return
        else:
            # 顶层行内元素（span / strong / code 等）
            self.builder.add_block(
                _clean_inline(_render_html_inline(el)), prefix=prefix
            )

    def extract(self, content: str) -> list[ChunkDraft]:
        if not (content or "").strip():
            return []
        try:
            root = lxml_html.fragment_fromstring(content, create_parent="div")
        except Exception:  # noqa: BLE001
            try:
                root = lxml_html.fromstring(content)
            except Exception:  # noqa: BLE001
                return []
        self._walk_children(root)
        return self.builder.finish()


# ---------------- Markdown 提取（markdown-it-py） ----------------


def _protect_math(content: str) -> tuple[str, dict[str, str]]:
    """把 $...$ / $$...$$ 公式替换为占位符，避免被 Markdown 强调等规则拆改"""
    formulas: dict[str, str] = {}

    def repl(match: re.Match) -> str:
        idx = len(formulas)
        token = _MATH_PLACEHOLDER.format(idx)
        formulas[token] = match.group(0)
        return token

    return _MATH_RE.sub(repl, content), formulas


def _restore_math(text: str, formulas: dict[str, str]) -> str:
    for token, raw in formulas.items():
        if token in text:
            text = text.replace(token, raw)
    return text


def _md_parser() -> MarkdownIt:
    return MarkdownIt("commonmark", {"html": True, "typographer": False}).enable("table")


# 纯文本笔记被标成 markdown 时，markdown-it 会把 "====" 当 setext 标题、把 "1. xxx"
# 重排成列表项（编号错乱）。检测到无明显 Markdown 结构、但含中文编号标题行的文本时，
# 按纯文本保留原行，交给 ai_rag.split_text 的隐式小节识别处理。
_PLAIN_CHAPTER_LINE_RE = re.compile(r"^#{0,6}\s*[一二三四五六七八九十百零]+[、.．]\s*\S")
_PLAIN_NUMBER_LINE_RE = re.compile(r"^#{0,6}\s*\d+(?:\.\d+)*[、.．]\s*\S")
_MD_STRUCTURE_RE = re.compile(
    # 注：不把 ATX 标题（^# ）当作纯文本证据——纯文本笔记里的代码注释也会顶格以 "#" 开头；
    # 仅凭 # 标题的真 Markdown 文章走纯文本分支后，ai_rag 仍会识别 # 行作为章节标题。
    r"^```|^~~~|`[^`\n]+`|\*\*[^*\n]+\*\*|!?\[[^\]]*\]\([^)]+\)|^>\s|^\|.*\|\s*$",
    re.MULTILINE,
)
_DECOR_LINE_RE = re.compile(r"^[=\-*_~]{3,}$")


def _looks_like_plaintext_markdown(content: str) -> bool:
    """无明显 Markdown 结构、但含中文编号标题行的纯文本"""
    text = content or ""
    if _MD_STRUCTURE_RE.search(text):
        return False
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    chapters = sum(1 for line in lines if _PLAIN_CHAPTER_LINE_RE.match(line.strip()))
    numbers = sum(1 for line in lines if _PLAIN_NUMBER_LINE_RE.match(line.strip()))
    return chapters >= 2 or (chapters >= 1 and numbers >= 3)


def _plaintext_drafts(content: str) -> list[ChunkDraft]:
    """纯文本 → 单个 section：保留行结构与缩进，仅去掉 ==== 等装饰分隔线"""
    lines: list[str] = []
    for raw in content.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if _DECOR_LINE_RE.match(line.strip()):
            continue
        lines.append(line)
    text = "\n".join(lines).strip()
    return [ChunkDraft(text=text)] if text else []


def _strip_html_inline(raw: str) -> str:
    text = _HTML_TAG_RE.sub("", raw or "")
    return _clean_inline(html_lib.unescape(text))


def _render_md_inline(token: Any) -> str:
    """渲染 inline token 的子 token：保留行内代码反引号、图片 alt、换行、公式占位符"""
    parts: list[str] = []
    for child in token.children or []:
        ctype = child.type
        if ctype == "text":
            parts.append(child.content or "")
        elif ctype == "code_inline":
            parts.append(f"`{child.content or ''}`")
        elif ctype in ("softbreak", "hardbreak"):
            parts.append("\n")
        elif ctype == "image":
            alt = (child.content or "").strip()
            if not alt and child.attrs:
                alt = str(child.attrs.get("alt") or "").strip()
            parts.append(_img_marker(alt))
        elif ctype == "html_inline":
            parts.append(_strip_html_inline(child.content or ""))
        elif ctype in ("text_special",):
            parts.append(child.content or "")
        elif not ctype.endswith("_open") and not ctype.endswith("_close") and child.content:
            parts.append(child.content)
    return "".join(parts)


class _MarkdownExtractor:
    def __init__(self) -> None:
        self.builder = _SectionBuilder()
        self._list_stack: list[dict] = []
        self._pending_prefix = ""
        self._quote_depth = 0

    def _add_block(self, text: str, *, clean: bool = True) -> None:
        prefix = "".join("> " for _ in range(self._quote_depth)) + self._pending_prefix
        self._pending_prefix = ""
        body = _clean_inline(text) if clean else (text or "").strip("\n")
        if body.strip():
            self.builder.add_block(body, prefix=prefix)

    def _consume_heading(self, tokens: list, index: int) -> int:
        opening = tokens[index]
        try:
            level = int(str(opening.tag).lstrip("h") or 1)
        except ValueError:
            level = 1
        j = index + 1
        parts: list[str] = []
        while j < len(tokens) and tokens[j].type != "heading_close":
            if tokens[j].type == "inline":
                parts.append(_render_md_inline(tokens[j]))
            j += 1
        self.builder.heading(level, "".join(parts))
        return j + 1

    def _consume_table(self, tokens: list, index: int) -> tuple[str, int]:
        rows: list[str] = []
        cells: list[str] = []
        current: list[str] = []
        depth = 0
        j = index
        while j < len(tokens):
            tok = tokens[j]
            if tok.type == "table_open":
                depth += 1
            elif tok.type == "table_close":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            elif depth == 1:
                if tok.type == "tr_open":
                    cells = []
                    current = []
                elif tok.type == "inline":
                    current.append(_clean_inline(_render_md_inline(tok)).replace("\n", " "))
                elif tok.type in ("th_close", "td_close"):
                    cells.append("".join(current).strip())
                    current = []
                elif tok.type == "tr_close":
                    if any(cells):
                        rows.append(" | ".join(cells))
            j += 1
        return "\n".join(rows), j

    def _on_token(self, tokens: list, index: int) -> int:
        tok = tokens[index]
        ttype = tok.type
        if ttype == "heading_open":
            return self._consume_heading(tokens, index)
        if ttype in ("fence", "code_block"):
            lang = (tok.info or "").strip().split()[0] if (tok.info or "").strip() else ""
            self._add_block(_format_code_block(tok.content, lang), clean=False)
            return index + 1
        if ttype == "table_open":
            text, nxt = self._consume_table(tokens, index)
            if text:
                self._add_block(text)
            return nxt
        if ttype == "inline":
            self._add_block(_render_md_inline(tok))
        elif ttype == "html_block":
            fallback = _strip_html_inline(tok.content or "")
            if fallback:
                self._add_block(fallback)
        elif ttype == "hr":
            self._add_block("---")
        elif ttype == "bullet_list_open":
            self._list_stack.append({"type": "bullet", "counter": 0})
        elif ttype == "ordered_list_open":
            start = 1
            if tok.attrs and tok.attrs.get("start"):
                try:
                    start = int(str(tok.attrs.get("start")))
                except ValueError:
                    start = 1
            self._list_stack.append({"type": "ordered", "counter": start - 1})
        elif ttype in ("bullet_list_close", "ordered_list_close"):
            if self._list_stack:
                self._list_stack.pop()
        elif ttype == "list_item_open":
            if self._list_stack:
                top = self._list_stack[-1]
                if top["type"] == "bullet":
                    self._pending_prefix = "- "
                else:
                    top["counter"] += 1
                    self._pending_prefix = f"{top['counter']}. "
            else:
                self._pending_prefix = "- "
        elif ttype == "list_item_close":
            self._pending_prefix = ""
        elif ttype == "blockquote_open":
            self._quote_depth += 1
        elif ttype == "blockquote_close":
            self._quote_depth = max(self._quote_depth - 1, 0)
        return index + 1

    def extract(self, content: str) -> list[ChunkDraft]:
        if not (content or "").strip():
            return []
        if _looks_like_plaintext_markdown(content):
            return _plaintext_drafts(content)
        masked, formulas = _protect_math(content)
        tokens = _md_parser().parse(masked)
        i = 0
        while i < len(tokens):
            i = self._on_token(tokens, i)
        drafts = self.builder.finish()
        return [
            ChunkDraft(
                text=_restore_math(draft.text, formulas),
                heading_path=_restore_math(draft.heading_path, formulas),
            )
            for draft in drafts
        ]


# ---------------- 对外入口 ----------------


def article_to_text(article: Any) -> list[ChunkDraft]:
    """从 Article 原文结构化提取 section 列表（按 format 分派 HTML / Markdown）"""
    content = str(getattr(article, "content", "") or "")
    fmt = str(getattr(article, "format", "html") or "html").strip().lower()
    if not content.strip():
        return []
    if fmt == "markdown":
        return _MarkdownExtractor().extract(content)
    drafts = _HtmlExtractor().extract(content)
    if drafts:
        return drafts
    # 极小概率 HTML 解析失败：退回纯文本兜底（仅去标签，不丢内容）
    try:
        fallback = _clean_inline(lxml_html.fromstring(content).text_content())
    except Exception:  # noqa: BLE001
        fallback = _clean_inline(_HTML_TAG_RE.sub("", content))
    return [ChunkDraft(text=fallback)] if fallback else []
