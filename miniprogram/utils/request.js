const { BASE_URL } = require('../config')

function buildHeader(auth) {
  const header = { 'Content-Type': 'application/json' }
  if (auth) {
    const token = wx.getStorageSync('token')
    if (token) header['Authorization'] = 'Bearer ' + token
  }
  return header
}

function request(options) {
  const { url, method = 'GET', data = {}, auth = true } = options
  return new Promise((resolve, reject) => {
    wx.request({
      url: BASE_URL + url,
      method,
      data,
      header: buildHeader(auth),
      timeout: 15000,
      success(res) {
        if (res.statusCode === 401) {
          wx.clearStorageSync()
          wx.reLaunch({ url: '/pages/login/login' })
          reject({ message: '登录已过期，请重新登录' })
          return
        }
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data)
        } else {
          const detail = res.data && res.data.detail
          reject({ message: typeof detail === 'string' ? detail : '请求失败（' + res.statusCode + '）' })
        }
      },
      fail(err) {
        reject({ message: '网络连接失败，请检查网络后重试' })
      }
    })
  })
}

function uploadFile(filePath, options) {
  const { url = '/api/upload', name = 'file', formData = {} } = options || {}
  const token = wx.getStorageSync('token')
  return new Promise((resolve, reject) => {
    wx.uploadFile({
      url: BASE_URL + url,
      filePath,
      name,
      formData,
      header: token ? { Authorization: 'Bearer ' + token } : {},
      success(res) {
        if (res.statusCode === 401) {
          wx.clearStorageSync()
          wx.reLaunch({ url: '/pages/login/login' })
          reject({ message: '登录已过期，请重新登录' })
          return
        }
        try {
          const data = JSON.parse(res.data)
          if (res.statusCode >= 200 && res.statusCode < 300) resolve(data)
          else reject({ message: data.detail || '上传失败' })
        } catch (e) {
          reject({ message: '上传返回解析失败' })
        }
      },
      fail() {
        reject({ message: '文件上传失败，请检查网络' })
      }
    })
  })
}

module.exports = { request, uploadFile, BASE_URL }
