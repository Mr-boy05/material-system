const { sharePage, timelinePage } = require('../../utils/share')
const { request, uploadFile, BASE_URL } = require('../../utils/request')
const dl = require('../../utils/download')

function fmtSize(n) {
  const b = Number(n) || 0
  if (b < 1024) return b + ' B'
  if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB'
  return (b / 1024 / 1024).toFixed(1) + ' MB'
}

function fileIcon(type, name) {
  const t = String(type || name || '').toLowerCase()
  if (/pdf/.test(t)) return '📕'
  if (/doc/.test(t)) return '📘'
  if (/xls|csv/.test(t)) return '📗'
  if (/ppt/.test(t)) return '📙'
  if (/zip|rar|7z/.test(t)) return '🗜️'
  if (/png|jpg|jpeg|gif|webp/.test(t)) return '🖼️'
  return '📄'
}

Page({
  data: {
    loading: true,
    files: [],
    all: [],
    cats: ['全部'],
    cat: '全部',
    downloading: '',
    isAdmin: false,
    showForm: false,
    saving: false,
    picked: null,
    form: { title: '', category: '', description: '' }
  },

  noop() {},

  onLoad() {
    const token = wx.getStorageSync('token')
    const info = wx.getStorageSync('userInfo') || {}
    this.setData({ isAdmin: !!(token && info.role === 'admin') })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: true })
    const hasToken = !!wx.getStorageSync('token')
    return request(hasToken ? { url: '/api/skills' } : { url: '/api/public/skills', auth: false }).then(res => {
      const list = (res || []).map(f => ({
        id: f.id,
        title: f.title || f.original_name || '未命名文档',
        original_name: f.original_name || '',
        sizeText: fmtSize(f.file_size),
        category: f.category || '未分类',
        description: f.description || '',
        uploader: f.uploader || '',
        created_at: (f.created_at || '').replace('T', ' ').slice(0, 16),
        icon: fileIcon(f.file_type, f.original_name)
      }))
      const catSet = {}
      list.forEach(f => { catSet[f.category] = 1 })
      const cats = ['全部'].concat(Object.keys(catSet))
      const cat = this.data.cat
      const files = cat === '全部' ? list : list.filter(f => f.category === cat)
      this.setData({ all: list, files, cats, loading: false })
    }).catch(err => {
      this.setData({ loading: false })
      wx.showToast({ title: (err && err.message) || '加载失败', icon: 'none' })
    })
  },

  onCat(e) {
    const cat = e.currentTarget.dataset.cat
    const files = cat === '全部' ? this.data.all : this.data.all.filter(f => f.category === cat)
    this.setData({ cat, files })
  },

  onOpen(e) {
    const { id, title, name } = e.currentTarget.dataset
    if (this.data.downloading) return
    const token = wx.getStorageSync('token')
    const fname = name || title || '文档'
    this.setData({ downloading: id })
    dl.show(this, { title: '正在下载文档', name: fname })
    dl.download(this, {
      url: BASE_URL + (token ? '/api/skills/' : '/api/public/skills/') + id + '/download',
      header: token ? { Authorization: 'Bearer ' + token } : {}
    }).then(res => {
      dl.hide(this)
      this.setData({ downloading: '' })
      const p = res.tempFilePath
      dl.open(p, fname, () => dl.share(p, fname))
    }).catch(() => {
      dl.hide(this)
      this.setData({ downloading: '' })
      wx.showToast({ title: '下载失败，请检查网络', icon: 'none' })
    })
  },

  onMore(e) {
    if (!this.data.isAdmin) return
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['删除文档'],
      success: r => {
        if (r.tapIndex === 0) this.onDelete(id)
      }
    })
  },

  onDelete(id) {
    wx.showModal({
      title: '删除文档',
      content: '文件将从服务器永久删除，确定吗？',
      confirmColor: '#e53935',
      success: r => {
        if (!r.confirm) return
        request({ url: '/api/skills/' + id, method: 'DELETE' }).then(() => {
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        }).catch(err => {
          wx.showToast({ title: (err && err.message) || '删除失败', icon: 'none' })
        })
      }
    })
  },

  openUpload() {
    wx.chooseMessageFile({
      count: 1,
      type: 'all',
      success: res => {
        const f = res.tempFiles && res.tempFiles[0]
        if (!f) return
        const name = f.name || '未命名文件'
        const base = name.replace(/\.[^.]+$/, '')
        this.setData({
          showForm: true,
          picked: { path: f.path, name, sizeText: fmtSize(f.size) },
          form: { title: base, category: '', description: '' }
        })
      },
      fail: () => {}
    })
  },

  closeForm() {
    if (this.data.saving) return
    this.setData({ showForm: false, picked: null })
  },

  onInput(e) {
    const field = e.currentTarget.dataset.field
    const patch = {}
    patch['form.' + field] = e.detail.value
    this.setData(patch)
  },

  submit() {
    const p = this.data.picked
    if (!p) {
      wx.showToast({ title: '请先选择文件', icon: 'none' })
      return
    }
    if (this.data.saving) return
    this.setData({ saving: true })
    const f = this.data.form
    uploadFile(p.path, {
      url: '/api/skills/upload',
      name: 'file',
      formData: {
        title: (f.title || '').trim(),
        category: (f.category || '').trim(),
        description: (f.description || '').trim()
      }
    }).then(() => {
      this.setData({ saving: false, showForm: false, picked: null })
      wx.showToast({ title: '上传成功', icon: 'success' })
      this.load()
    }).catch(err => {
      this.setData({ saving: false })
      wx.showToast({ title: (err && err.message) || '上传失败', icon: 'none' })
    })
  },

  onShareAppMessage() {
    return sharePage({ title: '技能文档 · 志记助手', path: '/pages/skills/skills' })
  },

  onShareTimeline() {
    return timelinePage({ title: '技能文档 · 志记助手' })
  }
})