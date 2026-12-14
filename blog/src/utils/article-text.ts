/**
 * 正文纯文本工具：仅用于表单非空校验与 AI 摘要输入。
 *
 * RAG 索引已改为后端从数据库原文结构化提取（blog_terminal/blog/article_text.py），
 * 前端不再做富文本 / Markdown 转纯文本供索引使用（摘要由后端统一生成）。
 */

/** 富文本 HTML → 纯文本 */
export function htmlToPlainText(html: string): string {
  if (!html) return ''
  const holder = document.createElement('div')
  holder.innerHTML = html
  return (holder.textContent || '').replace(/\s+/g, ' ').trim()
}
