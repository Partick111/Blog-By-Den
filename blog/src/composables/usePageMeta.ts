import { toValue, watch, type MaybeRefOrGetter } from 'vue'

/** 站点标题（与 index.html / 分享预渲染页保持一致） */
export const SITE_TITLE = 'Partick'
/** 站点默认标题与描述（与 index.html 一致） */
export const DEFAULT_TITLE = "Patrick'sBlog"
export const DEFAULT_DESCRIPTION =
  'Patrick 的个人博客：记录全栈开发、AI 应用实践与视频剪辑的学习笔记。'
/**
 * 站点对外地址（canonical / OG / JSON-LD 绝对 URL 用）：
 * 正式域名确定后在前端 .env 填 VITE_SITE_URL=https://blog.example.com 即生效；
 * 未设置时 absoluteSiteUrl 原样返回站内相对路径（占位，不阻塞上线）。
 */
export const SITE_URL = String(import.meta.env.VITE_SITE_URL || '')
  .trim()
  .replace(/\/+$/, '')

export interface PageMeta {
  /** 页面标题（不含站点后缀，自动拼成「标题 - Partick」） */
  title?: string
  description?: string
  /** 分享图（站内路径或绝对地址） */
  image?: string
  /** og:type：website（默认）| article */
  type?: string
  /** 页面路径（如 /blog/xxx）或绝对地址 */
  url?: string
  /** JSON-LD 结构化数据（缺省 / null 时移除） */
  jsonLd?: Record<string, unknown> | null
}

/** 站内路径拼成绝对地址：未配置 VITE_SITE_URL 时原样返回相对路径 */
export function absoluteSiteUrl(value?: string): string {
  const raw = (value || '').trim()
  if (!raw) return ''
  if (/^https?:\/\//i.test(raw)) return raw
  const path = raw.startsWith('/') ? raw : `/${raw}`
  return SITE_URL ? `${SITE_URL}${path}` : path
}

function setMeta(attr: 'name' | 'property', key: string, content: string | null) {
  let el = document.head.querySelector<HTMLMetaElement>(`meta[${attr}="${key}"]`)
  if (content === null) {
    el?.remove()
    return
  }
  if (!el) {
    el = document.createElement('meta')
    el.setAttribute(attr, key)
    document.head.appendChild(el)
  }
  el.setAttribute('content', content)
}

function setCanonical(href: string | null) {
  let el = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]')
  if (href === null) {
    el?.remove()
    return
  }
  if (!el) {
    el = document.createElement('link')
    el.setAttribute('rel', 'canonical')
    document.head.appendChild(el)
  }
  el.setAttribute('href', href)
}

function setJsonLd(data: Record<string, unknown> | null | undefined) {
  const existing = document.head.querySelector<HTMLScriptElement>('script#page-jsonld')
  if (!data) {
    existing?.remove()
    return
  }
  const el = existing ?? document.createElement('script')
  if (!existing) {
    el.id = 'page-jsonld'
    el.type = 'application/ld+json'
    document.head.appendChild(el)
  }
  el.textContent = JSON.stringify(data)
}

/** 设置 document.title：「标题 - Partick」；标题为空时回退站点默认标题 */
export function setDocumentTitle(title?: string) {
  const pageTitle = (title || '').trim()
  document.title = pageTitle ? `${pageTitle} - ${SITE_TITLE}` : DEFAULT_TITLE
}

/** 应用页面元信息：title / description / Open Graph / Twitter Card / canonical / JSON-LD */
export function applyPageMeta(meta: PageMeta) {
  const pageTitle = (meta.title || '').trim()
  const description = (meta.description || '').trim() || DEFAULT_DESCRIPTION
  const pageUrl = absoluteSiteUrl(meta.url)
  const image = absoluteSiteUrl(meta.image)

  setDocumentTitle(pageTitle)
  setMeta('name', 'description', description)
  setMeta('property', 'og:site_name', SITE_TITLE)
  setMeta('property', 'og:title', pageTitle || DEFAULT_TITLE)
  setMeta('property', 'og:description', description)
  setMeta('property', 'og:type', (meta.type || '').trim() || 'website')
  setMeta('property', 'og:url', pageUrl || null)
  setMeta('property', 'og:image', image || null)
  setMeta('name', 'twitter:card', image ? 'summary_large_image' : 'summary')
  setMeta('name', 'twitter:title', pageTitle || DEFAULT_TITLE)
  setMeta('name', 'twitter:description', description)
  setMeta('name', 'twitter:image', image || null)
  setCanonical(pageUrl || null)
  setJsonLd(meta.jsonLd ?? null)
}

/**
 * 恢复站点默认元信息：路由切换时由 router.afterEach 统一调用，
 * 清除上一页残留的动态 OG / Twitter / canonical / JSON-LD（避免旧页面残留）
 */
export function resetPageMeta() {
  setDocumentTitle()
  setMeta('name', 'description', DEFAULT_DESCRIPTION)
  for (const key of ['og:title', 'og:description', 'og:type', 'og:url', 'og:image']) {
    setMeta('property', key, null)
  }
  for (const key of ['twitter:card', 'twitter:title', 'twitter:description', 'twitter:image']) {
    setMeta('name', key, null)
  }
  setCanonical(null)
  setJsonLd(null)
}

/**
 * 页面元信息组合式函数：响应式 / getter 数据变化时自动同步 head
 *
 * 不在 onUnmounted 里恢复默认：卸载旧组件的时机与下一路由 afterEach 存在竞争，
 * 统一由 router.afterEach 先 resetPageMeta，再由目标页组件 setup 时覆盖为页面专属元信息。
 */
export function usePageMeta(source: MaybeRefOrGetter<PageMeta | null | undefined>): void {
  watch(
    () => toValue(source),
    meta => {
      if (meta) applyPageMeta(meta)
    },
    { immediate: true }
  )
}
