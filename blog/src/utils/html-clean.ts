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
export function hasVisibleContent(node: Node): boolean {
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

/* ==================== Word 标题 / 列表规则识别 ==================== */

/** Word 标题级别 → 站内标题标签（Word 一级标题对应站内 h2，与文章 TOC 层级协调） */
function wordHeadingLevelToTag(level: number): string {
  if (level <= 1) return 'h2'
  if (level === 2) return 'h3'
  return 'h4'
}

/** 识别 Word 标题段落（必须在 stripWordArtifactsIn 删类名 / mso-* 样式之前调用） */
function detectWordHeadingTag(el: Element): string | null {
  const cls = el.getAttribute('class') || ''
  if (/\bMsoTitle\b/i.test(cls)) return 'h1'
  const classLevel = cls.match(/\bMsoHeading([1-9])\b/i)
  if (classLevel) return wordHeadingLevelToTag(Number(classLevel[1]))
  const style = el.getAttribute('style') || ''
  const outlineLevel = style.match(/(?:^|;)\s*mso-outline-level\s*:\s*([1-9])\b/i)
  if (outlineLevel) return wordHeadingLevelToTag(Number(outlineLevel[1]))
  return null
}

/** 按属性名过滤内联 style 中的声明 */
function dropStyleProps(el: Element, props: Set<string>): void {
  const style = el.getAttribute('style')
  if (!style) return
  const kept = style
    .split(';')
    .map(s => s.trim())
    .filter(s => {
      if (!s) return false
      const idx = s.indexOf(':')
      const prop = (idx >= 0 ? s.slice(0, idx) : s).trim().toLowerCase()
      return !props.has(prop)
    })
    .join('; ')
  if (kept) el.setAttribute('style', kept)
  else el.removeAttribute('style')
}

/** 转换后移除的标题样式：避免 Word 的 pt 字号 / 字重覆盖站内标题层级样式 */
const HEADING_DROP_PROPS = new Set(['font-size', 'font-weight', 'font-style', 'line-height'])

/** 替换元素标签（保留属性与子节点，去掉 id） */
function replaceElementTag(el: HTMLElement, tag: string): HTMLElement {
  const next = document.createElement(tag)
  for (const attr of Array.from(el.attributes)) next.setAttribute(attr.name, attr.value)
  next.removeAttribute('id')
  while (el.firstChild) next.appendChild(el.firstChild)
  el.replaceWith(next)
  return next
}

/** Word 标题段落（MsoTitle / MsoHeadingN / mso-outline-level）→ 站内 h1~h4 */
function convertWordHeadingsIn(root: ParentNode): void {
  root.querySelectorAll('p').forEach(p => {
    if (p.closest('pre, code')) return
    const tag = detectWordHeadingTag(p)
    if (!tag) return
    const heading = replaceElementTag(p, tag)
    dropStyleProps(heading, HEADING_DROP_PROPS)
  })
}

/* ---------- 多级编号标题识别（保守规则） ---------- */

/** 多级编号标题最长字符数（超长视为正文段落） */
const NUMBERED_HEADING_MAX_CHARS = 60

/** 标题不应以句末 / 句中标点结尾 */
const HEADING_TRAILING_PUNCT_RE = /[。；;，,]$/

/** 段首多级数字编号 + 文本（如「1.1 计算图」「1.1.1 标题」） */
const MULTI_LEVEL_HEADING_RE = /^(\d{1,3}(?:\.\d{1,3}){1,6})(?:\s+|\.(?!\d)\s*|、\s*)(\S[\s\S]*)$/

/** 仅判断是否为多级数字编号段落（不要求后续文本），用于阻止被收编为列表 */
const MULTI_LEVEL_TEXT_RE = /^\d{1,3}(?:\.\d{1,3}){1,6}(?:\s+|\.(?!\d)\s*|、\s*)\S/

/** 等宽字体（代码特征） */
const MONO_FONT_RE =
  /consolas|courier|menlo|monaco|source code|fira code|inconsolata|cascadia|lucida console|dejavu sans|jetbrains mono|roboto mono|ubuntu mono|monospace|nsimsun|新宋体|\bmono\b/i

/** 代码特征类名 */
const CODE_CLASS_RE =
  /(?:^|\s)(?:hljs|code|code-block|codeblock|language-[\w-]+|source-code)(?:\s|$)/i

/** 段落内出现这些元素说明它不是纯文本标题 */
const NON_HEADING_SELECTOR =
  'ul, ol, table, div, p, pre, blockquote, img, video, audio, iframe, hr, section, article'

/** 判断元素或其内部是否带代码特征（pre / code / 代码类名 / 等宽字体） */
function hasCodeStyleSignal(el: Element): boolean {
  if (el.closest('pre, code')) return true
  const nodes = [el, ...Array.from(el.querySelectorAll('*'))]
  return nodes.some(node => {
    const cls = node.getAttribute('class') || ''
    if (CODE_CLASS_RE.test(cls)) return true
    const fontFamily = (node as HTMLElement).style?.fontFamily ?? ''
    return Boolean(fontFamily && MONO_FONT_RE.test(fontFamily))
  })
}

function hasNonHeadingContent(el: Element): boolean {
  return el.querySelector(NON_HEADING_SELECTOR) !== null
}

function isBoldWeight(value: string): boolean {
  const numeric = Number(value)
  if (Number.isFinite(numeric)) return numeric >= 600
  const lower = value.toLowerCase()
  return lower === 'bold' || lower === 'bolder'
}

/** 从节点向上到 stop（含）判断是否处于加粗上下文（内联 font-weight 优先于 b/strong 标签） */
function isBoldContext(node: Node, stop: HTMLElement): boolean {
  let cur: Element | null =
    node.nodeType === Node.ELEMENT_NODE ? (node as Element) : node.parentElement
  while (cur) {
    const weight = (cur as HTMLElement).style?.fontWeight ?? ''
    if (weight.trim()) return isBoldWeight(weight.trim())
    if (cur.tagName === 'B' || cur.tagName === 'STRONG') return true
    if (cur === stop) break
    cur = cur.parentElement
  }
  return false
}

/** 整段所有可见文字是否均处于加粗上下文 */
function isEntirelyBold(el: HTMLElement): boolean {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
  let hasText = false
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = (node.nodeValue || '').replace(/\u00a0/g, ' ').trim()
    if (!text) continue
    hasText = true
    if (!isBoldContext(node, el)) return false
  }
  return hasText
}

