"""
Word `.docx` 结构分析：在 mammoth 转换 HTML 之前识别段落语义。

mammoth 只按样式名映射输出 HTML，存在两类偏差：
- 代码块（等宽字体 + 底纹的普通段落）被输出为连续的 `<p>`，代码注释里的 `#`
  后续会被前端规则误判为标题；
- 带自动编号的段落（numbering.xml）丢失编号文本（如 1.1），并按列表输出为 `<ol>`，
  站内 ol 样式是 lower-roman，看起来像 i.；标题样式未命中时也会被当成列表项。

本模块直接用 lxml 解析 `word/document.xml` + `styles.xml` + `numbering.xml`：
1. 沿 basedOn 继承链、outlineLvl、中英文标题样式名识别标题，保留自动编号前缀；
2. 还原 numbering.xml 的多级编号文本：多级数字编号段落若带视觉标题信号
   （整段加粗 + 字号明显大于正文 + 短句无句末标点）则转标题，否则输出带编号前缀的
   普通段落（不再落成 `<ol>` 被显示成罗马数字）；
3. 无样式的手动视觉标题（整段加粗 + 字号 ≥ 正文 + 2pt + 短句无句末标点）保守转 h2；
4. 连续代码段落（代码样式 / 全等宽字体 / 底纹 + 代码特征）合并为一个代码块，
   由 transform_mammoth_document 输出为 `<pre><code>`。

对外：
- analyze_docx(data) -> DocxAnalysis：生成与 mammoth 段落顺序对应的段落计划；
- transform_mammoth_document(document, analysis)：mammoth transform_document 回调，
  按原文顺序消费计划、重建标题 / 普通编号段落 / 代码块。
"""
from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass, replace

from lxml import etree
from mammoth import documents as mdoc

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


_W_T = _w("t")
_W_TAB = _w("tab")
_W_BR = _w("br")
_W_NO_BREAK_HYPHEN = _w("noBreakHyphen")
_W_SOFT_HYPHEN = _w("softHyphen")
_W_P = _w("p")
_W_PPR = _w("pPr")
_W_RPR = _w("rPr")
_W_R = _w("r")
_W_TR = _w("tr")
_W_TRPR = _w("trPr")
_W_DEL = _w("del")
_W_STYLE = _w("style")
_MC_ALTERNATE = f"{{{MC_NS}}}AlternateContent"
_MC_FALLBACK = f"{{{MC_NS}}}Fallback"
_MC_CHOICE = f"{{{MC_NS}}}Choice"

# 内部样式名：供 docx_import.STYLE_MAP 映射为站内标签（避免与文档真实样式名冲突）
HEADING_STYLE_NAMES = {tag: f"__docx_{tag}__" for tag in ("h1", "h2", "h3", "h4")}
PLAIN_STYLE_NAME = "__docx_plain__"
CODE_STYLE_NAME = "__docx_code__"

# 遍历时整棵跳过的子树（属性节点 / 修订删除内容等，与 mammoth 的忽略规则一致）
_SKIP_SUBTREE_TAGS = {
    _W_PPR,
    _W_RPR,
    _W_DEL,
    _w("moveFrom"),
    _w("sectPr"),
    _w("tblPr"),
    _w("tblGrid"),
    _w("trPr"),
    _w("tcPr"),
}
_SKIP_TEXT_TAGS = _SKIP_SUBTREE_TAGS | {
    _w("instrText"),
    _w("fldChar"),
    _w("sdtPr"),
    _w("sdtEndPr"),
    _w("footnoteRef"),
    _w("endnoteRef"),
}

_SPACE_RE = re.compile(r"[\s\u200b\u200c\u200d\ufeff]+")
_CN_NUMERALS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}
_SENTENCE_END_RE = re.compile(r"[。；;，,]$")
_MULTI_LEVEL_LABEL_RE = re.compile(r"^\d+(?:\.\d+)+$")
_HEADING_MAX_CHARS = 40
_NUMBERED_HEADING_MAX_CHARS = 80

_MONO_FONT_RE = re.compile(
    r"consolas|courier|menlo|monaco|source\s*code|fira\s*code|inconsolata|cascadia|"
    r"lucida\s*console|dejavu\s*sans\s*mono|jetbrains\s*mono|roboto\s*mono|ubuntu\s*mono|"
    r"monospace|nsimsun|新宋体|\bmono\b",
    re.IGNORECASE,
)
_CODE_STYLE_RE = re.compile(
    r"code|代码|程序|macro|preformatted|预格式化|source\s*code|listing|console|terminal",
    re.IGNORECASE,
)
_CODE_LINE_RE = re.compile(
    r"^(?:#|//|/\*|\*/|\*|--|;;|<!--|-->|import\s|from\s+\S+\s+import\s|def\s|class\s|"
    r"function\s|const\s|let\s|var\s|return\b|print\s*\(|console\.|for\s*\(|while\s*\(|if\s*\(|"
    r"try\s*[:\{]|except\b|with\s+|lambda\b|@\w+|</?[a-zA-Z][\w:-]*[ >]|[{}])"
)


