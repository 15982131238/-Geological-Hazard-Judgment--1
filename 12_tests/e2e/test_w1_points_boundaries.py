# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w1_points_boundaries.py - W1 点位接口边界与异常补充

在 test_points.py（正面用例 8 条）之外，把验收标准中可独立判定的边界/异常面补齐：

- 编号边界 + D19（定稿§三③/D5、L238）：_project_short_name 生成规则边界（空/空白
  → 'P'、单字取全、多字取前 2）；项目改名后新建点编号前缀仍为建项目时简称
  （projects.short_name 直读验证，不随改名同步）；同一项目序号 ≥100 自然三位
  （'马边-100'）；废弃点序号不复用（新点接 MAX(seq)+1，废弃点保留原号）
- 错误序（方案 7.1「身份先于值」）：非成员 + 非法坐标 → 404（不因参数校验泄漏
  项目存在性）；archived + 非法坐标 → 403（归档只读先于参数校验）；项目可见
  成员 + 非法坐标 → 400（值校验对可见成员仍生效）；正面控制：成员可建点
  （定稿§二 L27「各建自己的点」）且 can_manage 只归建点人本人
- 401（决策 #9 strict 默认）：6 条点位路由无 Authorization 头或坏令牌一律 401
- 坐标非有限值（定稿§三③ L98「坐标缺失不可确认」）：NaN/±Infinity 一律 400 且
  零落库。实现说明：httpx 的 json= 序列化对 NaN/Infinity 先抛 ValueError（JSON
  规范外），故本例用原始文本体 content= 构造——服务端 json.loads 能读入 NaN/Inf，
  正是要拦的输入；负数坐标仍按 6 位小数入库
- 并发废弃（D11/L114 状态机 CAS 单胜）：4 线程同时 abandon 恰一个 200、其余 409；
  status/abandoned_at/abandoned_by 单次落账（by=建点人）；记录不删仍可查；
  串行重复废弃 409
- 卡片口径一致性（定稿§四① L57-65）：GET /projects 的 point_count 与同项目
  /points 缺省列表 total 同口径（W1 取舍：废弃点计入项目点位数；?status=active
  只数 active），新项目 0——两处口径漂移可被本用例判红
- D13 留痕防泄漏（L236/L113）：直插 record_revisions 行（changes_json 含
  「修改次数/修改历史」字样）后，详情/列表响应全文仍无修改痕迹字段与字样，
  记录条目字段集合不变
- 软删项目（方案 4.6）：status='deleted' 后 6 条点位路由对 owner 与全局 admin
  一律 404（不可见优先，admin 无旁路）；不存在的项目同样 404

零出网：TestClient + 隔离 users 库（conftest users_db autouse），无模型调用、
无外网访问；所有 /api/v2 调用带 Authorization: Bearer 头（401 用例显式构造
缺失/坏令牌并断言 401）。
"""
from __future__ import annotations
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
_app_spec = _u.spec_from_file_location("appmod_w1pb", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w1pb"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

_RECORD_FIELDS = {"task_id", "created_at", "owner_name", "urgency", "hazard",
                  "tags", "status"}
_BAD_TOKEN = {"Authorization": "Bearer not-a-valid-token"}


# ====== 夹具与直插助手（与 test_points.py 同口径） ======

def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W1-bd-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, name=None) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": name or ("w1bd项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _mk_point(client, headers, pid, lat=30.1234567, lng=103.7654321, note=None):
    body = {"lat": lat, "lng": lng}
    if note is not None:
        body["note_name"] = note
    r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _uid(users_db, pid) -> int:
    return int(_sql(users_db, "SELECT owner_id FROM projects WHERE id=?", (pid,))[0]["owner_id"])


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _insert_point_row(users_db, pid, seq, code, created_by) -> None:
    """直插 project_points 行：模拟项目已有 seq 号点位的历史状态（本用例建点前）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_points(project_id, seq, code, note_name, lat, lng,"
            " status, created_by, created_at, updated_at)"
            " VALUES(?,?,?,'',30.0,103.0,'active',?,?,?)",
            (pid, seq, code, int(created_by),
             "2026-01-01T00:00:00+0800", "2026-01-01T00:00:00+0800"))
        conn.commit()
    finally:
        conn.close()


