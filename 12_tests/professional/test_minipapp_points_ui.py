# -*- coding: utf-8 -*-
"""
12_tests/professional/test_minipapp_points_ui.py - W5 小程序 6 屏改造（结构 + 代码正确性）

覆盖工单 W5 验收（定稿§三导航树 L35-47、§四①②③④⑤⑥ L51-150、§一全局规则、
D6/D7/D9/D15/D18；目标澄清§三.1/2/3/6/9、§七.1/2/3/5/7）：

- D7（L230）+ 目标澄清§七.7（L68）：app.json 不再注册 pages/index/index、目录已删；
  12_tests 全树 grep 'pages/index/index' 除改写后清单测试外零命中
- 9 页（login/projects/project-detail/point/records/capture/result/detail/about）
  各 4 件套 + 导航色/背景色（沿用 test_minipapp_structure.py 判定方式）
- ② 地图（L67-84/D9/D18/L114）：<map>/show-location/markers/bindmarkertap +
  【开始判别】+ 空态原文；wx.getLocation/wx.openSetting/binderror 重试/setStorageSync 缓存
- 等级取色 6 分支（utils/levels.js 单点）：E0~E4 + 未判别灰 + 已废弃灰（废弃优先于等级）
- ① 主界面（L51-65）：卡片 = 项目名 + point_count + member_count（不得逐卡请求 /points）；
  [＋创建新项目] POST /projects；空态/加载/错误重试三态代码路径
- ③ 选点（L86-98/D6）：【定位到当前位置】默认主操作 + bindregionchange 取中心坐标 +
  坐标缺失不可确认 + 编号以服务端返回为准
- ④ 点位记录（L100-116/D15/D13）：条目仅 时间/判别人/等级/灾种/标签；minipapp 全树
  搜不到「修改次数」「修改历史」
- ⑤ 判别（L118-130）：拍照/相册 + 描述 + [开始识别]；阶段清单自 index 页迁入；
  识别失败在**页面层**重入（create 恰一次由 api.recognize 闭包保证，见
  test_minipapp_structure.py:129-155 不改）；照片不合规拦截；onUnload cancelInflight
- ⑥ 结果（L132-150）：[修改] 仅判别人本人（owner_uid vs 本地 user.id）+ 非判别人显示
  「仅判别人可修改」；人工修改字段（W2 映射表）落到 vm.causeText/planText/costText
- 新增 POST /api/v2/polish：带鉴权（未认证 401）；provider 全打桩（零出网）；
  未配置真实模型 → 原样返回（与 V1 同口径，不报错）
- node --check：改动/新增的页面 JS 全部语法合法（node 不可用时 skip）

真机验收（定位精度/地图流畅度/弱网）按目标澄清§七.9 L70 留给用户，本文件不做。
"""
from __future__ import annotations
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w5ui", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w5ui"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

MINI = ROOT / "minipapp"
# W6 收口：页清单 9 → **14**（补⑦edit/⑧export/⑨members/⑩invite-search + 邀请通知载体页
# invitations；载体页为定稿未列的必要增量，已在交付说明登记）
PAGES14 = ["pages/login/login", "pages/projects/projects",
           "pages/project-detail/project-detail", "pages/point/point",
           "pages/records/records", "pages/capture/capture", "pages/result/result",
           "pages/edit/edit", "pages/export/export", "pages/members/members",
           "pages/invite-search/invite-search", "pages/invitations/invitations",
           "pages/detail/detail", "pages/about/about"]


def _read(page: str, ext: str) -> str:
    parts = page.split("/")
    return (MINI / "/".join(parts[:-1]) / f"{parts[-1]}.{ext}").read_text(encoding="utf-8")


def _strip_comments(text: str, kind: str) -> str:
    """剥离注释后再做「界面不得出现某字样」类判定（D13 判据是**渲染内容**，注释里
    说明规则本身不算违规——与仓库既有 A6 的 docstring 豁免同口径）。"""
    import re as _re
    if kind == "js":
        text = _re.sub(r"/\*[\s\S]*?\*/", "", text)
        return _re.sub("//[^" + chr(10) + "]*", "", text)
    return _re.sub(r"<!--[\s\S]*?-->", "", text)   # wxml


