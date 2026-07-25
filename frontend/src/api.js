// API 请求封装
const BASE = '/api'

async function request(url, options = {}) {
  const res = await fetch(`${BASE}${url}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(err.detail || res.statusText)
  }
  return res.json()
}

export const api = {
  getLatestSelection: () => request('/selection/latest'),
  getSelectionHistory: (limit = 30) => request(`/selection/history?limit=${limit}`),
  getSelectionByDate: (date) => request(`/selection/${date}`),
  getQuotes: (code, days = 60) => request(`/quotes/${code}?days=${days}`),
  getFactorDetail: (code, date = null) => {
    const q = date ? `?trade_date=${date}` : ''
    return request(`/factors/${code}${q}`)
  },
  triggerRun: (date = null) => {
    const body = date ? { trade_date: date } : {}
    return request('/run', { method: 'POST', body: JSON.stringify(body) })
  },
  getConfig: () => request('/config'),
  analyzeIC: (start, end, holdingDays = 5) =>
    request(`/analysis/ic?start=${start}&end=${end}&holding_days=${holdingDays}`),
  optimizeWeights: (start, end, method = 'icir', minIC = 0) =>
    request(`/analysis/optimize?start=${start}&end=${end}&method=${method}&min_ic=${minIC}`),
  runBacktest: (start, end, topN = 100, rebalanceFreq = 5, cost = 0.001) =>
    request(`/analysis/backtest?start=${start}&end=${end}&top_n=${topN}&rebalance_freq=${rebalanceFreq}&cost=${cost}`),
}
