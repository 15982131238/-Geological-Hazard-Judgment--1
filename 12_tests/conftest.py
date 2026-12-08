"""
conftest.py - pytest 公共 fixture
- 提供 project_root 路径
- 提供 temp_dir fixture
- W1：users_db 隔离（12_tests 全部测试经隔离 users 库运行，禁止写现网 users 库）
- 提供 v2_user / auth_headers（/api/v2 测试统一 Authorization: Bearer 头）
"""
import atexit
import os
import shutil
import sqlite3
import sys
import tempfile
import types
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ====== W1：token secret 隔离（评审 #2） ======
# 测试令牌必须与现网 HMAC 密钥（11_runtime/token_secret）不同源：否则测试令牌
# 即使外泄也是现网同 uid 用户的合法凭据（uid 取隔离库自增 id，与现网 id 空间重叠）。
# 在模块级（早于任何 app.py exec / init_db 的收集期副作用）设置 env 覆盖入口
# （auth_module._secret 优先读 GEA_TOKEN_SECRET），签发与校验全程用测试密钥。
# frontend/conftest.py 的 uvicorn 子进程经继承该 env 同样落在测试密钥上。
os.environ.setdefault("GEA_TOKEN_SECRET", "gea-test-only-secret-" + uuid.uuid4().hex)

# ====== W2 评审 #9：审计库隔离 ======
# app_v2._audit 写审计库（app_v2._audit_db 优先读 GEA_AUDIT_DB）；测试全程指向
# 隔离 tmp 库，零写现网 10_audit/audit.sqlite。与 token secret 同理：模块级
# 设置，早于任何 app.py exec 的收集期副作用。
_ISO_AUDIT_DIR = Path(tempfile.mkdtemp(prefix="gea_auditdb_"))
ISOLATED_AUDIT_DB = _ISO_AUDIT_DIR / "audit.sqlite"
atexit.register(shutil.rmtree, str(_ISO_AUDIT_DIR), ignore_errors=True)
os.environ.setdefault("GEA_AUDIT_DB", str(ISOLATED_AUDIT_DB))


@pytest.fixture(scope="session")
def project_root():
    return ROOT


@pytest.fixture(scope="session")
def core_dir():
    return ROOT / "03_core"


@pytest.fixture(scope="session")
def skills_dir():
    return ROOT / "02_skills" / "geohazard_image_investigator_cn_v1"


@pytest.fixture(scope="session")
def audit_db_path():
    return ROOT / "10_audit" / "audit.sqlite"


@pytest.fixture(scope="session")
def bm25_index_path():
    return ROOT / "07_kb_index" / "bm25_index.json"


@pytest.fixture(scope="session")
def standards_dir():
    return ROOT / "05_standards"


# ====== W1：users 库隔离 ======
# 现网库路径不写死字面量：取 auth_module 的 USERS_DB 常量（auth_module.py:23）。

def _load_auth_module():
    """与 app.py:2292-2295 同款 importlib 方式加载 auth_module（模块导入期无副作用）。"""
    from importlib import util as _u
    spec = _u.spec_from_file_location("auth_module", str(ROOT / "13_backend" / "auth_module.py"))
    mod = _u.module_from_spec(spec)
    sys.modules["auth_module"] = mod
    spec.loader.exec_module(mod)
    return mod


_BOOT_AUTH = _load_auth_module()
_PROD_USERS_DB = Path(_BOOT_AUTH.USERS_DB)

_ISO_DIR = Path(tempfile.mkdtemp(prefix="gea_usersdb_"))
ISOLATED_USERS_DB = _ISO_DIR / "users.db"
atexit.register(shutil.rmtree, str(_ISO_DIR), ignore_errors=True)


