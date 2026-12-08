/**
 * 正文纯文本工具：摘要生成与非空校验。
 *
 * 文章存储已迁移到服务端（Article 表），本模块只保留与渲染无关的文本提取逻辑，
 * 供发布 / 编辑表单做「正文是否为空」校验（摘要由后端统一生成）。
 */

/** 富文本 HTML → 纯文本 */
export function htmlToPlainText(html: string): string {
  if (!html) return ''
  const holder = document.createElement('div')
  holder.innerHTML = html
  return (holder.textContent || '').replace(/\s+/g, ' ').trim()
}

/** Markdown 源码 → 纯文本（不做完整解析，仅剥离常见标记） */
export function markdownToPlainText(md: string): string {
  if (!md) return ''
  return md
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\$\$[\s\S]*?\$\$/g, ' ')
    .replace(/\$([^$\n]+)\$/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^#{1,6}\s*/gm, '')
    .replace(/^\s*(?:[-*+]|\d+\.|>)\s+/gm, '')
    .replace(/[*_~]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/** 按正文格式提取纯文本 */
export function articlePlainText(content: string, format: 'html' | 'markdown' = 'html'): string {
  return format === 'markdown' ? markdownToPlainText(content) : htmlToPlainText(content)
}
