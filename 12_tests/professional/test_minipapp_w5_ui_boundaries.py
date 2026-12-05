# -*- coding: utf-8 -*-
"""
12_tests/professional/test_minipapp_w5_ui_boundaries.py - W5 小程序各屏输入/限制边界补强

在 test_minipapp_structure.py / test_minipapp_boundaries.py /
test_minipapp_points_ui.py（13 条）之外，把六屏改造中**输入上限与本地校验**这类
边界补齐（结构断言层面的「越权/边界」；真机体验按目标澄清§七.9 L70 留给用户）：

- ③ point 页：备注名输入上限 maxlength=50（与后端 ≤50 同口径）、占位文案明示；
  坐标缺失时确认按钮 disabled 且 onConfirm 内二次守卫；编号一律取服务端响应
  （point.id/point.code），wxml 预览仅用服务端 short_name + 占位「序号」，不本地
  推算完整编号
- ⑤ capture 页：标签单条 >20 字 → 拦截提示；已有 10 个 → 拦截提示；重复标签去重；
  阶段清单 6 项（首尾原文）自 index 页迁入；RETRY_MAX=1（失败自动重试一次）
- ① projects 页：创建项目名本地 2-50 字校验 + 提示与占位文案
- ⑥ result 页：[修改] 可见性判据 = 本地 storage.user.id 与 task.owner_uid 严格相等
  （非判别人不渲染）；wxml 保留「仅判别人可修改」只读说明
- ⑤→api 面（函数级 node runner）：recognize(opts) 真调用捕获建任务 POST 体——
  有 opts 时 point_id/project_id/tags（切片 ≤10）一次性随 create 提交；无 opts 时
  不得发送空 point_id/project_id/tags（现有 runner 未覆盖该载荷）

零出网：本文件只读源码 + node 本地 mock（无真实请求、无模型调用）。
"""
from __future__ import annotations
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
MINI = ROOT / "minipapp"


def _read(page: str, ext: str) -> str:
    parts = page.split("/")
    return (MINI / "/".join(parts[:-1]) / f"{parts[-1]}.{ext}").read_text(encoding="utf-8")


# ====== ③ point：备注名上限 / 坐标缺失守卫 / 编号取服务端 ======

def test_w5_point_note_max_50_and_server_side_code():
    """③：备注名输入 maxlength=50 且文案明示；坐标缺失 → 按钮 disabled + onConfirm
    二次守卫；建点后用响应里的 point.id/point.code（不本地拼号）。"""
    wxml = _read("pages/point/point", "wxml")
    js = _read("pages/point/point", "js")
    assert 'maxlength="50"' in wxml, "备注名 ≤50 字（后端同口径）"
    assert "≤50 字" in wxml, "占位文案应明示上限"
    assert re.search(r'disabled="\{\{!hasCoord', wxml), "坐标缺失 → 确认按钮不可点"
    assert re.search(r"if \(!this\.data\.hasCoord\)", js), "onConfirm 内二次守卫"
    assert "坐标缺失" in js, "守卫提示"
    # 编号/跳转一律取服务端响应
    assert "point.code" in js and "point.id" in js, "编号与点位 id 以服务端返回为准"
    assert "未返回编号" in js, "建点异常兜底提示"
    assert "shortName + '-序号'" in wxml, "预览仅用服务端 short_name + 占位「序号」"
    assert not re.search(r"shortName\s*\+\s*['\"]-\s*['\"]\s*\+\s*\w+", js), \
        "前端不得本地拼接完整编号"


# ====== ⑤ capture：标签上限 / 阶段清单 / 重试次数 ======

def test_w5_capture_tag_limits_and_stage_list():
    """⑤：单条标签 >20 字拦截；≤10 个上限；重复标签去重；阶段清单 6 项原文迁入；
    自动重试一次（RETRY_MAX=1）。"""
    js = _read("pages/capture/capture", "js")
    assert re.search(r"raw\.length\s*>\s*20", js), "单条标签 >20 字拦截"
    assert "单个标签 ≤20 字" in js, "拦截提示"
    assert re.search(r"this\.data\.tags\.length\s*>=\s*10", js), "标签个数上限 10"
    assert "标签最多 10 个" in js, "上限提示"
    assert re.search(r"indexOf\(raw\)\s*>=\s*0", js), "重复标签去重"
    block = js[js.index("const STAGES"): js.index("]", js.index("const STAGES"))]
    stages = re.findall(r"'([^']+)'", block)
    assert len(stages) == 6, stages
    assert stages[0] == "① 图片质量检查" and stages[-1] == "⑥ 规范与安全校核", stages
    assert re.search(r"RETRY_MAX\s*=\s*1", js), "失败自动重试一次"


# ====== ① projects：创建项目名 2-50 字 ======

def test_w5_projects_create_name_length_guard():
    """①：[＋创建新项目] 本地校验 2-50 字并提示；占位文案与 POST /projects 调用在位。"""
    js = _read("pages/projects/projects", "js")
    assert re.search(r"name\.length\s*<\s*2\s*\|\|\s*name\.length\s*>\s*50", js), \
        "项目名 2-50 字本地校验"
    assert "项目名称需 2-50 字" in js, "越界提示"
    assert "2-50 字" in js, "占位文案明示"
    assert re.search(r"request\('/api/v2/projects',\s*'POST'", js), "创建调用"


# ====== ⑥ result：[修改] 仅判别人本人（本地 id 等价比较） ======

def test_w5_result_can_edit_uses_local_user_id():
    """⑥：canEdit = 本地 storage.user.id 与 task.owner_uid 严格相等；wxml 里非判别人
    位置只读说明在位。"""
    js = _read("pages/result/result", "js")
    wxml = _read("pages/result/result", "wxml")
    assert re.search(r"const me = self\._localUid\(\)", js), "本地用户 id 取数"
    assert re.search(r"wx\.getStorageSync\('user'\)", js), "storage.user 为唯一身份源"
    assert re.search(r"const ownerUid = Number\(\(r && r\.owner_uid\) \|\| 0\)", js), \
        "判别人 uid 取 task.owner_uid"
    assert re.search(r"canEdit:\s*!!\(me && ownerUid && me === ownerUid\)", js), \
        "严格相等才可改（0/缺失一律 false）"
    assert "canEdit" in wxml, "渲染条件用 canEdit"
    assert "仅判别人可修改" in wxml, "非判别人只读说明"


# ====== ⑤→api：recognize(opts) 建任务载荷（node 函数级） ======

def test_w5_recognize_create_payload_point_and_tags():
    """函数级（node 本地 mock）：有 opts → create 体含 point_id/project_id 与
    tags（≤10 切片）；无 opts → 不得发送空 point_id/project_id/tags。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 不可用——函数级载荷 runner 跳过（结构断言仍生效）")
    runner = Path(__file__).resolve().parent / "_w5_api_payload_runner.js"
    assert runner.is_file(), f"runner 缺失：{runner}"
    r = subprocess.run([node, str(runner)], capture_output=True, text=True, timeout=120,
                       cwd=str(ROOT))
    assert r.returncode == 0, f"runner 失败：stdout={r.stdout}\nstderr={r.stderr}"
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out.get("ok") is True, out
    for key, ok in out["checks"].items():
        assert ok is True, (key, out)
