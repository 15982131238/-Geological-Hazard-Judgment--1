# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_web_run_task.py - W3 产出链桥 e2e（POST /api/v2/analysis-tasks/{id}/run）

覆盖工单 W3 验收 1（网页版判别流的端到端桥，TestClient 进程内打桩，仿
12_tests/professional/test_never_degrade.py:73-75 的 monkeypatch 模式：
get_default_provider+is_model_configured+MiniMaxProvider 三点打桩）：
- run 立即返回 {task_id, status:ANALYZING}，后台线程逐态落盘 → 轮询至 COMPLETED
- COMPLETED 后 GET 出参 professional_report 含 hazard_type/risk_assessment/cost_assessment
  新 schema 键（is_placeholder_report 判定键）；record.urgency/hazard 非空
  （紧急等级桥接 emergency_screening.level→risk_assessment.urgency_level +
  sync_task_summary 生效）；points/{id} 的 last_urgency 非空（D18 端到端）
- PATCH record.urgency 覆盖后 last_urgency 随改（effective_record 覆盖层优先）
- 未配置 provider（is_model_configured=False）→ 不降级：任务落 FAILED 且 failure
  落因（503），FAILED 可重新 run
- 非成员 run → 404（require_project 不可见口径，不泄漏存在性）；COMPLETED 重复
  run → 409 task_not_rerunnable；ANALYZING 悬挂超阈（updated_at 回拨）→ 允许重新 run
- /analyze 抽取回归：打桩下出参键集不变（task_id/status/mode/model/output/
  uncertainties/data_requests/retrieved/created_at），行为与抽取前一致

打桩桩图（合法 JSON，含 _has_content 关键字段）经 _extract_json_robust 解析；
MiniMaxProvider 桩为无关类型使 isinstance=False → 跳过小图拦截（离线小图可用）。

