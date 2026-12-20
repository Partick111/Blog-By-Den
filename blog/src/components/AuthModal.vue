<script setup lang="ts">
/**
 * AuthModal.vue —— 登录 / 注册 / 找回密码弹窗（已接通后端真实认证）
 *
 * 来源：由 AIChatEntry 在「未登录点击 AI 助手入口」或「登录态过期（401）」时弹出；
 *       登录成功后由父组件接续打开 AI 面板。
 * 说明：
 * - 注册仅创建普通读者账号（必填密保问题 + 答案，用于忘记密码时自助找回）；
 * - 登录需输入动态验证码（后端一次性校验，点击图片可刷新）；
 * - 「忘记密码」：用户名 → 查询密保问题 → 回答密保 + 设置新密码 → 回登录页；
 * - 游客浏览行为完全不受影响，页面初始加载不会自动弹出本弹窗；
 * - 账号校验与真实请求在 src/stores/auth.ts（后端接口：/api/auth/*，JWT 由 Django SimpleJWT 签发）。
 *
 * 交互：登录/注册 tab 切换、Enter 提交、关闭按钮 / Esc / 点击遮罩关闭；
 *       移动端（<640px）为底部上滑抽屉：三段式（固定头 + 滚动表单 + 固定底部按钮）、
 *       输入框 16px / 触控区 ≥44px、虚拟键盘避让（--vvh）、滚动锁、安全区、密码可见切换；
 * 视觉复用项目 .card / 圆角 / backdrop-blur 体系，与 AIChatEntry 面板保持一致的玻璃质感。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowLeft, Eye, EyeOff, RefreshCw, X } from 'lucide-vue-next'
import { useSize } from '@/composables/useSize'
import { useVisualViewport } from '@/composables/useVisualViewport'
import { lockBodyScroll, unlockBodyScroll } from '@/utils/scroll-lock'
import {
  CAPTCHA_LENGTH,
  PASSWORD_MIN,
  REGISTRATION_INVITE_REQUIRED,
  SECURITY_ANSWER_MAX,
  SECURITY_ANSWER_MIN,
  SECURITY_QUESTIONS,
  USERNAME_MAX,
  USERNAME_MIN,
  useAuthStore,
  type CaptchaChallenge
} from '@/stores/auth'

/** 由父组件控制显隐：<AuthModal v-model:open="show" @success="..." /> */
const open = defineModel<boolean>('open', { default: false })
const props = defineProps<{
  /** 顶部引导提示（如「登录已过期，请重新登录」）；为空时不展示 */
  notice?: string
}>()
const emit = defineEmits<{ success: [username: string] }>()

const auth = useAuthStore()
/** 移动端断点状态（<640px）：用于验证码占位文案等 JS 侧分支（保持 store 引用，避免解构丢失响应性） */
const sizeStore = useSize()
/** 可视视口 / 虚拟键盘状态（仅弹窗打开期间监听，见 useVisualViewport） */
const { kbOpen, start: startViewport, stop: stopViewport } = useVisualViewport()

type Mode = 'login' | 'register' | 'forgot'

const tabs = [
  { value: 'login' as const, label: '登录' },
  { value: 'register' as const, label: '注册' }
]

const mode = ref<Mode>('login')
const username = ref('')
const password = ref('')
const confirmPassword = ref('')
/** 注册密保（问题从预设清单选择，答案由后端哈希存储） */
const securityQuestion = ref<string>(SECURITY_QUESTIONS[0])
const securityAnswer = ref('')
/** 注册邀请码（仅 VITE_REGISTRATION_INVITE_REQUIRED=true 时显示并必填） */
const inviteCode = ref('')

/** 登录动态验证码（一次性：登录失败后自动换新） */
const captcha = ref<CaptchaChallenge | null>(null)
const captchaText = ref('')
const captchaLoading = ref(false)
const captchaError = ref('')
/** 验证码占位文案：移动端窄屏简化，避免被压缩截断 */
const captchaPlaceholder = computed(() =>
  sizeStore.maxSM ? '输入验证码' : `图片中 ${CAPTCHA_LENGTH} 位字符`
)
/** 密码可见性切换（key: login / register / registerConfirm / new / newConfirm） */
const passwordVisible = ref<Record<string, boolean>>({})
function togglePasswordVisible(field: string) {
  passwordVisible.value[field] = !passwordVisible.value[field]
}