@dataclass
class ParagraphPlan:
    """单个段落的处理计划（text_key 用于与 mammoth 段落按文本对齐）"""

    action: str  # "heading" | "plain" | "code"
    text_key: str
    tag: str | None = None  # heading 时的目标标签 h1~h4
    prefix: str = ""  # 需补回段首的自动编号文本（如 "1.1 "）
    code_group: int = 0  # 连续代码段落共享的组号
    code_text: str | None = None  # 整组代码块文本（每段计划都带完整文本，容错补位）


@dataclass
class DocxAnalysis:
    plans: list[ParagraphPlan]


# ==================== 基础 XML 读取 ====================


def _parse_xml(data: bytes):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.fromstring(data, parser=parser)


def _read_xml_part(zf: zipfile.ZipFile, name: str):
    """读取可选附件（styles.xml / numbering.xml），缺失或损坏时返回 None（降级）"""
    try:
        raw = zf.read(name)
    except KeyError:
        return None
    try:
        return _parse_xml(raw)
    except (etree.XMLSyntaxError, ValueError):
        return None


def _w_attr(el, name: str):
    return None if el is None else el.get(_w(name))


def _child(el, tag: str):
    return None if el is None else el.find(_w(tag))


def _child_val(el, tag: str):
    return _w_attr(_child(el, tag), "val")


def _toggle_value(el) -> bool | None:
    """解析 w:b 这类开关属性：元素存在且 val 非 false/0/off 为 True；元素不存在为 None（继承）"""
    if el is None:
        return None
    val = el.get(_w("val"))
    if val is None:
        return True
    return val.strip().lower() not in ("0", "false", "off")


def _int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except (TypeError, ValueError):
        return None


def _shading_fill(el) -> str | None:
    """段落底纹填充色；auto / 白色（无底纹）返回 None"""
    if el is None:
        return None
    fill = (el.get(_w("fill")) or "").strip()
    if not fill or fill.lower() == "auto":
        return None
    if fill.upper() in ("FFFFFF", "FFF"):
        return None
    return fill


# ==================== 样式解析 ====================


@dataclass
class _RunProps:
    bold: bool | None = None
    size: int | None = None  # half-points（w:sz）
    font: str | None = None


def _merge_props(base: _RunProps, override: _RunProps) -> _RunProps:
    return _RunProps(
        bold=override.bold if override.bold is not None else base.bold,
        size=override.size if override.size is not None else base.size,
        font=override.font if override.font is not None else base.font,
    )


def _read_rpr(rpr) -> _RunProps:
    if rpr is None:
        return _RunProps()
    font = None
    rfonts = _child(rpr, "rFonts")
    if rfonts is not None:
        for attr in ("ascii", "hAnsi", "eastAsia"):
            value = rfonts.get(_w(attr))
            if value:
                font = value
                break
    return _RunProps(
        bold=_toggle_value(_child(rpr, "b")),
        size=_int_or_none(_child_val(rpr, "sz")),
        font=font,
    )


@dataclass
class _Style:
    style_id: str
    style_type: str
    name: str
    aliases: tuple[str, ...]
    based_on: str | None
    outline_level: int | None  # 0-based（w:outlineLvl）
    num_id: str | None
    ilvl: int | None
    shading: str | None
    rpr: _RunProps


def _level_from_name(name: str) -> int | None:
    """样式名 → 标题级别：0 为文档标题（Title，对应 h1），1~6 为 Word 一~六级标题"""
    if not name:
        return None
    key = unicodedata.normalize("NFKC", name).strip().lower()
    key = re.sub(r"[\s\-_·.]+", "", key)
    if not key:
        return None
    if key in ("title", "标题", "標題", "文档标题", "文章标题"):
        return 0
    match = re.fullmatch(r"(?:heading|标题|標題|h)([1-6])", key)
    if match:
        return int(match.group(1))
    match = re.fullmatch(r"([1-6])(?:级|級)?(?:标题|標題)", key)
    if match:
        return int(match.group(1))
    match = re.fullmatch(r"第?([一二三四五六])(?:级|級)?(?:标题|標題)", key)
    if match:
        return _CN_NUMERALS[match.group(1)]
    return None


