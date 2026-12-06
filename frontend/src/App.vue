<template>
  <aside v-if="reloadSuggested" class="release-refresh" role="status">
    <span>{{ t('release_refresh_notice') }}</span>
    <button type="button" @click="reloadRelease">{{ t('release_refresh_action') }}</button>
  </aside>
  <!-- keep-alive preserves ComprehensiveAnalysisView state across navigation -->
  <RouterView v-slot="{ Component }">
    <keep-alive :include="['ComprehensiveAnalysisView']">
      <component :is="Component" />
    </keep-alive>
  </RouterView>
  <!-- BottomTabBar: mobile-only, shown only when authenticated -->
  <BottomTabBar v-if="authStore.token" />
  <RouterLink
    v-if="authStore.token && !route.meta.public && route.name !== 'ChatCopilot' && route.name !== 'PrintReport'"
    class="assistant-link"
    :to="{ name: 'ChatCopilot' }"
  >
    <span class="assistant-link-icon"><AssistantIcon /></span>
    <span>{{ t('nav_chat') }}</span>
  </RouterLink>
</template>

<script setup>
import { onMounted, onUnmounted, watch } from 'vue'
import { readResearchCapabilities } from './utils/researchCapabilities.js'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useAuthStore } from './stores/auth.js'
import BottomTabBar from './components/BottomTabBar.vue'
import AssistantIcon from './components/AssistantIcon.vue'
import { refreshEnglishCapabilities } from './utils/englishPresentation.js'
import { applyTheme } from './utils/theme.js'
import { getLocale, setLocale, useI18n } from './utils/i18n.js'
import { SETTINGS_EVENT } from './utils/settings.js'
import { reloadSuggested, reloadRelease } from './utils/releaseAssetRecovery.js'

const authStore = useAuthStore()
const router = useRouter()
const route = useRoute()
const { t } = useI18n()
watch(getLocale, () => { void refreshEnglishCapabilities() }, { immediate: true })
watch(() => authStore.sessionExpired, expired => {
  const current = router.currentRoute.value
  if (expired && !current.meta.public) {
    void router.replace({ name: 'Login', query: { returnTo: current.fullPath } })
  }
})

function onSettingsUpdate(e) {
  if (e.detail?.theme)    applyTheme(e.detail.theme)
  if (e.detail?.language) setLocale(e.detail.language)
}

onMounted(() => { void readResearchCapabilities(); window.addEventListener(SETTINGS_EVENT, onSettingsUpdate) })
onUnmounted(() => window.removeEventListener(SETTINGS_EVENT, onSettingsUpdate))
</script>

<style>
.release-refresh {
  position: fixed;
  inset: max(12px, env(safe-area-inset-top)) 12px auto;
  z-index: 400;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 12px;
  border-radius: 12px;
  background: #173461;
  color: white;
}
.release-refresh button { min-height: 44px; flex-shrink: 0; }
.assistant-link {
  position: fixed;
  right: calc(24px + env(safe-area-inset-right));
  bottom: calc(24px + env(safe-area-inset-bottom));
  z-index: 210;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 9px;
  min-height: 52px;
  padding: 5px 16px 5px 7px;
  border: 1px solid #4e87f4;
  border-radius: 999px;
  background: linear-gradient(120deg, #154cce, #096c99);
  box-shadow: 0 8px 22px #164bac44;
  color: #fff;
  font-weight: 650;
  text-decoration: none;
  transition: box-shadow .18s, transform .18s;
}
.assistant-link-icon { display: grid; place-items: center; width: 36px; height: 36px; border-radius: 50%; background: #ffffff24; }
.assistant-link-icon svg { width: 21px; height: 21px; }
.assistant-link:hover { transform: translateY(-2px); box-shadow: 0 11px 26px #164bac60; }
.assistant-link:focus-visible { outline-color: #3780ff; }
#app:has(.assistant-link) .app-shell { padding-bottom: calc(90px + env(safe-area-inset-bottom)); }

@media (max-width: 640px) {
  .assistant-link {
    right: calc(16px + env(safe-area-inset-right));
    bottom: calc(var(--mobile-nav-height) + 14px + env(safe-area-inset-bottom));
    min-height: 44px;
    padding: 5px 13px 5px 6px;
  }
  .assistant-link-icon { width: 32px; height: 32px; }
  .assistant-link-icon svg { width: 19px; height: 19px; }
  #app:has(.assistant-link) .app-shell { padding-bottom: calc(130px + env(safe-area-inset-bottom)); }
}
@media (prefers-reduced-motion: reduce) {
  .assistant-link { transition: none; }
  .assistant-link:hover { transform: none; }
}
@media print { .assistant-link, .release-refresh { display: none; } }
</style>
