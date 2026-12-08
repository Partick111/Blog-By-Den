/**
 * 生活记录（Pinia store）——服务端存储。
 *
 * - 列表：GET /api/life/（后端数据库为唯一数据源，按日期倒序、同日新建在前）
 * - 新增 / 编辑 / 删除：仅博主（后端校验 is_superuser；失败抛出带 detail 的 Error）
 * - 加载失败记录 loadError，由页面展示并提供重试（不做本地降级）
 * - 使用方：生活记录页 LifeView、编辑弹窗 LifeRecordModal
 */
import { ref } from 'vue'
import { defineStore } from 'pinia'
import {
  contentErrorMessage,
  createLifeRecord,
  deleteLifeRecord,
  getLifeRecords,
  updateLifeRecord
} from '@/api/content'
import type { LifeRecord, LifeRecordInput } from '@/types/content'

export type { LifeRecord, LifeRecordInput }

/** 与后端排序一致：日期倒序，同日 id 大（新建）在前 */
function sortRecords(list: LifeRecord[]): LifeRecord[] {
  return [...list].sort((a, b) =>
    a.date === b.date ? b.id - a.id : a.date < b.date ? 1 : -1
  )
}

export const useLifeRecordsStore = defineStore('life-records', () => {
  const items = ref<LifeRecord[]>([])
  const loading = ref(false)
  const loaded = ref(false)
  const loadError = ref('')

  /** 拉取生活记录（已加载则跳过；失败记录 loadError 供页面重试） */
  async function load() {
    if (loaded.value || loading.value) return
    loading.value = true
    loadError.value = ''
    try {
      items.value = await getLifeRecords()
      loaded.value = true
    } catch (e) {
      loadError.value = contentErrorMessage(e, '加载生活记录失败，请稍后重试')
    } finally {
      loading.value = false
    }
  }

  /** 新增记录（本地按后端规则插入排序） */
  async function addRecord(input: LifeRecordInput): Promise<void> {
    const created = await createLifeRecord(input)
    items.value = sortRecords([...items.value, created])
  }

  /** 编辑记录（id 为数据库主键） */
  async function saveRecord(id: number, input: LifeRecordInput): Promise<void> {
    const updated = await updateLifeRecord(id, input)
    items.value = sortRecords(items.value.map(item => (item.id === id ? updated : item)))
  }

  /** 删除记录（物理删除） */
  async function removeRecord(id: number): Promise<void> {
    await deleteLifeRecord(id)
    items.value = items.value.filter(item => item.id !== id)
  }

  return { items, loading, loaded, loadError, load, addRecord, saveRecord, removeRecord }
})
