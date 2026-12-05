# -*- coding: utf-8 -*-
"""
13_backend/auth_module.py - 用户注册/登录/审批/分用户历史（零新依赖）

风格对齐：参考项目 31_minimax_web_api/企业级AI/交通-agent 的登录实现
（角色体系 admin/member、注册待审、登录发令牌），
密码哈希用标准库 PBKDF2-HMAC、令牌用 HMAC-SHA256 签名（等效 JWT 的无状态校验）。
"""
from __future__ import annotations
import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
# 测试/子进程隔离入口（配置清单 9.6 GEA_* 口径）：设置 GEA_USERS_DB 后 users 库
# 落点随 env 走；缺省行为不变（现网 11_runtime/users.db）。
USERS_DB = Path(os.environ.get("GEA_USERS_DB") or (ROOT / "11_runtime" / "users.db"))
TOKEN_TTL = timedelta(days=7)
_SECRET_FILE = ROOT / "11_runtime" / "token_secret"

_ROLE_MEMBER = "member"
_ROLE_USER = "user"
_ROLE_ADMIN = "admin"
_STATUS = ("pending", "approved", "disabled", "rejected")


def normalize_role(r: str) -> str:
    r = (r or "").strip().lower()
    if r == "member":
        return "user"
    return r if r in ("user", "admin") else "user"


def is_admin_role(r: str) -> bool:
    return (r or "").strip().lower() == "admin"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _secret() -> bytes:
    # 测试隔离入口：设置 GEA_TOKEN_SECRET 后签发/校验都用该密钥，
    # 测试令牌不与现网 HMAC 密钥同源（外泄也无法被现网 verify_token 接受），
    # 且不读写 11_runtime/token_secret。缺省行为不变（读文件，缺失则生成）。
    env = (os.environ.get("GEA_TOKEN_SECRET") or "").strip()
    if env:
        return env.encode("utf-8")
    if _SECRET_FILE.exists():
        return _SECRET_FILE.read_bytes()
    k = secrets.token_bytes(32)
    _SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    _SECRET_FILE.write_bytes(k)
    return k


def encrypt_pw(pw: str) -> str:
    """用服务端密钥 XOR 加密密码（可逆，供管理员查看）。"""
    key = _secret()
    raw = pw.encode("utf-8")
    enc = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    return _b64url(enc)


def decrypt_pw(enc_b64: str) -> str:
    """解密 encrypt_pw 加密的密码。"""
    key = _secret()
    raw = _b64url_decode(enc_b64)
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(raw)).decode("utf-8")


def _pragma_warn(msg: str) -> None:
    """G1 数据层加固：连接级 PRAGMA 失败/降级的唯一告警出口（stderr，对齐
    app.py _open_db 的 'db pragma warn' 先例）——严禁静默吞错（原 except pass）。"""
    print(f"auth_module pragma warn: {msg}", file=sys.stderr, flush=True)


def _conn() -> sqlite3.Connection:
    USERS_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(USERS_DB), timeout=30.0)
    c.row_factory = sqlite3.Row
    # 并发加固（G1）：WAL 读写不互斥 + 忙等待 30s（多线程并发注册/登录/保存历史防锁库）。
    # busy_timeout 先设：后续 journal_mode 切换遇锁时在内核重试而非立即报错；
    # journal_mode=WAL 回读校验——WAL 切换失败（网络盘/文件被占）时留 stderr 信号，
    # 不再静默退化为默认回滚日志模式。
    try:
        c.execute("PRAGMA busy_timeout=30000;")
        mode_row = c.execute("PRAGMA journal_mode=WAL;").fetchone()
        c.execute("PRAGMA synchronous=NORMAL;")
        c.execute("PRAGMA cache_size=-64000;")
        c.execute("PRAGMA temp_store=MEMORY;")
        if mode_row is not None and str(mode_row[0]).lower() != "wal":
            _pragma_warn(f"journal_mode={mode_row[0]} != wal (USERS_DB={USERS_DB})")
    except Exception as exc:  # noqa: BLE001 - 加固失败不阻断建连，但必须留告警信号
        _pragma_warn(f"pragma setup failed (connection still usable): {exc!r} (USERS_DB={USERS_DB})")
    return c


def _migrate(c: sqlite3.Connection) -> None:
    cols = {r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()}
    adds = {
        "real_name": "TEXT DEFAULT ''",
        "department": "TEXT DEFAULT ''",
        "approved_by": "INTEGER",
        "approved_at": "TEXT",
        "login_count": "INTEGER DEFAULT 0",
        "judge_count": "INTEGER DEFAULT 0",
        "display_name": "TEXT DEFAULT ''",
        "org": "TEXT DEFAULT ''",
        "phone": "TEXT DEFAULT ''",
        "usage_count": "INTEGER DEFAULT 0",
        "last_usage_at": "TEXT",
        "last_login_at": "TEXT",
        "email": "TEXT DEFAULT ''",
        "password_enc": "TEXT DEFAULT ''",
        # 工单 W6①：微信 openid 绑定（仅微信登录路径写入；密码注册用户保留空串）
        "openid": "TEXT DEFAULT ''",
        # 登录渠道溯源（工单 W6 决策 #29）：wechat / password / admin 等
        "login_channel": "TEXT DEFAULT ''",
    }
    for k, ddl in adds.items():
        if k not in cols:
            c.execute(f"ALTER TABLE users ADD COLUMN {k} {ddl}")
    # 工单 W6 评审 #2：openid 列加部分唯一索引（空串不参与——存量/未绑定用户保留多行）。
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_openid"
              " ON users(openid) WHERE openid != ''")
    # history 表迁移：老库补 photos_json 列（历史照片缩略图，只读快照用）
    hcols = {r[1] for r in c.execute("PRAGMA table_info(history)").fetchall()}
    if hcols and "photos_json" not in hcols:
        c.execute("ALTER TABLE history ADD COLUMN photos_json TEXT DEFAULT '[]'")
    c.execute("UPDATE users SET role='user' WHERE role='member'");
    c.execute("UPDATE users SET real_name=COALESCE(NULLIF(real_name,''),display_name,'') WHERE real_name IS NULL OR real_name=''");
    c.execute("UPDATE users SET display_name=COALESCE(NULLIF(display_name,''),real_name,'') WHERE display_name IS NULL OR display_name=''");
    c.execute("UPDATE users SET department=COALESCE(NULLIF(department,''),org,'') WHERE department IS NULL OR department=''");
    c.execute("UPDATE users SET org=COALESCE(NULLIF(org,''),department,'') WHERE org IS NULL OR org=''");


