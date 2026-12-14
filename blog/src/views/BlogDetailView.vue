<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import dayjs from 'dayjs'
import { deleteArticle, getBlogDetail } from '@/api/blog'
import { apiErrorMessage } from '@/api/client'
import { recordArticleView } from '@/api/stats'
import { useReadArticlesStore } from '@/stores/read-articles'
import { useConfigStore } from '@/stores/config'
import { useAuthStore } from '@/stores/auth'
import { useSize } from '@/composables/useSize'
import { absoluteSiteUrl, usePageMeta, type PageMeta } from '@/composables/usePageMeta'
import { Eye, Heart, SquarePen, Trash2, X } from 'lucide-vue-next'
import BlogSidebar from '@/components/BlogSidebar.vue'
import type { BlogPost } from '@/types/blog'

const route = useRoute()
const router = useRouter()
const read = useReadArticlesStore()
const config = useConfigStore()
const auth = useAuthStore()
const { maxSM } = useSize()

const slug = computed(() => String(route.params.slug || ''))
const post = ref<BlogPost | null>(null)
const loading = ref(true)
const error = ref('')

/* 底部统计：浏览量（进入页面 +1）/ 点赞数（一人一赞的真实总数），均来自后端 */
const views = ref(0)
const likes = ref(0)
const statsLoaded = ref(false)

/* 博主操作：编辑入口 / 删除二次确认 */
const confirmingDelete = ref(false)
const deleteError = ref('')

/* 正文图片点击放大（lightbox）：存原图 src，空串表示关闭 */
const previewImage = ref('')

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && previewImage.value) previewImage.value = ''
}

onMounted(async () => {
  window.addEventListener('keydown', onKeydown)
  try {
    post.value = await getBlogDetail(slug.value)
    read.markRead(slug.value)
    void loadStats()
  } catch (e) {
    error.value = apiErrorMessage(e, '文章加载失败')
  } finally {
    loading.value = false
  }
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
})

/** 浏览量 +1 并拉取最新统计（失败静默降级：底部统计不展示，不影响文章阅读） */
async function loadStats() {
  try {
    const stats = await recordArticleView(slug.value)
    views.value = stats.views
    likes.value = stats.likes
    statsLoaded.value = true
  } catch {
    /* 统计接口不可用时忽略 */
  }
}

/** 侧栏点赞后同步底部点赞数（LikeButton → BlogSidebar → 本页） */
function onLikeChange(stats: { likes: number }) {
  likes.value = stats.likes
}

const title = computed(() => post.value?.config?.title || slug.value)
const dateStr = computed(() =>
  post.value?.config?.date ? dayjs(post.value.config.date).format('YYYY年 M月 D日') : ''
)
const tags = computed(() => post.value?.config?.tags || [])
const summary = computed(() => post.value?.config?.summary || '')
const cover = computed(() => post.value?.config?.cover || '')

/** 动态 SEO 元信息：文章加载完成后同步 title / description / OG / canonical / BlogPosting JSON-LD */
const pageMeta = computed<PageMeta | null>(() => {
  const p = post.value
  if (!p) return null
  const articleTitle = p.config?.title || slug.value
  const description = p.config?.summary || `${articleTitle} - Patrick 的个人博客`
  const detailUrl = `/blog/${slug.value}`
  const coverUrl = p.config?.cover || ''
  return {
    title: articleTitle,
    description,
    image: coverUrl || undefined,
    type: 'article',
    url: detailUrl,
    jsonLd: {
      '@context': 'https://schema.org',
      '@type': 'BlogPosting',
      headline: articleTitle,
      description,
      datePublished: p.config?.date,
      // 详情接口未返回更新时间，暂以发布日期代替 dateModified
      dateModified: p.config?.date,
      author: { '@type': 'Person', name: 'Patrick' },
      mainEntityOfPage: absoluteSiteUrl(detailUrl),
      ...(coverUrl ? { image: absoluteSiteUrl(coverUrl) } : {}),
      ...(p.config?.tags?.length ? { keywords: p.config.tags.join(',') } : {})
    }
  }
})
usePageMeta(pageMeta)

