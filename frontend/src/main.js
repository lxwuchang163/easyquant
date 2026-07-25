// 前端入口：选股仪表盘（10 核心因子版）
import * as echarts from 'echarts'
import { api } from './api.js'

const app = document.getElementById('app')

let currentTab = 'dashboard'
let selectedStock = null

function render() {
  app.innerHTML = `
    <div class="header">
      <h1>A股量化选股系统</h1>
      <div class="actions">
        <button id="btn-run">立即运行</button>
        <button id="btn-refresh">刷新</button>
      </div>
    </div>
    <div class="container">
      <div class="tabs">
        <div class="tab ${currentTab === 'dashboard' ? 'active' : ''}" data-tab="dashboard">今日选股</div>
        <div class="tab ${currentTab === 'history' ? 'active' : ''}" data-tab="history">历史记录</div>
        <div class="tab ${currentTab === 'analysis' ? 'active' : ''}" data-tab="analysis">因子分析</div>
        <div class="tab ${currentTab === 'backtest' ? 'active' : ''}" data-tab="backtest">回测</div>
        <div class="tab ${currentTab === 'detail' ? 'active' : ''}" data-tab="detail">个股详情</div>
      </div>
      <div id="tab-content"></div>
    </div>
  `

  document.querySelectorAll('.tab').forEach(t => {
    t.addEventListener('click', () => {
      currentTab = t.dataset.tab
      render()
    })
  })

  document.getElementById('btn-run').addEventListener('click', runPipeline)
  document.getElementById('btn-refresh').addEventListener('click', () => loadTab())

  loadTab()
}

async function loadTab() {
  const content = document.getElementById('tab-content')
  if (currentTab === 'dashboard') await loadDashboard(content)
  else if (currentTab === 'history') await loadHistory(content)
  else if (currentTab === 'analysis') await loadAnalysis(content)
  else if (currentTab === 'backtest') await loadBacktest(content)
  else if (currentTab === 'detail') await loadDetail(content)
}

// ===== 今日选股仪表盘 =====
async function loadDashboard(container) {
  container.innerHTML = '<div class="loading">加载中...</div>'
  try {
    const data = await api.getLatestSelection()
    if (!data.results || data.results.length === 0) {
      container.innerHTML = '<div class="empty">暂无选股数据，请先点击"立即运行"</div>'
      return
    }

    const rows = data.results.map(r => {
      const rankClass = r.rank <= 3 ? `rank-${r.rank}` : 'rank-other'
      const scorePercent = Math.max(0, Math.min(100, (r.composite_score + 3) / 6 * 100))
      return `
        <tr data-code="${r.ts_code}">
          <td><span class="rank-badge ${rankClass}">${r.rank}</span></td>
          <td><strong>${r.ts_code}</strong></td>
          <td>${r.name}</td>
          <td>${r.industry || '-'}</td>
          <td>
            <span class="score-bar"><span class="score-fill" style="width:${scorePercent}%"></span></span>
            ${r.composite_score.toFixed(4)}
          </td>
          <td>${r.quality_z != null ? r.quality_z.toFixed(3) : '-'}</td>
          <td>${r.growth_z != null ? r.growth_z.toFixed(3) : '-'}</td>
          <td>${r.value_z != null ? r.value_z.toFixed(3) : '-'}</td>
          <td>${r.momentum_z != null ? r.momentum_z.toFixed(3) : '-'}</td>
          <td>${r.risk_z != null ? r.risk_z.toFixed(3) : '-'}</td>
          <td>${r.market_cap != null ? r.market_cap.toFixed(1) + '亿' : '-'}</td>
        </tr>
      `
    }).join('')

    container.innerHTML = `
      <div class="stats">
        <div class="stat-item"><div class="label">选股日期</div><div class="value">${data.trade_date}</div></div>
        <div class="stat-item"><div class="label">选股数量</div><div class="value">${data.count}</div></div>
      </div>
      <div class="chart-row">
        <div class="card"><h2>综合得分 Top 20</h2><div id="chart-score" class="chart-container"></div></div>
        <div class="card"><h2>行业分布</h2><div id="chart-industry" class="chart-container"></div></div>
      </div>
      <div class="card">
        <h2>分组得分雷达图（前5名平均）</h2>
        <div id="chart-radar-top5" class="chart-container" style="height:350px"></div>
      </div>
      <div class="card">
        <h2>选股明细（点击行查看个股详情）</h2>
        <table>
          <thead>
            <tr>
              <th>排名</th><th>代码</th><th>名称</th><th>行业</th>
              <th>综合分</th><th>质量</th><th>成长</th><th>估值</th><th>动量</th><th>风险</th><th>市值</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `

    container.querySelectorAll('tr[data-code]').forEach(tr => {
      tr.addEventListener('click', () => {
        selectedStock = tr.dataset.code
        currentTab = 'detail'
        render()
      })
    })

    drawScoreChart(data.results)
    drawIndustryChart(data.results)
    drawTop5Radar(data.results)
  } catch (e) {
    container.innerHTML = `<div class="error">加载失败: ${e.message}</div>`
  }
}

