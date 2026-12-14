<script setup lang="ts">
/**
 * AccountSecurityModal.vue —— 账号安全弹窗（修改密码 / 注销账号）
 *
 * 入口：AI 助手设置弹窗（AISettingsModal）左下角「修改密码」「注销账号」按钮。
 * - 修改密码：当前密码 + 新密码 + 确认；成功后清除登录态并 emit('done', mode)；
 * - 注销账号：密码二次确认，不可恢复（AI 配置 / 对话记录 / 点赞一并删除，文章保留）；
 *   成功后清除登录态并 emit('done', mode)。
 * 调用方负责关闭设置弹窗，并派发登录引导事件弹出登录窗。
 *
 * 交互与视觉对齐 LogoutConfirmModal（Teleport + Esc / 遮罩关闭、玻璃质感、
 * 遮罩 z-[90] / 面板 z-[95]，高于 AI 设置弹窗的 z-85）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { KeyRound, UserX, X } from 'lucide-vue-next'
import { PASSWORD_MIN, useAuthStore } from '@/stores/auth'

type Mode = 'password' | 'delete'

/** 由父组件控制显隐与模式：<AccountSecurityModal v-model:open="show" :mode="mode" @done="..." /> */
const visible = defineModel<boolean>('open', { default: false })
const props = defineProps<{ mode: Mode }>()
const emit = defineEmits<{ done: [mode: Mode] }>()

const auth = useAuthStore()
const username = computed(() => auth.user?.username ?? '')
const isDelete = computed(() => props.mode === 'delete')
const title = computed(() => (isDelete.value ? '注销账号' : '修改密码'))

const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const deletePassword = ref('')
const submitting = ref(false)
const error = ref('')

function resetFields() {
  oldPassword.value = ''
  newPassword.value = ''
  confirmPassword.value = ''
  deletePassword.value = ''
  error.value = ''
  submitting.value = false
}

function close() {
  if (submitting.value) return
  visible.value = false
}

