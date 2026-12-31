const { BASE_URL } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

Page({
  data: {
    qrMini: BASE_URL + '/static/portal_assets/qr_mini.jpg'
  },

  onLoad() {
    const { request } = require('../../utils/request')
    request({ url: '/api/public/portal-mini', auth: false }).then(res => {
      const u = res.qr_mini || '/static/portal_assets/qr_mini.jpg'
      this.setData({ qrMini: String(u).indexOf('http') === 0 ? u : BASE_URL + u })
    }).catch(() => {})
  },

  previewQr() {
    wx.previewImage({ current: this.data.qrMini, urls: [this.data.qrMini] })
  },

  goLogin() {
    if (wx.getStorageSync('token')) wx.reLaunch({ url: '/pages/workbench/workbench' })
    else wx.reLaunch({ url: '/pages/login/login' })
  },

  goPortal() {
    wx.navigateBack({ fail: () => wx.reLaunch({ url: '/pages/portal/portal' }) })
  },

  onShareAppMessage() {
    return sharePage({ title: '志记助手 · 把团学服务装进口袋', path: '/pages/portal/portal' })
  },

  onShareTimeline() {
    return timelinePage({ title: '志记助手 · 微信小程序' })
  }
})
