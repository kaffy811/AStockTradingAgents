<template>
  <article
    class="wsc-row" :class="{ 'wsc-row--bulk': bulkMode, 'wsc-row--selected': selected && bulkMode }"
    @click="bulkMode && emit('toggle-select')"
  >
    <div class="wsc-main">
      <input
        v-if="bulkMode"
        type="checkbox" class="wsc-checkbox" :checked="selected"
        :aria-label="item.name || item.symbol" @click.stop @change="emit('toggle-select')"
      />
      <div class="wsc-identity">
        <h3 class="wsc-name">
          <button v-if="!bulkMode" type="button" class="wsc-stock-link" @click="emit('detail')">
            {{ item.name || item.symbol }}
            <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
              <path d="m6 4 4 4-4 4" />
            </svg>
          </button>
          <span v-else>{{ item.name || item.symbol }}</span>
        </h3>
        <div class="wsc-meta">
          <span class="wsc-symbol">{{ item.symbol }}</span>
          <span v-if="item.market !== 'CN'">{{ item.market }}</span>
          <span v-if="item.industry_name" class="wsc-industry">{{ item.industry_name }}</span>
        </div>
      </div>

      <div class="wsc-quote">
        <template v-if="item.quote_status !== 'failed' && item.latest_price != null">
          <span class="wsc-price">{{ formatPrice(item.latest_price) }}</span>
          <span v-if="item.change_pct != null" :class="['wsc-chg', changePctClass(item.change_pct)]">
            {{ item.change_pct === 0 ? t('market_home_flat') : formatChangePct(item.change_pct) }}
          </span>
        </template>
        <span v-else class="wsc-unavail">{{ t('wl_card_quote_fail') }}</span>
      </div>

      <details v-if="!bulkMode" class="wsc-menu" @keydown.esc.stop="$event.currentTarget.open = false; $event.currentTarget.querySelector('summary').focus()">
        <summary class="wsc-more" :aria-label="t('wl_row_actions', { name: item.name || item.symbol })">
          <svg viewBox="0 0 20 20" width="19" height="19" fill="currentColor" aria-hidden="true">
            <circle cx="5" cy="10" r="1.4" /><circle cx="10" cy="10" r="1.4" /><circle cx="15" cy="10" r="1.4" />
          </svg>
        </summary>
        <div class="wsc-menu-panel">
          <button type="button" @click="runAction($event, 'analyze')">{{ item.latest_report ? t('wl_card_reanalyze') : t('wl_card_analyze') }}</button>
          <button type="button" @click="runAction($event, 'history')">{{ t('wl_card_history') }}</button>
          <button type="button" @click="runAction($event, 'edit-note')">{{ t(item.note ? 'wl_edit_note' : 'wl_card_note_placeholder') }}</button>
          <button type="button" class="wsc-remove" @click="runAction($event, 'delete')">{{ t('wl_card_delete') }}</button>
        </div>
      </details>
    </div>

    <div class="wsc-context">
      <QuoteTiming :quote="item" />
      <div v-if="item.latest_report" class="wsc-report">
        <span>{{ t('wl_card_recent') }}{{ formatTime(item.latest_report.created_at) }}</span>
        <span v-if="item.latest_report.analysis_scope" class="wsc-report-scope">{{ scopeLabel(item.latest_report.analysis_scope) }}</span>
        <span v-if="item.latest_report.warnings?.length" class="wsc-warn">{{ t('wl_card_warnings', { n: item.latest_report.warnings.length }) }}</span>
      </div>
      <div v-if="isEditingNote" class="wsc-note-wrap" @click.stop>
        <textarea
          ref="textareaRef"
          :value="editNoteValue"
          class="wsc-textarea"
          rows="2"
          :disabled="isSavingNote"
          :placeholder="t('wl_card_note_hint')"
          :aria-label="t('wl_edit_note')"
          @input="emit('update:editNoteValue', $event.target.value)"
          @keydown="onNoteKeydown"
          @blur="emit('save-note')"
        />
        <span v-if="isSavingNote" class="spinner spinner--sm" />
        <p v-if="noteError" class="wsc-note-error" role="alert">{{ noteError }}</p>
      </div>
      <button v-else-if="item.note && !bulkMode" type="button" class="wsc-note" @click="emit('edit-note')">{{ item.note }}</button>
      <p v-else-if="item.note" class="wsc-note">{{ item.note }}</p>
    </div>
  </article>
</template>

<script setup>
import { ref, watch, nextTick } from 'vue'
import { formatPrice, formatChangePct, changePctClass } from '../utils/marketFormat.js'
import { formatTime } from '../utils/warningMap.js'
import { useI18n } from '../utils/i18n.js'
import QuoteTiming from './QuoteTiming.vue'

const { t } = useI18n()

const props = defineProps({
  item:           { type: Object,  required: true },
  selected:       { type: Boolean, default: false },
  bulkMode:       { type: Boolean, default: false },
  isEditingNote:  { type: Boolean, default: false },
  editNoteValue:  { type: String,  default: '' },
  isSavingNote:   { type: Boolean, default: false },
  noteError:      { type: String,  default: '' },
})

const emit = defineEmits([
  'toggle-select',
  'detail',
  'analyze',
  'history',
  'delete',
  'edit-note',
  'update:editNoteValue',
  'save-note',
  'cancel-note',
])

