import { ref } from 'vue'

export const reloadSuggested = ref(false)
let destination = ''

export function suggestReload(path) {
  reloadSuggested.value = true
  if (typeof path === 'string' && /^\/(?!\/)/.test(path) && !path.includes('\\')) destination = path
}

export function reloadRelease() {
  if (destination && destination !== window.location.pathname + window.location.search + window.location.hash) {
    window.location.assign(destination)
  } else {
    window.location.reload()
  }
}
