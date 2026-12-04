const { request } = require('../../utils/request')

const EMPTY = { room: '607物资室', label: '', category: '', description: '', sort_order: '' }

Page({
  data: {
    loading: true,
    isAdmin: false,
    groups: [],
    total: 0,

    rooms: [],
    showForm: false,
    saving: false,
    editingId: '',
    roomIndex: 0,
    form: Object.assign({}, EMPTY)
  },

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
    return request({ url: '/api/cabinets' }).then(list => {
      const arr = Array.isArray(list) ? list : []
      const map = {}
      arr.forEach(c => {
        const room = c.room || '未分配房间'
        if (!map[room]) map[room] = { room, items: [], count: 0, stock: 0 }
        map[room].items.push({
          id: c.id,
          label: c.label,
          category: c.category || '',
          description: c.description || '',
          sort_order: c.sort_order || 0,
          material_count: c.material_count || 0,
          title: room + ' · ' + c.label
        })
        map[room].count += 1
        map[room].stock += c.material_count || 0
      })
      const groups = Object.keys(map).map(k => {
        const g = map[k]
        g.items.sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0) ||
          String(a.label).localeCompare(String(b.label), 'zh', { numeric: true }))
        return g
      }).sort((a, b) => a.room.localeCompare(b.room, 'zh', { numeric: true }))

      const rooms = groups.map(g => g.room)
      this.setData({
        groups,
        rooms,
        total: arr.length,
        loading: false
      })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  noop() {},

  openAdd() {
    const rooms = this.data.rooms.length ? this.data.rooms : ['607物资室']
    this.setData({
      showForm: true,
      saving: false,
      editingId: '',
      roomIndex: 0,
      rooms,
      form: Object.assign({}, EMPTY, { room: rooms[0] })
    })
  },

  openEdit(e) {
    const id = e.currentTarget.dataset.id
    const room = e.currentTarget.dataset.room
    const item = (this.data.groups.find(g => g.room === room) || { items: [] }).items.find(x => x.id === id)
    if (!item) return
    const rooms = this.data.rooms.slice()
    let ri = rooms.indexOf(room)
    if (ri < 0) {
      rooms.push(room)
      ri = rooms.length - 1
    }
    this.setData({
      showForm: true,
      saving: false,
      editingId: id,
      rooms,
      roomIndex: ri,
      form: {
        room,
        label: item.label,
        category: item.category,
        description: item.description,
        sort_order: String(item.sort_order || '')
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

  onRoomPick(e) {
    const i = Number(e.detail.value)
    this.setData({
      roomIndex: i,
      'form.room': this.data.rooms[i] || ''
    })
  },

  submit() {
    if (this.data.saving) return
    const f = this.data.form
    const room = (f.room || '').trim()
    const label = (f.label || '').trim()
    if (!room) {
      wx.showToast({ title: '请填写物资室名称', icon: 'none' })
      return
    }
    if (!label) {
      wx.showToast({ title: '请填写柜号 / 板块名', icon: 'none' })
      return
    }
    const order = parseInt(f.sort_order, 10)
    const body = {
      room,
      label,
      category: (f.category || '').trim(),
      description: (f.description || '').trim(),
      sort_order: isNaN(order) ? 0 : order
    }
    this.setData({ saving: true })
    const isEdit = !!this.data.editingId
    request({
      url: isEdit ? '/api/cabinets/' + this.data.editingId : '/api/cabinets',
      method: isEdit ? 'PUT' : 'POST',
      data: body
    }).then(() => {
      this.setData({ saving: false, showForm: false })
      wx.showToast({ title: isEdit ? '已保存' : '已新增', icon: 'success' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  onDelete(e) {
    const id = e.currentTarget.dataset.id
    const title = e.currentTarget.dataset.title
    const count = Number(e.currentTarget.dataset.count || 0)
    if (count > 0) {
      wx.showModal({
        title: '无法删除',
        content: '「' + title + '」下还有 ' + count + ' 件物资，请先把物资移到其他板块或删除物资。',
        showCancel: false
      })
      return
    }
    wx.showModal({
      title: '删除板块',
      content: '确定删除「' + title + '」吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/cabinets/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  }
})