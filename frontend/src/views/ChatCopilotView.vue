<template>
  <div class="app-shell chat-shell">
    <AppHeader />

    <div class="chat-layout">
      <!-- ── Left: Session sidebar (collapsible) ──────────────────────────── -->
      <ChatSessionSidebar
        ref="sidebarRef"
        :sessions="sessions"
        :activeSessionId="sessionId"
        @new-session="onNewSession"
        @select-session="onSelectSession"
        @delete-session="onDeleteSession"
        @search="onSidebarSearch"
      />

      <!-- ── Center: Main chat column ─────────────────────────────────────── -->
      <div class="chat-column">
        <div class="chat-inner">

          <!-- Compact topbar: title + status dot -->
          <div class="chat-topbar">
            <span class="chat-topbar-icon"><AssistantIcon /></span>
            <span class="chat-topbar-title">{{ t('chat_title') }}</span>
            <span
              class="chat-api-dot"
              :class="sessionError ? 'dot-warn' : 'dot-ok'"
              :title="t('chat_api_mode')"
            ></span>
          </div>

          <!-- Status notices (compact) -->
          <div v-if="sessionError" class="chat-session-error" role="status">
            {{ t('chat_session_error') }}
            <button class="btn-stop" :disabled="isBusy" @click="initializeSession">{{ t('chat_session_retry') }}</button>
          </div>
          <div v-if="activeStream" class="chat-soft-timeout">
            <span v-if="softTimeout">{{ t('chat_timeout_soft') }}</span>
            <button class="btn-stop" @click="onStop">{{ t('chat_stop') }}</button>
          </div>

          <!-- Session-switch skeleton: shown while loading session history -->
          <div v-if="isLoadingSession || sessionLoading" class="chat-session-skeleton">
            <div class="skeleton-line wide"></div>
            <div class="skeleton-line medium"></div>
            <div class="skeleton-line narrow"></div>
          </div>

          <!-- Empty state: welcome hero + quick prompts -->
          <div v-else-if="messages.length === 0 && !sessionLoading" class="chat-welcome-area">
            <div class="welcome-content">
              <div class="welcome-hero">
                <h1 class="welcome-title">{{ t('chat_recommend_welcome_title') }}</h1>
                <p class="welcome-sub">{{ t('chat_recommend_welcome_sub') }}</p>
              </div>
              <ChatQuickActions @fill="onQuickFill" />
            </div>
          </div>

          <!-- Message list (scrollable) + C32.3 markers overlay -->
          <div v-show="messages.length > 0 || isBusy" class="chat-messages-area" style="position: relative;">
            <ChatMessageList
              ref="chatListRef"
              :messages="messages"
              :session-id="sessionId"
              :isSending="isBusy"
              :allowTurnResend="allowTurnResend"
              :highlightedId="markersRef?.highlightedId ?? null"
              @confirm="onConfirm"
              @cancel="onCancel"
              @refresh-confirmation="refreshConfirmation"
              @action="onCardAction"
              @edit-user="onEditUser"
              @retry-ai="onRetryAi"
              @resend-turn="onResendTurn"
              @regenerate-ai="onRegenerateAi"
              @select-candidate="onSelectCandidate"
            />
            <!-- C32.3: Conversation marker rail (right side of message area) -->
            <ConversationMarkers
              ref="markersRef"
              :messages="messages"
              :scrollContainer="chatListRef?.listRef ?? null"
            />
          </div>

          <!-- Disclaimer + input -->
          <div class="chat-footer">
            <div class="chat-disclaimer">{{ t('chat_disclaimer') }}</div>
            <div class="chat-input-area">
              <ChatInputBox
                ref="inputBoxRef"
                v-model="inputText"
                :isSending="isBusy"
                @send="onSend"
              />
            </div>
          </div>

        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, shallowRef, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppHeader             from '../components/AppHeader.vue'
import AssistantIcon          from '../components/AssistantIcon.vue'
import ChatMessageList        from '../components/chat/ChatMessageList.vue'
import { candidateSelectionText, clarificationFromMetadata } from '../utils/clarification.js'
import ChatQuickActions       from '../components/chat/ChatQuickActions.vue'
import ChatInputBox           from '../components/chat/ChatInputBox.vue'
import ChatSessionSidebar     from '../components/chat/ChatSessionSidebar.vue'
import ConversationMarkers    from '../components/chat/ConversationMarkers.vue'
import { useI18n }        from '../utils/i18n.js'
import { getSettings } from '../utils/settings.js'
import { useAuthStore }   from '../stores/auth.js'
import { normalizeChatEvent } from '../utils/chatEventNormalizer.js'
import { applyChatUiEvent }   from '../utils/chatReducer.js'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'
import {
  createChatSession,
  listChatSessions,
  getChatSession,
  getChatTurn,
  deleteChatSession,
  sendChatMessageStream,
  confirmChatAction,
  searchChatSessions,
} from '../api/chat.js'
import { getAnalysisRun } from '../api/analysis.js'

// Timeout constants (ms)
// DeepSeek can take 60-120 s for complex questions — give it room
const _SOFT_TIMEOUT_MS = 30_000
const _HARD_TIMEOUT_MS = 120_000

const { t }      = useI18n()
const router     = useRouter()
const authStore  = useAuthStore()

// ── State ─────────────────────────────────────────────────────────────────────
const inputText      = ref('')
const isSending      = ref(false)
const sessionLoading = ref(false)
const sessionError   = ref(false)
const sessionId      = ref(null)   // current backend session UUID
const draftKey = id => `ta_chat_unsent_${id}`
watch(sessionId, (id, previous) => {
  if (id === previous) return
  if (previous || !inputText.value) {
    let draft = ''
    try { if (id) draft = sessionStorage.getItem(draftKey(id)) || '' } catch {}
    inputText.value = draft
  }
}, { flush: 'sync' })
watch(inputText, text => {
  if (!sessionId.value) return
  try {
    if (text) sessionStorage.setItem(draftKey(sessionId.value), text.slice(0, 16000))
    else sessionStorage.removeItem(draftKey(sessionId.value))
  } catch {}
}, { flush: 'sync' })
const messages       = ref([])
const inputBoxRef    = ref(null)
const chatListRef    = ref(null)   // C32.3: ref to ChatMessageList component
const markersRef     = ref(null)   // C32.3: ref to ConversationMarkers component
const sidebarRef     = ref(null)   // C32.5: ref to ChatSessionSidebar
const sessions       = ref([])      // sidebar session list
const softTimeout    = ref(false)   // "thinking" notice shown after 15s