def init_db() -> None:
    """建表 + 初始化管理员（env ADMIN_USERNAME/ADMIN_PASSWORD，默认 admin/Geohazard@2026）。"""
    c = _conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        real_name TEXT DEFAULT '',
        display_name TEXT DEFAULT '',
        department TEXT DEFAULT '',
        org TEXT DEFAULT '',
        phone TEXT DEFAULT '',
        email TEXT DEFAULT '',
        role TEXT NOT NULL DEFAULT 'user',
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        last_login_at TEXT,
        approved_by INTEGER,
        approved_at TEXT,
        login_count INTEGER DEFAULT 0,
        judge_count INTEGER DEFAULT 0,
        usage_count INTEGER DEFAULT 0,
        last_usage_at TEXT
    );
    CREATE TABLE IF NOT EXISTS history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        description TEXT DEFAULT '',
        image_count INTEGER DEFAULT 0,
        hazards TEXT DEFAULT '',
        emergency_level TEXT DEFAULT '',
        result_json TEXT NOT NULL,
        photos_json TEXT DEFAULT '[]',
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_history_user ON history(user_id, created_at);
    CREATE TABLE IF NOT EXISTS login_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        login_at TEXT NOT NULL,
        ip TEXT DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_login_user ON login_logs(user_id, login_at);
    CREATE VIEW IF NOT EXISTS judge_history AS SELECT id, user_id, 'image' AS judge_type, '' AS input_path, description AS input_desc, result_json AS result, 0.0 AS confidence, '' AS location, created_at FROM history;
    """)
    _ensure_review_records(c)  # 单一 DDL 定义（评审 #8）：与运行期补建表同源，防 schema 漂移
    _ensure_project_tables(c)  # W3：projects/project_members/project_tasks（方案 4.2）
    _ensure_invite_tables(c)   # W4：invitations/rate_limits（方案 4.2）
    _ensure_image_ref_tables(c)  # W5：image_refs 图片引用索引（方案 4.2【补缺 #R6】）
    _ensure_point_tables(c)    # W1：project_points/record_tags/record_revisions（定稿§三②③④）
    _migrate(c)
    n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if n == 0:
        admin = os.environ.get("ADMIN_USERNAME", "admin").strip()
        pw = os.environ.get("ADMIN_PASSWORD", "Geohazard@2026")
        h, salt = hash_password(pw)
        enc = encrypt_pw(pw)
        c.execute(
            "INSERT INTO users(username,password_hash,salt,display_name,role,status,created_at,password_enc)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (admin, h, salt, "系统管理员", _ROLE_ADMIN, "approved", _now_iso(), enc))
    c.commit()
    c.close()


def hash_password(pw: str) -> Tuple[str, str]:
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120_000).hex()
    return h, salt


def verify_password(pw: str, h: str, salt: str) -> bool:
    return hmac.compare_digest(
        hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120_000).hex(), h)


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(user_id: int, role: str, username: str,
               extra: Optional[Dict[str, Any]] = None,
               ttl: timedelta = TOKEN_TTL) -> str:
    """签发 JWT（工单 W6① + 决策 #29）：payload 含 uid/role/name/exp + 可选 extra
    （小程序微信登录额外写入 src/openid 等溯源字段，便于审计与跨域禁用）。"""
    payload: Dict[str, Any] = {"uid": user_id, "role": role, "name": username,
                              "exp": int((datetime.now(timezone.utc) + ttl).timestamp())}
    if extra:
        for k, v in extra.items():
            if isinstance(v, (str, int, float, bool)) or v is None:
                payload[k] = v   # 仅放 JSON 基元值（避免 dict/list 序列化歧义）
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> Optional[Dict[str, Any]]:
    try:
        body, sig = token.rsplit(".", 1)
        calc = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, sig):
            return None
        payload = json.loads(_b64url_decode(body))
        if payload.get("exp", 0) < int(_time.time()):
            return None
        return payload
    except Exception:
        return None


def public_user(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    rn = (d.get("real_name") or d.get("display_name") or "").strip()
    dp = (d.get("department") or d.get("org") or "").strip()
    d["real_name"] = rn
    d["display_name"] = d.get("display_name") or rn
    d["department"] = dp
    d["org"] = d.get("org") or dp
    d["role"] = normalize_role(d.get("role"))
    return d


def register(username: str, password: str, display_name: str = "", phone: str = "",
             org: str = "", real_name: str = "", department: str = "",
             confirm: str | None = None, email: str = "") -> Tuple[bool, str]:
    username = (username or "").strip()
    if len(username) < 2 or len(password or "") < 6:
        return False, "用户名至少2位、密码至少6位"
    if confirm is not None and password != confirm:
        return False, "两次密码不一致"
    rn = (real_name or display_name or "").strip()
    dp = (department or org or "").strip()
    h, salt = hash_password(password)
    c = _conn()
    try:
        enc = encrypt_pw(password)
        c.execute(
            "INSERT INTO users(username,password_hash,salt,real_name,display_name,department,org,phone,email,role,status,created_at,password_enc)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (username, h, salt, rn, rn, dp, dp, phone.strip(), (email or "").strip(),
             "user", "pending", _now_iso(), enc))
        c.commit()
        return True, "注册成功，等待管理员审核"
    except sqlite3.IntegrityError:
        return False, "用户名已存在"
    finally:
        c.close()


def record_login(user_id: int, ip: str = "") -> None:
    c = _conn()
    try:
        now = _now_iso()
        c.execute("INSERT INTO login_logs(user_id,login_at,ip) VALUES(?,?,?)", (user_id, now, ip or ""))
        c.execute("UPDATE users SET last_login_at=?, login_count=COALESCE(login_count,0)+1 WHERE id=?", (now, user_id))
        c.commit()
    finally:
        c.close()


def login(username: str, password: str, ip: str = "") -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
        if not row or not verify_password(password or "", row["password_hash"], row["salt"]):
            return False, "用户名或密码错误", None
        if row["status"] == "pending":
            return False, "账号未审核，请等待管理员审核", None
        if row["status"] == "disabled":
            return False, "账号已禁用，请联系管理员", None
        if row["status"] == "rejected":
            return False, "注册申请未通过，请联系管理员", None
        if row["status"] != "approved":
            return False, "账号状态异常，请联系管理员", None
        u = public_user(row)
        # 工单 W6 评审 #4：决策 #29 登录溯源——密码登录路径显式打标 login_channel='password'
        c.execute("UPDATE users SET last_login_at=?, login_count=COALESCE(login_count,0)+1,"
                  " login_channel='password' WHERE id=?",
                  (_now_iso(), row["id"]))
        c.execute("INSERT INTO login_logs(user_id,login_at,ip) VALUES(?,?,?)", (row["id"], _now_iso(), ip or ""))
        c.commit()
        user = {"id": u["id"], "username": u["username"], "role": u["role"],
                "real_name": u["real_name"], "display_name": u["display_name"],
                "department": u["department"], "org": u["org"], "phone": u["phone"],
                "email": u.get("email") or "",
                "status": u["status"], "usage_count": u["usage_count"],
                "judge_count": u.get("judge_count", 0), "login_count": u.get("login_count", 0),
                "last_login_at": u.get("last_login_at"), "last_usage_at": u["last_usage_at"]}
        return True, "ok", {"token": make_token(u["id"], u["role"], u["username"]), "user": user}
    finally:
        c.close()


def get_user(user_id: int) -> Optional[Dict[str, Any]]:
    c = _conn()
    try:
        r = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return public_user(r) if r else None
    finally:
        c.close()


def get_user_by_openid(openid: str) -> Optional[Dict[str, Any]]:
    """工单 W6①：按微信 openid 查用户（绑定/未绑定/不存在 三态判别用）。"""
    if not openid:
        return None
    c = _conn()
    try:
        r = c.execute("SELECT * FROM users WHERE openid=? LIMIT 1",
                      (openid,)).fetchone()
        return public_user(r) if r else None
    finally:
        c.close()


def bind_openid(user_id: int, openid: str) -> bool:
    """工单 W6① 评审 #2：绑定 openid。rowcount==1 才视为成功；命中 openid
    唯一索引（idx_users_openid）→ IntegrityError 转 ConflictError 由调用方
    409。当前 W6 仅前端打通三态，未开放前端绑定入口，保留接口供后续票用。"""
    if not openid:
        return False
    c = _conn()
    try:
        with c:
            cur = c.execute("UPDATE users SET openid=? WHERE id=?",
                            (openid, int(user_id)))
        return cur.rowcount == 1
    except sqlite3.IntegrityError:
        # 评审 #2：openid 已被其他用户占用 → 调用方应映射为 409（让管理员/用户重选）
        return False
    finally:
        c.close()


def touch_usage(user_id: int) -> None:
    c = _conn()
    try:
        c.execute("UPDATE users SET usage_count=COALESCE(usage_count,0)+1, judge_count=COALESCE(judge_count,0)+1, last_usage_at=? WHERE id=?",
                  (_now_iso(), user_id))
        c.commit()
    finally:
        c.close()


def add_history(user_id: int, description: str, image_count: int, hazards: str,
                emergency_level: str, result_json: str, photos_json: str = "[]") -> None:
    c = _conn()
    try:
        c.execute(
            "INSERT INTO history(user_id,description,image_count,hazards,emergency_level,result_json,photos_json,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (user_id, description, image_count, hazards, emergency_level, result_json, photos_json, _now_iso()))
        c.commit()
    finally:
        c.close()


def list_history(user_id: int, limit: int = 50) -> list:
    c = _conn()
    try:
        rows = c.execute(
            "SELECT id,description,image_count,hazards,emergency_level,created_at"
            " FROM history WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def get_history(user_id: int, hid: int) -> Optional[Dict[str, Any]]:
    c = _conn()
    try:
        r = c.execute("SELECT * FROM history WHERE id=? AND user_id=?", (hid, user_id)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def delete_history(user_id: int, hid: int) -> bool:
    c = _conn()
    try:
        cur = c.execute("DELETE FROM history WHERE id=? AND user_id=?", (hid, user_id))
        c.commit()
        return cur.rowcount > 0
    finally:
        c.close()


def clear_history(user_id: int) -> int:
    c = _conn()
    try:
        cur = c.execute("DELETE FROM history WHERE user_id=?", (user_id,))
        c.commit()
        return cur.rowcount
    finally:
        c.close()


def update_profile(user_id: int, real_name: str = "", department: str = "",
                   phone: str = "", email: str = "",
                   username: str | None = None) -> Tuple[bool, str]:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            return False, "用户不存在"
        rn = (real_name or "").strip()
        dp = (department or "").strip()
        ph = (phone or "").strip()
        em = (email or "").strip()
        if em and ("@" not in em or "." not in em):
            return False, "邮箱格式不正确"
        if username is not None:
            un = (username or "").strip()
            if len(un) < 2:
                return False, "用户名至少2位"
            if un != row["username"]:
                ex = c.execute("SELECT id FROM users WHERE username=?", (un,)).fetchone()
                if ex:
                    return False, "用户名已存在"
                c.execute("UPDATE users SET username=? WHERE id=?", (un, user_id))
        c.execute(
            "UPDATE users SET real_name=?, display_name=?, department=?, org=?, phone=?, email=? WHERE id=?",
            (rn, rn, dp, dp, ph, em, user_id))
        c.commit()
        return True, "保存成功"
    finally:
        c.close()


def change_password(user_id: int, old_pw: str, new_pw: str) -> Tuple[bool, str]:
    if len(new_pw or "") < 6:
        return False, "新密码至少6位"
    c = _conn()
    try:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not row or not verify_password(old_pw or "", row["password_hash"], row["salt"]):
            return False, "原密码错误"
        h, salt = hash_password(new_pw)
        c.execute("UPDATE users SET password_hash=?, salt=? WHERE id=?", (h, salt, user_id))
        c.commit()
        return True, "密码修改成功"
    finally:
        c.close()


def admin_update_user(uid: int, fields: Dict[str, Any]) -> Tuple[bool, str]:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not row:
            return False, "用户不存在"
        if "username" in fields and fields["username"] is not None:
            un = str(fields["username"] or "").strip()
            if len(un) < 2:
                return False, "用户名至少2位"
            if un != row["username"]:
                ex = c.execute("SELECT id FROM users WHERE username=?", (un,)).fetchone()
                if ex:
                    return False, "用户名已存在"
                c.execute("UPDATE users SET username=? WHERE id=?", (un, uid))
        sets, args = [], []
        if "real_name" in fields:
            rn = str(fields.get("real_name") or "").strip()
            sets += ["real_name=?", "display_name=?"]
            args += [rn, rn]
        if "department" in fields:
            dp = str(fields.get("department") or "").strip()
            sets += ["department=?", "org=?"]
            args += [dp, dp]
        if "phone" in fields:
            sets += ["phone=?"]
            args += [str(fields.get("phone") or "").strip()]
        if "email" in fields:
            em = str(fields.get("email") or "").strip()
            if em and ("@" not in em or "." not in em):
                return False, "邮箱格式不正确"
            sets += ["email=?"]
            args += [em]
        if "role" in fields:
            r = normalize_role(str(fields.get("role") or ""))
            if r not in ("user", "admin"):
                return False, "角色只能是 user/admin"
            if is_admin_role(row["role"]) and r != "admin":
                n = c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]
                if n <= 1:
                    return False, "不能降级最后一个管理员"
            sets += ["role=?"]
            args += [r]
        if not sets:
            return True, "无改动"
        args.append(uid)
        c.execute("UPDATE users SET " + ", ".join(sets) + " WHERE id=?", tuple(args))
        c.commit()
        return True, "保存成功"
    finally:
        c.close()


def batch_set_status(ids: list, status: str, by: int = 0) -> Tuple[int, str]:
    if status not in ("approved", "rejected", "disabled"):
        return 0, "不支持的批量操作"
    ids = [int(i) for i in (ids or []) if str(i).strip().isdigit()]
    if not ids:
        return 0, "未选中用户"
    c = _conn()
    try:
        now = _now_iso()
        n = 0
        for uid in ids:
            row = c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
            if not row:
                continue
            if is_admin_role(row["role"]):
                continue
            if status == "approved":
                c.execute("UPDATE users SET status='approved', approved_by=?, approved_at=? WHERE id=?", (by, now, uid))
            else:
                c.execute("UPDATE users SET status=? WHERE id=?", (status, uid))
            n += 1
        c.commit()
        return n, f"已处理 {n} 人"
    finally:
        c.close()


def list_users(status: str | None = None, search: str | None = None) -> list:
    """用户列表；search 非空时按 用户名/姓名/单位/部门/邮箱/手机 模糊过滤（管理员搜索）。"""
    c = _conn()
    try:
        q = ("SELECT id,username,real_name,display_name,department,org,phone,email,role,status,"
             "created_at,last_login_at,approved_by,approved_at,"
             "usage_count,judge_count,login_count,last_usage_at FROM users")
        args: list = []
        conds = []
        if status:
            conds.append("status=?")
            args.append(status)
        sq = (search or "").strip()
        if sq:
            like = f"%{sq}%"
            conds.append("(username LIKE ? OR real_name LIKE ? OR display_name LIKE ? "
                         "OR department LIKE ? OR org LIKE ? OR email LIKE ? OR phone LIKE ?)")
            args += [like] * 7
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id"
        rows = c.execute(q, tuple(args)).fetchall()
        return [public_user(r) for r in rows]
    finally:
        c.close()


def approve_user(uid: int, by: int) -> bool:
    c = _conn()
    try:
        cur = c.execute("UPDATE users SET status='approved', approved_by=?, approved_at=? WHERE id=?",
                        (by, _now_iso(), uid))
        c.commit()
        return cur.rowcount > 0
    finally:
        c.close()


def reset_password(uid: int, new_pw: str = "123456") -> bool:
    if len(new_pw or "") < 6:
        return False
    h, salt = hash_password(new_pw)
    enc = encrypt_pw(new_pw)
    c = _conn()
    try:
        cur = c.execute("UPDATE users SET password_hash=?, salt=?, password_enc=? WHERE id=?",
                        (h, salt, enc, uid))
        c.commit()
        return cur.rowcount > 0
    finally:
        c.close()


def delete_user(uid: int) -> bool:
    c = _conn()
    try:
        row = c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
        if not row:
            return False
        if is_admin_role(row["role"]):
            n = c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]
            if n <= 1:
                return False
        c.execute("DELETE FROM history WHERE user_id=?", (uid,))
        c.execute("DELETE FROM login_logs WHERE user_id=?", (uid,))
        cur = c.execute("DELETE FROM users WHERE id=?", (uid,))
        c.commit()
        return cur.rowcount > 0
    finally:
        c.close()


def set_user_status(user_id: int, status: str) -> bool:
    if status not in _STATUS:
        return False
    c = _conn()
    try:
        cur = c.execute("UPDATE users SET status=? WHERE id=?", (status, user_id))
        c.commit()
        return cur.rowcount > 0
    finally:
        c.close()


def stats() -> Dict[str, int]:
    c = _conn()
    try:
        total = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        pending = c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0]
        total_usage = c.execute("SELECT COALESCE(SUM(usage_count),0) FROM users").fetchone()[0]
        judges = c.execute("SELECT COUNT(*) FROM history").fetchone()[0]
        return {"total_users": total, "pending": pending, "total_usage": total_usage,
                "total_judges": judges}
    finally:
        c.close()

def get_user_password(user_id: int):
    """管理员查看用户密码（解密）。"""
    c = _conn()
    try:
        r = c.execute("SELECT password_enc FROM users WHERE id=?", (user_id,)).fetchone()
        if r and r["password_enc"]:
            return decrypt_pw(r["password_enc"])
        return None
    finally:
        c.close()


def set_password_enc(user_id: int, password: str) -> None:
    """更新加密密码（注册/改密/重置时同步调用）。"""
    enc = encrypt_pw(password)
    c = _conn()
    try:
        c.execute("UPDATE users SET password_enc=? WHERE id=?", (enc, user_id))
        c.commit()
    finally:
        c.close()


# ====== W2：复核留痕 review_records（方案 4.2【补缺 #R4】/决策 #46） ======
# 结论内容/复核人/复核时间/退回理由的唯一存储；每轮 submit 落一行（verdict 为空），
# review 出具结论时回填 verdict/reason/comment/reviewer_uid/reviewed_at。
# 「已复核定稿」判定（全文唯一定义）= 最新一轮 verdict='pass'；RETURNED 不入锁。

# 单一 DDL 定义（评审 #8）：init_db 与运行期补建表（_ensure_review_records）同源，
# 两处不再各存一份需人工同步的建表语句。UNIQUE(task_id, round)（评审 #2）：
# 并发双发 submit 时唯一约束拒绝重复 round，杜绝同轮重复行破坏决策 #46 留痕唯一性。
_REVIEW_RECORDS_DDL = """
CREATE TABLE IF NOT EXISTS review_records(
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id       TEXT NOT NULL,
    round         INTEGER NOT NULL DEFAULT 1,   -- 第几轮复核（退回再提交 +1）
    submitted_by  INTEGER NOT NULL,             -- 提交复核人 users.id
    submitted_at  TEXT NOT NULL,
    reviewer_uid  INTEGER,                      -- 出具 verdict 人（owner/admin）
    verdict       TEXT,                         -- pass/return（未决为空）
    reason        TEXT DEFAULT '',              -- 退回理由（verdict=return 必填）
    comment       TEXT DEFAULT '',              -- 复核意见（可选）
    reviewed_at   TEXT,
    created_at    TEXT NOT NULL DEFAULT '',     -- 行创建时刻（工单 W2④ 口径列）
    UNIQUE(task_id, round)
)"""


def _ensure_review_records(c: sqlite3.Connection) -> None:
    """幂等建表（与 init_db 同一 DDL 常量，方案 4.6 迁移细则两步幂等可重跑；
    进程内 _DDL_DONE 门闩统一口径，评审 W5#4——热路径每 _conn 都走 review 路径，
    无门闩会重复 executescript + CREATE INDEX）。"""
    key = _ddl_key("review")
    if key in _DDL_DONE:
        return
    c.execute(_REVIEW_RECORDS_DDL)
    # 遗留库（W2 开发期无 UNIQUE 约束建出的表）补唯一索引兜底（评审 #2）
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_review_records_task_round"
              " ON review_records(task_id, round)")
    _DDL_DONE.add(key)


def add_review_record(task_id: str, submitted_by: int, submitted_at: str | None = None) -> Dict[str, Any]:
    """提交复核（submit）落一行：round 自增（退回再提交 +1），verdict 未决为空。

    并发取号（评审 #2）：MAX(round)+1 与 INSERT 唯一化（UNIQUE(task_id,round)），
    撞唯一约束即回滚重取新号，杜绝小程序双击 submit 产生重复 round 行。
    """
    now = submitted_at or _now_iso()
    c = _conn()
    try:
        _ensure_review_records(c)
        for _ in range(8):
            rnd = (c.execute("SELECT COALESCE(MAX(round),0) FROM review_records WHERE task_id=?",
                             (task_id,)).fetchone()[0] or 0) + 1
            try:
                c.execute(
                    "INSERT INTO review_records(task_id,round,submitted_by,submitted_at,created_at)"
                    " VALUES(?,?,?,?,?)",
                    (task_id, rnd, int(submitted_by), now, now))
                c.commit()
                return {"task_id": task_id, "round": rnd, "submitted_by": int(submitted_by),
                        "submitted_at": now, "verdict": None}
            except sqlite3.IntegrityError:
                c.rollback()   # 同轮被并发占号，重取
                continue
        raise RuntimeError(f"review_records round allocation failed: {task_id}")
    finally:
        c.close()


def decide_review_record(task_id: str, verdict: str, reason: str = "", comment: str = "",
                         reviewer_uid: int = 0, reviewed_at: str | None = None) -> Dict[str, Any]:
    """出具 verdict（review）回填最新一轮结论；无留痕行时补建一轮（遗留待审态兜底）。

    verdict 取值 pass/return（映射唯一：pass→COMPLETED、return→RETURNED，决策 #42，
    由调用方写 task status）；return 的 reason 必填校验在调用方（400）。

    已决轮拒绝覆盖（评审 #21）：最新一轮已有 verdict 时抛 ValueError（调用方 409），
    UPDATE 亦只命中 verdict IS NULL 的行（rowcount 校验），防止陈旧二次 decide 覆盖
    已决 pass 留痕、毁掉决策 #46 的证据链。
    """
    assert verdict in ("pass", "return"), verdict
    now = reviewed_at or _now_iso()
    c = _conn()
    try:
        _ensure_review_records(c)
        row = c.execute(
            "SELECT round, verdict FROM review_records WHERE task_id=? ORDER BY round DESC LIMIT 1",
            (task_id,)).fetchone()
        if row is None:
            # 遗留待审态兜底：无 submit 留痕时补建本轮（submitted_at=now）
            rnd = 1
            c.execute(
                "INSERT INTO review_records(task_id,round,submitted_by,submitted_at,created_at)"
                " VALUES(?,?,?,?,?)",
                (task_id, rnd, int(reviewer_uid), now, now))
        else:
            rnd = int(row["round"])
            if row["verdict"] is not None:
                raise ValueError(f"review round already decided: task={task_id} round={rnd}")
        cur = c.execute(
            "UPDATE review_records SET verdict=?, reason=?, comment=?, reviewer_uid=?, reviewed_at=?"
            " WHERE task_id=? AND round=? AND verdict IS NULL",
            (verdict, reason or "", comment or "", int(reviewer_uid), now, task_id, rnd))
        if cur.rowcount != 1:
            c.rollback()
            raise ValueError(f"review round already decided: task={task_id} round={rnd}")
        c.commit()
        return {"task_id": task_id, "round": rnd, "verdict": verdict, "reason": reason or "",
                "comment": comment or "", "reviewer_uid": int(reviewer_uid), "reviewed_at": now}
    finally:
        c.close()


def remove_review_record(task_id: str, round: int) -> bool:
    """补偿回滚（评审 #10）：submit 落行后 task JSON 写失败时删除该未决行。
    只删 verdict IS NULL 的行，绝不触碰已决留痕。"""
    c = _conn()
    try:
        cur = c.execute(
            "DELETE FROM review_records WHERE task_id=? AND round=? AND verdict IS NULL",
            (task_id, int(round)))
        c.commit()
        return cur.rowcount == 1
    finally:
        c.close()


def restore_review_record(task_id: str, round: int, prev: Optional[Dict[str, Any]] | None) -> bool:
    """补偿回滚（评审 #10）：review 回填后 task JSON 写失败时恢复该轮留痕原状。
    prev=None（decide 时无留痕、本轮系补建）→ 删除该行；否则恢复未决字段。"""
    c = _conn()
    try:
        if prev is None:
            cur = c.execute("DELETE FROM review_records WHERE task_id=? AND round=?",
                            (task_id, int(round)))
        else:
            cur = c.execute(
                "UPDATE review_records SET verdict=NULL, reason='', comment='',"
                " reviewer_uid=NULL, reviewed_at=NULL WHERE task_id=? AND round=?",
                (task_id, int(round)))
        c.commit()
        return cur.rowcount == 1
    finally:
        c.close()


def latest_review_record(task_id: str) -> Optional[Dict[str, Any]]:
    """最新一轮复核留痕（无记录返回 None）。"""
    c = _conn()
    try:
        _ensure_review_records(c)
        row = c.execute(
            "SELECT * FROM review_records WHERE task_id=? ORDER BY round DESC LIMIT 1",
            (task_id,)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def list_review_records(task_id: str) -> list:
    """该任务全部复核留痕（round 升序）。"""
    c = _conn()
    try:
        _ensure_review_records(c)
        rows = c.execute(
            "SELECT * FROM review_records WHERE task_id=? ORDER BY round", (task_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def has_pass_review(task_id: str) -> bool:
    """「已复核定稿」判定（4.3 全文唯一定义）= 最新一轮 review_records.verdict='pass'。

    禁止用 status='COMPLETED' 或「verdict 非空」代指；verdict='return' 的 RETURNED
    记录不入锁（创建者可删/改/再 submit）。
    """
    rec = latest_review_record(task_id)
    return bool(rec) and rec.get("verdict") == "pass"


def sync_task_status(task_id: str, status: str) -> bool:
    """_write_task 钩子联动（W2⑥/方案 4.2）：project_tasks 表存在时同步 UPDATE
    status 冗余列；表不存在时跳过（W3 建表后自动生效）。"""
    c = _conn()
    try:
        has = c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='project_tasks'"
        ).fetchone()
        if not has:
            return False
        c.execute("UPDATE project_tasks SET status=? WHERE task_id=?", (status or "", task_id))
        c.commit()
        return True
    finally:
        c.close()


# ====== W3：项目协作表（方案 4.2） ======
# projects / project_members / project_tasks 建于 users.db（权限与协作事实源）。
# 要点：owner_id 与 project_members 的 owner 行双写一致，权限判定以 members 表
# 为准（project_auth.get_project_role 唯一入口）；project_members 历史行不删除
# （status: active/left/removed，重加入改回 active）；project_tasks 是归属/列表
# 索引而非事实存储（事实=task JSON，决策 #12），含【补缺 #R33】结构化摘要列，
# 摘要值回填在 W5 迁移票（本期建列留空，取不到显示「—」禁止猜值）。

_PROJECT_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS projects(
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    description   TEXT DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'active',   -- active/archived/deleted
    owner_id      INTEGER NOT NULL,                 -- users.id，创建者
    invite_policy TEXT NOT NULL DEFAULT 'owner_only', -- owner_only/all_members（预留）
    short_name    TEXT DEFAULT '',                  -- 点位编号前缀（W1/D5：建库时点名称前 2 字）
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    archived_at   TEXT,
    deleted_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_projects_owner ON projects(owner_id, created_at);
CREATE TABLE IF NOT EXISTS project_members(
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    role        TEXT NOT NULL DEFAULT 'member',  -- owner/member/reviewer(预留)
    status      TEXT NOT NULL DEFAULT 'active',  -- active/left/removed
    joined_at   TEXT NOT NULL,
    left_at     TEXT,
    invited_by  INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_member_unique ON project_members(project_id, user_id);
CREATE INDEX IF NOT EXISTS idx_member_user ON project_members(user_id, status);
CREATE TABLE IF NOT EXISTS project_tasks(
    task_id     TEXT PRIMARY KEY,      -- ts_xxx，对齐 app_v2 create 的 task_id
    project_id  INTEGER,               -- NULL = 个人空间
    owner_uid   INTEGER NOT NULL,      -- 创建者 users.id；存量迁移允许 0=未归属
    status      TEXT DEFAULT '',       -- 冗余任务 status，供列表过滤（_write_task 钩子同步）
    created_at  TEXT NOT NULL,
    point_id    INTEGER,               -- W1/定稿 D5：所属点位 project_points.id（NULL=未挂点位）
    -- 【补缺 #R33】结构化摘要列（W5 迁移票回填）
    urgency       TEXT DEFAULT '',     -- E 级徽章，如 E2
    hazard        TEXT DEFAULT '',     -- 主灾种，如 滑坡
    confidence    TEXT DEFAULT '',     -- 置信度
    risk_level    TEXT DEFAULT '',     -- 综合风险 low/medium/high/extreme
    summary_text  TEXT DEFAULT '',     -- 一句话结论（截断 24 字规则在读侧）
    cost_tier     TEXT DEFAULT '',     -- 档位词：应急档/常规档/加强档/暂估
    thumb_ref     TEXT DEFAULT '',     -- 缩略图引用 '<upload_dir>/<stored_as>'
    -- W1/定稿§四④：记录条目摘要（描述/成因/方案/造价，随修改保存同事务回填，W2）
    desc_digest   TEXT DEFAULT '',
    cause_digest  TEXT DEFAULT '',
    plan_digest   TEXT DEFAULT '',
    cost_digest   TEXT DEFAULT '',
    image_count   INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_project_tasks ON project_tasks(project_id, created_at);
"""


