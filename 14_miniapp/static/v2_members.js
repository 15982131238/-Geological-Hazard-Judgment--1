// 14_miniapp/static/v2_members.js — W5：⑨成员管理 screen-members（定稿 L183-195、D17、§二权限矩阵）
// 数据：GET /projects/{pid}/members?include_pending=1（project_routes.py:136-156，
// members 出参含 role_label='创建者'/'成员'+org/department；pending=未过期待接受邀请）。
// 管理门控：my_role∈{owner,admin}（读 GET /projects/{pid} 出参 my_role）——admin 超集
// 为已登记取舍（invite_routes.py:159-160/决策 #50，与定稿 L30「仅项目创建者」的差异
// 以代码现状为准，后端 DELETE members 走 require_project_admin 同口径）。
// 移除即时生效提示；owner 不可被移出/不能移除自己（后端 409，前端按行隐藏+文案兜底）。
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

  var MEM = { pid: null, myRole: 'member', members: [], pending: [], projectName: '', seq: 0 };

  function renderMembers(main, pid) {
    pid = String(pid);
    MEM.pid = pid; MEM.myRole = 'member'; MEM.members = []; MEM.pending = [];
    main.innerHTML = '<div id="memBox"><div class="loading"><div class="spinner"></div>'
      + '<div>正在加载成员…</div></div></div>';

    // 请求代数守卫（W5 评审 #11，仿 v2_invite SRCH.seq）：跨项目快速切换时丢弃
    // 旧 pid 的在途响应——MEM 为模块级单例，无守卫则 myRole/members 被旧请求短暂污染
    var seq = ++MEM.seq;
    callApi('/api/v2/projects/' + pid, {}, 15000).then(function (r) {
      if (!$('memBox') || seq !== MEM.seq) return;   // 悬挂回调守卫 + 过期响应丢弃
      MEM.myRole = (r && r.my_role) || 'member';
      MEM.projectName = ((r && r.project) || {}).name || '';
      var head = $('memHead');
      if (head) head.textContent = '成员 · ' + MEM.projectName;
      return callApi('/api/v2/projects/' + pid + '/members?include_pending=1', {}, 15000);
    }).then(function (r) {
      if (!r || !$('memBox') || seq !== MEM.seq) return;
      MEM.members = r.members || [];
      MEM.pending = r.pending || [];
      draw();
    }).catch(function (e) {
      var box = $('memBox');
      if (!box || seq !== MEM.seq) return;
      var st = e && e.status;
      var detail = esc(String(e.message || e));   // 纵深防御：detail 过 esc（W5 评审口径拉齐）
      box.innerHTML = '<div class="card"><div class="err-box">'
        + (st === 404
          ? '无权访问该项目或项目不存在。若你曾加入过该项目，可能已被移出，请联系项目创建者。'
          : ('成员加载失败：' + detail))
        + '</div>'
        + (st === 404
          ? '<button type="button" class="btn btn--primary" id="memBackProjects" style="margin-top:12px">← 返回我的项目</button>'
          : '<button type="button" class="btn btn--primary" id="memRetry" style="margin-top:12px">重试</button>')
        + '</div>';
      var back = $('memBackProjects');
      if (back) back.onclick = function () { go('projects'); };
      var rb = $('memRetry');
      if (rb) rb.onclick = function () { renderMembers(main, pid); };
    });
  }

  function canManage() { return MEM.myRole === 'owner' || MEM.myRole === 'admin'; }

  function draw() {
    var box = $('memBox');
    if (!box) return;
    var manage = canManage();
    var me = window.__ghzCurrentUser ? window.__ghzCurrentUser() : null;
    var h = '<div class="map-topbar"><button type="button" class="map-back" id="memBack" aria-label="返回地图">←</button>'
      + '<span class="map-topbar__name" id="memHead">成员</span>'
      + '<span class="map-topbar__ops"></span></div>';

    // 成员列表：姓名(+账号名)+单位+身份标注（定稿 L189-191）
    h += '<div class="card"><div class="card__label">成员（' + MEM.members.length + '）</div>';
    MEM.members.forEach(function (m) {
      var isSelf = !!(me && me.id != null && Number(m.user_id) === Number(me.id));
      var isOwnerRow = m.role === 'owner';
      h += '<div class="mem-item">'
        + '<div class="mem-item__name">' + esc(m.display_name || m.username || '')
        + (m.username ? ' <span class="mem-item__acct">(' + esc(m.username) + ')</span>' : '')
        + ' <span class="mem-item__role">' + esc(m.role_label || '成员') + '</span></div>'
        + '<div class="mem-item__dept">' + esc(m.department || m.org || '—') + '</div>'
        + (manage && !isOwnerRow && !isSelf
          ? '<button type="button" class="btn-mini no mem-remove" data-uid="' + esc(m.user_id)
            + '" data-name="' + esc(m.display_name || m.username || '') + '">移除</button>'
          : (isSelf ? '<span class="mem-item__self">（我）</span>' : ''));
      h += '</div>';
    });
    h += '</div>';

    // 待接受（include_pending=1 的未过期待接受邀请；定稿 L191「王五（待接受）」）
    if (MEM.pending.length) {
      h += '<div class="card"><div class="card__label">待接受（' + MEM.pending.length + '）</div>';
      MEM.pending.forEach(function (p) {
        h += '<div class="mem-item">'
          + '<div class="mem-item__name">' + esc(p.display_name || p.username || '')
          + (p.username ? ' <span class="mem-item__acct">(' + esc(p.username) + ')</span>' : '')
          + ' <span class="mem-item__role mem-item__role--pending">待接受</span></div>'
          + '<div class="mem-item__dept">' + esc(p.department || '—') + '</div>'
          + '</div>';
      });
      h += '</div>';
    }

    // ＋邀请成员：仅创建者/管理员可见（admin 超集为已登记取舍）
    if (manage) {
      h += '<button type="button" class="btn btn--primary map-cta" id="memInvite">＋ 邀请成员</button>';
    } else {
      h += '<div class="muted-note res-readonly-note">仅项目创建者可邀请成员、移除成员</div>';
    }

    box.innerHTML = h;
    $('memBack').onclick = function () {
      // 返回只消费来路栈、不压栈（经 go() 会把刚离开的屏压回栈，来回跳）
      window.__ghzNavBack('p/' + MEM.pid + '/map');
    };
    var inv = $('memInvite');
    if (inv) inv.onclick = function () { go('p/' + MEM.pid + '/invite'); };

    box.querySelectorAll('.mem-remove').forEach(function (b) {
      b.onclick = function () {
        if (b.disabled) return;
        // 移除即时生效提示（定稿 L194）；页面内确认框（原生 confirm 在内嵌浏览器不可用）
        window.__ghz.confirmBox('移除后 ' + (b.dataset.name || '该成员') + ' 将立即失去本项目的访问权（即时生效）。确定移除？', '移除')
          .then(function (okd) {
        if (!okd) return;
        b.disabled = true;
        callApi('/api/v2/projects/' + MEM.pid + '/members/' + b.dataset.uid, { method: 'DELETE' }, 15000)
          .then(function () {
            toast('已移除（即时生效）');
            renderMembers($('main'), MEM.pid);
          })
          .catch(function (e) {
            b.disabled = false;
            var st = e && e.status;
            // owner 不可移出/不能移除自己 → 409（project_routes.py:175-182）
            var msg = (st === 409) ? '无法移除：创建者不可被移出，也不能移除自己'
              : (st === 404 ? '该成员已不在项目中' : ('移除失败：' + String((e && e.message) || e)));
            toast(msg);
          });
          });   // confirmBox.then 收口
      };
    });
  }

  window.__ghzV2Members = { renderMembers: renderMembers };
})();
