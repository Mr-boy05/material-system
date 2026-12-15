const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')
const { thumbUrl, statusText, statusClass, formatTime } = require('../../utils/format')

Page({
  data: {
    list: [],
    loading: false,
    tab: 'mine',
    isAdmin: false
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const u = wx.getStorageSync('userInfo') || {}
    this.setData({ isAdmin: u.role === 'admin' })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  onTab(e) {
    const tab = e.currentTarget.dataset.tab
    if (tab === this.data.tab) return
    this.setData({ tab, list: [] })
    this.load()
  },

  load() {
    if (this.data.tab === 'all' && this.data.isAdmin) return this.loadAll()
    return this.loadRecords()
  },

  loadAll() {
    this.setData({ loading: true })
    return request({ url: '/api/transactions' }).then(list => {
      const rows = (Array.isArray(list) ? list : []).map(t => this.decorate(t))
      this.all = rows
      this.setData({ list: rows })
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    }).finally(() => {
      this.setData({ loading: false })
    })
  },

  decorate(t) {
    return {
      ...t,
      img: thumbUrl(t.material_image),
      statusText: statusText(t),
      statusClass: statusClass(t),
      borrowTime: formatTime(t.borrowed_at),
      returnTime: formatTime(t.returned_at || t.return_time)
    }
  },

  loadRecords() {
    this.setData({ loading: true })
    return request({ url: '/api/my-transactions' }).then(list => {
      const rows = (Array.isArray(list) ? list : []).map(t => this.decorate(t))
      this.all = rows
      this.setData({ list: rows })
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    }).finally(() => {
      this.setData({ loading: false })
    })
  },

  onPreviewImage(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.previewImage({ urls: [url] })
  },

  onDelete(e) {
    const id = e.currentTarget.dataset.id
    const name = e.currentTarget.dataset.name
    wx.showModal({
      title: '删除记录',
      content: '将删除「' + name + '」的这条领用记录，库存不会自动回滚。确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/transactions/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '物资领用记录 · 志记助手', path: '/pages/records/records' })
  },

  onShareTimeline() {
    return timelinePage({ title: '物资领用记录 · 志记助手' })
  }
})
