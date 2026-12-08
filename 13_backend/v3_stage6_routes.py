"""
地灾隐患智能判读系统 v3.0 — Stage 6 交互式输出与人机协同路由模块（零新增第三方依赖）
同时挂载到 13_backend/app.py 与 13_backend/app_v2.py，避免膨胀既有巨石入口。

提供能力：
  1. compute_review_diff(ai_snapshot, verified_payload) — 纯函数：生成“AI初判 vs 人工复核”红蓝字段级差异；
  2. build_sse_frame(event, payload) — 标准 SSE 帧编码器；
  3. create_stage6_router(auth_dep, get_task_fn, get_record_fn, update_record_fn, cost_recalc_fn) —
     按现有项目的真实鉴权与数据存取回调装配 4 条安全端点：
       - GET  /api/v3/kb/clause/{chunk_id}       规范原文精确溯源
       - GET  /api/v3/kb/clause-lookup           旧记录按规范编号兜底溯源
       - GET  /api/v3/tasks/{task_id}/stream     5 步专家分析透明进度 SSE 流
       - POST /api/v3/cost/recalculate           50ms 确定性动态追问重算 + 留痕 diff
"""
from __future__ import annotations

import asyncio
import importlib
import json
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import sys as _sys
from pathlib import Path as _P
_ROOT_S6 = _P(__file__).resolve().parent.parent
if str(_ROOT_S6) not in _sys.path:
    _sys.path.insert(0, str(_ROOT_S6))

kb_fts5 = importlib.import_module("03_core.kb_fts5")
retrieval_mod = importlib.import_module("03_core.retrieval")

DIFF_WATCH_FIELDS: List[tuple[str, str]] = [
    ("hazard_type", "灾害类型"),
    ("urgency_level", "紧急程度/风险等级"),
    ("risk_level", "综合风险定级"),
    ("one_line_conclusion", "核心研判结论"),
    ("emergency_action", "紧急处置措施"),
    ("recommended_plan", "推荐治理方案"),
    ("recommended_cost_range", "推荐方案造价区间"),
    ("cost_readiness_level", "造价就绪度"),
]

# 长任务 SSE 心跳周期（秒）：状态未变化时每 N 秒发一行 ": keep-alive" 注释，
# 防止 Nginx/企业防火墙把空闲 TCP 连接掐断（EventSource 规范忽略注释行）。
SSE_HEARTBEAT_SEC: float = 15.0

SSE_STAGE_MAP: Dict[str, tuple[int, str, str]] = {    "queued":      (10, "vision",      "1/5 任务已受理，准备提取现场照片病害特征..."),
    "pending":     (12, "vision",      "1/5 任务已受理，准备提取现场照片病害特征..."),
    "vision":      (28, "vision",      "1/5 正在识别照片病害特征与空间位置..."),
    "running":     (45, "rag",         "2/5 正在检索公路地灾与边坡防治规范条款..."),
    "rag":         (52, "rag",         "2/5 正在检索公路地灾与边坡防治规范条款..."),
    "reasoning":   (72, "reasoning",   "3/5 正在推演失稳机理、风险等级与分期方案..."),
    "cost":        (88, "cost_safety", "4/5 正在核算三档造价并执行防越权安全校验..."),
    "safety":      (94, "cost_safety", "5/5 正在完成法定分级锁与输出合规复核..."),
    "done":        (100, "complete",   "5/5 判读完成，已通过安全与造价纪律校验"),
    "completed":   (100, "complete",   "5/5 判读完成，已通过安全与造价纪律校验"),
    "succeeded":   (100, "complete",   "5/5 判读完成，已通过安全与造价纪律校验"),
    "failed":      (100, "error",      "判读任务执行失败，请查看异常详情"),
    "error":       (100, "error",      "判读任务执行失败，请查看异常详情"),
}


def build_sse_frame(event_name: str, payload: Dict[str, Any]) -> str:
    data = json.dumps(payload, ensure_ascii=False)
    return f"event: {event_name}\ndata: {data}\n\n"


def _flatten_display_value(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (str, int, float, bool)):
        return str(val).strip()
    if isinstance(val, list):
        return "；".join(_flatten_display_value(x) for x in val if x is not None)
    if isinstance(val, dict):
        if "min" in val and "max" in val:
            unit = val.get("unit") or "万元"
            return f"{val['min']}~{val['max']} {unit}"
        return json.dumps(val, ensure_ascii=False, sort_keys=True)
    return str(val)


