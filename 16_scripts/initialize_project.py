#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
initialize_project.py - 初始化项目运行时
- 校验 .project-root
- 加载 config.yaml / logging.yaml
- 创建 runtime 目录
- 初始化 SQLite 审计库
- 写 imports.json 链接
"""
import os
import sys
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = ROOT / ".project-root"
CONFIG_DIR = ROOT / "17_config"


def load_yaml_simple(path: Path) -> dict:
    """极简 YAML 解析（仅支持 顶级 + 二级缩进），不依赖 PyYAML"""
    out = {}
    if not path.exists():
        return out
    lines = path.read_text(encoding="utf-8").splitlines()
    stack = [(-1, out)]
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        key, _, value = raw.lstrip().partition(":")
        value = value.strip()
        cur = stack[-1][1]
        if value == "":
            new = {}
            cur[key] = new
            stack.append((indent, new))
        else:
            if value.startswith("[") and value.endswith("]"):
                inner = value[1:-1].strip()
                if not inner:
                    cur[key] = []
                else:
                    cur[key] = [v.strip() for v in inner.split(",")]
            elif value.lower() in ("true", "false"):
                cur[key] = value.lower() == "true"
            else:
                cur[key] = value
    return out


def main():
    if not PROJECT_ROOT.exists():
        print(f"ERR: .project-root missing at {PROJECT_ROOT}", file=sys.stderr)
        sys.exit(2)
    proj = json.loads(PROJECT_ROOT.read_text(encoding="utf-8"))

    cfg = load_yaml_simple(CONFIG_DIR / "config.yaml")
    log_cfg = load_yaml_simple(CONFIG_DIR / "logging.yaml")

    # 创建 runtime 子目录
    runtime_dirs = [
        cfg["paths"]["cache"], cfg["paths"]["data"], cfg["paths"]["logs"],
        cfg["paths"]["audit_traces"],
    ]
    for d in runtime_dirs:
        (ROOT / d).mkdir(parents=True, exist_ok=True)

    # 初始化审计库
    db_path = ROOT / cfg["paths"]["audit_db"]
    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema = """
    CREATE TABLE IF NOT EXISTS audit_event (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        actor TEXT,
        action TEXT NOT NULL,
        target TEXT,
        payload TEXT,
        trace_file TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_event(action);
    CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_event(ts);
    """
    with sqlite3.connect(db_path) as conn:
        conn.executescript(schema)
        # 启动事件
        conn.execute(
            "INSERT INTO audit_event(ts, actor, action, target, payload) VALUES(?, ?, ?, ?, ?)",
            (datetime.now(tz=timezone.utc).isoformat(),
             "system", "init_project", str(proj.get("project", "?")),
             json.dumps({"version": proj.get("version")}, ensure_ascii=False))
        )
        conn.commit()

    # 链接现有 source_imports.json（如果已存在）
    imports_main = ROOT / "00_manifests" / "source_imports.json"
    summary = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "project_root": str(ROOT),
        "project": proj,
        "config": cfg,
        "log_config": log_cfg,
        "audit_db": str(db_path),
        "source_imports": str(imports_main) if imports_main.exists() else None,
    }
    out = ROOT / "00_manifests" / "init_runtime.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Init OK. Project={proj.get('project')} Version={proj.get('version')}")
    print(f"   Audit DB: {db_path}")
    print(f"   Runtime: {runtime_dirs}")


if __name__ == "__main__":
    main()
