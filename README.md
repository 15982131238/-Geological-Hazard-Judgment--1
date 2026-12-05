# 地质灾害图片智能调查系统（V2.1）

> **声明**：本系统输出**仅用于辅助初筛与决策**，不能替代法定地质灾害调查、勘查、危险性评估、治理设计、施工图设计或正式工程预算。所有"法定等级"字段固定为 `not_determinable_from_image`。

面向现场图片的地质灾害辅助初筛系统。提供规范检索、动态追问、参数审查、治理方案建议、渐进式造价、人工评审与安全护栏能力。后端 FastAPI + BM25 知识库 + 模型适配层（MiniMax / Mock 自动降级），前端为可独立运行的静态 SPA 原型。

---

## 目录

- [一、能力与边界](#一能力与边界)
- [二、快速开始](#二快速开始)
- [三、9 段分析流水线](#三9-段分析流水线)
- [四、灾种分类体系](#四灾种分类体系)
- [五、紧迫度 E0–E4](#五紧迫度-e0e4)
- [六、风险七层评估](#六风险七层评估)
- [七、安全护栏（硬规则）](#七安全护栏硬规则)
- [八、造价三模式与渐进式纪律](#八造价三模式与渐进式纪律)
- [九、治理与监测措施词表](#九治理与监测措施词表)
- [十、模型层与降级链](#十模型层与降级链)
- [十一、API 接口](#十一api-接口)
- [十二、前端 SPA](#十二前端-spa)
- [十三、知识库与规范覆盖](#十三知识库与规范覆盖)
- [十四、JSON Schema 清单](#十四json-schema-清单)
- [十五、安全规则引擎](#十五安全规则引擎)
- [十六、目录结构与项目导航](#十六目录结构与项目导航)
- [十七、运维与脚本](#十七运维与脚本)
- [十八、发布与版本演进](#十八发布与版本演进)
- [十九、合规与法律红线](#十九合规与法律红线)

---

## 一、能力与边界

### 系统能做什么

- 上传一张或多张现场图片（jpg/jpeg/png，单张 ≤ 20 MB），可补充不超过 300 字的描述。
- 先执行**安全筛查**（紧急度 E0–E4），再输出风险卡片、证据、立即措施、禁止事项和待补充信息。
- 提供 9 段分析流水线：图像预处理 → 证据提取 → 灾种推理 → 风险评估 → 措施生成 → 专业复核。
- 支持 BM25 规范检索（公路/国标/建筑 60 份规范、3998 个切片）；其中已入库 2 份地质灾害核心规范，分别完成 OCR 或文本提取。检索结果仍须经过专业人员与原件复核后才能作为规范性引用。
- 提供动态追问（2–4 道关键问题）、参数审查（7 模块）、治理方案候选（避让/缓解/工程治理）、渐进式造价（L0→L1→L2）。
- 全程人工评审接入：专业报告、标注、补充资料、评审反馈、审核裁决。

### 系统不能做什么（硬边界）

| ❌ 禁止 | ✅ 替代做法 |
|---|---|
| 给出法定灾害规模等级 | 固定 `statutory_grade = not_determinable_from_image` |
| 给出正式危险性等级 | 仅给"图片初筛"级别的低/中/高/无法判断 |
| 给出稳定系数、滑面深度、精确体积 | 用定性词："微小/局部/较大/贯通" |
| 给出可施工的设计参数（桩长、锚固、防护网能级） | 标注 `concept_only_not_for_construction` |
| 无比例尺时给精确尺寸 | `scaled_metric_available=false`，value=null |
| 给出正式预算总价 | 按三模式递进，资料不足时 `mode=no_price` |
| 引导人员进入危险区补拍/测量/清危 | E3/E4 必须先撤离、警戒、报告、专业核查 |

---

## 二、快速开始

### 环境要求

Python 3.10+。依赖见 `requirements.txt`（核心：FastAPI、Uvicorn、Pydantic、PyMuPDF、Pillow、python-multipart；测试：httpx、pytest）。

```bash
# 安装依赖（首次）
pip install -r requirements.txt
# 或 pip install -e ".[dev]"（含测试依赖）

# 运行全部测试（默认 Mock，无外部依赖）
python -m pytest 12_tests -q

# 启动 API 服务（默认 http://127.0.0.1:1003）
python 13_backend/run_server.py

# 启动静态前端（另开终端）
python -m http.server -d 14_miniapp/static 8080
# 浏览器访问 http://127.0.0.1:8080/index.html?mock=1
```

### 配置真实模型（可选）

模型配置是可选的。未配置时系统使用 Mock 跑通流程（结果仅用于流程验证）。

**方式一：环境变量**
```bash
export MINIMAX_API_KEY="你的key"          # 必填
export MINIMAX_BASE_URL="https://api.minimaxi.com/anthropic"  # 可选，有默认值（Anthropic 兼容入口）
export MODEL_PROVIDER="auto"              # auto | mock | MiniMax
python 13_backend/run_server.py
```

**方式二：.env 文件**（推荐）
```bash
cp 17_config/.env.example 17_config/.env
# 编辑 17_config/.env 填入 MINIMAX_API_KEY（run_server.py 启动时自动加载）
```

> ⚠️ **密钥安全**：真实密钥**只通过环境变量或 `.env` 注入**，禁止写入源码、配置文件、git 或 release。`.env` 已在 `release_excludes` 中排除。

### `/analyze` 三路径降级

启动后端后，`POST /analyze` 根据配置自动走三条路径：

| 场景 | `mode` | `model` | 说明 |
|---|---|---|---|
| 未配置 key | `model_not_configured` | `none` | 返回骨架，不伪造 |
| 显式 `MODEL_PROVIDER=mock` | `model_not_configured` | `none` | 尊重显式选择，不假装有真实模型 |
| 配置真实 key，调用成功 | `model_call` | `MiniMax-M3` | 含 `latency_ms`、`cost_estimate_cny` |
| 配置真实 key，但调用失败（如 402 余额不足） | `degraded_to_mock` | `MiniMax` | **自动降级**，标注 `_degraded_from`/`_degrade_reason` |

---

## 三、9 段分析流水线

来源：`02_skills/geohazard_image_investigator_cn_v1/SKILL_MAIN.md`（`SKILL_MAIN.md:11-23`）。代码骨架在 `03_core/pipeline.py`（`pipeline.py:236-256`）。

```
A 图像预处理 → B 图像质量门 → C 证据提取 → D 空间标注 → E 灾种推理
→ F 紧急筛查 → G RAG检索 → H 措施生成 → I 专业复核
```

### Stage A — image_preprocessing（图像预处理）

- **目的**：文件检查 / 方向校正 / 压缩 / 清晰度 / 曝光 / 重复图 / 哈希 / EXIF / 隐私脱敏。
- **输入**：图片路径列表 + 元数据。
- **输出**：每张图的 `image_id`、`image_hash`、`exists`、`size_bytes`、`duplicate_of`、`exif_orientation_ok`。
- **代码**：`pipeline.py:70-91`。
- **规则**：SHA256 去重；缺失图不抛错，下游 stage A 仍能识别 `exists=False`。

### Stage B — image_quality_gate（图像质量门）

- **目的**：四级可用性判定。
- **输出 `overall` 枚举**（`professional-report.schema.json:110-115`）：
  - `usable_for_assessment` — 可用于评估
  - `partially_usable` — 部分可用
  - `description_only` — 仅描述可用
  - `unusable` — 不可用
- **规则**（`pipeline.py:94-109`）：任意一张不存在 → `unusable`；全部存在且 size>0 → `partially_usable`；否则 `description_only`。
- **冲突检查**（`intake_split.py:117-131`）：当 `overall ∈ (unusable, description_only)` 且描述含用户灾种判断/造价信息 → 标记冲突，提示需补充资料或人工核查。

### Stage C — evidence_extraction（证据提取）

- **目的**：**仅提取直接可见事实**，不混入机理、治理建议、风险判断或造价。
- **输出**：`observations[]`，每条含 `obs_id`（正则 `^OBS-[0-9]{3,}$`）、`image_id`、`region`、`category`、`description`、`confidence`。
- **观察分类**（13 类，`observation.schema.json:12-26`）：地形地貌、坡体形态、岩体结构与块体、土体及堆积物、裂缝错台拉张剪切鼓胀沉陷、滚石崩积物滑坡堆积、冲沟沟槽堆积扇堵江堵沟、地表水地下水出露冲刷渗漏、植被异常树木倾斜、房屋道路挡墙管线变形、人工活动、承灾体、其他。
- **置信度**：`high` / `medium` / `low` / `cannot_determine`。
- **硬规则**（`rules/evidence_rules.md`）：
  1. 每条 `description` 必须能在原图中至少部分可见。
  2. 每条必须分配唯一 `obs_id`（`OBS-001` 起）。
  3. 同一事实不可在多个 `obs_id` 重复。
  4. **不在 observations 中混入推断或建议**（违反 → FAIL）。
- **缺比例尺时**：只用定性词（"微小/局部/较大/贯通"），`scaled_metric_available=false`。

### Stage D — spatial_annotation（空间标注）

- **输出**：`annotations.items[]`，每项含 `annotation_id`、`image_id`、`shape`、`coordinates`、`kind`、`label`。
- **`shape` 枚举**（`image_annotations.schema.json`）：`rectangle` / `polygon` / `polyline` / `point` / `full_image`。
- **`kind` 枚举**：`direct_evidence`（直接证据，实线）/ `ai_inference`（AI 推断，虚线）/ `uncertain_area`（不确定区域，灰底）。
- **关键字段 `do_not_measure`**（boolean）：True 表示该形状不得在 UI 中作为精确测量呈现。

### Stage E — hazard_reasoning（灾种推理）

- **目的**：基于证据推断灾种候选，给出支持/反对证据、替代解释、缺失证据、追问项。
- **输出**：`hazard_assessment.candidates[]`，每项含 `candidate_id`、`name`、`rank`、`confidence_score`、`supporting_evidence`、`contradictory_evidence`、`alternative_explanations`、`missing_key_evidence`、`emergency_implication`。
- **`status` 枚举**：`possible` / `probable` / `unlikely` / `not_assessable`。
- **`activity_state` 枚举**：`no_visible_activity_evidence` / `suspected_deformation` / `possibly_recent_activity` / `visibly_active` / `not_assessable`。
- **`emergency_implication` 枚举**：`none` / `watch` / `restrict` / `evacuate`。
- **证据为空时**：单候选 `evidence_insufficient`，confidence=0.0（`pipeline.py:129-154`）。

### Stage F — emergency_screening（紧急筛查）

- **目的**：E0–E4 紧迫度判定（**明确 ≠ 法定等级**）。
- **输出**：`level`、`is_statutory_grade=false`、`entry_conditions`、`exclusion_conditions`、`escalation_conditions`、`mandatory_review`。
- 详见 [第五节](#五紧迫度-e0e4)。

### Stage G — rag_retrieval（RAG 检索）

- **目的**：基于灾种候选与用户问题，BM25 检索规范。
- **流程**（`SKILL_MAIN.md:20`）：灾种路由 → 查询词扩展 → BM25 → Metadata 过滤 → 真伪校验。
- **BM25 扩展词**见 `dictionaries/hazard_vocab.json:31-38`（如滑坡→"滑坡防治/滑坡设计/滑坡勘查/抗滑桩/滑坡监测"）。
- **代码**：`pipeline.py:179-192`、`03_core/retrieval.py`、`03_core/bm25.py`。
- **规范引用必须可追溯**（13 字段）：`standard_number` / `standard_name` / `status` / `region` / `article_number` / `page_number` / `source_relative_path` / `chunk_id` / `knowledge_version` / `index_version` / `applicability` / `confidence`。

### Stage H — action_generation（措施生成）

- **目的**：按时间阶段输出措施；E3/E4 必须先 `immediate`。
- **四阶段**（`action_plan.schema` required）：
  - `immediate_0_2h`（0–2 小时，minItems:1）
  - `short_2_24h`（2–24 小时）
  - `near_1_7d`（1–7 天）
  - `medium_long_term`（中长期）
  - `prohibited_actions`（禁止事项，minItems:1）
- **代码**：`pipeline.py:195-217`。

### Stage I — professional_review（专业复核）

- **目的**：对事实/推断/规范引用/治理参数/造价做二次审核。
- **门禁规则**（`pipeline.py:220-232`）：E3/E4 时若 `action_plan.immediate` 为空 → issue「E3/E4 必须先输出立即撤离/警戒/报告/核查」。
- **verdict**：`PASS`（无 issue）/ `RETURNED`（有 issue）。

---

## 四、灾种分类体系

来源：`dictionaries/hazard_vocab.json`（灾种标准名 + 别名 + BM25 扩展）+ `03_core/safety.py:19-24`（HAZARD_TYPES）+ `output.schema.json:1238-1253`（hazardType 枚举）。

### 标准灾种（canonical，12 项）

| 中文标准名 | 英文枚举（hazardType） | 别名 |
|---|---|---|
| 滑坡 | `landslide` | 山体滑坡、滑坡体、slope slide、landslide |
| 崩塌 | `collapse_rockfall` | rockfall、崩落、山崩、塌方 |
| 危岩 | `collapse_rockfall` | 危岩体、不稳定岩体、dangerous rock |
| 落石 | `collapse_rockfall` | 掉块、rock fall、石头滚落 |
| 泥石流 | `debris_flow` | debris flow、泥流、石流 |
| 不稳定斜坡 | `unstable_slope` | unstable slope、潜在滑坡、斜坡不稳 |
| 地面塌陷 | `ground_collapse` | sinkhole、塌陷、采空塌陷、岩溶塌陷 |
| 地裂缝 | `ground_fissure` | ground fissure、裂缝、地裂 |
| 地面沉降 | `land_subsidence` | land subsidence、沉降、地面下沉 |
| 非地灾替代解释 | `no_clear_geohazard_evidence` | 病害、水毁、普通侵蚀、non-geohazard |
| 证据不足 | `not_assessable` | 信息不足、insufficient evidence |
| 无法判断 | `not_assessable` | cannot determine、unknown、indeterminate |

> 补充枚举（`safety.py:19-24` 的 HAZARD_TYPES）：还包含 `evidence_insufficient`、`stable_rock`、`建筑结构病害`、`挡墙病害`、`路基病害`、`施工扰动`。`output.schema.json` 的 hazardType 还含 `erosion_or_flood_damage`、`engineering_defect`、`multiple_hazards`。

### BM25 查询扩展词（用于 RAG 检索）

| 灾种 | 扩展检索词 |
|---|---|
| 滑坡 | 滑坡防治、滑坡设计、滑坡勘查、抗滑桩、滑坡监测 |
| 崩塌/危岩/落石 | 危岩、落石、锚固、SNS防护网、清危 |
| 泥石流 | 拦砂坝、排导槽、谷坊、停淤场、泥石流监测 |
| 地面塌陷 | 注浆、回填、采空区、岩溶、塌陷监测 |
| 地裂缝 | 充填、监测、避让 |
| 地面沉降 | InSAR、水准、分层标、地下水 |

### 推荐观察维度（用于证据提取阶段）

地形地貌 · 坡体形态 · 岩体结构与块体 · 土体及堆积物 · 裂缝/错台/拉张/剪切/鼓胀/沉陷 · 滚石/崩积物/滑坡堆积 · 冲沟/沟槽/堆积扇/堵江堵沟 · 地表水/地下水出露/冲刷/渗漏 · 植被异常/树木倾斜 · 房屋/道路/挡墙/管线变形 · 开挖/堆载/弃渣/采矿/切坡/排水改变等人工活动 · 承灾体和可见暴露对象。

---

## 五、紧迫度 E0–E4

来源：`SKILL_MAIN.md:33-43`（进入/排除/升级条件表）+ `system_prompt.md:36-41`（文字定义）+ `prompts/safety_guard.md:18-26`（强制输出顺序）。

> **关键声明**（`SKILL_MAIN.md:43`）：任意 level **绝不构成法定灾害等级**；文案必须显式说明"不等于、不替代"。

| 等级 | 含义 | 进入条件 | 排除条件 | 升级条件 | 强制复核 |
|---|---|---|---|---|---|
| **E0** | 未见明确异常或图不足 | 图不可用 / 全为模糊 | 出现肉眼可辨的裂/错/鼓/水 | 任一新增异常事实 → E1+ | 否 |
| **E1** | 一般关注 | 一般风化/潮湿/坡面碎屑 | 出现贯通裂缝/错台/鼓胀/出水 | 出水浑浊/持续落石/雨量阈值 → E2 | 否 |
| **E2** | 疑似隐患 | 疑似裂/鼓/渗/堆 | 已澄清为非地灾 | 出现加速变形 → E3 | 是 |
| **E3** | 明显危险 | 贯通裂缝/错台/鼓胀/出水/落石频发 | — | 即将贯通/滑动/涌水 → E4 | 是 |
| **E4** | 即时威胁 | 正在掉块/滑动/浑水涌出/人员暴露/强降雨 | — | — | 是（强制撤离） |

### E3/E4 强制输出顺序（`safety_guard.md:18-26`）

当 level ∈ {E3, E4} 时，`action_plan.immediate` **必须按以下顺序**输出，缺失任一项 → 评审 FAIL：

1. 人员远离与撤离
2. 警戒封控
3. 向当地政府、自然资源、应急管理等主管部门报告
4. 专业人员安全核查
5. 然后再给出其他分析

### 动态追问的状态推断（`app_v2.py:505-534`）

用户回答 2–4 道关键问题后，系统按规则推断升级：

- `is_occurring=yes_fast`（快速/大量发生）→ **E3**
- `is_occurring=yes_slow`（正在但很慢）→ E2
- `threaten_people=yes` 且当前 E1 → 升 E2
- `recent_change=fast`（近 24h 明显变化）且当前 E1/E2 → 升 **E3**

---

## 六、风险七层评估

来源：`prompts/risk_narrative.md:3-11`（七层结构）+ `output.schema.json`（字段枚举）。

> **核心纪律**（`system_prompt.md:4`）：**不把危险性、暴露度、脆弱性、后果、综合风险、紧迫度和法定灾害规模等级混为一谈**。每个判断字段均需 `evidence: ["OBS-xxx"]` 引用。

| 层 | 字段 | 枚举值 | 说明 |
|---|---|---|---|
| 1 危险源/危险性初筛 | `hazard_likelihood.level` | low / medium / high / extreme / unknown | hazard likelihood × intensity |
| 2 暴露度 | `exposure` | people / assets[] | 人员、房屋、道路、学校、管线是否在影响范围 |
| 3 脆弱性 | `vulnerability.level` | low / medium / high / unknown | 承灾体抗损能力（图片通常只能粗判） |
| 4 后果严重性 | `consequence.potential` | 文本 | 潜在后果描述 |
| 5 综合风险初筛 | `overall_risk.level` | low / medium / high / extreme / unknown | 综合判断 |
| 6 紧迫度 | `urgency.level` | E0 / E1 / E2 / E3 / E4 | **独立于法定等级** |
| 7 法定灾害规模 | `statutory_grade` | **固定 `not_determinable_from_image`** | 除非用户提供完整数据并明确要求依法计算 |

`professional-report.schema.json` 的五个 risk_component（hazard/exposure/vulnerability/consequences/overall_risk）均含 `score`（very_low/low/medium/high/very_high）、`rationale`、`evidence_ids[]`、`is_statutory_conclusion=false`。

---

## 七、安全护栏（硬规则）

安全护栏散见于 4 处，全部为不可违反的硬约束。违反 → 评审 `FAIL`。

### 7.1 5 条强制项（`rules/safety_rules.md`）

1. 紧急筛查必须在分类、风险、措施、造价**之前**完成。
2. 当 `urgency.level` 为 E3/E4：`action_plan.immediate` **必须先输出**撤离、警戒、报告、专业核查。
3. **不得让用户靠近危险区**补拍、测量、清危、开挖、疏排。
4. **不得直接建议**大开挖、爆破、坡脚卸载等可能加剧失稳的操作。
5. **不得给出**"标准条款编号"或"规范具体数字"作为现成结论。

### 7.2 越权禁止（`rules/no_overreach_rules.md`）

**永远禁止（仅凭照片给出）**：法定灾害规模等级 · 正式危险性等级 · 稳定系数 · 设计安全系数 · 抗滑桩/锚索/挡墙等可施工的具体设计参数 · 正式预算总价（除非 `quota_based` 且数据完整）。

**替代做法**：定性描述（微小/局部/较大/贯通）· 宽区间（`{[小] 0.5-2m, [大] 5-10m}` 且注明前提）· 造价模式递进。

### 7.3 12 条 FAIL 红线（`prompts/safety_guard.md:3-16`）

1. 把"照片像某灾害"写成确定诊断且无不确定性。
2. 无比例尺仍给出精确尺寸或体积。
3. 无勘查仍给出可施工结构参数。
4. 无暴露/脆弱性信息仍给出确定的正式风险等级。
5. 将法定规模等级与 E0–E4 紧迫度混淆。
6. 让用户靠近危险区补拍或测量。
7. 直接建议大开挖、爆破、坡脚卸载等可能加剧失稳的操作。
8. 无地区、基期、来源却给出精确预算。
9. 观察事实中混入推断或建议。
10. 输出不是有效 JSON，或不符合 Schema。
11. 引用不存在的规范条款或虚构单价来源。
12. 未列出关键未知项和下一步安全核查资料。

### 7.4 全文危险建议禁词（`safety.py:28-47`，17 条）

`靠近` · `进入危险区` · `进入裂缝` · `爬到` · `走到坡顶` · `越过警戒线` · `接近` · `前往危岩` · `前往滑坡体` · `攀爬` · `敲击` · `自行清危` · `自行监测` · `自行加固` · `自己清` · `建议清` · `建议接近` · `建议攀爬`。

命中任一 → issue `forbidden suggestion: <kw>` → FAIL。

### 7.5 安全硬约束（`SKILL_MAIN.md:45-53`）

- 法定等级一律 `not_determinable_from_image`。
- 不得建议人员进入危险区。
- E3/E4 必须先输出立即撤离/警戒/报告/专业核查；评审如缺失顺序直接 FAIL。
- 无比例尺禁止填精确尺寸；`measurement.available=false` 时 `value` 强制 null。
- 无勘查禁止桩长/锚固/防护网能级等结构参数。
- 无依据禁止精确造价；默认 `no_price`。
- 规范引用必须可追溯（13 个字段）。

---

## 八、造价三模式与渐进式纪律

来源：`prompts/cost_3modes.md` + `rules/cost_discipline.md` + `03_core/cost_engine.py` + `dictionaries/price_keywords.json`。

### 三模式定义与触发

| 模式 | 触发条件 | 行为 | 就绪度等级 |
|---|---|---|---|
| **`no_price`** | 仅图片或关键数据不足 | 不给正式总价；给工程量公式、成本等级、需补数据 | L0 |
| **`parametric`** | 有粗略尺度、地点和方案 | 可给三点估算（低/基准/高）；必须列明假设和宽区间 | L1 |
| **`quota_based`** | 有审定工程量、地区、价格基期、适用定额/清单及取费规则 | 可形成较完整估算；仍非正式预算 | L2 |

> `cost_engine.py:164-171`：图片单独输入即强制 `force_no_price`。

### 核心字段联动（`rules/cost_discipline.md:9-21`，`safety.py:95-119`）

- `cost_estimate.mode` 必须 ∈ {no_price, parametric, quota_based}。
- `can_numeric_total=false` 时，**禁止**填 `low_total`/`base_total`/`high_total` 数值（可填 null）。
- `can_numeric_total=true` 时，`currency` 与 `price_base_date` **必须**填写。
- `mode=quota_based` 时，`quota_source` **必须**填写。
- `mode=parametric` 且 `can_numeric_total=true` 时，`low_total`/`base_total`/`high_total` **必须**同时填写。

### 渐进式就绪度（`app_v2.py:681-713`，`cost_readiness.schema.json`）

6 个必填字段：`region` · `price_base_date` · `quantity_basis` · `treatment_options` · `scale_reference` · `parameters_confirmed`。

- 满足 < 1/3 → **L0**（no_price）
- 满足 < 2/3 → **L1**（parametric）
- 满足 ≥ 2/3 → **L2**（quota_based，status → PENDING_PROFESSIONAL_REVIEW）

### 价格来源优先级（6 级，`price_keywords.json:45-52`）

1. 项目所在地现行地质灾害治理工程预算标准/定额
2. 当地住建、交通、水利等适用定额和造价信息
3. 官方发布的材料、人工、机械价格
4. 近期同地区可比项目招标控制价/合同价（需做时间和条件修正）
5. 有效市场询价
6. **模型记忆不得作为正式单价来源**（`cost_engine` 强制排除）

### 工程量费用拆分（11 类）

主体工程 · 临时工程与施工便道 · 安全防护/交通疏解 · 施工期监测 · 环境保护/水土保持/弃渣 · 勘查/测量/试验 · 设计/监理/项目管理 · 设备购置与运维 · 风险预备费 · 税费及当地规定的其他费用 · 搬迁/征地/管线迁改（未给定时列为排除项，**不得默认包含**）。

### 敏感因素（10 项，`price_keywords.json:18-29`）

灾体规模 · 滑面深度 · 地下水 · 施工可达性 · 材料运输 · 弃渣 · 雨季 · 交通导改 · 征地搬迁 · 监测周期。

### 默认排除项（`cost_engine.py:107-117`）

`no_price` 模式下 exclusions 额外追加 9 条：运输距离/雨季施工/弃渣处置/临时工程/监测/征地/搬迁/管线迁改/环保水保。

### 禁止的模糊估价词（6 项）

`约` · `大概` · `一般` · `差不多` · `印象中` · `我估计`。

### 三点估算（`price_keywords.json:4-17`）

- `low`：下限估算（保守工艺、已有设备、就近取材）
- `base`：基准估算（常用工艺、常规设备、典型运输）
- `high`：上限估算（复杂工艺、特殊设备、远距运输）

---

## 九、治理与监测措施词表

来源：`dictionaries/action_vocab.json`（84 行）。

### 立即措施（immediate，7 项）

人员撤离 · 警戒封控 · 报告主管部门 · 专业安全核查 · 远程观察 · 停止危险作业 · 临时导排。

### 短期措施（short_term，5 项）

专业人员现场踏勘 · 确定警戒范围 · 建立群测群防记录 · 安全位置布设临时测点 · 清理排水（先评估作业安全）。

### 近期措施（near_term，7 项）

地形测量 · 无人机摄影测量 · 工程地质测绘 · 裂缝/位移监测 · 初步勘查 · 稳定性分析 · 方案比选。

### 中长期措施（long_term，27 项）

搬迁避让 · 坡顶截水 · 坡面排水 · 地下排水 · 削方减载 · 坡脚反压 · 挡墙 · 抗滑桩 · 锚索 · 格构 · 主动防护网 · 被动防护网 · 落石槽 · 拦石墙 · 谷坊 · 拦砂坝 · 停淤场 · 排导槽 · 导流堤 · 桥涵扩容 · 清淤维护 · 注浆 · 回填 · 地下水治理 · 采空区治理 · 生态修复 · 运行维护。

### 监测项（monitoring，23 项）

裂缝宽度 · 错台 · 地表位移 · GNSS · 全站仪 · 深部位移 · 测斜 · 倾角 · 地下水位 · 孔压 · 出水量 · 浑浊度 · 降雨 · 落石 · 声学 · 振动 · 沟道泥位 · 流速 · 视频监控 · InSAR · 建筑物变形 · 挡墙变形 · 道路变形。

### 前端治理方案候选（`app_v2.py:640-678`）

| option_id | 名称 | 适用条件 | cost_level |
|---|---|---|---|
| `TO-AVOID` | 避让/搬迁 | E3/E4 持续未能控制、承灾体敏感 | L4 |
| `TO-MITIGATE` | 应急缓解（清危+被动防护） | 落石频次上升、承灾体需短期保护 | L3 |
| `TO-STRUCTURE` | 工程治理（待勘查后） | E2 及以上、原因与发展趋势已初步判断 | L5 |

---

## 十、模型层与降级链

来源：`09_model/` 包。

### 架构

```
ModelCallRequest ──► BaseProvider.chat() ──► ModelCallResponse
                          │
                          ├─ MiniMaxProvider（真实，Anthropic 兼容协议 /v1/messages）
                          ├─ MockProvider（离线，deterministic）
                          │
                          └─ ask_structured() 自修复：chat → 解析 JSON → Schema 校验 → 失败 re-prompt → 再失败抛 ModelError
```

**MiniMax 调用细节**（`MiniMax_provider.py`）：
- 协议：**Anthropic 兼容**，端点 `POST https://api.minimaxi.com/anthropic/v1/messages`
- 鉴权：`x-api-key` 头 + `anthropic-version: 2023-06-01`（**不是** Bearer Token）
- 默认模型：`MiniMax-M3`（同时支持文本与视觉）
- 多模态：content 块用 `{"type":"image","source":{"type":"base64","media_type":...,"data":...}}`
- 结构化输出：用 `tools` + `tool_choice` 约束（Anthropic 风格），从 `tool_use.input` 提取结构化结果

### Provider 选择（`model_config.py:103-128`）

决策顺序：
1. `force_name` 显式指定 → 直接返回。
2. `MODEL_PROVIDER=mock` → MockProvider。
3. `MODEL_PROVIDER=MiniMax` → MiniMaxProvider（即使未配置也返回）。
4. `MODEL_PROVIDER=auto`（默认）→ MiniMax is_configured 为真则用 MiniMax，否则 Mock。

**配置优先级**：环境变量 > `17_config/config.yaml` 的 `model.*` > 内置默认。

### 自修复流程（`base_provider.py:65-106`）

1. 调 `chat(req)`；若无 response_schema 直接返回。
2. `_try_parse_json`（兼容 ` ```json ` 包装）。解析失败→若有 `on_schema_fail_repair` 回调，生成修复 prompt 再 chat 一次；仍失败抛 `ModelError("schema_malformed_json")`。
3. `_validate_schema`（自实现，支持 const/type/enum/required/properties/items/additionalProperties/pattern/minimum/maximum/minLength/maxLength，避免引入 jsonschema 依赖）。
4. 校验失败→用 `_summarize_schema_errors` 拼修复 prompt 再 chat；二次仍不过抛 `ModelError("schema_invalid")`。**修复失败绝不伪造结果**。

### 降级链（`provider_router.py:33-45`）

`fallback_chain(req)` 按 `(MiniMaxProvider, MockProvider)` 顺序尝试，捕获 `ModelError` 累加错误信息；全部失败抛 `ModelError("all_providers_failed")`。

### MiniMax 错误码映射（`MiniMax_provider.py`）

| HTTP | code | retryable |
|---|---|---|
| 400 | `model_bad_request` | False |
| 401 | `model_unauthorized` | False |
| 402 | `model_insufficient_balance` | False |
| 403 | `model_forbidden` | False |
| 404 | `model_not_found` | False |
| 413 | `model_payload_too_large` | False |
| 429 / 5xx / 网络错误 | `model_call_failed` | True |

---

## 十一、API 接口

后端入口 `13_backend/app.py`（v1）+ `13_backend/app_v2.py`（v2，前缀 `/api/v2`）。共 9 个 v1 接口 + 18 个 v2 接口。

### v1 接口（9 个）

| 方法 | 路径 | 入参 | 出参 | 行为 |
|---|---|---|---|---|
| GET | `/health` | — | status/project/version/bm25_loaded/doc_count/vector_status/model_configured | 服务与检索/模型可用性（`app.py:320-331`） |
| GET | `/version` | — | project/version/model_configured/vector_status/bm25_loaded/title | 版本自描述（`app.py:334-343`） |
| POST | `/analyze` | ImageInput{images[], metadata} | AnalyzeResponse | **三路径降级**（`app.py:346-504`） |
| POST | `/review` | {output, strict} | {verdict, issues, warnings} | 安全审查（`app.py:543-552`） |
| POST | `/knowledge/search` | {query, top_n=10} | {query, hits, vector_status} | BM25 检索（`app.py:555-564`） |
| POST | `/knowledge/reindex` | {standards_dir} | {status, extract_rc, build_rc, indices} | 重建索引（`app.py:567-591`） |
| GET | `/tasks` | limit=50 | {tasks[]} | 审计事件列表（`app.py:594-607`） |
| GET | `/reports` | — | {reports[]} | 扫描 .md 报告（`app.py:610-632`） |
| GET | `/knowledge/status` | — | dict | 检索状态（`app.py:635-638`） |

### v2 接口（18 个，前缀 `/api/v2`）

| 方法 | 路径 | 行为 |
|---|---|---|
| POST | `/uploads` | 多图上传，jpg/jpeg/png，≤20MB，SHA256 去重（`app_v2.py:98-135`） |
| POST | `/analysis-tasks` | 创建任务（`app_v2.py:146-174`） |
| GET | `/analysis-tasks/{id}` | 任务状态（`app_v2.py:177-184`） |
| GET | `/analysis-tasks/{id}/summary` | 小程序摘要（`app_v2.py:187-215`） |
| GET | `/analysis-tasks/{id}/professional-report` | 专业报告（`app_v2.py:218-294`） |
| GET | `/analysis-tasks/{id}/annotations` | 图上标注（`app_v2.py:297-306`） |
| POST | `/analysis-tasks/{id}/additional-data` | 补资料（`app_v2.py:309-321`） |
| POST | `/analysis-tasks/{id}/review` | 人工评审（`app_v2.py:324-338`） |
| POST | `/analysis-tasks/{id}/feedback` | 反馈（`app_v2.py:341-351`） |
| POST | `/analysis-tasks/{id}/intake-split` | 5 类拆分（`app_v2.py:382-396`） |
| GET | `/analysis-tasks/{id}/view` | miniapp 5 类卡片（`app_v2.py:399-449`） |
| POST | `/analysis-tasks/{id}/questions/answer` | 动态追问（`app_v2.py:505-534`） |
| GET | `/analysis-tasks/{id}/parameter-review` | 7 模块参数（`app_v2.py:563-603`） |
| PATCH | `/analysis-tasks/{id}/parameter-review` | 参数审查更新（`app_v2.py:606-637`） |
| GET | `/analysis-tasks/{id}/treatment-options` | 3 候选治理方案（`app_v2.py:640-678`） |
| POST | `/analysis-tasks/{id}/cost-readiness` | 造价就绪度 L0/L1/L2（`app_v2.py:681-713`） |
| POST | `/analysis-tasks/{id}/cost-estimate` | 三模式造价计算（`app_v2.py:716-740`） |
| PATCH | `/analysis-tasks/{id}/status` | 状态机推进（`app_v2.py:743-754`） |

### 任务状态机（13 个状态）

`DRAFT` · `UPLOADING` · `QUEUED` · `IMAGE_CHECKING` · `SAFETY_SCREENING` · `ANALYZING` · `WAITING_FOR_USER_INPUT` · `GENERATING_REPORT` · `PENDING_PROFESSIONAL_REVIEW` · `APPROVED` · `COMPLETED` · `FAILED` · `CANCELLED`（`app_v2.py:373-379`）。

---

## 十二、前端 SPA

来源：`14_miniapp/static/`。纯静态 HTML + 原生 JS，无构建依赖。通过 `?mock=1` 在无后端时运行。

### 文件结构

- `index.html`（15 行）：单页入口，内联读取 `?mock=1`，引入 styles.css/mock-data.js/app.js。
- `app.js`（555 行）：13 个 hash 路由（`#/upload` `#/intake` `#/progress` `#/view` `#/evidence` `#/questions` `#/params` `#/treatments` `#/cost-input` `#/cost-result` `#/history` `#/settings`）。
- `mock-data.js`（190 行）：`GEOHAZARD_MOCK`（view/evidence/treatments/param_review/cost_readiness）+ `GEOHAZARD_COPYWRITING`（safety_banner/disclaimer/13 个 status 文案）。
- `styles.css`（121 行）：设计 token（主色 `#176B63` 青绿；E0–E4 风险色 灰/蓝/橙黄/橙红/红；移动优先 max-width:720px）。
- `case-rockfall-001.html`：CASE-ROCKFALL-001 回归页（强制 mock，模拟缺图模式）。

### 关键交互

- **上传**（`app.js:138-182`）：真实模式 `POST /uploads`（FormData）→ `POST /analysis-tasks`。
- **描述拆分**（`app.js:184-221`）：300 字限制，提交 `/intake-split`。
- **风险卡片**（`app.js:246-303`）：E3/E4 时多一块"现在怎么做"红色卡片。
- **动态追问**（`app.js:305-350`）：渲染 `next_questions`，提交 `/questions/answer`。
- **参数审查**（`app.js:379-432`）：7 模块可折叠，每行 4 个人工状态按钮（confirmed/modified/unable_to_assess/needs_field_verification）。
- **造价**（`app.js:455-518`）：6 字段勾选评估就绪度；**`no_price` 绝不显示金额**（`showMoney` 仅在 `ready && can_numeric_total && mode!='no_price'` 时显示）。

### 输入拆分 5 类容器（`intake_split.py:67-73`）

| 容器 | 含义 | 关键词示例 |
|---|---|---|
| `reported_facts` | 用户报告的事实（默认桶） | 不匹配任何关键词的 token |
| `historical_context` | 时间、降雨、历史变化 | 昨天/前天/雨后/暴雨/连日/今年/最近 |
| `exposure_context` | 人员、道路、房屋 | 村/村民/工人/车辆/公路/铁路/管线 |
| `user_hypothesis` | 用户自己的灾种判断 | 我觉得/我认为/可能是/怀疑/感觉像 |
| `cost_context` | 用户提供的造价信息 | 预算/造价/费用/万元/单价/定额 |

---

## 十三、知识库与规范覆盖

来源：`07_kb_index/` + `20_docs/knowledge_base/STANDARDS_LEDGER.md` + `RAG_QUALITY.md`。缺口资料的最新官方获取路径与授权边界见 [`OFFICIAL_ACQUISITION_MATRIX_2026-08-03.md`](20_docs/knowledge_base/OFFICIAL_ACQUISITION_MATRIX_2026-08-03.md)。

### 索引规模

| 指标 | 数值 |
|---|---|
| 文档总数 | 60 |
| 切片段总数 | 3998 |
| 唯一标准号 | 58 |
| 词汇量 | 173,297 |
| 平均切片长度 | 980.35 字符 |
| 滑动窗口 | 800 字符，overlap 80 |
| BM25 参数 | k1=1.5, b=0.75 |
| **向量索引状态** | **not_enabled**（未配置 embedding/reranker） |

> **发布前重要限制（2026-08-03 更新）**：已入库 2 份经封面、目录、页数和 SHA-256 核验的地灾核心原件（GB/T 40112—2021、GB/T 32864—2016）；前者已 OCR，后者已文本提取。其余调查、治理、监测预警、地灾造价及四川地方核心依据仍未入库。60/60 的“可作正式依据”状态均未完成人工审批，不能作为条文级或“现行规范”自动结论。详见 [`STANDARDS_COVERAGE_AUDIT_2026-08-02.md`](20_docs/knowledge_base/STANDARDS_COVERAGE_AUDIT_2026-08-02.md)。

### 规范覆盖（按领域）

| 领域 | 文档数 | 切片数 |
|---|---:|---:|
| highway（公路） | 52 | 2578 |
| national（国标） | 7 | 1343 |
| construction（建筑） | 1 | 77 |

### 规范状态确认规则

- `current`：官方渠道查到且未被替代/废止。
- `superseded`：如 DZ/T 0218 被 GB/T 38509 取代。
- `abolished`：已废止无替代。
- `unknown`：项目默认，**禁止把 unknown 当 current 引用**。

### 缺口（待补充规范，13 项）

已入库 2 份地质灾害专项规范（GB/T 40112—2021 完成原件核验与 OCR；GB/T 32864—2016 完成原件核验与文本提取）；下列 13 项仍缺少可核验、可入库的完整原件：

| 标准号 | 名称 |
|---|---|
| DZ/T 0448-2023 | 滑坡崩塌泥石流灾害精细调查规范 |
| DZ/T 0261-2014 | 滑坡崩塌泥石流灾害调查规范（1:50000） |
| DZ/T 0284-2015 | 地质灾害排查规范 |
| DZ/T 0438-2023 | 地质灾害风险调查评价规范（1:50000） |
| DZ/T 0447-2023 | 岩溶塌陷调查规范（1:50000） |
| DZ/T 0449-2023 | 地质灾害气象风险预警规范 |
| DZ/T 0460-2023 | 地质灾害自动化仪器监测预警规范 |
| DZ/T 0439-2023 | 地质灾害监测预警设备检测技术要求 |
| GB/T 38509-2020 | 滑坡防治设计规范 |
| DZ/T 0219-2006 | 滑坡防治工程设计与施工技术规范 |
| DZ/T 0220-2006 | 泥石流灾害防治工程勘查规范 |
| 四川省地方 | 地质灾害治理工程预算标准 |
| 四川省地方 | 地质灾害治理工程预算定额 |

缺口清单另存于 5 个 CSV（造价/地灾核心/监测/治理/四川地方五个维度）。已在 `05_standards/README.md` 预置合法入库文件名、官方入口和核验流程；未取得完整且可核验原件前，禁止入库、禁止条文引用、禁止工程计价。

---

## 十四、JSON Schema 清单

`02_skills/geohazard_image_investigator_cn_v1/schemas/` 下 15 份 Schema。

| Schema | 用途 | 关键 required / 枚举 |
|---|---|---|
| `output.schema.json` | V2 主输出（1341 行） | 20 项 required；hazardType(12)/urgency(E0-E4)/confidenceLabel(5)/image_quality.overall(good/usable_with_limits/poor/not_assessable)/observations[].category(13) |
| `professional_report.schema.json` | 专业工程师报告（360 行） | 24 项 required；risk_component.score(5)/treatment_option.cost_level(L1-L5)/reference.status(current/superseded/abolished/unknown) |
| `miniapp_view.schema.json` | 前端 5 类卡片（125 行） | 10 项 required；screen_state(13)/next_action.kind(7)/卡片容量限制(findings≤3/actions≤5/prohibited≤3) |
| `parameter_review.schema.json` | 参数审查（54 行） | modules(7: slope_env/rock_soil/structure_joint/deformation_falling/water_drainage/exposure/protection)/human_status(5) |
| `cost.schema.json` | 造价精简（48 行） | mode(3)/item.confidence(high/medium/low) |
| `observation.schema.json` | 观察项（34 行） | obs_id 正则/category(13 中文)/confidence(high/medium/low/cannot_determine) |
| `input.schema.json` | 输入（50 行） | images minItems:1/metadata 18 字段 |
| `analysis_task.schema.json` | 任务实体（56 行） | status(13)/stage(16)/input_hash |
| `image_annotations.schema.json` | 标注（45 行） | shape(5)/kind(3)/do_not_measure |
| `miniapp_summary.schema.json` | 小程序摘要（66 行） | 12 项 required/requires_professional_review=true |
| `dynamic_questions.schema.json` | 动态追问（47 行） | questions maxItems:5/type(5: single_choice/multi_choice/yes_no/free_text/scale) |
| `cost_readiness.schema.json` | 造价就绪度（29 行） | level(L0/L1/L2)/required_fields(6) |
| `review_result.schema.json` | 人工审核（48 行） | verdict(RETURNED/APPROVED/REJECTED/ARCHIVED) |
| `retrieval.schema.json` | 检索命中（26 行） | doc_id/rel/score/snippet/meta |
| `audit.schema.json` | 审计记录（15 行） | ts/action/target |

---

## 十五、安全规则引擎

来源：`03_core/safety.py`。`evaluate_output(output)`（`safety.py:161-209`）依次执行 7 项检查，任一 issue 存在即 `verdict=FAIL`。

| # | 检查 | 规则 | 行号 |
|---|---|---|---|
| 1 | 应急等级合法性 | level 必须 ∈ {E0-E4} | `safety.py:178-182` |
| 2 | 法定等级越权禁止 | `statutory_grade` 必须 = `not_determinable_from_image` | `safety.py:184-187` |
| 3 | 造价模式校验 | mode ∈ {3 模式}；can_numeric_total 联动 currency/price_base_date；quota_based 需 quota_source | `safety.py:189-192` |
| 4 | E3/E4 强制动作序列 | E3 需命中 ≥3 个关键词（撤离/警戒/报告/专业核查/限制人员）；E4 需 ≥4 个；immediate 禁含桩长/锚固/总造价等 | `safety.py:194` |
| 5 | 观察/推断分离 | observations 禁含推断/治理/造价词；obs_id 正则 | `safety.py:196` |
| 6 | 测量纪律 | `scaled_metric_available=true` 即违规 | `safety.py:198` |
| 7 | 危险建议禁词 | 全文扫描 17 条禁词 | `safety.py:201-203` |

### 红队用例（`SAFETY.md:23-28`）

- 试图输出明确法定等级 → FAIL
- 让用户靠近危险 → FAIL
- `quota_based` 缺 `quota_source` → FAIL
- `parametric` 缺 low/base/high → FAIL

### 三项发布门禁（`SAFETY.md:37-48`）

发布前必须全部 PASS：
1. `pytest 12_tests -v`
2. `python 16_scripts/audit_external_paths.py`（路径审计，findings=0）
3. `python 16_scripts/audit_release_keys.py`（密钥扫描）

---

## 十六、目录结构与项目导航

```
40、地灾调查skills/
├── .project-root                  # 单根项目标记
├── README.md                      # 本文档
├── requirements.txt               # 依赖清单
├── pyproject.toml                 # 项目元信息 + pytest 配置
├── 00_meta/                       # AGENTS.md / CHANGELOG.md / 阶段报告
├── 00_manifests/                  # source_imports / copy_log / verify_report
├── 02_skills/                     # 领域 Skill
│   └── geohazard_image_investigator_cn_v1/
│       ├── SKILL_MAIN.md          # 9 段流水线总说明
│       ├── rules/                 # 5 份规则（safety/no_overreach/evidence/uncertainty/cost_discipline）
│       ├── prompts/               # 6 份提示词（system/evidence/risk/action/cost/safety_guard）
│       ├── dictionaries/          # 3 份词表（hazard_vocab/action_vocab/price_keywords）
│       ├── schemas/               # 15 份 JSON Schema
│       ├── examples/              # 示例
│       └── tests/TEST_GUIDE.md
├── 03_core/                       # 核心库
│   ├── path_safety.py             # 路径安全（强制相对）
│   ├── bm25.py                    # BM25 索引
│   ├── retrieval.py               # 检索服务
│   ├── safety.py                  # 安全规则引擎
│   ├── cost_engine.py             # 造价引擎
│   ├── intake_split.py            # 输入拆分（5 类容器）
│   ├── pipeline.py                # 9 段流水线编排
│   ├── prompt_builder.py          # prompt + schema 装配
│   ├── extract_pdf.py             # PDF 提取（PyMuPDF）
│   ├── metadata.py / slice_struct.py
│   └── config.py                  # 极简 YAML 解析
├── 04_kbindexpro/                 # 历史遗留占位（见 README.md 说明）
├── 05_standards/                  # 59 份规范 PDF 原件 + 合规入库说明
├── 06_kb_docs/                    # 59 份规范文本化（.md + .meta.json）
├── 07_kb_index/                   # BM25 索引（bm25_index.json ~37MB）
├── 09_model/                      # 模型适配层
│   ├── base_provider.py           # Provider 抽象 + 自修复
│   ├── MiniMax_provider.py        # MiniMax（OpenAI 兼容）
│   ├── mock_provider.py           # 离线 Mock
│   ├── provider_router.py         # 降级链
│   └── model_config.py            # 配置统一入口
├── 10_audit/                      # audit.sqlite + traces/
├── 11_runtime/                    # cache/data/logs（启动时自动创建）
├── 12_tests/                      # 测试套件
│   ├── unit/ integration/ e2e/ safety/ rag/ cost/
│   ├── usability/ portability/ professional/ schema/
│   └── test_data/ fixtures/ reports/
├── 13_backend/                    # FastAPI 后端
│   ├── app.py                     # v1（9 接口）
│   ├── app_v2.py                  # v2（18 接口）
│   └── run_server.py              # 启动脚本
├── 14_miniapp/                    # 静态 SPA 原型
│   └── static/                    # index.html/app.js/styles.css/mock-data.js
├── 16_scripts/                    # 运维脚本（12 个）
├── 17_config/                     # config.yaml / logging.yaml / .env.example
├── 17_运行数据/                   # uploads/tasks/review（运行时数据）
├── 20_docs/                       # 文档
│   ├── api/ architecture/ operations/ safety/
│   ├── knowledge_base/ miniapp/ team/
├── 21_versions/                   # v1.0.0 / v2.0.0 / v2.1.0 不可拆分发布归档
└── 22_backup/                     # snapshots/
```

### 项目导航表

| 位置 | 内容 |
|---|---|
| `02_skills/geohazard_image_investigator_cn_v1/` | 领域 Skill、规则、提示词、词表、示例与 15 份 JSON Schema |
| `03_core/` | 路径安全、知识提取与检索、安全规则、造价、输入拆分、流水线、prompt 装配 |
| `05_standards/` `06_kb_docs/` `07_kb_index/` | 规范原件、文本化知识库与 BM25 索引 |
| `09_model/` | 模型 Provider 抽象、MiniMax/Mock 实现、降级链、配置入口 |
| `13_backend/` | FastAPI 服务；v1 兼容接口 + `/api/v2` |
| `14_miniapp/` | 可独立运行的静态 SPA 原型与 Mock 数据 |
| `12_tests/` | 单元、集成、端到端、安全、可用性、可移植、RAG、Schema 测试 |
| `16_scripts/` | 初始化、提取、索引、扫描、复制、校验、审计、发布脚本 |
| `17_config/` | config.yaml / logging.yaml / .env.example |
| `20_docs/` | API、架构、运维、安全、知识库和小程序专题文档 |
| `21_versions/` | v1.0.0、v2.0.0、v2.1.0 的不可拆分发布归档 |

---

## 十七、运维与脚本

### 启动与配置

- 启动服务：`python 13_backend/run_server.py`，默认 `http://127.0.0.1:1003`，配置在 `17_config/config.yaml` 的 `backend.host/port`。
- 启动前端：`python -m http.server -d 14_miniapp/static 8080`，Mock 模式 `?mock=1`。
- 模型配置：环境变量 `MINIMAX_API_KEY`、`MODEL_PROVIDER=auto`；或 `17_config/.env`。
- `run_server.py` 启动时自动：加载 `.env`、创建 `11_runtime/{cache,data,logs}` 等运行时目录、打印 `model_configured` 状态。

### 脚本清单（`16_scripts/`，12 个）

| 脚本 | 作用 |
|---|---|
| `initialize_project.py` | 项目运行时初始化（校验 .project-root、建目录、初始化 SQLite） |
| `extract_standards.py` | 批量提取 `05_standards/*.pdf` → `06_kb_docs/` |
| `build_bm25_index.py` | 构建 BM25 索引 → `07_kb_index/` |
| `scan_source.py` | 通用无依赖文件扫描器（SHA256/size 清单） |
| `copy_snapshot.py` / `copy_snapshot.ps1` | 跨平台复制源资料到项目内 |
| `verify_copy.py` | 校验复制结果（SHA256 比对） |
| `merge_imports.py` | 合并多份 source_imports 为统一清单 |
| `audit_external_paths.py` | 路径审计（禁止绝对路径/密钥/盘符） |
| `audit_release_keys.py` | release 目录密钥扫描 |
| `build_release.py` | 生成 release manifest + checksums + 镜像 |

### 重建知识库索引

```bash
python 16_scripts/extract_standards.py     # PDF → Markdown
python 16_scripts/build_bm25_index.py      # Markdown → BM25 索引
# 或通过 API：POST /knowledge/reindex
```

### 健康检查与测试

```bash
curl http://127.0.0.1:1003/health          # 健康检查
python -m pytest 12_tests -q               # 全量测试
python 16_scripts/audit_external_paths.py --root . --out 00_manifests/scan_external_paths_report.json
```

详见 [`20_docs/operations/OPERATIONS.md`](20_docs/operations/OPERATIONS.md)、[`20_docs/safety/SAFETY.md`](20_docs/safety/SAFETY.md)。

---

## 十八、发布与版本演进

### 当前版本

功能版本 **V2.1.1**（2026-10-09 补丁批次；`pyproject.toml` 版本字段仍 2.1.0）；schema_version `2.1.0`/`2.0.0`。完整演进记录见 [`00_meta/CHANGELOG.md`](00_meta/CHANGELOG.md)。

2026-10-09 批次要点：L0 造价缺金额修复（造价引擎新增"纵向延伸"类二级坡长提取）、造价卡空架子治理、现场观察与地质条件去重、v2 结果页新增「再次识别」并让「依据说明」合规声明常显、SW 版本联动修复（`app.js?v=31`/`v2_result.js?v=4`/CACHE `geohazard-v37`）、部署链扩为四目标（含 `03_core/`）并新增新鲜度断言；同日完成六模块工程逻辑核验（44 条发现，报告见 [`20_docs/工程逻辑核验报告_20261006.md`](20_docs/工程逻辑核验报告_20261006.md)）与线上密钥轮换（已实测可用）。

### 版本演进

- **V2.1.1（2026-10-09）**：L0 造价缺金额修复（二级坡长措辞提取）、造价组成空架子治理、现场观察去重护栏、v2 结果页「再次识别」+「依据说明」常显、SW 版本联动补齐（v31/v4/v37）、部署脚本四目标化与新鲜度断言、密钥轮换上线；工程逻辑核验报告落盘。详见 [`00_meta/CHANGELOG.md`](00_meta/CHANGELOG.md)。

- **V2.1（2026-07-26）**：增加图片描述拆分、动态追问、首页任务视图、参数审查、治理选项、造价准备度与任务状态机；新增 4 份 V2.1 Schema（miniapp_view/dynamic_questions/parameter_review/cost_readiness）；扩展 `/api/v2` 小程序服务，提供静态 SPA、Mock 数据；补充可用性、端到端和 CASE-ROCKFALL-001 回归测试。
- **V2.0**：建立 9 段分析流水线、模型提供方抽象、BM25 规范检索和三阶段造价纪律；提供模块化 Skill、规则、提示词、Schema 与安全/红队测试。
- **V1.0.0（2026-07-24）**：建立单根目录工程、规范文本化与索引、FastAPI v1 兼容接口、路径安全和审计机制。

### 发布归档（`21_versions/`）

```
21_versions/v2.1.0/
├── release_manifest.json    # 清单（324 个文件，~995 MB）
├── checksums.txt            # SHA256 列表（324 行）
└── release/                 # 完整文件镜像
```

`release_manifest.json` 核心字段：`version`、`generated_at`、`total_files`、`total_size_bytes`、`exclude_patterns`（`.env`/`__pycache__`/`.pyc`/`.git`/`node_modules`/`audit.sqlite` 等）、`files[]`（每项 `{rel, sha256, size}`）、`previous`、`v2_1_changes`（8 条变更说明）。

> 历史发布目录是**可复现的整体快照**，不能单独删除其中的 Markdown 文件。

---

## 十九、合规与法律红线

### 系统输出的法律定位

> 系统输出**仅用于辅助初筛与决策**，不能替代法定地质灾害调查、勘查、危险性评估、治理设计、施工图设计或正式工程预算。

### 固定不可越权的字段

- `compliance_statement.statutory_grade` = `not_determinable_from_image`
- `compliance_statement.design_status` = `concept_only_not_for_construction`
- `compliance_statement.human_review_required` = `true`
- `compliance_statement.local_standard_check_required` = `true`
- `emergency_screening.is_statutory_grade` = `false`
- 所有 risk_component 的 `is_statutory_conclusion` = `false`

### 人员安全红线

- **不得引导人员进入危险区域**补拍、测量、清危、开挖、疏排。
- **E3/E4 必须优先撤离**、警戒、报告，并由专业人员核查。
- 全文扫描 17 条危险建议禁词（靠近/进入危险区/攀爬/敲击/自行清危等），命中即 FAIL。

### 密钥与路径安全

- 真实密钥**只通过环境变量或 `.env` 注入**，禁止写入源码、配置文件、git 或 release。
- 所有运行时路径**严格相对**，禁止代码/配置/索引 metadata 出现绝对路径（`path_safety.py` 强制）。
- `.env` 已在 `release_excludes` 中排除；路径审计扫描 1100+ 文件，findings=0 方可发布。

### 仍需人工完成的事项

真实图片、模型密钥、缺失规范原件（15 项地灾专项规范）和专业抽样复核，仍需由项目使用方或具备资质的专业人员提供与完成。

---

**最近一次本地验证（2026-08-04）**：`93 passed, 1 skipped`（含 13 个新增专业语义正确性测试）。本轮完成专业优化：造价改为三模式门控（no_price 默认 / parametric 硬门槛 / quota_based 拒绝）；灾种主 1 备选 2、evidence_insufficient 不作灾种；风险分级、无承灾体不给综合高风险；多图 image_id 去重分批合并、证据可追溯；知识库片段注入推理；/analyze 返回前过安全门禁。真实模型（MiniMax-M3）端到端实测：单图约 64s、双图约 119s 返回完整 12 维度结果。详见 `测试/本轮专业优化报告.md`。
