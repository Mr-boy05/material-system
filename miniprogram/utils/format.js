const { BASE_URL } = require('../config')

// 拼接完整图片地址：/uploads/xxx -> BASE + /thumb/xxx（缩略图），其它相对路径补 BASE
function thumbUrl(u) {
  if (!u) return ''
  if (/^https?:\/\//.test(u)) return u
  const m = /^\/uploads\/([^\/]+)$/.exec(u)
  if (m) return BASE_URL + '/thumb/' + encodeURIComponent(m[1])
  return BASE_URL + u
}

function fullUrl(u) {
  if (!u) return ''
  if (/^https?:\/\//.test(u)) return u
  return BASE_URL + u
}

// 物资位置展示：优先柜子板块，其次多位置，最后主位置文本
function locationText(m) {
  if (m && m.cabinet && m.cabinet.room) {
    const cat = m.cabinet.category ? '（' + m.cabinet.category + '）' : ''
    return m.cabinet.room + ' · ' + m.cabinet.label + cat
  }
  if (m && m.locations && m.locations.length) {
    return m.locations.map(l => l.location).filter(Boolean).join('、')
  }
  return (m && m.location) || '未设置位置'
}

function statusText(tx) {
  if (!tx) return ''
  if (tx.status === 'active') return '未归还'
  if (tx.need_return === 0 || tx.need_return === false) return '已发放'
  return '已归还'
}

function statusClass(tx) {
  if (!tx) return 'st-done'
  if (tx.status === 'active') return 'st-active'
  if (tx.need_return === 0 || tx.need_return === false) return 'st-issued'
  return 'st-done'
}

function formatTime(s) {
  if (!s) return '-'
  return String(s).replace('T', ' ').slice(0, 16)
}

module.exports = { thumbUrl, fullUrl, locationText, statusText, statusClass, formatTime }
