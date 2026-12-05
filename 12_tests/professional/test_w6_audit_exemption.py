# -*- coding: utf-8 -*-
"""
12_tests/professional/test_w6_audit_exemption.py - W6 收口：路径审计豁免的显式取舍可判定化

验收 #9（目标澄清§七.8 + 16_scripts/audit_external_paths.py:113-147 的既有豁免形态）：
为达成全量回归全绿，W6 为 22_backup/pre_impl_backup_ui（UI 改造前冻结归档）**逐文件**
登记 8 条豁免（代价 + 恢复条件 + 台账齐备，且**不使用目录前缀整体豁免**）。本文件把
该取舍转成可独立判定的测试，防「偷偷改成整目录豁免」或台账漂移：

- 豁免表形态：该树下恰 8 条逐文件条目（均为具体文件、无目录/前缀条目）；
  is_in_allow 对 8 个文件命中、对树内其他文件返回 False（归档其余文件仍在扫描面）
- 豁免段注释含显式取舍四要素（代价 / 恢复条件 / 台账 / 逐文件豁免声明）
- 台账自洽（独立重算，不读结论只读过程）：把 is_in_allow 恒置 False 重扫该归档树
  → findings 93 / distinct 9（= archive_full_off_totals）；剔除被既有 endswith 规则
  豁免的审计脚本副本 → 81 / 8（= baseline_before_this_ticket），且逐文件计数与台账一致
- 豁免范围核对：树内实际被豁免的文件 = 8 条 W6 条目 ∪ 既有通用规则（README.md、
  16_scripts/audit_external_paths.py、copy_snapshot.* 等 pre-W6 条目）——W6 段自身
  不误伤树内其他文件
- 端到端 PASS 由既有门禁 12_tests/usability/test_usability_kpis.py::
  test_ux_13_14_external_path_audit 断言（本文件不重复跑 50s 级全仓扫描，只核对该
  门禁的判定口径仍在位）

零出网：只读源码 + 本地文件扫描（归档树 117 个文件），无网络、无模型调用。
"""
from __future__ import annotations
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

AUDIT = ROOT / "16_scripts" / "audit_external_paths.py"
UI_TREE = "22_backup/pre_impl_backup_ui/"
ARCHIVE = ROOT / "22_backup" / "pre_impl_backup_ui"
BASELINE = ROOT / "12_tests" / "reports" / "w6_ux13_baseline_pre_impl_backup_ui_findings.json"
# 与 audit_external_paths.py:201-207 的 main() 扫描过滤同口径
_SUFFIXES = (".py", ".json", ".yaml", ".yml", ".md", ".ps1", ".txt", ".sh", ".bat")
_SKIP_SEGS = ("__pycache__", ".git", "node_modules", "_rebuild_tools", ".zcode",
              ".pytest_cache", ".venv", "venv", ".claude")


def _audit_mod():
    spec = importlib.util.spec_from_file_location("auditmod_w6pro", str(AUDIT))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["auditmod_w6pro"] = mod
    spec.loader.exec_module(mod)
    return mod


def _archive_files() -> list:
    return [p for p in ARCHIVE.rglob("*")
            if p.is_file() and p.suffix in _SUFFIXES
            and not any(seg in p.parts for seg in _SKIP_SEGS)]


def _matching_entries(mod, rel: str) -> list:
    """复刻 is_in_allow 的匹配规则，返回命中的 ALLOWED_FILES 条目。"""
    out = []
    for p in mod.ALLOWED_FILES:
        if rel == p or rel.endswith("/" + p) or (p.endswith("/") and rel.startswith(p)):
            out.append(p)
    return out


# ====== 豁免表形态：逐文件 + 显式取舍 ======

def test_w6_ui_archive_exemptions_are_per_file_with_tradeoff_notes():
    """该树下恰 8 条**逐文件**豁免；无目录/P前缀条目；is_in_allow 行为与之一致；
    注释含代价/恢复条件/台账/不使用整个目录豁免的显式声明。"""
    mod = _audit_mod()
    entries = sorted(p for p in mod.ALLOWED_FILES if p.startswith(UI_TREE))
    assert len(entries) == 8, entries
    for e in entries:
        assert Path(e).suffix in (".py", ".json"), e
        assert not e.endswith("/"), e
        assert mod.is_in_allow(e), e
    assert UI_TREE not in mod.ALLOWED_FILES and UI_TREE.rstrip("/") not in mod.ALLOWED_FILES
    assert not mod.is_in_allow(UI_TREE + "12_tests/unit/test_other.py"), \
        "目录前缀整体豁免（应逐文件）"
    # 显式取舍四要素（豁免段注释）
    src = AUDIT.read_text(encoding="utf-8")
    seg = src[src.index("pre_impl_backup_ui/ 是「UI 改造前」"):
              src.index('"22_backup/pre_impl_backup_ui/12_tests/portability')]
    for kw in ("代价", "恢复条件", "台账", "逐文件豁免", "不使用目录前缀整体豁免"):
        assert kw in seg, (kw, seg[:200])
    assert "w6_ux13_baseline_pre_impl_backup_ui_findings.json" in seg, "台账指向"