function drawScoreChart(results) {
  const dom = document.getElementById('chart-score')
  if (!dom) return
  const chart = echarts.init(dom)
  const sorted = [...results].sort((a, b) => a.composite_score - b.composite_score)
  chart.setOption({
    tooltip: { trigger: 'axis' },
    grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
    xAxis: { type: 'value', name: '综合分' },
    yAxis: { type: 'category', data: sorted.map(r => r.ts_code) },
    series: [{ type: 'bar', data: sorted.map(r => r.composite_score), itemStyle: { color: '#2563eb' } }],
  })
  window.addEventListener('resize', () => chart.resize())
}

function drawIndustryChart(results) {
  const dom = document.getElementById('chart-industry')
  if (!dom) return
  const counts = {}
  results.forEach(r => {
    const ind = r.industry || '未知'
    counts[ind] = (counts[ind] || 0) + 1
  })
  const data = Object.entries(counts).map(([name, value]) => ({ name, value }))
  const chart = echarts.init(dom)
  chart.setOption({
    tooltip: { trigger: 'item' },
    legend: { orient: 'vertical', right: 0, top: 'center', textStyle: { fontSize: 12 } },
    series: [{
      type: 'pie', radius: ['40%', '70%'], center: ['40%', '50%'],
      data, label: { show: false },
    }],
  })
  window.addEventListener('resize', () => chart.resize())
}

function drawTop5Radar(results) {
  const dom = document.getElementById('chart-radar-top5')
  if (!dom || !results.length) return
  const top5 = results.slice(0, 5)
  const groups = ['质量', '成长', '估值', '动量', '风险']
  const toDisplay = (z) => Math.max(0, Math.min(100, (z + 3) / 6 * 100))
  const avg = groups.map((_, i) => {
    const keys = ['quality_z', 'growth_z', 'value_z', 'momentum_z', 'risk_z']
    const vals = top5.map(r => r[keys[i]] || 0)
    const avgVal = vals.reduce((a, b) => a + b, 0) / vals.length
    return toDisplay(avgVal)
  })
  const chart = echarts.init(dom)
  chart.setOption({
    tooltip: {},
    radar: {
      indicator: groups.map(name => ({ name, max: 100 })),
      shape: 'polygon',
      splitArea: { show: true },
    },
    series: [{
      type: 'radar',
      data: [{ value: avg, name: 'Top5 平均', areaStyle: { color: 'rgba(37, 99, 235, 0.3)' }, lineStyle: { color: '#2563eb' } }],
    }],
  })
  window.addEventListener('resize', () => chart.resize())
}

// ===== 历史记录 =====
async function loadHistory(container) {
  container.innerHTML = '<div class="loading">加载中...</div>'
  try {
    const data = await api.getSelectionHistory(30)
    if (!data.dates || data.dates.length === 0) {
      container.innerHTML = '<div class="empty">暂无历史记录</div>'
      return
    }
    container.innerHTML = `
      <div class="card">
        <h2>选择日期</h2>
        <div class="history-list" id="history-dates">
          ${data.dates.map(d => `<div class="date-chip" data-date="${d}">${d}</div>`).join('')}
        </div>
      </div>
      <div id="history-result"></div>
    `
    const chips = container.querySelectorAll('.date-chip')
    if (chips.length > 0) {
      chips[0].classList.add('active')
      await loadHistoryResult(chips[0].dataset.date)
    }
    chips.forEach(chip => {
      chip.addEventListener('click', async () => {
        chips.forEach(c => c.classList.remove('active'))
        chip.classList.add('active')
        await loadHistoryResult(chip.dataset.date)
      })
    })
  } catch (e) {
    container.innerHTML = `<div class="error">加载失败: ${e.message}</div>`
  }
}

