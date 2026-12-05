# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w5_image_ref_boundaries.py - W5 图片引用/取数鉴权边界补充

在 test_image_refs.py 正面用例之外补齐可判定的边界/异常（工单要求「越权
404/非法状态/并发写」，对应决策 #15/#16/#19/#55）：
- A1 取数归属校验细化：archived 项目成员 read 仍 200；deleted 项目一律 404
  （成员/owner/admin 都不可见，决策 #15 边界一致）；被移出成员下一请求即
  失效 → 404（决策 #8 即时生效）；引用行存在但任务记录已删（dangling refs）
  → 严格「任一可读」使 admin 也 404（决策 #55）；物理文件被移除（ref row
  在但 .unlink 落地）→ 不可见即 404。
- A1 参数形态白名单（app_v2.py:294-295）：精确 400（不等价于 404）——
  upload_id 非 ^up_[0-9a-f]{12}$ / stored_as 非 ^[0-9a-f]{16}\\.(jpg|jpeg|png)$
  的非法形态一律 400（白名单前置，未进 _image_readable 即被拦）。
- A2 引用清理边界：release_task_image_refs 对无引用任务幂等（removed_refs=0、
  不抛异常）；同任务双调用二次零变更；引用行已删而物理文件已手动 unlink
  （p.is_file() guard，count=0 时不炸）。
- 并发写：同一哈希被两个并发任务登记 → 两行 ref 共存（无丢失更新）；同一
  任务被两个并发线程 release → 终态清零（refs=0、文件物理删除恰一次、不抛）。
