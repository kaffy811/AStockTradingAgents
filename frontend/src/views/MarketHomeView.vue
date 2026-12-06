<template>
  <div class="app-shell">
    <AppHeader />
    <main class="market-home">
      <section class="home-search" aria-labelledby="market-title">
        <div class="home-hero-content">
          <p class="home-eyebrow">{{ t('market_home_kicker') }}</p>
          <h1 id="market-title">{{ t('market_home_title') }}</h1>
          <p class="home-intro">{{ t('market_home_intro') }}</p>
          <div class="home-search-field">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="10.5" cy="10.5" r="5.75"/><path d="m15 15 4.5 4.5" stroke-linecap="round"/></svg>
            <StockSearchBox
              ref="searchBox" v-model:symbol="query" market="CN" navigation
              :placeholder="t('market_home_search')" :empty-label="t('market_home_search_empty')"
              :failure-label="t('market_home_search_failed')" :retry-label="t('market_home_retry')" @select="openStock"
            />
          </div>
          <div class="home-recent">
            <span>{{ t(recent.length ? 'market_home_recent' : 'market_home_example') }}</span>
            <RouterLink v-for="stock in recent.length ? recent : example" :key="stock.symbol" :to="stockPath(stock.symbol)">
              {{ stock.stock_name || stock.symbol }} <span aria-hidden="true">↗</span>
            </RouterLink>
          </div>
        </div>
        <svg class="home-flow" viewBox="0 0 420 240" fill="none" aria-hidden="true">
          <path class="flow-guide" d="M22 42h376M22 94h376M22 146h376M22 198h376M72 23v194M142 23v194M212 23v194M282 23v194M352 23v194" />
          <path class="flow-secondary" d="M22 178h78l32-32h54l39-39h59l36-36h78M22 202h116l28-28h71l44-44h41l27-27h49" />
          <path class="flow-main" d="M22 156h62l47-47h48l35-35h54l39-39h91" />
          <circle class="flow-node" cx="131" cy="109" r="5" /><circle class="flow-node" cx="214" cy="74" r="5" />
          <circle class="flow-highlight" cx="307" cy="35" r="9" /><circle class="flow-node" cx="307" cy="35" r="4" />
          <path class="flow-cross" d="M370 142v20m-10-10h20M76 55v12m-6-6h12" />
        </svg>
      </section>

      <section class="home-card home-market" aria-labelledby="index-title" :aria-busy="indexLoading">
        <div class="home-heading">
          <h2 id="index-title">{{ t('market_home_index') }} <small>000300</small></h2>
          <span class="home-status" :class="{ 'home-status-open': index?.trade_status === 'open' }">{{ t(`quote_trade_${index?.trade_status || 'unknown'}`) }}</span>
        </div>
        <template v-if="index?.snapshot">
          <div class="home-figures">
            <strong>{{ formatIndex(index.snapshot.close) }}</strong>
            <span class="home-change" :class="changeClass(index.snapshot.change_pct)">{{ changeText(index.snapshot.change_pct) }}</span>
          </div>
          <p class="home-muted">{{ t('quote_data_close') }} · {{ index.snapshot.trade_date }} · Tushare</p>
          <p v-if="index.today_close_pending" class="home-muted">{{ t('market_home_close_pending') }}</p>
          <details class="home-source">
            <summary>{{ t('market_home_index_basis') }}</summary>
            <p>{{ t('market_home_index_basis_detail') }}</p>
            <p v-if="index.snapshot.verified_at">{{ t('market_home_index_verified') }} {{ verifiedTime }}</p>
          </details>
        </template>
        <p v-else class="home-muted" role="status">{{ t(indexLoading ? 'market_home_loading' : 'market_home_index_unavailable') }}</p>
        <p v-if="indexError && index?.snapshot" class="home-muted" role="status">{{ t('market_home_index_unavailable') }}</p>
        <button v-if="!indexLoading && (indexError || !index?.snapshot || index.today_close_pending)" type="button" class="home-button" @click="loadIndex">{{ t('market_home_retry') }}</button>
      </section>

      <section class="home-card home-watchlist" aria-labelledby="home-watchlist" :aria-busy="watchlistLoading">
        <div class="home-heading">
          <h2 id="home-watchlist">{{ t('market_home_watchlist') }}</h2>
          <RouterLink to="/watchlist">{{ t('market_home_view_all') }} <span aria-hidden="true">→</span></RouterLink>
        </div>
        <p v-if="watchlistError" class="home-muted" role="status">{{ t('market_home_watchlist_failed') }}</p>
        <button v-if="watchlistError" type="button" class="home-button" @click="loadWatchlist">{{ t('market_home_retry') }}</button>
        <p v-if="watchlistLoading && !watchlist.length" class="home-muted" role="status">{{ t('market_home_loading') }}</p>
        <template v-else-if="!watchlistError && !watchlist.length">
          <p class="home-muted">{{ t('market_home_watchlist_empty') }}</p>
          <button type="button" class="home-button" @click="searchBox?.focus()">{{ t('market_home_search_one') }}</button>
        </template>
        <ul v-if="watchlist.length" class="home-list">
          <li v-for="stock in watchlist" :key="stock.symbol">
            <RouterLink :to="stockPath(stock.symbol)" class="home-stock">
              <span class="home-stock-name"><strong>{{ stock.name || stock.symbol }}</strong><small>{{ stock.symbol }}</small></span>
              <span class="home-stock-values"><span>{{ formatPrice(stock.latest_price) }}</span><span class="home-change" :class="changeClass(stock.change_pct)">{{ changeText(stock.change_pct) }}</span></span>
              <QuoteTiming class="home-stock-timing" :quote="stock" />
            </RouterLink>
          </li>
        </ul>
      </section>

      <section class="home-card home-industry" aria-labelledby="home-industry" :aria-busy="industryLoading">
        <div class="home-heading"><h2 id="home-industry">{{ t('market_home_industry') }}</h2><RouterLink to="/industries">{{ t('market_home_view_all') }} <span aria-hidden="true">→</span></RouterLink></div>
        <p v-if="industryError" class="home-muted" role="status">{{ t('market_home_industry_failed') }}</p>
        <button v-if="industryError" type="button" class="home-button" @click="loadIndustries">{{ t('market_home_retry') }}</button>
        <p v-if="!industryError && !industries.length" class="home-muted">{{ t(industryLoading ? 'market_home_loading' : 'market_home_industry_empty') }}</p>
        <ul v-if="industries.length" class="home-list">
          <li v-for="item in industries" :key="item.industry_code">
            <RouterLink class="home-industry-link" :to="{ path: '/industries', query: { focus: item.industry_code } }">
              <span><strong>{{ item.industry_name }}</strong><small>{{ item.trade_date }}<template v-if="item.data_quality?.status === 'stale'"> · {{ t('market_home_industry_stale') }}</template></small></span>
              <span v-if="item.data_quality?.ranking_kind === 'close'" class="home-heat">
                {{ t('quote_data_close') }} · {{ item.data_quality.eligible_count }}/{{ item.data_quality.constituent_count }} · Tushare
              </span>
              <span v-else-if="item.data_quality?.status !== 'stale' && Number.isFinite(item.hot_score) && item.hot_score >= 0 && item.hot_score <= 1" class="home-heat">
                <span>{{ t('market_home_heat') }} {{ item.hot_score.toFixed(2) }}</span>
                <span class="home-heat-track" aria-hidden="true"><span :style="{ width: `${item.hot_score * 100}%` }" /></span>
              </span>
            </RouterLink>
          </li>
        </ul>
      </section>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import AppHeader from '../components/AppHeader.vue'
