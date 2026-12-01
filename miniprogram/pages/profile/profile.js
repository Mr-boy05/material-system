const { request } = require('../../utils/request')

Page({
  data: {
    userInfo: null,
    version: '',
    roleText: ''
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const userInfo = wx.getStorageSync('userInfo')
    this.setData({
      userInfo,
      roleText: userInfo && userInfo.role === 'admin' ? '管理员' : '普通成员'
    })
    request({ url: '/api/version' }).then(res => {
      this.setData({ version: res.version || '' })
    }).catch(() => {})
  },

  onLogout() {
    wx.showModal({
      title: '退出登录',
      content: '确定要退出当前账号吗？',
      success: res => {
        if (!res.confirm) return
        request({ url: '/api/logout', method: 'POST' }).catch(() => {}).finally(() => {
          getApp().logout()
          wx.reLaunch({ url: '/pages/login/login' })
        })
      }
    })
  }
})
