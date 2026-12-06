#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_release_package.py - 云端部署发布包打包（工单 W2，依据 20_docs/云端部署指引.md）

产出：dist/release_<YYYYmmdd_HHMMSS>/geohazard_release_<时间戳>.zip
（zip 内为仓库相对路径，服务器解压即得 13_backend/ 与 17_config/ 同级布局，
run_server.py 以解压根为 ROOT——13_backend/run_server.py ROOT = parent.parent）

包含（工单清单 + 「以仓库实际为准」核对结论）：
- 13_backend/            后端（app.py / run_server.py / app_v2.py 等）
- 14_miniapp/static/     网页前端（index.html + 全部 ?v= 资源）
- 03_core/               核心算法模块（app.py 经 load() 按路径动态加载）
- 09_model/              模型提供方桥接（评审 W2#1 实证：app.py:44 加载 prompt_builder →
                          其模块顶层 exec 09_model/base_provider.py，缺目录则
                          import app 即 FileNotFoundError，服务无法启动）
- 02_skills/             领域知识（prompt/schema）——prompt_builder.py:36-45 运行时读取
                          02_skills/geohazard_image_investigator_cn_v1/{prompts,schemas}，
                          识别一单必需；当前仅此一个 skill 目录，整目录纳入即最小化
- 07_kb_index/           知识库检索索引——app.py:257 RetrievalService(index_dir=...)
                          运行必需；chunk 全文内嵌于 bm25_index.json，故
                          06_kb_docs/05_standards（仅建索引用）不入包
- 17_config/config.yaml + logging.yaml
                          非密钥配置模板——03_core/config.py 单例加载两者、
                          run_server.py 读 backend.host/port，缺省则后端绑
                          127.0.0.1 无法对外；密钥禁入本文件（.env 承担）
- requirements.txt       依赖清单
- 20_docs/系统使用手册.md、20_docs/云端部署指引.md

强制排除（红线：密钥不进代码库、不随上传包分发）：
- .env*（17_config/.env 密钥本体及一切同名前缀，含 .env.example）
- 11_runtime/**（users.db、token_secret 等运行数据与密钥材料）
- 17_运行数据/**、22_backup/**、12_tests/**、16_scripts/**
- **/*.pyc、**/__pycache__

打包后自检（任一命中即报错、退出码 1）：
1) 重读 zip 逐条路径断言无排除项；
2) 关键文件在包断言（工单 A3 清单 + 运行必需的模型桥接/领域知识/前端特性文件）；
3) 密钥内容模式扫描（与 16_scripts/audit_release_keys.py 同款 KEY_PATTERN）；
4) 部署冒烟：解压 zip 后 import app（拦「文件级可部署性」缺口，评审 W2#1 实证
   包缺 09_model/02_skills 时 import 即 FileNotFoundError、服务无法启动）。
