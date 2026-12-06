#!/usr/bin/env python3
"""
Stage 1 全仓 5 域 pytest 基线采集脚本
产物：
  1) 12_tests/reports/v3_stage1_pytest_baseline.json
  2) 12_tests/reports/v3_stage1_pytest_baseline.md
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
JSON_OUT = ROOT / "12_tests" / "reports" / "v3_stage1_pytest_baseline.json"
MD_OUT = ROOT / "12_tests" / "reports" / "v3_stage1_pytest_baseline.md"

TEST_DOMAINS = [
    ("core_safety", ["12_tests/unit", "12_tests/schema", "12_tests/cost", "12_tests/safety"]),
    ("kb_integration", ["12_tests/rag", "12_tests/integration", "12_tests/portability"]),
    ("professional_usability", ["12_tests/professional", "12_tests/usability"]),
    ("e2e", ["12_tests/e2e"]),
    ("frontend", ["12_tests/frontend"]),
]


def parse_counts(output: str) -> Dict[str, int]:
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "xfailed": 0}
    # 取最后几行 pytest 汇总行
    tail = "\n".join(output.splitlines()[-15:])
    for key in counts:
        m = re.search(rf"(\d+)\s+{key}s?\b", tail)
        if m:
            counts[key] = int(m.group(1))
    return counts


def extract_failed_nodes(output: str) -> List[str]:
    nodes: List[str] = []
    for line in output.splitlines():
        if line.startswith(("FAILED ", "ERROR ")):
            nodes.append(line.strip())
    return nodes


def parse_counts_from_junit(xml_path: Path) -> Dict[str, int]:
    """从 pytest junitxml 精确解析计数（-q 下 stdout 汇总行可能被配置吞掉，机读 XML 为准）。"""
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "xfailed": 0}
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return counts
    for suite in root.iter("testsuite"):
        counts["passed"] += int(suite.get("tests", 0)) - int(suite.get("failures", 0)) \
            - int(suite.get("errors", 0)) - int(suite.get("skipped", 0))
        counts["failed"] += int(suite.get("failures", 0))
        counts["error"] += int(suite.get("errors", 0))
        skipped_total = int(suite.get("skipped", 0))
        for case in suite.iter("testcase"):
            for sk in case.iter("skipped"):
                sk_type = sk.get("type", "")
                if "xfail" in sk_type:
                    counts["xfailed"] += 1
                    skipped_total -= 1
        counts["skipped"] += max(0, skipped_total)
    return counts


def run_domain(name: str, paths: List[str]) -> Dict[str, Any]:
    existing_paths = [p for p in paths if (ROOT / p).exists()]
    junit_xml = Path(tempfile.mkdtemp(prefix="ghz_junit_")) / f"junit_{name}.xml"
    cmd = [sys.executable, "-m", "pytest", *existing_paths, "-q", "--tb=short",
           f"--junitxml={junit_xml}"]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"

    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = round(time.perf_counter() - t0, 2)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    counts = parse_counts_from_junit(junit_xml)
    if counts["passed"] == 0 and counts["failed"] == 0 and counts["error"] == 0:
        counts = parse_counts(combined)   # XML 缺失时退回文本解析
    failed_nodes = extract_failed_nodes(combined)
    try:
        junit_xml.unlink()
        junit_xml.parent.rmdir()
    except OSError:
        pass

    print(
        f"[{name}] rc={proc.returncode} time={elapsed}s "
        f"passed={counts['passed']} failed={counts['failed']} "
        f"error={counts['error']} skipped={counts['skipped']}"
    )
    return {
        "domain": name,
        "paths": existing_paths,
        "returncode": proc.returncode,
        "duration_sec": elapsed,
        "counts": counts,
        "failed_nodes": failed_nodes,
        "tail_output": "\n".join(combined.splitlines()[-25:]),
    }


def render_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# Stage 1 全仓 Pytest 基线报告",
        "",
        f"- 生成时间（UTC）：`{payload['generated_at_utc']}`",
        f"- Python 解释器：`{payload['python_executable']}`",
        f"- 总耗时：`{payload['total_duration_sec']}s`",
        "",
        "| 测试域 | 退出码 | Passed | Failed | Error | Skipped | 耗时(s) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in payload["domains"]:
        c = r["counts"]
        lines.append(
            f"| `{r['domain']}` | {r['returncode']} | {c['passed']} | {c['failed']} | "
            f"{c['error']} | {c['skipped']} | {r['duration_sec']} |"
        )

    tot = payload["totals"]
    lines.append(
        f"| **合计** | - | **{tot['passed']}** | **{tot['failed']}** | "
        f"**{tot['error']}** | **{tot['skipped']}** | **{payload['total_duration_sec']}** |"
    )

    lines.append("\n## 历史失败或报错明细（基线留档，Stage 1 严禁顺手改业务代码）\n")
    has_fail = False
    for r in payload["domains"]:
        if r["failed_nodes"] or r["returncode"] != 0:
            has_fail = True
            lines.append(f"### `{r['domain']}` (rc={r['returncode']})")
            if r["failed_nodes"]:
                for node in r["failed_nodes"]:
                    lines.append(f"- `{node}`")
            else:
                lines.append("```text")
                lines.append(r["tail_output"])
                lines.append("```")
    if not has_fail:
        lines.append("无历史失败项，全部 5 个测试域 100% 通过。")

    return "\n".join(lines) + "\n"


def main() -> None:
    results = [run_domain(name, paths) for name, paths in TEST_DOMAINS]
    totals = {k: sum(r["counts"][k] for r in results) for k in ["passed", "failed", "error", "skipped", "xfailed"]}
    total_dur = round(sum(r["duration_sec"] for r in results), 2)

    payload = {
        "schema_version": "v3.stage1.pytest.1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_executable": sys.executable,
        "total_duration_sec": total_dur,
        "totals": totals,
        "domains": results,
    }

    JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    MD_OUT.write_text(render_markdown(payload), encoding="utf-8")
    print(f"[PASS] Pytest baseline saved: {JSON_OUT.relative_to(ROOT).as_posix()} & {MD_OUT.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
