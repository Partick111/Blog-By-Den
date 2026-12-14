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
 * 交互：登录/注册 tab 切换、Enter 提交、关闭按钮 / Esc / 点击遮罩关闭、移动端自适应；
 * 视觉复用项目 .card / 圆角 / backdrop-blur 体系，与 AIChatEntry 面板保持一致的玻璃质感。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowLeft, RefreshCw, X } from 'lucide-vue-next'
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

/** 每次打开时回到登录 tab 并清空表单：避免上次停留在注册 / 找回时残留用户名或密保选择 */
watch(open, v => {
  if (!v) return
  mode.value = 'login'
  username.value = ''
  securityQuestion.value = SECURITY_QUESTIONS[0]
  resetFields()
  void refreshCaptcha()
})

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <!-- 半透明遮罩：点击关闭 -->
    <Transition name="auth-mask">
      <div
        v-if="open"
        class="fixed inset-0 z-[70] bg-black/40 backdrop-blur-[2px]"
        aria-hidden="true"
        @click="close"
      />
    </Transition>

    <!-- 面板：居中显示，pointer-events-none 保证空白区域不拦截点击 -->
    <Transition name="auth-modal">
      <div
        v-if="open"
        class="pointer-events-none fixed inset-0 z-[75] flex items-center justify-center p-4"
      >
        <section
          class="card auth-panel pointer-events-auto nice-scrollbar relative max-h-[92vh] w-[400px] max-w-full overflow-y-auto !rounded-[32px] !p-6 max-sm:!rounded-[28px]"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
        >
          <header class="flex items-start justify-between gap-3">
            <div>
              <h2 class="text-base font-medium">{{ title }}</h2>
              <p class="text-secondary mt-1 text-xs">{{ subtitle }}</p>
            </div>
            <button
              type="button"
              class="text-secondary flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-white/60 hover:text-brand"
              title="关闭（Esc）"
              aria-label="关闭"
              @click="close"
            >
              <X :size="16" />
            </button>
          </header>

          <!-- 登录 / 注册 tab（找回密码为登录的子流程，不展示 tab） -->
          <div
            v-if="!isForgot"
            class="mt-4 flex gap-1 rounded-2xl border p-1"
            :style="{ backgroundColor: 'var(--color-card)' }"
          >
            <button
              v-for="item in tabs"
              :key="item.value"
              type="button"
              class="flex-1 rounded-xl py-1.5 text-sm transition-colors"
              :class="
                mode === item.value ? 'bg-brand text-white' : 'text-secondary hover:text-brand'
              "
              @click="switchMode(item.value)"
            >
              {{ item.label }}
            </button>
          </div>

          <!-- 找回密码：返回登录 -->
          <div v-else class="mt-4">
            <button
              type="button"
              class="text-secondary flex items-center gap-1 text-xs transition-colors hover:text-brand"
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

          <!-- 表单：Enter 直接提交 -->
          <form class="mt-4 space-y-3" @submit.prevent="submit">
            <!-- ① 登录 ------------------------------------------------------- -->
            <template v-if="mode === 'login'">
              <label class="block">
                <span class="text-secondary mb-1 block text-xs">用户名</span>
                <input
                  v-model="username"
                  type="text"
                  autocomplete="username"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                  :placeholder="`${USERNAME_MIN}-${USERNAME_MAX} 个字符`"
                />
              </label>

              <div class="block">
                <span class="mb-1 flex items-center justify-between text-xs">
                  <label for="auth-login-password" class="text-secondary">密码</label>
                  <button
                    type="button"
                    class="text-brand transition-opacity hover:opacity-80"
                    @click="switchMode('forgot')"
                  >
                    忘记密码？
                  </button>
                </span>
                <input
                  id="auth-login-password"
                  v-model="password"
                  type="password"
                  autocomplete="current-password"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                  :placeholder="`至少 ${PASSWORD_MIN} 位`"
                />
              </div>

              <!-- 动态验证码：点击图片刷新 -->
              <div>
                <span class="text-secondary mb-1 block text-xs">验证码</span>
                <div class="flex items-center gap-2">
                  <input
                    v-model="captchaText"
                    type="text"
                    autocomplete="off"
                    :maxlength="CAPTCHA_LENGTH"
                    class="focus:border-brand min-w-0 flex-1 rounded-2xl border px-3 py-2 text-sm tracking-widest uppercase focus:outline-none"
                    :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                    :placeholder="`图片中 ${CAPTCHA_LENGTH} 位字符`"
                  />
                  <button
                    type="button"
                    class="relative h-[38px] w-[110px] shrink-0 overflow-hidden rounded-xl border transition-opacity disabled:opacity-60"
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
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                  :placeholder="`${USERNAME_MIN}-${USERNAME_MAX} 个字符`"
                />
              </label>

              <label class="block">
                <span class="text-secondary mb-1 block text-xs">密码</span>
                <input
                  v-model="password"
                  type="password"
                  autocomplete="new-password"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                  :placeholder="`至少 ${PASSWORD_MIN} 位`"
                />
              </label>

              <label class="block">
                <span class="text-secondary mb-1 block text-xs">确认密码</span>
                <input
                  v-model="confirmPassword"
                  type="password"
                  autocomplete="new-password"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                  placeholder="再次输入密码"
                />
              </label>

              <label v-if="REGISTRATION_INVITE_REQUIRED" class="block">
                <span class="text-secondary mb-1 block text-xs">邀请码</span>
                <input
                  v-model="inviteCode"
                  type="text"
                  autocomplete="off"
                  maxlength="100"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                  placeholder="请输入邀请码"
                />
              </label>

              <label class="block">
                <span class="text-secondary mb-1 block text-xs">
                  密保问题（忘记密码时凭答案找回）
                </span>
                <select
                  v-model="securityQuestion"
                  class="text-primary focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm outline-none"
                  :style="{ backgroundColor: 'var(--color-card)' }"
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
                  :maxlength="SECURITY_ANSWER_MAX"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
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
                  :readonly="forgotStep === 'reset'"
                  class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none read-only:opacity-70"
                  :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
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
                    :maxlength="SECURITY_ANSWER_MAX"
                    class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                    :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                    placeholder="请输入注册时设置的答案"
                  />
                </label>

                <label class="block">
                  <span class="text-secondary mb-1 block text-xs">新密码</span>
                  <input
                    v-model="newPassword"
                    type="password"
                    autocomplete="new-password"
                    class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                    :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                    :placeholder="`至少 ${PASSWORD_MIN} 位`"
                  />
                </label>

                <label class="block">
                  <span class="text-secondary mb-1 block text-xs">确认新密码</span>
                  <input
                    v-model="newConfirmPassword"
                    type="password"
                    autocomplete="new-password"
                    class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                    :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                    placeholder="再次输入新密码"
                  />
                </label>
              </template>
            </template>

            <p v-if="error" class="text-xs text-red-500">{{ error }}</p>
            <p v-if="infoMsg" class="text-xs" style="color: #46a758">{{ infoMsg }}</p>

            <button
              type="submit"
              class="brand-btn w-full justify-center !rounded-2xl py-2.5 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="submitting"
            >
              {{ submitText }}
            </button>
          </form>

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
          <p class="text-secondary mt-1 text-[10px] leading-relaxed">
            开发者接入：认证接口为 <code>/api/auth/</code>（Django + DRF + SimpleJWT，见
            blog_terminal/），开发期由 Vite 代理转发。
          </p>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
/* 遮罩淡入 / 淡出 */
.auth-mask-enter-active,
.auth-mask-leave-active {
  transition: opacity 0.24s ease;
}
.auth-mask-enter-from,
.auth-mask-leave-to {
  opacity: 0;
}

/* 面板淡入 + 轻微放大 */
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

@media (prefers-reduced-motion: reduce) {
  .auth-mask-enter-active,
  .auth-mask-leave-active,
  .auth-modal-enter-active,
  .auth-modal-leave-active {
    transition: none;
  }
}
</style>