async function loadHistoryResult(date) {
  const el = document.getElementById('history-result')
  el.innerHTML = '<div class="loading">加载中...</div>'
  try {
    const data = await api.getSelectionByDate(date)
    const rows = data.results.map(r => {
      const rankClass = r.rank <= 3 ? `rank-${r.rank}` : 'rank-other'
      return `
        <tr data-code="${r.ts_code}">
          <td><span class="rank-badge ${rankClass}">${r.rank}</span></td>
          <td><strong>${r.ts_code}</strong></td>
          <td>${r.name}</td>
          <td>${r.industry || '-'}</td>
          <td>${r.composite_score.toFixed(4)}</td>
          <td>${r.quality_z != null ? r.quality_z.toFixed(3) : '-'}</td>
          <td>${r.growth_z != null ? r.growth_z.toFixed(3) : '-'}</td>
          <td>${r.value_z != null ? r.value_z.toFixed(3) : '-'}</td>
          <td>${r.momentum_z != null ? r.momentum_z.toFixed(3) : '-'}</td>
          <td>${r.risk_z != null ? r.risk_z.toFixed(3) : '-'}</td>
        </tr>
      `
    }).join('')
    el.innerHTML = `
      <div class="card">
        <h2>${date} 选股结果（${data.count} 只）</h2>
        <table>
          <thead>
            <tr>
              <th>排名</th><th>代码</th><th>名称</th><th>行业</th>
              <th>综合分</th><th>质量</th><th>成长</th><th>估值</th><th>动量</th><th>风险</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `
    el.querySelectorAll('tr[data-code]').forEach(tr => {
      tr.addEventListener('click', () => {
        selectedStock = tr.dataset.code
        currentTab = 'detail'
        render()
      })
    })
  } catch (e) {
    el.innerHTML = `<div class="error">加载失败: ${e.message}</div>`
  }
}

// ===== 因子分析页 =====
async function loadAnalysis(container) {
  const today = new Date().toISOString().slice(0, 10)
  const thirtyDaysAgo = new Date(Date.now() - 90 * 24 * 3600 * 1000).toISOString().slice(0, 10)
  container.innerHTML = `
    <div class="card">
      <h2>因子 IC 分析 / 权重优化</h2>
      <div class="form-row">
        <label>起始日期: <input type="date" id="analysis-start" value="${thirtyDaysAgo}" /></label>
        <label>结束日期: <input type="date" id="analysis-end" value="${today}" /></label>
        <label>持有期(天): <input type="number" id="analysis-holding" value="5" min="1" max="60" style="width:80px" /></label>
        <label>优化方法:
          <select id="analysis-method">
            <option value="icir">ICIR（推荐）</option>
            <option value="ic">IC 均值</option>
            <option value="rank_ic">Rank IC</option>
            <option value="rank_icir">Rank ICIR</option>
            <option value="equal">等权</option>
          </select>
        </label>
        <button id="analysis-btn">开始分析</button>
      </div>
    </div>
    <div id="analysis-result"></div>
  `
  document.getElementById('analysis-btn').addEventListener('click', async () => {
    const start = document.getElementById('analysis-start').value
    const end = document.getElementById('analysis-end').value
    const holding = parseInt(document.getElementById('analysis-holding').value)
    const method = document.getElementById('analysis-method').value
    const resultEl = document.getElementById('analysis-result')
    resultEl.innerHTML = '<div class="loading">分析中，请稍候...（计算多因子IC需要时间）</div>'
    try {
      const [icData, optData] = await Promise.all([
        api.analyzeIC(start, end, holding),
        api.optimizeWeights(start, end, method),
      ])
      renderAnalysisResult(resultEl, icData, optData)
    } catch (e) {
      resultEl.innerHTML = `<div class="error">分析失败: ${e.message}</div>`
    }
  })
}

