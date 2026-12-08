<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Editor from '@tinymce/tinymce-vue'
import { ImagePlus, Loader2, Sparkles, X } from 'lucide-vue-next'
import { ragIndexArticle, summarizeArticle } from '@/api/ai'
import { createArticle, getCategories, uploadArticleImage } from '@/api/blog'
import { htmlToPlainText } from '@/utils/article-text'
import { useAuthStore } from '@/stores/auth'
import { makeTinyMceInit } from '@/utils/tinymce'
import type { Category } from '@/types/blog'

/** 发布成功事件：携带服务端生成的 slug 与标题（用于首页提示） */
export interface PublishedArticle {
  slug: string
  title: string
}

const visible = defineModel<boolean>({ default: false })
const emit = defineEmits<{ published: [article: PublishedArticle] }>()

const auth = useAuthStore()
/** 分类下拉：来自后端（与文章列表同源） */
const categories = ref<Category[]>([])

const title = ref('')
const category = ref('')
/** 封面图 URL（可选）：先落临时区，发布时后端归位到文章目录 media/blogs/<slug>/ */
const cover = ref('')
const content = ref('')
/** 摘要（可选）：留空时后端自动截取正文开头，可手填或点「AI 生成」 */
const summary = ref('')
const summarizing = ref(false)
const error = ref('')
const success = ref('')
const submitting = ref(false)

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
  error.value = ''
  try {
    cover.value = await uploadArticleImage(file)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '封面上传失败，请稍后重试'
  } finally {
    coverUploading.value = false
  }
}

/** TinyMCE 自托管配置：见 utils/tinymce.ts */
const init = makeTinyMceInit(340)

/** AI 生成摘要：取当前正文纯文本交给用户配置的大模型概括（生成后仍可手改） */
async function generateSummary() {
  const plainText = htmlToPlainText(content.value)
  if (!plainText) {
    error.value = '请先填写正文，再生成摘要'
    return
  }
  error.value = ''
  summarizing.value = true
  try {
    const out = await summarizeArticle(plainText)
    summary.value = out.summary
  } catch (err) {
    error.value = err instanceof Error ? err.message : '摘要生成失败，请稍后重试'
  } finally {
    summarizing.value = false
  }
}

watch(visible, isOpen => {
  if (isOpen) {
    error.value = ''
    success.value = ''
  }
})

function close() {
  if (submitting.value) return
  visible.value = false
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && visible.value) close()
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  void loadCategories()
})

/** 加载分类（失败时下拉留空，提交时会提示选择分类） */
async function loadCategories() {
  try {
    categories.value = await getCategories()
  } catch {
    /* 分类接口不可用：不影响弹窗其他功能 */
  }
}

onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))

function publish() {
  const trimmedTitle = title.value.trim()
  const plainText = htmlToPlainText(content.value)

  error.value = ''
  success.value = ''

  // 权限保险：入口虽仅博主可见，仍拒绝非博主提交
  if (!auth.isSuperuser) {
    error.value = '无权限：仅博主可发布文章'
    return
  }
  if (!trimmedTitle) {
    error.value = '请填写文章标题'
    return
  }
  if (!category.value) {
    error.value = '请选择所属分类'
    return
  }
  if (!plainText) {
    error.value = '请填写文章正文'
    return
  }

  submitting.value = true
  void publishFlow(trimmedTitle, plainText)
}

/** 发布流程：服务端入库 → 同步 AI 知识库（RAG）→ 提示并延时关闭 */
async function publishFlow(trimmedTitle: string, plainText: string) {
  try {
    const article = await createArticle({
      title: trimmedTitle,
      category: category.value,
      content: content.value,
      format: 'html',
      summary: summary.value.trim() || undefined,
      cover: cover.value || undefined
    })
    const articleTitle = article.config?.title || trimmedTitle
    emit('published', { slug: article.slug, title: articleTitle })
    title.value = ''
    category.value = ''
    content.value = ''
    cover.value = ''
    summary.value = ''
    // 同步 AI 知识库（RAG）：失败不阻塞发布结果，提示可稍后在设置中重建
    let ragNote = '，已同步到 AI 知识库'
    try {
      await ragIndexArticle({ slug: article.slug, title: articleTitle, content: plainText })
    } catch {
      ragNote = '（AI 知识库同步失败，可稍后在 AI 设置中重建）'
    }
    success.value = `《${articleTitle}》发布成功${ragNote}`
    window.setTimeout(() => {
      visible.value = false
    }, 1500)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '发布失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[200] overflow-y-auto bg-black/40 px-4 py-8 backdrop-blur-sm"
      @click.self="close"
    >
      <div
        class="card mx-auto"
        style="
          position: relative;
          width: 100%;
          max-width: 780px;
          padding: 24px;
          border-radius: 24px;
        "
      >
        <header class="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 class="text-primary text-lg font-medium">写文章</h2>
            <p class="text-secondary mt-1 text-xs">
              发布后将出现在博客列表与首页「最新文章」中，并自动同步进 AI 知识库
            </p>
          </div>
          <button
            type="button"
            class="text-secondary hover:text-primary -mt-1 px-2 text-2xl leading-none"
            aria-label="关闭"
            @click="close"
          >
            ×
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
          <span class="text-secondary mb-1 block text-xs">封面（可选）</span>
          <div v-if="cover" class="group relative overflow-hidden rounded-2xl border">
            <img :src="cover" alt="封面预览" class="h-32 w-full object-cover" />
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
            {{ coverUploading ? '上传中…' : '上传封面图' }}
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
          <div class="overflow-hidden rounded-2xl border">
            <Editor
              v-if="visible"
              v-model="content"
              :init="init"
              tinymce-script-src="/tinymce/tinymce.min.js"
            />
          </div>
        </div>

        <div class="mb-3">
          <div class="mb-1 flex items-center justify-between">
            <span class="text-secondary block text-xs">摘要（可选，留空自动截取正文开头）</span>
            <button
              type="button"
              class="text-secondary hover:text-brand flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60"
              :disabled="summarizing || submitting"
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

        <p v-if="error" class="text-xs" style="color: #e5484d">{{ error }}</p>
        <p v-else-if="success" class="text-xs" style="color: #2f9e44">{{ success }}</p>

        <footer class="mt-4 flex items-center justify-end gap-3">
          <button
            type="button"
            class="text-secondary rounded-xl border px-4 py-2 text-sm"
            @click="close"
          >
            取消
          </button>
          <button
            type="button"
            class="brand-btn rounded-xl px-5 py-2 text-sm text-white disabled:opacity-60"
            :disabled="submitting"
            @click="publish"
          >
            发布
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>
