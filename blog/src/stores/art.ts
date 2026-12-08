/**
 * 照片墙图片库（Pinia store）。
 *
 * 与音乐库（stores/music.ts）同模式，全部走后端：
 * - 列表：GET /api/art/（文件存 MEDIA_ROOT/art/，公开）
 * - 上传：POST /api/art/upload/（仅博主，multipart + JWT）
 * - 删除：DELETE /api/art/<filename>/（仅博主）
 * - 首页封面：GET /api/art/cover/ 公开读取，PUT 仅博主设置
 * 展示方：首页 ArtWallModal 将服务端图与 site-content 内置图合并渲染；
 * HomeView 的 art 卡片优先展示 coverUrl，为空时回退内置配置。
 */
import { ref } from 'vue'
import { defineStore } from 'pinia'
import { API_BASE, apiErrorMessage, request } from '@/api/client'
import { readStoredToken } from '@/utils/auth-storage'

/** 单张照片（由后端 GET /api/art/ 返回） */
export interface ArtImage {
  /** 文件名（照片墙目录下，唯一标识） */
  file: string
  /** 访问路径（/media/art/文件名，生产由 Nginx alias 提供） */
  url: string
  /** 缩略图路径（服务端生成的压缩版，列表展示用；空串表示无缩略图，回退原图） */
  thumb?: string
}

/** 校验单张照片形状，过滤损坏项 */
function sanitizeImage(input: unknown): ArtImage | null {
  if (!input || typeof input !== 'object') return null
  const item = input as Partial<ArtImage>
  if (typeof item.file !== 'string' || typeof item.url !== 'string') return null
  return {
    file: item.file,
    url: item.url,
    thumb: typeof item.thumb === 'string' ? item.thumb : ''
  }
}

export const useArtStore = defineStore('art', () => {
  const images = ref<ArtImage[]>([])
  const loading = ref(false)
  /** 列表加载错误（后端不可达等） */
  const loadError = ref('')
  /** 首页封面地址（后端单例；空串表示未设置，前端回退 site-content 默认） */
  const coverUrl = ref('')

  /** 从后端拉取照片墙列表（GET /api/art/，公开接口） */
  async function load() {
    loading.value = true
    loadError.value = ''
    try {
      const data = await request<unknown>({ url: '/art/', method: 'GET' })
      images.value = Array.isArray(data)
        ? data.map(sanitizeImage).filter((t): t is ArtImage => t !== null)
        : []
    } catch (e) {
      loadError.value = e instanceof Error ? e.message : '照片墙加载失败'
      images.value = []
    } finally {
      loading.value = false
    }
  }

  /** 上传结果：失败时携带可直接展示的原因 */
  type UploadOutcome = { ok: true } | { ok: false; error: string }

  /**
   * 后端上传（multipart + JWT）：成功返回 ok；网络不可达 / 401 / 403 / 413 等
   * 均返回可直接展示的原因。权限始终由后端校验。
   */
  async function uploadViaApi(file: File): Promise<UploadOutcome> {
    const form = new FormData()
    form.append('file', file, file.name)
    const token = readStoredToken()
    let res: Response
    try {
      res = await fetch(`${API_BASE}/art/upload/`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form
      })
    } catch {
      return { ok: false, error: '后端不可达，请确认服务已启动' }
    }
    const data = (await res.json().catch(() => null)) as {
      ok?: boolean
      detail?: string
      error?: string
    } | null
    if (res.ok && data?.ok) return { ok: true }
    return { ok: false, error: data?.detail ?? data?.error ?? `HTTP ${res.status}` }
  }

  /** 批量上传：逐张提交，有成功则刷新列表 */
  async function uploadImages(files: File[]): Promise<{ uploaded: number; failed: string[] }> {
    const failed: string[] = []
    let uploaded = 0
    for (const file of files) {
      const result = await uploadViaApi(file)
      if (result.ok) uploaded++
      else failed.push(`${file.name}：${result.error}`)
    }
    if (uploaded > 0) await load()
    return { uploaded, failed }
  }

  /** 拉取当前首页封面（GET /api/art/cover/，公开接口） */
  async function loadCover() {
    try {
      const data = await request<{ url?: string }>({ url: '/art/cover/', method: 'GET' })
      coverUrl.value = typeof data?.url === 'string' ? data.url : ''
    } catch {
      /* 后端不可达：保持空值，首页回退默认封面 */
    }
  }

  /** 设置首页封面；成功返回空串，失败返回可展示的错误原因 */
  async function setCover(url: string): Promise<string> {
    try {
      await request({ url: '/art/cover/', method: 'PUT', data: { url } })
      coverUrl.value = url
      return ''
    } catch (e) {
      return apiErrorMessage(e, '设置封面失败，请稍后重试')
    }
  }

  /** 删除服务端图片；成功返回空串，失败返回可展示的错误原因 */
  async function removeImage(file: string): Promise<string> {
    try {
      await request({ url: `/art/${encodeURIComponent(file)}/`, method: 'DELETE' })
      images.value = images.value.filter(i => i.file !== file)
      // 若被删的是当前封面，后端已清空，这里同步刷新本地状态
      void loadCover()
      return ''
    } catch (e) {
      return apiErrorMessage(e, '删除失败，请稍后重试')
    }
  }

  /** 首次创建时拉取列表与首页封面 */
  void load()
  void loadCover()

  return { images, loading, loadError, coverUrl, load, loadCover, setCover, uploadImages, removeImage }
})
