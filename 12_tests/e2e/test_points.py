# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_points.py - W1 点位数据模型与接口（验收：定稿§三②③④、§四②③④、
§二权限矩阵、D5/D11/D13/D15/D18/D19；目标澄清§三.2/3/4/6、§七.2/8）

覆盖：
- DDL：init_db 幂等；project_points/record_tags/record_revisions 三表与唯一/普通
  索引在位（索引身份按 PRAGMA index_list/index_info 逐项校验 unique 标志 + 列组合，
  评审 #9）；project_tasks(point_id, created_at) 读侧索引在位（评审 #1/#13）；
  projects.short_name 与 project_tasks.point_id + 四摘要列在位；存量库（旧形
  projects/project_tasks）走 PRAGMA + ALTER 补列并回填 short_name 与补建点索引
  （D19：改名本期不同步）
- 编号：项目「马边地质灾害调查」建点 → code='马边-01'、第 4 点 '马边-04'；
  同项目并发 20 次建点后 code/seq 无重复（UNIQUE(project_id,seq)/(project_id,code)
  + 撞约束重取）
- 权限（定稿 L27 / L110）：PATCH 备注名与 abandon 一律仅建点人本人——本人 200、
  其他成员 403、非成员 404、**全局 admin 403**（点位域与 W4 成员/邀请域的 admin
  超集口径故意不同）；PATCH 缺 note_name（空体 {}）→ 400 且备注名不变（评审 #2）；
  重复废弃 409；废弃后记录条数不变、status=='abandoned'、记录仍可查；archived
  项目写 403 / 读 200
- 错误序（方案 7.1，W1 评审 #3/#11）：身份判定先于 payload 形状与值校验——非成员
  + 未知字段/非法坐标/超长备注名一律 404，archived + 非法值 403，可见成员才 400
- 读路径（定稿§四② L82/D18）：直插 project_tasks(point_id, urgency) 索引行后
  last_urgency=该点 **urgency 非空** 且 created_at 最大行的等级（在途/失败记录
  urgency='' 不冲淡已有等级，评审 #4/#12）、task_count 正确、无记录点/全在途点
  last_urgency==''（禁止猜值）；归属错配行（point_id 命中但 project_id 不符）不计入
  task_count/记录（评审 #4/#5 冗余列守卫）；不读 17_运行数据/tasks 盘（有索引行无
  盘文件 → 计入；有盘文件无索引行 → 不计入；且 _task_json_path 被打桩即炸仍正常）。
  **说明**：本用例只作读路径单测，D18 着色的端到端验收在 W2（经修改链路），
  不以直插索引行充当端到端证据。
- 卡片取数（定稿§四① L57-65）：GET /projects 每项含 point_count（与
  member_count/task_count 同级）；新项目 point_count==0；取数不依赖每项目一次
  /points 请求（无 N+1：list_points 打桩即炸仍返回正确 point_count）；项目出参
  含 short_name（③屏编号预览取数面，评审 #14，前端不得自行推导简称）
- 记录条目（D15/D13，定稿§四④ L113）：字段集合恰为 {task_id, created_at,
  owner_name, urgency, hazard, tags, status} 且 created_at 倒序；响应体全文不含
  「修改次数/修改历史/revision」
- 校验（目标澄清§三.4/§七.2）：跨项目 point_id → 404；lat/lng 缺失/越界/非数值
  → 400；note_name >50 字 → 400；未知字段 → 400；出参不含手机号

**本工单不覆盖（无接口，非漏测，评审 #8/#10）**：①在废弃点位继续判别（记录创建面
应被拒）与②记录内容修改的判别人本人口径（非判别人改 → 403、本人改即时生效/可二次
修改/后台留痕不外显）——两者都属 W2 判别页建单与修改接口；W1 只立 record_tags/
record_revisions DDL 与读侧，W2 需补端到端用例（含「响应不含 revision 字样」）。

