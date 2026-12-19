<script setup lang="ts">
/**
 * LifeRecordModal.vue —— 「生活记录」新增 / 编辑弹窗
 *
 * 由生活记录页 LifeView 的「添加动态」/ 每条记录的编辑按钮打开（仅博主可见入口）；
 * 字段：日期（默认今天）/ 标题（必填）/ 心情 emoji（可选）/ 正文（必填）/ 配图（可选，多选上传到服务端媒体库，
 * 预览用缩略图、点击查看原图大图；写入记录仍只保存原图 URL）。
 * 配图生命周期：上传即落盘，移除本次上传未保存的图 / 取消关闭弹窗时调用清理接口即时回收；
 * 已有配图在保存 / 删除记录时由后端清理不再被引用的文件（含缩略图）。
 * record 为空时新增，否则编辑现有记录；提交写入后端接口（仅博主），成功后关闭并 emit('saved')。
 * 交互与视觉：对齐 ShareLinkModal（Esc / 遮罩关闭、玻璃质感弹窗）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ImagePlus, Loader2, NotebookPen, X } from 'lucide-vue-next'
import ImageLightbox from '@/components/ImageLightbox.vue'
import { useLifeRecordsStore, type LifeRecord } from '@/stores/life-records'
import { cleanupLifeImages, uploadLifeImage } from '@/api/content'

const visible = defineModel<boolean>('open', { default: false })
/** 编辑目标：null 表示新增 */
const props = defineProps<{ record?: LifeRecord | null }>()
const emit = defineEmits<{ saved: [] }>()

const store = useLifeRecordsStore()

const isEdit = computed(() => !!props.record)

const date = ref('')
const title = ref('')
const mood = ref('')
const content = ref('')
/** 配图项：url 原图（保存 / 大图预览），thumb 缩略图（预览展示，空串回退原图） */
interface ModalImage {
  url: string
  thumb: string
}
/** 配图列表（上传成功后自动追加，可逐张移除） */
const images = ref<ModalImage[]>([])
/** 大图预览目标（原图 URL；null 表示未打开） */
const preview = ref<string | null>(null)
const error = ref('')
/** 提交中：禁用保存按钮，避免重复请求 */
const saving = ref(false)

/* ---- 配图上传（仅博主，权限由后端校验） ---- */
const fileInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
/** 本次弹窗打开期间上传成功、尚未保存的配图 URL（移除 / 关闭时即时清理，避免孤儿文件） */
const sessionUploads = new Set<string>()

/** 清理本次会话中未保存的上传（服务端会再次确认无记录引用；失败静默忽略） */
function flushSessionUploads() {
  if (!sessionUploads.size) return
  const urls = [...sessionUploads]
  sessionUploads.clear()
  void cleanupLifeImages(urls)
}

/** 移除配图：本次上传未保存的立即回收文件；已有配图在保存时由后端清理 */
function removeImage(index: number) {
  const [removed] = images.value.splice(index, 1)
  if (removed && sessionUploads.delete(removed.url)) {
    void cleanupLifeImages([removed.url])
  }
}

function pickImages() {
  if (uploading.value) return
  fileInput.value?.click()
}