import StockSearchBox from '../components/StockSearchBox.vue'
import QuoteTiming from '../components/QuoteTiming.vue'
import { getMarketSnapshot } from '../api/stocks.js'
import { getHomeWatchlist } from '../api/watchlist.js'
import { listIndustries } from '../api/industries.js'
import { getRecentSearches } from '../utils/recentSearches.js'
import { formatPrice, formatChangePct, changePctClass as changeClass } from '../utils/marketFormat.js'
import { useI18n } from '../utils/i18n.js'

const { t, locale } = useI18n()
const router = useRouter()
const query = ref('')
const searchBox = ref(null)
const index = ref(null)
const watchlist = ref([])
const industries = ref([])
const indexLoading = ref(false)
const watchlistLoading = ref(false)
const industryLoading = ref(false)
const industryError = ref(false)
const indexError = ref(false)
const watchlistError = ref(false)
const example = [{ symbol: '000001', stock_name: '平安银行' }]
const isAStock = stock => stock.market === 'CN' && /^\d{6}$/.test(stock.symbol)
const recent = getRecentSearches().filter(isAStock).slice(0, 4)
const stockPath = code => `/stocks/CN/${code}`
const verifiedTime = computed(() => new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short',
}).format(new Date(index.value.snapshot.verified_at)))
const changeText = value => value === 0 ? t('market_home_flat') : formatChangePct(value)
const indexNumber = computed(() => new Intl.NumberFormat(locale.value, { minimumFractionDigits: 2, maximumFractionDigits: 2 }))
const formatIndex = value => Number.isFinite(value) ? indexNumber.value.format(value) : '—'

