<script setup lang="ts">
/**
 * AboutView.vue —— 「关于」页面（服务端单例存储）
 *
 * 数据来自 GET /api/about/（{ title, html }），富文本正文由 TinyMCE 维护；
 * 博主（超级管理员）可编辑标题与正文，保存经 PUT /api/about/ 持久化到后端数据库；
 * 正文渲染前用 DOMPurify 二次清洗；加载失败展示错误与重试。
 */
import { computed, onMounted, ref } from 'vue'
import Editor from '@tinymce/tinymce-vue'
import { Save, SquarePen } from 'lucide-vue-next'
import DOMPurify from 'dompurify'
import BilibiliIcon from '@/components/icons/BilibiliIcon.vue'
import LikeButton from '@/components/LikeButton.vue'
import { contentErrorMessage, getAboutContent, updateAboutContent } from '@/api/content'
import { useConfigStore } from '@/stores/config'
import { useAuthStore } from '@/stores/auth'
import { usePageMeta } from '@/composables/usePageMeta'
import { htmlToPlainText } from '@/utils/article-text'
import { normalizeEditorHtml } from '@/utils/html-clean'
import { makeTinyMceInit } from '@/utils/tinymce'
import type { AboutContent } from '@/types/content'

const config = useConfigStore()
const auth = useAuthStore()
const data = ref<AboutContent | null>(null)
const loading = ref(true)
const loadError = ref('')

/** 编辑态：标题 + 富文本正文 */
const editing = ref(false)
const editTitle = ref('')
const editHtml = ref('')
const editError = ref('')
/** 保存中：禁用保存按钮，避免重复请求 */
const saving = ref(false)

/** TinyMCE 自托管配置：见 utils/tinymce.ts（与写文章弹窗 / 文章编辑页一致） */
const init = makeTinyMceInit(320, '编辑关于页正文…')

const bilibiliUrl =
  (config.siteContent.socialButtons ?? []).find(b => b.type === 'bilibili')?.value || '#'

/** 展示标题 */
const displayTitle = computed(() => data.value?.title || '关于')

/** 动态 SEO 元信息：标题随关于页数据更新 */
usePageMeta(() => ({
  title: displayTitle.value,
  description: '关于 Patrick：个人简介、联系方式与站点说明。',
  type: 'website',
  url: '/about'
}))

/** 展示正文（DOMPurify 二次清洗后渲染） */
const displayHtml = computed(() => DOMPurify.sanitize(data.value?.html ?? ''))

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    data.value = await getAboutContent()
  } catch (e) {
    loadError.value = contentErrorMessage(e, '加载关于页失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

function startEdit() {
  editTitle.value = displayTitle.value
  // 旧正文可能残留多层 div 包裹 / 段内多行 <br>：载入编辑器前整理为独立 <p> 并保留样式
  editHtml.value = normalizeEditorHtml(data.value?.html ?? '')
  editError.value = ''
  editing.value = true
}

async function saveEdit() {
  const title = editTitle.value.trim() || '关于'
  if (!htmlToPlainText(editHtml.value)) {
    editError.value = '正文不能为空'
    return
  }
  saving.value = true
  try {
    const saved = await updateAboutContent({ title, html: editHtml.value })
    data.value = saved
    editing.value = false
  } catch (e) {
    editError.value = e instanceof Error ? e.message : '保存失败，请稍后重试'
  } finally {
    saving.value = false
  }
}

function cancelEdit() {
  editing.value = false
  editError.value = ''
}

onMounted(() => void load())
</script>

<template>
  <div
    class="relative mx-auto flex w-full max-w-[840px] flex-col items-center gap-6 px-6 pt-32 pb-16"
  >
    <!-- card 类自带 absolute，须补 relative 使其回归文档流，否则正文/加载卡片不占高度导致下方点赞按钮与内容重叠错位 -->
    <div v-if="loading" class="card relative px-6 py-3 text-sm text-secondary">加载中…</div>
    <div
      v-else-if="loadError"
      class="card relative flex flex-wrap items-center gap-3 px-6 py-3 text-sm"
    >
      <span style="color: #e5484d">{{ loadError }}</span>
      <button
        type="button"
        class="text-secondary rounded-lg border px-3 py-1 text-xs transition-colors hover:text-brand"
        :style="{ borderColor: 'var(--color-border)' }"
        @click="load()"
      >
        重试
      </button>
    </div>

    <template v-else>
      <div class="mb-12 w-full text-center">
        <h1 class="text-4xl font-bold">{{ displayTitle }}</h1>
      </div>

      <!-- 编辑模式：标题 + TinyMCE 富文本（保存后写入后端数据库，夜间样式随主题变量自动协调） -->
      <div v-if="editing" class="card relative w-full !rounded-[24px] !p-4 md:!p-6">
        <div class="mb-3">
          <span class="text-secondary mb-1 block text-xs">标题</span>
          <input
            v-model="editTitle"
            type="text"
            maxlength="40"
            placeholder="关于页标题"
            class="text-primary w-full rounded-2xl border px-3 py-2 text-sm outline-none"
            style="background-color: var(--color-card)"
          />
        </div>
        <div class="mb-1">
          <span class="text-secondary mb-1 block text-xs">正文</span>
          <div class="overflow-hidden rounded-2xl border">
            <Editor v-model="editHtml" :init="init" tinymce-script-src="/tinymce/tinymce.min.js" />
          </div>
        </div>
        <p v-if="editError" class="mb-1 text-xs" style="color: #e5484d">{{ editError }}</p>
        <div class="mt-3 flex items-center justify-end gap-3">
          <button
            type="button"
            class="text-secondary rounded-xl border px-4 py-2 text-sm transition-colors hover:text-brand"
            @click="cancelEdit"
          >
            取消
          </button>
          <button
            type="button"
            class="brand-btn flex items-center gap-2 rounded-xl px-5 py-2 text-sm text-white disabled:cursor-not-allowed disabled:opacity-60"
            :disabled="saving"
            @click="saveEdit"
          >
            <Save :size="16" />
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>

      <!-- 正文：服务端富文本（DOMPurify 清洗后渲染） -->
      <div
        v-else-if="displayHtml"
        class="card bg-article relative w-full !rounded-[24px] !p-6 md:!p-8"
      >
        <div class="prose max-w-none" v-html="displayHtml" />
      </div>

      <!-- 正文为空时兕底 -->
      <div v-else class="card relative px-6 py-3 text-secondary text-sm">暂无内容</div>

      <!-- 博主操作区：仅博主（超级管理员）可见，与页面内容分隔 -->
      <div
        v-if="auth.isSuperuser && !editing"
        class="flex w-full justify-center border-t pt-6"
        style="border-color: var(--color-border)"
      >
        <button
          type="button"
          class="btn-rounded flex items-center gap-2 border px-5 py-2 text-sm font-medium text-brand transition-all hover:scale-105 hover:shadow-md"
          title="编辑本页内容"
          @click="startEdit"
        >
          <SquarePen :size="16" />
          编辑本页内容
        </button>
      </div>

      <div class="mt-8 flex items-center justify-center gap-6">
        <a
          :href="bilibiliUrl || '#'"
          class="flex h-[53px] w-[53px] items-center justify-center rounded-full border border-gray-200 bg-white text-[#00a1d6] transition-transform hover:-translate-y-1 hover:scale-105"
        >
          <BilibiliIcon :size="24" />
        </a>
        <LikeButton slug="about" :delay="1200" />
      </div>
    </template>
  </div>
</template>