# 进程内 DDL 门闩（评审 W4#9）：executescript 自带隐式 COMMIT，运行期热路径
# （每次 _conn/rate 读写）逐连接执行既有开销、也有打断调用方事务的风险；改为
# 「每库路径一次性」建表（init_db 走同一门闩；测试换 USERS_DB 新路径照常建）。
_DDL_DONE: set = set()


def _ddl_key(kind: str):
    return (kind, str(Path(USERS_DB).resolve()))


def _ensure_project_tables(c: sqlite3.Connection) -> None:
    """幂等建表（W3/方案 4.6 迁移细则两步幂等可重跑；进程内每库路径只执行一次，
    评审 W4#9）。"""
    key = _ddl_key("project")
    if key in _DDL_DONE:
        return
    c.executescript(_PROJECT_TABLES_DDL)
    try:
        # 同 owner 同名（非软删）唯一（评审2#R6）：兜住 create/rename 查改竞态
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_project_owner_name"
            " ON projects(owner_id, name) WHERE status!='deleted'")
    except sqlite3.Error:
        # 存量脏数据（同 owner 同名非删行并存）导致索引建不上时降级跳过：
        # 前置查重 + create/update 捕 IntegrityError→409 的代码兜底仍在
        pass
    _DDL_DONE.add(key)


