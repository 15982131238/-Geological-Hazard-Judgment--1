# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_smoke_points_flow.py - 端到端冒烟脚本 16_scripts/smoke_points_flow.py 的执行门禁

把「脚本级冒烟」纳入 pytest 自动判定（防脚本被裁剪/失效后无人发现）：
- 子进程执行 `python 16_scripts/smoke_points_flow.py`，断言退出码 0、无 ✗、含「全部通过」
- 关键步骤名在输出中在位（建点位/创建判别任务/他人 403/四类筛选/xlsx 导出/点位废弃/邀请搜索）
- 冒烟脚本承诺的运行期隔离：执行前后 17_运行数据/tasks 文件集合不变（脚本写临时目录）
- 零出网：脚本自装 socket.connect 护栏 + provider 打桩，本文件只读其输出，不做网络调用

说明：脚本内部已对每步行为做断言（✓/✗）；本文件只做执行门禁与隔离性核验。
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "16_scripts" / "smoke_points_flow.py"
TASK_DIR = ROOT / "17_运行数据" / "tasks"


def _task_files() -> set:
    return {p.name for p in TASK_DIR.glob("*.json")} if TASK_DIR.exists() else set()


def test_smoke_points_flow_runs_green_and_keeps_runtime_isolated():
    """执行冒烟脚本：退出码 0 + 全 ✓ + 关键步骤在位 + 任务盘文件集合不变（隔离承诺）。"""
    assert SCRIPT.is_file(), f"冒烟脚本缺失：{SCRIPT}"
    before = _task_files()
    r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                       timeout=300, cwd=str(ROOT))
    out = r.stdout or ""
    assert r.returncode == 0, (r.returncode, out[-3000:], (r.stderr or "")[-1000:])
    assert "✗" not in out, out[-3000:]
    assert "全部通过" in out, out[-3000:]
    assert "Traceback" not in out and "Traceback" not in (r.stderr or ""), r.stderr[-1000:]
    for name in ("建用户并登录", "建点位（带经纬度，编号自动生成）",
                 "创建判别任务（挂 point_id + 标签）",
                 "判别人本人修改记录成功", "他人（项目成员）修改记录 → 403",
                 "固有属性（owner_uid / created_at）不可改 → 400",
                 "四类筛选（标签/判别人/点位/时间）均命中该记录",
                 "导出接口返回 xlsx", "点位废弃：他人 403、建点人 200、重复 409",
                 "邀请搜索（单字模糊 + project_id 三态）"):
        assert name in out, f"冒烟输出缺少步骤：{name}"
    # 运行期隔离：脚本不往仓库任务盘写任何文件
    assert _task_files() == before, "冒烟脚本不应向 17_运行数据/tasks 落产物"
