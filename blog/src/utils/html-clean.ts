/**
 * 富文本粘贴残留样式清理与 div 包裹拆平（编辑器 / 渲染端共用）。
 *
 * 背景：从 Word / 网页复制内容（尤其是代码）粘贴进 TinyMCE 时，
 * 会带上大量内联视觉样式（mso-* 前缀、宋体等字体、color:blue 之类的命名颜色）
 * 与多层 div 包裹。Word 的深色命名文字在夜间主题的深色卡片上几乎不可读，
 * 多层 div 又会污染编辑器结构（状态栏出现 div > div > ...，回车只在最深层套块）。
 *
 * 策略（见 docs/需求文档-编辑器增强与草稿功能.md 2.4）：
 * - 清理统一用温和档（stripWordArtifacts*）：只剥 Word 特征（mso-*、字体、
 *   CSS 命名颜色如 color:blue / windowtext），保留 hex / rgb 颜色、px 字号、
 *   背景、对齐等作者主动设置的样式；
 * - 编辑器入口再用 flattenDivWrappers* 拆平 div 包裹：把 div 上的展示样式
 *   下传给子块 / 转成的 <p>，既消除多层 div 嵌套又不丢样式。
 */

/** 统一剥离：mso-* 专有样式与字体声明（Word 粘贴标志，非站内排版体系） */
const ALWAYS_STRIP_RE = /^(mso-|font-family\s*:)/i

/** 颜色 / 背景声明（据此判断值是否为命名颜色） */
const COLOR_DECL_RE = /^(?:color|background(?:-color)?)\s*:\s*(.*)$/i

