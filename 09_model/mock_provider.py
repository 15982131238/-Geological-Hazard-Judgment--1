"""
09_model/mock_provider.py - 离线 / 自动化测试用模型 Provider

- 不发起任何外部网络调用；
- 提供 deterministic 占位返回；
- 让端到端 pipeline 可在无 API key 时跑通；
- 必须明确在响应 model_version 中标注 "mock"。
"""

from __future__ import annotations
import json
import os
import time
from typing import Any, Dict, Optional

from .base_provider import (
    BaseProvider, ModelCallRequest, ModelCallResponse, ModelError,
)


class MockProvider(BaseProvider):
    name = "mock"

    def __init__(self, deterministic_payload: Optional[Dict[str, Any]] = None):
        self._payload = deterministic_payload

    def is_configured(self) -> bool:
        return True

    def chat(self, req: ModelCallRequest) -> ModelCallResponse:
        t0 = time.time()
        text = self._render(req)
        latency = int((time.time() - t0) * 1000)
        return ModelCallResponse(
            text=text,
            parsed=None,
            schema_pass=None,
            model_name="mock-" + req.model_role,
            model_version="mock-1.0.0",
            latency_ms=latency,
            cost_estimate_cny=0.0,
            raw={"provider": "mock"},
        )

    def _render(self, req: ModelCallRequest) -> str:
        if self._payload is not None:
            return json.dumps(self._payload, ensure_ascii=False)

        # 默认骨架：离线演示/自动化测试用达标样例（离线崩塌示例，结构键与真实输出一致）
        # 注：仅 mock 通道使用；真实分析永远走 MiniMax，无降级含义
        n_imgs = max(1, len(req.images_base64))
        if req.model_role == "vision":
            data = {
                "summary": "该段公路内侧岩质陡坡存在危岩落石隐患，坡高约15~25m，现状局部掉块，需专业核查。",
                "geological_narrative": (
                    "该段公路以路堑形式从岩质斜坡坡脚通过，边坡为路基内侧挖方边坡，坡高约15~25m，"
                    "坡度约55~70°。基岩裸露，为中厚层状砂岩夹泥岩，单层厚5~30cm，表层2~3m风化破碎，"
                    "坡面中部掏蚀成深0.3~0.6m凹腔，上部形成悬挑危岩。岩体发育两组裂隙，一组顺坡向陡倾，"
                    "倾角约65~80°，间距0.5~1.5m，张开1~5cm；岩体较破碎，呈层状碎裂结构。坡脚堆积近期"
                    "崩落块碎石，块径一般5~20cm，个别最大者可达40cm，方量约10~20m3。降雨入渗与差异风化"
                    "为主要诱发因素，坡脚紧邻行车道，直接威胁过往车辆行人。综上所述，该处为小型岩质崩塌，"
                    "危岩较发育、危害大，失稳模式以坠落式为主。"),
                "geological_conditions": [
                    {"dimension": "坡体形态", "observation": "直线形陡坡，坡高约15~25m，坡度约55~70°",
                     "interpretation": "高陡临空条件利于危岩发育", "source_type": "image",
                     "source_ids": ["IMG-001"], "confidence": "medium"},
                    {"dimension": "岩性", "observation": "基岩裸露，中厚层状砂岩夹泥岩，单层厚5~30cm",
                     "interpretation": "软硬互层差异风化明显", "source_type": "image",
                     "source_ids": ["IMG-001"], "confidence": "medium"},
                    {"dimension": "风化卸荷", "observation": "表层2~3m风化破碎，坡面中部凹腔深0.3~0.6m",
                     "interpretation": "差异风化形成凹腔与悬挑", "source_type": "image",
                     "source_ids": ["IMG-001"], "confidence": "medium"},
                    {"dimension": "层理节理", "observation": "两组裂隙，一组顺坡向陡倾约65~80°，间距0.5~1.5m，张开1~5cm",
                     "interpretation": "不利结构面组合构成坠落条件", "source_type": "image",
                     "source_ids": ["IMG-001"], "confidence": "medium"},
                    {"dimension": "坡脚坡顶", "observation": "坡脚堆积块碎石，块径一般5~20cm，个别最大者可达40cm",
                     "interpretation": "近期掉块活动迹象", "source_type": "image",
                     "source_ids": ["IMG-001"], "confidence": "medium"},
                    {"dimension": "水文渗水", "observation": "裂隙面局部湿润，未见明显线流",
                     "interpretation": "雨季裂隙充水可能加剧失稳", "source_type": "inference",
                     "source_ids": ["IMG-001"], "confidence": "low"},
                ],
                "observations_summary": (
                    "坡体为砂岩夹泥岩互层陡坡，坡高约15~25m，表层2~3m风化破碎，凹腔悬挑发育，"
                    "坡脚堆积近期崩落块碎石，仍处于不稳定活动状态，需持续监测并专业核查。"),
                "cause_chain": [
                    {"stage": "基础地质条件", "statement": "砂岩夹泥岩软硬互层，差异风化明显",
                     "source_type": "inference", "source_ids": ["IMG-001"], "confidence": "medium"},
                    {"stage": "失稳机制", "statement": "凹腔悬挑加裂隙切割，坠落式失稳为主",
                     "source_type": "inference", "source_ids": ["IMG-001"], "confidence": "medium"},
                ],
                "immediate_actions": [
                    "设置警戒标志，禁止人员在坡脚长时间停留",
                    "向交通运输主管部门报告隐患情况",
                ],
                "prohibited_actions": [
                    "禁止非专业人员进入坡面清理危岩",
                    "禁止在坡脚违规开挖或堆载",
                ],
                "treatment_options": {
                    "immediate_safety": ["设置警戒标志，禁止人员在坡脚停留"],
                    "within_24h": ["安排专业人员开展危岩排查"],
                    "within_7d": ["编制危岩防治方案"],
                    "permanent_options": [
                        {"option_name": "方案A：清危+被动防护（应急）",
                         "target_mechanism": "清除凹腔悬挑危岩源，坡脚被动拦挡",
                         "applicable_when": ["危岩规模小、需快速消除威胁"],
                         "not_applicable_when": ["危岩体规模大需系统加固"],
                         "prerequisite_investigation": ["危岩体规模与边界核查"],
                         "main_work_items": ["坡面清危与外运", "坡脚被动防护网"],
                         "construction_risks": ["清危诱发掉块"],
                         "residual_risks": ["坡面后续风化掉块"],
                         "recommendation_level": "recommended", "evidence_ids": ["IMG-001"]},
                        {"option_name": "方案B：主动防护+截排水（常规）",
                         "target_mechanism": "主动网覆盖坡面抑制风化掉块，截排水减少入渗",
                         "applicable_when": ["坡面整体较破碎、掉块面广"],
                         "not_applicable_when": ["坡面极不规则难以挂网"],
                         "prerequisite_investigation": ["坡面防护面积测量"],
                         "main_work_items": ["坡面主动防护网", "截排水沟"],
                         "construction_risks": ["高空作业风险"],
                         "residual_risks": ["防护网需周期维护"],
                         "recommendation_level": "alternative", "evidence_ids": ["IMG-001"]},
                        {"option_name": "方案C：锚索框架+局部支挡（加强）",
                         "target_mechanism": "锚固加固危岩带并局部支挡反压",
                         "applicable_when": ["危岩带规模大、承灾体重要"],
                         "not_applicable_when": ["小型掉块经济性不匹配"],
                         "prerequisite_investigation": ["岩体力学参数与锚固条件"],
                         "main_work_items": ["锚索框架", "局部支挡"],
                         "construction_risks": ["成孔穿越破碎带"],
                         "residual_risks": ["锚固体系长期防腐维护"],
                         "recommendation_level": "not_recommended", "evidence_ids": ["IMG-001"]},
                    ],
                    "construction_risks_overall": ["高空与坡面作业安全风险"],
                    "residual_risks_overall": ["风化作用长期存在需周期巡查"],
                },
                "hazard_type": {
                    "primary": "崩塌/危岩/落石（风化剥落型）",
                    "alternatives": ["不稳定斜坡（表层剥落型）"],
                    "confidence": "medium",
                    "supporting_evidence": ["凹腔与悬挑发育", "坡脚近期崩落堆积"],
                    "contradictory_evidence": [],
                    "missing_key_evidence": ["坡顶裂缝情况", "比例尺"],
                    "dominant_threat": "危岩掉块威胁坡脚公路通行车辆与行人",
                    "needs_field_verification": True,
                },
                "schema_version": "2.0.0",
                "task_id": "MOCK_TASK",
                "language": "zh-CN",
                "image_quality": {
                    "overall": "partially_usable",
                    "images": [
                        {"image_id": f"IMG-{i+1:03d}", "quality": "partially_usable",
                         "reasons": ["mock"], "exif_orientation_ok": True,
                         "duplicate_of": None, "image_hash": ""}
                        for i in range(n_imgs)
                    ],
                },
                "observations": [
                    {
                        "obs_id": "OBS-001",
                        "image_id": f"IMG-001",
                        "visible_fact": "坡面中部凹腔深0.3~0.6m，上部砂岩悬挑，坡脚堆积块径一般5~20cm的近期崩落块碎石。",
                        "fact_kind": "rockfall",
                        "confidence_level": "low",
                        "visibility_limit": "离线演示样例，非真实图片分析",
                        "scaled_metric_available": False,
                    }
                ],
                "hazard_candidates": [
                    {
                        "candidate_id": "HC-1",
                        "name": "崩塌/危岩/落石（风化剥落型）",
                        "rank": 1,
                        "confidence_score": 0.7,
                        "supporting_evidence": ["凹腔与悬挑发育", "坡脚近期崩落堆积"],
                        "contradictory_evidence": [],
                        "alternative_explanations": ["不稳定斜坡（表层剥落型）"],
                        "missing_key_evidence": ["坡顶裂缝情况", "比例尺"],
                        "needs_field_verification": True,
                        "needs_monitoring": True,
                        "needs_investigation": True,
                        "emergency_implication": "watch",
                    }
                ],
                "alternative_explanations": ["不稳定斜坡（表层剥落型）"],
                "emergency_screening": {
                    "level": "E2",
                    "is_statutory_grade": False,
                    "entry_conditions": ["mock"],
                    "exclusion_conditions": [],
                    "escalation_conditions": ["新增异常事实"],
                    "user_text": "存在危岩落石隐患，避免人员在坡脚停留，尽快安排专业核查。",
                    "professional_text": "建议开展危岩专项排查，评估防治方案。",
                    "mandatory_review": False,
                },
                "hazard": {"score": "medium", "rationale": "mock", "evidence_ids": ["OBS-001"], "is_statutory_conclusion": False},
                "exposure": {"score": "low", "rationale": "mock", "evidence_ids": [], "is_statutory_conclusion": False},
                "vulnerability": {"score": "low", "rationale": "mock", "evidence_ids": [], "is_statutory_conclusion": False},
                "consequences": {"score": "low", "rationale": "mock", "evidence_ids": [], "is_statutory_conclusion": False},
                "overall_risk": {"score": "medium", "rationale": "mock", "evidence_ids": [], "is_statutory_conclusion": False},
                "action_plan": {
                    "immediate": [],
                    "within_24h": [],
                    "within_7d": ["mock 流程验证"],
                    "long_term": [],
                },
                "cost_estimate": {
                    "mode": "no_price",
                    "can_numeric_total": False,
                    "preliminary_estimate": {
                        "low": 15, "high": 300,
                        "per_option": [
                            {"option": "A", "label": "应急", "low": 15, "high": 30},
                            {"option": "B", "label": "常规", "low": 40, "high": 80},
                            {"option": "C", "label": "加强", "low": 150, "high": 300},
                        ],
                        "basis": "离线演示估算：方案A清危+被动防护；方案B主动网+截排水；方案C锚索框架+抗滑桩，按单价经验区间估算",
                    },
                    "data_completeness_score": 0.0,
                    "currency": None, "price_base_date": None, "region": None,
                    "quota_source": None, "price_source": None,
                    "quantity_basis": None, "cost_items": [], "cost_summary": {},
                    "exclusions": [], "key_cost_drivers": [], "value_engineering": [],
                    "accuracy_note": "离线演示估算，非正式预算；正式估算需补充地区单价与工程量。",
                    "human_review_status": "pending",
                },
                "compliance_statement": {
                    "statutory_grade": "not_determinable_from_image",
                    "design_status": "concept_only_not_for_construction",
                    "human_review_required": True,
                    "standard_basis": [],
                },
            }
            return json.dumps(data, ensure_ascii=False)

        # 文本/Embedding/Rerank
        if req.model_role == "embedding":
            return json.dumps([0.0] * 8, ensure_ascii=False)
        if req.model_role == "reranker":
            return json.dumps([0.5] * 8, ensure_ascii=False)
        # 普通文本
        return "mock-text-response"
