// 14_miniapp/static/v2_result.js — W3：⑥结果页 screen-result（定稿 L132-149、D1/D13/D14）
// 数据源：GET /api/v2/analysis-tasks/{task_id}（出参含 professional_report=analyze 原生
// output，与 buildResultHtml 的 output.* 消费面同构、无双重包裹；record=effective 7 字段；
// owner_name/point 摘要）。折叠边界（工单 spec）：结论速览常显；「关键依据」=地质条件+
// 成因分析+现场观察、「完整报告」=治理方案，两个 details 默认收起；造价卡与规范来源
// 不入折叠保持常显（金额第一视觉重点的既有产品口径 + 既有前端测试以 inner_text 断言
// 其可见，移入折叠会打破 8 文件全绿约束——取舍已登记）。
// 修改按钮仅判别人本人可见（owner_uid===CURRENT.id，前端隐藏 + 后端 403 双保险）。
// G3 现场照片：判别人/标签卡上方新增照片区块。取数链路（app_v2.py:390-401 → :369-387）：
// GET image-refs 拿 {refs:[{upload_dir,stored_as}]} → GET /api/v2/uploads/… 带 Bearer
// fetch + blob → URL.createObjectURL 挂 img。<img src> 直连不可行（/api/v2 全挂
// _auth_v2，strict 只认 Authorization 头，无头 401）；不从内容哈希拼文件名（ext 不可
// 推得，app_v2.py:192-200）。refs 请求与任务请求解耦（各自 catch，refs 失败只降级
// 照片区块不吞整个⑥）；无照片/单图失败如实降级，不伪装。
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  function esc(s) { return (window.__ghz && window.__ghz.esc || function (x) { return String(x == null ? '' : x); })(s); }
  function toast(m) { if (window.__ghz && window.__ghz.toast) window.__ghz.toast(m); }
  function callApi(path, opts, timeoutMs) { return (window.__ghz && window.__ghz.api)(path, opts, timeoutMs); }
  function go(r) {
    if (window.__ghzNav && window.__ghzNav.go) { window.__ghzNav.go(r); return; }
    try { location.hash = '#' + r; } catch (e) {}
  }

  // G3：现场照片资源登记——blob URL 卸载时统一 revoke，放大层 body 挂载、
  // 重进入/切路由时关闭（防泄漏与跨屏残留）
  var photoUrls = [];
  var photoSeq = 0;   // refs 请求序号：重试/重渲染后旧响应丢弃，防双写竞态
  var viewerEl = null;
  function revokePhotoUrls() {
    photoUrls.forEach(function (u) { try { URL.revokeObjectURL(u); } catch (e) {} });
    photoUrls = [];
  }
  // 导航走 location.hash（__ghzNav 未定义，v2_ui.js:19-22 兜底）——切屏必触发
  // hashchange，放大层在此关闭，避免遮罩残留在其他屏上
  window.addEventListener('hashchange', function () { closePhotoViewer(); });

  function renderResult(main, pid, taskId) {
    pid = String(pid); taskId = String(taskId);
    closePhotoViewer(); revokePhotoUrls();   // G3：重进入先释放上一轮照片资源
    main.innerHTML = '<div id="resBox"><div class="loading"><div class="spinner"></div>'
      + '<div>正在加载识别结果…</div></div></div>';
    callApi('/api/v2/analysis-tasks/' + taskId, {}, 20000).then(function (task) {
      if (!$('resBox')) return;   // 悬挂回调守卫：切屏后响应到达不渲染
      draw(pid, taskId, task || {});
    }).catch(function (e) {
      var box = $('resBox');
      if (!box) return;
      box.innerHTML = '<div class="card"><div class="err-box">结果加载失败：' + esc(String(e.message || e)) + '</div>'
        + '<button type="button" class="btn btn--primary" id="resRetry" style="margin-top:12px">重试</button></div>';
      var rb = $('resRetry');
      if (rb) rb.onclick = function () { renderResult(main, pid, taskId); };
    });
  }

  function draw(pid, taskId, task) {
    var pr = task.professional_report || {};
    var point = task.point || {};
    var me = window.__ghzCurrentUser ? window.__ghzCurrentUser() : null;
    var mine = !!(me && me.id != null && Number(task.owner_uid) === Number(me.id));
    var abandoned = point.status === 'abandoned';

    // 是否已有识别结果：没有结果时标题栏不放「修改」「再次识别」——没有内容可改，
    // 重新识别由页面上的主按钮承担（与下方无报告分支同一口径）。
    var hasReport = !!(pr && (pr.emergency_screening || pr.hazard_type));

    var title = (point.code || '识别结果') + (point.note_name ? ' ' + point.note_name : '');
    var h = '<div class="map-topbar"><button type="button" class="map-back" id="resBack" aria-label="返回点位">←</button>'
      + '<span class="map-topbar__name">结果 · ' + esc(title) + (abandoned ? '（点位已废弃）' : '') + '</span>'
      + '<span class="map-topbar__ops">' + resTopOps(mine, abandoned, hasReport) + '</span></div>';

    // 空报告占位（W3 评审）：未出结果的任务不得按默认骨架渲染「E1 一般关注」
    // 速览——明示占位，不伪装成判别结论。
    // 20261213 审查：此前对已失败的任务也写「识别完成后再查看结果」，与事实相反。
    // 现按状态分别说明；失败的记录直接给出可执行的主操作「重新识别」。
    if (!pr || (!pr.emergency_screening && !pr.hazard_type)) {
      var st = String(task.status || '').toUpperCase();
      var fail = task.failure || {};
      var failDetail = String(fail.detail || '');
      var why = '';
      // 给出用户能理解、且知道下一步能解决的原因；不外露模型接口的原始报错
      if (fail.code === 402 || failDetail.indexOf('insufficient_balance') >= 0) why = '当时模型的可用额度不足。';
      else if (fail.code === 503 || failDetail.indexOf('MINIMAX_API_KEY') >= 0) why = '当时服务器还没有配置识别模型。';
      else if (fail.code === 401) why = '登录状态已失效。';
      else if (st === 'FAILED') why = '识别过程中出了问题。';
      var title, note, canRetry = false;
      if (st === 'FAILED') {
        title = '这条记录识别失败，没有生成结果';
        note = why + (why ? ' ' : '') + '照片和描述都还保留着，现在可以重新识别。';
        canRetry = true;
      } else if (st === 'ANALYZING' || st === 'GENERATING_REPORT') {
        title = '正在识别，请稍候';
        note = '通常需要一分钟左右，完成后重新进入本页即可看到结果。';
      } else if (st === 'WAITING_FOR_USER_INPUT') {
        title = '需要补充现场信息后才能继续';
        note = '请回到判别页，按提示补充信息。';
        canRetry = true;
      } else if (st === 'CANCELLED') {
        title = '这次识别已取消';
        note = '照片和描述都还保留着，需要时可以重新识别。';
        canRetry = true;
      } else {
        title = '还没有识别结果';
        note = '照片和描述已保存，开始识别后约一分钟可查看结果。';
        canRetry = true;
      }
      h += '<div class="card res-pending"><div class="res-pending__title">' + esc(title) + '</div>'
        + '<div class="muted-note">' + esc(note) + '</div></div>';
      // 无报告时页脚只保留一个操作「重新识别」；进行中的记录没有可做的操作
      box_render(pid, taskId, task, h, mine, abandoned, true, canRetry);
      return;
    }

    // 三层渲染：buildResultHtml 生成「速览卡(res-first) + 详情卡」两段，随后把详情卡
    // 按 spec 分组折叠（关键依据/完整报告收起，造价卡与规范来源常显）
    // D1/D2 生效值覆盖（走查 Bug#2）：record（effective 7 字段）优先于识别原报告——
    // 否则判别人改完等级/灾种/描述后，成员在结果页看到的仍是识别原值
    var rec0 = task.record || {};
    if (rec0.urgency || rec0.hazard || rec0.description) {
      pr = JSON.parse(JSON.stringify(pr || {}));
      pr.emergency_screening = pr.emergency_screening || {};
      pr.risk_assessment = pr.risk_assessment || {};
      pr.hazard_type = pr.hazard_type || {};
      if (rec0.urgency) { pr.emergency_screening.level = rec0.urgency; pr.risk_assessment.urgency_level = rec0.urgency; }
      if (rec0.hazard) { pr.hazard_type.primary = rec0.hazard; }
      if (rec0.description) { pr.geological_narrative = rec0.description; }
    }
    h += '<div id="resShell">' + (window.__ghz.buildResultHtml({ output: pr })) + '</div>';
    box_render(pid, taskId, task, h, mine, abandoned);
  }

  // 顶栏右侧的操作：修改（仅识别人本人）、再次识别（点位未废弃）。
  function resTopOps(mine, abandoned, hasReport) {
    var ops = '';
    if (!hasReport) return ops;   // 没有识别结果：不提供「修改」和「再次识别」
    if (mine) {
      ops += '<button type="button" class="res-op" id="resEdit" title="修改这条记录的等级、灾种和描述">修改</button>';
    }
    if (!abandoned) {
      ops += '<button type="button" class="res-op" id="resRerun" title="在同一点位重新发起一次识别">再次识别</button>';
    }
    return ops;
  }

  // noReport=true：该记录没有报告（识别失败/排队中）。此时没有内容可修改，页脚
  // 不显示「修改」和「再次识别」，只给一个主操作「重新识别」，避免出现多个
  // 指向同一处的按钮。
  function box_render(pid, taskId, task, h, mine, abandoned, noReport, canRetry) {
    var pr = task.professional_report || {};
    var point = task.point || {};

    // 现场照片区块（G3）：占位先行，loadPhotos 异步回填。refs 独立请求独立 catch
    // （refs 404 只降级照片区块，不吞整个结果页）。
    // 20261213 审查：照片原先排在整段造价推导之后（距页顶约 2700px），而看结论时
    // 需要对照照片。现在由 finishBox 把它放到结论卡（.res-first）之后。
    h += '<div class="card res-photos"><div class="card__label">现场照片</div>'
      + '<div id="resPhotosBody"><div class="muted-note">照片加载中…</div></div></div>';

    // 判别人/标签条（定稿 L141-142：判别人：张三 09-28 ／ 标签：危岩 坡脚）
    // 20261127 用户反馈：标签前的「#」多余，去掉前缀只留灾种词
    var rec = task.record || {};
    var when = String(task.created_at || '').replace('T', ' ').slice(0, 16);
    var tags = (rec.tags || []);
    h += '<div class="card res-meta"><div class="res-meta__row">识别人：<b>' + esc(task.owner_name || '—')
      + '</b><span class="res-meta__time">' + esc(when) + '</span></div>'
      + (tags.length ? '<div class="res-meta__row">标签：' + tags.map(function (t) {
          return '<span class="rec-tag">' + esc(t) + '</span>';
        }).join('') + '</div>' : '')
      + '</div>';

    if (noReport) {
      // 与「修改」同一口径：只有判别人本人能对这条记录重新识别。非判别人不得替他人发起。
      if (canRetry && !abandoned && mine) {
        h += '<button type="button" class="btn btn--primary map-cta" id="resRetryNow">重新识别</button>';
      } else if (!mine) {
        h += '<div class="muted-note res-readonly-note">仅识别人可重新识别</div>';
      }
      return finishBox(pid, taskId, task, h, mine);
    }

    // 修改 / 再次识别已移到顶栏右侧（resTopOps）：此前在页面最底部，一条完整结果页
    // 高约 3100px，用户要滚动三屏多才能找到它们（20261213 审查）。
    if (!mine) {
      h += '<div class="muted-note res-readonly-note">仅识别人可修改</div>';
    }
    // G3 收口：底部冗余返回入口已删——顶栏 #resBack（:66）常显且同路由同降级分支
    // （point.id → 记录列表，缺失 → 项目地图），保留单一返回出口即可。
    return finishBox(pid, taskId, task, h, mine);
  }

  // 把已拼好的内容放进页面并绑定按钮。有报告与无报告两种页面共用这一段。
  function finishBox(pid, taskId, task, h, mine) {
    var point = task.point || {};
    var box = $('resBox');
    if (!box) return;
    var ext6 = (task && task.stage_extensions) || {};
    var reviewAudit = ext6.review_audit || (task && task.review_audit) || null;
    var reviewHtml = (window.V3ResultEnhance && reviewAudit)
      ? window.V3ResultEnhance.renderReviewDiffHtml(reviewAudit) : '';
    box.innerHTML = reviewHtml + h;
    // 照片紧跟结论卡：看结论时能直接对照现场照片
    var photoCard = box.querySelector('.res-photos');
    var firstCard = box.querySelector('.res-first');
    if (photoCard && firstCard && firstCard.parentElement) {
      firstCard.parentElement.insertBefore(photoCard, firstCard.nextSibling);
    }
    $('resBack').onclick = function () {
      // 20261127：从查询中心点行进结果页后，返回原本硬编码回点位记录页（要回列表
      // 得再点 3 次）。20261211 结构化统一：显式 from=export > 导航栈上一屏 > 原降级。
      var back = '';
      try {
        var mFrom = /[?&]from=([^&]+)/.exec(String(location.hash || ''));
        back = mFrom ? decodeURIComponent(mFrom[1]) : '';
      } catch (e) { back = ''; }
      var fallback = point.id ? ('p/' + pid + '/records/' + point.id) : ('p/' + pid + '/map');
      // 返回只消费来路栈、不压栈（首版 go(...) 会把刚离开的屏压回栈，来回跳）
      if (window.__ghzNavBack) { window.__ghzNavBack(fallback, back === 'export' ? ('p/' + pid + '/export') : null); return; }
      go(back === 'export' ? ('p/' + pid + '/export') : fallback);
    };
    var eb = $('resEdit');
    if (eb) eb.onclick = function () { go('p/' + pid + '/edit/' + taskId); };
    var rr = $('resRerun');
    if (rr) rr.onclick = function () {
      go(point.id ? ('p/' + pid + '/capture/' + point.id) : ('p/' + pid + '/map'));
    };

    loadPhotos(taskId);
    foldDetail();
    // 造价细节折叠：调用 app.js 的共用实现（与首页识别页一致）
    if (window.__ghz && window.__ghz.foldCostDetail) window.__ghz.foldCostDetail($('resBox'));
    if (window.V3ResultEnhance && window.V3ResultEnhance.mountStage6Enhancements) {
      window.V3ResultEnhance.mountStage6Enhancements(pid, taskId, task, mine);
    }
    var rn = $('resRetryNow');
    if (rn) rn.onclick = function () {
      go(point.id ? ('p/' + pid + '/capture/' + point.id) : ('p/' + pid + '/map'));
    };
  }

  // ====== 现场照片（G3）：image-refs → uploads blob → 缩略图网格 ======

  // refs 请求与任务请求解耦（各自 catch）：refs 404/失败只降级照片区块，不吞整个⑥；
  // photoSeq 丢弃重试/重渲染后的过期响应
  function loadPhotos(taskId) {
    var body = $('resPhotosBody');
    if (!body) return;
    var seq = ++photoSeq;
    body.innerHTML = '<div class="muted-note">照片加载中…</div>';
    callApi('/api/v2/analysis-tasks/' + taskId + '/image-refs', {}, 15000).then(function (data) {
      if (seq !== photoSeq || $('resPhotosBody') !== body) return;   // 悬挂回调守卫
      var refs = (data && data.refs) || [];
      if (!refs.length) {
        body.innerHTML = '<div class="muted-note">（本记录未存照片）</div>';
        return;
      }
      drawPhotoGrid(body, refs);
    }).catch(function (e) {
      if (seq !== photoSeq || $('resPhotosBody') !== body) return;
      if (Number(e && e.status) === 401) { photoSessionExpired(); return; }
      body.innerHTML = '<div class="muted-note">照片加载失败：' + esc(String((e && e.message) || e)) + '</div>'
        + '<button type="button" class="btn btn--soft" id="resPhotosRetry" style="margin-top:10px">重试</button>';
      var rb = $('resPhotosRetry');
      if (rb) rb.onclick = function () { loadPhotos(taskId); };
    });
  }

  function drawPhotoGrid(body, refs) {
    body.innerHTML = '<div class="thumbs"></div>';
    var grid = body.querySelector('.thumbs');
    if (!grid) return;
    refs.forEach(function (ref, i) { grid.appendChild(mkPhotoCell(ref, i + 1)); });
  }

  // 单图独立加载：失败只影响该格（占位 + 点击重试），不清空整卡（G3 降级口径）
  function mkPhotoCell(ref, n) {
    var cell = document.createElement('div');
    cell.className = 'thumb';
    cell.innerHTML = '<div class="thumb__idx">图' + n + '</div><div class="thumb__ph">加载中…</div>';
    loadPhotoCell(cell, ref, n);
    return cell;
  }

  function loadPhotoCell(cell, ref, n) {
    fetchPhoto('/api/v2/uploads/' + ref.upload_dir + '/' + ref.stored_as, 30000).then(function (blob) {
      if (!cell.parentNode) return;   // 已被重渲染/重试替换
      var url = URL.createObjectURL(blob);
      photoUrls.push(url);
      cell.innerHTML = '<div class="thumb__idx">图' + n + '</div>'
        + '<img src="' + url + '" alt="现场照片 图' + n + '" style="cursor:pointer"/>';
      var img = cell.querySelector('img');
      if (!img) return;
      img.onerror = function () { photoCellFail(cell, ref, n); };   // blob 解码失败同格内降级
      img.onclick = function () { openPhotoViewer(url, n); };
    }).catch(function (e) {
      if (!cell.parentNode) return;
      if (Number(e && e.status) === 401) { photoSessionExpired(); return; }
      photoCellFail(cell, ref, n);
    });
  }

  function photoCellFail(cell, ref, n) {
    if (!cell.parentNode) return;
    cell.innerHTML = '<div class="thumb__idx">图' + n + '</div>'
      + '<div class="thumb__ph" role="button" tabindex="0" title="点击重试">图' + n + ' 加载失败</div>';
    var ph = cell.querySelector('.thumb__ph');
    if (!ph) return;
    var retry = function () { loadPhotoCell(cell, ref, n); };
    ph.onclick = retry;
    ph.onkeydown = function (ev) { if (ev.key === 'Enter' || ev.key === ' ') retry(); };
  }

  // 带 Bearer 的图片 blob fetch：app.js api() 强制 r.json() 对 image/* 必抛、
  // v2_export fetchBlob 模块私有未导出——按同款口径内联（GEOHAZARD_API_BASE +
  // Bearer 头 + 非 2xx 抛带 status 错误）。严禁 <img src> 直连 /api/v2/uploads
  //（/api/v2 全挂 _auth_v2，strict 只认 Authorization 头，无头 401）
  function fetchPhoto(path, timeoutMs) {
    var base = window.GEOHAZARD_API_BASE || '';
    var ctrl = new AbortController();
    var tid = setTimeout(function () { ctrl.abort(); }, timeoutMs || 30000);
    return fetch(base + path, {
      headers: { 'Authorization': 'Bearer ' + (window.__ghzToken || '') },
      signal: ctrl.signal
    }).then(function (res) {
      clearTimeout(tid);
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (j) {
          var err = new Error('服务器返回 ' + res.status + (j.detail ? '：' + j.detail : ''));
          err.status = res.status; err.detail = j.detail || '';
          throw err;
        });
      }
      return res.blob();
    }).catch(function (e) {
      clearTimeout(tid);
      if (e && e.name === 'AbortError') { var err = new Error('图片加载超时'); err.status = 0; throw err; }
      throw e;
    });
  }

  // 401 会话过期：与 v2_export.js fetchBlob 同口径（清 token 回登录，W4 评审 #10）
  function photoSessionExpired() {
    try { localStorage.removeItem('ghz_token'); } catch (err) {}
    window.__ghzToken = '';
    location.href = '/login';
  }

  // 放大查看（页内遮罩层：blob URL 新窗口打开受弹窗拦截/会话影响，页内层最稳）；
  // 点遮罩任意处或 Esc 关闭
  function openPhotoViewer(url, n) {
    closePhotoViewer();
    var ov = document.createElement('div');
    ov.id = 'resPhotoViewer';
    ov.setAttribute('role', 'dialog');
    ov.setAttribute('aria-label', '现场照片 图' + n + '（放大查看，点击任意处关闭）');
    ov.style.cssText = 'position:fixed;left:0;top:0;right:0;bottom:0;z-index:9999;'
      + 'background:rgba(0,0,0,.78);display:flex;align-items:center;justify-content:center;padding:16px;';
    ov.innerHTML = '<img src="' + url + '" alt="现场照片 图' + n + '" '
      + 'style="max-width:94vw;max-height:86vh;border-radius:8px;background:#fff;object-fit:contain"/>';
    document.body.appendChild(ov);
    viewerEl = ov;
    ov.onclick = function () { closePhotoViewer(); };
    document.addEventListener('keydown', viewerKeyClose);
  }

  function viewerKeyClose(ev) { if (ev.key === 'Escape') closePhotoViewer(); }

  function closePhotoViewer() {
    if (viewerEl && viewerEl.parentNode) viewerEl.parentNode.removeChild(viewerEl);
    viewerEl = null;
    document.removeEventListener('keydown', viewerKeyClose);
  }

  // 折叠改造（DOM 后处理，不改 buildResultHtml——旧判别页/历史快照仍在用）：
  // 详情卡（.card 非 .res-first）的子节点按组归入「关键依据/完整报告」两个 details；
  // 造价卡（.cost-card）与规范来源（section h4=规范来源）等保持常显。
  function foldDetail() {
    var shell = $('resShell');
    if (!shell) return;
    var detail = shell.querySelector('.card:not(.res-first)');
    if (!detail) return;
    var BASIS = { '地质条件': 1, '现场观察': 1 };
    var basis = [], treat = [], rest = [];
    Array.prototype.slice.call(detail.children).forEach(function (el) {
      if (el.classList.contains('section')) {
        var h4 = el.querySelector('h4');
        var t = h4 ? h4.textContent.trim() : '';
        if (BASIS[t] || t.indexOf('成因分析') === 0) { basis.push(el); return; }
        rest.push(el);   // 规范来源等其他 section 保持常显
        return;
      }
      // 依据说明（合规声明「仅供初筛参考，实施前须经专业勘察设计确认」）保持常显——
      // 用户实测反馈：折叠后初筛性质声明不可见；声明置于造价卡上方，常显合理。
      if (el.classList.contains('treat-seg') || el.classList.contains('treat-opt')) {
        treat.push(el);
        return;
      }
      rest.push(el);   // 依据说明 muted-note / cost-card 造价卡等保持常显（金额第一视觉重点）
    });
    if (!basis.length && !treat.length) return;
    detail.innerHTML = '';
    var mk = function (label, nodes) {
      var d = document.createElement('details');
      d.className = 'res-fold';
      var s = document.createElement('summary');
      s.textContent = '▸ ' + label + '（点开）';
      var body = document.createElement('div');
      body.className = 'res-fold__body';
      d.appendChild(s);
      d.appendChild(body);
      return { el: d, body: body };
    };
    if (basis.length) {
      var f1 = mk('关键依据', basis);
      basis.forEach(function (n) { f1.body.appendChild(n); });
      detail.appendChild(f1.el);
    }
    if (treat.length) {
      var f2 = mk('完整报告', treat);
      treat.forEach(function (n) { f2.body.appendChild(n); });
      detail.appendChild(f2.el);
    }
    rest.forEach(function (n) { detail.appendChild(n); });
  }

  window.__ghzV2Result = { renderResult: renderResult };
})();