/** 规范颜色值（hex / rgb / hsl / 变量 / 透明 / 继承 / 图片）——予以保留 */
const REGULAR_COLOR_VALUE_RE =
  /^(#|rgba?\(|hsla?\(|var\(|transparent\b|inherit\b|currentcolor\b|url\()/i

/** Word 粘贴附带的类名（MsoNormal 等、及 a0/a1 这类无法对应任何样式的序号类） */
const WORD_CLASS_RE = /^(Mso|a\d+)/i

/** 拆解 style 属性并过滤声明；返回保留下来的声明串 */
function filterStyle(style: string): string {
  return style
    .split(';')
    .map(s => s.trim())
    .filter(s => {
      if (!s) return false
      if (ALWAYS_STRIP_RE.test(s)) return false
      // 仅剥离「命名颜色」（Word 的 color:blue / background:yellow / windowtext 等）
      const colorDecl = s.match(COLOR_DECL_RE)
      if (colorDecl && !REGULAR_COLOR_VALUE_RE.test(colorDecl[1].trim())) return false
      return true
    })
    .join('; ')
}

/** 清理某个 DOM 子树内的粘贴残留样式 */
function cleanPasteStylesIn(root: ParentNode): void {
  root.querySelectorAll('[style]').forEach(el => {
    const kept = filterStyle(el.getAttribute('style') || '')
    if (kept) el.setAttribute('style', kept)
    else el.removeAttribute('style')
  })
  // 老式 <font color="..."> 标签同样清理
  root.querySelectorAll('font[color]').forEach(el => el.removeAttribute('color'))
  root.querySelectorAll('[class]').forEach(el => {
    if (WORD_CLASS_RE.test((el.getAttribute('class') || '').trim())) el.removeAttribute('class')
  })
}

/** 温和清理：只剥 Word 特征（mso-* / 字体 / 命名颜色），保留主动设置的颜色与字号 */
export function stripWordArtifactsIn(root: ParentNode): void {
  cleanPasteStylesIn(root)
}

/* ==================== div 包裹拆平（保留展示样式） ==================== */

/** 块级标签：div 含这些后代时按容器逐块拆开，否则整块转为 <p> */
const BLOCK_TAGS = new Set([
  'ADDRESS',
  'ARTICLE',
  'ASIDE',
  'BLOCKQUOTE',
  'DD',
  'DETAILS',
  'DIALOG',
  'DIV',
  'DL',
  'DT',
  'FIELDSET',
  'FIGCAPTION',
  'FIGURE',
  'FOOTER',
  'FORM',
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'HEADER',
  'HGROUP',
  'HR',
  'LI',
  'MAIN',
  'NAV',
  'OL',
  'P',
  'PRE',
  'SECTION',
  'TABLE',
  'UL'
])
const BLOCK_SELECTOR = Array.from(BLOCK_TAGS, tag => tag.toLowerCase()).join(',')

/** 拆平 div 时可向子块传递的展示类样式（字体 / 颜色 / 对齐 / 背景等） */
const PROPAGATE_STYLE_PROPS = new Set([
  'background',
  'background-color',
  'color',
  'font-family',
  'font-size',
  'font-style',
  'font-variant',
  'font-weight',
  'letter-spacing',
  'line-height',
  'text-align',
  'text-decoration',
  'text-indent',
  'white-space'
])

type StyleDecl = [prop: string, value: string, priority: string]

/** 将 align 属性折算为 text-align 内联样式（<div align="center"> 等旧式写法） */
function absorbAlign(el: HTMLElement): void {
  const align = el.getAttribute('align')
  if (!align) return
  if (!el.style.getPropertyValue('text-align')) el.style.setProperty('text-align', align)
  el.removeAttribute('align')
}

/** 提取可向子块传递的样式声明 */
function extractPropagatedStyles(el: HTMLElement): StyleDecl[] {
  const out: StyleDecl[] = []
  for (let i = 0; i < el.style.length; i++) {
    const prop = el.style[i]
    if (!PROPAGATE_STYLE_PROPS.has(prop)) continue
    out.push([prop, el.style.getPropertyValue(prop), el.style.getPropertyPriority(prop)])
  }
  return out
}

/** 合并父级样式到子块：子块已有声明优先（就近覆盖外层） */
function mergeStyles(child: HTMLElement, styles: StyleDecl[]): void {
  for (const [prop, value, priority] of styles) {
    if (prop === 'background') {
      if (
        child.style.getPropertyValue('background') ||
        child.style.getPropertyValue('background-color')
      ) {
        continue
      }
    } else if (prop === 'background-color' && child.style.getPropertyValue('background')) {
      continue
    }
    if (child.style.getPropertyValue(prop)) continue
    child.style.setProperty(prop, value, priority)
  }
}

function isBlockElement(node: Node): node is HTMLElement {
  return node.nodeType === Node.ELEMENT_NODE && BLOCK_TAGS.has((node as HTMLElement).tagName)
}

function hasBlockDescendant(el: Element): boolean {
  return el.querySelector(BLOCK_SELECTOR) !== null
}

/** 叶子 div（内部只有文本 / 内联元素）整块转为 <p>，保留全部属性与样式 */
function convertLeafDivToParagraph(div: HTMLElement): void {
  absorbAlign(div)
  const p = document.createElement('p')
  for (const attr of Array.from(div.attributes)) p.setAttribute(attr.name, attr.value)
  while (div.firstChild) p.appendChild(div.firstChild)
  div.replaceWith(p)
}

/** 容器 div（内部含块级元素）拆开：块级子元素继承展示样式，散落的内联内容包成 <p> */
function unwrapContainerDiv(div: HTMLElement): void {
  absorbAlign(div)
  const parent = div.parentNode
  if (!parent) return
  const styles = extractPropagatedStyles(div)
  const fragment = document.createDocumentFragment()
  let run: Node[] = []
  const flushInlineRun = () => {
    if (!run.length) return
    const hasContent = run.some(
      node => node.nodeType === Node.ELEMENT_NODE || (node.textContent || '').trim() !== ''
    )
    if (hasContent) {
      const p = document.createElement('p')
      mergeStyles(p, styles)
      run.forEach(node => p.appendChild(node))
      fragment.appendChild(p)
    }
    run = []
  }
  for (const child of Array.from(div.childNodes)) {
    if (isBlockElement(child)) {
      flushInlineRun()
      // 子块自身的 align 先落成内联样式，避免被外层下传的 text-align 覆盖
      absorbAlign(child)
      mergeStyles(child, styles)
      fragment.appendChild(child)
    } else if (child.nodeType === Node.ELEMENT_NODE && hasBlockDescendant(child as Element)) {
      // 行内标签里混入块级（罕见）：原样移出，避免把块级塞进 <p>
      flushInlineRun()
      fragment.appendChild(child)
    } else {
      run.push(child)
    }
  }
  flushInlineRun()
  parent.replaceChild(fragment, div)
}

/** 拆平子树内所有 div 包裹（保留 div 上的展示样式，下传给子块 / <p>） */
export function flattenDivWrappersIn(root: ParentNode): void {
  root.querySelectorAll('div').forEach(div => {
    if (div.closest('pre, code')) return
    if (hasBlockDescendant(div)) unwrapContainerDiv(div)
    else convertLeafDivToParagraph(div)
  })
}

/* ==================== 段内 <br> 拆分为独立段落 ==================== */

/** 节点是否含可见内容（忽略空白与 <br>；图片等多媒体算内容） */
function hasVisibleContent(node: Node): boolean {
  if (node.nodeType === Node.TEXT_NODE) {
    return (node.nodeValue || '').replace(/\u00a0/g, ' ').trim() !== ''
  }
  if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE || node.nodeType === Node.DOCUMENT_NODE) {
    return Array.from(node.childNodes).some(hasVisibleContent)
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return false
  const el = node as HTMLElement
  if (el.tagName === 'BR') return false
  if (['IMG', 'VIDEO', 'AUDIO', 'IFRAME'].includes(el.tagName)) return true
  return Array.from(el.childNodes).some(hasVisibleContent)
}

/** 找到段落内第一个可拆分的 <br>（跳过代码块内的换行） */
function findSplittableBr(p: HTMLElement): HTMLBRElement | null {
  for (const br of Array.from(p.querySelectorAll('br'))) {
    const holder = br.closest('pre, code')
    if (holder && p.contains(holder)) continue
    return br
  }
  return null
}

/**
 * 把含 <br> 的单段拆成多个同属性 <p>：
 * Word / 网页常把多行文案塞进一个块级元素并用 <br> 换行，TinyMCE 会把它们当成
 * 同一个段落，光标放在某行设置标题时会整块变成标题。粘贴 / 载入时拆成独立段落，
 * 行内样式随 Range 拆分下沉保留；空行丢弃。
 */
function splitParagraphAtBr(p: HTMLElement): void {
  if (!findSplittableBr(p)) return
  const lines: DocumentFragment[] = []
  let guard = 0
  while (guard++ < 500) {
    const br = findSplittableBr(p)
    if (!br) break
    const range = document.createRange()
    range.setStart(p, 0)
    range.setEndBefore(br)
    lines.push(range.extractContents())
    br.remove()
  }
  const tail = document.createDocumentFragment()
  while (p.firstChild) tail.appendChild(p.firstChild)
  lines.push(tail)

  const meaningful = lines.filter(fragment => hasVisibleContent(fragment))
  if (meaningful.length <= 1) {
    if (meaningful[0]) p.appendChild(meaningful[0])
    return
  }

  const attrs = Array.from(p.attributes).filter(attr => attr.name.toLowerCase() !== 'id')
  const fragment = document.createDocumentFragment()
  for (const line of meaningful) {
    const next = document.createElement('p')
    for (const attr of attrs) next.setAttribute(attr.name, attr.value)
    next.appendChild(line)
    fragment.appendChild(next)
  }
  p.replaceWith(fragment)
}

/** 把子树内段内 <br> 换行拆成独立段落（保持代码块内 <br> 不变） */
export function splitBrParagraphsIn(root: ParentNode): void {
  root.querySelectorAll('p').forEach(p => {
    if (p.closest('pre, code')) return
    splitParagraphAtBr(p)
  })
}

/** 编辑器载入旧草稿前整理结构：拆平 div 包裹 + 将段内 <br> 多行拆成独立段落 */
export function normalizeEditorHtml(html: string): string {
  if (!/<div[\s/>]|<br[\s/>]/i.test(html)) return html
  const doc = new DOMParser().parseFromString(html, 'text/html')
  flattenDivWrappersIn(doc.body)
  splitBrParagraphsIn(doc.body)
  return doc.body.innerHTML
}

/** 编辑器粘贴入口：温和剥离 Word 特征 + 拆平 div 包裹 + 段内 <br> 拆独立段落 */
export function preparePastedHtml(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  stripWordArtifactsIn(doc.body)
  flattenDivWrappersIn(doc.body)
  splitBrParagraphsIn(doc.body)
  return doc.body.innerHTML
}

/* ==================== 内联颜色亮度自适应（渲染端） ==================== */

/** 判断为「深色」的感知亮度阈值（YIQ，0-255）：低于该值夜间不可读 */
const DARK_INK_YIQ = 110

/** 判断为「近白」的感知亮度阈值：高于该值白天不可读 */
const LIGHT_INK_YIQ = 215

/** 复用 canvas 规范化任意 CSS 颜色值（支持命名色 / hex / rgb / hsl），无效值返回 null */
let colorCtx: CanvasRenderingContext2D | null = null
function normalizeCssColor(value: string): [number, number, number] | null {
  const trimmed = value.trim()
  if (
    !trimmed ||
    trimmed.startsWith('var(') ||
    /^(transparent|inherit|currentcolor)$/i.test(trimmed)
  ) {
    return null
  }
  if (!colorCtx) colorCtx = document.createElement('canvas').getContext('2d')
  if (!colorCtx) return null
  colorCtx.fillStyle = '#010203' // 哨兵值：输入无效时 fillStyle 保持不变
  colorCtx.fillStyle = trimmed
  const normalized = String(colorCtx.fillStyle)
  let r: number, g: number, b: number
  if (normalized.startsWith('#')) {
    r = parseInt(normalized.slice(1, 3), 16)
    g = parseInt(normalized.slice(3, 5), 16)
    b = parseInt(normalized.slice(5, 7), 16)
  } else {
    const m = normalized.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/)
    if (!m) return null
    r = Number(m[1])
    g = Number(m[2])
    b = Number(m[3])
  }
  return [r, g, b]
}

