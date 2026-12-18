/**
 * TinyMCE 自托管编辑器公共配置（写文章弹窗 / 文章编辑页 / 关于页共用）。
 * 脚本与皮肤/主题/插件全部从 /tinymce（public 静态资源）加载，
 * license_key 使用 gpl，避免出现未注册域名的授权提示。
 *
 * 图片策略：粘贴 / 拖拽 / 本地选图一律经 images_upload_handler 上传到
 * /api/blogs/upload/（存 media/blogs/），正文里只保留 /media/blogs/... 根相对 URL；
 * 不使用 TinyMCE 默认的 base64 内嵌，避免正文膨胀撑大数据库。
 *
 * 所见即所得：content_style 注入详情页同一份文章排版（styles/article.css，
 * 以 ?raw 原文嵌入并与阅读页共用），body 挂 .prose 类，标题前缀、代码块背景、
 * 引用块等与发布后的阅读效果一致；预览（preview 插件）也套用同一份样式。
 */
import type { Editor } from 'tinymce'
import { importDocxToHtml, uploadArticleImage } from '@/api/blog'
import { segmentArticle, type SegmentSpan } from '@/api/ai'
import { hasVisibleContent, preparePastedHtml } from '@/utils/html-clean'
import articleCss from '@/styles/article.css?raw'

/** TinyMCE 图片 blob 的最小子集（本文件 handler 只需这两个方法） */
interface EditorImageBlob {
  blob: () => Blob
  filename: () => string
}

/**
 * 图片上传处理器：成功返回本站 URL 插入正文；失败 reject，
 * TinyMCE 会在图片位置显示错误并保留占位。
 */
function imagesUploadHandler(
  blobInfo: EditorImageBlob,
  _progress: (percent: number) => void
): Promise<string> {
  return uploadArticleImage(blobInfo.blob(), blobInfo.filename())
}

/** 编辑器右下角轻提示 */
type NotifyType = 'success' | 'info' | 'warning' | 'error'
function notify(editor: Editor, type: NotifyType, text: string): void {
  editor.notificationManager.open({
    type,
    text,
    timeout: type === 'error' || type === 'warning' ? 8000 : 2600
  })
}

/** 工具栏「整理段落」：对当前正文一键执行粘贴同一套规则（可一步撤销） */
function reformatParagraphs(editor: Editor): void {
  const before = editor.getContent()
  const cleaned = preparePastedHtml(before)
  if (cleaned === before) {
    notify(editor, 'info', '段落已整理，无需改动')
    return
  }
  editor.undoManager.transact(() => {
    editor.setContent(cleaned)
  })
  notify(editor, 'success', '段落已整理，可撤销（Ctrl+Z）')
}

/* ==================== 剪贴板单图优先上传 ==================== */

/** 从剪贴板取图片文件（优先 items，退回 files） */
function getClipboardImageFiles(data: DataTransfer): File[] {
  const files: File[] = []
  for (const item of Array.from(data.items || [])) {
    if (item.kind !== 'file' || !item.type.startsWith('image/')) continue
    const file = item.getAsFile()
    if (file) files.push(file)
  }
  if (!files.length) {
    for (const file of Array.from(data.files || [])) {
      if (file.type.startsWith('image/')) files.push(file)
    }
  }
  return files
}

/** 剪贴板 HTML 是否不含可见文字（Word 单图复制 / 网页单图复制） */
function isImageOnlyHtml(html: string): boolean {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  return (doc.body.textContent || '').replace(/\u00a0/g, ' ').trim() === ''
}

/** 剪贴板纯图片粘贴：截获后上传到图片管线并插入正文（可一步撤销） */
async function insertClipboardImages(editor: Editor, files: File[]): Promise<void> {
  const bookmark = editor.selection.getBookmark(2, true)
  editor.setProgressState(true)
  try {
    const urls: string[] = []
    for (let i = 0; i < files.length; i++) {
      const file = files[i]
      urls.push(await uploadArticleImage(file, file.name || `pasted-image-${i + 1}.png`))
    }
    editor.focus()
    editor.selection.moveToBookmark(bookmark)
    const html = urls.map(url => `<p><img src="${url}"></p>`).join('')
    editor.undoManager.transact(() => {
      editor.insertContent(html)
    })
    notify(editor, 'success', files.length > 1 ? `已上传 ${files.length} 张图片` : '图片已上传')
  } catch (err) {
    notify(editor, 'error', `图片上传失败：${err instanceof Error ? err.message : String(err)}`)
  } finally {
    editor.setProgressState(false)
  }
}

