<script setup lang="ts">
/**
 * ArtWallModal.vue —— 首页美术图卡片点击后的「照片墙」弹窗
 *
 * 以瀑布流（CSS columns，保留原图比例）展示 siteContent.artImages 的全部图片；
 * 点击单张叠加大图预览（lightbox），点任意处 / Esc / 关闭按钮逐层退出。
 * 图片来源：public/images/art/ 下的文件，在 site-content 的 artImages 数组登记
 * { id, url } 即可出现在墙内（顺序即数组顺序）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Images, Loader2, Plus, Star, Trash2, X } from 'lucide-vue-next'
import { useConfigStore } from '@/stores/config'
import { useArtStore } from '@/stores/art'
import { useAuthStore } from '@/stores/auth'

const visible = defineModel<boolean>('open', { default: false })

const config = useConfigStore()
const site = computed(() => config.siteContent)
/** 内置图（site-content 登记的 public/images/art 文件） */
const images = computed(() => site.value.artImages ?? [])

const auth = useAuthStore()
const artStore = useArtStore()

/** 照片墙单张：服务端上传的图带 file（可删除），内置图只有 key/url */
interface WallItem {
  key: string
  /** 原图（大图预览用） */
  url: string
  /** 缩略图（瀑布流展示用，体积远小于原图；空时回退 url） */
  thumb?: string
  file?: string
}

/** 合并渲染列表：服务端上传（新图在前）+ 内置图 */
const wallImages = computed<WallItem[]>(() => [
  ...artStore.images.map(i => ({ key: `media:${i.file}`, url: i.url, thumb: i.thumb, file: i.file })),
  ...images.value.map(i => ({ key: `builtin:${i.id}`, url: i.url }))
])

/** 大图预览目标（null 表示未打开预览层） */
const preview = ref<string | null>(null)

/* ---- 博主上传 / 删除（入口仅博主可见，实际权限由后端校验） ---- */
const fileInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
/** 正在删除的文件名（null 表示无删除进行中） */
const removing = ref<string | null>(null)
/** 正在设为封面的图片 url（空串表示无进行中） */
const settingCover = ref('')
const uploadTip = ref('')
const uploadError = ref('')

function pickFiles() {
  if (uploading.value) return
  fileInput.value?.click()
}

async function onFilesPicked(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = '' // 允许再次选择同一文件
  if (!files.length) return
  uploading.value = true
  uploadTip.value = ''
  uploadError.value = ''
  try {
    const { uploaded, failed } = await artStore.uploadImages(files)
    if (uploaded > 0) uploadTip.value = `已添加 ${uploaded} 张照片`
    if (failed.length) uploadError.value = `失败 ${failed.length} 张：${failed.join('；')}`
  } finally {
    uploading.value = false
  }
}

async function removeImage(item: WallItem) {
  if (!item.file || removing.value) return
  if (!window.confirm(`删除「${item.file}」？该操作不可恢复`)) return
  removing.value = item.file
  uploadTip.value = ''
  uploadError.value = ''
  try {
    const err = await artStore.removeImage(item.file)
    if (err) uploadError.value = err
    else uploadTip.value = '已删除 1 张照片'
  } finally {
    removing.value = null
  }
}

/** 是否已是当前首页封面 */
function isCover(item: WallItem): boolean {
  return artStore.coverUrl === item.url
}

/** 设为首页封面（存在后端，访客与所有设备看到同一张） */
async function makeCover(item: WallItem) {
  if (settingCover.value || isCover(item)) return
  settingCover.value = item.url
  uploadTip.value = ''
  uploadError.value = ''
  try {
    const err = await artStore.setCover(item.url)
    if (err) uploadError.value = err
    else uploadTip.value = '已设为首页封面'
  } finally {
    settingCover.value = ''
  }
}

function close() {
  // 预览层开着时先收起预览，再次关闭才退出照片墙
  if (preview.value) {
    preview.value = null
    return
  }
  visible.value = false
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && visible.value) close()
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))

// 打开时刷新服务端列表（同步其他端的上传/删除）；关闭时重置预览状态
watch(visible, v => {
  if (v) void artStore.load()
  else preview.value = null
})
</script>

