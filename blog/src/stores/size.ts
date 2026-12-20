import { defineStore } from 'pinia'
import { ref } from 'vue'

/** 手机窄屏断点（<640px）：底部悬浮按钮让位、窄屏专属 UI 分支 */
const SM_BREAKPOINT = 640
/** 桌面散点布局最小宽度：手机横屏 CSS 宽度最大约 932px，宽于 1024 才视为桌面级窗口 */
const DESKTOP_MIN_WIDTH = 1024
/** 桌面散点布局最小高度：手机横屏高度约 375~430px，仅排除手机横屏，不误伤桌面小窗口 */
const DESKTOP_MIN_HEIGHT = 520

/**
 * 视口尺寸与布局模式（响应式）
 *
 * - maxSM：窗口宽度 < 640px（手机竖屏）
 * - dashboardLayout：桌面散点布局开关——仅「宽 ≥1024 + 高 ≥520 + 精确指针（鼠标）」时开启；
 *   手机竖屏 / 横屏（如 812×375）、平板（pointer: coarse）、窄桌面窗口一律走紧凑流式布局，
 *   避免绝对坐标散点溢出裁切。
 *
 * 注意：消费方必须保留 store 引用（const sizeStore = useSizeStore(); sizeStore.dashboardLayout），
 * 切勿解构（const { dashboardLayout } = useSizeStore()）——解构会丢失响应性，旋转屏幕后不更新。
 */
export const useSizeStore = defineStore('size', () => {
  const maxSM = ref(false)
  const dashboardLayout = ref(false)
  const init = ref(false)

  function update() {
    const w = window.innerWidth
    const h = window.innerHeight
    const coarse = window.matchMedia?.('(pointer: coarse)')?.matches ?? false
    maxSM.value = w < SM_BREAKPOINT
    dashboardLayout.value = w >= DESKTOP_MIN_WIDTH && h >= DESKTOP_MIN_HEIGHT && !coarse
  }

  let timer: number | null = null
  /** 视口变化：立即更新一次，再延迟补一次（部分手机旋转后 innerWidth/innerHeight 异步稳定） */
  function onViewportChange() {
    update()
    if (timer !== null) window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      timer = null
      update()
    }, 200)
  }

  let bound = false
  /** 绑定视口监听（幂等，可重复调用；main.ts 在挂载前先行初始化） */
  function initSize() {
    if (typeof window === 'undefined' || bound) return
    bound = true
    update()
    init.value = true
    window.addEventListener('resize', onViewportChange)
    window.addEventListener('orientationchange', onViewportChange)
    window.visualViewport?.addEventListener('resize', onViewportChange)
  }

  return { maxSM, dashboardLayout, init, initSize }
})
