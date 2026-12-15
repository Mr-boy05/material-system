const { sharePage, timelinePage } = require('../../utils/share')
const { request, BASE_URL } = require('../../utils/request')
const dl = require('../../utils/download')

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
    this.delPx = this.rpx2px(140)
    this._touch = null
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

  rpx2px(rpx) {
    let w = 375
    try {
      const info = (wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync())
      w = info.windowWidth || 375
    } catch (e) {}
    return (rpx * w) / 750
  },

  /* ===== 左滑删除 ===== */
  onCabStart(e) {
    const ds = e.currentTarget.dataset
    const g = Number(ds.g)
    const i = Number(ds.i)
    const group = this.data.groups[g]
    if (!group || !group.items[i]) return
    const t = e.touches[0]
    this._touch = {
      x: t.clientX,
      y: t.clientY,
      g,
      i,
      base: group.items[i]._x || 0,
      horizontal: false,
      vertical: false,
      moved: false
    }
    this.closeSwipeExcept(g, i)
  },

  onCabMove(e) {
    const s = this._touch
    if (!s) return
    const t = e.touches[0]
    const dx = t.clientX - s.x
    const dy = t.clientY - s.y
    if (!s.horizontal && !s.vertical) {
      if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return
      if (Math.abs(dy) > Math.abs(dx)) {
        s.vertical = true
        return
      }
      s.horizontal = true
      this.setData({ ['groups[' + s.g + '].items[' + s.i + ']._drag']: true })
    }
    if (s.vertical) return
    s.moved = true
    let x = s.base + dx
    const max = -this.delPx
    if (x > 0) x = 0
    if (x < max) x = max
    this.setData({ ['groups[' + s.g + '].items[' + s.i + ']._x']: x })
  },

  onCabEnd() {
    const s = this._touch
    this._touch = null
    if (!s || !s.horizontal) return
    const item = (this.data.groups[s.g] || { items: [] }).items[s.i]
    if (!item) return
    const x = item._x || 0
    const target = x < -this.delPx / 2 ? -this.delPx : 0
    this.setData({
      ['groups[' + s.g + '].items[' + s.i + ']._x']: target,
      ['groups[' + s.g + '].items[' + s.i + ']._drag']: false
    })
    if (target < 0) {
      try { wx.vibrateShort({ type: 'light' }) } catch (e) {}
    }
  },

  onCabTap(e) {
    const ds = e.currentTarget.dataset
    const g = Number(ds.g)
    const i = Number(ds.i)
    const item = (this.data.groups[g] || { items: [] }).items[i]
    if (!item) return
    if ((item._x || 0) < 0) {
      this.setData({ ['groups[' + g + '].items[' + i + ']._x']: 0 })
      return
    }
    this.openEdit({
      currentTarget: { dataset: { id: ds.id, room: ds.room } }
    })
  },

  closeSwipeExcept(g, i) {
    const patch = {}
    let dirty = false
    this.data.groups.forEach((grp, gi) => {
      grp.items.forEach((it, ii) => {
        if (gi === g && ii === i) return
        if (it._x) {
          patch['groups[' + gi + '].items[' + ii + ']._x'] = 0
          dirty = true
        }
      })
    })
    if (dirty) this.setData(patch)
  },

  /* ===== 整柜二维码：一页 A4，下载后存相册去打印 ===== */
  onCabQr(e) {
    const id = e.currentTarget.dataset.id
    if (!id || this._qrBusy) return
    this._qrBusy = true

    const token = wx.getStorageSync('token') || ''
    dl.show(this, { title: '正在生成整柜二维码', name: 'A4 打印图，请稍候' })

    const finish = () => {
      this._qrBusy = false
      dl.hide(this)
    }

    dl.download(this, {
      url: BASE_URL + '/api/cabinets/' + id + '/qrcodes',
      header: { Authorization: 'Bearer ' + token },
      timeout: 60000
    }).then(res => {
      // 临时文件若没有扩展名，部分机型存相册会失败，先复制成 .png
      let filePath = res.tempFilePath
      if (!/\.(png|jpe?g)$/i.test(filePath)) {
        const dst = wx.env.USER_DATA_PATH + '/cabinet-qr-' + Date.now() + '.png'
        try {
          wx.getFileSystemManager().copyFileSync(filePath, dst)
          filePath = dst
        } catch (err) {}
      }
      wx.saveImageToPhotosAlbum({
        filePath: filePath,
        success: () => {
          finish()
          wx.showToast({ title: '已存入相册', icon: 'success' })
        },
        fail: (err) => {
          finish()
          const m = (err && err.errMsg) || ''
          if (m.indexOf('cancel') >= 0) return
          if (m.indexOf('deny') >= 0 || m.indexOf('denied') >= 0 || m.indexOf('authorize') >= 0) {
            wx.showModal({
              title: '需要相册权限',
              content: '保存打印图要用到「保存到相册」权限，去设置里打开后再点一次。',
              confirmText: '去设置',
              success: (r) => { if (r.confirm) wx.openSetting() }
            })
          } else {
            wx.showToast({ title: '保存失败，请重试', icon: 'none' })
          }
        }
      })
    }).catch(err => {
      finish()
      const res = err && err.res
      if (res && res.statusCode) {
        let msg = '生成失败（' + res.statusCode + '）'
        try {
          const txt = wx.getFileSystemManager().readFileSync(res.tempFilePath, 'utf8')
          const j = JSON.parse(txt)
          if (j && j.detail) msg = j.detail
        } catch (e) {}
        wx.showModal({ title: '没能生成', content: msg, showCancel: false })
        return
      }
      wx.showToast({ title: '网络异常，生成失败', icon: 'none' })
    })
  },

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
  },

  onShareAppMessage() {
    return sharePage({ title: '柜位分布 · 志记助手', path: '/pages/cabinets/cabinets' })
  },

  onShareTimeline() {
    return timelinePage({ title: '柜位分布 · 志记助手' })
  }
})