# ====== W4：邀请/频控表（方案 4.2） ======
# invitations / rate_limits 建于 users.db（邀请状态机与频控计数事实源，重启不丢）。
# 频控不用内存滑窗（【评审修订 #20】：多 worker/容器化即失效且重启清零）；
# 旧窗口行在更新计数时惰性清理（方案 4.2【复审修订】两种清理方式定死惰性这一种）。

_INVITE_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS invitations(
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id   INTEGER NOT NULL,
    inviter_id   INTEGER NOT NULL,
    invitee_id   INTEGER NOT NULL,               -- 被邀请人 users.id
    invite_code  TEXT NOT NULL,                  -- 随机 8 位短码，撤销/跨端识别凭据
    status       TEXT NOT NULL DEFAULT 'pending', -- pending/accepted/rejected/revoked/expired
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,                  -- 默认 created_at + GEA_INVITE_EXPIRE_DAYS 天（默认 7，env 可配【补缺 #R47】）
    responded_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_invitations_invitee ON invitations(invitee_id, status);
CREATE INDEX IF NOT EXISTS idx_invitations_project ON invitations(project_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_invitations_code ON invitations(invite_code);
CREATE TABLE IF NOT EXISTS rate_limits(
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL DEFAULT 0,
    action     TEXT NOT NULL,          -- search/invite/invited/analyze【补缺 #R16】
    project_id INTEGER NOT NULL DEFAULT 0,
    window_key TEXT NOT NULL,          -- search=分钟窗 'YYYY-MM-DDTHH:MM'；invite/invited/analyze=日窗 'YYYY-MM-DD'
    count      INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rate_unique ON rate_limits(user_id, action, project_id, window_key);
"""


def _ensure_invite_tables(c: sqlite3.Connection) -> None:
    """幂等建表（W4/方案 4.2；init_db 与运行期补建同源，防 schema 漂移；进程内
    每库路径只执行一次，评审 W4#9）。"""
    key = _ddl_key("invite")
    if key in _DDL_DONE:
        return
    c.executescript(_INVITE_TABLES_DDL)
    _DDL_DONE.add(key)


# ====== W4：防枚举用户搜索（方案 4.4【评审修订 #2】/决策 #23） ======

# 9.6 配置项（阈值 env 可配【补缺 #R42】；服务启动一次性读入，运行中不热更）
INVITE_EXPIRE_DAYS = int(os.environ.get("GEA_INVITE_EXPIRE_DAYS", "7") or 7)
RATE_SEARCH_PER_MIN = int(os.environ.get("GEA_RATE_SEARCH_PER_MIN", "10") or 10)
RATE_INVITE_PER_DAY = int(os.environ.get("GEA_RATE_INVITE_PER_DAY", "20") or 20)
RATE_INVITED_PER_DAY = int(os.environ.get("GEA_RATE_INVITED_PER_DAY", "20") or 20)


def _search_user_rows(c: sqlite3.Connection, q: str, department: str,
                      viewer_uid: int, limit: int):
    """搜索取数单一来源（W4 评审 #24 抽公共 WHERE）：返回 (rows, has_more)，
    rows 最多 limit 条；has_more=命中数超过本页（SELECT limit+1 判定，无需二次 COUNT）。
    名字面=display_name/real_name/username 三列 contains；手机号面（≥8 位纯数字）=
    users.phone 精确匹配且唯一命中才展开身份（决策 #23）——**两面都受 department
    过滤**（COALESCE(department,org) 精确匹配；W4 评审 #11/#25：原实现手机号面直接
    return 而绕过部门过滤，与「部门筛选=精确匹配」口径冲突）。

    G2 部门联动（owner 2026-11-15 裁决，防枚举契约最小让步）：q 为空但 dept 非空
    （=「按部门浏览」动线，dept 取自 /users/departments 的值）时，名字面**不追加
    LIKE 条件**，按 COALESCE(department,org)=dept 精确锚定整部门列出已审批用户；
    q 与 dept 同时为空由调用方 400 拦截，本函数不做全目录枚举。"""
    dept = (department or "").strip()
    if q.isdigit() and len(q) >= 8:
        sql = ("SELECT id, username, display_name, org,"
               " COALESCE(department, org) AS dept FROM users"
               " WHERE status='approved' AND phone=?")
        args: list = [q]
        if dept:
            sql += " AND COALESCE(department, org)=?"
            args.append(dept)
        rows = c.execute(sql + " LIMIT 3", tuple(args)).fetchall()
        if len(rows) != 1:      # 0/多命中不展开身份
            return [], False
        return [dict(rows[0])], False
    viewer_org = ""
    if viewer_uid:
        u = c.execute("SELECT org FROM users WHERE id=?", (int(viewer_uid),)).fetchone()
        viewer_org = (u["org"] or "") if u else ""
    sql = ("SELECT id, username, display_name, org,"
           " COALESCE(department, org) AS dept FROM users"
           " WHERE status='approved'")
    args: list = []
    if q:
        # 通配符转义（评审 W4#4）：q 里的 %/_ 按字面匹配，封死 q="%%" 全表扫
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = "%" + esc + "%"   # W4：模糊（contains）匹配，三列同款
        sql += (" AND (display_name LIKE ? ESCAPE '\\'"
                "   OR real_name LIKE ? ESCAPE '\\' OR username LIKE ? ESCAPE '\\')")
        args += [like, like, like]
    if dept:
        sql += " AND COALESCE(department, org)=?"
        args.append(dept)
    sql += " ORDER BY (CASE WHEN org=? THEN 0 ELSE 1 END), username LIMIT ?"
    args += [viewer_org, limit + 1]      # +1 探「是否还有下一页」
    raw = c.execute(sql, tuple(args)).fetchall()
    has_more = len(raw) > limit
    return [dict(r) for r in raw[:limit]], has_more


def search_users_brief(q: str, limit: int = 10, viewer_uid: int = 0,
                       department: str = ""):
    """邀请候选搜索（W4 收口/定稿 D17、§四⑩ L203-214；只读查询，q 长度 400 由调用方做）：
    返回 **(users, has_more)**——has_more=True 表示命中超过本页（⑩ 屏据此提示
    「仅显示前 N 条，请用部门筛选收窄」，对应定稿 L210「一定要找得到人」）。
    - 只返回 status='approved' 用户（待审/游客搜不到），单次 ≤limit，**封顶 20**
      （定稿 L212「输单字张出所有姓张的」——单字命中面大，上限由 10 提到 20）
    - **按姓名模糊搜索（contains）**：display_name / real_name / username 三列 LIKE '%q%'
      （定稿 L212 原文「按姓名模糊搜索」；原实现为前缀匹配，W4 改为包含匹配）；
      q 里的 %/_ 一律转义按字面匹配（评审 W4#4：封死 q='%%' 全表扫）
    - 手机号面（决策 #23）：纯数字 ≥8 位仅精确匹配 users.phone，且唯一命中才展开
      身份（0/多命中 → 空列表）；出参任何情况不含 phone；**该面同样受 department 过滤**
      （W4 评审 #11/#25：原实现该面提前 return 绕过部门过滤，与「部门筛选=精确匹配」
      口径冲突，⑩ 已选部门再输号会出现跨部门结果）
    - department 非空 → COALESCE(department, org) 精确匹配（定稿 L212 部门下拉；
      注册/改资料/迁移三处都把 department 与 org 同步写入，故 COALESCE 兜底存量行）
    - **G2 部门联动（owner 2026-11-15 裁决）**：q 为空但 department 非空 → 200 且
      返回该部门全部已审批用户（部门=锚点，按 COALESCE 精确匹配、上限仍 20、
      出参口径与三态不变）；q 与 department 同时为空由路由层 400 拦截（全目录
      枚举的闸门仍在，见 invite_routes.users_search 的校验序）。
    - 出参 user_id/username/display_name/org/department（=COALESCE(department,org)）+
      member_status 占位 ''（三态由 invite_routes 在带 project_id 上下文时经
      project_auth.member_statuses 填充；不传 project_id 恒 ''，避免无上下文泄露）
    - 同单位（org 相同）候选优先排序（【补缺 #R13】）"""
    q = (q or "").strip()
    if not q and not (department or "").strip():
        # 全目录枚举闸门（G2 裁决保留）：q 与 department 双空一律空列表，
        # 路由层已 400；此处防御性短路（防未来调用方绕过路由层）。
        return [], False
    n = 10 if limit is None else max(1, min(int(limit), 20))   # 封顶 20（W4 一.7）
    c = _conn()
    try:
        rows, has_more = _search_user_rows(c, q, department, viewer_uid, n)
    finally:
        c.close()
    return ([{"user_id": r["id"], "username": r["username"] or "",
              "display_name": r["display_name"] or r["username"] or "",
              "org": r["org"] or "", "department": r["dept"] or "",
              "member_status": ""} for r in rows], has_more)


def list_departments_brief() -> list:
    """部门下拉数据源（定稿 L212「部门筛选下拉（数据来自注册时填的单位/部门）」；
    定稿未定义数据源，W4 增量登记）：仅 approved 用户、去重非空、字典序；
    **只回部门名**——不含人数、不含任何用户身份（沿用防枚举口径，决策 #23）。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT DISTINCT COALESCE(department, org) AS dept FROM users"
            " WHERE status='approved' AND COALESCE(department, org) IS NOT NULL"
            "   AND COALESCE(department, org) != '' ORDER BY dept").fetchall()
        return [r["dept"] for r in rows]
    finally:
        c.close()


# ====== W4：频控计数（方案 4.4/9.6，落 rate_limits 持久化） ======

_RATE_WINDOWS = {"search": "%Y-%m-%dT%H:%M",   # 分钟窗（4.2 DDL 注释）
                 "invite": "%Y-%m-%d",         # 日窗
                 "invited": "%Y-%m-%d",
                 "analyze": "%Y-%m-%d"}
_RATE_KEEP_DAYS = 7   # 旧窗口行惰性清理保留深度（方案 4.2【复审修订】）


def rate_limit_peek(user_id: int, action: str, limit: int,
                    project_id: int = 0) -> bool:
    """只读判定（不计数）：窗口内 count>=limit 返回 False。供多档频控（invite+
    invited）先全部预查再统一计数——避免一档超限后另一档已白耗计数。"""
    fmt = _RATE_WINDOWS.get(action, "%Y-%m-%d")
    wk = datetime.now().strftime(fmt)
    c = _conn()
    try:
        _ensure_invite_tables(c)
        row = c.execute(
            "SELECT count FROM rate_limits WHERE user_id=? AND action=?"
            " AND project_id=? AND window_key=?",
            (int(user_id), action, int(project_id), wk)).fetchone()
        return not (row and int(row[0]) >= int(limit))
    finally:
        c.close()


def rate_limit_bump_conn(c: sqlite3.Connection, user_id: int, action: str,
                         limit: int, project_id: int = 0) -> bool:
    """原子占额（评审 W4#2）：单语句 INSERT ... ON CONFLICT DO UPDATE SET
    count=count+1 WHERE count<?，按 rowcount 判放行——无 check-then-increment
    竞态窗口（并发下放量不过限）；复用调用方事务，供「计数与投递同生共死」
    （create_invitation 同事务，bump 失败整体回滚不白耗）。"""
    fmt = _RATE_WINDOWS.get(action, "%Y-%m-%d")
    wk = datetime.now().strftime(fmt)
    cur = c.execute(
        "INSERT INTO rate_limits(user_id, action, project_id, window_key, count)"
        " VALUES(?,?,?,?, 1)"
        " ON CONFLICT(user_id, action, project_id, window_key)"
        " DO UPDATE SET count=count+1 WHERE count<?",
        (int(user_id), action, int(project_id), wk, int(limit)))
    return cur.rowcount == 1


def rate_limit_check(user_id: int, action: str, limit: int,
                     project_id: int = 0) -> bool:
    """频控计数（阈值 env 可配，9.6）：窗口内计数 <limit 时 +1 放行返回 True；
    已达 limit 返回 False（调用方回 429，不计数）。占额走 rate_limit_bump_conn
    单语句原子门闩（评审 W4#2）。窗口键随 action（search=分钟窗
    'YYYY-MM-DDTHH:MM'，invite/invited/analyze=日窗 'YYYY-MM-DD'）；
    更新计数时顺带删除 7 天前旧窗口行（防表无限膨胀）。计数落 users.db:
    rate_limits，重建连接后仍在（重启不丢）。"""
    now = datetime.now()
    old = (now - timedelta(days=_RATE_KEEP_DAYS)).strftime(
        _RATE_WINDOWS.get(action, "%Y-%m-%d"))
    c = _conn()
    try:
        _ensure_invite_tables(c)
        with c:
            c.execute("DELETE FROM rate_limits WHERE action=? AND window_key<?",
                      (action, old))
            return rate_limit_bump_conn(c, user_id, action, limit, project_id)
    finally:
        c.close()


# ====== W5：图片引用索引 image_refs（方案 4.2【补缺 #R6】） ======
# upload↔task↔project 引用索引：uploads 目录按内容哈希共享（up_+uuid5），
# 引用关系落库才能做取数归属校验与引用计数清理（工单 W5①）。
# 「上传即登记引用」落点=创建/补图任务时逐图 INSERT 一行（方案 4.2 同文；
# POST /uploads 时无 task_id，image_refs.task_id NOT NULL）。
# 归属判定：调用者可 read 任一引用该图的任务即放行（决策 #19/#55）；
# 引用计数 = image_refs 行数，计数归零才删物理文件。

# 单一 DDL 定义（与方案 4.2 逐字对齐，沿用评审 #8「init_db 与运行期补建同源」口径）
_IMAGE_REFS_DDL = """
CREATE TABLE IF NOT EXISTS image_refs(
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    image_hash  TEXT NOT NULL,          -- 内容哈希（与 task JSON 的 image_hashes 同源）
    upload_dir  TEXT NOT NULL,          -- UPLOAD_DIR 下共享目录名（up_ + uuid5，app_v2.py:129）
    stored_as   TEXT NOT NULL,          -- 实际文件名 {hash16}{ext}（ext ∈ .jpg/.jpeg/.png，app_v2.py:65）
    task_id     TEXT NOT NULL,
    project_id  INTEGER,                -- 冗余归属（任务归属变更不回改，归属判定以 project_tasks 为准）
    owner_uid   INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE(task_id, image_hash)         -- 工单 W5 评审 #19：同任务同哈希并发去重，杜绝引用计数虚高
);
CREATE INDEX IF NOT EXISTS idx_image_refs_hash ON image_refs(image_hash);
CREATE INDEX IF NOT EXISTS idx_image_refs_task ON image_refs(task_id);
"""


def _ensure_image_ref_tables(c: sqlite3.Connection) -> None:
    """幂等建表（W5/方案 4.2；init_db 与运行期补建同源，防 schema 漂移；进程内
    每库路径只执行一次，沿用评审 W4#9 的 _DDL_DONE 门闩）。"""
    key = _ddl_key("image_ref")
    if key in _DDL_DONE:
        return
    c.executescript(_IMAGE_REFS_DDL)
    _DDL_DONE.add(key)


def add_image_ref(image_hash: str, upload_dir: str, stored_as: str,
                  task_id: str, project_id: Optional[int] = None,
                  owner_uid: int = 0, created_at: str | None = None) -> Dict[str, Any]:
    """登记一行图片引用（创建/补图任务时逐图调用，工单 W5①）。
    工单 W5 评审 #19：UNIQUE(task_id, image_hash) 拒绝同任务同哈希重复行，
    改用 INSERT OR IGNORE 兜底；并发创建同一任务时引用计数稳定。"""
    now = created_at or _now_iso()
    c = _conn()
    try:
        _ensure_image_ref_tables(c)
        with c:
            cur = c.execute(
                "INSERT OR IGNORE INTO image_refs"
                " (image_hash, upload_dir, stored_as, task_id, project_id, owner_uid, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (image_hash, upload_dir, stored_as, task_id, project_id,
                 int(owner_uid or 0), now))
            rowid = cur.lastrowid
            if rowid == 0:   # 已存在同 (task_id, image_hash)，取旧行兜底
                row = c.execute(
                    "SELECT * FROM image_refs WHERE task_id=? AND image_hash=?",
                    (task_id, image_hash)).fetchone()
                return dict(row) if row else {
                    "image_hash": image_hash, "upload_dir": upload_dir,
                    "stored_as": stored_as, "task_id": task_id, "project_id": project_id,
                    "owner_uid": int(owner_uid or 0), "created_at": now}
        return {"id": rowid, "image_hash": image_hash, "upload_dir": upload_dir,
                "stored_as": stored_as, "task_id": task_id, "project_id": project_id,
                "owner_uid": int(owner_uid or 0), "created_at": now}
    finally:
        c.close()


def image_refs_for_file(upload_dir: str, stored_as: str) -> list:
    """查引用某物理文件的全部行（取数归属校验用，决策 #19/#55）。"""
    c = _conn()
    try:
        _ensure_image_ref_tables(c)
        rows = c.execute(
            "SELECT * FROM image_refs WHERE upload_dir=? AND stored_as=?",
            (upload_dir, stored_as)).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def image_refs_for_task(task_id: str) -> list:
    """查某任务的全部图片引用行。"""
    c = _conn()
    try:
        _ensure_image_ref_tables(c)
        rows = c.execute(
            "SELECT * FROM image_refs WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def image_ref_count(upload_dir: str, stored_as: str) -> int:
    """引用计数 = image_refs 行数（方案 5.1【补缺 #R6】：禁止扫 task JSON 统计）。"""
    c = _conn()
    try:
        _ensure_image_ref_tables(c)
        n = c.execute(
            "SELECT COUNT(*) FROM image_refs WHERE upload_dir=? AND stored_as=?",
            (upload_dir, stored_as)).fetchone()[0]
        return int(n or 0)
    finally:
        c.close()


def delete_image_refs_for_task(task_id: str) -> list:
    """删某任务全部引用行并返回被删行（任务硬删的引用清理；物理文件计数
    归零后的删除在 app_v2.release_task_image_refs，工单 W5①）。"""
    c = _conn()
    try:
        _ensure_image_ref_tables(c)
        with c:
            rows = c.execute(
                "SELECT * FROM image_refs WHERE task_id=?", (task_id,)).fetchall()
            removed = [dict(r) for r in rows]
            c.execute("DELETE FROM image_refs WHERE task_id=?", (task_id,))
        return removed
    finally:
        c.close()


# ====== W1：点位/标签/修改留痕表（定稿§三②③④、§四②③④、D5/D11/D13） ======
# project_points / record_tags / record_revisions 建于 users.db（点位编号与判别
# 记录挂靠的事实源）。record_tags（W2 写入、W3 筛选）与 record_revisions（W2
# 写入；界面不显示修改痕迹 D13，后台静默留档 D2）本期一次立齐 DDL，W2 不再动
# schema。编号 = {项目简称}-{序号:02d}（seq 从 1，两位补零、≥100 自然三位）；
# 序号不复用（废弃点保留其号）。坐标 gcj02 原值入库（定稿未定义坐标系，不做转换）。

_PROJECT_SHORT_NAME_MAX = 2   # 点位编号前缀取名字前 2 字（D5）


def _project_short_name(name: Any) -> str:
    """项目简称（点位编号前缀，D5）：去空白后取前 2 个字符，不足 2 取全部，
    空 → 'P'。**生成规则单点定义处**（create_project 写入与存量回填同源，
    定稿 D19「项目改名本期不做」：仅在创建时点取值，改名不同步）。"""
    s = str(name or "").strip()
    if not s:
        return "P"
    return s[:_PROJECT_SHORT_NAME_MAX]


_POINT_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS project_points(
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id   INTEGER NOT NULL,
    seq          INTEGER NOT NULL,               -- 项目内序号（从 1，不复用）
    code         TEXT NOT NULL,                  -- 自动编号 {项目简称}-{seq:02d}
    note_name    TEXT DEFAULT '',                -- 备注名（选填，≤50 字）
    lat          REAL NOT NULL,                  -- 纬度（wx gcj02 原值，6 位小数）
    lng          REAL NOT NULL,                  -- 经度（同上；不做坐标系转换）
    status       TEXT NOT NULL DEFAULT 'active', -- active/abandoned
    created_by   INTEGER NOT NULL,               -- 建点人 users.id（重命名/废弃仅此人）
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    abandoned_at TEXT,
    abandoned_by INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_points_seq ON project_points(project_id, seq);
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_points_code ON project_points(project_id, code);
CREATE INDEX IF NOT EXISTS idx_project_points_status ON project_points(project_id, status);
CREATE TABLE IF NOT EXISTS record_tags(
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT NOT NULL,
    project_id INTEGER,               -- 冗余归属（同 image_refs 口径）
    tag        TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_record_tags_unique ON record_tags(task_id, tag);
CREATE INDEX IF NOT EXISTS idx_record_tags_project ON record_tags(project_id, tag);
CREATE TABLE IF NOT EXISTS record_revisions(
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id      TEXT NOT NULL,
    editor_uid   INTEGER NOT NULL,    -- 修改人 users.id（仅判别人本人可改，D1）
    edited_at    TEXT NOT NULL,
    changes_json TEXT DEFAULT '{}'    -- 改了什么的静默留档（界面不显示，D13）
);
CREATE INDEX IF NOT EXISTS idx_record_revisions_task ON record_revisions(task_id);
-- 点位读侧的 project_tasks 取数索引（W1 评审 #1/#13）：点位列表每点跑
-- COUNT(*) 与「最近一次判别」两条按 point_id 过滤的子查询、详情再一条，无索引
-- 即每点全表扫（EXPLAIN QUERY PLAN 实测 SCAN t；200 点 × 2 万任务 ≈ 200ms，
-- 且②地图屏是进项目默认页、每次进入都调）。W1 明确「W2 不再动 schema」，
-- 故索引与点位表同批立：point_id + created_at 兼顾计数过滤与 ORDER BY 取最近行。
-- 注意执行序：本语句依赖 project_tasks.point_id，存量库由 _ensure_point_tables
-- 先 ALTER 补列再跑本 executescript（否则 no such column）。
CREATE INDEX IF NOT EXISTS idx_project_tasks_point ON project_tasks(point_id, created_at);
"""

# project_tasks 补列（W1）：点位挂靠 + 记录条目摘要（与 urgency/…/cost_tier 同属
# 摘要列家族；desc/cause/plan/cost 四摘要由 W2 修改链路同事务回填）
_POINT_TASK_COLUMNS = (
    ("point_id", "INTEGER"),
    ("desc_digest", "TEXT DEFAULT ''"),
    ("cause_digest", "TEXT DEFAULT ''"),
    ("plan_digest", "TEXT DEFAULT ''"),
    ("cost_digest", "TEXT DEFAULT ''"),
)


def _ensure_point_tables(c: sqlite3.Connection) -> None:
    """幂等建表 + 补列（W1；init_db 与运行期补建同源，防 schema 漂移；进程内
    每库路径只执行一次，沿用评审 W4#9 的 _DDL_DONE 门闩）。补列走 PRAGMA
    table_info + ALTER TABLE ADD COLUMN（既有写法 _migrate:118-120）：存量库
    projects 补 short_name、project_tasks 补 point_id 与四个摘要列；存量
    projects.short_name 以 _project_short_name(name) 回填（建库时点名称）。

    执行序（W1 评审 #1/#13 实测约束）：**补列必须先于 executescript**——
    _POINT_TABLES_DDL 里的 idx_project_tasks_point 引用 point_id，存量库该列
    尚不存在时会报 no such column，故先 ALTER 再建表/建索引。"""
    key = _ddl_key("point")
    if key in _DDL_DONE:
        return
    _ensure_project_tables(c)   # 点位域以 projects/project_tasks 表形为补列对象
    pcols = {r[1] for r in c.execute("PRAGMA table_info(projects)").fetchall()}
    tcols = {r[1] for r in c.execute("PRAGMA table_info(project_tasks)").fetchall()}
    with c:
        if pcols and "short_name" not in pcols:
            c.execute("ALTER TABLE projects ADD COLUMN short_name TEXT DEFAULT ''")
        if tcols:
            for col, ddl in _POINT_TASK_COLUMNS:
                if col not in tcols:
                    c.execute(f"ALTER TABLE project_tasks ADD COLUMN {col} {ddl}")
    c.executescript(_POINT_TABLES_DDL)   # 三表 + 点位读侧索引（补列之后）
    if pcols:
        with c:
            for r in c.execute(
                    "SELECT id, name FROM projects"
                    " WHERE short_name IS NULL OR short_name=''").fetchall():
                c.execute("UPDATE projects SET short_name=? WHERE id=?",
                          (_project_short_name(r["name"]), r["id"]))
    _DDL_DONE.add(key)

