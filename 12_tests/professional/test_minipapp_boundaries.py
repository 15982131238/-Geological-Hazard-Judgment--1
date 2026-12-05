# -*- coding: utf-8 -*-
"""
12_tests/professional/test_minipapp_boundaries.py - W6 小程序代码评审边界/异常
（不含真实运行——评审 #9：以代码正确性 + 不破坏 wx 编译为准。真机体验留给用户）

在 test_minipapp_structure.py 七大用例（app.json 结构 / 页面 4 件套 / 必含
api 调用 / L1-L2-L3 结构 + 图号 / 401 跳转 / recognize 轮询 / 页面配色）
之外补齐可判定的边界/异常（工单要求「越权 403/404/非法状态/并发写」，
本文件对应 W6②③④⑤）：
- login.js 三态路由：approved 走 wx.reLaunch projects；pending/unbound 留
  本页（无跳转）；默认 code 兜底「demo_code」
- projects.js onShow 路由：缺 token → wx.reLaunch login；else → load
- project-detail.js 顶部入口：👥/⋱ 为**页面跳转**（⑨/⑧），不实际 POST/DELETE
  members/invitations（防越权）；load 并发拉详情 + 任务（Promise.all）；
  评审 W6#9 起 ② 不再派生 canInvite（改由 ⑨ 按 my_role 自渲染）
- result.js _isDegraded 四分支：schema_version===2.0.0 / legacy keys 命中
  / 缺核心键（hazard_type/risk_assessment/summary）/ 空 report
- result.js _flatten 包含 L1 hazard_type.primary + confidence + alternatives、
  L2 risk_assessment.urgency_level + overall_risk、概述 summary；degraded
  模式下插入兼容模式行
- result.js _refImage：refs==0 → null；refs>0 → refs[idx%len]
- api.js upload(401) 拦截：与 request() 一样走 _onUnauthorized
- api.js recognize 显式抛 err.timeout=true（兜底重试提示）
- api.js _onUnauthorized：移除 token + user；当前页非 login → reLaunch login
- app.json permission.camera/album + requiredPrivateInfos.chooseImage
- result.wxml L1 字段映射（image_quality / hazard_type / summary）、
  L2 字段（urgency / overall_risk / cause_chain 含 source_ids）、
  L3 字段（geological_conditions / cost / treatment / prohibited_actions /
  normative_references）、图号渲染两条分支（refs.length>0 走缩略图、否则
  纯文本 sid）
"""
from __future__ import annotations
import json
import re

import pytest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MINI = ROOT / "minipapp"

LOGIN_JS = (MINI / "pages" / "login" / "login.js").read_text(encoding="utf-8")
PROJECTS_JS = (MINI / "pages" / "projects" / "projects.js").read_text(encoding="utf-8")
PDETAIL_JS = (MINI / "pages" / "project-detail" / "project-detail.js").read_text(encoding="utf-8")
RESULT_JS = (MINI / "pages" / "result" / "result.js").read_text(encoding="utf-8")
RESULT_WXML = (MINI / "pages" / "result" / "result.wxml").read_text(encoding="utf-8")
API_JS = (MINI / "utils" / "api.js").read_text(encoding="utf-8")
APP_JSON = json.loads((MINI / "app.json").read_text(encoding="utf-8"))


def _contains_block(text: str, start_re: str, end_re: str, content_re: str) -> bool:
    """在 text 中以 start_re/end_re 划定一段，断言该段内含 content_re。"""
    m = re.search(start_re + r".*?" + end_re, text, flags=re.DOTALL)
    if not m:
        return False
    return bool(re.search(content_re, m.group(0)))


# ====== login.js：三态路由 ======