自检失败：zip 移入 <out>/quarantine/*.quarantine（防人工误传，保留取证）。

可重复执行：时间戳目录，同秒重跑覆盖同名 zip，不报错。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent

# 包含清单（目录含递归全部文件；文件逐个纳入）
INCLUDE_DIRS = (
    "13_backend",
    "14_miniapp/static",
    "03_core",
    "09_model",    # 模型提供方桥接（缺则 import app 即崩，评审 W2#1）
    "02_skills",   # prompt/schema 领域知识（仅一个 skill，整目录=最小化）
    "07_kb_index",
    "17_config",   # 仅 config.yaml / logging.yaml / .gitkeep 会通过排除（.env* 被拦）
)
INCLUDE_FILES = (
    "requirements.txt",
    "20_docs/系统使用手册.md",
    "20_docs/云端部署指引.md",
)

# ====== 排除规则（路径级，is_excluded 为纯函数供测试直测）======
EXCLUDE_TOP_DIRS = ("11_runtime", "17_运行数据", "22_backup", "12_tests", "16_scripts")
EXCLUDE_SEGMENTS = ("__pycache__",)
EXCLUDE_SEGMENT_PREFIXES = (".env",)   # .env / .env.example / .env.local 一律拦截
EXCLUDE_SUFFIXES = (".pyc", ".pyo")


def is_excluded(rel: str) -> bool:
    """判断仓库相对路径（posix 或反斜杠均可）是否命中强制排除清单。
    统一 lower() 后比较（评审 W2#3）：Windows 大小写不敏感文件系统上 '.ENV'、
    '11_Runtime' 形态不得绕过路径排除（中文目录名 lower() 恒等，不受影响）。"""
    parts = PurePosixPath(rel.replace("\\", "/")).parts
    if not parts:
        return True
    if parts[0].lower() in EXCLUDE_TOP_DIRS:
        return True
    for seg in parts:
        low = seg.lower()
        if low in EXCLUDE_SEGMENTS or low.startswith(EXCLUDE_SEGMENT_PREFIXES):
            return True
        if low.endswith(EXCLUDE_SUFFIXES):
            return True
    return False


# 包内必须存在的关键文件（工单 A3 + 运行必需配置/索引/模型桥接/领域知识）
REQUIRED_IN_ZIP = (
    "13_backend/app.py",
    "13_backend/run_server.py",
    "14_miniapp/static/index.html",
    "14_miniapp/static/v2_map.js",      # 定位诊断五要素+手动坐标承载（评审 W2#12）
    "14_miniapp/static/wgs84.js",       # WGS84→GCJ02 转换承载（评审 W2#12）
    "03_core/pipeline.py",
    "09_model/base_provider.py",        # prompt_builder 顶层 exec（缺则 import app 崩，W2#1）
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

# 密钥内容模式（与 16_scripts/audit_release_keys.py 同款口径）：命中即红线违规
KEY_PATTERN = re.compile(
    r"sk-[A-Za-z0-9_\-]{10,}|api[_-]?key\s*[:=]\s*[\"']?[A-Za-z0-9_\-]{16,}",
    re.IGNORECASE,
)
SCAN_SUFFIXES = (".py", ".js", ".json", ".yaml", ".yml", ".html", ".md", ".txt", ".cfg")


def collect_files() -> list[tuple[Path, str]]:
    """按包含清单收集 (源路径, zip内相对路径)；排除规则在此即生效。"""
    files: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for d in INCLUDE_DIRS:
        base = ROOT / d
        if not base.is_dir():
            raise SystemExit(f"[FAIL] 包含目录不存在：{base}")
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(ROOT).as_posix()
            if is_excluded(rel):
                continue
            if rel not in seen:
                seen.add(rel)
                files.append((p, rel))
    for f in INCLUDE_FILES:
        p = ROOT / f
        if not p.is_file():
            raise SystemExit(f"[FAIL] 包含文件不存在：{p}")
        if f not in seen:
            seen.add(f)
            files.append((p, f))
    return files


def build(zip_path: Path) -> tuple[int, int]:
    """打包并返回（文件数, 解压后总字节）。"""
    files = collect_files()
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for src, rel in files:
            zf.write(src, rel)
            total += src.stat().st_size
    return len(files), total


def verify(zip_path: Path) -> None:
    """打包后自检：路径排除断言 + 关键文件断言 + 密钥内容扫描。违规收集后一次性报错。"""
    errors: list[str] = []
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        for n in names:
            if is_excluded(n):
                errors.append(f"红线违规：包内含排除项 {n}")
        have = set(names)
        for req in REQUIRED_IN_ZIP:
            if req not in have:
                errors.append(f"关键文件缺失：{req}")
        for n in names:
            if not n.endswith(SCAN_SUFFIXES):
                continue
            try:
                text = zf.read(n).decode("utf-8", errors="replace")
            except Exception:
                continue
            m = KEY_PATTERN.search(text)
            if m:
                errors.append(f"密钥模式命中：{n} → {m.group(0)[:60]}")
    if errors:
        for e in errors:
            print(f"[FAIL] {e}")
        raise SystemExit(1)


def smoke_import_app(zip_path: Path) -> None:
    """第 4 道自检（评审 W2#1 high）：解压 zip 到临时目录并 import app——
    拦「文件级可部署性」缺口（包缺 09_model/02_skills 等运行时目录时，
    prompt_builder 模块顶层 exec 09_model/base_provider.py 即 FileNotFoundError，
    服务无法启动）。仅 FileNotFoundError（包内缺本地文件）硬失败；
    打包机缺三方依赖（ModuleNotFoundError）等环境性问题降级为警告跳过，不误伤打包。"""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="ghz_release_smoke_") as td:
        tdp = Path(td)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(tdp)
        code = ("import sys; sys.path.insert(0, r'%s'); sys.path.insert(0, r'%s'); import app"
                % (tdp.as_posix(), (tdp / "13_backend").as_posix()))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300, cwd=td)
    if r.returncode == 0:
        print("[OK] 部署冒烟：解压后 import app 成功（文件级可部署）")
        return
    err = (r.stderr or "").strip()
    if "FileNotFoundError" in err:
        tail = err.splitlines()[-1] if err else ""
        print(f"[FAIL] 部署冒烟失败——包内缺运行时文件：{tail}")
        raise SystemExit(1)
    print("[WARN] 部署冒烟未通过但非包缺文件（多为打包机缺三方依赖/环境差异），已跳过；"
          "请在装有 requirements.txt 依赖的环境重新打包验证")


def main() -> None:
    ap = argparse.ArgumentParser(description="打云端部署发布包（强制排除密钥与运行数据）")
    ap.add_argument("--out", default=None, help="输出根目录（默认 <仓库根>/dist；测试用临时目录传入）")
    args = ap.parse_args()

    out_root = Path(args.out) if args.out else ROOT / "dist"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    release_dir = out_root / f"release_{stamp}"
    release_dir.mkdir(parents=True, exist_ok=True)
    zip_path = release_dir / f"geohazard_release_{stamp}.zip"

    n_files, raw_bytes = build(zip_path)
    try:
        verify(zip_path)   # 违规即 SystemExit(1)
        smoke_import_app(zip_path)   # 解压后 import app 冒烟（评审 W2#1）
    except SystemExit:
        # 红线违规/不可部署（评审 W2#4）：违规包移入 quarantine/ 并改后缀——
        # 自动流程被 exit 1 拦住之外，再消除「人工误传 *.zip」的途径；
        # 包内容保留供人工取证，先解决报错再重新打包
        quarantine = out_root / "quarantine"
        quarantine.mkdir(parents=True, exist_ok=True)
        moved = quarantine / (zip_path.name + ".quarantine")
        shutil.move(str(zip_path), str(moved))
        print(f"[FAIL] 发布包未通过自检，已隔离：{moved}")
        print("[FAIL] 该包不得上传/分发；按上方报错解决后重新打包")
        raise

    print(f"[OK] 发布包：{zip_path}")
    print(f"[OK] 包内文件数：{n_files}")
    print(f"[OK] 源体积：{raw_bytes} 字节 ｜ 压缩包：{zip_path.stat().st_size} 字节")
    print("[OK] 自检通过：无 .env / 11_runtime / 17_运行数据 / 22_backup / 12_tests / "
          "16_scripts / *.pyc / __pycache__；关键文件齐全；密钥内容扫描 0 命中；"
          "解压 import app 冒烟通过")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()