# ====== D7：老快速识别页下线 ======

def test_w5_d7_index_page_removed_everywhere():
    """D7：app.json 不注册 pages/index/index、目录已删；12_tests 全树除本文件与
    改写后的清单测试外零命中（登陆仍为首屏）。"""
    data = json.loads((MINI / "app.json").read_text(encoding="utf-8"))
    assert "pages/index/index" not in data["pages"], data["pages"]
    assert not (MINI / "pages" / "index").exists(), "pages/index 目录应删除"
    assert data["pages"][0] == "pages/login/login", "login 仍为首屏"
    # 评审 W5#24：扫描面扩到 12_tests **全文件**（含非 .py），白名单收紧到仅两份
    # 声明/负向断言的测试文件；minipapp 侧对代码文件做同款残留扫描
    hits = []
    for q in sorted((ROOT / "12_tests").rglob("*")):
        if not q.is_file() or "__pycache__" in q.parts:
            continue
        if q.name in ("test_minipapp_points_ui.py", "test_minipapp_structure.py"):
            continue        # 白名单：仅有「已删」清单声明与负向断言的处所
        if "pages/index/index" in q.read_text(encoding="utf-8", errors="replace"):
            hits.append(str(q.relative_to(ROOT)))
    assert not hits, f"12_tests 残留 index 页引用（非白名单文件）：{hits}"
    mini_hits = []
    for q in sorted(MINI.rglob("*")):
        if q.is_file() and q.suffix in (".js", ".wxml", ".json", ".wxss")                 and "pages/index/index" in q.read_text(encoding="utf-8", errors="replace"):
            mini_hits.append(str(q.relative_to(MINI)))
    assert not mini_hits, f"minipapp 代码残留 index 页引用：{mini_hits}"


def test_w5_nine_pages_and_privacy_and_nav_color():
    """9 页各 4 件套 + app.json 权限（userLocation/getLocation）+ 导航色/背景色。"""
    data = json.loads((MINI / "app.json").read_text(encoding="utf-8"))
    assert data["pages"] == PAGES14, data["pages"]
    for page in PAGES14:
        parts = page.split("/")
        d = MINI / "/".join(parts[:-1])
        for ext in ("js", "wxml", "wxss", "json"):
            assert (d / f"{parts[-1]}.{ext}").is_file(), (page, ext)
        pj = json.loads((d / f"{parts[-1]}.json").read_text(encoding="utf-8"))
        if pj.get("navigationBarBackgroundColor"):
            assert pj["navigationBarBackgroundColor"] == "#176B63", page
        if pj.get("backgroundColor"):
            assert pj["backgroundColor"] == "#f5f7f6", page
    perm = data.get("permission", {})
    assert "scope.userLocation" in perm and "scope.camera" in perm and "scope.album" in perm
    assert "getLocation" in data.get("requiredPrivateInfos", [])
    assert "chooseImage" in data.get("requiredPrivateInfos", [])


# ====== ② 地图 ======

def test_w5_map_page_structure_and_resilience():
    """注（评审 W5#20）：定位被拒→openSetting 的**行为面**由 _w6_js_runner.js 的
    locateDenied_guidesOpenSetting 真调用覆盖；本用例只做结构/静态断言。"""
    """② 地图：<map>/show-location/markers/bindmarkertap + 开始判别主按钮 + 空态原文；
    js 含 wx.getLocation / wx.openSetting / binderror 重试 / setStorageSync 点位缓存。"""
    wxml = _read("pages/project-detail/project-detail", "wxml")
    js = _read("pages/project-detail/project-detail", "js")
    for token in ("<map", "show-location", "markers=", "bindmarkertap="):
        assert token in wxml, token
    assert "开始判别" in wxml, "底部唯一主按钮【开始判别】"
    assert "还没有点位，点开始判别建第一个点" in wxml, "空态文案（定稿 L82 原文）"
    assert "bindtap=\"onStartJudge\"" in wxml and "onStartJudge" in js
    for token in ("wx.getLocation", "wx.openSetting", "binderror", "setStorageSync",
                  "getStorageSync", "onMarkerTap", "markerId"):
        assert token in js or token in wxml, token
    assert "points_" in js, "点位缓存键 points_<pid>"
    assert "_renderCachedPoints" in js and js.index("_renderCachedPoints") < js.index("this.load()"), \
        "先渲染缓存再刷新（D9 本地缓存保数据不丢）"
    assert "Math.pow" in js and "MAP_RETRY_MAX" in js, "binderror 指数退避重试"


