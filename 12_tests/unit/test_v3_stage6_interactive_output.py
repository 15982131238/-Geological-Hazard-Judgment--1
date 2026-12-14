"""
Stage 6 过程透明流、图文联动、规范溯源与 50ms 确定性重算强制门禁测试
"""
from __future__ import annotations

import importlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / "14_miniapp" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
SW_JS = STATIC_DIR / "geohazard-sw.js"
RESULT_CSS = STATIC_DIR / "css" / "v3_result.css"
RESULT_JS = STATIC_DIR / "js" / "v3_result_enhance.js"

stage6_routes = importlib.import_module("13_backend.v3_stage6_routes")
kb_fts5 = importlib.import_module("03_core.kb_fts5")
# 造价引擎：重算接口必须与页面造价走同一算法（20261213 起在测试中逐档比对）
ce_mod = importlib.import_module("03_core.cost_engine")


def test_stage6_review_diff_and_sse_frame():
    ai_snap = {
        "hazard_type": "岩质崩塌",
        "urgency_level": "E3",
        "recommended_cost_range": "20~35 万元",
    }
    verified = {
        "hazard_type": "岩质崩塌",
        "urgency_level": "E4",
        "recommended_cost_range": "38.5~68.0 万元",
    }
    diff = stage6_routes.compute_review_diff(ai_snap, verified)
    assert diff["has_changes"] is True
    assert diff["diff_count"] == 2
    changed_fields = {c["field"] for c in diff["changes"]}
    assert changed_fields == {"urgency_level", "recommended_cost_range"}

    frame = stage6_routes.build_sse_frame("progress", {"percent": 45, "message": "检索规范"})
    assert frame.startswith("event: progress\ndata: ") and frame.endswith("\n\n")


def test_stage6_router_recalc_lock_guard_and_sse_stream():
    fake_user = {"username": "zhanggong", "real_name": "张工"}
    records = {
        "rec_open": {"id": "rec_open", "status": "ai_initial", "is_locked": False, "ai_initial_snapshot": {"urgency_level": "E3"}},
        "rec_locked": {"id": "rec_locked", "status": "locked", "is_locked": True, "ai_initial_snapshot": {"urgency_level": "E4"}},
    }
    saved = {}

    def fake_auth():
        return fake_user

    def fake_get_task(tid, _u):
        if tid == "t_done":
            return {"id": tid, "status": "done", "result": {"hazard_type": "滑坡"}}
        return None

    def fake_get_record(rid, _u):
        return records.get(rid)

    def fake_update_record(rid, patch, _u):
        saved[rid] = patch
        return patch

    app = FastAPI()
    app.include_router(stage6_routes.create_stage6_router(
        auth_dep=fake_auth,
        get_task_fn=fake_get_task,
        get_record_fn=fake_get_record,
        update_record_fn=fake_update_record,
    ))
    client = TestClient(app)

    # 1. 未锁定记录重算 + 持久化成功
    r1 = client.post("/api/v3/cost/recalculate", json={
        "record_id": "rec_open",
        "hazard_type": "滑坡",
        "urgency_level": "E3",
        "field_parameters": {"slope_height_m": 20, "affected_length_m": 45, "rock_soil_type": "破碎岩体/节理发育"},
        "persist": True,
    })
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["ok"] is True and body1["persisted"] is True
    # 20261213：重算必须与页面造价同一个算法（cost_engine.deterministic_l0_estimate）。
    # 此前这里是一套独立的单位面积公式，同一条记录面板给出 A 约 57~101 万元而
    # 页面是 A 3.6~6.7 万元，相差十倍以上。直接与引擎结果逐档比对。
    est1 = body1["cost_estimation"]
    engine = ce_mod.recalc_with_field_params(45, 20, "滑坡")
    expect = {o["key"]: (o["low"], o["high"]) for o in engine["per_option"]}
    for k in ("A", "B", "C"):
        assert (est1["plans"][k]["min_wan"], est1["plans"][k]["max_wan"]) == expect[k], (
            f"{k} 档与页面算法不一致：接口 {est1['plans'][k]}，引擎 {expect[k]}")
    assert est1["cost_readiness_level"] in {"l0_photo_only", "L0"}, "重算不得把就绪度标成已校准"
    assert "rec_open" in saved and body1["review_audit"]["reviewer"] == "张工"

    # 2. 已锁定记录 persist=True 必须严格返回 409（守住状态锁）
    r2 = client.post("/api/v3/cost/recalculate", json={
        "record_id": "rec_locked",
        "field_parameters": {"slope_height_m": 18, "affected_length_m": 30},
        "persist": True,
    })
    assert r2.status_code == 409

    # 3. SSE 流式输出包含 progress 与 complete 帧
    r3 = client.get("/api/v3/tasks/t_done/stream")
    assert r3.status_code == 200
    assert "text/event-stream" in r3.headers.get("content-type", "")
    assert "event: progress" in r3.text and "event: complete" in r3.text

    # 4. 不存在的任务返回 404
    assert client.get("/api/v3/tasks/missing_id/stream").status_code == 404