所有 /api/v2 请求携带 Authorization: Bearer 头；模型密钥调用：无（规则化端点，
不触真实模型）；隔离 users 库由 conftest.users_db（autouse）提供。
"""
from __future__ import annotations
import sqlite3
import sys
import tempfile
import shutil
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w1pts", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w1pts"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
_POINT_FIELDS = {"id", "project_id", "code", "note_name", "lat", "lng", "status",
                 "created_by", "created_by_name", "created_at", "updated_at",
                 "last_urgency", "task_count", "can_manage"}
_RECORD_FIELDS = {"task_id", "created_at", "owner_name", "urgency", "hazard",
                  "tags", "status"}


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W1-pts-pass#2026")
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
                    json={"name": name or ("w1p项目" + uuid.uuid4().hex[:8])}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _mk_point(client, headers, pid, lat=30.1234567, lng=103.7654321, note=None):
    body = {"lat": lat, "lng": lng}
    if note is not None:
        body["note_name"] = note
    r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _insert_task(users_db, pid, point_id, owner_uid, task_id, created_at,
                 urgency="", hazard="", status="QUEUED") -> None:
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


def _insert_tag(users_db, task_id, pid, tag) -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO record_tags(task_id, project_id, tag, created_at)"
            " VALUES(?,?,?, datetime('now'))", (task_id, pid, tag))
        conn.commit()
    finally:
        conn.close()


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _index_map(users_db, table: str) -> dict:
    """{索引名: (unique, (列…))}（PRAGMA index_list + index_info，评审 #9：
    sqlite_master 只证「名字存在」，证不了唯一性与列组合）。"""
    out = {}
    for r in _sql(users_db, "PRAGMA index_list(%s)" % table):
        cols = tuple(c["name"] for c in _sql(users_db, "PRAGMA index_info(%s)" % r["name"]))
        out[r["name"]] = (bool(r["unique"]), cols)
    return out


# ====== DDL 幂等 + 存量补列/回填（定稿§三②③④、D5/D19） ======

_LEGACY_PROJECTS_DDL = """
CREATE TABLE IF NOT EXISTS projects(
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    description   TEXT DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'active',
    owner_id      INTEGER NOT NULL,
    invite_policy TEXT NOT NULL DEFAULT 'owner_only',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    archived_at   TEXT,
    deleted_at    TEXT
)"""

_LEGACY_TASKS_DDL = """
CREATE TABLE IF NOT EXISTS project_tasks(
    task_id     TEXT PRIMARY KEY,
    project_id  INTEGER,
    owner_uid   INTEGER NOT NULL,
    status      TEXT DEFAULT '',
    created_at  TEXT NOT NULL,
    urgency       TEXT DEFAULT '',
    hazard        TEXT DEFAULT '',
    confidence    TEXT DEFAULT '',
    risk_level    TEXT DEFAULT '',
    summary_text  TEXT DEFAULT '',
    cost_tier     TEXT DEFAULT '',
    thumb_ref     TEXT DEFAULT '',
    image_count   INTEGER DEFAULT 0
)"""


def test_point_ddl_idempotent_and_legacy_migration_backfills_short_name(users_db,
                                                                       monkeypatch):
    """A1 前置：init_db 连跑两次无错；三新表与索引在位；projects.short_name 与
    project_tasks.point_id/四摘要列在位。存量库（旧形表）经 PRAGMA + ALTER 补列，
    projects.short_name 以 _project_short_name(name) 回填；已回填值不被覆盖。"""
    am = _app_mod.authm
    am.init_db()
    am.init_db()   # 幂等重跑
    names = {r["name"] for r in _sql(users_db,
                                     "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"project_points", "record_tags", "record_revisions"} <= names, names
    # 索引身份：unique 标志 + 列组合逐项对齐验收清单（评审 #9；只断名字存在判据太弱）
    assert _index_map(users_db, "project_points")["idx_project_points_seq"] == \
        (True, ("project_id", "seq")), _index_map(users_db, "project_points")
    assert _index_map(users_db, "project_points")["idx_project_points_code"] == \
        (True, ("project_id", "code")), _index_map(users_db, "project_points")
    assert _index_map(users_db, "project_points")["idx_project_points_status"] == \
        (False, ("project_id", "status")), _index_map(users_db, "project_points")
    assert _index_map(users_db, "record_tags")["idx_record_tags_unique"] == \
        (True, ("task_id", "tag")), _index_map(users_db, "record_tags")
    assert _index_map(users_db, "record_tags")["idx_record_tags_project"] == \
        (False, ("project_id", "tag")), _index_map(users_db, "record_tags")
    assert _index_map(users_db, "record_revisions")["idx_record_revisions_task"] == \
        (False, ("task_id",)), _index_map(users_db, "record_revisions")
    # 点位读侧取数索引（评审 #1/#13）：无它则每点全表扫 project_tasks
    assert _index_map(users_db, "project_tasks")["idx_project_tasks_point"] == \
        (False, ("point_id", "created_at")), _index_map(users_db, "project_tasks")
    pcols = {r["name"] for r in _sql(users_db, "PRAGMA table_info(projects)")}
    assert "short_name" in pcols, pcols
    tcols = {r["name"] for r in _sql(users_db, "PRAGMA table_info(project_tasks)")}
    assert {"point_id", "desc_digest", "cause_digest", "plan_digest", "cost_digest"} <= tcols, tcols

    # 存量库（旧形：无 short_name / 无 point_id / 无四摘要列）→ 补列 + 回填。
    # 门闩键按 auth_module.USERS_DB 派生（16_scripts 迁移脚本同口径注释）：
    # 指向临时库后才走「首启升级」真实分支。
    tmp = Path(tempfile.mkdtemp(prefix="gea_w1legacy_"))
    db = tmp / "users.db"
    monkeypatch.setattr(am, "USERS_DB", db)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(_LEGACY_PROJECTS_DDL + ";" + _LEGACY_TASKS_DDL + ";")
        conn.execute(
            "INSERT INTO projects(name, description, status, owner_id, invite_policy,"
            " created_at, updated_at) VALUES(?,?, 'active', 1, 'owner_only', ?, ?)",
            ("马边地质灾害调查", "", "2026-01-01T00:00:00+0800", "2026-01-01T00:00:00+0800"))
        conn.execute(
            "INSERT INTO projects(name, description, status, owner_id, invite_policy,"
            " created_at, updated_at) VALUES(?,?, 'active', 1, 'owner_only', ?, ?)",
            ("甲", "", "2026-01-01T00:00:00+0800", "2026-01-01T00:00:00+0800"))
        conn.commit()
        am._ensure_point_tables(conn)   # 升级首启：补列 + 回填
        pcols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
        tcols = {r["name"] for r in conn.execute("PRAGMA table_info(project_tasks)").fetchall()}
        assert "short_name" in pcols, pcols
        assert {"point_id", "desc_digest", "cause_digest", "plan_digest",
                "cost_digest"} <= tcols, tcols
        shorts = {r["name"]: r["short_name"] for r in
                  conn.execute("SELECT name, short_name FROM projects").fetchall()}
        assert shorts["马边地质灾害调查"] == "马边", shorts   # 前 2 字简称
        assert shorts["甲"] == "甲", shorts                   # 不足 2 取全部
        # 存量库点索引同源补建（评审 #1/#13：老库升级后 W2 直接受益）
        legacy_idx = {r[1] for r in conn.execute("PRAGMA index_list(project_tasks)")}
        assert "idx_project_tasks_point" in legacy_idx, legacy_idx
        # 已回填值不被覆盖（自行改过简称的项目，重跑迁移保持原值）
        conn.execute("UPDATE projects SET short_name='自定义' WHERE name='马边地质灾害调查'")
        conn.commit()
        am._DDL_DONE.discard(am._ddl_key("point"))   # 放开本库门闩，模拟再次升级
        am._ensure_point_tables(conn)
        assert conn.execute("SELECT short_name FROM projects WHERE name='马边地质灾害调查'"
                            ).fetchone()[0] == "自定义"
    finally:
        conn.close()
        shutil.rmtree(str(tmp), ignore_errors=True)


# ====== 编号（定稿 D5 / §三③）与并发取号 ======

def test_point_code_auto_numbering_and_concurrent_alloc(auth_headers, users_db):
    """项目「马边地质灾害调查」建点 → code='马边-01'，第 4 点 '马边-04'；坐标 6 位
    小数入库；出参字段集合与 can_manage=true；③屏编号预览取数面（项目出参含
    short_name，评审 #14）；同项目并发 20 次建点后 code/seq 无重复（唯一索引 +
    撞约束重取）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers, name="马边地质灾害调查")
    # ③选点屏在建点前画「点位编号：马边-01（自动）」：简称由服务端出参给出，
    # 前端不得自行推导（评审 #14）
    detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()["project"]
    assert detail["short_name"] == "马边", detail
    first = _mk_point(client, auth_headers, pid, lat=30.1234567, lng=103.7654321, note="坡脚")
    assert first["code"] == "马边-01" and first["status"] == "active", first
    assert first["lat"] == 30.123457 and first["lng"] == 103.765432, first   # 6 位小数
    assert first["task_count"] == 0 and first["last_urgency"] == "", first
    assert first["can_manage"] is True and first["created_by"] > 0, first
    assert set(first) == _POINT_FIELDS, sorted(first)
    assert first["created_by_name"], first
    for i in range(2, 5):
        p = _mk_point(client, auth_headers, pid, lat=30.0 + i, lng=103.0 + i)
        assert p["code"] == f"马边-{i:02d}", p
        assert p["note_name"] == "", p
    body = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
    assert [p["code"] for p in body["points"]] == ["马边-01", "马边-02", "马边-03", "马边-04"]
    assert body["total"] == 4, body
    assert "phone" not in client.get(f"/api/v2/projects/{pid}/points",
                                     headers=auth_headers).text

    # 并发 20 次建点：全部 200、code/seq 无重复（唯一索引 + 重取生效）
    n_threads = 20
    barrier = threading.Barrier(n_threads)
    lock = threading.Lock()
    gained: list = []
    errors: list = []

    def _creator(k: int):
        c = TestClient(_app_mod.app)
        barrier.wait(timeout=60)
        try:
            r = c.post(f"/api/v2/projects/{pid}/points",
                       json={"lat": 30.5 + k / 1000.0, "lng": 103.5 + k / 1000.0},
                       headers=auth_headers)
            with lock:
                if r.status_code == 200:
                    gained.append(r.json()["point"])
                else:
                    errors.append((k, r.status_code, r.text[:120]))
        except Exception as e:  # noqa: BLE001 - 收集后统一断言
            with lock:
                errors.append((k, "exc", repr(e)))

    threads = [threading.Thread(target=_creator, args=(k,)) for k in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert all(not t.is_alive() for t in threads), "建点线程未在超时内结束"
    assert not errors, errors
    assert len(gained) == n_threads, len(gained)
    codes = [p["code"] for p in gained]
    assert len(set(codes)) == n_threads, sorted(codes)
    rows = _sql(users_db, "SELECT seq, code FROM project_points WHERE project_id=?", (pid,))
    assert len(rows) == 4 + n_threads, len(rows)
    assert len({r["seq"] for r in rows}) == len(rows) == len({r["code"] for r in rows})
    assert {r["seq"] for r in rows} == set(range(1, 5 + n_threads))
    assert all(r["code"] == f"马边-{r['seq']:02d}" for r in rows), rows


# ====== 权限矩阵（定稿 L27 / L110）+ 废弃状态机（L114） ======

def test_point_rename_abandon_permissions_and_abandoned_state(auth_headers, users_db):
    """PATCH 备注名 / abandon 一律仅建点人本人：本人 200、其他成员 403、
    非成员 404、全局 admin 403（点位域无 admin 旁路）；PATCH 缺 note_name（空体
    {}）→ 400 且备注名不变（评审 #2：不得被当 None 静默清空）；重复废弃 409；
    废弃后 status=='abandoned'、记录条数不变、记录仍可查（不物理删除）、
    last_urgency 仍返回历史等级但前端灰优先（评审 #16）；?status= 过滤与非法词
    400；未知字段/超长备注名 400。废弃点「不可再判别」（在废弃点建单被拒）属 W2
    记录创建面（评审 #10），本用例不覆盖。"""
    member = _mk_user("w1ptm_")
    admin = _mk_user("w1pta_", role="admin")
    outsider = _mk_user("w1pto_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        point = _mk_point(client, auth_headers, pid, note="坡脚")
        pt_id = point["id"]
        _add_member(users_db, pid, member.id)
        # 成员可读（read），但 can_manage=false；admin 读放行（决策 #50）亦可，但
        # 点位域管理面（rename/abandon）对 admin 同样 403
        body = client.get(f"/api/v2/projects/{pid}/points", headers=member.headers).json()
        assert body["total"] == 1 and body["points"][0]["can_manage"] is False, body
        body = client.get(f"/api/v2/projects/{pid}/points", headers=admin.headers).json()
        assert body["total"] == 1 and body["points"][0]["can_manage"] is False, body
        assert client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                          headers=member.headers).status_code == 200

        # 非成员一律 404（不可见，防探测）；其他成员 403；全局 admin 403
        for hdrs, expect in ((outsider.headers, 404), (member.headers, 403),
                             (admin.headers, 403)):
            r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                             json={"note_name": "改名"}, headers=hdrs)
            assert r.status_code == expect, (expect, r.status_code, r.text)
            r = client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon", headers=hdrs)
            assert r.status_code == expect, (expect, r.status_code, r.text)
        assert client.get(f"/api/v2/projects/{pid}/points",
                          headers=outsider.headers).status_code == 404
        assert client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                          headers=outsider.headers).status_code == 404
        # 非成员建点 → 404（不可见）
        r = client.post(f"/api/v2/projects/{pid}/points", json={"lat": 30.0, "lng": 103.0},
                        headers=outsider.headers)
        assert r.status_code == 404, r.text

        # 建点人本人：未知字段 400、超长备注名 400、缺 note_name 400（不静默清空）、
        # 正常改名 200
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                         json={"note_name": "x", "status": "abandoned"}, headers=auth_headers)
        assert r.status_code == 400, r.text
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                         json={"note_name": "长" * 51}, headers=auth_headers)
        assert r.status_code == 400, r.text
        # 评审 #2：空体 PATCH 不得把备注名清成 ''（改前 = '坡脚'，改后仍 = '坡脚'）
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}", json={},
                         headers=auth_headers)
        assert r.status_code == 400, r.text
        assert _sql(users_db, "SELECT note_name FROM project_points WHERE id=?",
                    (pt_id,))[0]["note_name"] == "坡脚"
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                         json={"note_name": "长" * 50}, headers=auth_headers)
        assert r.status_code == 200, r.text
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                         json={"note_name": "马边-01 坡脚"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["point"]["note_name"] == "马边-01 坡脚", r.text
        assert r.json()["point"]["code"] == point["code"], r.text   # 编号不随改名变
        # 显式清空仍放行（区分「缺字段」与「清空」）
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}", json={"note_name": ""},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["point"]["note_name"] == "", r.text
        r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                         json={"note_name": "马边-01 坡脚"}, headers=auth_headers)
        assert r.status_code == 200, r.text

        # 该点位两条判别记录（直插索引行；W2 起经创建/修改链路产生）
        t1 = "ts_w1pt" + uuid.uuid4().hex[:8] + "a"
        t2 = "ts_w1pt" + uuid.uuid4().hex[:8] + "b"
        _insert_task(users_db, pid, pt_id, member.id, t1, "2026-01-01T00:00:00+0800",
                     urgency="E2", hazard="危岩")
        _insert_task(users_db, pid, pt_id, member.id, t2, "2026-01-02T00:00:00+0800",
                     urgency="E3", hazard="滑坡")
        before = client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                            headers=auth_headers).json()
        assert before["total"] == 2 and before["point"]["task_count"] == 2, before

        # 废弃：200 → status/abandoned_at/by 落库，记录条数不变、记录仍可查
        r = client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon",
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        p = r.json()["point"]
        assert p["status"] == "abandoned" and p["can_manage"] is True, p
        rows = _sql(users_db, "SELECT status, abandoned_at, abandoned_by FROM project_points"
                              " WHERE id=?", (pt_id,))
        assert rows[0]["status"] == "abandoned" and rows[0]["abandoned_at"], rows
        assert rows[0]["abandoned_by"] == _uid(users_db, pid), rows
        after = client.get(f"/api/v2/projects/{pid}/points/{pt_id}", headers=auth_headers).json()
        assert after["total"] == before["total"] == 2, after   # 记录保留可查
        assert after["point"]["status"] == "abandoned", after
        # 评审 #16：废弃点仍返回历史最后等级（记录可查不丢信息），但前端按
        # status=='abandoned' 优先上灰，不得据此再上等级色
        assert after["point"]["last_urgency"] == "E3", after["point"]
        assert client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                          headers=member.headers).status_code == 200
        # 重复废弃 → 409
        r = client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon", headers=auth_headers)
        assert r.status_code == 409, r.text
        # 列表：缺省全量含废弃点；?status= 过滤；非法词 400
        body = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert [p["code"] for p in body["points"]] == [point["code"]], body
        body = client.get(f"/api/v2/projects/{pid}/points?status=active",
                          headers=auth_headers).json()
        assert body["total"] == 0, body
        body = client.get(f"/api/v2/projects/{pid}/points?status=abandoned",
                          headers=auth_headers).json()
        assert [p["code"] for p in body["points"]] == [point["code"]], body
        assert client.get(f"/api/v2/projects/{pid}/points?status=active,abandoned",
                          headers=auth_headers).json()["total"] == 1
        assert client.get(f"/api/v2/projects/{pid}/points?status=BOGUS",
                          headers=auth_headers).status_code == 400
    finally:
        for u in (member, admin, outsider):
            _app_mod.authm.delete_user(u.id)


