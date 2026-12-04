const { request } = require('../../utils/request')
const { thumbUrl, locationText, fullUrl } = require('../../utils/format')

Page({
  data: {
    id: '',
    material: null,
    img: '',
    loc: '',
    locations: [],
    myBorrowed: 0,
    quantity: 1,
    needReturn: true,
    activityName: '',
    phone: '',
    borrowLocation: '',
    busy: false,

    isAdmin: false,
    showEdit: false,
    saving: false,
    conditionLabels: ['全新', '正常', '损坏'],
    cabLabels: ['不绑定板块'],
    cabIds: [''],
    form: {
      name: '',
      spec: '',
      unit: '',
      total_stock: '',
      condition: '正常',
      qr_code: '',
      location: '',
      cabinet_id: '',
      cabinet_label: '不绑定板块'
    }
  },

  onLoad(options) {
    const id = options.id
    if (!id) {
      wx.showToast({ title: '缺少物资编号', icon: 'none' })
      return
    }
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({ id, isAdmin: info.role === 'admin' })
    this.loadDetail()
    this.loadMyBorrowed()
    if (info.role === 'admin') this.loadCabinets()
  },

  loadDetail() {
    request({ url: '/api/materials/' + this.data.id }).then(m => {
      const locations = (m.locations || []).map(l => ({ ...l }))
      const firstAvail = locations.find(l => l.stock > 0)
      this.setData({
        material: m,
        img: thumbUrl(m.image),
        loc: locationText(m),
        locations,
        borrowLocation: firstAvail ? firstAvail.location : (m.location || '')
      })
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  loadMyBorrowed() {
    request({ url: '/api/materials/' + this.data.id + '/my-borrowed' }).then(res => {
      this.setData({ myBorrowed: res.borrowed_quantity || 0 })
    }).catch(() => {})
  },

  onQtyMinus() {
    const q = Math.max(1, this.data.quantity - 1)
    this.setData({ quantity: q })
  },

  onQtyPlus() {
    const max = this.data.material ? this.data.material.available_stock : 99
    const q = Math.min(max || 99, this.data.quantity + 1)
    this.setData({ quantity: q })
  },

  onQtyInput(e) {
    let q = parseInt(e.detail.value, 10)
    if (isNaN(q) || q < 1) q = 1
    this.setData({ quantity: q })
  },

  onNeedReturn(e) {
    this.setData({ needReturn: e.detail.value })
  },

  onField(e) {
    this.setData({ [e.currentTarget.dataset.field]: e.detail.value })
  },

  onPickLocation(e) {
    const idx = Number(e.detail.value)
    const loc = this.data.locations[idx]
    if (loc) this.setData({ borrowLocation: loc.location })
  },

  onBorrow() {
    const { material, quantity, needReturn, activityName, phone, borrowLocation, busy } = this.data
    if (busy) return
    if (!material) return
    if (quantity > material.available_stock) {
      wx.showToast({ title: '领用数量超过可用库存', icon: 'none' })
      return
    }
    const tel = (phone || '').trim()
    if (!tel) {
      wx.showToast({ title: '请填写联系电话', icon: 'none' })
      return
    }
    if (!/^1\d{10}$/.test(tel) && !/^\d{7,15}$/.test(tel)) {
      wx.showToast({ title: '联系电话格式不正确', icon: 'none' })
      return
    }
    this.setData({ busy: true })
    request({
      url: '/api/borrow',
      method: 'POST',
      data: {
        material_id: this.data.id,
        quantity,
        activity_name: activityName.trim(),
        phone: phone.trim(),
        location: borrowLocation,
        need_return: needReturn,
        borrow_image: ''
      }
    }).then(res => {
      wx.showToast({ title: res.message || '操作成功', icon: 'success' })
      setTimeout(() => {
        this.loadDetail()
        this.loadMyBorrowed()
      }, 500)
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    }).finally(() => {
      this.setData({ busy: false })
    })
  },

  onReturn() {
    const { material, quantity, borrowLocation, myBorrowed, busy } = this.data
    if (busy) return
    if (myBorrowed <= 0) {
      wx.showToast({ title: '你没有可归还的记录', icon: 'none' })
      return
    }
    if (quantity > myBorrowed) {
      wx.showToast({ title: '归还数量不能超过未归还数量', icon: 'none' })
      return
    }
    this.setData({ busy: true })
    const now = new Date().toISOString()
    request({
      url: '/api/return',
      method: 'POST',
      data: {
        material_id: this.data.id,
        quantity,
        return_time: now,
        return_location: borrowLocation || (material && material.location) || '',
        return_image: ''
      }
    }).then(res => {
      wx.showToast({ title: res.message || '归还成功', icon: 'success' })
      setTimeout(() => {
        this.loadDetail()
        this.loadMyBorrowed()
      }, 500)
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    }).finally(() => {
      this.setData({ busy: false })
    })
  },

  onPreviewImage() {
    if (!this.data.img) return
    wx.previewImage({ urls: [fullUrl(this.data.material.image)] })
  },

  loadCabinets() {
    request({ url: '/api/cabinets' }).then(cabs => {
      const arr = Array.isArray(cabs) ? cabs : []
      this.setData({
        cabLabels: ['不绑定板块'].concat(
          arr.map(c => c.room + ' · ' + c.label + (c.category ? '（' + c.category + '）' : ''))
        ),
        cabIds: [''].concat(arr.map(c => c.id))
      })
    }).catch(() => {})
  },

  openEdit() {
    const m = this.data.material
    if (!m) return
    const idx = (this.data.cabIds || []).indexOf(m.cabinet_id || '')
    const cabLabel = idx > 0 ? this.data.cabLabels[idx] : '不绑定板块'
    this.setData({
      showEdit: true,
      form: {
        name: m.name || '',
        spec: m.spec || '',
        unit: m.unit || '个',
        total_stock: String(m.total_stock == null ? 0 : m.total_stock),
        condition: m.condition || '正常',
        qr_code: m.qr_code || '',
        location: m.location || '',
        cabinet_id: m.cabinet_id || '',
        cabinet_label: cabLabel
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
    patch['form.' + field] = e.detail.value
    this.setData(patch)
  },

  onConditionPick(e) {
    this.setData({ 'form.condition': this.data.conditionLabels[Number(e.detail.value)] || '正常' })
  },

  onCabinetPick(e) {
    const i = Number(e.detail.value)
    const ids = this.data.cabIds || []
    const labels = this.data.cabLabels || []
    this.setData({
      'form.cabinet_id': ids[i] || '',
      'form.cabinet_label': labels[i] || '不绑定板块'
    })
  },

  submitEdit() {
    const f = this.data.form
    const name = (f.name || '').trim()
    if (!name) {
      wx.showToast({ title: '物资名称不能为空', icon: 'none' })
      return
    }
    const stock = parseInt(f.total_stock, 10)
    if (isNaN(stock) || stock < 0) {
      wx.showToast({ title: '请输入正确的库存数量', icon: 'none' })
      return
    }
    if (this.data.saving) return
    this.setData({ saving: true })
    request({
      url: '/api/materials/' + this.data.id,
      method: 'PUT',
      data: {
        name,
        spec: (f.spec || '').trim(),
        unit: (f.unit || '个').trim() || '个',
        condition: f.condition || '正常',
        total_stock: stock,
        qr_code: (f.qr_code || '').trim(),
        location: (f.location || '').trim(),
        cabinet_id: f.cabinet_id || ''
      }
    }).then(() => {
      this.setData({ saving: false, showEdit: false })
      wx.showToast({ title: '已保存', icon: 'success' })
      this.loadDetail()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  onDelete() {
    const m = this.data.material
    wx.showModal({
      title: '删除物资',
      content: '将删除「' + ((m && m.name) || '') + '」及其领用记录，且不可恢复。确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/materials/' + this.data.id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          setTimeout(() => wx.navigateBack(), 600)
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  noop() {}
})