/**
 * 剪贴板粘贴接管：剪贴板同时有图片文件与「纯图片 HTML」时（Word 单张图片复制，
 * 其 HTML 里图片是 file:/// 临时路径无法上传），跳过 HTML 粘贴，直接取图片文件
 * 走现有上传管线。纯截图（无 HTML）仍交给 TinyMCE 内置 pasteImageData。
 */
function bindClipboardImagePaste(editor: Editor): void {
  editor.getDoc().addEventListener(
    'paste',
    (event: Event) => {
      const e = event as ClipboardEvent
      const data = e.clipboardData
      if (!data) return
      const files = getClipboardImageFiles(data)
      if (!files.length) return
      const html = data.getData('text/html')
      if (!html || !isImageOnlyHtml(html)) return
      e.preventDefault()
      e.stopPropagation()
      void insertClipboardImages(editor, files)
    },
    true
  )
}

/* ==================== Word .docx 导入 ==================== */

/** 正在导入 Word 的编辑器（防止重复点击触发并发导入） */
const docxImporting = new WeakSet<Editor>()

/** 选择本地 .docx 文件（隐藏 file input，选完即清理） */
function pickAndImportDocx(editor: Editor): void {
  if (docxImporting.has(editor)) return
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = '.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document'
  input.style.display = 'none'
  document.body.appendChild(input)
  const cleanup = () => input.remove()
  input.addEventListener('cancel', cleanup)
  input.addEventListener('change', () => {
    const file = input.files?.[0]
    cleanup()
    if (file) void importDocxIntoEditor(editor, file)
  })
  input.click()
}

/** 编辑器已有内容时先确认是否替换 */
function confirmReplaceContent(editor: Editor): Promise<boolean> {
  if (!editor.getContent().trim()) return Promise.resolve(true)
  return new Promise(resolve => {
    editor.windowManager.confirm(
      '编辑器里已有内容，导入将替换当前正文（可撤销），是否继续？',
      (state: boolean) => resolve(!!state)
    )
  })
}

/** 导入 .docx：后端结构分析（标题 / 自动编号 / 代码块）+ 图片上传到草稿区 → 清洗管线 → 替换正文（可一步撤销） */
async function importDocxIntoEditor(editor: Editor, file: File): Promise<void> {
  if (!/\.docx$/i.test(file.name)) {
    notify(editor, 'error', '仅支持 .docx 文件（旧版 .doc 请先在 Word 中另存为 .docx）')
    return
  }
  const proceed = await confirmReplaceContent(editor)
  if (!proceed) return
  docxImporting.add(editor)
  editor.setProgressState(true)
  try {
    const { html, warnings } = await importDocxToHtml(file)
    const cleaned = preparePastedHtml(html)
    if (!cleaned.trim()) {
      notify(editor, 'error', '文档内容为空，未解析到可用正文')
      return
    }
    editor.undoManager.transact(() => {
      editor.setContent(cleaned)
    })
    editor.nodeChanged()
    editor.focus()
    notify(
      editor,
      warnings.length ? 'warning' : 'success',
      warnings.length
        ? `已导入 Word 文档，但有内容被跳过：${warnings.join('；')}`
        : '已导入 Word 文档'
    )
  } catch (err) {
    notify(editor, 'error', `导入失败：${err instanceof Error ? err.message : String(err)}`)
  } finally {
    editor.setProgressState(false)
    docxImporting.delete(editor)
  }
}

/* ==================== AI 智能排版（语义分段 + 标题识别） ==================== */

/** 与后端 AISegmentView.MAX_INPUT 保持一致：单次 AI 排版最大字符数（超长直接提示，不截断） */
const AI_FORMAT_MAX_INPUT = 8000

/** 粘贴后单段超过该字数时轻提示是否 AI 排版 */
const AI_FORMAT_LONG_PASTE = 500