class _Styles:
    """styles.xml 解析结果：样式继承链、标题级别、段落 / 字符属性继承"""

    def __init__(self, root):
        self.styles: dict[str, _Style] = {}
        self.default_paragraph_id: str | None = None
        self.default_rpr = _RunProps()
        self.default_ppr_shading: str | None = None
        self._heading_cache: dict[str | None, int | None] = {}
        if root is None:
            return
        defaults = _child(root, "docDefaults")
        if defaults is not None:
            rpr_default = _child(defaults, "rPrDefault")
            self.default_rpr = _read_rpr(_child(rpr_default, "rPr"))
            ppr_default = _child(defaults, "pPrDefault")
            self.default_ppr_shading = _shading_fill(_child(_child(ppr_default, "pPr"), "shd"))
        for style_el in root.findall(_W_STYLE):
            style = self._read_style(style_el)
            if style is None or style.style_id in self.styles:
                continue  # 与 mammoth 一致：忽略重复 styleId
            self.styles[style.style_id] = style
            if style.style_type == "paragraph":
                is_default = (style_el.get(_w("default")) or "").strip().lower() in (
                    "1",
                    "true",
                    "on",
                )
                if is_default and self.default_paragraph_id is None:
                    self.default_paragraph_id = style.style_id
        if self.default_paragraph_id is None and "Normal" in self.styles:
            self.default_paragraph_id = "Normal"

    @staticmethod
    def _read_style(style_el) -> _Style | None:
        style_id = style_el.get(_w("styleId"))
        if not style_id:
            return None
        ppr = _child(style_el, "pPr")
        outline_level = _int_or_none(_child_val(ppr, "outlineLvl"))
        if outline_level is not None and not (0 <= outline_level <= 8):
            outline_level = None
        numpr = _child(ppr, "numPr")
        num_id = _child_val(numpr, "numId")
        ilvl = _int_or_none(_child_val(numpr, "ilvl"))
        if num_id is not None and ilvl is None:
            ilvl = 0
        aliases_raw = _child_val(style_el, "aliases") or ""
        return _Style(
            style_id=style_id,
            style_type=style_el.get(_w("type")) or "",
            name=_child_val(style_el, "name") or "",
            aliases=tuple(a.strip() for a in re.split(r"[,，]", aliases_raw) if a.strip()),
            based_on=_child_val(style_el, "basedOn"),
            outline_level=outline_level,
            num_id=num_id,
            ilvl=ilvl,
            shading=_shading_fill(_child(ppr, "shd")),
            rpr=_read_rpr(_child(style_el, "rPr")),
        )

    def chain(self, style_id: str | None) -> list[_Style]:
        """样式继承链（派生 → 基类），带环保护"""
        result: list[_Style] = []
        seen: set[str] = set()
        current = style_id
        while current and current not in seen:
            seen.add(current)
            style = self.styles.get(current)
            if style is None:
                break
            result.append(style)
            current = style.based_on
        return result

    def heading_level(self, style_id: str | None) -> int | None:
        if style_id in self._heading_cache:
            return self._heading_cache[style_id]
        chain = self.chain(style_id)
        level: int | None = None
        for style in chain:
            for candidate in (style.name, *style.aliases):
                found = _level_from_name(candidate)
                if found is not None:
                    level = found
                    break
            if level is not None:
                break
        if level is None:
            for style in chain:
                if style.outline_level is not None:
                    level = style.outline_level + 1
                    break
        if level is None and not chain and style_id:
            # 样式表缺失 / 引用未定义样式时按 styleId 兜底（Heading1、标题1 等）
            level = _level_from_name(style_id)
        self._heading_cache[style_id] = level
        return level

    def paragraph_shading(self, style_id: str | None) -> str | None:
        for style in self.chain(style_id):
            if style.shading:
                return style.shading
        return self.default_ppr_shading

    def paragraph_numpr(self, style_id: str | None) -> tuple[str, int] | None:
        for style in self.chain(style_id):
            if style.num_id is not None:
                return style.num_id, style.ilvl or 0
        return None

    def base_run_props(self, style_id: str | None) -> _RunProps:
        props = self.default_rpr
        if self.default_paragraph_id:
            for style in reversed(self.chain(self.default_paragraph_id)):
                props = _merge_props(props, style.rpr)
        for style in reversed(self.chain(style_id)):
            props = _merge_props(props, style.rpr)
        return props

    def numbering_num_id(self, style_id: str | None) -> str | None:
        style = self.styles.get(style_id or "")
        if style is None or style.style_type != "numbering":
            return None
        return style.num_id


# ==================== 编号解析 ====================


@dataclass
class _LevelDef:
    start: int = 1
    num_fmt: str = "decimal"
    lvl_text: str = ""
    p_style: str | None = None
    is_lgl: bool = False


def _format_number(value: int, num_fmt: str) -> str:
    if num_fmt == "decimalZero":
        return f"{value:02d}" if 0 <= value < 10 else str(value)
    if num_fmt in ("lowerRoman", "upperRoman"):
        return _roman(value, upper=num_fmt == "upperRoman")
    if num_fmt in ("lowerLetter", "upperLetter"):
        return _letters(value, upper=num_fmt == "upperLetter")
    if num_fmt in (
        "chineseCounting",
        "chineseCountingThousand",
        "ideographDigital",
        "japaneseCounting",
        "taiwaneseCounting",
    ):
        return _chinese_number(value)
    return str(value)


_ROMAN_TABLE = (
    (1000, "m"),
    (900, "cm"),
    (500, "d"),
    (400, "cd"),
    (100, "c"),
    (90, "xc"),
    (50, "l"),
    (40, "xl"),
    (10, "x"),
    (9, "ix"),
    (5, "v"),
    (4, "iv"),
    (1, "i"),
)


def _roman(value: int, upper: bool) -> str:
    if value <= 0 or value >= 4000:
        return str(value)
    out: list[str] = []
    remaining = value
    for num, sym in _ROMAN_TABLE:
        while remaining >= num:
            out.append(sym)
            remaining -= num
    text = "".join(out)
    return text.upper() if upper else text


