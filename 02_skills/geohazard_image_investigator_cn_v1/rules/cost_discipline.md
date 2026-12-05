# 造价纪律（v1）

## 三模式

1. `no_price`
2. `parametric`
3. `quota_based`

## 核心字段

- `cost_estimate.mode` 必须 ∈ {no_price, parametric, quota_based}
- `cost_estimate.can_numeric_total` 必须是布尔
- `cost_estimate.items` 至少 1 条
- `cost_estimate.items[].name`、`unit`、`formula`、`source`、`assumptions`、`confidence` 必须

## 字段联动

- `can_numeric_total=false` 时，禁止填 `low_total` / `base_total` / `high_total` 数值（可填 null）。
- `can_numeric_total=true` 时，`currency` 与 `price_base_date` 必须填写。
- `mode=quota_based` 时，`quota_source` 必须填写。
- `mode=parametric` 且 `can_numeric_total=true` 时，`low_total/base_total/high_total` 必须填写。

## 不可使用

- `model_memory` 作为正式单价来源
- 模糊数值如"约 100 万"（必须 low/base/high 或不加）
- 排除项装作包含（如未提供征地资料则默认包含）
