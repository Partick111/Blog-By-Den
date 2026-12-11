/** 文章状态：草稿不对外展示，发布后才公开 */
export type ArticleStatus = 'draft' | 'published'

/** 博客文章摘要（列表 / 卡片使用） */
export interface BlogIndexItem {
  slug: string
  title?: string
  date?: string
  cover?: string
  summary?: string
  tags?: string[]
  categories?: string[]
  /** 文章状态（列表接口返回；缺省视为已发布） */
  status?: ArticleStatus
  /** 更新时间（列表接口返回，草稿管理展示用） */
  updated_at?: string
  /** 浏览量（由统计接口填充；获取失败时缺省，列表不展示统计） */
  views?: number
  /** 点赞数（由统计接口填充；获取失败时缺省，列表不展示统计） */
  likes?: number
}

/** 文章正文配置（详情页） */
export interface BlogConfig {
  title?: string
  date?: string
  language?: string
  tags?: string[]
  categories?: string[]
  in_feed?: boolean
  summary?: string
  keywords?: string[]
  authors?: string[]
  cover?: string
  [key: string]: unknown
}

/** 文章详情（正文 + 元信息 + TOC） */
export interface BlogPost {
  slug: string
  config?: BlogConfig
  html: string
  toc: TocItem[]
  /** 原始正文（Markdown 源码或未增强的 HTML 原文），供编辑页载入；mock 数据源仅提供 Markdown */
  raw?: string
  /** 正文格式；缺省视为 markdown（内置演示数据） */
  format?: 'html' | 'markdown'
}

/** 目录条目 */
export interface TocItem {
  id: string
  level: number
  text: string
}

/** 分类（文章列表页分组） */
export interface Category {
  slug: string
  name?: string
  count?: number
}

/** 站点主题色 */
export interface SiteTheme {
  colorBrand: string
  colorPrimary: string
  colorSecondary: string
  colorBrandSecondary: string
  colorBg: string
  colorBorder: string
  colorCard: string
  colorArticle: string
}

/** 站点内容配置（迁移自蓝本 site-content.json） */
export interface SiteContent {
  meta: { title: string; description: string; username: string }
  theme: SiteTheme
  backgroundColors: string[]
  artImages: { id: string; url: string }[]
  currentArtImageId: string
  backgroundImages: { id: string; url: string }[]
  currentBackgroundImageId: string
  socialButtons: SocialButtonConfig[]
  clockShowSeconds: boolean
  summaryInContent: boolean
  enableCategories: boolean
  enableChristmas: boolean
  beian: { text?: string; link?: string }
  [key: string]: unknown
}

/** 社交按钮配置 */
export interface SocialButtonConfig {
  id: string
  type:
    | 'github'
    | 'juejin'
    | 'email'
    | 'link'
    | 'wechat'
    | 'x'
    | 'tg'
    | 'bilibili'
    | 'zhihu'
    | 'weibo'
    | string
  value: string
  label?: string
  order: number
}
