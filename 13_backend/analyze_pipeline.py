"""
13_backend/analyze_pipeline.py - 图片初筛模型调用段（W3 产出链桥抽取）

从 app.py analyze() 抽取的可复用纯函数 run_image_analysis：检索 → provider 判定
（未配置 → 503）→ 垃圾小图拦截（→ 400）→ 分批视觉调用（ModelError → 402/503）→
解析（自修复 → 补全重试 → 逐字段打捞 → 调试留档）→ 合并规范化 → 规范引用兜底
注入 + 安全门禁。

不降级不伪造（与 /analyze 严格模式同款）：任何失败以 HTTPException(503/400/402/502)
抛出，绝无占位骨架返回——v2 run 端点（app_v2 POST /analysis-tasks/{id}/run）与本
模块同源，FAILED 可重试。

依赖经 deps 注入（app.py._pipeline_deps() 在请求期从模块 globals 组装）——既有
professional 测试 monkeypatch app.get_default_provider 等模块属性时打桩照常生效。
返回 {output, model, latency_ms, retrieved, batches, images_analyzed}；output 与
/analyze 出参 output 同构（含 skill/version/compliance_statement/_ext_status）。
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import HTTPException

BATCH_SIZE = 6   # 每批 ≤6 张独立分析，后端合并，不丢图


def _has_content(p: Any) -> bool:
    """判断解析结果是否含有效内容（关键字段至少一个非空）。
    防止模型保守地只给 summary、把结构化字段留空的情况被当成成功。"""
    if not isinstance(p, dict):
        return False
    gc = p.get("geological_conditions")
    cc = p.get("cause_chain") or p.get("cause_analysis")
    osum = p.get("observations_summary")
    obs = p.get("observations")
    return bool(
        (isinstance(gc, list) and len(gc) > 0) or
        (isinstance(cc, list) and len(cc) > 0) or
        (isinstance(osum, str) and len(osum.strip()) > 10) or
        (isinstance(obs, list) and len(obs) > 0)
    )


def run_image_analysis(images: List[str], metadata: Dict[str, Any],
                       deps: Dict[str, Any], task_id: str) -> Dict[str, Any]:
    """执行一次图片初筛（不降级）：成功返回结果包；失败抛 HTTPException。

    deps 键（app.py._pipeline_deps 组装）：service/get_default_provider/
    is_model_configured/MiniMaxProvider/prompt_builder/safetym/audit_event/
    collect_images_b64/filter_tiny_images/extract_json_robust/
    salvage_partial_output/merge_parsed/normalize_output/attach_retrieved_refs/
    model_error/project_version/root_dir。
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    service = deps["service"]
    audit_event = deps["audit_event"]

    # —— 检索（所有分支共用）——
    query_parts = []
    for k in ("location", "user_question", "slope_use"):
        v = metadata.get(k)
        if v:
            query_parts.append(str(v))
    for img in images[:3]:
        # images 可能是路径或 base64；只把像文本的部分用于检索
        if len(str(img)) < 200:
            query_parts.append(str(img))
    query = " ".join(query_parts) or "地质灾害图片初筛"
    retrieved = service.search(query, top_n=5)

    # —— 路径 1：未配置真实模型 ——
    # 用 is_model_configured()（已排除 mock）判断，而非 provider.is_configured()，
    # 否则 MockProvider 总是 True 会让纯未配置场景被误判为 mock 模式。
    provider = None
    try:
        provider = deps["get_default_provider"]()
    except Exception as e:
        sys.stderr.write(f"provider init error: {e}\n")

    if not deps["is_model_configured"]() or (provider is not None and provider.name == "mock"):
        audit_event("analyze", task_id, {
            "mode": "model_not_configured",
            "images": len(images),
            "retrieved_count": len(retrieved),
        })
        raise HTTPException(
            status_code=503,
            detail="模型服务未配置（缺 MINIMAX_API_KEY）。请联系管理员在服务器配置密钥后重试，不返回伪造结果。",
        )

    # —— 真实模型 ——
    images_meta = deps["collect_images_b64"](images)
    # 垃圾小图拦截：8×8 之类的占位图模型无法产出有效分析（曾导致 85s 空转后误降级），
    # 先明确拒绝并提示上传真实照片。仅对真实 MiniMaxProvider 生效：Fake/Mock provider
    # 不产生费用，离线测试可继续用小像素图。
    MiniMaxProvider = deps["MiniMaxProvider"]
    if isinstance(provider, MiniMaxProvider):
        _tiny = deps["filter_tiny_images"](images_meta)
    else:
        _tiny = {"kept": images_meta, "rejected": 0, "min_side": None}
    if _tiny["rejected"] > 0:
        if not _tiny["kept"]:
            audit_event("analyze", task_id, {
                "mode": "rejected_tiny_images", "images": len(images),
                "rejected": _tiny["rejected"], "min_side_px": _tiny["min_side"],
            })
            raise HTTPException(
                status_code=400,
                detail=f"上传的图片过小（最小边仅 {_tiny['min_side']}px），无法识别地质信息。"
                       "请上传真实现场照片（JPG/PNG，建议最短边不小于 300 像素）。",
            )
        images_meta = _tiny["kept"]

    prompt_builder = deps["prompt_builder"]
    model_error = deps["model_error"]

    def _vision_call(imgs):
        return provider.chat(prompt_builder.build_vision_request(
            image_paths=[], metadata=metadata, image_base64_list=imgs,
            kb_snippets=retrieved))

    try:
        if len(images_meta) <= BATCH_SIZE:
            resps = [_vision_call(images_meta)]
        else:
            resps = [_vision_call(images_meta[i:i + BATCH_SIZE])
                     for i in range(0, len(images_meta), BATCH_SIZE)]
    except model_error as e:
        degrade_reason = f"[{e.code}] {e.message}"
        audit_event("analyze", task_id, {
            "mode": "model_call_failed",
            "degraded_from": provider.name if provider else "unknown",
            "degrade_reason": degrade_reason,
            "images": len(images),
            "retrieved_count": len(retrieved),
        })
        code = 402 if "insufficient_balance" in e.code else 503
        raise HTTPException(
            status_code=code,
            detail=f"模型调用失败 {degrade_reason}。请稍后重试；402请联系管理员充值，不返回伪造结果。",
        )

    resp = resps[-1]
    extract_json_robust = deps["extract_json_robust"]

    parseds: List[Dict[str, Any]] = []
    _parse_diag: List[str] = []   # 解析失败诊断（写入降级调试文件，定位瞬态失败用）
    for r in resps:
        try:
            p = r.parsed if isinstance(r.parsed, dict) and r.parsed else extract_json_robust(r.text)
        except Exception as _pe:   # 解析器自身异常不得中断流程，记录后按失败处理
            _parse_diag.append(f"resp extract raised {type(_pe).__name__}: {str(_pe)[:120]}")
            p = None
        if isinstance(p, dict) and p and _has_content(p):
            parseds.append(p)
        else:
            _rt = (getattr(r, "text", None) or "")
            _parse_diag.append(
                f"resp not usable: parsed={'dict' if isinstance(p, dict) else type(p).__name__}, "
                f"text_len={len(_rt)}, text_head={_rt[:60]!r}")

    # 无有效内容（解析失败 或 关键字段全空）→ 对最后一批带"补全所有字段"提示重试一次
    retry = None
    if not parseds:
        try:
            last_imgs = images_meta[-BATCH_SIZE:]
            base_req = prompt_builder.build_vision_request([], metadata, image_base64_list=last_imgs)
            retry = provider.chat(_mk_call_req(deps)(base_req=base_req, last_imgs=last_imgs))
            p = retry.parsed if isinstance(retry.parsed, dict) and retry.parsed else extract_json_robust(retry.text)
            if isinstance(p, dict) and p and _has_content(p):
                parseds.append(p)
                resp = retry
        except model_error:
            pass

    # —— 打捞兜底：两次严格解析都失败时，逐字段提取模型回答的实际内容 ——
    # 绝不空手而归：即使 JSON 无法完全修复，也要把能识别出的灾种/描述/地质条件拿回来。
    if not parseds:
        _all_resps = resps + ([retry] if retry is not None else [])
        for _r in _all_resps:
            _rt = getattr(_r, "text", None) or ""
            _sv = deps["salvage_partial_output"](_rt)
            if _sv:
                _sv["_partial_salvage"] = True
                parseds.append(_sv)
                resp = _r
                break

    if parseds:
        # 多批合并（程序性合并，不创造数据）
        merge_parsed = deps["merge_parsed"]
        output = merge_parsed(parseds) if len(parseds) > 1 else parseds[0]
        output.setdefault("skill", "geohazard_image_investigator_cn_v1")
        output.setdefault("version", deps["project_version"])
        # 模型可能把对象字段返回成字符串（实测出现过）→ 非对象重置为空对象，
        # 由 normalize_output 补默认，避免 setdefault 赋值 TypeError 导致 500
        if not isinstance(output.get("compliance_statement"), dict):
            output["compliance_statement"] = {}
        cs = output["compliance_statement"]
        cs["statutory_grade"] = "not_determinable_from_image"
        cs["model_used"] = True
        cs["model_status"] = "configured"
        cs["model_name"] = resp.model_name or provider.name
        cs["human_review_required"] = True
        output["_images_analyzed"] = len(images_meta)
        output["_batches"] = len(resps)
        output = deps["normalize_output"](output)
        output["_ext_status"] = "model_call"
        output["_model_latency_ms"] = resp.latency_ms
        if resp.cost_estimate_cny:
            output["_model_cost_estimate_cny"] = resp.cost_estimate_cny
    else:
        # 极端兜底：严格解析+打捞均无可用内容（如模型返回纯拒绝语）。
        # 不返回空骨架——留存原始返回文本供事后排查，502 明确报错。
        try:
            _dbg_dir = deps["root_dir"] / "17_运行数据" / "degrade_debug"
            _dbg_dir.mkdir(parents=True, exist_ok=True)
            _dbg_parts = [
                f"# degrade debug {task_id} {now}",
                f"# provider={provider.name} images={len(images_meta)} batches={len(resps)}",
            ] + [f"# diag: {d}" for d in _parse_diag]
            for _i, _r in enumerate(resps, 1):
                _dbg_parts.append(f"\n===== resp[{_i}] latency={_r.latency_ms}ms schema_pass={_r.schema_pass} =====\n"
                                  + str(_r.text or "")[:60000])
            (_dbg_dir / f"{task_id}.txt").write_text("\n".join(_dbg_parts), encoding="utf-8")
        except Exception:
            pass
        audit_event("analyze", task_id, {"mode": "model_parse_failed", "batches": len(resps)})
        raise HTTPException(
            status_code=502,
            detail="模型返回无法解析为结构化结果，已记录日志。请重试一次；若持续失败请联系管理员排查，不返回伪造结果。",
        )

    audit_event("analyze", task_id, {
        "mode": "model_call",
        "model": resp.model_name or provider.name,
        "latency_ms": resp.latency_ms,
        "images": len(images),
        "batches": len(resps),
        "retrieved_count": len(retrieved),
    })
    # ===== 安全门禁 + 规范引用兜底（与 /analyze 原序一致）=====
    final_output = deps["normalize_output"](output)
    deps["attach_retrieved_refs"](final_output, retrieved)
    try:
        ev = deps["safetym"].evaluate_output(final_output)
        final_output["_safety_verdict"] = ev.get("verdict")
        final_output["_safety_issues"] = ev.get("issues", [])
        final_output["_safety_warnings"] = ev.get("warnings", [])
        if ev.get("verdict") == "FAIL":
            final_output["compliance_statement"]["needs_human_review"] = True
    except Exception:
        pass

    return {
        "output": final_output,
        "model": resp.model_name or provider.name,
        "latency_ms": resp.latency_ms,
        "retrieved": retrieved,
        "batches": len(resps),
        "images_analyzed": len(images_meta),
    }


def _mk_call_req(deps: Dict[str, Any]):
    """补全重试的请求构造（闭包 deps，避免模块级依赖 app.py 的 ModelCallRequest）。"""
    from typing import Any as _A

    def _build(base_req: _A, last_imgs: List[Dict[str, Any]]) -> _A:
        mcr = deps["model_call_request"]
        return mcr(
            model_role="vision",
            prompt=(base_req.prompt or "") + "\n\n【修正要求】刚才的输出不完整或不是合法 JSON。"
            "请重新只输出一个完整 JSON 对象，且 geological_conditions、cause_chain、"
            "observations_summary、treatment_options、immediate_actions、prohibited_actions "
            "都必须基于图片可见内容给出，不得留空。",
            images_base64=[im["b64"] for im in last_imgs],
            temperature=0.0,
        )
    return _build
