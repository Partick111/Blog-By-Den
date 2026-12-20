import { useSizeStore } from '@/stores/size'

/**
 * 响应式视口尺寸与布局模式（对齐蓝本 use-size）
 *
 * 返回 store 引用本身，消费方须通过 `sizeStore.xxx` 访问以保持响应性；
 * 不要解构（const { maxSM } = useSize() 会得到静态快照，屏幕旋转后不会更新）。
 */
export function useSize() {
  const store = useSizeStore()
  return store
}
