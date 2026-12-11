// 14_miniapp/static/v2_invite.js — W5：⑩邀请搜索 screen-invite-search + 邀请红点接受路径
// （定稿 L197-218、D17、§二权限矩阵）
// ⑩数据：GET /users/search?q=&department=&project_id=&limit=20（**必须带 project_id**
// ——invite_routes.py:141-152：不带则 member_status 恒 ''，已加入/待接受者会被渲染成
// 可邀请；定稿 L218 数据行缺 project_id 属文档口径缺口，以代码现状为准，取舍登记）。
// 部门下拉=GET /users/departments?project_id=（进屏取一次本地缓存，invite_routes.py:190-214）。
// 搜索防抖 ≥300ms（invite_routes.py:199-201：与部门下拉共用额度 10 次/分，429→中文文案）；
// 条目=姓名+部门/单位+账号名（出参恒无 phone，定稿 L213）；三态 joined=已加入/
// invited_pending=待接受（按钮禁用不可重复邀请）/invitable=可邀请（定稿 L214）；
// 409 code 映射：invite_cooldown/invite_duplicate/already_member；has_more→收窄提示；
// 找不到→「确认对方已注册并通过管理员审核；否则请对方先在网页版注册」（定稿 L215）。
// 红点接受路径：#invitations（W1 注册的主界面级路由）=GET /invitations?status=pending
// 列表 → 接受 POST /invitations/{iid}/accept（回①项目立即出现，定稿 UI 验收 L258）/
// 拒绝 /reject（拒后 7 天冷却）→ 刷新红点（refreshBadge(force)）。
// G2 部门联动（2026-11-15 owner 裁决）：部门下拉 onchange 即触发候选查询（携带
// department，关键词可空——后端 q 空 + department 非空已放行）；「全部部门」=不带
// department（仅在有关键词时可用）；部门行另有「全部成员（清除筛选）」=清空部门+
// 清空关键词并回引导态；关键词与部门双空不发请求（零条件全目录枚举不存在）。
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

  // 409 code → 中文（语义对齐 minipapp/utils/api.js:28-37，措辞按 web 端口径；
  // invite_routes.py:150-152 三码 + 同为 409 的边缘码，未列码落通用兜底）
  var INVITE_CODE_MSG = {
    invite_cooldown: '对方近期拒绝过邀请，7 天后方可再次邀请',
    invite_duplicate: '已有一条待接受的邀请，等待对方处理',
    already_member: '对方已是项目成员',
    too_many_pending: '对方待处理的邀请过多，请稍后再试',
    membership_conflict: '对方成员状态已变化，请刷新后重试',
    project_not_active: '项目已归档，无法发送邀请'
  };
  var INVITE_409_FALLBACK = '邀请无法发送：对方状态或项目状态已变化';

  // ====== ⑩ 邀请搜索 ======
  // G2 部门联动（owner 2026-11-15 裁决）：部门下拉与关键词共用同一防抖入口与 320ms
  // 口径；「选好部门即见该部门成员」= q 可空 + department 锚定（后端
  // invite_routes.users_search 已同步放行「q 空 + department 非空」）。
  // 「全部部门」=不带 department 参数，但**仅在有关键词时**可用；关键词与部门双空
  // 一律不发请求（零条件全目录枚举不存在），只给引导文案。
  var SRCH = { pid: null, q: '', dept: '', timer: null, seq: 0 };
  var GUIDE_TXT = '请选择具体部门，或输入姓名/账号关键词搜索';
  // 「全部成员」快捷入口（G2 需求②）：哨兵值不进 department 参数——选中即清空部门 +
  // 清空搜索词并刷新。按 owner 裁决（零条件全目录枚举不存在）刷新落引导态，
  // 语义 =「清除筛选、回到初始视图」，不是「列出全站所有人」。
  var INV_ALL = '__all_members__';

  function hasCriteria() { return !!(SRCH.q || SRCH.dept); }

  function renderGuide() {
    var box = $('invResults');
    if (!box) return;
    box.innerHTML = '<div class="card"><div class="muted-note">' + GUIDE_TXT + '</div></div>';
  }

  // 统一防抖入口（输入框 oninput / 部门 onchange 共用）：320ms 内多次触发只发一条；
  // 双空条件不发请求、且 seq++ 作废在途响应（切回「全部部门」时旧结果不得残留）
  function scheduleSearch() {
    if (SRCH.timer) { clearTimeout(SRCH.timer); SRCH.timer = null; }
    if (!hasCriteria()) {
      SRCH.seq++;
      renderGuide();
      return;
    }
    SRCH.timer = setTimeout(function () { doSearch(); }, 320);
  }

  function renderInvite(main, pid) {
    pid = String(pid);
    SRCH.pid = pid; SRCH.q = ''; SRCH.dept = ''; SRCH.seq = 0;
    if (SRCH.timer) { clearTimeout(SRCH.timer); SRCH.timer = null; }
    main.innerHTML =
      '<div class="map-topbar"><button type="button" class="map-back" id="invBack" aria-label="返回成员">←</button>'
      + '<span class="map-topbar__name">邀请成员</span><span class="map-topbar__ops"></span></div>'
      + '<div class="card">'
      + '<input id="invQ" class="proj-input" type="text" maxlength="100" '
      + 'placeholder="输入姓名或账号搜索（如输「张」出所有含张的）"/>'
      + '<div class="pt-form__row"><span class="pt-form__k">部门</span>'
      + '<select id="invDept" class="proj-input" style="flex:1">'
      + '<option value="">全部部门（需输入关键词）</option>'
      + '<option value="' + INV_ALL + '">全部成员（清除筛选）</option>'
      + '</select></div>'
      + '<div class="muted-note" style="margin-top:6px">选择部门即可查看该部门成员；选「全部部门」请先输入姓名或账号关键词</div>'
      + '<div class="muted-note" id="invDeptMsg" style="margin-top:2px"></div>'
      + '</div>'
      + '<div id="invResults"><div class="card"><div class="muted-note">' + GUIDE_TXT + '</div></div></div>';

    $('invBack').onclick = function () {
      // 返回只消费来路栈、不压栈（经 go() 会把刚离开的屏压回栈，来回跳）
      window.__ghzNavBack('p/' + pid + '/members');
    };

    // 纵深防御门控（W5 评审 #9）：定稿§三 L44 规定⑩仅由⑨创建者入口进入——普通成员
    // 直链进⑩可搜索但点邀请才被后端 403 兜住，改为进屏即按 my_role 渲染只读态
    // （与⑨只读说明口径一致；admin 超集为已登记取舍）。置于 innerHTML 渲染之后，
    // 守卫查 #invResults/#invQ 才有效
    callApi('/api/v2/projects/' + pid, {}, 15000).then(function (r) {
      if (!$('invResults')) return;   // 悬挂回调守卫：切屏后响应到达不覆盖新屏
      var role = (r && r.my_role) || 'member';
      if (role !== 'owner' && role !== 'admin') {
        var box = $('invResults');
        box.innerHTML = '<div class="card"><div class="muted-note res-readonly-note">'
          + '仅项目创建者可邀请成员。'
          + '</div><button type="button" class="btn--soft map-cta" id="invDeniedBack" style="width:100%">← 返回成员</button></div>';
        var bb = $('invDeniedBack');
        if (bb) bb.onclick = function () { window.__ghzNavBack('p/' + pid + '/members'); };
      }
    }).catch(function () {});   // 门控预检失败不阻塞搜索（后端邀请 403 兜底）

    // 部门下拉：进屏取一次（invite_routes.py:199-201 口径——本地缓存，不随搜索重复拉）
    callApi('/api/v2/users/departments?project_id=' + pid, {}, 15000).then(function (r) {
      var sel = $('invDept');
      if (!sel) return;
      ((r && r.departments) || []).forEach(function (d) {
        var opt = document.createElement('option');
        opt.value = d; opt.textContent = d;
        sel.appendChild(opt);
      });
    }).catch(function () {
      // G2：部门下拉是「选部门即见人」的入口，加载失败必须明示（否则用户只看到
      // 空下拉，会重演「选了部门没反应」的错觉）；关键词搜索不受影响
      var note = $('invDeptMsg');
      if (note) note.textContent = '部门加载失败，可直接输入姓名/账号搜索；返回成员页重进可重试';
    });

    // 防抖 320ms（≥300ms 口径；与部门下拉共用搜索额度 10 次/分）；
    // 输入与部门切换共用 scheduleSearch（G2）：任一条件非空才发，双空只给引导
    $('invQ').oninput = function () {
      SRCH.q = $('invQ').value.trim();
      scheduleSearch();
    };
    // G2 部门联动：切换部门立即（防抖 320ms 后）触发候选查询，携带 department；
    // 「全部部门」= 清空 department（有 关键词时才发请求）。
    // 哨兵值 __all__ =「全部成员」快捷复位：清空部门 + 清空搜索词（按裁决不发起
    // 零条件全目录请求，落引导态），见 INV_ALL.
    $('invDept').onchange = function () {
      var v = $('invDept').value;
      if (v === INV_ALL) {
        SRCH.dept = ''; SRCH.q = '';
        var inp = $('invQ');
        if (inp) inp.value = '';
        $('invDept').value = '';
        SRCH.seq++;                 // 作废在途响应（复位后旧结果不得残留）
        if (SRCH.timer) { clearTimeout(SRCH.timer); SRCH.timer = null; }
        renderGuide();
        return;
      }
      SRCH.dept = v;
      scheduleSearch();
    };
  }

  function doSearch() {
    var box = $('invResults');
    if (!box) return;
    var seq = ++SRCH.seq;
    if (!hasCriteria()) {
      // 双空（无关键词且未选具体部门）：不发请求（后端 400 闸门同口径），
      // 省共用搜索额度，并给出可操作引导
      renderGuide();
      return;
    }
    box.innerHTML = '<div class="card"><div class="loading"><div class="spinner"></div><div>搜索中…</div></div></div>';
    var q = new URLSearchParams();
    q.set('q', SRCH.q);
    q.set('project_id', SRCH.pid);   // 定稿 L218 口径缺口补齐：必须带（三态由后端填充）
    q.set('limit', '20');            // 后端封顶 20（防截断口径，定稿 L212 单字命中面大）
    if (SRCH.dept) q.set('department', SRCH.dept);
    callApi('/api/v2/users/search?' + q.toString(), {}, 15000).then(function (r) {
      if (!box || seq !== SRCH.seq) return;   // 过期响应丢弃（防抖后仍可能乱序）
      drawResults(r || {});
    }).catch(function (e) {
      if (!box || seq !== SRCH.seq) return;
      var st = e && e.status;
      box.innerHTML = '<div class="card"><div class="err-box">'
        + (st === 429 ? '搜索过于频繁，请稍候重试'
          : (st === 404 ? '无权访问该项目或项目不存在' : ('搜索失败：' + esc(String(e.message || e)))))
        + '</div></div>';
    });
  }

  function drawResults(r) {
    var box = $('invResults');
    if (!box) return;
    var users = r.users || [];
    if (!users.length) {
      // 定稿 L215 找不到人引导
      box.innerHTML = '<div class="card"><div class="muted-note">'
        + '未找到匹配的用户。请确认对方已注册并通过管理员审核；否则请对方先在网页版注册。</div></div>';
      return;
    }
    var ST_TXT = { joined: '已加入', invited_pending: '待接受', invitable: '' };
    var h = '<div class="card"><div class="card__label">搜索结果（' + users.length + ' 人）</div>';
    users.forEach(function (u) {
      var status = u.member_status || 'invitable';
      var joinedOrPending = (status === 'joined' || status === 'invited_pending');
      // 定稿 L213：姓名 + 部门/单位 + 账号名；出参恒无 phone，不显示手机号
      h += '<div class="mem-item">'
        + '<div class="mem-item__name">' + esc(u.display_name || u.username || '')
        + ' <span class="mem-item__acct">(' + esc(u.username || '') + ')</span></div>'
        + '<div class="mem-item__dept">' + esc(u.department || u.org || '—') + '</div>'
        + (joinedOrPending
          ? '<button type="button" class="btn--soft" disabled>' + ST_TXT[status] + '</button>'
          : '<button type="button" class="btn-mini ok inv-send" data-uid="' + esc(u.user_id)
            + '" data-name="' + esc(u.display_name || u.username || '') + '">邀请</button>')
        + '</div>';
    });
    h += '</div>';
    // has_more（invite_routes.py:184-186）：仅显示前 N 条提示
    if (r.has_more) {
      h += '<div class="muted-note" style="margin-top:-6px">仅显示前 ' + users.length
        + ' 条，请用部门筛选收窄</div>';
    }
    box.innerHTML = h;
    box.querySelectorAll('.inv-send').forEach(function (b) {
      b.onclick = function () {
        if (b.disabled) return;
        b.disabled = true; b.textContent = '邀请中…';
        callApi('/api/v2/projects/' + SRCH.pid + '/invitations', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_id: Number(b.dataset.uid) })
        }, 15000).then(function () {
          toast('已发送邀请，待对方接受');
          b.textContent = '待接受'; b.disabled = true;   // 本地置待接受（不可重复邀请）
        }).catch(function (e) {
          b.disabled = false; b.textContent = '邀请';
          // 409 code → 中文（invite_routes.py:150-152 三码）；429 频控；其余通用
          var msg;
          if (e && e.code && INVITE_CODE_MSG[e.code]) msg = INVITE_CODE_MSG[e.code];
          else if (Number(e && e.status) === 409) msg = INVITE_409_FALLBACK;
          else if (Number(e && e.status) === 403) msg = '仅项目创建者可邀请成员';   // 与⑨只读说明口径一致
          else if (Number(e && e.status) === 429) msg = '操作过于频繁，请稍候重试';
          else msg = '邀请失败：' + esc(String((e && e.message) || e));
          toast(msg);
        });
      };
    });
  }

  // ====== 邀请红点接受路径（#invitations 主界面级，定稿 L217/§四⑩ 对方接受路径）======
  function renderInvitations(main) {
    main.innerHTML = '<div id="inotBox"><div class="loading"><div class="spinner"></div>'
      + '<div>正在加载邀请…</div></div></div>';
    callApi('/api/v2/invitations?status=pending', {}, 15000).then(function (r) {
      var box = $('inotBox');
      if (!box) return;
      var list = (r && r.invitations) || [];
      if (!list.length) {
        box.innerHTML = '<div class="map-topbar"><span class="map-topbar__name">邀请通知</span>'
          + '<span class="map-topbar__ops"></span></div>'
          + '<div class="card"><div class="muted-note">暂无待处理的邀请。</div>'
          + '<button type="button" class="btn--soft map-cta" id="inotBack" style="width:100%">← 返回我的项目</button></div>';
        var bb = $('inotBack');
        if (bb) bb.onclick = function () { go('projects'); };
        return;
      }
      var h = '<div class="map-topbar"><span class="map-topbar__name">邀请通知</span>'
        + '<span class="map-topbar__ops"></span></div>'
        + '<div class="card"><div class="card__label">待处理邀请（' + list.length + '）</div>';
      list.forEach(function (inv) {
        var proj = inv.project || {};
        var who = inv.inviter || {};
        var iname = who.display_name || who.username || '';
        var when = String(inv.created_at || '').replace('T', ' ').slice(0, 16);
        h += '<div class="mem-item">'
          + '<div class="mem-item__name">' + esc(proj.name || '未知项目')
          + ' <span class="mem-item__acct">邀请人：' + esc(iname) + '</span></div>'
          + '<div class="mem-item__dept">' + esc(when) + '</div>'
          + '<div class="proj-form-actions">'
          + '<button type="button" class="btn btn--primary" id="inotAcc_' + esc(inv.id)
          + '" style="width:auto;padding:8px 22px">接受</button>'
          + '<button type="button" class="btn--soft" id="inotRej_' + esc(inv.id)
          + '" style="width:auto">拒绝</button>'
          + '</div></div>';
      });
      h += '</div>';
      box.innerHTML = h;
      list.forEach(function (inv) {
        var acc = $('inotAcc_' + inv.id), rej = $('inotRej_' + inv.id);
        if (acc) acc.onclick = function () {
          acc.disabled = true; rej.disabled = true;
          callApi('/api/v2/invitations/' + inv.id + '/accept', { method: 'POST' }, 15000)
            .then(function () {
              toast('已加入项目');
              if (window.__ghzV2) { try { window.__ghzV2.refreshBadge(true); } catch (e) {} }
              // 定稿 UI 验收 L258：接受后项目立即出现在项目列表
              go('projects');
            })
            .catch(function (e) {
              acc.disabled = false; rej.disabled = false;
              toast((e && e.status === 409) ? '该邀请已处理或已过期' : ('接受失败：' + String(e.message || e)));
              // 悬挂回调守卫（W5 评审 #10）：请求挂起期间用户已切走时不重绘覆盖新屏
              var cr = window.__ghzCurrentRoute ? window.__ghzCurrentRoute() : '';
              if (cr === 'invitations') renderInvitations($('main'));
            });
        };
        if (rej) rej.onclick = function () {
          // 页面内确认框（原生 confirm 在内嵌浏览器不可用）
          window.__ghz.confirmBox('拒绝后对方 7 天内不可再次邀请您。确定拒绝？', '拒绝').then(function (okd) {
          if (!okd) return;
          acc.disabled = true; rej.disabled = true;
          callApi('/api/v2/invitations/' + inv.id + '/reject', { method: 'POST' }, 15000)
            .then(function () {
              toast('已拒绝');
              if (window.__ghzV2) { try { window.__ghzV2.refreshBadge(true); } catch (e) {} }
              renderInvitations($('main'));
            })
            .catch(function (e) {
              acc.disabled = false; rej.disabled = false;
              toast((e && e.status === 409) ? '该邀请已处理或已过期' : ('拒绝失败：' + String(e.message || e)));
            });
          });   // confirmBox.then 收口
        };
      });
    }).catch(function (e) {
      var box = $('inotBox');
      if (!box) return;
      box.innerHTML = '<div class="card"><div class="err-box">邀请加载失败：' + esc(String(e.message || e))
        + '</div><button type="button" class="btn btn--primary" id="inotRetry" style="margin-top:12px">重试</button></div>';
      var rb = $('inotRetry');
      if (rb) rb.onclick = function () { renderInvitations($('main')); };
    });
  }

  window.__ghzV2Invite = { renderInvite: renderInvite, renderInvitations: renderInvitations, INVITE_CODE_MSG: INVITE_CODE_MSG };
})();
