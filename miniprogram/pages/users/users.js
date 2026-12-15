const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

const EMPTY_FORM = {
  real_name: '',
  username: '',
  phone: '',
  email: '',
  department: '',
  cohort: '',
  role: 'user',
  password: '123456'
}

Page({
  data: {
    loading: true,
    denied: false,
    isAdmin: false,
    groups: [],
    total: 0,
    keyword: '',
    tab: 'union',
    unionCount: 0,
    tutorCount: 0,
    expanded: '',

    // 新增成员
    showForm: false,
    saving: false,
    form: Object.assign({}, EMPTY_FORM),
    depts: [],
    cohorts: [],
    deptIndex: -1,
    cohortIndex: -1,
    roleIndex: 0,
    roleOptions: ['普通成员', '管理员'],
    autoUsername: true,
    suggestHint: '',

    // 编辑成员
    showEdit: false,
    editingId: '',
    editUsername: '',
    editForm: { real_name: '', department: '', cohort: '', phone: '', email: '', role: 'user' },
    editDeptIndex: -1,
    editCohortIndex: -1,
    editRoleIndex: 0
  },

  onLoad() {
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({ isAdmin: info.role === 'admin' })
    this.load()
    this.loadOptions()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: true, denied: false })
    return Promise.all([
      request({ url: '/api/users' }),
      request({ url: '/api/early/classes' }).catch(() => [])
    ]).then(([res, classes]) => {
      const list = (res || []).map(u => ({
        id: u.id,
        name: u.real_name || u.username || '未命名',
        username: u.username,
        initial: (u.real_name || u.username || '?').slice(0, 1),
        department: u.department || '未分组',
        cohort: u.cohort || '',
        role: u.role,
        roleText: u.role === 'admin' ? '管理员' : '成员',
        className: u.class_name || '',
        classGrade: u.class_grade || '',
        status: u.status,
        phone: u.phone || '',
        email: u.email || ''
      }))
      this.all = list
      const cls = classes || []
      this.classes = cls
      this.render(list)
      this.setData({
        loading: false,
        unionCount: list.filter(u => u.role !== 'class_admin').length,
        tutorCount: cls.length
          ? cls.filter(c => c.tutor_name).length
          : list.filter(u => u.role === 'class_admin').length
      })
    }).catch(err => {
      const msg = (err && err.message) || ''
      this.setData({
        loading: false,
        denied: /管理员|权限|403/.test(msg)
      })
      if (!/管理员|权限|403/.test(msg)) {
        wx.showToast({ title: msg || '加载失败', icon: 'none' })
      }
    })
  },

  loadOptions() {
    request({ url: '/api/activity-plans/departments' }).then(res => {
      this.setData({ depts: res || [] })
    }).catch(() => {})
    request({ url: '/api/cohorts' }).then(res => {
      const cohorts = (res || []).map(c => c.name)
      this.setData({ cohorts })
    }).catch(() => {})
  },

  onTab(e) {
    const tab = e.currentTarget.dataset.tab
    if (tab === this.data.tab) return
    this.setData({ tab, expanded: '', groups: [], tGroups: [] })
    this.render(this.all || [])
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  render(list) {
    const kw = (this.data.keyword || '').trim()
    const filtered = kw
      ? list.filter(u => (u.name + u.department + u.phone + u.username + (u.className || '')).indexOf(kw) >= 0)
      : list
    if (this.data.tab === 'tutor') this.renderTutor(kw)
    else this.renderUnion(filtered)
  },

  // 学生会：按部门分组
  renderUnion(list) {
    const members = list.filter(u => u.role !== 'class_admin')
    const map = {}
    members.forEach(u => {
      const k = u.department
      if (!map[k]) map[k] = { dept: k, members: [] }
      map[k].members.push(u)
    })
    const groups = Object.keys(map).map(k => {
      const g = map[k]
      g.members.sort((a, b) => (a.name || '').localeCompare(b.name || '', 'zh'))
      g.leaders = g.members.filter(m => m.role === 'admin')
      g.staff = g.members.filter(m => m.role !== 'admin')
      g.leaderCount = g.leaders.length
      g.staffCount = g.staff.length
      g.count = g.members.length
      return g
    }).sort((a, b) => b.count - a.count)

    this.setData({ groups, total: members.length })
  },

  // 学委：按年级 → 班级（一个班对应一名学委）
  renderTutor(kw) {
    const classes = this.classes || []
    if (!classes.length) {
      // 兜底：学委账号看不到全院班级时，用通讯录里的学委反推
      const tutors = (this.all || []).filter(u => u.role === 'class_admin')
      const map = {}
      tutors.forEach(u => {
        const k = u.classGrade || '未标注年级'
        if (!map[k]) map[k] = { grade: k, rows: [] }
        map[k].rows.push({
          id: u.id,
          name: u.className || '未绑定班级',
          count: 0,
          tutorName: u.name,
          tutorUser: u.username,
          tutorId: u.id
        })
      })
      const gs = Object.keys(map).map(k => {
        const g = map[k]
        g.rows.sort((a, b) => (a.name || '').localeCompare(b.name || '', 'zh'))
        g.count = g.rows.length
        g.equipped = g.rows.length
        return g
      }).sort((a, b) => String(b.grade).localeCompare(String(a.grade), 'zh'))
      this.setData({ tGroups: gs, total: tutors.length, expanded: gs.length ? gs[0].grade : '' })
      return
    }

    const map = {}
    classes.forEach(c => {
      const g = c.grade || '未标注年级'
      if (!map[g]) map[g] = { grade: g, rows: [] }
      const row = {
        id: c.id,
        name: c.class_name,
        count: c.student_count || c.headcount || 0,
        tutorName: c.tutor_name || '',
        tutorUser: c.tutor_username || '',
        tutorId: c.tutor_id || ''
      }
      if (!kw || (row.name + row.tutorName + row.tutorUser).indexOf(kw) >= 0) map[g].rows.push(row)
    })

    const tGroups = Object.keys(map).map(k => {
      const g = map[k]
      g.rows.sort((a, b) => (a.name || '').localeCompare(b.name || '', 'zh'))
      g.count = g.rows.length
      g.equipped = g.rows.filter(r => r.tutorName).length
      return g
    }).filter(g => g.count > 0).sort((a, b) => String(b.grade).localeCompare(String(a.grade), 'zh'))

    const first = tGroups.length ? tGroups[0].grade : ''
    const keep = tGroups.some(g => g.grade === this.data.expanded) ? this.data.expanded : first
    this.setData({
      tGroups,
      total: tGroups.reduce((s, g) => s + g.count, 0),
      expanded: keep
    })
  },

  onSearch(e) {
    this.setData({ keyword: e.detail.value })
    this.render(this.all || [])
  },

  onToggle(e) {
    const dept = e.currentTarget.dataset.dept
    this.setData({ expanded: this.data.expanded === dept ? '' : dept })
  },

  onCall(e) {
    const phone = e.currentTarget.dataset.phone
    if (!phone) return
    wx.makePhoneCall({ phoneNumber: phone }).catch(() => {})
  },

  onCopy(e) {
    const val = e.currentTarget.dataset.val
    if (!val) return
    wx.setClipboardData({ data: val })
  },

  // ============ 新增成员 ============
  openForm() {
    this.setData({
      showForm: true,
      saving: false,
      form: Object.assign({}, EMPTY_FORM),
      deptIndex: -1,
      cohortIndex: -1,
      roleIndex: 0,
      autoUsername: true,
      suggestHint: ''
    })
  },

  closeForm() {
    if (this.data.saving) return
    this.setData({ showForm: false })
  },

  noop() {},

  onFormInput(e) {
    const field = e.currentTarget.dataset.field
    const value = e.detail.value
    const patch = { ['form.' + field]: value }
    if (field === 'username') {
      patch.autoUsername = !value
    }
    this.setData(patch)
  },

  // 姓名失焦：自动带出拼音账号
  onNameBlur(e) {
    const name = (e.detail.value || '').trim()
    if (!name || !this.data.autoUsername) return
    request({ url: '/api/pinyin?name=' + encodeURIComponent(name) }).then(res => {
      if (!this.data.autoUsername) return
      const username = (res && res.username) || ''
      this.setData({
        'form.username': username,
        suggestHint: username ? '已按姓名自动生成，可手动修改' : ''
      })
    }).catch(() => {})
  },

  onDeptChange(e) {
    const i = Number(e.detail.value)
    this.setData({
      deptIndex: i,
      'form.department': this.data.depts[i] || ''
    })
  },

  onCohortChange(e) {
    const i = Number(e.detail.value)
    this.setData({
      cohortIndex: i,
      'form.cohort': this.data.cohorts[i] || ''
    })
  },

  onRoleChange(e) {
    const i = Number(e.detail.value)
    this.setData({
      roleIndex: i,
      'form.role': i === 1 ? 'admin' : 'user'
    })
  },

  submitForm() {
    if (this.data.saving) return
    const f = this.data.form
    if (!(f.real_name || '').trim()) {
      wx.showToast({ title: '请填写姓名', icon: 'none' })
      return
    }
    const body = {
      real_name: (f.real_name || '').trim(),
      username: (f.username || '').trim(),
      phone: (f.phone || '').trim(),
      email: (f.email || '').trim(),
      department: f.department || '',
      cohort: f.cohort || '',
      role: f.role || 'user',
      password: (f.password || '').trim() || '123456'
    }
    this.setData({ saving: true })
    request({ url: '/api/users', method: 'POST', data: body }).then(res => {
      this.setData({ saving: false, showForm: false })
      const acc = (res && res.username) || body.username
      wx.showModal({
        title: '成员已创建',
        content: '登录账号：' + acc + '\n初始密码：' + ((res && res.password) || body.password) + '\n\n首次登录后可在「我的」中修改密码。',
        showCancel: false,
        confirmText: '知道了'
      })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '创建失败', icon: 'none' })
    })
  },

  // ============ 成员操作 ============
  onMore(e) {
    const id = e.currentTarget.dataset.id
    const u = (this.all || []).find(x => x.id === id)
    if (!u) return
    const disabled = u.status === 'disabled'
    wx.showActionSheet({
      itemList: ['编辑资料', '重置密码为 123456', disabled ? '启用账号' : '停用账号', '删除成员'],
      success: r => {
        if (r.tapIndex === 0) this.openEdit(id)
        else if (r.tapIndex === 1) this.resetPwd(id, u.name)
        else if (r.tapIndex === 2) this.toggleStatus(id, u.name, disabled)
        else if (r.tapIndex === 3) this.delUser(id, u.name)
      }
    })
  },

  openEdit(id) {
    const u = (this.all || []).find(x => x.id === id)
    if (!u) return
    let di = (this.data.depts || []).indexOf(u.department)
    let ci = (this.data.cohorts || []).indexOf(u.cohort)
    this.setData({
      showEdit: true,
      editingId: id,
      editUsername: u.username,
      editDeptIndex: di,
      editCohortIndex: ci,
      editRoleIndex: u.role === 'admin' ? 1 : 0,
      editForm: {
        real_name: u.name === '未命名' ? '' : u.name,
        department: u.department === '未分组' ? '' : u.department,
        cohort: u.cohort || '',
        phone: u.phone || '',
        email: u.email || '',
        role: u.role || 'user'
      }
    })
  },

  closeEdit() {
    if (this.data.saving) return
    this.setData({ showEdit: false })
  },

  onEditInput(e) {
    const field = e.currentTarget.dataset.field
    const patch = {}
    patch['editForm.' + field] = e.detail.value
    this.setData(patch)
  },

  onEditDeptChange(e) {
    const i = Number(e.detail.value)
    this.setData({
      editDeptIndex: i,
      'editForm.department': this.data.depts[i] || ''
    })
  },

  onEditCohortChange(e) {
    const i = Number(e.detail.value)
    this.setData({
      editCohortIndex: i,
      'editForm.cohort': this.data.cohorts[i] || ''
    })
  },

  onEditRoleChange(e) {
    const i = Number(e.detail.value)
    this.setData({
      editRoleIndex: i,
      'editForm.role': i === 1 ? 'admin' : 'user'
    })
  },

  submitEdit() {
    if (this.data.saving) return
    const f = this.data.editForm
    if (!(f.real_name || '').trim()) {
      wx.showToast({ title: '请填写姓名', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    request({
      url: '/api/users/' + this.data.editingId,
      method: 'PUT',
      data: {
        real_name: f.real_name.trim(),
        department: f.department || '',
        cohort: f.cohort || '',
        phone: (f.phone || '').trim(),
        email: (f.email || '').trim(),
        role: f.role || 'user'
      }
    }).then(() => {
      this.setData({ saving: false, showEdit: false })
      wx.showToast({ title: '已保存', icon: 'success' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  resetPwd(id, name) {
    wx.showModal({
      title: '重置密码',
      content: '将「' + name + '」的密码重置为 123456，确定吗？',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/users/' + id, method: 'PUT', data: { password: '123456' } }).then(() => {
          wx.showModal({
            title: '已重置',
            content: '新密码：123456\n请提醒本人登录后及时修改。',
            showCancel: false
          })
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '重置失败', icon: 'none' })
        })
      }
    })
  },

  toggleStatus(id, name, disabled) {
    const next = disabled ? 'approved' : 'disabled'
    wx.showModal({
      title: disabled ? '启用账号' : '停用账号',
      content: disabled
        ? '启用后「' + name + '」可正常登录，确定吗？'
        : '停用后「' + name + '」将无法登录，历史记录保留。确定吗？',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/users/' + id + '/status', method: 'POST', data: { status: next } }).then(() => {
          wx.showToast({ title: disabled ? '已启用' : '已停用', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '操作失败', icon: 'none' })
        })
      }
    })
  },

  delUser(id, name) {
    wx.showModal({
      title: '删除成员',
      content: '将永久删除「' + name + '」的账号，其领用记录仍会保留。确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/users/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '人员通讯录 · 志记助手', path: '/pages/users/users' })
  },

  onShareTimeline() {
    return timelinePage({ title: '人员通讯录 · 志记助手' })
  }
})