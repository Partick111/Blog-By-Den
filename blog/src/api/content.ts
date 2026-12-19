/**
 * 站点内容接口：我的项目 / 生活记录 / 分享链接 / 关于页。
 *
 * 契约（见 blog_terminal/blog/content.py）：
 * - 读接口对游客开放；写接口仅博主（JWT + is_superuser，由后端校验）；
 * - 失败如实抛错（错误文案取后端 detail），不做本地降级；
 * - 列表顺序由后端保证：项目（sort_order）、生活记录（-date, -id）、分享链接（sort_order）。
 */
import { isAxiosError } from 'axios'
import { API_BASE, request } from './client'
import { readStoredToken } from '@/utils/auth-storage'
import type {
  AboutContent,
  LifeRecord,
  LifeRecordInput,
  Project,
  ProjectInput,
  ShareLink,
  ShareLinkInput
} from '@/types/content'

/** 从接口错误中提取可展示文案（优先取后端 { detail }，否则回退通用文案） */
export function contentErrorMessage(e: unknown, fallback: string): string {
  if (isAxiosError(e)) {
    const detail = (e.response?.data as { detail?: string } | undefined)?.detail
    if (detail) return detail
  }
  return e instanceof Error && e.message ? e.message : fallback
}

/* -------------------- 我的项目 -------------------- */

/** 项目列表（顺序即展示顺序） */
export function getProjects() {
  return request<Project[]>({ url: '/projects/' })
}

/** 新增项目（排最前，返回创建后的对象） */
export function createProject(input: ProjectInput) {
  return request<Project>({ url: '/projects/', method: 'POST', data: input })
}

/** 编辑项目 */
export function updateProject(id: number, input: ProjectInput) {
  return request<Project>({ url: `/projects/${id}/`, method: 'PUT', data: input })
}

/** 删除项目（物理删除） */
export function deleteProject(id: number) {
  return request<{ ok: boolean; id: number }>({ url: `/projects/${id}/`, method: 'DELETE' })
}

/* -------------------- 生活记录 -------------------- */

/** 生活记录列表（按日期倒序） */
export function getLifeRecords() {
  return request<LifeRecord[]>({ url: '/life/' })
}

/** 新增记录 */
export function createLifeRecord(input: LifeRecordInput) {
  return request<LifeRecord>({ url: '/life/', method: 'POST', data: input })
}

/** 编辑记录 */
export function updateLifeRecord(id: number, input: LifeRecordInput) {
  return request<LifeRecord>({ url: `/life/${id}/`, method: 'PUT', data: input })
}

/** 删除记录（物理删除） */
export function deleteLifeRecord(id: number) {
  return request<{ ok: boolean; id: number }>({ url: `/life/${id}/`, method: 'DELETE' })
}

/** 上传成功后的生活记录配图：url 为原图（保存到 images / 大图预览），thumb 为缩略图（空串回退原图） */
export interface LifeUploadedImage {
  url: string
  thumb: string
}

/**
 * 上传生活记录配图（multipart + JWT，仅博主）；
 * 服务端存原图并生成缩略图（见 blog_terminal/blog/uploads.py），返回原图 URL 与缩略图 URL；
 * 原图 URL 留在记录的 images 数组中随记录保存。
 */
export async function uploadLifeImage(file: File): Promise<LifeUploadedImage> {
  const form = new FormData()
  form.append('file', file, file.name)
  const token = readStoredToken()
  let res: Response
  try {
    res = await fetch(`${API_BASE}/life/upload/`, {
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
    image?: { url?: string; thumb?: string }
  } | null
  if (res.ok && data?.ok && data.image?.url) {
    return {
      url: data.image.url,
      thumb: typeof data.image.thumb === 'string' ? data.image.thumb : ''
    }
  }
  throw new Error(data?.detail ?? `HTTP ${res.status}`)
}

/**
 * 清理未被任何记录引用的生活记录配图（原图 + 缩略图，仅博主）。
 * 用于弹窗内移除刚上传的图 / 取消未保存时即时回收；服务端只删不被任何记录引用的
 * media/life/ 文件（重复调用幂等），请求失败静默忽略，残留由 cleanup_orphan_life_images 兜底。
 */
export async function cleanupLifeImages(images: string[]): Promise<void> {
  if (!images.length) return
  try {
    await request<{ ok: boolean; deleted: string[] }>({
      url: '/life/cleanup/',
      method: 'POST',
      data: { images }
    })
  } catch {
    // 静默忽略：不打断弹窗关闭 / 移除交互
  }
}

/* -------------------- 分享链接 -------------------- */

/** 分享链接列表 */
export function getShareLinks() {
  return request<ShareLink[]>({ url: '/share/' })
}

/** 新增链接（追加末尾） */
export function createShareLink(input: ShareLinkInput) {
  return request<ShareLink>({ url: '/share/', method: 'POST', data: input })
}

/** 删除链接（物理删除） */
export function deleteShareLink(id: number) {
  return request<{ ok: boolean; id: number }>({ url: `/share/${id}/`, method: 'DELETE' })
}

/* -------------------- 关于页（单例） -------------------- */

/** 关于页内容 */
export function getAboutContent() {
  return request<AboutContent>({ url: '/about/' })
}

/** 保存关于页内容（仅博主） */
export function updateAboutContent(input: AboutContent) {
  return request<AboutContent>({ url: '/about/', method: 'PUT', data: input })
}