function renderAnalysisResult(el, icData, optData) {
  const results = icData.results || {}
  const factorNames = Object.keys(results)
  if (factorNames.length === 0) {
    el.innerHTML = '<div class="empty">无数据</div>'
    return
  }

  const icRows = factorNames.map(fname => {
    const r = results[fname] || {}
    const icColor = (r.ic_mean || 0) > 0 ? 'text-green' : 'text-red'
    const ricColor = (r.rank_ic_mean || 0) > 0 ? 'text-green' : 'text-red'
    return `
      <tr>
        <td>${fname}</td>
        <td class="${icColor}">${r.ic_mean != null ? r.ic_mean.toFixed(4) : '-'}</td>
        <td>${r.icir != null ? r.icir.toFixed(3) : '-'}</td>
        <td>${r.ic_positive_ratio != null ? (r.ic_positive_ratio * 100).toFixed(1) + '%' : '-'}</td>
        <td class="${ricColor}">${r.rank_ic_mean != null ? r.rank_ic_mean.toFixed(4) : '-'}</td>
        <td>${r.rank_icir != null ? r.rank_icir.toFixed(3) : '-'}</td>
        <td>${r.rank_ic_positive_ratio != null ? (r.rank_ic_positive_ratio * 100).toFixed(1) + '%' : '-'}</td>
        <td>${optData.factor_weights?.[fname] != null ? (optData.factor_weights[fname] * 100).toFixed(2) + '%' : '-'}</td>
      </tr>
    `
  }).join('')

  const groupRows = Object.entries(optData.group_weights || {}).map(([g, w]) =>
    `<tr><td>${g}</td><td>${(w * 100).toFixed(2)}%</td></tr>`
  ).join('')

  el.innerHTML = `
    <div class="card">
      <h2>因子有效性分析（${icData.start} ~ ${icData.end}）</h2>
      <table>
        <thead>
          <tr>
            <th>因子</th><th>IC均值</th><th>ICIR</th><th>IC胜率</th>
            <th>Rank IC均值</th><th>Rank ICIR</th><th>Rank IC胜率</th><th>优化权重</th>
          </tr>
        </thead>
        <tbody>${icRows}</tbody>
      </table>
    </div>
    <div class="chart-row">
      <div class="card">
        <h2>因子权重分布</h2>
        <div id="chart-factor-weights" class="chart-container" style="height:320px"></div>
      </div>
      <div class="card">
        <h2>分组权重</h2>
        <table>
          <tr><th>分组</th><th>权重</th></tr>
          ${groupRows}
        </table>
      </div>
    </div>
    <div class="card">
      <h2>IC 序列图（前5个因子）</h2>
      <div id="chart-ic-series" class="chart-container" style="height:350px"></div>
    </div>
  `
  drawFactorWeightsChart(optData.factor_weights || {})
  drawICSeriesChart(results, factorNames.slice(0, 5))
}

function drawFactorWeightsChart(weights) {
  const dom = document.getElementById('chart-factor-weights')
  if (!dom) return
  const entries = Object.entries(weights).sort((a, b) => b[1] - a[1])
  const chart = echarts.init(dom)
  chart.setOption({
    tooltip: { trigger: 'item', formatter: '{b}: {d}%' },
    series: [{
      type: 'pie', radius: ['35%', '65%'],
      data: entries.map(([name, value]) => ({ name, value })),
      label: { show: true, formatter: '{b}: {d}%' },
    }],
  })
  window.addEventListener('resize', () => chart.resize())
}

function drawICSeriesChart(results, factorNames) {
  const dom = document.getElementById('chart-ic-series')
  if (!dom) return
  if (factorNames.length === 0) return
  const firstFactor = factorNames[0]
  const series = results[firstFactor]?.ic_series || []
  const dates = series.map(s => s.date)
  const chart = echarts.init(dom)
  const seriesData = factorNames.map(fname => ({
    name: fname,
    type: 'line',
    data: (results[fname]?.ic_series || []).map(s => s.ic),
    smooth: true,
    symbol: 'none',
  }))
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { data: factorNames },
    grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
    xAxis: { type: 'category', data: dates },
    yAxis: { type: 'value', name: 'IC' },
    series: seriesData,
  })
  window.addEventListener('resize', () => chart.resize())
}

