<template>
  <nav v-if="shouldShow" class="bottom-tab-bar" role="navigation" aria-label="底部导航">
    <RouterLink
      v-for="tab in TABS"
      :key="tab.path"
      :to="tab.path"
      :class="['tab-item', { 'tab-item--active': isActive(tab) }]"
      :aria-label="tab.label"
    >
      <svg class="tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path :d="tab.icon" />
      </svg>
      <span class="tab-label">{{ tab.label }}</span>
    </RouterLink>
  </nav>
</template>

<script setup>
import { computed } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { useI18n } from '../utils/i18n.js'

const route = useRoute()
const { t } = useI18n()

const TABS = computed(() => [
  { path: '/', icon: 'M3 18V6m0 12h18M7 14l4-4 4 2 5-5', label: t('market_home_nav'), exact: true },
  { path: '/watchlist', icon: 'm12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-2.9-5.6 2.9 1.1-6.2L3 9.6l6.2-.9L12 3Z', label: t('tab_watchlist') },
  { path: '/research', icon: 'M6 3h8l4 4v14H6V3Zm8 0v5h4m-9 4h6m-6 4h6', label: t('market_home_research') },
  { path: '/me', icon: 'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21a8 8 0 0 1 16 0', label: t('tab_me') },
])

// Paths that should not show the BottomTabBar (e.g. print / immersive views)
const HIDE_PREFIXES = ['/print']

const shouldShow = computed(() =>
  !HIDE_PREFIXES.some(p => route.path.startsWith(p))
)

function isActive(tab) {
  if (tab.exact) return route.path === tab.path
  return route.path.startsWith(tab.path)
}
</script>

<style scoped>
.bottom-tab-bar {
  /* Only shown on mobile */
  display: none;
  position: fixed;
  bottom: 0;
  left: 0;
  right: 0;
  min-height: calc(var(--mobile-nav-height) + env(safe-area-inset-bottom));
  z-index: 200;
  background: var(--surface);
  border-top: 1px solid var(--border);
  /* iOS safe-area */
  padding-bottom: env(safe-area-inset-bottom);
  grid-template-columns: repeat(4, 1fr);
  align-items: stretch;
}

.tab-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  text-decoration: none;
  color: var(--muted);
  padding: 6px 0;
  transition: color 0.15s;
  -webkit-tap-highlight-color: transparent;
}

.tab-item:hover,
.tab-item:focus-visible { color: var(--text); }

.tab-item--active {
  color: var(--accent);
}

.tab-icon {
  width: 22px;
  height: 22px;
}

.tab-label {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.02em;
  white-space: nowrap;
}

/* ── Show only on mobile ── */
@media (max-width: 640px) {
  .bottom-tab-bar {
    display: grid;
  }
}
</style>