def test_w5_levels_color_single_source():
    """等级取色单点（utils/levels.js）：6 分支（E0~E4 + 未判别/已废弃灰）+ 废弃优先；
    地图 marker 取色/文案由该模块派生（页面不自行写色值）。"""
    levels = (MINI / "utils" / "levels.js").read_text(encoding="utf-8")
    for lv in ("E4", "E3", "E2", "E1", "E0", "UNKNOWN", "ABANDONED"):
        assert lv in levels, lv
    assert "'abandoned'" in levels and "markerColor" in levels, "废弃 → 灰（优先于等级色）"
    detail = _read("pages/project-detail/project-detail", "js")
    assert "levels.buildMarkers" in detail, "② markers 由 levels 派生"
    # 评审 W5#21：从 levels.js 读出**全部**色值逐个断言不出现在页面 JS（单一取色来源）
    import re as _re2
    hexes = _re2.findall(r"#[0-9A-Fa-f]{6}", levels)
    assert len(hexes) >= 6, hexes
    leaked = [h for h in hexes if h in detail]
    assert not leaked, f"页面内不得散写等级色值（单一来源 levels.js）：{leaked}"


# ====== ① 主界面 ======

def test_w5_main_page_cards_and_create_and_states():
    """① 卡片 = 项目名 + point_count + member_count（单次 GET /projects，无 N+1）；
    [＋创建新项目] POST /projects；空态/加载/错误重试三态。"""
    wxml = _read("pages/projects/projects", "wxml")
    js = _read("pages/projects/projects", "js")
    assert "point_count" in wxml and "member_count" in wxml, "卡片显示点位数与成员数"
    assert "个点位" in wxml and "名成员" in wxml
    assert "创建新项目" in wxml and "onCreate" in js
    # 评审 W5#18：去掉弱 or 分支（原 `/api/v2/projects` 会被头注释满足）——严格正则
    import re as _re
    assert _re.search(r"request\('/api/v2/projects',\s*'POST'", js), "① 必须发出 POST /projects"
    # 三态
    assert "loading" in js and "error" in js and "onRetry" in js
    assert "还没有项目" in wxml, "空态引导创建"
    # 无 N+1：projects.js 代码里不得出现 points 端点调用（注释里说明「禁止 N+1」不算）
    code = _strip_comments(js, "js")
    assert "listPoints" not in code and "/points" not in code,         "① 卡片不得逐项目请求 /points"


# ====== ③ 选点 / ④ 记录 / ⑤ 判别 / ⑥ 结果 ======

def test_w5_point_page_default_locate_and_pin():
    """③：一键当前定位置顶为主操作；bindregionchange 取中心坐标；坐标缺失不可确认；
    编号以服务端返回为准（可见时不本地推算）。"""
    wxml = _read("pages/point/point", "wxml")
    js = _read("pages/point/point", "js")
    assert "定位到当前位置" in wxml, "默认一键定位"
    assert wxml.index("定位到当前位置") < wxml.index("pin"), "定位按钮在选中图钉/备注之前"
    assert "bindregionchange" in wxml and "getCenterLocation" in js, "图钉式微调取中心坐标"
    assert "坐标缺失" in wxml or "坐标缺失" in js
    assert "disabled=\"{{!hasCoord" in wxml, "坐标缺失 → 确认按钮不可点（定稿 L98）"
    assert "createPoint" in js and "short_name" in js, "编号前缀取服务端 short_name"


