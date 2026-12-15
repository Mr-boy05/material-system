const { request } = require('../../utils/request')

function clean(t) {
  return String(t || '')
    .replace(/\*\*/g, '')
    .replace(/`/g, '')
    .replace(/^[-·\s]+/, '')
    .trim()
}

function parse(body) {
  const secs = []
  let cur = null
  String(body || '').split('\n').forEach(raw => {
    const line = raw.trim()
    if (!line) return
    if (line.indexOf('### ') === 0) {
      cur = { t: clean(line.slice(4)), items: [] }
      secs.push(cur)
      return
    }
    if (line.indexOf('- ') === 0) {
      const txt = clean(line.slice(2))
      if (!txt) return
      if (!cur) {
        cur = { t: '', items: [] }
        secs.push(cur)
      }
      cur.items.push(txt)
    }
  })
  return secs.filter(s => s.items.length)
}

Page({
  data: {
    cur: '',
    curDate: '',
    list: [],
    shown: [],
    step: 6,
    loading: true
  },

  onLoad() {
    request({ url: '/api/version', auth: false }).then(res => {
      const list = (res.changelog || []).map(v => ({
        version: v.version,
        date: v.date,
        secs: parse(v.content)
      }))
      const step = this.data.step
      this.setData({
        cur: res.version || '',
        curDate: res.date || '',
        list,
        shown: list.slice(0, step),
        loading: false
      })
    }).catch(() => {
      this.setData({ loading: false })
    })
  },

  more() {
    const step = this.data.step + 6
    this.setData({ step, shown: this.data.list.slice(0, step) })
  },

  onShareAppMessage() {
    return { title: '志记助手 · 更新日志', path: '/pages/log/log' }
  }
})