/** 将行内元素替换为其子节点 */
function unwrapElement(el: Element): void {
  const parent = el.parentNode
  if (!parent) return
  while (el.firstChild) parent.insertBefore(el.firstChild, el)
  el.remove()
}

/** 标题内清理：解包 strong/b，去掉字号 / 字重等内联样式，解包无属性 span */
function cleanHeadingInlines(heading: HTMLElement): void {
  dropStyleProps(heading, HEADING_DROP_PROPS)
  heading.querySelectorAll('strong, b').forEach(el => unwrapElement(el))
  heading.querySelectorAll('[style]').forEach(el => dropStyleProps(el, HEADING_DROP_PROPS))
  heading.querySelectorAll('span').forEach(el => {
    if (el.attributes.length === 0) unwrapElement(el)
  })
}

/** 保守判断段落能否转为多级编号标题；返回编号层级数（1.1 → 2），否则 null */
function parseNumberedHeadingDepth(p: HTMLElement): number | null {
  if (p.closest('pre, code')) return null
  if (hasCodeStyleSignal(p)) return null
  if (hasNonHeadingContent(p)) return null
  const text = (p.textContent || '').replace(/\u00a0/g, ' ').trim()
  if (!text || text.length > NUMBERED_HEADING_MAX_CHARS) return null
  if (HEADING_TRAILING_PUNCT_RE.test(text)) return null
  const match = text.match(MULTI_LEVEL_HEADING_RE)
  if (!match) return null
  if (!isEntirelyBold(p)) return null
  return match[1].split('.').length
}