<template>
  <Teleport to="body">
    <!-- 全屏面板：照片墙铺满视口，头部固定、内容区独立滚动 -->
    <Transition name="artwall-modal">
      <div
        v-if="visible"
        class="artwall-panel fixed inset-0 z-[125] flex flex-col"
        role="dialog"
        aria-modal="true"
        aria-label="照片墙"
      >
        <header
          class="flex items-center gap-3 border-b px-4 py-3 md:px-8 md:py-4"
          style="border-color: var(--color-border)"
        >
          <span
            class="text-brand flex h-9 w-9 shrink-0 items-center justify-center rounded-full border"
            :style="{ backgroundColor: 'var(--color-card)', borderColor: 'var(--color-border)' }"
          >
            <Images :size="16" />
          </span>
          <div class="min-w-0 flex-1">
            <h2 class="text-base font-medium">照片墙</h2>
            <p class="text-secondary mt-0.5 text-xs">
              共 {{ wallImages.length }} 张 · 点击图片放大查看 · Esc 退出
            </p>
          </div>
          <button
            v-if="auth.isSuperuser"
            type="button"
            class="text-secondary hover:text-brand flex h-9 w-9 items-center justify-center rounded-full transition-colors hover:bg-white/60"
            :disabled="uploading"
            title="添加照片（上传到服务端照片墙）"
            aria-label="添加照片"
            @click="pickFiles"
          >
            <Loader2 v-if="uploading" :size="18" class="animate-spin" />
            <Plus v-else :size="18" />
          </button>
          <button
            type="button"
            class="text-secondary hover:text-brand flex h-9 w-9 items-center justify-center rounded-full transition-colors hover:bg-white/60"
            title="关闭（Esc）"
            aria-label="关闭"
            @click="close"
          >
            <X :size="18" />
          </button>
        </header>

        <!-- 上传入口（仅博主可见；选择后逐张上传到服务端照片墙 MEDIA_ROOT/art/） -->
        <input
          ref="fileInput"
          type="file"
          multiple
          accept=".jpg,.jpeg,.png,.webp,.gif,image/jpeg,image/png,image/webp,image/gif"
          class="hidden"
          @change="onFilesPicked"
        />

        <!-- 上传 / 删除结果提示 -->
        <div
          v-if="uploadError || uploadTip"
          class="px-4 pt-2 text-xs leading-relaxed md:px-8"
          :style="{ color: uploadError ? '#e5484d' : '#2da44e' }"
        >
          {{ uploadError || uploadTip }}
        </div>

        <!-- 瀑布流：保留每张图原始比例，多列铺满全屏 -->
        <div class="nice-scrollbar flex-1 overflow-y-auto px-3 py-3 md:px-6 md:py-5">
          <div
            v-if="wallImages.length"
            class="columns-2 gap-3 sm:columns-3 md:columns-4 md:gap-4 2xl:columns-5"
          >
            <figure
              v-for="img in wallImages"
              :key="img.key"
              class="group relative mb-3 break-inside-avoid md:mb-4"
            >
              <img
                :src="img.thumb || img.url"
                :alt="`照片墙图片 ${img.key}`"
                loading="lazy"
                decoding="async"
                class="w-full cursor-zoom-in rounded-2xl object-cover shadow-sm transition-all duration-300 hover:scale-[1.02] hover:shadow-lg"
                @click="preview = img.url"
              />
              <!-- 博主操作：设为首页封面（星标常亮表示当前封面）/ 删除（内置图不可删） -->
              <div
                v-if="auth.isSuperuser"
                class="absolute top-2 right-2 flex gap-1.5 transition-opacity"
                :class="isCover(img) ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'"
              >
                <button
                  type="button"
                  class="flex h-7 w-7 items-center justify-center rounded-full bg-black/50 text-white transition-colors hover:bg-black/70"
                  :disabled="settingCover !== ''"
                  :title="isCover(img) ? '当前首页封面' : '设为首页封面'"
                  :aria-label="isCover(img) ? '当前首页封面' : '设为首页封面'"
                  @click.stop="makeCover(img)"
                >
                  <Loader2 v-if="settingCover === img.url" :size="14" class="animate-spin" />
                  <Star
                    v-else
                    :size="14"
                    :class="isCover(img) ? 'fill-amber-400 text-amber-400' : ''"
                  />
                </button>
                <button
                  v-if="img.file"
                  type="button"
                  class="flex h-7 w-7 items-center justify-center rounded-full bg-black/50 text-white transition-colors hover:bg-black/70"
                  :disabled="removing !== null"
                  title="删除这张照片"
                  aria-label="删除照片"
                  @click.stop="removeImage(img)"
                >
                  <Loader2 v-if="removing === img.file" :size="14" class="animate-spin" />
                  <Trash2 v-else :size="14" />
                </button>
              </div>
            </figure>
          </div>
          <p v-else class="text-secondary py-16 text-center text-sm">
            <template v-if="artStore.loading">正在读取照片墙…</template>
            <template v-else-if="artStore.loadError">
              照片墙读取失败：{{ artStore.loadError }}
            </template>
            <template v-else-if="auth.isSuperuser">
              还没有照片，点击右上角 + 上传第一张
            </template>
            <template v-else>照片墙还是空的，稍后再来看看吧</template>
          </p>
        </div>
      </div>
    </Transition>

    <!-- 大图预览（叠在照片墙之上，点任意处收起） -->
    <Transition name="artwall-preview">
      <div
        v-if="visible && preview"
        class="fixed inset-0 z-[130] flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        aria-label="大图预览"
        @click="preview = null"
      >
        <img
          :src="preview"
          alt="大图预览"
          class="max-h-[92vh] max-w-[94vw] cursor-zoom-out rounded-lg object-contain shadow-2xl"
        />
        <button
          type="button"
          class="text-white/90 hover:text-white fixed top-5 right-5 flex h-10 w-10 items-center justify-center rounded-full bg-white/10 transition-colors hover:bg-white/20"
          title="关闭预览（Esc）"
          aria-label="关闭预览"
          @click.stop="preview = null"
        >
          <X :size="18" />
        </button>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
/* 全屏面板背景：白天浅色 50% 透明，夜间深色 50% 透明，让下层星空/页面氛围隐约透出
   （这里不用 backdrop-filter，避免夜间滚动时逐帧重采样卡顿）
   注意：夜间规则必须整体放进 :global()，否则编译后 .artwall-panel 会被截掉，
   变成给 html 设背景，面板仍拿 transparent。 */
.artwall-panel {
  background-color: rgba(238, 238, 238, 0.5);
}
:global(html.night .artwall-panel) {
  background-color: rgba(11, 18, 34, 0.5);
}

.artwall-modal-enter-active {
  transition:
    opacity 0.22s ease,
    transform 0.22s ease;
}
.artwall-modal-leave-active {
  transition:
    opacity 0.15s ease,
    transform 0.15s ease;
}
.artwall-modal-enter-from,
.artwall-modal-leave-to {
  opacity: 0;
  transform: scale(0.99);
}

.artwall-preview-enter-active,
.artwall-preview-leave-active {
  transition: opacity 0.18s ease;
}
.artwall-preview-enter-from,
.artwall-preview-leave-to {
  opacity: 0;
}
</style>
