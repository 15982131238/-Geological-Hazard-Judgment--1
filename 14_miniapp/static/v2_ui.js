// 14_miniapp/static/v2_ui.js — 项目制 Web 版 v2（W1：路由骨架 + ①主界面 + 邀请红点）
// 依据：20_docs/项目UI结构设计-定稿.md（①screen-main、§三导航树、D7 下线快速识别、D19）
// 结构：hash 子路由全部挂在既有 /user/home、/admin/home 页面内（零后端路由改动）；
//       渲染进 #main 容器（与旧判别页/个人信息页同容器，由 auth_ui.js renderRoute 调度）。
(function () {
  'use strict';

  var G = window.__ghz || {};
  var esc = G.esc, toast = G.toast;
  var $ = function (id) { return document.getElementById(id); };
  // 动态取 api：auth_ui.js 加载时会覆写 window.__ghz.api（401 统一清 token 回登录），
  // 本文件先于其加载，若在加载期捕获 api 引用会绕开该覆写，故每次调用时取最新。
  function callApi(path, opts, timeoutMs) {
    var f = (window.__ghz && window.__ghz.api) || G.api;
    return f(path, opts, timeoutMs);
  }

  // 路由跳转：优先复用 auth_ui.js 的 go()（写 hash + renderNav + renderRoute）；
  // 加载序兜底：直接改 hash，由 auth_ui.js 的 hashchange 监听接管。
  function go(r) {
    if (window.__ghzNav && window.__ghzNav.go) { window.__ghzNav.go(r); return; }
    try { location.hash = '#' + r; } catch (e) {}
  }

  // Stage 3：移动端单手底栏 → 复用 go() 路由到当前/最近项目的三视图
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function' && !window.__ghzV3MobileNavWired) {
    window.__ghzV3MobileNavWired = true;
    window.addEventListener('v3:mobile-nav', function (e) {
      var target = e.detail && e.detail.target;
      var cur = String(location.hash || '').replace(/^#/, '');
      var m = V2_RE.exec(cur);
      var pid = m ? m[1] : (window.__ghzV3LastPid || null);
      if (!pid) { go('projects'); return; }
      if (target === 'map') go('p/' + pid + '/map');
      else if (target === 'capture') go('p/' + pid + '/capture');
      else if (target === 'export') go('p/' + pid + '/export');
    });
  }

  // ====== hash 路由注册表（定稿§三导航树全树，W1 起路由形态固定）======
  // 主界面级（与具体项目无关）：
  // #projects                    ① 主界面（我的项目/创建/红点）
  // #invitations                 邀请通知（被邀请人侧，W5 实现）——定稿 L217 入口在
  //                              ①主界面红点，被邀请人此时非项目成员无 pid，且数据源
  //                              GET /invitations 为用户维度，故为主界面级路由
  //                              （评审修正：不得注册为 #p/{pid}/invitations 项目内形态）
  // 项目内：
  // #p/{pid}/map                 ② 项目内地图
  // #p/{pid}/point               ③ 选点
  // #p/{pid}/records/{ptid}      ④ 点位记录
  // #p/{pid}/capture[/{ptid}]    ⑤ 判别页（ptid 可选：④继续判别带点位）
  // #p/{pid}/result/{task_id}    ⑥ 结果页
  // #p/{pid}/edit/{task_id}      ⑦ 修改保存
  // #p/{pid}/export              ⑧ 筛选与导出
  // #p/{pid}/members             ⑨ 成员管理
  // #p/{pid}/invite              ⑩ 邀请搜索
  var V2_RE = /^p\/(\d+)\/(map|point|records\/(\d+)|result\/([A-Za-z0-9_-]+)|edit\/([A-Za-z0-9_-]+)|export|members|invite|capture(?:\/(\d+))?)$/;
  var MAIN_ROUTES = ['projects', 'invitations'];

  // 路由串可带 query（⑧结果行「在地图上查看」→ #p/{pid}/map?focus={point_id}）：
  // 匹配/分发一律取 ? 前路径段，query 由调用方按需解析
  function routePath(r) {
    var s = String(r || '');
    var qi = s.indexOf('?');
    return qi >= 0 ? s.slice(0, qi) : s;
  }
  function routeQuery(r) {
    var s = String(r || '');
    var qi = s.indexOf('?');
    return qi >= 0 ? s.slice(qi + 1) : '';
  }

  function isV2Route(r) {
    if (!r) return false;
    var p = routePath(r);
    return MAIN_ROUTES.indexOf(p) >= 0 || V2_RE.test(p);
  }

  // ====== ① 主界面：我的项目（定稿 screen-main L51-65）======
  // 数据：GET /api/v2/projects（project_routes.py:73，出参 projects[].point_count /
  // member_count 即卡片「N个点位 · M名成员」取数面）。状态：加载 / 空态引导创建 /
  // 错误重试。＋创建新项目 = POST /projects（name 2-50 字，同 owner 重名 → 409 文案）。
  var LIST = { loading: false, err: '', items: null };

  function renderProjects(main) {
    main.innerHTML = '<div id="projBox"><div class="loading"><div class="spinner"></div><div>正在加载项目…</div></div></div>';
    refreshBadge(); // 回主界面顺带刷新邀请红点（W1 仅计数；通知列表/接受/拒绝在 W5）
    loadProjects();
  }

  function loadProjects() {
    var box = $('projBox');
    if (!box) return;
    LIST.loading = true;
    callApi('/api/v2/projects', {}, 15000).then(function (r) {
      LIST.loading = false;
      LIST.err = '';
      LIST.items = (r && r.projects) || [];
      drawProjects();
    }).catch(function (e) {
      LIST.loading = false;
      LIST.err = e.message || '加载失败';
      drawProjects();
    });
  }

  function drawProjects() {
    var box = $('projBox');
    if (!box) return;
    if (LIST.loading) {
      box.innerHTML = '<div class="loading"><div class="spinner"></div><div>正在加载项目…</div></div>';
      return;
    }
    if (LIST.err) {
      // 错误重试（定稿① 状态清单）：保留重试入口，不吞错误信息
      box.innerHTML = '<div class="card"><div class="err-box">项目列表加载失败：' + esc(LIST.err) + '</div>'
        + '<button class="btn btn--primary" id="projRetry" type="button" style="margin-top:12px">重试</button></div>';
      var rb = $('projRetry');
      if (rb) rb.onclick = function () { box.innerHTML = '<div class="loading"><div class="spinner"></div><div>正在加载项目…</div></div>'; loadProjects(); };
      return;
    }
    var items = LIST.items || [];
    var h = '';
    if (!items.length) {
      // 空态引导创建（定稿①：无项目→引导创建）
      h += '<div class="card proj-empty">'
        + '<div class="proj-empty__icon" aria-hidden="true">🗺️</div>'
        + '<div class="proj-empty__title">还没有项目</div>'
        + '<div class="muted-note">创建第一个调查项目后，即可在项目地图上选点并开展判别。</div></div>';
    } else {
      h += '<div class="proj-title">我的项目</div>';
      h += items.map(function (p) {
        // 删除入口仅创建者/全局 admin 可见（出参 my_role='owner'|'admin'，
        // project_auth.list_projects：全局 admin 的 my_role 一律 'admin'）；
        // span 承载（button 内不可嵌套 button），卡点击经 closest('.proj-del') 分流
        var canDel = (p.my_role === 'owner' || p.my_role === 'admin');
        // 20261127 排版评审必改3a：项目名两行夹断（styles.css .proj-card__name）+
        // title 挂全名——触屏无 hover，长名（如 28 字地灾项目名）此前被删除角标
        // 压掉末尾且 title 为空，完全认不出是哪个项目。
        return '<button type="button" class="proj-card" data-pid="' + esc(p.id) + '">'
          + '<div class="proj-card__name" title="' + esc(p.name || '') + '">' + esc(p.name || '') + '</div>'
          + '<div class="proj-card__meta">' + esc(p.point_count || 0) + '个点位 · ' + esc(p.member_count || 0) + '名成员</div>'
          + (canDel ? '<span class="proj-del" role="button" tabindex="0" data-del-pid="' + esc(p.id) + '" title="删除该项目">删除</span>' : '')
          + '</button>';
      }).join('');
    }
    h += '<button type="button" class="btn btn--primary" id="btnNewProj">＋ 创建新项目</button>'
      + '<div class="card" id="projForm" style="display:none">'
      + '<div class="card__label">创建新项目</div>'
      + '<input class="proj-input" id="projName" type="text" maxlength="50" placeholder="项目名称（2-50字）"/>'
      + '<textarea class="proj-input" id="projDesc" rows="3" maxlength="500" placeholder="项目描述（选填）"></textarea>'
      + '<div class="muted-note" id="projMsg"></div>'
      + '<div class="proj-form-actions"><button type="button" class="btn btn--primary" id="projSave" style="width:auto;padding:10px 26px">创建</button>'
      + '<button type="button" class="btn--soft" id="projCancel">取消</button></div>'
      + '</div>';
    box.innerHTML = h;
    box.querySelectorAll('.proj-card').forEach(function (c) {
      c.onclick = function (ev) {
        // 删除入口点击不触发进图（span 冒泡到卡片按钮，closest 分流）
        if (ev && ev.target && ev.target.closest && ev.target.closest('.proj-del')) return;
        go('p/' + c.dataset.pid + '/map');
      };
    });
    box.querySelectorAll('.proj-del').forEach(function (d) {
      var act = function () { confirmDeleteProject(d.dataset.delPid); };
      d.onclick = act;
      // 键盘可达（role=button）：Enter/Space 触发（与全站按钮语义一致）
      d.onkeydown = function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); act(); }
      };
    });
    var nb = $('btnNewProj');
    if (nb) nb.onclick = function () {
      var f = $('projForm'), m = $('projMsg');
      if (!f) return;
      var opening = (f.style.display === 'none');
      f.style.display = opening ? 'block' : 'none';
      // 全局规则1（每屏一个主任务、唯一主按钮）：表单展开时「＋ 创建新项目」
      // 降级为「收起」软按钮，保证任一时刻屏内只有「创建」一个主按钮
      nb.className = opening ? 'btn btn--soft' : 'btn btn--primary';
      nb.textContent = opening ? '收起' : '＋ 创建新项目';
      if (m) m.textContent = '';
      if (opening && $('projName')) $('projName').focus();
    };
    var cb = $('projCancel');
    if (cb) cb.onclick = function () {
      $('projForm').style.display = 'none';
      if (nb) { nb.className = 'btn btn--primary'; nb.textContent = '＋ 创建新项目'; }
      if ($('projMsg')) $('projMsg').textContent = '';
    };
    var sb = $('projSave');
    if (sb) sb.onclick = submitProject;
  }

  function submitProject() {
    var name = (($('projName') || {}).value || '').trim();
    var desc = (($('projDesc') || {}).value || '').trim();
    var m = $('projMsg');
    var sb = $('projSave');
    if (!m || !sb) return;
    if (sb.disabled) return; // 防重入：提交中忽略再次点击（防连点并发创建）
    if (name.length < 2 || name.length > 50) { m.textContent = '项目名称需为 2-50 个字'; return; }
    sb.disabled = true;
    m.textContent = '创建中…';
    callApi('/api/v2/projects', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name, description: desc })
    }, 15000).then(function () {
      toast('项目已创建');
      LIST.loading = false; LIST.err = '';
      loadProjects(); // 成功后 drawProjects 整体重绘，#projSave 为新节点（disabled 自然复位）
    }).catch(function (e) {
      sb.disabled = false; // 失败留在本屏：恢复按钮供修改后重试
      // 结构化状态码优先（app.js api 层抛 err.status）；旧缓存 app.js 无 status 时
      // 兜底解析其固定消息前缀「服务器返回 NNN」，不做全文案子串猜测
      var st = (e && e.status != null) ? e.status : null;
      if (st === null) {
        var mm = /^服务器返回 (\d{3})/.exec(String((e && e.message) || ''));
        if (mm) st = +mm[1];
      }
      // 后端同 owner 重名 → 409（project_routes.py:64）；映射为可操作文案
      if (st === 409) m.textContent = '已存在同名项目，请换一个名称';
      else m.textContent = '创建失败：' + String((e && e.message) || '');
    });
  }

  // ====== 删除项目（云端实测反馈①：DELETE /api/v2/projects/{pid}，软删）======
  // 入口仅创建者/全局 admin 可见（drawProjects 按 my_role 渲染）；软删后项目从
  // 列表消失、成员无法访问，点位与判别记录保留备查（后端 project_auth.
  // soft_delete_project：重复删除幂等 200，列表自动排除 deleted）。
  function confirmDeleteProject(pid) {
    // 原生 confirm 在内嵌浏览器（Electron webview）不可用、静默返回 false 导致
    // 「点了没反应」（云端实测）；改用页面内确认框（app.js confirmBox）
    G.confirmBox('删除后项目将从列表消失，成员无法访问；点位与判别记录保留备查。确定删除？', '删除')
      .then(function (okd) {
        if (!okd) return;
        callApi('/api/v2/projects/' + pid, { method: 'DELETE' }, 15000).then(function () {
          toast('项目已删除');
          loadProjects();   // 成功后列表整体重绘（含幂等重复删的 200 口径）
        }).catch(function (e) {
          // 文案契约（对齐后端错误口径）：403/404 按 status 映射中文，不透传英文 detail
          var st = (e && e.status != null) ? e.status : null;
          if (st === 403) toast('仅项目创建者或管理员可删除');
          else if (st === 404) toast('项目不存在或已删除');
          else toast('删除失败：' + String((e && e.message) || ''));
        });
      });
  }

  // ====== 项目内路由 + 主界面级占位（W1 骨架：路由形态已注册，渲染由 W2+ 工单逐屏替换）======
  var SCREEN_NAMES = {
    'map': '项目地图', 'point': '选点', 'records': '点位记录', 'capture': '判别',
    'result': '识别结果', 'edit': '修改保存', 'export': '筛选与导出',
    'members': '成员管理', 'invite': '邀请搜索'
  };

  function renderRoute(route, main) {
    if (!main) return;
    // 出口侧销毁（评审 W2）：离开②③④到任何其他屏（含①主界面/占位/邀请通知）时
    // 统一销毁旧 Leaflet 实例，防 detached 容器与 window/document 监听器滞留累积；
    // ②③④入口的 renderMapScreen 等首行本就 destroyMap 后重建，此处幂等无害
    if (window.__ghzV2Map) { try { window.__ghzV2Map.destroyMap(); } catch (e) {} }
    // Stage 3：离开项目上下文（非 p/… 路由）时收起 KPI 驾驶舱与复核抽屉；
    // 项目内路由记录最近项目 pid（供移动端底栏在主界面路由时回跳）
    if (window.V3Workspace) {
      var rp3 = (typeof routePath === 'function') ? routePath(route) : String(route || '');
      var mAnyPid3 = /^p\/(\d+)/.exec(rp3);
      if (mAnyPid3) window.__ghzV3LastPid = mAnyPid3[1];
      var keepKpi = /^p\/(\d+)\/(map|export)$/.test(rp3);
      if (!keepKpi) {
        try { window.V3Workspace.hideKpiBar(); } catch (e) {}
        try { window.V3Workspace.closeDrawer(); } catch (e) {}
      }
    }
    if (route === 'projects') { renderProjects(main); return; }
    var name = '';
    if (route === 'invitations') {
      // 主界面级邀请通知（W5 真实现；定稿 L217 入口在①红点，与项目无关）
      if (window.__ghzV2Invite) { window.__ghzV2Invite.renderInvitations(main); return; }
      name = '邀请通知';
    } else {
      var m = V2_RE.exec(routePath(route));
      if (!m) { go('projects'); return; }
      var pid = m[1], kind = m[2].split('/')[0];
      // ②地图解析 focus（⑧结果行「在地图上查看」跳转：flyTo 该点标记并气泡高亮）
      var focus = null, fromWhere = null;
      if (kind === 'map' && routeQuery(route)) {
        try {
          var qs = new URLSearchParams(routeQuery(route));
          focus = qs.get('focus');
          fromWhere = qs.get('from');   // from=export：查询中心来源，返回时回筛选与导出
        } catch (e) { focus = null; fromWhere = null; }
      }
      // W2：②③④三屏真实现（v2_map.js）；其余屏仍为占位
      var vm = window.__ghzV2Map;
      if (kind === 'map' && vm) { vm.renderMapScreen(main, pid, focus, fromWhere); return; }
      if (kind === 'point' && vm) { vm.renderPointScreen(main, pid); return; }
      if (kind === 'records' && vm) { vm.renderRecordsScreen(main, pid, m[3]); return; }
      // W3：⑤⑥⑦三屏真实现
      if (kind === 'capture' && window.__ghzV2Capture) { window.__ghzV2Capture.renderCapture(main, pid, m[6]); return; }
      if (kind === 'result' && m[4] && window.__ghzV2Result) { window.__ghzV2Result.renderResult(main, pid, m[4]); return; }
      if (kind === 'edit' && m[5] && window.__ghzV2Edit) { window.__ghzV2Edit.renderEdit(main, pid, m[5]); return; }
      // W4：⑧筛选与导出真实现
      if (kind === 'export' && window.__ghzV2Export) { window.__ghzV2Export.renderExport(main, pid); return; }
      // W5：⑨成员 ⑩邀请搜索真实现
      if (kind === 'members' && window.__ghzV2Members) { window.__ghzV2Members.renderMembers(main, pid); return; }
      if (kind === 'invite' && window.__ghzV2Invite) { window.__ghzV2Invite.renderInvite(main, pid); return; }
      name = SCREEN_NAMES[kind] || '项目页面';
    }
    // W1 占位屏（capture/result/edit/export/members/invite/invitations 由 W3+ 逐屏
    // 实现）：占位保证路由可达且行为可预期（不报错、有返回入口），不伪造任何功能。
    main.innerHTML = '<div class="card proj-todo">'
      + '<div class="card__label">' + esc(name) + '</div>'
      + '<div class="muted-note">该页面属于项目内功能，将在后续版本开放。当前版本请在「我的项目」中管理项目。</div>'
      + '<button type="button" class="btn btn--primary" id="projBack" style="margin-top:14px">← 返回我的项目</button>'
      + '</div>';
    var bb = $('projBack');
    if (bb) bb.onclick = function () { go('projects'); };
  }

  // ====== 邀请红点（定稿①「待处理邀请红点」/⑩ 对方接受路径）======
  // 数据源：GET /api/v2/invitations?status=pending（invite_routes.py:83，total=待处理数）。
  // W1 只做计数徽章（挂导航「个人信息」项旁）；通知列表与接受/拒绝由 W5 工单实现。
  // 失败静默：红点属增强信息，拉取失败不打扰主流程、保留上次计数。
  // 5s 节流（评审 W1#15）：登录/会话恢复（enterByRole）与切回主界面（renderProjects）
  // 连续触发只拉一次，避免重复请求；W5 接受/拒绝后可用 force 语义立即刷新。
  var BADGE = { total: 0, at: 0 };

  function refreshBadge(force) {
    if (!window.__ghzToken) return;
    var now = Date.now();
    if (!force && now - BADGE.at < 5000) return;   // force=true：接受/拒绝后立即刷（W5）
    BADGE.at = now;
    callApi('/api/v2/invitations?status=pending&limit=1', {}, 15000)
      .then(function (r) { BADGE.total = (r && r.total) || 0; })
      .catch(function () {})
      .then(function () { if (window.__ghzRefreshNav) window.__ghzRefreshNav(); });
  }

  // 导出给 auth_ui.js 调度（renderRoute/isV2Route）与 renderNav 取红点计数
  window.__ghzV2 = {
    isV2Route: isV2Route,
    renderRoute: renderRoute,
    refreshBadge: refreshBadge,
    badgeTotal: function () { return BADGE.total; }
  };
})();
