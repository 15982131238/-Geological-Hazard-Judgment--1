# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_image_refs.py - W5 图片引用模型与取数鉴权（验收 A1/A2）

覆盖工单 W5①：
- A1 归属校验（决策 #19/#55）：GET /api/v2/uploads/{upload_id}/{file} 按
  project_tasks 归属放行——调用者可 read 任一引用该图的任务即放行；跨项目任务
  拿 upload hash+文件名 → 404；无任何引用的文件非 admin → 404、admin → 200；
  被引用任务成员 → 200；同一哈希被多任务/多项目共享时「任一可读」放行。
  边界登记：有引用时 admin 同走「任一可读」（决策 #15：他人个人任务 admin 亦
  404），无引用文件才走 admin 兜底——工单「无引用且非 admin→404」同文。
- A2 引用计数清理（app_v2.release_task_image_refs）：模拟删引用至 0 后物理
  文件被清理、>0 保留（清理函数单测直调，不依赖未落地的任务硬删接口）。

真实模型密钥调用：无（全程规则化端点 + 隔离 users 库）。所有 /api/v2 请求携带
Authorization: Bearer 头。
"""
from __future__ import annotations
import io
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w5ir", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w5ir"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

# 清理函数直调用（A2：不依赖未落地的任务硬删接口）——独立装载 app_v2，
# _auth_module() 经 sys.modules 共用 app.py 的 auth 实例（同一隔离 users 库）。
_v2_spec = _u.spec_from_file_location("app_v2_w5ir", str(ROOT / "13_backend" / "app_v2.py"))
_v2_mod = _u.module_from_spec(_v2_spec); sys.modules["app_v2_w5ir"] = _v2_mod; _v2_spec.loader.exec_module(_v2_mod)


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W5-ir-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _upload(client: TestClient, headers, tag: str, content: bytes):
    """POST /uploads → (upload_id, stored_as, image_hash)。"""
    r = client.post("/api/v2/uploads", headers=headers,
                    files=[("files", (f"{tag}.jpg", io.BytesIO(content), "image/jpeg"))])
    assert r.status_code == 200, r.text
    saved = r.json()["saved"]
    assert len(saved) == 1, r.text
    return saved[0]["task_id"], saved[0]["stored_as"], saved[0]["image_hash"]


def _point_id(client: TestClient, headers, pid: int) -> int:
    """W2① 起「项目内建单必挂点位」：前置夹具建一个点位并返回其 id
    （本文件断言不涉点位数，仅满足建单契约）。"""
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": 30.0, "lng": 103.0}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]["id"]


def _mk_task(client: TestClient, headers, hashes, project_id=None) -> str:
    body = {"image_hashes": list(hashes), "metadata": {}}
    if project_id is not None:
        body["project_id"] = project_id
        body["point_id"] = _point_id(client, headers, project_id)   # W2①
    r = client.post("/api/v2/analysis-tasks", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _mk_project(client: TestClient, headers) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": "w5ir项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _get_image(client: TestClient, headers, upload_id: str, stored_as: str):
    return client.get(f"/api/v2/uploads/{upload_id}/{stored_as}", headers=headers)


# ====== A1：归属校验（决策 #19/#55） ======

def test_a1_visibility_matrix(auth_headers):
    """成员 200 / 跨项目 404 / 无引用非 admin 404、admin 200 / 任一可读放行 /
    非法参数 400。"""
    client = TestClient(_app_mod.app)
    user_a = _mk_user("w5ira_")           # P1 owner，T1 创建者
    user_b = _mk_user("w5irb_")           # P2 owner（跨项目）
    admin = _mk_user("w5iradm_", role="admin")
    pid1 = _mk_project(client, user_a.headers)
    pid2 = _mk_project(client, user_b.headers)
    try:
        up1, f1, h1 = _upload(client, user_a.headers, "w5ir1", b"w5ir-img-one-" + uuid.uuid4().bytes)
        up3, f3, h3 = _upload(client, user_a.headers, "w5ir3", b"w5ir-img-three-" + uuid.uuid4().bytes)
        up4, f4, h4 = _upload(client, user_a.headers, "w5ir4", b"w5ir-img-four-" + uuid.uuid4().bytes)

        _mk_task(client, user_a.headers, [h1], project_id=pid1)
        t_p1 = _mk_task(client, user_a.headers, [h4], project_id=pid1)
        t_p2 = _mk_task(client, user_b.headers, [h4], project_id=pid2)
        assert t_p1 and t_p2

        r = _get_image(client, user_a.headers, up1, f1)
        assert r.status_code == 200, r.text
        r = _get_image(client, admin.headers, up1, f1)
        assert r.status_code == 200, r.text
        r = _get_image(client, user_b.headers, up1, f1)
        assert r.status_code == 404, r.text
        r = _get_image(client, user_b.headers, up3, f3)
        assert r.status_code == 404, r.text
        r = _get_image(client, admin.headers, up3, f3)
        assert r.status_code == 200, r.text
        r = _get_image(client, user_b.headers, up4, f4)
        assert r.status_code == 200, r.text
        r = _get_image(client, user_a.headers, up4, f4)
        assert r.status_code == 200, r.text
        r = client.get("/api/v2/uploads/not-a-dir/../etc/passwd", headers=user_a.headers)
        assert r.status_code in (400, 404), r.text
        r = client.get(f"/api/v2/uploads/{up1}/..%2F..%2Fusers.db", headers=user_a.headers)
        assert r.status_code in (400, 404), r.text
        r = client.get(f"/api/v2/uploads/{up1}/{f1}", headers={})
        assert r.status_code == 401, r.text
    finally:
        # 评审 #14：与 test_w5_image_ref_boundaries 一致，user 行从表引离开放
        # （conftest 只清 17_运行数据 文件，不清 users 表；uuid 命名跨测试不撞名
        # 但长期累积风险——每次用例主动 delete_user 隔离不留尾巴）。
        for u in (user_a, user_b, admin):
            try:
                _app_mod.authm.delete_user(u.id)
            except Exception:   # noqa: BLE001
                pass


def test_a1_personal_task_boundary_admin(auth_headers):
    """边界登记：文件被**他人个人任务**引用时，admin 不在「任一可读」内（决策 #15），
    无引用文件才走 admin 兜底；owner 本人 200。"""
    client = TestClient(_app_mod.app)
    owner = _mk_user("w5irp_")
    admin = _mk_user("w5irpadm_", role="admin")
    try:
        up, f, h = _upload(client, owner.headers, "w5irp", b"w5ir-personal-" + uuid.uuid4().bytes)
        _mk_task(client, owner.headers, [h])
        assert _get_image(client, owner.headers, up, f).status_code == 200
        assert _get_image(client, admin.headers, up, f).status_code == 404
    finally:
        for u in (owner, admin):
            try:
                _app_mod.authm.delete_user(u.id)
            except Exception:   # noqa: BLE001
                pass


# ====== A2：引用计数清理（清理函数单测，不依赖未落地的 DELETE 接口） ======

def test_a2_refcount_cleanup_keeps_shared_deletes_zero():
    """删引用至 0 → 物理文件删除、空目录回收；>0（仍被共享任务引用）→ 保留。"""
    client = TestClient(_app_mod.app)
    user = _mk_user("w5irc_")
    try:
        up_shared, f_shared, h_shared = _upload(client, user.headers, "w5irc1",
                                                b"w5ir-shared-" + uuid.uuid4().bytes)
        up_solo, f_solo, h_solo = _upload(client, user.headers, "w5irc2",
                                          b"w5ir-solo-" + uuid.uuid4().bytes)
        t_shared1 = _mk_task(client, user.headers, [h_shared])
        t_shared2 = _mk_task(client, user.headers, [h_shared])
        t_solo = _mk_task(client, user.headers, [h_solo])

        am = _v2_mod._auth_module()
        assert len(am.image_refs_for_task(t_shared1)) == 1
        assert len(am.image_refs_for_task(t_solo)) == 1

        shared_path = _v2_mod._abs(str(_v2_mod.UPLOAD_DIR_REL / up_shared / f_shared))
        solo_path = _v2_mod._abs(str(_v2_mod.UPLOAD_DIR_REL / up_solo / f_solo))
        assert shared_path.is_file() and solo_path.is_file()

        out1 = _v2_mod.release_task_image_refs(t_shared1)
        assert out1["removed_refs"] == 1 and out1["kept_files"] == [f"{up_shared}/{f_shared}"], out1
        assert shared_path.is_file()
        assert am.image_refs_for_task(t_shared1) == []
        assert len(am.image_refs_for_task(t_shared2)) == 1

        out2 = _v2_mod.release_task_image_refs(t_solo)
        assert out2["removed_refs"] == 1 and out2["deleted_files"] == [f"{up_solo}/{f_solo}"], out2
        assert not solo_path.exists()
        assert not solo_path.parent.exists()

        out3 = _v2_mod.release_task_image_refs(t_shared2)
        assert out3["deleted_files"] == [f"{up_shared}/{f_shared}"], out3
        assert not shared_path.exists()
    finally:
        try:
            _app_mod.authm.delete_user(user.id)
        except Exception:   # noqa: BLE001
            pass