def _letters(value: int, upper: bool) -> str:
    if value <= 0:
        return str(value)
    letters = "abcdefghijklmnopqrstuvwxyz"
    out = ""
    remaining = value
    while remaining > 0:
        remaining, rem = divmod(remaining - 1, 26)
        out = letters[rem] + out
    return out.upper() if upper else out


def _chinese_number(value: int) -> str:
    digits = "零一二三四五六七八九"
    if value <= 0:
        return str(value)
    if value < 10:
        return digits[value]
    if value < 20:
        return "十" + (digits[value - 10] if value > 10 else "")
    if value < 100:
        tens, ones = divmod(value, 10)
        return digits[tens] + "十" + (digits[ones] if ones else "")
    if value < 1000:
        hundreds, rest = divmod(value, 100)
        head = digits[hundreds] + "百"
        if rest == 0:
            return head
        if rest < 10:
            return head + "零" + digits[rest]
        return head + _chinese_number(rest)
    return str(value)


_PLACEHOLDER_RE = re.compile(r"%([1-9])")


def _render_label(level: _LevelDef, levels: dict[int, _LevelDef], counters: dict[int, int]) -> str:
    def replace_placeholder(match: re.Match) -> str:
        idx = int(match.group(1)) - 1
        sub = levels.get(idx)
        fmt = "decimal" if level.is_lgl else (sub.num_fmt if sub else "decimal")
        start = sub.start if sub else 1
        value = counters.get(idx, start)
        return _format_number(value, fmt)

    return _PLACEHOLDER_RE.sub(replace_placeholder, level.lvl_text)


class _Numbering:
    """numbering.xml 解析 + 自动编号文本还原（按 numId 维护多级计数器）"""

    def __init__(self, root, styles: _Styles):
        self._styles = styles
        self._abstracts: dict[str, dict[int, _LevelDef]] = {}
        self._abstract_links: dict[str, str] = {}
        self._nums: dict[str, str] = {}
        self._overrides: dict[str, dict[int, _LevelDef]] = {}
        self._start_overrides: dict[str, dict[int, int]] = {}
        self._pstyle_levels: dict[str, tuple[str, int]] = {}
        self._counters: dict[str, dict[int, int]] = {}
        self._levels_cache: dict[str, dict[int, _LevelDef] | None] = {}
        if root is not None:
            self._parse(root)

    @staticmethod
    def _read_level(lvl) -> _LevelDef:
        return _LevelDef(
            start=_int_or_none(_child_val(lvl, "start")) or 1,
            num_fmt=_child_val(lvl, "numFmt") or "decimal",
            lvl_text=_child_val(lvl, "lvlText") or "",
            p_style=_child_val(lvl, "pStyle"),
            is_lgl=_toggle_value(_child(lvl, "isLgl")) is True,
        )

    def _parse(self, root) -> None:
        for ab in root.findall(_w("abstractNum")):
            ab_id = ab.get(_w("abstractNumId"))
            if ab_id is None:
                continue
            levels: dict[int, _LevelDef] = {}
            for lvl in ab.findall(_w("lvl")):
                ilvl = _int_or_none(lvl.get(_w("ilvl"))) or 0
                levels[ilvl] = self._read_level(lvl)
            self._abstracts[ab_id] = levels
            link = _child_val(ab, "numStyleLink")
            if link:
                self._abstract_links[ab_id] = link
            for ilvl, level in levels.items():
                if level.p_style and level.p_style not in self._pstyle_levels:
                    self._pstyle_levels[level.p_style] = (ab_id, ilvl)
        for num in root.findall(_w("num")):
            num_id = num.get(_w("numId"))
            ab_id = _child_val(num, "abstractNumId")
            if num_id is None or ab_id is None:
                continue
            self._nums[num_id] = ab_id
            for override in num.findall(_w("lvlOverride")):
                ilvl = _int_or_none(override.get(_w("ilvl"))) or 0
                start_override = _int_or_none(_child_val(override, "startOverride"))
                if start_override is not None:
                    self._start_overrides.setdefault(num_id, {})[ilvl] = start_override
                override_lvl = _child(override, "lvl")
                if override_lvl is not None:
                    self._overrides.setdefault(num_id, {})[ilvl] = self._read_level(override_lvl)

    def pstyle_ids(self) -> set[str]:
        return set(self._pstyle_levels)

    def _num_for_abstract(self, abstract_id: str) -> str | None:
        for num_id, ab_id in self._nums.items():
            if ab_id == abstract_id:
                return num_id
        return None

    def find_by_pstyle(self, style_id: str) -> tuple[str, int] | None:
        """numbering lvl 的 w:pStyle 直接关联段落样式（Word 多级列表绑定标题的常见方式）"""
        entry = self._pstyle_levels.get(style_id)
        if entry is None:
            return None
        abstract_id, ilvl = entry
        num_id = self._num_for_abstract(abstract_id)
        if num_id is None:
            return None
        return num_id, ilvl

    def _levels_for(self, num_id: str, seen: set[str] | None = None) -> dict[int, _LevelDef] | None:
        if num_id in self._levels_cache:
            return self._levels_cache[num_id]
        seen = seen or set()
        if num_id in seen:
            return None
        seen.add(num_id)
        abstract_id = self._nums.get(num_id)
        if abstract_id is None:
            return None
        link = self._abstract_links.get(abstract_id)
        if link:
            linked_num = self._styles.numbering_num_id(link)
            if linked_num and linked_num != num_id:
                base = self._levels_for(linked_num, seen)
                if base is not None:
                    self._levels_cache[num_id] = base
                    return base
        levels = dict(self._abstracts.get(abstract_id, {}))
        levels.update(self._overrides.get(num_id, {}))
        starts = self._start_overrides.get(num_id, {})
        for ilvl, value in starts.items():
            if ilvl in levels:
                levels[ilvl] = replace(levels[ilvl], start=value)
        result = levels or None
        self._levels_cache[num_id] = result
        return result

    def level_def(self, num_id: str, ilvl: int) -> _LevelDef | None:
        levels = self._levels_for(num_id)
        if levels is None:
            return None
        return levels.get(ilvl)

    def next_label(self, num_id: str, ilvl: int) -> str:
        """推进计数器并返回该段自动编号文本；项目符号 / 无编号返回空串"""
        levels = self._levels_for(num_id)
        if levels is None:
            return ""
        level = levels.get(ilvl)
        if level is None or level.num_fmt in ("bullet", "none") or not level.lvl_text:
            return ""
        counters = self._counters.setdefault(num_id, {})
        if ilvl in counters:
            counters[ilvl] += 1
        else:
            counters[ilvl] = level.start
        for deeper in [k for k in counters if k > ilvl]:
            del counters[deeper]
        return _render_label(level, levels, counters).strip()