/** 忘记密码：identify 输入用户名 → reset 回答密保 + 设置新密码 */
const forgotStep = ref<'identify' | 'reset'>('identify')
const forgotQuestion = ref('')
const newPassword = ref('')
const newConfirmPassword = ref('')

const error = ref('')
const infoMsg = ref('')
const submitting = ref(false)

const isRegister = computed(() => mode.value === 'register')
const isForgot = computed(() => mode.value === 'forgot')
const title = computed(() => (isForgot.value ? '找回密码' : isRegister.value ? '注册账号' : '登录'))
const subtitle = computed(() =>
  isForgot.value
    ? '通过注册时设置的密保问题重置密码'
    : '登录后即可使用 AI 助手；游客可直接浏览全部内容'
)
const submitText = computed(() => {
  if (submitting.value)
    return isForgot.value && forgotStep.value === 'identify' ? '查询中…' : '处理中…'
  if (isForgot.value) return forgotStep.value === 'identify' ? '下一步' : '重置密码'
  return isRegister.value ? '注册并登录' : '登录'
})

/** 清空密码类敏感字段与提示（保留已填用户名，便于修改后重试） */
function resetFields() {
  password.value = ''
  confirmPassword.value = ''
  securityAnswer.value = ''
  inviteCode.value = ''
  captchaText.value = ''
  captchaError.value = ''
  passwordVisible.value = {}
  forgotStep.value = 'identify'
  forgotQuestion.value = ''
  newPassword.value = ''
  newConfirmPassword.value = ''
  error.value = ''
  infoMsg.value = ''
}

function close() {
  if (submitting.value) return
  open.value = false
}

/** 点击遮罩：键盘弹起时误触概率高，不关闭弹窗（关闭按钮仍可用） */
function onMaskClick() {
  if (kbOpen.value) return
  close()
}

/** 切换登录 / 注册 / 找回：清空表单；回到登录时刷新验证码 */
function switchMode(next: Mode) {
  if (mode.value === next) return
  mode.value = next
  resetFields()
  if (next === 'login') void refreshCaptcha()
}

/** 拉取 / 刷新验证码（后端一次性挑战，失败或过期后需重新获取） */
async function refreshCaptcha() {
  captchaLoading.value = true
  captchaError.value = ''
  try {
    captcha.value = await auth.fetchCaptcha()
    captchaText.value = ''
  } catch (e) {
    captcha.value = null
    captchaError.value = e instanceof Error ? e.message : '验证码获取失败，请稍后重试'
  } finally {
    captchaLoading.value = false
  }
}

/** 表单提交：按当前模式分发（登录 / 注册 / 找回密码） */
async function submit() {
  error.value = ''
  infoMsg.value = ''
  if (isForgot.value) await submitForgot()
  else if (isRegister.value) await submitRegister()
  else await submitLogin()
}

/** 登录：前置校验（含验证码）→ store 调后端 → 成功后关闭并通知父组件 */
async function submitLogin() {
  const name = username.value.trim()
  if (!name) {
    error.value = '请输入用户名'
    return
  }
  if (name.length < USERNAME_MIN || name.length > USERNAME_MAX) {
    error.value = `用户名需为 ${USERNAME_MIN}-${USERNAME_MAX} 个字符`
    return
  }
  if (!password.value) {
    error.value = '请输入密码'
    return
  }
  if (!captcha.value) {
    await refreshCaptcha()
    error.value = '请先获取验证码'
    return
  }
  if (!captchaText.value.trim()) {
    error.value = '请输入验证码'
    return
  }

  submitting.value = true
  try {
    await auth.login(name, password.value, { id: captcha.value.id, text: captchaText.value })
    const loggedName = auth.user?.username ?? name
    open.value = false
    resetFields()
    emit('success', loggedName)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '登录失败，请稍后重试'
    // 验证码为一次性挑战（无论对错均已失效），失败后必须换新
    await refreshCaptcha()
  } finally {
    submitting.value = false
  }
}

