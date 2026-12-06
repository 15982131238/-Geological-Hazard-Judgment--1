# 阶段3 报告 — 可复现脚本

## 1. 当前阶段
阶段3：编写可复现脚本（scan_source.py / copy_snapshot.ps1 / verify_copy.py / initialize_project.py / audit_external_paths.py）。

## 2. 扫描目录
- 16_scripts/（即将创建文件）
- 17_config/（已存在 config.yaml / logging.yaml）
- .project-root（已存在）

## 3. 读取文件
- 17_config/config.yaml
- 17_config/logging.yaml
- .project-root

## 4. 创建目录
- 16_scripts/ 已存在；本阶段新增 5 个脚本文件。

## 5. 复制
无。

## 6. 修改
新增：
- `16_scripts/scan_source.py`（项目内通用扫描）
- `16_scripts/copy_snapshot.py`（跨平台 Python 复制）
- `16_scripts/copy_snapshot.ps1`（PowerShell 复制）
- `16_scripts/verify_copy.py`（SHA256 校验）
- `16_scripts/initialize_project.py`（运行时初始化）
- `16_scripts/audit_external_paths.py`（路径审计）
- `16_scripts/stage3_report.md`（本文件）

## 7. 命令
- `python -c "import py_compile; py_compile.compile('16_scripts/...')"` 逐文件语法验证
- `python 16_scripts/audit_external_paths.py --root . --out 00_manifests/scan_external_paths_report.json`

## 8. 测试
- 全部脚本通过 Python `py_compile` 编译。
- `audit_external_paths.py` 在阶段4 复制完成后必须 PASS。
- `copy_snapshot.py` 与 `verify_copy.py` 在阶段4 同步触发验证。

## 9. 发现路径
- 脚本内不引用任何源项目绝对路径，仅在 `audit_external_paths.py` 中作为"违规模式"列入（用于反向查找）。

## 10. 已消除
- 显式排除 `.env`（任何后缀名）。pyc 排除。`__pycache__` 排除。危险项目专用目录排除。

## 11. 未消除/未完成
- 尚未运行（阶段4 才是真实复制）。

## 12. 独立运行
- 全部脚本仅依赖 Python 3.12 标准库（除 `initialize_project.py` 用 sqlite3 仍属标准库）。
- 路径与配置全部相对。

## 13. 结论
**PASS**

## 14. 下一步（阶段4）
- `copy_snapshot.py` 复制 KBIndexPro 通用部分 → `04_kbindexpro/04_kbindexpro_upstream/`
- 复制 58 份规范 → `05_standards/`
- 复制 v2 Skill 完整目录 → `01_baseline/skill_geohazard_v2/`
- `verify_copy.py` 校验
- `audit_external_paths.py` 阻断违规
