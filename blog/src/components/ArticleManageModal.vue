<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Eye, FileText, Loader2, Pencil, Send, Trash2 } from 'lucide-vue-next'
import {
  deleteArticle,
  getBlogDetail,
  getDraftList,
  getPublishedList,
  publishArticle
} from '@/api/blog'
import { ragDeleteArticle, ragIndexArticle } from '@/api/ai'
import { htmlToPlainText } from '@/utils/article-text'
import { apiErrorMessage } from '@/api/client'
import type { BlogIndexItem, BlogPost } from '@/types/blog'

/**
 * 文章管理弹窗（仅博主）：
 * - 草稿：继续编辑（交给父级打开 WriteArticleModal 编辑模式）、发布、删除；
 * - 已发布：查看、编辑（跳转编辑页）、删除；
 * - 破坏性操作（发布 / 删除）走内联二次确认。
 */
const visible = defineModel<boolean>({ default: false })
const emit = defineEmits<{
  /** 继续编辑草稿：携带详情（父级关闭本弹窗并打开编辑弹窗） */
  edit: [post: BlogPost]
}>()

const router = useRouter()

const tab = ref<'draft' | 'published'>('draft')
const drafts = ref<BlogIndexItem[]>([])
const published = ref<BlogIndexItem[]>([])
const loading = ref(false)
const error = ref('')
const tip = ref('')
/** 正在进行（发布 / 删除 / 载入正文）的 slug，按钮置灰用 */
const busySlug = ref('')
/** 内联二次确认：确认执行的动作 */
const confirmAction = ref<{ slug: string; action: 'publish' | 'delete' } | null>(null)

