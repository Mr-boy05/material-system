# 城治团学一站通 · 微信小程序

复用现有 FastAPI 后端，小程序重写前端页面；PC 网页不动，手机端统一走小程序。

当前版本：**全板块浏览版（v3.14.0 基线）** —— 覆盖学生会运营全部 9 个板块的查看能力，管理类写操作在下一批补齐。

## 信息架构

```
底部 4 入口（悬浮玻璃 Tab）
├── 工作台   全部功能入口 + 公告 + 数据概览
├── 物资     物资列表 / 搜索 / 物资室·柜子筛选 / 扫码
├── 记录     我的领用归还记录
└── 我的     个人信息 / 版本 / 退出登录

工作台九宫格（二级页）
├── 考勤记录   三色堆叠柱状图（出勤/请假/缺席）+ 明细名单
├── 人员通讯录  按部门分组、搜索、拨号（仅管理员可见）
├── 活动中心   活动规划（时间线/部门筛选） + 活动记录（时间线）
├── 技能文档   分类筛选 + 下载预览
├── 小工具     常用链接卡片，点击复制
└── 数据大屏   深色大屏：KPI / 7日趋势 / 库存健康度 / 部门与位置分布
```

## 目录结构

```
miniprogram/
├── app.js / app.json / app.wxss      # 全局逻辑、页面注册、全局玻璃样式
├── config.js                         # 后端接口地址（线上 / 本地切换）
├── project.config.json               # AppID 与工程配置
├── components/tabbar/                # 自绘悬浮导航（离底留边距，防误触）
├── images/logo.png                   # 登录页头像
├── utils/
│   ├── request.js                    # 请求封装（token、401 跳登录、上传）
│   └── format.js                     # 图片地址、位置文案、状态文案、时间格式化
└── pages/
    ├── login/                        # 登录（含设备已满强制登录）
    ├── workbench/                    # 工作台（首页）
    ├── home/                         # 物资列表 / 搜索 / 柜子筛选 / 扫码
    ├── detail/                       # 物资详情 / 分位置库存 / 领用 / 归还
    ├── records/                      # 我的领用归还记录
    ├── profile/                      # 个人信息 / 版本 / 退出登录
    ├── attendance/                   # 考勤记录
    ├── users/                        # 人员通讯录（管理员）
    ├── activity/                     # 活动中心（规划 + 记录）
    ├── skills/                       # 技能文档
    ├── tools/                        # 小工具分享
    └── dashboard/                    # 数据大屏
```

## 接口对照

| 板块 | 接口 | 方法 |
|---|---|---|
| 登录 / 退出 | `/api/login`、`/api/logout` | POST |
| 工作台概览 | `/api/stats/overview`、`/api/announcements` | GET |
| 物资列表 | `/api/materials` | GET |
| 物资搜索 | 本地按名称/编号/规格/位置过滤 | — |
| 扫码查询 | `/api/materials/by-qr/{qr_code}` | GET |
| 板块（柜子） | `/api/cabinets` | GET |
| 物资详情 | `/api/materials/{id}` | GET |
| 我的未归还数 | `/api/materials/{id}/my-borrowed` | GET |
| 领用 / 归还 | `/api/borrow`、`/api/return` | POST |
| 我的记录 | `/api/my-transactions` | GET |
| 考勤 | `/api/attendance` | GET |
| 人员通讯录 | `/api/users`（仅 admin） | GET |
| 活动规划 | `/api/activity-plans` | GET |
| 活动记录 | `/api/activities` | GET |
| 技能文档 | `/api/skills`、`/api/skills/{id}/download` | GET |
| 小工具 | `/api/tool-links` | GET |
| 数据大屏 | `/api/stats/overview` | GET |
| 版本号 | `/api/version` | GET |

## 导入步骤

1. 先在本机启动后端（端口 8000），本地测试账号 `admin / admin123`；
2. 打开微信开发者工具，选择「导入项目」；
3. 目录选择本文件夹：`E:\物资管理系统\miniprogram`；
4. AppID 已填 `wxe4e7316b4ba6bdfa`，后端服务选「不使用云服务」；
5. 「详情 → 本地设置」勾选「不校验合法域名、web-view、TLS 版本以及 HTTPS 证书」。

## 环境切换

`config.js` 中 `BASE_URL`：

- 本地联调：`http://127.0.0.1:8000`（当前默认）；
- 上线前改回：`https://firsturl.top`。

## 上线前必做

1. 后端版本提交并部署到生产（`git pull` + `systemctl restart material-system`）；
2. 后台「开发设置 → 服务器域名」：`request` 与 `uploadFile` 均添加 `https://firsturl.top`；
3. 域名 HTTPS 证书有效且已 ICP 备案（当前证书 2026-12-10 到期，需先续期）；
4. 完成小程序备案后提交审核。

## 已知口径与待办

- 本轮为**全板块浏览版**：新增页面均支持查看/筛选/展开详情；新增、编辑、删除、导入导出等写操作在下一批补齐。
- 人员通讯录依赖 `/api/users`，后端限定管理员，普通成员进入会显示「仅管理员可见」。
- 小程序内不支持直接打开外部网页，小工具卡片采用「复制链接」方式。
- 详情页「可归还数量」只统计未归还（active）记录；已发放（need_return=0）退库二期补全。
- 扫码接口 `by-qr` 只返回基础字段，扫码后跳详情由详情接口补全柜子与分位置库存。