"""
12_tests/e2e/test_v2_1_pipeline.py - V2.1 小程序端到端流程测试

覆盖：
- intake_split 5 类拆分
- view 默认 5 类卡片 + 2-4 动态追问
- questions/answer 推进 emergency 等级（W2① 后业务端点不再写 status）
- parameter_review GET/PATCH
- treatment-options 至少 3 个
- cost-readiness L0/L1/L2 渐进
- cost-estimate no_price 强制；图片首次不出金额
- status 收窄：PATCH 仅 CANCELLED（W2③，其余状态由 submit/review 服务端推进）

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供），W2/W3 落 V2_AUTH=strict 后测试不再返工。
"""

from __future__ import annotations
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod"] = _app_mod; _app_spec.loader.exec_module(_app_mod)


def _png_bytes() -> bytes:
    try:
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (90, 100, 110)).save(buf, "JPEG")
        return buf.getvalue()
    except Exception:
        return bytes.fromhex("FFD8FFE000104A46494600010100000100" + "00" * 64 + "FFD9")


def _setup_task(client, auth_headers) -> str:
    r = client.post("/api/v2/uploads",
                    files=[("files", ("img.jpg", _png_bytes(), "image/jpeg"))],
                    data={"submitter_id": "tester"}, headers=auth_headers)
    h = r.json()["saved"][0]["image_hash"]
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": [h], "submitter_id": "tester",
                          "metadata": {"user_question": "危岩"}}, headers=auth_headers)
    return r.json()["task_id"]


def test_intake_split_categories(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    r = client.post(f"/api/v2/analysis-tasks/{tid}/intake-split", json={
        "description": "前天暴雨后我家后面的山上掉了几块石头，可能是个滑坡，村道边上有村民房屋。",
        "location": "四川甘孜",
        "capture_time": "2026-07-25",
    }, headers=auth_headers)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["char_count"] > 0
    sp = out["split"]
    # 必须 5 类全存在
    for k in ("reported_facts", "historical_context", "exposure_context", "user_hypothesis", "cost_context"):
        assert k in sp
    assert sp["historical_context"]  # 暴雨 / 前天
    assert sp["exposure_context"]     # 村民 / 房屋 / 村道
    assert sp["user_hypothesis"]     # 可能


def test_view_has_5_cards(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    client.post(f"/api/v2/analysis-tasks/{tid}/intake-split",
                json={"description": "山上掉石头", "location": "", "capture_time": ""},
                headers=auth_headers)
    r = client.get(f"/api/v2/analysis-tasks/{tid}/view", headers=auth_headers)
    assert r.status_code == 200
    v = r.json()
    for k in ("risk_card", "primary_findings", "immediate_actions",
             "prohibited_actions", "next_questions", "missing_information",
             "next_actions", "ui_flags"):
        assert k in v
    # dynamic questions 限 2-4 个（方案 UX-3 与 miniapp_view.schema.json maxItems=4；
    # 评审 #15：收紧取值口径——5 条违反 schema 上限、1 条低于注释下限 2 均不再放行）
    assert 2 <= len(v["next_questions"]) <= 4, v["next_questions"]


def test_questions_answer_updates_level_only(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    client.post(f"/api/v2/analysis-tasks/{tid}/intake-split",
                json={"description": "正在滑动", "location": "", "capture_time": ""},
                headers=auth_headers)
    r = client.post(f"/api/v2/analysis-tasks/{tid}/questions/answer",
                    json={"round": "r1",
                          "answers": {"is_occurring": "yes_fast", "threaten_people": "yes",
                                      "recent_change": "fast"}}, headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["level_after"] == "E3"
    # W2①：questions/answer 只写业务数据、不再写 status（原断言 GENERATING_REPORT
    # 的状态写入废止；GENERATING_REPORT 由产出链票（决策 #41）落地后产生）
    r2 = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers)
    assert r2.json()["status"] == "QUEUED"


def test_parameter_review_patch(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    r = client.get(f"/api/v2/analysis-tasks/{tid}/parameter-review", headers=auth_headers)
    assert r.status_code == 200
    pr = r.json()
    m = pr["modules"][0]
    p = m["items"][0]
    r = client.patch(f"/api/v2/analysis-tasks/{tid}/parameter-review",
                     json={"scale_reference_present": True,
                           "updates": [{"module_id": m["module_id"],
                                        "param_id": p["param_id"],
                                        "human_value": "30",
                                        "human_status": "modified"}]},
                     headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["scale_reference_present"] is True


def test_treatment_options_min_3(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    r = client.get(f"/api/v2/analysis-tasks/{tid}/treatment-options", headers=auth_headers)
    assert r.status_code == 200
    opts = r.json()["options"]
    assert len(opts) >= 3


def test_cost_readiness_levels(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    # L0
    r = client.post(f"/api/v2/analysis-tasks/{tid}/cost-readiness",
                    json={"satisfied_fields": []}, headers=auth_headers)
    assert r.json()["level"] == "L0"
    # L1
    r = client.post(f"/api/v2/analysis-tasks/{tid}/cost-readiness",
                    json={"satisfied_fields": ["scale_reference", "parameters_confirmed"]},
                    headers=auth_headers)
    assert r.json()["level"] == "L1"
    # L2
    r = client.post(f"/api/v2/analysis-tasks/{tid}/cost-readiness",
                    json={"satisfied_fields": ["region","price_base_date","quantity_basis",
                                               "treatment_options","scale_reference",
                                               "parameters_confirmed"]}, headers=auth_headers)
    assert r.json()["level"] == "L2"
    assert r.json()["ready"] is True


def test_cost_estimate_no_price_blocks_numeric(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    r = client.post(f"/api/v2/analysis-tasks/{tid}/cost-estimate",
                    json={"mode": "no_price"}, headers=auth_headers)
    body = r.json()
    assert body["mode"] == "no_price"
    assert body["can_numeric_total"] is False
    cs = body["cost_summary"]
    assert cs["low_total"] is None and cs["base_total"] is None and cs["high_total"] is None


def test_status_machine_cancelled_only(auth_headers):
    """W2③/决策 #43：PATCH status 收窄仅接受 {status:'CANCELLED'}（等价 cancel）。
    取值分流（方案 7.2）：非白名单词 → 400；白名单内非 CANCELLED → 403
    （封死客户端伪造 COMPLETED）；原「PATCH 任意状态 200」调用面废止。"""
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    # 白名单内非 CANCELLED → 403
    for s in ["ANALYZING", "WAITING_FOR_USER_INPUT", "COMPLETED", "PENDING_REVIEW"]:
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": s},
                         headers=auth_headers)
        assert r.status_code == 403, (s, r.text)
    # 非白名单词 → 400（IMAGE_CHECKING 为旧词，已废止出白名单）
    for s in ["IMAGE_CHECKING", "FOO", ""]:
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": s},
                         headers=auth_headers)
        assert r.status_code == 400, (s, r.text)
    # CANCELLED → 200
    r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                     headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "CANCELLED"
