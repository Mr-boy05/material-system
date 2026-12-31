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
    heroIdx: 0,
    dynStyle: '',
    dynIcons: {},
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

  onHeroChange(e) {
    const idx = (e && e.detail && typeof e.detail.current === 'number') ? e.detail.current : 0
    this.setData({ heroIdx: idx })
    this.applyHeroTheme(idx)
  },

  applyHeroTheme(idx) {
    const presets = [
      [58, 126, 226], [214, 96, 140], [40, 152, 140],
      [122, 98, 214], [220, 138, 64], [46, 124, 198],
      [192, 84, 110], [64, 146, 206]
    ]
    const self = this
    this._heroToken = (this._heroToken || 0) + 1
    const token = this._heroToken
    const p = presets[(idx || 0) % presets.length]
    this._renderThemeFromRgb(p[0], p[1], p[2])
    const heroes = this.data.heroes || []
    const item = heroes[idx]
    if (!item || !item.url) return
    if (!wx.getImageInfo || !wx.createOffscreenCanvas) return
    wx.getImageInfo({
      src: item.url,
      success(info) {
        if (token !== self._heroToken) return
        try {
          const cv = wx.createOffscreenCanvas({ type: '2d', width: 8, height: 8 })
          if (!cv) return
          const ctx = cv.getContext('2d')
          const img = cv.createImage()
          img.onload = function () {
            if (token !== self._heroToken) return
            try {
              ctx.drawImage(img, 0, 0, 8, 8)
              const d = ctx.getImageData(0, 0, 8, 8).data
              let sr = 0, sg = 0, sb = 0, sw = 0
              for (let k = 0; k < d.length; k += 4) {
                const r = d[k], g = d[k + 1], b = d[k + 2]
                const mx = Math.max(r, g, b), mn = Math.min(r, g, b)
                const sat = mx ? (mx - mn) / mx : 0
                const lum = (mx + mn) / 510
                if (lum < 0.1 || lum > 0.95) continue
                const w = 0.2 + sat * 1.8
                sr += r * w; sg += g * w; sb += b * w; sw += w
              }
              if (!sw) return
              const mix = (a, b, t) => Math.round(a + (b - a) * t)
              const ar = mix(Math.round(sr / sw), p[0], 0.22)
              const ag = mix(Math.round(sg / sw), p[1], 0.22)
              const ab = mix(Math.round(sb / sw), p[2], 0.22)
              self._renderThemeFromRgb(ar, ag, ab)
            } catch (err) {}
          }
          img.src = info.path
        } catch (err) {}
      },
      fail() {}
    })
  },

  _renderThemeFromRgb(r, g, b) {
    const max = Math.max(r, g, b) / 255, min = Math.min(r, g, b) / 255
    const l = (max + min) / 2
    const d = max - min
    let h = 210
    const sRaw = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1))
    if (d > 0) {
      const rn = r / 255, gn = g / 255, bn = b / 255
      if (max === rn) h = ((gn - bn) / d) % 6
      else if (max === gn) h = (bn - rn) / d + 2
      else h = (rn - gn) / d + 4
      h = Math.round(h * 60)
      if (h < 0) h += 360
    }
    let s = Math.round(sRaw * 100)
    s = Math.max(36, Math.min(62, s))
    const accent = 'hsl(' + h + ',' + s + '%,32%)'
    const sub = 'hsl(' + h + ',18%,46%)'
    const pill = 'hsla(' + h + ',' + s + '%,87%,0.72)'
    const bar = 'hsla(' + h + ',' + s + '%,96%,0.76)'
    const glow = 'hsla(' + h + ',' + s + '%,65%,0.24)'
    const halo = 'hsla(' + h + ',' + s + '%,80%,0.12)'
    const iconSoft = 'hsla(' + h + ',58%,93%,0.92)'
    const dotBg = 'linear-gradient(135deg, hsl(' + h + ',' + s + '%,60%), hsl(' + h + ',' + s + '%,44%))'
    const dynStyle = '--dyn-bar-bg:' + bar + ';--dyn-pill-bg:' + pill + ';--dyn-accent:' + accent +
      ';--dyn-sub:' + sub + ';--dyn-glow:' + glow + ';--dyn-halo:' + halo +
      ';--dyn-icon-soft:' + iconSoft + ';--dyn-dot-bg:' + dotBg + ';'
    const hexToRgba = function (hex) { return hex }
    const colHex = function (str) {
      // convert hsl(h,s%,l%) to hex for SVG data URI stroke
      const m = str.match(/([\d.]+)%?[, ]+([\d.]+)%[, ]+([\d.]+)%/)
      let hh = parseFloat(str.split(',')[0].replace(/[^0-9.]/g, '')) / 360
      let ss = s / 100, ll = 0.32
      const m2 = str.match(/,([\d.]+)%/)
      if (m2) ss = parseFloat(m2[1]) / 100
      const q = ll < 0.5 ? ll * (1 + ss) : ll + ss - ll * ss
      const p0 = 2 * ll - q
      const hue2rgb = function (t) {
        if (t < 0) t += 1
        if (t > 1) t -= 1
        if (t < 1 / 6) return p0 + (q - p0) * 6 * t
        if (t < 1 / 2) return q
        if (t < 2 / 3) return p0 + (q - p0) * (2 / 3 - t) * 6
        return p0
      }
      const to2 = function (x) { const v = Math.round(x * 255).toString(16); return v.length < 2 ? '0' + v : v }
      return to2(hue2rgb(hh + 1 / 3)) + to2(hue2rgb(hh)) + to2(hue2rgb(hh - 1 / 3))
    }
    const accentHex = colHex(accent)
    const subHex = colHex(sub)
    const mk = function (kind, col) {
      const body = kind === 'home'
        ? '%3Cpath d=\'M3 10.5L12 3l9 7.5\'/%3E%3Cpath d=\'M5 9.5V21h14V9.5\'/%3E%3Cpath d=\'M9.5 21v-6h5v6\'/%3E'
        : (kind === 'pic'
          ? '%3Crect x=\'3\' y=\'4\' width=\'18\' height=\'16\' rx=\'3\'/%3E%3Ccircle cx=\'9\' cy=\'10\' r=\'2\'/%3E%3Cpath d=\'M21 15.5l-4.5-4.5L6 20\'/%3E'
          : '%3Ccircle cx=\'12\' cy=\'8\' r=\'4\'/%3E%3Cpath d=\'M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7\'/%3E')
      return 'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 24 24\' fill=\'none\' stroke=\'' + col + '\' stroke-width=\'2\' stroke-linecap=\'round\' stroke-linejoin=\'round\'%3E' + body + '%3C/svg%3E")'
    }
    this.setData({
      dynStyle,
      dynIcons: {
        homeOn: mk('home', accentHex), homeOff: mk('home', subHex),
        picOn: mk('pic', accentHex), picOff: mk('pic', subHex),
        mineOff: mk('mine', subHex)
      }
    })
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
      this.applyHeroTheme(this.data.heroIdx || 0)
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