function openStock(stock) {
  if (/^\d{6}$/.test(stock.symbol)) router.push(stockPath(stock.symbol))
}

async function loadIndex() {
  if (indexLoading.value) return
  indexLoading.value = true
  indexError.value = false
  try {
    const result = await getMarketSnapshot()
    if (result?.snapshot || !index.value?.snapshot) index.value = result
    else indexError.value = true
  } catch {
    indexError.value = true
  } finally {
    indexLoading.value = false
  }
}

async function loadWatchlist() {
  if (watchlistLoading.value) return
  watchlistLoading.value = true
  watchlistError.value = false
  try {
    watchlist.value = (await getHomeWatchlist()).items.filter(isAStock).slice(0, 4)
  } catch {
    watchlistError.value = true
  } finally {
    watchlistLoading.value = false
  }
}

async function loadIndustries() {
  if (industryLoading.value) return
  industryLoading.value = true
  industryError.value = false
  try {
    industries.value = (await listIndustries('CN', { level: 1, rankingKind: 'auto' })).filter(item => item.industry_level === 1 && item.trade_date)
      .sort((a, b) => b.trade_date.localeCompare(a.trade_date) || (b.hot_score ?? 0) - (a.hot_score ?? 0)).slice(0, 3)
  } catch {
    industryError.value = true
  } finally {
    industryLoading.value = false
  }
}

function refreshVisible() {
  if (document.visibilityState === 'visible') { void loadIndex(); void loadWatchlist() }
}

onMounted(() => {
  void loadIndex()
  void loadWatchlist()
  void loadIndustries()
  document.addEventListener('visibilitychange', refreshVisible)
})
onUnmounted(() => document.removeEventListener('visibilitychange', refreshVisible))
</script>

<style scoped>
.market-home {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}

.home-search {
  position: relative;
  isolation: isolate;
  padding: clamp(23px, 4vw, 48px);
  border: 1px solid var(--border-glow);
  border-radius: 26px;
  background: linear-gradient(112deg, var(--surface) 36%, var(--status-info-bg), var(--status-down-bg)), var(--surface);
  box-shadow: var(--shadow-card);
}

.home-hero-content { position: relative; z-index: 1; max-width: 610px; }

.home-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  margin: 0 0 14px;
  padding: 4px 11px;
  border: 1px solid var(--border-glow);
  border-radius: 999px;
  background: var(--surface);
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
}

.home-eyebrow::before, .home-status::before {
  content: '';
  width: 7px;
  height: 7px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
}

.home-search h1 {
  margin: 0 0 8px;
  font-size: clamp(26px, 3.35vw, 46px);
  font-weight: 790;
  line-height: 1.17;
  letter-spacing: -.035em;
  text-wrap: balance;
}

.home-intro { margin-bottom: 21px; color: var(--text-secondary); font-size: clamp(13px, 1.4vw, 16px); }
.home-search-field { position: relative; max-width: 520px; }
.home-search-field > svg { position: absolute; z-index: 1; inset: 14px auto auto 16px; width: 22px; color: var(--accent); pointer-events: none; }

.home-search-field :deep(.ssb-input) {
  min-height: 50px;
  padding: 11px 34px 11px 46px;
  border: 1px solid var(--border-glow);
  border-radius: 999px;
  background: var(--surface);
  box-shadow: var(--shadow-card);
  font: inherit;
  font-size: 15px;
  letter-spacing: normal;
}

.home-search-field :deep(.ssb-input:focus) { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-glow); }
.home-search-field :deep(.ssb-input::placeholder) { color: var(--muted); opacity: 1; }
.home-search-field :deep(.ssb-dropdown) { border-radius: 15px; box-shadow: var(--shadow-soft); }

