/**
 * 站点内容类型（服务端存储）：我的项目 / 生活记录 / 分享链接 / 关于页。
 *
 * 字段与后端 blog_terminal/blog/serializers.py 对应序列化器一致：
 * - Project / LifeRecord / ShareLink 的 id 为数据库主键（number）；
 * - 生活记录 date 以 YYYY-MM-DD 字符串收发；
 * - 关于页为单例 { title, html }。
 */

/** 我的项目（列表顺序即展示顺序） */
export interface Project {
  id: number
  name: string
  description: string
  /** 技术栈标签 */
  tags: string[]
  /** 项目地址（外链，可选；空串表示不展示访问按钮） */
  url: string
}

/** 新增 / 编辑项目的表单输入 */
export interface ProjectInput {
  name: string
  description: string
  tags: string[]
  url?: string
}

/** 生活记录（按日期倒序） */
export interface LifeRecord {
  id: number
  /** 记录日期（YYYY-MM-DD） */
  date: string
  title: string
  content: string
  /** 心情 emoji（可选） */
  mood?: string
  /** 配图（可选，public/images/ 下的路径） */
  images?: string[]
}

/** 新增 / 编辑生活记录的表单输入 */
export interface LifeRecordInput {
  date: string
  title: string
  content: string
  mood?: string
  images?: string[]
}

/** 推荐分享链接（新增追加末尾） */
export interface ShareLink {
  id: number
  name: string
  url: string
  description: string
}

/** 新增分享链接的表单输入 */
export interface ShareLinkInput {
  name: string
  url: string
  description: string
}

/** 关于页内容（单例，富文本 HTML） */
export interface AboutContent {
  title: string
  html: string
}