/**
 * 保守识别多级编号标题：1.1 / 1.1.1 开头、整段加粗、短句无句末标点、
 * 不含代码特征与嵌套块 → 转为对应层级标题（最浅编号映射 h2，深层逐级到 h4）。
 * 仅在粘贴 /「整理段落」/ 导入 Word 入口启用；旧草稿载入不启用，避免误改存量文章。
 */
function convertNumberedHeadingsIn(root: ParentNode): void {
  const candidates: Array<{ el: HTMLElement; depth: number }> = []
  root.querySelectorAll('p').forEach(p => {
    if (p.closest('pre, code, li, table, blockquote')) return
    const depth = parseNumberedHeadingDepth(p)
    if (depth !== null) candidates.push({ el: p, depth })
  })
  if (!candidates.length) return

  const existingLevels: number[] = []
  root.querySelectorAll('h2, h3, h4').forEach(h => {
    const level = Number(h.tagName.slice(1))
    if (!existingLevels.includes(level)) existingLevels.push(level)
  })
  const minDepth = Math.min(...candidates.map(c => c.depth))
  // 已有标题时编号标题至少从 h3 起步，避免与已有 h2 并列冲突
  const baseLevel = existingLevels.length
    ? Math.min(4, Math.max(3, Math.min(...existingLevels)))
    : 2

  for (const { el, depth } of candidates) {
    if (!el.isConnected) continue
    const level = Math.min(4, Math.max(2, baseLevel + (depth - minDepth)))
    const heading = replaceElementTag(el, `h${level}`)
    cleanHeadingInlines(heading)
  }
}

/** 无序列表项目符号（含 Wingdings 私有区字符） */
const BULLET_RE = /^[\s\u00a0]*[•·●○▪■□◆◇►▶▸▹◦‣⁃\uE000-\uF8FF]\s*/
/** Word 列表段落的 - * + 项目符号（Word 中可能无空格分隔） */
const WORD_DASH_BULLET_RE = /^[\s\u00a0]*[-*+]\s*/
/** 纯文本段落的 - * + 列表行（要求标记后有空白，降低误判） */
const PLAIN_DASH_BULLET_RE = /^[\s\u00a0]*[-*+]\s+/
/** 有序列表标记：1. / 1、/ 1) / 1） / (1) / （1） */
const ORDERED_RE = /^[\s\u00a0]*(?:(\d{1,3})[.、)）](?!\d)|[（(](\d{1,3})[)）])\s*/
/** 纯文本有序列表行：要求标记后有空白（避免把 1.5倍 之类误判为列表） */
const PLAIN_ORDERED_RE = /^[\s\u00a0]*(?:(\d{1,3})[.、)）](?!\d)|[（(](\d{1,3})[)）])\s+/
/** 罗马数字 / 字母序号（如 i. / II) / a、）：嵌套错位后残留在 li 文本里的重复标记 */
const ROMAN_ORDERED_RE = /^[\s\u00a0]*[(（]?(?:[ivxlcdm]{1,6}|[a-z])[)）.、]\s+/i

interface ListItemInfo {
  kind: 'ul' | 'ol'
  start: number
  prefixLength: number
}

/** Word 列表段落标志：MsoListParagraph 类或 mso-list 样式 */
function isWordListParagraph(p: Element): boolean {
  const cls = p.getAttribute('class') || ''
  if (/\bMsoListParagraph/i.test(cls)) return true
  const style = p.getAttribute('style') || ''
  return /(?:^|;)\s*mso-list\s*:/i.test(style)
}

