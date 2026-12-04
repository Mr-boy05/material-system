const { request } = require('../../utils/request')

const PLAN_STATUS = {
  planned: { text: '拟定中', cls: 'st-plan' },
  confirmed: { text: '已确认', cls: 'st-confirm' },
  done: { text: '已完成', cls: 'st-done' }
}

const PLAN_TYPES = [
  { value: 'activity', label: '活动' },
  { value: 'meeting', label: '例会' }
]

function today() {
  const d = new Date()
  const m = ('0' + (d.getMonth() + 1)).slice(-2)
  const day = ('0' + d.getDate()).slice(-2)
  return d.getFullYear() + '-' + m + '-' + day
}

function nowTime() {
  const d = new Date()
  return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2)
}

Page({
  data: {
    tab: 'plans',
    loading: true,
    plans: [],
    activities: [],
    depts: [],
    dept: '全部',
    expanded: '',
    isAdmin: false,
    myDept: '',

    showForm: false,
    saving: false,
    formMode: 'plan',
    editingId: '',
    deptLabels: [],
    typeLabels: [],
    form: {
      title: '',
      department: '',
      plan_date: '',
      location: '',
      description: '',
      plan_type: 'activity',
      plan_type_label: '活动',
      start_date: '',
      start_clock: '09:00',
      organizer: ''
    }
  },

  noop() {},

  onLoad() {
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({
      isAdmin: info.role === 'admin',
      myDept: info.department || '',
      typeLabels: PLAN_TYPES.map(t => t.label)
    })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: true })
    return Promise.all([
      request({ url: '/api/activity-plans' }).catch(() => []),
      request({ url: '/api/activities' }).catch(() => [])
    ]).then(([plans, acts]) => {
      const p = (plans || []).map(x => {
        const st = PLAN_STATUS[x.status] || { text: x.status || '未知', cls: 'st-plan' }
        const t = PLAN_TYPES.find(y => y.value === (x.plan_type || 'activity'))
        return {
          id: x.id,
          title: x.title || '未命名活动',
          department: x.department || '未分组',
          plan_date: (x.plan_date || '').slice(0, 10),
          location: x.location || '',
          description: x.description || '',
          plan_type: t ? t.label : '',
          plan_type_value: (x.plan_type || 'activity'),
          creator_name: x.creator_name || '',
          status: x.status || 'planned',
          synced: x.synced === 1 || x.synced === true,
          statusText: st.text,
          statusCls: st.cls
        }
      })

      const a = (acts || []).map(x => ({
        id: x.id,
        title: x.title || '未命名活动',
        start_time: (x.start_time || '').replace('T', ' ').slice(0, 16),
        location: x.location || '',
        organizer: x.organizer || '',
        description: x.description || '',
        dept_owner: x.dept_owner || '',
        creator_name: x.creator_name || '',
        status: x.status || ''
      }))

      const deptSet = {}
      p.forEach(x => { deptSet[x.department] = 1 })
      const depts = ['全部'].concat(Object.keys(deptSet))
      this.setData({
        plans: p,
        activities: a,
        depts,
        deptLabels: depts.filter(d => d !== '全部'),
        loading: false
      })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  onTab(e) {
    this.setData({ tab: e.currentTarget.dataset.tab, expanded: '' })
  },

  onDept(e) {
    this.setData({ dept: e.currentTarget.dataset.dept, expanded: '' })
  },

  onToggle(e) {
    const id = e.currentTarget.dataset.id
    this.setData({ expanded: this.data.expanded === id ? '' : id })
  },

  // ---------- 新增 / 编辑 ----------
  openAdd() {
    const isPlan = this.data.tab === 'plans'
    this.setData({
      showForm: true,
      formMode: isPlan ? 'plan' : 'record',
      editingId: '',
      form: {
        title: '',
        department: this.data.myDept || '',
        plan_date: today(),
        location: '',
        description: '',
        plan_type: 'activity',
        plan_type_label: '活动',
        start_date: today(),
        start_clock: nowTime(),
        organizer: ''
      }
    })
  },

  openEdit(e) {
    const id = e.currentTarget.dataset.id
    const it = this.data.plans.find(x => x.id === id)
    if (!it) return
    this.setData({
      showForm: true,
      formMode: 'plan',
      editingId: id,
      form: {
        title: it.title,
        department: it.department === '未分组' ? '' : it.department,
        plan_date: it.plan_date,
        location: it.location,
        description: it.description,
        plan_type: it.plan_type_value,
        plan_type_label: it.plan_type || '活动',
        start_date: today(),
        start_clock: nowTime(),
        organizer: ''
      }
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

  onDeptPick(e) {
    const label = this.data.deptLabels[Number(e.detail.value)] || ''
    this.setData({ 'form.department': label })
  },

  onTypePick(e) {
    const i = Number(e.detail.value)
    const t = PLAN_TYPES[i] || PLAN_TYPES[0]
    this.setData({ 'form.plan_type': t.value, 'form.plan_type_label': t.label })
  },

  onDatePick(e) {
    this.setData({ 'form.plan_date': e.detail.value })
  },

  onStartDatePick(e) {
    this.setData({ 'form.start_date': e.detail.value })
  },

  onStartClockPick(e) {
    this.setData({ 'form.start_clock': e.detail.value })
  },

  submit() {
    const f = this.data.form
    const title = (f.title || '').trim()
    if (!title) {
      wx.showToast({ title: '请输入名称', icon: 'none' })
      return
    }
    if (this.data.saving) return

    if (this.data.formMode === 'plan') {
      if (!f.plan_date) {
        wx.showToast({ title: '请选择计划日期', icon: 'none' })
        return
      }
      const body = {
        title,
        department: (f.department || '').trim(),
        plan_date: f.plan_date,
        location: (f.location || '').trim(),
        description: (f.description || '').trim(),
        plan_type: f.plan_type || 'activity'
      }
      this.save('/api/activity-plans', this.data.editingId, body)
    } else {
      const body = {
        title,
        start_time: f.start_date ? f.start_date + ' ' + (f.start_clock || '00:00') : '',
        location: (f.location || '').trim(),
        organizer: (f.organizer || '').trim(),
        description: (f.description || '').trim(),
        status: 'done'
      }
      this.save('/api/activities', this.data.editingId, body)
    }
  },

  save(base, id, body) {
    this.setData({ saving: true })
    const editing = !!id
    request({
      url: editing ? base + '/' + id : base,
      method: editing ? 'PUT' : 'POST',
      data: body
    }).then(() => {
      this.setData({ saving: false, showForm: false })
      wx.showToast({ title: editing ? '已保存' : '已创建', icon: 'success' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  // ---------- 完成 / 删除 ----------
  onComplete(e) {
    const id = e.currentTarget.dataset.id
    const it = this.data.plans.find(x => x.id === id)
    if (!it) return
    wx.showModal({
      title: '标记为已完成',
      content: '将按计划日期「' + (it.plan_date || '待定') + '」生成活动记录，确定吗？',
      success: r => {
        if (!r.confirm) return
        request({
          url: '/api/activity-plans/' + id + '/complete',
          method: 'POST',
          data: {
            plan_date: it.plan_date,
            location: it.location,
            description: it.description,
            department: it.department === '未分组' ? '' : it.department
          }
        }).then(() => {
          wx.showToast({ title: '已完成并同步', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '操作失败', icon: 'none' })
        })
      }
    })
  },

  onDeletePlan(e) {
    const id = e.currentTarget.dataset.id
    wx.showModal({
      title: '删除活动规划',
      content: '如已同步生成活动与考勤记录，将一并删除。确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/activity-plans/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  onDeleteActivity(e) {
    const id = e.currentTarget.dataset.id
    wx.showModal({
      title: '删除活动记录',
      content: '若该记录来自活动规划，对应规划也会被删除。确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/activities/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  }
})