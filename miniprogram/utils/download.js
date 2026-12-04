// 统一下载工具：带进度遮罩 + Promise
// 页面 wxml 需要放一个 <view class="dl-mask" wx:if="{{dlShow}}"> 节点（样式在 app.wxss）

function fmtSize(bytes) {
  if (!bytes || bytes < 0) return ''
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(0) + ' KB'
  return (bytes / 1024 / 1024).toFixed(1) + ' MB'
}

// 打开遮罩
function show(page, opts) {
  const o = opts || {}
  page.setData({
    dlShow: true,
    dlPct: 0,
    dlTitle: o.title || '正在下载',
    dlName: o.name || '',
    dlSub: ''
  })
}

// 更新百分比
function update(page, pct, sub) {
  const p = Math.max(0, Math.min(100, Math.round(pct || 0)))
  const d = { dlPct: p }
  if (typeof sub === 'string') d.dlSub = sub
  page.setData(d)
}

// 关闭遮罩
function hide(page) {
  page.setData({ dlShow: false })
}

// 带进度的下载，返回 Promise<res>
function download(page, opts) {
  const o = opts || {}
  return new Promise((resolve, reject) => {
    const task = wx.downloadFile({
      url: o.url,
      header: o.header || {},
      filePath: o.filePath,
      timeout: o.timeout || 60000,
      success: res => {
        if (res.statusCode === 200) {
          resolve(res)
        } else {
          const err = new Error('HTTP ' + res.statusCode)
          err.statusCode = res.statusCode
          err.res = res
          reject(err)
        }
      },
      fail: err => reject(err || new Error('网络异常'))
    })
    if (task && typeof task.onProgressUpdate === 'function' && page) {
      task.onProgressUpdate(r => {
        let sub = ''
        const total = r.totalBytesExpectedToWrite
        if (total > 0) sub = fmtSize(r.totalBytesWritten) + ' / ' + fmtSize(total)
        update(page, r.progress, sub)
      })
    }
  })
}

// 小程序 openDocument 支持的格式
const SUPPORTED = { doc: 1, docx: 1, xls: 1, xlsx: 1, ppt: 1, pptx: 1, pdf: 1 }

function extOf(name) {
  const seg = String(name || '').split('.')
  return seg.length > 1 ? seg.pop().toLowerCase() : ''
}

// 打开文件；打不开时回调 onFail
function open(filePath, fileName, onFail) {
  const ext = extOf(fileName)
  if (!SUPPORTED[ext]) {
    if (onFail) onFail()
    return
  }
  wx.openDocument({
    filePath,
    fileType: ext,
    showMenu: true,
    fail: () => {
      if (onFail) onFail()
    }
  })
}

// 兜底：把文件转发到微信聊天，用户可在聊天里用其他应用打开或另存
function share(filePath, fileName) {
  wx.showModal({
    title: '无法直接预览',
    content: '「' + (fileName || '文件') + '」这种格式小程序打不开。可以点「转发文件」，发给文件传输助手或自己，再在聊天里用手机上的应用打开。',
    confirmText: '转发文件',
    cancelText: '知道了',
    success: r => {
      if (!r.confirm) return
      if (typeof wx.shareFileMessage !== 'function') {
        wx.showModal({
          title: '当前微信版本过低',
          content: '转发文件需要微信 8.0 以上版本，请升级后重试。',
          showCancel: false
        })
        return
      }
      wx.shareFileMessage({
        filePath,
        fileName: fileName || '',
        fail: err => {
          const m = (err && err.errMsg) || ''
          if (m.indexOf('cancel') >= 0) return
          wx.showToast({ title: '转发失败，请重试', icon: 'none' })
        }
      })
    }
  })
}

module.exports = { fmtSize, show, update, hide, download, extOf, open, share }