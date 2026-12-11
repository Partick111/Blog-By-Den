<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import HomeDraggableLayer from '@/components/HomeDraggableLayer.vue'
import WriteArticleModal from '@/components/WriteArticleModal.vue'
import ArticleManageModal from '@/components/ArticleManageModal.vue'
import { useCenter } from '@/composables/useCenter'
import { useConfigStore } from '@/stores/config'
import { useAuthStore } from '@/stores/auth'
import { CARD_SPACING } from '@/consts'
import type { BlogPost } from '@/types/blog'

const center = useCenter()
const config = useConfigStore()
const auth = useAuthStore()
const cs = computed(() => config.cardStyles)

/* ---- 写文章弹窗（新建 / 草稿编辑两种模式） ---- */
const showWrite = ref(false)
/** 文章管理弹窗 */
const showManage = ref(false)
/** 编辑模式载入的草稿详情（null = 新建） */
const editingPost = ref<BlogPost | null>(null)
const publishedTip = ref('')
let tipTimer: number | null = null

const styles = computed(() => cs.value.writeButtons)
const hi = computed(() => cs.value.hiCard)
const clock = computed(() => cs.value.clockCard)

const x = computed(() => center.x + CARD_SPACING + (hi.value.width ?? 0) / 2)
const y = computed(
  () =>
    center.y -
    (clock.value.offset ?? 0) -
    (styles.value.height ?? 0) -
    CARD_SPACING / 2 -
    (clock.value.height ?? 0)
)

function goWrite() {
  editingPost.value = null
  showWrite.value = true
}

function goManage() {
  showManage.value = true
}

/** 文章管理「继续编辑」：关闭管理弹窗，以编辑模式打开写文章弹窗 */
function onManageEdit(post: BlogPost) {
  showManage.value = false
  editingPost.value = post
  showWrite.value = true
}

function showTip(message: string) {
  if (tipTimer !== null) window.clearTimeout(tipTimer)
  publishedTip.value = message
  tipTimer = window.setTimeout(() => {
    publishedTip.value = ''
    tipTimer = null
  }, 4000)
}

function onPublished(article: { slug: string; title: string }) {
  const name = article.title.length > 10 ? `${article.title.slice(0, 10)}…` : article.title
  showTip(`已发布《${name}》`)
}

function onSaved(article: { slug: string; title: string }) {
  const name = article.title.length > 10 ? `${article.title.slice(0, 10)}…` : article.title
  showTip(`已存草稿《${name}》`)
}

onBeforeUnmount(() => {
  if (tipTimer !== null) window.clearTimeout(tipTimer)
})
</script>

<template>
  <!-- 写文章入口仅博主（is_superuser 超级管理员）可见，游客与普通读者不渲染该卡片 -->
  <HomeDraggableLayer
    v-if="styles?.enabled !== false && auth.isSuperuser"
    card-key="writeButtons"
    :x="x"
    :y="y"
    :width="styles.width"
    :height="styles.height"
    :order="styles.order"
  >
    <div class="relative flex h-full w-full items-center justify-center gap-2 rounded-xl">
      <button
        class="brand-btn font-averia flex items-center gap-2 whitespace-nowrap text-lg text-white transition-transform hover:scale-105"
        @click="goWrite"
      >
        写文章
      </button>
      <button
        class="text-secondary hover:text-primary font-averia flex items-center gap-2 whitespace-nowrap rounded-xl border px-3 py-2.5 text-base transition-colors"
        title="管理草稿与已发布文章"
        @click="goManage"
      >
        文章管理
      </button>
      <span
        v-if="publishedTip"
        class="text-secondary absolute top-full left-3 mt-1 text-xs whitespace-nowrap"
      >
        {{ publishedTip }}
      </span>
    </div>
  </HomeDraggableLayer>

  <WriteArticleModal v-model="showWrite" :edit-post="editingPost" @published="onPublished" @saved="onSaved" />
  <ArticleManageModal v-model="showManage" @edit="onManageEdit" />
</template>