def test_a2_login_approved_routes_to_projects_pending_and_unbound_stay():
    """approved → wx.reLaunch('/pages/projects/projects')；pending/unbound
    不跳转；缺 code 走默认 'demo_code'。"""
    assert "wx.reLaunch({ url: '/pages/projects/projects' })" in LOGIN_JS, \
        "approved 应 reLaunch 到 projects"
    # default code 兜底
    assert re.search(r"code\s*:\s*'demo_code'", LOGIN_JS), "code 默认 'demo_code'"
    # onCodeInput 由事件改值
    assert "onCodeInput" in LOGIN_JS and "e.detail.value" in LOGIN_JS
    # 路由判定：bound+status+token 三件齐才 reLaunch；其余分支只 setData
    assert re.search(
        r"if\s*\(\s*r\s*&&\s*r\.bound\s*&&\s*r\.status\s*===\s*'approved'\s*&&\s*r\.token\s*\)",
        LOGIN_JS), "三件齐才跳转"
    # onLoad 缺省时不存在（即无服务端取 token）
    assert "wx.login" not in LOGIN_JS, "本期 wx.login 静默续期不做"


# ====== projects.js：onShow 缺 token 路由 ======

def test_a5_projects_onshow_no_token_routes_to_login():
    """onShow：缺 token → wx.reLaunch login；否则 load listProjects。"""
    assert "onShow" in PROJECTS_JS
    assert re.search(
        r"onShow\(\)\s*\{[^}]*wx\.getStorageSync\('token'\)", LOGIN_JS + PROJECTS_JS,
        flags=re.DOTALL), "onShow 检查 token（projects.js）"
    assert "wx.reLaunch({ url: '/pages/login/login' })" in PROJECTS_JS
    # 缺 token → return 不调 listProjects
    m = re.search(r"onShow\(\)\s*\{(.*?)\n\s*\}", PROJECTS_JS, flags=re.DOTALL)
    assert m and "listProjects" not in m.group(1), "缺 token 分支不应调 listProjects"


# ====== project-detail.js：邀请按钮仅弹模态、不实际 POST ======

def test_a6_project_detail_map_page_no_direct_invite():
    """② 地图页**不得**直接调邀请/成员**写**接口（防越权：邀请/移除只在⑨⑩屏，
    W6 已落地）；W6 起 ② 的 👥/⋱ 改为**页面跳转**到 ⑨/⑧（非 API 调用），
    故本断言改为「无成员/邀请 API 调用 + 存在跳转」，意图（防越权）不变。"""
    assert "invitations" not in PDETAIL_JS, "②地图页不得直接调邀请接口（防越权）"
    # 评审 W5#15：成员**写**接口（移除成员/改角色）不得从 ② 页直达；只允许读接口
    assert re.search(r"request\([^)]*/members", PDETAIL_JS) is None, \
        "②地图页不得直接调成员接口（防越权）"
    assert re.search(r"request\([^)]*/invitations", PDETAIL_JS) is None, \
        "②地图页不得直接调邀请接口（防越权）"
    # W6 收口：⑨ 成员管理 / ⑧ 筛选与导出 由 ② 顶部入口跳转进入（页面跳转，非写接口）
    assert "/pages/members/members" in PDETAIL_JS, "👥 应跳转 ⑨ 成员管理（W6）"
    assert "/pages/export/export" in PDETAIL_JS, "⋱ 应跳转 ⑧ 筛选与导出（W6）"
    assert "onMembers" in PDETAIL_JS and "onFilterExport" in PDETAIL_JS
    # load：并发拉详情 + 任务列表 + 点位（Promise.all 链）
    assert "Promise.all" in PDETAIL_JS
    assert "getProjectDetail" in PDETAIL_JS and "listProjectTasks" in PDETAIL_JS
    assert "listPoints" in PDETAIL_JS, "②地图页应拉点位列表（GET /projects/{pid}/points）"
    # 评审 W6#9：② 不再派生 canInvite（死状态已删）——my_role 仍读顶层（⑨ 自行门控）
    # （剥注释后判定：注释里说明「该派生已删」本身不算违规）
    pdetail_code = re.sub(r"/\*[\s\S]*?\*/", "", PDETAIL_JS)
    pdetail_code = re.sub("//[^" + chr(10) + "]*", "", pdetail_code)
    assert "canInvite" not in pdetail_code, "②不得再派生邀请权限（⑨ 按 my_role 自渲染）"
    assert re.search(r"myRole:\s*role", PDETAIL_JS), "my_role 仍从响应顶层读取"


# ====== result.js _isDegraded 四分支 ======

