const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

function pad(n) { return n < 10 ? '0' + n : '' + n }
function today() {
  const d = new Date()
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
}
function hhmm() {
  const d = new Date()
  return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds())
}
// 异常按「缺勤 / 请假 / 迟到」三类归并，只留人名
function abGroups(arr) {
  const g = { '缺勤': [], '请假': [], '迟到': [] }
  ;(arr || []).forEach(x => {
    const k = (x.type === '缺勤' || x.type === '迟到') ? x.type : '请假'
    if (g[k]) g[k].push(x.name)
  })
  return ['缺勤', '请假', '迟到'].filter(k => g[k].length).map(k => k + ' ' + g[k].join('、')).join('　')
}

function shortDate(s) {
  if (!s) return ''
  const p = String(s).split('-')
  return p.length >= 3 ? (Number(p[1]) + '/' + Number(p[2])) : s
}

Page({
  data: {
    date: today(),
    loading: true,
    isAdmin: false,
    scopeText: '',
    updatedAt: '',

    kpi: { classes: 0, reported: 0, should: 0, actual: 0, rate: 0, late: 0, makeup: 0, absent: 0 },
    rank: [],
    trend: [],
    rankMax: 100
  },

  onLoad(q) {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({
      isAdmin: info.role === 'admin',
      date: (q && q.date) || today(),
      scopeText: info.role === 'admin' ? '全院数据' : ((info.class_name || '本班') + ' · 本班数据')
    })
    this.load()
  },

  onShow() {
    if (!wx.getStorageSync('token')) return
    this.startTimer()
  },

  onHide() { this.stopTimer() },
  onUnload() { this.stopTimer() },

  startTimer() {
    this.stopTimer()
    this.timer = setInterval(() => { this.load(true) }, 60000)
  },

  stopTimer() {
    if (this.timer) {
      clearInterval(this.timer)
      this.timer = null
    }
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load(silent) {
    if (!silent) this.setData({ loading: true })
    const date = this.data.date
    return Promise.all([
      request({ url: '/api/early/summary?date=' + date }),
      this.loadTrend()
    ]).then(([sum, trend]) => {
      const raw = (sum && sum.classes) || []
      let should = 0
      let actual = 0
      let reported = 0
      let late = 0
      let makeup = 0
      let absent = 0

      const rank = raw.map(c => {
        const s = Number(c.should) || 0
        const a = c.actual === null || c.actual === undefined ? null : Number(c.actual)
        should += s
        if (a !== null) actual += a
        if (c.reported) reported += 1
        if (c.is_late) late += 1
        if (c.is_makeup) makeup += 1
        const ab = c.abnormal || []
        ab.forEach(x => {
          if (x.type === '缺勤') absent += 1
        })
        const rate = c.rate === null || c.rate === undefined ? null : Math.round(Number(c.rate) * 10) / 10
        return {
          class_id: c.class_id,
          class_name: c.class_name,
          rate,
          rateText: rate === null ? '—' : rate + '%',
          barW: rate === null ? 0 : Math.max(2, Math.min(100, Math.round(rate))),
          lvl: rate === null ? 'none' : (rate >= 95 ? 'good' : (rate >= 85 ? 'mid' : 'bad')),
          reported: !!c.reported,
          flag: c.is_makeup ? '补报' : (c.is_late ? '迟报' : ''),
          mk: !!c.is_makeup,
          nums: (a === null ? '—' : a) + '/' + s,
          abText: abGroups(ab)
        }
      }).sort((x, y) => {
        if (x.rate === null && y.rate === null) return 0
        if (x.rate === null) return 1
        if (y.rate === null) return -1
        return y.rate - x.rate
      })

      const rateNum = should ? Math.round(actual * 1000 / should) / 10 : 0

      this.setData({
        loading: false,
        kpi: {
          classes: raw.length,
          reported,
          should,
          actual,
          late,
          makeup,
          absent,
          rate: rateNum,
          rateText: should ? rateNum + '%' : '—',
          total: actual + ' / ' + should
        },
        rank: rank.slice(0, 15),
        trend,
        updatedAt: hhmm()
      })

      this.drawTrend(trend)
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  loadTrend() {
    return request({ url: '/api/early/trend_all?days=14' })
      .catch(() => request({ url: '/api/early/trend?days=14' }))
      .then(rows => {
        const arr = Array.isArray(rows) ? rows : []
        return arr.map(r => {
          const s = Number(r.should !== undefined ? r.should : r.should_count) || 0
          const a = Number(r.actual !== undefined ? r.actual : r.actual_count) || 0
          let rate = r.rate
          if (rate === null || rate === undefined) rate = s ? Math.round(a * 1000 / s) / 10 : null
          return {
            d: r.date || r.report_date,
            label: shortDate(r.date || r.report_date),
            rate: rate === null ? null : Math.round(Number(rate) * 10) / 10,
            should: s,
            actual: a
          }
        }).filter(x => x.d)
      })
      .catch(() => [])
  },

  drawTrend(rows) {
    const q = wx.createSelectorQuery()
    q.select('#trendCv').fields({ node: true, size: true }).exec(res => {
      const r = res && res[0]
      if (!r || !r.node) return
      const cv = r.node
      const ctx = cv.getContext('2d')
      let dpr = 2
      try {
        dpr = (wx.getWindowInfo ? wx.getWindowInfo().pixelRatio : wx.getSystemInfoSync().pixelRatio) || 2
      } catch (e) { dpr = 2 }
      const W = r.width
      const H = r.height
      cv.width = W * dpr
      cv.height = H * dpr
      ctx.scale(dpr, dpr)
      ctx.clearRect(0, 0, W, H)

      const data = (rows || []).slice(-14)
      if (!data.length) {
        ctx.fillStyle = 'rgba(255,255,255,.45)'
        ctx.font = '12px sans-serif'
        ctx.textAlign = 'center'
        ctx.fillText('暂无趋势数据', W / 2, H / 2)
        return
      }

      const padL = 30
      const padR = 12
      const padT = 16
      const padB = 22
      const cw = W - padL - padR
      const ch = H - padT - padB

      // 网格
      ctx.strokeStyle = 'rgba(255,255,255,.10)'
      ctx.lineWidth = 1
      const lines = 4
      for (let i = 0; i <= lines; i++) {
        const y = padT + ch * i / lines
        ctx.beginPath()
        ctx.moveTo(padL, y)
        ctx.lineTo(W - padR, y)
        ctx.stroke()
        const val = 100 - i * (100 / lines)
        ctx.fillStyle = 'rgba(255,255,255,.42)'
        ctx.font = '9px sans-serif'
        ctx.textAlign = 'right'
        ctx.fillText(Math.round(val) + '', padL - 6, y + 3)
      }

      const stepX = data.length > 1 ? cw / (data.length - 1) : 0
      const pts = data.map((d, i) => {
        const v = d.rate === null || d.rate === undefined ? null : Math.max(0, Math.min(100, d.rate))
        return {
          x: padL + stepX * i,
          y: v === null ? null : padT + ch * (1 - v / 100),
          v,
          label: d.label
        }
      })

      // 面积
      const valid = pts.filter(p => p.y !== null)
      if (valid.length > 1) {
        const g = ctx.createLinearGradient(0, padT, 0, padT + ch)
        g.addColorStop(0, 'rgba(41,182,246,.42)')
        g.addColorStop(1, 'rgba(41,182,246,0)')
        ctx.beginPath()
        ctx.moveTo(valid[0].x, padT + ch)
        valid.forEach(p => ctx.lineTo(p.x, p.y))
        ctx.lineTo(valid[valid.length - 1].x, padT + ch)
        ctx.closePath()
        ctx.fillStyle = g
        ctx.fill()

        // 折线
        ctx.beginPath()
        valid.forEach((p, i) => {
          if (i === 0) ctx.moveTo(p.x, p.y)
          else ctx.lineTo(p.x, p.y)
        })
        ctx.strokeStyle = '#4fc3f7'
        ctx.lineWidth = 2
        ctx.lineJoin = 'round'
        ctx.stroke()

        // 点
        valid.forEach((p, i) => {
          ctx.beginPath()
          ctx.arc(p.x, p.y, i === valid.length - 1 ? 4 : 2.4, 0, Math.PI * 2)
          ctx.fillStyle = i === valid.length - 1 ? '#ffffff' : '#4fc3f7'
          ctx.fill()
        })

        // 末端数值
        const last = valid[valid.length - 1]
        ctx.fillStyle = '#ffffff'
        ctx.font = 'bold 11px sans-serif'
        ctx.textAlign = 'right'
        ctx.fillText((last.v === null ? '' : last.v + '%'), Math.min(W - padR, last.x + 2), Math.max(padT + 10, last.y - 8))
      }

      // x 轴标签
      ctx.fillStyle = 'rgba(255,255,255,.42)'
      ctx.font = '9px sans-serif'
      ctx.textAlign = 'center'
      const skip = data.length > 7 ? 2 : 1
      pts.forEach((p, i) => {
        if (i % skip !== 0 && i !== pts.length - 1) return
        ctx.fillText(p.label, p.x, H - 6)
      })
    })
  },

  refresh() {
    wx.showLoading({ title: '刷新中' })
    this.load().then(() => {
      wx.hideLoading()
      wx.showToast({ title: '已刷新', icon: 'none' })
    }).catch(() => wx.hideLoading())
  },

  onShareAppMessage() {
    return sharePage({
      title: '早自习出勤大屏 · ' + (this.data.kpi.rateText || ''),
      path: '/pages/early-board/early-board'
    })
  },

  onShareTimeline() {
    return timelinePage({ title: '早自习出勤大屏 · 城治学生会' })
  }
})