const activeStream = shallowRef(null)
const confirmationSubmitting = ref(false)
const turnProtocol = ref(false)
const allowTurnResend = computed(() => (
  turnProtocol.value && import.meta.env.VITE_CHAT_TURN_RESEND === 'true'
))
let disposed = false

// C29.1.5: analysis run polling intervals (msgId → intervalId)
const _runPolls = new Map()

const _SESSION_KEY        = 'ta_chat_session_id'
// C29.2.7: per-session click timestamps stored in localStorage
const _SESSION_ACCESS_KEY = 'ta_chat_access'

function _readAccessMap() {
  try { return JSON.parse(localStorage.getItem(_SESSION_ACCESS_KEY) ?? '{}') } catch { return {} }
}
function _writeAccessMap(map) {
  try { localStorage.setItem(_SESSION_ACCESS_KEY, JSON.stringify(map)) } catch {}
}
function _touchAccess(id) {
  const map = _readAccessMap()
  map[id] = Date.now()
  _writeAccessMap(map)
  return map
}
function _effectiveTime(s, accessMap) {
  const local = accessMap?.[s.id]
  if (local) return local  // number timestamp (ms)
  return new Date(s.last_accessed_at || s.updated_at || s.created_at || 0).getTime()
}
function _sortSessions(arr, accessMap) {
  return [...arr].sort((a, b) => _effectiveTime(b, accessMap) - _effectiveTime(a, accessMap))
}

// Problem 3 fix: creation lock prevents double-session on rapid clicks
const isCreatingChat   = ref(false)
// Problem 2 fix: separate loading flag for session switch (vs initial mount)
const isLoadingSession = ref(false)
const isBusy = computed(() => (
  isSending.value || sessionLoading.value || isLoadingSession.value ||
  isCreatingChat.value || confirmationSubmitting.value
))

let localMessageSequence = 0
function newMsgId() {
  return `local-chat-${++localMessageSequence}`
}

// ── Reactivity helpers ────────────────────────────────────────────────────────

/**
 * commitAssistantMessage — the central Vue reactivity fix.
 *
 * Root cause: applyChatUiEvent mutates the original plain-JS assistantMsg object.
 * Vue 3 only fires reactive updates when mutations go through the Proxy returned by
 * messages.value[i]. Mutating the original (non-proxy) reference bypasses the setter
 * intercept, so Vue never schedules a re-render.
 *
 * The Debug panel's 500ms tick accidentally worked around this by updating nowTick,
 * forcing ChatMessageList to re-render and pick up the already-mutated values.
 * Removing the tick (CHAT_STREAM_DEBUG off) broke the UI.
 *
 * Fix: after every mutation, replace the array item with a new spread object AND
 * replace the array reference itself. Both operations go through Vue's Proxy,
 * guaranteeing a re-render on every SSE event — regardless of the debug panel.
 */
function commitAssistantMessage(msg) {
  const idx = messages.value.findIndex(m => m.id === msg.id)
  if (idx < 0) {
    console.error('[chat stream] commit failed: message not found', {
      msgId:      msg.id,
      messageIds: messages.value.map(m => m.id),
    })
    return
  }

  // Replace the item with a shallow-spread copy so Vue's Proxy setter fires
  messages.value[idx] = {
    ...msg,
    reasoningSteps:  [...(msg.reasoningSteps  ?? [])],
    toolTrace:       [...(msg.toolTrace       ?? [])],
    agentTrace:      [...(msg.agentTrace      ?? [])],
    thinkingItems:   [...(msg.thinkingItems   ?? [])],
    thinkingEvents:  [...(msg.thinkingEvents  ?? [])],
    streamDebug:    msg.streamDebug  ? { ...msg.streamDebug  } : msg.streamDebug,
    finalAnswer:    msg.finalAnswer  ? { ...msg.finalAnswer  } : msg.finalAnswer,
  }

  // Replace the array reference as well — belt-and-suspenders trigger
  messages.value = [...messages.value]
}

/**
 * getLiveAssistantMsg — always return the current item from the reactive array.
 *
 * After commitAssistantMessage the array item is a new spread object.
 * Any subsequent handler must call this again to get the fresh copy.
 */