def _insert_task(users_db, pid, point_id, owner_uid, task_id, created_at,
                 urgency="", hazard="", status="COMPLETED") -> None:
    """直插 project_tasks 索引行（本期无「带 point_id 建单」接口，见 W2 工单）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_tasks(task_id, project_id, owner_uid, status, created_at,"
            " point_id, urgency, hazard, image_count)"
            " VALUES(?,?,?,?,?,?,?,?, 0)",
            (task_id, pid, int(owner_uid), status, created_at, point_id, urgency, hazard))
        conn.commit()
    finally:
        conn.close()


def _call(client, verb: str, url: str, body, headers):
    """统一动词分发（httpx TestClient 的 get 不接受 json= 参数，故按 body 是否
    为空分流）；所有调用仍显式带 headers=。"""
    if body is None:
        return getattr(client, verb)(url, headers=headers)
    return getattr(client, verb)(url, json=body, headers=headers)


def _insert_revision(users_db, task_id, editor_uid, changes_json) -> None:
    """直插 record_revisions 行（W2 写入面；本例只验证读侧不泄漏，D13）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO record_revisions(task_id, editor_uid, edited_at, changes_json)"
            " VALUES(?,?,?,?)",
            (task_id, int(editor_uid), "2026-07-02T00:00:00+0800", changes_json))
        conn.commit()
    finally:
        conn.close()


# ====== 编号边界 + D19（定稿§三③/D5/L238） ======

def test_w1_numbering_short_name_rules_and_d19_freeze(auth_headers, users_db):
    """简称生成规则边界（单点定义 auth_module._project_short_name）；项目改名后
    short_name 不随动（D19），新建点编号前缀仍为建项目时简称；序号 ≥100 自然
    三位；废弃点序号不复用（新点接 MAX(seq)+1，废弃点保留原号）；列表按 seq 升序。"""
    am = _app_mod.authm
    assert [am._project_short_name(x) for x in (None, "", "   ")] == ["P", "P", "P"]
    assert am._project_short_name("甲") == "甲"          # 不足 2 字取全部
    assert am._project_short_name("ABCD") == "AB"        # 多字取前 2
    assert am._project_short_name(" 马边 ") == "马边"     # 去空白

    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers, name="马边地质灾害调查")
    p1 = _mk_point(client, auth_headers, pid)
    assert p1["code"] == "马边-01", p1
    # D19：项目改名不同步 short_name（只在 create 时写入），新点前缀仍为旧简称
    r = client.patch(f"/api/v2/projects/{pid}", json={"name": "改名后的项目"},
                     headers=auth_headers)
    assert r.status_code == 200, r.text
    assert _sql(users_db, "SELECT short_name FROM projects WHERE id=?",
                (pid,))[0]["short_name"] == "马边"
    p2 = _mk_point(client, auth_headers, pid)
    assert p2["code"] == "马边-02", p2
    # 序号 ≥100 自然三位：直插 seq=99 行后新建 → '马边-100'
    _insert_point_row(users_db, pid, 99, "马边-99", _uid(users_db, pid))
    p3 = _mk_point(client, auth_headers, pid)
    assert p3["code"] == "马边-100", p3
    # 废弃点序号不复用：废弃 p1 后新点接 MAX(seq)+1=101，p1 保留原号
    assert client.post(f"/api/v2/projects/{pid}/points/{p1['id']}/abandon",
                       headers=auth_headers).status_code == 200
    p4 = _mk_point(client, auth_headers, pid)
    assert p4["code"] == "马边-101" and p4["id"] != p1["id"], p4
    body = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
    assert [p["code"] for p in body["points"]] == [
        "马边-01", "马边-02", "马边-99", "马边-100", "马边-101"], body


# ====== 错误序：身份先于值（方案 7.1） ======

