# -*- coding: utf-8 -*-
"""
12_tests/professional/test_minipapp_w6_pages.py - W6 其余 4 屏 + 邀请通知载体页 结构/边界

W6 新增 5 页（edit/export/members/invite-search/invitations）的**结构性边界**补齐：
_w6_js_runner.js 已做函数级行为断言（70 项，含红点/创建者可见性/筛选拼装/下载失败/
接受拒绝分支），本文件补静态结构面——页面文件本身的输入字段、渲染条件、调用面与
「不复制列清单 / 不渲染手机号」等硬口径：

- ⑦ edit（定稿§四⑦ L152-166、§七 L255）：onLoad 复核 owner_uid==本地 user.id，
  非本人弹窗返回；保存只发 7 个白名单字段（不含 owner_uid/created_at）；wxml 无
  时间/判别人输入项，仅只读说明；标签上限 20 字/10 个
- ⑧ export（§四⑧ L168-181/D16）：wxml 四筛选 + 命中条数 + [导出 Excel]；js 含
  wx.downloadFile（带 Bearer 头）→ wx.openDocument（fileType 'xlsx'、showMenu 可转发）、
  失败 toast/modal 与重试；**页面不复制 13 列清单**（列定义以后端 W3 常量为单一来源）
- ⑨ members（L183-195）：include_pending=1；isCreator 由 my_role 派生；[移除] 仅在
  isCreator 且目标非 owner 时渲染；[＋邀请成员] 仅 isCreator；待接受区块渲染
- ⑩ invite-search（L197-218/D17）：状态三态文案；canInvite=member_status==='invitable'
  才渲染 [邀请]；**页面全源无 phone 渲染路径**；L215 原文引导文案逐字在位；部门下拉
- 邀请通知载体页（L217/§七 L258）：数据取 GET /invitations?status=pending；行渲染
  项目名/邀请人/时间；接受/拒绝调 POST /invitations/{iid}/accept|reject 且成功后该项
  从列表移除；①projects 红点 pendingCount>0 才渲染并跳该页（app.json 已注册）

零出网：纯源码断言（注释剥离后判定），无 HTTP、无模型调用。
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
MINI = ROOT / "minipapp"

EXPORT_COLUMNS = ['点位编号', '备注名', '经纬度', '点位状态', '判别人', '判别时间',
                  '标签', '紧急等级', '灾种', '专业描述', '成因要点', '治理方案要点',
                  '造价暂估']


def _read(page: str, ext: str) -> str:
    parts = page.split("/")
    return (MINI / "/".join(parts[:-1]) / f"{parts[-1]}.{ext}").read_text(encoding="utf-8")


def _strip_comments(text: str, kind: str) -> str:
    if kind == "js":
        text = re.sub(r"/\*[\s\S]*?\*/", "", text)
        return re.sub("//[^" + chr(10) + "]*", "", text)
    return re.sub(r"<!--[\s\S]*?-->", "", text)


# ====== ⑦ edit ======

def test_w6_edit_author_gate_and_whitelist_fields():
    """⑦：onLoad 复核 owner_uid==本地 user.id（非本人弹窗返回）；保存只带 7 个白名单
    字段；wxml 无时间/判别人输入项；标签上限 20 字/10 个。"""
    js = _read("pages/edit/edit", "js")
    wxml = _read("pages/edit/edit", "wxml")
    assert re.search(r"const ownerUid = Number\(\(r && r\.owner_uid\) \|\| 0\)", js)
    assert re.search(r"if \(!me \|\| !ownerUid \|\| me !== ownerUid\)", js), "仅判别人本人"
    assert "仅判别人可修改本条记录。" in js and "navigateBack" in js, "非本人弹窗返回"
    assert re.search(r"wx\.getStorageSync\('user'\)", js), "本地身份源"
    # 保存白名单：恰 7 字段
    m = re.search(r"api\.patchRecord\(this\.taskId,\s*\{(.*?)\}\)", js, flags=re.DOTALL)
    assert m, "patchRecord 调用未定位"
    keys = set(re.findall(r"(\w+):", m.group(1)))
    assert keys == {"tags", "urgency", "hazard", "description", "cause_summary",
                    "plan_summary", "cost_digest"}, keys
    code = _strip_comments(js, "js")
    save_body = m.group(1)
    assert "owner_uid" not in save_body and "created_at" not in save_body, \
        "固有属性不随保存提交（保存体只有白名单 7 字段）"
    assert "created_at" not in code, "编辑页代码不触碰创建时间"
    # wxml：无时间/判别人输入项，只有只读说明
    assert "created_at" not in wxml and "owner_uid" not in wxml, wxml
    assert "时间与判别人是记录的固有属性，不可修改" in wxml
    assert "保存并生效" in wxml
    assert 'maxlength="20"' in wxml and re.search(r"raw\.length > 20", js)
    assert re.search(r"tags\.length >= 10", js)


# ====== ⑧ export ======

def test_w6_export_page_filters_download_and_no_column_copy():
    """⑧：四筛选 + 命中条数 + [导出 Excel]；downloadFile 带 Bearer → openDocument
    fileType 'xlsx'/showMenu；HTTP 非 200 与下载/打开失败均有提示；页面不复制 13 列清单。"""
    js = _read("pages/export/export", "js")
    wxml = _read("pages/export/export", "wxml")
    for label in ("点位", "判别人", "标签", "时间"):
        assert f">{label}<" in wxml, label
    assert "符合条件：{{total}} 条记录" in wxml and "导出 Excel" in wxml
    assert re.search(r'bindtap="onExport"', wxml) and "onExport" in js
    assert re.search(r"api\.listRecords\(", js) and re.search(r"'/records'|listRecords", js)
    assert re.search(r"exportUrl\(", js), "导出 URL 由 api 层按同一筛选拼装"
    assert re.search(r"wx\.downloadFile\(", js) and "api.authHeader()" in js, "下载带 Bearer"
    assert re.search(r"wx\.openDocument\(", js)
    assert re.search(r"fileType:\s*'xlsx'", js) and re.search(r"showMenu:\s*true", js)
    assert "导出失败" in js and "打开失败" in js and "重试" in js
    assert re.search(r"if \(res\.statusCode !== 200\)", js)
    # 列清单单一来源：页面代码（注释剥离；注释里说明「以后端常量为单一来源」不算违规）
    # 不得出现 W3 常量的特征列名（'标签' 本身是筛选项，故只查只可能来自列清单的特征项）
    for text in (_strip_comments(js, "js"), _strip_comments(wxml, "wxml")):
        for col in ("点位编号", "经纬度", "判别时间", "紧急等级", "专业描述", "成因要点",
                    "治理方案要点", "造价暂估", "EXPORT_COLUMNS"):
            assert col not in text, col


# ====== ⑨ members ======

def test_w6_members_page_creator_gates_and_pending():
    """⑨：include_pending=1 同批取待接受；isCreator 由 my_role 派生；[移除] 仅
    isCreator 且目标非 owner 渲染；[＋邀请成员] 仅 isCreator；待接受区块与身份标注渲染。"""
    js = _read("pages/members/members", "js")
    wxml = _read("pages/members/members", "wxml")
    assert re.search(r"api\.listMembers\(this\.pid, true\)", js), "include_pending=1"
    assert re.search(r"role === 'owner' \|\| role === 'admin'", js), "isCreator 派生"
    assert re.search(r'wx:if="\{\{isCreator && item\.role !== \'owner\'\}\}"', wxml), \
        "移除按钮仅创建者且非 owner 行"
    assert re.search(r'bindtap="onRemove"', wxml) and re.search(r"api\.removeMember\(", js)
    assert re.search(r"wx:if=\"\{\{isCreator\}\}\"", wxml), "邀请入口仅创建者"
    assert re.search(r"navigateTo\(\{ url: '/pages/invite-search/invite-search\?pid='", js)
    assert "待接受" in wxml and re.search(r"item\.role_label", wxml)
    assert "记录保留" in js, "移除确认文案说明记录保留"


# ====== ⑩ invite-search ======

def test_w6_invite_search_status_gate_no_phone_and_guidance():
    """⑩：三态文案 + [邀请] 仅 invitable 渲染；部门下拉；页面全源（注释剥离）无
    手机号渲染路径；L215 原文引导文案逐字在位。"""
    js = _read("pages/invite-search/invite-search", "js")
    wxml = _read("pages/invite-search/invite-search", "wxml")
    assert re.search(r"STATUS_TEXT = \{ joined: '已加入', invited_pending: '待接受',"
                     r" invitable: '可邀请' \}", js), "三态文案"
    assert re.search(r"canInvite: u\.member_status === 'invitable'", js), "仅可邀请者渲染"
    assert re.search(r'wx:if="\{\{item\.canInvite\}\}"', wxml)
    assert re.search(r"api\.searchUsers\(q, dept === '全部' \? '' : dept, this\.pid\)", js)
    assert re.search(r"api\.listDepartments\(pid\)", js) and "<picker" in wxml
    assert re.search(r"api\.createInvitation\(self\.pid, uid\)", js)
    # 不渲染手机号（L213/决策 #23）：代码（注释剥离——注释说明规则本身不算违规）
    # 无 phone/手机 渲染路径
    for text in (_strip_comments(js, "js"), _strip_comments(wxml, "wxml")):
        assert "phone" not in text.lower(), "结果项不得含手机号"
        assert "手机" not in text, "结果项不得含手机号"
    # L215 原文引导
    assert "确认对方已注册并通过管理员审核；否则请对方先在网页版注册。" in wxml
    # 渲染字段：姓名 + 部门/单位 + 账号 + 状态
    for token in ("item.display_name", "item.department", "item.username",
                  "item.status_text"):
        assert token in wxml, token


# ====== 邀请通知载体页 + ① 红点接线 ======

def test_w6_invitations_page_and_projects_red_dot_wiring():
    """载体页：GET /invitations?status=pending；行 = 项目名/邀请人/时间；接受/拒绝走
    POST /invitations/{iid}/accept|reject 且成功后该项移除；① 红点 pendingCount>0 才渲染
    并跳该页；app.json 已注册（非死文案）。"""
    inv_js = _read("pages/invitations/invitations", "js")
    inv_wxml = _read("pages/invitations/invitations", "wxml")
    proj_js = _read("pages/projects/projects", "js")
    proj_wxml = _read("pages/projects/projects", "wxml")
    app = json.loads((MINI / "app.json").read_text(encoding="utf-8"))
    assert re.search(r"api\.listMyInvitations\('pending'\)", inv_js), "红点同源数据"
    for token in ("project_name", "inviter_name", "invited_at"):
        assert token in inv_wxml, token
    assert re.search(r"api\.respondInvitation\(iid, accept\)", inv_js)
    assert re.search(r'bindtap="onAccept"', inv_wxml) and re.search(r'bindtap="onReject"',
                                                                    inv_wxml)
    assert re.search(r"data-iid=\"\{\{item\.id\}\}\"", inv_wxml)
    assert re.search(r"filter\(\(x\) => x\.id !== iid\)", inv_js), "处理后该项移除"
    # ① 红点与导航
    assert re.search(r'wx:if="\{\{pendingCount > 0\}\}"', proj_wxml), "仅有待处理才亮红点"
    assert re.search(r'bindtap="onInvitations"', proj_wxml)
    assert re.search(r"navigateTo\(\{ url: '/pages/invitations/invitations' \}\)", proj_js)
    assert re.search(r"listMyInvitations\('pending'\)", proj_js)
    assert "pendingCount" in proj_js
    assert "pages/invitations/invitations" in app["pages"], "载体页已注册（非死文案）"
    # 评审 W6#26：该入口文案与落点一致（原「我的」→ 邀请列表语义错位）
    assert "邀请通知" in proj_wxml
    assert re.search(r"<text class=\"subtitle\">邀请通知</text>", proj_wxml)
    # 评审 W6#31：① 不持有 recognize/image-refs，不得调全局单例 cancelInflight
    # （注释里说明该规则本身不算违规——与 points_ui 的剥注释口径一致）
    assert "cancelInflight" not in _strip_comments(proj_js, "js"), "① 不得取消他人的在途识别"


# ====== 评审 W6 32 条：静态口径补强 ======

def test_w6_review_edit_unknown_urgency_and_load_error():
    """评审 W6#1/#20：effective_record 的 urgency 允许为空（旧 schema/占位报告）——
    picker 首位「未判别」占位（不得静默折叠成 E0），保存体不提交 urgency（= 不改等级）；
    评审 W6#5：拉取失败渲染错误 + 重试（不停在「加载中…」）。"""
    js = _read("pages/edit/edit", "js")
    wxml = _read("pages/edit/edit", "wxml")
    assert "UNSET_LABEL = '未判别'" in js
    assert re.search(r"levelOptions: \(known \? \[\] : \[UNSET_LABEL\]\)", js), "占位仅未判别态"
    assert re.search(r"levelOffset: known \? 0 : 1", js)
    assert re.search(r"_pickedLevel\(\)\s*\{(.*?)return \(i >= 0 && i < LEVELS\.length\) \? LEVELS\[i\] : undefined",
                     js, flags=re.DOTALL), "未判别 → undefined（不落 E0）"
    assert re.search(r"urgency: this\._pickedLevel\(\),", js)
    # api 层剔除 undefined 键（后端「不提交 urgency = 不改等级」）
    api_js = _read("utils/api", "js")
    assert re.search(r"if \(p\[k\] !== undefined\) body\[k\] = p\[k\]", api_js)
    assert re.search(r"urgency_invalid|不提交 urgency", api_js + js), "注释登记后端语义"
    # 三态：loadError + 重试
    assert "loadError" in js and "onRetry" in js
    assert re.search(r'wx:if="\{\{loadError\}\}"', wxml) and "重试" in wxml
    assert "加载中…" in wxml


