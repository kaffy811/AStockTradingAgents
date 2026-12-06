import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router/index.js'
import { applyTheme, getStoredTheme } from './utils/theme.js'
import { setLocale, getStoredLocale } from './utils/i18n.js'
import { suggestReload } from './utils/releaseAssetRecovery.js'

import './styles/variables.css'
import './styles/base.css'
import './styles/markdown.css'
import './styles/print.css'

// Apply stored theme and locale before first paint
applyTheme(getStoredTheme())
setLocale(getStoredLocale())
window.addEventListener('vite:preloadError', () => suggestReload())
router.onError((error, to) => {
  if (/dynamic(?:ally imported| import)|loading chunk|Unable to preload CSS/i.test(error?.message || '')) {
    suggestReload(to?.fullPath)
  }
})

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.mount('#app')