def test_w1_identity_before_value_on_point_writes(auth_headers, users_db):
    """非成员即使传非法坐标/超长备注也一律 404（不泄漏项目存在性）；archived 项目
    即使传非法坐标也 403（归档只读先判）；项目可见成员传非法坐标 → 400（值校验
    对可见成员仍生效）。正面控制：成员可建点且 can_manage 只归建点人本人。"""
    member = _mk_user("w1pbm_")
    outsider = _mk_user("w1pbo_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        pt = _mk_point(client, auth_headers, pid, note="坡脚")
        _add_member(users_db, pid, member.id)

        # 非成员：非法/缺失/类型错的值一律 404（身份先于值）
        for body in ({"lat": 900.0, "lng": 103.0}, {"lng": 103.0},
                     {"lat": "30", "lng": 103.0}):
            r = client.post(f"/api/v2/projects/{pid}/points", json=body,
                            headers=outsider.headers)
            assert r.status_code == 404, (body, r.status_code, r.text)
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt['id']}",
                         json={"note_name": "长" * 51}, headers=outsider.headers)
        assert r.status_code == 404, r.text   # >50 的 400 不先于不可见判定

        # 项目可见成员：值校验生效（非法/缺失坐标 → 400）
        for body in ({"lat": 900.0, "lng": 103.0}, {"lng": 103.0}):
            r = client.post(f"/api/v2/projects/{pid}/points", json=body,
                            headers=member.headers)
            assert r.status_code == 400, (body, r.status_code, r.text)

        # 正面控制：成员合法建点 200；can_manage 只归建点人（owner 看成员点为 false）
        r = client.post(f"/api/v2/projects/{pid}/points",
                        json={"lat": 30.5, "lng": 103.5, "note_name": "成员点"},
                        headers=member.headers)
        assert r.status_code == 200, r.text
        mp = r.json()["point"]
        assert mp["created_by"] == member.id and mp["can_manage"] is True, mp
        by_id = {p["id"]: p for p in
                 client.get(f"/api/v2/projects/{pid}/points",
                            headers=auth_headers).json()["points"]}
        assert by_id[mp["id"]]["can_manage"] is False, by_id[mp["id"]]
        assert by_id[pt["id"]]["can_manage"] is True, by_id[pt["id"]]

        # archived：非法值也 403（require_project('write') 先于坐标/备注名校验）
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        for body in ({"lat": 900.0, "lng": 103.0}, {"lng": 103.0}):
            r = client.post(f"/api/v2/projects/{pid}/points", json=body,
                            headers=auth_headers)
            assert r.status_code == 403, (body, r.status_code, r.text)
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt['id']}",
                         json={"note_name": "长" * 51}, headers=auth_headers)
        assert r.status_code == 403, r.text
        # 删除点位（云端实测反馈②）同样受归档只读拦截（require_project('write')）：
        # 建点人本人对无记录点 DELETE 也 403（须先由 owner 置回 active）
        r = client.delete(f"/api/v2/projects/{pid}/points/{pt['id']}",
                          headers=auth_headers)
        assert r.status_code == 403, r.text
    finally:
        for u in (member, outsider):
            _app_mod.authm.delete_user(u.id)


# ====== 401：无头/坏令牌（决策 #9 strict） ======

