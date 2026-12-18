/**
 * blog.ts —— 文章数据接口（服务端 Article 表为唯一数据源）
 *
 * 契约（见 blog_terminal/blog/views.py）：
 * - 列表：GET  /blogs/?q=关键词（关键词由数据库检索）
 * - 详情：GET  /blogs/<slug>/（config + content + format，渲染在前端完成）
 * - 发布：POST /blogs/            仅博主
 * - 编辑：PUT  /blogs/<slug>/     仅博主
 * - 删除：DELETE /blogs/<slug>/   仅博主
 *
 * 内容只来自后端：接口失败（网络异常 / 404 / 403）如实抛错，不做本地降级，
 * 避免掩盖权限或数据问题；页面由调用方展示错误态。
 */
import { API_BASE, request } from './client'
import { readStoredToken } from '@/utils/auth-storage'
import { renderMarkdown, enhanceHtmlContent } from '@/utils/markdown'
import type { ArticleStatus, BlogIndexItem, BlogPost, BlogConfig, Category } from '@/types/blog'

/** 详情接口响应（config 与前端 BlogConfig 对齐） */
interface ArticlePayload {
  slug: string
  config: BlogConfig
  content: string
  format: 'html' | 'markdown'
}

async function apiGetBlogIndex(keyword: string): Promise<BlogIndexItem[]> {
  const data = await request<BlogIndexItem[]>({
    url: '/blogs/',
    method: 'GET',
    params: keyword ? { q: keyword } : undefined
  })
  return Array.isArray(data) ? data : []
}

async function apiGetBlogDetail(slug: string): Promise<BlogPost> {
  const data = await request<ArticlePayload>({ url: `/blogs/${slug}/` })
  const format = data.format ?? 'html'
  if (format === 'markdown') {
    const { html, toc } = await renderMarkdown(data.content)
    return { slug, config: data.config, html, toc, raw: data.content, format }
  }
  // 富文本：增强渲染（高亮 / 公式 / 锚点）前保留原始 HTML 供编辑页载入
  const { html, toc } = await enhanceHtmlContent(data.content)
  return { slug, config: data.config, html, toc, raw: data.content, format }
}

/* ============ 写操作（仅博主，凭证与权限均由后端校验） ============ */

export type ArticleFormat = 'html' | 'markdown'

/** 发布 / 编辑入参：category 为单个分类 slug（对应 categories[0]） */
export interface ArticleWriteInput {
  title: string
  category: string
  content: string
  format?: ArticleFormat
  /** 文章状态：draft 存草稿（不对外展示）、published 发布；缺省 published */
  status?: ArticleStatus
  /** 发布日期 YYYY-MM-DD；编辑时缺省保留原值，发布时缺省取当天 */
  date?: string
  summary?: string
  cover?: string
  tags?: string[]
}

/** 发布文章（返回创建后的详情，slug 由后端生成） */
export function createArticle(input: ArticleWriteInput) {
  return request<ArticlePayload>({
    url: '/blogs/',
    method: 'POST',
    data: input,
    timeout: 30000
  })
}

/** 编辑文章（全量提交 title / category / content） */
export function updateArticle(slug: string, input: ArticleWriteInput) {
  return request<ArticlePayload>({
    url: `/blogs/${slug}/`,
    method: 'PUT',
    data: input,
    timeout: 30000
  })
}

/** 删除文章（物理删除，不可恢复） */
export function deleteArticle(slug: string) {
  return request<{ ok: boolean; slug: string }>({
    url: `/blogs/${slug}/`,
    method: 'DELETE',
    timeout: 20000
  })
}

/** 草稿列表（仅博主）：按更新时间倒序 */
export async function getDraftList(): Promise<BlogIndexItem[]> {
  const data = await request<BlogIndexItem[]>({
    url: '/blogs/',
    method: 'GET',
    params: { status: 'draft' }
  })
  return Array.isArray(data) ? data : []
}

