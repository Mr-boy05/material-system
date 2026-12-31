const { request, BASE_URL } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

function fullUrl(u) {
  if (!u) return ''
  return String(u).indexOf('http') === 0 ? u : BASE_URL + u
}

Page({
  data: {
    loading: true,
    loadError: '',
    loggedIn: false,
    statusBarH: 24,
    navBarH: 44,
    navSolid: false,
    activeTab: 'home',
    brand: '城治数字空间',
    brandSub: 'CHENGZHI DIGITAL SPACE',
    ctaText: '进入个人空间',
    heroes: [],
    quick: [],
    moments: [],
    aboutTitle: '',
    aboutH3: '',
    aboutP1: '',
    tags: [],
    qrMini: '',
    qrMp: '',
    qrMiniLabel: '志记助手小程序码',
    qrMpLabel: '微信公众号二维码'
  },

  onLoad() {
    let statusBarH = 24
    try {
      const win = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
      if (win && win.statusBarHeight) statusBarH = win.statusBarHeight
    } catch (e) {}
    this.setData({ statusBarH })
    this.loadPortal()
  },

  onShow() {
    this.setData({ loggedIn: !!wx.getStorageSync('token') })
  },

  onPageScroll(e) {
    const st = (e && e.scrollTop) || 0
    const solid = st > 60
    if (solid !== this.data.navSolid) this.setData({ navSolid: solid })
    const tab = st > 820 ? 'moments' : 'home'
    if (tab !== this.data.activeTab) this.setData({ activeTab: tab })
  },

  onPullDownRefresh() {
    this.loadPortal(true).finally(() => wx.stopPullDownRefresh())
  },

  loadPortal(fromPull) {
    if (!fromPull) this.setData({ loading: true, loadError: '' })
    return request({ url: '/api/public/portal-mini', auth: false }).then(res => {
      const heroes = (res.heroes || []).map(h => ({
        url: fullUrl(h.url),
        title: h.title || '',
        desc: h.desc || '',
        posX: h.pos_x != null ? h.pos_x : 50,
        posY: h.pos_y != null ? h.pos_y : 50
      })).filter(h => h.url)
      const moments = (res.moments || []).map(m => ({
        url: fullUrl(m.url),
        title: m.title || '',
        desc: m.desc || ''
      })).filter(m => m.url)
      this.setData({
        loading: false,
        loadError: '',
        brand: res.brand || '城治数字空间',
        brandSub: res.brand_sub || 'CHENGZHI DIGITAL SPACE',
        ctaText: res.cta_text || '进入个人空间',
        heroes,
        quick: res.quick || [],
        moments,
        aboutTitle: res.about_title || '',
        aboutH3: res.about_h3 || '',
        aboutP1: res.about_p1 || '',
        tags: res.tags || [],
        qrMini: fullUrl(res.qr_mini),
        qrMp: fullUrl(res.qr_mp),
        qrMiniLabel: res.qr_mini_label || '志记助手小程序码',
        qrMpLabel: res.qr_mp_label || '微信公众号二维码'
      })
    }).catch(err => {
      this.setData({ loading: false, loadError: (err && err.message) || '门户内容加载失败' })
    })
  },

  retryLoad() {
    this.loadPortal()
  },

  tabHome() {
    this.setData({ activeTab: 'home' })
    wx.pageScrollTo({ scrollTop: 0, duration: 300 })
  },

  tabMoments() {
    this.setData({ activeTab: 'moments' })
    wx.pageScrollTo({
      selector: '#secMoments',
      duration: 300,
      fail: () => wx.pageScrollTo({ scrollTop: 1200, duration: 300 })
    })
  },

  tabMine() {
    if (wx.getStorageSync('token')) {
      wx.navigateTo({
        url: '/pages/profile/profile',
        fail: () => wx.reLaunch({ url: '/pages/profile/profile' })
      })
    } else {
      wx.navigateTo({
        url: '/pages/login/login?from=mine',
        fail: () => wx.reLaunch({ url: '/pages/login/login?from=mine' })
      })
    }
  },

  goSpace() {
    if (wx.getStorageSync('token')) {
      wx.reLaunch({ url: '/pages/workbench/workbench' })
    } else {
      wx.reLaunch({ url: '/pages/login/login' })
    }
  },

  onQuick(e) {
    const k = e.currentTarget.dataset.key
    if (k === 'skills') wx.navigateTo({ url: '/pages/skills/skills' })
    else if (k === 'tools') wx.navigateTo({ url: '/pages/tools/tools' })
    else if (k === 'zhiji') wx.navigateTo({ url: '/pages/zhiji-guide/zhiji-guide' })
  },

  previewMoment(e) {
    const idx = e.currentTarget.dataset.idx
    const urls = this.data.moments.map(m => m.url)
    if (urls.length) wx.previewImage({ current: urls[idx], urls })
  },

  previewQr(e) {
    const cur = e.currentTarget.dataset.url
    if (cur) wx.previewImage({ current: cur, urls: [cur] })
  },

  onShareAppMessage() {
    return sharePage({ title: '城治数字空间 · 活动风采与公共工具', path: '/pages/portal/portal' })
  },

  onShareTimeline() {
    return timelinePage({ title: '城治数字空间 · 活动风采与公共工具' })
  }
})
