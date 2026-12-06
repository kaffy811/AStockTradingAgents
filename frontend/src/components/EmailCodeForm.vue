<template>
  <section v-if="capability.enabled" class="email-code" :aria-label="heading">
    <h2>{{ heading }}</h2>
    <p v-if="capability.bound" class="email-hint" role="status">{{ t('email_auth_bound') }}</p>
    <p v-else-if="binding && !capability.can_bind" class="email-hint">{{ t('email_auth_reauth') }}</p>
    <form v-else @submit.prevent="submit">
      <label class="email-field">
        <span>{{ t('email_auth_address') }}</span>
        <input v-model.trim="email" type="email" autocomplete="email" maxlength="254" required
               :disabled="blocked" @input="resetChallenge">
      </label>
      <label v-if="challengeId" class="email-field">
        <span>{{ t('email_auth_code') }}</span>
        <input ref="codeInput" v-model.trim="code" type="text" inputmode="numeric" autocomplete="one-time-code"
               pattern="[0-9]{6}" maxlength="6" required :disabled="blocked">
      </label>
      <div class="email-actions">
        <button class="btn" :class="challengeId ? 'btn-ghost' : 'btn-primary'" :type="challengeId ? 'button' : 'submit'"
                :disabled="blocked || cooldown > 0" @click="resend">
          {{ cooldown ? `${t('email_auth_send')} (${cooldown}s)` : t('email_auth_send') }}
        </button>
        <button v-if="challengeId" class="btn btn-primary" type="submit" :disabled="blocked">
          {{ t(binding ? 'email_auth_confirm_binding' : 'email_auth_sign_in') }}
        </button>
      </div>
      <p v-if="busy" class="email-hint" role="status">{{ t('email_auth_waiting') }}</p>
      <p v-else-if="challengeId && !error" class="email-hint" role="status">{{ t(selfService ? 'email_auth_sent_public' : 'email_auth_sent') }}</p>
      <p v-if="error" class="email-error" role="alert">{{ error }}</p>
    </form>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { emailBindingStatusApi, emailLoginConfigApi, requestEmailCodeApi, verifyEmailCodeApi } from '../api/auth.js'
import { useAuthStore } from '../stores/auth.js'
import { useI18n } from '../utils/i18n.js'

const props = defineProps({ binding: Boolean, disabled: Boolean })
const emit = defineEmits(['signed-in', 'verifying'])
const auth = useAuthStore()
const { t } = useI18n()
const capability = ref({ enabled: false })
const selfService = computed(() => capability.value.admission_mode === 'self_service')
const heading = computed(() => t(props.binding ? 'email_auth_binding' : selfService.value ? 'email_auth_public_title' : 'email_auth_title'))
const email = ref('')
const code = ref('')
const challengeId = ref('')
const codeInput = ref(null)
const error = ref('')
const busy = ref(false)
const blocked = computed(() => props.disabled || busy.value)
const cooldown = ref(0)
const lifetime = new AbortController()
let timer

onMounted(async () => {
  try {
    capability.value = props.binding
      ? await emailBindingStatusApi(auth.token, lifetime.signal)
      : await emailLoginConfigApi(lifetime.signal)
  } catch { /* Older servers or unavailable config leave this entry hidden. */ }
})
onBeforeUnmount(() => {
  lifetime.abort()
  clearInterval(timer)
})

function resetChallenge() {
  challengeId.value = ''
  code.value = ''
  error.value = ''
}

function startCooldown(seconds) {
  clearInterval(timer)
  cooldown.value = seconds
  timer = setInterval(() => {
    if (--cooldown.value <= 0) clearInterval(timer)
  }, 1000)
}

async function resend() {
  if (!challengeId.value) return // Initial send is the form submit.
  await requestCode()
}

async function requestCode() {
  if (blocked.value || cooldown.value) return
  await run(async (signal) => {
    const result = await requestEmailCodeApi(email.value, { signal, token: props.binding ? auth.token : undefined })
    challengeId.value = result.challenge_id
    code.value = ''
    startCooldown(result.retry_after)
  })
  await nextTick()
  codeInput.value?.focus()
}

async function submit() {
  if (!challengeId.value) return requestCode()
  if (blocked.value) return
  emit('verifying', true)
  try {
    await run(async (signal) => {
      if (props.binding) {
        await verifyEmailCodeApi(email.value, challengeId.value, code.value, { signal, token: auth.token })
        capability.value = { enabled: true, bound: true }
      } else {
        await auth.loginEmail(email.value, challengeId.value, code.value, { signal })
        if (!lifetime.signal.aborted) emit('signed-in')
      }
    })
  } finally {
    emit('verifying', false)
  }
}

async function run(operation) {
  const controller = new AbortController()
  const abort = () => controller.abort()
  const deadline = setTimeout(abort, 15000)
  lifetime.signal.addEventListener('abort', abort, { once: true })
  error.value = ''
  busy.value = true
  try {
    await operation(controller.signal)
  } catch (err) {
    if (!lifetime.signal.aborted) {
      error.value = err.name === 'AbortError' ? t('email_auth_timeout') : (err.message || t('email_auth_error'))
    }
  } finally {
    clearTimeout(deadline)
    lifetime.signal.removeEventListener('abort', abort)
    busy.value = false
  }
}
</script>

<style scoped>
.email-code { margin: 1rem 0; padding: 1rem; border: 1px solid var(--border); border-radius: 10px; }
.email-code h2 { margin: 0 0 0.75rem; font-size: 1rem; }
.email-field { display: grid; gap: 0.3rem; margin: 0.6rem 0; font-size: 0.875rem; }
.email-field input { padding: 0.55rem 0.7rem; border: 1px solid var(--border); border-radius: 8px; background: var(--surface2); color: var(--text); font: inherit; }
.email-actions { display: flex; gap: 0.5rem; flex-wrap: wrap; }
.email-hint, .email-error { font-size: 0.85rem; line-height: 1.6; margin: 0.55rem 0 0; }
.email-hint { color: var(--text-secondary); }
.email-error { color: var(--status-warn, #c53030); }
</style>
