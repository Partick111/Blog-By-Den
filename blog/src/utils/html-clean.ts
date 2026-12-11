/**
 * 富文本粘贴残留样式清理。
 *
 * 场景：从 Word / 网页复制内容（尤其是代码）粘贴进 TinyMCE 时，
 * 会带上大量内联视觉样式（mso-* 前缀、宋体等字体、color:blue 之类的颜色、
 * 段落背景）。这些深色文字在夜间主题的深色卡片上几乎不可读，
 * 且不属于文章排版体系（颜色应由主题统一控制）。
 *
 * 处理：剥离视觉样式（字体 / 字号 / 颜色 / 背景 / Word 专有 mso-*），
 * 保留排版意图（对齐、缩进、行高等）。正文中的代码需使用编辑器自带的
 * 代码块功能，渲染时由 shiki 双主题统一高亮。
 */

/** 需要剥离的 CSS 声明（前缀匹配，兼容 font-family: 与 font-family: 带空格写法） */
const STRIPPED_STYLE_RE = /^(mso-|font-family\s*:|font-size\s*:|color\s*:|background)/i

/** Word 粘贴附带的类名（MsoNormal 等、及 a0/a1 这类无法对应任何样式的序号类） */
const WORD_CLASS_RE = /^(Mso|a\d+)/i

/** 就地清理某个 DOM 子树内的粘贴残留样式 */
export function stripWordPasteStylesIn(root: ParentNode): void {
  root.querySelectorAll('[style]').forEach(el => {
    const kept = (el.getAttribute('style') || '')
      .split(';')
      .map(s => s.trim())
      .filter(s => s && !STRIPPED_STYLE_RE.test(s))
    if (kept.length) el.setAttribute('style', kept.join('; '))
    else el.removeAttribute('style')
  })
  // 老式 <font color="..."> 标签同样清理
  root.querySelectorAll('font[color]').forEach(el => el.removeAttribute('color'))
  root.querySelectorAll('[class]').forEach(el => {
    if (WORD_CLASS_RE.test((el.getAttribute('class') || '').trim())) el.removeAttribute('class')
  })
}

/** 清理一段 HTML 字符串中的粘贴残留样式，返回处理后的 HTML */
export function stripWordPasteStyles(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  stripWordPasteStylesIn(doc.body)
  return doc.body.innerHTML
}
