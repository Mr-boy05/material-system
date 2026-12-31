Component({
  properties: {
    active: { type: String, value: '' }
  },
  data: {
    activeIndex: 0,
    tabs: [
      { key: 'portal', label: '首页', icon: '🏠', path: 'pages/portal/portal' },
      { key: 'workbench', label: '工作台', icon: '💼', path: 'pages/workbench/workbench' },
      { key: 'home', label: '物资', icon: '📦', path: 'pages/home/home' },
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
  methods: {
    onSwitch(e) {
      const { key, path, label } = e.currentTarget.dataset
      if (key === this.properties.active) return
      if (key !== 'portal' && !wx.getStorageSync('token')) {
        wx.showModal({
          title: '请先登录',
          content: '「' + (label || '该板块') + '」仅对登录用户开放，登录后即可直接进入。',
          confirmText: '去登录',
          cancelText: '继续浏览',
          success: r => {
            if (r.confirm) {
              wx.reLaunch({
                url: '/pages/login/login?target=' + encodeURIComponent(key),
                fail: () => wx.redirectTo({ url: '/pages/login/login?target=' + key })
              })
            }
          }
        })
        return
      }
      wx.redirectTo({
        url: '/' + path,
        fail: () => wx.reLaunch({ url: '/' + path })
      })
    }
  }
})
