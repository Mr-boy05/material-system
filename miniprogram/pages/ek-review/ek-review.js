const { request } = require('../../utils/request')
const { sharePage } = require('../../utils/share')

Page({
  data: {
    loading: true,
    minting: false,
    loggedIn: false,
    statusMsg: '正在检查服务器上的登录状态…',
    checkedAt: '',
    sourceUrl: 'https://ek.ccibe.edu.cn/Activity/Activity/checkList.html',
    mobileUrl: '',
    qrDataUrl: '',
    expireAt: '',
    showTip: false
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
        checkedAt: (res && res.checked_at) || '',
        sourceUrl: (res && res.source_url) || this.data.sourceUrl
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
      if (showToast) wx.showToast({ title: '已生成最新链接', icon: 'success' })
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
          content: '请退出微信，打开手机自带浏览器（Safari / Chrome）粘贴打开。登录成功后自动进入第二课堂后台首页，电脑原画面按比例缩小装进手机屏幕，点左侧菜单就能审核；字小可点顶部「适中/放大」左右滑动看。',
          showCancel: false,
          confirmText: '知道了'
        })
      }
    })
  },

  copySourceUrl() {
    wx.setClipboardData({
      data: this.data.sourceUrl,
      success: () => wx.showToast({ title: '原网址已复制', icon: 'none' })
    })
  },

  refreshLinkTap() {
    this.mintLink(true)
  },

  toggleTip() {
    this.setData({ showTip: !this.data.showTip })
  },

  onShareAppMessage() {
    return sharePage({ title: '二课审核', path: '/pages/ek-review/ek-review' })
  }
})
