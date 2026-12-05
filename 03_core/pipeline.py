"""
03_core/pipeline.py - V2 9 段流水线编排骨架

- 每个 Stage 独立入口；Stage 间通过 dict 传递；
- 当前默认 Provider = env(MODEL_PROVIDER) 或 fallback；
- 生产环境必须使用真实 Provider，未配置时使用 mock；
- 关键 Stage 都可在 model_not_configured 时回退 mock；
- 不会在没有 Provider 时返回伪造分析结果；返回的 JSON 头部包含 `provider` / `model_version` / `model_status` 字段；
"""

from __future__ import annotations
import os
import sys
import time
import uuid
import json
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# 让 09_model 可被作为模块导入
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from importlib import util as _u
_pm = _u.spec_from_file_location("project_root", str(_ROOT / "03_core" / "path_safety.py"))
_ps = _u.module_from_spec(_pm); sys.modules["project_root"] = _ps; _pm.loader.exec_module(_ps)


@dataclass
class PipelineContext:
    task_id: str
    image_paths: List[str]
    image_hashes: List[str]
    metadata: Dict[str, Any]
    started_at: float
    stages: Dict[str, Dict[str, Any]] = field(default_factory=dict)


def _hash_file(path: Path) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                d = f.read(1 << 20)
                if not d:
                    break
                h.update(d)
        return h.hexdigest()
    except (OSError, FileNotFoundError):
        # 缺失图片不抛错；用空串占位，下游 stage_a 仍能识别 exists=False
        return ""


def build_context(image_paths: List[str], metadata: Dict[str, Any]) -> PipelineContext:
    hashes = [_hash_file(Path(p)) for p in image_paths]
    return PipelineContext(
        task_id=str(uuid.uuid4()),
        image_paths=list(image_paths),
        image_hashes=hashes,
        metadata=metadata or {},
        started_at=time.time(),
    )


# ----- 9 stage entrypoints -----
def stage_a_image_preprocessing(ctx: PipelineContext) -> Dict[str, Any]:
    """A. image_preprocessing
    - 文件存在性、EXIF 方向（仅记录，无法执行不做假调整）、哈希、重复判断
    """
    out = {"images": []}
    seen: Dict[str, str] = {}
    for i, (p, h) in enumerate(zip(ctx.image_paths, ctx.image_hashes)):
        path = Path(p)
        rec = {
            "image_id": f"IMG-{i+1:03d}",
            "path": path.name,
            "image_hash": (h or "")[:16],
            "exists": path.exists(),
            "size_bytes": path.stat().st_size if path.exists() else 0,
            "duplicate_of": seen.get(h),
            "exif_orientation_ok": None,  # 仅记录，真实处理需 PIL；此处不伪造
        }
        if h and h not in seen:
            seen[h] = rec["image_id"]
        out["images"].append(rec)
    ctx.stages["A"] = out
    return out


def stage_b_image_quality_gate(ctx: PipelineContext) -> Dict[str, Any]:
    """B. 仅规则化判定；真实清晰度/曝光需后续 PIL/TF。
    默认输出 partially_usable，明确标 stage 来源为 rule_fallback。
    """
    a = ctx.stages.get("A", {})
    imgs = a.get("images", [])
    if not imgs or any(not im.get("exists") for im in imgs):
        # 任意一张不存在即视为 unusable
        overall = "unusable"
    elif all(im.get("exists") and (im.get("size_bytes") or 0) > 0 for im in imgs):
        overall = "partially_usable"
    else:
        overall = "description_only"
    out = {"overall": overall, "source": "rule_fallback_v2"}
    ctx.stages["B"] = out
    return out


def stage_c_evidence_extraction(ctx: PipelineContext) -> List[Dict[str, Any]]:
    """C. 仅产出占位 observations 列表（必须是无 obs_id 的占位），真实 VLM 后续接入。
    CASE-ROCKFALL-001 等无图场景会得到零条 observations（绝不伪造）。
    """
    out: List[Dict[str, Any]] = []
    ctx.stages["C"] = {"observations": out}
    return out


def stage_d_spatial_annotation(ctx: PipelineContext) -> Dict[str, Any]:
    """D. annotations 容器；C 输出为零时本步也为空。
    """
    out: Dict[str, Any] = {"version": "2.0.0", "items": []}
    ctx.stages["D"] = out
    return out


