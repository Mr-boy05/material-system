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
    busy: false
  },

  onLoad(options) {
    const id = options.id
    if (!id) {
      wx.showToast({ title: '缺少物资编号', icon: 'none' })
      return
    }
    this.setData({ id })
    this.loadDetail()
    this.loadMyBorrowed()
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
  }
})
