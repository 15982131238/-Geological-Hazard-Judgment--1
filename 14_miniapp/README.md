# 14_miniapp — 微信小程序前端原型（V2.1）

## 一、技术选型

当前交付为**纯静态 HTML + 原生 JS** 的最小可运行原型，使用 `fetch` 直接调本地 FastAPI 后端（默认 `http://127.0.0.1:1003`），方便在无小程序 IDE / 无 npm 安装的环境内做端到端验证。

迁移到生产有两条路径（**请由前端工程师选其一**）：

### 路径 A：微信原生小程序

```text
14_miniapp/wechat/
├── app.js / app.json / app.wxss
├── pages/
│   ├── index/         首页 / 上传
│   ├── upload/        上传
│   ├── intake/        图片描述
│   ├── progress/      进度
│   ├── view/          结果总览（5 类卡片）
│   ├── evidence/      图片证据 + 标注
│   ├── questions/     追问
│   ├── params/        病害参数
│   ├── treatments/    治理方案
│   ├── cost-input/    造价资料
│   ├── cost-result/   造价结果
│   ├── review/        专家审核
│   ├── history/       历史
│   └── settings/      设置
├── components/        复用组件 (RiskCard, QuestionsCard, …)
├── utils/             api.js  fetch 封装
└── project.config.json
```

### 路径 B：Taro 3.x

```text
taro init miniapp-taro
# 选择 react + ts + taro-ui
# 将 14_miniapp/static/* 作为资源
# pages → src/pages
# components → src/components
# utils/api → src/utils/api
```

切换为 path B 时，把 `static/`, `js/`, `css/` 中的纯静态资产作为 Taro 项目的初始资源；API 调用逻辑保留在 `utils/api.js` 与本仓库的 `app_v2.py` 一一对应。

## 二、本仓库默认入口

- `14_miniapp/static/index.html` — 在浏览器打开即访问首页（mock 模式 MOCK）
- `14_miniapp/static/app.js` — 路由/状态机/页面渲染
- `14_miniapp/static/styles.css` — 设计 token 落地（含 E0–E4 风险色，强光可读）
- `14_miniapp/static/mock-data.js` — MOCK 数据（mock_view / mock_treatment / mock_questions / mock_params）

## 三、运行

```bash
# 1. 启动后端（任意终端）
python 13_backend/run_server.py
# 2. 直接打开 14_miniapp/static/index.html
# 或将 14_miniapp/static 作为静态目录托管
python -m http.server -d 14_miniapp/static 8080
```

默认调用真实后端；如后端不可达或希望无后端独立运行，可将 `app.js` 中的
`window.GEOHAZARD_USE_MOCK = true`（也提供 `?mock=1` 查询参数切换）。

## 四、覆盖页面与对应 API

| 页面 | 对应 V2.1 API |
|---|---|
| 首页 | `GET /view`（创建任务后） |
| 上传 | `POST /uploads` |
| 描述 | `POST /analysis-tasks/{id}/intake-split` |
| 进度 | `GET /analysis-tasks/{id}` `PATCH /analysis-tasks/{id}/status` |
| 结果总览 | `GET /view` |
| 图片证据 | `GET /annotations` |
| 追问 | `POST /analysis-tasks/{id}/questions/answer` |
| 参数审查 | `GET / PATCH /analysis-tasks/{id}/parameter-review` |
| 治理方案 | `GET /analysis-tasks/{id}/treatment-options` |
| 造价资料 | `POST /analysis-tasks/{id}/cost-readiness` |
| 造价结果 | `POST /analysis-tasks/{id}/cost-estimate` |
| 专家审核 | `POST /analysis-tasks/{id}/review` |

## 五、Case 回归

`14_miniapp/static/case-rockfall-001.html` 自动模拟 CASE-ROCKFALL-001：缺图模式 → 显示 evidence_insufficient + E1；首页不出现金额 / 桩长等。

## 六、合规

- 首页 disclaimer 一直显示
- E3/E4 时 `immediate_actions` 强制置顶
- `no_price` 模式绝不显示金额
- 所有 API 调用仅在项目内，无外部依赖