def test_w1_point_routes_reject_missing_or_bad_token_401(auth_headers):
    """strict（默认）下 6 条点位路由无 Authorization 头 → 401、坏令牌 → 401
    （防半认证状态），不进入任何项目/参数判定。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    calls = (
        ("get", f"/api/v2/projects/{pid}/points", None),
        ("post", f"/api/v2/projects/{pid}/points", {"lat": 30.0, "lng": 103.0}),
        ("get", f"/api/v2/projects/{pid}/points/{pt['id']}", None),
        ("patch", f"/api/v2/projects/{pid}/points/{pt['id']}", {"note_name": "x"}),
        ("delete", f"/api/v2/projects/{pid}/points/{pt['id']}", None),
        ("post", f"/api/v2/projects/{pid}/points/{pt['id']}/abandon", None),
    )
    for verb, url, body in calls:
        r = _call(client, verb, url, body, {})
        assert r.status_code == 401, (verb, url, r.status_code, r.text)
        r = _call(client, verb, url, body, _BAD_TOKEN)
        assert r.status_code == 401, (verb, url, r.status_code, r.text)


# ====== 坐标非有限值：400 且零落库 ======

def test_w1_coord_non_finite_rejected_and_no_write(auth_headers, users_db):
    """NaN/±Infinity 一律 400 且零落库；负数坐标（南纬/西经）仍按 6 位小数入库。
    构造说明：httpx 的 json= 序列化对非有限值先抛 ValueError，故用原始文本体
    content= 发送（服务端 json.loads 能读入 NaN/Inf，正是要拦的输入）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    raw_headers = {**auth_headers, "Content-Type": "application/json"}
    for label, body in (("NaN-lat", '{"lat": NaN, "lng": 103.0}'),
                        ("Infinity-lat", '{"lat": Infinity, "lng": 103.0}'),
                        ("-Infinity-lat", '{"lat": -Infinity, "lng": 103.0}'),
                        ("NaN-lng", '{"lat": 30.0, "lng": NaN}'),
                        ("Infinity-lng", '{"lat": 30.0, "lng": Infinity}')):
        r = client.post(f"/api/v2/projects/{pid}/points",
                        content=body.encode("utf-8"), headers=raw_headers)
        assert r.status_code == 400, (label, r.status_code, r.text)
    assert _sql(users_db, "SELECT id, lat, lng FROM project_points WHERE project_id=?",
                (pid,)) == []   # 被拒即零写（无半落库/无 NaN 入库）

    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": -30.1234567, "lng": -103.7654321},
                    headers=auth_headers)
    assert r.status_code == 200, r.text
    p = r.json()["point"]
    assert (p["lat"], p["lng"]) == (-30.123457, -103.765432), p


# ====== 并发废弃：CAS 单胜（D11/L114） ======

