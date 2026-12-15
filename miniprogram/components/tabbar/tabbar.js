Component({
  properties: {
    active: { type: String, value: '' }
  },
  data: {
    tabs: [
      { key: 'workbench', label: '工作台', icon: '🏠', path: 'pages/workbench/workbench' },
      { key: 'home', label: '物资', icon: '📦', path: 'pages/home/home' },
      { key: 'records', label: '记录', icon: '📋', path: 'pages/records/records' },
      { key: 'profile', label: '我的', icon: '👤', path: 'pages/profile/profile' }
    ]
  },
  lifetimes: {
    attached() {
      const u = wx.getStorageSync('userInfo') || {}
      // 学委只保留 工作台 / 我的
      if (u.role === 'class_admin') {
        this.setData({
          tabs: this.data.tabs.filter(function (t) {
            return t.key === 'workbench' || t.key === 'profile'
          })
        })
      }
    }
  },
  methods: {
    onSwitch(e) {
      const { key, path } = e.currentTarget.dataset
      if (key === this.properties.active) return
      wx.reLaunch({ url: '/' + path })
    }
  }
})