/** 可参与 AI 排版的顶层文本块标签 */
const FORMAT_BLOCK_TAGS = new Set(['P', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6'])

/** 正在 AI 排版的编辑器（防止重复点击触发并发请求） */
const aiFormatting = new WeakSet<Editor>()

/** 最近一次超长粘贴提示的时间戳（短时间连续粘贴不重复弹窗） */
const longPastePromptAt = new WeakMap<Editor, number>()

interface FormatBlock {
  el: HTMLElement
  /** 该块纯文本在合并文本中的起止偏移（按 textContent 计，与后端一致） */
  start: number
  end: number
}

interface FormatInput {
  /** 参与排版的顶层文本块（按文档顺序） */
  blocks: FormatBlock[]
  /** 各块纯文本以 \n 连接后的完整正文（发送给后端，偏移按此计算） */
  text: string
}

/** 采集编辑器顶层可排版的文本块；代码 / 列表 / 表格 / 引用等复杂块与纯图块保持原样 */
function collectFormatInput(body: HTMLElement): FormatInput {
  const blocks: FormatBlock[] = []
  let text = ''
  for (const el of Array.from(body.children) as HTMLElement[]) {
    if (!FORMAT_BLOCK_TAGS.has(el.tagName)) continue
    // 含复杂块级后代（防御性）不参与排版，避免拆分破坏嵌套结构
    if (el.querySelector('pre, ul, ol, table, blockquote')) continue
    const blockText = el.textContent || ''
    if (!blockText.replace(/\u00a0/g, ' ').trim()) continue
    if (text) text += '\n'
    const start = text.length
    text += blockText
    blocks.push({ el, start, end: text.length })
  }
  return { blocks, text }
}

/** 校验后端返回的分段结果（后端已严格校验，前端再做一次类型 / 偏移防御） */
function sanitizeSegmentSpans(paragraphs: unknown, textLength: number): SegmentSpan[] | null {
  if (!Array.isArray(paragraphs) || !paragraphs.length) return null
  const out: SegmentSpan[] = []
  let prevEnd = 0
  for (const item of paragraphs) {
    if (!item || typeof item !== 'object') return null
    const { start, end, type } = item as Partial<SegmentSpan>
    if (
      typeof start !== 'number' ||
      typeof end !== 'number' ||
      !Number.isInteger(start) ||
      !Number.isInteger(end)
    ) {
      return null
    }
    if (start < prevEnd || end <= start || end > textLength) return null
    if (type !== 'paragraph' && type !== 'h2' && type !== 'h3' && type !== 'h4') return null
    out.push({ start, end, type })
    prevEnd = end
  }
  return out
}

/** 单个块内按字符偏移切分后的局部片段（start / end 为块内偏移） */
interface LocalSegment {
  start: number
  end: number
  type: SegmentSpan['type']
}

/** 把全局分段片段裁剪到单个块内，空隙（空白字符）归入相邻片段，覆盖整块 [0, length) */
function localizeSegments(block: FormatBlock, spans: SegmentSpan[]): LocalSegment[] {
  const raw: LocalSegment[] = []
  for (const span of spans) {
    if (span.end <= block.start) continue
    if (span.start >= block.end) break
    const start = Math.max(span.start, block.start) - block.start
    const end = Math.min(span.end, block.end) - block.start
    if (end <= start) continue
    if (raw.length && start < raw[raw.length - 1].end) continue
    raw.push({ start, end, type: span.type })
  }
  if (!raw.length) return []
  raw[0].start = 0
  for (let i = 1; i < raw.length; i++) raw[i - 1].end = raw[i].start
  raw[raw.length - 1].end = block.end - block.start
  return raw
}

/** 分段类型 → 块级标签（paragraph 对应正文 p，其余直接是标题标签 h2/h3/h4） */
function segmentTag(type: SegmentSpan['type']): string {
  return type === 'paragraph' ? 'p' : type
}

/** 转成标题时剥离的内联样式：避免原段落字号 / 行高覆盖站内标题层级样式 */
const AI_HEADING_DROP_PROPS = new Set(['font-size', 'font-weight', 'font-style', 'line-height'])

function stripStyleProps(el: HTMLElement, props: Set<string>): void {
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

/** 按原块属性创建目标标签的新块（去掉 id；目标为标题时剥离字号等覆盖样式） */
function createBlockLike(source: Element, tag: string): HTMLElement {
  const el = document.createElement(tag)
  for (const attr of Array.from(source.attributes)) el.setAttribute(attr.name, attr.value)
  el.removeAttribute('id')
  if (tag !== 'p') stripStyleProps(el, AI_HEADING_DROP_PROPS)
  return el
}

/** 整块换标签（保留属性与全部子节点） */
function retagBlock(el: HTMLElement, tag: string): void {
  const next = createBlockLike(el, tag)
  while (el.firstChild) next.appendChild(el.firstChild)
  el.replaceWith(next)
}

/** 在块内按纯文本字符偏移定位文本节点与节点内偏移（与 textContent 一致） */
function locateTextOffset(
  root: HTMLElement,
  target: number
): { node: Text; offset: number } | null {
  let remaining = target
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  let last: Text | null = null
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const textNode = n as Text
    const len = (textNode.nodeValue || '').length
    if (remaining <= len) return { node: textNode, offset: remaining }
    remaining -= len
    last = textNode
  }
  if (last) return { node: last, offset: (last.nodeValue || '').length }
  return null
}

/** 清理 Range 切分后残留在块内的空行内元素（如被切空仍带空文本节点的 <strong></strong>） */
function cleanupEmptyInline(root: HTMLElement): void {
  const nodes = Array.from(root.querySelectorAll('span, b, strong, i, em, u, s, a, code, sup, sub'))
  for (let i = nodes.length - 1; i >= 0; i--) {
    const node = nodes[i]
    if (node.querySelector('img, video, audio, iframe, br, hr, svg, canvas, input')) continue
    if (!(node.textContent || '').length) node.remove()
  }
}

/**
 * 按局部片段拆分 / 转换单个块（保留行内样式、链接与图片）：
 * - 单段：整块换成目标标签（标签相同则不动）；
 * - 多段：用 Range.extractContents 从前往后按字符偏移切出各段内容，每段复制原块属性
 *   生成新块插在原块之前，剩余部分归最后一段。返回是否发生结构变化。
 */
function applySegmentsToBlock(el: HTMLElement, segments: LocalSegment[]): boolean {
  if (segments.length === 1) {
    const tag = segmentTag(segments[0].type)
    if (el.tagName.toLowerCase() === tag) return false
    retagBlock(el, tag)
    return true
  }
  const anchor = el
  const parent = el.parentNode
  if (!parent) return false
  let consumed = 0
  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i]
    const tag = segmentTag(seg.type)
    if (i === segments.length - 1) {
      // 剩余内容全部归最后一段
      if (hasVisibleContent(el)) retagBlock(el, tag)
      else el.remove()
      break
    }
    const take = seg.end - consumed
    if (take <= 0) continue
    const pos = locateTextOffset(el, take)
    if (!pos) {
      if (hasVisibleContent(el)) retagBlock(el, tag)
      else el.remove()
      break
    }
    const range = document.createRange()
    range.setStart(el, 0)
    range.setEnd(pos.node, pos.offset)
    const fragment = range.extractContents()
    consumed = seg.end
    cleanupEmptyInline(el)
    if (!hasVisibleContent(fragment)) continue
    const next = createBlockLike(el, tag)
    next.appendChild(fragment)
    parent.insertBefore(next, anchor)
  }
  return true
}

