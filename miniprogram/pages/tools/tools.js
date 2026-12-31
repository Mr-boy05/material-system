const { request } = require('../../utils/request')
const { sharePage, timelinePage } = require('../../utils/share')

Page({
  data: {
    loading: true,
    canManage: false,
    links: [],
    showForm: false,
    saving: false,
    editingId: '',
    form: { title: '', url: '', remark: '' }
  },

  noop() {},

  onLoad() {
    this.setData({ canManage: !!wx.getStorageSync('token') })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: true })
    const url = this.data.canManage ? '/api/tool-links' : '/api/public/tool-links'
    return request(this.data.canManage ? { url } : { url, auth: false }).then(res => {
      const links = (res || []).map(x => ({
        id: x.id,
        title: x.title || '未命名工具',
        url: x.url || '',
        remark: x.remark || '',
        created_at: (x.created_at || '').slice(0, 10)
      }))
      this.setData({ links, loading: false })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  onCopy(e) {
    const url = e.currentTarget.dataset.url
    if (!url) return
    wx.setClipboardData({
      data: url,
      success: () => wx.showToast({ title: '链接已复制', icon: 'success' })
    })
  },

  openAdd() {
    this.setData({
      showForm: true,
      editingId: '',
      form: { title: '', url: '', remark: '' }
    })
  },

  openEdit(id) {
    const it = this.data.links.find(x => x.id === id)
    if (!it) return
    this.setData({
      showForm: true,
      editingId: id,
      form: { title: it.title, url: it.url, remark: it.remark }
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

  onMore(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['编辑', '删除'],
      success: r => {
        if (r.tapIndex === 0) this.openEdit(id)
        else this.onDelete(id)
      }
    })
  },

  onDelete(id) {
    wx.showModal({
      title: '删除小工具',
      content: '删除后不可恢复，确定删除吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/tool-links/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  submit() {
    const f = this.data.form
    const title = (f.title || '').trim()
    const url = (f.url || '').trim()
    if (!title) {
      wx.showToast({ title: '请输入工具名称', icon: 'none' })
      return
    }
    if (!/^https?:\/\//.test(url)) {
      wx.showToast({ title: '链接需以 http:// 或 https:// 开头', icon: 'none' })
      return
    }
    if (this.data.saving) return
    this.setData({ saving: true })
    const editing = !!this.data.editingId
    request({
      url: editing ? '/api/tool-links/' + this.data.editingId : '/api/tool-links',
      method: editing ? 'PUT' : 'POST',
      data: { title, url, remark: (f.remark || '').trim() }
    }).then(() => {
      this.setData({ saving: false, showForm: false })
      wx.showToast({ title: editing ? '已保存' : '已添加', icon: 'success' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '小工具集 · 志记助手', path: '/pages/tools/tools' })
  },

  onShareTimeline() {
    return timelinePage({ title: '小工具集 · 志记助手' })
  }
})