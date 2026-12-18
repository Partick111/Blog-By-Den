"""
Word `.docx` 公式提取：把 OMML（Office Math Markup Language）转成 LaTeX。

Word 原生公式（插入 → 公式）在 `word/document.xml` 中以 `m:oMathPara`（独立公式）
或 `m:oMath`（行内公式）保存，属于 OMML 命名空间；mammoth 不识别 `m:` 命名空间，
默认会把公式整体忽略。本模块在交给 mammoth / docx_structure 之前预处理
`document.xml`：
- `m:oMathPara` → 段落内文本 `$$...$$`；
- 行内 `m:oMath` → 文本 `$...$`；
并替换为普通 `w:r` / `w:t`，后续 mammoth 转换、结构分析与前端 KaTeX 渲染都按普通
文本处理（站内阅读页已支持 `$...$` / `$$...$$` 公式渲染）。

转换覆盖常用 OMML 结构：分式、上下标、根式、括号、求和/积分、函数、极限、重音、
上划线/下划线、矩阵、方程组、盒子/幻影、分组符号等，以及常见希腊字母与数学符号。
无法识别或解析失败的结构会保守跳过并返回 warning，不阻塞文档导入。

注意：MathType / 旧版公式编辑器 3.0 等以 OLE / EMF / WMF 图片保存的公式不是 OMML，
由 docx_import 按「公式图片」转换导入（见 `_DocxImageWriter`），不能还原为 LaTeX。
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def _m(tag: str) -> str:
    return f"{{{M_NS}}}{tag}"


_W_R = _w("r")
_W_T = _w("t")
_M_OMATH = _m("oMath")
_M_OMATHPARA = _m("oMathPara")
_M_T = _m("t")
_M_R = _m("r")
_M_E = _m("e")
_M_PR = _m("rPr")
_M_NOR = _m("nor")
_M_STY = _m("sty")
_M_CHOICE = f"{{{MC_NS}}}Choice"
_M_FALLBACK = f"{{{MC_NS}}}Fallback"
_MC_ALTERNATE = f"{{{MC_NS}}}AlternateContent"

_SKIP_CHARS = "\u200b\u200c\u200d\ufeff\u2061\u2062\u2063\u2064"
_CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
_FUNC_NAMES = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "arcsin",
        "arccos",
        "arctan",
        "sinh",
        "cosh",
        "tanh",
        "coth",
        "log",
        "ln",
        "lg",
        "exp",
        "lim",
        "liminf",
        "limsup",
        "max",
        "min",
        "sup",
        "inf",
        "det",
        "dim",
        "gcd",
        "hom",
        "ker",
        "deg",
        "arg",
        "Pr",
        "mod",
        "sgn",
    }
)

# 常见 Unicode 数学符号 → LaTeX 命令（值末尾的字母命令在拼接时会自动补空格）
_UNICODE_LATEX: dict[str, str] = {
    # 希腊字母（小写）
    "α": r"\alpha",
    "β": r"\beta",
    "γ": r"\gamma",
    "δ": r"\delta",
    "ε": r"\varepsilon",
    "ϵ": r"\epsilon",
    "ζ": r"\zeta",
    "η": r"\eta",
    "θ": r"\theta",
    "ϑ": r"\vartheta",
    "ι": r"\iota",
    "κ": r"\kappa",
    "λ": r"\lambda",
    "μ": r"\mu",
    "ν": r"\nu",
    "ξ": r"\xi",
    "ο": "o",
    "π": r"\pi",
    "ϖ": r"\varpi",
    "ρ": r"\rho",
    "ϱ": r"\varrho",
    "σ": r"\sigma",
    "ς": r"\varsigma",
    "τ": r"\tau",
    "υ": r"\upsilon",
    "φ": r"\varphi",
    "ϕ": r"\phi",
    "χ": r"\chi",
    "ψ": r"\psi",
    "ω": r"\omega",
    # 希腊字母（大写）
    "Α": "A",
    "Β": "B",
    "Γ": r"\Gamma",
    "Δ": r"\Delta",
    "Ε": "E",
    "Ζ": "Z",
    "Η": "H",
    "Θ": r"\Theta",
    "Ι": "I",
    "Κ": "K",
    "Λ": r"\Lambda",
    "Μ": "M",
    "Ν": "N",
    "Ξ": r"\Xi",
    "Ο": "O",
    "Π": r"\Pi",
    "Ρ": "P",
    "Σ": r"\Sigma",
    "Τ": "T",
    "Υ": r"\Upsilon",
    "Φ": r"\Phi",
    "Χ": "X",
    "Ψ": r"\Psi",
    "Ω": r"\Omega",
    # 运算符 / 关系符 / 箭头 / 集合
    "∂": r"\partial",
    "∇": r"\nabla",
    "∞": r"\infty",
    "±": r"\pm",
    "∓": r"\mp",
    "×": r"\times",
    "÷": r"\div",
    "·": r"\cdot",
    "⋅": r"\cdot",
    "∗": r"\ast",
    "⋆": r"\star",
    "∘": r"\circ",
    "−": "-",
    "–": "-",
    "—": "-",
    "≤": r"\le",
    "≥": r"\ge",
    "≠": r"\ne",
    "≈": r"\approx",
    "≡": r"\equiv",
    "∼": r"\sim",
    "≃": r"\simeq",
    "≅": r"\cong",
    "∝": r"\propto",
    "≪": r"\ll",
    "≫": r"\gg",
    "∈": r"\in",
    "∉": r"\notin",
    "∋": r"\ni",
    "⊂": r"\subset",
    "⊃": r"\supset",
    "⊆": r"\subseteq",
    "⊇": r"\supseteq",
    "∪": r"\cup",
    "∩": r"\cap",
    "∅": r"\varnothing",
    "∀": r"\forall",
    "∃": r"\exists",
    "∄": r"\nexists",
    "¬": r"\neg",
    "∧": r"\land",
    "∨": r"\lor",
    "→": r"\to",
    "←": r"\leftarrow",
    "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow",
    "⇐": r"\Leftarrow",
    "⇔": r"\Leftrightarrow",
    "↦": r"\mapsto",
    "…": r"\ldots",
    "⋯": r"\cdots",
    "⋮": r"\vdots",
    "⋱": r"\ddots",
    "∑": r"\sum",
    "∏": r"\prod",
    "∫": r"\int",
    "∮": r"\oint",
    "√": r"\surd",
    "∠": r"\angle",
    "⊥": r"\perp",
    "∥": r"\parallel",
    "△": r"\triangle",
    "□": r"\square",
    "°": r"^\circ",
    "′": r"'",
    "″": r"''",
    "ℏ": r"\hbar",
    "ℓ": r"\ell",
    "ℜ": r"\Re",
    "ℑ": r"\Im",
    "ℵ": r"\aleph",
    "ℝ": r"\mathbb{R}",
    "ℕ": r"\mathbb{N}",
    "ℤ": r"\mathbb{Z}",
    "ℚ": r"\mathbb{Q}",
    "ℂ": r"\mathbb{C}",
    "⟨": r"\langle",
    "⟩": r"\rangle",
    "〈": r"\langle",
    "〉": r"\rangle",
    "‖": r"\|",
}

_NARY_LATEX: dict[str, str] = {
    "∫": r"\int",
    "∬": r"\iint",
    "∭": r"\iiint",
    "∮": r"\oint",
    "∑": r"\sum",
    "∏": r"\prod",
    "∐": r"\coprod",
    "⋃": r"\bigcup",
    "⋂": r"\bigcap",
    "⨁": r"\bigoplus",
    "⨂": r"\bigotimes",
    "⨀": r"\bigodot",
    "⋁": r"\bigvee",
    "⋀": r"\bigwedge",
    "⨄": r"\biguplus",
    "⨆": r"\bigsqcup",
}

_ACCENT_LATEX: dict[str, str] = {
    "\u0302": r"\hat",
    "^": r"\hat",
    "ˆ": r"\hat",
    "\u0303": r"\tilde",
    "~": r"\tilde",
    "˜": r"\tilde",
    "\u0304": r"\bar",
    "¯": r"\bar",
    "\u0305": r"\overline",
    "‾": r"\overline",
    "\u20d7": r"\vec",
    "→": r"\vec",
    "\u0307": r"\dot",
    "\u0308": r"\ddot",
    "\u030c": r"\check",
    "\u0306": r"\breve",
    "\u0301": r"\acute",
    "\u0300": r"\grave",
}

_DELIM_LATEX: dict[str, str] = {
    "{": r"\{",
    "}": r"\}",
    "⟨": r"\langle",
    "⟩": r"\rangle",
    "〈": r"\langle",
    "〉": r"\rangle",
    "⌈": r"\lceil",
    "⌉": r"\rceil",
    "⌊": r"\lfloor",
    "⌋": r"\rfloor",
    "‖": r"\|",
    "∣": r"|",
    " ": ".",
}


def _local_name(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _escape_math_text(text: str) -> str:
    """转义/映射一段数学 run 文本（保留普通 ASCII 运算符与字母）"""
    out: list[str] = []
    for ch in text:
        if ch in _SKIP_CHARS:
            continue
        if ch in "\r\n\t\u00a0":
            out.append(" ")
            continue
        mapped = _UNICODE_LATEX.get(ch)
        if mapped is not None:
            out.append(mapped)
            if mapped.startswith("\\") and mapped[-1].isalpha():
                out.append(" ")
            continue
        if ch == "\\":
            out.append(r"\backslash ")
        elif ch == "{":
            out.append(r"\{")
        elif ch == "}":
            out.append(r"\}")
        elif ch == "^":
            out.append(r"\^{}")
        elif ch == "_":
            out.append(r"\_")
        elif ch == "~":
            out.append(r"\sim ")
        elif ch == "$":
            out.append(r"\$")
        elif ch == "%":
            out.append(r"\%")
        elif ch == "#":
            out.append(r"\#")
        elif ch == "&":
            out.append(r"\&")
        else:
            out.append(ch)
    return "".join(out)


def _escape_text(text: str) -> str:
    """转义 \\text{} / \\operatorname{} 内的普通文本"""
    out: list[str] = []
    for ch in text:
        if ch in _SKIP_CHARS:
            continue
        if ch in "\r\n\t":
            out.append(" ")
        elif ch == "\\":
            out.append(r"\textbackslash{}")
        elif ch == "{":
            out.append(r"\{")
        elif ch == "}":
            out.append(r"\}")
        elif ch == "$":
            out.append(r"\$")
        elif ch == "&":
            out.append(r"\&")
        elif ch == "#":
            out.append(r"\#")
        elif ch == "%":
            out.append(r"\%")
        elif ch == "_":
            out.append(r"\_")
        elif ch == "^":
            out.append(r"\textasciicircum{}")
        elif ch == "~":
            out.append(r"\textasciitilde{}")
        elif ch == "\u00a0":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _math_text(raw: str, *, text_mode: bool = False, style: str | None = None) -> str:
    if not raw.strip():
        return ""
    if text_mode or _CJK_RE.search(raw):
        return r"\text{" + _escape_text(raw) + "}"
    if style == "b":
        return r"\mathbf{" + _escape_math_text(raw) + "}"
    if style == "bi":
        return r"\boldsymbol{" + _escape_math_text(raw) + "}"
    if style == "p":
        if " " in raw.strip():
            return r"\text{" + _escape_text(raw) + "}"
        return r"\mathrm{" + _escape_math_text(raw) + "}"
    return _escape_math_text(raw)


def _convert_run(el) -> str:
    raw = "".join((node.text or "") for node in el.iter(_M_T))
    if not raw.strip():
        return ""
    rpr = el.find(_M_PR)
    nor = False
    style: str | None = None
    if rpr is not None:
        nor = rpr.find(_M_NOR) is not None
        sty_el = rpr.find(_M_STY)
        if sty_el is not None:
            style = sty_el.get(_m("val")) or sty_el.get(_w("val"))
    return _math_text(raw, text_mode=nor, style=style)


def _arg(el) -> str:
    if el is None:
        return ""
    return _convert(el).strip()


def _prop_val(el, pr_name: str, child_name: str, default: str | None = None) -> str | None:
    pr = el.find(_m(pr_name))
    if pr is None:
        return default
    child = pr.find(_m(child_name))
    if child is None:
        return default
    val = child.get(_m("val"))
    if val is None:
        val = child.get(_w("val"))
    if val is None:
        return default
    return val


def _prop_flag(el, pr_name: str, child_name: str) -> bool:
    pr = el.find(_m(pr_name))
    if pr is None:
        return False
    child = pr.find(_m(child_name))
    if child is None:
        return False
    val = child.get(_m("val"))
    if val is None:
        val = child.get(_w("val"))
    if val is None:
        return True
    return val.strip().lower() not in ("0", "false", "off", "no")


def _braces_balanced(text: str) -> bool:
    depth = 0
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _base(text: str) -> str:
    """上下标底数：单字符 / 命令 / 已带括号或花括号的直接使用，其余补花括号"""
    s = text.strip()
    if not s:
        return "{}"
    if len(s) == 1:
        return s
    if re.fullmatch(r"\\[A-Za-z]+", s):
        return s
    if s.startswith("{") and s.endswith("}") and _braces_balanced(s):
        return s
    if (
        (s.startswith("(") and s.endswith(")"))
        or (s.startswith("[") and s.endswith("]"))
    ) and _braces_balanced(s):
        return s
    return "{" + s + "}"


def _delim_latex(ch: str | None) -> str:
    if ch is None or ch == "":
        return "."
    if ch in _DELIM_LATEX:
        return _DELIM_LATEX[ch]
    mapped = _UNICODE_LATEX.get(ch)
    if mapped:
        return mapped
    return ch


def _convert_children(el) -> str:
    parts: list[str] = []
    for child in el:
        if not isinstance(child.tag, str):
            continue
        local = _local_name(child.tag)
        if local.endswith("Pr"):
            continue
        parts.append(_convert(child))
    return "".join(parts)


def _convert_fraction(el) -> str:
    num = _arg(el.find(_m("num")))
    den = _arg(el.find(_m("den")))
    if not num and not den:
        return ""
    ftype = _prop_val(el, "fPr", "type", "bar") or "bar"
    if ftype == "lin":
        return f"{_base(num)}/{_base(den)}"
    if ftype == "noBar":
        return rf"\binom{{{num}}}{{{den}}}"
    return rf"\frac{{{num}}}{{{den}}}"


def _convert_sup(el) -> str:
    base = _arg(el.find(_m("e")))
    sup = _arg(el.find(_m("sup")))
    if not base:
        return ""
    if not sup:
        return base
    return f"{_base(base)}^{{{sup}}}"


def _convert_sub(el) -> str:
    base = _arg(el.find(_m("e")))
    sub = _arg(el.find(_m("sub")))
    if not base:
        return ""
    if not sub:
        return base
    return f"{_base(base)}_{{{sub}}}"


def _convert_subsup(el) -> str:
    base = _arg(el.find(_m("e")))
    sub = _arg(el.find(_m("sub")))
    sup = _arg(el.find(_m("sup")))
    if not base:
        return ""
    out = _base(base)
    if sub:
        out += f"_{{{sub}}}"
    if sup:
        out += f"^{{{sup}}}"
    return out


def _convert_presup(el) -> str:
    base = _arg(el.find(_m("e")))
    sub = _arg(el.find(_m("sub")))
    sup = _arg(el.find(_m("sup")))
    out = ""
    if sub:
        out += f"_{{{sub}}}"
    if sup:
        out += f"^{{{sup}}}"
    if out:
        out = "{}" + out
    if base:
        out += _base(base)
    return out


def _convert_radical(el) -> str:
    body = _arg(el.find(_m("e")))
    if not body:
        return ""
    deg = _arg(el.find(_m("deg")))
    if _prop_flag(el, "radPr", "degHide") or not deg:
        return rf"\sqrt{{{body}}}"
    return rf"\sqrt[{deg}]{{{body}}}"


def _convert_delimiter(el) -> str:
    beg = _prop_val(el, "dPr", "begChr", "(")
    end = _prop_val(el, "dPr", "endChr", ")")
    sep = _prop_val(el, "dPr", "sepChr", "|")
    parts = [_arg(child) for child in el.findall(_M_E)]
    parts = [part for part in parts if part]
    if not parts:
        return ""
    sep_latex = _delim_latex(sep)
    if sep_latex == "{":
        sep_latex = r"\{"
    inner = f" {sep_latex} ".join(parts)
    return rf"\left{_delim_latex(beg)} {inner} \right{_delim_latex(end)}"


def _convert_nary(el) -> str:
    ch = _prop_val(el, "naryPr", "chr", "∫") or "∫"
    op = _NARY_LATEX.get(ch)
    if op is None:
        op = r"\mathop{" + _escape_math_text(ch) + "}"
    lim_loc = _prop_val(el, "naryPr", "limLoc", None)
    if lim_loc == "undOvr":
        op += r"\limits"
    elif lim_loc == "subSup":
        op += r"\nolimits"
    sub = "" if _prop_flag(el, "naryPr", "subHide") else _arg(el.find(_m("sub")))
    sup = "" if _prop_flag(el, "naryPr", "supHide") else _arg(el.find(_m("sup")))
    body = _arg(el.find(_m("e")))
    out = op
    if sub:
        out += f"_{{{sub}}}"
    if sup:
        out += f"^{{{sup}}}"
    if body:
        out += " " + body
    return out


def _plain_math_text(el) -> str:
    if el is None:
        return ""
    return "".join((node.text or "") for node in el.iter(_M_T)).strip()


def _convert_lim_low(el) -> str:
    base_el = el.find(_m("e"))
    lim = _arg(el.find(_m("lim")))
    raw = _plain_math_text(base_el)
    if raw in _FUNC_NAMES:
        base = "\\" + raw
        return f"{base}_{{{lim}}}" if lim else base
    base = _arg(base_el)
    if not base:
        return ""
    if not lim:
        return base
    if re.fullmatch(r"\\[A-Za-z]+", base):
        return f"{base}_{{{lim}}}"
    return rf"\underset{{{lim}}}{{{base}}}"


def _convert_lim_upp(el) -> str:
    base = _arg(el.find(_m("e")))
    lim = _arg(el.find(_m("lim")))
    if not base:
        return ""
    if not lim:
        return base
    return rf"\overset{{{lim}}}{{{base}}}"


def _func_name(el) -> str:
    if el is None:
        return ""
    raw = _plain_math_text(el)
    if raw in _FUNC_NAMES:
        return "\\" + raw
    conv = _arg(el)
    if not conv:
        return ""
    has_limit = (
        el.find(f".//{_m('limLow')}") is not None
        or el.find(f".//{_m('limUpp')}") is not None
    )
    if raw and not has_limit and conv == raw:
        return r"\operatorname{" + _escape_text(raw) + "}"
    return conv


def _convert_func(el) -> str:
    name = _func_name(el.find(_m("fName")))
    arg = _arg(el.find(_m("e")))
    if not name:
        return arg
    if not arg:
        return name
    return name + " " + arg


def _convert_accent(el) -> str:
    body = _arg(el.find(_M_E))
    if not body:
        return ""
    ch = _prop_val(el, "accPr", "chr", "\u0302") or "\u0302"
    cmd = _ACCENT_LATEX.get(ch)
    if cmd:
        return f"{cmd}{{{body}}}"
    return rf"\overset{{{_escape_math_text(ch)}}}{{{body}}}"


def _convert_bar(el) -> str:
    body = _arg(el.find(_M_E))
    if not body:
        return ""
    pos = _prop_val(el, "barPr", "pos", "top") or "top"
    if pos.strip().lower() in ("bot", "bottom"):
        return rf"\underline{{{body}}}"
    return rf"\overline{{{body}}}"


def _convert_group_chr(el) -> str:
    body = _arg(el.find(_M_E))
    if not body:
        return ""
    ch = _prop_val(el, "groupChrPr", "chr", "⏟") or "⏟"
    pos = (_prop_val(el, "groupChrPr", "pos", "bot") or "bot").strip().lower()
    if ch in ("⏞", "\u23de") or pos == "top":
        if ch in ("⏞", "\u23de", "⏟", "\u23df", ""):
            return rf"\overbrace{{{body}}}"
        return rf"\overset{{{_escape_math_text(ch)}}}{{{body}}}"
    if ch in ("⏟", "\u23df"):
        return rf"\underbrace{{{body}}}"
    return rf"\underset{{{_escape_math_text(ch)}}}{{{body}}}"


def _convert_box(el) -> str:
    body = _arg(el.find(_M_E))
    if not body:
        return ""
    return rf"\boxed{{{body}}}"


def _convert_phantom(el) -> str:
    body = _arg(el.find(_M_E))
    if not body:
        return ""
    if _prop_flag(el, "phantPr", "zeroWid"):
        return rf"\hphantom{{{body}}}"
    zero_asc = _prop_flag(el, "phantPr", "zeroAsc")
    zero_desc = _prop_flag(el, "phantPr", "zeroDesc")
    if zero_asc and zero_desc:
        return rf"\vphantom{{{body}}}"
    return rf"\phantom{{{body}}}"


def _convert_eq_array(el) -> str:
    rows = [_arg(child) for child in el.findall(_M_E)]
    rows = [row for row in rows if row]
    if not rows:
        return ""
    return r"\begin{aligned} " + r" \\ ".join(rows) + r" \end{aligned}"


def _convert_matrix(el) -> str:
    rows: list[str] = []
    for mr in el.findall(_m("mr")):
        cells = [_arg(child) for child in mr.findall(_M_E)]
        if cells:
            rows.append(" & ".join(cells))
    if not rows:
        return ""
    return r"\begin{matrix} " + r" \\ ".join(rows) + r" \end{matrix}"


_HANDLERS = {
    "r": _convert_run,
    "f": _convert_fraction,
    "sSup": _convert_sup,
    "sSub": _convert_sub,
    "sSubSup": _convert_subsup,
    "sPre": _convert_presup,
    "rad": _convert_radical,
    "d": _convert_delimiter,
    "nary": _convert_nary,
    "func": _convert_func,
    "limLow": _convert_lim_low,
    "limUpp": _convert_lim_upp,
    "acc": _convert_accent,
    "bar": _convert_bar,
    "groupChr": _convert_group_chr,
    "box": _convert_box,
    "borderBox": _convert_box,
    "phant": _convert_phantom,
    "eqArr": _convert_eq_array,
    "m": _convert_matrix,
    "oMath": lambda el: _convert_children(el),
}


def _convert(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    tag = el.tag
    if not tag.startswith("{" + M_NS + "}"):
        return ""
    local = _local_name(tag)
    if local.endswith("Pr"):
        return ""
    if local == "t":
        return _escape_math_text(el.text or "")
    handler = _HANDLERS.get(local)
    if handler is not None:
        return handler(el)
    return _convert_children(el)


def omml_to_latex(element) -> str:
    """把单个 m:oMath 元素转为 LaTeX 源码（不含外层 $ 定界符）；失败返回空串"""
    try:
        latex = _convert(element)
    except Exception:  # noqa: BLE001
        return ""
    latex = re.sub(r"\s+", " ", latex or "").strip()
    return latex


@dataclass
class _MathStats:
    count: int = 0
    failed: int = 0
    changed: bool = False


def _has_math_text(el) -> bool:
    for node in el.iter(_M_T):
        if node.text and node.text.strip():
            return True
    return False


def _convert_math_element(el, stats: _MathStats) -> str:
    try:
        latex = _convert(el)
    except Exception:  # noqa: BLE001
        stats.failed += 1
        return ""
    latex = re.sub(r"\s+", " ", latex or "").strip()
    if not latex:
        if _has_math_text(el):
            stats.failed += 1
        return ""
    stats.count += 1
    return latex


def _replace_with_run(el, text: str) -> None:
    parent = el.getparent()
    if parent is None:
        return
    if parent.tag == _W_R:
        node = etree.Element(_W_T)
        node.set(XML_SPACE, "preserve")
        node.text = text
        parent.replace(el, node)
        return
    run = etree.Element(_W_R)
    t = etree.SubElement(run, _W_T)
    t.set(XML_SPACE, "preserve")
    t.text = text
    parent.replace(el, run)


def _contains_math(el) -> bool:
    return el.find(f".//{_M_OMATH}") is not None or el.find(f".//{_M_OMATHPARA}") is not None


def _process_math_tree(root, stats: _MathStats) -> None:
    def process(parent) -> None:
        for child in list(parent):
            if not isinstance(child.tag, str):
                continue
            tag = child.tag
            if tag == _MC_ALTERNATE:
                choice = child.find(_M_CHOICE)
                if choice is not None and _contains_math(choice):
                    # Choice 分支里是 OMML 公式，Fallback 通常是图片：
                    # 优先保留可编辑的 LaTeX 文本，替换整个 AlternateContent
                    process(choice)
                    index = parent.index(child)
                    moved = list(choice)
                    parent.remove(child)
                    for offset, node in enumerate(moved):
                        parent.insert(index + offset, node)
                    if moved:
                        stats.changed = True
                continue
            if tag == _M_OMATHPARA:
                parts: list[str] = []
                for om in child.findall(_M_OMATH):
                    latex = _convert_math_element(om, stats)
                    if latex:
                        parts.append(latex)
                if parts:
                    _replace_with_run(child, "$$" + r" \\ ".join(parts) + "$$")
                else:
                    parent.remove(child)
                stats.changed = True
                continue
            if tag == _M_OMATH:
                latex = _convert_math_element(child, stats)
                if latex:
                    _replace_with_run(child, f"${latex}$")
                else:
                    parent.remove(child)
                stats.changed = True
                continue
            process(child)

    process(root)


def _replace_document_xml(data: bytes, xml_bytes: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zin:
        with zipfile.ZipFile(buf, "w") as zout:
            for info in zin.infolist():
                if info.filename == "word/document.xml":
                    payload = xml_bytes
                else:
                    payload = zin.read(info.filename)
                new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                new_info.compress_type = info.compress_type
                new_info.external_attr = info.external_attr
                new_info.internal_attr = info.internal_attr
                new_info.create_system = info.create_system
                zout.writestr(new_info, payload)
    return buf.getvalue()


@dataclass
class DocxMathResult:
    """预处理结果：data 为替换公式后的 docx 字节（无公式时原样返回）"""

    data: bytes
    formula_count: int = 0
    warnings: list[str] = field(default_factory=list)


def prepare_docx_math(data: bytes) -> DocxMathResult:
    """预处理 .docx 中的 OMML 公式，返回替换为 $...$ / $$...$$ 文本后的字节。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if "word/document.xml" not in zf.namelist():
                return DocxMathResult(data)
            raw = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError):
        return DocxMathResult(data)
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        root = etree.fromstring(raw, parser=parser)
    except (etree.XMLSyntaxError, ValueError, OSError):
        return DocxMathResult(data)
    if not _contains_math(root):
        return DocxMathResult(data)
    stats = _MathStats()
    _process_math_tree(root, stats)
    if not stats.changed:
        return DocxMathResult(data, stats.count, _math_warnings(stats))
    xml_bytes = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
    new_data = _replace_document_xml(data, xml_bytes)
    return DocxMathResult(new_data, stats.count, _math_warnings(stats))


def _math_warnings(stats: _MathStats) -> list[str]:
    if stats.failed:
        return [f"有 {stats.failed} 处 Word 公式无法解析，已跳过"]
    return []