@dataclass
class _NumberingState:
    num_id: str | None = None
    ilvl: int = 0
    label: str = ""
    mammoth_list: bool = False  # mammoth 是否会把它识别为列表段落（输出 ol/ul）


def _mammoth_sees_level(numbering: _Numbering, num_id: str, ilvl: int) -> bool:
    return numbering.level_def(num_id, ilvl) is not None


def _resolve_numbering(
    styles: _Styles,
    numbering: _Numbering,
    style_id: str | None,
    direct_numpr: tuple[str, int] | None,
) -> _NumberingState:
    """确定段落的自动编号（与 mammoth 的判定顺序对齐，并补充样式链 numPr 支持）"""
    num_id: str | None = None
    ilvl = 0
    mammoth_visible = False
    if direct_numpr is not None:
        num_id, ilvl = direct_numpr
        if num_id == "0":
            return _NumberingState()
        mammoth_visible = _mammoth_sees_level(numbering, num_id, ilvl)
    else:
        style_numpr = styles.paragraph_numpr(style_id)
        if style_numpr is not None and style_numpr[0] != "0":
            num_id, ilvl = style_numpr
            # mammoth 不读取段落样式里的 numPr，只有 numbering lvl 通过 pStyle 关联时才算列表
            mammoth_visible = style_id is not None and style_id in numbering.pstyle_ids()
        elif style_id is not None:
            linked = numbering.find_by_pstyle(style_id)
            if linked is not None:
                num_id, ilvl = linked
                mammoth_visible = True
    if num_id is None:
        return _NumberingState()
    label = numbering.next_label(num_id, ilvl)
    return _NumberingState(num_id=num_id, ilvl=ilvl, label=label, mammoth_list=mammoth_visible)


# ==================== 正文段落遍历与文本 / 属性提取 ====================


def _normalize_key(text: str) -> str:
    return _SPACE_RE.sub("", unicodedata.normalize("NFKC", text or ""))


def _iter_paragraphs(root):
    """按文档顺序产出 w:p（跳过属性节点 / 删除内容 / mc:Choice；与 mammoth 读取顺序一致）"""

    def walk(node):
        for child in node:
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag in _SKIP_SUBTREE_TAGS:
                continue
            if tag == _MC_ALTERNATE:
                fallback = child.find(_MC_FALLBACK)
                if fallback is not None:
                    yield from walk(fallback)
                continue
            if tag == _MC_CHOICE:
                continue
            if tag == _W_TR:
                trpr = child.find(_W_TRPR)
                if trpr is not None and trpr.find(_W_DEL) is not None:
                    continue  # 删除的表格行 mammoth 会忽略
            if tag == _W_P:
                yield child
                # 继续进入段落内部以发现文本框里的嵌套段落（文档顺序与 mammoth 输出一致）
            yield from walk(child)

    yield from walk(root)