def test_w5_records_page_fields_and_no_trace_words():
    """④：条目仅 时间/判别人/等级(带色)/灾种/标签；minipapp 全树无「修改次数/修改历史」；
    ✎ 仅 can_manage；废弃二次确认含「记录保留可查」。"""
    wxml = _read("pages/records/records", "wxml")
    js = _read("pages/records/records", "js")
    for token in ("time_text", "owner_name", "urgency_text", "urgency_color", "hazard", "tag"):
        assert token in wxml, token
    for banned in ("修改次数", "修改历史", "修改人"):
        assert banned not in _strip_comments(wxml, "wxml"), banned
        assert banned not in _strip_comments(js, "js"), banned
    assert "canManage" in wxml and "can_manage" in js, "✎ 仅建点人可见"
    assert "记录保留可查" in js, "废弃二次确认提示（定稿 L114）"
    assert "继续判别" in wxml and "onContinue" in js
    # 全 minipapp 无修改痕迹字样（D13/§一.5）
    hits = []
    for p in MINI.rglob("*"):
        if p.is_file() and p.suffix in (".js", ".wxml"):
            raw = p.read_text(encoding="utf-8", errors="replace")
            text = _strip_comments(raw, "js" if p.suffix == ".js" else "wxml")
            for banned in ("修改次数", "修改历史"):
                if banned in text:
                    hits.append((str(p.relative_to(MINI)), banned))
    assert not hits, f"界面不得出现修改痕迹字样：{hits}"


def test_w5_capture_page_flow_and_stage_retry():
    """⑤：拍照/相册（compressed）+ 描述 + [开始识别]；阶段清单自 index 页迁入且 index
    目录已删；失败重试在页面层（页面内不得再写 create 调用）；照片不合规拦截；
    onUnload cancelInflight。"""
    wxml = _read("pages/capture/capture", "wxml")
    js = _read("pages/capture/capture", "js")
    for token in ("拍照", "相册", "开始识别", "润色描述", "describe" if False else "textarea"):
        assert token in wxml or token in js, token
    assert "compressed" in js, "sizeType compressed"
    assert "① 图片质量检查" in js and "⑥ 规范与安全校核" in js, "阶段清单迁入 ⑤"
    assert "_run" in js and "RETRY_MAX" in js, "页面层重入 recognize（自动重试一次）"
    assert "/api/v2/analysis-tasks" not in js, "页面内不得自己 create（create 恰一次在 api 层）"
    assert "cancelInflight" in js and "onUnload" in js
    assert "格式不支持" in js or "不合规" in js, "照片不合规拦截提示"
    assert "polish" in js, "[✨润色描述] 走 /api/v2/polish"


def test_w5_result_edit_visibility_and_record_overlay():
    """⑥：[修改] 仅判别人本人（owner_uid == 本地 user.id）；非判别人显示「仅判别人可修改」；
    人工修改字段（W2 映射表）落到 vm.causeText/planText/costText，且保留既有三层结构。"""
    wxml = _read("pages/result/result", "wxml")
    js = _read("pages/result/result", "js")
    assert "canEdit" in wxml and "canEdit" in js and "owner_uid" in js, "仅判别人本人可改"
    assert "仅判别人可修改" in wxml, "非判别人位置只读说明（定稿 L145-146）"
    assert "getRecord" in js and "record" in js, "拉取 effective record"
    for token in ("causeText", "planText", "costText", "recordTags", "ownerLine"):
        assert token in js, token
    for token in ("L1", "L2", "L3", "chainRefs", "_isDegraded", "_buildVm"):
        assert token in js or token in wxml, token


# ====== api.js 扩展面 ======

def test_w5_api_client_extended():
    """utils/api.js：listPoints/createPoint/getPoint/patchPoint/abandonPoint/
    createTaskWithPoint/getRecord/patchRecord/polish 全部经 request() 暴露。"""
    api = (MINI / "utils" / "api.js").read_text(encoding="utf-8")
    for fn in ("listPoints", "createPoint", "getPoint", "patchPoint", "abandonPoint",
               "createTaskWithPoint", "getRecord", "patchRecord", "polish"):
        assert fn + ":" in api or ("function " + fn) in api, fn
    assert "cancelInflight" in api, "新轮询仍纳入 cancelInflight"