def test_w6_review_export_server_day_custom_dates_and_401():
    """评审 W6#3/#24：本月/近7天以 server_today 为基准（设备时钟不参与，timeReady 前禁用）；
    W6#4：选「自定义」不清空已选起止；W6#7/#28：downloadFile 401 走 api.handleUnauthorized、
    404/其他状态码分支文案；W6#25：筛选项加载失败可见可重试；W6#27：默认「本月」、去掉冗余刷新。"""
    js = _read("pages/export/export", "js")
    wxml = _read("pages/export/export", "wxml")
    assert "server_today" in js and "serverToday" in js, "服务端日历日为唯一基准"
    assert "new Date()" not in js, "不得再用设备时钟算本月/近7天"
    assert re.search(r"timeIndex: 1,", js) and "timeReady" in js
    assert re.search(r'disabled="\{\{!timeReady\}\}"', wxml)
    assert re.search(r"if \(idx === 3\)", js) and "customHint" in wxml, "自定义不清空起止"
    assert "handleUnauthorized" in js, "401 复用 api 层统一清理"
    assert re.search(r"res\.statusCode === 401", js) and re.search(r"res\.statusCode === 404", js)
    assert "onOptionsRetry" in js and re.search(r'wx:if="\{\{optionsError\}\}"', wxml)
    # 冗余「刷新」按钮已去（错误态才给重试）
    assert "onRetry" in js
    assert re.search(r'wx:elif="\{\{error\}\}"[\s\S]{0,300}?bindtap="onRetry"', wxml)
    assert 'bindtap="onRetry">刷新' not in wxml
    # 命中条数卡片不再常驻第二按钮
    assert not re.search(r"</block>\s*<button[^>]*bindtap=\"onRetry\"", wxml)


