# -*- coding: utf-8 -*-
"""
12_tests/professional/test_w3_deploy_scripts_contract.py - W3 部署脚本契约（验收 A1/A2/A3）

钉死 16_scripts/deploy_update_101.sh / verify_deploy_101.sh 的可静态/本地判定契约面
（零出网、不触真实服务器与现网库——脚本由编排方在目标机执行，本文件只验脚本本身）：
- A1 两脚本存在且 bash -n 语法通过
- A2 deploy 要素：set -euo pipefail；tar 时间戳备份+非空校验；systemctl stop/start；
  rsync -a --delete 仅对 14_miniapp/static；解包清单只取四个部署目标
  （13_backend/03_core/14_miniapp/static/requirements.txt，受保护路径
  不进暂存区，行为面经真 unzip 仿真复核；20261009 扩展 03_core 部署面——
  备份/换码/回滚/新鲜度断言四件套齐备）；前置+起服前受保护路径在位断言；
  users.db md5 指纹停服后前后一致；AMAP 幂等追加（grep 守卫+两个 key 值逐字；
  本地三连跑仿真 append→skip→skip 且既有行原样）；openpyxl>=3.1；自检四项
  （is-active/openapi 两路由/首页 200/users 计数 mode=ro）任一失败 exit 1
- A3 verify 要素：set -euo pipefail；首页 HTTPS 200；v2_map.js?v=N 提取且
  MIN_V2MAP=21 只升不降（并与仓内 index.html 实际版本联动，防部署包自己降版）；
  /api/v2/config/map 未认证 401（区分 200=鉴权被绕过/404=路由缺失）；
  ssh BatchMode 只读 users 计数（sqlite mode=ro 零写入）
"""
from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "16_scripts"
STATIC = ROOT / "14_miniapp" / "static"

DEPLOY = "deploy_update_101.sh"
VERIFY = "verify_deploy_101.sh"

AMAP_JS_KEY = "192e82acb7d1b93a46e99db2151213a1"
AMAP_SECURITY_CODE = "19392be6679ddd3e991557db595bc571"

# 12_tests 静态门禁（unit/test_w1_static_gates.py A2）禁止 12_tests 树内出现
# 「11_runtime 前缀 + users.db 文件名」的完整字面量（防破坏性直连现网库，
# 含 .pyc 字节扫描，注释同样计）——
# 本文件只引用 deploy 脚本文本与假 zip 条目名，按门禁同款运行期拼接构造等价串
UDB = "/".join(("11_runtime", "users.db"))


def _read(name: str) -> str:
    return (SCRIPTS / name).read_text(encoding="utf-8")


# ====== A1：两脚本存在 + bash -n 语法通过 ======

def test_a1_scripts_exist_and_bash_n_ok():
    for name in (DEPLOY, VERIFY):
        p = SCRIPTS / name
        assert p.is_file(), f"缺少脚本：{p}"
        assert p.stat().st_size > 0, f"脚本是空文件：{p}"
    if not shutil.which("bash"):
        pytest.skip("bash 不可用：语法检查由编排方环境执行")
    for name in (DEPLOY, VERIFY):
        r = subprocess.run(["bash", "-n", str(SCRIPTS / name)],
                           capture_output=True, text=True)
        assert r.returncode == 0, f"bash -n {name} 失败：{r.stderr[-500:]}"


# ====== A2：deploy 脚本必备要素（工单 A2 六项逐项钉死） ======