// ===== 回测页 =====
async function loadBacktest(container) {
  const today = new Date().toISOString().slice(0, 10)
  const thirtyDaysAgo = new Date(Date.now() - 180 * 24 * 3600 * 1000).toISOString().slice(0, 10)
  container.innerHTML = `
    <div class="card">
      <h2>策略回测</h2>
      <div class="form-row">
        <label>起始日期: <input type="date" id="bt-start" value="${thirtyDaysAgo}" /></label>
        <label>结束日期: <input type="date" id="bt-end" value="${today}" /></label>
        <label>选股数量: <input type="number" id="bt-topn" value="100" min="10" max="500" style="width:80px" /></label>
        <label>调仓频率: <input type="number" id="bt-freq" value="5" min="1" max="20" style="width:60px" />天</label>
        <label>单边成本: <input type="number" id="bt-cost" value="0.001" step="0.001" min="0" max="0.01" style="width:70px" /></label>
        <button id="bt-btn">开始回测</button>
      </div>
    </div>
    <div id="bt-result"></div>
  `
  document.getElementById('bt-btn').addEventListener('click', async () => {
    const start = document.getElementById('bt-start').value
    const end = document.getElementById('bt-end').value
    const topN = parseInt(document.getElementById('bt-topn').value)
    const freq = parseInt(document.getElementById('bt-freq').value)
    const cost = parseFloat(document.getElementById('bt-cost').value)
    const resultEl = document.getElementById('bt-result')
    resultEl.innerHTML = '<div class="loading">回测中，请稍候...</div>'
    try {
      const data = await api.runBacktest(start, end, topN, freq, cost)
      renderBacktestResult(resultEl, data)
    } catch (e) {
      resultEl.innerHTML = `<div class="error">回测失败: ${e.message}</div>`
    }
  })
}

