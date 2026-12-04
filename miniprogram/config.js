// 后端接口地址
// 线上：https://firsturl.top （需已在后台配置 request/uploadFile 合法域名）
// 模拟器联调：http://127.0.0.1:8000 （开发者工具需勾选「不校验合法域名、web-view、TLS、HTTPS 证书」）
// 手机真机联调：改为电脑局域网地址，如 http://192.168.43.6:8000
//   1) 手机与电脑连同一个 WiFi（或电脑开热点、手机连该热点）
//   2) 电脑执行 ipconfig 看「无线局域网适配器 WLAN」的 IPv4 地址
//   3) 手机浏览器先访问 http://<该IP>:8000/api/version 能出 JSON，再在小程序里登录
module.exports = {
  BASE_URL: 'http://127.0.0.1:8000'
}
