# 输出字段结构（单一事实源）

模型必须输出**一个 JSON 对象**，包含下列全部字段。字段名英文、值中文。
本文件是字段定义的唯一事实源；修改字段定义只改这里。

## 一、字段清单

| 字段 | 类型 | 必填 | 用途与填法 |
|---|---|---|---|
| image_quality | object | 是 | `{overall, note}`；overall：usable_for_assessment/partially_usable/description_only/unusable；note 写光照、遮挡、比例尺缺失等 |
| summary | string | 是 | 一句话概述（30~60字）：位置+坡型+灾种+现状 |
| hazard_type | object | 是 | `{primary, alternatives, confidence, supporting_evidence, contradictory_evidence, missing_key_evidence, dominant_threat, needs_field_verification}`；primary 只能一个；alternatives ≤2 |
| risk_assessment | object | 是 | `{hazard_likelihood, exposure, consequence, overall_risk, urgency_level, urgency_rationale}`；四个 level 必须给 low/medium/high/extreme 具体等级，禁止 unknown |
| geological_conditions | array | 是 | 每项 `{dimension, observation, interpretation, source_type, source_ids, confidence}`；dimension 枚举：岩性/岩体结构/层理节理/风化卸荷/坡体形态/裂缝变形/水文渗水/坡脚坡顶/植被人工扰动 |
| geological_narrative | string | 是 | 专业描述段落，按七段骨架写作（见《hazard_narrative_templates.md》），180~300字（崩塌≤350、泥石流≤330） |
| cause_chain | array | 是 | 每项 `{stage, statement, source_type, source_ids, confidence}`；stage 枚举：基础地质条件/长期弱化/近期诱发/失稳机制/当前活动迹象/灾害链/待验证条件 |
| observations_summary | string | 是 | 现场观察总结 2~4 句连贯段落 |
| treatment_options | object | 是 | `{immediate_safety, within_24h, within_7d, permanent_options[3], construction_risks_overall, residual_risks_overall}`；permanent_options 固定方案A应急/方案B常规/方案C加强 |
| cost_assessment | object | 是 | `{mode, readiness_level, preliminary_estimate{low,high,per_option,basis}, main_cost_components, quantity_formulas, key_cost_drivers, cost_summary, accuracy_note}`；mode 默认 no_price |
| immediate_actions | array | 是 | 立即措施；E3/E4 必须含撤离、警戒、报告、专业核查 |
| prohibited_actions | array | 是 | 禁止事项（禁止进入危险区、禁止擅自清危开挖等） |
| normative_references | array | 是 | 每项 `{standard_number, standard_name, source_relative_path, chunk_id, page_number, status, excerpt}`；无命中给 [] |

## 二、字段间引用关系

- `hazard_type.supporting_evidence / contradictory_evidence` 的每条注明依据来源，与 observations 编号对应。
- `geological_conditions[].source_ids` → 填 `IMG-001` 等图片编号（仅此字段填编号，正文禁止出现）。
- `cause_chain[].source_ids` → 同上。
- `treatment_options.permanent_options[].evidence_ids` → 引用地质条件依据（如关键 dimension 名）。
- `risk_assessment` 四个等级必须与 `geological_conditions` 的证据和 `hazard_type` 结论方向一致：
  narrative 写"危害大"则 exposure/overall_risk 不得为 low。

## 三、字段级好/坏范例（7 组）

1. summary
   ✓ 该段公路内侧岩质陡坡存在危岩落石隐患，坡高15~25m，现状局部掉块，需专业核查。
   ✗ 图片显示一个边坡，看起来比较危险。（来源标注+无数值+口语）
2. geological_conditions[].observation
   ✓ 基岩裸露，中厚层状砂岩夹泥岩，岩层倾向坡外约10~25°。
   ✗ 岩石风化比较严重，看起来很破碎。（无岩性名、无产状数值）
3. geological_conditions[].interpretation
   ✓ 软硬互层差异风化明显，泥岩凹进形成凹腔，上部砂岩悬挑，具备坠落式危岩条件。
   ✗ 应该是风化引起的。（断言无解释、口语）
4. geological_narrative
   ✓ 该段公路以路堑形式从岩质斜坡坡脚通过，坡高约15~25m，坡度约55~70°。基岩裸露……综上所述，该处为小型岩质崩塌，危岩较发育、危害大，失稳模式以坠落式为主。
   ✗ 这段边坡高约20米，很陡，经常掉石头，需要注意安全。（口语+无结构+无定性收尾）
5. immediate_actions
   ✓ ["设置警戒标志，禁止人员在坡脚停留", "向交通运输主管部门报告隐患情况"]
   ✗ ["注意安全"]（空泛不可执行）
6. cost_assessment.preliminary_estimate
   ✓ {low:15, high:30, per_option:[{option:A,…},{option:B,…},{option:C,…}], basis:"清危方量约500~1500m3×单价80~180元/m3…"}
   ✗ {low:0, high:0, basis:"需要详细勘察后确定"}（以缺资料为由拒绝暂估）
7. prohibited_actions
   ✓ ["禁止非专业人员进入坡面清理危岩", "禁止在坡脚违规开挖或堆载"]
   ✗ ["不要做危险的事情"]（不可执行）

## 四、AI 输出前自检清单（10 条，逐条过完再输出）

1. 20 个字段是否全部在场且类型正确？必填字段有无空值/空数组（确实无法观察的例外须在 uncertainties 说明）？
2. hazard_type.primary 是否只有一个？是否与 narrative、risk_assessment 结论一致？
3. geological_narrative 是否 180~300 字（崩塌≤350/泥石流≤330）、七段骨架、定量参数达标（崩塌≥6/滑坡≥8/泥石流≥9）？
4. narrative 是否以位置关系句开头、以"综上所述"或稳定状态句收尾？
5. 是否出现黑名单词（图片/图中/照片/用户描述/AI/看起来/比较/较为/建议加强监测等）？出现即改写。
6. 是否出现"我重新分析/我看到/我判断/让我"等第一人称过程叙述？出现即删。
7. 数值是否全部带区间或"约"，无裸精确单值（用户给的除外）？单位是否规范（m/cm/°/m3/Km2/万m3）？
8. risk_assessment 四个等级是否都是具体枚举值？是否与 narrative 定性方向一致？
9. immediate_actions 是否可执行？E3/E4 是否含撤离警戒报告核查四件套？
10. 输出是否为纯 JSON（无 Markdown 代码块、无 JSON 前后的任何自然语言）？
