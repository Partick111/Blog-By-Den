/**
 * 富文本粘贴残留样式清理（两档策略）。
 *
 * 背景：从 Word / 网页复制内容（尤其是代码）粘贴进 TinyMCE 时，
 * 会带上大量内联视觉样式（mso-* 前缀、宋体等字体、color:blue 之类的颜色、
 * 段落背景）。这些深色文字在夜间主题的深色卡片上几乎不可读。
 *
 * 两档策略（见 docs/需求文档-编辑器增强与草稿功能.md 2.4）：
 * - 激进（stripWordPasteStyles*）：粘贴入口使用，剥掉全部颜色 / 字号 / 字体 / 背景，
 *   粘贴是污染的主要来源；
 * - 温和（stripWordArtifacts*）：渲染端使用，只剥 Word 特征（mso-*、字体、
 *   CSS 命名颜色如 color:blue / windowtext），保留用户通过编辑器
 *   「字体颜色 / 字号」按钮主动设置的 hex / rgb 颜色与 px 字号。
 */

/** 两档都剥离：mso-* 专有样式与字体声明（Word 粘贴标志，非站内排版体系） */
const ALWAYS_STRIP_RE = /^(mso-|font-family\s*:)/i

/** 仅激进档剥离：字号 / 颜色 / 背景（粘贴入口全部剥） */
const AGGRESSIVE_STRIP_RE = /^(font-size\s*:|color\s*:|background)/i

/** 颜色 / 背景声明（温和档据此判断值是否为命名颜色） */
const COLOR_DECL_RE = /^(?:color|background(?:-color)?)\s*:\s*(.*)$/i

/** 规范颜色值（hex / rgb / hsl / 变量 / 透明 / 继承 / 图片）——温和档保留 */
const REGULAR_COLOR_VALUE_RE = /^(#|rgba?\(|hsla?\(|var\(|transparent\b|inherit\b|currentcolor\b|url\()/i

/** Word 粘贴附带的类名（MsoNormal 等、及 a0/a1 这类无法对应任何样式的序号类） */
const WORD_CLASS_RE = /^(Mso|a\d+)/i

/** 拆解 style 属性并按档位过滤声明；返回保留下来的声明串 */
function filterStyle(style: string, aggressive: boolean): string {
  return style
    .split(';')
    .map(s => s.trim())
    .filter(s => {
      if (!s) return false
      if (ALWAYS_STRIP_RE.test(s)) return false
      if (aggressive) return !AGGRESSIVE_STRIP_RE.test(s)
      // 温和档：仅剥离「命名颜色」（Word 的 color:blue / background:yellow / windowtext 等）
      const colorDecl = s.match(COLOR_DECL_RE)
      if (colorDecl && !REGULAR_COLOR_VALUE_RE.test(colorDecl[1].trim())) return false
      return true
    })
    .join('; ')
}

/** 清理某个 DOM 子树内的粘贴残留样式（aggressive=true 为粘贴入口档） */
function cleanPasteStylesIn(root: ParentNode, aggressive: boolean): void {
  root.querySelectorAll('[style]').forEach(el => {
    const kept = filterStyle(el.getAttribute('style') || '', aggressive)
    if (kept) el.setAttribute('style', kept)
    else el.removeAttribute('style')
  })
  // 老式 <font color="..."> 标签同样清理
  root.querySelectorAll('font[color]').forEach(el => el.removeAttribute('color'))
  root.querySelectorAll('[class]').forEach(el => {
    if (WORD_CLASS_RE.test((el.getAttribute('class') || '').trim())) el.removeAttribute('class')
  })
}

/** 激进清理（粘贴入口）：剥掉全部内联视觉样式（字体 / 字号 / 颜色 / 背景 / mso-*） */
export function stripWordPasteStylesIn(root: ParentNode): void {
  cleanPasteStylesIn(root, true)
}

/** 激进清理一段 HTML 字符串（粘贴入口用） */
export function stripWordPasteStyles(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  stripWordPasteStylesIn(doc.body)
  return doc.body.innerHTML
}

/** 温和清理（渲染端）：只剥 Word 特征（mso-* / 字体 / 命名颜色），保留主动设置的颜色与字号 */
export function stripWordArtifactsIn(root: ParentNode): void {
  cleanPasteStylesIn(root, false)
}