function renderBacktestResult(el, data) {
  if (!data || !data.nav_series || data.nav_series.length === 0) {
    el.innerHTML = '<div class="empty">无回测数据</div>'
    return
  }
  const color = (v) => v > 0 ? 'text-green' : 'text-red'
  const fmt = (v) => v != null ? (v * 100).toFixed(2) + '%' : '-'
  el.innerHTML = `
    <div class="card">
      <h2>回测结果（${data.start_date} ~ ${data.end_date}）</h2>
      <div class="stats">
        <div class="stat-item"><div class="label">总收益率</div><div class="value ${color(data.total_return)}">${fmt(data.total_return)}</div></div>
        <div class="stat-item"><div class="label">年化收益率</div><div class="value ${color(data.annual_return)}">${fmt(data.annual_return)}</div></div>
        <div class="stat-item"><div class="label">年化波动率</div><div class="value">${fmt(data.annual_vol)}</div></div>
        <div class="stat-item"><div class="label">夏普比率</div><div class="value">${data.sharpe.toFixed(2)}</div></div>
        <div class="stat-item"><div class="label">最大回撤</div><div class="value text-red">${fmt(data.max_drawdown)}</div></div>
        <div class="stat-item"><div class="label">胜率</div><div class="value">${(data.win_rate * 100).toFixed(1)}%</div></div>
        <div class="stat-item"><div class="label">盈亏比</div><div class="value">${data.profit_factor.toFixed(2)}</div></div>
        <div class="stat-item"><div class="label">调仓次数</div><div class="value">${data.rebalance_count}</div></div>
      </div>
    </div>
    <div class="card">
      <h2>净值曲线</h2>
      <div id="chart-nav" class="chart-container" style="height:400px"></div>
    </div>
    <div class="card">
      <h2>各期持仓概览</h2>
      <div style="max-height:300px;overflow-y:auto">
        <table>
          <thead><tr><th>调仓日</th><th>持有收益</th><th>净收益</th><th>持仓数</th></tr></thead>
          <tbody>
            ${(data.holdings_history || []).map(h => `
              <tr>
                <td>${h.trade_date}</td>
                <td class="${(h.avg_return || 0) > 0 ? 'text-green' : 'text-red'}">${((h.avg_return || 0) * 100).toFixed(2)}%</td>
                <td class="${(h.net_return || 0) > 0 ? 'text-green' : 'text-red'}">${((h.net_return || 0) * 100).toFixed(2)}%</td>
                <td>${(h.holdings || []).length}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `
  drawNavChart(data.nav_series)
}

function drawNavChart(navSeries) {
  const dom = document.getElementById('chart-nav')
  if (!dom) return
  const dates = navSeries.map(n => n.date)
  const navs = navSeries.map(n => n.nav)
  const chart = echarts.init(dom)
  chart.setOption({
    tooltip: { trigger: 'axis', formatter: p => `${p[0].axisValue}<br/>净值: ${p[0].data.toFixed(4)}` },
    grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
    xAxis: { type: 'category', data: dates },
    yAxis: { type: 'value', name: '净值', scale: true },
    series: [{
      type: 'line', data: navs, smooth: false, symbol: 'none',
      areaStyle: { color: 'rgba(37, 99, 235, 0.15)' },
      lineStyle: { color: '#2563eb', width: 2 },
    }],
  })
  window.addEventListener('resize', () => chart.resize())
}

// ===== 个股详情 =====
async function loadDetail(container) {
  container.innerHTML = `
    <div class="card">
      <div class="search-box">
        <input id="stock-input" type="text" placeholder="输入股票代码，如 000001.SZ" value="${selectedStock || ''}" />
        <button id="search-btn">查询</button>
      </div>
    </div>
    <div id="detail-result"></div>
  `
  document.getElementById('search-btn').addEventListener('click', async () => {
    selectedStock = document.getElementById('stock-input').value.trim()
    await loadDetailResult(selectedStock)
  })
  if (selectedStock) await loadDetailResult(selectedStock)
}

async function loadDetailResult(code) {
  const el = document.getElementById('detail-result')
  if (!code) return
  el.innerHTML = '<div class="loading">加载中...</div>'
  try {
    const [factor, quotes] = await Promise.all([
      api.getFactorDetail(code),
      api.getQuotes(code, 90),
    ])
    const raw = factor.raw_factors || {}

    const toDisplay = (z) => Math.max(0, Math.min(100, (z + 3) / 6 * 100))

    const factorRows = [
      ['ROE', raw.roe != null ? raw.roe.toFixed(2) + '%' : '-', factor.roe_z?.toFixed(3) || '-', '质量'],
      ['经营现金流/净利润', raw.ocf_to_np != null ? raw.ocf_to_np.toFixed(2) : '-', factor.ocf_to_np_z?.toFixed(3) || '-', '质量'],
      ['净利润增长率', raw.net_profit_growth != null ? raw.net_profit_growth.toFixed(2) + '%' : '-', factor.net_profit_growth_z?.toFixed(3) || '-', '成长'],
      ['PE 市盈率', raw.pe != null ? raw.pe.toFixed(2) : '-', factor.pe_z?.toFixed(3) || '-', '估值'],
      ['PB 市净率', raw.pb != null ? raw.pb.toFixed(2) : '-', factor.pb_z?.toFixed(3) || '-', '估值'],
      ['BIAS20 乖离率', raw.bias20 != null ? raw.bias20.toFixed(2) + '%' : '-', factor.bias20_z?.toFixed(3) || '-', '动量'],
      ['60日动量', raw.momentum60 != null ? raw.momentum60.toFixed(2) + '%' : '-', factor.momentum60_z?.toFixed(3) || '-', '动量'],
      ['成交额趋势', raw.amount_trend != null ? raw.amount_trend.toFixed(2) : '-', factor.amount_trend_z?.toFixed(3) || '-', '动量'],
      ['20日波动率', raw.volatility20 != null ? raw.volatility20.toFixed(2) + '%' : '-', factor.volatility20_z?.toFixed(3) || '-', '风险'],
      ['总市值', raw.market_cap != null ? raw.market_cap.toFixed(2) + '亿' : '-', factor.market_cap_z?.toFixed(3) || '-', '风险'],
    ].map(([name, raw, z, group]) => `
      <tr>
        <td>${name}</td><td>${raw}</td><td>${z}</td><td>${group}</td>
      </tr>
    `).join('')

    el.innerHTML = `
      <div class="chart-row">
        <div class="card">
          <h2>${code} 五组雷达图</h2>
          <div id="chart-radar-group" class="chart-container" style="height:350px"></div>
        </div>
        <div class="card">
          <h2>${code} 10因子明细</h2>
          <table>
            <tr><th>因子</th><th>原始值</th><th>Z得分</th><th>组别</th></tr>
            ${factorRows}
            <tr style="font-weight:700;background:#eff6ff">
              <td>综合得分</td><td>-</td>
              <td colspan="2">${factor.composite_score?.toFixed(4) || '-'}</td>
            </tr>
          </table>
        </div>
      </div>
      <div class="card">
        <h2>${code} 10因子雷达图</h2>
        <div id="chart-radar-10" class="chart-container" style="height:420px"></div>
      </div>
      <div class="card">
        <h2>${code} 近90日K线</h2>
        <div id="chart-kline" class="chart-container" style="height:450px"></div>
      </div>
    `

    // 五组雷达
    const groups = ['质量', '成长', '估值', '动量', '风险']
    const groupVals = [factor.quality_z, factor.growth_z, factor.value_z, factor.momentum_z, factor.risk_z]
      .map(v => toDisplay(v || 0))
    drawRadar('chart-radar-group', groups, groupVals, '分组得分')

    // 10因子雷达
    const names = ['ROE', 'OCF/NP', '净利增长', 'PE', 'PB', 'BIAS20', '动量60', '波动率', '成交额', '市值']
    const vals = [
      factor.roe_z, factor.ocf_to_np_z, factor.net_profit_growth_z,
      factor.pe_z, factor.pb_z,
      factor.bias20_z, factor.momentum60_z, factor.volatility20_z,
      factor.amount_trend_z, factor.market_cap_z,
    ].map(v => toDisplay(v || 0))
    drawRadar('chart-radar-10', names, vals, '10因子得分')

    drawKline(quotes.quotes || [])
  } catch (e) {
    el.innerHTML = `<div class="error">加载失败: ${e.message}</div>`
  }
}

function drawRadar(domId, indicators, values, seriesName) {
  const dom = document.getElementById(domId)
  if (!dom) return
  const chart = echarts.init(dom)
  chart.setOption({
    tooltip: {},
    radar: {
      indicator: indicators.map(name => ({ name, max: 100 })),
      shape: 'polygon',
      splitArea: { show: true },
    },
    series: [{
      type: 'radar',
      data: [{
        value: values, name: seriesName,
        areaStyle: { color: 'rgba(37, 99, 235, 0.3)' },
        lineStyle: { color: '#2563eb' },
      }],
    }],
  })
  window.addEventListener('resize', () => chart.resize())
}

function drawKline(quotes) {
  const dom = document.getElementById('chart-kline')
  if (!dom || quotes.length === 0) return
  const chart = echarts.init(dom)
  const sorted = [...quotes].sort((a, b) => a.trade_date.localeCompare(b.trade_date))
  const dates = sorted.map(q => q.trade_date)
  const ohlc = sorted.map(q => [q.open, q.close, q.low, q.high])
  const vol = sorted.map(q => q.vol)
  chart.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
    legend: { data: ['K线', '成交量'] },
    grid: [
      { left: '10%', right: '10%', height: '60%' },
      { left: '10%', right: '10%', top: '75%', height: '20%' },
    ],
    xAxis: [
      { type: 'category', data: dates, scale: true, boundaryGap: false },
      { type: 'category', gridIndex: 1, data: dates, scale: true },
    ],
    yAxis: [
      { scale: true, splitArea: { show: true } },
      { gridIndex: 1, splitNumber: 2 },
    ],
    series: [
      {
        name: 'K线', type: 'candlestick', data: ohlc,
        itemStyle: { color: '#ef4444', color0: '#22c55e', borderColor: '#ef4444', borderColor0: '#22c55e' },
      },
      { name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: vol, itemStyle: { color: '#93c5fd' } },
    ],
  })
  window.addEventListener('resize', () => chart.resize())
}

// ===== 触发流水线 =====
async function runPipeline() {
  const btn = document.getElementById('btn-run')
  btn.textContent = '运行中...'
  btn.disabled = true
  try {
    const result = await api.triggerRun()
    alert(`运行完成: ${result.status}\n行情: ${result.quotes}\n因子: ${result.factors}\n选股: ${result.selection}`)
    await loadTab()
  } catch (e) {
    alert(`运行失败: ${e.message}`)
  } finally {
    btn.textContent = '立即运行'
    btn.disabled = false
  }
}

render()