/** 按 AI 返回的全局分段依次拆分 / 转换参与排版的块；返回是否发生结构变化 */
function applyAiSegments(input: FormatInput, spans: SegmentSpan[]): boolean {
  let changed = false
  for (const block of input.blocks) {
    if (!block.el.isConnected) continue
    const segments = localizeSegments(block, spans)
    if (!segments.length) continue
    if (applySegmentsToBlock(block.el, segments)) changed = true
  }
  return changed
}

/** AI 排版失败后的确定性兜底：询问是否改用规则「整理段落」 */
function confirmFallbackToReformat(editor: Editor): void {
  editor.windowManager.confirm(
    'AI 排版失败，是否改用规则「整理段落」（清理空段、拆分多行、识别标题与列表）？',
    (state: boolean) => {
      if (state) reformatParagraphs(editor)
    }
  )
}

/** 工具栏「AI 排版」：调用 /ai/segment/ → 按偏移拆 DOM 保留样式（可一步撤销） */
async function runAiFormat(editor: Editor): Promise<void> {
  if (aiFormatting.has(editor)) return
  const input = collectFormatInput(editor.getBody())
  if (!input.blocks.length) {
    notify(editor, 'info', '没有可排版的正文段落')
    return
  }
  if (input.text.length > AI_FORMAT_MAX_INPUT) {
    notify(
      editor,
      'warning',
      `正文较长（约 ${input.text.length} 字），AI 排版仅支持 ${AI_FORMAT_MAX_INPUT} 字以内，请分章节处理或使用「整理段落」`
    )
    return
  }
  aiFormatting.add(editor)
  editor.setProgressState(true)
  notify(editor, 'info', 'AI 正在分析段落结构，请稍候…')
  try {
    const { paragraphs } = await segmentArticle(input.text)
    const spans = sanitizeSegmentSpans(paragraphs, input.text.length)
    if (!spans) throw new Error('返回的分段结果不合法')
    const before = editor.getContent()
    let changed = false
    try {
      editor.undoManager.transact(() => {
        changed = applyAiSegments(input, spans)
      })
    } catch (err) {
      // 拆分途中异常：恢复原正文后再由外层统一提示失败
      if (editor.getContent() !== before) {
        editor.undoManager.transact(() => editor.setContent(before))
      }
      throw err
    }
    editor.nodeChanged()
    editor.focus()
    notify(
      editor,
      changed ? 'success' : 'info',
      changed ? 'AI 排版完成，可撤销（Ctrl+Z）' : 'AI 排版完成，段落结构无明显变化'
    )
  } catch (err) {
    notify(editor, 'error', `AI 排版失败：${err instanceof Error ? err.message : String(err)}`)
    confirmFallbackToReformat(editor)
  } finally {
    editor.setProgressState(false)
    aiFormatting.delete(editor)
  }
}