/** 注册：含密保问题 / 答案，成功后直接进入登录态 */
async function submitRegister() {
  const name = username.value.trim()
  if (!name) {
    error.value = '请输入用户名'
    return
  }
  if (name.length < USERNAME_MIN || name.length > USERNAME_MAX) {
    error.value = `用户名需为 ${USERNAME_MIN}-${USERNAME_MAX} 个字符`
    return
  }
  if (!password.value) {
    error.value = '请输入密码'
    return
  }
  if (password.value.length < PASSWORD_MIN) {
    error.value = `密码至少 ${PASSWORD_MIN} 位`
    return
  }
  if (password.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  const answer = securityAnswer.value.trim()
  if (!answer) {
    error.value = '请输入密保答案'
    return
  }
  if (answer.length < SECURITY_ANSWER_MIN || answer.length > SECURITY_ANSWER_MAX) {
    error.value = `密保答案需为 ${SECURITY_ANSWER_MIN}-${SECURITY_ANSWER_MAX} 个字符`
    return
  }
  const invite = inviteCode.value.trim()
  if (REGISTRATION_INVITE_REQUIRED && !invite) {
    error.value = '请输入邀请码'
    return
  }

  submitting.value = true
  try {
    await auth.register(name, password.value, securityQuestion.value, answer, invite)
    const loggedName = auth.user?.username ?? name
    open.value = false
    resetFields()
    emit('success', loggedName)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '注册失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

/** 找回密码：第一步查密保问题，第二步凭答案重置（成功后回登录页） */
async function submitForgot() {
  const name = username.value.trim()

  if (forgotStep.value === 'identify') {
    if (!name) {
      error.value = '请输入用户名'
      return
    }
    submitting.value = true
    try {
      const info = await auth.getSecurityQuestion(name)
      username.value = info.username
      forgotQuestion.value = info.question
      forgotStep.value = 'reset'
    } catch (e) {
      error.value = e instanceof Error ? e.message : '密保问题查询失败，请稍后重试'
    } finally {
      submitting.value = false
    }
    return
  }

  if (!securityAnswer.value.trim()) {
    error.value = '请输入密保答案'
    return
  }
  if (newPassword.value.length < PASSWORD_MIN) {
    error.value = `新密码至少 ${PASSWORD_MIN} 位`
    return
  }
  if (newPassword.value !== newConfirmPassword.value) {
    error.value = '两次输入的新密码不一致'
    return
  }

  submitting.value = true
  try {
    const msg = await auth.resetPassword(username.value, securityAnswer.value, newPassword.value)
    resetFields()
    mode.value = 'login'
    void refreshCaptcha()
    infoMsg.value = msg || '密码已重置，请使用新密码登录'
  } catch (e) {
    error.value = e instanceof Error ? e.message : '密码重置失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && open.value) close()
}

/** 移动端聚焦字段滚入可见区（键盘弹出 / 切换字段时，延迟等待键盘动画） */
let fieldScrollTimer: number | null = null
function ensureFieldVisible(target: EventTarget | null) {
  if (!sizeStore.maxSM) return
  if (!(target instanceof HTMLElement)) return
  if (target.tagName !== 'INPUT' && target.tagName !== 'SELECT') return
  if (fieldScrollTimer !== null) window.clearTimeout(fieldScrollTimer)
  fieldScrollTimer = window.setTimeout(() => {
    fieldScrollTimer = null
    if (!open.value || !target.isConnected) return
    target.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, 250)
}

function onFieldFocus(e: FocusEvent) {
  ensureFieldVisible(e.target)
}

watch(kbOpen, v => {
  if (v) ensureFieldVisible(document.activeElement)
})

/**
 * 移动端键盘「下一项」：触屏设备（pointer: coarse）在非最后一个可编辑控件上按 Enter
 * 时聚焦下一控件；最后一个控件保持默认表单提交。桌面端沿用既有「Enter 直接提交」约定。
 */
function onFormKeydown(e: KeyboardEvent) {
  if (e.key !== 'Enter') return
  const target = e.target
  if (!(target instanceof HTMLInputElement)) return
  if (target.type !== 'text' && target.type !== 'password') return
  if (target.readOnly) return
  if (!window.matchMedia('(pointer: coarse)').matches) return
  const form = e.currentTarget as HTMLFormElement | null
  if (!form) return
  const fields = Array.from(
    form.querySelectorAll<HTMLElement>('input[type="text"], input[type="password"], select')
  ).filter(el => !(el as HTMLInputElement).disabled && !(el as HTMLInputElement).readOnly)
  const idx = fields.indexOf(target)
  if (idx < 0 || idx >= fields.length - 1) return
  e.preventDefault()
  fields[idx + 1]?.focus()
}

/** 滚动锁状态：保证 lock / unlock 成对调用（组件卸载时兜底释放） */
let scrollLocked = false
function releaseScrollLock() {
  if (!scrollLocked) return
  scrollLocked = false
  unlockBodyScroll()
}

/** 每次打开时：锁定背景滚动 + 启动视口监听，回到登录 tab 并清空表单 */
watch(open, v => {
  if (!v) {
    releaseScrollLock()
    stopViewport()
    return
  }
  if (!scrollLocked) {
    scrollLocked = true
    lockBodyScroll()
  }
  startViewport()
  mode.value = 'login'
  username.value = ''
  securityQuestion.value = SECURITY_QUESTIONS[0]
  resetFields()
  void refreshCaptcha()
})

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  releaseScrollLock()
  stopViewport()
  if (fieldScrollTimer !== null) window.clearTimeout(fieldScrollTimer)
})
</script>

<template>
  <Teleport to="body">
    <!-- 半透明遮罩：点击关闭（键盘弹起时点击不误关） -->
    <Transition name="auth-mask">
      <div
        v-if="open"
        class="fixed inset-0 z-[70] bg-black/50 backdrop-blur-[2px] sm:bg-black/40"
        aria-hidden="true"
        @click="onMaskClick"
      />
    </Transition>

    <!-- 面板：桌面居中卡片；移动端贴底全宽底部抽屉（三段式：固定头 + 滚动表单 + 固定底部按钮） -->
    <Transition name="auth-modal">
      <div
        v-if="open"
        class="auth-layer pointer-events-none fixed inset-0 z-[75] flex items-end justify-center p-0 sm:items-center sm:p-4"
        :class="{ 'kb-open': kbOpen }"
      >
        <section
          class="card auth-panel pointer-events-auto relative flex max-h-[92vh] w-[400px] max-w-full flex-col overflow-hidden !rounded-[32px] !p-0 max-sm:hover:!scale-100 max-sm:!rounded-t-[28px] max-sm:!rounded-b-none"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
        >
          <!-- 移动端顶拖把手（纯视觉，不做拖拽手势） -->
          <div class="auth-handle mt-2 sm:hidden" aria-hidden="true" />

          <header class="flex shrink-0 items-start justify-between gap-3 px-5 pt-3 sm:px-6 sm:pt-6">
            <div class="min-w-0">
              <h2 class="text-base font-medium">{{ title }}</h2>
              <p class="text-secondary mt-1 text-xs">{{ subtitle }}</p>
            </div>
            <button
              type="button"
              class="text-secondary flex h-10 w-10 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-white/60 hover:text-brand sm:h-8 sm:w-8"
              title="关闭（Esc）"
              aria-label="关闭"
              @click="close"
            >
              <X :size="16" />
            </button>
          </header>

          <!-- 表单：Enter 提交；触屏设备非末项 Enter 聚焦下一控件 -->
          <form
            class="flex min-h-0 flex-1 flex-col"
            @submit.prevent="submit"
            @keydown.enter="onFormKeydown"
            @focusin="onFieldFocus"
          >
            <!-- 滚动区：tab / 引导提示 / 表单字段 -->
            <div
              class="auth-scroll nice-scrollbar min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pt-4 sm:px-6"
            >
              <!-- 登录 / 注册 tab（找回密码为登录的子流程，不展示 tab） -->
              <div
                v-if="!isForgot"
                class="flex gap-1 rounded-2xl border p-1"
                :style="{ backgroundColor: 'var(--color-card)' }"
              >
                <button
                  v-for="item in tabs"
                  :key="item.value"
                  type="button"
                  class="flex-1 rounded-xl py-1.5 text-sm transition-colors max-sm:py-2.5"
                  :class="
                    mode === item.value ? 'bg-brand text-white' : 'text-secondary hover:text-brand'
                  "
                  @click="switchMode(item.value)"
                >
                  {{ item.label }}
                </button>
              </div>

              <!-- 找回密码：返回登录 -->
              <div v-else>
                <button
                  type="button"
                  class="text-secondary flex items-center gap-1 text-xs transition-colors hover:text-brand max-sm:py-1"
                  @click="switchMode('login')"
                >
                  <ArrowLeft :size="12" />
                  返回登录
                </button>
              </div>

              <!-- 登录引导提示（如「登录已过期，请重新登录」，由父组件传入） -->
              <p
                v-if="props.notice"
                class="mt-3 rounded-2xl border px-3 py-2 text-xs leading-relaxed"
                :style="{
                  backgroundColor: 'var(--color-card)',
                  borderColor: 'var(--color-brand)',
                  color: 'var(--color-brand)'
                }"
              >
                {{ props.notice }}
              </p>

              <div class="mt-4 space-y-3 pb-2 max-sm:space-y-4">
                <!-- ① 登录 ------------------------------------------------------- -->
                <template v-if="mode === 'login'">
                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">用户名</span>
                    <input
                      v-model="username"
                      type="text"
                      autocomplete="username"
                      autocapitalize="off"
                      autocorrect="off"
                      spellcheck="false"
                      enterkeyhint="next"
                      class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                      :style="{
                        backgroundColor: 'var(--color-input)',
                        color: 'var(--color-primary)'
                      }"
                      :placeholder="`${USERNAME_MIN}-${USERNAME_MAX} 个字符`"
                    />
                  </label>

                  <div class="block">
                    <span class="mb-1 flex items-center justify-between text-xs">
                      <label for="auth-login-password" class="text-secondary">密码</label>
                      <button
                        type="button"
                        class="text-brand transition-opacity hover:opacity-80 max-sm:py-1"
                        @click="switchMode('forgot')"
                      >
                        忘记密码？
                      </button>
                    </span>
                    <div class="relative">
                      <input
                        id="auth-login-password"
                        v-model="password"
                        :type="passwordVisible.login ? 'text' : 'password'"
                        autocomplete="current-password"
                        autocapitalize="off"
                        spellcheck="false"
                        enterkeyhint="next"
                        class="focus:border-brand w-full rounded-2xl border px-3 py-2 pr-11 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                        :style="{
                          backgroundColor: 'var(--color-input)',
                          color: 'var(--color-primary)'
                        }"
                        :placeholder="`至少 ${PASSWORD_MIN} 位`"
                      />
                      <button
                        type="button"
                        class="text-secondary absolute top-1/2 right-1 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full transition-colors hover:text-brand"
                        :aria-label="passwordVisible.login ? '隐藏密码' : '显示密码'"
                        :aria-pressed="!!passwordVisible.login"
                        @click="togglePasswordVisible('login')"
                      >
                        <EyeOff v-if="passwordVisible.login" :size="16" />
                        <Eye v-else :size="16" />
                      </button>
                    </div>
                  </div>

                  <!-- 动态验证码：点击图片刷新 -->
                  <div>
                    <span class="text-secondary mb-1 block text-xs">验证码</span>
                    <div
                      class="flex items-center gap-2 max-[359px]:flex-col max-[359px]:items-stretch"
                    >
                      <input
                        v-model="captchaText"
                        type="text"
                        autocomplete="off"
                        autocapitalize="characters"
                        spellcheck="false"
                        enterkeyhint="go"
                        :maxlength="CAPTCHA_LENGTH"
                        class="focus:border-brand min-w-0 flex-1 rounded-2xl border px-3 py-2 text-sm tracking-widest uppercase focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                        :style="{
                          backgroundColor: 'var(--color-input)',
                          color: 'var(--color-primary)'
                        }"
                        :placeholder="captchaPlaceholder"
                      />
                      <button
                        type="button"
                        class="relative h-[38px] w-[110px] shrink-0 overflow-hidden rounded-xl border transition-opacity disabled:opacity-60 max-sm:h-11 max-sm:w-24 max-[359px]:w-full"
                        :style="{
                          backgroundColor: 'var(--color-card)',
                          borderColor: 'var(--color-border)'
                        }"
                        title="看不清？点击刷新"
                        :disabled="captchaLoading"
                        @click="refreshCaptcha"
                      >
                        <img
                          v-if="captcha"
                          :src="captcha.image"
                          alt="验证码"
                          class="h-full w-full object-cover"
                        />
                        <span
                          v-else
                          class="text-secondary flex h-full w-full items-center justify-center gap-1 text-xs"
                        >
                          <RefreshCw :size="12" :class="captchaLoading ? 'animate-spin' : ''" />
                          获取验证码
                        </span>
                      </button>
                    </div>
                    <p v-if="captchaError" class="mt-1 text-[11px] text-red-500">
                      {{ captchaError }}
                    </p>
                  </div>
                </template>

                <!-- ② 注册 ------------------------------------------------------- -->
                <template v-else-if="mode === 'register'">
                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">用户名</span>
                    <input
                      v-model="username"
                      type="text"
                      autocomplete="username"
                      autocapitalize="off"
                      autocorrect="off"
                      spellcheck="false"
                      enterkeyhint="next"
                      class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                      :style="{
                        backgroundColor: 'var(--color-input)',
                        color: 'var(--color-primary)'
                      }"
                      :placeholder="`${USERNAME_MIN}-${USERNAME_MAX} 个字符`"
                    />
                  </label>

                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">密码</span>
                    <div class="relative">
                      <input
                        v-model="password"
                        :type="passwordVisible.register ? 'text' : 'password'"
                        autocomplete="new-password"
                        autocapitalize="off"
                        spellcheck="false"
                        enterkeyhint="next"
                        class="focus:border-brand w-full rounded-2xl border px-3 py-2 pr-11 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                        :style="{
                          backgroundColor: 'var(--color-input)',
                          color: 'var(--color-primary)'
                        }"
                        :placeholder="`至少 ${PASSWORD_MIN} 位`"
                      />
                      <button
                        type="button"
                        class="text-secondary absolute top-1/2 right-1 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full transition-colors hover:text-brand"
                        :aria-label="passwordVisible.register ? '隐藏密码' : '显示密码'"
                        :aria-pressed="!!passwordVisible.register"
                        @click="togglePasswordVisible('register')"
                      >
                        <EyeOff v-if="passwordVisible.register" :size="16" />
                        <Eye v-else :size="16" />
                      </button>
                    </div>
                  </label>

                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">确认密码</span>
                    <div class="relative">
                      <input
                        v-model="confirmPassword"
                        :type="passwordVisible.registerConfirm ? 'text' : 'password'"
                        autocomplete="new-password"
                        autocapitalize="off"
                        spellcheck="false"
                        enterkeyhint="next"
                        class="focus:border-brand w-full rounded-2xl border px-3 py-2 pr-11 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                        :style="{
                          backgroundColor: 'var(--color-input)',
                          color: 'var(--color-primary)'
                        }"
                        placeholder="再次输入密码"
                      />
                      <button
                        type="button"
                        class="text-secondary absolute top-1/2 right-1 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full transition-colors hover:text-brand"
                        :aria-label="passwordVisible.registerConfirm ? '隐藏密码' : '显示密码'"
                        :aria-pressed="!!passwordVisible.registerConfirm"
                        @click="togglePasswordVisible('registerConfirm')"
                      >
                        <EyeOff v-if="passwordVisible.registerConfirm" :size="16" />
                        <Eye v-else :size="16" />
                      </button>
                    </div>
                  </label>

                  <label v-if="REGISTRATION_INVITE_REQUIRED" class="block">
                    <span class="text-secondary mb-1 block text-xs">邀请码</span>
                    <input
                      v-model="inviteCode"
                      type="text"
                      autocomplete="off"
                      autocapitalize="off"
                      spellcheck="false"
                      enterkeyhint="next"
                      maxlength="100"
                      class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                      :style="{
                        backgroundColor: 'var(--color-input)',
                        color: 'var(--color-primary)'
                      }"
                      placeholder="请输入邀请码"
                    />
                  </label>

                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">
                      密保问题（忘记密码时凭答案找回）
                    </span>
                    <select
                      v-model="securityQuestion"
                      class="text-primary focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                      :style="{ backgroundColor: 'var(--color-input)' }"
                    >
                      <option v-for="q in SECURITY_QUESTIONS" :key="q" :value="q">{{ q }}</option>
                    </select>
                  </label>

                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">密保答案</span>
                    <input
                      v-model="securityAnswer"
                      type="text"
                      autocomplete="off"
                      autocapitalize="off"
                      spellcheck="false"
                      enterkeyhint="go"
                      :maxlength="SECURITY_ANSWER_MAX"
                      class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                      :style="{
                        backgroundColor: 'var(--color-input)',
                        color: 'var(--color-primary)'
                      }"
                      :placeholder="`${SECURITY_ANSWER_MIN}-${SECURITY_ANSWER_MAX} 个字符，请牢记`"
                    />
                  </label>
                </template>

                <!-- ③ 找回密码 --------------------------------------------------- -->
                <template v-else>
                  <label class="block">
                    <span class="text-secondary mb-1 block text-xs">用户名</span>
                    <input
                      v-model="username"
                      type="text"
                      autocomplete="username"
                      autocapitalize="off"
                      spellcheck="false"
                      :enterkeyhint="forgotStep === 'identify' ? 'go' : 'next'"
                      :readonly="forgotStep === 'reset'"
                      class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none read-only:opacity-70 max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                      :style="{
                        backgroundColor: 'var(--color-input)',
                        color: 'var(--color-primary)'
                      }"
                      :placeholder="`${USERNAME_MIN}-${USERNAME_MAX} 个字符`"
                    />
                  </label>

                  <template v-if="forgotStep === 'reset'">
                    <div
                      class="rounded-2xl border px-3 py-2"
                      :style="{
                        backgroundColor: 'var(--color-card)',
                        borderColor: 'var(--color-border)'
                      }"
                    >
                      <p class="text-secondary text-[11px]">密保问题</p>
                      <p class="mt-0.5 text-sm">{{ forgotQuestion }}</p>
                    </div>

                    <label class="block">
                      <span class="text-secondary mb-1 block text-xs">密保答案</span>
                      <input
                        v-model="securityAnswer"
                        type="text"
                        autocomplete="off"
                        autocapitalize="off"
                        spellcheck="false"
                        enterkeyhint="next"
                        :maxlength="SECURITY_ANSWER_MAX"
                        class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                        :style="{
                          backgroundColor: 'var(--color-input)',
                          color: 'var(--color-primary)'
                        }"
                        placeholder="请输入注册时设置的答案"
                      />
                    </label>

                    <label class="block">
                      <span class="text-secondary mb-1 block text-xs">新密码</span>
                      <div class="relative">
                        <input
                          v-model="newPassword"
                          :type="passwordVisible.new ? 'text' : 'password'"
                          autocomplete="new-password"
                          autocapitalize="off"
                          spellcheck="false"
                          enterkeyhint="next"
                          class="focus:border-brand w-full rounded-2xl border px-3 py-2 pr-11 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                          :style="{
                            backgroundColor: 'var(--color-input)',
                            color: 'var(--color-primary)'
                          }"
                          :placeholder="`至少 ${PASSWORD_MIN} 位`"
                        />
                        <button
                          type="button"
                          class="text-secondary absolute top-1/2 right-1 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full transition-colors hover:text-brand"
                          :aria-label="passwordVisible.new ? '隐藏密码' : '显示密码'"
                          :aria-pressed="!!passwordVisible.new"
                          @click="togglePasswordVisible('new')"
                        >
                          <EyeOff v-if="passwordVisible.new" :size="16" />
                          <Eye v-else :size="16" />
                        </button>
                      </div>
                    </label>

                    <label class="block">
                      <span class="text-secondary mb-1 block text-xs">确认新密码</span>
                      <div class="relative">
                        <input
                          v-model="newConfirmPassword"
                          :type="passwordVisible.newConfirm ? 'text' : 'password'"
                          autocomplete="new-password"
                          autocapitalize="off"
                          spellcheck="false"
                          enterkeyhint="go"
                          class="focus:border-brand w-full rounded-2xl border px-3 py-2 pr-11 text-sm focus:outline-none max-sm:min-h-11 max-sm:py-2.5 max-sm:text-base"
                          :style="{
                            backgroundColor: 'var(--color-input)',
                            color: 'var(--color-primary)'
                          }"
                          placeholder="再次输入新密码"
                        />
                        <button
                          type="button"
                          class="text-secondary absolute top-1/2 right-1 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full transition-colors hover:text-brand"
                          :aria-label="passwordVisible.newConfirm ? '隐藏密码' : '显示密码'"
                          :aria-pressed="!!passwordVisible.newConfirm"
                          @click="togglePasswordVisible('newConfirm')"
                        >
                          <EyeOff v-if="passwordVisible.newConfirm" :size="16" />
                          <Eye v-else :size="16" />
                        </button>
                      </div>
                    </label>
                  </template>
                </template>
              </div>
            </div>

            <!-- 固定底部：错误 / 成功提示 + 提交按钮 + 辅助说明（始终可见） -->
            <div class="auth-footer shrink-0 px-5 pt-3 pb-4 sm:px-6 sm:pb-6">
              <p v-if="error" class="mb-2 text-xs text-red-500">{{ error }}</p>
              <p v-if="infoMsg" class="mb-2 text-xs" style="color: #46a758">{{ infoMsg }}</p>

              <button
                type="submit"
                class="brand-btn w-full justify-center !rounded-2xl py-2.5 max-sm:min-h-12 max-sm:py-3 max-sm:!text-base disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="submitting"
              >
                {{ submitText }}
              </button>

              <p class="text-secondary mt-3 text-[11px] leading-relaxed">
                <template v-if="isForgot">
                  重置成功后需使用新密码重新登录；未设置密保的老账号请联系博主重置密码。
                </template>
                <template v-else-if="isRegister">
                  注册仅创建普通读者账号，密保用于忘记密码时自助找回，请务必牢记答案。
                </template>
                <template v-else>
                  还没有账号？切到「注册」即可创建普通读者账号；博主账号由后台开通。
                </template>
              </p>
              <p class="text-secondary mt-1 text-[10px] leading-relaxed max-sm:hidden">
                开发者接入：认证接口为 <code>/api/auth/</code>（Django + DRF + SimpleJWT，见
                blog_terminal/），开发期由 Vite 代理转发。
              </p>
            </div>
          </form>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
