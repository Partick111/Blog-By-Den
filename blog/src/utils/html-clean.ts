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

/* ==================== 内联颜色亮度自适应（渲染端） ==================== */

/** 判断为「深色」的感知亮度阈值（YIQ，0-255）：低于该值夜间不可读 */
const DARK_INK_YIQ = 110

/** 判断为「近白」的感知亮度阈值：高于该值白天不可读 */
const LIGHT_INK_YIQ = 215

/** 复用 canvas 规范化任意 CSS 颜色值（支持命名色 / hex / rgb / hsl），无效值返回 null */
let colorCtx: CanvasRenderingContext2D | null = null
function normalizeCssColor(value: string): [number, number, number] | null {
  const trimmed = value.trim()
  if (!trimmed || trimmed.startsWith('var(') || /^(transparent|inherit|currentcolor)$/i.test(trimmed)) {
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
