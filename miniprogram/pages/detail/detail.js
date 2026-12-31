const { request, uploadFile } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')
const { thumbUrl, locationText, fullUrl } = require('../../utils/format')

// 共享元素转场曲线
// t-spring 灵动：轻微过冲，落点带弹性（对应 interpolatingSpring(0, 1.4, 200, 20)）
// t-mid    适中：默认，最接近系统 springMotion
// t-soft   优雅：缓入缓出、无过冲（对应 interpolatingSpring(0, 0.5, 167, 30)）
// 改这一行即可整体切换三种风格。
const TRANSIT_CURVE = 't-mid'
const TRANSIT_MAX_AGE = 3000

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

    transitCls: '',
    transitVars: '',

    qrDataUrl: '',
    showQr: false,
    savingQr: false,

    isAdmin: false,
    showEdit: false,
    saving: false,
    uploadingImg: false,
    editImgPreview: '',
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
      cabinet_label: '不绑定板块',
      image: '',
      remark: ''
    }
  },

  onUnload() {
    if (this._transitTimer) clearTimeout(this._transitTimer)
  },

  onLoad(options) {
    const id = options.id
    if (!id) {
      wx.showToast({ title: '缺少物资编号', icon: 'none' })
      return
    }
    // 取走列表页留下的缩略图坐标（一次性，校验 id 与时效）
    const transit = wx.getStorageSync('cz_transit')
    wx.removeStorageSync('cz_transit')
    if (transit && transit.id === id && Date.now() - transit.t < TRANSIT_MAX_AGE) {
      this._transit = transit
    }

    const info = wx.getStorageSync('userInfo') || {}
    this.setData({ id, isAdmin: info.role === 'admin', noHeroAnim: !!this._transit })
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
      }, () => { this.playTransit(); this.loadQr() })
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 把详情主图从列表缩略图的位置/尺寸，还原到它自己的位置/尺寸
  playTransit() {
    const t = this._transit
    if (!t) return
    this._transit = null
    const q = wx.createSelectorQuery()
    q.select('#hero-img').boundingClientRect()
    q.exec(res => {
      const r = res && res[0]
      if (!r || !r.width || !r.height) return
      const s = t.width / r.width
      const tx = (t.left + t.width / 2) - (r.left + r.width / 2)
      const ty = (t.top + t.height / 2) - (r.top + r.height / 2)
      // 尺寸或位移异常时不播，避免突兀
      if (!(s > 0.2 && s < 3)) return
      if (Math.abs(tx) > 900 || Math.abs(ty) > 1400) return
      this.setData({
        transitVars: '--tx:' + tx.toFixed(1) + 'px; --ty:' + ty.toFixed(1) + 'px; --s:' + s.toFixed(3) + ';',
        transitCls: TRANSIT_CURVE
      })
      // 兜底：页面被切走等情况下 animationend 可能不触发
      this._transitTimer = setTimeout(() => this.onTransitEnd(), 900)
    })
  },

  onTransitEnd() {
    if (this._transitTimer) {
      clearTimeout(this._transitTimer)
      this._transitTimer = null
    }
    if (!this.data.transitCls) return
    this.setData({ transitCls: '', transitVars: '' })
  },

  // 二维码由后端按编号生成，返回 base64，避免 <image> 无法带登录凭证
  loadQr() {
    if (this.data.qrDataUrl) return
    request({ url: '/api/materials/' + this.data.id + '/qrcode' }).then(res => {
      if (res && res.data_url) this.setData({ qrDataUrl: res.data_url })
    }).catch(() => {
      // 生成失败不影响详情页，入口自动隐藏
    })
  },

  onShowQr() {
    if (!this.data.qrDataUrl) return
    this.setData({ showQr: true })
  },

  closeQr() {
    this.setData({ showQr: false })
  },

  onSaveQr() {
    if (this.data.savingQr) return
    const dataUrl = this.data.qrDataUrl || ''
    const i = dataUrl.indexOf('base64,')
    if (i < 0) {
      wx.showToast({ title: '二维码未生成', icon: 'none' })
      return
    }
    const b64 = dataUrl.slice(i + 7)
    const path = wx.env.USER_DATA_PATH + '/qr_' + this.data.id + '.png'
    this.setData({ savingQr: true })
    wx.getFileSystemManager().writeFile({
      filePath: path,
      data: b64,
      encoding: 'base64',
      success: () => {
        wx.saveImageToPhotosAlbum({
          filePath: path,
          success: () => wx.showToast({ title: '已保存到相册' }),
          fail: err => {
            const msg = (err && err.errMsg) || ''
            if (msg.indexOf('auth') >= 0 || msg.indexOf('deny') >= 0) {
              wx.showModal({
                title: '需要相册权限',
                content: '保存二维码需要「保存到相册」权限，请在设置中开启',
                confirmText: '去设置',
                success: r => { if (r.confirm) wx.openSetting() }
              })
            } else {
              wx.showToast({ title: '保存失败', icon: 'none' })
            }
          },
          complete: () => this.setData({ savingQr: false })
        })
      },
      fail: () => {
        this.setData({ savingQr: false })
        wx.showToast({ title: '保存失败', icon: 'none' })
      }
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
        cabinet_label: cabLabel,
        image: m.image || '',
        remark: m.remark || ''
      },
      editImgPreview: fullUrl(m.image || ''),
      uploadingImg: false
    })
  },

  closeEdit() {
    if (this.data.saving || this.data.uploadingImg) return
    this.setData({ showEdit: false })
  },

  // 选择物资图片（拍照 / 相册，微信端先压缩再上传，服务端还会二次压缩）
  chooseEditImage() {
    if (this.data.uploadingImg) return
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sourceType: ['camera', 'album'],
      sizeType: ['compressed'],
      success: res => {
        const f = (res.tempFiles || [])[0]
        if (!f || !f.tempFilePath) return
        this.setData({ uploadingImg: true })
        uploadFile(f.tempFilePath, { url: '/api/upload', name: 'file' }).then(data => {
          const url = (data && (data.url || data.image || data.path)) || ''
          this.setData({
            uploadingImg: false,
            'form.image': url,
            editImgPreview: fullUrl(url)
          })
          wx.showToast({ title: '图片已上传，保存后生效', icon: 'none' })
        }).catch(err => {
          this.setData({ uploadingImg: false })
          wx.showToast({ title: (err && err.message) || '图片上传失败', icon: 'none' })
        })
      }
    })
  },

  removeEditImage() {
    if (this.data.uploadingImg) return
    this.setData({ 'form.image': '', editImgPreview: '' })
  },

  previewEditImage() {
    if (this.data.editImgPreview) wx.previewImage({ urls: [this.data.editImgPreview] })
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
    if (this.data.uploadingImg) {
      wx.showToast({ title: '图片上传中，请稍候', icon: 'none' })
      return
    }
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
        cabinet_id: f.cabinet_id || '',
        image: f.image || '',
        remark: (f.remark || '').trim()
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

  noop() {},

  onShareAppMessage() {
    return sharePage({ title: '志记助手 · 城治学生会数字化工具', path: '/pages/workbench/workbench' })
  },

  onShareTimeline() {
    return timelinePage({ title: '物资详情 · 志记助手' })
  }
})