def test_a2_deploy_required_elements():
    s = _read(DEPLOY)
    # 全局：出错即停
    assert "set -euo pipefail" in s
    # ① 备份：时间戳 tar + 非空校验（先备份再覆盖）
    assert 'BACKUP="/home/ubuntu/backup_pre_deploy_${TS}.tar.gz"' in s
    assert 'tar -czf "$BACKUP"' in s
    assert "[[ -s \"$BACKUP\" ]]" in s, "备份后应校验非空"
    # ② 停启服务（systemctl）
    assert 'systemctl stop "$SERVICE"' in s
    assert 'systemctl start "$SERVICE"' in s
    # ③ rsync --delete 仅对 static（删除式同步只允许这一个目录）
    assert 'rsync -a --delete "$STAGE/14_miniapp/static/" "$APP/14_miniapp/static/"' in s
    # ④ 排除清单：解包只取四个部署目标（受保护路径根本不进暂存区）
    assert ("unzip -q -o \"$ZIP\" '13_backend/*' '03_core/*' '14_miniapp/static/*'"
            " 'requirements.txt'") in s
    # 20261009 扩展：03_core 纳入部署面——备份/换码/回滚/新鲜度断言四件套齐备
    assert 'OLD_CORE="/home/ubuntu/old_03_core_${TS}"' in s
    assert 'cp -a "$STAGE/03_core" "$APP/03_core"' in s
    assert "[[ $MOVED_CORE -eq 1 ]]" in s
    assert '纵向延伸' in s, "部署脚本应校验 03_core 引擎新鲜度标记（纵向延伸二级坡长提取）"
    assert '重复率过高' in s, "部署脚本应校验 prompt 互斥约束新鲜度标记"
    assert 'resRerun' in s, "部署脚本应校验 v2 结果页再次识别按钮新鲜度标记"
    assert 'ratio() >= 0.60' in s, "部署脚本应校验观察去重护栏新鲜度标记"
    # 受保护面断言：前置（防误目录）与起服前（红线）两组都在位
    for guard in (UDB, "17_config/.env", "17_运行数据",
                  "07_kb_index", "05_standards", "09_model", "02_skills"):
        assert guard in s, f"deploy 脚本应提及受保护路径 {guard}"
    assert s.count(UDB) >= 2, "前置断言与指纹断言至少各引用一次"
    # users.db 内容指纹：停服后取、起服前比，不一致即中止
    assert "USERS_MD5_BEFORE" in s and "USERS_MD5_AFTER" in s
    assert "红线：" + UDB + " 在部署中被改动" in s
    # ⑤ AMAP 幂等追加：grep 守卫（已存在跳过绝不改既有行）+ 两个 key 值逐字
    assert 'if grep -q "^${key}=" "$APP/17_config/.env"; then' in s
    assert re.search(r"append_env_key\s+'AMAP_JS_KEY'\s+'" + AMAP_JS_KEY + "'", s)
    assert re.search(r"append_env_key\s+'AMAP_SECURITY_CODE'\s+'"
                     + AMAP_SECURITY_CODE + "'", s)
    # 依赖幂等安装（Excel 导出 openpyxl，缺失 503）
    assert "\"$APP/.venv/bin/pip\" install -q 'openpyxl>=3.1'" in s
    # ⑥ 自检四项（任一失败 exit 1）：is-active / openapi 方法级断言 / 首页 200 /
    #    users 计数（sqlite mode=ro 只读）。openapi 断言为 python3 need() 形式
    #    （W3 评审加固：不只验路径串存在，还验 DELETE 方法在位——防「半新包」
    #    路径经 GET 即满足的假绿）
    assert 'systemctl is-active --quiet "$SERVICE"' in s
    assert 'need("/api/v2/projects/{pid}", "delete")' in s,         "openapi 断言应含删项目 DELETE 方法级校验"
    assert 'need("/api/v2/projects/{pid}/points/{point_id}", "delete")' in s,         "openapi 断言应含删点位 DELETE 方法级校验"
    assert 'need("/api/v2/projects/{pid}/points")' in s
    assert 'need("/api/v2/config/map")' in s
    assert "[[ \"$CODE\" == '200' ]]" in s
    assert "mode=ro" in s and "SELECT COUNT(*) FROM users" in s
    # 端口与事实依据（17_config/config.yaml backend.port）
    assert "PORT=1003" in s


# ====== A2 行为面：解包清单真跑 unzip，受保护路径不进暂存区 ======

def test_a2_unzip_staging_excludes_protected(tmp_path):
    """按脚本第 48 行同参数解包混入受保护路径的假更新包：三个部署目标落地，
    11_runtime/17_config/17_运行数据 一律不进暂存区。"""
    if not shutil.which("unzip"):
        pytest.skip("unzip 不可用：排除断言由静态断言覆盖（test_a2）")
    zip_path = tmp_path / "ghz_upd.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("13_backend/app.py", "# new backend\n")
        z.writestr("03_core/cost_engine.py", "# new core\n")
        z.writestr("14_miniapp/static/v2_ui.js", "// new ui\n")
        z.writestr("requirements.txt", "fastapi\n")
        z.writestr(UDB, "SHOULD-NOT-LAND")
        z.writestr("17_config/.env", "SHOULD-NOT-LAND")
        z.writestr("17_运行数据/keep.txt", "SHOULD-NOT-LAND")
    stage = tmp_path / "stage"
    stage.mkdir()
    r = subprocess.run(
        ["unzip", "-q", "-o", str(zip_path),
         "13_backend/*", "03_core/*", "14_miniapp/static/*", "requirements.txt",
         "-d", str(stage)],
        capture_output=True, text=True,
        cwd=str(tmp_path))   # 空目录防 MSYS unzip 把通配符按宿主 cwd 预扩展
    assert r.returncode == 0, f"unzip 仿真失败：{r.stderr[-300:]}"
    assert (stage / "13_backend" / "app.py").is_file()
    assert (stage / "03_core" / "cost_engine.py").is_file()
    assert (stage / "14_miniapp" / "static" / "v2_ui.js").is_file()
    assert (stage / "requirements.txt").is_file()
    for bad in ("11_runtime", "17_config", "17_运行数据"):
        assert not (stage / bad).exists(), f"受保护路径不应进暂存区：{bad}"


