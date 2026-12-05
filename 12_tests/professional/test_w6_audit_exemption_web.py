# -*- coding: utf-8 -*-
"""
12_tests/professional/test_w6_audit_exemption_web.py - W6 收口：pre_impl_backup_web 豁免段可判定化

仿 test_w6_audit_exemption.py（pre_impl_backup_ui 段同款四断言），为
22_backup/pre_impl_backup_web（网页版改造前冻结归档，W6 实测 findings 175 条 /
distinct files 9 全落此树）的逐文件豁免段补显式取舍测试，防：
- 偷偷改成目录前缀整体豁免（归档内其他文件失明）
- 悄悄扩面（豁免面超出台账登记）
- 台账漂移（baseline JSON 与豁免面不一致）

四断言：
1. 豁免表形态：该树下恰 9 条逐文件条目（.py/.json、无目录/前缀条目）；
   is_in_allow 对 9 个文件命中、对树内其他文件返回 False
2. 豁免段注释含显式取舍四要素（代价/恢复条件/台账/逐文件豁免声明）
3. 台账指向：注释含 w6_ux13_baseline_pre_impl_backup_web_findings.json
4. 台账自洽：baseline JSON 的 files 集合 == 豁免表 9 条（防数字/集合漂移）

端到端 PASS 由既有门禁 12_tests/usability/test_usability_kpis.py::
test_ux_13_14_external_path_audit 断言（本文件不重复跑 50s 级全仓扫描）。
零出网：只读源码与本地 JSON，无网络、无模型调用。
"""
from __future__ import annotations
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

AUDIT = ROOT / "16_scripts" / "audit_external_paths.py"
WEB_TREE = "22_backup/pre_impl_backup_web/"
BASELINE = ROOT / "12_tests" / "reports" / "w6_ux13_baseline_pre_impl_backup_web_findings.json"


def _audit_mod():
    spec = importlib.util.spec_from_file_location("auditmod_w6web", str(AUDIT))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["auditmod_w6web"] = mod
    spec.loader.exec_module(mod)
    return mod


# ====== 断言 1：豁免表形态（逐文件、恰 9 条、无目录条目、树内不误伤）======

def test_w6_web_archive_exemptions_are_per_file():
    mod = _audit_mod()
    entries = sorted(p for p in mod.ALLOWED_FILES if p.startswith(WEB_TREE))
    assert len(entries) == 9, entries
    for e in entries:
        assert Path(e).suffix in (".py", ".json"), e
        assert not e.endswith("/"), e
        assert mod.is_in_allow(e), e
    # 无目录前缀整体豁免（树内其他文件仍在扫描面）
    assert WEB_TREE not in mod.ALLOWED_FILES and WEB_TREE.rstrip("/") not in mod.ALLOWED_FILES
    assert not mod.is_in_allow(WEB_TREE + "12_tests/unit/test_other.py"), \
        "目录前缀整体豁免（应逐文件）"
    # 与既有两段归档（pre_impl_backup / pre_impl_backup_ui）的条目无重叠
    others = {p for p in mod.ALLOWED_FILES
              if p.startswith("22_backup/") and not p.startswith(WEB_TREE)}
    assert not (set(entries) & others), "web 段与既有归档段条目重叠"


# ====== 断言 2：豁免段注释含显式取舍四要素与台账指向 ======

def test_w6_web_exemption_notes_have_tradeoff_statements():
    src = (ROOT / "16_scripts" / "audit_external_paths.py").read_text(encoding="utf-8")
    start = src.index("pre_impl_backup_web/ 是「网页版改造前」")
    end = src.index('"22_backup/pre_impl_backup_web/12_tests/portability')
    seg = src[start:end]
    for kw in ("代价", "恢复条件", "台账", "逐文件豁免", "findings 175 条",
               "distinct files 9"):
        assert kw in seg, f"豁免段注释缺要素：{kw}"
    assert "w6_ux13_baseline_pre_impl_backup_web_findings.json" in seg, "台账指向"


# ====== 断言 3/4：台账自洽（baseline 与豁免面一致、防漂移）======

def test_w6_web_baseline_matches_exemption_list():
    mod = _audit_mod()
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    entries = {p for p in mod.ALLOWED_FILES if p.startswith(WEB_TREE)}
    # 台账 keys 与豁免表逐条一致（9 文件，防集合漂移）
    assert baseline.get("note", "").startswith("W6"), baseline.get("note")
    assert set(baseline["files"]) == entries, \
        f"baseline files 与 ALLOWED_FILES web 段不一致：{set(baseline['files']) ^ entries}"
    assert baseline["count"] == len(entries) == 9
    # 每条豁免确实带 findings（该归档树逐文件 findings 计数 > 0 才需要豁免）
    per_file = baseline.get("files_with_findings")
    if isinstance(per_file, dict):   # 兼容富台账形状
        assert set(per_file) == entries, "富台账逐文件计数与豁免面不一致"