def _normcase(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


_orig_sqlite_connect = sqlite3.connect


def _connect_isolated(database=None, *args, **kwargs):
    """兜底：任何指向现网 users 库的 sqlite3.connect 一律改指隔离库。

    为什么 monkeypatch 之外还要这层：app.py 每被 exec 一次就重建一份
    auth_module 实例并各自 init_db（app.py:2292-2296），而各测试模块
    都会 exec 一份 app.py，实例散落在各测试模块的 app.authm 上；
    且收集阶段（导入测试模块时）早于任何 fixture。此重定向保证
    12_tests 全程零写现网库——含导入期 init_db 与 W2/W3 之后 _migrate
    补列等 schema 变更（否则会先污染现网库再进测试）。
    """
    if database is None:
        database = kwargs.pop("database", None)
    if database is not None and _normcase(database) == _normcase(_PROD_USERS_DB):
        database = str(ISOLATED_USERS_DB)
    return _orig_sqlite_connect(database, *args, **kwargs)


sqlite3.connect = _connect_isolated


def _is_auth_module(obj) -> bool:
    # 只认模块对象：hasattr 探测会误触 _pytest 的 MarkGenerator.__getattr__
    if not isinstance(obj, types.ModuleType):
        return False
    d = vars(obj)
    return all(k in d for k in ("USERS_DB", "init_db", "make_token", "_conn"))


def _iter_auth_modules():
    """收集进程内全部 auth_module 实例（含各测试模块 app.authm 持有的那份）。"""
    found, seen = [], set()

    def _add(obj):
        if obj is not None and id(obj) not in seen and _is_auth_module(obj):
            seen.add(id(obj))
            found.append(obj)

    for mod in list(sys.modules.values()):
        if mod is None:
            continue
        _add(mod)
        try:
            children = list(vars(mod).values())
        except TypeError:
            continue
        for ch in children:
            _add(ch)
            try:
                for gch in list(vars(ch).values()):
                    _add(gch)
            except TypeError:
                continue
    return found


def _iter_auth_modules_cached():
    """每次重建（评审 #6）：曾按 len(sys.modules) 缓存，同名重载等模块数不变的
    场景会漏掉新实例的 monkeypatch；实例数个、扫描开销可忽略，直接重建。"""
    return _iter_auth_modules()


@pytest.fixture(autouse=True)
def users_db(monkeypatch):
    """W1 users 库隔离：monkeypatch auth_module.USERS_DB（auth_module.py:23）
    指向 tmp 路径并跑 init_db。

    12_tests 全部测试经隔离库运行，禁止写现网 users 库；测试结束自动恢复。
    yield 隔离库路径，供需要直读库内容（如密码哈希）的测试使用。
    """
    for m in _iter_auth_modules_cached():
        monkeypatch.setattr(m, "USERS_DB", ISOLATED_USERS_DB)
    _BOOT_AUTH.init_db()
    yield ISOLATED_USERS_DB


@pytest.fixture()
def v2_user(users_db):
    """隔离库内建一个已审批测试用户，用 auth_module.make_token 签发令牌。

    W2/W3 落 V2_AUTH=strict 后 _auth_v2 会回库校验 get_user + approved
    （方案 7.3），因此令牌必须对应真实已审批用户，测试不再返工。
    """
    am = sys.modules.get("auth_module") or _iter_auth_modules_cached()[0]
    username = "w1u_" + uuid.uuid4().hex[:10]
    password = "W1-tester-pass#2026"
    ok, msg = am.register(username, password, display_name="W1测试用户")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=username) if u["username"] == username)
    assert am.approve_user(uid, 0)
    token = am.make_token(uid, am.normalize_role("user"), username)
    yield SimpleNamespace(id=uid, username=username, token=token)
    # 自清理（评审 #5）：不给其他模块的 purge/并行执行留共享库残留
    try:
        am.delete_user(uid)
    except Exception:  # noqa: BLE001 - 清理失败不影响测试判定
        pass


@pytest.fixture()
def auth_headers(v2_user):
    """统一提供 Authorization: Bearer 头（/api/v2 测试经 helper/fixture 取头）。"""
    return {"Authorization": "Bearer " + v2_user.token}


# ====== W2 评审 #9：17_运行数据 产物逐测清理 ======
# 用例新建的任务 JSON/上传图/复核产物结束后自动清理（只删「本用例新增」，
# 目录里既有产物不动）；个别用例自带 _cleanup 的与此并存、互不冲突。
#
# 20261208 Stage 6 收口（e2e 混跑隔离缺陷）：本 fixture 只服务于「进程内直调
# app」的 unit/integration/safety 等用例。以下套件走的是**真实子进程 uvicorn +
# 长生命周期任务 JSON**，逐测清盘会在断言前后把其依赖的任务文件删掉：
#   - 12_tests/e2e/       单跑全绿、与 unit 混跑时 7 条 404
#                         （test_a9_concurrent_writes_no_tearing 等）
#   - 12_tests/frontend/  同上（Playwright + session 级 server_url fixture）
# 按层级收敛作用域，这两类套件自行管理其运行时产物。
_RUNTIME_DIRS = [ROOT / "17_运行数据" / d for d in ("tasks", "uploads", "review")]

# 自带真实服务与产物生命周期的套件前缀（相对 ROOT，posix 分隔）
_REAL_SERVER_SUITE_PREFIXES = (
    "/12_tests/e2e/",
    "/12_tests/frontend/",
)


def _snapshot_runtime() -> dict:
    return {d: ({p for p in d.rglob("*")} if d.exists() else set()) for d in _RUNTIME_DIRS}


@pytest.fixture(autouse=True)
def _clean_runtime_products(request):
    # 真实服务套件自带长生命周期任务与独立清理，不参与逐测清盘（见上注释）
    _node = str(request.path).replace("\\", "/")
    if any(prefix in _node for prefix in _REAL_SERVER_SUITE_PREFIXES):
        yield
        return
    before = _snapshot_runtime()
    yield
    for d, known in before.items():
        if not d.exists():
            continue
        for p in sorted(d.rglob("*"), reverse=True):   # 子先于父，便于空目录回收
            if p in known:
                continue
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
                elif p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
            except OSError:
                pass   # 清理失败不影响测试判定（与 v2_user 自清理同口径）