def _uid(users_db, pid) -> int:
    """项目 owner 的 users.id（projects.owner_id 双写冗余可直读）。"""
    return int(_sql(users_db, "SELECT owner_id FROM projects WHERE id=?", (pid,))[0]["owner_id"])


def test_point_archived_project_is_readonly(auth_headers):
    """archived 项目：建点/改名/废弃一律 403（write 拒），读仍 200；恢复 active 后可写。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt_id = _mk_point(client, auth_headers, pid)["id"]
    r = client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert client.post(f"/api/v2/projects/{pid}/points", json={"lat": 30.0, "lng": 103.0},
                       headers=auth_headers).status_code == 403
    assert client.patch(f"/api/v2/projects/{pid}/points/{pt_id}", json={"note_name": "x"},
                        headers=auth_headers).status_code == 403
    assert client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon",
                       headers=auth_headers).status_code == 403
    assert client.get(f"/api/v2/projects/{pid}/points",
                      headers=auth_headers).status_code == 200
    assert client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                      headers=auth_headers).status_code == 200
    assert client.patch(f"/api/v2/projects/{pid}", json={"status": "active"},
                        headers=auth_headers).status_code == 200
    r = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}", json={"note_name": "坡脚"},
                     headers=auth_headers)
    assert r.status_code == 200, r.text


# ====== 读路径：last_urgency/task_count 走 SQLite 索引，不扫盘（决策 #12/D18） ======

def test_point_last_urgency_from_index_only_and_no_disk_scan(auth_headers, users_db,
                                                            monkeypatch):
    """直插 project_tasks 索引行后：last_urgency=该点 **urgency 非空** 且 created_at
    最大行的等级（评审 #4/#12：在途/失败记录 urgency='' 不冲淡已有等级）、
    task_count=该点记录数、无记录点 last_urgency==''（禁止猜值）；归属错配行
    （point_id 命中但 project_id 不符）不计入 task_count/记录（评审 #5 冗余列守卫）；
    「有索引行无盘文件」计入、「有盘文件无索引行」不计入；_task_json_path 打桩即炸
    仍正常返回（读侧不读 17_运行数据/tasks 盘，决策 #12）。
    仅读路径单测——D18 着色的端到端验收在 W2（经修改链路产生 last_urgency）。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None, "app 装载后 project_auth 应在 sys.modules"
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    other = _mk_project(client, auth_headers)
    with_rec = _mk_point(client, auth_headers, pid, note="有记录")
    empty = _mk_point(client, auth_headers, pid, note="无记录")
    inflight = _mk_point(client, auth_headers, pid, note="仅在途")
    owner_uid = _uid(users_db, pid)
    disk_id = "ts_w1disk" + uuid.uuid4().hex[:8]
    try:
        _insert_task(users_db, pid, with_rec["id"], owner_uid,
                     "ts_w1idx" + uuid.uuid4().hex[:8], "2026-02-01T00:00:00+0800",
                     urgency="E2", hazard="危岩")
        _insert_task(users_db, pid, with_rec["id"], owner_uid,
                     "ts_w1idx" + uuid.uuid4().hex[:8], "2026-02-03T00:00:00+0800",
                     urgency="E3", hazard="滑坡")
        # 在途记录（urgency=''，建单即产生）比 E3 更新：不得冲淡最近有效等级
        _insert_task(users_db, pid, with_rec["id"], owner_uid,
                     "ts_w1idx" + uuid.uuid4().hex[:8], "2026-02-09T00:00:00+0800",
                     urgency="", hazard="", status="QUEUED")
        # 仅有一条在途记录的点：未判别 → ''（灰）
        _insert_task(users_db, pid, inflight["id"], owner_uid,
                     "ts_w1idx" + uuid.uuid4().hex[:8], "2026-02-05T00:00:00+0800",
                     urgency="", hazard="", status="QUEUED")
        # 归属错配行：point_id 命中 with_rec 但 project_id 属别的项目（冗余列漂移）
        _insert_task(users_db, other, with_rec["id"], owner_uid,
                     "ts_w1mis" + uuid.uuid4().hex[:8], "2026-02-07T00:00:00+0800",
                     urgency="E4", hazard="错配")
        # 盘上有一条「有 JSON 无索引行」的任务（带 point_id 指向 with_rec）
        TASK_DIR.mkdir(parents=True, exist_ok=True)
        (TASK_DIR / f"{disk_id}.json").write_text(
            '{"task_id": "%s", "status": "COMPLETED", "project_id": %d, "point_id": %d,'
            ' "owner_uid": %d, "image_hashes": [], "created_at": "2026-12-31T00:00:00+0800"}'
            % (disk_id, pid, with_rec["id"], owner_uid), encoding="utf-8")
        # 读侧不读盘：盘兜底入口打桩即炸
        def _boom(*_a, **_k):
            raise AssertionError("点位读侧不得触碰 17_运行数据/tasks 盘")

        monkeypatch.setattr(pa, "_task_json_path", _boom)

        body = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        by_code = {p["code"]: p for p in body["points"]}
        assert by_code[with_rec["code"]]["last_urgency"] == "E3", by_code[with_rec["code"]]
        assert by_code[with_rec["code"]]["task_count"] == 3, by_code[with_rec["code"]]
        assert by_code[empty["code"]]["last_urgency"] == "", by_code[empty["code"]]
        assert by_code[empty["code"]]["task_count"] == 0, by_code[empty["code"]]
        assert by_code[inflight["code"]]["last_urgency"] == "", by_code[inflight["code"]]
        assert by_code[inflight["code"]]["task_count"] == 1, by_code[inflight["code"]]
        detail = client.get(f"/api/v2/projects/{pid}/points/{with_rec['id']}",
                            headers=auth_headers).json()
        assert [r["task_id"] for r in detail["records"]] == [
            r["task_id"] for r in _sql(users_db,
                                       "SELECT task_id FROM project_tasks"
                                       " WHERE point_id=? AND project_id=?"
                                       " ORDER BY created_at DESC, task_id DESC",
                                       (with_rec["id"], pid))], detail
        assert detail["total"] == 3, detail
        assert disk_id not in [r["task_id"] for r in detail["records"]], detail
        assert not any(r["urgency"] == "E4" for r in detail["records"]), detail   # 错配行不入
    finally:
        p = TASK_DIR / f"{disk_id}.json"
        if p.exists():
            p.unlink()


