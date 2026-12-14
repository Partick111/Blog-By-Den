import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { isAxiosError } from 'axios'
import client from '@/api/client'
import { AUTH_EXPIRED_EVENT } from '@/utils/auth-events'
import {
  clearStoredAuthUser,
  readStoredAuthUser,
  writeStoredAuthUser,
  type StoredAuthUser
} from '@/utils/auth-storage'

/* ===== 认证端点（全部走后端，无本地占位分支）===== */
/** 后端认证端点（相对 API_BASE=/api）；POST { username, password } → { token, refresh, user }
 *  已接入 Django（blog_terminal/）：注册/登录/me/登出见 blog/urls.py，
 *  开发期请求经 vite 代理 /api → http://127.0.0.1:8080（见 vite.config.ts）。 */
const AUTH_LOGIN_ENDPOINT = '/auth/login/'
const AUTH_REGISTER_ENDPOINT = '/auth/register/'
/** GET → { id, username, is_superuser }，受保护：token 失效返回 401 */
const AUTH_ME_ENDPOINT = '/auth/me/'
const AUTH_LOGOUT_ENDPOINT = '/auth/logout/'
/** 登录动态验证码：GET → { id, image(data URL), expires_in }（一次性，90 秒有效） */
const AUTH_CAPTCHA_ENDPOINT = '/auth/captcha/'
/** 忘记密码第一步：GET ?username= → { username, question }（密保问题） */
const AUTH_SECURITY_QUESTION_ENDPOINT = '/auth/security-question/'
/** 忘记密码第二步：POST { username, security_answer, new_password } */
const AUTH_RESET_PASSWORD_ENDPOINT = '/auth/reset-password/'
/** 修改密码（登录后）：POST { old_password, new_password } */
const AUTH_CHANGE_PASSWORD_ENDPOINT = '/auth/password/'
/** 注销账号（登录后，密码二次确认）：POST { password } */
const AUTH_DELETE_ACCOUNT_ENDPOINT = '/auth/delete-account/'
/* 说明：本 store 不内置任何预置测试账号；注册仅创建普通读者用户，不涉及博主身份——博主账号需到后台开通。 */
/* ========================================================================= */

/** 用户名 / 密码基础规则（AuthModal 复用同一套规则做前置校验） */
export const USERNAME_MIN = 3
export const USERNAME_MAX = 20
/** 密码最短长度（与后端 serializers.PASSWORD_MIN 及 Django 密码校验保持一致） */
export const PASSWORD_MIN = 8
/** 注册是否需要邀请码（构建时环境变量 VITE_REGISTRATION_INVITE_REQUIRED=true 开启） */
export const REGISTRATION_INVITE_REQUIRED =
  String(import.meta.env.VITE_REGISTRATION_INVITE_REQUIRED ?? '').toLowerCase() === 'true'
/** 密保规则（注册必填；忘记密码时凭答案重置，后端同样校验） */
export const SECURITY_ANSWER_MIN = 2
export const SECURITY_ANSWER_MAX = 60
/** 登录验证码位数（后端一次性校验，忽略大小写） */
export const CAPTCHA_LENGTH = 4
/** 注册密保问题预设（后端按自由文本存储，此处仅提供常用选项） */
export const SECURITY_QUESTIONS = [
  '你的第一所学校名称是什么？',
  '你母亲的姓名是什么？',
  '你童年最喜欢的玩具是什么？',
  '你最喜欢的一本书是什么？',
  '你出生的城市是哪里？',
  '你的第一只宠物叫什么名字？'
] as const

/** 登录验证码挑战（image 为 PNG data URL，点击可刷新） */
export interface CaptchaChallenge {
  id: string
  image: string
  expiresIn: number
}

/** 登录提交时携带的验证码输入 */
export interface CaptchaInput {
  id: string
  text: string
}

/** 忘记密码第一步的密保查询结果 */
export interface SecurityQuestionInfo {
  username: string
  question: string
}

/** 后端认证接口成功响应结构 */
interface AuthResponse {
  token: string
  refresh?: string
  user?: { id?: number; username?: string; is_superuser?: boolean }
}

export type AuthUser = StoredAuthUser

/** 本地预检 JWT 是否已过期（解析 payload.exp；最终以服务端 401 为准） */
function isTokenExpired(token: string): boolean {
  try {
    const payload = token.split('.')[1]
    if (!payload) return false
    const normalized = payload.replace(/-/g, '+').replace(/_/g, '/')
    const padded = normalized.padEnd(Math.ceil(normalized.length / 4) * 4, '=')
    const json = JSON.parse(atob(padded)) as { exp?: number }
    return typeof json.exp === 'number' && json.exp * 1000 <= Date.now()
  } catch {
    return false
  }
}