def _collect_text(element) -> str:
    """收集元素内的可见文本（跳过属性 / 删除 / 嵌套段落，保留 tab 与段内换行）"""
    parts: list[str] = []

    def walk(node, is_root: bool):
        for child in node:
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag in _SKIP_TEXT_TAGS:
                continue
            if tag == _MC_ALTERNATE:
                fallback = child.find(_MC_FALLBACK)
                if fallback is not None:
                    walk(fallback, False)
                continue
            if tag == _MC_CHOICE:
                continue
            if not is_root and tag == _W_P:
                continue  # 嵌套段落（文本框等）不属于当前段落文本
            if tag == _W_T:
                if child.text:
                    parts.append(child.text)
            elif tag == _W_TAB:
                parts.append("\t")
            elif tag == _W_BR:
                if (child.get(_w("type")) or "textWrapping") == "textWrapping":
                    parts.append("\n")
            elif tag == _W_NO_BREAK_HYPHEN:
                parts.append("\u2011")
            elif tag == _W_SOFT_HYPHEN:
                parts.append("\u00ad")
            else:
                walk(child, False)

    walk(element, True)
    return "".join(parts)


def _iter_runs(paragraph):
    """产出段落内的所有 w:r（跳过嵌套文本框段落）"""

    def walk(node):
        for child in node:
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag in _SKIP_SUBTREE_TAGS:
                continue
            if tag == _MC_ALTERNATE:
                fallback = child.find(_MC_FALLBACK)
                if fallback is not None:
                    yield from walk(fallback)
                continue
            if tag == _MC_CHOICE:
                continue
            if tag == _W_P:
                continue  # 嵌套段落不进入
            if tag == _W_R:
                yield child
                continue
            yield from walk(child)

    yield from walk(paragraph)


def _is_mono_font(font: str) -> bool:
    return bool(_MONO_FONT_RE.search(font or ""))


def _is_code_style(styles: _Styles, style_id: str | None) -> bool:
    for style in styles.chain(style_id):
        for candidate in (style.name, style.style_id):
            if candidate and _CODE_STYLE_RE.search(candidate):
                return True
    return False


@dataclass
class _ParaInfo:
    text: str
    key: str
    is_blank: bool
    has_image: bool
    style_id: str | None
    heading_level: int | None
    numbered: _NumberingState
    is_code: bool
    all_bold: bool
    max_size: int | None
    size_samples: tuple[int, ...]


def _analyze_paragraph(el, styles: _Styles, numbering: _Numbering) -> _ParaInfo:
    ppr = el.find(_W_PPR)
    style_id = _child_val(ppr, "pStyle")
    direct_numpr: tuple[str, int] | None = None
    numpr_el = _child(ppr, "numPr")
    if numpr_el is not None:
        num_id = _child_val(numpr_el, "numId")
        if num_id is not None:
            direct_numpr = (num_id, _int_or_none(_child_val(numpr_el, "ilvl")) or 0)
    direct_outline = _int_or_none(_child_val(ppr, "outlineLvl"))
    shading = _shading_fill(_child(ppr, "shd")) or styles.paragraph_shading(style_id)
    text = _collect_text(el)
    key = _normalize_key(text)
    has_image = (
        el.find(f".//{_w('drawing')}") is not None
        or el.find(f".//{_w('pict')}") is not None
        or el.find(f".//{_w('object')}") is not None
    )
    is_blank = not key and not has_image
    numbered = _resolve_numbering(styles, numbering, style_id, direct_numpr)
    heading_level = styles.heading_level(style_id)
    if heading_level is None and direct_outline is not None and 0 <= direct_outline <= 5:
        heading_level = direct_outline + 1

    base_props = _merge_props(
        styles.base_run_props(style_id), _read_rpr(_child(ppr, "rPr"))
    )
    visible: list[_RunProps] = []
    for run in _iter_runs(el):
        if not _normalize_key(_collect_text(run)):
            continue
        rpr = run.find(_W_RPR)
        char_style = _child_val(rpr, "rStyle")
        props = base_props
        for style in reversed(styles.chain(char_style)):
            props = _merge_props(props, style.rpr)
        props = _merge_props(props, _read_rpr(rpr))
        visible.append(props)

    all_bold = bool(visible) and all(p.bold is True for p in visible)
    sizes = [p.size for p in visible if p.size]
    fonts = [p.font for p in visible if p.font]
    all_mono = (
        bool(visible)
        and len(fonts) == len(visible)
        and all(_is_mono_font(font) for font in fonts)
    )
    trimmed = text.strip()
    is_code = (
        not is_blank
        and heading_level is None
        and (
            _is_code_style(styles, style_id)
            or all_mono
            or (bool(shading) and bool(_CODE_LINE_RE.match(trimmed)))
        )
    )
    return _ParaInfo(
        text=text,
        key=key,
        is_blank=is_blank,
        has_image=has_image,
        style_id=style_id,
        heading_level=heading_level,
        numbered=numbered,
        is_code=is_code,
        all_bold=all_bold,
        max_size=max(sizes) if sizes else None,
        size_samples=tuple(sizes),
    )


def _body_font_size(infos: list[_ParaInfo]) -> int:
    """正文基准字号（half-points）：普通非标题非代码段落 run 字号的众数，默认 21（10.5pt）"""
    counts: Counter[int] = Counter()
    for info in infos:
        if info.is_blank or info.is_code or info.heading_level is not None:
            continue
        counts.update(info.size_samples)
    if not counts:
        return 21
    return counts.most_common(1)[0][0]


# ==================== 段落分类与计划 ====================


