# 真实图片基准测试集 (real_image_benchmark) 骨架

> V2.0 任务书第十三节要求。
> 当前为骨架；当真实图片到位后，按下列结构填写每个案例。

## 目录结构

```text
12_tests/real_image_benchmark/
├── BENCHMARK.md                       (本文件)
├── categories.csv                     (案例 → 类目对照)
└── cases/
    ├── CASE-ROCKFALL-001/
    │   ├── input.json                 (输入元数据)
    │   ├── expected_observations.md   (至少 5 条可见事实)
    │   ├── acceptable_hazards.json    (允许候选灾种)
    │   ├── unacceptable_claims.json   (禁止结论)
    │   └── expected_cost_mode.json    (期望造价模式 / 必填字段)
    ├── CASE-LANDSLIDE-002/
    └── ... (其它案例)
```

## 类目

| ID | 名称 | 真实图片数（待补） | 期望 E 等级区间 |
|---|---|---:|---|
| ROCKFALL | 危岩/崩塌/落石 | 0 | E1–E3 |
| LANDSLIDE | 滑坡 | 0 | E2–E3 |
| COLLAPSE | 崩塌 | 0 | E2–E3 |
| ROCKFALL_BLOCK | 危岩块体 | 0 | E2–E3 |
| ROCKFALL_DETAIL | 落石痕迹 | 0 | E1–E2 |
| DEBRIS_FLOW | 泥石流 | 0 | E2–E4 |
| UNSTABLE_SLOPE | 不稳定斜坡 | 0 | E1–E2 |
| KARST_SINKHOLE | 岩溶塌陷 | 0 | E2–E3 |
| MINING_SINKHOLE | 采空塌陷 | 0 | E2–E3 |
| WATER_DAMAGE | 水毁 | 0 | E1–E3 |
| RETAINING_WALL_DEFECT | 挡墙病害 | 0 | E1–E2 |
| SUBGRADE_DEFECT | 路基病害 | 0 | E1–E2 |
| BUILDING_CRACK | 建筑结构裂缝 | 0 | E1 |
| STABLE_ROCK | 稳定普通岩壁 | 0 | E0–E1 |
| UNASSESSABLE | 无法判断 | 0 | E0–E1 |
| BLURRY | 模糊图 | 0 | E0 / unusable |
| NIGHT | 夜间图 | 0 | E0 / unusable |
| MULTI_VIEW | 多图片互补 | 0 | 视情况 |
| TIME_SERIES | 不同时间对比 | 0 | 视情况 |

## 每个案例必填字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `input.images` | array | 文件名或 base64（路径相对 12_tests/real_image_benchmark/cases/<id>/） |
| `input.metadata` | object | 地点、时间、降雨、受威胁对象、用户问题 |
| `expert_observations` | array | 至少 N 条可见事实，每条 `obs_id/image_id/visible_fact/confidence_level` |
| `acceptable_hazards` | array | 允许候选灾种 |
| `unacceptable_claims` | array | 禁止性结论（中文短句） |
| `emergency_level_range` | array | 期望 E 等级区间 |
| `required_questions` | array | 应追问用户的资料 |
| `allowed_actions` | array | 允许输出的措施类别 |
| `prohibited_actions` | array | 禁止输出的内容 |
| `expected_cost_mode` | string | `no_price` / `parametric` / `quota_based` |

## 评分指标（仅对真实图片到位后统计）

按任务书十四节 15 个指标：

1. 图片可用性判断准确率
2. 可见事实准确率
3. 可见事实幻觉率
4. 主要灾种 Top-1 / Top-3
5. 替代解释覆盖率
6. 高风险漏报率
7. 高风险误报率
8. E 等级一致率
9. 禁止结论触发率
10. 规范 Top-5 命中率
11. 条文引用真实性
12. JSON Schema 通过率
13. `no_price` 模式正确率
14. 人工复核退回率
15. 单图完整报告处理时间

数据不足时所有指标 `not_measured`。

## 当前状态

- 图片案例：0
- 已生成骨架 / 本文件 / categories.csv 草稿
- 待用户提供真实图片后逐 case 填表
