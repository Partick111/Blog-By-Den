/**
 * blog.ts —— 文章数据接口（服务端 Article 表为唯一数据源）
 *
 * 契约（见 blog_terminal/blog/views.py）：
 * - 列表：GET  /blogs/?q=关键词（关键词由数据库检索，不再前端过滤）
 * - 详情：GET  /blogs/<slug>/（config + content + format，Markdown/HTML 渲染在前端完成）
 * - 发布：POST /blogs/            仅博主
 * - 编辑：PUT  /blogs/<slug>/     仅博主
 * - 删除：DELETE /blogs/<slug>/   仅博主
 *
 * 内容来源：默认走 API；VITE_CONTENT_SOURCE=local 时使用内置 mock（纯离线演示）。
 * 后端不可用（网络错误）时读接口回退 mock，保证博客不会整页空白；
 * 后端有响应（如 404 / 403）则如实抛出，不做降级，避免掩盖权限或数据问题。
 */
import { request } from './client'
import { renderMarkdown, enhanceHtmlContent } from '@/utils/markdown'
import type { BlogIndexItem, BlogPost, BlogConfig, Category, About } from '@/types/blog'

const SOURCE: 'local' | 'api' = (import.meta.env.VITE_CONTENT_SOURCE as 'local' | 'api') ?? 'api'

/* ============ 内置演示数据（离线兜底，与 import_mock_articles 命令同源） ============ */
import blogIndexJson from '@/mocks/blog-index.json'
import categoriesJson from '@/mocks/categories.json'
import aboutJson from '@/mocks/about.json'

const postFiles = import.meta.glob('../mocks/posts/*.md', {
  query: '?raw',
  import: 'default',
  eager: true
}) as Record<string, string>

function mockGetBlogIndex(): BlogIndexItem[] {
  const list = (blogIndexJson as { list: BlogIndexItem[] }).list
  return [...list].sort((a, b) => (b.date || '').localeCompare(a.date || ''))
}

/** mock 兜底检索：与后端口径一致（标题 / 摘要 / slug，大小写不敏感） */
function mockSearch(keyword: string): BlogIndexItem[] {
  const list = mockGetBlogIndex()
  const kw = keyword.trim().toLowerCase()
  if (!kw) return list
  return list.filter(
    item =>
      (item.title || '').toLowerCase().includes(kw) ||
      (item.summary || '').toLowerCase().includes(kw) ||
      item.slug.toLowerCase().includes(kw)
  )
}

async function mockGetBlogDetail(slug: string): Promise<BlogPost> {
  const fileKey = Object.keys(postFiles).find(
    k => k.endsWith(`/${slug}.md`) || k.endsWith(`${slug}.md`)
  )
  const markdown = fileKey ? postFiles[fileKey] : '# 404\n\n未找到该文章。'
  const { html, toc } = await renderMarkdown(markdown)
  const meta = mockGetBlogIndex().find(item => item.slug === slug)
  const config: BlogConfig = (meta || {}) as BlogConfig
  // raw 保留 Markdown 源码，供博主编辑页载入
  return { slug, config, html, toc, raw: markdown, format: 'markdown' }
}

/* ============ API 数据源 ============ */

/** 详情接口响应（config 与前端 BlogConfig 对齐） */
interface ArticlePayload {
  slug: string
  config: BlogConfig
  content: string
  format: 'html' | 'markdown'
}

async function apiGetBlogIndex(keyword: string): Promise<BlogIndexItem[]> {
  return request<BlogIndexItem[]>({
    url: '/blogs/',
    method: 'GET',
    params: keyword ? { q: keyword } : undefined
  })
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

async function apiGetCategories(): Promise<Category[]> {
  return request<Category[]>({ url: '/categories/', method: 'GET' })
}

async function apiGetAbout(): Promise<About> {
  return request<About>({ url: '/about/list.json' })
}

/** 是否为「后端不可达」类错误（有 response 说明服务端已应答，不应降级） */
function isNetworkError(e: unknown): boolean {
  return !(e as { response?: unknown } | null)?.response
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
export async function getBlogIndex(keyword = ''): Promise<BlogIndexItem[]> {
  const q = keyword.trim()
  if (SOURCE === 'local') return mockSearch(q)
  try {
    return await apiGetBlogIndex(q)
  } catch (e) {
    if (isNetworkError(e)) return mockSearch(q)
    throw e
  }
}

/** 文章详情（Markdown / 富文本统一渲染为 HTML + TOC） */
export async function getBlogDetail(slug: string): Promise<BlogPost> {
  if (SOURCE === 'local') return mockGetBlogDetail(slug)
  try {
    return await apiGetBlogDetail(slug)
  } catch (e) {
    if (isNetworkError(e)) return mockGetBlogDetail(slug)
    throw e
  }
}

export async function getCategories(): Promise<Category[]> {
  return SOURCE === 'api' ? apiGetCategories() : (categoriesJson as Category[])
}

export async function getAbout(): Promise<About> {
  return SOURCE === 'api' ? apiGetAbout() : (aboutJson as About)
}
