const { request } = require('../../utils/request')
const { sharePage } = require('../../utils/share')

Page({
  data: {
    loading: true,
    minting: false,
    loggedIn: false,
    statusMsg: '',
    checkedAt: '',
    mobileUrl: '',
    qrDataUrl: '',
    expireAt: ''
  },

  onLoad() {
    this.refreshAll()
  },

  onShow() {
    if (!this.data.loading) this.checkStatus(true)
  },

  onPullDownRefresh() {
    this.refreshAll().finally(() => wx.stopPullDownRefresh())
  },

  checkStatus(silent) {
    return request({ url: '/api/ek/status' }).then(res => {
      this.setData({
        loggedIn: !!(res && res.logged_in),
        statusMsg: (res && res.msg) || '',
        checkedAt: (res && res.checked_at) || ''
      })
    }).catch(err => {
      if (!silent) wx.showToast({ title: (err && err.message) || '状态获取失败', icon: 'none' })
    })
  },

  refreshAll() {
    this.setData({ loading: true })
    return Promise.all([this.checkStatus(false), this.mintLink(false)]).finally(() => {
      this.setData({ loading: false })
    })
  },

  mintLink(showToast) {
    this.setData({ minting: true })
    return request({ url: '/api/ek/mobile-ticket', method: 'POST' }).then(res => {
      this.setData({
        mobileUrl: res.mobile_url || '',
        qrDataUrl: res.qr_data_url || '',
        expireAt: res.expire_at || '',
        minting: false
      })
      if (showToast) wx.showToast({ title: '二维码已刷新', icon: 'success' })
    }).catch(err => {
      this.setData({ minting: false })
      if (showToast) wx.showToast({ title: (err && err.message) || '生成失败', icon: 'none' })
    })
  },

  copyMobileUrl() {
    const url = this.data.mobileUrl
    if (!url) {
      wx.showToast({ title: '链接生成中，请稍等', icon: 'none' })
      return
    }
    wx.setClipboardData({
      data: url,
      success: () => {
        wx.showModal({
          title: '链接已复制',
          content: '打开手机自带浏览器粘贴打开即可。',
          showCancel: false,
          confirmText: '知道了'
        })
      }
    })
  },

  refreshLinkTap() {
    this.mintLink(true)
  },

  onShareAppMessage() {
    return sharePage({ title: '二课审核', path: '/pages/ek-review/ek-review' })
  }
})
