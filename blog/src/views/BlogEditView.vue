<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Editor from '@tinymce/tinymce-vue'
import { ArrowLeft, ImagePlus, Loader2, Save, Sparkles, X } from 'lucide-vue-next'
import { summarizeArticle } from '@/api/ai'
import { getBlogDetail, getCategories, updateArticle, uploadArticleImage } from '@/api/blog'
import { apiErrorMessage } from '@/api/client'
import { htmlToPlainText } from '@/utils/article-text'
import { normalizeEditorHtml } from '@/utils/html-clean'
import { useAuthStore } from '@/stores/auth'
import { makeTinyMceInit } from '@/utils/tinymce'
import { markdownToBasicHtml } from '@/utils/markdown'
import type { Category } from '@/types/blog'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const categories = ref<Category[]>([])
const slug = computed(() => String(route.params.slug || ''))

const loading = ref(true)
const loadError = ref('')

const title = ref('')
const category = ref('')
/** 封面图 URL（可选）：新图先落临时区，保存时后端归位到 media/blogs/<slug>/ */
const cover = ref('')
const content = ref('')
/** 摘要：留空时后端自动截取正文开头，可手填或点「AI 生成」 */
const summary = ref('')
const summarizing = ref(false)
/** 原始发布日期：编辑不改变发布日期 */
const date = ref('')

const saving = ref(false)
const saveError = ref('')
const saveSuccess = ref('')

/* ---- 封面上传（与编辑器插图同一接口，仅博主） ---- */
const coverInput = ref<HTMLInputElement | null>(null)
const coverUploading = ref(false)

function pickCover() {
  if (coverUploading.value) return
  coverInput.value?.click()
}

async function onCoverPicked(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  coverUploading.value = true
  saveError.value = ''
  try {
    cover.value = await uploadArticleImage(file)
  } catch (err) {
    saveError.value = err instanceof Error ? err.message : '封面上传失败，请稍后重试'
  } finally {
    coverUploading.value = false
  }
}

/** TinyMCE 自托管配置：见 utils/tinymce.ts */
const init = makeTinyMceInit(480, '编辑文章正文…')

onMounted(async () => {
  // 游客由路由守卫拦截（requiresAuth）；此处无论是否博主都先载入数据，
  // 模板再根据 isSuperuser 决定渲染表单或无权限提示（避免 /me 校验未完成时短暂误判）
  void loadCategories()
  try {
    const detail = await getBlogDetail(slug.value)
    title.value = detail.config?.title || slug.value
    category.value = detail.config?.categories?.[0] || ''
    date.value = detail.config?.date || ''
    cover.value = detail.config?.cover || ''
    summary.value = detail.config?.summary || ''
    // 编辑页统一用富文本：Markdown 正文先轻量转为 HTML；富文本直接载入原始 HTML，
    // 并整理旧草稿可能残留的多层 div 包裹与段内 <br> 换行（保留展示样式）
    content.value =
      detail.format === 'markdown' && typeof detail.raw === 'string'
        ? normalizeEditorHtml(await markdownToBasicHtml(detail.raw))
        : normalizeEditorHtml(detail.raw || detail.html)
  } catch (e) {
    loadError.value = apiErrorMessage(e, '文章加载失败')
  } finally {
    loading.value = false
  }
})

/** 加载分类（失败时下拉留空，保存时会提示选择分类） */
async function loadCategories() {
  try {
    categories.value = await getCategories()
  } catch {
    /* 分类接口不可用：不影响页面其他功能 */
  }
}

/** 正文纯文本（用于非空校验与 AI 摘要；RAG 索引由后端从数据库原文结构化提取） */
const plainText = computed(() => htmlToPlainText(content.value))

