const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

const TYPES = ['正常', '病假', '事假', '公假', '缺勤', '迟到']
const AWAY = { '病假': 1, '事假': 1, '公假': 1, '缺勤': 1 }
const TONE = { '正常': 'ok', '病假': 'lv', '事假': 'lv', '公假': 'lv', '缺勤': 'ab', '迟到': 'lt' }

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
    saving: false,
    isAdmin: false,
    isManager: false,

    classList: [],
    classNames: [],
    classIdx: 0,
    classId: '',
    className: '',
    grade: '',
    should: 0,

    students: [],
    shown: [],
    keyword: '',
    types: TYPES,
    actual: '',
    autoMode: true,
    note: '',
    abCount: 0,
    roseEmpty: false,

    already: false,
    alreadyText: '',

    deadline: '',
    dlTip: '',
    dlState: 'ok',
    flagText: '',
    flagTone: ''
  },

  onLoad(q) {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({
      isAdmin: info.role === 'admin',
      isManager: info.role === 'admin' || info.role === 'class_admin',
      date: (q && q.date) || today(),
      classId: (q && q.class_id) || ''
    })
    if (!this.data.isManager) {
      wx.showModal({
        title: '无上报权限',
        content: '只有管理员和学委账号可以上报早自习数据。',
        showCancel: false,
        success: () => wx.navigateBack()
      })
      return
    }
    this.load()
  },

  load() {
    this.setData({ loading: true })
    return request({ url: '/api/early/classes' }).then(list => {
      const arr = Array.isArray(list) ? list : ((list && list.classes) || [])
      if (!arr.length) {
        this.setData({ loading: false })
        wx.showToast({ title: '还没有班级', icon: 'none' })
        return
      }
      let idx = arr.findIndex(c => c.id === this.data.classId)
      if (idx < 0) idx = 0
      const names = arr.map(c => c.class_name)
      this.setData({ classList: arr, classNames: names, classIdx: idx })
      return this.loadClass(arr[idx])
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  loadClass(cls) {
    if (!cls) return Promise.resolve()
    this.setData({
      classId: cls.id,
      className: cls.class_name,
      grade: (cls.grade || '') + (cls.major ? ' · ' + cls.major : ''),
      should: Number(cls.headcount) || 0
    })
    const cid = cls.id

    return Promise.all([
      request({ url: '/api/early/classes/' + cid + '/students' }),
      request({ url: '/api/early/report?class_id=' + cid + '&date=' + this.data.date })
    ]).then(([roster, rep]) => {
      const abnormal = (rep && rep.report && rep.report.abnormal) || []
      const map = {}
      abnormal.forEach(a => { map[a.name] = a.type })

      const students = (roster || []).map((s, i) => {
        const t = map[s.name] || '正常'
        return { id: s.id, name: s.name, no: s.student_no || '', idx: i, type: t, typeIdx: Math.max(0, TYPES.indexOf(t)), tone: TONE[t] || 'ok' }
      })

      const should = rep && rep.class ? (Number(rep.class.headcount) || 0) : this.data.should
      const reported = !!(rep && rep.report)
      const dl = (rep && rep.deadline) || this.data.deadline || ''
      const repInfo = (rep && rep.report) || {}
      const flag = reported ? (repInfo.is_makeup ? '补报' : (repInfo.is_late ? '迟报' : '')) : ''

      let actual = ''
      let autoMode = true
      if (reported) {
        actual = String(rep.report.actual_count)
        autoMode = false
      } else if (students.length) {
        const away = students.filter(s => AWAY[s.type]).length
        actual = String(Math.max(0, should - away))
      }

      this.setData({
        loading: false,
        should,
        students,
        keyword: '',
        actual,
        autoMode,
        abCount: students.filter(s => s.type !== '正常').length,
        note: reported ? (rep.report.note || '') : '',
        already: reported,
        deadline: dl,
        flagText: flag,
        flagTone: flag === '补报' ? 'makeup' : (flag === '迟报' ? 'late' : ''),
        alreadyText: reported
          ? ('已于 ' + (rep.report.updated_at || '') + ' 上报，提交人 ' + (rep.report.submitter_name || '—') + '，修改后覆盖原记录')
          : '',
        roseEmpty: !students.length
      })
      this.refreshDl()
      this.filter()
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  // 截止时间归一化：8:00 -> 08:00
  normHm(v) {
    const p = String(v || '').split(':')
    if (p.length < 2) return ''
    let h = String(Number(p[0]) || 0)
    let m = String(p[1] || '00')
    if (h.length < 2) h = '0' + h
    if (m.length < 2) m = '0' + m
    return h + ':' + m
  },

  // 依据「当前时刻 / 所选日期 / 截止时间」算提示
  refreshDl() {
    const dl = this.normHm(this.data.deadline)
    if (!dl) {
      this.setData({ dlTip: '', dlState: 'ok' })
      return
    }
    const d = new Date()
    const now = pad(d.getHours()) + ':' + pad(d.getMinutes())
    const isToday = this.data.date === today()
    let state = 'ok'
    let tip = ''
    if (!isToday) {
      state = 'makeup'
      tip = '补报 ' + this.data.date + ' 的数据，提交后记为「补报」'
    } else if (now >= dl) {
      state = 'late'
      tip = '已过今日截止 ' + dl + '，现在提交记为「迟报」'
    } else {
      tip = '今日 ' + dl + ' 前提交计为正常'
    }
    this.setData({ dlTip: tip, dlState: state })
  },

  onClassPick(e) {
    const idx = Number(e.detail.value)
    this.setData({ classIdx: idx })
    this.loadClass(this.data.classList[idx])
  },

  onDatePick(e) {
    this.setData({ date: e.detail.value })
    this.loadClass(this.data.classList[this.data.classIdx])
  },

  onSearch(e) {
    this.setData({ keyword: e.detail.value })
    this.filter()
  },

  filter() {
    const kw = (this.data.keyword || '').trim()
    const shown = kw
      ? this.data.students.filter(s => s.name.indexOf(kw) >= 0 || (s.no && s.no.indexOf(kw) >= 0))
      : this.data.students.slice()
    this.setData({ shown })
  },

  onTypeChange(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const ti = Number(e.detail.value)
    const students = this.data.students.slice()
    const t = TYPES[ti] || '正常'
    const pos = students.findIndex(s => s.idx === idx)
    if (pos < 0) return
    students[pos] = Object.assign({}, students[pos], { type: t, typeIdx: ti, tone: TONE[t] || 'ok' })

    const away = students.filter(s => AWAY[s.type]).length
    const patch = {
      students,
      abCount: students.filter(s => s.type !== '正常').length
    }
    if (this.data.autoMode) patch.actual = String(Math.max(0, this.data.should - away))
    this.setData(patch)
    this.filter()
  },

  allNormal() {
    const students = this.data.students.map(s => Object.assign({}, s, { type: '正常', typeIdx: 0, tone: 'ok' }))
    this.setData({
      students,
      abCount: 0,
      actual: String(this.data.should)
    })
    this.filter()
    wx.showToast({ title: '已全部设为正常', icon: 'none' })
  },

  onActual(e) {
    this.setData({ actual: e.detail.value, autoMode: false })
  },

  onNote(e) {
    this.setData({ note: e.detail.value })
  },

  submit() {
    if (this.data.saving) return
    const should = Number(this.data.should) || 0
    const actualNum = Number(this.data.actual)
    if (this.data.actual === '' || isNaN(actualNum)) {
      wx.showToast({ title: '请填写实到人数', icon: 'none' })
      return
    }
    if (actualNum < 0) {
      wx.showToast({ title: '实到人数不能为负', icon: 'none' })
      return
    }
    if (should && actualNum > should) {
      wx.showToast({ title: '实到不能大于应到 ' + should + ' 人', icon: 'none' })
      return
    }

    const abnormal = this.data.students
      .filter(s => s.type !== '正常')
      .map(s => ({ name: s.name, type: s.type }))

    this.setData({ saving: true })
    request({
      url: '/api/early/report',
      method: 'POST',
      data: {
        class_id: this.data.classId,
        report_date: this.data.date,
        actual_count: actualNum,
        abnormal,
        note: this.data.note || ''
      }
    }).then(res => {
      this.setData({ saving: false })
      const late = res && res.is_late
      const mk = res && res.is_makeup
      const flag = mk ? '补报' : (late ? '迟报' : '')
      const dlTxt = (res && res.deadline) ? this.normHm(res.deadline) : this.normHm(this.data.deadline)
      wx.showModal({
        title: '上报成功',
        content: this.data.className + ' ' + this.data.date +
          '\n应到 ' + should + ' 人 · 实到 ' + actualNum + ' 人 · 异常 ' + abnormal.length + ' 人' +
          (flag ? '\n\n本次记为「' + flag + '」' + (late && dlTxt ? '（已过 ' + dlTxt + ' 截止）' : '') : ''),
        showCancel: false,
        confirmText: '好的',
        success: () => {
          this.setData({ already: true })
          wx.navigateBack()
        }
      })
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '上报失败', icon: 'none' })
    })
  },

  onShareAppMessage() {
    return sharePage({
      title: '早自习点到 · ' + (this.data.className || '城治学生会'),
      path: '/pages/early/early'
    })
  },

  onShareTimeline() {
    return timelinePage({ title: '早自习点到 · 城治学生会' })
  }
})
