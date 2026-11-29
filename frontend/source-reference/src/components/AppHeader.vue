<template>
  <header class="app-header">
    <RouterLink to="/" class="app-title"><BrandMark />{{ t('panxiao_brand') }}</RouterLink>

    <nav class="app-nav">
      <RouterLink to="/" class="nav-link" active-class="nav-link--active" exact>
        {{ t('market_home_nav') }}
      </RouterLink>
      <RouterLink to="/watchlist" class="nav-link" active-class="nav-link--active">
        {{ t('nav_watchlist') }}
      </RouterLink>
      <RouterLink to="/research" class="nav-link" active-class="nav-link--active">
        {{ t('market_home_research') }}
      </RouterLink>
      <RouterLink to="/me" class="nav-link" active-class="nav-link--active">
        {{ t('nav_me') }}
      </RouterLink>

    </nav>

    <div class="user-badge">
      <span :title="authStore.currentUser">{{ displayName }}</span>
      <button type="button" class="logout-btn" @click="handleLogout">{{ t('nav_logout') }}</button>
    </div>
  </header>
</template>

<script setup>
import { computed } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import BrandMark from './BrandMark.vue'
import { useAuthStore } from '../stores/auth.js'
import { useI18n } from '../utils/i18n.js'

const authStore = useAuthStore()
const router    = useRouter()
const { t }     = useI18n()

// currentUser is a plain string (username) stored in the auth store
const displayName = computed(() => {
  const name = authStore.currentUser
  if (/^google_[a-f0-9]{16,}$/i.test(name || '')) return t('nav_default_user')
  if (name && name !== 'string') return name
  return t('nav_default_user')
})

function handleLogout() {
  authStore.logout()
  router.replace('/login')
}
</script>

<style scoped>
.app-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 16px;
  min-height: 64px;
  margin-bottom: 20px;
  padding: 9px 14px;
  border: 1px solid var(--border);
  border-radius: 18px;
  background: var(--surface);
  box-shadow: var(--shadow-card);
}

.app-title {
  display: inline-flex;
  align-items: center;
  justify-self: start;
  gap: 10px;
  color: var(--text);
  font-size: 20px;
  font-weight: 750;
  text-decoration: none;
  white-space: nowrap;
}

.app-nav {
  display: flex;
  justify-content: center;
  gap: 3px;
  padding: 3px;
  border-radius: 999px;
  background: var(--surface2);
}

.nav-link {
  padding: 7px 15px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 650;
  text-decoration: none;
  white-space: nowrap;
  transition: color .15s, background-color .15s;
}

.nav-link:hover { color: var(--text); background: var(--surface-hover); }
.nav-link--active { color: var(--accent); background: var(--surface); box-shadow: var(--shadow-card); }

.user-badge {
  display: flex;
  align-items: center;
  justify-self: end;
  gap: 8px;
  max-width: 100%;
  min-width: 0;
  font-size: 12px;
  white-space: nowrap;
}

.user-badge span {
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--text-secondary);
  font-weight: 600;
}

.logout-btn {
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
  cursor: pointer;
  font: inherit;
}

.logout-btn:hover { color: var(--accent); border-color: var(--accent); }

@media (max-width: 760px) {
  .nav-link { padding-inline: 10px; }
}

@media (max-width: 640px) {
  .app-header { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); min-height: 56px; margin-bottom: 14px; padding: 8px 10px; }
  .app-title { font-size: 18px; }
  .app-title :deep(.brand-mark) { width: 30px; height: 30px; }
  .app-nav { display: none; }
}
</style>
