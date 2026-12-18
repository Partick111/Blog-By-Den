<script setup lang="ts">
/**
 * ImageLightbox.vue —— 通用大图预览层（生活记录时间线配图 / 编辑弹窗配图预览共用）
 *
 * 交互对齐照片墙大图预览：黑色半透明遮罩 + 居中原图（object-contain），
 * 点击任意处 / Esc / 右上角关闭按钮退出；z-index 高于页面弹窗（LifeRecordModal 为 z-[85]）。
 * src 为空时不渲染；Esc 在捕获阶段拦截，避免同时触发下层弹窗的 Esc 关闭。
 */
import { onBeforeUnmount, onMounted } from 'vue'
import { X } from 'lucide-vue-next'

const props = defineProps<{
  /** 大图地址（原图；null / 空串时不显示） */
  src: string | null
  alt?: string
}>()
const emit = defineEmits<{ close: [] }>()

function onKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape' || !props.src) return
  // 阻止事件冒泡到下层弹窗的 Esc 监听（如 LifeRecordModal 会直接关闭弹窗）
  e.preventDefault()
  e.stopPropagation()
  emit('close')
}

onMounted(() => window.addEventListener('keydown', onKeydown, true))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown, true))
</script>

<template>
  <Teleport to="body">
    <Transition name="lightbox">
      <div
        v-if="src"
        class="fixed inset-0 z-[140] flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        aria-label="大图预览"
        @click="emit('close')"
      >
        <img
          :src="src"
          :alt="alt || '大图预览'"
          class="max-h-[92vh] max-w-[94vw] cursor-zoom-out rounded-lg object-contain shadow-2xl"
        />
        <button
          type="button"
          class="text-white/90 hover:text-white fixed top-5 right-5 flex h-10 w-10 items-center justify-center rounded-full bg-white/10 transition-colors hover:bg-white/20"
          title="关闭预览（Esc）"
          aria-label="关闭预览"
          @click.stop="emit('close')"
        >
          <X :size="18" />
        </button>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.lightbox-enter-active,
.lightbox-leave-active {
  transition: opacity 0.18s ease;
}
.lightbox-enter-from,
.lightbox-leave-to {
  opacity: 0;
}
@media (prefers-reduced-motion: reduce) {
  .lightbox-enter-active,
  .lightbox-leave-active {
    transition: none;
  }
}
</style>