function getLiveAssistantMsg(msgId) {
  return messages.value.find(m => m.id === msgId) ?? null
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function pushUserMsg(content, id = null, clientTurnId = null) {
  messages.value.push({
    id:   id ?? newMsgId(),
    role: 'user',
    content,
    clientTurnId,
  })
}

function pushAssistantMsg(overrides = {}) {
  const msg = {
    id:              newMsgId(),
    role:            'assistant',
    content:         '',
    // Phase 2E-3: normalizer / reducer fields
    status:          'connecting',   // 'connecting' | 'streaming' | 'done' | 'error'
    reasoningSteps:  [],
    answerContent:   '',
    // Legacy fields (still used by ChatReasoningPanel / ChatMessageList)
    toolTrace:       [],
    thinkingContent: '',
    thinkingItems:   [],
    thinkingEvents:  [],
    finalAnswer:     null,
    agentTrace:      [],
    resultCard:      null,
    confirmation:    null,
    evidenceAvailable: null,
    isStreaming:     true,
    error:           null,
    // Section IV: stream debug counters (dev / diagnostic use)
    streamDebug: {
      eventsReceived:   0,
      lastEventType:    null,
      lastEventAt:      null,
      droppedEvents:    0,
      handlerErrors:    0,
      requestStartedAt: null,  // set in _sendApiStream
      streamSessionId:  null,  // set in _sendApiStream
      currentSessionId: null,  // updated on each event
    },
    ...overrides,
  }
  messages.value.push(msg)
  return msg
}

function _researchFields(metadata) {
  const research = normalizeResearchMetadata(metadata)
  return research ? { research } : {}
}

function answerStatus(status) {
  if (status === 'failed' || status === 'error') return 'error'
  if (status === 'cancelled' || status === 'interrupted') return status
  return 'done'
}

function pendingTurns(session) {
  try {
    const value = JSON.parse(sessionStorage.getItem(`ta_pending_turns_${session}`) || '{}')
    return value && typeof value === 'object' ? value : {}
  } catch {
    return {}
  }
}

function savePendingTurn(session, clientTurnId, draft = null) {
  const pending = pendingTurns(session)
  if (draft) pending[clientTurnId] = draft
  else delete pending[clientTurnId]
  try {
    if (Object.keys(pending).length) {
      sessionStorage.setItem(`ta_pending_turns_${session}`, JSON.stringify(Object.fromEntries(Object.entries(pending).slice(-8))))
    } else {
      sessionStorage.removeItem(`ta_pending_turns_${session}`)
    }
  } catch { /* Recovery can still use the committed user message. */ }
}

// Restore messages array from session detail (on page load)
function _restoreMessages(sessionDetail) {
  turnProtocol.value = sessionDetail.turn_protocol === 1
  const restored = []
  const session = sessionId.value
  const pending = pendingTurns(session)
  const completed = new Set()
  for (const m of sessionDetail.messages) {
    const clientTurnId = m.metadata?.client_turn_id
    if (m.role === 'user') {
      restored.push({
        id:      String(m.message_id),
        role:    'user',
        content: m.content,
        clientTurnId,
      })
      if (clientTurnId) pending[clientTurnId] = {
        text: m.content, outputLanguage: m.metadata?.output_language || 'zh-CN',
      }
    } else {
      const conf = m.confirmation ?? null
      if (clientTurnId) completed.add(clientTurnId)
      restored.push({
        id:              String(m.message_id),
        role:            'assistant',
        content:         m.content,
        persistedMessageId: String(m.message_id),
        evidenceAvailable: m.metadata?.evidence_available === true,
        toolTrace:       m.tool_events ?? [],
        resultCard:      (m.cards ?? [])[0] ?? null,
        confirmation:    conf,
        clarification:   clarificationFromMetadata(m.metadata),
        ..._researchFields(m.metadata),
        isStreaming:     false,
        status:          answerStatus(m.metadata?.status),
        clientTurnId,
        turnState:       clientTurnId ? 'completed' : null,
        thinkingItems:   [],
        thinkingEvents:  [],
        thinkingContent: '',
        reasoningSteps:  [],
        agentTrace:      [],
      })
    }
  }
  messages.value = restored
  for (const clientTurnId of completed) {
    delete pending[clientTurnId]
    savePendingTurn(session, clientTurnId)
  }
  for (const [clientTurnId, draft] of Object.entries(pending).slice(-8)) {
    if (!/^[0-9a-f-]{36}$/i.test(clientTurnId) || typeof draft?.text !== 'string') continue
    if (!messages.value.some(m => m.role === 'user' && m.clientTurnId === clientTurnId)) {
      pushUserMsg(draft.text, null, clientTurnId)
    }
    const message = pushAssistantMsg({
      ...draft, clientTurnId, _query: draft.text, isStreaming: false,
      status: 'interrupted', content: t('chat_stream_interrupted'),
    })
    nextTick(() => recoverTurn(message.id))
  }

  // C29.2.5: resume / refresh polling for analysis run cards
  for (const m of restored) {
    if (m.role === 'assistant' && m.resultCard?.type === 'analysis_run') {
      const { run_id, status } = m.resultCard.data ?? {}
      if (run_id) _startRunPolling(m.id, run_id)  // handles both active + terminal (refresh once)
    }
  }
}

// Update the sidebar session preview with the first user message
// C29.3: also move the active session to the top (optimistic ordering)
function _updateSessionTitle(text) {
  const title = text.replace(/[<>\n\r]/g, '').slice(0, 25).trim()
  const s = sessions.value.find(s => s.id === sessionId.value)
  if (s) {
    if (!s.preview) s.preview = title
    // Move to top
    sessions.value = [s, ...sessions.value.filter(x => x.id !== s.id)]
  }
}

// ── Timeout helpers ────────────────────────────────────────────────────────────

function finishStream(request) {
  if (activeStream.value !== request) return
  clearTimeout(request.softTimer)
  clearTimeout(request.hardTimer)
  activeStream.value = null
  softTimeout.value = false
  isSending.value = false
  nextTick(() => inputBoxRef.value?.focus())
}

function interruptStream(request, status, message) {
  if (activeStream.value !== request) return
  const live = getLiveAssistantMsg(request.messageId)
  if (live?.isStreaming) {
    // The current server sends confirmation_required only after committing it.
    // Partial answer text and cards still need an answer terminal.
    Object.assign(live, {
      content: message, answerContent: '', finalAnswer: null, resultCard: null,
    })
    applyChatUiEvent(live, { type: 'ui_error', message })
    live.status = status
    commitAssistantMessage(live)
  }
  request.controller.abort()
  finishStream(request)
}

function onStop() {
  const request = activeStream.value
  if (request) interruptStream(request, 'cancelled', t('chat_stream_stopped'))
}

// ── Session list helpers ───────────────────────────────────────────────────────

async function _loadSessions() {
  try {
    const data = await listChatSessions(20, 0)
    const accessMap = _readAccessMap()
    const mapped = (data.items ?? data ?? []).map(s => ({
      id:               String(s.session_id ?? s.id),
      preview:          s.title ?? s.preview ?? '',
      last_accessed_at: s.last_accessed_at ?? null,
      updated_at:       s.updated_at ?? s.created_at ?? '',
      created_at:       s.created_at ?? '',
    }))
    // C29.2.7: sort by effective time (localStorage click time > backend times)
    sessions.value = _sortSessions(mapped, accessMap)
  } catch {
    // non-fatal
  }
}

async function onNewSession() {
  // Problem 3 fix: creation lock prevents duplicate sessions on rapid clicks
  if (isBusy.value) return
  isCreatingChat.value = true
  try {
    const created = await createChatSession(null)
    if (!created?.session_id) throw new Error('session id unavailable')
    const newId = String(created.session_id)
    turnProtocol.value = created.turn_protocol === 1
    sessionError.value = false
    sessionId.value = newId
    localStorage.setItem(_SESSION_KEY, newId)
    messages.value = []
    _touchAccess(newId)   // C29.2.7: new session → top of list
    await _loadSessions()
  } catch {
    sessionError.value = true
  } finally {
    isCreatingChat.value = false
  }
}

async function onSelectSession(id) {
  if (isBusy.value) return
  isLoadingSession.value = true

  // C29.2.7: record access time + re-sort (stable optimistic move-to-top)
  const accessMap = _touchAccess(id)
  sessions.value = _sortSessions(sessions.value, accessMap)

  try {
    const detail = await getChatSession(id)
    sessionError.value = false
    sessionId.value = id
    localStorage.setItem(_SESSION_KEY, id)
    _restoreMessages(detail)
  } catch {
    sessionError.value = true
  } finally {
    isLoadingSession.value = false
  }
}

async function onDeleteSession(id) {
  if (isBusy.value) return
  try {
    await deleteChatSession(id)
    try { sessionStorage.removeItem(draftKey(id)) } catch {}
    sessions.value = sessions.value.filter(s => s.id !== id)
    if (sessionId.value === id) {
      sessionId.value = null
      localStorage.removeItem(_SESSION_KEY)
      messages.value = []
      await onNewSession()
    }
  } catch {
    // non-fatal
  }
}

// ── C32.5: Sidebar search handler ─────────────────────────────────────────────

async function onSidebarSearch(params) {
  if (!sidebarRef.value) return

  if (!params) {
    // Clear search — restore normal list
    sidebarRef.value.setSearchResults([], false)
    return
  }

  sidebarRef.value.setSearchResults([], true)  // show loading
  try {
    const result = await searchChatSessions(params.q, {
      date_ranges: params.date_ranges,
      date_from: params.date_from,
      date_to: params.date_to,
    })
    // Map session_id → id for compatibility with session-item rendering
    const items = (result.items || []).map(s => ({
      ...s,
      id: String(s.session_id),
    }))
    sidebarRef.value.setSearchResults(items, false)
  } catch {
    sidebarRef.value.setSearchResults([], false)
  }
}

// ── Session init ──────────────────────────────────────────────────────────────

async function initializeSession() {
  if (!authStore.token || isBusy.value) return
  sessionLoading.value = true
  sessionError.value = false
  try {
    if (sessionId.value) _restoreMessages(await getChatSession(sessionId.value))
    else await ensureSession()
    _loadSessions()
  } catch {
    sessionError.value = true
  } finally {
    sessionLoading.value = false
  }
}
onMounted(initializeSession)

async function ensureSession() {
  if (sessionId.value) return sessionId.value
  const savedId = localStorage.getItem(_SESSION_KEY)
  if (savedId) {
    try {
      const detail = await getChatSession(savedId)
      sessionId.value = savedId
      _restoreMessages(detail)
      return savedId
    } catch (err) {
      if (err?.status !== 404) throw err
      localStorage.removeItem(_SESSION_KEY)
    }
  }
  const created = await createChatSession(null)
  if (!created?.session_id) throw new Error('session id unavailable')
  const newId = String(created.session_id)
  turnProtocol.value = created.turn_protocol === 1
  sessionId.value = newId
  localStorage.setItem(_SESSION_KEY, newId)
  if (!sessions.value.some(s => s.id === newId)) {
    sessions.value = [{ id: newId, preview: '', created_at: new Date().toISOString() }, ...sessions.value]
  }
  return newId
}

// ── Send flow ─────────────────────────────────────────────────────────────────

function onSelectCandidate(_msgId, cand) {
  // P1.6.8: clicking a candidate sends the explicit selection as a normal user
  // turn (no resolver call, no URL assembly on the frontend).
  const text = candidateSelectionText(cand)
  if (!text || isSending.value) return
  onSend(text)
}

async function onSend(text) {
  if (!text.trim() || isBusy.value) return
  isSending.value = true
  sessionError.value = false

  try {
    await ensureSession()
  } catch {
    sessionError.value = true
    inputText.value = text
    isSending.value = false
    nextTick(() => inputBoxRef.value?.focus())
    return
  }

  if (!disposed) await _sendApi(text)
}

async function _sendApi(text, existing = null) {
  const clientTurnId = existing?.clientTurnId ?? crypto.randomUUID()
  const outputLanguage = existing?.outputLanguage ?? (getSettings().report_language || 'zh-CN')
  if (!existing) pushUserMsg(text, null, clientTurnId)
  const assistantMsg = existing ?? pushAssistantMsg({ _query: text, clientTurnId, outputLanguage })
  Object.assign(assistantMsg, { status: 'connecting', turnState: null, isStreaming: true, content: '', error: null })
  commitAssistantMessage(assistantMsg)
  if (messages.value.filter(m => m.role === 'user').length === 1) {
    _updateSessionTitle(text)
  }
  _touchAccess(sessionId.value)

  const request = {
    messageId: assistantMsg.id,
    sessionId: sessionId.value,
    controller: new AbortController(),
    clientTurnId,
    outputLanguage,
  }
  savePendingTurn(request.sessionId, clientTurnId, { text, outputLanguage })
  activeStream.value = request
  request.softTimer = setTimeout(() => { softTimeout.value = true }, _SOFT_TIMEOUT_MS)
  request.hardTimer = setTimeout(() => {
    interruptStream(request, 'interrupted', t('chat_stream_timeout'))
    void recoverTurn(request.messageId)
  }, _HARD_TIMEOUT_MS)

  try {
    await _sendApiStream(text, request)
    const live = getLiveAssistantMsg(request.messageId)
    if (live?.isStreaming) {
      interruptStream(request, 'interrupted', t('chat_stream_interrupted'))
      await recoverTurn(request.messageId)
    } else if (turnProtocol.value && live?.turnState === 'completed' &&
        (!live.persistedMessageId || live.evidenceAvailable === null)) {
      finishStream(request)
      await recoverTurn(request.messageId)
    }
  } catch (err) {
    const httpError = err?.status >= 400
    const message = httpError ? `HTTP ${err.status} · ${err.message}` : t('chat_stream_interrupted')
    if (activeStream.value === request) {
      interruptStream(request, httpError ? 'error' : 'interrupted', message)
      if (!httpError || err.status >= 500) await recoverTurn(request.messageId)
      else savePendingTurn(request.sessionId, clientTurnId)
    }
  } finally {
    finishStream(request)
  }
}

async function _sendApiStream(text, request) {
  const assistantMsg = getLiveAssistantMsg(request.messageId)
  if (!assistantMsg) return
  const outputLanguage = request.outputLanguage
  const streamSessionId = request.sessionId
  const requestStartedAt   = Date.now()

  // Problem A fix: stamp currentSessionId immediately (not just on first event)
  // so the debug panel never shows '-' while connecting.
  if (assistantMsg.streamDebug) {
    assistantMsg.streamDebug.requestStartedAt = requestStartedAt
    assistantMsg.streamDebug.streamSessionId  = streamSessionId
    assistantMsg.streamDebug.currentSessionId = streamSessionId
  }

  if (import.meta.env.DEV) {
    console.debug('[chat stream] start', {
      sessionId:    streamSessionId,
      msgId:        assistantMsg.id,
      text:         text.slice(0, 80),
      outputLanguage,
    })
  }

  /**
   * Unified event handler — Vue reactivity fixed version.
   *
   * Core rule: NEVER mutate the local `assistantMsg` reference directly and
   * expect Vue to notice. After every push into messages.value, the item
   * becomes a new Proxy. We must:
   *   1. Get the live item from the array via getLiveAssistantMsg()
   *   2. Mutate that item
   *   3. Call commitAssistantMessage() to replace the array slot + array ref
   *
   * This guarantees re-renders regardless of the Debug panel tick state.
   */
  const _handleEvent = (eventType, payload) => {
    if (activeStream.value !== request) return
    // ── 1. Get the live reactive item from the array ──────────────────────────
    const liveMsg = getLiveAssistantMsg(assistantMsg.id)
    if (!liveMsg) {
      console.error('[chat stream] assistant message disappeared from array — events lost', {
        msgId:     assistantMsg.id,
        eventType,
        msgIds:    messages.value.map(m => m.id),
      })
      return
    }

    if (import.meta.env.DEV) {
      console.debug('[chat stream] handleEvent', {
        eventType,
        streamSessionId,
        currentSessionId: sessionId.value,
        msgId:            liveMsg.id,
        eventsReceived:   liveMsg.streamDebug?.eventsReceived ?? '?',
      })
    }

    // ── 2. Stale session guard ────────────────────────────────────────────────
    if (sessionId.value !== streamSessionId) {
      if (import.meta.env.DEV) {
        console.warn('[chat stream] dropped stale event', {
          eventType,
          streamSessionId,
          currentSessionId: sessionId.value,
        })
      }
      if (liveMsg.streamDebug) {
        liveMsg.streamDebug.droppedEvents++
        commitAssistantMessage(liveMsg)
      }
      return
    }

    // ── 3. Mark stream as live ────────────────────────────────────────────────
    if (liveMsg.status === 'connecting') {
      liveMsg.status = 'streaming'
    }

    // ── 4. Update debug counters ──────────────────────────────────────────────
    if (liveMsg.streamDebug) {
      liveMsg.streamDebug.eventsReceived++
      liveMsg.streamDebug.lastEventType    = eventType
      liveMsg.streamDebug.lastEventAt      = Date.now()
      liveMsg.streamDebug.currentSessionId = sessionId.value
    }

    // ── 5. Event-type dispatch ────────────────────────────────────────────────
    switch (eventType) {
      case 'turn_state':
        if (payload.client_turn_id === request.clientTurnId) {
          turnProtocol.value = true
          liveMsg.turnState = payload.status
        }
        commitAssistantMessage(liveMsg)
        return

      case 'session_title_updated': {
        // Updates sessions sidebar only — no assistantMsg commit needed
        const s = sessions.value.find(s => s.id === sessionId.value)
        if (s) s.preview = payload.title || s.preview
        // Still commit debug counter change
        commitAssistantMessage(liveMsg)
        return
      }

      case 'agent_started':
        liveMsg.status     = 'streaming'
        liveMsg.toolTrace  = []   // clear stale placeholders
        // fall through to normalizer → ui_step_start
        break

      case 'confirmation_required':
        if (payload.confirmation?.id) {
          liveMsg.confirmation = payload.confirmation
        }
        commitAssistantMessage(liveMsg)
        return

      case 'cards_delta':
        liveMsg.resultCard = (payload.cards ?? [])[0] ?? null
        commitAssistantMessage(liveMsg)
        return

      case 'agent_completed': {
        const terminal = normalizeChatEvent(eventType, payload)
        const failed = ['failed', 'error', 'cancelled', 'interrupted'].includes(terminal.status)
        const completeBody = terminal.answerLength > 0 &&
          Array.from(liveMsg.answerContent || liveMsg.content || '').length === terminal.answerLength
        if (failed || liveMsg.answerStatus || completeBody || (terminal.hasConfirmation && liveMsg.confirmation)) {
          if (payload.clarification?.candidates?.length) liveMsg.clarification = payload.clarification
          Object.assign(liveMsg, _researchFields(payload.metadata ?? payload))
          applyChatUiEvent(liveMsg, terminal)
          liveMsg.status = answerStatus(terminal.status)
          if (terminal.messageId) liveMsg.persistedMessageId = terminal.messageId
          liveMsg.evidenceAvailable = payload.metadata?.evidence_available === true
          if (liveMsg.turnState === 'completed' || !turnProtocol.value) {
            liveMsg.turnState = 'completed'
            savePendingTurn(request.sessionId, request.clientTurnId)
          }
        }
        commitAssistantMessage(liveMsg)
        return
      }

      case 'agent_error':
        Object.assign(liveMsg, _researchFields({
          fulfillment: 'failed',
          reason_code: payload.error_code ?? payload.reason_code ?? 'DATA_NOT_AVAILABLE',
        }))
        applyChatUiEvent(liveMsg, {
          type:    'ui_error',
          message: payload.error ?? payload.message ?? t('chat_error'),
        })
        commitAssistantMessage(liveMsg)
        return
    }

    // ── 6. Visual events → normalizer → reducer → commit ─────────────────────
    const uiEvent = normalizeChatEvent(eventType, payload)
    if (uiEvent) {
      // Only the canonical terminal events can settle the transport.
      if (uiEvent.type === 'ui_answer_completed') {
        const hasFullAnswer = typeof uiEvent.answer === 'string' && uiEvent.answer.trim() &&
          (uiEvent.answerLength === null || Array.from(uiEvent.answer).length === uiEvent.answerLength)
        const terminalFailure = ['failed', 'error', 'cancelled'].includes(uiEvent.status)
        if (hasFullAnswer || terminalFailure) {
          applyChatUiEvent(liveMsg, uiEvent)
          applyChatUiEvent(liveMsg, { type: 'ui_done', status: uiEvent.status, answerLength: uiEvent.answerLength })
          if (liveMsg.turnState === 'completed' || (hasFullAnswer && !terminalFailure && !turnProtocol.value)) {
            liveMsg.turnState = 'completed'
            savePendingTurn(request.sessionId, request.clientTurnId)
          }
        }
      } else if (uiEvent.type !== 'ui_done') {
        applyChatUiEvent(liveMsg, uiEvent)
      }
      if (import.meta.env.DEV) {
        console.debug('[chat stream] message after apply', {
          eventType,
          uiEventType:   uiEvent.type,
          status:        liveMsg.status,
          isStreaming:   liveMsg.isStreaming,
          contentLength: liveMsg.content?.length ?? 0,
          answerLength:  liveMsg.answerContent?.length ?? 0,
          finalAnswer:   !!liveMsg.finalAnswer,
          steps:         liveMsg.reasoningSteps?.length ?? 0,
          tools:         liveMsg.toolTrace?.length ?? 0,
        })
      }
    }
    // Commit on every event — including unknown events that updated debug counters
    commitAssistantMessage(liveMsg)
  }

  // C25: use universal onEvent passthrough — all backend events flow through here.
  // No more per-event registration needed; normalizeChatEvent handles new types
  // automatically without any changes to this file or chat.js.
  const _handlers = {
    onEvent: (eventType, payload) => _handleEvent(eventType, payload),
  }

  await sendChatMessageStream(request.sessionId, text, outputLanguage, _handlers, request.controller.signal, request.clientTurnId)
}

// ── Quick prompt: fill input only (do NOT auto-send) ─────────────────────────

function onQuickFill(prompt) {
  inputText.value = prompt
  nextTick(() => inputBoxRef.value?.focus())
}

// ── Confirmation handling ─────────────────────────────────────────────────────

const CONFIRMATION_TERMINAL = {
  confirmed: 'executed',
  failed: 'failed',
  expired: 'expired',
  cancelled: 'cancelled',
}

function showConfirmationResult(result) {
  if (result.status !== 'confirmed') {
    if (result.answer) pushAssistantMsg({ content: result.answer, status: 'error', isStreaming: false })
    return
  }
  let card = (result.cards ?? [])[0] ?? null
  // C32.1.4: for compare_link cards — inject session_id into compare URL
  // so the compare page can show a "Return to chat" button for this session
  if (card?.type === 'compare_link' && card.data?.links) {
    const sid = sessionId.value ? `&session_id=${sessionId.value}` : ''
    card = {
      ...card,
      data: {
        ...card.data,
        links: card.data.links.map(link => ({
          ...link,
          path: link.path + (link.path.includes('?') ? sid : (sid ? '?' + sid.slice(1) : '')),
        })),
      },
    }
  }
  // C29.3.2: for analysis_run cards — sanitize initial state
  if (card?.type === 'analysis_run' && card.data) {
    // Initial status must be queued/running/submitted (never optimistic completed)
    const VALID_INITIAL = new Set(['queued', 'running', 'submitted', 'pending'])
    if (!VALID_INITIAL.has(card.data.status)) {
      card = { ...card, data: { ...card.data, status: 'queued', links: [] } }
    }
    // Never show fabricated progress — only use backend value
    card = { ...card, data: { ...card.data, progress: card.data.progress ?? null } }
  }
  // C29.2.3: override content with clean user message (remove run_id/technical text)
  const content = card?.type === 'analysis_run'
    ? '正在为您创建分析报告，请稍候…'
    : (result.answer ?? '')

  const followUp = pushAssistantMsg({
    content,
    toolTrace: result.tool_events ?? [],
    resultCard: card,
    status: 'done',
    isStreaming: false,
  })
  if (card?.type === 'analysis_run' && card.data?.run_id) {
    _startRunPolling(followUp.id, card.data.run_id)
  }
}

async function readConfirmationStatus(session, messageId, confirmationId) {
  try {
    const detail = await getChatSession(session)
    const stored = detail.messages.find(m => m.confirmation?.id === confirmationId)?.confirmation
    if (!stored?.status) throw new Error('confirmation status unavailable')
    if (sessionId.value === session) _restoreMessages(detail)
    return stored.status
  } catch {
    const live = getLiveAssistantMsg(messageId)
    if (sessionId.value === session && live?.confirmation?.id === confirmationId) {
      live.confirmationUncertain = true
      commitAssistantMessage(live)
    }
    return null
  }
}

async function resolveConfirmation(messageId, confirmed) {
  if (isBusy.value || !sessionId.value) return null
  const message = getLiveAssistantMsg(messageId)
  const confirmationId = message?.confirmation?.id
  if (!confirmationId || (confirmed !== null &&
      (message.confirmationUncertain || message.confirmation.status !== 'pending'))) return null

  const session = sessionId.value
  confirmationSubmitting.value = true
  message.confirmationPending = true
  commitAssistantMessage(message)
  try {
    if (confirmed === null) return await readConfirmationStatus(session, messageId, confirmationId)

    const result = await confirmChatAction(session, confirmationId, confirmed)
    const status = Object.hasOwn(CONFIRMATION_TERMINAL, result?.status)
      ? CONFIRMATION_TERMINAL[result.status]
      : null
    if (!status) return await readConfirmationStatus(session, messageId, confirmationId)

    const live = getLiveAssistantMsg(messageId)
    if (sessionId.value === session && live?.confirmation?.id === confirmationId) {
      live.confirmation = { ...live.confirmation, status }
      commitAssistantMessage(live)
      showConfirmationResult(result)
    }
    return status
  } catch {
    return await readConfirmationStatus(session, messageId, confirmationId)
  } finally {
    const live = getLiveAssistantMsg(messageId)
    if (live?.confirmation?.id === confirmationId) {
      live.confirmationPending = false
      commitAssistantMessage(live)
    }
    confirmationSubmitting.value = false
  }
}

function onConfirm(messageId) {
  return resolveConfirmation(messageId, true)
}

function onCancel(messageId) {
  return resolveConfirmation(messageId, false)
}

function refreshConfirmation(messageId) {
  return resolveConfirmation(messageId, null)
}

// ── Card action handling ──────────────────────────────────────────────────────

function onCardAction(_msgId, link) {
  if (link.action === 'generate_report') {
    const prompt = `帮我生成 ${link.name}（${link.market}/${link.symbol}）的综合分析报告`
    onSend(prompt)
  } else if (link.action === 'retry_analysis') {
    // C29.2.3: rebuild the analysis request for the same stock
    const prompt = link.name && link.market && link.symbol
      ? `帮我分析 ${link.name}（${link.market}/${link.symbol}）并保存到历史报告`
      : '请重新生成分析报告'
    onSend(prompt)
  } else if (link.path) {
    router.push(link.path)
  }
}

// C29.2: poll helpers — immediate first tick + interval; handles terminal links
const _TERMINAL_STATUSES = new Set(['completed', 'failed', 'cancelled'])

async function _pollRunTick(msgId, runId, iid) {
  try {
    const snap = await getAnalysisRun(runId)
    const liveMsg = getLiveAssistantMsg(msgId)
    if (!liveMsg) {
      if (iid != null) { clearInterval(iid); _runPolls.delete(msgId) }
      return 'gone'
    }

    const isTerminal = _TERMINAL_STATUSES.has(snap.status)
    const cardData   = liveMsg.resultCard?.data ?? {}

    // Build updated links for terminal states
    let newLinks = cardData.links ?? []
    if (snap.status === 'completed') {
      // C29.2.4: prefer direct report link; fallback to history center
      const reportId = snap.report_id ?? snap.result?.report_id ?? snap.result?.id ?? null
      newLinks = reportId
        ? [{ label: '查看报告', path: { name: 'HistoryDetail', params: { id: String(reportId) }, query: { from: 'chat', session_id: sessionId.value ?? '' } } }]
        : [{ label: '查看报告中心', path: '/history' }]
    } else if (isTerminal) {
      // C29.2.3: failed/cancelled — offer retry action (no path link)
      newLinks = [{ label: '重试分析', action: 'retry_analysis', name: cardData.name, market: cardData.market, symbol: cardData.symbol, scope: cardData.scope }]
    }

    if (liveMsg.resultCard?.type === 'analysis_run') {
      // C29.2.5: backend status always wins — overwrite optimistic state
      liveMsg.resultCard = {
        ...liveMsg.resultCard,
        data: {
          ...cardData,
          status:   snap.status,
          // C29.3.2: only show progress if backend explicitly returns it
          progress: snap.progress !== undefined ? snap.progress : null,
          links:    isTerminal ? newLinks : cardData.links ?? [],
        },
      }
      // C29.2.3: update message content on terminal state
      if (snap.status === 'completed') {
        const reportId = snap.report_id ?? snap.result?.report_id ?? snap.result?.id ?? null
        liveMsg.content = reportId
          ? '分析报告已生成，点击下方按钮查看完整报告。'
          : '分析报告已生成，但暂未获取到报告链接，请前往报告中心查看。'
        // C30.5.1: clear any agent_error that fired mid-stream — the run actually completed
        if (liveMsg.error) liveMsg.error = null
        if (liveMsg.status === 'error') liveMsg.status = 'done'
      } else if (isTerminal) {
        liveMsg.content = '本次分析未能完成，请稍后重试。'
      }
      commitAssistantMessage(liveMsg)
    }

    if (isTerminal && iid != null) { clearInterval(iid); _runPolls.delete(msgId) }
    return snap.status
  } catch {
    return 'error'
  }
}

function _startRunPolling(msgId, runId) {
  if (_runPolls.has(msgId)) return   // already polling this message

  // Sentinel so duplicate calls during the async first-tick are rejected
  _runPolls.set(msgId, null)

  ;(async () => {
    // Immediate first check (also refreshes stale state on session restore)
    const status = await _pollRunTick(msgId, runId, null)
    if (_TERMINAL_STATUSES.has(status) || status === 'gone') {
      _runPolls.delete(msgId)
      return
    }

    // Set up 4s interval for ongoing polls
    const iid = setInterval(() => _pollRunTick(msgId, runId, iid), 4000)
    _runPolls.set(msgId, iid)
  })()
}

// Clean up polling intervals on unmount
onBeforeUnmount(() => {
  disposed = true
  if (activeStream.value) {
    const request = activeStream.value
    request.controller.abort()
    finishStream(request)
  }
  _runPolls.forEach(iid => clearInterval(iid))
  _runPolls.clear()
})

// C29.3.4: edit latest user message — aborts any active stream, fills input
async function onEditUser(msgId, content) {
  if (activeStream.value) onStop()
  if (isBusy.value) return

  const originalIdx = messages.value.findIndex(m => m.id === msgId)
  if (originalIdx < 0) return
  const reply = messages.value[originalIdx + 1]
  if (reply?.confirmation?.status === 'pending') {
    const status = await onCancel(reply.id)
    if (status !== 'cancelled' && status !== 'expired') return
  }

  const editIdx = messages.value.findIndex(m => m.id === msgId)
  if (editIdx >= 0) {
    messages.value = messages.value.slice(0, editIdx)
  }
  inputText.value = content
  nextTick(() => inputBoxRef.value?.focus())
}

function showRecoveredTurn(message, view, session) {
  const result = view.result
  message.turnState = view.status
  message.isStreaming = false
  if (!result) {
    message.status = view.status === 'running' ? 'interrupted' : answerStatus(view.status)
    message.content = t(view.status === 'running' ? 'chat_turn_running' : 'chat_turn_failed')
    if (view.status !== 'running') savePendingTurn(session, message.clientTurnId)
    commitAssistantMessage(message)
    return
  }

  Object.assign(message, {
    content: result.answer, answerContent: result.answer, error: null, finalAnswer: null,
    status: answerStatus(result.status), persistedMessageId: String(result.assistant_message_id),
    evidenceAvailable: result.metadata?.evidence_available === true,
    toolTrace: result.tool_events ?? [], resultCard: (result.cards ?? [])[0] ?? null,
    confirmation: result.confirmation ?? null, clarification: clarificationFromMetadata(result.metadata),
    research: null, ..._researchFields(result.metadata),
  })
  const user = messages.value.find(m => m.role === 'user' && m.clientTurnId === message.clientTurnId)
  if (user) user.id = String(result.message_id)
  commitAssistantMessage(message)
  savePendingTurn(session, message.clientTurnId)
  const card = message.resultCard
  if (card?.type === 'analysis_run' && card.data?.run_id) _startRunPolling(message.id, card.data.run_id)
}

async function recoverTurn(messageId) {
  const message = getLiveAssistantMsg(messageId)
  const session = sessionId.value
  const key = message?.clientTurnId
  if (!session || !key || message.recovering || disposed) return
  message.recovering = true
  const current = () => !disposed && sessionId.value === session ? getLiveAssistantMsg(messageId) : null
  try {
    for (const delay of [0, 250, 500]) {
      if (delay) await new Promise(resolve => setTimeout(resolve, delay))
      if (!current()) return
      const view = await getChatTurn(session, key, AbortSignal.timeout(5000))
      const live = current()
      if (!live || view?.client_turn_id !== key) return
      turnProtocol.value = true
      showRecoveredTurn(live, view, session)
      if (view.status !== 'running') return
    }
  } catch (err) {
    const live = current()
    if (live && err?.status === 404 && err.message === 'CHAT_TURN_NOT_FOUND') {
      live.turnState = 'not_registered'
      if (allowTurnResend.value) live.content = t('chat_turn_not_registered')
    }
  } finally {
    const live = current()
    if (live) {
      live.recovering = false
      commitAssistantMessage(live)
    }
  }
}

function onRetryAi(msgId) {
  if (!isBusy.value) return recoverTurn(msgId)
}

function turnUser(message) {
  if (message.clientTurnId) {
    return messages.value.find(m => m.role === 'user' && m.clientTurnId === message.clientTurnId)
  }
  const index = messages.value.indexOf(message)
  return messages.value.slice(0, index).reverse().find(m => m.role === 'user')
}

function onRegenerateAi(msgId) {
  if (isBusy.value) return
  const message = getLiveAssistantMsg(msgId)
  if (!message || message.recovering || message.turnState === 'running') return
  const user = turnUser(message)
  if (user) return onSend(user.content)
}

function onResendTurn(msgId) {
  if (isBusy.value || !allowTurnResend.value) return
  const message = getLiveAssistantMsg(msgId)
  if (message?.turnState !== 'not_registered' || message.recovering) return
  const draft = pendingTurns(sessionId.value)[message.clientTurnId]
  if (typeof draft?.text !== 'string' || !draft.outputLanguage) return
  isSending.value = true
  message.outputLanguage = draft.outputLanguage
  return _sendApi(draft.text, message)
}
</script>

<style scoped>
/* ── C29.1.3: Full-screen fixed chat layout — override ALL global app-shell defaults ── */
.chat-shell {
  /* Reset global app-shell (max-width, margins, padding) */
  max-width: 100% !important;
  width: 100%;
  margin: 0 !important;
  padding: 0 !important;
  /* Fixed full-viewport column */
  display: flex;
  flex-direction: column;
  height: 100dvh;
  overflow: hidden;
}

/* Remove AppHeader's default margin-bottom in the chat context */
.chat-shell :deep(.app-header) {
  margin: 10px 16px 8px;
  flex-shrink: 0;
}

/* ── Two-column layout: sidebar + chat ───────────────────────────────────────── */
.chat-layout {
  display: flex;
  gap: 0;
  flex: 1;
  min-height: 0;
  /* No hardcoded height — parent is 100dvh, flex: 1 fills the rest */
}

/* ── Chat column (fills remaining space) ─────────────────────────────────────── */
.chat-column {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  display: flex;
  justify-content: center;
}

/* ── Inner container (max-width centered) ────────────────────────────────────── */
.chat-inner {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 860px;
  padding: 0 16px;
  min-height: 0;
  overflow: hidden;
}

/* ── Compact topbar ──────────────────────────────────────────────────────────── */
.chat-topbar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 0 9px;
  border-bottom: 1px solid var(--border-soft);
  margin-bottom: 8px;
  flex-shrink: 0;
}