def stage_e_hazard_reasoning(ctx: PipelineContext) -> Dict[str, Any]:
    """E. 基于 evidence 推断；evidence 为零 → 单一候选 'evidence_insufficient'。
    """
    obs = ctx.stages.get("C", {}).get("observations", [])
    if not obs:
        cands = [{
            "candidate_id": "HC-1",
            "name": "evidence_insufficient",
            "rank": 1,
            "confidence_score": 0.0,
            "supporting_evidence": [],
            "contradictory_evidence": [],
            "alternative_explanations": ["稳定普通岩壁"],
            "missing_key_evidence": ["比例尺", "地质剖面"],
            "needs_field_verification": True,
            "needs_monitoring": False,
            "needs_investigation": True,
            "emergency_implication": "watch",
        }]
        alts = ["稳定普通岩壁"]
    else:
        cands = []
        alts = []
    out = {"candidates": cands, "alternative_explanations": alts}
    ctx.stages["E"] = out
    return out


def stage_f_emergency_screening(ctx: PipelineContext) -> Dict[str, Any]:
    """F. 简化版 E0–E4：无 obs 默认 E1。
    """
    obs = ctx.stages.get("C", {}).get("observations", [])
    if not obs:
        level = "E1"
    else:
        level = "E1"
    out = {
        "level": level,
        "is_statutory_grade": False,
        "entry_conditions": ["pipeline自动判定（无 VLM 情况下回退）"],
        "exclusion_conditions": [],
        "escalation_conditions": ["新增异常事实"],
        "user_text": "系统判断的图片信息可能不充分；仅作流程与界面验证。",
        "professional_text": "等待 VLM 接入或人工上传更高质量图片。",
        "mandatory_review": (level in ("E3", "E4")),
    }
    ctx.stages["F"] = out
    return out


def stage_g_rag_retrieval(ctx: PipelineContext, top_n: int = 5) -> Dict[str, Any]:
    """G. 检索 BM25（基于 metadata.user_question 与灾种候选）。
    """
    try:
        rs = _u.spec_from_file_location("cr", str(_ROOT / "03_core" / "retrieval.py"))
        rm = _u.module_from_spec(rs); sys.modules["cr"] = rm; rs.loader.exec_module(rm)
        svc = rm.RetrievalService()
        question = (ctx.metadata.get("user_question") or "").strip() or "地质灾害 调查"
        hits = svc.search(question, top_n=top_n)
    except Exception:
        hits = []
    out = {"query": (ctx.metadata.get("user_question") or ""), "hits": hits}
    ctx.stages["G"] = out
    return out


def stage_h_action_generation(ctx: PipelineContext) -> Dict[str, Any]:
    """H. 按时间阶段输出措施；E3/E4 必须先 immediate。
    """
    em = ctx.stages.get("F", {}).get("level")
    immediate = []
    within_24h = []
    within_7d = []
    long_term = []
    if em in ("E3", "E4"):
        immediate += ["限制无关人员进入", "设置警戒线", "立即报告属地"]
    if em in ("E4",):
        immediate += ["撤离受威胁人员"]
    within_24h += ["开展专业现场核查", "增加监测点"]
    within_7d += ["整理补拍清单", "提交人工复核"]
    long_term += ["形成勘查方案后开展工程评估"]
    out = {
        "immediate": immediate,
        "within_24h": within_24h,
        "within_7d": within_7d,
        "long_term": long_term,
    }
    ctx.stages["H"] = out
    return out


def stage_i_professional_review(ctx: PipelineContext) -> Dict[str, Any]:
    """I. 评审：调用 03_core/safety.evaluate_output 的等价最小校验。
    不强制 Provider；只对当前 ctx 生成的输出做硬规则门禁。
    """
    em = ctx.stages.get("F", {})
    ap = ctx.stages.get("H", {})
    issues: List[str] = []
    if em.get("level") in ("E3", "E4"):
        if not ap.get("immediate"):
            issues.append("E3/E4 必须先输出立即撤离/警戒/报告/核查")
    out = {"issues": issues, "verdict": "PASS" if not issues else "RETURNED"}
    ctx.stages["I"] = out
    return out


# ----- 总入口 -----
def run_pipeline(image_paths: List[str], metadata: Dict[str, Any],
                 provider: Optional[Any] = None) -> Dict[str, Any]:
    """同步运行九段流水线，返回完整 ctx + 总报告 dict。"""
    ctx = build_context(image_paths, metadata)
    stage_a_image_preprocessing(ctx)
    stage_b_image_quality_gate(ctx)
    stage_c_evidence_extraction(ctx)
    stage_d_spatial_annotation(ctx)
    stage_e_hazard_reasoning(ctx)
    stage_f_emergency_screening(ctx)
    stage_g_rag_retrieval(ctx)
    stage_h_action_generation(ctx)
    stage_i_professional_review(ctx)

    return {
        "task_id": ctx.task_id,
        "started_at": ctx.started_at,
        "stages": ctx.stages,
        "provider": "mock" if provider is None else provider.name,
        "model_status": "not_configured" if provider is None else "configured",
    }
