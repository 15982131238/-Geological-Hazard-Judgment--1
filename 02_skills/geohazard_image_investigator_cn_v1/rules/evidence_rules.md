# 证据规则（v1）

## 定义
- **OBSERVATION**：照片中直接可见的事实。
- **INFERENCE**：基于事实的专业推断。
- **RECOMMENDATION**：需要采取的措施。
- **UNKNOWN**：图片无法确定或需要现场核实的内容。

## 规则

1. 每条 `observation.description` 必须能在原图中至少部分可见。
2. 每条 `observation` 必须分配唯一 `obs_id`（`OBS-001` 起）。
3. 同一条事实不可在多个 `obs_id` 中重复出现。
4. 不在 `observations` 中混入推断或建议。
5. 推断必须引用 `obs_id`。
6. 措施必须引用 `obs_id` 和 `hazard_assessment.hpp` 的灾种候选。
7. 造价工程量必须引用 `obs_id` 或 `treatment_options` 的方案名。