/* 移动端顶拖把手（sm:hidden 控制显隐，仅抽屉形态展示） */
.auth-handle {
  width: 36px;
  height: 4px;
  flex-shrink: 0;
  border-radius: 9999px;
  background-color: var(--color-secondary);
  opacity: 0.35;
}

/* 遮罩淡入 / 淡出 */
.auth-mask-enter-active,
.auth-mask-leave-active {
  transition: opacity 0.24s ease;
}
.auth-mask-enter-from,
.auth-mask-leave-to {
  opacity: 0;
}

/* 面板淡入 + 轻微放大（桌面端） */
.auth-modal-enter-active,
.auth-modal-leave-active {
  transition:
    opacity 0.24s ease,
    transform 0.24s cubic-bezier(0.4, 0, 0.2, 1);
}
.auth-modal-enter-from,
.auth-modal-leave-to {
  opacity: 0;
  transform: scale(0.96);
}

/* ---- 移动端（<640px）：底部上滑抽屉 ---- */
@media (max-width: 639px) {
  /* 键盘弹起：iOS 上布局视口不随键盘缩小，容器需贴合 visualViewport（可视视口）
     使 items-end 的面板贴到键盘上缘，而不是被键盘盖住 */
  .auth-layer.kb-open {
    top: var(--vv-top, 0px);
    bottom: auto;
    height: var(--vvh, 100dvh);
  }

  /* 贴底全宽 + dvh 限高（虚拟键盘弹起时跟随 --vvh 收缩；旧环境回退 vh） */
  .auth-panel {
    width: 100%;
    max-width: none;
    max-height: 88vh;
    max-height: min(88dvh, calc(var(--vvh, 100dvh) - 12px));
  }
  .auth-layer.kb-open .auth-panel {
    max-height: calc(var(--vvh, 100dvh) - 12px);
  }

  /* 底部安全区：键盘弹起（kb-open）时归零，避免与键盘之间多出空隙 */
  .auth-footer {
    padding-bottom: calc(1rem + env(safe-area-inset-bottom, 0px));
  }
  .auth-layer.kb-open .auth-footer {
    padding-bottom: 1rem;
  }

  /* 底部上滑进出场（覆盖桌面 scale 动画；容器贴合视口，translateY(100%) 恰好滑出底边） */
  .auth-modal-enter-from,
  .auth-modal-leave-to {
    opacity: 1;
    transform: translateY(100%);
  }
}

@media (prefers-reduced-motion: reduce) {
  .auth-mask-enter-active,
  .auth-mask-leave-active,
  .auth-modal-enter-active,
  .auth-modal-leave-active {
    transition: none;
  }
}
</style>