.home-recent { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-top: 9px; color: var(--muted); font-size: 12px; }
.home-recent a { display: inline-flex; align-items: center; gap: 5px; min-height: 44px; color: var(--accent); font-weight: 650; text-decoration: none; }
.home-recent a:hover { text-decoration: underline; }

.home-flow {
  display: none;
  position: absolute;
  top: 50%;
  right: 2.5%;
  width: 37%;
  transform: translateY(-50%);
  pointer-events: none;
}
.flow-guide { stroke: var(--accent); opacity: .15; stroke-dasharray: 2 5; }
.flow-secondary { stroke: var(--accent2); opacity: .4; stroke-width: 1.4; }
.flow-main { stroke: var(--accent); opacity: .75; stroke-width: 2.5; }
.flow-node { fill: var(--surface); stroke: var(--accent); stroke-width: 2.2; }
.flow-highlight { fill: var(--accent2); opacity: .2; }
.flow-cross { stroke: var(--accent2); stroke-linecap: round; opacity: .65; }

.home-card {
  min-width: 0;
  padding: 18px 20px;
  border: 1px solid var(--border);
  border-radius: 20px;
  background: var(--surface);
  box-shadow: var(--shadow-card);
}

.home-heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 12px; min-height: 38px; }
.home-heading h2 { font-size: 18px; font-weight: 750; }
.home-heading small, .home-stock small, .home-industry small { color: var(--muted); font-size: 12px; font-weight: 500; }
.home-heading small { margin-left: 4px; }
.home-heading a, .home-source summary, .home-button { display: inline-flex; align-items: center; gap: 5px; min-height: 44px; color: var(--accent); font-size: 13px; font-weight: 650; text-decoration: none; }
.home-heading a:hover, .home-source summary:hover, .home-button:hover { text-decoration: underline; }

.home-status, .home-change { display: inline-flex; align-items: center; gap: 6px; padding: 3px 9px; border-radius: 999px; background: var(--surface2); color: var(--muted); font-size: 12px; font-weight: 700; }
.home-status-open { color: var(--success); background: var(--status-down-bg); }
.home-change.up { color: var(--up-color); background: var(--status-up-bg); }
.home-change.down { color: var(--down-color); background: var(--status-down-bg); }
.home-muted, .home-source { color: var(--muted); font-size: 13px; }
.home-figures { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 13px; margin: 8px 0 4px; font-variant-numeric: tabular-nums; }
.home-figures strong { font-size: clamp(34px, 4vw, 46px); font-weight: 760; line-height: 1.16; letter-spacing: -.045em; }
.home-muted, .home-source p { margin: 5px 0; }
.home-source summary { cursor: pointer; }
.home-source summary::after { content: '⌄'; }
.home-source[open] summary::after { transform: rotate(180deg); }
.home-button { border: 0; background: transparent; cursor: pointer; }
.home-list { list-style: none; }
.home-list li + li { border-top: 1px solid var(--border-soft); }
.home-stock, .home-industry-link { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 5px 10px; min-height: 48px; padding: 10px 5px; color: inherit; text-decoration: none; }
.home-stock:hover, .home-industry-link:hover { background: var(--surface-hover); }
.home-stock-name, .home-industry-link > span:first-child { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; }
.home-stock-values { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 4px 8px; font-variant-numeric: tabular-nums; }
.home-stock-timing { grid-column: 1 / -1; }
.home-heat { display: grid; grid-template-columns: auto clamp(42px, 10vw, 96px); align-items: center; gap: 8px; color: var(--muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.home-heat-track { height: 5px; border-radius: 5px; background: var(--surface2); overflow: hidden; }
.home-heat-track > span { display: block; height: 100%; border-radius: inherit; background: var(--accent-gradient); }

@media (min-width: 960px) {
  .market-home { grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 18px; }
  .home-search { grid-column: 1 / -1; }
  .home-hero-content { width: 65%; }
  .home-flow { display: block; }
  .home-watchlist { grid-column: 2; grid-row: 2 / span 2; }
}

@media (max-width: 480px) {
  .market-home { gap: 12px; }
  .home-search { padding: 18px; border-radius: 20px; }
  .home-eyebrow { margin-bottom: 9px; }
  .home-search h1 { text-wrap: initial; }
  .home-intro { margin-bottom: 15px; }
  .home-search-field :deep(.ssb-input) { font-size: 16px; }
  .home-card { padding: 13px 14px; border-radius: 16px; }
  .home-heading h2 { font-size: 17px; }
}
</style>