async function loadAll() {
  loading.value = true
  error.value = ''
  try {
    const [draftData, publishedData] = await Promise.all([getDraftList(), getPublishedList()])
    // 防御性二次过滤：后端未升级/未重启时 status 查询参数会被忽略，两个接口都返回全部文章；
    // 若直接展示，草稿 tab 会把真实（已发布）文章当成草稿，删除即物理删除。
    // 带 status 字段按状态过滤；旧接口无 status 字段一律视为已发布，草稿 tab 不会出现可误删项。
    drafts.value = draftData.filter(item => item.status === 'draft')
    published.value = publishedData.filter(
      item => item.status === 'published' || item.status == null
    )
  } catch (e) {
    error.value = apiErrorMessage(e, '文章列表加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

watch(visible, isOpen => {
  if (!isOpen) return
  tab.value = 'draft'
  tip.value = ''
  confirmAction.value = null
  void loadAll()
})

function close() {
  if (busySlug.value) return
  visible.value = false
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && visible.value) close()
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))

function askConfirm(item: BlogIndexItem, action: 'publish' | 'delete') {
  error.value = ''
  confirmAction.value = { slug: item.slug, action }
}

function isConfirming(item: BlogIndexItem, action: 'publish' | 'delete') {
  return confirmAction.value?.slug === item.slug && confirmAction.value?.action === action
}

/** 继续编辑草稿：拉取详情（含原始 HTML）→ 父级打开编辑弹窗 */
async function continueEdit(item: BlogIndexItem) {
  busySlug.value = item.slug
  error.value = ''
  try {
    const post = await getBlogDetail(item.slug)
    visible.value = false
    emit('edit', post)
  } catch (e) {
    error.value = apiErrorMessage(e, '草稿载入失败，请稍后重试')
  } finally {
    busySlug.value = ''
  }
}

/** 发布草稿：置为已发布 → 同步 AI 知识库（失败不阻断） → 刷新列表 */
async function doPublish(item: BlogIndexItem) {
  busySlug.value = item.slug
  error.value = ''
  tip.value = ''
  try {
    // 先取正文纯文本（博主可读草稿详情），供 RAG 索引；失败不阻断发布
    let plain = item.summary || ''
    try {
      const post = await getBlogDetail(item.slug)
      plain = htmlToPlainText(post.raw ?? post.html) || plain
    } catch {
      /* 正文获取失败：RAG 用摘要兜底 */
    }
    await publishArticle(item.slug)
    let ragNote = '，已同步到 AI 知识库'
    try {
      await ragIndexArticle({ slug: item.slug, title: item.title || item.slug, content: plain })
    } catch {
      ragNote = '（AI 知识库同步失败，可稍后在 AI 设置中重建）'
    }
    tip.value = `《${item.title || item.slug}》发布成功${ragNote}`
    await loadAll()
  } catch (e) {
    error.value = apiErrorMessage(e, '发布失败，请稍后重试')
  } finally {
    busySlug.value = ''
    confirmAction.value = null
  }
}

async function doDelete(item: BlogIndexItem) {
  busySlug.value = item.slug
  error.value = ''
  tip.value = ''
  try {
    await deleteArticle(item.slug)
    // 知识库向量清理：不阻塞删除结果（草稿从未索引，removed=0 亦无害；失败可在 AI 设置中重建兜底）
    ragDeleteArticle(item.slug).catch(() => {
      /* 向量删除失败不影响文章删除结果 */
    })
    tip.value = `《${item.title || item.slug}》已删除`
    await loadAll()
  } catch (e) {
    error.value = apiErrorMessage(e, '删除失败，请稍后重试')
  } finally {
    busySlug.value = ''
    confirmAction.value = null
  }
}

function viewItem(item: BlogIndexItem) {
  visible.value = false
  void router.push(`/blog/${item.slug}`)
}

function editPublished(item: BlogIndexItem) {
  visible.value = false
  void router.push(`/blog/${item.slug}/edit`)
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
          max-width: 720px;
          padding: 24px;
          border-radius: 24px;
        "
      >
        <header class="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 class="text-primary text-lg font-medium">文章管理</h2>
            <p class="text-secondary mt-1 text-xs">
              草稿不对外展示；发布后出现在博客列表与首页「最新文章」，并同步进 AI 知识库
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

        <!-- 分区切换 -->
        <div class="mb-3 flex items-center gap-2">
          <button
            type="button"
            class="rounded-xl border px-3 py-1.5 text-sm transition-colors"
            :class="tab === 'draft' ? 'brand-btn text-white' : 'text-secondary hover:text-brand'"
            @click="tab = 'draft'"
          >
            草稿（{{ drafts.length }}）
          </button>
          <button
            type="button"
            class="rounded-xl border px-3 py-1.5 text-sm transition-colors"
            :class="tab === 'published' ? 'brand-btn text-white' : 'text-secondary hover:text-brand'"
            @click="tab = 'published'"
          >
            已发布（{{ published.length }}）
          </button>
        </div>

        <!-- 列表 -->
        <div class="nice-scrollbar max-h-[46vh] space-y-2 overflow-y-auto pr-1">
          <div v-if="loading" class="text-secondary flex items-center justify-center gap-2 py-10 text-sm">
            <Loader2 :size="14" class="animate-spin" />
            加载中…
          </div>

          <template v-else>
            <!-- 草稿区 -->
            <template v-if="tab === 'draft'">
              <p v-if="drafts.length === 0" class="text-secondary py-10 text-center text-sm">
                暂无草稿
              </p>
              <div
                v-for="item in drafts"
                :key="item.slug"
                class="rounded-2xl border px-4 py-3"
                style="background-color: var(--color-card)"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0">
                    <p class="text-primary truncate text-sm font-medium">
                      {{ item.title || item.slug }}
                    </p>
                    <p class="text-secondary mt-0.5 text-xs">
                      更新于 {{ item.updated_at || item.date }}
                      <span v-if="item.summary"> · {{ item.summary }}</span>
                    </p>
                  </div>
                </div>
                <div class="mt-2 flex items-center gap-2">
                  <template v-if="isConfirming(item, 'publish')">
                    <span class="text-secondary text-xs">确认发布？</span>
                    <button
                      type="button"
                      class="brand-btn rounded-lg px-2 py-1 text-xs text-white disabled:opacity-60"
                      :disabled="busySlug === item.slug"
                      @click="doPublish(item)"
                    >
                      确认发布
                    </button>
                    <button
                      type="button"
                      class="text-secondary rounded-lg border px-2 py-1 text-xs"
                      @click="confirmAction = null"
                    >
                      取消
                    </button>
                  </template>
                  <template v-else-if="isConfirming(item, 'delete')">
                    <span class="text-secondary text-xs">确认删除？不可恢复</span>
                    <button
                      type="button"
                      class="rounded-lg px-2 py-1 text-xs text-white disabled:opacity-60"
                      style="background-color: #e5484d"
                      :disabled="busySlug === item.slug"
                      @click="doDelete(item)"
                    >
                      确认删除
                    </button>
                    <button
                      type="button"
                      class="text-secondary rounded-lg border px-2 py-1 text-xs"
                      @click="confirmAction = null"
                    >
                      取消
                    </button>
                  </template>
                  <template v-else>
                    <button
                      type="button"
                      class="text-secondary hover:text-brand flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60"
                      :disabled="busySlug === item.slug"
                      @click="continueEdit(item)"
                    >
                      <Loader2 v-if="busySlug === item.slug" :size="12" class="animate-spin" />
                      <Pencil v-else :size="12" />
                      继续编辑
                    </button>
                    <button
                      type="button"
                      class="text-secondary hover:text-brand flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60"
                      :disabled="busySlug === item.slug"
                      @click="askConfirm(item, 'publish')"
                    >
                      <Send :size="12" />
                      发布
                    </button>
                    <button
                      type="button"
                      class="text-secondary flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors hover:text-red-500 disabled:cursor-not-allowed disabled:opacity-60"
                      :disabled="busySlug === item.slug"
                      @click="askConfirm(item, 'delete')"
                    >
                      <Trash2 :size="12" />
                      删除
                    </button>
                  </template>
                </div>
              </div>
            </template>

            <!-- 已发布区 -->
            <template v-else>
              <p v-if="published.length === 0" class="text-secondary py-10 text-center text-sm">
                暂无已发布文章
              </p>
              <div
                v-for="item in published"
                :key="item.slug"
                class="rounded-2xl border px-4 py-3"
                style="background-color: var(--color-card)"
              >
                <div class="min-w-0">
                  <p class="text-primary truncate text-sm font-medium">
                    {{ item.title || item.slug }}
                  </p>
                  <p class="text-secondary mt-0.5 text-xs">发布于 {{ item.date }}</p>
                </div>
                <div class="mt-2 flex items-center gap-2">
                  <template v-if="isConfirming(item, 'delete')">
                    <span class="text-secondary text-xs">确认删除？不可恢复</span>
                    <button
                      type="button"
                      class="rounded-lg px-2 py-1 text-xs text-white disabled:opacity-60"
                      style="background-color: #e5484d"
                      :disabled="busySlug === item.slug"
                      @click="doDelete(item)"
                    >
                      确认删除
                    </button>
                    <button
                      type="button"
                      class="text-secondary rounded-lg border px-2 py-1 text-xs"
                      @click="confirmAction = null"
                    >
                      取消
                    </button>
                  </template>
                  <template v-else>
                    <button
                      type="button"
                      class="text-secondary hover:text-brand flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors"
                      @click="viewItem(item)"
                    >
                      <Eye :size="12" />
                      查看
                    </button>
                    <button
                      type="button"
                      class="text-secondary hover:text-brand flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors"
                      @click="editPublished(item)"
                    >
                      <Pencil :size="12" />
                      编辑
                    </button>
                    <button
                      type="button"
                      class="text-secondary flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors hover:text-red-500"
                      :disabled="busySlug === item.slug"
                      @click="askConfirm(item, 'delete')"
                    >
                      <Trash2 :size="12" />
                      删除
                    </button>
                  </template>
                </div>
              </div>
            </template>
          </template>
        </div>

        <p v-if="error" class="mt-3 text-xs" style="color: #e5484d">{{ error }}</p>
        <p v-else-if="tip" class="mt-3 text-xs" style="color: #2f9e44">{{ tip }}</p>

        <footer class="mt-4 flex items-center justify-between">
          <span class="text-secondary flex items-center gap-1 text-xs">
            <FileText :size="12" />
            草稿仅博主可见
          </span>
          <button
            type="button"
            class="text-secondary rounded-xl border px-4 py-2 text-sm"
            @click="close"
          >
            关闭
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>
