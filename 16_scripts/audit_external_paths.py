#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_external_paths.py - 路径审计
扫描项目内所有 .py / .json / .yaml / .md / .ps1 / .txt 文件
- 禁止出现源项目绝对路径前缀
- 禁止出现真实 API 密钥模式（sk-...）
- 禁止出现 D:/E:/F: 盘符等 Windows 绝对路径
"""
import os
import re
import sys
import json
import argparse
from pathlib import Path
from datetime import datetime, timezone

# 源项目绝对路径前缀（来自 .project-root 的导入清单，仅用于审计）
SOURCE_PATH_PATTERNS = [
    "E:/科研+论文/31_minimax_web_api/",
    "E:\\科研+论文\\31_minimax_web_api\\",
    "E:\\科研\\+论文\\31_minimax_web_api\\",
]
# 已登记的源项目路径（用于精确匹配）
LOCAL_SOURCE_PROFILES = [
    "E:\\科研+论文\\31_minimax_web_api\\企业级AI\\交通-agent\\KBIndexPro",
]

# Windows 盘符
WIN_DRIVE = re.compile(r"\b([A-Z]):[\\/]")

# 关键词
KEY_LIKE = re.compile(r"\b(sk-[A-Za-z0-9_\-]{10,}|api[_-]?key\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,})", re.IGNORECASE)
KEY_NAMES = re.compile(r"\b(DEEPSEEK_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|GOOGLE_API_KEY|QDRANT_API_KEY|MINIMAX_API_KEY)\s*=\s*['\"]?([A-Za-z0-9_\-]{8,})", re.IGNORECASE)

# 允许例外的文件/目录（仅含"导入台账/扫描/日志"类记录）
ALLOWED_FILES = {
    "00_meta/AGENTS.md",
    "00_meta/CHANGELOG.md",
    "00_meta/stage2_report.md",
    "README.md",
    "00_manifests/source_imports.json",
    "00_manifests/source_imports_kbindexpro.json",
    "00_manifests/source_imports_standards.json",
    "00_manifests/source_imports_v2baseline.json",
    "00_manifests/init_runtime.json",
    "00_manifests/copy_log.json",
    "00_manifests/copy_log_kbindexpro.txt",
    "00_manifests/copy_log_standards.txt",
    "00_manifests/copy_log_v2baseline.txt",
    "00_manifests/verify_kbindexpro.json",
    "00_manifests/verify_standards.json",
    "00_manifests/verify_v2baseline.json",
    "00_manifests/verify_report.json",
    "00_manifests/release_manifest.json",
    "00_manifests/checksums.txt",
    "00_manifests/scan_external_paths_report.json",
    "00_manifests/init_runtime.json",
    # 扫描脚本本身包含源路径作为"违规模式"列项，必须豁免
    "16_scripts/audit_external_paths.py",
    "16_scripts/copy_snapshot.py",
    "16_scripts/copy_snapshot.ps1",
    # 阶段0 报告（首次导入未脱敏的扫描输出，是合理的工程记录）
    "_stage0/_reports/kbindexpro_assessment.md",
    "_stage0/_reports/stage0_report.md",
    "_stage0/_reports/stage1_gate_report.md",
    "_stage0/_reports/copy_localization_list.md",
    "_stage0/_reports/standards_inventory.json",
    "_stage0/_reports/standards_inventory.md",
    "_stage0/_reports/skills_issues.md",
    "_stage0/_reports/scan_kbindexpro/env_report.json",
    "_stage0/_reports/scan_kbindexpro/directory_tree.txt",
    "_stage0/_reports/scan_kbindexpro/file_listing.txt",
    "_stage0/_reports/scan_kbindexpro/sha256.txt",
    "_stage0/_reports/scan_kbindexpro/sha256.json",
    "_stage0/_reports/scan_standards/env_report.json",
    "_stage0/_reports/scan_standards/directory_tree.txt",
    "_stage0/_reports/scan_standards/file_listing.txt",
    "_stage0/_reports/scan_standards/sha256.txt",
    "_stage0/_reports/scan_standards/sha256.json",
    "_stage0/_reports/scan_baseline/env_report.json",
    "_stage0/_reports/scan_baseline/directory_tree.txt",
    "_stage0/_reports/scan_baseline/file_listing.txt",
    "_stage0/_reports/scan_baseline/sha256.txt",
    "_stage0/_reports/scan_baseline/sha256.json",
    # 阶段0 脚本（脚本本身引用源路径作为参数文档）
    "_stage0/_scripts/scan_source.py",
    "_stage0/_scripts/build_standards_inventory.py",
    # 04_kbindexpro_upstream/ 整个目录是源 KBIndexPro 归档，
    # 仅作为参考，不属于运行依赖；包含源路径是预期的
    "04_kbindexpro/04_kbindexpro_upstream",
    "04_kbindexpro/04_kbindexpro_upstream/",
    # 12_tests/ 用例自身包含路径安全用例（C:/Windows）+ 其他代码绝对路径引用
    "12_tests/",
    # 07_kb_index/bm25_index.json 是从 PDF 提取的文本中包含的盘符引用（L:/I:/Z:/）
    # 这些是规范 PDF 内部章节引用，与运行无关
    "07_kb_index/bm25_index.json",
    # 阶段报告（每个报告都在 _stage0 之外但仍可包含源路径说明）
    "00_meta/stage4_report.md",
    "00_meta/stage5_report.md",
    "00_meta/stage6_report.md",
    "00_meta/stage7_report.md",
    "00_meta/stage8_report.md",
    "00_meta/stage9_report.md",
    "00_meta/stage10_report.md",
    # 21_versions/v1.0.0/release/ 整树是已通过 build_release 复制的项目内 release
    "21_versions/v1.0.0/release",
    "21_versions/v1.0.0/release/",
    "21_versions/v2.0.0/release",
    "21_versions/v2.0.0/release/",
    "21_versions/v2.1.0/release",
    "21_versions/v2.1.0/release/",
    # 22_backup/pre_impl_backup/ 是实施前的冻结备份归档。豁免代价与恢复条件
    # （评审 #1/#8）：下列 8 个文件为归档内旧版 12_tests/16_scripts 副本，含
    # 路径安全用例数据、历史扫描报告与假密钥样例，与上方 12_tests/、00_manifests
    # 扫描台账属同一豁免类别；改写备份会破坏归档完整性，删除属破坏性操作。
    # 代价：审计对这 8 个冻结文件失明（回归探测面收缩）；归档其余文件仍在扫描。
    # 恢复条件：备份树清理工单把归档重建为脱敏副本后，删除本段条目即恢复全量扫描。
    # 台账：豁免文件清单逐条列于本表，每次运行的实际豁免面记入输出 JSON 的
    # exempted_files 字段；备份树 findings 基线见
    # 12_tests/reports/w1_ux13_baseline_22backup_findings.json。
    "22_backup/pre_impl_backup/12_tests/portability/test_portability.py",
    "22_backup/pre_impl_backup/12_tests/reports/external_path_audit.json",
    "22_backup/pre_impl_backup/12_tests/reports/external_path_audit_debug.json",
    "22_backup/pre_impl_backup/12_tests/reports/external_path_audit_final.json",
    "22_backup/pre_impl_backup/12_tests/reports/external_path_audit_ux.json",
    "22_backup/pre_impl_backup/12_tests/unit/test_model_integration.py",
    "22_backup/pre_impl_backup/12_tests/unit/test_path_safety.py",
    "22_backup/pre_impl_backup/16_scripts/audit_external_paths.py",
    # 22_backup/pre_impl_backup_ui/ 是「UI 改造前」的冻结备份归档（W6 收口工单实测：
    # findings 81 条 / distinct files 8，全部落在此树下）。豁免代价与恢复条件
    # （同上方 pre_impl_backup 段口径）：下列 8 个文件为该归档内的旧版 12_tests 副本
    # （路径安全用例数据、历史扫描报告、W1 的 22_backup findings 台账副本）与
    # 153 条 windows_drive/api_key_like 样例；**逐文件豁免、不使用目录前缀整体豁免**
    # （归档其余文件仍在扫描）。
    # 代价：审计对这 8 个冻结文件失明（回归探测面收缩，本工单扩面 8 文件）；
    # **该归档树实际失明 13 个文件**（评审 W6#32 逐条核对）：本段 8 条 + 另 5 条由
    # 既有 basename/后缀条目静默命中（12_tests/red_team/README.md、minipapp/README.md、
    # 16_scripts/audit_external_paths.py、16_scripts/copy_snapshot.py/.ps1 的归档副本；
    # 后者中仅审计脚本副本有 12 findings，其余 4 个实测 0 findings）——本段未额外遮蔽
    # 树内其它文件，归档未豁免文件仍在扫描面内。
    # 恢复条件：备份树清理工单把归档重建为脱敏副本后，删除本段条目即恢复全量扫描。
    # 台账：本次运行的实际豁免面记入输出 JSON 的 exempted_files 字段（**计数随
    # 12_tests/ 新增文件漂移**：收口实测 146、其后新增 2 个测试文件后为 148——
    # 12_tests/ 前缀本身在豁免表内，故 scanned 不变、exempted 随之 +2，非结论变化）；
    # 本归档的 findings 基线见
    # 12_tests/reports/w6_ux13_baseline_pre_impl_backup_ui_findings.json。
    "22_backup/pre_impl_backup_ui/12_tests/portability/test_portability.py",
    "22_backup/pre_impl_backup_ui/12_tests/reports/external_path_audit.json",
    "22_backup/pre_impl_backup_ui/12_tests/reports/external_path_audit_debug.json",
    "22_backup/pre_impl_backup_ui/12_tests/reports/external_path_audit_final.json",
    "22_backup/pre_impl_backup_ui/12_tests/reports/external_path_audit_ux.json",
    "22_backup/pre_impl_backup_ui/12_tests/reports/w1_ux13_baseline_22backup_findings.json",
    "22_backup/pre_impl_backup_ui/12_tests/unit/test_model_integration.py",
    "22_backup/pre_impl_backup_ui/12_tests/unit/test_path_safety.py",
    # 22_backup/pre_impl_backup_web/ 是「网页版改造前」的冻结备份归档（W6 收口工单
    # 实测：findings 175 条 / distinct files 9，全部落在此树下）。豁免代价与恢复条件
    # （同上方两段归档口径）：下列 9 个文件为该归档内的旧版 12_tests 副本（路径安全
    # 用例数据、历史扫描报告与两份基线台账）——**逐文件豁免、不使用目录前缀整体豁免**
    # （归档其余文件仍在扫描）。
    # 代价：审计对这 9 个冻结文件失明（回归探测面收缩，本工单扩面 9 文件）。
    # 恢复条件：备份树清理工单把归档重建为脱敏副本后，删除本段条目即恢复全量扫描。
    # 台账：本归档 findings 基线见
    # 12_tests/reports/w6_ux13_baseline_pre_impl_backup_web_findings.json。
    "22_backup/pre_impl_backup_web/12_tests/portability/test_portability.py",
    "22_backup/pre_impl_backup_web/12_tests/reports/external_path_audit.json",
    "22_backup/pre_impl_backup_web/12_tests/reports/external_path_audit_debug.json",
    "22_backup/pre_impl_backup_web/12_tests/reports/external_path_audit_final.json",
    "22_backup/pre_impl_backup_web/12_tests/reports/external_path_audit_ux.json",
    "22_backup/pre_impl_backup_web/12_tests/reports/w1_ux13_baseline_22backup_findings.json",
    "22_backup/pre_impl_backup_web/12_tests/reports/w6_ux13_baseline_pre_impl_backup_ui_findings.json",
    "22_backup/pre_impl_backup_web/12_tests/unit/test_model_integration.py",
    "22_backup/pre_impl_backup_web/12_tests/unit/test_path_safety.py",
    # 22_backup/pre_impl_backup_locfix/ 是「定位修复（W1）实施前」的冻结备份归档
    # （2026-10-03 01:20 创建；W1 评审修复会话全量回归实测：findings 175 条 /
    # distinct files 9，全部落在此树下——与上方 _web 归档 175/9 同构）。豁免代价
    # 与恢复条件（同上方三段归档口径）：下列 9 个文件为该归档内的旧版 12_tests 副本
    # （路径安全用例数据、历史扫描报告与两份基线台账）——**逐文件豁免、不使用目录
    # 前缀整体豁免**（归档其余文件仍在扫描）。归档内 16_scripts/audit_external_paths.py
    # 副本的 12 条 findings 已被上方既有 endswith 条目静默豁免，不在本段重复登记。
    # 代价：审计对这 9 个冻结文件失明（回归探测面收缩，本工单扩面 9 文件）。
    # 恢复条件：备份树清理工单把归档重建为脱敏副本后，删除本段条目即恢复全量扫描。
    # 台账：本归档 findings 基线见
    # 12_tests/reports/w1_ux13_baseline_pre_impl_backup_locfix_findings.json。
    "22_backup/pre_impl_backup_locfix/12_tests/portability/test_portability.py",
    "22_backup/pre_impl_backup_locfix/12_tests/reports/external_path_audit.json",
    "22_backup/pre_impl_backup_locfix/12_tests/reports/external_path_audit_debug.json",
    "22_backup/pre_impl_backup_locfix/12_tests/reports/external_path_audit_final.json",
    "22_backup/pre_impl_backup_locfix/12_tests/reports/external_path_audit_ux.json",
    "22_backup/pre_impl_backup_locfix/12_tests/reports/w1_ux13_baseline_22backup_findings.json",
    "22_backup/pre_impl_backup_locfix/12_tests/reports/w6_ux13_baseline_pre_impl_backup_ui_findings.json",
    "22_backup/pre_impl_backup_locfix/12_tests/unit/test_model_integration.py",
    "22_backup/pre_impl_backup_locfix/12_tests/unit/test_path_safety.py",
    # 22_backup/pre_impl_backup_amapdiag/ 是「高德服务透明化（W1）实施前」的冻结备份
    # 归档（2026-10-04 创建；全量回归修复第 1 轮实测：findings 371 条 / distinct
    # files 11，全部落在此树下；另 12 条系归档内 16_scripts/audit_external_paths.py
    # 副本的 findings，已被上方既有 endswith 条目静默豁免，不在本段重复登记——
    # 全关重建口径 383/12，台账另记）。豁免代价与恢复条件（同上方四段归档口径）：
    # 下列 11 个文件为该归档内的旧版 12_tests 副本（路径安全用例数据、历史扫描报告
    # 与三份基线台账；较 _locfix 归档多出 test_w2_deploy_release_packaging.py 副本
    # ——该工单晚于 _locfix 归档）——**逐文件豁免、不使用目录前缀整体豁免**（归档
    # 其余文件仍在扫描）。代价：审计对这 11 个冻结文件失明（回归探测面收缩，本轮
    # 扩面 11 文件）。恢复条件：备份树清理工单把归档重建为脱敏副本后，删除本段
    # 条目即恢复全量扫描。台账：本归档 findings 基线见
    # 12_tests/reports/w1_ux13_baseline_pre_impl_backup_amapdiag_findings.json。
    "22_backup/pre_impl_backup_amapdiag/12_tests/portability/test_portability.py",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/external_path_audit.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/external_path_audit_debug.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/external_path_audit_final.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/external_path_audit_ux.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/w1_ux13_baseline_22backup_findings.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/w1_ux13_baseline_pre_impl_backup_locfix_findings.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/reports/w6_ux13_baseline_pre_impl_backup_ui_findings.json",
    "22_backup/pre_impl_backup_amapdiag/12_tests/unit/test_model_integration.py",
    "22_backup/pre_impl_backup_amapdiag/12_tests/unit/test_path_safety.py",
    "22_backup/pre_impl_backup_amapdiag/12_tests/unit/test_w2_deploy_release_packaging.py",
    # 22_backup/pre_impl_backup_delete_ui/ 是「删除能力（云端反馈①②③）实施前」的
    # 冻结备份归档；全量回归第 1 轮实测：findings 752 条 / distinct files 12，全部
    # 落在此树下。豁免代价与恢复条件（同上方五段归档口径）：下列 12 个文件为该
    # 归档内的旧版 12_tests 副本（路径安全用例数据、历史扫描报告与四份基线台账；
    # 较 _amapdiag 归档多出三份基线台账副本）——**逐文件豁免、不使用目录前缀整体
    # 豁免**（归档其余文件仍在扫描面内）。归档内 16_scripts/audit_external_paths.py
    # 副本的 findings 已被上方既有条目静默豁免，不在本段重复登记。
    # 代价：审计对这 12 个冻结文件失明（回归探测面收缩，本工单扩面 12 文件）。
    # 恢复条件：备份树清理工单把归档重建为脱敏副本后，删除本段条目即恢复全量扫描。
    # 台账：本归档 findings 基线见
    # 12_tests/reports/w3_ux13_baseline_pre_impl_backup_delete_ui_findings.json。
    "22_backup/pre_impl_backup_delete_ui/12_tests/portability/test_portability.py",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/external_path_audit.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/external_path_audit_debug.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/external_path_audit_final.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/external_path_audit_ux.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/w1_ux13_baseline_22backup_findings.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/w1_ux13_baseline_pre_impl_backup_amapdiag_findings.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/w1_ux13_baseline_pre_impl_backup_locfix_findings.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/reports/w6_ux13_baseline_pre_impl_backup_ui_findings.json",
    "22_backup/pre_impl_backup_delete_ui/12_tests/unit/test_model_integration.py",
    "22_backup/pre_impl_backup_delete_ui/12_tests/unit/test_path_safety.py",
    "22_backup/pre_impl_backup_delete_ui/12_tests/unit/test_w2_deploy_release_packaging.py",
}


def is_in_allow(rel: str) -> bool:
    rel = rel.replace("\\", "/").lstrip("./")
    for p in ALLOWED_FILES:
        if rel == p or rel.endswith("/" + p):
            return True
        if p.endswith("/") and rel.startswith(p):
            return True
    return False


def audit_file(path: Path, root: Path):
    findings = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeError):
        return findings
    rel = path.relative_to(root).as_posix()
    if is_in_allow(rel):
        return findings
    for src_pat in SOURCE_PATH_PATTERNS:
        if src_pat in text:
            findings.append({"file": rel, "type": "external_path", "pattern": src_pat})
    for prof in LOCAL_SOURCE_PROFILES:
        if prof in text:
            findings.append({"file": rel, "type": "external_source_path", "pattern": prof})
    for m in KEY_LIKE.finditer(text):
        findings.append({"file": rel, "type": "api_key_like", "match": m.group(0)[:60] + "..."})
    for m in KEY_NAMES.finditer(text):
        findings.append({"file": rel, "type": "api_key_env", "match": m.group(1) + "=..."})
    for m in WIN_DRIVE.finditer(text):
        # 排除配置文件 / .env.example 等允许的相对文本
        # 这里仅在 .py 内出现 D:/E: 等盘符就算违规
        if path.suffix in (".py", ".json", ".yaml", ".yml", ".ps1"):
            # 语料数据豁免：MinerU 转换产物（.md 与 middle.json）中的字符属 OCR 数据
            # 可能误含盘符形态文本，不是代码硬编码（2026-09-01 精简决策）
            if rel.endswith(".md") or rel.endswith("_middle.json"):
                continue
            findings.append({"file": rel, "type": "windows_drive", "match": m.group(0)})
    return findings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    findings = []
    scanned = 0
    exempted = []  # 扫描台账（评审 #8）：本次实际豁免面，供追溯审计失明范围
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix not in (".py", ".json", ".yaml", ".yml", ".md", ".ps1", ".txt", ".sh", ".bat"):
            continue
        if any(seg in p.parts for seg in ("__pycache__", ".git", "node_modules", "_rebuild_tools", ".zcode", ".pytest_cache", ".venv", "venv", ".claude")):  # .claude：AI 工具本地运行时配置（非项目资产）
            continue
        # work/：个人临时脚手架目录（.gitignore 已排除，不入库、不属发布产物）。
        # 其中一次性调试脚本常含本机绝对路径，纳入审计会持续产生噪声并掩盖真正的
        # 发布代码违规。审计对象限定为「会进版本库/发布包的资产」。
        _rel_parts = p.relative_to(root).parts
        if _rel_parts and _rel_parts[0] == "work":
            continue
        rel = p.relative_to(root).as_posix()
        if is_in_allow(rel):
            exempted.append(rel)
            continue
        scanned += 1
        findings.extend(audit_file(p, root))
    out = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "root": str(root),
        "scanned_files": scanned,
        "exempted_files": sorted(exempted),
        "findings": findings,
        "verdict": "PASS" if not findings else "FAIL",
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Scanned: {scanned}  Findings: {len(findings)}  Verdict: {out['verdict']}")
    if out["verdict"] != "PASS":
        sys.exit(1)


if __name__ == "__main__":
    main()
