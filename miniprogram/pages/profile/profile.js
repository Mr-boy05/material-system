const { sharePage, timelinePage } = require('../../utils/share')
const { request, BASE_URL } = require('../../utils/request')
const dl = require('../../utils/download')

Page({
  data: {
    userInfo: null,
    version: '',
    roleText: '',
    isAdmin: false,
    exporting: false,

    showPwd: false,
    saving: false,
    pwd: { old_password: '', new_password: '', confirm: '' }
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const userInfo = wx.getStorageSync('userInfo')
    this.setData({
      userInfo,
      isAdmin: !!(userInfo && userInfo.role === 'admin'),
      roleText: userInfo && userInfo.role === 'admin' ? '管理员' : '普通成员'
    })
    request({ url: '/api/version' }).then(res => {
      this.setData({ version: res.version || '' })
    }).catch(() => {})
  },

  openLog() {
    wx.navigateTo({ url: '/pages/log/log' })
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
  },

  // ============ 数据导出 ============
  exportDoc(e) {
    if (this.data.exporting) return
    const kind = e.currentTarget.dataset.kind
    const conf = {
      materials: { path: '/api/materials/export', name: '物资清单.xlsx', type: 'xlsx' },
      users: { path: '/api/users/export', name: '人员名册.xlsx', type: 'xlsx' }
    }[kind]
    if (!conf) return

    const token = wx.getStorageSync('token')
    if (!token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }

    this.setData({ exporting: true })
    const filePath = wx.env.USER_DATA_PATH + '/' + conf.name
    dl.show(this, { title: '正在生成表格', name: conf.name })

    dl.download(this, {
      url: BASE_URL + conf.path,
      header: { Authorization: 'Bearer ' + token },
      filePath,
      timeout: 120000
    }).then(res => {
      dl.hide(this)
      this.setData({ exporting: false })
      const p = res.filePath || filePath
      dl.open(p, conf.name, () => dl.share(p, conf.name))
    }).catch(err => {
      dl.hide(this)
      this.setData({ exporting: false })
      if (err && err.statusCode) {
        wx.showModal({
          title: '导出失败',
          content: '服务端返回 ' + err.statusCode + '，请确认当前账号为管理员。',
          showCancel: false
        })
        return
      }
      wx.showModal({
        title: '导出失败',
        content: (err && err.errMsg) || '网络异常，请稍后重试。',
        showCancel: false
      })
    })
  },

  tipBackup() {
    wx.showModal({
      title: '数据库备份',
      content: '备份文件是 .db 数据库，手机端无法直接打开。请用电脑访问 firsturl.top，在「系统设置 → 数据备份」中下载。',
      showCancel: false
    })
  },

  // ============ 修改密码 ============
  openPwd() {
    this.setData({
      showPwd: true,
      saving: false,
      pwd: { old_password: '', new_password: '', confirm: '' }
    })
  },

  closePwd() {
    if (this.data.saving) return
    this.setData({ showPwd: false })
  },

  noop() {},

  onPwdInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ ['pwd.' + field]: e.detail.value })
  },

  submitPwd() {
    if (this.data.saving) return
    const { pwd, userInfo } = this.data
    if (!pwd.old_password) {
      wx.showToast({ title: '请输入原密码', icon: 'none' })
      return
    }
    if (!pwd.new_password || pwd.new_password.length < 4) {
      wx.showToast({ title: '新密码至少 4 位', icon: 'none' })
      return
    }
    if (pwd.new_password !== pwd.confirm) {
      wx.showToast({ title: '两次输入的新密码不一致', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    request({
      url: '/api/change-password',
      method: 'POST',
      auth: false,
      data: {
        username: (userInfo && userInfo.username) || '',
        old_password: pwd.old_password,
        new_password: pwd.new_password
      }
    }).then(() => {
      this.setData({ saving: false, showPwd: false })
      wx.showModal({
        title: '密码已修改',
        content: '请使用新密码重新登录。',
        showCancel: false,
        success: () => {
          getApp().logout()
          wx.reLaunch({ url: '/pages/login/login' })
        }
      })
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '修改失败', icon: 'none' })
    })
  },

  goPortal() {
    wx.navigateBack({ fail: () => wx.reLaunch({ url: '/pages/portal/portal' }) })
  },

  onShareAppMessage() {
    return sharePage({ title: '我的 · 志记助手', path: '/pages/profile/profile' })
  },

  onShareTimeline() {
    return timelinePage({ title: '我的 · 志记助手' })
  }
})