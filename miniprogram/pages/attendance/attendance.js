const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

const TYPE_MAP = { meeting: '例会考勤', activity: '活动考勤' }
const TYPE_LIST = [
  { value: 'meeting', label: '例会考勤' },
  { value: 'activity', label: '活动考勤' }
]

function today() {
  const d = new Date()
  return d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2)
}

Page({
  data: {
    loading: true,
    records: [],
    deptChart: [],
    summary: { present: 0, absent: 0, leave: 0 },
    expanded: '',
    keyword: '',
    isAdmin: false,

    showForm: false,
    saving: false,
    editingId: '',
    typeLabels: TYPE_LIST.map(t => t.label),
    form: { title: '', type: 'meeting', typeLabel: '例会考勤', date: '', remark: '' },
    members: [],
    memberGroups: [],
    memKeyword: '',
    memberLoading: false,
    stat: { attend: 0, leave: 0, absent: 0 }
  },

  noop() {},

  onLoad() {
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({ isAdmin: info.role === 'admin' })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: true })
    return request({ url: '/api/attendance' }).then(res => {
      const list = (res || []).map(r => {
        const attendees = r.attendees || []
        const absentees = r.absentees || []
        const leave = r.leave || []
        return {
          id: r.id,
          title: r.title || '未命名考勤',
          type: TYPE_MAP[r.type] || r.typeLabel || r.type || '',
          typeValue: r.type || 'meeting',
          date: (r.date || '').slice(0, 10),
          activity_title: r.activity_title || '',
          creator_name: r.creator_name || '',
          remark: r.remark || '',
          presentCount: attendees.length,
          absentCount: absentees.length,
          leaveCount: leave.length,
          presentNames: attendees.map(x => (x && x.name) || x).join('、'),
          absentNames: absentees.map(x => (x && x.name) || x).join('、'),
          leaveNames: leave.map(x => (x && x.name) || x).join('、')
        }
      })

      let sp = 0, sa = 0, sl = 0
      const agg = {}
      list.forEach(r => {
        sp += r.presentCount
        sa += r.absentCount
        sl += r.leaveCount
      })

      ;(res || []).forEach(r => {
        (r.dept_stats || []).forEach(d => {
          const k = d.dept || '未分组'
          if (!agg[k]) agg[k] = { dept: k, present: 0, absent: 0, leave: 0 }
          agg[k].present += d.present || 0
          agg[k].absent += d.absent || 0
          agg[k].leave += d.leave || 0
        })
      })

      const arr = Object.keys(agg).map(k => {
        const d = agg[k]
        d.total = d.present + d.absent + d.leave
        return d
      }).sort((a, b) => b.total - a.total).slice(0, 8)

      const maxTotal = arr.reduce((m, x) => Math.max(m, x.total), 1)
      const MAX_H = 220
      arr.forEach(d => {
        d.hp = Math.max(2, Math.round(d.present / maxTotal * MAX_H))
        d.hl = Math.max(0, Math.round(d.leave / maxTotal * MAX_H))
        d.ha = Math.max(0, Math.round(d.absent / maxTotal * MAX_H))
        d.rate = d.total ? Math.round(d.present / d.total * 100) : 0
      })

      this.allRecords = list
      this.setData({
        records: list,
        deptChart: arr,
        summary: { present: sp, absent: sa, leave: sl },
        loading: false
      })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  onToggle(e) {
    const id = e.currentTarget.dataset.id
    this.setData({ expanded: this.data.expanded === id ? '' : id })
  },

  onSearch(e) {
    const kw = (e.detail.value || '').trim()
    const all = this.allRecords || []
    const records = kw
      ? all.filter(r => (r.title + r.type + r.date).indexOf(kw) >= 0)
      : all
    this.setData({ keyword: kw, records })
  },

  // ---------- 人员名单 ----------
  loadMembers(statusMap) {
    this.setData({ memberLoading: true })
    return request({ url: '/api/users' }).then(res => {
      const members = (res || [])
        .filter(u => ['教师', '老师'].indexOf(u.department || '') < 0)
        .filter(u => (u.cohort || '') === '第三届')
        .map(u => ({
          uid: u.id,
          name: u.real_name || u.username || '未命名',
          department: u.department || '未分组',
          status: (statusMap && statusMap[u.id]) || 'attend'
        }))
      this.applyMembers(members)
      this.setData({ memberLoading: false })
    }).catch(err => {
      this.setData({ memberLoading: false })
      wx.showToast({ title: (err && err.message) || '人员加载失败', icon: 'none' })
    })
  },

  applyMembers(members, forceOpen) {
    let a = 0, l = 0, b = 0
    members.forEach(m => {
      if (m.status === 'attend') a++
      else if (m.status === 'leave') l++
      else b++
    })
    this.setData({
      members,
      memberGroups: this.buildGroups(members, !!forceOpen),
      stat: { attend: a, leave: l, absent: b }
    })
  },

  // 按部门切成可折叠分组
  buildGroups(members, forceOpen) {
    const kw = (this.data.memKeyword || '').trim()
    const map = {}
    const order = []
    members.forEach(m => {
      if (kw && (m.name + ' ' + m.department).indexOf(kw) < 0) return
      if (!map[m.department]) {
        map[m.department] = { dept: m.department, members: [], attend: 0, leave: 0, absent: 0, open: true }
        order.push(m.department)
      }
      const g = map[m.department]
      g.members.push(m)
      if (m.status === 'attend') g.attend++
      else if (m.status === 'leave') g.leave++
      else g.absent++
    })

    const collapsed = this._collapsed || {}
    const groups = order.map(d => {
      const g = map[d]
      g.open = (kw || forceOpen) ? true : collapsed[d] !== true
      return g
    })
    groups.sort((x, y) => {
      if (x.dept === '未分组') return 1
      if (y.dept === '未分组') return -1
      if (y.members.length !== x.members.length) return y.members.length - x.members.length
      return x.dept.localeCompare(y.dept)
    })
    return groups
  },

  onMemSearch(e) {
    this.setData({ memKeyword: e.detail.value || '' })
    this.applyMembers(this.data.members, true)
  },

  onMemClear() {
    this.setData({ memKeyword: '' })
    this.applyMembers(this.data.members, true)
  },

  onGroupToggle(e) {
    const dept = e.currentTarget.dataset.dept
    const groups = this.data.memberGroups.map(g => {
      if (g.dept !== dept) return g
      const open = !g.open
      this._collapsed = this._collapsed || {}
      this._collapsed[dept] = !open
      return Object.assign({}, g, { open })
    })
    this.setData({ memberGroups: groups })
  },

  onGroupAll(e) {
    const dept = e.currentTarget.dataset.dept
    const members = this.data.members.map(m =>
      m.department === dept ? Object.assign({}, m, { status: 'attend' }) : m
    )
    this.applyMembers(members)
  },

  openAdd() {
    this._collapsed = {}
    this.setData({
      showForm: true,
      editingId: '',
      memKeyword: '',
      memberGroups: [],
      form: { title: '', type: 'meeting', typeLabel: '例会考勤', date: today(), remark: '' }
    })
    this.loadMembers(null)
  },

  openEdit(e) {
    const id = e.currentTarget.dataset.id
    wx.showLoading({ title: '加载中', mask: true })
    request({ url: '/api/attendance/' + id }).then(r => {
      wx.hideLoading()
      const statusMap = {}
      ;(r.attendees || []).forEach(x => { if (x && x.id) statusMap[x.id] = 'attend' })
      ;(r.leave || []).forEach(x => { if (x && x.id) statusMap[x.id] = 'leave' })
      ;(r.absentees || []).forEach(x => { if (x && x.id) statusMap[x.id] = 'absent' })
      const t = TYPE_LIST.find(x => x.value === (r.type || 'meeting')) || TYPE_LIST[0]
      this._collapsed = {}
      this.setData({
        showForm: true,
        editingId: id,
        memKeyword: '',
        memberGroups: [],
        form: {
          title: r.title || '',
          type: t.value,
          typeLabel: t.label,
          date: (r.date || '').slice(0, 10) || today(),
          remark: r.remark || ''
        }
      })
      this.loadMembers(statusMap)
    }).catch(err => {
      wx.hideLoading()
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  closeForm() {
    if (this.data.saving) return
    this.setData({ showForm: false })
  },

  onInput(e) {
    const field = e.currentTarget.dataset.field
    const patch = {}
    patch['form.' + field] = e.detail.value
    this.setData(patch)
  },

  onTypePick(e) {
    const t = TYPE_LIST[Number(e.detail.value)] || TYPE_LIST[0]
    this.setData({ 'form.type': t.value, 'form.typeLabel': t.label })
  },

  onDatePick(e) {
    this.setData({ 'form.date': e.detail.value })
  },

  onStatus(e) {
    const { uid, st } = e.currentTarget.dataset
    const members = this.data.members.map(m => m.uid === uid ? Object.assign({}, m, { status: st }) : m)
    this.applyMembers(members)
  },

  markAll() {
    const members = this.data.members.map(m => Object.assign({}, m, { status: 'attend' }))
    this.applyMembers(members)
  },

  submit() {
    const f = this.data.form
    if (!(f.title || '').trim()) {
      wx.showToast({ title: '请输入考勤名称', icon: 'none' })
      return
    }
    if (!f.date) {
      wx.showToast({ title: '请选择考勤日期', icon: 'none' })
      return
    }
    if (!this.data.members.length) {
      wx.showToast({ title: '没有可考勤的第三届成员', icon: 'none' })
      return
    }
    if (this.data.saving) return

    const attendees = [], absentees = [], leave = []
    this.data.members.forEach(m => {
      const obj = { id: m.uid, name: m.name, department: m.department }
      if (m.status === 'attend') attendees.push(obj)
      else if (m.status === 'leave') leave.push(obj)
      else absentees.push(obj)
    })

    const body = {
      title: f.title.trim(),
      type: f.type,
      date: f.date,
      remark: (f.remark || '').trim(),
      attendees,
      absentees,
      leave,
      extra_fields: {}
    }

    this.setData({ saving: true })
    const editing = !!this.data.editingId
    request({
      url: editing ? '/api/attendance/' + this.data.editingId : '/api/attendance',
      method: editing ? 'PUT' : 'POST',
      data: body
    }).then(() => {
      this.setData({ saving: false, showForm: false })
      wx.showToast({ title: editing ? '已更新' : '已创建', icon: 'success' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  onDelete(e) {
    const id = e.currentTarget.dataset.id
    const it = this.data.records.find(x => x.id === id)
    wx.showModal({
      title: '删除考勤记录',
      content: '确定删除「' + ((it && it.title) || '该记录') + '」吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/attendance/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '考勤记录 · 志记助手', path: '/pages/attendance/attendance' })
  },

  onShareTimeline() {
    return timelinePage({ title: '考勤记录 · 志记助手' })
  }
})