def compute_review_diff(
    ai_snapshot: Optional[Dict[str, Any]],
    verified_payload: Optional[Dict[str, Any]],
    watch_fields: Optional[List[tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """生成“AI初判 vs 工程师复核”红蓝双轨结构化留痕"""
    base = ai_snapshot if isinstance(ai_snapshot, dict) else {}
    curr = verified_payload if isinstance(verified_payload, dict) else {}
    fields = watch_fields or DIFF_WATCH_FIELDS

    changes: List[Dict[str, str]] = []
    for key, label in fields:
        ai_txt = _flatten_display_value(base.get(key))
        ver_txt = _flatten_display_value(curr.get(key))
        if ai_txt != ver_txt and (ai_txt or ver_txt):
            changes.append({
                "field": key,
                "label": label,
                "ai_value": ai_txt or "（空）",
                "verified_value": ver_txt or "（已清空）",
            })

    return {
        "has_changes": len(changes) > 0,
        "diff_count": len(changes),
        "changes": changes,
    }


def _default_deterministic_cost_recalc(
    hazard_type: str,
    urgency_level: str,
    field_params: Dict[str, Any],
    base_cost: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    兜底确定性工程量-单价估算器（当调用方未注入自定义 cost_engine 适配函数时使用）：
    严格遵守三档区间估算纪律（A应急 / B常规推荐 / C永久根治），不虚构固定精确报价。
    """
    height_m = max(2.0, min(120.0, float(field_params.get("slope_height_m") or 12.0)))
    length_m = max(5.0, min(500.0, float(field_params.get("affected_length_m") or 30.0)))
    area_m2 = round(height_m * length_m, 1)

    geo_factor_map = {
        "软弱土体/松散堆积": 1.25,
        "破碎岩体/节理发育": 1.15,
        "中风化较完整岩体": 0.90,
        "硬质完整岩体": 0.78,
    }
    traffic_factor_map = {
        "高速公路/国省干线主通道": 1.20,
        "一般县乡公路": 1.00,
        "低交通量支线": 0.88,
    }
    geo_mult = geo_factor_map.get(str(field_params.get("rock_soil_type") or ""), 1.0)
    traffic_mult = traffic_factor_map.get(str(field_params.get("road_grade") or ""), 1.0)
    urgency_mult = 1.25 if str(urgency_level or "").upper() in {"E4", "极高"} else 1.10 if str(urgency_level or "").upper() in {"E3", "高"} else 1.0

    factor = geo_mult * traffic_mult * urgency_mult

    # 单位面积综合指标区间（元/m² -> 万元）
    plan_a_min = round(area_m2 * 180 * factor / 10000, 1)
    plan_a_max = round(area_m2 * 320 * factor / 10000, 1)
    plan_b_min = round(area_m2 * 650 * factor / 10000, 1)
    plan_b_max = round(area_m2 * 1150 * factor / 10000, 1)
    plan_c_min = round(area_m2 * 1400 * factor / 10000, 1)
    plan_c_max = round(area_m2 * 2400 * factor / 10000, 1)

    return {
        "mode": "field_calibrated_range",
        "cost_readiness_level": "calibrated_with_field_params",
        "estimated_area_m2": area_m2,
        "factor_applied": round(factor, 2),
        "basis_note": f"按现场复核坡高 {height_m:g}m × 影响长度 {length_m:g}m（折算处置面积约 {area_m2:g} m²）确定性区间重算，最终以施工图预算为准",
        "plans": {
            "A": {"label": "A档 · 应急排险与临时防护", "min_wan": max(1.0, plan_a_min), "max_wan": max(2.0, plan_a_max)},
            "B": {"label": "B档 · 常规推荐工程治理",   "min_wan": max(3.0, plan_b_min), "max_wan": max(6.0, plan_b_max)},
            "C": {"label": "C档 · 永久高标综合根治",   "min_wan": max(8.0, plan_c_min), "max_wan": max(15.0, plan_c_max)},
        },
        "recommended_range_text": f"{max(3.0, plan_b_min)}~{max(6.0, plan_b_max)} 万元",
    }


class RecalculateRequest(BaseModel):
    record_id: Optional[str] = None
    hazard_type: str = ""
    urgency_level: str = ""
    field_parameters: Dict[str, Any] = Field(default_factory=dict)
    ai_initial_snapshot: Optional[Dict[str, Any]] = None
    current_payload: Optional[Dict[str, Any]] = None
    reason: str = ""
    persist: bool = False


def create_stage6_router(
    auth_dep: Callable[..., Any],
    get_task_fn: Optional[Callable[[str, Any], Optional[Dict[str, Any]]]] = None,
    get_record_fn: Optional[Callable[[str, Any], Optional[Dict[str, Any]]]] = None,
    update_record_fn: Optional[Callable[[str, Dict[str, Any], Any], Optional[Dict[str, Any]]]] = None,
    cost_recalc_fn: Optional[Callable[[str, str, Dict[str, Any], Optional[Dict[str, Any]]], Dict[str, Any]]] = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v3", tags=["v3-stage6"])

    @router.get("/kb/clause/{chunk_id:path}")
    async def api_get_standard_clause(chunk_id: str, _user: Any = Depends(auth_dep)):
        """按 chunk_id 精确返回规范原文切片，支撑前端点击规范编号弹出原文抽屉"""
        getter = getattr(retrieval_mod, "get_standard_clause", None)
        clause = getter(chunk_id) if callable(getter) else None
        if not clause:
            raise HTTPException(status_code=404, detail=f"未找到规范条文切片: {chunk_id}")
        return {"ok": True, "clause": clause}

    @router.get("/kb/clause-lookup")
    async def api_lookup_standard_clause(
        q: str = Query(..., min_length=2, max_length=120),
        hazard_category: Optional[str] = Query(default=None),
        _user: Any = Depends(auth_dep),
    ):
        """兼容历史记录（无 chunk_id 时按规范编号+关键词返回最匹配原文切片）"""
        fts_db = getattr(retrieval_mod, "DEFAULT_FTS5_DB", None)
        if fts_db is not None and fts_db.exists():
            store = kb_fts5.FTS5KnowledgeStore(fts_db)
            hits = store.search(q, top_k=3, hazard_category=hazard_category)
        else:
            hits = []
        if not hits:
            raise HTTPException(status_code=404, detail="未检索到匹配规范条文")
        return {"ok": True, "clause": hits[0], "alternatives": hits[1:]}

    @router.get("/tasks/{task_id}/stream")
    async def api_task_progress_stream(
        task_id: str,
        poll_interval: float = Query(default=0.8, ge=0.2, le=5.0),
        max_wait_sec: float = Query(default=120.0, ge=5.0, le=300.0),
        user: Any = Depends(auth_dep),
    ):
        """5 步专家分析透明进度 SSE 流（前端通过 fetch + Bearer 消费，绝不裸奔免鉴权）"""
        if get_task_fn is None:
            raise HTTPException(status_code=501, detail="任务状态查询适配器未装配")

        # 先同步校验权限与任务存在性，404/403 直接走标准 HTTP 状态码
        first_task = get_task_fn(task_id, user)
        if first_task is None:
            raise HTTPException(status_code=404, detail="任务不存在或无权访问")

        async def event_generator():
            elapsed = 0.0
            last_signature = None
            last_emit = 0.0
            task_obj = first_task

            while elapsed <= max_wait_sec:
                status = str(task_obj.get("status") or "running").lower()
                pct, stage_key, default_msg = SSE_STAGE_MAP.get(
                    status, (50, "reasoning", "正在执行多阶段工程判读...")
                )
                msg = str(task_obj.get("stage_message") or default_msg)
                partial: Dict[str, Any] = {}
                if task_obj.get("annotations"):
                    partial["annotations_count"] = len(task_obj["annotations"])
                if task_obj.get("kb_hits"):
                    partial["kb_hits_count"] = len(task_obj["kb_hits"])

                sig = (status, pct, msg, partial.get("annotations_count"), partial.get("kb_hits_count"))
                if sig != last_signature:
                    last_signature = sig
                    last_emit = elapsed
                    yield build_sse_frame("progress", {
                        "task_id": task_id,
                        "status": status,
                        "stage": stage_key,
                        "percent": pct,
                        "message": msg,
                        "partial": partial,
                    })
                elif elapsed - last_emit >= SSE_HEARTBEAT_SEC:
                    # 长任务心跳：企业代理/防火墙会掐断空闲 TCP，周期发 SSE 注释行
                    # （": keep-alive\n\n" 被 EventSource 规范忽略，不影响前端解析）
                    last_emit = elapsed
                    yield ": keep-alive\n\n"

                if status in {"done", "completed", "succeeded"}:
                    yield build_sse_frame("complete", {
                        "task_id": task_id,
                        "status": status,
                        "percent": 100,
                        "result": task_obj.get("result") or task_obj.get("result_json") or {},
                    })
                    return
                if status in {"failed", "error"}:
                    yield build_sse_frame("error", {
                        "task_id": task_id,
                        "status": status,
                        "error": str(task_obj.get("error") or "判读失败"),
                    })
                    return

                await asyncio.sleep(poll_interval)
                elapsed += poll_interval
                next_task = get_task_fn(task_id, user)
                if next_task is None:
                    yield build_sse_frame("error", {"task_id": task_id, "error": "任务已被删除或不可访问"})
                    return
                task_obj = next_task

            yield build_sse_frame("timeout", {"task_id": task_id, "message": "进度监听超时，请刷新查看最终结果"})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                # Nginx 原生识别：无需改全局 proxy_buffering 即可对该接口关闭缓冲，
                # 否则响应被攒满 4/8KB 才下发，前端进度条全程不动、结束时一次性闪完。
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/cost/recalculate")
    async def api_recalculate_cost(req: RecalculateRequest, user: Any = Depends(auth_dep)):
        """
        50ms 确定性动态追问造价重算 + 红蓝留痕差异生成：
          - 0 大模型调用；
          - 若 persist=True 且记录已锁定（status == locked），严格返回 409 拒绝改写，守住状态锁红线。
        """
        recalc_impl = cost_recalc_fn or _default_deterministic_cost_recalc
        record_obj = None
        if req.record_id and get_record_fn is not None:
            record_obj = get_record_fn(req.record_id, user)
            if record_obj is None:
                raise HTTPException(status_code=404, detail="记录不存在或无权访问")
            is_locked = bool(
                record_obj.get("is_locked")
                or str(record_obj.get("status") or "").lower() == "locked"
            )
            if req.persist and is_locked:
                raise HTTPException(status_code=409, detail="记录已锁定上报，禁止通过重算接口覆盖")

        ai_snapshot = req.ai_initial_snapshot or (record_obj.get("ai_initial_snapshot") if isinstance(record_obj, dict) else None) or {}
        working = dict(req.current_payload or ai_snapshot)

        hazard_type = req.hazard_type or str(working.get("hazard_type") or "")
        urgency = req.urgency_level or str(working.get("urgency_level") or working.get("risk_level") or "")

        recalc_result = recalc_impl(hazard_type, urgency, req.field_parameters, working.get("cost_estimation"))
        # 桥接 fn 返回 None（入参不足）时回退内置确定性区间估算器
        if recalc_result is None:
            recalc_result = _default_deterministic_cost_recalc(hazard_type, urgency, req.field_parameters, None)
        working["field_parameters"] = dict(req.field_parameters)
        working["cost_estimation"] = recalc_result
        working["recommended_cost_range"] = recalc_result.get("recommended_range_text") or ""
        working["cost_readiness_level"] = recalc_result.get("cost_readiness_level") or "calibrated_with_field_params"

        diff_report = compute_review_diff(ai_snapshot, working)
        # 复核人解析：current_user() 返回 {uid, role, name}（project_auth.current_user
        # 契约）；兼容 real_name/username 历史形态。禁止出现 "None" 展示（实机抓出）。
        if isinstance(user, dict):
            reviewer_name = (
                user.get("real_name")
                or user.get("username")
                or user.get("name")
                or ""
            )
        else:
            reviewer_name = (
                getattr(user, "real_name", None)
                or getattr(user, "username", None)
                or getattr(user, "name", None)
                or ""
            )
        if not str(reviewer_name).strip():
            reviewer_name = f"用户#{user.get('uid', '?')}" if isinstance(user, dict) else "工程师"
        review_audit = {
            "reviewer": str(reviewer_name),
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "reason": req.reason or "基于现场补充参数完成三档造价确定性校核",
            "diff": diff_report,
        }

        persisted = False
        if req.persist and req.record_id and update_record_fn is not None:
            update_record_fn(
                req.record_id,
                {
                    "ai_initial_snapshot": ai_snapshot,
                    "verified_payload": working,
                    "review_audit": review_audit,
                },
                user,
            )
            persisted = True

        return {
            "ok": True,
            "persisted": persisted,
            "cost_estimation": recalc_result,
            "review_audit": review_audit,
        }

    return router