/** 修改密码：成功后清除登录态（后端密码已变更，旧 token 不再代表可信会话） */
async function submitPassword() {
  if (submitting.value) return
  error.value = ''
  if (!oldPassword.value) {
    error.value = '请输入当前密码'
    return
  }
  if (newPassword.value.length < PASSWORD_MIN) {
    error.value = `新密码至少 ${PASSWORD_MIN} 位`
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    error.value = '两次输入的新密码不一致'
    return
  }

  submitting.value = true
  try {
    await auth.changePassword(oldPassword.value, newPassword.value)
    await auth.logout()
    visible.value = false
    emit('done', 'password')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '修改失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

/** 注销账号：密码二次确认后删除账号（不可恢复） */
async function submitDelete() {
  if (submitting.value) return
  error.value = ''
  if (!deletePassword.value) {
    error.value = '请输入密码以确认注销'
    return
  }

  submitting.value = true
  try {
    await auth.deleteAccount(deletePassword.value)
    await auth.logout()
    visible.value = false
    emit('done', 'delete')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '注销失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && visible.value) close()
}

/** 每次打开时重置表单与状态 */
watch(visible, v => {
  if (v) resetFields()
})

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <Transition name="acct-mask">
      <div
        v-if="visible"
        class="fixed inset-0 z-[90] bg-black/40 backdrop-blur-[2px]"
        aria-hidden="true"
        @click="close"
      />
    </Transition>

    <Transition name="acct-modal">
      <div
        v-if="visible"
        class="pointer-events-none fixed inset-0 z-[95] flex items-center justify-center p-4"
      >
        <section
          class="card pointer-events-auto relative w-[380px] max-w-full !rounded-[28px] !p-6"
          role="alertdialog"
          aria-modal="true"
          :aria-label="title"
        >
          <header class="flex items-start gap-3">
            <span
              class="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border"
              :style="{
                backgroundColor: 'var(--color-card)',
                borderColor: 'var(--color-border)',
                color: isDelete ? '#e5484d' : 'var(--color-brand)'
              }"
            >
              <UserX v-if="isDelete" :size="16" />
              <KeyRound v-else :size="16" />
            </span>
            <div class="min-w-0 flex-1">
              <h2 class="text-base font-medium">{{ title }}</h2>
              <p class="text-secondary mt-1 text-xs leading-relaxed">
                <template v-if="isDelete">
                  注销后账号
                  <span v-if="username" class="text-brand font-medium">{{ username }}</span>
                  将被永久删除，且不可恢复。
                </template>
                <template v-else> 修改成功后需使用新密码重新登录。 </template>
              </p>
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

          <!-- 修改密码表单 -->
          <form v-if="!isDelete" class="mt-4 space-y-3" @submit.prevent="submitPassword">
            <label class="block">
              <span class="text-secondary mb-1 block text-xs">当前密码</span>
              <input
                v-model="oldPassword"
                type="password"
                autocomplete="current-password"
                class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                placeholder="请输入当前密码"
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
                v-model="confirmPassword"
                type="password"
                autocomplete="new-password"
                class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                placeholder="再次输入新密码"
              />
            </label>

            <p v-if="error" class="text-xs text-red-500">{{ error }}</p>

            <footer class="flex items-center justify-end gap-3 pt-1">
              <button
                type="button"
                class="text-secondary rounded-xl border px-4 py-2 text-sm transition-colors hover:text-brand disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="submitting"
                @click="close"
              >
                取消
              </button>
              <button
                type="submit"
                class="brand-btn flex items-center gap-2 rounded-xl px-5 py-2 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="submitting"
              >
                {{ submitting ? '修改中…' : '确认修改' }}
              </button>
            </footer>
          </form>

          <!-- 注销账号表单 -->
          <form v-else class="mt-4 space-y-3" @submit.prevent="submitDelete">
            <div
              class="rounded-2xl border px-3 py-2 text-[11px] leading-relaxed"
              style="border-color: #e5484d; color: #e5484d"
            >
              以下数据将一并删除：AI 助手配置（含 API
              Key）、对话记录、文章点赞。已发布文章会保留（作者显示为空）。此操作不可恢复。
            </div>

            <label class="block">
              <span class="text-secondary mb-1 block text-xs">输入密码以确认</span>
              <input
                v-model="deletePassword"
                type="password"
                autocomplete="current-password"
                class="focus:border-brand w-full rounded-2xl border px-3 py-2 text-sm focus:outline-none"
                :style="{ backgroundColor: 'var(--color-card)', color: 'var(--color-primary)' }"
                placeholder="请输入当前密码"
              />
            </label>

            <p v-if="error" class="text-xs" style="color: #e5484d">{{ error }}</p>

            <footer class="flex items-center justify-end gap-3 pt-1">
              <button
                type="button"
                class="text-secondary rounded-xl border px-4 py-2 text-sm transition-colors hover:text-brand disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="submitting"
                @click="close"
              >
                取消
              </button>
              <button
                type="submit"
                class="rounded-xl px-5 py-2 text-sm text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                style="background-color: #e5484d"
                :disabled="submitting"
              >
                {{ submitting ? '注销中…' : '确认注销' }}
              </button>
            </footer>
          </form>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
/* 遮罩淡入 / 淡出 */
.acct-mask-enter-active,
.acct-mask-leave-active {
  transition: opacity 0.24s ease;
}
.acct-mask-enter-from,
.acct-mask-leave-to {
  opacity: 0;
}

/* 面板淡入 + 轻微放大 */
.acct-modal-enter-active,
.acct-modal-leave-active {
  transition:
    opacity 0.24s ease,
    transform 0.24s cubic-bezier(0.4, 0, 0.2, 1);
}
.acct-modal-enter-from,
.acct-modal-leave-to {
  opacity: 0;
  transform: scale(0.96);
}

@media (prefers-reduced-motion: reduce) {
  .acct-mask-enter-active,
  .acct-mask-leave-active,
  .acct-modal-enter-active,
  .acct-modal-leave-active {
    transition: none;
  }
}
</style>