/** 统计清洗后 HTML 中最长文本块的字数（无块级标签时按整段纯文本计） */
function longestPastedBlockLength(html: string): number {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const blocks = doc.body.querySelectorAll('p, h1, h2, h3, h4, h5, h6')
  let max = 0
  if (blocks.length) {
    blocks.forEach(el => {
      if (el.closest('pre, code')) return
      const len = (el.textContent || '').trim().length
      if (len > max) max = len
    })
  } else {
    max = (doc.body.textContent || '').trim().length
  }
  return max
}

/** 粘贴后检测到单个超长段落时轻提示是否 AI 排版（默认不自动调用，避免阻塞粘贴与消耗额度） */
function maybeSuggestAiFormat(editor: Editor, cleanedHtml: string): void {
  const longest = longestPastedBlockLength(cleanedHtml)
  if (longest <= AI_FORMAT_LONG_PASTE) return
  const now = Date.now()
  if (now - (longPastePromptAt.get(editor) || 0) < 10000) return
  longPastePromptAt.set(editor, now)
  window.setTimeout(() => {
    if (editor.removed || aiFormatting.has(editor)) return
    editor.windowManager.confirm(
      `检测到超长段落（约 ${longest} 字），是否用 AI 排版整理整篇正文的段落与标题？`,
      (state: boolean) => {
        if (state) void runAiFormat(editor)
      }
    )
  }, 60)
}

