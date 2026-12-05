# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w4_export_semantics.py - W4 ⑧筛选与导出 语义缝补测（TestClient）

与 test_records_filter_export.py（W4 后端面全量）互补的两条语义缝，均为前端
判定逻辑所依赖的服务端契约（此前无人断言）：
1. 普通 400 的 detail 不得含「收窄」关键词——前端 v2_export.js 的超限文案判定是
   「st===400 且 detail 含 narrow/上限/收窄」（W4 评审 #1：一切 400 一刀切会把
   from>to 等参数错误误报成「记录过多」）；本用例锁定服务端侧的前提：
   date_from>date_to（project_auth.py:2418 "date_from is after date_to"）与
   非法日期格式（:2415 经 _parse_date_arg）的 detail 均不含收窄关键词。
2. GET /records 出参 server_today 作为时间预设基准的**可用性半边**：以出参
   server_today 驱动 date_from=date_to 筛选（⑧「今日」预设的实际查询形态），
   total 与同参 export.xlsx 数据行数一致、且与全量差值可解释——既有 e2e:312 只断
   出参值==当天，未断「拿它当筛选参数能用」。
全程 TestClient + 隔离 users 库；造数走真实 API（项目→点位→analysis-tasks 挂点），
任务 JSON 由根 conftest _clean_runtime_products 逐测清理。
"""
from __future__ import annotations

import io
import sys
import uuid
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4sem", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec)
sys.modules["appmod_w4sem"] = _app_mod
_app_spec.loader.exec_module(_app_mod)

_NARROW_WORDS = ("narrow", "上限", "收窄")


def _mk_user(prefix: str):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-sem-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    token = am.make_token(uid, am.normalize_role("user"), name)
    from types import SimpleNamespace
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _seed_today_records(client, headers) -> tuple:
    """建项目+点位+两条当天记录（不同标签），返回 (pid, tag_a, tag_b)。"""
    r = client.post("/api/v2/projects", json={"name": "W4语义缝" + uuid.uuid4().hex[:6]},
                    headers=headers)
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    pt = client.post(f"/api/v2/projects/{pid}/points",
                     json={"lat": 28.45, "lng": 103.55}, headers=headers).json()["point"]
    tag_a, tag_b = "今日坡脚" + uuid.uuid4().hex[:4], "今日裂缝" + uuid.uuid4().hex[:4]
    for tags in ([tag_a], [tag_b]):
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w4sem-" + uuid.uuid4().hex[:12] + "0" * 40,
                                               "w4sem-" + uuid.uuid4().hex[:12] + "0" * 40][:1],
                              "project_id": pid, "point_id": pt["id"], "tags": tags},
                        headers=headers)
        assert r.status_code == 200, r.text
    return pid, tag_a, tag_b


def test_generic_400_detail_never_carries_narrow_keyword(auth_headers):
    """前端「记录过多，请收窄筛选范围后导出」只应在真超限时出现：参数类 400 的
    detail 不得含收窄关键词（否则 v2_export.js 双判定会误报）。"""
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/projects", json={"name": "W4误报面" + uuid.uuid4().hex[:6]},
                    headers=auth_headers)
    assert r.status_code == 200, r.text
    url = f"/api/v2/projects/{r.json()['project']['id']}/records"
    for bad in ("?date_from=2026-02-01&date_to=2026-01-01",   # from>to（project_auth.py:2418）
                "?date_from=2026/01/01",                        # 非法格式（_parse_date_arg）
                "?date_from=2030-13-99"):
        r = client.get(url + bad, headers=auth_headers)
        assert r.status_code == 400, (bad, r.text)
        detail = str(r.json().get("detail") or "")
        for w in _NARROW_WORDS:
            assert w not in detail, f"参数错误 {bad} 的 detail 不得含收窄关键词：{detail!r}"


def test_server_today_drives_today_preset_parity(auth_headers):
    """以出参 server_today 驱动「今日」预设（date_from=date_to=server_today）：
    total 与同参导出数据行数一致；叠加 tag 的组合同参同样一致（⑧同参语义的服务端半边）。"""
    client = TestClient(_app_mod.app)
    pid, tag_a, tag_b = _seed_today_records(client, auth_headers)
    base = f"/api/v2/projects/{pid}/records"

    body = client.get(base, headers=auth_headers).json()
    st = body.get("server_today")
    assert st, f"/records 出参应含 server_today：{body.keys()}"
    assert len(body["records"]) == 2, body   # 两条均为当天建（服务端 created_at）

    # 「今日」预设形态：total=2；同参导出数据行数=2（行集一致）
    q = f"?date_from={st}&date_to={st}"
    r1 = client.get(base + q, headers=auth_headers)
    assert r1.status_code == 200 and r1.json()["total"] == 2, r1.text
    x1 = client.get(base + "/export.xlsx" + q, headers=auth_headers)
    assert x1.status_code == 200, x1.text
    ws = openpyxl.load_workbook(io.BytesIO(x1.content)).active
    assert ws.max_row - 1 == 2, f"同参导出应 2 数据行（实际 {ws.max_row - 1}）"

    # 今日 + 单标签组合：total=1 且导出行集一致（同参语义跨条件组合成立）
    q2 = f"?date_from={st}&date_to={st}&tag={tag_a}"
    r2 = client.get(base + q2, headers=auth_headers)
    assert r2.json()["total"] == 1, r2.text
    x2 = client.get(base + "/export.xlsx" + q2, headers=auth_headers)
    ws2 = openpyxl.load_workbook(io.BytesIO(x2.content)).active
    assert ws2.max_row - 1 == 1, f"组合同参导出应 1 数据行（实际 {ws2.max_row - 1}）"
    tags_col = [row[6] for row in ws2.iter_rows(min_row=2, values_only=True)]
    assert all(tag_a in (c or "") for c in tags_col), f"导出行应命中 {tag_a}：{tags_col}"
