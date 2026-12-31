const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

Page({
  data: {
    username: '',
    password: '',
    loading: false,
    version: '',
    fromMine: false,
    target: ''
  },

  onLoad(options) {
    if (options && options.from === 'mine') this.setData({ fromMine: true })
    if (options && options.target && ['workbench', 'home', 'profile'].indexOf(options.target) >= 0) {
      this.setData({ target: options.target })
    }
    this.loadVersion()
    if (wx.getStorageSync('token')) {
      wx.reLaunch({ url: this._destUrl() })
    }
  },

  _destUrl() {
    const map = {
      workbench: '/pages/workbench/workbench',
      home: '/pages/home/home',
      profile: '/pages/profile/profile'
    }
    return map[this.data.target] || (this.data.fromMine ? '/pages/profile/profile' : '/pages/workbench/workbench')
  },

  goPortal() {
    wx.navigateBack({ fail: () => wx.reLaunch({ url: '/pages/portal/portal' }) })
  },

  loadVersion() {
    request({ url: '/api/version', auth: false }).then(res => {
      if (res && res.version) this.setData({ version: res.version })
    }).catch(() => {})
  },

  onInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ [field]: e.detail.value })
  },

  onLogin() {
    const { username, password } = this.data
    if (!username.trim()) {
      wx.showToast({ title: '请输入账号', icon: 'none' })
      return
    }
    if (!password) {
      wx.showToast({ title: '请输入密码', icon: 'none' })
      return
    }
    this.doLogin(false)
  },

  doLogin(force) {
    const { username, password, loading } = this.data
    if (loading) return
    this.setData({ loading: true })
    request({
      url: '/api/login',
      method: 'POST',
      auth: false,
      data: { username: username.trim(), password, device: 'mobile', force: force }
    }).then(res => {
      const userInfo = {
        user_id: res.user_id,
        username: res.username,
        real_name: res.real_name,
        phone: res.phone,
        email: res.email,
        department: res.department,
        role: res.role,
        class_id: res.class_id || '',
        class_name: res.class_name || ''
      }
      getApp().setLogin(res.token, userInfo)
      wx.showToast({ title: '登录成功', icon: 'success' })
      setTimeout(() => {
        wx.reLaunch({ url: this._destUrl() })
      }, 400)
    }).catch(err => {
      const msg = (err && err.message) || '登录失败'
      if (!force && /强制|两台|同时登录|已满/.test(msg)) {
        wx.showModal({
          title: '登录设备已满',
          content: msg + '，是否强制登录并踢掉旧会话？',
          confirmText: '强制登录',
          success: r => {
            if (r.confirm) this.doLogin(true)
          }
        })
      } else {
        wx.showToast({ title: msg, icon: 'none' })
      }
    }).finally(() => {
      this.setData({ loading: false })
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '志记助手 · 城治学生会', path: '/pages/login/login' })
  },

  onShareTimeline() {
    return timelinePage({ title: '志记助手 · 城治学生会' })
  }
})