def test_stage6_sse_anti_buffering_headers_and_heartbeat():
    """生产边界②：Nginx 反向代理下 SSE 必须关缓冲 + 长任务心跳。

    - 响应头三件套：X-Accel-Buffering: no（Nginx 原生识别，无需改全局
      proxy_buffering）、Cache-Control 含 no-transform（防代理改写流）、
      Connection: keep-alive；
    - 状态长时间不变时必须周期性发 ": keep-alive" 注释行，否则企业代理/
      防火墙会掐断空闲 TCP，前端进度条静止直到任务结束才一次性闪完。
    """
    app = FastAPI()
    app.include_router(stage6_routes.create_stage6_router(
        auth_dep=lambda: {"uid": 1, "name": "sse_probe"},
        # 状态恒为 running → 只发一次 progress，其后走心跳分支
        get_task_fn=lambda tid, _u: {"id": tid, "status": "running"},
        get_record_fn=lambda rid, _u: None,
        update_record_fn=lambda rid, patch, _u: patch,
    ))
    client = TestClient(app)

    # 心跳周期缩到 1s + 等 6s（max_wait_sec 下限 5.0，取 6 保证能收到 ≥2 次心跳），
    # 避免拖慢测试；期间状态恒为 running，只会推 1 帧 progress。
    orig_hb = stage6_routes.SSE_HEARTBEAT_SEC
    stage6_routes.SSE_HEARTBEAT_SEC = 1.0
    try:
        r = client.get("/api/v3/tasks/t_run/stream?poll_interval=0.5&max_wait_sec=6")
    finally:
        stage6_routes.SSE_HEARTBEAT_SEC = orig_hb

    assert r.status_code == 200
    h = {k.lower(): v for k, v in r.headers.items()}
    assert h.get("x-accel-buffering") == "no", (
        f"缺 X-Accel-Buffering: no —— Nginx 会缓冲 SSE，进度条全程不动。headers={h}")
    assert "no-transform" in h.get("cache-control", ""), (
        f"Cache-Control 应含 no-transform，实测 {h.get('cache-control')!r}")
    assert h.get("connection") == "keep-alive", h.get("connection")
    assert "charset=utf-8" in h.get("content-type", ""), h.get("content-type")

    body = r.text
    assert body.count("event: progress") == 1, "状态不变时不应重复推送 progress 帧"
    assert body.count(": keep-alive") >= 2, (
        f"状态静止期间应周期发心跳注释行，实测 {body.count(': keep-alive')} 次")
    # 心跳是 SSE 注释行，EventSource 会忽略，不得被当成事件名
    for line in body.splitlines():
        if line.startswith(":"):
            assert line.strip() == ": keep-alive"


def test_stage6_reviewer_name_never_none_for_current_user_contract():
    """实机回归（Stage 6 终审抓出）：project_auth.current_user() 返回
    {uid, role, name}，不含 real_name/username。复核人必须落到 name，
    绝不能渲染成字符串 "None"。"""
    records = {
        "rec_a": {"id": "rec_a", "status": "ai_initial", "is_locked": False,
                  "ai_initial_snapshot": {"urgency_level": "E3"}},
    }

    def make_client(user_obj):
        app = FastAPI()
        app.include_router(stage6_routes.create_stage6_router(
            auth_dep=lambda: user_obj,
            get_task_fn=lambda tid, _u: None,
            get_record_fn=lambda rid, _u: records.get(rid),
            update_record_fn=lambda rid, patch, _u: patch,
        ))
        return TestClient(app)

    # 坡长、坡高均须提供：重算不再用写死的默认值补齐（20261213）
    payload = {"record_id": "rec_a", "field_parameters": {"slope_height_m": 20, "affected_length_m": 100},
               "persist": True}

    # 真实契约形态：{uid, role, name}
    r = make_client({"uid": 7, "role": "user", "name": "lizhangong"}).post(
        "/api/v3/cost/recalculate", json=payload)
    assert r.status_code == 200
    reviewer = r.json()["review_audit"]["reviewer"]
    assert reviewer == "lizhangong", reviewer
    assert "None" not in reviewer

    # 历史形态仍兼容
    r2 = make_client({"username": "zhanggong", "real_name": "张工"}).post(
        "/api/v3/cost/recalculate", json=payload)
    assert r2.json()["review_audit"]["reviewer"] == "张工"

    # 完全没有名字字段时退化为 uid 兜底，也不得出现 "None"
    r3 = make_client({"uid": 42, "role": "user"}).post(
        "/api/v3/cost/recalculate", json=payload)
    reviewer3 = r3.json()["review_audit"]["reviewer"]
    assert reviewer3 == "用户#42", reviewer3
    assert "None" not in reviewer3



