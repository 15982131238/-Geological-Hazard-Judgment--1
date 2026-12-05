"""
12_tests/e2e/test_miniapp_pipeline.py - 小程序 v2 端到端（不依赖外部服务）

- 上传 / 任务 / 摘要 / 专业报告 / 标注 / 补资料 / 评审 / 反馈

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


def test_v2_upload_create_summary_report(auth_headers):
    """锁现状绿（W1）：summary/professional-report 出参按当前实现断言。

    W2/W3 返工预告（方案 9.3 契约破坏点，评审 #16）：
    - #3 GET /summary、/professional-report 出参重定义（去掉占位 fallback、
      summary 改从 professional_report 派生 L1 摘要、schema 对齐
      output_structure.md）后，本用例对 requires_professional_review/do_not_do/
      what_to_do_now、schema_version/compliance_statement 的断言需同步改；
    - #2 submitter_id 改服务端派生（旧字段忽略）后，1)/2) 步的 submitter_id
      入参作废（本用例未断言该字段，仅作废不致红）。
    """
    client = TestClient(_app_mod.app)

    # 1) upload
    files = [
        ("files", ("img1.jpg", _png_bytes(), "image/jpeg")),
    ]
    r = client.post("/api/v2/uploads", files=files,
                    data={"submitter_id": "test_user"}, headers=auth_headers)
    assert r.status_code == 200
    saved = r.json()["saved"]
    assert saved, "至少应有 1 张被保存"
    h = saved[0]["image_hash"]

    # 2) create task
    r = client.post("/api/v2/analysis-tasks", json={
        "image_hashes": [h], "submitter_id": "test_user",
        "metadata": {"user_question": "危岩识别"}
    }, headers=auth_headers)
    assert r.status_code == 200
    task = r.json()
    tid = task["task_id"]

    # 3) summary
    r = client.get(f"/api/v2/analysis-tasks/{tid}/summary", headers=auth_headers)
    assert r.status_code == 200
    s = r.json()
    assert s["task_id"] == tid
    assert s["requires_professional_review"] is True
    assert "do_not_do" in s and s["do_not_do"]
    assert "what_to_do_now" in s and s["what_to_do_now"]

    # 4) professional report
    r = client.get(f"/api/v2/analysis-tasks/{tid}/professional-report", headers=auth_headers)
    assert r.status_code == 200
    pr = r.json()
    assert pr["schema_version"] == "2.0.0"
    assert pr["compliance_statement"]["statutory_grade"] == "not_determinable_from_image"

    # 5) annotations
    r = client.get(f"/api/v2/analysis-tasks/{tid}/annotations", headers=auth_headers)
    assert r.status_code == 200
    ann = r.json()
    assert ann["version"] == "2.0.0"

    # 6) additional-data（W2①：只写业务数据、不再写 status，恒停留 QUEUED）
    r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                    json={"provided_rainfall_mm_24h": 0}, headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "QUEUED"

    # 6b) feedback（评审 #19：反馈是内容写入口，须在 submit 前落——不得把
    # 「pass 后 feedback 仍 200」固化为契约）
    r = client.post(f"/api/v2/analysis-tasks/{tid}/feedback",
                    json={"score": 4, "text": "useful"}, headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["feedback_count"] >= 1

    # 7) submit + review（W2④：submit=write 进 PENDING_REVIEW；review 严格
    # {verdict: pass|return, reason?, comment?}——旧「verdict=APPROVED」调用面废止，
    # APPROVED 系预留枚举位不写入（决策 #42），verdict=pass → COMPLETED）
    r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "PENDING_REVIEW"
    r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                    json={"verdict": "pass", "comment": "ok"},
                    headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "COMPLETED"

    # 8) pass 锁（W2⑦/评审 #19）：定稿后内容写入口统一冻结（同文案 403），
    # feedback 不再 200 旁路；再 submit 409
    r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                    json={"x": 1}, headers=auth_headers)
    assert r.status_code == 403, r.text
    r = client.post(f"/api/v2/analysis-tasks/{tid}/feedback",
                    json={"score": 1}, headers=auth_headers)
    assert r.status_code == 403, r.text
    r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
    assert r.status_code == 409, r.text


def test_v2_upload_rejects_large_or_invalid(auth_headers):
    client = TestClient(_app_mod.app)
    big = b"\x00" * (21 * 1024 * 1024)  # >20MB
    files = [("files", ("big.jpg", big, "image/jpeg"))]
    r = client.post("/api/v2/uploads", files=files, headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["rejected"], "应拒绝超大文件"