def test_w1_concurrent_abandon_single_winner(auth_headers, users_db):
    """4 线程同时 abandon 恰一个 200、其余 409；status/abandoned_at/abandoned_by
    单次落账（by=建点人）；记录不删仍可查；串行重复废弃 409。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid, note="并发废弃")
    owner_uid = _uid(users_db, pid)
    tid = "ts_w1bca" + uuid.uuid4().hex[:8]
    _insert_task(users_db, pid, pt["id"], owner_uid, tid, "2026-06-01T00:00:00+0800",
                 urgency="E2", hazard="危岩")

    n_threads = 4
    barrier = threading.Barrier(n_threads)
    lock = threading.Lock()
    results: list = []

    def _aborter(k: int):
        c = TestClient(_app_mod.app)
        barrier.wait(timeout=60)
        try:
            r = c.post(f"/api/v2/projects/{pid}/points/{pt['id']}/abandon",
                       headers=auth_headers)
            with lock:
                results.append((k, r.status_code, r.text[:100]))
        except Exception as e:  # noqa: BLE001 - 收集后统一断言
            with lock:
                results.append((k, "exc", repr(e)))

    threads = [threading.Thread(target=_aborter, args=(k,)) for k in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert all(not t.is_alive() for t in threads), "废弃线程未在超时内结束"
    codes = sorted(r[1] for r in results)
    assert codes == [200, 409, 409, 409], results

    rows = _sql(users_db, "SELECT status, abandoned_at, abandoned_by FROM project_points"
                          " WHERE id=?", (pt["id"],))
    assert rows[0]["status"] == "abandoned" and rows[0]["abandoned_at"], rows
    assert int(rows[0]["abandoned_by"]) == owner_uid, rows
    detail = client.get(f"/api/v2/projects/{pid}/points/{pt['id']}", headers=auth_headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["point"]["status"] == "abandoned" and body["total"] == 1, body
    assert [r["task_id"] for r in body["records"]] == [tid], body   # 记录不删仍可查
    assert client.post(f"/api/v2/projects/{pid}/points/{pt['id']}/abandon",
                       headers=auth_headers).status_code == 409


# ====== 卡片口径一致性（定稿§四① L57-65） ======

def test_w1_card_point_count_same_scope_as_default_list(auth_headers):
    """GET /projects 每项 point_count 与同项目 /points 缺省列表 total 同口径
    （W1 取舍：废弃点仍计入项目点位数；?status=active 只数 active）；新项目 0。
    两处口径若漂移（如卡片只数 active 而列表缺省含废弃）本用例判红。"""
    client = TestClient(_app_mod.app)
    pid_a = _mk_project(client, auth_headers)
    pid_b = _mk_project(client, auth_headers)
    a1 = _mk_point(client, auth_headers, pid_a)
    _mk_point(client, auth_headers, pid_a)
    assert client.post(f"/api/v2/projects/{pid_a}/points/{a1['id']}/abandon",
                       headers=auth_headers).status_code == 200

    cards = {p["id"]: p for p in
             client.get("/api/v2/projects", headers=auth_headers).json()["projects"]}
    assert cards[pid_a]["point_count"] == 2, cards[pid_a]
    assert cards[pid_b]["point_count"] == 0, cards[pid_b]
    default_total = client.get(f"/api/v2/projects/{pid_a}/points",
                               headers=auth_headers).json()["total"]
    active_total = client.get(f"/api/v2/projects/{pid_a}/points?status=active",
                              headers=auth_headers).json()["total"]
    assert default_total == cards[pid_a]["point_count"] == 2, (default_total, cards[pid_a])
    assert active_total == 1, active_total


# ====== D13：修改留痕不泄漏 ======

def test_w1_record_revisions_never_exposed(auth_headers, users_db):
    """直插 record_revisions 行（changes_json 含「修改次数/修改历史」字样）后，
    点位详情/列表响应全文不得出现修改痕迹字段/字样，记录条目字段集合不变。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    owner_uid = _uid(users_db, pid)
    tid = "ts_w1brev" + uuid.uuid4().hex[:8]
    _insert_task(users_db, pid, pt["id"], owner_uid, tid, "2026-07-01T00:00:00+0800",
                 urgency="E3", hazard="滑坡")
    _insert_revision(users_db, tid, owner_uid,
                     '{"note": "修改次数 3；修改历史（后台留档）"}')

    detail = client.get(f"/api/v2/projects/{pid}/points/{pt['id']}", headers=auth_headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert [r["task_id"] for r in body["records"]] == [tid], body
    assert set(body["records"][0]) == _RECORD_FIELDS, sorted(body["records"][0])
    listing = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers)
    text = detail.text + listing.text
    for word in ("修改次数", "修改历史", "revision", "changes_json", "edited_at"):
        assert word not in text, word


# ====== 软删项目：6 条点位路由一律 404 ======

def test_w1_soft_deleted_project_all_point_routes_404(auth_headers):
    """status='deleted' 后 6 条点位路由（含删除点位，云端实测反馈②）对 owner 与
    全局 admin 一律 404（不可见优先，admin 无旁路）；不存在的项目同样 404。"""
    admin = _mk_user("w1pbda_", role="admin")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        pt = _mk_point(client, auth_headers, pid)
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200, r.text
        for hdrs in (auth_headers, admin.headers):
            for verb, url, body in (
                    ("get", f"/api/v2/projects/{pid}/points", None),
                    ("post", f"/api/v2/projects/{pid}/points",
                     {"lat": 30.0, "lng": 103.0}),
                    ("get", f"/api/v2/projects/{pid}/points/{pt['id']}", None),
                    ("patch", f"/api/v2/projects/{pid}/points/{pt['id']}",
                     {"note_name": "x"}),
                    ("delete", f"/api/v2/projects/{pid}/points/{pt['id']}", None),
                    ("post", f"/api/v2/projects/{pid}/points/{pt['id']}/abandon", None)):
                rr = _call(client, verb, url, body, hdrs)
                assert rr.status_code == 404, (verb, url, rr.status_code, rr.text)
        assert client.get("/api/v2/projects/99999999/points",
                          headers=auth_headers).status_code == 404
    finally:
        _app_mod.authm.delete_user(admin.id)
