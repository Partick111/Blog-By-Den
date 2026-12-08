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
import { request } from './client'
import { renderMarkdown, enhanceHtmlContent } from '@/utils/markdown'
import type { BlogIndexItem, BlogPost, BlogConfig, Category, About } from '@/types/blog'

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

/** 关于页数据（服务端 about 接口） */
export function getAbout(): Promise<About> {
  return request<About>({ url: '/about/list.json', method: 'GET' })
}