async function onImagesPicked(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = '' // 允许再次选择同一文件
  if (!files.length) return
  uploading.value = true
  error.value = ''
  try {
    for (const file of files) {
      const uploaded = await uploadLifeImage(file)
      images.value.push(uploaded)
      sessionUploads.add(uploaded.url)
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : '图片上传失败，请稍后重试'
  } finally {
    uploading.value = false
  }
}

/** 本地日期 YYYY-MM-DD（避免 toISOString 的时区偏移） */
function todayLocal(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function close() {
  visible.value = false
}

async function submit() {
  error.value = ''
  const finalTitle = title.value.trim()
  const finalContent = content.value.trim()
  const finalDate = date.value.trim()

  if (!finalDate) {
    error.value = '请选择日期'
    return
  }
  if (!finalTitle) {
    error.value = '请填写标题'
    return
  }
  if (!finalContent) {
    error.value = '请填写正文内容'
    return
  }

  const payload = {
    date: finalDate,
    title: finalTitle,
    content: finalContent,
    mood: mood.value.trim(),
    images: images.value.map(img => img.url)
  }

  saving.value = true
  try {
    if (props.record) await store.saveRecord(props.record.id, payload)
    else await store.addRecord(payload)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败，请稍后重试'
    return
  } finally {
    saving.value = false
  }
  // 保存成功后这些上传已被记录引用，不再作为「未保存上传」清理
  sessionUploads.clear()
  visible.value = false
  emit('saved')
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && visible.value) close()
}

/** 每次打开时重置表单：编辑模式回填记录，新增模式留空；关闭时回收未保存的上传 */
watch(visible, v => {
  preview.value = null
  if (!v) {
    flushSessionUploads()
    return
  }
  error.value = ''
  const record = props.record
  if (record) {
    date.value = record.date
    title.value = record.title
    mood.value = record.mood ?? ''
    content.value = record.content
    images.value = (record.images ?? []).map((url, i) => ({
      url,
      thumb: record.image_thumbs?.[i] || ''
    }))
  } else {
    date.value = todayLocal()
    title.value = ''
    mood.value = ''
    content.value = ''
    images.value = []
  }
})

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  flushSessionUploads()
})
</script>

