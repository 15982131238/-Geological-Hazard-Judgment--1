# -*- coding: utf-8 -*-
"""
12_tests/professional/test_minipapp_structure.py - W6/W5 小程序结构评审

覆盖工单 W6①（A1）+ 工单 W5（九）（10 屏导航树的 6 屏改造）：
- app.json 合法 JSON；**W5/D7：pages/index/index 已下线且目录不存在**；
  9 页 = login / projects / project-detail / point / records / capture / result /
  detail / about（W6 再补 ⑧⑨⑩ 等 5 页）
- 9 页各有 4 文件（.js / .wxml / .wxss / .json）
- 导航色 #176B63 / 背景 #f5f7f6 未破坏（UI 工单以结构评审 + 代码正确性为准；
  真机体验留给用户）
- 页面 .js 内容：login→wechatLogin/loginBound，projects→listProjects，
  project-detail→getProjectDetail/listProjectTasks + 地图能力，point→createPoint，
  records→getPoint，capture→createTaskWithPoint，result→L1/L2/L3 三层结构
- result 图号引用：有 image_refs→缩略图、无→纯文本「图N」（A4 数据转换层断言）
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MINI = ROOT / "minipapp"
APP_JSON = MINI / "app.json"

# W5（定稿§三导航树 L35-47 + D7）：index 页（老「快速识别」）下线，目录删除。
# W6 收口（定稿§四⑦⑧⑨⑩ + D17）：补齐⑦修改/⑧筛选导出/⑨成员管理/⑩邀请搜索四屏，
# 另加**邀请通知载体页**（定稿只写「邀请通知」未定载体，登记为必要增量）→ 最终 14 页。
# 改因登记：本清单由 W6 工单（六）要求更新；detail/about 仍保留（非 10 屏之一）。
KEPT_PAGES = ["pages/detail/detail", "pages/about/about"]   # 非 10 屏之一，登记保留
EXPECTED_PAGES = ["pages/login/login", "pages/projects/projects",
                  "pages/project-detail/project-detail", "pages/point/point",
                  "pages/records/records", "pages/capture/capture",
                  "pages/result/result", "pages/edit/edit", "pages/export/export",
                  "pages/members/members", "pages/invite-search/invite-search",
                  "pages/invitations/invitations"] + KEPT_PAGES
REMOVED_PAGES = ["pages/index/index"]   # D7：老快速识别页下线（不注册、目录删除）

NAV_COLOR = "#176B63"
BG_COLOR = "#f5f7f6"


def test_a1_app_json_valid_and_pages_registered():
    """A1（W6 收口更新）：app.json 合法 JSON + **14 页**清单（预期顺序固定）+ D7
    index 页不再注册 + 导航色/背景色未破坏。"""
    data = json.loads(APP_JSON.read_text(encoding="utf-8"))
    assert "pages" in data and isinstance(data["pages"], list)
    assert data["pages"] == EXPECTED_PAGES, f"页清单偏离：{data['pages']}"
    for p in REMOVED_PAGES:
        assert p not in data["pages"], f"D7：{p} 不应再注册"
    assert not (MINI / "pages" / "index").exists(), "D7：pages/index 目录应删除"
    win = data.get("window", {})
    assert win.get("navigationBarBackgroundColor") == NAV_COLOR
    assert win.get("backgroundColor") == BG_COLOR
    assert win.get("navigationBarTextStyle") == "white"


def test_a1_each_page_has_4_files():
    """A1（W6）：14 页**每页**必须有 .js + .wxml + .wxss + .json 四件套
    （W5 已补齐 about.wxss 等空缺）；页面 .json 必须是合法 JSON。"""
    for page in EXPECTED_PAGES:
        dir_path = MINI / "/".join(page.split("/")[:-1])
        entry = page.split("/")[-1]
        assert dir_path.is_dir(), f"目录缺失：{dir_path}"
        for ext in ("js", "wxml", "wxss", "json"):
            p = dir_path / f"{entry}.{ext}"
            assert p.is_file(), f"页面 {page} 缺 {ext} 文件：{p}"
        json.loads((dir_path / f"{entry}.json").read_text(encoding="utf-8"))


def test_a1_page_js_contains_required_apis():
    """A1（W5）：各页 .js 含对应 api 调用（点位链 ③④⑤ + 地图 ② 一并纳入）。"""
    def read(page: str) -> str:
        # page 形如 "pages/login/login"（目录 + 同名文件）
        parts = page.split("/")
        return (MINI / "/".join(parts[:-1]) / f"{parts[-1]}.js").read_text(encoding="utf-8")
    login_js = read("pages/login/login")
    assert "loginBound" in login_js or "wechatLogin" in login_js, "login.js 应调用登录接口"
    projects_js = read("pages/projects/projects")
    assert "listProjects" in projects_js, "projects.js 应调用 listProjects"
    pdetail_js = read("pages/project-detail/project-detail")
    assert "getProjectDetail" in pdetail_js, "project-detail.js 应调用 getProjectDetail"
    assert "listProjectTasks" in pdetail_js, "project-detail.js 应调用 listProjectTasks"
    assert "listPoints" in pdetail_js, "project-detail.js（②地图）应调用 listPoints"
    point_js = read("pages/point/point")
    assert "createPoint" in point_js, "point.js（③选点）应调用 createPoint"
    records_js = read("pages/records/records")
    assert "getPoint" in records_js, "records.js（④点位记录）应调用 getPoint"
    capture_js = read("pages/capture/capture")
    assert "createTaskWithPoint" in capture_js, "capture.js（⑤判别）应调用 createTaskWithPoint"
    assert "polish" in capture_js, "capture.js 应调用润色接口"


def test_a4_result_layer_structure_and_figure_rendering():
    """A4：result.js/wxml 三层呈现 + 图号渲染（评审 #1+#25 修复：外层
    wx:for-index 重命名 cidx + JS 预映射 chainRefs 取代行内 refs[idx % refs.length]）。"""
    rjs = (MINI / "pages" / "result" / "result.js").read_text(encoding="utf-8")
    rwxml = (MINI / "pages" / "result" / "result.wxml").read_text(encoding="utf-8")
    # 三层命名标识
    assert "L1" in rwxml and "L2" in rwxml and "L3" in rwxml, "wxml 应含 L1/L2/L3 标识"
    # 图号渲染两条分支
    assert "图" in rwxml, "图号渲染分支应保留"
    # 评审 #25：外层 wx:for 必须显式 wx:for-index="cidx"（避免内层 wx:for 覆盖）
    anchor = "wx:for=\"{{vm.causeChain}}\""
    assert anchor in rwxml, "wxml 应以 vm.causeChain 驱动致灾链渲染（评审 #6 vm 扁平化）"
    start = rwxml.index(anchor)
    cause_chain_block = rwxml[start: rwxml.index("致灾链：—", start)]
    assert 'wx:for-index="cidx"' in cause_chain_block, \
        "外层 cause_chain wx:for 缺 wx:for-index=\"cidx\"（评审 #1 索引覆盖）"
    # 评审 #12：链式 refs 必须由 JS 预映射（chainRefs）渲染，wxml 不再做行内 refs[idx % refs.length]
    assert "chainRefs" in rwxml and "chainRefs[cidx]" in rwxml, \
        "wxml 应读 chainRefs[cidx][sidx] 渲染图号缩略图"
    assert "refs[idx % refs.length]" not in rwxml, \
        "wxml 行内 refs[idx % refs.length] 不应再出现（评审 #1 死代码）"
    # data fields L2 cause_chain + L3 折叠：method _isDegraded / l3Expanded
    assert "_isDegraded" in rjs or "degraded" in rjs, "降级占位逻辑应存在"
    assert "l3Expanded" in rjs, "L3 折叠状态应存在"
    assert "_buildChainRefs" in rjs, "JS 端 chainRefs 预映射方法应存在（评审 #12）"
    # _refImage 保留薄壳兼容（边界测试依赖）；主要渲染已切 _buildChainRefs
    # api.js getImageRefs 暴露
    api_js = (MINI / "utils" / "api.js").read_text(encoding="utf-8")
    assert "getImageRefs" in api_js, "api.js 应暴露 getImageRefs"


def test_a5_401_unauthorized_handler_in_api():
    """A5：401→清 token→回登录页——api.js request() 应捕获 401 并跳转。"""
    api_js = (MINI / "utils" / "api.js").read_text(encoding="utf-8")
    assert "401" in api_js and "removeStorageSync" in api_js \
        and "pages/login/login" in api_js, "api.js 应实现 401→清 token→登录页"
    # 偏登记：wx.login 静默续期本期不做
    assert "wx.login" not in api_js or "wx.login 静默续期本期不做" in api_js, \
        "token 续期偏离已注记"


def test_a3_recognize_polls_task_status_only_once_description():
    """A3：recognize 轮询目标为 GET /analysis-tasks/{id} 的 status 字段；
    描述只随 create 发送一次（废除 additional-data 二次发送）。

    评审 #18：断言收敛到 recognize 闭包内（async function recognize … 到
    function makeAbortError / module.exports 为界），外层注释文字不再计入——
    此前「/additional-data 端点不出现」靠注释恰好无引号「幸免」通过，现按
    函数体范围判定，杜绝注释措辞变化引发误报/漏报。"""
    api_js = (MINI / "utils" / "api.js").read_text(encoding="utf-8")
    m = re.search(r"async function recognize\(.*?(?=\nfunction |\nmodule\.exports)",
                  api_js, flags=re.DOTALL)
    assert m, "recognize 闭包应可定位"
    scope = m.group(0)
    # 轮询：GET /api/v2/analysis-tasks/ + taskId（带斜杠前缀区别于 create）
    assert re.search(r"request\(['\"]/api/v2/analysis-tasks/'\s*\+\s*taskId", scope), \
        "recognize 应轮询 GET /analysis-tasks/{id}"
    assert "TERMINAL_TASK_STATUS" in scope and "status" in scope, \
        "recognize 应用 status + TERMINAL_TASK_STATUS 判终态"
    # 闭包内不得出现 additional-data 端点调用（带引号定界；注释文字不计入）
    assert re.search(r"['\"]/api/v2/analysis-tasks/[^'\"]*additional-data", scope) is None, \
        "recognize 闭包内不得调用 additional-data 端点"
    # create 恰一次（宽松匹配：引号定界 + 允许尾随空白/斜杠）
    create_calls = re.findall(r"request\(\s*['\"]/api/v2/analysis-tasks['\"]\s*,?", scope)
    assert len(create_calls) == 1, f"描述仅随 create 一次，create request 数={len(create_calls)}"
    # 超时兜底显式重试提示
    assert "timeout" in api_js.lower() or "重试" in api_js or "识别超时" in api_js, \
        "超时兜底应有显式提示"


def test_a6_page_navigation_color_and_bg_color_each_page():
    """A6：各页 navigationBarBackgroundColor 与 app.json 一致；背景色 #f5f7f6。"""
    app_win = json.loads(APP_JSON.read_text(encoding="utf-8")).get("window", {})
    for page in EXPECTED_PAGES:
        pj = MINI / page / f"{page.split('/')[-1]}.json"
        if pj.is_file():
            d = json.loads(pj.read_text(encoding="utf-8"))
            # 若页面指定导航色，须与 app.json 一致；背景色须 #f5f7f6
            nbg = d.get("navigationBarBackgroundColor")
            if nbg is not None:
                assert nbg == app_win.get("navigationBarBackgroundColor"), \
                    f"{page} 导航色与 app.json 不一致"
            bg = d.get("backgroundColor")
            if bg is not None:
                # 允许子页设置或留 None（继承 app.json），但不能是其他色
                assert bg in (app_win.get("backgroundColor"), BG_COLOR), \
                    f"{page} 背景色偏离：{bg}"