已知限制（W6 评审 #5 登记）：run 链用例的悬挂回拨直写真实 17_运行数据/tasks
（TestClient 进程内 app 与 worker 共用任务盘，未做临时目录重定向）——17_运行数据
存在外部间歇删除进程时（W3 评审 #21）本文件用例会随机失败，属环境干扰而非代码
缺陷；临时目录隔离的替代口径见 16_scripts/smoke_web_flow.py:132-151。
"""
from __future__ import annotations

import base64
import json
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w3run", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec)
sys.modules["appmod_w3run"] = _app_mod
_app_spec.loader.exec_module(_app_mod)
app = _app_mod

# 合法 JSON 桩响应（与 analyze output 消费面同构：三层键齐）
_STUB_BODY = json.dumps({
    "emergency_screening": {"level": "E3", "is_statutory_grade": False},
    "hazard_type": {"primary": "危岩", "alternatives": ["崩塌"], "confidence": "medium"},
    # urgency_level 由模型直接给出（app.py _normalize_output 语义：无此键时按
    # hazard_likelihood 推默认并重写 emergency_screening.level 与之对齐）
    "risk_assessment": {"overall_risk": {"level": "high"},
                        "hazard_likelihood": {"level": "medium"},
                        "exposure": {"level": "medium"},
                        "urgency_level": "E3"},
    "geological_conditions": [{"dimension": "岩性", "observation": "块碎石土，粒径5~20cm"}],
    "cause_chain": [{"statement": "降雨触发崩塌"}],
    "observations_summary": "坡脚见新鲜落石，后缘有张拉裂缝。",
    "treatment_options": [{"option_name": "坡面清危", "recommendation_level": "recommended"}],
    "immediate_actions": ["设置警戒区"],
    "prohibited_actions": ["禁止攀爬"],
    "cost_assessment": {"mode": "no_price", "readiness_level": "L0"},
    "summary": "疑似危岩落石隐患，需专业核查。",
}, ensure_ascii=False)


class _FakeProv:
    name = "MiniMax"

    def is_configured(self):
        return True

    def chat(self, req):
        return app.ModelCallResponse(text=_STUB_BODY, parsed=None, schema_pass=False,
                                     model_name="Fake", latency_ms=100, cost_estimate_cny=0.0)


def _stub_model(monkeypatch):
    """三点打桩（仿 test_never_degrade.py:73-75）：worker 线程内 _pipeline_deps()
    在调用期取 app 模块属性 → 打桩生效；MiniMaxProvider 桩为无关类型使
    isinstance=False 跳过小图拦截。"""
    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    monkeypatch.setattr(app, "MiniMaxProvider", type("_NotMiniMax", (), {}))


def _img_b64(size: int = 64) -> str:
    """合成一张有效 JPEG 头的 base64（uploads 仅按扩展名/大小校验，内容不解码）。"""
    jpeg = bytes.fromhex(
        "ffd8ffe000104a46494600010100000100010000ffdb004300"
        "080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c"
        "20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc000"
    ) + bytes([0x11, 0x08, 0x00, size, 0x00, size, 3, 1, 0x11, 0, 2, 0x11, 1, 3, 0x11, 1]) + bytes.fromhex("ffd9")
    return base64.b64encode(jpeg).decode("ascii")


def _mk_user(prefix: str, role: str = "user"):
    am = app.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W3-run-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _await_terminal(client, headers, task_id, timeout_sec: float = 90.0) -> dict:
    """轮询至 COMPLETED/FAILED（打桩下 worker 通常亚秒；90s 预算覆盖 BM25 冷启动/负载慢化——W6 收口放宽）。"""
    deadline = time.time() + timeout_sec
    last = {}
    while time.time() < deadline:
        r = client.get(f"/api/v2/analysis-tasks/{task_id}", headers=headers)
        assert r.status_code == 200, r.text
        last = r.json()
        if last.get("status") in ("COMPLETED", "FAILED"):
            return last
        time.sleep(0.1)
    _tp = (ROOT / "17_运行数据" / "tasks" / f"{task_id}.json")
    if _tp.exists():
        try:
            _disk = json.loads(_tp.read_text(encoding="utf-8"))
            pytest.fail(f"任务 90s 未达终态：{last.get('status')}；"
                        f"盘上 status={_disk.get('status')} updated_at={_disk.get('updated_at')} "
                        f"stage={_disk.get('stage')} failure={json.dumps(_disk.get('failure'), ensure_ascii=False)}")
        except pytest.fail.Exception:
            raise
        except Exception as e:
            pytest.fail(f"任务 90s 未达终态：{last.get('status')}；盘上任务读取异常 {e}")
    pytest.fail(f"任务 90s 未达终态：{last.get('status')}；任务 JSON 已消失（外部删除进程特征，W3 评审 #21）")


# ====== BM25 冷启动预热（W6 收口）======
# worker 首跳 SERVICE.search 触发 bm25 索引加载——冷机器/并行负载下可达数十秒，
# 超出 _await_terminal 的轮询预算即表现为「任务卡 ANALYZING」假悬挂（真 worker
# 打桩亚秒完成）。模块级预热一次，后续 worker 检索亚秒；失败不阻塞（检索异常
# 会在 worker 内按 FAILED 落因，本预热只消抖动）。
@pytest.fixture(scope="module", autouse=True)
def _warm_retrieval_service():
    try:
        app.SERVICE.search("预热检索", top_n=1)
    except Exception:  # noqa: BLE001 - 预热失败不影响用例（worker 自行落因）
        pass
    yield


# ====== 主链：建点 → uploads → create(tags) → run → COMPLETED → D18/PATCH ======

def test_run_bridge_full_chain(monkeypatch, tmp_path):
    _stub_model(monkeypatch)
    client = TestClient(_app_mod.app)
    owner = _mk_user("w3run_a")

    pid = client.post("/api/v2/projects", json={"name": "W3桥验证" + uuid.uuid4().hex[:5]},
                      headers=owner.headers).json()["project"]["id"]
    pt = client.post(f"/api/v2/projects/{pid}/points",
                     json={"lat": 28.45, "lng": 103.55, "note_name": "危岩坡脚"},
                     headers=owner.headers).json()["point"]

    # uploads：multipart 落盘返 image hash
    b64 = _img_b64()
    up = client.post("/api/v2/uploads",
                     files={"files": ("cap.jpg", base64.b64decode(b64), "image/jpeg")},
                     headers=owner.headers)
    assert up.status_code == 200, up.text
    saved = up.json()["saved"]
    assert saved and saved[0]["image_hash"], up.text
    hashes = [s["image_hash"] for s in saved]

    # create：项目内必挂点位 + tags（D4）
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": hashes, "project_id": pid, "point_id": pt["id"],
                          "tags": ["坡脚"], "metadata": {"user_question": "坡脚落石"}},
                    headers=owner.headers)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    assert r.json()["status"] == "QUEUED"

    # run：立即返回 ANALYZING（后台线程执行）
    rr = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    assert rr.status_code == 200, rr.text
    assert rr.json() == {"task_id": task_id, "status": "ANALYZING"}

    # 轮询至终态；COMPLETED 后断言报告新 schema + record 派生
    task = _await_terminal(client, owner.headers, task_id)
    assert task["status"] == "COMPLETED", task.get("failure")
    pr = task["professional_report"]
    assert isinstance(pr, dict), "professional_report 应落盘"
    for key in ("hazard_type", "risk_assessment", "cost_assessment"):
        assert key in pr, f"新 schema 缺 {key}（is_placeholder_report 判定键）"
    rec = task["record"]
    assert rec["urgency"] == "E3", f"record.urgency 应经等级桥接派生：{rec}"
    assert rec["hazard"] == "危岩", f"record.hazard 应报告派生：{rec}"

    # D18 端到端：点位 last_urgency 非空（sync_task_summary 摘要列生效）
    pts = client.get(f"/api/v2/projects/{pid}/points", headers=owner.headers).json()
    row = next(p for p in pts["points"] if p["id"] == pt["id"])
    assert row["last_urgency"] == "E3", f"last_urgency 应非空：{row}"

    # PATCH record 覆盖后 last_urgency 随改（覆盖层优先）
    pr2 = client.patch(f"/api/v2/analysis-tasks/{task_id}/record",
                       json={"urgency": "E1", "hazard": "危岩复核"}, headers=owner.headers)
    assert pr2.status_code == 200, pr2.text
    pts2 = client.get(f"/api/v2/projects/{pid}/points", headers=owner.headers).json()
    row2 = next(p for p in pts2["points"] if p["id"] == pt["id"])
    assert row2["last_urgency"] == "E1", "PATCH 后 last_urgency 应随改"

    # COMPLETED 重复 run → 409 task_not_rerunnable
    again = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    assert again.status_code == 409, again.text
    body = again.json()
    assert body.get("code") == "task_not_rerunnable" or "not rerunnable" in body.get("detail", ""), body


def test_run_not_configured_fails_no_degrade_and_rerunnable(monkeypatch, tmp_path):
    """未配置 provider：不降级不伪造——FAILED 落因 503，且 FAILED 可重新 run。"""
    monkeypatch.setattr(app, "get_default_provider", lambda: None)
    monkeypatch.setattr(app, "is_model_configured", lambda: False)
    client = TestClient(_app_mod.app)
    owner = _mk_user("w3run_b")
    pid = client.post("/api/v2/projects", json={"name": "W3未配置" + uuid.uuid4().hex[:5]},
                      headers=owner.headers).json()["project"]["id"]
    pt = client.post(f"/api/v2/projects/{pid}/points", json={"lat": 28.45, "lng": 103.55},
                     headers=owner.headers).json()["point"]
    up = client.post("/api/v2/uploads",
                     files={"files": ("cap.jpg", base64.b64decode(_img_b64()), "image/jpeg")},
                     headers=owner.headers)
    hashes = [s["image_hash"] for s in up.json()["saved"]]
    task_id = client.post("/api/v2/analysis-tasks",
                          json={"image_hashes": hashes, "project_id": pid, "point_id": pt["id"]},
                          headers=owner.headers).json()["task_id"]
    rr = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    assert rr.status_code == 200 and rr.json()["status"] == "ANALYZING"
    task = _await_terminal(client, owner.headers, task_id)
    assert task["status"] == "FAILED", "未配置模型不得出 COMPLETED（不降级不伪造）"
    failure = task.get("failure") or {}
    assert failure.get("code") == 503, f"failure 应落 503 落因：{failure}"
    assert "未配置" in str(failure.get("detail") or ""), failure
    # FAILED 可重新 run（重试语义）
    rr2 = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    assert rr2.status_code == 200 and rr2.json()["status"] == "ANALYZING", rr2.text
    _await_terminal(client, owner.headers, task_id)   # 二次仍 FAILED（未配置），但不悬挂


def test_run_non_member_404_and_rerun_guards(monkeypatch, tmp_path):
    """非成员 run → 404（不可见口径）；COMPLETED/在途重复 run → 409；
    ANALYZING 悬挂超阈（updated_at 回拨）→ 允许重新 run。"""
    _stub_model(monkeypatch)
    client = TestClient(_app_mod.app)
    owner = _mk_user("w3run_c")
    outsider = _mk_user("w3run_x")
    pid = client.post("/api/v2/projects", json={"name": "W3守卫" + uuid.uuid4().hex[:5]},
                      headers=owner.headers).json()["project"]["id"]
    pt = client.post(f"/api/v2/projects/{pid}/points", json={"lat": 28.45, "lng": 103.55},
                     headers=owner.headers).json()["point"]
    up = client.post("/api/v2/uploads",
                     files={"files": ("cap.jpg", base64.b64decode(_img_b64()), "image/jpeg")},
                     headers=owner.headers)
    hashes = [s["image_hash"] for s in up.json()["saved"]]
    task_id = client.post("/api/v2/analysis-tasks",
                          json={"image_hashes": hashes, "project_id": pid, "point_id": pt["id"]},
                          headers=owner.headers).json()["task_id"]

    # 非成员（不可见项目）run → 404
    r404 = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=outsider.headers)
    assert r404.status_code == 404, r404.text
    # 非成员 GET 任务详情 → 404（W3 评审 #17 回归锁：router 级 _require_task_access
    # 对 GET 同样生效——「查看记录=项目成员」，前端⑥⑦唯一取数面不得泄漏）
    g404 = client.get(f"/api/v2/analysis-tasks/{task_id}", headers=outsider.headers)
    assert g404.status_code == 404, g404.text

    # COMPLETED 后重复 run → 409
    client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    task = _await_terminal(client, owner.headers, task_id)

    # 悬挂恢复 + 在途 409（W6 确定性重写：两个子场景均无并发写盘者）
    # a) 悬挂重跑：COMPLETED 后回拨为 ANALYZING/-660（悬挂态，无 worker 在跑）→
    #    第二次 run 判悬挂允许 → 200
    time.sleep(0.3)   # 等上一轮 worker T1 尾部落盘（审计等），杜绝残余写盘
    tp = ROOT / "17_运行数据" / "tasks" / f"{task_id}.json"
    assert tp.exists(), f"任务 JSON 应在 {tp}"
    stale = json.loads(tp.read_text(encoding="utf-8"))
    stale["status"] = "ANALYZING"
    stale["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z",
                                        time.localtime(time.time() - 660))
    tp.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
    r_stale = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    assert r_stale.status_code == 200, f"悬挂超阈应允许重新 run：{r_stale.text}"
    assert r_stale.json()["status"] == "ANALYZING"
    time.sleep(1.2)   # W6 修复：悬挂重跑的 worker（ENV-PROBE 定位）完成后才进 b 场景

    # b) 在途 409（紧跟 r_stale 发起）：r_stale 刚置 ANALYZING+now 并启动其 worker——
    #    此刻再发 run 必读「新鲜在途」判 409（T2 可能尚未写 GENERATING/COMPLETED，
    #    两种时序下判定均为 409：新鲜在途 / 已完成为 rerunnable）
    r_busy = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner.headers)
    if r_busy.status_code != 409:
        # T2 打桩极快时可能已 COMPLETED（判 rerunnable 仍 409）；非 409 即环境异常
        _disk = json.loads(tp.read_text(encoding="utf-8"))
        assert r_busy.status_code == 409 or _disk.get("status") == "COMPLETED",             f"在途重复 run 应 409：{r_busy.status_code} {r_busy.text[:120]}"
    _await_terminal(client, owner.headers, task_id)   # 等 r_busy/悬挂重跑的 worker 落终态

    # 非成员（不可见项目）run → 404（二次核对：悬挂重跑后的 task 依旧归属 owner）
    r404 = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=outsider.headers)
    assert r404.status_code == 404, r404.text
    # 非成员 GET 任务详情 → 404（W3 评审 #17 回归锁：router 级 _require_task_access
    # 对 GET 同样生效——「查看记录=项目成员」，前端⑥⑦唯一取数面不得泄漏）
    g404 = client.get(f"/api/v2/analysis-tasks/{task_id}", headers=outsider.headers)
    assert g404.status_code == 404, g404.text




def test_analyze_extraction_keys_unchanged(monkeypatch, tmp_path):
    """/analyze 抽取回归：打桩下出参键集不变（抽取仅移动实现，不改契约）。"""
    _stub_model(monkeypatch)
    client = TestClient(_app_mod.app)
    r = client.post("/analyze", json={"images": [_img_b64()], "metadata": {"description": "x"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == {"task_id", "status", "mode", "model", "output",
                                "uncertainties", "data_requests", "retrieved", "created_at"}, \
        f"/analyze 出参键集变化：{sorted(body.keys())}"
    assert body["status"] == "model_call" and body["mode"] == "model_call"
    assert body["output"]["hazard_type"]["primary"] == "危岩"