/** AI 生成摘要：取当前正文纯文本交给用户配置的大模型概括（生成后仍可手改） */
async function generateSummary() {
  if (!plainText.value) {
    saveError.value = '请先填写正文，再生成摘要'
    return
  }
  saveError.value = ''
  summarizing.value = true
  try {
    const out = await summarizeArticle(plainText.value)
    summary.value = out.summary
  } catch (err) {
    saveError.value = err instanceof Error ? err.message : '摘要生成失败，请稍后重试'
  } finally {
    summarizing.value = false
  }
}

function save() {
  saveError.value = ''
  saveSuccess.value = ''

  // 权限保险：入口虽仅博主可见，仍拒绝非博主提交
  if (!auth.isSuperuser) {
    saveError.value = '无权限：仅博主可编辑文章'
    return
  }
  if (!title.value.trim()) {
    saveError.value = '请填写文章标题'
    return
  }
  if (!category.value) {
    saveError.value = '请选择所属分类'
    return
  }
  if (!plainText.value) {
    saveError.value = '请填写文章正文'
    return
  }

  saving.value = true
  void saveFlow()
}

/** 保存流程：服务端更新（同事务写入索引任务，由后台 worker 同步 AI 知识库）→ 延时返回文章页 */
async function saveFlow() {
  try {
    await updateArticle(slug.value, {
      title: title.value,
      category: category.value,
      content: content.value,
      format: 'html',
      summary: summary.value.trim(),
      cover: cover.value,
      date: date.value || undefined
    })
    saveSuccess.value = '保存成功，正在返回文章页…'
    window.setTimeout(() => {
      router.push({ name: 'blog-detail', params: { slug: slug.value } })
    }, 700)
  } catch (e) {
    saveError.value = apiErrorMessage(e, '保存失败，请稍后重试')
  } finally {
    saving.value = false
  }
}

function backToPost() {
  router.push({ name: 'blog-detail', params: { slug: slug.value } })
}
</script>