.chat-topbar-icon {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 11px;
  background: var(--accent-glow);
  color: var(--accent);
}
.chat-topbar-icon svg { width: 21px; height: 21px; }

.chat-topbar-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text);
  flex: 1;
}

.chat-api-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.chat-api-dot.dot-ok   { background: var(--status-up, #16a34a); }
.chat-api-dot.dot-warn { background: var(--warn, #d97706); }

/* ── Session error ───────────────────────────────────────────────────────────── */
.chat-session-error {
  font-size: 12px;
  color: var(--danger);
  background: var(--status-down-bg);
  border: 1px solid var(--status-down-ring, var(--danger));
  border-radius: 8px;
  padding: 8px 12px;
  margin-bottom: 8px;
  flex-shrink: 0;
}

/* ── Soft timeout notice ──────────────────────────────────────────────────────── */
.chat-soft-timeout {
  font-size: 12px;
  color: var(--accent);
  background: var(--status-info-bg);
  border: 1px solid var(--border-soft);
  border-radius: 8px;
  padding: 6px 12px;
  margin-bottom: 6px;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.btn-stop {
  font-size: 11px;
  font-weight: 700;
  border: 1px solid var(--accent);
  color: var(--accent);
  background: none;
  border-radius: 6px;
  padding: 2px 8px;
  cursor: pointer;
  white-space: nowrap;
}
.btn-stop:hover { background: var(--accent); color: white; }

/* ── Session-switch skeleton ─────────────────────────────────────────────────── */
.chat-session-skeleton {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 12px;
  padding: 40px 24px;
}

.skeleton-line {
  height: 14px;
  border-radius: 7px;
  background: linear-gradient(90deg, var(--border-soft) 25%, var(--surface) 50%, var(--border-soft) 75%);
  background-size: 200% 100%;
  animation: skeleton-shimmer 1.2s infinite;
}

.skeleton-line.wide   { width: 80%; }
.skeleton-line.medium { width: 60%; }
.skeleton-line.narrow { width: 40%; }

@keyframes skeleton-shimmer {
  0%   { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

/* ── Welcome area (empty state) ─────────────────────────────────────────────── */
.chat-welcome-area {
  display: flex;
  flex-direction: column;
  align-items: center;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.welcome-content {
  width: 100%;
  max-width: 780px;
  flex-shrink: 0;
  margin: auto;
  padding: 34px 4px;
  box-sizing: border-box;
}

.welcome-hero {
  text-align: left;
  margin-bottom: 28px;
}

.welcome-title {
  font-size: 30px;
  font-weight: 700;
  color: var(--text);
  line-height: 1.35;
  letter-spacing: -0.6px;
  margin: 0 0 10px;
}

.welcome-sub {
  font-size: 14px;
  color: var(--muted);
  line-height: 1.8;
  max-width: 560px;
  margin: 0;
}

/* ── Messages area — C29.2: pure flex container; inner .message-list scrolls ── */
.chat-messages-area {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

/* ── Footer: disclaimer + input ──────────────────────────────────────────────── */
.chat-footer {
  flex-shrink: 0;
}

.chat-disclaimer {
  font-size: 11px;
  color: var(--muted);
  text-align: center;
  padding: 6px 0 2px;
  line-height: 1.4;
}

.chat-input-area {
  padding: 4px 0 12px;
}

/* ── Mobile ──────────────────────────────────────────────────────────────────── */
@media (max-width: 640px) {
  /* BottomTabBar is position:fixed at bottom, 56px tall — shrink chat-shell so
     the input area is not hidden beneath it */
  .chat-shell {
    height: calc(100dvh - var(--mobile-nav-height) - env(safe-area-inset-bottom));
  }

  .chat-shell :deep(.app-header) { margin: 8px 10px 2px; }

  .chat-inner {
    padding: 0 10px;
  }

  .welcome-title {
    font-size: 23px;
    letter-spacing: -0.3px;
  }

  .welcome-content { padding: 24px 2px; }
  .welcome-hero { margin-bottom: 22px; }
  .welcome-sub { font-size: 13px; }

  .chat-input-area {
    padding-bottom: 8px;
  }
}
</style>