/** 已发布文章列表（仅博主，文章管理弹窗用）：按发布日期倒序 */
export async function getPublishedList(): Promise<BlogIndexItem[]> {
  const data = await request<BlogIndexItem[]>({
    url: '/blogs/',
    method: 'GET',
    params: { status: 'published', limit: 200 }
  })
  return Array.isArray(data) ? data : []
}

/** 发布草稿（仅博主）：status → published，返回发布后的详情 */
export function publishArticle(slug: string) {
  return request<ArticlePayload>({
    url: `/blogs/${slug}/publish/`,
    method: 'POST',
    timeout: 30000
  })
}

/** 图片 MIME → 扩展名（粘贴的剪贴板图片可能没有可用文件名） */
function imageExtFromMime(mime: string): string {
  const map: Record<string, string> = {
    'image/jpeg': 'jpg',
    'image/png': 'png',
    'image/webp': 'webp',
    'image/gif': 'gif'
  }
  return map[mime] ?? 'png'
}

/**
 * 上传编辑器插图（文章正文 / 关于页，multipart + JWT，仅博主）；
 * 成功返回图片 URL（/media/blogs/...，根相对路径，换域名不坏图），
 * 由 TinyMCE 的 images_upload_handler 在粘贴 / 拖拽 / 本地选图时自动调用，
 * 避免图片被转成 base64 内嵌进正文、撑大数据库。
 * file 收 Blob（TinyMCE 给的是 Blob）；filename 缺扩展名时按 MIME 兜底。
 */
export async function uploadArticleImage(file: Blob, filename?: string): Promise<string> {
  const form = new FormData()
  const hasExt = !!filename && /\.(jpe?g|png|webp|gif)$/i.test(filename)
  form.append('file', file, hasExt ? filename : `image.${imageExtFromMime(file.type)}`)
  const token = readStoredToken()
  let res: Response
  try {
    res = await fetch(`${API_BASE}/blogs/upload/`, {
      method: 'POST',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form
    })
  } catch {
    throw new Error('后端不可达，请确认服务已启动')
  }
  const data = (await res.json().catch(() => null)) as {
    ok?: boolean
    detail?: string
    image?: { url?: string }
  } | null
  if (res.ok && data?.ok && data.image?.url) return data.image.url
  throw new Error(data?.detail ?? `HTTP ${res.status}`)
}

/**
 * 导入 Word .docx（仅博主，multipart + JWT）：后端 mammoth 解析为语义 HTML，
 * 内嵌图片已写入 /media/blogs/_drafts/ 并替换为草稿区 URL；
 * 返回 { html, warnings }，调用方再经 preparePastedHtml 清洗后插入编辑器。
 */
export async function importDocxToHtml(file: File): Promise<{ html: string; warnings: string[] }> {
  const form = new FormData()
  form.append('file', file, file.name || 'document.docx')
  const token = readStoredToken()
  let res: Response
  try {
    res = await fetch(`${API_BASE}/blogs/import-docx/`, {
      method: 'POST',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form
    })
  } catch {
    throw new Error('后端不可达，请确认服务已启动')
  }
  const data = (await res.json().catch(() => null)) as {
    ok?: boolean
    detail?: string
    html?: string
    warnings?: string[]
  } | null
  if (res.ok && data?.ok && typeof data.html === 'string') {
    return { html: data.html, warnings: Array.isArray(data.warnings) ? data.warnings : [] }
  }
  throw new Error(data?.detail ?? `HTTP ${res.status}`)
}

/* ============ 对外统一接口 ============ */

/** 文章列表（可选关键词，匹配标题 / 摘要 / slug；由后端数据库检索） */
export function getBlogIndex(keyword = ''): Promise<BlogIndexItem[]> {
  return apiGetBlogIndex(keyword.trim())
}

/** 文章详情（Markdown / 富文本统一渲染为 HTML + TOC） */
export function getBlogDetail(slug: string): Promise<BlogPost> {
  return apiGetBlogDetail(slug)
}

/** 分类列表（发布 / 编辑表单下拉用） */
export function getCategories(): Promise<Category[]> {
  return request<Category[]>({ url: '/categories/', method: 'GET' })
}