/**
 * 登录态 store：Pinia + localStorage 持久化（key: blog-auth-user）。
 * 游客（未登录）可照常浏览全站内容；仅 AI 助手入口要求登录后才可使用。
 * token 失效（401）时由 api client 清除本地存储并派发 AUTH_EXPIRED_EVENT，本 store 同步登出。
 */
export const useAuthStore = defineStore('auth', () => {
  const user = ref<AuthUser | null>(null)
  const isLoggedIn = computed(() => user.value !== null)
  /** 是否博主（Django is_superuser 超级管理员）：个人博客仅博主可写文章 / 编辑 / 删除 */
  const isSuperuser = computed(() => user.value?.isSuperuser === true)

  /**
   * 启动时恢复登录态：
   * 1. 本地 token 缺失/已过期 → 直接清理为未登录；
   * 2. token 形态有效 → 先恢复本地登录态（刷新不闪登出），再后台请求 /me 校验；
   *    若服务端返回 401，由 api client 统一清除并派发过期事件。
   */
  async function load() {
    const stored = readStoredAuthUser()
    if (!stored || isTokenExpired(stored.token)) {
      if (stored) clearStoredAuthUser()
      user.value = null
      return
    }
    user.value = stored
    try {
      const { data } = await client.get<{ username?: string; is_superuser?: boolean }>(
        AUTH_ME_ENDPOINT
      )
      // 以服务端为准刷新用户名与博主身份（token 有效的前提下）
      if (user.value) {
        user.value = {
          ...user.value,
          username: data?.username ?? user.value.username,
          isSuperuser: data?.is_superuser === true
        }
        persistUser()
      }
    } catch {
      /* 网络异常：保留本地登录态；401 已由响应拦截器处理（自动登出 + 弹窗） */
    }
  }

  function persistUser() {
    try {
      if (user.value) writeStoredAuthUser(user.value)
      else clearStoredAuthUser()
    } catch {
      /* localStorage 不可用时忽略，仅内存态生效 */
    }
  }

  function assertCredentials(username: string, password: string, checkPasswordLength = true) {
    if (!username || !password) throw new Error('请输入用户名与密码')
    if (username.length < USERNAME_MIN || username.length > USERNAME_MAX) {
      throw new Error(`用户名需为 ${USERNAME_MIN}-${USERNAME_MAX} 个字符`)
    }
    // 登录不强制新密码长度：老账号可能仍使用 8 位以下密码，以服务端校验为准
    if (checkPasswordLength && password.length < PASSWORD_MIN) {
      throw new Error(`密码至少 ${PASSWORD_MIN} 位`)
    }
  }

  function applySession(session: {
    username: string
    token: string
    refresh?: string
    isSuperuser?: boolean
  }) {
    user.value = {
      username: session.username,
      token: session.token,
      refresh: session.refresh,
      loginAt: Date.now(),
      isSuperuser: session.isSuperuser === true
    }
    persistUser()
  }

  /** 调用后端认证接口；把 axios 错误转换为弹窗可直接展示的 Error（优先后端 detail 文案） */
  async function postAuth(url: string, payload: Record<string, unknown>): Promise<AuthResponse> {
    try {
      const { data } = await client.post<AuthResponse>(url, payload)
      return data
    } catch (e) {
      throw toUserError(e)
    }
  }

  /** 统一的错误文案转换：优先后端 { detail }，其次 Error.message / 默认文案 */
  function toUserError(e: unknown, fallback = '网络异常，请稍后重试'): Error {
    if (isAxiosError(e)) return new Error(e.response?.data?.detail || fallback, { cause: e })
    return e instanceof Error ? e : new Error(fallback, { cause: e })
  }

  /** 提交账号安全类操作（找回 / 改密 / 注销），返回后端提示文案 */
  async function postAction(url: string, payload: Record<string, unknown>): Promise<string> {
    try {
      const { data } = await client.post<{ detail?: string }>(url, payload)
      return data?.detail || '操作成功'
    } catch (e) {
      throw toUserError(e)
    }
  }

  /**
   * 登录。成功写入登录态（localStorage 持久化），失败抛出带提示文案的 Error（由弹窗展示）。
   * 验证码为后端一次性挑战：失败后前端需重新拉取（captcha.id 已失效）。
   */
  async function login(
    rawUsername: string,
    rawPassword: string,
    captcha: CaptchaInput
  ): Promise<void> {
    const username = rawUsername.trim()
    assertCredentials(username, rawPassword, false)
    if (!captcha.id || !captcha.text.trim()) throw new Error('请输入验证码')

    const data = await postAuth(AUTH_LOGIN_ENDPOINT, {
      username,
      password: rawPassword,
      captcha_id: captcha.id,
      captcha_text: captcha.text.trim()
    })
    applySession({
      username: data.user?.username ?? username,
      token: data.token,
      refresh: data.refresh,
      isSuperuser: data.user?.is_superuser
    })
  }

  /**
   * 注册（仅普通读者用户，不涉及博主身份）：成功后直接进入登录态。
   * 密保问题 / 答案用于忘记密码时自助重置，答案由后端哈希存储。
   */
  async function register(
    rawUsername: string,
    rawPassword: string,
    securityQuestion: string,
    securityAnswer: string,
    inviteCode = ''
  ): Promise<void> {
    const username = rawUsername.trim()
    assertCredentials(username, rawPassword)
    const question = securityQuestion.trim()
    const answer = securityAnswer.trim()
    if (!question) throw new Error('请选择密保问题')
    if (answer.length < SECURITY_ANSWER_MIN || answer.length > SECURITY_ANSWER_MAX) {
      throw new Error(`密保答案需为 ${SECURITY_ANSWER_MIN}-${SECURITY_ANSWER_MAX} 个字符`)
    }
    const code = inviteCode.trim()
    if (REGISTRATION_INVITE_REQUIRED && !code) throw new Error('请输入邀请码')

    const payload: Record<string, unknown> = {
      username,
      password: rawPassword,
      security_question: question,
      security_answer: answer
    }
    if (code) payload.invite_code = code
    const data = await postAuth(AUTH_REGISTER_ENDPOINT, payload)
    applySession({
      username: data.user?.username ?? username,
      token: data.token,
      refresh: data.refresh,
      isSuperuser: data.user?.is_superuser
    })
  }

  /** 获取登录动态验证码（一次性，90 秒内有效；弹窗点击图片可刷新） */
  async function fetchCaptcha(): Promise<CaptchaChallenge> {
    try {
      const { data } = await client.get<{ id: string; image: string; expires_in?: number }>(
        AUTH_CAPTCHA_ENDPOINT
      )
      return { id: data.id, image: data.image, expiresIn: data.expires_in ?? 90 }
    } catch (e) {
      throw toUserError(e, '验证码获取失败，请稍后重试')
    }
  }

  /** 忘记密码第一步：查询账号的密保问题（未设置密保的老账号会返回提示） */
  async function getSecurityQuestion(rawUsername: string): Promise<SecurityQuestionInfo> {
    const username = rawUsername.trim()
    if (!username) throw new Error('请输入用户名')
    try {
      const { data } = await client.get<{ username?: string; question?: string }>(
        AUTH_SECURITY_QUESTION_ENDPOINT,
        { params: { username } }
      )
      return { username: data?.username || username, question: data?.question || '' }
    } catch (e) {
      throw toUserError(e)
    }
  }

  /** 忘记密码第二步：密保答案验证通过后重置密码（不自动登录，需回登录页） */
  async function resetPassword(
    rawUsername: string,
    securityAnswer: string,
    newPassword: string
  ): Promise<string> {
    const username = rawUsername.trim()
    if (!username) throw new Error('请输入用户名')
    if (!securityAnswer.trim()) throw new Error('请输入密保答案')
    if (newPassword.length < PASSWORD_MIN) throw new Error(`密码至少 ${PASSWORD_MIN} 位`)
    return postAction(AUTH_RESET_PASSWORD_ENDPOINT, {
      username,
      security_answer: securityAnswer.trim(),
      new_password: newPassword
    })
  }

  /** 修改密码（登录后）：成功返回提示文案，调用方应清除登录态并引导重新登录 */
  async function changePassword(oldPassword: string, newPassword: string): Promise<string> {
    if (!oldPassword) throw new Error('请输入当前密码')
    if (newPassword.length < PASSWORD_MIN) throw new Error(`密码至少 ${PASSWORD_MIN} 位`)
    if (oldPassword === newPassword) throw new Error('新密码不能与当前密码相同')
    return postAction(AUTH_CHANGE_PASSWORD_ENDPOINT, {
      old_password: oldPassword,
      new_password: newPassword
    })
  }

  /** 注销账号（不可恢复，密码二次确认）：成功后调用方需清除本地登录态 */
  async function deleteAccount(password: string): Promise<string> {
    if (!password) throw new Error('请输入密码以确认注销')
    return postAction(AUTH_DELETE_ACCOUNT_ENDPOINT, { password })
  }

  /**
   * 退出登录：本地先行清空（保证 401 场景不弹「会话过期」），
   * 再通知后端（JWT 无状态，失败不影响登出结果）。
   */
  async function logout(): Promise<void> {
    user.value = null
    persistUser()
    try {
      await client.post(AUTH_LOGOUT_ENDPOINT)
    } catch {
      /* 后端登出失败不影响本地登出结果 */
    }
  }

  // 会话过期（401）：api client 已清除 localStorage，这里同步内存状态
  if (typeof window !== 'undefined') {
    window.addEventListener(AUTH_EXPIRED_EVENT, () => {
      user.value = null
    })
  }

  void load()

  return {
    user,
    isLoggedIn,
    isSuperuser,
    load,
    login,
    register,
    logout,
    fetchCaptcha,
    getSecurityQuestion,
    resetPassword,
    changePassword,
    deleteAccount
  }
})
