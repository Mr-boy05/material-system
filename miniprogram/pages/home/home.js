const { sharePage, timelinePage } = require('../../utils/share')
const { request, uploadFile, BASE_URL } = require('../../utils/request')
const { thumbUrl, locationText, statusText, statusClass, formatTime } = require('../../utils/format')

const CONDITIONS = ['全新', '正常', '损坏']

Page({
  data: {
    keyword: '',
    rooms: [],
    cabinets: [],
    filteredCabinets: [],
    roomFilter: '',
    cabinetFilter: '',
    rawList: [],
    list: [],
    loading: false,
    mainTab: 'list',
    recList: [],
    recLoading: false,
    recTab: 'mine',

    isAdmin: false,
    showForm: false,
    saving: false,
    conditionLabels: CONDITIONS,
    cabLabels: [],
    cabIds: [],
    form: {
      name: '',
      spec: '',
      unit: '个',
      total_stock: '',
      condition: '正常',
      cabinet_id: '',
      cabinet_label: '不绑定板块',
      location: '',
      qr_code: '',
      image: ''
    },
    imgPreview: '',
    uploading: false,

    /* 液态玻璃跟手高光 */
    searchHl: '',
    fabHl: ''
  },

  onLoad(options) {
    if (options && options.tab === 'records') this.setData({ mainTab: 'records' })
  },

  noop() {},

  /* ---- 跟手高光：--hx/--hy 直接写进元素的 style ---- */
  glassStart(e) {
    const key = e.currentTarget.dataset.gl
    const id = e.currentTarget.id
    if (!key || !id) return
    this.createSelectorQuery().select('#' + id).boundingClientRect(r => {
      if (!r) return
      this._glRect = this._glRect || {}
      this._glRect[key] = r
      this.glassMove(e)
    }).exec()
  },

  glassMove(e) {
    const key = e.currentTarget.dataset.gl
    const r = this._glRect && this._glRect[key]
    const t = e.touches && e.touches[0]
    if (!r || !t || !key) return
    const now = Date.now()
    this._glTick = this._glTick || {}
    if (this._glTick[key] && now - this._glTick[key] < 50) return
    this._glTick[key] = now
    const x = Math.max(0, Math.min(100, ((t.clientX - r.left) / r.width) * 100))
    const y = Math.max(0, Math.min(100, ((t.clientY - r.top) / r.height) * 100))
    this.setData({ [key]: `--hx:${x.toFixed(0)}%;--hy:${y.toFixed(0)}%;` })
  },

  glassEnd(e) {
    const key = e.currentTarget.dataset.gl
    if (this._glRect && key) this._glRect[key] = null
    if (key) this.setData({ [key]: '' })
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({ isAdmin: info.role === 'admin' })
    this.loadCabinets()
    this.loadList()
    if (this.data.mainTab === 'records') this.loadRecList()
  },

  loadCabinets() {
    return request({ url: '/api/cabinets' }).then(cabs => {
      const cabinets = Array.isArray(cabs) ? cabs : []
      const rooms = [...new Set(cabinets.map(c => c.room).filter(Boolean))].sort((a, b) =>
        String(a).localeCompare(String(b), 'zh-CN')
      )
      const cabLabels = ['不绑定板块'].concat(
        cabinets.map(c => c.room + ' · ' + c.label + (c.category ? '（' + c.category + '）' : ''))
      )
      const cabIds = [''].concat(cabinets.map(c => c.id))
      this.setData({ cabinets, rooms, cabLabels, cabIds })
      this.refreshCabinetOptions()
    }).catch(() => {})
  },

  refreshCabinetOptions() {
    const { cabinets, roomFilter } = this.data
    const filteredCabinets = roomFilter
      ? cabinets.filter(c => c.room === roomFilter)
      : cabinets
    this.setData({ filteredCabinets })
  },

  loadList() {
    this.setData({ loading: true })
    return request({ url: '/api/materials' }).then(list => {
      const rawList = Array.isArray(list) ? list : []
      this.setData({ rawList })
      this.renderFiltered()
    }).catch(err => {
      wx.showToast({ title: err.message, icon: 'none' })
    }).finally(() => {
      this.setData({ loading: false })
    })
  },

  onKeyword(e) {
    this.setData({ keyword: e.detail.value })
    this.renderFiltered()
  },

  onRoomTap(e) {
    const room = e.currentTarget.dataset.room
    const next = this.data.roomFilter === room ? '' : room
    this.setData({ roomFilter: next, cabinetFilter: '' })
    this.refreshCabinetOptions()
    this.renderFiltered()
  },

  onCabinetTap(e) {
    const id = e.currentTarget.dataset.id
    const next = this.data.cabinetFilter === id ? '' : id
    this.setData({ cabinetFilter: next })
    this.renderFiltered()
  },

  renderFiltered() {
    const { rawList, keyword, roomFilter, cabinetFilter } = this.data
    const kw = keyword.trim().toLowerCase()
    const list = rawList.filter(m => {
      if (cabinetFilter && m.cabinet_id !== cabinetFilter) return false
      if (roomFilter) {
        const cabRoom = m.cabinet && m.cabinet.room
        const loc = m.location || ''
        if (cabRoom !== roomFilter && loc.indexOf(roomFilter) === -1) return false
      }
      if (kw) {
        const hay = [m.name, m.qr_code, m.spec, m.location, m.operator]
          .filter(Boolean).join(' ').toLowerCase()
        if (hay.indexOf(kw) === -1) return false
      }
      return true
    }).map(m => ({
      ...m,
      img: thumbUrl(m.image),
      loc: locationText(m)
    }))
    this.setData({ list })
  },

  onOpenDetail(e) {
    const id = e.currentTarget.dataset.id
    // 记录缩略图在屏幕上的位置与尺寸，交给详情页做共享元素转场（一镜到底）
    const q = wx.createSelectorQuery()
    q.select('#thumb-' + id).boundingClientRect()
    q.exec(res => {
      const r = res && res[0]
      if (r && r.width) {
        wx.setStorageSync('cz_transit', {
          id: id,
          left: r.left,
          top: r.top,
          width: r.width,
          height: r.height,
          t: Date.now()
        })
      }
      wx.navigateTo({ url: '/pages/detail/detail?id=' + id })
    })
  },

  onCabinets() {
    wx.navigateTo({ url: '/pages/cabinets/cabinets' })
  },

  onScan() {
    wx.scanCode({
      onlyFromCamera: false,
      success: res => {
        const code = (res.result || '').trim()
        if (!code) return
        request({ url: '/api/materials/by-qr/' + encodeURIComponent(code) }).then(m => {
          wx.navigateTo({ url: '/pages/detail/detail?id=' + m.id })
        }).catch(err => {
          wx.showToast({ title: err.message || '未找到该物资', icon: 'none' })
        })
      },
      fail: () => {}
    })
  },

  onPullDownRefresh() {
    const p = this.data.mainTab === 'records'
      ? this.loadRecList()
      : Promise.all([this.loadCabinets(), this.loadList()])
    Promise.resolve(p).finally(() => {
      wx.stopPullDownRefresh()
    })
  },

  onMainTab(e) {
    const mt = e.currentTarget.dataset.mt
    if (!mt || mt === this.data.mainTab) return
    this.setData({ mainTab: mt })
    if (mt === 'records') this.loadRecList()
  },

  onRecTab(e) {
    const tab = e.currentTarget.dataset.tab
    if (!tab || tab === this.data.recTab) return
    this.setData({ recTab: tab, recList: [] })
    this.loadRecList()
  },

  recDecorate(t) {
    return {
      ...t,
      img: thumbUrl(t.material_image),
      statusText: statusText(t),
      statusClass: statusClass(t),
      borrowTime: formatTime(t.borrowed_at),
      returnTime: formatTime(t.returned_at || t.return_time)
    }
  },

  loadRecList() {
    this.setData({ recLoading: true })
    const url = (this.data.recTab === 'all' && this.data.isAdmin) ? '/api/transactions' : '/api/my-transactions'
    return request({ url }).then(list => {
      const rows = (Array.isArray(list) ? list : []).map(t => this.recDecorate(t))
      this.setData({ recList: rows })
    }).catch(err => {
      wx.showToast({ title: (err && err.message) || '记录加载失败', icon: 'none' })
    }).finally(() => {
      this.setData({ recLoading: false })
    })
  },

  onPreviewRecImage(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.previewImage({ urls: [url] })
  },

  onDeleteRec(e) {
    const id = e.currentTarget.dataset.id
    const name = e.currentTarget.dataset.name
    wx.showModal({
      title: '删除记录',
      content: '将删除「' + name + '」的这条领用记录，库存不会自动回滚。确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/transactions/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.loadRecList()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  // ---------- 新增物资 ----------
  chooseImage() {
    if (this.data.uploading) return
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sourceType: ['camera', 'album'],
      sizeType: ['compressed'],
      success: res => {
        const f = (res.tempFiles || [])[0]
        if (!f) return
        this.setData({ uploading: true })
        wx.showLoading({ title: '上传中…', mask: true })
        uploadFile(f.tempFilePath, { url: '/api/upload', name: 'file' }).then(data => {
          wx.hideLoading()
          const url = (data && (data.url || data.image || data.path)) || ''
          this.setData({
            uploading: false,
            'form.image': url,
            imgPreview: url ? (String(url).indexOf('http') === 0 ? url : BASE_URL + url) : ''
          })
        }).catch(err => {
          wx.hideLoading()
          this.setData({ uploading: false })
          wx.showToast({ title: (err && err.message) || '上传失败', icon: 'none' })
        })
      }
    })
  },

  clearImage() {
    this.setData({ 'form.image': '', imgPreview: '' })
  },

  onPreviewFormImage() {
    if (this.data.imgPreview) wx.previewImage({ urls: [this.data.imgPreview] })
  },

  openAdd() {
    this.setData({
      showForm: true,
      imgPreview: '',
      form: {
        name: '',
        spec: '',
        unit: '个',
        total_stock: '',
        condition: '正常',
        cabinet_id: '',
        cabinet_label: '不绑定板块',
        location: '',
        qr_code: '',
        image: ''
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

  onConditionPick(e) {
    this.setData({ 'form.condition': CONDITIONS[Number(e.detail.value)] || '正常' })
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

  submit() {
    const f = this.data.form
    const name = (f.name || '').trim()
    if (!name) {
      wx.showToast({ title: '请输入物资名称', icon: 'none' })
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
      url: '/api/materials',
      method: 'POST',
      data: {
        name,
        spec: (f.spec || '').trim(),
        unit: (f.unit || '个').trim() || '个',
        total_stock: stock,
        condition: f.condition || '正常',
        cabinet_id: f.cabinet_id || '',
        location: (f.location || '').trim(),
        qr_code: (f.qr_code || '').trim(),
        image: f.image || '',
        locations: []
      }
    }).then(res => {
      this.setData({ saving: false, showForm: false })
      wx.showModal({
        title: '添加成功',
        content: '物资编号：' + ((res && res.qr_code) || '系统已生成'),
        showCancel: false
      })
      this.loadList()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '添加失败', icon: 'none' })
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '物资库 · 志记助手', path: '/pages/home/home' })
  },

  onShareTimeline() {
    return timelinePage({ title: '物资库 · 志记助手' })
  }
})