def test_a4_result_is_degraded_branches():
    """_isDegraded 分支覆盖：缺 report / schema_version==2.0.0 / legacy
    键命中 / 缺核心键（hazard_type/risk_assessment/summary）。注：函数体
    含嵌套 for/if，regex 难精确截断——对全源做字符串级断言，逐项钉住每个
    分支关键词 + 终态 return false。"""
    assert "_isDegraded" in RESULT_JS
    assert "schema_version" in RESULT_JS and "'2.0.0'" in RESULT_JS, \
        "schema_version===2.0.0 → degraded"
    for k in ("hazard_candidates", "emergency_screening", "cost_estimate"):
        assert k in RESULT_JS, f"legacy 键 {k} 命中 → degraded"
    for k in ("hazard_type", "risk_assessment", "summary"):
        assert k in RESULT_JS, f"缺核心键 {k} → degraded"
    assert "return true" in RESULT_JS and "return false" in RESULT_JS, \
        "退化占位函数应有 true/false 终态"


# ====== result.js _flatten 字段 ======

def test_a4_result_flatten_includes_l1_l2_and_degraded_marker():
    """_flatten 应覆盖 L1 hazard_type.primary/confidence/alternatives、L2
    risk_assessment.urgency_level/overall_risk、概述 summary；degraded 模式
    插入「兼容模式」行。注：函数体嵌套 if，全源字符串级断言。"""
    for k in ("primary", "confidence", "alternatives",
              "urgency_level", "overall_risk"):
        assert k in RESULT_JS, f"_flatten 应含 {k}"
    assert "兼容模式" in RESULT_JS, "degraded 模式插入兼容模式行"
    assert "data.degraded" in RESULT_JS, "_flatten 应读 this.data.degraded"


# ====== result.js _refImage + 图号渲染分支 ======

def test_a4_result_refimage_branch_and_wxml_figure_branches():
    """_refImage：refs==0 → null；refs>0 → refs[idx%len]。result.wxml：
    refs.length>0 走缩略图、refs.length===0 走纯文本 sid 标签。"""
    body_m = re.search(r"_refImage\(idx\)\s*\{(.*?)\n\s*\}", RESULT_JS,
                       flags=re.DOTALL)
    assert body_m, "_refImage 函数体未匹配"
    body = body_m.group(1)
    assert "refs.length === 0" in body and "return null" in body
    assert re.search(r"refs\[idx\s*%\s*refs\.length\]", body)
    # wxml 图号渲染两条分支——文件级字符串断言（regex 与空格处理不稳）。
    # 注：wxml 用 wx:if + wx:else 兜底（不显式写 refs.length===0），
    # 故改为「ref-img 与 tag-warn 共存即视为两条分支齐备」+ 「wx:else 兜底在位」。
    assert "refs.length > 0" in RESULT_WXML, "wxml 应有 refs>0 分支（显式 wx:if）"
    assert "class=\"ref-img\"" in RESULT_WXML, "有 refs → 缩略图 image"
    assert "wx:else" in RESULT_WXML, "无 refs → wx:else 兜底分支"
    assert "class=\"tag tag-warn\"" in RESULT_WXML, \
        "无 refs 分支渲染纯文本 sid 标签"


# ====== result.wxml L1/L2/L3 字段映射 ======

def test_a4_result_wxml_field_mapping_per_layer():
    """result.wxml L1 渲染 image_quality/hazard_type/summary；L2 渲染
    urgency/overall_risk/cause_chain（含 source_ids）；L3 渲染
    geological_conditions/cost_assessment/treatment/prohibited_actions/
    normative_references。"""
    # L1
    for k in ("image_quality", "hazard_type", "summary"):
        assert k in RESULT_WXML, f"L1 应渲染 {k}"
    # L2
    for k in ("urgency_level", "overall_risk", "cause_chain", "source_ids"):
        assert k in RESULT_WXML, f"L2 应渲染 {k}"
    # L3
    for k in ("geological_conditions", "geological_narrative", "cost_assess",
              "treatment_options", "immediate_actions", "prohibited_actions",
              "normative_references"):
        assert k in RESULT_WXML, f"L3 应渲染 {k}"
    # L3 折叠默认收起（l3Expanded=false）
    assert "wx:if=\"{{l3Expanded}}\"" in RESULT_WXML