/** RGB → HSL（h: 0-360，s/l: 0-1） */
function rgbToHsl(r: number, g: number, b: number): [number, number, number] {
  const rn = r / 255
  const gn = g / 255
  const bn = b / 255
  const max = Math.max(rn, gn, bn)
  const min = Math.min(rn, gn, bn)
  const l = (max + min) / 2
  if (max === min) return [0, 0, l]
  const d = max - min
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min)
  let h: number
  if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) * 60
  else if (max === gn) h = ((bn - rn) / d + 2) * 60
  else h = ((rn - gn) / d + 4) * 60
  return [h, s, l]
}

/** 按目标亮度重建同色相颜色（保留色相/饱和度，灰色保持中性） */
function tintToLightness(rgb: [number, number, number], lightness: number): string {
  const [h, s] = rgbToHsl(rgb[0], rgb[1], rgb[2])
  const sat = s >= 0.08 ? Math.min(1, Math.max(s, 0.45)) : 0
  return `hsl(${Math.round(h)}, ${Math.round(sat * 100)}%, ${lightness}%)`
}

/**
 * 内联字体颜色亮度自适应（渲染端，夜间主题可读性兜底）。
 *
 * 浅色主题下可读的深色（Word 代码语法高亮 #001080 / #a31515 等）在夜间深底上
 * 几乎不可见；近白的浅色在白天白底上同理。这里对每个内联 color 按亮度生成
 * 双主题版本：原色写入 --ink-light、提亮版写入 --ink-dark（同色相提亮，
 * 保留颜色区分度），由 article.css 按 html.night 切换。
 * shiki 代码块由 --shiki-light/--shiki-dark 控制，跳过。
 */
export function adaptInlineColorsIn(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('[style*="color"]').forEach(el => {
    if (el.closest('.shiki, pre, code')) return
    const original = el.style.color
    if (!original) return
    const rgb = normalizeCssColor(original)
    if (!rgb) return
    const yiq = (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000
    if (yiq >= DARK_INK_YIQ && yiq <= LIGHT_INK_YIQ) return
    const light = yiq < DARK_INK_YIQ ? original : tintToLightness(rgb, 30) // 白天版本
    const dark = yiq > LIGHT_INK_YIQ ? original : tintToLightness(rgb, 72) // 夜间版本
    el.style.removeProperty('color')
    if (!el.getAttribute('style')) el.removeAttribute('style')
    el.style.setProperty('--ink-light', light)
    el.style.setProperty('--ink-dark', dark)
    el.classList.add('ink-adaptive')
  })
}
