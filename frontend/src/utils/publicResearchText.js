// Project public text from already-verified answers. Keep the persisted
// answer and its evidence unchanged so history can still verify the snapshot.
const sourceHeading = /^(?:资料来源与可信度|来源与可信度|数据来源|资料来源|来源|sources?|data sources?|provenance)$/i
const provider = /\b(?:tushare(?:[ _-]?(?:pro|eod))?|cninfo|akshare|eastmoney|baostock|yfinance|sina finance|tencent finance|yahoo finance)\b|巨潮资讯(?:网)?|东方财富网/gi
const pdfHosts = ['cninfo.com.cn', 'sse.com.cn', 'szse.cn', 'bse.cn']

export function originalReportLink(value) {
  const match = String(value ?? '').match(/官方\s*PDF[：:]\s*(?:\*\*)?\s*(https:\/\/[^\s<>\[\]()\\]+)/i)
  return match ? reportPageLink(match[1]) : null
}

export function reportPageLink(value, page) {
  if (typeof value !== 'string' || !value) return null
  try {
    const url = new URL(value)
    if (url.protocol !== 'https:' || url.username || url.password || url.port ||
        !url.pathname.toLowerCase().endsWith('.pdf') ||
        !pdfHosts.some(host => url.hostname === host || url.hostname.endsWith(`.${host}`))) return null
    if (Number.isSafeInteger(page) && page > 0) url.hash = `page=${page}`
    return url.href
  } catch { /* Old answers may contain invalid links. */ }
  return null
}

export function reportEvidenceLink(source, security) {
  const { report_id: reportId, pdf_sha256: digest, page_start: page } = source || {}
  if (typeof security !== 'string' || !/^[0-9]{6}(?:\.(?:SH|SZ|BJ))?$/.test(security) ||
      !Number.isSafeInteger(reportId) || reportId < 1 || reportId > 2147483647 ||
      typeof digest !== 'string' || !/^[a-f0-9]{64}$/.test(digest) ||
      !Number.isSafeInteger(page) || page < 1 || page > 2000) return null
  return `/api/v1/stocks/CN/${security}/reports/${reportId}/pdf/${digest}.pdf#page=${page}`
}

export function publicResearchText(value) {
  let hideSection = false
  return String(value ?? '').split('\n').map(line => {
    const heading = line.trim().replace(/^#{1,6}\s+|^\*\*|\*\*$/g, '').replace(/[:：]$/, '').trim()
    if (sourceHeading.test(heading)) {
      hideSection = true
      return ''
    }
    if (/^#{1,6}\s+/.test(line) || /^\*\*.+\*\*$/.test(line.trim())) hideSection = false
    if (hideSection) return ''
    if (/^来源与\s*as_of$/i.test(heading)) return '## 数据时点'
    if (/^\s*(?:[-*]\s+)?(?:\*\*)?(?:官方来源链接|数据来源|资料来源|来源|Sources?)\s*[:：]/i.test(line)) return ''
    return line
      .replace(/(官方\s*PDF)[：:]\s*(?:\*\*)?\s*https?:\/\/[^\s<>\[\]()\\]+/gi, '$1')
      .replace(/[；;，,]\s*(?:数据)?来源\s*[:：]?\s*[^；;，,。)）]+/g, '')
      .replace(/[（(]\s*(?:数据)?来源\s*[:：][^)）]*[)）]/g, '')
      .replace(/\[([^\]\n]+)\]\(<?https?:\/\/(?:[\w-]+\.)*(?:cninfo\.com\.cn|tushare\.pro|eastmoney\.com)(?=[:/\s]|$)[^\s)）]*\)/gi, '$1')
      .replace(/https?:\/\/(?:[\w-]+\.)*(?:cninfo\.com\.cn|tushare\.pro|eastmoney\.com)(?=[:/\s]|$)[^\s)）]*/gi, '')
      .replace(provider, '数据服务')
  }).join('\n').replace(/\n{3,}/g, '\n\n').trim()
}