# ====== 读侧走索引（W1 评审 #1/#13：EXPLAIN 层面确认不整表扫） ======

def test_point_read_queries_use_point_index(users_db):
    """点位列表/详情用的三条 SQL 走 idx_project_tasks_point，不出现 project_tasks
    整表扫（评审 #1/#13：无索引即 O(点数×全库任务数)，②地图屏每次进项目都调）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        plans = {}
        for tag, sql in (
            ("count", "SELECT p.id, (SELECT COUNT(*) FROM project_tasks t"
                      " WHERE t.point_id=p.id AND t.project_id=p.project_id)"
                      " FROM project_points p WHERE p.project_id=1"),
            ("last_urgency", "SELECT p.id, (SELECT t2.urgency FROM project_tasks t2"
                             " WHERE t2.point_id=p.id AND t2.project_id=p.project_id"
                             " AND t2.urgency!=''"
                             " ORDER BY t2.created_at DESC, t2.task_id DESC LIMIT 1)"
                             " FROM project_points p WHERE p.project_id=1"),
            ("records", "SELECT t.task_id FROM project_tasks t"
                        " WHERE t.point_id=1 AND t.project_id=1"
                        " ORDER BY t.created_at DESC, t.task_id DESC"),
        ):
            rows = conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
            plan = " | ".join(str(r[-1]) for r in rows)
            plans[tag] = plan
            assert "SCAN project_tasks" not in plan, (tag, plan)
            assert "USING INDEX" in plan and "idx_project_tasks_point" in plan, (tag, plan)
    finally:
        conn.close()


# ====== 卡片取数：GET /projects 含 point_count，无 N+1（定稿§四①） ======

def test_project_list_point_count_without_per_project_calls(auth_headers, monkeypatch):
    """GET /projects 出参每项含 point_count（与 member_count/task_count 同级）与
    short_name（③屏编号预览取数面，评审 #14）；新项目 point_count==0；取数不依赖
    每项目一次 /points 请求——list_points 打桩即炸仍返回正确 point_count（单次
    列表取数，无 N+1）。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None, "app 装载后 project_auth 应在 sys.modules"
    client = TestClient(_app_mod.app)
    pid_a = _mk_project(client, auth_headers, name="马边地质灾害调查")
    pid_b = _mk_project(client, auth_headers)
    _mk_point(client, auth_headers, pid_a)
    _mk_point(client, auth_headers, pid_a)

    def _boom(*_a, **_k):
        raise AssertionError("项目卡取数不得逐项目调 list_points（N+1）")

    monkeypatch.setattr(pa, "list_points", _boom)
    body = client.get("/api/v2/projects", headers=auth_headers).json()
    items = {p["id"]: p for p in body["projects"]}
    assert items[pid_a]["point_count"] == 2, items[pid_a]
    assert items[pid_b]["point_count"] == 0, items[pid_b]
    assert {"member_count", "task_count", "point_count"} <= set(items[pid_a]), items[pid_a]
    assert items[pid_a]["short_name"] == "马边", items[pid_a]   # 评审 #14
    assert items[pid_b]["short_name"], items[pid_b]             # 非空（随机名取前 2 字）