def test_fts5_diversity_cap_avoids_single_doc_domination(tmp_path):
    store = kb_fts5.FTS5KnowledgeStore(tmp_path / "div.db")
    chunks = [
        {"chunk_id": f"docA::c{i}", "doc_id": "docA", "standard_code": "GB/T 40112-2021", "standard_title": "地质灾害危险性评估规范",
         "clause_no": f"5.{i}", "domain": "geohazard", "is_stub": False, "raw_text": "滑坡危险性评估与勘查裂缝变形监测规范要求"}
        for i in range(1, 5)
    ] + [
        {"chunk_id": "docB::c1", "doc_id": "docB", "standard_code": "GB/T 32864-2016", "standard_title": "滑坡防治工程勘查规范",
         "clause_no": "4.2", "domain": "geohazard", "is_stub": False, "raw_text": "滑坡勘查滑带土抗剪强度与裂缝监测要求"}
    ]
    store.rebuild_from_chunks(chunks)
    hits = store.search("滑坡 勘查 裂缝 评估", top_k=3)
    unique_docs = {h["doc_id"] for h in hits}
    assert len(unique_docs) >= 2, f"Expected multi-standard diversity in Top-3, got: {[h['doc_id'] for h in hits]}"


def test_fts5_single_standard_drilldown_bypasses_per_doc_cap(tmp_path):
    """Stage 6 收口边界①：显式限定 standard_code 做单规范精查时，必须取消
    max_per_doc=2 上限，否则同规范第 3~5 条会被白白裁掉（用户点进某本规范
    继续查条款时只看到 2 条）。不限定时仍须保持跨规范多样性。"""
    store = kb_fts5.FTS5KnowledgeStore(tmp_path / "drill.db")
    chunks = [
        {"chunk_id": f"docA::c{i}", "doc_id": "docA", "standard_code": "GB/T 40112-2021",
         "standard_title": "地质灾害危险性评估规范", "clause_no": f"5.{i}",
         "domain": "geohazard", "is_stub": False,
         "raw_text": "滑坡危险性评估与勘查裂缝变形监测规范要求"}
        for i in range(1, 6)
    ] + [
        {"chunk_id": "docB::c1", "doc_id": "docB", "standard_code": "GB/T 32864-2016",
         "standard_title": "滑坡防治工程勘查规范", "clause_no": "4.2",
         "domain": "geohazard", "is_stub": False,
         "raw_text": "滑坡勘查滑带土抗剪强度与裂缝监测要求"}
    ]
    store.rebuild_from_chunks(chunks)

    # 跨规范默认检索：仍受 max_per_doc=2 约束（docA 最多 2 条）。
    # 取 top_k=3：picked 满额即返回，不触发「不足 top_k 时 overflow 顺序补足」
    # 分支（该分支在真实 KB 的多文档场景下才会被撑满）。
    cross = store.search("滑坡 勘查 裂缝 评估", top_k=3)
    doc_a_count = sum(1 for h in cross if h["doc_id"] == "docA")
    assert doc_a_count <= 2, f"跨规范检索应保持 per-doc 上限，实测 docA={doc_a_count}"
    assert len({h["doc_id"] for h in cross}) >= 2, "跨规范检索应覆盖多本规范"

    # 单规范精查：取消上限，返回超过 2 条且全部命中该规范
    drill = store.search("滑坡 勘查 裂缝 评估", top_k=5, standard_code="GB/T 40112-2021")
    assert len(drill) > 2, f"单规范精查被误截断，仅返回 {len(drill)} 条"
    assert all(h["standard_code"] == "GB/T 40112-2021" for h in drill), (
        f"单规范精查混入其他规范: {[h['standard_code'] for h in drill]}"
    )