def test_w6_review_invite_search_has_more_errors_and_no_noise_toast():
    """评审 W6#2/#18/#22：读 has_more 并在列表尾提示（api 层显式 limit=20）；
    W6#6/#23：错误按机器码映射中文（429 → 搜索过于频繁），不渲染响应体 JSON；
    W6#25：部门下拉加载失败可见可重试；W6#30：空关键词切部门不弹噪音 toast。"""
    js = _read("pages/invite-search/invite-search", "js")
    wxml = _read("pages/invite-search/invite-search", "wxml")
    api_js = _read("utils/api", "js")
    assert re.search(r"hasMore: !!\(r && r\.has_more\)", js), "has_more 真读入"
    assert re.search(r'wx:if="\{\{hasMore\}\}"', wxml) and "仅显示前 20 条" in wxml
    assert re.search(r"limit: 20", api_js), "search 显式 limit=20（后端上限）"
    assert "friendlyError" in js and "search_rate_limit" in api_js
    assert re.search(r"deptError", js) and re.search(r'wx:if="\{\{deptError\}\}"', wxml)
    assert re.search(r"onDeptChange\(e\) \{\s*this\.setData\(\{ deptIndex", js)
    assert re.search(r"if \(String\(this\.data\.q \|\| ''\)\.trim\(\)\) this\.search\(\)", js), \
        "空关键词切部门不触发搜索/不弹 toast"
    # 错误渲染不再直出响应体文本（页面层统一走 friendlyError）
    assert "e && e.message" not in _strip_comments(js, "js")