/** 进入文章编辑页（仅博主可见入口） */
function goEdit() {
  router.push({ name: 'blog-edit', params: { slug: slug.value } })
}

/** 删除文章：服务端物理删除（仅博主），同事务写入索引任务由后台 worker 异步清理向量 */
async function doDelete() {
  deleteError.value = ''
  try {
    await deleteArticle(slug.value)
  } catch (e) {
    deleteError.value = apiErrorMessage(e, '删除失败，请稍后重试')
    confirmingDelete.value = false
    return
  }
  // 知识库向量清理由后端队列异步执行（失败可重试，不阻塞跳转）
  router.push('/blog')
}

/** 正文点击事件委托：代码块复制按钮 / 图片点击全屏放大 */
function onContentClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  const btn = target.closest?.('.code-block-copy-btn') as HTMLElement | null
  if (btn) {
    const encoded = btn.getAttribute('data-copy-code') || ''
    if (!encoded) return
    const code = decodeURIComponent(encoded)
    navigator.clipboard
      .writeText(code)
      .then(() => {
        btn.textContent = '已复制'
        window.setTimeout(() => (btn.innerText = ''), 1200)
      })
      .catch(() => {
        /* ignore */
      })
    return
  }
  // 点击正文图片：全屏查看原图（光标由 article.css 的 cursor:zoom-in 提示）
  if (target.tagName === 'IMG') {
    e.preventDefault()
    previewImage.value = (target as HTMLImageElement).src
  }
}

/**
 * 正文图片加载失败（原文件已删除 / 被移动）：替换为「图片已丢失」占位，
 * 避免浏览器裂图图标；占位样式见 styles/article.css 的 .img-missing。
 * error 事件不冒泡，模板以 @error.capture 在容器捕获阶段监听。
 */
function onImageError(e: Event) {
  const target = e.target as HTMLElement | null
  if (!target || target.tagName !== 'IMG' || (target as HTMLImageElement).dataset.missing) return
  ;(target as HTMLImageElement).dataset.missing = '1'
  const placeholder = document.createElement('span')
  placeholder.className = 'img-missing'
  placeholder.textContent = '图片已丢失'
  target.replaceWith(placeholder)
}
</script>