def test_stage6_frontend_assets_and_node_logic():
    for path in (RESULT_CSS, RESULT_JS):
        assert path.exists() and path.stat().st_size > 1000
    cleaned_css = re.sub(r"/\*.*?\*/", "", RESULT_CSS.read_text(encoding="utf-8"), flags=re.S)
    assert cleaned_css.count("{") == cleaned_css.count("}")

    class _P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.css, self.js = [], []
        def handle_starttag(self, tag, attrs):
            am = {k.lower(): (v or "") for k, v in attrs}
            if tag.lower() == "link" and "stylesheet" in am.get("rel", "").lower() and am.get("href"):
                self.css.append(am["href"])
            elif tag.lower() == "script" and am.get("src"):
                self.js.append(am["src"])

    p = _P()
    p.feed(INDEX_HTML.read_text(encoding="utf-8"))
    css_bases = [x.split("?")[0] for x in p.css]
    js_bases = [x.split("?")[0] for x in p.js]
    assert "/static/css/v3_result.css" in css_bases
    assert "/static/js/v3_result_enhance.js" in js_bases
    assert js_bases.index("/static/js/v3_result_enhance.js") < js_bases.index("/static/v2_result.js")

    sw_text = SW_JS.read_text(encoding="utf-8")
    assert not re.search(r",\s*,", sw_text)
    for ref in p.css + p.js:
        if ref.startswith("/static/") and "?v=" in ref:
            assert ref in sw_text, f"SW missing versioned ref: {ref}"

    node_bin = shutil.which("node")
    if not node_bin:
        return

    node_code = f"""
    const reMod = require({json.dumps(str(RESULT_JS))});
    const b1 = reMod.normalizeBboxTo1000({{ bbox: [0.1, 0.2, 0.5, 0.6] }});
    if (!b1 || b1.x !== 100 || b1.y !== 200 || b1.w !== 400 || b1.h !== 400) throw new Error('bbox01 fail');
    const b2 = reMod.normalizeBboxTo1000({{ rect: {{ x: 10, y: 20, width: 30, height: 40 }} }});
    if (!b2 || b2.x !== 100 || b2.w !== 300) throw new Error('bbox100 fail');
    const sse = reMod.parseSseBlock('event: progress\\ndata: {{"percent":55,"stage":"rag"}}');
    if (!sse || sse.event !== 'progress' || sse.data.percent !== 55) throw new Error('sse parse fail');
    const diffHtml = reMod.renderReviewDiffHtml({{
      reviewer: '<script>x</script>',
      reviewed_at: '2026-12-07T10:00:00Z',
      diff: {{ has_changes: true, changes: [{{ label: '等级', ai_value: 'E3', verified_value: 'E4' }}] }}
    }});
    if (diffHtml.includes('<script>') || !diffHtml.includes('1 处修订')) throw new Error('diff html fail');
    console.log('NODE_STAGE6_OK');
    """
    proc = subprocess.run([node_bin, "-e", node_code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "NODE_STAGE6_OK" in proc.stdout, f"Node test failed: {proc.stderr}"


def test_stage6_recalc_requires_valid_slope_length_and_height():
    """坡长、坡高缺失或非法时不得编造数字（20261213：旧实现用写死的 12m/30m 补齐）。"""
    records = {"rec_ok": {"id": "rec_ok", "status": "ai_initial", "is_locked": False}}
    app = FastAPI()
    app.include_router(stage6_routes.create_stage6_router(
        auth_dep=lambda: {"uid": 1, "name": "probe"},
        get_task_fn=lambda tid, _u: None,
        get_record_fn=lambda rid, _u: records.get(rid),
        update_record_fn=lambda rid, patch, _u: patch,
    ))
    client = TestClient(app)
    good = {"record_id": "rec_ok", "hazard_type": "崩塌危岩落石", "urgency_level": "E3",
            "field_parameters": {"slope_height_m": 25, "affected_length_m": 100}, "persist": False}
    ok = client.post("/api/v3/cost/recalculate", json=good)
    assert ok.status_code == 200, ok.text
    assert set(ok.json()["cost_estimation"]["plans"]) == {"A", "B", "C"}

    for bad in ({}, {"slope_height_m": 25}, {"affected_length_m": 100},
                {"slope_height_m": 0, "affected_length_m": 100},
                {"slope_height_m": 25, "affected_length_m": -5},
                {"slope_height_m": "abc", "affected_length_m": 100}):
        r = client.post("/api/v3/cost/recalculate", json={**good, "field_parameters": bad})
        assert r.status_code == 422, f"入参 {bad} 应被拒绝，实际 {r.status_code} {r.text[:120]}"
        assert "坡长" in r.json()["detail"] and "坡高" in r.json()["detail"]
