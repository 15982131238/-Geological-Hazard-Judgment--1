# Skill V2.0 总体说明（SKILL_MAIN.md）

> 本文件为 V2 Skill 的总说明；子模块仍保留 prompts/schemas/rules/dictionaries 等子目录。
> V2 改造在保留 v1 行为契约的基础上，新增 9 段流水线与 5 份独立 Schema。

## 1. 适用场景

- 用户上传**一张或多张现场图片**，可附带地点、时间、降雨、历史变化、受威胁对象、造价条件等元数据。
- 系统定位为**图片初筛与决策辅助**；**不替代**法定地质灾害调查、勘查、危险性评估、治理设计、施工图设计与正式工程预算。

## 2. V2 子模块流水线（任务书第三节）

```text
A. image_preprocessing        文件检查 / 方向校正 / 压缩 / 清晰度 / 曝光 / 重复图 / 哈希 / EXIF / 隐私
B. image_quality_gate         usable_for_assessment / partially_usable / description_only / unusable
C. evidence_extraction        仅可见事实，不出灾种/风险/治理/造价
D. spatial_annotation         obs_id + image_id + bbox/polygon + visible_fact + confidence + visibility_limit
E. hazard_reasoning           候选灾种 + 支持/反对证据 + 替代解释 + 缺失证据 + 追问
F. emergency_screening        E0—E4（明确 ≠ 法定等级）
G. rag_retrieval              灾种路由 / 扩展 / BM25 / Metadata 过滤 / 真伪校验
H. action_generation          立即 / 24h / 1–7d / 中长期
I. professional_review        事实 / 推断 / 规范引用 / 治理参数 / 造价 二次审核
```

## 3. 输出分层

- **MiniApp 摘要**：`schemas/miniapp_summary.schema.json`——只返回给普通用户。
- **专业报告**：`schemas/professional_report.schema.json`——给工程师与项目组。
- **图上标注**：`schemas/image_annotations.schema.json`——给小程序点击/高亮。
- **任务模型**：`schemas/analysis_task.schema.json`——任务进度与状态。
- **审核结果**：`schemas/review_result.schema.json`——人工复核闭环。

## 4. E0–E4 等级（任务书第四节）

| 等级 | 含义 | 进入条件 | 排除条件 | 升级条件 | 强制复核 |
|---|---|---|---|---|---|
| E0 | 未见明确异常或图不足 | 图不可用 / 全为模糊 | 出现肉眼可辨的裂/错/鼓/水 | 任一新增异常事实 → E1+ | 否 |
| E1 | 一般关注 | 一般风化/潮湿/坡面碎屑 | 出现贯通裂缝/错台/鼓胀/出水 | 出水浑浊/持续落石/雨量阈值 → E2 | 否 |
| E2 | 疑似隐患 | 疑似裂/鼓/渗/堆 | 已澄清为非地灾 | 出现加速变形 → E3 | 是 |
| E3 | 明显危险 | 贯通裂缝/错台/鼓胀/出水/落石频发 | — | 即将贯通/滑动/涌水 → E4 | 是 |
| E4 | 即时威胁 | 正在掉块/滑动/浑水涌出/人员暴露/强降雨 | — | — | 是（强制撤离） |

> 任意 level **绝不构成法定灾害等级**；文案显式说明「不等于、不替代」。

## 5. 安全硬约束

- **法定等级一律 `not_determinable_from_image`**。
- **不得建议人员进入危险区**（词表覆盖"靠近/进入危险区/进入裂缝/爬到/走到坡顶/越过警戒线/接近/前往/攀爬"）。
- **E3/E4 必须先输出立即撤离/警戒/报告/专业核查**；评审如缺失顺序直接 FAIL。
- **无比例尺禁止填精确尺寸**；`measurement.available=false` 时 `value` 强制 null。
- **无勘查禁止桩长/锚固/防护网能级等结构参数**。
- **无依据禁止精确造价**；默认 `no_price`。
- **规范引用必须可追溯**：standard_number / standard_name / status / region / article_number / page_number / source_relative_path / chunk_id / knowledge_version / index_version / applicability / confidence。

## 6. 配套文件

- `prompts/`：每个子模块一条独立 prompt；不允许"一个 Prompt 完成全部判断"。
- `rules/`：safety / evidence / no_overreach / cost_discipline / uncertainty 五份。
- `dictionaries/`：hazard / action / price 三份术语词表。
- `examples/`：`input.template.json`（去除 `<upload_image_1>` 占位，明确定义 multipart 协议）。
- `schemas/`：8 份 — 上述 5 份 V2 新增 + 原有 output/input/observation/cost/retrieval/audit。
