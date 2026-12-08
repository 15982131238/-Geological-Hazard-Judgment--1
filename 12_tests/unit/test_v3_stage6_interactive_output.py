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
    assert body1["cost_estimation"]["estimated_area_m2"] == 900.0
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

    payload = {"record_id": "rec_a", "field_parameters": {"slope_height_m": 20},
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
