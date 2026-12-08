# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_g3_result_photos_static.py - G3 ⑥现场照片区块 静态结构断言

与既有 ⑥ 结构测试（test_w3_capture_result_edit_structure.py / test_w3_capture_structure.py）
互补：本文件零浏览器、零出网，读静态文件即判定，锁定 G3 五个面：

- 照片区块在位：判别人/标签卡（res-meta）上方 res-photos 卡，card__label「现场照片」、
  resPhotosBody 容器、box_render 内调用 loadPhotos
- 真实链路：GET image-refs 拿 refs（app_v2.py:390-401）→ GET /api/v2/uploads/
  {upload_dir}/{stored_as} 带 Bearer 原生 fetch + res.blob()（app_v2.py:369-387，
  FileResponse 仅 image/jpeg|png）→ URL.createObjectURL 挂 img；卸载 revokeObjectURL
- 红线（严禁伪装/猜测）：<img src> 直连 /api/v2/uploads 不存在（/api/v2 全挂 _auth_v2
  strict 只认 Authorization 头）；不用内容哈希拼文件名（ext 不可推得，app_v2.py:192-200，
  全文件无 image_hashes 字样）；fetchPhoto 不走 __ghz.api（强制 r.json() 对 image/* 必抛）
- 降级口径（如实不伪装）：refs 空 →「（本记录未存照片）」；refs 失败 →「照片加载失败：」
  + 重试按钮；单图失败 → 该格「图N 加载失败」占位可重试、不清空整卡；401 清 token 回
  /login（v2_export.js:327-334 同口径）；refs 请求与任务请求解耦（loadPhotos 自带
  catch + photoSeq 过期响应丢弃，一个 404 不吞整个⑥）
- 版本联动：index.html v2_result.js?v=9（G3 收口删冗余返回按钮 bump）、SW ASSETS
  逐字同步、CACHE geohazard-v59（20261118 分支C 排版/触控地板 bump；历史保留）
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== 照片区块在位与位置 ======

def test_photo_section_rendered_above_meta_card():
    res = _read("v2_result.js")
    box = _fn_body(res, "function box_render(pid, taskId, task, h, mine, abandoned) {")
    # 区块本体：现场照片卡 + 异步回填容器 + 占位
    assert '<div class="card res-photos"><div class="card__label">现场照片</div>' in box
    assert '<div id="resPhotosBody">' in box
    assert "照片加载中…" in box
    # 位置：判别人/标签卡（res-meta）上方（⑥是④回看唯一入口，照片先于判别元信息）
    assert box.index("res-photos") < box.index("res-meta"), "照片区块应在判别人/标签卡上方"
    # 加载接线：box_render 内调用 loadPhotos（refs 独立请求）
    assert "loadPhotos(taskId);" in box


# ====== 真实链路：image-refs → uploads blob ======

def test_photo_chain_refs_then_bearer_blob():
    res = _read("v2_result.js")
    lp = _fn_body(res, "function loadPhotos(taskId) {")
    # 第 1 步：GET /api/v2/analysis-tasks/{task_id}/image-refs（app_v2.py:390-401，
    # 出参 {task_id, refs:[{upload_dir, stored_as, image_hash}]}）
    assert "callApi('/api/v2/analysis-tasks/' + taskId + '/image-refs'" in lp
    assert "(data && data.refs) || []" in lp
    cell = _fn_body(res, "function loadPhotoCell(cell, ref, n) {")
    # 第 2 步：GET /api/v2/uploads/{upload_dir}/{stored_as}（app_v2.py:369-387）
    assert "'/api/v2/uploads/' + ref.upload_dir + '/' + ref.stored_as" in cell
    fp = _fn_body(res, "function fetchPhoto(path, timeoutMs) {")
    # 鉴权口径：原生 fetch + Bearer 头（strict 只认 Authorization，无头 401）
    assert "fetch(base + path," in fp
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in fp
    # 二进制：blob → createObjectURL → img.src；统一登记卸载
    assert "return res.blob();" in fp
    assert "var url = URL.createObjectURL(blob);" in cell
    assert "photoUrls.push(url);" in cell
    assert "img.src" not in cell or '<img src="\' + url' in cell  # src 用 blob url，非直连
    rp = _fn_body(res, "function revokePhotoUrls() {")
    assert "URL.revokeObjectURL(u)" in rp
    # 资源释放接线：renderResult 重进入先释放（防泄漏）
    rr = _fn_body(res, "function renderResult(main, pid, taskId) {")
    assert "closePhotoViewer(); revokePhotoUrls();" in rr


def test_no_direct_img_src_and_no_hash_filename_guessing():
    res = _read("v2_result.js")
    # 红线 1：严禁 <img src> 直连 /api/v2/uploads（无头 401，blob 才带 Bearer）
    assert 'src="/api/v2' not in res, "不得用 <img src> 直连受鉴权保护的 /api/v2 端点"
    # 红线 2：不从内容哈希拼文件名——ext 不可由哈希推得（app_v2.py:192-200），
    # 唯一合法来源是 image-refs 出参（全文件不出现任务出参的哈希数组字段名）
    assert "image_hashes" not in res
    # 红线 3：fetchPhoto 不走 __ghz.api / callApi（app.js api() 强制 r.json()，image/* 必抛）
    fp = _fn_body(res, "function fetchPhoto(path, timeoutMs) {")
    assert "callApi" not in fp and "__ghz.api" not in fp


def test_grid_and_click_to_zoom():
    res = _read("v2_result.js")
    grid = _fn_body(res, "function drawPhotoGrid(body, refs) {")
    # 缩略图网格：styles.css 既有 .thumbs/.thumb 族（未新增 CSS，styles.css 零改动）
    assert "class=\"thumbs\"" in grid
    cell = _fn_body(res, "function mkPhotoCell(ref, n) {")
    assert "cell.className = 'thumb';" in cell
    assert "thumb__idx" in res and "thumb__ph" in res
    # 点击放大：页内遮罩层（弹窗拦截/会话影响更稳），点击关闭 + Esc + 切路由关闭
    load_cell = _fn_body(res, "function loadPhotoCell(cell, ref, n) {")
    assert "img.onclick = function () { openPhotoViewer(url, n); };" in load_cell
    ov = _fn_body(res, "function openPhotoViewer(url, n) {")
    assert "ov.setAttribute('role', 'dialog');" in ov
    assert "document.body.appendChild(ov);" in ov
    assert res.count("addEventListener('hashchange'") == 1
    assert "if (ev.key === 'Escape') closePhotoViewer();" in _fn_body(res, "function viewerKeyClose(ev) {")
    assert "document.removeEventListener('keydown', viewerKeyClose);" in _fn_body(res, "function closePhotoViewer() {")


# ====== 降级口径：如实显示，不伪装 ======

def test_empty_and_failure_fallback_texts():
    res = _read("v2_result.js")
    lp = _fn_body(res, "function loadPhotos(taskId) {")
    # refs 为空：如实显示无照片（沿用 record_routes.py:1015 / app.js:942 口径字样）
    assert "（本记录未存照片）" in lp
    # refs 加载失败：区块级「照片加载失败」+ 可重试（不伪装成无照片）
    assert "照片加载失败：" in lp
    assert 'id="resPhotosRetry"' in lp
    cell = _fn_body(res, "function loadPhotoCell(cell, ref, n) {")
    fail = _fn_body(res, "function photoCellFail(cell, ref, n) {")
    # 单图失败：该格「图N 加载失败」占位 + 点击重试；只影响该格不清空整卡
    assert "photoCellFail(cell, ref, n);" in cell
    assert "图' + n + ' 加载失败" in fail
    assert 'role="button" tabindex="0"' in fail
    assert "loadPhotoCell(cell, ref, n);" in fail
    # 401：清 token 回 /login（v2_export.js fetchBlob 同口径）
    se = _fn_body(res, "function photoSessionExpired() {")
    assert "localStorage.removeItem('ghz_token')" in se
    assert "window.__ghzToken = '';" in se
    assert "location.href = '/login';" in se
    assert "if (Number(e && e.status) === 401) { photoSessionExpired(); return; }" in lp
    assert "if (Number(e && e.status) === 401) { photoSessionExpired(); return; }" in cell


def test_refs_request_decoupled_with_own_catch_and_seq_guard():
    res = _read("v2_result.js")
    lp = _fn_body(res, "function loadPhotos(taskId) {")
    # 解耦：refs 自带 .catch（任务请求在 renderResult 已有 catch——一条 404 不吞整个⑥）
    assert ".catch(function (e) {" in lp
    # 竞态守卫：photoSeq 序号 + resPhotosBody 元素比对，过期响应丢弃
    assert "var seq = ++photoSeq;" in lp
    assert lp.count("seq !== photoSeq || $('resPhotosBody') !== body") == 2
    # 单图悬挂守卫：重渲染/重试后旧响应不渲染
    cell = _fn_body(res, "function loadPhotoCell(cell, ref, n) {")
    assert "if (!cell.parentNode) return;" in cell


# ====== 版本联动（G3 照片 v5/v41 → G3 收口 v6 → G4 收敛 CACHE v42） ======

def test_version_pins_bumped_for_g3():
    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    assert 'v2_result.js?v=9' in html, "index.html 应 bump v2_result.js?v=9（G3 收口删冗余返回按钮）"
    assert "'/static/v2_result.js?v=9'" in sw, "SW ASSETS 应逐字同步 v2_result v6"
    # 20261118 分支C·断言翻转登记：CACHE v48→v49（styles v41→42）为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    assert "const CACHE = 'geohazard-v59';" in sw, "CACHE 应 bump 到 v49（20261118 分支C·UX：顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 42→44）"
    assert "v43：G1 ⑧批量操作 RCA 修复" in sw, "v43 应登记本轮 RCA 修复"
    assert "v44：查询中心底部动作组改随文卡片" in sw
    assert "v42：G3 ⑥结果页删除冗余底部" in sw, "v42 的 G3 历史应保留"
    assert "v46：" in sw and "UX 触控热区" in sw, "注释链应前进到 v46（20261117 UX 触控热区）"
    assert "v60：" not in sw, "不得残留更晚的中间态（20261208 Stage 6 终审登记：v59 为 Stage 6 终审实机修复 bump（v3_result_enhance js v2——annotations 契约归一化/复核人 None 兜底/留痕卡去重/隐藏显示按钮；v3_stage6_routes 复核人姓名修复）合法 bump，哨兵顺延到 v60；上一轮 v58 为 Stage 6 过程透明流+图文联动 bump）"
    assert "v41：G3 ⑥现场照片区块" in sw, "CACHE 注释链应保留已发布 v41 照片改动"
    assert "v40：" in sw, "注释链保留 v40 记录（不删旧）"