<template>
  <div class="mx-auto flex w-full max-w-[1140px] items-start justify-center gap-6 px-6 pt-24 pb-16">
    <!-- 加载中 / 错误 -->
    <div v-if="loading" class="card px-6 py-3 text-sm text-secondary">加载中…</div>
    <div v-else-if="error" class="card px-6 py-3 text-sm text-secondary">
      {{ error }}
    </div>

    <!-- 正文 -->
    <article
      v-else-if="post"
      class="card article-card bg-article static w-full max-w-[740px] shrink !rounded-[24px] !p-6 md:!p-8"
    >
      <h1 class="text-2xl font-semibold">{{ title }}</h1>

      <div class="text-secondary mt-4 flex flex-wrap items-center justify-center gap-3 text-sm">
        <span v-for="t in tags" :key="t">#{{ t }}</span>
      </div>

      <div v-if="dateStr" class="text-secondary mt-3 text-center text-sm">
        {{ dateStr }}
      </div>

      <div
        v-if="summary && config.siteContent.summaryInContent"
        class="text-secondary mt-6 text-center text-sm"
      >
        “{{ summary }}”
      </div>

      <div
        class="prose mt-8 max-w-none"
        v-html="post.html"
        @click="onContentClick"
        @error.capture="onImageError"
      />

      <!-- 博主操作区：仅博主（is_superuser 超级管理员）可见，位于文章最下方 -->
      <footer
        v-if="auth.isSuperuser"
        class="mt-10 border-t pt-6"
        style="border-color: var(--color-border)"
      >
        <div v-if="!confirmingDelete" class="flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            class="btn-rounded flex items-center gap-2 border px-5 py-2 text-sm font-medium text-brand transition-all hover:scale-105 hover:shadow-md"
            title="编辑本页内容"
            @click="goEdit"
          >
            <SquarePen :size="16" />
            编辑本页内容
          </button>
          <button
            type="button"
            class="btn-rounded flex items-center gap-2 border px-5 py-2 text-sm font-medium transition-all hover:scale-105 hover:shadow-md"
            style="color: #e5484d; border-color: #e5484d"
            title="删除本页文章"
            @click="confirmingDelete = true"
          >
            <Trash2 :size="16" />
            删除文章
          </button>
        </div>
        <div v-else class="flex flex-wrap items-center justify-center gap-3">
          <span class="text-secondary text-sm">确认删除《{{ title }}》？删除后不可恢复。</span>
          <button
            type="button"
            class="btn-rounded border px-5 py-2 text-sm font-medium text-white transition-all hover:scale-105"
            style="background-color: #e5484d; border-color: #e5484d"
            @click="doDelete"
          >
            确认删除
          </button>
          <button
            type="button"
            class="text-secondary btn-rounded border px-5 py-2 text-sm"
            @click="confirmingDelete = false"
          >
            取消
          </button>
        </div>
        <p v-if="deleteError" class="mt-3 text-center text-xs" style="color: #e5484d">
          {{ deleteError }}
        </p>
      </footer>

      <!-- 底部统计：浏览量（进入页面自动 +1）/ 点赞数，最下面一行（后端统计） -->
      <div
        v-if="statsLoaded"
        class="text-secondary mt-10 flex items-center justify-center gap-6 border-t pt-6 text-sm"
        style="border-color: var(--color-border)"
      >
        <span class="flex items-center gap-2" title="浏览量">
          <Eye :size="15" />
          浏览 {{ views }}
        </span>
        <span class="flex items-center gap-2" title="点赞数">
          <Heart :size="15" />
          点赞 {{ likes }}
        </span>
      </div>
    </article>

    <!-- 侧栏（桌面端） -->
    <BlogSidebar
      v-if="post && !maxSM"
      :cover="cover || undefined"
      :summary="summary || undefined"
      :toc="post.toc"
      :slug="slug"
      @like-change="onLikeChange"
    />

    <!-- 移动端 TOC / 点赞 -->
    <div
      v-if="post && maxSM"
      class="card fixed right-4 bottom-6 z-40 flex items-center gap-2 !rounded-full !p-2"
    >
      <a v-if="post.toc.length" href="#" @click.prevent="" title="目录" class="text-sm"> 目录 </a>
    </div>

    <!-- 正文图片全屏预览（点击任意处 / Esc / 关闭按钮退出） -->
    <Teleport to="body">
      <Transition name="img-preview">
        <div
          v-if="previewImage"
          class="fixed inset-0 z-[125] flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label="图片预览"
          @click="previewImage = ''"
        >
          <img
            :src="previewImage"
            alt="图片预览"
            class="max-h-[92vh] max-w-[94vw] cursor-zoom-out rounded-lg object-contain shadow-2xl"
            @click.stop
          />
          <button
            type="button"
            class="fixed top-5 right-5 flex h-10 w-10 items-center justify-center rounded-full bg-white/10 text-white/90 transition-colors hover:bg-white/20 hover:text-white"
            title="关闭预览（Esc）"
            aria-label="关闭预览"
            @click.stop="previewImage = ''"
          >
            <X :size="18" />
          </button>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<style scoped>
/* 长文阅读卡：正文高度可达数千像素，全局 .card 的 hover 缩放以上下中心为基点，
   顶部会被放大上移数十像素（长文尤为明显）。阅读场景下禁用悬停放大，保持版面稳定 */
.article-card:hover {
  scale: 1;
}

.img-preview-enter-active,
.img-preview-leave-active {
  transition: opacity 0.18s ease;
}
.img-preview-enter-from,
.img-preview-leave-to {
  opacity: 0;
}
</style>
