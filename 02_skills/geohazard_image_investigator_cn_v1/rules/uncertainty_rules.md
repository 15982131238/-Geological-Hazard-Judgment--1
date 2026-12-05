# 不确定性规则（v1）

## 必备字段

- `uncertainties`：数组，至少 1 条
- `data_requests`：数组，至少 1 条，列出需要补充的资料

## 推荐来源

- `observations` 中置信度 `low` 或 `cannot_determine` 的事实
- `hazard_assessment` 中缺失的关键证据
- `risk_assessment` 中标记 `unknown` 的维度
- `treatment_options` 中前置勘查数据
- `cost_estimate` 中 `to_verify` 参数

## 表达

- 不确定性必须以"我希望确认 / 我需要看到 / 我无法仅凭图片判断"等明确语言呈现。
- 数据请求必须是可以由用户/现场提供的具体补充资料。
