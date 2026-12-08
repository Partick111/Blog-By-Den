/**
 * 我的项目（Pinia store）——服务端存储。
 *
 * - 列表：GET /api/projects/（后端数据库为唯一数据源，顺序即展示顺序，新增排最前）
 * - 新增 / 编辑 / 删除：仅博主（后端校验 is_superuser；失败抛出带 detail 的 Error）
 * - 加载失败记录 loadError，由页面展示并提供重试（不做本地降级）
 * - 使用方：我的项目页 ProjectListView、编辑弹窗 ProjectModal
 */
import { ref } from 'vue'
import { defineStore } from 'pinia'
import {
  contentErrorMessage,
  createProject,
  deleteProject,
  getProjects,
  updateProject
} from '@/api/content'
import type { Project, ProjectInput } from '@/types/content'

export type { Project, ProjectInput }

export const useProjectsStore = defineStore('projects', () => {
  const items = ref<Project[]>([])
  const loading = ref(false)
  const loaded = ref(false)
  const loadError = ref('')

  /** 拉取项目列表（已加载则跳过；失败记录 loadError 供页面重试） */
  async function load() {
    if (loaded.value || loading.value) return
    loading.value = true
    loadError.value = ''
    try {
      items.value = await getProjects()
      loaded.value = true
    } catch (e) {
      loadError.value = contentErrorMessage(e, '加载项目失败，请稍后重试')
    } finally {
      loading.value = false
    }
  }

  /** 新增项目（后端返回创建结果，排最前） */
  async function addProject(input: ProjectInput): Promise<void> {
    const created = await createProject(input)
    items.value = [created, ...items.value]
  }

  /** 编辑项目（id 为数据库主键） */
  async function saveProject(id: number, input: ProjectInput): Promise<void> {
    const updated = await updateProject(id, input)
    items.value = items.value.map(item => (item.id === id ? updated : item))
  }

  /** 删除项目（物理删除） */
  async function removeProject(id: number): Promise<void> {
    await deleteProject(id)
    items.value = items.value.filter(item => item.id !== id)
  }

  return { items, loading, loaded, loadError, load, addProject, saveProject, removeProject }
})
