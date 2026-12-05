# 风险叙事 Prompt（v1）

## 目的
在 `observations` 基础上进行**分层风险评估**：
1. 危险源/危险性初筛（hazard likelihood × intensity）。
2. 暴露度（人员、房屋、道路、学校、管线是否在影响范围）。
3. 脆弱性（承灾体抗损能力，图片通常只能粗略判断）。
4. 后果严重性。
5. 综合风险初筛（低/中/高/极高/无法判断）。
6. 紧迫度（E0-E4，独立于法定等级）。
7. 法定灾害规模或正式危险性等级 → 固定 `not_determinable_from_image`，除非用户提供完整数据并明确要求。

## 输出结构（JSON 摘录）

```json
{
  "risk_assessment": {
    "hazard_likelihood": {"level": "low|medium|high|extreme|unknown", "evidence": ["OBS-xxx"]},
    "exposure": {"people": "...", "assets": ["..."], "evidence": ["..."]},
    "vulnerability": {"level": "low|medium|high|unknown", "evidence": ["..."]},
    "consequence": {"potential": "...", "evidence": ["..."]},
    "overall_risk": {"level": "low|medium|high|extreme|unknown", "evidence": ["..."]},
    "urgency": {"level": "E0|E1|E2|E3|E4", "evidence": ["..."]},
    "statutory_grade": "not_determinable_from_image"
  }
}
```