export function makeTinyMceInit(height = 340, placeholder = '在这里写下文章正文…') {
  return {
    license_key: 'gpl',
    promotion: false,
    branding: false,
    base_url: '/tinymce',
    suffix: '.min',
    height,
    menubar: false,
    statusbar: true,
    // 根块统一为 <p>，并禁止 <div> 进入正文：编辑器载入旧草稿前与粘贴预处理时
    // 会先把 div 包裹拆平为 <p>（并将 div 上的颜色 / 字号 / 对齐等样式下传给子块），
    // 此处作为兜底防止残留 div 进入正文（状态栏出现 div > div > ...）
    forced_root_block: 'p',
    invalid_elements: 'div',
    plugins: 'lists link code table image preview fullscreen',
    toolbar:
      'undo redo | blocks fontsize | bold italic underline forecolor | bullist numlist | link image table | reformat docximport aiformat | code preview fullscreen',
    // TinyMCE 7 默认 block 下拉不含代码块；显式补充「预格式化」(pre)，
    // 选中代码行后选它即可转为 <pre>，保存后渲染端 shiki 接管高亮
    block_formats:
      '正文=p; 标题 1=h1; 标题 2=h2; 标题 3=h3; 标题 4=h4; 预格式化=pre; 引用=blockquote',
    // 写文章弹窗宽度有限：工具栏按钮换行展示，避免颜色 / 全屏被收进「…」溢出菜单
    toolbar_mode: 'wrap',
    // 字号下拉：统一 px（与站内排版单位一致），不使用 Word 的 pt
    fontsize_formats: '12px 14px 16px 18px 20px 24px 32px',
    placeholder,
    // 根相对 URL（/media/...、/images/...）原样保存，不转成 http://域名 绝对地址，换域名不坏图
    convert_urls: false,
    // 粘贴 / 拖拽图片自动上传（默认即 true，显式声明意图），配合下面的 handler 替代 base64 内嵌
    automatic_uploads: true,
    images_upload_handler: imagesUploadHandler,
    // 粘贴预处理：拆平多层 div 包裹、拆分段内 <br>、识别 Word 标题与列表，
    // 整理列表嵌套（重复标记剥离 / 空壳 li 提升 / 相邻列表合并）；
    // 保守识别多级编号标题（1.1 + 整段加粗 + 短句无句末标点，代码特征段落跳过）；
    // 剥离 Word 特征（mso-* / 字体 / 命名颜色）并清理空段；保留作者主动设置的
    // hex / rgb 颜色、px 字号、对齐与背景。
    // Word 粘贴的代码是带 color:blue 等命名色的段落，渲染端会再做清理与夜间亮度自适应。
    // 清洗后仍有单个超长段落（> 500 字）时延迟轻提示是否使用 AI 排版（默认不自动调用）。
    paste_preprocess: (editor: Editor, args: { content: string }) => {
      const cleaned = preparePastedHtml(args.content)
      args.content = cleaned
      maybeSuggestAiFormat(editor, cleaned)
    },
    // 自定义工具栏按钮（写文章弹窗 / 文章编辑页 / 关于页共用）
    setup: (editor: Editor) => {
      editor.ui.registry.addButton('reformat', {
        text: '整理段落',
        tooltip: '重新整理段落：清理空段、拆平分段、识别标题与列表',
        onAction: () => reformatParagraphs(editor)
      })
      editor.ui.registry.addButton('docximport', {
        text: '导入 Word',
        tooltip:
          '导入 Word .docx 文档（文字与图片一起带入，自动识别标题 / 编号 / 代码块，图片上传到草稿区）',
        onAction: () => pickAndImportDocx(editor)
      })
      editor.ui.registry.addButton('aiformat', {
        text: 'AI 排版',
        tooltip: '用 AI 对正文做语义分段并识别小标题（按偏移拆分原段落，保留行内样式，可一步撤销）',
        onAction: () => void runAiFormat(editor)
      })
      editor.on('init', () => bindClipboardImagePaste(editor))
    },
    // 编辑区 body 挂上 .prose：让注入的文章排版样式（与详情页同一份 article.css）生效
    body_class: 'prose',
    content_style: [
      /* TinyMCE iframe 拿不到主文档的 CSS 变量，这里显式补齐（值同步自 styles/theme.css 的 @theme 白天配色） */
      ':root{--color-primary:#334f52;--color-secondary:#7b888e;--color-brand-secondary:#1fc9e7;--color-brand:#35bfab;}',
      'body{font-family:ui-sans-serif,system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.8;color:#1f2d3d;margin:12px;background:#fff;}',
      // article.css 的 .prose 带 overflow:hidden（阅读页容器用），编辑器 body 上需豁免，否则内容区无法滚动
      'body.prose{overflow:visible;}',
      articleCss,
      // TinyMCE skin 自带 .mce-content-body:not([dir="rtl"]) blockquote 灰色左边框（特异性 0,2,1），
      // 用同级选择器压回去，保持与阅读页一致的品牌色
      'body.mce-content-body.prose blockquote{border-left:3px solid var(--color-brand);}'
    ].join('\n'),
    skin: 'oxide'
  }
}