<template>
  <div class="mx-auto w-full max-w-[860px] px-6 pt-24 pb-16">
    <!-- 加载中 / 加载失败 -->
    <div v-if="loading" class="card relative w-full px-6 py-3 text-sm text-secondary">加载中…</div>
    <div
      v-else-if="loadError"
      class="card relative w-full px-6 py-6 text-center text-sm text-secondary"
    >
      <p>{{ loadError }}</p>
      <button
        type="button"
        class="text-secondary btn-rounded mt-4 border px-5 py-2 text-sm"
        @click="router.push('/blog')"
      >
        返回文章列表
      </button>
    </div>

    <!-- 无权限（游客由路由守卫拦截；此处针对登录的非博主用户） -->
    <div v-else-if="!auth.isSuperuser" class="card relative w-full px-6 py-10 text-center">
      <p class="text-primary text-sm">无权限访问：仅博主（超级管理员）可编辑文章。</p>
      <button
        type="button"
        class="text-secondary btn-rounded mt-4 border px-5 py-2 text-sm"
        @click="router.push('/')"
      >
        返回首页
      </button>
    </div>

    <!-- 编辑表单：card 自带 absolute，须补 relative w-full 回归文档流并按容器居中；
         大卡片关闭悬停缩放（见下方 scoped 样式），避免缩放导致上缘移动与滚动条抖动 -->
    <div v-else class="edit-card card bg-article relative w-full !rounded-[24px] !p-6 md:!p-8">
      <header class="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 class="text-primary text-xl font-medium">编辑文章</h1>
          <p class="text-secondary mt-1 text-xs">slug：{{ slug }}</p>
        </div>
        <button
          type="button"
          class="text-secondary flex items-center gap-1 text-sm transition-opacity hover:opacity-70"
          @click="backToPost"
        >
          <ArrowLeft :size="16" />
          返回文章
        </button>
      </header>

      <div class="mb-3">
        <span class="text-secondary mb-1 block text-xs">标题</span>
        <input
          v-model="title"
          type="text"
          maxlength="80"
          placeholder="请输入文章标题"
          class="text-primary w-full rounded-2xl border px-3 py-2 text-sm outline-none"
          style="background-color: var(--color-card)"
        />
      </div>

      <div class="mb-3">
        <span class="text-secondary mb-1 block text-xs">所属分类</span>
        <select
          v-model="category"
          class="text-primary w-full rounded-2xl border px-3 py-2 text-sm outline-none"
          style="background-color: var(--color-card)"
        >
          <option value="">请选择分类</option>
          <option v-for="item in categories" :key="item.slug" :value="item.slug">
            {{ item.name || item.slug }}
          </option>
        </select>
      </div>

      <div class="mb-3">
        <span class="text-secondary mb-1 block text-xs">封面</span>
        <div v-if="cover" class="group relative overflow-hidden rounded-2xl border">
          <img :src="cover" alt="封面预览" class="h-36 w-full object-cover" />
          <button
            type="button"
            class="absolute top-2 right-2 flex h-6 w-6 items-center justify-center rounded-full bg-black/60 text-white opacity-0 transition-opacity group-hover:opacity-100"
            title="移除封面"
            aria-label="移除封面"
            @click="cover = ''"
          >
            <X :size="12" />
          </button>
        </div>
        <button
          v-else
          type="button"
          class="text-secondary hover:text-brand flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60"
          :disabled="coverUploading"
          @click="pickCover"
        >
          <Loader2 v-if="coverUploading" :size="12" class="animate-spin" />
          <ImagePlus v-else :size="12" />
          {{ coverUploading ? '上传中…' : '上传封面图（可选）' }}
        </button>
        <input
          ref="coverInput"
          type="file"
          accept=".jpg,.jpeg,.png,.webp,.gif,image/jpeg,image/png,image/webp,image/gif"
          class="hidden"
          @change="onCoverPicked"
        />
      </div>

      <div class="mb-3">
        <span class="text-secondary mb-1 block text-xs">正文</span>
        <!-- 统一富文本编辑：Markdown 正文载入时已转为 HTML，保存后以 html 格式回写服务端 -->
        <div class="overflow-hidden rounded-2xl border">
          <Editor v-model="content" :init="init" tinymce-script-src="/tinymce/tinymce.min.js" />
        </div>
      </div>

      <div class="mb-3">
        <div class="mb-1 flex items-center justify-between">
          <span class="text-secondary block text-xs">摘要（可选，留空自动截取正文开头）</span>
          <button
            type="button"
            class="text-secondary hover:text-brand flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60"
            :disabled="summarizing || saving"
            title="用 AI 根据正文生成摘要"
            @click="generateSummary"
          >
            <Loader2 v-if="summarizing" :size="12" class="animate-spin" />
            <Sparkles v-else :size="12" />
            {{ summarizing ? '生成中…' : 'AI 生成' }}
          </button>
        </div>
        <textarea
          v-model="summary"
          rows="2"
          maxlength="300"
          placeholder="一句话概括本文内容，显示在文章列表与首页卡片"
          class="text-primary w-full resize-none rounded-2xl border px-3 py-2 text-sm outline-none"
          style="background-color: var(--color-card)"
        />
      </div>

      <p v-if="saveError" class="text-xs" style="color: #e5484d">{{ saveError }}</p>
      <p v-else-if="saveSuccess" class="text-xs" style="color: #2f9e44">{{ saveSuccess }}</p>

      <footer class="mt-4 flex items-center justify-end gap-3">
        <button
          type="button"
          class="text-secondary rounded-xl border px-4 py-2 text-sm"
          @click="backToPost"
        >
          取消
        </button>
        <button
          type="button"
          class="brand-btn flex items-center gap-2 rounded-xl px-5 py-2 text-sm text-white disabled:opacity-60"
          :disabled="saving"
          @click="save"
        >
          <Save :size="16" />
          保存修改
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
/* 编辑卡片高度大且随内容变化，全局 .card 的 hover 缩放会让上缘上移、并撑出横向滚动条，
   鼠标在边缘快速移出时容易反复触发上移/恢复；编辑场景禁用缩放保持版面稳定 */
.edit-card:hover {
  scale: 1;
}
</style>