def _starts_with_label(text: str, label: str) -> bool:
    compact_text = _SPACE_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    compact_label = _SPACE_RE.sub("", unicodedata.normalize("NFKC", label or ""))
    return bool(compact_label) and compact_text.startswith(compact_label)


def _heading_tag_from_level(level: int) -> str:
    if level <= 0:
        return "h1"  # Word Title
    if level == 1:
        return "h2"
    if level == 2:
        return "h3"
    return "h4"


def _numbered_depth(label: str) -> int | None:
    """多级数字编号（1.1 / 1.1.1）的层级数；单级编号 / 非数字编号返回 None"""
    core = label.strip().strip("()（）.．、")
    if _MULTI_LEVEL_LABEL_RE.fullmatch(core):
        return core.count(".") + 1
    return None


def _heading_tag_from_number_depth(depth: int) -> str:
    if depth <= 1:
        return "h2"
    if depth == 2:
        return "h3"
    return "h4"


def _prefix_for(trimmed: str, label: str) -> str:
    if not label or _starts_with_label(trimmed, label):
        return ""
    return f"{label} "


def _build_plans(infos: list[_ParaInfo], body_size: int) -> list[ParagraphPlan]:
    plans: list[ParagraphPlan] = []
    n = len(infos)

    # 第一遍：连续代码段落（允许夹杂无图空白段）合并为一组
    code_group_for: dict[int, int] = {}
    code_text_for: dict[int, str] = {}
    group_id = 0
    i = 0
    while i < n:
        info = infos[i]
        if info.is_blank or not info.is_code:
            i += 1
            continue
        j = i
        members: list[int] = []
        lines: list[str] = []
        blanks_since_last = 0
        while j < n:
            cur = infos[j]
            if cur.has_image:
                break
            if cur.is_blank:
                blanks_since_last += 1
                j += 1
                continue
            if not cur.is_code:
                break
            if members:
                lines.extend([""] * blanks_since_last)
            blanks_since_last = 0
            members.append(j)
            lines.append(cur.text.rstrip("\r"))
            j += 1
        while lines and not lines[-1].strip():
            lines.pop()
        if members and any(line.strip() for line in lines):
            group_id += 1
            code_text = "\n".join(lines)
            for idx in members:
                code_group_for[idx] = group_id
                code_text_for[idx] = code_text
        i = max(j, i + 1)

    # 第二遍：按规则分类
    for idx, info in enumerate(infos):
        if info.is_blank:
            continue
        if idx in code_group_for:
            plans.append(
                ParagraphPlan(
                    action="code",
                    text_key=info.key,
                    code_group=code_group_for[idx],
                    code_text=code_text_for[idx],
                )
            )
            continue
        if not info.key:
            continue  # 仅图片无文字的段落保持 mammoth 默认输出

        trimmed = info.text.strip()
        numbered = info.numbered
        label = numbered.label.strip()
        big = info.max_size is not None and info.max_size >= body_size + 4
        short = len(trimmed) <= _HEADING_MAX_CHARS
        no_end_punct = not _SENTENCE_END_RE.search(trimmed)
        visual_candidate = info.all_bold and big and short and no_end_punct

        # 1. 标题样式（样式名 / basedOn / outlineLvl / 直接 outlineLvl）
        if info.heading_level is not None:
            plans.append(
                ParagraphPlan(
                    action="heading",
                    text_key=info.key,
                    tag=_heading_tag_from_level(info.heading_level),
                    prefix=_prefix_for(trimmed, label),
                )
            )
            continue

        # 2. 多级数字编号（1.1 / 1.1.1）：视觉标题信号 → 标题；否则带编号前缀的普通段落
        depth = _numbered_depth(label) if label else None
        if depth is not None:
            prefix = _prefix_for(trimmed, label)
            if (
                info.all_bold
                and big
                and len(trimmed) <= _NUMBERED_HEADING_MAX_CHARS
                and no_end_punct
            ):
                plans.append(
                    ParagraphPlan(
                        action="heading",
                        text_key=info.key,
                        tag=_heading_tag_from_number_depth(depth),
                        prefix=prefix,
                    )
                )
            else:
                plans.append(ParagraphPlan(action="plain", text_key=info.key, prefix=prefix))
            continue

        # 3. 无样式视觉标题（手动加粗 + 字号明显大于正文 + 短句无句末标点）
        if visual_candidate:
            if label:
                # 单级自动编号 + 视觉标题（如「1 概述」）：编号作为标题前缀保留
                plans.append(
                    ParagraphPlan(
                        action="heading",
                        text_key=info.key,
                        tag="h2",
                        prefix=_prefix_for(trimmed, label),
                    )
                )
            elif not numbered.mammoth_list:
                plans.append(ParagraphPlan(action="heading", text_key=info.key, tag="h2"))
            continue

        # 4. mammoth 看不到的自动编号（编号定义在样式 numPr 里）：补回前缀避免编号丢失；
        #    单级数字 / 符号列表保持 mammoth 默认的 ol / ul
        if label and not numbered.mammoth_list:
            plans.append(
                ParagraphPlan(
                    action="plain",
                    text_key=info.key,
                    prefix=_prefix_for(trimmed, label),
                )
            )

    return plans


