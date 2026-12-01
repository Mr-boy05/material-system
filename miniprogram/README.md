# 城治团学一站通 · 微信小程序（学生端 MVP）

复用现有 FastAPI 后端，小程序只重写前端页面，PC 网页与 `/m/` 手机网页保留兜底不动。

## 目录结构

```
miniprogram/
├── app.js / app.json / app.wxss      # 全局逻辑、页面注册、全局样式
├── config.js                         # 后端接口地址（线上 / 本地切换）
├── project.config.json               # AppID 与工程配置
├── images/logo.png                   # 登录页头像
├── utils/
│   ├── request.js                    # 请求封装（token、401 跳登录、上传）
│   └── format.js                     # 图片地址、位置文案、状态文案、时间格式化
└── pages/
    ├── login/                        # 登录（含设备已满强制登录兜底）
    ├── home/                         # 物资列表 / 搜索 / 物资室·柜子筛选 / 扫码
    ├── detail/                       # 物资详情 / 分位置库存 / 领用 / 归还
    ├── records/                      # 我的领用归还记录
    └── profile/                      # 个人信息 / 版本 / 退出登录
```

## 导入步骤

1. 先在本机启动后端（端口 8000），本地测试账号 `admin / admin123`；
2. 打开微信开发者工具，选择「导入项目」；
3. 目录选择本文件夹：`E:\物资管理系统\miniprogram`；
4. AppID 已填 `wxe4e7316b4ba6bdfa`，后端服务选「不使用云服务」；
5. 首次调试在「详情 → 本地设置」勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」。

## 接口对照（学生端）

| 页面 | 接口 | 方法 |
|---|---|---|
| 登录 | `/api/login` | POST |
| 物资列表 | `/api/materials` | GET |
| 物资搜索 | 本地按名称/编号/规格/位置过滤 | — |
| 扫码查询 | `/api/materials/by-qr/{qr_code}` | GET |
| 板块（柜子） | `/api/cabinets` | GET |
| 物资详情 | `/api/materials/{id}` | GET |
| 我的未归还数 | `/api/materials/{id}/my-borrowed` | GET |
| 领用 | `/api/borrow` | POST |
| 归还 | `/api/return` | POST |
| 我的记录 | `/api/my-transactions` | GET |
| 版本号 | `/api/version` | GET |
| 退出登录 | `/api/logout` | POST |

## 环境切换

`config.js` 中 `BASE_URL`：

- 本地联调：`http://127.0.0.1:8000`（当前默认，需本机后端在跑 + 工具内勾选不校验域名）；
- 上线前改回：`https://firsturl.top`。

## 上线前必做

1. 先把后端 3.12.30 改动提交并部署到生产（`git pull` + `systemctl restart material-system`）；
2. 后台「开发设置 → 服务器域名」：`request 合法域名` 与 `uploadFile 合法域名` 均添加 `https://firsturl.top`；
3. 域名 HTTPS 证书有效且已 ICP 备案（当前证书 2026-12-10 到期，需先续期）；
4. 完成小程序备案后再提交审核；
5. 管理端（人员、物资增删改、活动、考勤）二期再搬入小程序。

## 已知 MVP 口径

- 详情页「可归还数量」只统计未归还（active）记录；后端还支持已发放（need_return=0）物资退库，二期补全；
- 扫码接口 `by-qr` 只返回基础字段，扫码后跳详情页由详情接口补全柜子与分位置库存。
