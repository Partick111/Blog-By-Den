/**
 * 推荐分享链接（Pinia store）——服务端存储。
 *
 * - 列表：GET /api/share/（后端数据库为唯一数据源；新增追加末尾，删除为物理删除）
 * - 新增 / 删除：仅博主（后端校验 is_superuser；失败抛出带 detail 的 Error）
 * - 加载失败记录 loadError，由页面展示并提供重试（不做本地降级）
 * - 使用方：推荐分享页 ShareView、首页随机推荐卡 ShareCard、添加弹窗 ShareLinkModal
 */
import { ref } from 'vue'
import { defineStore } from 'pinia'
import {
  contentErrorMessage,
  createShareLink,
  deleteShareLink,
  getShareLinks
} from '@/api/content'
import type { ShareLink, ShareLinkInput } from '@/types/content'

export type { ShareLink, ShareLinkInput }

export const useShareLinksStore = defineStore('share-links', () => {
  const links = ref<ShareLink[]>([])
  const loading = ref(false)
  const loaded = ref(false)
  const loadError = ref('')

  /** 拉取分享链接（已加载则跳过；失败记录 loadError 供页面重试） */
  async function load() {
    if (loaded.value || loading.value) return
    loading.value = true
    loadError.value = ''
    try {
      links.value = await getShareLinks()
      loaded.value = true
    } catch (e) {
      loadError.value = contentErrorMessage(e, '加载分享链接失败，请稍后重试')
    } finally {
      loading.value = false
    }
  }

  /** 新增链接（后端返回创建结果，追加末尾） */
  async function addLink(input: ShareLinkInput): Promise<void> {
    const created = await createShareLink(input)
    links.value = [...links.value, created]
  }

  /** 删除链接（物理删除） */
  async function removeLink(id: number): Promise<void> {
    await deleteShareLink(id)
    links.value = links.value.filter(item => item.id !== id)
  }

  return { links, loading, loaded, loadError, load, addLink, removeLink }
})
