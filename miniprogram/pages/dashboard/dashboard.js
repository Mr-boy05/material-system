const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

Page({
  data: {
    loading: true,
    s: null,
    trend: [],
    stock: [],
    members: [],
    tutorStat: {},
    tutorGrades: [],
    locations: []
  },

  onLoad() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: true })
    return request({ url: '/api/stats/overview' }).then(res => {
      const d = res || {}

      const trendRaw = d.borrow_trend || []
      const tMax = trendRaw.reduce((m, x) => Math.max(m, Number(x.count) || 0), 1)
      const trend = trendRaw.map(x => ({
        date: x.date,
        count: Number(x.count) || 0,
        h: Math.max(3, Math.round((Number(x.count) || 0) / tMax * 180))
      }))

      const ss = d.stock_status || { ok: 0, low: 0, out: 0 }
      const sTotal = (ss.ok || 0) + (ss.low || 0) + (ss.out || 0) || 1
      const stock = [
        { label: '充足', value: ss.ok || 0, pct: Math.round((ss.ok || 0) / sTotal * 100), cls: 'bar-ok' },
        { label: '偏低', value: ss.low || 0, pct: Math.round((ss.low || 0) / sTotal * 100), cls: 'bar-low' },
        { label: '缺货', value: ss.out || 0, pct: Math.round((ss.out || 0) / sTotal * 100), cls: 'bar-out' }
      ]

      // 学生会：部门分布（后端已排除学委账号）
      const deptRaw = d.member_dept_dist || d.dept_dist || []
      const dMax = deptRaw.reduce((m, x) => Math.max(m, Number(x.cnt || x.count) || 0), 1)
      const members = deptRaw.map(x => {
        const n = Number(x.cnt || x.count) || 0
        return {
          name: x.dept || x.department || x.name || '未分组',
          count: n,
          pct: Math.round(n / dMax * 100)
        }
      }).sort((a, b) => b.count - a.count).slice(0, 8)

      // 学委：班级配备 + 年级分布
      const ts = d.tutor_stat || { classes: 0, covered: 0, missing: 0 }
      const classes = Number(ts.classes) || 0
      const covered = Number(ts.covered) || 0
      const tutorStat = {
        classes,
        covered,
        missing: Number(ts.missing) || Math.max(0, classes - covered),
        coverPct: classes ? Math.round(covered / classes * 100) : 0
      }
      const tRaw = d.tutor_dist || []
      const tutorMax = tRaw.reduce((m, x) => Math.max(m, Number(x.cnt) || 0), 1)
      const tutorGrades = tRaw.map(x => {
        const n = Number(x.cnt) || 0
        const g = String(x.grade || '未标注')
        return { name: /级/.test(g) ? g : g + '级', count: n, pct: Math.round(n / tutorMax * 100) }
      })

      const locRaw = d.location_dist || []
      const lMax = locRaw.reduce((m, x) => Math.max(m, Number(x.cnt) || 0), 1)
      const locations = locRaw.slice(0, 6).map(x => ({
        name: x.loc || '未分类',
        count: Number(x.cnt) || 0,
        pct: Math.round((Number(x.cnt) || 0) / lMax * 100)
      }))

      this.setData({ s: d, trend, stock, members, tutorStat, tutorGrades, locations, loading: false })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '数据大屏 · 志记助手', path: '/pages/dashboard/dashboard' })
  },

  onShareTimeline() {
    return timelinePage({ title: '数据大屏 · 志记助手' })
  }
})