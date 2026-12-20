/**
 * body 滚动锁：弹窗 / 抽屉打开期间阻止背景页面滚动（消除 iOS 滚动穿透）。
 *
 * - iOS 上仅 overflow: hidden 不可靠，需 position: fixed + top: -scrollY 固定住 body；
 * - 引用计数支持多个弹窗叠加时成对加锁 / 解锁，不会提前解锁；
 * - 解锁时还原原始内联样式并恢复滚动位置；桌面端补偿滚动条宽度避免页面横向跳动。
 */
interface SavedBodyStyle {
  position: string
  top: string
  left: string
  right: string
  width: string
  paddingRight: string
  overflow: string
}

let lockCount = 0
let savedScrollY = 0
let savedStyle: SavedBodyStyle | null = null

export function lockBodyScroll(): void {
  if (typeof document === 'undefined') return
  if (lockCount++ > 0) return
  const body = document.body
  savedScrollY = window.scrollY
  savedStyle = {
    position: body.style.position,
    top: body.style.top,
    left: body.style.left,
    right: body.style.right,
    width: body.style.width,
    paddingRight: body.style.paddingRight,
    overflow: body.style.overflow
  }
  /* 桌面端补偿滚动条宽度；移动端覆盖层滚动条宽度为 0，无需补偿 */
  const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth
  body.style.position = 'fixed'
  body.style.top = `-${savedScrollY}px`
  body.style.left = '0'
  body.style.right = '0'
  body.style.width = '100%'
  body.style.overflow = 'hidden'
  if (scrollbarWidth > 0) body.style.paddingRight = `${scrollbarWidth}px`
}

export function unlockBodyScroll(): void {
  if (typeof document === 'undefined') return
  if (lockCount === 0) return
  if (--lockCount > 0) return
  const body = document.body
  if (savedStyle) {
    body.style.position = savedStyle.position
    body.style.top = savedStyle.top
    body.style.left = savedStyle.left
    body.style.right = savedStyle.right
    body.style.width = savedStyle.width
    body.style.paddingRight = savedStyle.paddingRight
    body.style.overflow = savedStyle.overflow
    savedStyle = null
  } else {
    body.style.position = ''
    body.style.top = ''
    body.style.left = ''
    body.style.right = ''
    body.style.width = ''
    body.style.paddingRight = ''
    body.style.overflow = ''
  }
  window.scrollTo(0, savedScrollY)
}
