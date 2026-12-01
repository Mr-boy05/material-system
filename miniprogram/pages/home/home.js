const { request } = require('../../utils/request')
const { thumbUrl, locationText } = require('../../utils/format')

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
    loading: false
  },

  onShow() {
    if (!wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.loadCabinets()
    this.loadList()
  },

  loadCabinets() {
    return request({ url: '/api/cabinets' }).then(cabs => {
      const cabinets = Array.isArray(cabs) ? cabs : []
      const rooms = [...new Set(cabinets.map(c => c.room).filter(Boolean))].sort((a, b) =>
        String(a).localeCompare(String(b), 'zh-CN')
      )
      this.setData({ cabinets, rooms })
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
    wx.navigateTo({ url: '/pages/detail/detail?id=' + id })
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
    Promise.all([this.loadCabinets(), this.loadList()]).finally(() => {
      wx.stopPullDownRefresh()
    })
  }
})
