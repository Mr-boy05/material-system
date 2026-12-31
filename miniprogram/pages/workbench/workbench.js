const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

// 学校一站式服务大厅（个人主体小程序不能 web-view，只能复制链接到浏览器打开）
const SERVICE_URL = 'https://my-443.vpn.ccibe.edu.cn/'

Page({
  data: {
    userInfo: null,
    roleText: '',
    stats: {},
    statsLoading: true,
    notice: '',
    damaged: [],
    menus: [],
    isAdmin: false,
    isTutor: false,
    hideBiz: false,

    showNotice: false,
    noticeDraft: '',
    savingNotice: false
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const userInfo = wx.getStorageSync('userInfo') || {}
    const isAdmin = userInfo.role === 'admin'
    const isTutor = userInfo.role === 'class_admin'
    const allMenus = [
      { key: 'early', label: '早自习', desc: '点到 · 学委 · 名册', icon: '🌅', path: '/pages/early/early', color: 'c-amber' },
      { key: 'earlyBoard', label: '出勤大屏', desc: '早自习实时看板', icon: '📈', path: '/pages/early-board/early-board', color: 'c-sky' },
      { key: 'attendance', label: '考勤记录', desc: '出勤 / 请假 / 缺席', icon: '🗓️', path: '/pages/attendance/attendance', color: 'c-blue' },
      { key: 'activity', label: '活动中心', desc: '规划与活动记录', icon: '🎯', path: '/pages/activity/activity', color: 'c-orange' },
      { key: 'skills', label: '技能文档', desc: '资料共享与下载', icon: '📚', path: '/pages/skills/skills', color: 'c-green' },
      { key: 'tools', label: '小工具', desc: '常用链接集合', icon: '🧰', path: '/pages/tools/tools', color: 'c-purple' },
      { key: 'dashboard', label: '数据大屏', desc: '全局数据概览', icon: '📊', path: '/pages/dashboard/dashboard', color: 'c-cyan' },
      { key: 'users', label: '人员通讯录', desc: isAdmin ? '成员信息管理' : '仅管理员可见', icon: '👥', path: '/pages/users/users', color: 'c-indigo' }
    ]
    // 学委（class_admin）只保留四个模块：早自习检查 / 数据大屏 / 小工具 / 技能文档
    const TUTOR_KEYS = ['early', 'dashboard', 'tools', 'skills']
    let menus = isTutor ? allMenus.filter(function (m) { return TUTOR_KEYS.indexOf(m.key) >= 0 }) : allMenus.slice()
    if (isAdmin) {
      menus.push({ key: 'ekReview', label: '二课审核', desc: '手机直达 · 免切电脑', icon: '🎓', path: '/pages/ek-review/ek-review', color: 'c-indigo' })
    }
    this.setData({
      userInfo,
      isAdmin,
      isTutor,
      hideBiz: isTutor,
      roleText: isAdmin ? '管理员' : (isTutor ? '学委' : '成员'),
      menus
    })
    if (!isTutor) this.loadStats()
    this.loadNotice()
  },

  onPullDownRefresh() {
    Promise.all([this.loadStats(), this.loadNotice()]).finally(() => {
      wx.stopPullDownRefresh()
    })
  },

  loadStats() {
    return request({ url: '/api/stats/overview' }).then(res => {
      const data = res || {}
      // 先归零，再由 countUp 递增，避免数字直接跳变
      this.setData({
        stats: Object.assign({}, data, {
          material_count: 0,
          available_stock: 0,
          activity_count: 0,
          users: Object.assign({}, data.users || {}, { active: 0 })
        })
      })
      this.countUp([
        ['material_count', Number(data.material_count) || 0],
        ['available_stock', Number(data.available_stock) || 0],
        ['activity_count', Number(data.activity_count) || 0],
        ['users.active', Number((data.users || {}).active) || 0]
      ])
    }).catch(() => {}).finally(() => {
      if (this.data.statsLoading) this.setData({ statsLoading: false })
    })
  },

  /* 统计数字递增 */
  countUp(targets) {
    if (this._timer) clearInterval(this._timer)
    const steps = 18
    let step = 0
    this._timer = setInterval(() => {
      step += 1
      const p = Math.min(1, step / steps)
      const ease = 1 - Math.pow(1 - p, 3)
      const patch = {}
      targets.forEach(function (t) {
        const key = t[0]
        const val = Math.round(t[1] * ease)
        patch[key === 'users.active' ? 'stats.users.active' : 'stats.' + key] = val
      })
      this.setData(patch)
      if (p >= 1) {
        clearInterval(this._timer)
        this._timer = null
      }
    }, 34)
  },

  onUnload() {
    if (this._timer) {
      clearInterval(this._timer)
      this._timer = null
    }
  },

  loadNotice() {
    return request({ url: '/api/announcements' }).then(res => {
      const manual = (res && res.manual) || ''
      const damaged = (res && res.damaged) || []
      this.setData({ notice: manual, damaged })
    }).catch(() => {})
  },

  // ============ 编辑公告（管理员） ============
  openNotice() {
    this.setData({
      showNotice: true,
      noticeDraft: this.data.notice || '',
      savingNotice: false
    })
  },

  closeNotice() {
    if (this.data.savingNotice) return
    this.setData({ showNotice: false })
  },

  onNoticeInput(e) {
    this.setData({ noticeDraft: e.detail.value })
  },

  saveNotice() {
    if (this.data.savingNotice) return
    this.setData({ savingNotice: true })
    request({
      url: '/api/announcements',
      method: 'PUT',
      data: { content: this.data.noticeDraft }
    }).then(() => {
      this.setData({ savingNotice: false, showNotice: false })
      wx.showToast({ title: '公告已更新', icon: 'success' })
      this.loadNotice()
    }).catch(err => {
      this.setData({ savingNotice: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  noop() {},

  onMenu(e) {
    const { path } = e.currentTarget.dataset
    wx.navigateTo({ url: path })
  },

  goMaterials() {
    wx.reLaunch({ url: '/pages/home/home' })
  },

  goRecords() {
    wx.reLaunch({ url: '/pages/home/home?tab=records' })
  },

  openService() {
    wx.setClipboardData({
      data: SERVICE_URL,
      success: () => {
        wx.showModal({
          title: '链接已复制',
          content: '小程序无法直接打开学校网页，请粘贴到手机浏览器（或微信聊天窗口）后打开。',
          showCancel: false,
          confirmText: '知道了'
        })
      },
      fail: () => {
        wx.showModal({
          title: '复制失败',
          content: '请手动访问：' + SERVICE_URL,
          showCancel: false
        })
      }
    })
  },

  onShareAppMessage() {
    return sharePage({
      title: '志记助手 · 城治学生会数字化工具',
      path: '/pages/workbench/workbench'
    })
  },

  onShareTimeline() {
    return timelinePage({ title: '志记助手 · 城治学生会数字化工具' })
  }
})