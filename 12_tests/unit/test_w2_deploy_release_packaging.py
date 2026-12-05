# -*- coding: utf-8 -*-
"""
12_tests/unit/test_w2_deploy_release_packaging.py - W2 部署准备断言：指引结构 + 打包脚本行为（工单 A1-A5）

【与 12_tests/portability/test_release_package.py 的分工（同工单两文件并存，重复面登记）】
portability 管：is_excluded 纯函数直测、真实仓库 --out tmp 实打包 + namelist 复核、
同根二次运行可重复。本文件补四个未覆盖面：
- A1 部署指引持久化钉死（此前仅实现侧人工 grep）：20_docs/云端部署指引.md 存在、
  七节标题、A1 关键词（HTTPS/上传清单/密钥/.env/验证清单/回滚/nginx/Caddy）、
  红线表述、chmod 600/0.0.0.0/systemd/防火墙、nginx+Caddy 反代、验证清单五项、
  回滚备份口径、维护「先解决再打包」
- 清单常量一致性：REQUIRED_IN_ZIP ⊇ 工单 A3 四项、全部可被 INCLUDE 收集且不被
  自身排除规则拦截（防未来把排除项加进必备清单的自相矛盾）、A2 排除清单常量在位
- 三道自检行为（verify() 直调，zip 造在 tmp）：排除项入包→红线违规、缺关键文件→
  缺失报错、密钥模式入包→密钥命中；良性包静默放行；三类错误互相独立
- 假仓端到端（ROOT 随 __file__，脚本复制进 tmp 假仓，--out tmp 不污染 dist）：
  包含文件内种假密钥→exit 1（zip 仍留作取证）；密钥只种在排除位
  （17_config/.env、11_runtime/、__pycache__）→exit 0 且包内恰为必备清单
- KEY_PATTERN 与 16_scripts/audit_release_keys.py 逐字同步（脚本头注释承诺的同款口径）

零出网；一切写动作落在 pytest tmp_path（含假仓与产 zip），绝不写真实仓库与 dist。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "16_scripts" / "build_release_package.py"
GUIDE = ROOT / "20_docs" / "云端部署指引.md"
AUDIT = ROOT / "16_scripts" / "audit_release_keys.py"

sys.path.insert(0, str(SCRIPT.parent))
import build_release_package as brp   # noqa: E402


# ====== A1 部署指引：存在 + 关键词 + 七节结构钉死 ======

def test_a1_deploy_guide_structure_and_keywords():
    assert GUIDE.is_file() and GUIDE.stat().st_size > 0, "20_docs/云端部署指引.md 应存在且非空"
    doc = GUIDE.read_text(encoding="utf-8")
    # 工单 A1 关键词（实现侧另补 Caddy，一并钉死）
    for kw in ("HTTPS", "上传清单", "密钥", ".env", "验证清单", "回滚", "nginx", "Caddy"):
        assert kw in doc, f"部署指引缺 A1 关键词：{kw}"
    # 七节步骤化结构（§一~§七）
    for heading in ("## 一、目标与前提", "## 二、上传清单", "## 三、服务器部署步骤",
                    "## 四、HTTPS", "## 五、部署后验证清单", "## 六、回滚", "## 七、维护口径"):
        assert heading in doc, f"部署指引缺小节标题：{heading}"
    # 红线表述 + HTTPS=手机定位硬前提的原理表述（非一句口号）
    assert "密钥不进代码库、不随上传包分发" in doc
    assert "安全上下文" in doc and "硬前提" in doc
    assert "GeologicalDisaster.jtsjai.host" in doc, "域名与 cors_origins 收紧口径一致"
    # 服务器六步关键动作：密钥服务器侧手工建 + chmod 600、host 0.0.0.0、
    # systemd 常驻、防火墙放行
    assert "chmod 600 17_config/.env" in doc, "密钥文件仅部署账号可读"
    assert "0.0.0.0" in doc and "systemd" in doc and "geohazard.service" in doc
    assert "python 13_backend/run_server.py" in doc
    assert "ufw allow" in doc, "防火墙放行步骤"
    # 反代二选一：nginx（已有证书）与 Caddy（自动签发）各 5 行最小示例
    assert "listen 443 ssl" in doc and "proxy_pass http://127.0.0.1:1003" in doc
    assert "reverse_proxy 127.0.0.1:1003" in doc
    # 部署后验证清单五项（含 W1 的定位诊断五要素与手动输入坐标路径）
    for item in ("HTTPS 登录页", "定位授权弹窗", "定位诊断五要素",
                 "手动输入坐标", "识别一单", "导出"):
        assert item in doc, f"验证清单缺项：{item}"
    # 回滚：升级前备份旧目录 + 11_runtime 单独备份（运行数据不在包内）
    assert "cp -a /opt/geohazard" in doc and "systemctl stop geohazard" in doc
    # 维护口径：自检失败先解决再打包，严禁跳过自检
    assert "先解决再打包" in doc and "严禁跳过自检" in doc


# ====== A2/A3 清单常量一致性（脚本改动与工单清单漂移的回归锁）======

def test_a3_required_manifest_consistent_with_include_and_ticket():
    required = set(brp.REQUIRED_IN_ZIP)
    # 工单 A3 四项必须在内（另含 run_server/config/logging/索引/指引等运行必需）
    assert {"13_backend/app.py", "14_miniapp/static/index.html",
            "requirements.txt", "20_docs/系统使用手册.md"} <= required
    assert {"13_backend/run_server.py", "03_core/pipeline.py",
            "07_kb_index/bm25_index.json", "17_config/config.yaml",
            "17_config/logging.yaml", "20_docs/云端部署指引.md"} <= required
    for n in brp.REQUIRED_IN_ZIP:
        collectible = n in brp.INCLUDE_FILES or any(
            n.startswith(d.rstrip("/") + "/") for d in brp.INCLUDE_DIRS)
        assert collectible, f"REQUIRED_IN_ZIP 的 {n} 不在任何包含清单中（自检必失败）"
        assert not brp.is_excluded(n), \
            f"REQUIRED_IN_ZIP 自相矛盾：{n} 会被自身排除规则拦截"


def test_a2_exclude_constants_cover_ticket_list():
    # 工单 A2 点名的目录排除（== 钉死现设计，新增排除项须有意识改测试）
    assert set(brp.EXCLUDE_TOP_DIRS) == {"11_runtime", "17_运行数据", "22_backup",
                                         "12_tests", "16_scripts"}
    assert ".env" in brp.EXCLUDE_SEGMENT_PREFIXES, ".env* 前缀一律拦截（含 .env.example）"
    assert "__pycache__" in brp.EXCLUDE_SEGMENTS
    assert ".pyc" in brp.EXCLUDE_SUFFIXES and ".pyo" in brp.EXCLUDE_SUFFIXES


def test_key_pattern_verbatim_with_audit_script():
    """打包自检密钥扫描与 audit_release_keys.py 同款 KEY_PATTERN（逐字同步）。"""
    audit = AUDIT.read_text(encoding="utf-8")
    m = re.search(r'KEY_PATTERN = re\.compile\((r".*?"),\s*re\.IGNORECASE\)', audit)
    assert m, "audit_release_keys.py 应含 KEY_PATTERN 正则字面量"
    assert m.group(1) == 'r"' + brp.KEY_PATTERN.pattern + '"', \
        "build_release_package.KEY_PATTERN 与 audit_release_keys.py 逐字不一致"
    assert brp.KEY_PATTERN.flags & re.IGNORECASE
    # 行为抽查：两类模式命中、良性赋值不误报
    assert brp.KEY_PATTERN.search("Authorization: sk-abc1234567890XYZ")
    assert brp.KEY_PATTERN.search('api_key = "abcdefghijklmnop"')
    assert not brp.KEY_PATTERN.search("MINIMAX_API_KEY=")


# ====== 三道自检行为：verify() 直调（zip 造在 tmp，不触真实仓库）======

def _stub_bytes(name: str) -> bytes:
    if name.endswith(".json"):
        return b"{}"
    if name.endswith((".yaml", ".yml")):
        return b"backend:\n  host: 127.0.0.1\n  port: 1003\n"
    return b"# stub\n"


def _stub_zip(tmp_path: Path, *, extra: dict | None = None,
              omit: tuple = ()) -> Path:
    """按 REQUIRED_IN_ZIP 造一个良性 zip（内容均为 stub，不触 KEY_PATTERN）。"""
    zp = tmp_path / "pkg.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in brp.REQUIRED_IN_ZIP:
            if n not in omit:
                zf.writestr(n, _stub_bytes(n))
        for n, content in (extra or {}).items():
            zf.writestr(n, content)
    return zp


def test_verify_rejects_excluded_path_in_zip(tmp_path, capsys):
    zp = _stub_zip(tmp_path, extra={"17_config/.env": b"MINIMAX_API_KEY=whatever"})
    with pytest.raises(SystemExit) as ei:
        brp.verify(zp)
    assert ei.value.code == 1
    out = capsys.readouterr().out
    assert "红线违规" in out and "17_config/.env" in out
    assert "密钥模式命中" not in out, "排除项检查与内容扫描应互相独立"


def test_verify_rejects_missing_required_file(tmp_path, capsys):
    zp = _stub_zip(tmp_path, omit=("07_kb_index/bm25_index.json",))
    with pytest.raises(SystemExit) as ei:
        brp.verify(zp)
    assert ei.value.code == 1
    out = capsys.readouterr().out
    assert "关键文件缺失" in out and "07_kb_index/bm25_index.json" in out


def test_verify_rejects_secret_content(tmp_path, capsys):
    zp = _stub_zip(tmp_path, extra={"13_backend/notes.md": "key material "
                                    "sk-DUMMYNOTAREALKEY123 here"})
    with pytest.raises(SystemExit) as ei:
        brp.verify(zp)
    assert ei.value.code == 1
    out = capsys.readouterr().out
    assert "密钥模式命中" in out and "13_backend/notes.md" in out
    assert "红线违规" not in out, "内容扫描与排除项检查应互相独立"


def test_verify_passes_clean_stub_package(tmp_path):
    zp = _stub_zip(tmp_path)
    assert brp.verify(zp) is None, "全部必备文件 + 无排除项 + 无密钥模式应静默放行"


# ====== 假仓端到端：ROOT 随 __file__，脚本复制进 tmp 假仓实跑 ======

def _make_fake_repo(root: Path, app_py_extra: str = "") -> Path:
    """在 tmp 内造最小假仓（恰为 REQUIRED_IN_ZIP 十文件）+ 脚本副本。
    脚本 ROOT=Path(__file__).parent.parent，故只读假仓、不触真实仓库。"""
    (root / "16_scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, root / "16_scripts" / "build_release_package.py")
    for n in brp.REQUIRED_IN_ZIP:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(_stub_bytes(n) if n != "13_backend/app.py"
                      else b"# backend stub\n" + app_py_extra.encode("utf-8"))
    return root


def _run_script(repo: Path, out_dir: Path) -> subprocess.CompletedProcess:
    out_dir.mkdir(parents=True, exist_ok=True)   # cwd 必须先存在（脚本自身稍后才建 release_*）
    return subprocess.run(
        [sys.executable, str(repo / "16_scripts" / "build_release_package.py"),
         "--out", str(out_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=str(out_dir))


def test_fake_repo_planted_secret_fails_closed(tmp_path):
    """红线行为面：包含文件内种假密钥 → 自检命中 exit 1；zip 仍留作人工取证。"""
    repo = _make_fake_repo(tmp_path / "repo",
                           app_py_extra='API_KEY = "sk-DUMMYNOTAREALKEY123"\n')
    out_dir = tmp_path / "out"
    r = _run_script(repo, out_dir)
    assert r.returncode == 1, f"种密钥后应 exit 1：\n{r.stdout[-800:]}\n{r.stderr[-400:]}"
    assert "[FAIL]" in r.stdout and "密钥模式命中" in r.stdout
    assert "13_backend/app.py" in r.stdout, "报错应定位到违规文件"
    zips = list(out_dir.glob("release_*/geohazard_release_*.zip"))
    assert not zips, "违规 zip 不得以 .zip 形态留在 release_*（防人工误传，评审 W2#4）"
    quarantined = list(out_dir.glob("quarantine/*.quarantine"))
    assert len(quarantined) == 1, "违规包应移入 quarantine/ 改后缀保留取证"


def test_fake_repo_secret_only_in_excluded_paths_passes(tmp_path):
    """密钥只存在于排除位（17_config/.env、11_runtime/、__pycache__）→ 不入包、
    不入扫描，exit 0 且包内恰为必备清单；同输出根二次运行仍 exit 0（A4 单测面）。"""
    repo = _make_fake_repo(tmp_path / "repo")
    (repo / "17_config" / ".env").write_text("MINIMAX_API_KEY=sk-DUMMYNOTAREALKEY123\n",
                                             encoding="utf-8")
    leak = repo / "11_runtime" / "leak.py"
    leak.parent.mkdir(parents=True, exist_ok=True)
    leak.write_text('TOKEN = "sk-DUMMYNOTAREALKEY123"\n', encoding="utf-8")
    pyc = repo / "13_backend" / "__pycache__" / "app.cpython-312.pyc"
    pyc.parent.mkdir(parents=True, exist_ok=True)
    pyc.write_bytes(b"\x00\x01\x02fake-pyc")
    out_dir = tmp_path / "out"
    r1 = _run_script(repo, out_dir)
    assert r1.returncode == 0, f"排除位种密钥不应失败：\n{r1.stdout[-800:]}"
    assert "[OK]" in r1.stdout
    zips = list(out_dir.glob("release_*/geohazard_release_*.zip"))
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0]) as zf:
        names = set(zf.namelist())
    assert names == set(brp.REQUIRED_IN_ZIP), \
        f"假仓包内应恰为必备清单（排除位一律不入）：多 {names - set(brp.REQUIRED_IN_ZIP)} 缺 {set(brp.REQUIRED_IN_ZIP) - names}"
    assert not [n for n in names if n.startswith((".env", "11_runtime"))
                or "__pycache__" in Path(n).parts], "排除位文件不得出现在包内"
    r2 = _run_script(repo, out_dir)
    assert r2.returncode == 0, f"二次运行不报错（A4）：\n{r2.stdout[-400:]}"