# ====== 记录条目（D15/D13，定稿§四④ L113）+ 跨项目 404 ======

def test_point_detail_record_fields_order_and_no_revision_trace(auth_headers, users_db,
                                                               v2_user):
    """记录条目字段集合恰为 {task_id, created_at, owner_name, urgency, hazard,
    tags, status}，created_at 倒序，tags 读 record_tags；响应体全文不含
    「修改次数/修改历史/revision」（D13/D15）；跨项目 point_id → 404。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    other = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    old_id = "ts_w1rec" + uuid.uuid4().hex[:8] + "o"
    new_id = "ts_w1rec" + uuid.uuid4().hex[:8] + "n"
    _insert_task(users_db, pid, pt["id"], v2_user.id, old_id, "2026-03-01T08:00:00+0800",
                 urgency="E1", hazard="危岩", status="COMPLETED")
    _insert_task(users_db, pid, pt["id"], v2_user.id, new_id, "2026-03-05T09:30:00+0800",
                 urgency="E4", hazard="崩塌", status="QUEUED")
    _insert_tag(users_db, old_id, pid, "坡脚")
    _insert_tag(users_db, new_id, pid, "危岩")
    _insert_tag(users_db, new_id, pid, "需复查")

    r = client.get(f"/api/v2/projects/{pid}/points/{pt['id']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"point", "total", "records"}, sorted(body)
    assert body["total"] == 2, body
    assert [x["task_id"] for x in body["records"]] == [new_id, old_id], body
    for item in body["records"]:
        assert set(item) == _RECORD_FIELDS, sorted(item)
    assert body["records"][0]["tags"] == ["危岩", "需复查"], body["records"][0]
    assert body["records"][1]["tags"] == ["坡脚"], body["records"][1]
    assert body["records"][0]["owner_name"] == "W1测试用户", body["records"][0]
    assert body["records"][0]["urgency"] == "E4" and body["records"][0]["hazard"] == "崩塌"
    assert body["records"][0]["status"] == "QUEUED", body["records"][0]
    assert body["records"][0]["created_at"] == "2026-03-05T09:30:00+0800"
    # 界面不显示修改痕迹（D13）：响应体全文无「修改次数/修改历史/revision」
    text = r.text
    for word in ("修改次数", "修改历史", "revision"):
        assert word not in text, word
    # 跨项目 point_id → 404（目标点不属于该 pid）；不存在的点 → 404
    assert client.get(f"/api/v2/projects/{other}/points/{pt['id']}",
                      headers=auth_headers).status_code == 404
    assert client.patch(f"/api/v2/projects/{other}/points/{pt['id']}",
                        json={"note_name": "x"}, headers=auth_headers).status_code == 404
    assert client.post(f"/api/v2/projects/{other}/points/{pt['id']}/abandon",
                       headers=auth_headers).status_code == 404
    assert client.get(f"/api/v2/projects/{pid}/points/99999999",
                      headers=auth_headers).status_code == 404


# ====== 建点参数校验（定稿§三③ L98） ======

def test_point_create_validation_400(auth_headers, users_db):
    """lat/lng 缺失/越界/非数值（字符串/布尔/null）→ 400；note_name 非字符串或
    >50 字 → 400；未知字段 → 400；payload 非对象 → 400；边界值合法（±90/±180）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    bad_bodies = (
        {"lng": 103.0},                       # 缺 lat
        {"lat": 30.0},                        # 缺 lng
        {},                                   # 全缺
        {"lat": 90.0001, "lng": 103.0},
        {"lat": -90.0001, "lng": 103.0},
        {"lat": 30.0, "lng": 180.0001},
        {"lat": 30.0, "lng": -180.0001},
        {"lat": "30.5", "lng": 103.0},        # 字符串
        {"lat": 30.0, "lng": "103"},
        {"lat": None, "lng": 103.0},
        {"lat": True, "lng": 103.0},
        {"lat": 30.0, "lng": 103.0, "note_name": 5},
        {"lat": 30.0, "lng": 103.0, "note_name": "长" * 51},
        {"lat": 30.0, "lng": 103.0, "status": "active"},   # 未知字段
    )
    for body in bad_bodies:
        r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=auth_headers)
        assert r.status_code == 400, (body, r.status_code, r.text)
    r = client.post(f"/api/v2/projects/{pid}/points", json=[30.0, 103.0],
                    headers=auth_headers)
    assert r.status_code == 422, r.text   # 非对象 payload：FastAPI body 校验层拦截
    # 边界值合法：±90/±180 与 note_name 恰 50 字
    edge = ((90.0, 180.0), (-90.0, -180.0), (0.0, 0.0))
    for lat, lng in edge:
        r = client.post(f"/api/v2/projects/{pid}/points",
                        json={"lat": lat, "lng": lng, "note_name": "长" * 50},
                        headers=auth_headers)
        assert r.status_code == 200, (lat, lng, r.text)
    body = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
    assert body["total"] == len(edge), body
    assert [(p["lat"], p["lng"]) for p in body["points"]] == list(edge), body

    # 错误序（评审 #3/#11）：身份先于 payload 形状与值——非成员 + 未知字段 /
    # 非法坐标一律 404（400 只在身份放行后出现；不泄漏项目存在性，也不暴露
    # payload 校验行为）；受托项目成员才见 400
    outsider = _mk_user("w1pvo_")
    member = _mk_user("w1pvm_")
    project2 = _mk_project(client, auth_headers)
    _add_member(users_db, project2, member.id)
    try:
        for body in ({"lat": 30.0, "lng": 103.0, "status": "active"},   # 未知字段
                     {"lat": 900.0, "lng": 103.0},                      # 越界
                     {"note_name": "x"}):                               # 缺坐标
            r = client.post(f"/api/v2/projects/{project2}/points", json=body,
                            headers=outsider.headers)
            assert r.status_code == 404, (body, r.status_code, r.text)
            r = client.post(f"/api/v2/projects/{project2}/points", json=body,
                            headers=member.headers)
            assert r.status_code == 400, (body, r.status_code, r.text)
        pt = _mk_point(client, auth_headers, project2)
        for body in ({"note_name": "x", "status": "abandoned"}, {}):
            r = client.patch(f"/api/v2/projects/{project2}/points/{pt['id']}", json=body,
                             headers=outsider.headers)
            assert r.status_code == 404, (body, r.status_code, r.text)
            r = client.patch(f"/api/v2/projects/{project2}/points/{pt['id']}", json=body,
                             headers=member.headers)
            assert r.status_code == 400, (body, r.status_code, r.text)
    finally:
        for u in (outsider, member):
            _app_mod.authm.delete_user(u.id)
