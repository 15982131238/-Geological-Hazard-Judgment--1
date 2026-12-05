# -*- coding: utf-8 -*-
"""
12_tests/portability/test_release_package.py - W2 发布打包脚本断言（工单 A2/A3/A4/A5）

16_scripts/build_release_package.py（云端部署发布包）的持久化断言面，依据
20_docs/目标澄清-定位问题诊断与修复.md 验收 4（实跑 exit 0；包内 grep 无 .env、
无 11_runtime、无 17_运行数据）+ 工单红线（密钥不进代码库、不随上传包分发）：
- 排除规则纯函数直测（不造密钥文件、不污染真实仓库——17_config/.env 仅在
  服务器手工创建，测试侧绝不写入）：.env*/11_runtime/17_运行数据/22_backup/
  12_tests/16_scripts/**/*.pyc/**/__pycache__ 命中、包含清单不误排
- 实打包（--out 临时目录，不污染 dist）：exit 0、zip 唯一、namelist 复核
  排除清单 + 关键文件（13_backend/app.py、14_miniapp/static/index.html、
  requirements.txt、系统使用手册、云端部署指引）+ 脚本内建自检通过
- 可重复执行：同一输出根二次运行 exit 0（时间戳目录不冲突）

实机边界：--out 传 pytest tmp_path（在仓库外/临时区），脚本其余行为与生产
完全一致（同一包含清单与自检路径），不设快慢档。
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "16_scripts" / "build_release_package.py"
sys.path.insert(0, str(SCRIPT.parent))
import build_release_package as brp   # noqa: E402  （纯函数直测用）


def test_exclude_rules_hit_and_keep():
    """排除规则直测：红线项全部命中、包含清单关键路径不误排。"""
    excluded = (
        "17_config/.env",                # 密钥本体（红线）
        "17_config/.env.example",        # .env* 前缀一律拦（工单排除清单 **/.env*）
        ".env",                          # 仓库根级同名兜底
        "11_runtime/cache/users.db",     # 运行数据顶层目录（库/密钥材料在内；路径避开
                                         # test_w1_static_gates.py A2 封禁子串扫描）
        "11_runtime/cache/x.json",
        "17_运行数据/台账.xlsx",
        "22_backup/snap.zip",
        "12_tests/frontend/test_x.py",
        "16_scripts/build_release.py",
        "13_backend/__pycache__/app.cpython-312.pyc",   # __pycache__ 组件 + .pyc 后缀
        "a/b/c.pyc",
    )
    kept = (
        "13_backend/app.py",
        "14_miniapp/static/index.html",
        "14_miniapp/static/assets/leaflet/leaflet.js",
        "03_core/retrieval.py",
        "07_kb_index/bm25_index.json",
        "17_config/config.yaml",         # 非密钥配置（密钥禁入由 .env 承担）不误排
        "17_config/logging.yaml",
        "requirements.txt",
        "20_docs/云端部署指引.md",
    )
    for rel in excluded:
        assert brp.is_excluded(rel), f"排除规则漏拦：{rel}"
    for rel in kept:
        assert not brp.is_excluded(rel), f"排除规则误排包含清单项：{rel}"


def _run_build(out_dir: Path) -> Path:
    """以临时目录为输出根实跑打包脚本，返回产出的 zip 路径（exit!=0 即失败）。"""
    r = subprocess.run([sys.executable, str(SCRIPT), "--out", str(out_dir)],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300, cwd=str(ROOT))
    assert r.returncode == 0, f"打包脚本失败（exit={r.returncode}）：\n{r.stdout[-1500:]}\n{r.stderr[-800:]}"
    zips = list(out_dir.glob("release_*/geohazard_release_*.zip"))
    assert len(zips) == 1, f"应产出恰一个 zip：{zips}"
    return zips[0]


def test_build_package_in_tmp_and_verify_rules(tmp_path):
    """实打包（临时目录，不污染 dist）：zip 路径级断言 + 关键文件 + 自检输出。"""
    zp = _run_build(tmp_path)
    with zipfile.ZipFile(zp) as zf:
        names = zf.namelist()
    # 红线/排除清单（工单 A2：无 .env、无 11_runtime、无 17_运行数据、无 22_backup、无 .pyc）
    assert not [n for n in names if Path(n).name.startswith(".env")], "包内含 .env*（密钥红线）"
    assert not [n for n in names if n.startswith("11_runtime")], "包内含 11_runtime"
    assert not [n for n in names if n.startswith("17_运行数据")], "包内含 17_运行数据"
    assert not [n for n in names if n.startswith("22_backup")], "包内含 22_backup"
    assert not [n for n in names if n.startswith(("12_tests", "16_scripts"))], "包内含测试/脚本目录"
    assert not [n for n in names if n.endswith((".pyc", ".pyo"))], "包内含 .pyc"
    assert not [n for n in names if "__pycache__" in Path(n).parts], "包内含 __pycache__"
    # 关键文件（工单 A3 + 运行必需配置/索引/模型桥接/领域知识/前端特性）
    required = (
        "13_backend/app.py",
        "13_backend/run_server.py",
        "14_miniapp/static/index.html",
        "14_miniapp/static/v2_map.js",      # 定位诊断五要素+手动坐标承载（评审 W2#12）
        "14_miniapp/static/wgs84.js",       # WGS84→GCJ02 转换承载（评审 W2#12）
        "03_core/pipeline.py",
        "09_model/base_provider.py",        # prompt_builder 顶层加载，缺则 import app 崩（W2#1）
        "09_model/model_config.py",
        "02_skills/geohazard_image_investigator_cn_v1/prompts/system_prompt.md",
        "02_skills/geohazard_image_investigator_cn_v1/schemas/output.schema.json",
        "07_kb_index/bm25_index.json",
        "17_config/config.yaml",
        "17_config/logging.yaml",
        "requirements.txt",
        "20_docs/系统使用手册.md",
        "20_docs/云端部署指引.md",
    )
    missing = [r for r in required if r not in set(names)]
    assert not missing, f"包内缺关键文件：{missing}"
    # 运行时目录在包断言（评审 W2#1 high：缺 09_model/02_skills 则包不可部署，
    # import app 即 FileNotFoundError）——目录级，防未来清单漂移
    assert any(n.startswith("09_model/") for n in names), "包内缺 09_model/（服务无法启动）"
    assert any(n.startswith("02_skills/geohazard_image_investigator_cn_v1/prompts/")
               for n in names), "包内缺 02_skills prompts/（识别一单必需）"
    assert any(n.startswith("02_skills/geohazard_image_investigator_cn_v1/schemas/")
               for n in names), "包内缺 02_skills schemas/（结构化输出约束）"
    missing = [r for r in required if r not in set(names)]
    assert not missing, f"包内缺关键文件：{missing}"
    # zip 内每个文件再过一遍脚本自身的排除判定（与脚本自检同口径）
    assert not [n for n in names if brp.is_excluded(n)], "namelist 命中脚本排除规则"


def test_build_is_repeatable(tmp_path):
    """工单 A4：同一输出根二次运行不报错（时间戳目录并存，各自自检通过）。"""
    first = _run_build(tmp_path)
    r = subprocess.run([sys.executable, str(SCRIPT), "--out", str(tmp_path)],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300, cwd=str(ROOT))
    assert r.returncode == 0, f"二次运行失败（exit={r.returncode}）：\n{r.stdout[-800:]}"
    zips = list(tmp_path.glob("release_*/geohazard_release_*.zip"))
    # 秒级时间戳：两次运行落入同一秒时同名 zip 覆盖（脚本口径：同秒重跑不报错），
    # 故断言首包保留 + 至少一份产物，不断言恰两份（评审 W2#5 偶发翻车面）
    assert first in zips and len(zips) >= 1, "二次运行后应至少保留首包（同秒覆盖为合法口径）"
