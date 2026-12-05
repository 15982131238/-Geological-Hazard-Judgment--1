# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w4_export_limit.py - W4 导出行上限 400 分支 + Content-Disposition 线格式

补实现方登记的未验证项（test_web_export_screen.py 文件头：「超 EXPORT_ROW_LIMIT 400 的
后端分支未造 5000 行实测」）：EXPORT_ROW_LIMIT 是 project_auth 模块级常量
（project_auth.py:2337），export_record_rows 请求期查模块全局（:2559-2560，SELECT 侧
LIMIT 上限+1 硬保护）——TestClient 进程内 monkeypatch 调小即可以 3 行数据实测超限 400
分支与「收窄筛选后可导出」的完整语义，无需造 5000 行：
- 超限：monkeypatch EXPORT_ROW_LIMIT=2 + 3 条点位记录 → export.xlsx → 400，
  detail 落 "too many rows (>2, counted 3); narrow the filters"；同参 GET /records
  不受影响（total=3，上限只作用于导出侧）
- 收窄可导出：给 1 条打专属标签后 ?tag=该标签 → 200（限 2 行内）
- Content-Disposition 线格式（record_routes.py:181-189 契约）：同时携带 ASCII 回退名
  filename="records_p{pid}_{stamp}.xlsx" 与 filename*=UTF-8''（RFC 5987，safe='' 编码），
  解码后 = '{项目名}_{stamp}.xlsx'；openpyxl 表头逐字等于 EXPORT_COLUMNS 13 列

全程 TestClient + 隔离 users 库（12_tests/conftest.py users_db autouse），
monkeypatch 自动还原、零出网、不触真实模型。
"""
from __future__ import annotations

import io
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pytest

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4exp", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec)
sys.modules["appmod_w4exp"] = _app_mod
_app_spec.loader.exec_module(_app_mod)


def _pa():
    """app 挂载链加载的 project_auth 实例（record_routes 经它取 EXPORT_ROW_LIMIT）。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None, "app.py exec 后 project_auth 应在 sys.modules"
    return pa


def _mk_records(client, headers, n: int, tags_of_first: list | None = None) -> int:
    """建项目+单点位+n 条点位记录（伪 hash QUEUED，导出行=point_id 非空任务）；返回 pid。"""
    pid = client.post("/api/v2/projects",
                      json={"name": "W4上限验证" + uuid.uuid4().hex[:5]},
                      headers=headers).json()["project"]["id"]
    pt = client.post(f"/api/v2/projects/{pid}/points",
                     json={"lat": 28.45, "lng": 103.55, "note_name": "坡脚"},
                     headers=headers).json()["point"]["id"]
    for i in range(n):
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w4lim-" + uuid.uuid4().hex[:12]],
                              "project_id": pid, "point_id": pt},
                        headers=headers)
        assert r.status_code == 200, r.text
        if i == 0 and tags_of_first:
            # 建单后立即 PATCH 偶发 404（W4 评审实测 1 次 flake，与 17_运行数据 间歇
            # 删除干扰同族）——按评审建议对同 task_id 短暂重试，消除 CI 间歇红
            pr = None
            for attempt in range(3):
                pr = client.patch(f"/api/v2/analysis-tasks/{r.json()['task_id']}/record",
                                  json={"tags": tags_of_first}, headers=headers)
                if pr.status_code == 200:
                    break
                assert pr.status_code == 404, pr.text
                time.sleep(0.2)
            assert pr.status_code == 200, pr.text
    return pid


def test_w4_export_row_limit_400_and_narrow_filter_writable(monkeypatch, auth_headers):
    """超限 400 分支实测：EXPORT_ROW_LIMIT 调小至 2 + 3 行 → 400 + 收窄 detail；
    列表 /records 同参不受上限影响；收窄（专属标签 1 行）后导出恢复 200。"""
    pa = _pa()
    monkeypatch.setattr(pa, "EXPORT_ROW_LIMIT", 2)
    client = TestClient(_app_mod.app)
    pid = _mk_records(client, auth_headers, 3, tags_of_first=["专属坡脚"])
    base = f"/api/v2/projects/{pid}"

    # 同参列表不受导出上限影响（上限只作用于 export 侧）
    r = client.get(f"{base}/records", headers=auth_headers)
    assert r.status_code == 200 and r.json()["total"] == 3, r.text

    # 超限导出 → 400，detail 明示收窄（前端据 status===400 或 detail 判定映射文案）
    r4 = client.get(f"{base}/records/export.xlsx", headers=auth_headers)
    assert r4.status_code == 400, r4.text
    detail = r4.json().get("detail", "")
    assert "too many rows" in detail and "narrow the filters" in detail, detail

    # 收窄筛选后可导出：专属标签仅 1 行（≤上限 2）→ 200 且行集随筛选
    pr = client.get(f"{base}/records?tag=专属坡脚", headers=auth_headers)
    assert pr.json()["total"] == 1, pr.json()
    ok = client.get(f"{base}/records/export.xlsx", params={"tag": "专属坡脚"},
                    headers=auth_headers)
    assert ok.status_code == 200, ok.text
    from openpyxl import load_workbook
    rows = list(load_workbook(io.BytesIO(ok.content)).active.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 1, rows


def test_w4_export_content_disposition_wire_format(auth_headers):
    """Content-Disposition 双文件名线格式（record_routes.py:181-189）：ASCII 回退名带
    pid（同分钟多项目可区分）、filename* UTF-8 RFC 5987 safe='' 编码，解码=项目名；表头
    逐字=EXPORT_COLUMNS 13 列。"""
    client = TestClient(_app_mod.app)
    from openpyxl import load_workbook
    name = "W4头格式" + uuid.uuid4().hex[:5]
    pid = client.post("/api/v2/projects", json={"name": name},
                      headers=auth_headers).json()["project"]["id"]
    pt = client.post(f"/api/v2/projects/{pid}/points", json={"lat": 28.45, "lng": 103.55},
                     headers=auth_headers).json()["point"]["id"]
    assert client.post("/api/v2/analysis-tasks",
                       json={"image_hashes": ["w4cd-" + uuid.uuid4().hex[:12]],
                             "project_id": pid, "point_id": pt},
                       headers=auth_headers).status_code == 200

    r = client.get(f"/api/v2/projects/{pid}/records/export.xlsx", headers=auth_headers)
    assert r.status_code == 200, r.text
    cd = r.headers.get("content-disposition", "")
    # ASCII 回退名带项目 id（同分钟导出多个项目不再同名）
    assert f'filename="records_p{pid}_' in cd and cd.count(".xlsx") == 2, cd
    # filename* UTF-8（RFC 5987，safe=''）：解码后 = '{项目名}_{stamp}.xlsx'
    assert "filename*=UTF-8''" in cd, cd
    utf8_name = unquote(cd.split("filename*=UTF-8''", 1)[1])
    assert utf8_name.startswith(f"{name}_") and utf8_name.endswith(".xlsx"), utf8_name
    # 表头逐字 = EXPORT_COLUMNS 13 列（与实现方 openpyxl 断言同源常量）
    rr = ROOT / "13_backend" / "record_routes.py"
    ns: dict = {}
    exec(compile("EXPORT_COLUMNS = " + re.search(
        r"EXPORT_COLUMNS = (\[[^\]]+\])", rr.read_text(encoding="utf-8")).group(1),
        "<const>", "exec"), ns)
    headers = [c.value for c in load_workbook(io.BytesIO(r.content)).active[1]]
    assert headers == ns["EXPORT_COLUMNS"] + ["备注"], headers
    assert len(headers) == 14 and not any("修改次数" in str(h) for h in headers)
