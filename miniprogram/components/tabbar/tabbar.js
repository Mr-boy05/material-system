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
  methods: {
    onSwitch(e) {
      const { key, path } = e.currentTarget.dataset
      if (key === this.properties.active) return
      wx.reLaunch({ url: '/' + path })
    }
  }
})