# ====== A2 行为面：AMAP 幂等追加三连跑仿真（append→skip→skip） ======

def test_a2_amap_append_idempotent_three_runs(tmp_path):
    """提取脚本真实的 append_env_key 函数文本（非复刻），在临时 .env 上三连跑：
    首轮 append、次轮 grep 守卫 skip；AMAP 值各只落一次，既有行原样保留。"""
    src = _read(DEPLOY)
    m = re.search(r"^append_env_key\(\) \{.*?^\}", src, re.S | re.M)
    assert m, "deploy 脚本应定义 append_env_key 函数"
    fn = m.group(0)
    (tmp_path / "17_config").mkdir()
    env = tmp_path / "17_config" / ".env"
    env.write_text("MINIMAX_API_KEY=sk-keep-me\n", encoding="utf-8")
    sim = (
        "set -euo pipefail\n"
        f"APP='{tmp_path.as_posix()}'\n"
        "log() { echo \"[sim] $*\"; }\n"
        f"{fn}\n"
        f"append_env_key 'AMAP_JS_KEY' '{AMAP_JS_KEY}'\n"
        f"append_env_key 'AMAP_SECURITY_CODE' '{AMAP_SECURITY_CODE}'\n"
        f"append_env_key 'AMAP_JS_KEY' '{AMAP_JS_KEY}'\n"
        f"append_env_key 'AMAP_SECURITY_CODE' '{AMAP_SECURITY_CODE}'\n"
        "echo '----ENV----'\n"
        "cat \"$APP/17_config/.env\"\n")
    if not shutil.which("bash"):
        pytest.skip("bash 不可用：幂等性由静态断言覆盖（test_a2）")
    r = subprocess.run(["bash", "-c", sim], capture_output=True, text=True)
    assert r.returncode == 0, f"仿真执行失败：{r.stderr[-500:]}"
    out = r.stdout
    # 两轮追加各只落一次（幂等：第二次走 skip 分支）
    assert out.count(f"AMAP_JS_KEY={AMAP_JS_KEY}") == 1, out
    assert out.count(f"AMAP_SECURITY_CODE={AMAP_SECURITY_CODE}") == 1, out
    # 既有非 AMAP 行原样保留（绝不改既有密钥）
    assert "MINIMAX_API_KEY=sk-keep-me" in out
    # 次轮确实走了 grep 守卫的 skip 分支
    assert out.count("跳过") == 2, out


# ====== A3：verify 脚本必备要素（工单 A3 三项逐项钉死） ======

def test_a3_verify_required_elements():
    s = _read(VERIFY)
    assert "set -euo pipefail" in s
    # ① 首页 HTTPS 200（失败文案带 HTTP 码）
    assert "BASE='https://geologicaldisaster.jtsjai.host'" in s
    assert "[[ \"$CODE\" == '200' ]]" in s
    # ② v2_map 新版本提取 + 只升不降门槛（>=21，W2 查询中心版）
    assert "grep -oE 'v2_map\\.js\\?v=[0-9]+'" in s
    assert "MIN_V2MAP=21" in s
    # 10#$V 十进制强解（W3 评审加固：防前导零如 ?v=08 被按八进制解析报 base 错）
    assert "(( 10#$V < MIN_V2MAP ))" in s
    # ③ /api/v2/config/map 未认证 401（区分 200=鉴权被绕过 / 404=路由缺失）
    assert '"$BASE/api/v2/config/map"' in s
    assert "[[ \"$CODE2\" == '401' ]]" in s
    assert "200=鉴权被绕过" in s and "404=路由缺失" in s
    # ④ ssh BatchMode 只读 users 计数（免密未配快速失败不挂起；mode=ro 零写入）
    assert "ssh -o BatchMode=yes" in s and "ConnectTimeout=10" in s
    assert "mode=ro" in s and "SELECT COUNT(*) FROM users" in s


def test_verify_min_v2map_not_newer_than_repo_index():
    """联动钉死：verify ② 的门槛（>=21）不得高于仓内部署包实际携带的 v2_map
    版本——否则脚本一交付就注定失败（部署包自己降版的防呆）。"""
    idx = (STATIC / "index.html").read_text(encoding="utf-8")
    m = re.search(r"v2_map\.js\?v=(\d+)", idx)
    assert m, "index.html 应含 v2_map.js?v=N 版本化引用"
    repo_v = int(m.group(1))
    vm = re.search(r"^MIN_V2MAP=(\d+)", _read(VERIFY), re.M)
    assert vm, "verify 脚本应定义 MIN_V2MAP 常量"
    assert repo_v >= int(vm.group(1)), \
        f"仓内 index v2_map v{repo_v} 低于 verify 门槛 v{vm.group(1)}"
