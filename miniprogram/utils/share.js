// 统一分享配置：各页面 onShareAppMessage / onShareTimeline 直接调用
// 用法：
//   const { sharePage, timelinePage } = require('../../utils/share')
//   onShareAppMessage() { return sharePage({ title: '…', path: '/pages/xxx/xxx' }) }
//   onShareTimeline()   { return timelinePage({ title: '…' }) }

const DEFAULT_TITLE = '志记助手 · 城治学生会数字化工具'
const DEFAULT_PATH = '/pages/workbench/workbench'
const DEFAULT_IMG = '/images/logo.png'

function sharePage(opts) {
  const o = opts || {}
  return {
    title: o.title || DEFAULT_TITLE,
    path: o.path || DEFAULT_PATH,
    imageUrl: o.imageUrl || DEFAULT_IMG
  }
}

function timelinePage(opts) {
  const o = opts || {}
  return {
    title: o.title || DEFAULT_TITLE,
    query: o.query || '',
    imageUrl: o.imageUrl || DEFAULT_IMG
  }
}

module.exports = { sharePage, timelinePage, DEFAULT_TITLE, DEFAULT_PATH, DEFAULT_IMG }
