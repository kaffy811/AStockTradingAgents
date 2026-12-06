import { FULL_REPORT_UI_ENABLED } from '../utils/researchCapabilities.js'
import { createRouter, createWebHistory } from 'vue-router'
import { safeReturnPath } from '../utils/navigation.js'
import { setPageTitle } from '../utils/i18n.js'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('../views/LoginView.vue'),
    meta: { public: true },
  },
  {
    path: '/register',
    name: 'Register',
    redirect: '/login',
    meta: { public: true },
  },
  {
    path: '/',
    name: 'MarketHome',
    component: () => import('../views/MarketHomeView.vue'),
  },
  {
    path: '/research',
    name: 'ComprehensiveAnalysis',
    component: () => import('../views/ComprehensiveAnalysisView.vue'),
  },
  {
    path: '/research/full-report-beta',
    name: 'FullReportBeta',
    component: () => FULL_REPORT_UI_ENABLED ? import('../views/FullReportBetaView.vue') : import('../views/ResearchUnavailableView.vue'),
  },
  {
    path: '/research/my-reports',
    name: 'MyFullReports',
    component: () => FULL_REPORT_UI_ENABLED ? import('../views/MyFullReportsView.vue') : import('../views/ResearchUnavailableView.vue'),
  },
  {
    path: '/research/full-report',
    name: 'FullReportAnalysis',
    component: () => FULL_REPORT_UI_ENABLED ? import('../views/FullReportAnalysisView.vue') : import('../views/ResearchUnavailableView.vue'),
    meta: { requiresAdmin: FULL_REPORT_UI_ENABLED },
  },
  {
    path: '/history',
    name: 'History',
    component: () => import('../views/HistoryView.vue'),
  },
  {
    path: '/history/:id',
    name: 'HistoryDetail',
    component: () => import('../views/HistoryDetailView.vue'),
  },
  {
    path: '/print/report',
    name: 'PrintReport',
    component: () => import('../views/PrintReportView.vue'),
  },
  { path: '/watchlist',  name: 'Watchlist',    component: () => import('../views/WatchlistView.vue') },
  { path: '/industries', name: 'IndustryHot',  component: () => import('../views/IndustryHotView.vue') },
  {
    path: '/stocks/:market/:symbol',
    name: 'StockDetail',
    component: () => import('../views/StockDetailView.vue'),
  },
  {
    path: '/me',
    name: 'Profile',
    component: () => import('../views/ProfileView.vue'),
  },
  {
    path: '/compare',
    name: 'StockCompare',
    component: () => import('../views/StockCompareView.vue'),
  },
  {
    path: '/chat',
    name: 'ChatCopilot',
    component: () => import('../views/ChatCopilotView.vue'),
  },
  {
    path: '/admin/invites',
    name: 'AdminInvites',
    redirect: '/me',
    meta: { requiresAdmin: true },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

const titles = {
  MarketHome: 'market_home_page_title', ComprehensiveAnalysis: 'market_home_research',
  Login: 'market_login_page_title', Watchlist: 'nav_watchlist', Profile: 'nav_me',
  History: 'nav_history', HistoryDetail: 'nav_history', ChatCopilot: 'nav_chat',
  StockCompare: 'market_home_compare', IndustryHot: 'nav_industries',
}

router.afterEach((to, _, failure) => {
  if (failure || to.name === 'PrintReport') return
  setPageTitle(titles[to.name] || 'market_home_page_title', to.name === 'StockDetail' ? String(to.params.symbol) : '')
})

router.beforeEach((to) => {
  if (to.name === "StockDetail" && String(to.params.market).toUpperCase() !== "CN") return { path: "/" }
  const token   = localStorage.getItem('ta_token')
  const isAdmin = localStorage.getItem('ta_is_admin') === 'true'

  // 已登录用户访问公开登录页面，回首页
  if (token && to.meta.public) {
    return safeReturnPath(router, to.query.returnTo)
  }

  // 未登录用户只能访问 public 页面
  if (!token && !to.meta.public) {
    return { path: '/login', query: to.fullPath === '/' ? {} : { returnTo: to.fullPath } }
  }

  // 管理员路由：非管理员跳回首页
  if (to.meta.requiresAdmin && !isAdmin) {
    return { path: '/' }
  }

  if (to.name === 'MarketHome' && to.query.symbol) {
    return { name: 'ComprehensiveAnalysis', query: to.query, hash: to.hash }
  }
})

export default router
