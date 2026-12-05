# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_smoke_web_flow.py - 网页版冒烟脚本 16_scripts/smoke_web_flow.py 的执行门禁

把「脚本级冒烟」纳入 pytest 自动判定（防脚本被裁剪/失效后无人发现，仿
test_smoke_points_flow.py:24-46）：
- 子进程执行 `python 16_scripts/smoke_web_flow.py`，断言退出码 0、无 ✗、含「全部通过」
- 关键步骤名在位（登录/建项目/建点/上传/建任务/run/判别人修改/他人 403/四筛选/
  xlsx 导出/成员邀请接受/冷却链/网页静态资源断言组）
- 冒烟脚本承诺的运行期隔离：执行前后 17_运行数据/tasks 文件集合不变（脚本写临时目录）
- 零出网：脚本自装 socket.connect 护栏 + provider 打桩，本文件只读其输出，不做网络调用
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "16_scripts" / "smoke_web_flow.py"
TASK_DIR = ROOT / "17_运行数据" / "tasks"


def _task_files() -> set:
    return {p.name for p in TASK_DIR.glob("*.json")} if TASK_DIR.exists() else set()


def test_smoke_web_flow_runs_green_and_keeps_runtime_isolated():
    """执行网页版冒烟脚本：退出码 0 + 全 ✓ + 关键步骤在位 + 任务盘文件集合不变。"""
    assert SCRIPT.is_file(), f"冒烟脚本缺失：{SCRIPT}"
    before = _task_files()
    r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                       timeout=300, cwd=str(ROOT))
    out = r.stdout or ""
    assert r.returncode == 0, (r.returncode, out[-3000:], (r.stderr or "")[-1000:])
    assert "✗" not in out, out[-3000:]
    assert "全部通过" in out, out[-3000:]
    assert "Traceback" not in out and "Traceback" not in (r.stderr or ""), r.stderr[-1000:]
    for name in ("建用户并登录（A/B/C 三用户）", "建项目", "建点位（坡脚，编号自动生成）",
                 "上传现场照片（multipart → image hash）",
                 "创建判别任务（挂 point_id + tags）",
                 "run 触发识别：立即 ANALYZING", "轮询至 COMPLETED",
                 "判别人本人修改 record（urgency 覆盖）",
                 "他人（项目成员 B）修改 → 403", "锁定字段（owner_uid）→ 400",
                 "四筛选（标签/判别人/点位/时间）命中与不命中",
                 "导出 xlsx：表头 13 列 + 备注逐字一致、行数与筛选一致",
                 "成员列表（含待接受段）+ 邀请 C → C 接受 → 项目出现在 C 的列表",
                 "邀请搜索（username 唯一命中 + project_id 三态 + 无 phone）",
                 "已加入成员再邀 → 409 already_member",
                 "冷却链：D 拒绝后再邀 → 409 invite_cooldown（7 天冷却）",
                 "Leaflet 本地资产在位", "前端文件零地图库 CDN 引用",
                 "index.html ?v= 版本化引用与 SW ASSETS 逐字一致且 CACHE 已 bump",
                 "全部前端文件无「修改次数/修改历史」界面字样（定稿 UI 验收 L252）",
                 "前端代码行无 wx. 小程序 API 调用残留（注释引用豁免）"):
        assert name in out, f"冒烟输出缺少步骤：{name}"
    # 运行期隔离：脚本不往仓库任务盘写任何文件
    assert _task_files() == before, "冒烟脚本不应向 17_运行数据/tasks 落产物"
