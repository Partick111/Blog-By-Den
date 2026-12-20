import { onBeforeUnmount, ref } from 'vue'

/**
 * 监听 visualViewport（仅弹窗打开期间启用，调用 start() / stop()）：
 * - 向 <html> 写入 --vvh = visualViewport.height（px）与 --vv-top = visualViewport.offsetTop（px），
 *   供移动端底部抽屉的容器定位与 max-height 计算（iOS 键盘弹起时布局视口不变，需贴合可视视口）；
 * - 暴露 kbOpen：window.innerHeight - 可视高度 > 120 视为虚拟键盘弹起
 *   （阈值避开 iOS 地址栏伸缩的几十像素变化；仅窄屏生效，桌面端恒为 false）。
 *
 * 说明：Android 旧版 Chrome 键盘同时缩小布局视口时差值判定可能不触发（kbOpen 不亮），
 * 但布局视口已随键盘缩小、面板自然贴键盘上缘；--vvh 始终更新，高度限制仍然生效。
 */
const KEYBOARD_DELTA = 120
const NARROW_QUERY = '(max-width: 639px)'

export function useVisualViewport() {
  const kbOpen = ref(false)
  let running = false

  function update() {
    if (typeof window === 'undefined') return
    const vv = window.visualViewport
    const height = vv ? vv.height : window.innerHeight
    const offsetTop = vv ? vv.offsetTop : 0
    document.documentElement.style.setProperty('--vvh', `${Math.round(height)}px`)
    document.documentElement.style.setProperty('--vv-top', `${Math.round(offsetTop)}px`)
    const narrow = window.matchMedia(NARROW_QUERY).matches
    kbOpen.value = narrow && window.innerHeight - height > KEYBOARD_DELTA
  }

  function start() {
    if (running || typeof window === 'undefined') return
    running = true
    update()
    window.visualViewport?.addEventListener('resize', update)
    window.visualViewport?.addEventListener('scroll', update)
    window.addEventListener('resize', update)
  }

  function stop() {
    if (!running) return
    running = false
    window.visualViewport?.removeEventListener('resize', update)
    window.visualViewport?.removeEventListener('scroll', update)
    window.removeEventListener('resize', update)
    kbOpen.value = false
    document.documentElement.style.removeProperty('--vvh')
    document.documentElement.style.removeProperty('--vv-top')
  }

  onBeforeUnmount(stop)

  return { kbOpen, start, stop }
}
