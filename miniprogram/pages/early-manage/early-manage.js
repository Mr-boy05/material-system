const { request } = require('../../utils/request')

const STATUS = [
  { v: 'normal', t: '已上报 · 正常' },
  { v: 'late', t: '已上报 · 迟报' },
  { v: 'makeup', t: '已上报 · 补报' },
  { v: 'auto', t: '按截止时间自动判定' },
  { v: 'none', t: '未上报（清除该日记录）' }
]
const STU_OPTS = ['正常', '病假', '事假', '公假', '缺勤', '迟到']

function today() {
  const d = new Date()
  const m = ('0' + (d.getMonth() + 1)).slice(-2)
  const day = ('0' + d.getDate()).slice(-2)
  return d.getFullYear() + '-' + m + '-' + day
}

function badgeOf(c) {
  if (!c.reported) return { badge: '未上报', badgeCls: 'b-none' }
  if (c.is_makeup) return { badge: '补报', badgeCls: 'b-mk' }
  if (c.is_late) return { badge: '迟报', badgeCls: 'b-late' }
  return { badge: '已上报', badgeCls: 'b-ok' }
}

Page({
  data: {
    loading: true,
    date: '',
    maxDate: '',
    keyword: '',
    groups: [],
    total: 0,
    reported: 0,

    show: false,
    cid: '',
    cname: '',
    should: 0,
    actual: 0,
    note: '',
    stIdx: 0,
    stLabels: STATUS.map(s => s.t),
    students: [],
    badCount: 0,
    saving: false,

    editOpen: false,
    infoSaving: false,
    form: { class_name: '', grade: '', major: '', counselor: '', headcount: 0 },

    stuOpts: STU_OPTS
  },

  onLoad() {
    const t = today()
    this.setData({ date: t, maxDate: t })
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const u = wx.getStorageSync('userInfo') || {}
    if (u.role !== 'admin') {
      wx.showModal({
        title: '没有权限',
        content: '班级管理仅管理员可用，学委请在「今日上报」提交本班数据。',
        showCancel: false,
        success: () => wx.navigateBack()
      })
      return
    }
    this.load()
  },

  load() {
    this.setData({ loading: true })
    request({ url: '/api/early/summary?date=' + this.data.date }).then(res => {
      const list = (res.classes || []).map(c => {
        const b = badgeOf(c)
        return Object.assign({}, c, b)
      })
      const map = {}
      list.forEach(c => {
        const g = c.grade || '未填年级'
        if (!map[g]) map[g] = []
        map[g].push(c)
      })
      const groups = Object.keys(map)
        .sort((a, b) => (a < b ? 1 : -1))
        .map(g => ({ grade: g, list: map[g] }))
      this.setData({
        groups,
        total: list.length,
        reported: list.filter(c => c.reported).length,
        loading: false
      })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  onSearch(e) {
    const kw = (e.detail.value || '').trim()
    this.setData({ keyword: kw })
  },

  clearSearch() {
    this.setData({ keyword: '' })
  },

  onDate(e) {
    const d = e.detail.value
    this.setData({ date: d })
    if (this.data.show) {
      this.openSheet(this.data.cid, d)
    } else {
      this.load()
    }
  },

  open(e) {
    this.openSheet(e.currentTarget.dataset.cid, this.data.date)
  },

  openSheet(cid, date) {
    wx.showLoading({ title: '加载中' })
    Promise.all([
      request({ url: '/api/early/report?class_id=' + encodeURIComponent(cid) + '&date=' + encodeURIComponent(date) }),
      request({ url: '/api/early/classes/' + encodeURIComponent(cid) + '/students' })
    ]).then(([r1, r2]) => {
      wx.hideLoading()
      const cls = r1['class'] || {}
      const rep = r1.report || null
      const students = (r2 || []).map(s => {
        let state = '正常'
        if (rep && rep.abnormal) {
          const hit = rep.abnormal.find(a => a.name === s.name)
          if (hit) state = hit.type
        }
        return {
          id: s.id,
          name: s.name,
          no: s.student_no || '',
          state,
          idx: Math.max(0, STU_OPTS.indexOf(state))
        }
      })
      let stIdx = 4
      if (rep) {
        if (rep.is_makeup) stIdx = 2
        else if (rep.is_late) stIdx = 1
        else stIdx = 0
      }
      const should = Number(cls.headcount) || students.length || 0
      const actual = rep ? Number(rep.actual_count) : should
      const bad = students.filter(s => s.state !== '正常').length
      this.setData({
        show: true,
        cid,
        cname: cls.class_name || '班级',
        date,
        should,
        actual,
        note: rep ? (rep.note || '') : '',
        stIdx,
        students,
        badCount: bad,
        saving: false,
        editOpen: false,
        infoSaving: false,
        form: {
          class_name: cls.class_name || '',
          grade: cls.grade || '',
          major: cls.major || '',
          counselor: cls.counselor || '',
          headcount: should
        }
      })
    }).catch(err => {
      wx.hideLoading()
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  close() {
    if (this.data.saving) return
    this.setData({ show: false })
  },

  noop() {},

  onActual(e) {
    this.setData({ actual: e.detail.value })
  },

  onNote(e) {
    this.setData({ note: e.detail.value })
  },

  onStatus(e) {
    this.setData({ stIdx: Number(e.detail.value) })
  },

  onStu(e) {
    const i = Number(e.currentTarget.dataset.i)
    const idx = Number(e.detail.value)
    const st = this.data.students[i]
    st.state = STU_OPTS[idx]
    st.idx = idx
    this.setData({ students: this.data.students })
    this.recalc()
  },

  recalc() {
    const bad = this.data.students.filter(s => s.state !== '正常').length
    const should = Number(this.data.should) || 0
    this.setData({ badCount: bad, actual: String(Math.max(0, should - bad)) })
  },

  allNormal() {
    const st = this.data.students.map(s => Object.assign({}, s, { state: '正常', idx: 0 }))
    this.setData({
      students: st,
      badCount: 0,
      actual: String(Number(this.data.should) || 0)
    })
  },

  toggleEdit() {
    this.setData({ editOpen: !this.data.editOpen })
  },

  onForm(e) {
    const f = e.currentTarget.dataset.f
    this.setData({ ['form.' + f]: e.detail.value })
  },

  saveInfo() {
    if (this.data.infoSaving) return
    const f = this.data.form
    if (!String(f.class_name || '').trim()) {
      wx.showToast({ title: '班级名称不能为空', icon: 'none' })
      return
    }
    this.setData({ infoSaving: true })
    request({
      url: '/api/early/classes/' + encodeURIComponent(this.data.cid),
      method: 'PUT',
      data: {
        class_name: String(f.class_name).trim(),
        grade: String(f.grade || '').trim(),
        major: String(f.major || '').trim(),
        counselor: String(f.counselor || '').trim(),
        headcount: Number(f.headcount) || 0
      }
    }).then(() => {
      this.setData({
        infoSaving: false,
        cname: String(f.class_name).trim(),
        should: Number(f.headcount) || this.data.should
      })
      wx.showToast({ title: '班级信息已保存', icon: 'none' })
      this.load()
    }).catch(err => {
      this.setData({ infoSaving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  save() {
    if (this.data.saving) return
    const status = STATUS[this.data.stIdx].v
    const abnormal = this.data.students
      .filter(s => s.state !== '正常')
      .map(s => ({ name: s.name, type: s.state }))
    const actual = Number(this.data.actual) || 0
    if (status !== 'none' && Number(this.data.should) && actual > Number(this.data.should)) {
      wx.showToast({ title: '实到不能大于应到', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    request({
      url: '/api/early/report/admin',
      method: 'PUT',
      data: {
        class_id: this.data.cid,
        report_date: this.data.date,
        status,
        actual_count: actual,
        abnormal,
        note: String(this.data.note || '').trim()
      }
    }).then(() => {
      this.setData({ saving: false, show: false })
      wx.showToast({ title: status === 'none' ? '已撤销' : '已保存' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  revoke() {
    wx.showModal({
      title: '撤销上报',
      content: '将删除该班 ' + this.data.date + ' 的上报记录，确定？',
      success: r => {
        if (!r.confirm) return
        this.setData({ stIdx: 4, saving: true })
        request({
          url: '/api/early/report/admin',
          method: 'PUT',
          data: {
            class_id: this.data.cid,
            report_date: this.data.date,
            status: 'none',
            actual_count: 0,
            abnormal: [],
            note: ''
          }
        }).then(() => {
          this.setData({ saving: false, show: false })
          wx.showToast({ title: '已撤销' })
          this.load()
        }).catch(err => {
          this.setData({ saving: false })
          wx.showToast({ title: (err && err.message) || '撤销失败', icon: 'none' })
        })
      }
    })
  },

  onShareAppMessage() {
    return { title: '早自习班级管理', path: '/pages/early-manage/early-manage' }
  }
})