const textareaRef = ref(null)

// Auto-focus textarea when editing starts
watch(() => props.isEditingNote, (val) => {
  if (val) nextTick(() => textareaRef.value?.focus())
})

// ── Scope label ───────────────────────────────────────────────────────────────
function scopeLabel(s) {
  const map = {
    comprehensive:         () => t('badge_comprehensive'),
    technical_only:        () => t('badge_technical'),
    fundamental_only:      () => t('badge_fundamental'),
    peer_only:             () => t('badge_peer'),
    news_only:             () => t('badge_news'),
    technical_fundamental: () => t('badge_tech_fund'),
  }
  return (map[s] || (() => s || ''))()
}

function runAction(event, action) {
  event.currentTarget.closest('details').open = false
  emit(action)
}

// ── Note keydown ──────────────────────────────────────────────────────────────
function onNoteKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    emit('save-note')
  } else if (event.key === 'Escape') {
    emit('cancel-note')
  }
}
</script>

<style scoped>
.wsc-row { position: relative; min-width: 0; padding: 10px 12px 12px; border-radius: 12px; }
.wsc-row + .wsc-row::before { content: ''; position: absolute; inset: 0 12px auto; border-top: 1px solid var(--border); }
.wsc-row:hover, .wsc-row:focus-within { background: color-mix(in srgb, #4689ff 4%, var(--surface)); }
.wsc-row--bulk { cursor: pointer; }
.wsc-row--selected { background: var(--status-info-bg); }
.wsc-main { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; align-items: center; gap: 8px 13px; }
.wsc-identity { grid-column: 2; min-width: 0; }
.wsc-checkbox { grid-column: 1; width: 19px; height: 19px; accent-color: var(--accent); cursor: pointer; }
.wsc-name { color: var(--text); font-size: 16px; font-weight: 690; line-height: 1.3; overflow-wrap: anywhere; }
.wsc-stock-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  min-height: 29px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.wsc-stock-link svg { flex-shrink: 0; color: var(--accent); }
.wsc-stock-link:hover { color: var(--accent); }
.wsc-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 9px; color: var(--muted); font-size: 12px; }
.wsc-symbol, .wsc-quote { font-variant-numeric: tabular-nums; }
.wsc-industry { padding: 1px 7px; border-radius: 999px; background: var(--surface2); }
.wsc-quote { grid-column: 3; display: flex; align-items: center; justify-content: flex-end; gap: 12px; text-align: right; }
.wsc-price { font-size: 19px; font-weight: 690; line-height: 1.2; }
.wsc-chg { min-width: 68px; padding: 4px 8px; border-radius: 999px; background: var(--surface2); font-size: 12px; font-weight: 650; text-align: center; white-space: nowrap; }
.wsc-chg.up { color: var(--danger); background: var(--status-up-bg); }
.wsc-chg.down { color: var(--success); background: var(--status-down-bg); }
.wsc-unavail { color: var(--muted); font-size: 12px; }
.wsc-context { display: grid; gap: 4px; min-width: 0; padding: 4px 0 0 13px; }
.wsc-row--selected .wsc-context { padding-left: 32px; }
.wsc-report { display: flex; flex-wrap: wrap; gap: 4px 8px; font-size: 12px; color: var(--muted); }
.wsc-report-scope { color: var(--accent); }
.wsc-warn { color: var(--warn); }
.wsc-note-wrap { min-width: 0; }
.wsc-note {
  justify-self: start;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 3px 7px;
  border: 0;
  border-radius: 6px;
  background: var(--surface2);
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  text-align: left;
}
button.wsc-note { cursor: pointer; }
.wsc-textarea {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--accent);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text);
  font: inherit;
  resize: vertical;
}
.wsc-note-error { color: var(--danger); font-size: 12px; }
.wsc-menu { grid-column: 4; position: relative; }
.wsc-more {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border-radius: 10px;
  color: var(--muted);
  cursor: pointer;
  list-style: none;
}
.wsc-more::-webkit-details-marker { display: none; }
.wsc-more:hover, .wsc-menu[open] .wsc-more { background: var(--surface2); color: var(--text); }
.wsc-menu-panel {
  position: absolute;
  z-index: 4;
  inset: calc(100% + 4px) 0 auto auto;
  display: grid;
  min-width: max-content;
  padding: 4px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
  box-shadow: 0 9px 24px #13284b26;
}
.wsc-menu-panel button {
  min-height: 40px;
  padding: 5px 12px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.wsc-menu-panel button:hover { background: var(--surface2); }
.wsc-menu-panel .wsc-remove { color: var(--danger); }
.wsc-stock-link:focus-visible, .wsc-more:focus-visible, .wsc-menu-panel button:focus-visible, .wsc-note:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
@media (max-width: 540px) {
  .wsc-row { padding: 9px 9px 11px; }
  .wsc-main { gap: 6px; }
  .wsc-stock-link { min-height: 32px; }
  .wsc-context { padding-left: 6px; }
  .wsc-quote { flex-direction: column; align-items: flex-end; gap: 3px; }
  .wsc-price { font-size: 17px; }
  .wsc-chg { min-width: 0; padding: 2px 7px; }
}
</style>
