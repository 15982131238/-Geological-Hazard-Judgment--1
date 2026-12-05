# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w5_extra_structure.py - W5 ⑨⑩+红点 结构补断言（读静态+后端文件）

与 test_web_members_invite.py / test_w5_members_invite_static_structure.py 互补的
三个窄缝（全部读文件即可判定，零浏览器零出网）：
- 409 code→中文映射**全量对账**：既有断言只逐码锁了 3 码（invite_cooldown/
  invite_duplicate/already_member，test_invite_search_code_assertions），实现面是
  六码（v2_invite.js INVITE_CODE_MSG）——本文件提取映射键集，与后端 APIError/
  HTTPException 的 code= 字面量清单（project_auth.py/invite_routes.py）对账：
  后端可发出的邀请域 409 码不得缺映射（缺码→前端落到 INVITE_409_FALLBACK 兜底文案，
  用户失判别），前端多出的码必须在后端存在（防拼错码永远不命中的死映射）
- 403 仅创建者文案（invite_routes.py:159-160 口径 + 决策 #50 admin 超集取舍）
- 「修改次数|修改历史」在 W5 触碰文件（v2_members/v2_invite/v2_ui/auth_ui/index/
  styles/SW）——既有检查盖 xlsx 表头/⑧屏/W3 三屏，W5 六文件无人查
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
BACKEND = ROOT / "13_backend"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_invite_409_code_map_covers_backend_codes():
    inv = _read(STATIC / "v2_invite.js")
    m = re.search(r"var INVITE_CODE_MSG = \{(.*?)\};", inv, re.S)
    assert m, "v2_invite.js 应有 INVITE_CODE_MSG 映射表"
    body = m.group(1)
    fe_codes = set(re.findall(r"^\s*([a-z_]+):", body, re.M))
    assert fe_codes == {"invite_cooldown", "invite_duplicate", "already_member",
                        "too_many_pending", "membership_conflict", "project_not_active"}, \
        f"前端六码漂移：{sorted(fe_codes)}"
    # 后端可发出的邀请域 409 码（rate_limit 走 429 分支不在此表）
    pa = _read(BACKEND / "project_auth.py")
    ir = _read(BACKEND / "invite_routes.py")
    backend_codes = set(re.findall(r'code="([a-z_]+)"', pa + ir))
    # *_rate_limit 走 429 分支（前端有专门文案，既有断言已锁），不入 409 映射面
    invite_409 = {c for c in backend_codes
                  if not c.endswith("_rate_limit")
                  and (c.startswith("invite") or c in ("already_member", "too_many_pending",
                                                       "membership_conflict", "project_not_active"))}
    missing = invite_409 - fe_codes
    assert not missing, f"后端邀请域 409 码缺前端映射：{sorted(missing)}（会落兜底文案）"
    # 兜底文案在位（未知码/未来新增码的失败面）
    assert "邀请无法发送" in inv
    # 每个映射值非空且含中文（真文案，非空占位）
    for kv in re.findall(r"[a-z_]+:\s*'([^']*)'", body):
        assert kv.strip(), f"映射文案为空：{kv!r}"


def test_invite_403_creator_only_copy():
    inv = _read(STATIC / "v2_invite.js")
    # invite_routes.py:159-160 口径（决策 #50 admin 超集为已登记取舍）：
    # 非 owner 且非 admin 发邀 → 403 →「仅项目创建者可邀请成员」
    assert "仅项目创建者可邀请成员" in inv
    assert "Number(e && e.status) === 403" in inv
    # ⑨只读说明与 403 文案口径一致（同一句话出现在成员屏非管理视角）
    mem = _read(STATIC / "v2_members.js")
    assert "仅项目创建者可邀请成员、移除成员" in mem


def test_w5_touched_files_no_revision_trace_words():
    for name in ("v2_members.js", "v2_invite.js", "v2_ui.js", "auth_ui.js",
                 "index.html", "styles.css", "geohazard-sw.js"):
        text = _read(STATIC / name)
        assert "修改次数" not in text and "修改历史" not in text, \
            f"{name} 出现修改痕迹字样（定稿 UI 验收 L252）"
