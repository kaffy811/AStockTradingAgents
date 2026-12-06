<template>
  <div class="auth-page" :class="{ 'auth-page--embedded': embedded }">
    <section class="auth-card card" aria-label="账户登录">
      <label class="auth-language">
        <span>{{ t('login_language') }}</span>
        <select aria-label="Language" :value="language" :disabled="state === 'submitting'" @change="changeLanguage($event.target.value)">
          <option value="zh-CN">{{ language === 'en-US' ? 'Chinese' : '中文' }}</option>
          <option value="en-US">English</option>
        </select>
      </label>
      <BrandMark class="auth-brand-mark" />
      <h1 class="card-title">{{ t('panxiao_brand') }}</h1>
      <p class="auth-subtitle">{{ t('market_home_login') }}</p>
      <p v-if="authStore.sessionExpired" class="auth-alert" role="status">登录已过期，请重新登录后查看行情、新闻和财报数据。</p>

      <EmailCodeForm :disabled="state === 'submitting'" @verifying="onEmailVerifying" @signed-in="returnAfterLogin" />

      <h2 class="google-title">{{ t('email_auth_google_title') }}</h2>
      <p v-if="state === 'loading'" role="status">正在加载 Google 登录…</p>
      <div ref="googleButton" class="google-button" :inert="state !== 'ready' || emailVerifying || undefined" :aria-hidden="state !== 'ready'" />
      <p v-if="state === 'choosing'" role="status">请在 Google 窗口中选择账户。若已关闭窗口，可停止等待后重试。</p>
      <p v-if="state === 'submitting'" role="status">正在验证身份并登录…</p>
      <p v-if="state === 'cancelled'" role="status">已停止等待。若 Google 窗口仍打开，可将其关闭后重新尝试。</p>
      <p v-if="state === 'disabled'" class="auth-error" role="alert">Google 登录暂未配置，请联系管理员。</p>
      <p v-if="errorMessage" class="auth-error" role="alert">{{ errorMessage }}</p>
      <button v-if="busy" class="btn btn-ghost" type="button" @click="cancel">停止等待</button>
      <button v-if="['error', 'cancelled', 'disabled'].includes(state)" class="btn btn-primary" type="button" :disabled="emailVerifying" @click="prepare">重新尝试 Google 登录</button>
      <p class="auth-note">首次登录将自动创建普通账户。已有旧账户需要迁移时，请联系管理员核实身份。</p>
    </section>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { googleConfigApi } from '../api/auth.js'
import { loadGoogleIdentity } from '../utils/googleIdentity.js'
import { useAuthStore } from '../stores/auth.js'
import { useI18n } from '../utils/i18n.js'
import { saveSettings } from '../utils/settings.js'
import { safeReturnPath } from '../utils/navigation.js'
import EmailCodeForm from '../components/EmailCodeForm.vue'
import BrandMark from '../components/BrandMark.vue'

defineProps({ embedded: { type: Boolean, default: false } })
const authStore = useAuthStore()
const router = useRouter()
const { t, locale: language, setLocale } = useI18n()
function returnAfterLogin() {
  return router.replace(safeReturnPath(router, router.currentRoute?.value.query.returnTo))
}
function changeLanguage(value) {
  saveSettings({ language: value, report_language: value })
  setLocale(value)
  prepare()
}
const state = ref('loading')
const errorMessage = ref('')
const googleButton = ref(null)
const emailVerifying = ref(false)
const busy = computed(() => ['loading', 'choosing', 'submitting'].includes(state.value))
let disposed = false
let generation = 0
let controller
let submitTimer

function cancel() {
  generation++
  controller?.abort()
  clearTimeout(submitTimer)
  try { window.google?.accounts?.id?.cancel() } catch { /* SDK may be unavailable */ }
  state.value = 'cancelled'
  errorMessage.value = ''
}

function onEmailVerifying(value) {
  emailVerifying.value = value
  if (value && busy.value) cancel()
}

async function prepare() {
  const current = ++generation
  controller?.abort()
  controller = new AbortController()
  errorMessage.value = ''
  state.value = 'loading'
  try {
    const config = await googleConfigApi({ signal: controller.signal })
    if (disposed || generation !== current) return
    if (!config.enabled) { state.value = 'disabled'; return }
    await loadGoogleIdentity()
    if (disposed || generation !== current) return
    state.value = 'ready'
    await nextTick()
    if (disposed || generation !== current) return
    window.google.accounts.id.initialize({
      client_id: config.client_id, nonce: config.nonce, auto_select: false,
      callback: async ({ credential }) => {
        if (disposed || generation !== current || emailVerifying.value || !['ready', 'choosing'].includes(state.value)) return
        state.value = 'submitting'
        // Stop waiting on a lost HTTP response; do not claim that a server-side
        // account transaction was undone or that a Google popup was closed.
        submitTimer = setTimeout(() => controller.abort(), 15000)
        try {
          await authStore.loginGoogle(credential, { signal: controller.signal })
          if (!disposed && generation === current) await returnAfterLogin()
        } catch (err) {
          if (!disposed && generation === current) {
            state.value = 'error'
            errorMessage.value = err.name === 'AbortError'
              ? '登录响应等待超时，请重新尝试。' : (err.message || 'Google 登录失败，请重试。')
          }
        } finally { clearTimeout(submitTimer) }
      },
    })
    googleButton.value.replaceChildren()
    window.google.accounts.id.renderButton(googleButton.value, {
      theme: 'outline', size: 'large', locale: language.value === 'en-US' ? 'en' : 'zh_CN',
      click_listener: () => { if (generation === current) state.value = 'choosing' },
    })
  } catch (err) {
    if (!disposed && generation === current) {
      state.value = 'error'
      errorMessage.value = err.message || 'Google 登录暂不可用，请重试。'
    }
  }
}

onMounted(prepare)
onBeforeUnmount(() => {
  disposed = true
  generation++
  controller?.abort()
  clearTimeout(submitTimer)
})
</script>

<style scoped>
.auth-page { min-height: 100dvh; display: flex; align-items: center; justify-content: center; padding: 1.5rem; background: radial-gradient(ellipse at 45% 18%, var(--status-info-bg), transparent 60%), var(--bg); }
.auth-page--embedded { min-height: auto; }
.auth-card { width: 100%; max-width: 430px; margin: 0; padding: clamp(1.25rem, 4vw, 2rem); border-radius: 24px; box-shadow: var(--shadow-soft); }
.auth-language { display: flex; align-items: center; justify-content: flex-end; gap: 0.5rem; margin-bottom: 1.5rem; color: var(--text-secondary); font-size: 0.8rem; }
.auth-language select { font: inherit; color: var(--text); background: var(--surface2); border: 1px solid var(--border); border-radius: 8px; padding: 0.4rem 0.65rem; }
.auth-brand-mark { width: 44px; height: 44px; margin-bottom: 12px; }
.card-title { margin: 0 0 0.25rem; font-size: 1.75rem; font-weight: 750; }
.auth-subtitle { margin-bottom: 14px; }
.auth-subtitle, .auth-note { color: var(--text-secondary); font-size: 0.85rem; line-height: 1.7; }
.google-title { margin: 1rem 0 0; font-size: 1rem; }
.google-button { margin: 1.5rem 0; min-height: 44px; }
.google-button[aria-hidden="true"] { display: none; }
.auth-alert, .auth-error { padding: 0.75rem; border-radius: 8px; background: rgba(239,68,68,0.1); color: var(--status-warn, #f87171); font-size: 0.85rem; line-height: 1.6; }
.auth-note { margin-top: 1.5rem; }
</style>
