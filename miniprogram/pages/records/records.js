const { request } = require('../../utils/request')
const { thumbUrl, statusText, statusClass, formatTime } = require('../../utils/format')

Page({
  data: {
    list: [],
    loading: false
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.loadRecords()
  },

  loadRecords() {
    this.setData({ loading: true })
    request({ url: '/api/my-transactions' }).then(list => {
      const rows = (Array.isArray(list) ? list : []).map(t => ({
        ...t,
        img: thumbUrl(t.material_image),
        statusText: statusText(t),
        statusClass: statusClass(t),
        borrowTime: formatTime(t.borrowed_at),
        returnTime: formatTime(t.returned_at || t.return_time)
      }))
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
  }
})
