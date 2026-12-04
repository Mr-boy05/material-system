const { request } = require('../../utils/request')

Page({
  data: {
    userInfo: null,
    roleText: '',
    stats: {},
    notice: '',
    damaged: [],
    menus: []
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const userInfo = wx.getStorageSync('userInfo') || {}
    const isAdmin = userInfo.role === 'admin'
    const menus = [
      { key: 'attendance', label: '考勤记录', desc: '出勤 / 请假 / 缺席', icon: '🗓️', path: '/pages/attendance/attendance', color: 'c-blue' },
      { key: 'activity', label: '活动中心', desc: '规划与活动记录', icon: '🎯', path: '/pages/activity/activity', color: 'c-orange' },
      { key: 'skills', label: '技能文档', desc: '资料共享与下载', icon: '📚', path: '/pages/skills/skills', color: 'c-green' },
      { key: 'tools', label: '小工具', desc: '常用链接集合', icon: '🧰', path: '/pages/tools/tools', color: 'c-purple' },
      { key: 'dashboard', label: '数据大屏', desc: '全局数据概览', icon: '📊', path: '/pages/dashboard/dashboard', color: 'c-cyan' },
      { key: 'users', label: '人员通讯录', desc: isAdmin ? '成员信息管理' : '仅管理员可见', icon: '👥', path: '/pages/users/users', color: 'c-indigo' }
    ]
    this.setData({
      userInfo,
      roleText: isAdmin ? '管理员' : '成员',
      menus
    })
    this.loadStats()
    this.loadNotice()
  },

  loadStats() {
    request({ url: '/api/stats/overview' }).then(res => {
      this.setData({ stats: res || {} })
    }).catch(() => {})
  },

  loadNotice() {
    request({ url: '/api/announcements' }).then(res => {
      const manual = (res && res.manual) || ''
      const damaged = (res && res.damaged) || []
      this.setData({ notice: manual, damaged })
    }).catch(() => {})
  },

  onMenu(e) {
    const { path } = e.currentTarget.dataset
    wx.navigateTo({ url: path })
  },

  goMaterials() {
    wx.reLaunch({ url: '/pages/home/home' })
  },

  goRecords() {
    wx.reLaunch({ url: '/pages/records/records' })
  }
})