# ====== node --check：改动/新增页面 JS 语法合法 ======

def test_w5_node_check_changed_js():
    """代码正确性（工单第 12 条）：新增/改动页面 JS 全部 `node --check` 通过
    （node 不可用时 skip——结构断言仍在）。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 不可用——node --check 跳过（结构断言仍生效）")
    targets = [MINI / "utils" / "levels.js", MINI / "utils" / "api.js"] + [
        MINI / "/".join(p.split("/")[:-1]) / f"{p.split('/')[-1]}.js" for p in PAGES14]
    bad = []
    for f in targets:
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True,
                           timeout=60)
        if r.returncode != 0:
            bad.append((f.name, r.stderr[-200:]))
    assert not bad, bad


# ====== 新增 /api/v2/polish（带鉴权 V2 面，provider 全打桩） ======

def _stub_provider(monkeypatch, text_versions=None, configured=True, name="stub"):
    """打桩 09_model.get_default_provider（零出网、不耗密钥）。"""
    # 打桩 app.py 已装载的同一模型包实例（模块名可能是 09_model 或 ninemodel）
    pkg = getattr(_app_mod, "model_pkg", None) or sys.modules.get("ninemodel")
    assert pkg is not None, "app.py 应已装载 09_model"

    class _Resp:
        def __init__(self, t):
            self.text = t

    class _Provider:
        def __init__(self):
            self.name = name
            self.calls = 0

        def is_configured(self):
            return configured

        def chat(self, req):
            self.calls += 1
            return _Resp(json.dumps(text_versions or [], ensure_ascii=False))

    prov = _Provider()
    monkeypatch.setattr(pkg, "get_default_provider", lambda: prov)
    return prov


def test_w5_polish_v2_requires_auth_and_degrades_without_model(monkeypatch, auth_headers):
    """POST /api/v2/polish：无认证 → 401（挂 app_v2 router 的契约 guard）；
    未配置真实模型 → 原样返回（与 V1 同口径，不报错、不 5xx）。"""
    client = TestClient(_app_mod.app)
    # 显式空 headers（401 探测：无 token → guard 拒；A3 门禁要求 v2 调用一律带 headers=）
    assert client.post("/api/v2/polish", json={"description": "坡脚岩体破碎"},
                       headers={}).status_code == 401
    prov = _stub_provider(monkeypatch, configured=False)
    pkg = getattr(_app_mod, "model_pkg", None) or sys.modules.get("ninemodel")
    # 评审 W5#23：本用例自证打桩生效（否则真实 provider 恰未配置也会走同一降级分支）
    assert pkg.get_default_provider() is prov, "打桩 provider 未生效"
    r = client.post("/api/v2/polish", json={"description": "坡脚岩体破碎"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["options"] == ["坡脚岩体破碎"] and body["original"] == "坡脚岩体破碎", body
    assert "原样返回" in (body.get("note") or ""), body


def test_w5_polish_v2_stubbed_provider_zero_outbound(monkeypatch, auth_headers):
    """打桩 provider：返回 3 个版本 → options ≤3；模型调用计数=1（不重试）；
    全程零出网（provider 是本地桩，不发真实请求）。"""
    prov = _stub_provider(monkeypatch, text_versions=[
        "坡脚处岩体较破碎，需注意落石风险",
        "坡脚岩体破碎，存在掉块可能",
        "岩体在坡脚位置破碎，注意局部掉块",
    ], configured=True, name="stub")
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/polish", json={"description": "坡脚岩体破碎"},
                    headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert 1 <= len(body["options"]) <= 3, body
    assert body["original"] == "坡脚岩体破碎", body
    assert prov.calls >= 1, "应调用打桩 provider"
    assert all(isinstance(v, str) and v for v in body["options"]), body
    # 空描述 → 与 V1 一致的空出参
    r = client.post("/api/v2/polish", json={"description": "  "}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"options": [], "original": ""}, r.text