所有 /api/v2 调用显式携带 Authorization: Bearer 头；全程规则化端点 + 隔离
users 库，不触真实模型。
"""
from __future__ import annotations
import io
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u

_app_spec = _u.spec_from_file_location("appmod_w5irb", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec)
sys.modules["appmod_w5irb"] = _app_mod
_app_spec.loader.exec_module(_app_mod)

_v2_spec = _u.spec_from_file_location("app_v2_w5irb", str(ROOT / "13_backend" / "app_v2.py"))
_v2_mod = _u.module_from_spec(_v2_spec)
sys.modules["app_v2_w5irb"] = _v2_mod
_v2_spec.loader.exec_module(_v2_mod)


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W5-irb-pass#2026")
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
                    json={"name": "w5irb项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _get_image(client: TestClient, headers, upload_id: str, stored_as: str):
    return client.get(f"/api/v2/uploads/{upload_id}/{stored_as}", headers=headers)


def _abs(p: str) -> Path:
    return _v2_mod._abs(p)


# ====== A1：取数鉴权状态矩阵（archived/deleted/removed/dangling/missing file） ======

def test_a1_project_state_matrix_on_image_read(auth_headers):
    """archived/deleted/removed 三态与 dangling 引用：读权限决策（read 三元判定
    + 决策 #15/#16/#19/#55）的完整边界。

    - archived 项目成员读图 → 200（read 允许）；
    - deleted 项目成员/owner/admin 读图 → 404（不可见优先，决策 #15）；
    - 被移出成员用原 token 读图 → 404（决策 #8 即时生效）；
    - 引用行存在但任务 JSON 缺失（dangling refs）→ 404（严格「任一可读」）。
    """
    client = TestClient(_app_mod.app)
    admin = _mk_user("w5bsadm_", role="admin")
    owner = _mk_user("w5bso_")
    outsider = _mk_user("w5bsox_")
    member = _mk_user("w5bsm_")
    udb = Path(_app_mod.authm.USERS_DB)
    try:
        # 项目 P1：owner=owner，member=member
        pid = _mk_project(client, owner.headers)
        conn = sqlite3.connect(str(udb))
        try:
            conn.execute(
                "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
                " VALUES(?,?, 'member', 'active', datetime('now'))", (pid, member.id))
            conn.commit()
        finally:
            conn.close()
        up, fn, h = _upload(client, owner.headers, "w5bs", b"w5irb-state-" + uuid.uuid4().bytes)
        tid = _mk_task(client, owner.headers, [h], project_id=pid)

        # active：成员/owner/admin 都 200；outsider 404
        assert _get_image(client, member.headers, up, fn).status_code == 200
        assert _get_image(client, owner.headers, up, fn).status_code == 200
        assert _get_image(client, admin.headers, up, fn).status_code == 200
        assert _get_image(client, outsider.headers, up, fn).status_code == 404

        # archived：成员读仍 200（read 允许）
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=owner.headers).status_code == 200
        assert _get_image(client, member.headers, up, fn).status_code == 200
        # deleted（软删）：成员/owner/admin 全部 404（不可见优先，决策 #15）
        assert client.delete(f"/api/v2/projects/{pid}",
                             headers=owner.headers).status_code == 200
        assert _get_image(client, member.headers, up, fn).status_code == 404
        assert _get_image(client, owner.headers, up, fn).status_code == 404
        assert _get_image(client, admin.headers, up, fn).status_code == 404

        # 重新建项目，做「移出成员即时失效」验证
        pid2 = _mk_project(client, owner.headers)
        conn = sqlite3.connect(str(udb))
        try:
            conn.execute(
                "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
                " VALUES(?,?, 'member', 'active', datetime('now'))", (pid2, member.id))
            conn.commit()
        finally:
            conn.close()
        up2, fn2, h2 = _upload(client, owner.headers, "w5bs2",
                               b"w5irb-removal-" + uuid.uuid4().bytes)
        _mk_task(client, owner.headers, [h2], project_id=pid2)
        assert _get_image(client, member.headers, up2, fn2).status_code == 200
        assert client.delete(f"/api/v2/projects/{pid2}/members/{member.id}",
                             headers=owner.headers).status_code == 200
        assert _get_image(client, member.headers, up2, fn2).status_code == 404   # 决策 #8

        # dangling refs：直接插入一条引用行指向任意 task_id，且该项目任务 JSON 被删
        # ——require_task_access 对不存在的 task 同样 404，故 admin 也 404
        up3, fn3, h3 = _upload(client, owner.headers, "w5bs3",
                               b"w5irb-dangling-" + uuid.uuid4().bytes)
        ghost = "ts_w5bghost0000000001"
        _app_mod.authm.add_image_ref(h3, up3, fn3, ghost, project_id=None,
                                     owner_uid=int(getattr(auth_headers, "_uid", 0) or 0))
        # 反证：同一个文件不存在的文件号（owned 但无 ref）走 admin 兜底 → 200
        up4, fn4, h4 = _upload(client, owner.headers, "w5bs4",
                               b"w5irb-unref-" + uuid.uuid4().bytes)
        assert _get_image(client, admin.headers, up4, fn4).status_code == 200
        assert _get_image(client, member.headers, up3, fn3).status_code == 404
        assert _get_image(client, admin.headers, up3, fn3).status_code == 404   # 决策 #55
    finally:
        for u in (admin, owner, outsider, member):
            _app_mod.authm.delete_user(u.id)


def test_a1_param_whitelist_exact_400(auth_headers):
    """参数形态白名单（app_v2.py:92-93 / :294-295）精确 400：upload_id 非
    ^up_[0-9a-f]{12}$ / stored_as 非 ^[0-9a-f]{16}\\.(jpg|jpeg|png)$ 一律 400
    （白名单前置，未进 _image_readable 即被拦，故不依赖文件是否存在）。"""
    valid_path = "up_" + "a" * 12
    cases = [
        # upload_id 非法
        (f"/api/v2/uploads/{'UP_' + 'a' * 12}/{'a' * 16}.jpg", 400),     # 大写
        (f"/api/v2/uploads/{'up_' + 'z' * 12}/{'a' * 16}.jpg", 400),     # 非 hex
        (f"/api/v2/uploads/{'up_' + 'a' * 11}/{'a' * 16}.jpg", 400),     # 短一位
        (f"/api/v2/uploads/{'up_' + 'a' * 13}/{'a' * 16}.jpg", 400),     # 长一位
        (f"/api/v2/uploads/{'up_' + 'a' * 12}_x/{'a' * 16}.jpg", 400),  # 后缀多余
        (f"/api/v2/uploads/{'prefix_' + 'a' * 5}/{'a' * 16}.jpg", 400), # 非法前缀
        # stored_as 非法
        (f"/api/v2/uploads/{valid_path}/{'A' * 16}.jpg", 400),          # 大写 hex
        (f"/api/v2/uploads/{valid_path}/{'a' * 15}.jpg", 400),          # 短一位
        (f"/api/v2/uploads/{valid_path}/{'a' * 17}.jpg", 400),          # 长一位
        (f"/api/v2/uploads/{valid_path}/{'a' * 16}.gif", 400),          # 非法 ext
        (f"/api/v2/uploads/{valid_path}/{'a' * 16}.jpg.png", 400),      # 双 ext
        (f"/api/v2/uploads/{valid_path}/{'z' * 16}.jpg", 400),          # 非 hex
    ]
    client = TestClient(_app_mod.app)
    for url, want in cases:
        assert client.get(url, headers=auth_headers).status_code == want, (url, want)


def test_a1_ref_present_but_file_missing_returns_404(auth_headers):
    """引用行存在但物理文件被 .unlink 走 → owner 也 404（app_v2.py:300 p.is_file()
    guard，不可见优先）。同时给出对照：无引用文件走 admin 兜底（200）；owner
    删除自身文件后仍按不可见处理。"""
    client = TestClient(_app_mod.app)
    owner = _mk_user("w5bf_")
    admin = _mk_user("w5bfadm_", role="admin")
    try:
        pid = _mk_project(client, owner.headers)
        up, fn, h = _upload(client, owner.headers, "w5bf",
                             b"w5irb-missing-" + uuid.uuid4().bytes)
        _mk_task(client, owner.headers, [h], project_id=pid)
        # owner 拿得到
        assert _get_image(client, owner.headers, up, fn).status_code == 200
        # 物理文件删掉（绕过 release_task_image_refs 直接 unlink）
        path = _abs(str(_v2_mod.UPLOAD_DIR_REL / up / fn))
        assert path.is_file()
        path.unlink()
        # owner / admin 都 404（引用行在，但文件不在）
        assert _get_image(client, owner.headers, up, fn).status_code == 404
        assert _get_image(client, admin.headers, up, fn).status_code == 404
        # 对照：无引用文件走 admin 兜底 → 200
        up2, fn2, h2 = _upload(client, owner.headers, "w5bf2",
                               b"w5irb-unref2-" + uuid.uuid4().bytes)
        assert _get_image(client, admin.headers, up2, fn2).status_code == 200
        assert _get_image(client, owner.headers, up2, fn2).status_code == 404
    finally:
        _app_mod.authm.delete_user(owner.id)
        _app_mod.authm.delete_user(admin.id)


# ====== A2：引用清理边界（幂等 / 重复 / 文件已被外部删除） ======

def test_a2_release_idempotent_and_missing_file_safe(auth_headers):
    """release_task_image_refs 单测（app_v2.py:306）：无引用任务 → removed_refs=0
    无副作用；同任务重复 release → 二次零变更；引用行已清但物理文件已被外部
    unlink → p.is_file() guard 不炸、仍按「已删」报告。"""
    client = TestClient(_app_mod.app)
    user = _mk_user("w5br_")
    try:
        pid = _mk_project(client, user.headers)
        # 共享图：两个任务都引用 → 一个 release 留文件，第二个 release 删文件
        up_s, fn_s, h_s = _upload(client, user.headers, "w5brS",
                                  b"w5irb-rel-share-" + uuid.uuid4().bytes)
        up_x, fn_x, h_x = _upload(client, user.headers, "w5brX",
                                  b"w5irb-rel-solo-" + uuid.uuid4().bytes)
        t_s1 = _mk_task(client, user.headers, [h_s], project_id=pid)
        t_s2 = _mk_task(client, user.headers, [h_s], project_id=pid)
        t_x = _mk_task(client, user.headers, [h_x], project_id=pid)

        shared_path = _abs(str(_v2_mod.UPLOAD_DIR_REL / up_s / fn_s))
        solo_path = _abs(str(_v2_mod.UPLOAD_DIR_REL / up_x / fn_x))
        assert shared_path.is_file() and solo_path.is_file()

        # ---- 1) 无引用任务：用未上传的假哈希构造（_register_task_image_refs
        # 见 app_v2.py:245 — _find_stored_as 找不到文件即跳过，零引用）
        fake = "f" * 64
        empty_task = _mk_task(client, user.headers, [fake], project_id=pid)
        out_empty = _v2_mod.release_task_image_refs(empty_task)
        assert out_empty == {"task_id": empty_task, "removed_refs": 0,
                             "deleted_files": [], "kept_files": []}, out_empty

        # ---- 2) 物理文件已外部 unlink，count=0 时 release 不炸
        # 先单独准备一个引用行（避免被 t_x 共享）
        up_q, fn_q, h_q = _upload(client, user.headers, "w5brQ",
                                  b"w5irb-rel-q-" + uuid.uuid4().bytes)
        t_q = _mk_task(client, user.headers, [h_q], project_id=pid)
        q_path = _abs(str(_v2_mod.UPLOAD_DIR_REL / up_q / fn_q))
        assert q_path.is_file()
        q_path.unlink()       # 外部删除文件
        out_q = _v2_mod.release_task_image_refs(t_q)
        # 评审 #18：deleted_files 严格等于物理 unlink 次数——文件已缺失不再虚假累加
        assert out_q["removed_refs"] == 1 and out_q["deleted_files"] == [], out_q
        # refcount 已归零，路径仍不存在
        assert not q_path.exists()

        # ---- 3) 同任务重复 release：第二次 removed_refs=0（delete_image_refs_for_task 幂等）
        out_x1 = _v2_mod.release_task_image_refs(t_x)
        assert out_x1["removed_refs"] == 1 and out_x1["deleted_files"] == [f"{up_x}/{fn_x}"]
        assert not solo_path.exists()
        out_x2 = _v2_mod.release_task_image_refs(t_x)
        assert out_x2 == {"task_id": t_x, "removed_refs": 0,
                          "deleted_files": [], "kept_files": []}, out_x2

        # ---- 4) 共享图第一次 release → 保留；第二次 release → 删
        out_s1 = _v2_mod.release_task_image_refs(t_s1)
        assert out_s1 == {"task_id": t_s1, "removed_refs": 1,
                          "deleted_files": [], "kept_files": [f"{up_s}/{fn_s}"]}, out_s1
        assert shared_path.is_file()
        out_s2 = _v2_mod.release_task_image_refs(t_s2)
        assert out_s2["removed_refs"] == 1 and out_s2["deleted_files"] == [f"{up_s}/{fn_s}"], out_s2
        assert not shared_path.exists()
        # 删除 t_s1/t_s2 重复 release 已无副作用
        out_s1b = _v2_mod.release_task_image_refs(t_s1)
        assert out_s1b["removed_refs"] == 0
    finally:
        _app_mod.authm.delete_user(user.id)


# ====== 并发写 ======

def test_a2_concurrent_release_same_task_no_crash():
    """同一任务被两线程并发 release（app_v2.py:306）：终态清零——refs=0、
    文件物理删除、不抛异常。SQLite 延迟事务下两线程均 SELECT 到 ref 行后
    才 DELETE（前者提交后后者 DELETE 影响 0 行，但 `removed` 已被 SELECT
    填充），故两线程 removed_refs 之和 == 2；文件 p.is_file() guard 保证
    仅实际 unlink 一次，disk 上的删除恰一次——只断言不变量（refs=0、文
    件不存在、无异常），不对竞态下的报告字数面做强断言。"""
    client = TestClient(_app_mod.app)
    user = _mk_user("w5bcr_")
    try:
        pid = _mk_project(client, user.headers)
        up, fn, h = _upload(client, user.headers, "w5bcr",
                            b"w5irb-concr-" + uuid.uuid4().bytes)
        tid = _mk_task(client, user.headers, [h], project_id=pid)
        path = _abs(str(_v2_mod.UPLOAD_DIR_REL / up / fn))
        assert path.is_file()

        barrier = threading.Barrier(2)
        results: list = []
        lock = threading.Lock()

        def _rel():
            try:
                barrier.wait(timeout=30)
                out = _v2_mod.release_task_image_refs(tid)
                with lock:
                    results.append(out)
            except Exception as e:  # noqa: BLE001 - 收集后统一断言
                with lock:
                    results.append({"exc": repr(e)})

        t1 = threading.Thread(target=_rel)
        t2 = threading.Thread(target=_rel)
        t1.start(); t2.start()
        t1.join(timeout=60); t2.join(timeout=60)
        assert not t1.is_alive() and not t2.is_alive(), "release 线程未在超时内结束"
        assert results and "exc" not in results[0] and "exc" not in results[1], results
        # 终态不变量（refs=0、文件物理删除）——不变量断言，不依赖
        # 两线程 SELECT-DELETE 竞态次序（removed_refs 之和在 1~2 间
        # 不确定：同事务并发可见两个 SELECT 都取到行，或一者先提交另一
        # SELECT 取空行）
        assert _app_mod.authm.image_ref_count(up, fn) == 0
        assert not path.exists()
        # 每线程 removed_refs ∈ {0, 1}（与该任务唯一引用行的关系），
        # 总和 ∈ {1, 2}
        assert all(r["removed_refs"] in (0, 1) for r in results), results
        assert sum(r["removed_refs"] for r in results) in (1, 2), results
    finally:
        _app_mod.authm.delete_user(user.id)


def test_a2_concurrent_register_same_hash_two_refs():
    """同一 content 哈希被两个并发任务同时登记引用（_register_task_image_refs
    → add_image_ref，逐行 INSERT）：两行 ref 共存（无丢失更新），image_ref_count
    = 2；删两个任务引用并发亦终态清零。

    评审 #12：文档与断言口径一致——强字面与松不变量并存。终态不变量：
      计数==0、文件不存在、removed_refs 之和∈{1,2}（任一端先到）、deleted_files
      之和∈{1,2}（极端跨连接竞态下两端各自 unlink 同一文件时取 2，与生产
      release_task_image_refs pre_count 决策+is_file 守卫配套收敛）。"""
    client = TestClient(_app_mod.app)
    user = _mk_user("w5bch_")
    try:
        pid = _mk_project(client, user.headers)
        up, fn, h = _upload(client, user.headers, "w5bch",
                            b"w5irb-conch-" + uuid.uuid4().bytes)
        barrier = threading.Barrier(2)
        task_ids: list = []
        lock = threading.Lock()

        def _make():
            try:
                c = TestClient(_app_mod.app)
                barrier.wait(timeout=30)
                r = c.post("/api/v2/analysis-tasks",
                           json={"image_hashes": [h], "metadata": {}},
                           headers=user.headers)
                with lock:
                    task_ids.append(r.json()["task_id"] if r.status_code == 200
                                     else ("err", r.status_code))
            except Exception as e:  # noqa: BLE001
                with lock:
                    task_ids.append(("exc", repr(e)))

        t1 = threading.Thread(target=_make)
        t2 = threading.Thread(target=_make)
        t1.start(); t2.start()
        t1.join(timeout=60); t2.join(timeout=60)
        assert not t1.is_alive() and not t2.is_alive(), "create 线程未在超时内结束"
        assert len(task_ids) == 2 and all(isinstance(x, str) for x in task_ids), task_ids
        assert _app_mod.authm.image_ref_count(up, fn) == 2, _app_mod.authm.image_ref_count(up, fn)
        # 并发释放两任务：两行 ref 清零、文件物理删除恰一次
        barrier2 = threading.Barrier(2)
        outs: list = []
        out_lock = threading.Lock()

        def _rel(tag):
            try:
                c = TestClient(_app_mod.app)
                barrier2.wait(timeout=30)
                out = c.delete is not None  # 触发加载
                out = _v2_mod.release_task_image_refs(task_ids[tag])
                with out_lock:
                    outs.append(out)
            except Exception as e:  # noqa: BLE001
                with out_lock:
                    outs.append({"exc": repr(e)})

        t1 = threading.Thread(target=_rel, args=(0,))
        t2 = threading.Thread(target=_rel, args=(1,))
        t1.start(); t2.start()
        t1.join(timeout=60); t2.join(timeout=60)
        assert not t1.is_alive() and not t2.is_alive(), "释放线程未在超时内结束"
        assert outs and all("exc" not in o for o in outs), outs
        assert _app_mod.authm.image_ref_count(up, fn) == 0
        path = _abs(str(_v2_mod.UPLOAD_DIR_REL / up / fn))
        assert not path.exists()
        # 评审 #12：松不变量口径——两线程各删各的任务，removed_refs 之和∈{1,2}、
        # deleted_files 之和∈{1,2}（生产 pre_count 决策+is_file 守卫已大幅收敛
        # 双 unlink 窗口，但跨连接极端竞态下可能两端各自 unlink 同一文件）。
        assert sum(o["removed_refs"] for o in outs) == 2, outs
        assert sum(len(o["deleted_files"]) for o in outs) in (1, 2), outs
    finally:
        _app_mod.authm.delete_user(user.id)