<template>
  <Teleport to="body">
    <!-- 遮罩：点击关闭；z-index 高于 AI 面板（60） -->
    <Transition name="life-mask">
      <div
        v-if="visible"
        class="fixed inset-0 z-[80] bg-black/40 backdrop-blur-[2px]"
        aria-hidden="true"
        @click="close"
      />
    </Transition>

    <!-- 编辑面板：居中显示 -->
    <Transition name="life-modal">
      <div
        v-if="visible"
        class="pointer-events-none fixed inset-0 z-[85] flex items-center justify-center p-4"
      >
        <section
          class="card life-panel pointer-events-auto relative w-[460px] max-w-full !rounded-[28px] !p-6"
          role="dialog"
          aria-modal="true"
          :aria-label="isEdit ? '编辑动态' : '添加动态'"
        >
          <header class="flex items-start gap-3">
            <span
              class="text-brand flex h-9 w-9 shrink-0 items-center justify-center rounded-full border"
              :style="{ backgroundColor: 'var(--color-card)', borderColor: 'var(--color-border)' }"
            >
              <NotebookPen :size="16" />
            </span>
            <div class="min-w-0 flex-1">
              <h2 class="text-base font-medium">{{ isEdit ? '编辑动态' : '添加动态' }}</h2>
              <p class="text-secondary mt-0.5 text-xs">
                {{
                  isEdit
                    ? '修改后的内容会立刻更新到时间线'
                    : '记录一条新的生活动态，会出现在时间线最前'
                }}
              </p>
            </div>
            <button
              type="button"
              class="text-secondary flex h-8 w-8 items-center justify-center rounded-full transition-colors hover:bg-white/60 hover:text-brand"
              title="关闭（Esc）"
              aria-label="关闭"
              @click="close"
            >
              <X :size="16" />
            </button>
          </header>

          <div class="mt-4 space-y-3">
            <div class="flex gap-3">
              <div class="flex-1">
                <span class="text-secondary mb-1 block text-xs">日期</span>
                <input
                  v-model="date"
                  type="date"
                  class="text-primary w-full rounded-2xl border px-3 py-2 text-sm outline-none"
                  style="background-color: var(--color-card)"
                />
              </div>
              <div class="w-28">
                <span class="text-secondary mb-1 block text-xs">心情（可选）</span>
                <input
                  v-model="mood"
                  type="text"
                  maxlength="8"
                  placeholder="🌱"
                  class="text-primary w-full rounded-2xl border px-3 py-2 text-sm outline-none"
                  style="background-color: var(--color-card)"
                />
              </div>
            </div>
            <div>
              <span class="text-secondary mb-1 block text-xs">标题</span>
              <input
                v-model="title"
                type="text"
                maxlength="60"
                placeholder="例如：周末去看了猫"
                class="text-primary w-full rounded-2xl border px-3 py-2 text-sm outline-none"
                style="background-color: var(--color-card)"
              />
            </div>
            <div>
              <span class="text-secondary mb-1 block text-xs">正文</span>
              <textarea
                v-model="content"
                rows="5"
                maxlength="1000"
                placeholder="记录一下今天的点滴…"
                class="text-primary w-full resize-none rounded-2xl border px-3 py-2 text-sm leading-relaxed outline-none"
                style="background-color: var(--color-card)"
              />
            </div>
            <div>
              <span class="text-secondary mb-1 block text-xs">配图（可选，可多选上传）</span>
              <!-- 已选配图：缩略图预览（点击查看原图大图），悬停可移除（未保存的上传立即清理，已有配图保存后由后端清理） -->
              <div v-if="images.length" class="mb-2 grid grid-cols-4 gap-2">
                <div v-for="(img, i) in images" :key="`${img.url}-${i}`" class="group relative">
                  <img
                    :src="img.thumb || img.url"
                    :alt="`配图 ${i + 1}`"
                    class="h-16 w-full cursor-zoom-in rounded-xl border object-cover"
                    style="border-color: var(--color-border)"
                    title="点击查看大图"
                    @click="preview = img.url"
                  />
                  <button
                    type="button"
                    class="absolute -top-1.5 -right-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-black/60 text-white opacity-0 transition-opacity group-hover:opacity-100"
                    title="移除这张图"
                    aria-label="移除配图"
                    @click="removeImage(i)"
                  >
                    <X :size="10" />
                  </button>
                </div>
              </div>
              <button
                type="button"
                class="text-secondary hover:text-brand flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60"
                :disabled="uploading"
                @click="pickImages"
              >
                <Loader2 v-if="uploading" :size="12" class="animate-spin" />
                <ImagePlus v-else :size="12" />
                {{ uploading ? '上传中…' : '上传图片' }}
              </button>
              <input
                ref="fileInput"
                type="file"
                multiple
                accept=".jpg,.jpeg,.png,.webp,.gif,image/jpeg,image/png,image/webp,image/gif"
                class="hidden"
                @change="onImagesPicked"
              />
            </div>
          </div>

          <p v-if="error" class="mt-3 text-xs" style="color: #e5484d">{{ error }}</p>

          <footer class="mt-5 flex items-center justify-end gap-3">
            <button
              type="button"
              class="text-secondary rounded-xl border px-4 py-2 text-sm transition-colors hover:text-brand"
              @click="close"
            >
              取消
            </button>
            <button
              type="button"
              class="brand-btn rounded-xl px-5 py-2 text-sm text-white disabled:cursor-not-allowed disabled:opacity-60"
              :disabled="saving"
              @click="submit"
            >
              {{ saving ? '保存中…' : isEdit ? '保存修改' : '添加' }}
            </button>
          </footer>
        </section>
      </div>
    </Transition>

    <!-- 大图预览（叠在编辑弹窗之上，点任意处 / Esc 关闭，仅关闭预览不关闭弹窗） -->
    <ImageLightbox :src="preview" alt="配图大图预览" @close="preview = null" />
  </Teleport>
</template>

<style scoped>
.life-mask-enter-active,
.life-mask-leave-active {
  transition: opacity 0.24s ease;
}
.life-mask-enter-from,
.life-mask-leave-to {
  opacity: 0;
}

.life-modal-enter-active,
.life-modal-leave-active {
  transition:
    opacity 0.24s ease,
    transform 0.24s cubic-bezier(0.4, 0, 0.2, 1);
}
.life-modal-enter-from,
.life-modal-leave-to {
  opacity: 0;
  transform: scale(0.96);
}

@media (prefers-reduced-motion: reduce) {
  .life-mask-enter-active,
  .life-mask-leave-active,
  .life-modal-enter-active,
  .life-modal-leave-active {
    transition: none;
  }
}
</style>