/** 识别段首列表标记；非列表段落返回 null */
function detectListItem(p: HTMLElement): ListItemInfo | null {
  const word = isWordListParagraph(p)
  // 与原文等长归一化（&nbsp; → 空格），便于正则匹配且前缀长度可直接用于剥离
  const text = (p.textContent || '').replace(/\u00a0/g, ' ')
  // 多级数字编号（1.1 / 1.1.1）是正文章节编号，不当作列表项（否则会被显示成 i. 之类的序号）
  if (MULTI_LEVEL_TEXT_RE.test(text.trim())) return null
  const ordered = text.match(word ? ORDERED_RE : PLAIN_ORDERED_RE)
  if (ordered) {
    const num = Number(ordered[1] ?? ordered[2] ?? 1)
    return { kind: 'ol', start: num > 0 ? num : 1, prefixLength: ordered[0].length }
  }
  const bullet = text.match(BULLET_RE)
  if (bullet) return { kind: 'ul', start: 1, prefixLength: bullet[0].length }
  const dash = text.match(word ? WORD_DASH_BULLET_RE : PLAIN_DASH_BULLET_RE)
  if (dash) return { kind: 'ul', start: 1, prefixLength: dash[0].length }
  // Word 列表段落的编号可能由列表样式渲染而未体现在文本里：仍收编为无序列表
  if (word) return { kind: 'ul', start: 1, prefixLength: 0 }
  return null
}

/** 从段落开头移除指定数量的字符（跨文本节点），并顺手清掉因此变空的行内包裹 */
function stripLeadingChars(p: HTMLElement, count: number): void {
  if (count <= 0) return
  const texts: Text[] = []
  const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT)
  for (let n = walker.nextNode(); n; n = walker.nextNode()) texts.push(n as Text)
  let remaining = count
  for (const text of texts) {
    if (remaining <= 0) break
    const value = text.nodeValue || ''
    if (value.length <= remaining) {
      remaining -= value.length
      const parent = text.parentNode
      text.remove()
      pruneEmptyAncestors(parent, p)
    } else {
      text.nodeValue = value.slice(remaining)
      remaining = 0
    }
  }
}

/** 向上移除因文本被剥离而变空的行内元素（到 stop 为止） */
function pruneEmptyAncestors(node: Node | null, stop: HTMLElement): void {
  let cur = node
  while (cur && cur !== stop && cur.nodeType === Node.ELEMENT_NODE) {
    const el = cur as Element
    if (el.childNodes.length > 0) return
    const parent = el.parentNode
    el.remove()
    cur = parent
  }
}

/** 列表项转换后移除的 Word 缩进样式（由站内 ul/ol 样式接管） */
const LIST_ITEM_DROP_PROPS = new Set([
  'margin',
  'margin-left',
  'margin-right',
  'padding-left',
  'text-indent'
])

/** 列表段落 → 真实 ul/ol（连续同类型段落归入同一列表，剥离段首标记文本） */
function convertWordListsIn(root: ParentNode): void {
  const paragraphs = Array.from(root.querySelectorAll('p'))
  const handled = new Set<HTMLElement>()
  for (const p of paragraphs) {
    if (handled.has(p) || !p.isConnected) continue
    if (p.closest('pre, code, ul, ol, li, table')) continue
    const first = detectListItem(p)
    if (!first) continue
    const group: Array<{ el: HTMLElement; info: ListItemInfo }> = [{ el: p, info: first }]
    let next = p.nextElementSibling
    while (next && next.tagName === 'P') {
      const el = next as HTMLElement
      if (handled.has(el)) break
      const info = detectListItem(el)
      if (!info || info.kind !== first.kind) break
      group.push({ el, info })
      next = el.nextElementSibling
    }
    const parent = p.parentNode
    if (!parent) continue
    const list = document.createElement(first.kind === 'ul' ? 'ul' : 'ol')
    if (first.kind === 'ol' && first.start > 1) list.setAttribute('start', String(first.start))
    parent.insertBefore(list, p)
    for (const { el, info } of group) {
      handled.add(el)
      stripLeadingChars(el, info.prefixLength)
      if (!hasVisibleContent(el)) {
        el.remove()
        continue
      }
      const li = document.createElement('li')
      for (const attr of Array.from(el.attributes)) li.setAttribute(attr.name, attr.value)
      li.removeAttribute('id')
      dropStyleProps(li, LIST_ITEM_DROP_PROPS)
      while (el.firstChild) li.appendChild(el.firstChild)
      list.appendChild(li)
      el.remove()
    }
    if (!list.children.length) list.remove()
  }
}

