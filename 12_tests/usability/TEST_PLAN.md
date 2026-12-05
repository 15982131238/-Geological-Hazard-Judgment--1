# 可用性测试用例（V2.1 任务书第 20 节）

> 5 类角色 × 14 验收项。所有项可在 `14_miniapp/static/index.html?mock=1` 上人工测试，或在 `12_tests/usability/` 下自动化运行。

| ID | 验收项 | 角色 | 测法 | 通过标准 |
|---|---|---|---|---|
| UX-1 | 60s 内提交一张图与描述 | 普通巡查 | 录入：上传 1 张 → 描述 → 提交 | ≤ 60s 完成 |
| UX-2 | 首屏必填项 ≤ 2 | 普通巡查 | 首页可见"必填"标记 | 仅 1 个（照片），其余可选 |
| UX-3 | 第一轮追问 ≤ 4 | 普通巡查 | 进度结束后看 dynamic questions | 1–4 道；超过 5 自动拦截 |
| UX-4 | 普通摘要首屏 ≤ 5 张卡片 | 普通巡查 | 5 类卡片计数 | ≤ 5 |
| UX-5 | 5 秒找到"现在怎么做" | 普通巡查 | 计时 | E3/E4 时置顶 |
| UX-6 | E 等级附带通俗文字 | 普通巡查 | risk_card 内文字 | 必含 |
| UX-7 | 专业可确认/修改参数 | 地质 / 岩土 | /params 操作 | 4 类操作按钮 |
| UX-8 | no_price 状态不出金额 | 造价 | 造价页渲染 | 表格不出数值 |
| UX-9 | 证据可点击定位 | 普通巡查 | /evidence 互动 | 标注实线/虚线/弱化区分 |
| UX-10 | 高风险优先安全措施 | 管理 | E3/E4 render | immediate_actions 置顶 |
| UX-11 | 强光 / 小屏可读 | 普通巡查 | 视感测试 | 字号 ≥ 13，对比度 ≥ 4.5 |
| UX-12 | 网络失败可恢复 | 普通巡查 | 失败任务保留 DRAFT | 可重新上传 |
| UX-13 | 密钥仅后端 | 全部 | 静态资源扫描 | 无 .env / 无 API key |
| UX-14 | 唯一根目录 | 全部 | 路径审计 0 findings | PASS |

## 自动化接口

`12_tests/usability/test_usability_kpis.py` 跑下面 8 项硬强制：
- `UX-2` 首页 `<input required>` 计数
- `UX-3` view.next_questions ≤ 5
- `UX-4` 首页 doc.querySelectorAll('.card[data-card]') ≤ 5
- `UX-6` risk_card 内含 headline / plain_text
- `UX-7` /params 4 类操作按钮存在
- `UX-8` no_price 模式 cost.cost_summary.low_total === null
- `UX-13` 路径审计 0 findings
- `UX-14` 路径审计 0 findings
