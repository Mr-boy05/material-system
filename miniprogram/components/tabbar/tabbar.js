Component({
  properties: {
    active: { type: String, value: '' }
  },
  data: {
    activeIndex: 0,
    tabs: [
      { key: 'portal', label: '门户页', icon: '🌐', path: 'pages/portal/portal' },
      { key: 'workbench', label: '工作台', icon: '🏠', path: 'pages/workbench/workbench' },
      { key: 'home', label: '物资', icon: '📦', path: 'pages/home/home' },
      { key: 'records', label: '记录', icon: '📋', path: 'pages/records/records' },
      { key: 'profile', label: '我的', icon: '👤', path: 'pages/profile/profile' }
    ]
  },
  observers: {
    'active, tabs': function (active, tabs) {
      const list = tabs || []
      let i = 0
      for (let k = 0; k < list.length; k++) {
        if (list[k].key === active) { i = k; break }
      }
      if (i !== this.data.activeIndex) this.setData({ activeIndex: i })
    }
  },
  lifetimes: {
    attached() {
      const u = wx.getStorageSync('userInfo') || {}
      // 学委只保留 工作台 / 我的
      if (u.role === 'class_admin') {
        this.setData({
          tabs: this.data.tabs.filter(function (t) {
            return t.key === 'portal' || t.key === 'workbench' || t.key === 'profile'
          })
        })
      }
    }
  },
  methods: {
    onSwitch(e) {
      const { key, path } = e.currentTarget.dataset
      if (key === this.properties.active) return
      wx.redirectTo({
        url: '/' + path,
        fail: () => wx.reLaunch({ url: '/' + path })
      })
    }
  }
})
