(function () {
  var G = window.__ghz || {};
  var api = G.api, esc = G.esc, toast = G.toast;
  var $ = function (id) { return document.getElementById(id); };
  // 页内确认框：内嵌浏览器原生 confirm 不可用（会静默返回 false 致「点了没反应」，
  // 决策记录见 geohazard-sw.js v36 注释）。统一走 window.__ghz.confirmBox，
  // 极端环境无该能力时才回退原生。返回 Promise<boolean>。
  function askConfirm(msg, okText) {
    if (G.confirmBox) return G.confirmBox(msg, okText || '确定');
    return Promise.resolve(typeof window.confirm === 'function' ? window.confirm(msg) : false);
  }
  window.__ghzToken = localStorage.getItem('ghz_token') || '';
  var CURRENT = null;
  var ROUTE = 'judge';
  function saveToken(t) { window.__ghzToken = t || ''; if (t) localStorage.setItem('ghz_token', t); else localStorage.removeItem('ghz_token'); }
  function isAdmin() { return CURRENT && (CURRENT.role === 'admin'); }
  function view(name) {
    var ap = $('authPage'); if (ap) ap.style.display = (name === 'authPage') ? 'flex' : 'none';
    var layout = $('layout'); if (layout) layout.style.display = (name === 'app') ? 'flex' : 'none';
    var app = document.querySelector('.app'); if (app) app.style.display = 'none';
    var lh = $('landingHint'); if (lh) lh.style.display = 'none';
    var bar = $('userBar'); if (bar) bar.style.display = (name === 'app') ? 'flex' : 'none';
  }
  function switchAuthTab(tab) {
    var lf = $('loginForm'), rf = $('regForm');
    if (lf) lf.style.display = (tab === 'login') ? 'block' : 'none';
    if (rf) rf.style.display = (tab === 'reg') ? 'block' : 'none';
    var tl = $('tabLogin'), tr = $('tabReg');
    if (tl) tl.style.fontWeight = (tab === 'login') ? '700' : '400';
    if (tr) tr.style.fontWeight = (tab === 'reg') ? '700' : '400';
    var m = $('authMsg'); if (m) m.textContent = '';
  }
  function renderUserBar() {
    var bar = $('userBar'); if (!bar || !CURRENT) return;
    var name = esc(CURRENT.real_name || CURRENT.display_name || CURRENT.username || '');
    bar.innerHTML = '<span class="user-name">' + name + '(' + esc(CURRENT.role === 'admin' ? '管理员' : '用户') + ')</span><button class="btn-ghost" id="btnLogout">退出</button>';
    $('btnLogout').onclick = logout;
  }
  // 导航项终态（定稿§三导航树 + 工单 W1）：D7 下线「灾害判断」与「我的历史记录」
  // （D3 项目内不设历史页，#history 路由保留不入口）；judge 渲染代码整体保留作⑤判别页底座
  function navItems() {
    if (isAdmin()) return [
      ['users', '用户管理'], ['stats', '使用情况统计'],
      ['projects', '我的项目'], ['profile', '个人信息'], ['logout', '退出登录']];
    return [['projects', '我的项目'], ['profile', '个人信息'], ['logout', '退出登录']];
  }
  function renderNav() {
    var nav = $('sideNav'); if (!nav) return;
    // 项目内子路由（#p/{pid}/…）时「我的项目」保持选中态
    var onProjGroup = (ROUTE === 'projects') || (ROUTE.indexOf('p/') === 0);
    var badgeN = (window.__ghzV2 && window.__ghzV2.badgeTotal) ? window.__ghzV2.badgeTotal() : 0;
    // W5 红点接受路径：有待处理邀请时在导航追加「🔴 邀请通知」项（点击进
    // #invitations 列表接受/拒绝；处理完 badge 清零入口自动消失）
    var inviteEntry = (badgeN > 0)
      ? '<button data-r="invitations" style="display:block;width:100%;text-align:left;margin:4px 0;padding:10px 12px;border-radius:8px;border:1px solid ' + (ROUTE === 'invitations' ? '#176B63' : '#e3e8e6') + ';background:' + (ROUTE === 'invitations' ? '#e8f3f1' : '#fff') + ';cursor:pointer">🔴 邀请通知 <span class="nav-badge">' + badgeN + '</span></button>'
      : '';
    nav.innerHTML = navItems().map(function (it) {
      var label = it[1];
      var on = (it[0] === 'projects') ? onProjGroup : (ROUTE === it[0]);
      // 待处理邀请红点（W5 收敛双落点，评审 W5#7）：计数集中到「🔴 邀请通知」
      // 可点击导航项（renderNav 尾部追加），「个人信息」项旁不再重复显示同一数字。
      // 数据源 GET /api/v2/invitations?status=pending；定稿 L217「我的旁」落位待
      // 用户确认后回写定稿文档
      return '<button data-r="' + it[0] + '" style="display:block;width:100%;text-align:left;margin:4px 0;padding:10px 12px;border-radius:8px;border:1px solid ' + (on ? '#176B63' : '#e3e8e6') + ';background:' + (on ? '#e8f3f1' : '#fff') + ';cursor:pointer">' + label + '</button>';
    }).join('');
    // W5：红点通知项插在最后一项（退出登录）之前
    if (inviteEntry) {
      var _btns = nav.querySelectorAll('button');
      if (_btns.length) { _btns[_btns.length - 1].insertAdjacentHTML('beforebegin', inviteEntry); }
    }
    nav.querySelectorAll('button').forEach(function (b) { b.onclick = function () { go(b.dataset.r); }; });
  }
  // ====== 导航来源栈（20261211 结构化修复，同日独立审查后修正）======
  // 历史上 8 个返回按钮各自硬编码目标（go('projects') / go('p/x/map')），
  // 从不同入口进来都会跳到同一个地方，用户「从哪来回哪去」的直觉被破坏。
  // 这里在唯一路由入口 go() 上记录来路，返回按钮统一走 back()：
  //   - 优先用显式声明的来源（?from=export 这类，保留既有语义）
  //   - 否则用导航栈里上一屏（同会话内）
  //   - 都没有时回落到调用方给的默认值（保持向后兼容）
  var NAV_STACK = [];
  var NAV_MAX = 30;
  // 会话内首个落定的路由：刷新页面或直达内页链接时，ROUTE 还是初值 'judge'，
  // 它不是用户「来过」的页面，不能入栈（否则首按 ← 会跳到被改写的项目列表）
  var NAV_BOOT = true;
  // 本次 go() 是「返回」触发的：返回是消费栈，不得再把刚离开的页面压回栈
  var NAV_POPPING = false;

  function _pushNav(fromRoute, toRoute) {
    if (NAV_BOOT || NAV_POPPING) return;
    if (!fromRoute || fromRoute === toRoute) return;
    NAV_STACK.push(fromRoute);
    if (NAV_STACK.length > NAV_MAX) NAV_STACK.shift();
  }

  /** 取返回目标并消费栈顶：显式来源优先，其次导航栈上一屏，最后默认值。
   *
   * 消费规则：剥掉与当前屏相同的栈项（A→B→A 往返留下的），再取出一个与当前屏
   * 不同的目标；找不到就回落到调用方给的兜底值（通常是上级页）。
   */
  function _resolveBackTarget(explicitFrom, fallback) {
    if (explicitFrom) return explicitFrom;
    var cur = String(ROUTE || '');
    while (NAV_STACK.length) {
      var top = NAV_STACK[NAV_STACK.length - 1];
      if (top && top !== cur) break;
      NAV_STACK.pop();
    }
    var prev = NAV_STACK.length ? NAV_STACK[NAV_STACK.length - 1] : null;
    if (prev && prev !== cur) {
      NAV_STACK.pop();
      return prev;
    }
    return fallback;
  }

  /** 返回入口：所有返回按钮统一走这里（不再写 go(__ghzBackTarget(...))）。
   *
   * 返回必须「只消费、不压栈」。首版写成 go(__ghzBackTarget(...))，返回本身
   * 仍会经 go() 把刚离开的屏压回栈，实测「点位记录 ⇄ 结果页」来回跳、永远
   * 回不到地图——这就是本入口存在的原因。
   */
  window.__ghzNavBack = function (fallback, explicitFrom) {
    var target = _resolveBackTarget(explicitFrom, fallback);
    if (!target) return;
    if (target === String(ROUTE || '')) target = fallback;   // 防御：目标不可能是当前屏
    NAV_POPPING = true;
    try { go(target); } finally { NAV_POPPING = false; }
  };

  /** 仅解析返回目标、不消费栈（需要先判断目标再决定怎么跳的调用方使用）。 */
  window.__ghzBackTarget = function (explicitFrom, fallback) {
    return _resolveBackTarget(explicitFrom, fallback);
  };

  /** 新会话开始（登录成功 / 刷新后会话恢复）：清空上一个用户留下的来路。 */
  function _resetNavSession() {
    NAV_STACK.length = 0;
    NAV_BOOT = true;
    NAV_POPPING = false;
  }

  function go(r) {
    if (r === 'logout') { logout(); return; }
    if (!CURRENT) { view('authPage'); return; }
    // 游客（自动化专用通道）无 token：v2 项目功能与个人信息均不可用，
    // 拦截跳转避免渲染「服务器返回 401」错误框（评审 W1#4）
    if (CURRENT.role === 'guest' && r !== 'judge') { toast('游客模式仅开放快速识别（自动化专用通道）'); return; }
    if (r === 'approval') r = 'users';
    if (window.__adminUserFilter !== undefined && r === 'users' && window.__goUserFilter) { window.__adminUserFilter = window.__goUserFilter; window.__goUserFilter = null; }
    // D7：快速识别已下线——登录用户（含旧书签/历史 URL 经 hashchange/enterByRole）
    // 直达 #judge 一律回落主界面（评审 W1#14；游客通道不经过本分支，conftest 注入不受影响）
    if (r === 'judge') { toast('快速识别已下线，请在项目中开展判别'); r = 'projects'; }
    // D7：非管理员访问管理路由的兜底落主界面
    if (!isAdmin() && (r === 'users' || r === 'stats')) { toast('403：无管理员权限'); r = 'projects'; }
    _pushNav(ROUTE, r);
    ROUTE = r;
    NAV_BOOT = false;   // 首个路由已落定，之后的跳转才代表用户真实的来路
    try { var base = isAdmin() ? '/admin/home' : '/user/home'; history.replaceState(null, '', base + '#' + r); } catch (e) {}
    renderNav(); renderRoute();
  }
  function renderRoute() {
    var mainWrap = $('mainWrap'), adminPage = $('adminPage'), histPage = $('historyPage'), main = $('main');
    var v2 = window.__ghzV2;
    var isV2 = !!(v2 && v2.isV2Route && v2.isV2Route(ROUTE));
    // 按页面分组切换背景图（admin=云海远山 / profile=静谧翠湖 / workspace=晨雾高山公路）
    try {
      var rg = 'workspace';
      if (ROUTE === 'users' || ROUTE === 'stats' || ROUTE === 'approval') rg = 'admin';
      else if (ROUTE === 'profile' || ROUTE === 'invitations' || ROUTE === 'history') rg = 'profile';
      document.body.dataset.routeGroup = rg;
    } catch (e) {}
    if (mainWrap) mainWrap.style.display = (ROUTE === 'judge' || ROUTE === 'profile' || isV2) ? 'block' : 'none';
    if (adminPage) adminPage.style.display = (['users', 'stats'].indexOf(ROUTE) >= 0) ? 'block' : 'none';
    if (histPage) histPage.style.display = (ROUTE === 'history') ? 'block' : 'none';
    if (ROUTE === 'judge') { if (G.renderMain) G.renderMain(); }
    else if (isV2) { v2.renderRoute(ROUTE, main); }
    else if (ROUTE === 'history') { renderHistoryPage(); }
    else if (ROUTE === 'profile') { renderProfile(); }
    else if (ROUTE === 'approval') { ROUTE = 'users'; renderNav(); renderAdmin('users'); }
    else if (ROUTE === 'users') { renderAdmin('users'); }
    else if (ROUTE === 'stats') { renderAdmin('stats'); }
  }
  function enterByRole() {
    if (!CURRENT) return;
    renderUserBar(); view('app');
    // 登录/会话恢复落地路由（D7）：管理员落「用户管理」，普通用户落「我的项目」主界面；
    // 游客（自动化专用通道，真实用户不可达）仍落旧判别页 judge——
    // 12_tests/frontend/conftest.py:87-90 的 ghz_guest 注入依赖此入口，不得改动
    var fallback = isAdmin() ? 'users' : (CURRENT.role === 'guest' ? 'judge' : 'projects');
    var p = location.pathname;
    // URL hash 优先（支持直接打开 /user/home#projects、/user/home#p/1/map 等子路由链接）
    var h = (location.hash || '').replace('#', '');
    var v2 = window.__ghzV2;
    if (h && v2 && v2.isV2Route && v2.isV2Route(h)) { go(h); return; }
    var vAdmin = ['users', 'stats', 'judge', 'history', 'profile'];
    var vUser = ['judge', 'history', 'profile'];
    var target = fallback;
    if (h && vAdmin.indexOf(h) >= 0 && (isAdmin() || vUser.indexOf(h) >= 0)) {
      target = isAdmin() ? h : (vUser.indexOf(h) >= 0 ? h : fallback);
    }
    else if (p.indexOf('/admin/') === 0) { var sub = p.split('/')[2] || 'users'; if (sub === 'approval') { sub = 'users'; window.__goUserFilter = 'pending'; } target = isAdmin() ? (vAdmin.indexOf(sub) >= 0 ? (sub === 'home' ? fallback : sub) : fallback) : fallback; }
    else if (p.indexOf('/user/') === 0) { var u = p.split('/')[2] || ''; target = (vUser.indexOf(u) >= 0 && u !== 'home') ? u : fallback; }
    go(target);
    // 待处理邀请红点（W1）：登录/会话恢复后拉取一次；游客无 token 不拉
    if (v2 && v2.refreshBadge && CURRENT.role !== 'guest') { try { v2.refreshBadge(); } catch (e) {} }
  }
  function logout() {
    askConfirm('确定要退出登录吗？', '退出').then(function (ok) {
      if (!ok) return;
      saveToken(''); CURRENT = null;
      _resetNavSession();   // 来路不跨用户：上个用户访问过的页面不得成为下个用户的返回目标
      try { history.replaceState(null, '', '/login'); } catch (e) {}
      view('authPage'); switchAuthTab('login');
    });
  }
  // 20261127 实测反馈（落地效果专家 medium #6）：登录按钮无防重入——连点 5 次发出
  // 5 次 POST /auth/login（服务端 login_count 0→5、login_logs 增 5 行）。加在途门闩：
  // 请求未返回前忽略后续点击（与 v2_ui.js:186 项目创建的 if (sb.disabled) return 同口径）。
  var LOGIN_BUSY = false;
  function doLogin() {
    if (LOGIN_BUSY) return;
    var u = $('loginUser'), p = $('loginPass'), m = $('authMsg');
    if (!u || !p) return;
    var un = u.value.trim(), pw = p.value;
    if (!un || !pw) { m.textContent = '请输入用户名和密码'; return; }
    LOGIN_BUSY = true;
    var btn = $('btnLogin');
    if (btn) btn.disabled = true;
    var done = function () { LOGIN_BUSY = false; if (btn) btn.disabled = false; };
    m.textContent = '登录中…';
    api('/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: un, password: pw }) }, 20000)
      .then(function (r) {
        done();
        if (!r.ok) { m.textContent = r.message || '登录失败'; return; }
        saveToken(r.data.token); CURRENT = r.data.user; m.textContent = '';
        _resetNavSession();   // 新会话：从干净的来路栈开始
        try { history.replaceState(null, '', r.data.redirect || (CURRENT.role === 'admin' ? '/admin/home' : '/user/home')); } catch (e) {}
        enterByRole();
      }).catch(function (e) { done(); m.textContent = '登录失败：' + e.message; });
  }
  function doRegister(ev) {
    if (ev && ev.preventDefault) ev.preventDefault();
    var m = $('authMsg');
    var pw = ($('regPass') && $('regPass').value) || '';
    var pw2 = ($('regPass2') && $('regPass2').value) || '';
    var data = { username: ($('regUser') && $('regUser').value.trim()) || '', password: pw, confirm_password: pw2,
      real_name: ($('regName') && $('regName').value.trim()) || '', department: ($('regOrg') && $('regOrg').value.trim()) || '',
      phone: ($('regPhone') && $('regPhone').value.trim()) || '', email: ($('regEmail') && $('regEmail').value.trim()) || '' };
    if (!data.username || !pw) { m.textContent = '用户名和密码必填'; return false; }
    if (pw.length < 6) { m.textContent = '密码至少6位'; return false; }
    if (pw !== pw2) { m.textContent = '两次密码不一致'; return false; }
    m.textContent = '提交中…';
    api('/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }, 20000)
      .then(function (r) { m.textContent = r.message || (r.ok ? '注册成功' : '注册失败'); if (r.ok) switchAuthTab('login'); })
      .catch(function (e) { m.textContent = '注册失败：' + e.message; });
    return false;
  }
  var PF_EDIT = false, PW_EDIT = false;
  function pfRow(k, v) {
    return '<div style="display:flex;padding:9px 0;border-bottom:1px solid #f0f0f0;font-size:14px"><span style="width:88px;color:#888;flex:none">' + k + '</span><span>' + esc(v || '—') + '</span></div>';
  }
  function pfInput(id, k, v, type) {
    return '<label style="font-size:13px;color:#555">' + k + '<input id="' + id + '" type="' + (type || 'text') + '" style="display:block;width:100%;padding:9px 10px;margin-top:4px;border:1px solid #ddd;border-radius:8px" value="' + esc(v || '') + '"/></label>';
  }
  function renderProfile() {
    var main = $('main'); if (!main || !CURRENT) return;
    var roleTxt = CURRENT.role === 'admin' ? '管理员' : '普通用户';
    var h = '<div class="card"><div class="card__label">个人信息'
      + '<button class="btn--soft" id="pfEditBtn" style="float:right;padding:6px 18px;cursor:pointer">' + (PF_EDIT ? '取消' : '修改') + '</button></div>';
    if (!PF_EDIT) {
      h += '<div style="max-width:480px">' + pfRow('用户名', CURRENT.username) + pfRow('真实姓名', CURRENT.real_name || CURRENT.display_name)
        + pfRow('单位', CURRENT.department || CURRENT.org) + pfRow('电话', CURRENT.phone) + pfRow('邮箱', CURRENT.email)
        + pfRow('角色', roleTxt) + '</div>';
    } else {
      h += '<div style="display:grid;gap:10px;max-width:420px;margin-top:8px">'
        + pfInput('pfUser', '用户名', CURRENT.username) + pfInput('pfName', '真实姓名', CURRENT.real_name || CURRENT.display_name)
        + pfInput('pfDept', '单位', CURRENT.department || CURRENT.org) + pfInput('pfPhone', '电话', CURRENT.phone)
        + pfInput('pfEmail', '邮箱', CURRENT.email, 'email')
        + '<div style="font-size:13px;color:#555">角色：<b>' + esc(roleTxt) + '</b>（不可自助修改）</div>'
        + '<div><button class="btn btn--primary" id="pfSave" style="padding:10px 26px">保存</button> <span id="pfMsg" style="font-size:13px;color:#888;margin-left:8px"></span></div></div>';
    }
    h += '</div><div class="card"><div class="card__label">登录密码'
      + '<button class="btn--soft" id="pwEditBtn" style="float:right;padding:6px 18px;cursor:pointer">' + (PW_EDIT ? '取消' : '修改密码') + '</button></div>';
    if (PW_EDIT) {
      h += '<div style="display:grid;gap:10px;max-width:420px;margin-top:8px">'
        + '<input id="pwOld" type="password" placeholder="原密码" style="padding:9px 10px;border:1px solid #ddd;border-radius:8px"/>'
        + '<input id="pwNew" type="password" placeholder="新密码（至少6位）" style="padding:9px 10px;border:1px solid #ddd;border-radius:8px"/>'
        + '<div><button class="btn btn--primary" id="pwSave" style="padding:10px 22px">保存新密码</button> <span id="pwMsg" style="font-size:13px;color:#888;margin-left:8px"></span></div></div>';
    } else {
      h += '<div style="font-size:13.5px;color:#64748b">已设置登录密码</div>';
    }
    h += '</div>';
    main.innerHTML = h;
    $('pfEditBtn').onclick = function () { PF_EDIT = !PF_EDIT; renderProfile(); };
    var sb = $('pfSave');
    if (sb) sb.onclick = function () {
      var m = $('pfMsg'); m.textContent = '保存中…';
      api('/auth/profile', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        username: $('pfUser').value.trim(), real_name: $('pfName').value.trim(),
        department: $('pfDept').value.trim(), phone: $('pfPhone').value.trim(), email: $('pfEmail').value.trim()
      }) }, 15000).then(function (r) {
        if (!r.ok) { m.textContent = r.message || '保存失败'; return; }
        CURRENT = r.user; PF_EDIT = false; renderUserBar(); renderProfile(); toast('个人信息已保存');
      }).catch(function (e) { m.textContent = '保存失败：' + e.message; });
    };
    $('pwEditBtn').onclick = function () { PW_EDIT = !PW_EDIT; renderProfile(); };
    var pb = $('pwSave');
    if (pb) pb.onclick = function () {
      var m = $('pwMsg'); m.textContent = '提交中…';
      api('/auth/change-password', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        old_password: $('pwOld').value, new_password: $('pwNew').value
      }) }, 15000).then(function (r) {
        m.textContent = r.message || (r.ok ? '已修改' : '失败');
        if (r.ok) { PW_EDIT = false; setTimeout(renderProfile, 800); }
      }).catch(function (e) { m.textContent = '失败：' + e.message; });
    };
  }
  var ADMIN_CACHE = { list: [], q: '', f: 'all', page: 1, per: 20, sel: {} };
  if (window.__adminUserFilter !== undefined) ADMIN_CACHE.f = window.__adminUserFilter || 'all';
  function renderAdmin(tab) {
    if (tab === 'approval') tab = 'users';
    var box = $('adminBody'), head = $('adminHead'); if (!box) return;
    var ap = $('adminPage');
    if (ap) { ap.classList.remove('is-users', 'is-stats'); ap.classList.add(tab === 'stats' ? 'is-stats' : 'is-users'); }
    if (head) head.textContent = tab === 'users' ? '用户管理' : '使用情况统计';
    box.innerHTML = '<div class="loading">正在加载管理数据…</div>';
    Promise.all([api('/admin/stats', {}, 15000), api('/admin/users', {}, 15000)])
      .then(function (res) {
        var st = res[0] || {}, us = res[1] || {};
        var list = us.users || [];
        var stTxt = { approved: '已通过', pending: '待审核', disabled: '已禁用', rejected: '已驳回' };
        if (tab === 'stats') {
          box.innerHTML = '<div class="admin-stats"><div class="stat-card"><b>' + (st.total_users || 0) + '</b>总用户</div><div class="stat-card warn"><b>' + (st.pending || 0) + '</b>待审核</div><div class="stat-card"><b>' + (st.total_usage || 0) + '</b>总判定次数</div><div class="stat-card"><b>' + (st.total_judges || 0) + '</b>历史记录数</div></div>'
            + '<div class="table-wrap"><table class="admin-table"><thead><tr><th>用户名</th><th>姓名</th><th>单位</th><th>登录次数</th><th>判定次数</th><th>最近登录</th><th>最近使用</th></tr></thead><tbody>'
            + list.map(function (u) { return '<tr><td>' + esc(u.username) + '</td><td>' + esc(u.real_name || u.display_name || '') + '</td><td>' + esc(u.department || u.org || '') + '</td><td>' + (u.login_count || 0) + '</td><td>' + (u.judge_count || u.usage_count || 0) + '</td><td>' + esc((u.last_login_at || '').replace('T', ' ').slice(0, 16)) + '</td><td>' + esc((u.last_usage_at || '').replace('T', ' ').slice(0, 16)) + '</td></tr>'; }).join('') + '</tbody></table></div>';
          return;
        }
        if (window.__goUserFilter) { ADMIN_CACHE.f = window.__goUserFilter; window.__goUserFilter = null; }
        else if (window.__adminUserFilter !== undefined && window.__adminUserFilter) { ADMIN_CACHE.f = window.__adminUserFilter; window.__adminUserFilter = null; }
        ADMIN_CACHE.list = list; ADMIN_CACHE.page = 1; ADMIN_CACHE.sel = {};
        var cntPend = list.filter(function (u) { return u.status === 'pending'; }).length;
        var cnt = function (s) { return s === 'all' ? list.length : list.filter(function (u) { return u.status === s; }).length; };
        var chip = function (k, label) {
          var on = ADMIN_CACHE.f === k;
          return '<button data-f="' + k + '" style="padding:7px 14px;border-radius:999px;cursor:pointer;border:1px solid ' + (on ? '#176B63' : '#ddd') + ';background:' + (on ? '#176B63' : '#fff') + ';color:' + (on ? '#fff' : '#333') + '">' + label + '（' + cnt(k) + '）</button>';
        };
        box.innerHTML = '<div class="admin-stats"><div class="stat-card"><b>' + (st.total_users || 0) + '</b>总用户</div><div class="stat-card warn"><b>' + (st.pending || 0) + '</b>待审核</div></div>'
          + '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0" id="fltChips">' + chip('all', '全部') + chip('pending', '待审核') + chip('approved', '已通过') + chip('disabled', '已禁用') + chip('rejected', '已驳回') + '</div>'
          + '<div class="admin-toolbar" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><input id="adminQ" placeholder="搜索用户名、姓名或单位…" value="' + esc(ADMIN_CACHE.q) + '"/><span style="font-size:13.5px;color:#64748b" id="adminCnt"></span></div>'
          + '<div id="batchBar" style="display:none;gap:8px;align-items:center;margin:8px 0;padding:8px 10px;background:#eef6f4;border:1px solid #cfe3df;border-radius:8px"><span id="selCnt" style="font-size:13px"></span><button class="btn-mini ok" id="bApprove">批量同意</button><button class="btn-mini no" id="bReject">批量拒绝</button><button class="btn-mini" id="bClear">清空选择</button></div>'
          + '<div class="table-wrap"><table class="admin-table"><thead><tr><th><input type="checkbox" id="selAll"/></th><th>用户名</th><th>姓名</th><th>单位</th><th>电话</th><th>邮箱</th><th>角色</th><th>状态</th><th>判定次数</th><th>最近使用</th><th>操作</th></tr></thead><tbody id="adminRows"></tbody></table></div>'
          + '<div class="pager"><button class="btn--soft" id="pgPrev">上一页</button><span id="pgInfo"></span><button class="btn--soft" id="pgNext">下一页</button></div>'
          + '<div id="editModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:99;align-items:center;justify-content:center"><div style="background:#fff;border-radius:12px;padding:20px;width:min(440px,92vw)"><div style="font-weight:700;margin-bottom:12px">编辑用户 <span id="emName" style="color:#888;font-weight:400"></span></div><div style="display:grid;gap:10px" id="emForm"></div><div style="display:flex;gap:8px;margin-top:14px;justify-content:flex-end"><button class="btn--soft" id="emCancel">取消</button><button class="btn btn--primary" id="emSave">保存</button></div><div id="emMsg" style="font-size:12px;color:#888;margin-top:8px"></div></div></div>';
        $('fltChips').querySelectorAll('button').forEach(function (b) {
          b.onclick = function () { ADMIN_CACHE.f = b.dataset.f; ADMIN_CACHE.page = 1; ADMIN_CACHE.sel = {}; renderAdmin('users'); };
        });
        var filtered = function () {
          var q = (ADMIN_CACHE.q || '').toLowerCase(), f = ADMIN_CACHE.f || 'all';
          return ADMIN_CACHE.list.filter(function (u) {
            if (f !== 'all' && u.status !== f) return false;
            if (!q) return true;
            return ((u.username || '') + (u.real_name || u.display_name || '') + (u.department || u.org || '') + (u.phone || '')).toLowerCase().indexOf(q) >= 0;
          });
        };
        var refreshBatch = function () {
          var ids = Object.keys(ADMIN_CACHE.sel).filter(function (k) { return ADMIN_CACHE.sel[k]; });
          var bar = $('batchBar');
          if (!bar) return;
          bar.style.display = ids.length ? 'flex' : 'none';
          var sc = $('selCnt'); if (sc) sc.textContent = '已选 ' + ids.length + ' 人';
          var sa = $('selAll'); if (sa) sa.checked = false;
        };
        var doBatch = function (action) {
          var ids = Object.keys(ADMIN_CACHE.sel).filter(function (k) { return ADMIN_CACHE.sel[k]; });
          if (!ids.length) { toast('请先勾选用户'); return; }
          askConfirm((action === 'approved' ? '批量同意 ' : '批量拒绝 ') + ids.length + ' 人？', '确定').then(function (ok) {
            if (!ok) return;
            api('/admin/users/batch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: ids, action: action }) }, 15000)
              .then(function (r) { if (!r.ok) throw new Error(r.message || '失败'); toast(r.message || '已处理 ' + ids.length + ' 人'); renderAdmin('users'); })
              .catch(function (e) { toast('批量操作失败：' + e.message); });
          });
        };
        var draw = function () {
          var flt = filtered();
          var per = ADMIN_CACHE.per, pages = Math.max(1, Math.ceil(flt.length / per));
          if (ADMIN_CACHE.page > pages) ADMIN_CACHE.page = pages;
          var s = (ADMIN_CACHE.page - 1) * per, rows = flt.slice(s, s + per);
          var cEl = $('adminCnt'); if (cEl) cEl.textContent = '共 ' + flt.length + ' 人';
          var pi = $('pgInfo'); if (pi) pi.textContent = ADMIN_CACHE.page + ' / ' + pages;
          var tb = $('adminRows');
          if (tb) tb.innerHTML = rows.map(function (u) {
            var stCls = { approved: 's-ok', pending: 's-wait', disabled: 's-no', rejected: 's-no' }[u.status] || '';
            var ck = ADMIN_CACHE.sel[u.id] ? ' checked' : '';
            var dis = u.role === 'admin' ? ' disabled' : '';
            var ops = '';
            if (u.status === 'pending' && u.role !== 'admin') ops += '<button class="btn-mini ok" data-act="approve" data-id="' + u.id + '">同意注册</button><button class="btn-mini no" data-act="reject" data-id="' + u.id + '">拒绝</button>';
            else if (u.role !== 'admin' && u.status === 'approved') ops += '<button class="btn-mini no" data-act="disable" data-id="' + u.id + '">禁用</button>';
            else if (u.role !== 'admin') ops += '<button class="btn-mini ok" data-act="enable" data-id="' + u.id + '">启用</button>';
            if (u.role !== 'admin') {
              ops += '<button class="btn-mini no" data-act="del" data-id="' + u.id + '" data-name="' + esc(u.username) + '">删除</button>';
            }
            ops += '<button class="btn-mini" data-act="edit" data-id="' + u.id + '">编辑</button>';
            return '<tr' + (u.status === 'pending' ? ' style="background:#fffbe8"' : '') + '><td><input type="checkbox" data-sel="' + u.id + '"' + ck + dis + '/></td><td>' + esc(u.username) + '</td><td>' + esc(u.real_name || u.display_name || '') + '</td><td>' + esc(u.department || u.org || '') + '</td><td>' + esc(u.phone || '') + '</td><td>' + esc(u.email || '') + '</td><td>' + esc(u.role === 'admin' ? '管理员' : '用户') + '</td><td><span class="' + stCls + '">' + (stTxt[u.status] || u.status) + '</span></td><td>' + (u.judge_count || u.usage_count || 0) + '</td><td>' + esc((u.last_usage_at || '').replace('T', ' ').slice(0, 16)) + '</td><td class="ops">' + ops + '</td></tr>';
          }).join('') || '<tr><td colspan="11">暂无数据</td></tr>';
          tb.querySelectorAll('input[data-sel]').forEach(function (c) {
            c.onchange = function () { ADMIN_CACHE.sel[c.dataset.sel] = c.checked; refreshBatch(); };
          });
          tb.querySelectorAll('.btn-mini').forEach(function (b) {
            b.onclick = function () {
              var act = b.dataset.act, id = b.dataset.id;
              if (act === 'edit') { openEdit(id); return; }
              if (act === 'del') {
                askConfirm('彻底删除用户 ' + b.dataset.name + '（含历史记录）？', '删除').then(function (ok) {
                  if (!ok) return;
                  api('/admin/users/' + id, { method: 'DELETE' }, 15000)
                    .then(function (r) { if (!r.ok) throw new Error(r.message || '失败'); toast('已删除用户 ' + b.dataset.name); renderAdmin('users'); })
                    .catch(function (e) { toast('删除失败：' + e.message); });
                });
                return;
              }
              var url = '/admin/users/' + id + '/' + act;
              var actCn = { approve: '同意', reject: '拒绝', disable: '禁用', enable: '启用' }[act] || '操作';
              var label = { approve: '同意该用户注册？', reject: '拒绝该用户注册？', disable: '禁用该用户？', enable: '启用该用户？' }[act] || '确定操作？';
              askConfirm(label, actCn).then(function (ok) {
                if (!ok) return;
                if (b.disabled) return;
                b.disabled = true;   // 防连点重复提交（渲染完成后按钮重建）
                api(url, { method: 'POST' }, 15000)
                  .then(function (r) { if (!r.ok) throw new Error(r.message || '失败'); toast('已' + actCn + '（ID ' + id + '）'); renderAdmin('users'); })
                  .catch(function (e) { b.disabled = false; toast('操作失败：' + e.message); });
              });
            };
          });
          refreshBatch();
        };
        var openEdit = function (id) {
          var u = ADMIN_CACHE.list.filter(function (x) { return String(x.id) === String(id); })[0] || {};
          var m = $('editModal'); if (!m) return;
          $('emName').textContent = '（' + (u.username || '') + '）';
          $('emMsg').textContent = '';
          $('emForm').innerHTML = '<label style="font-size:13px">用户名<input id="emU" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px" value="' + esc(u.username || '') + '"/></label>'
            + '<label style="font-size:13px">真实姓名<input id="emN" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px" value="' + esc(u.real_name || u.display_name || '') + '"/></label>'
            + '<label style="font-size:13px">单位<input id="emD" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px" value="' + esc(u.department || u.org || '') + '"/></label>'
            + '<label style="font-size:13px">电话<input id="emP" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px" value="' + esc(u.phone || '') + '"/></label>'
            + '<label style="font-size:13px">邮箱<input id="emE" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px" value="' + esc(u.email || '') + '"/></label>'
            + '<label style="font-size:13px">角色<select id="emR" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px"><option value="user"' + (u.role !== 'admin' ? ' selected' : '') + '>普通用户</option><option value="admin"' + (u.role === 'admin' ? ' selected' : '') + '>管理员</option></select></label>'
            + (u.role !== 'admin'
              ? '<label style="font-size:13px">当前密码<div style="display:flex;gap:8px;align-items:center;margin-top:4px"><span id="emPwCur" style="flex:1;padding:8px;border:1px solid #ddd;border-radius:8px;background:#fafafa;letter-spacing:2px">********</span><button type="button" class="btn--soft" id="emPwToggle" style="padding:8px 14px;cursor:pointer">查看</button></div></label>'
                + '<label style="font-size:13px">设置新密码（留空则不修改）<input id="emPw" type="password" placeholder="留空则不修改" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px"/></label>'
                + '<label style="font-size:13px">确认新密码<input id="emPw2" type="password" placeholder="再次输入新密码" style="display:block;width:100%;padding:8px;border:1px solid #ddd;border-radius:8px;margin-top:4px"/></label>'
              : '');
          m.style.display = 'flex';
          $('emCancel').onclick = function () { m.style.display = 'none'; };
          m.onclick = function (e) { if (e.target === m) m.style.display = 'none'; };
          var toggle = $('emPwToggle');
          if (toggle) {
            var shown = false;
            toggle.onclick = function () {
              if (!shown) {
                api('/admin/users/' + id + '/password', {}, 15000).then(function (r) {
                  if (!r.ok) { $('emMsg').textContent = '查看失败：' + (r.message || ''); return; }
                  shown = true;
                  $('emPwCur').textContent = r.password;
                  toggle.textContent = '隐藏';
                }).catch(function (e) { $('emMsg').textContent = '查看失败：' + e.message; });
              } else {
                shown = false;
                $('emPwCur').textContent = '********';
                toggle.textContent = '查看';
              }
            };
          }
          $('emSave').onclick = function () {
            var msg = $('emMsg');
            var np = ($('emPw') && $('emPw').value) || '';
            var np2 = ($('emPw2') && $('emPw2').value) || '';
            if (np && np.length < 6) { msg.textContent = '新密码至少6位'; return; }
            if (np && np !== np2) { msg.textContent = '两次输入的新密码不一致'; return; }
            msg.textContent = '保存中…';
            api('/admin/users/' + id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: $('emU').value.trim(), real_name: $('emN').value.trim(), department: $('emD').value.trim(), phone: $('emP').value.trim(), email: $('emE').value.trim(), role: $('emR').value }) }, 15000)
              .then(function (r) {
                if (!r.ok) throw new Error(r.message || '失败');
                if (!np) { m.style.display = 'none'; toast('已保存'); renderAdmin('users'); return; }
                return api('/admin/users/' + id + '/reset-password', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ new_password: np }) }, 15000)
                  .then(function (r2) {
                    if (!r2.ok) throw new Error(r2.message || '密码修改失败');
                    m.style.display = 'none';
                    toast('已保存，密码已更新');
                    renderAdmin('users');
                  });
              })
              .catch(function (e) { msg.textContent = '保存失败：' + e.message; });
          };
        };
        $('adminQ').oninput = function (e) { ADMIN_CACHE.q = e.target.value; ADMIN_CACHE.page = 1; draw(); };
        $('pgPrev').onclick = function () { if (ADMIN_CACHE.page > 1) { ADMIN_CACHE.page--; draw(); } };
        $('pgNext').onclick = function () { ADMIN_CACHE.page++; draw(); };
        $('selAll').onchange = function (e) {
          var on = e.target.checked;
          filtered().slice((ADMIN_CACHE.page - 1) * ADMIN_CACHE.per, ADMIN_CACHE.page * ADMIN_CACHE.per).forEach(function (u) {
            if (u.role !== 'admin') ADMIN_CACHE.sel[u.id] = on;
          });
          draw();
        };
        $('bApprove').onclick = function () { doBatch('approved'); };
        $('bReject').onclick = function () { doBatch('rejected'); };
        $('bClear').onclick = function () { ADMIN_CACHE.sel = {}; draw(); };
        draw();
      }).catch(function (e) { box.innerHTML = '<div class="err-box">加载失败：' + esc(e.message) + '</div>'; });
  }
  function renderHistoryPage() {
    var pg = $('historyPage'); if (!pg) return;
    pg.innerHTML = '<div class="card"><div class="card__label">我的历史记录（时间倒序，仅自己可见）'
      + '<span style="float:right;display:flex;gap:6px;align-items:center;flex-wrap:wrap">'
      + '<label style="font-size:13px;cursor:pointer;user-select:none"><input type="checkbox" id="histSelAll"/> 全选</label>'
      + '<button class="btn-mini no" id="histDelSel">删除选中</button>'
      + '<button class="btn-mini no" id="histDelAll">清空全部</button></span></div>'
      + '<div id="histList">加载中…</div></div>';
    var box = $('histList');
    var idsOf = function () {
      return Array.prototype.slice.call(box.querySelectorAll('.hist-ck:checked')).map(function (c) { return c.dataset.id; });
    };
    api('/history', {}, 15000).then(function (r) {
      var list = r.history || [];
      if (!list.length) { box.innerHTML = '暂无历史记录'; return; }
      // 20261117 UX 触控热区：.hist-ck 本体 13 → 36px（styles.css 自绘；审计 A-tap high），
      // 内联 left/top 由 10/13 改 2/1——让 20px 视觉框中心对齐原 13px 框中心（~19.5px）
      box.innerHTML = list.map(function (h) { return '<div class="hist-item" data-id="' + h.id + '"><input type="checkbox" class="hist-ck" data-id="' + h.id + '" title="选择此记录" style="position:absolute;left:2px;top:1px;cursor:pointer;z-index:2"/><div class="hist-item__time" style="padding-left:24px">' + esc((h.created_at || '').replace('T', ' ').slice(0, 16)) + ' · ' + h.image_count + ' 张' + (h.emergency_level ? ' · ' + esc(h.emergency_level) : '') + '<button class="hist-del" data-id="' + h.id + '" style="position:absolute;right:10px;top:10px;background:none;border:none;color:#bbb;cursor:pointer;font-size:15px" title="删除此记录">🗑</button></div><div class="hist-item__desc" style="padding-left:24px">' + esc((h.hazards || []).join ? h.hazards.join('、') : (h.hazards || h.description || '')) + '</div></div>'; }).join('');
      var selAll = $('histSelAll');
      selAll.onchange = function () {
        box.querySelectorAll('.hist-ck').forEach(function (c) { c.checked = selAll.checked; });
      };
      box.querySelectorAll('.hist-ck').forEach(function (c) {
        c.onclick = function (ev) { ev.stopPropagation(); };
      });
      var delOne = function (id) {
        return api('/history/' + id, { method: 'DELETE' }, 15000).then(function (res) {
          if (!res.ok) throw new Error(res.message || '删除失败');
        });
      };
      box.querySelectorAll('.hist-del').forEach(function (btn) {
        btn.onclick = function (ev) {
          ev.stopPropagation();
          askConfirm('确定删除这条历史记录？删除后本地文件中的该条内容同步移除，不可恢复。', '删除').then(function (ok) {
            if (!ok) return;
            delOne(btn.dataset.id)
              .then(function () { btn.closest('.hist-item').remove(); toast('已删除'); })
              .catch(function (e) { toast('删除失败：' + e.message); });
          });
        };
      });
      $('histDelSel').onclick = function () {
        var ids = idsOf();
        if (!ids.length) { toast('请先勾选要删除的记录'); return; }
        askConfirm('确定删除选中的 ' + ids.length + ' 条历史记录？删除后本地文件同步移除，不可恢复。', '删除').then(function (ok) {
          if (!ok) return;
          Promise.all(ids.map(delOne))
            .then(function () { toast('已删除 ' + ids.length + ' 条'); renderHistoryPage(); })
            .catch(function (e) { toast('删除失败：' + e.message); renderHistoryPage(); });
        });
      };
      $('histDelAll').onclick = function () {
        askConfirm('确定清空全部历史记录？删除后本地文件同步移除，不可恢复。', '清空').then(function (ok) {
          if (!ok) return;
          api('/history', { method: 'DELETE' }, 15000)
            .then(function (res) { if (!res.ok) throw new Error(res.message || '删除失败'); toast('已清空 ' + (res.deleted || 0) + ' 条'); renderHistoryPage(); })
            .catch(function (e) { toast('清空失败：' + e.message); });
        });
      };
      box.querySelectorAll('.hist-item').forEach(function (el) { el.onclick = function () {
        // 只读归档：在历史页内展开详情（照片+描述+结果），不进入判断页、不提供任何修改入口
        api('/history/' + el.dataset.id, {}, 15000).then(function (rec) {
          if (!rec.ok) throw new Error('加载失败');
          var pg = $('historyPage'); if (!pg) return;
          pg.innerHTML = '<div class="card"><div class="card__label">历史记录（只读快照，不可修改）'
            + '<button class="btn--soft" id="histBackBtn" style="float:right;padding:6px 18px;cursor:pointer">← 返回列表</button></div>'
            + '<div class="muted-note" style="font-size:12px;margin-top:4px">'
            + esc(((rec.meta || {}).created_at || '').replace('T', ' ').slice(0, 16))
            + ' · ' + ((rec.photos || []).length) + ' 张照片 · 紧急程度 ' + esc((rec.meta || {}).emergency_level || '—')
            + ' · 快照内容与识别完成时一致</div></div>'
            + '<div id="histDetailBody"></div>';
          if (G.renderHistoryDetailBox) G.renderHistoryDetailBox(document.getElementById('histDetailBody'), rec);
          var bb = $('histBackBtn'); if (bb) bb.onclick = function () { renderHistoryPage(); };
          try { history.replaceState(null, '', (isAdmin() ? '/admin/home' : '/user/home') + '#history'); } catch (e) {}
        }).catch(function (e) { toast('恢复失败：' + e.message); });
      }; });
    }).catch(function (e) { box.innerHTML = '加载失败：' + esc(e.message); });
  }
  var _origApi = api;
    api = function (path, opts, t) {
      return _origApi(path, opts, t).then(function (r) {
        if (r && r.ok === false && /未登录|登录已过期|请先登录/.test(r.message || '')) { saveToken(''); CURRENT = null; view('authPage'); }
        return r;
      }).catch(function (e) { if (/401/.test(e.message || '')) { saveToken(''); CURRENT = null; view('authPage'); } throw e; });
    };
    G.api = api;
  window.__ghzOnDone = function (j, desc) {
    if (!window.__ghzToken || !j || !j.output) return;
    var ht = j.output.hazard_type || {}; var es = j.output.emergency_screening || j.output.risk_assessment || {};
    // 同步保存现场照片缩略图（160px base64），历史详情只读展示用
    var photos = [];
    try {
      photos = (G.state.images || []).filter(function (im) { return im.status === 'ready' && im.thumb; })
        .map(function (im) { return im.thumb; });
    } catch (e) {}
    api('/history', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ description: desc || '', image_count: (G.state && G.state.images ? G.state.images.length : 0), hazards: ht.primary ? [ht.primary] : [], emergency_level: es.level || es.urgency_level || '', result: j, photos: photos }) }, 15000).catch(function () {});
  };
  // 供 app.js 跨路由协同：查询当前路由 / 识别状态变化时刷新导航角标
  window.__ghzCurrentRoute = function () { return ROUTE; };
  // W3：⑥修改按钮可见性需当前用户 id（/auth/me 出参含 id；登录/会话恢复后 CURRENT 就绪）
  window.__ghzCurrentUser = function () { return CURRENT; };
  window.__ghzRefreshNav = renderNav;
  // 供 v2_ui.js 项目卡等跳转复用 go()（统一写 hash + renderNav + renderRoute）
  window.__ghzNav = { go: go };
  // hash 直达/回退联动：URL hash 变化（不刷新页面）时同步切换视图
  window.addEventListener('hashchange', function () {
    if (!CURRENT) return;
    var h = (location.hash || '').replace('#', '');
    var v2 = window.__ghzV2;
    // v2 项目制路由群（#projects、#p/{pid}/…）先于旧白名单匹配（W1 路由树）
    if (v2 && v2.isV2Route && v2.isV2Route(h)) { if (h !== ROUTE) go(h); return; }
    var vUser = ['judge', 'history', 'profile'];
    var vAdmin = ['users', 'stats', 'judge', 'history', 'profile'];
    var valid = isAdmin() ? vAdmin : vUser;
    if (h && valid.indexOf(h) >= 0 && h !== ROUTE) go(h);
  });
  document.addEventListener('DOMContentLoaded', function () {
    var tl = $('tabLogin'); if (tl) tl.onclick = function () { switchAuthTab('login'); };
    var tr = $('tabReg'); if (tr) tr.onclick = function () { switchAuthTab('reg'); };
    // 20261127 用户反馈：回车不能登录。按钮已改 type=submit，登录统一走 form.onsubmit
    // 单一入口（保留 onclick 会让点击触发两次 doLogin：click + submit）
    // var lb = $('btnLogin'); if (lb) lb.onclick = doLogin;  ← 已移除，避免双触发
    var rf = $('regForm'); if (rf) rf.onsubmit = doRegister;
    var p1 = $('regPass'), p2 = $('regPass2'), rb2 = $('btnRegister'), am = $('authMsg');
    if (p1 && p2) { var chk = function () { if (p1.value && p2.value && p1.value !== p2.value) { if (am) am.textContent = '两次密码不一致'; if (rb2) rb2.disabled = true; } else { if (am && am.textContent === '两次密码不一致') am.textContent = ''; if (rb2) rb2.disabled = false; } }; p1.oninput = chk; p2.oninput = chk; }
    var lf = $('loginForm'); if (lf) lf.onsubmit = function (e) { e.preventDefault(); doLogin(); };
    var p = location.pathname;
    // 游客模式：URL ?guest=1 或本地标记（前端自动化测试统一入口 / 分享链接直达）。
    // 仅在**无登录态**时生效：已有 ghz_token 的页面（登录后 goto/hash 直达刷新）
    // 必须走下方会话恢复——否则游客标记会把已登录用户劫持回 judge，项目内路由
    // (#p/{pid}/…) 永远无法直达（W2 前端测试经此路径，真实用户分享链接同理）
    var qs = new URLSearchParams(location.search);
    var guest = qs.get('guest') === '1';
    try { if (localStorage.getItem('ghz_guest') === '1') { guest = true; } } catch (e) {}
    if (guest && window.__ghzToken) { guest = false; }   // 登录态优先于游客标记
    if (p === '/login' || p === '/register') { view('authPage'); switchAuthTab(p === '/register' ? 'reg' : 'login'); return; }
    if (guest) {
      // 游客直达主界面（前端自动化测试统一入口 / 分享链接直达）：
      // view() 仅在 'app' 时显示主布局，游客以游客身份进入"灾害判断"页
      CURRENT = CURRENT || { username: 'guest', real_name: '游客', role: 'guest' };
      renderUserBar(); view('app'); ROUTE = 'judge';
      renderNav(); renderRoute();
      return;
    }
    if ((p.indexOf('/user/') === 0 || p.indexOf('/admin/') === 0) && !window.__ghzToken) { view('authPage'); switchAuthTab('login'); return; }
    if (!window.__ghzToken) { view('authPage'); return; }
    // 会话恢复：仅"明确未登录"(401/响应 ok=false)才清 token 回登录页；
    // 429 限流/断网/超时等临时错误保留 token，自动重试一次，仍失败则提示稍后刷新
    var meRetry = 0;
    var restoreSession = function () {
      api('/auth/me', {}, 15000).then(function (r) {
        if (!r.ok || !r.user) { saveToken(''); CURRENT = null; view('authPage'); switchAuthTab('login'); return; }
        CURRENT = r.user; _resetNavSession(); enterByRole();
      }).catch(function (e) {
        var msg = String((e && e.message) || '');
        if (/401|未登录|登录已过期/.test(msg)) { saveToken(''); CURRENT = null; view('authPage'); switchAuthTab('login'); return; }
        if (meRetry++ < 2) { setTimeout(restoreSession, 1500 * meRetry); return; } // 临时错误：退避重试
        view('authPage');
        var m = $('authMsg'); if (m) m.textContent = '网络异常，会话恢复失败，请检查网络后刷新重试（登录状态已保留）';
      });
    };
    restoreSession();
  });
})();