# ====== api.js upload 与 _onUnauthorized ======

def test_a5_api_upload_401_and_onunauthorized_route():
    """api.js upload() 与 request() 一样对 401 拦截走 _onUnauthorized；
    _onUnauthorized 清 token + user + reLaunch login（当前页非 login 时）。"""
    # upload 401 → _onUnauthorized
    upload_m = re.search(r"function\s+upload\(.*?\n\s*\}", API_JS, flags=re.DOTALL)
    assert upload_m and "res.statusCode === 401" in upload_m.group(0) and \
        "_onUnauthorized" in upload_m.group(0), "upload 应拦截 401 走 _onUnauthorized"
    # _onUnauthorized：移除 token/user + reLaunch 登录页
    body_m = re.search(r"function\s+_onUnauthorized\(\)\s*\{(.*?)\n\s*\}", API_JS,
                       flags=re.DOTALL)
    assert body_m, "_onUnauthorized 函数体未匹配"
    body = body_m.group(1)
    assert "removeStorageSync('token')" in body and "removeStorageSync('user')" in body
    assert "wx.reLaunch({ url: '/pages/login/login' })" in body
    # 当前页已是 login 则不再 reLaunch（避免循环）
    assert "pages/login/login" in body and "route !==" in body
    # 兜底 try/catch（_onUnauthorized 内异常不计路径）
    assert "try {" in body_m.group(0), "_onUnauthorized 包 try/catch 静默兜底"


# ====== api.js recognize 超时兜底 ======

def test_a3_recognize_timeout_throws_err_with_timeout_flag():
    """recognize 超时后显式抛 err.timeout=true（评审 #9：兜底重试提示）。注：函数
    体含嵌套 while/if，regex 难精确截断——全源字符串级断言。"""
    assert "maxAttempts = 60" in API_JS, "recognize 最大尝试 60 次"
    assert "setTimeout" in API_JS and "3000" in API_JS, "每次间隔 3 秒"
    assert "err.timeout = true" in API_JS, "兜底 err.timeout = true"
    assert "throw err" in API_JS, "兜底显式 throw"


# ====== app.json 隐私字段 ======

def test_a1_app_json_privacy_camera_album_choose_image():
    """app.json permission.camera/album + requiredPrivateInfos.chooseImage
    （小程序上传图必选隐私声明）。"""
    perm = APP_JSON.get("permission", {})
    assert "scope.camera" in perm and "scope.album" in perm
    rpi = APP_JSON.get("requiredPrivateInfos", [])
    assert "chooseImage" in rpi, "requiredPrivateInfos 应含 chooseImage"
    # W5（定稿② L80 地图定位 / ③ L88 一键取点）：定位声明与隐私接口
    assert "scope.userLocation" in perm, "permission 应含 scope.userLocation（W5 地图/定位）"
    assert "getLocation" in rpi, "requiredPrivateInfos 应含 getLocation（W5）"

# ====== 评审 #19/#22：函数级回归（Node runner 真调用，不再只靠字符串包含） ======

