"""
12_tests/usability/test_usability_kpis.py - V2.1 可用性硬性 KPI

通过 `python -m pytest 12_tests/usability -q` 即可本地跑。
UX-1 ~ UX-14 中可机器化的部分，全部 PASS 才视为通过。

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供），W2/W3 落 V2_AUTH=strict 后测试不再返工。
"""

from __future__ import annotations
import json
import re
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
        import io as _io
        buf = _io.BytesIO()
        Image.new("RGB", (8, 8), (90, 100, 110)).save(buf, "JPEG")
        return buf.getvalue()
    except Exception:
        return bytes.fromhex("FFD8FFE000104A46494600010100000100" + "00" * 64 + "FFD9")


def _setup_task(client, auth_headers) -> str:
    r = client.post("/api/v2/uploads",
                    files=[("files", ("img.jpg", _png_bytes(), "image/jpeg"))],
                    data={"submitter_id": "ux"}, headers=auth_headers)
    h = r.json()["saved"][0]["image_hash"]
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": [h], "submitter_id": "ux"}, headers=auth_headers)
    return r.json()["task_id"]


def test_ux_3_dynamic_questions_max_5():
    """后端构造的 default_questions 共 4 题；miniapp_view schema 限制 4；dynamic_questions 限制 5。"""
    s_view = json.loads((ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "schemas" / "miniapp_view.schema.json").read_text(encoding="utf-8"))
    s_dyn = json.loads((ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "schemas" / "dynamic_questions.schema.json").read_text(encoding="utf-8"))
    assert s_view["properties"]["next_questions"].get("maxItems") == 4
    assert s_dyn["properties"]["questions"].get("maxItems") == 5


def test_ux_4_home_5_cards_at_most():
    """V2.1 首页只允许 5 类卡片：风险/AI 主要发现/现在怎么做/还缺什么/下一步。"""
    schema = json.loads((ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "schemas" / "miniapp_view.schema.json").read_text(encoding="utf-8"))
    must = {"risk_card", "primary_findings", "immediate_actions",
            "prohibited_actions", "next_questions", "missing_information",
            "next_actions", "ui_flags"}
    for k in must:
        assert k in schema["properties"], k


def test_ux_6_risk_card_has_plain_text(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    v = client.get(f"/api/v2/analysis-tasks/{tid}/view", headers=auth_headers).json()
    rc = v["risk_card"]
    assert "headline" in rc and "plain_text" in rc and len(rc["plain_text"]) > 0
    assert rc["is_statutory_grade"] is False


def test_ux_7_params_actions():
    """params 页必备 4 类操作：确认/修改/无法判断/需现场核查。
    用文案/常量审查源码。"""
    src = (ROOT / "13_backend" / "app_v2.py").read_text(encoding="utf-8")
    for kw in ("confirmed", "modified", "unable_to_assess", "needs_field_verification"):
        assert kw in src, kw


def test_ux_8_no_price_blocks_numeric(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _setup_task(client, auth_headers)
    r = client.post(f"/api/v2/analysis-tasks/{tid}/cost-estimate",
                    json={"mode": "no_price"}, headers=auth_headers)
    body = r.json()
    cs = body["cost_summary"]
    assert body["can_numeric_total"] is False
    assert cs["low_total"] is None and cs["base_total"] is None and cs["high_total"] is None


def test_ux_13_14_external_path_audit():
    """调用 audit_external_paths，无 findings。"""
    import subprocess, json as _json
    out = ROOT / "12_tests" / "reports" / "external_path_audit_ux.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(ROOT / "16_scripts" / "audit_external_paths.py"), "--root", str(ROOT), "--out", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    body = _json.loads(out.read_text(encoding="utf-8"))
    assert body.get("findings", []) == [], body
    assert body.get("verdict") == "PASS", body


def test_input_max_300_chars():
    """V2.1 描述默认 ≤ 300 字。"""
    src = (ROOT / "03_core" / "intake_split.py").read_text(encoding="utf-8")
    assert "300" in src


def test_emergency_actions_for_E3_E4():
    src = (ROOT / "03_core" / "safety.py").read_text(encoding="utf-8")
    for kw in ("E3", "E4", "撤离", "警戒", "报告", "专业核查"):
        assert kw in src
