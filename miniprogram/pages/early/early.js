const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

function pad(n) { return n < 10 ? '0' + n : '' + n }
function today() {
  const d = new Date()
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
}

Page({
  data: {
    date: today(),
    maxDate: today(),
    loading: true,
    role: '',
    isAdmin: false,
    isTutor: false,
    isManager: false,
    myClassName: '',

    stats: { classes: 0, reported: 0, should: 0, actual: 0, rate: '—', rateNum: 0 },
    classes: [],
    shown: [],
    tutors: [],
    tutorsShown: [],
    keyword: '',
    showList: false,
    showTutors: false,
    matchCount: 0,

    showDl: false,
    dlForm: '08:00',
    dlSaving: false,

    // 设学委
    showTutor: false,
    tutorSaving: false,
    tutorForm: { class_id: '', class_name: '', name: '', username: '', password: '' },

    // 重置密码
    showPwd: false,
    pwdSaving: false,
    pwdForm: { user_id: '', class_name: '', tutor_name: '', password: '123456' }
  },

  onLoad() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({
      role: info.role || '',
      isAdmin: info.role === 'admin',
      isTutor: info.role === 'class_admin',
      isManager: info.role === 'admin' || info.role === 'class_admin',
      myClassName: info.class_name || ''
    })
    this.load()
  },

  onShow() {
    if (!wx.getStorageSync('token')) return
    if (!this._first) this._first = true
    else this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  onDatePick(e) {
    this.setData({ date: e.detail.value })
    this.load()
  },

  load() {
    this.setData({ loading: true })
    return Promise.all([
      request({ url: '/api/early/summary?date=' + encodeURIComponent(this.data.date) }),
      request({ url: '/api/early/classes' }).catch(() => []),
      request({ url: '/api/early/settings' }).catch(() => ({}))
    ]).then(([res, clist, setting]) => {
        const raw = (res && res.classes) || []
        const cmap = {}
        ;(Array.isArray(clist) ? clist : []).forEach(c => { cmap[c.id] = c })
        let should = 0
        let actual = 0
        let reported = 0

        const classes = raw.map(c => {
          const s = Number(c.should) || 0
          const a = c.actual === null || c.actual === undefined ? null : Number(c.actual)
          should += s
          if (a !== null) actual += a
          if (c.reported) reported += 1
          const rate = c.rate === null || c.rate === undefined ? null : Math.round(Number(c.rate) * 10) / 10
          const ab = c.abnormal || []
          const st = c.reported ? (c.is_makeup ? 'makeup' : (c.is_late ? 'late' : 'done')) : 'none'
          const ti = cmap[c.class_id] || {}
          return Object.assign({}, c, {
            tutor_name: ti.tutor_name || '',
            tutor_username: ti.tutor_username || '',
            tutor_role: ti.tutor_role || '',
            tutor_id: ti.tutor_id || '',
            rate,
            rateText: rate === null ? '—' : rate + '%',
            barW: rate === null ? 0 : Math.max(0, Math.min(100, Math.round(rate))),
            lvl: rate === null ? 'none' : (rate >= 95 ? 'good' : (rate >= 85 ? 'mid' : 'bad')),
            status: st,
            statusText: st === 'done' ? '已上报' : (st === 'late' ? '迟报' : (st === 'makeup' ? '补报' : '未上报')),
            actualText: a === null ? '—' : a,
            abCount: ab.length,
            abText: ab.map(x => x.name + '（' + x.type + '）').join('、'),
            subText: c.reported
              ? ('上报人 ' + (c.submitter_name || '—') + (c.is_makeup ? ' · 补报' : (c.is_late ? ' · 迟报' : '')))
              : '今日未上报'
          })
        })

        const tutors = (Array.isArray(clist) ? clist : []).map(c => ({
          class_id: c.id,
          class_name: c.class_name,
          tutor_id: c.tutor_id || '',
          tutor_name: c.tutor_name || '',
          tutor_username: c.tutor_username || '',
          tutor_role: c.tutor_role || '',
          badge: c.tutor_role === 'admin' ? '管理员兼任' : (c.tutor_name ? '学委' : '未设置')
        }))

        const rateNum = should ? Math.round(actual * 1000 / should) / 10 : 0
        this.setData({
          loading: false,
          classes,
          tutors,
          keyword: '',
          shown: [],
          tutorsShown: [],
          stats: {
            classes: raw.length,
            reported,
            should,
            actual,
            rateNum,
            rate: should ? rateNum + '%' : '—'
          },
          deadline: (setting && setting.deadline) || ''
        })
        this.filter()
      })
      .catch(err => {
        this.setData({ loading: false })
        wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
      })
  },

  toggleList() {
    this.setData({ showList: !this.data.showList })
    this.filter()
  },

  toggleTutors() {
    this.setData({ showTutors: !this.data.showTutors })
    this.filter()
  },

  // 异常优先 → 未上报 → 出勤率低的
  sortPriority(arr) {
    const rank = c => (c.abCount > 0 ? 0 : (c.reported ? 2 : 1))
    return arr.slice().sort((a, b) => {
      const ra = rank(a)
      const rb = rank(b)
      if (ra !== rb) return ra - rb
      if (ra === 0) return b.abCount - a.abCount
      const va = a.rate === null || a.rate === undefined ? 999 : a.rate
      const vb = b.rate === null || b.rate === undefined ? 999 : b.rate
      return va - vb
    })
  },

  onSearch(e) {
    this.setData({ keyword: e.detail.value })
    this.filter()
  },

  clearSearch() {
    this.setData({ keyword: '' })
    this.filter()
  },

  filter() {
    const kw = (this.data.keyword || '').trim().toLowerCase()
    const classes = this.data.classes || []
    const tutors = this.data.tutors || []
    const hit = (c) => {
      const bag = [c.class_name, c.grade, c.major, c.tutor_name, c.tutor_username]
        .filter(Boolean).join(' ').toLowerCase()
      return bag.indexOf(kw) >= 0
    }

    let list
    let tutorList
    if (kw) {
      list = classes.filter(hit)
      tutorList = tutors.filter(hit)
    } else {
      list = this.sortPriority(classes)
      tutorList = tutors.slice().sort((a, b) => {
        const ea = a.tutor_name ? 1 : 0
        const eb = b.tutor_name ? 1 : 0
        return ea - eb
      })
    }

    // 首页只露 6 个班，学委列表默认收起，避免一屏拉不完
    const shown = kw ? list.slice(0, 50) : (this.data.showList ? list : list.slice(0, 6))
    const tutorsShown = (kw || this.data.showTutors) ? tutorList : []

    this.setData({ shown, tutorsShown, matchCount: list.length })
  },

  // ---------- 去上报 ----------
  goReport(e) {
    const id = (e && e.currentTarget && e.currentTarget.dataset.id) || ''
    let url = '/pages/early-report/early-report?date=' + this.data.date
    if (id) url += '&class_id=' + id
    wx.navigateTo({ url })
  },

  // ---------- 上报截止时间（管理员） ----------
  normHm(v) {
    const p = String(v || '').split(':')
    if (p.length < 2) return ''
    let h = String(Number(p[0]) || 0)
    let m = String(p[1] || '00')
    if (h.length < 2) h = '0' + h
    if (m.length < 2) m = '0' + m
    return h + ':' + m
  },

  openDl() {
    if (!this.data.isAdmin) return
    this.setData({
      showDl: true,
      dlForm: this.normHm(this.data.deadline) || '08:00',
      dlSaving: false
    })
  },

  closeDl() {
    if (this.data.dlSaving) return
    this.setData({ showDl: false })
  },

  onDlChange(e) {
    this.setData({ dlForm: e.detail.value })
  },

  saveDl() {
    if (this.data.dlSaving) return
    const v = this.normHm(this.data.dlForm)
    if (!/^\d{2}:\d{2}$/.test(v)) {
      wx.showToast({ title: '时间格式不对', icon: 'none' })
      return
    }
    this.setData({ dlSaving: true })
    request({
      url: '/api/early/settings',
      method: 'PUT',
      data: { deadline: v }
    }).then(res => {
      const dl = (res && res.deadline) || v
      this.setData({ dlSaving: false, showDl: false, deadline: dl })
      wx.showToast({ title: '已设为 ' + dl, icon: 'none' })
      this.load()
    }).catch(err => {
      this.setData({ dlSaving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  goManage() {
    wx.navigateTo({ url: '/pages/early-manage/early-manage' })
  },

  goHistory() {
    wx.navigateTo({ url: '/pages/early-history/early-history' })
  },

  goBoard() {
    wx.navigateTo({ url: '/pages/early-board/early-board?date=' + this.data.date })
  },

  // ---------- 设学委 ----------
  openTutor(e) {
    const cls = this.data.classes[e.currentTarget.dataset.index] || {}
    this.setData({
      showTutor: true,
      tutorSaving: false,
      tutorForm: {
        class_id: cls.class_id || cls.id || '',
        class_name: cls.class_name || '',
        name: '',
        username: '',
        password: ''
      }
    })
  },

  closeTutor() {
    if (this.data.tutorSaving) return
    this.setData({ showTutor: false })
  },

  onTutorInput(e) {
    const f = e.currentTarget.dataset.field
    this.setData({ ['tutorForm.' + f]: e.detail.value })
  },

  submitTutor() {
    if (this.data.tutorSaving) return
    const f = this.data.tutorForm
    const name = (f.name || '').trim()
    if (!name) {
      wx.showToast({ title: '请填写学委姓名', icon: 'none' })
      return
    }
    this.setData({ tutorSaving: true })
    request({
      url: '/api/early/set_tutor',
      method: 'POST',
      data: {
        class_id: f.class_id,
        name: name,
        username: (f.username || '').trim(),
        password: (f.password || '').trim()
      }
    }).then(res => {
      this.setData({ tutorSaving: false, showTutor: false })
      const created = res.mode === 'created'
      let content = '班级：' + f.class_name + '\n姓名：' + name + '\n账号：' + (res.username || '—')
      if (created) content += '\n密码：' + (res.password || '123456')
      content += '\n\n' + (res.note || '')
      if (!created) content += '（密码沿用原账号）'
      wx.showModal({
        title: created ? '学委账号已创建' : '已设为学委',
        content: content,
        showCancel: false,
        confirmText: '知道了'
      })
      this.load()
    }).catch(err => {
      this.setData({ tutorSaving: false })
      wx.showToast({ title: (err && err.message) || '设置失败', icon: 'none' })
    })
  },

  // ---------- 重置学委密码 ----------
  openPwd(e) {
    const t = this.data.tutors[e.currentTarget.dataset.index] || {}
    if (!t.tutor_id) {
      wx.showToast({ title: '该班还没有学委账号', icon: 'none' })
      return
    }
    this.setData({
      showPwd: true,
      pwdSaving: false,
      pwdForm: {
        user_id: t.tutor_id,
        class_name: t.class_name,
        tutor_name: t.tutor_name,
        password: '123456'
      }
    })
  },

  closePwd() {
    if (this.data.pwdSaving) return
    this.setData({ showPwd: false })
  },

  onPwdInput(e) {
    this.setData({ 'pwdForm.password': e.detail.value })
  },

  submitPwd() {
    if (this.data.pwdSaving) return
    const f = this.data.pwdForm
    const pwd = (f.password || '').trim()
    if (pwd.length < 4) {
      wx.showToast({ title: '密码至少 4 位', icon: 'none' })
      return
    }
    this.setData({ pwdSaving: true })
    request({
      url: '/api/users/' + f.user_id,
      method: 'PUT',
      data: { password: pwd }
    }).then(() => {
      this.setData({ pwdSaving: false, showPwd: false })
      wx.showModal({
        title: '密码已重置',
        content: f.class_name + ' 学委「' + f.tutor_name + '」的新密码：' + pwd + '\n\n请转告本人，首次登录后建议修改。',
        showCancel: false,
        confirmText: '知道了'
      })
    }).catch(err => {
      this.setData({ pwdSaving: false })
      wx.showToast({ title: (err && err.message) || '重置失败', icon: 'none' })
    })
  },

  noop() {},

  onShareAppMessage() {
    return sharePage({
      title: '早自习出勤 · 城治学生会',
      path: '/pages/early/early'
    })
  },

  onShareTimeline() {
    return timelinePage({ title: '早自习出勤一览 · 城治学生会' })
  }
})
