const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

const TONE = { '缺勤': 'ab', '迟到': 'lt' }

Page({
  data: {
    range: 30,
    loading: true,
    list: [],
    groups: [],
    sum: { days: 0, records: 0, abnormal: 0, absent: 0 },
    keyword: '',
    tf: '',
    hitRows: 0,
    onlyAb: true
  },

  onLoad() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  onRange(e) {
    const d = Number(e.currentTarget.dataset.d) || 30
    if (d === this.data.range) return
    this.setData({ range: d })
    this.load()
  },

  load() {
    this.setData({ loading: true })
    return request({ url: '/api/early/history?days=' + this.data.range })
      .then(res => {
        this.setData({
          loading: false,
          list: (res && res.list) || [],
          sum: (res && res.summary) || { days: 0, records: 0, abnormal: 0, absent: 0 }
        })
        this.rebuild()
      })
      .catch(err => {
        this.setData({ loading: false })
        wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
      })
  },

  onSearch(e) {
    this.setData({ keyword: e.detail.value })
    this.rebuild()
  },

  clearSearch() {
    this.setData({ keyword: '' })
    this.rebuild()
  },

  onType(e) {
    this.setData({ tf: e.currentTarget.dataset.t || '' })
    this.rebuild()
  },

  // 按关键词 / 类型过滤，默认只留有异常的行
  rebuild() {
    const kw = (this.data.keyword || '').trim().toLowerCase()
    const tf = this.data.tf
    const onlyAb = !kw && !tf
    let hitRows = 0
    const groups = []

    ;(this.data.list || []).forEach(g => {
      const rows = []
      ;(g.items || []).forEach(it => {
        let tags = it.abnormal || []
        if (tf) {
          tags = tags.filter(t => (tf === '请假'
            ? (t.type !== '缺勤' && t.type !== '迟到')
            : t.type === tf))
        }
        const kwHit = !kw ||
          (it.class_name || '').toLowerCase().indexOf(kw) >= 0 ||
          tags.some(t => (t.name || '').toLowerCase().indexOf(kw) >= 0) ||
          (it.submitter_name || '').toLowerCase().indexOf(kw) >= 0
        if (!kwHit) return
        if (tf && !tags.length) return
        if (onlyAb && !tags.length) return
        hitRows += 1
        rows.push(Object.assign({}, it, {
          tags: tags.map(t => ({ name: t.name, type: t.type, tone: TONE[t.type] || 'lv' })),
          n: tags.length
        }))
      })
      if (!rows.length) return
      groups.push(Object.assign({}, g, {
        rows,
        shownAb: rows.reduce((n, r) => n + r.tags.length, 0)
      }))
    })

    this.setData({ groups, hitRows, onlyAb })
  },

  onShareAppMessage() {
    return sharePage({
      title: '早自习异常留存 · 城治学生会',
      path: '/pages/early-history/early-history'
    })
  },

  onShareTimeline() {
    return timelinePage({ title: '早自习异常留存 · 城治学生会' })
  }
})