def test_w6_review_members_admin_superset_registered_and_no_dead_branch():
    """评审 W6#8/#29：跨 owner/admin 的超集**显式登记**（指出与定稿 L30 的差异）；
    W6#10：删除不可达的「已停用」分支（members 接口只返回 active 行）。"""
    js = _read("pages/members/members", "js")
    wxml = _read("pages/members/members", "wxml")
    assert re.search(r"role === 'owner' \|\| role === 'admin'", js)
    assert "已登记偏离" in js and "L30" in js, "偏离登记（定稿 L30 vs 决策 #50 超集）"
    assert "决策 #50" in js
    wxml_code = _strip_comments(wxml, "wxml")   # 注释里说明「不再渲染该分支」不算违规
    assert "已停用" not in wxml_code, "死分支已删"
    assert "disabled" not in wxml_code and "rejected" not in wxml_code, "不可达状态判定已删"


def test_w6_review_invitations_truncation_hint_and_result_edit_entry():
    """评审 W6#22：⑪ 按出参 total 提示分页截断（api 层 limit=50）；
    评审 W6#16：⑥→⑦ 入口（result.wxml canEdit+onEdit / result.js 带 task_id 的 navigateTo）。"""
    inv_js = _read("pages/invitations/invitations", "js")
    inv_wxml = _read("pages/invitations/invitations", "wxml")
    api_js = _read("utils/api", "js")
    assert "hiddenCount" in inv_js and re.search(r'wx:if="\{\{hiddenCount\}\}"', inv_wxml)
    assert re.search(r"limit: 50", api_js), "⑪ 显式 limit=50（后端缺省 20）"
    res_js = _read("pages/result/result", "js")
    res_wxml = _read("pages/result/result", "wxml")
    assert re.search(r'wx:if="\{\{canEdit\}\}"', res_wxml) and 'bindtap="onEdit"' in res_wxml
    assert re.search(r"navigateTo\(\{ url: '/pages/edit/edit\?task_id=' \+ this\.taskId \}\)", res_js)


def test_w6_review_literal_grep_for_trace_words_is_clean():
    """评审 W6#11/#17/#21：验收原文「全 minipapp grep 不到『修改次数』『修改历史』」
    按**字面**成立（此前仅剥注释后成立，注释里仍有字样）——两条口径合一，避免复核打架。"""
    hits = []
    for p in sorted(MINI.rglob("*")):
        if p.is_file() and p.suffix in (".js", ".wxml", ".wxss", ".json", ".md"):
            text = p.read_text(encoding="utf-8", errors="replace")
            for banned in ("修改次数", "修改历史"):
                if banned in text:
                    hits.append((str(p.relative_to(MINI)), banned))
    assert not hits, f"字面 grep 仍命中留痕字样：{hits}"