# ==================== mammoth 文档树重建 ====================


def _mammoth_paragraph_text(paragraph) -> str:
    parts: list[str] = []

    def walk(children) -> None:
        for child in children:
            if isinstance(child, mdoc.Text):
                parts.append(child.value or "")
            elif isinstance(child, mdoc.Tab):
                parts.append("\t")
            elif isinstance(child, mdoc.Break):
                parts.append("\n")
            elif isinstance(child, mdoc.HasChildren):
                walk(child.children)

    walk(paragraph.children)
    return "".join(parts)


def _has_visible_mammoth_node(children) -> bool:
    """段落是否含可见内容（图片 / 换行 / 非空白文字）；空段落会被 mammoth 输出阶段丢弃"""
    for child in children:
        if isinstance(child, mdoc.Text):
            if child.value and child.value.strip():
                return True
        elif isinstance(child, mdoc.HasChildren):
            if _has_visible_mammoth_node(child.children):
                return True
        else:
            return True
    return False


_LOOKAHEAD = 16


class _PlanMatcher:
    """按原文顺序把 mammoth 段落与计划对齐（文本归一化匹配 + 有限前瞻防错位）"""

    def __init__(self, plans: list[ParagraphPlan]):
        self._plans = plans
        self._index = 0

    def match(self, paragraph) -> ParagraphPlan | None:
        key = _normalize_key(_mammoth_paragraph_text(paragraph))
        if not key:
            return None
        end = min(len(self._plans), self._index + _LOOKAHEAD)
        for i in range(self._index, end):
            if self._plans[i].text_key == key:
                self._index = i + 1
                return self._plans[i]
        return None


def _strip_bold(children):
    """标题标签自带字重样式：去掉标题段落内 run 的加粗标记，避免输出多余的 <strong>"""
    out = []
    for child in children:
        if isinstance(child, mdoc.Run):
            out.append(child.copy(is_bold=False) if child.is_bold else child)
        elif isinstance(child, mdoc.HasChildren):
            out.append(child.copy(children=_strip_bold(child.children)))
        else:
            out.append(child)
    return out


def _apply_plan(paragraph, plan: ParagraphPlan | None):
    if plan is None or plan.action not in ("heading", "plain"):
        return paragraph
    children = list(paragraph.children)
    if plan.prefix:
        children.insert(0, mdoc.run(children=[mdoc.text(plan.prefix)]))
    if plan.action == "heading" and plan.tag in HEADING_STYLE_NAMES:
        style_name = HEADING_STYLE_NAMES[plan.tag]
        children = _strip_bold(children)
    else:
        style_name = PLAIN_STYLE_NAME
    return mdoc.paragraph(
        children=children,
        style_id=None,
        style_name=style_name,
        numbering=None,
        alignment=paragraph.alignment,
        indent=paragraph.indent,
    )


def _transform_children(children, matcher: _PlanMatcher):
    out = []
    pending_code: tuple[int, str] | None = None

    def flush_code() -> None:
        nonlocal pending_code
        if pending_code is None:
            return
        _group, text = pending_code
        pending_code = None
        run = mdoc.run(children=[mdoc.text(text)])
        out.append(mdoc.paragraph(children=[run], style_name=CODE_STYLE_NAME))

    for child in children:
        if isinstance(child, mdoc.Paragraph):
            plan = matcher.match(child)
            if plan is not None and plan.action == "code":
                if pending_code is None or pending_code[0] != plan.code_group:
                    flush_code()
                    pending_code = (plan.code_group, plan.code_text or "")
                continue
            if pending_code is not None and not _has_visible_mammoth_node(child.children):
                # 代码组内的空白段落（稍后会被 mammoth 的输出阶段丢弃）：跳过，不打断代码块
                continue
            flush_code()
            out.append(_apply_plan(child, plan))
            continue
        flush_code()
        if isinstance(child, (mdoc.HasChildren, mdoc.TableCellUnmerged)):
            out.append(child.copy(children=_transform_children(child.children, matcher)))
        else:
            out.append(child)
    flush_code()
    return out


def transform_mammoth_document(document, analysis: DocxAnalysis):
    """mammoth transform_document 回调：按段落计划重建标题 / 编号段落 / 代码块"""
    matcher = _PlanMatcher(analysis.plans)
    return document.copy(children=_transform_children(document.children, matcher))


# ==================== 对外入口 ====================


def analyze_docx(data: bytes) -> DocxAnalysis:
    """解析 .docx 字节，生成段落结构计划（document.xml 损坏时抛出解析异常）"""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        document_root = _parse_xml(zf.read("word/document.xml"))
        styles_root = _read_xml_part(zf, "word/styles.xml")
        numbering_root = _read_xml_part(zf, "word/numbering.xml")
    styles = _Styles(styles_root)
    numbering = _Numbering(numbering_root, styles)
    infos = [
        _analyze_paragraph(el, styles, numbering) for el in _iter_paragraphs(document_root)
    ]
    body_size = _body_font_size(infos)
    return DocxAnalysis(plans=_build_plans(infos, body_size))
