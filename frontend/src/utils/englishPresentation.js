import { watch } from 'vue'
import { getLocale } from './i18n.js'
import zhCN from '../locales/zh-CN.js'
import enUS from '../locales/en-US.js'
import copy from '../locales/englishCopy.js'
import { technicalInsightEnglish } from '../locales/technicalInsightEnglish.js'

const han = /[\u3400-\u9fff\uf900-\ufaff]/u
const dictionary = new Map(Object.entries(copy))
const patterns = []
for (const [key, value] of Object.entries(zhCN)) {
  if (typeof value !== 'string' || !enUS[key] || han.test(enUS[key])) continue
  if (!dictionary.has(value)) dictionary.set(value, enUS[key])
  if (value.includes('{')) {
    const names = []
    const escaped = value.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{(\w+)\}/g, (_, name) => {
      names.push(name)
      return '(.+?)'
    })
    patterns.push({ regex: new RegExp(`^${escaped}$`, 'u'), names, target: enUS[key] })
  }
}

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000/api/v1'
const POLICY_VERSION = 'en-original-v1'
const OFF_POLICY = Object.freeze({ dynamic_english_mode: 'off', presentation_policy_version: POLICY_VERSION })
export const ORIGINAL_TEXT_LABEL = 'Original text (Chinese)'

export async function refreshEnglishCapabilities() {
  if (getLocale() !== 'en-US') return OFF_POLICY
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 1200)
  try {
    const response = await fetch(`${API_BASE}/localization/capabilities`, { cache: 'no-store', signal: controller.signal })
    if (response.ok) {
      const policy = await response.json()
      if (policy?.dynamic_english_mode === 'off' && policy.presentation_policy_version === POLICY_VERSION) return OFF_POLICY
    }
  } catch {
    // This release has no dynamic renderer. Missing or newer policy stays original-only.
  } finally {
    clearTimeout(timeout)
  }
  return OFF_POLICY
}

export function englishPresentation(value, locale = getLocale()) {
  if (locale !== 'en-US' || typeof value !== 'string' || !han.test(value)) {
    return { text: value, original: false }
  }
  const trimmed = value.trim()
  const known = technicalInsightEnglish(trimmed) || dictionary.get(trimmed)
  if (known) return { text: value.replace(trimmed, () => known), original: false }

  for (const { regex, names, target } of patterns) {
    const match = trimmed.match(regex)
    if (!match) continue
    const parts = match.slice(1).map(part => dictionary.get(part) || part)
    if (parts.some(part => han.test(part))) break
    const substitutions = Object.fromEntries(names.map((name, index) => [name, parts[index]]))
    const rendered = target.replace(/\{(\w+)\}/g, (placeholder, name) => substitutions[name] ?? placeholder)
    return { text: value.replace(trimmed, () => rendered), original: false }
  }
  return { text: value, original: true }
}

// Presentation only. Business requests, identifiers, and stored reports use the source.
export function displayText(value) {
  const { text, original } = englishPresentation(value)
  if (!original || text.trimStart().startsWith(ORIGINAL_TEXT_LABEL)) return text
  return `${ORIGINAL_TEXT_LABEL} · ${text}`
}

export function displayHtml(value) {
  if (getLocale() !== 'en-US' || typeof value !== 'string' || !han.test(value) || typeof DOMParser === 'undefined') return value
  const body = new DOMParser().parseFromString(value, 'text/html').body
  const walk = (node) => {
    if (node.nodeType === 3) node.textContent = displayText(node.textContent)
    if (node.nodeType === 1) {
      if (['SCRIPT', 'STYLE', 'CODE'].includes(node.tagName)) return
      for (const attr of ['title', 'alt', 'aria-label']) {
        if (node.hasAttribute(attr)) node.setAttribute(attr, displayText(node.getAttribute(attr)))
      }
    }
    for (const child of [...node.childNodes]) walk(child)
  }
  walk(body)
  return body.innerHTML
}

export async function englishStringsForExport(values) {
  const locale = getLocale()
  await refreshEnglishCapabilities()
  return values.map(value => englishPresentation(value, locale))
}

export async function englishTextForExport(text) {
  if (getLocale() !== 'en-US') return text
  await refreshEnglishCapabilities()
  let fence
  const lines = text.split('\n').map(line => {
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/)
    if (fence || marker || /^( {4}|\t)/.test(line)) {
      if (!fence && marker) fence = marker[1]
      else if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) fence = undefined
      return { text: line, original: han.test(line) }
    }
    return englishPresentation(line, 'en-US')
  })
  const body = lines.map(item => item.text).join('\n')
  return lines.some(item => item.original) ? `> ${ORIGINAL_TEXT_LABEL} is preserved where verified English is unavailable.\n\n${body}` : body
}

// Chart libraries render outside Vue's template. Localize display strings and
// formatter results while preserving option keys, callbacks and numeric data.
export function localizeChartOptions(value) {
  if (typeof value === 'string') return displayText(value)
  if (typeof value === 'function') return function (...args) { return displayHtml(value.apply(this, args)) }
  if (Array.isArray(value)) return value.map(localizeChartOptions)
  if (value && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, localizeChartOptions(item)]))
  }
  return value
}

const charts = new WeakMap()
export function setLocalizedChartOption(chart, option, ...args) {
  let state = charts.get(chart)
  if (!state) {
    state = { option, args }
    state.stop = watch(getLocale, () => {
      if (!chart.isDisposed?.()) chart.setOption(localizeChartOptions(state.option), ...state.args)
    })
    const dispose = chart.dispose.bind(chart)
    chart.dispose = (...values) => { state.stop(); charts.delete(chart); return dispose(...values) }
    charts.set(chart, state)
  }
  state.option = option
  state.args = args
  chart.setOption(localizeChartOptions(option), ...args)
}