/* ---------- 列表结构整理（重复标记 / 空壳 li / 相邻列表合并） ---------- */

/** 仅遍历 li 自身内容文本（跳过嵌套 ul / ol） */
function ownListItemText(li: HTMLElement): string {
  let out = ''
  const walk = (node: Node): void => {
    if (node.nodeType === Node.TEXT_NODE) {
      out += node.nodeValue || ''
      return
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return
    const el = node as Element
    if (el !== li && (el.tagName === 'UL' || el.tagName === 'OL')) return
    el.childNodes.forEach(walk)
  }
  walk(li)
  return out.replace(/\u00a0/g, ' ')
}

/** 从 li 开头移除指定数量字符（不进入嵌套列表） */
function stripLeadingOwnChars(li: HTMLElement, count: number): void {
  if (count <= 0) return
  const texts: Text[] = []
  const walker = document.createTreeWalker(li, NodeFilter.SHOW_TEXT, {
    acceptNode(node: Node): number {
      const parent = node.parentElement
      if (parent) {
        const nested = parent.closest('ul, ol')
        if (nested && li.contains(nested)) return NodeFilter.FILTER_REJECT
      }
      return NodeFilter.FILTER_ACCEPT
    }
  })
  for (let node = walker.nextNode(); node; node = walker.nextNode()) texts.push(node as Text)
  let remaining = count
  for (const text of texts) {
    if (remaining <= 0) break
    const value = text.nodeValue || ''
    if (value.length <= remaining) {
      remaining -= value.length
      const parent = text.parentNode
      text.remove()
      pruneEmptyAncestors(parent, li)
    } else {
      text.nodeValue = value.slice(remaining)
      remaining = 0
    }
  }
}

/** 剥离 li 自身内容开头的重复列表标记（仅在剥离后仍有内容时执行） */
function stripListItemMarkersIn(root: ParentNode): void {
  root.querySelectorAll('li').forEach(li => {
    if (li.closest('pre, code')) return
    const text = ownListItemText(li)
    let prefixLength = 0
    const ordered = text.match(PLAIN_ORDERED_RE)
    if (ordered) {
      prefixLength = ordered[0].length
    } else {
      const roman = text.match(ROMAN_ORDERED_RE)
      if (roman) {
        prefixLength = roman[0].length
      } else {
        const bullet = text.match(BULLET_RE)
        if (bullet) prefixLength = bullet[0].length
      }
    }
    if (prefixLength <= 0) return
    const rest = text.slice(prefixLength)
    const hasMedia = li.querySelector('img, video, audio, iframe') !== null
    if (rest.trim() === '' && !hasMedia) return
    stripLeadingOwnChars(li, prefixLength)
  })
}

/** li 自身是否有可见内容（跳过其中的嵌套列表） */
function hasOwnListItemContent(li: HTMLElement): boolean {
  for (const child of Array.from(li.childNodes)) {
    if (child.nodeType === Node.ELEMENT_NODE) {
      const tag = (child as Element).tagName
      if (tag === 'UL' || tag === 'OL') continue
    }
    if (hasVisibleContent(child)) return true
  }
  return false
}

function listStart(list: HTMLElement): number {
  if (list.tagName !== 'OL') return 1
  const parsed = Number.parseInt(list.getAttribute('start') || '1', 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 1
}

function directListItemCount(list: HTMLElement): number {
  let count = 0
  for (const child of Array.from(list.children)) {
    if (child.tagName === 'LI') count++
  }
  return count
}

/** 相邻列表是否可合并：同类型；UL 直接合并，OL 要求序号连续 */
function canMergeLists(prev: HTMLElement, next: HTMLElement): boolean {
  if (prev.tagName !== next.tagName) return false
  if (prev.tagName === 'UL') return true
  return listStart(next) === listStart(prev) + directListItemCount(prev)
}

/** 合并容器内相邻的可合并列表（忽略空白文本节点），并递归处理内部容器 */
function mergeAdjacentListsIn(parent: ParentNode): void {
  let prevList: HTMLElement | null = null
  for (const node of Array.from(parent.childNodes)) {
    if (node.nodeType === Node.TEXT_NODE) {
      if ((node.nodeValue || '').trim() === '') continue
      prevList = null
      continue
    }
    if (node.nodeType === Node.ELEMENT_NODE) {
      const el = node as HTMLElement
      if (el.tagName === 'UL' || el.tagName === 'OL') {
        if (prevList && prevList.isConnected && canMergeLists(prevList, el)) {
          while (el.firstChild) prevList.appendChild(el.firstChild)
          el.remove()
          mergeAdjacentListsIn(prevList)
          continue
        }
        prevList = el
        mergeAdjacentListsIn(el)
        continue
      }
      mergeAdjacentListsIn(el)
    }
    prevList = null
  }
}

/** 提升空壳 li：拆分父列表为 before + 子列表 + after（after 的 OL 起始序号顺延） */
function liftShellListItem(li: HTMLElement): void {
  const parent = li.parentElement
  if (!parent || (parent.tagName !== 'UL' && parent.tagName !== 'OL')) return
  const items = Array.from(parent.children).filter(el => el.tagName === 'LI') as HTMLElement[]
  const index = items.indexOf(li)
  if (index < 0) return
  const childLists = Array.from(li.children).filter(el => {
    const tag = el.tagName
    return tag === 'UL' || tag === 'OL'
  }) as HTMLElement[]
  if (!childLists.length) return
  const baseStart = listStart(parent)

  const before = parent.cloneNode(false) as HTMLElement
  before.removeAttribute('id')
  for (const item of items.slice(0, index)) before.appendChild(item)

  const after = parent.cloneNode(false) as HTMLElement
  after.removeAttribute('id')
  if (after.tagName === 'OL') after.setAttribute('start', String(baseStart + index + 1))
  for (const item of items.slice(index + 1)) after.appendChild(item)

  const grand = parent.parentNode
  if (!grand) return
  const fragment = document.createDocumentFragment()
  if (before.childNodes.length) fragment.appendChild(before)
  for (const list of childLists) {
    list.removeAttribute('id')
    fragment.appendChild(list)
  }
  if (after.childNodes.length) fragment.appendChild(after)
  grand.replaceChild(fragment, parent)
}

/** 列表结构整理：重复 marker 剥离 → 空 li 清理 / 空壳 li 提升 → 相邻列表合并 */
function normalizeListStructureIn(root: ParentNode): void {
  stripListItemMarkersIn(root)
  let changed = true
  let guard = 0
  while (changed && guard++ < 500) {
    changed = false
    const items = Array.from(root.querySelectorAll('li'))
    for (const li of items) {
      if (!li.isConnected) continue
      const hasChildLists = Array.from(li.children).some(el => {
        const tag = el.tagName
        return tag === 'UL' || tag === 'OL'
      })
      const hasContent = hasOwnListItemContent(li)
      if (!hasChildLists && !hasContent) {
        li.remove()
        changed = true
        continue
      }
      if (hasChildLists && !hasContent) {
        const parent = li.parentElement
        if (!parent || (parent.tagName !== 'UL' && parent.tagName !== 'OL')) continue
        const grand = parent.parentElement
        liftShellListItem(li)
        if (grand) mergeAdjacentListsIn(grand)
        changed = true
      }
    }
  }
  mergeAdjacentListsIn(root)
  root.querySelectorAll('ul, ol').forEach(list => {
    if (!list.querySelector('li')) list.remove()
  })
}

/* ==================== Word 本地破图占位 ==================== */

/** Word 剪贴板图片占位提示（Word 粘贴的 img 多为本地临时文件，浏览器无法读取） */
export const WORD_IMAGE_PLACEHOLDER =
  '【Word 图片未能粘贴，请单独复制粘贴图片，或使用工具栏「导入 Word」】'

/** Word 粘贴的本地临时图片地址（file:/// 或 msohtmlclip 缓存路径） */
function isBrokenWordImageSrc(src: string): boolean {
  const value = src.trim()
  if (!value) return false
  return /^file:/i.test(value) || /msohtmlclip/i.test(value)
}

/** 把 Word 粘贴出的本地破图替换为文字占位，避免编辑器 / 阅读页出现破图 */
function replaceBrokenWordImagesIn(root: ParentNode): void {
  root.querySelectorAll('img[src]').forEach(img => {
    if (!isBrokenWordImageSrc(img.getAttribute('src') || '')) return
    img.replaceWith(document.createTextNode(WORD_IMAGE_PLACEHOLDER))
  })
}

/* ==================== 空段清理 ==================== */

/** 含这些媒体的块即使没有文字也不算空段 */
const MEDIA_TAGS_SELECTOR =
  'img, video, audio, iframe, hr, table, svg, canvas, embed, object, input'

/** 清掉只含空白 / &nbsp; / <br> 的空段落与空标题 */
function removeEmptyBlocksIn(root: ParentNode): void {
  root.querySelectorAll('p, h1, h2, h3, h4, h5, h6').forEach(el => {
    if (el.closest('pre, code')) return
    if (el.querySelector(MEDIA_TAGS_SELECTOR)) return
    if (hasVisibleContent(el)) return
    el.remove()
  })
}

interface CleanEditorOptions {
  /** 是否识别保守的多级编号标题（旧草稿载入不启用，避免误改存量文章） */
  detectNumberedHeadings?: boolean
}

/**
 * 编辑器 HTML 统一整理管线（粘贴 / 旧草稿载入 / 「整理段落」按钮共用）：
 * div 拆平 → 段内 <br> 拆分 → Word 标题识别 → （可选）多级编号标题识别 →
 * Word 列表识别 → 列表结构整理 → 样式清理 → 破图占位 → 空段清理。
 * 标题 / 列表识别必须在 stripWordArtifactsIn 删除 Mso* 类名与 mso-* 样式之前。
 */
function cleanEditorHtmlIn(root: ParentNode, options: CleanEditorOptions = {}): void {
  flattenDivWrappersIn(root)
  splitBrParagraphsIn(root)
  convertWordHeadingsIn(root)
  if (options.detectNumberedHeadings) convertNumberedHeadingsIn(root)
  convertWordListsIn(root)
  normalizeListStructureIn(root)
  stripWordArtifactsIn(root)
  replaceBrokenWordImagesIn(root)
  removeEmptyBlocksIn(root)
}

/** 编辑器载入旧草稿前整理结构（与粘贴入口共用同一套规则，但不做编号标题推断） */
export function normalizeEditorHtml(html: string): string {
  if (!html) return html
  const doc = new DOMParser().parseFromString(html, 'text/html')
  cleanEditorHtmlIn(doc.body)
  return doc.body.innerHTML
}

/** 编辑器粘贴 / 「整理段落」/ 导入 Word 入口：完整清洗与规则分段 */
export function preparePastedHtml(html: string): string {
  if (!html) return html
  const doc = new DOMParser().parseFromString(html, 'text/html')
  cleanEditorHtmlIn(doc.body, { detectNumberedHeadings: true })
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