# ====== 台账自洽：独立重算（豁免全关） ======

def test_w6_ui_archive_baseline_matches_independent_recount(monkeypatch):
    """独立重算归档树（is_in_allow 恒 False）：93 findings / 9 files = 全关口径；
    剔除既有 endswith 规则已豁免的审计脚本副本 → 81 / 8 = 本工单前基线；逐文件计数
    与台账 JSON 完全一致（防台账数字漂移）。"""
    mod = _audit_mod()
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    files = _archive_files()
    monkeypatch.setattr(mod, "is_in_allow", lambda rel: False)
    findings = []
    for p in files:
        findings.extend(mod.audit_file(p, ARCHIVE))
    # 全关口径与台账一致
    assert len(files) == baseline["archive_scanned_files"], len(files)
    assert len(findings) == baseline["archive_full_off_totals"]["findings"] == 93, len(findings)
    assert len({f["file"] for f in findings}) == \
        baseline["archive_full_off_totals"]["distinct_files"] == 9
    assert {UI_TREE + f["file"] for f in findings} == \
        {f["file"] for f in baseline["findings"]}, "台账 findings 与重算集合不一致"
    # 剔除「被既有 endswith 规则豁免」的审计脚本副本 → 本工单前基线
    keep = [f for f in findings
            if not f["file"].endswith("16_scripts/audit_external_paths.py")]
    b = baseline["baseline_before_this_ticket"]
    assert len(keep) == b["findings_total"] == 81, len(keep)
    assert len({f["file"] for f in keep}) == b["distinct_files"] == 8
    cnt = Counter(UI_TREE + f["file"] for f in keep)
    assert dict(cnt) == {k: v["count"] for k, v in b["files_with_findings"].items()}, cnt
    # 台账的 8 个文件恰为豁免表的 8 条
    assert set(b["files_with_findings"]) == {p for p in mod.ALLOWED_FILES
                                             if p.startswith(UI_TREE)}
    # 另一个既有台账（pre_impl_backup）同款在位（对照，防只保留 W6 台账）
    assert (ROOT / "12_tests" / "reports" / "w1_ux13_baseline_22backup_findings.json").is_file()


# ====== 豁免范围：树内不误伤 ======

def test_w6_ui_tree_exemption_scope_matches_named_files():
    """树内实际被豁免的文件：8 条 W6 条目全部命中；其余命中者必须由**既有通用规则**
    （条目本身不在该树下）解释——W6 段不额外遮蔽树内其他文件。"""
    mod = _audit_mod()
    w6_entries = {p for p in mod.ALLOWED_FILES if p.startswith(UI_TREE)}
    rels = [UI_TREE + p.relative_to(ARCHIVE).as_posix() for p in _archive_files()]
    exempted = [r for r in rels if mod.is_in_allow(r)]
    covered_by_w6 = {r for r in exempted
                     if any(m in w6_entries for m in _matching_entries(mod, r))}
    assert covered_by_w6 == w6_entries, sorted(covered_by_w6 ^ w6_entries)
    extras = sorted(set(exempted) - w6_entries)
    for rel in extras:
        ms = _matching_entries(mod, rel)
        assert ms, rel
        assert not any(m.startswith(UI_TREE) for m in ms), (rel, ms)
    # 归档树文件确在扫描面内（非整体豁免）：未豁免文件占多数
    assert len(exempted) < len(rels), (len(exempted), len(rels))


# ====== 端到端 PASS 的门禁判定口径仍在位 ======

def test_w6_end_to_end_audit_gate_still_asserts_pass():
    """全仓审计 PASS 的端到端断言由既有门禁承担（不重复跑 50s 扫描）：核对
    test_usability_kpis.py::test_ux_13_14_external_path_audit 仍断言 findings==[]
    与 verdict=='PASS'（防该门禁被弱化为只看退出码）。"""
    src = (ROOT / "12_tests" / "usability" / "test_usability_kpis.py").read_text(
        encoding="utf-8")
    assert "test_ux_13_14_external_path_audit" in src
    assert re.search(r'body\.get\("findings", \[\]\) == \[\]', src), "仍断言无 findings"
    assert re.search(r'body\.get\("verdict"\) == "PASS"', src), "仍断言 PASS 结论"
    assert "audit_external_paths.py" in src