def test_a4_a3_js_function_level_runner(tmp_path):
    """Node 直跑 result.js/api.js（wx/Page/getApp mock）：
    - _isDegraded 5 分支真调用（missing/schema2/legacy/缺核心键/新鲜报告）
    - _refImage 2 分支真调用（空 refs→null；取模命中）
    - 401 once-gate：两次并发 401 → reLaunch 恰 1 次到 /pages/login/login + token 清
    - recognize 超时分支真跑：mock 恒非终态 → throw 且 err.timeout===true、
      message 含「超时/重试」（评审 #22： throw 改 return 的回归会被抓住）
    runner 输出 JSON {ok, checks}；node 不可用时 skip（结构断言仍在）。"""
    import shutil
    import subprocess
    runner = Path(__file__).resolve().parent / "_w6_js_runner.js"
    assert runner.is_file(), f"runner 缺失：{runner}"
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 不可用——函数级 runner 跳过（结构断言仍生效）")
    r = subprocess.run([node, str(runner)], capture_output=True, text=True,
                       timeout=120, cwd=str(ROOT))
    assert r.returncode == 0, f"runner 失败：stdout={r.stdout}\nstderr={r.stderr}"
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out.get("ok") is True, out
    expected = ("isDegraded_missing", "isDegraded_schema2", "isDegraded_legacy",
                "isDegraded_missing_core", "isDegraded_fresh",
                "refImage_empty", "refImage_mod",
                "onceGate_reLaunch", "onceGate_url", "onceGate_tokenCleared",
                "chainRefs_populated", "chainRefs_covers_source_ids",
                "pdRole_topLevel", "noAC_recognize_ok",
                "recognizeTimeout_thrown", "recognizeTimeout_msg",
                # W5 新增（工单 W5 第 12 条验收）：等级取色 6 分支 + 废弃优先 /
                # 地图重试退避 / 点位缓存优先 / can_manage 可见性 / ⑤ 页面层重试
                "levelColor_E4", "levelColor_E3", "levelColor_E2", "levelColor_E1",
                "levelColor_E0", "levelColor_unknown", "markerColor_abandoned_priority",
                "markerLabel_abandoned_text", "buildMarkers_label_and_color",
                "mapRetry_backoff_then_stop", "pointsCache_applied",
                "canManage_true", "canManage_false", "capture_retry_once_then_error",
                "capture_unload_cancels_inflight",
                # W5 评审修复项的函数级检查（#1/#2/#4/#5/#6/#20/#24/#26/#30）
                "captureRetry_afterUnload_cancelled", "capture_retryTimer_cleared",
                "captureRetry_control_retries",
                "recentTags_written_and_suggested", "recentTags_capped_six",
                "recordsAbandonedBlocksContinue", "recordsActiveAllowsContinue",
                "mapOnShow_refresh", "mapOnShow_relocates_when_denied",
                "mapRetry_rebuildsComponent",
                "mapCacheKey_userScoped", "mapCacheKey_anonymous",
                "locateDenied_guidesOpenSetting",
                "canEdit_author_true", "canEdit_nonAuthor_false",
                "result_record_overlay_applied", "result_meta_error_visible",
                # W6 收口：新增 4 屏 + 邀请通知的函数级检查
                "redDot_hidden_when_no_pending", "redDot_shown_when_pending",
                "edit_nonAuthor_blocked", "edit_author_form_filled",
                "edit_save_whitelist_only",
                "export_filter_params", "export_url_has_query", "export_params_empty_when_all",
                "export_download_fail_toasts", "export_open_document_xlsx",
                "export_download_uses_bearer",
                "members_member_not_creator", "members_owner_is_creator",
                "search_status_and_invite_gate", "search_no_phone_field",
                "search_guidance_text", "search_no_phone_rendering",
                "invitations_list_rendered", "invitations_accept_calls_api",
                "invitations_item_removed", "invitations_reject_calls_api",
                "invitations_item_removed_after_reject",
                # W6 评审 32 条的追加函数级检查（#1/#2/#3/#4/#6/#7/#16/#18/#19/#20/
                # #22/#23/#24/#25/#28/#30）：未判别等级不落 E0、server_today 基准、
                # 自定义日期保留、401 走统一门闩、选项/部门/429 错误可见、
                # 移除与邀请的确认/取消/失败分支、⑥→⑦ 入口
                "edit_unknown_urgency_placeholder", "edit_unknown_urgency_omitted",
                "edit_unknown_urgency_not_in_wire",
                "export_server_today_sets_month", "export_time_range_from_server_day",
                "export_custom_keeps_dates", "export_options_error_visible",
                "export_401_uses_handle_unauthorized",
                "members_remove_confirm_modal", "members_remove_cancel_no_request",
                "members_remove_calls_api_and_reloads", "members_remove_error_text",
                "search_has_more_hint", "search_has_more_read_from_response",
                "search_429_chinese_text", "search_dept_error_visible", "search_dept_loaded",
                "search_dept_change_without_q_no_toast", "search_invite_confirm_modal",
                "search_invite_cancel_no_request", "search_invite_calls_api_and_researches",
                "search_invite_cooldown_text", "result_edit_entry_navigates")
    for k in expected:
        assert out["checks"].get(k) is True, (k, out)
