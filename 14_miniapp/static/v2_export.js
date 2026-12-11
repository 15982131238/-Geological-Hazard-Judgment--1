// 14_miniapp/static/v2_export.js — W4：⑧筛选与导出 screen-export（定稿 L168-181、D4/D16）
// 四筛选可组合（点位/判别人/标签/时间）+ 实时命中数 + 同参导出 xlsx。
// 【Blob 下载取舍（工单登记）】/api/v2 全部经 _auth_v2 仅认 Authorization 头
// （project_auth.py:239-243），跨页导航请求（window.open/a[href]）无法带令牌；
// query 传 token 会进浏览器历史/代理日志且需改后端，不采。实现=fetch（带 Bearer）
// → res.blob() → URL.createObjectURL → a[download] 点击 → URL.revokeObjectURL。
// 文件名优先取响应 Content-Disposition filename* UTF-8 名（'{项目名}_{YYYYMMDDHHmm}.xlsx'，
// record_routes.py:181-189），回退 ASCII 名 records_p{pid}_{stamp}.xlsx。
// 时间预设基准=同接口 /records 出参 server_today（服务端日历日，record_routes.py:209-210），
// 不取设备本地日历日。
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

  var ST = { pid: null, point: '', owner: '', tags: [], preset: '', from: '', to: '',
             today: '', owners: [], busy: false,
             // G1：⑧批量选择/删除/导出所选状态。
             // sel=已勾选 task_id 集合（**文本主键**，实库 project_tasks.task_id TEXT
             // PRIMARY KEY，形如 ts_6bd10f1e0add——绝不转整数）；drawResults 每次
             // refreshCount 都会整体重写 innerHTML，勾选态必须存这里再从 ST.sel 回填，
             // 不能依赖 DOM。total=当前筛选命中总数；lastQuery=当前筛选参数串（全选
             // 拉全量 id 时复用同一来源）；selBusy=全选分批拉取在途；delBusy=删除在途；
             // selErr=全选失败文案。
             sel: {}, total: 0, lastQuery: '', selBusy: false, delBusy: false, selErr: '' };
  // 选择集导出复用 doExport（fetchBlob/下载/错误分档单文件复用）。doExport 需保持
  // 零参逐字绑定 #expBtn（既有测试钉死），故用同步设置/立即消费的临时上下文传参；
  // JS 单线程，exportSelected → doExport 同栈执行，不存在并发串值。
  var EXPORT_OVERRIDE = null;
  var SEL_SEQ = 0;     // G1：选择集代际——筛选变化/取消全选/重进屏时递增，作废在途全选拉取
  // G1（打回修复）：查询代际。筛选真正改变 / server_today 到达使日期参数生效时递增；
  // 旧 DOM 的复选框/全选/行处理器捕获旧代际后一律不再写选择集，且 beginQuery 会
  // 立即把结果区换成加载态、ST.total 归零——弱网下旧行不可再被勾选/删除。
  var QUERY_SEQ = 0;
  var SEL_EPOCH = 0;   // 当前选择集所属查询代际（exportSelected/deleteSelected 用）
  // RCA #5：后端 409 返回的已定稿 task_id 集合。命中行加「已定稿，不可删」徽标、
  // 禁止勾选/单删，并从 ST.sel 剔除；其余选中项保留，用户可重试删除其余记录。
  // 跨筛选保留（同一批记录仍定稿），重进屏时清空。
  var FROZEN = {};

  // ====== 同参拼接：命中数查询与导出共用（与 /records 同一 WHERE 的前端保证）======
  function buildQuery() {
    var q = new URLSearchParams();
    if (ST.point) q.set('point_id', ST.point);
    if (ST.owner) q.set('owner_uid', ST.owner);
    (ST.tags || []).forEach(function (t) { q.append('tag', t); });
    // 时间预设以服务端日历日为基准（server_today），不用设备本地日；
    // 基准未就绪时 today/month 不发日期参数（空串会被后端当不筛、'-01' 会 400）
    if (ST.preset === 'today' && ST.today) { q.set('date_from', ST.today); q.set('date_to', ST.today); }
    else if (ST.preset === 'month' && ST.today) { q.set('date_from', ST.today.slice(0, 7) + '-01'); q.set('date_to', ST.today); }
    else if (ST.preset === 'custom') {
      if (ST.from) q.set('date_from', ST.from);
      if (ST.to) q.set('date_to', ST.to);
    }
    return q;
  }

  function renderExport(main, pid) {
    pid = String(pid);
    // 同 pid 再次进入（⑧搜索→②核对→⋱返回⑧ 的往返对比场景，云端实测反馈③评审）
    // 保留上次四筛选；仅 pid 变化才重置。ST.today（服务端日历日基准）跨进入复用
    if (ST.pid !== pid) {
      ST.point = ''; ST.owner = ''; ST.tags = []; ST.preset = '';
      ST.from = ''; ST.to = ''; ST.today = '';
    }
    ST.pid = pid; ST.busy = false; ST.filename = '';
    // G1：每次进屏都从零开始选择集（选择是瞬态操作，不跨屏保留）；并作废上一次
    // 进屏可能仍在途的全选拉取，防旧响应把勾选回填到新屏。
    ST.sel = {}; ST.total = 0; ST.lastQuery = '';
    ST.selBusy = false; ST.delBusy = false; ST.selErr = '';
    FROZEN = {};
    SEL_SEQ++;
    QUERY_SEQ++;
    SEL_EPOCH = QUERY_SEQ;
    main.innerHTML =
      '<div class="map-topbar"><button type="button" class="map-back" id="expBack" aria-label="返回地图">←</button>'
      + '<span class="map-topbar__name">筛选与导出</span><span class="map-topbar__ops"></span></div>'
      + '<div class="card">'
      + '<div class="pt-form__row"><span class="pt-form__k">点位</span>'
      + '<select id="expPoint" class="proj-input" style="flex:1"><option value="">全部点位</option></select></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">判别人</span>'
      + '<select id="expOwner" class="proj-input" style="flex:1"><option value="">全部判别人</option></select></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">标签</span>'
      + '<div class="exp-chips" id="expTags"><span class="muted-note">加载中…</span></div></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">时间</span>'
      + '<div class="exp-time" id="expTime">'
      + '<label class="exp-time__opt"><input type="radio" name="expPreset" value="" checked/>全部</label>'
      + '<label class="exp-time__opt"><input type="radio" name="expPreset" value="today"/>今日</label>'
      + '<label class="exp-time__opt"><input type="radio" name="expPreset" value="month"/>本月</label>'
      + '<label class="exp-time__opt"><input type="radio" name="expPreset" value="custom"/>自定义</label>'
      + '</div></div>'
      + '<div class="exp-custom" id="expCustom" style="display:none">'
      + '<label>从 <input type="date" id="expFrom" class="proj-input"/></label>'
      + '<label>至 <input type="date" id="expTo" class="proj-input"/></label>'
      + '<span class="muted-note" id="expTodayHint"></span></div>'
      + '</div>'
      + '<div class="card exp-count-card"><span id="expCount">符合条件：统计中…</span></div>'
      + '<div class="card" id="expResults"><div class="muted-note">正在加载结果…</div></div>'
      // 20261117 用户实测反馈：原底部动作组 position:fixed + 220px spacer 在结果稀少时
      // 造成「中间大片空白、操作条悬浮不匹配」。改为随文卡片：紧贴结果卡下方正常流，
      // 不再悬浮、不再预留空白；勾选后才出现批量条，逻辑不变（13 列 vs 14 列口径保留）。
      + '<div class="card exp-actions" id="expActions">'
      + '<div class="muted-note" id="expMsg"></div>'
      + '<div class="rec-bulk exp-bulk" id="expBulk">'
      + '<button type="button" class="btn btn--soft rec-bulk__btn" id="expSelExport" disabled>导出所选(0)</button>'
      + '<button type="button" class="btn btn--soft rec-bulk__btn exp-bulk__del" id="expSelDelete" disabled>删除所选(0)</button>'
      + '</div>'
      + '<div class="muted-note exp-bulk__msg" id="expBulkMsg"></div>'
      + '<button type="button" class="btn btn--primary map-cta" id="expBtn">导出 Excel</button>'
      + '</div>';

    // 查询中心顶栏 ← 的设计目标是「回项目地图」（列表/筛选属于该项目的子视图）。
    // 20261211 导航栈统一后仍保留这一显式目标：从结果页/地图往返进来时，
    // 栈顶可能已经是 export 本身，交给 resolver 会回落，故这里直接指定地图。
    $('expBack').onclick = function () { go('p/' + pid + '/map'); };

    // 恢复保留筛选的同步控件态（点位/判别人下拉与标签 chips 在各自候选集回调里恢复）
    if (ST.preset) {
      var pr = document.querySelector('input[name="expPreset"][value="' + ST.preset + '"]');
      if (pr) pr.checked = true;
      $('expCustom').style.display = (ST.preset === 'custom') ? 'flex' : 'none';
    }
    if (ST.from) $('expFrom').value = ST.from;
    if (ST.to) $('expTo').value = ST.to;

    // 点位下拉（含废弃点——其历史记录仍可筛可导，定稿 L114「记录保留可查」）
    callApi('/api/v2/projects/' + pid + '/points', {}, 15000).then(function (r) {
      var sel = $('expPoint');
      if (!sel) return;
      var pts = (r && r.points) || [];
      if (!pts.length) {
        // 空项目空态（W4 评审：与「（本项目暂无标签）」同口径，失败/空可分辨）
        var note = document.createElement('span');
        note.className = 'muted-note';
        note.textContent = '（本项目暂无点位）';
        sel.after(note);
        return;
      }
      pts.forEach(function (p) {
        var opt = document.createElement('option');
        opt.value = p.id;
        opt.textContent = (p.code || '') + (p.note_name ? ' ' + p.note_name : '')
          + (p.status === 'abandoned' ? '（已废弃）' : '');
        sel.appendChild(opt);
      });
      if (ST.point) sel.value = ST.point;   // 往返保留：恢复上次点位筛选（点已删则静默回落全部）
    }).catch(function () {
      // 失败降级口径与候选集失败拉齐（W4 评审：点位维度失败可感知）
      var sel = $('expPoint');
      if (!sel) return;
      var note = document.createElement('span');
      note.className = 'muted-note';
      note.textContent = '点位列表加载失败';
      sel.after(note);
    });

    // 判别人/标签候选集（与 /records 同一取数面；含已退出/被移除判别人）
    callApi('/api/v2/projects/' + pid + '/records/options', {}, 15000).then(function (r) {
      var o = r || {};
      ST.owners = o.owners || [];
      var sel = $('expOwner');
      if (sel) {
        ST.owners.forEach(function (ow) {
          var opt = document.createElement('option');
          opt.value = ow.user_id;
          opt.textContent = ow.owner_name || ('用户' + ow.user_id);
          sel.appendChild(opt);
        });
        if (ST.owner) sel.value = ST.owner;   // 往返保留：恢复上次判别人筛选
      }
      var chips = $('expTags');
      if (chips) {
        var tags = o.tags || [];
        chips.innerHTML = tags.length
          ? tags.map(function (tg) {
              return '<button type="button" class="btn-mini" data-t="' + esc(tg) + '">' + esc(tg) + '</button>';
            }).join('')
          : '<span class="muted-note">（本项目暂无标签）</span>';
        chips.querySelectorAll('button[data-t]').forEach(function (b) {
          if (ST.tags.indexOf(b.dataset.t) >= 0) b.classList.add('exp-chip--on');   // 往返保留：恢复选中标签
          b.onclick = function () {
            var tg = b.dataset.t;
            var i = ST.tags.indexOf(tg);
            if (i < 0) { ST.tags.push(tg); b.classList.add('exp-chip--on'); }
            else { ST.tags.splice(i, 1); b.classList.remove('exp-chip--on'); }
            onFilterChange();
          };
        });
      }
    }).catch(function () {
      var chips = $('expTags');
      if (chips) chips.innerHTML = '<span class="muted-note">候选集加载失败</span>';
    });

    // 时间预设（自定义区间默认以服务端今日为上界）
    $('expTime').querySelectorAll('input[name="expPreset"]').forEach(function (radio) {
      radio.onchange = function () {
        ST.preset = radio.value;
        $('expCustom').style.display = (ST.preset === 'custom') ? 'flex' : 'none';
        if (ST.preset === 'custom' && ST.today) {
          if (!$('expFrom').value) $('expFrom').value = ST.today;
          if (!$('expTo').value) $('expTo').value = ST.today;
        }
        onFilterChange();
      };
    });
    $('expFrom').onchange = function () { ST.from = $('expFrom').value; onFilterChange(); };
    $('expTo').onchange = function () { ST.to = $('expTo').value; onFilterChange(); };
    $('expPoint').onchange = function () { ST.point = $('expPoint').value; onFilterChange(); };
    $('expOwner').onchange = function () { ST.owner = $('expOwner').value; onFilterChange(); };

    $('expBtn').onclick = doExport;
    // G1：底部批量动作（选择集导出走同一 export.xlsx 端点的 task_ids 模式；删除走 DELETE records）
    $('expSelExport').onclick = exportSelected;
    $('expSelDelete').onclick = deleteSelected;

    refreshCount();   // 首次命中数（同时取 server_today 基准）
  }

  // 命中数 + 结果列表（云端实测反馈③查询中心）：同参双查——total 用 limit=1，
  // 列表用 limit=50（超出提示「仅显示前 50 条」；全部数据走「导出 Excel」）。
  // 行六字段：点位编号/备注名/判别人/时间/紧急等级带色/灾种 + 标签；行尾
  // 「在地图上查看」→ #p/{pid}/map?focus={point_id}（②flyTo 该标记并气泡高亮）。
  var COUNT_SEQ = 0;   // 请求序号（W4 评审：快速连点筛选时丢弃乱序旧响应，防过期 total 覆盖）
  var LIST_LIMIT = 50;

  // G1（打回修复）：查询真正改变时立即进入「加载态」——把 #expResults 换成无行
  // 占位、ST.total 归零、清空选择集并递增查询代际。否则弱网窗口内旧行仍可点，
  // 旧 task_id 会被写进 ST.sel，syncSelection 又不会剔除「不在当前筛选内」的 id，
  // 导出所选/删除所选就会按被污染的 n 启用（已实测复现的竞态）。
  function beginQuery() {
    QUERY_SEQ++;
    ST.total = 0;
    ST.sel = {};
    ST.selBusy = false;   // 作废在途全选拉取（SEL_SEQ 同步递增）
    ST.selErr = '';
    SEL_EPOCH = QUERY_SEQ;
    SEL_SEQ++;
    var m = $('expBulkMsg');
    if (m) m.textContent = '';   // 旧筛选下的删除结果不再展示，避免误读
    var box = $('expResults');
    if (box) box.innerHTML = '<div class="muted-note">正在加载结果…</div>';
    syncSelection();   // 选择集已空：两个批量按钮立即回到 (0) 置灰
  }

  // 筛选一变就清空选择集。选择集导出/删除走 task_ids，后端完全不看当前筛选；
  // 若保留旧选择，用户改筛选后屏幕上看不到却仍会被导出/删除（隐性数据风险）。
  // 注意 refreshCount 本身也用于删除后刷新/失败重试，那些路径不应清空选择集，
  // 所以只在四个筛选控件的 onchange 里经本函数进入。
  function onFilterChange() {
    beginQuery();
    refreshCount();
  }

  function refreshCount() {
    var el = $('expCount');
    if (!el) return;
    var seq = ++COUNT_SEQ;
    // server_today 未就绪时不发 today/month 的日期参数（空串会被后端当不筛、
    // '-01' 会 400），先提示等待基准；首个响应写入 today 后自动补刷
    if ((ST.preset === 'today' || ST.preset === 'month') && !ST.today) {
      el.textContent = '符合条件：等待服务端时间基准…';
    } else {
      el.textContent = '符合条件：统计中…';
    }
    var q = buildQuery();
    // G1：留存当前筛选参数串（不含 limit/offset），全选分批拉全量 id 时复用——
    // 与命中数/列表同一来源，避免另造一套查询串。
    ST.lastQuery = q.toString();
    q.set('limit', '1');   // 命中数：limit=1 读 total（record_routes.py:201-211，口径不变）
    var qList = new URLSearchParams(q.toString());
    qList.set('limit', String(LIST_LIMIT));   // 结果列表：同参 limit=50
    callApi('/api/v2/projects/' + ST.pid + '/records?' + q.toString(), {}, 15000).then(function (r) {
      if (!el || seq !== COUNT_SEQ) return;   // 过期响应丢弃（W4 评审竞态守卫）
      // server_today=服务端本地日历日（预设基准，避免设备端各算一套）
      if (r && r.server_today && !ST.today) {
        ST.today = String(r.server_today);
        var hint = $('expTodayHint');
        if (hint) hint.textContent = '服务端今日：' + ST.today;
        if (ST.preset === 'today' || ST.preset === 'month') {
          // 基准到达：日期参数此刻才真正生效，有效查询已变——旧列表/旧选择立即作废
          // 并置加载态，防弱网窗口内把无日期筛选钉下的旧行 task_id 写进选择集。
          beginQuery();
          refreshCount();   // 补刷（序号递增丢弃本响应）
          return;
        }
      }
      if (seq !== COUNT_SEQ) return;
      ST.total = (r && r.total) || 0;   // G1：全选语义以当前筛选命中总数为准
      el.textContent = '符合条件：' + ((r && r.total) || 0) + ' 条记录';
    }).catch(function (e) {
      if (el && seq === COUNT_SEQ) {
        // 404 中文映射（W4 评审）：非成员/被移除者手输 hash 进入时不再透传英文
        var st = e && e.status;
        el.textContent = (st === 404) ? '无权访问该项目或项目不存在' : ('统计失败：' + String(e.message || e));
      }
    });
    // 结果列表（与命中数同参同序号，乱序旧响应一并丢弃）
    callApi('/api/v2/projects/' + ST.pid + '/records?' + qList.toString(), {}, 15000).then(function (r) {
      if (seq !== COUNT_SEQ) return;
      // total=/records 出参全量命中数（与 limit 无关）——截断判断用，防「恰 50 条」误报
      drawResults((r && r.records) || [], (r && r.total) || 0);
    }).catch(function (e) {
      if (seq !== COUNT_SEQ) return;
      var box = $('expResults');
      if (!box) return;
      var st = e && e.status;
      // 错误态带重试入口（①projRetry/②ptsRetry/④recRetry 全站同口径）
      box.innerHTML = '<div class="muted-note">' + esc(st === 404 ? '无权访问该项目或项目不存在'
        : ('结果列表加载失败：' + String(e.message || e)))
        + ' <button type="button" class="btn-mini ok" id="expListRetry">重试</button></div>';
      var rb = $('expListRetry');
      if (rb) rb.onclick = function () { refreshCount(); };
      // RCA #3：列表失败后屏幕已无行，但 #expBulk 是常驻 DOM；若不清选择集，
      // 此前选中的不可见 task_id 仍会让「删除所选」可用（不可恢复删除风险）。
      // 清空选择、归零 total 并同步按钮；重试成功后 drawResults 会重新建立列表。
      ST.total = 0;
      clearSelection();
    });
  }

  // 结果列表渲染（查询中心）：空态/列表/截断提示三态；行整体可点=同「在地图上查看」
  // G1：行左侧复选框、行内「删除」、列表头全选/取消全选。行容器不再用
  // role=button/tabindex（button 内嵌 input 属非法/不可聚焦结构，v2_map.js:901-903
  // 已登记同类陷阱）；行内已有原生 button 承担键盘可达性，行 onclick 仅作鼠标便利。
  function drawResults(records, total) {
    var box = $('expResults');
    if (!box) return;
    if (!records.length) {
      // 空态没有可选择/可删除的行：清空选择并作废在途全选拉取
      ST.total = 0; ST.sel = {}; ST.selBusy = false; SEL_SEQ++;
      SEL_EPOCH = QUERY_SEQ;
      box.innerHTML = '<div class="muted-note">当前筛选条件下暂无记录</div>';
      syncSelection();
      return;
    }
    ST.total = (total > 0 ? total : records.length);
    var epoch = QUERY_SEQ;   // 本批 DOM 所属查询代际（旧代际处理器一律失效）
    var lv = window.__ghzLevels;
    // 截断精判（评审）：total=同参全量命中数，仅 total 超上限才提示——恰等于上限不误报
    var truncated = (total > 0 ? total : records.length) > LIST_LIMIT;
    var shownTotal = total > 0 ? total : records.length;
    var h = records.map(function (rec) {
      // 用户反馈（20261127）：标签前的「#」看起来多余，去掉前缀只留灾种词
      // （#滑坡 → 滑坡）。标签语义仍由 .rec-tag 的样式承载，无需字号符号辅助。
      var tags = (rec.tags || []).map(function (t) {
        return '<span class="rec-tag">' + esc(t) + '</span>';
      }).join('');
      var badge = (lv && lv.badgeHtml) ? lv.badgeHtml(rec.urgency || '')
        : '<span class="lv-badge">' + esc(rec.urgency || '未判别') + '</span>';
      // 行取数面（/records 出参，record_routes.py:201-204）：point_id 供 focus 跳转；
      // task_id 亦在出参内（project_auth.py:2507 _record_out），G4 用它直达⑥结果页
      // 复选框与行容器**并列**（.exp-row__ck + .exp-row__body），不嵌在伪按钮内；
      // task_id 缺失时复选框禁用（防脏值进选择集/请求）。
      // RCA #5：409 已定稿行加徽标并禁用勾选/单删（FROZEN 跨重绘保留）。
      // RCA #4/#5：FROZEN 只限制「删除资格」，不限制「选择/导出」——定稿记录
      // 仍可勾选并用「导出所选」导出（14 列含照片），只是删除按钮禁用、删除时过滤。
      // RCA #7（B 侧消费）：A 的 /records 行出参若下发 finalized:true，则预置 FROZEN，
      // 重进⑧仍显示徽标/禁用删除（不依赖 sessionStorage，服务端字段为准）。
      var rid = String(rec.task_id || '');
      if (rec.finalized) FROZEN[rid] = true;
      var frozen = !!FROZEN[rid];
      return '<div class="exp-row' + (frozen ? ' exp-row--frozen' : '')
        + '" data-point-id="' + esc(rec.point_id)
        + '" data-task-id="' + esc(rec.task_id) + '">'
        + '<label class="exp-row__ck"><input type="checkbox" class="exp-ck" data-task-id="'
        + esc(rec.task_id) + '" title="选择此记录"'
        + (rec.task_id ? '' : ' disabled') + '/></label>'
        + '<div class="exp-row__body">'
        // 20261127 用户反馈：「其实就 E3 崩塌危岩落石，下来右侧是识别人员」——
        // 主行=等级徽章+灾种+标签（现场最关心的判别结论），识别人员靠右对齐，
        // 编号/点位名/时间降为第二行弱化信息。人员单独成 span 便于右侧定位。
        + '<div class="exp-row__main">' + badge + ' <b>' + esc(rec.hazard || '—') + '</b> ' + tags
        + '<span class="exp-row__who">' + esc(rec.owner_name || '—') + '</span></div>'
        + '<div class="exp-row__meta">' + esc(rec.point_code || '—')
        + (rec.point_name ? ' · ' + esc(rec.point_name) : '')
        + ' · ' + esc(String(rec.created_at || '').replace('T', ' ').slice(0, 16))
        + (frozen ? ' <span class="exp-frozen-badge">已定稿：可导出，不可删</span>' : '') + '</div>'
        + '<div class="exp-row__acts">'
        + '<button type="button" class="btn-mini ok exp-row__view">查看结果</button>'
        + '<button type="button" class="btn-mini exp-row__review">快速核验</button>'
        + '<button type="button" class="btn-mini exp-row__go">在地图上查看</button>'
        + '<button type="button" class="btn-mini exp-row__del"'
        + (frozen ? ' disabled title="已定稿，不可删除"' : '') + '>删除</button>'
        + '</div></div>'
        + '</div>';
    }).join('');
    if (truncated) {
      // G1（打回修复）：截断提示按三档给可执行指引，不能对 >500/>5000 继续承诺
      // 「全选可导出全部」——全选在 >500 时已置灰，筛选导出在 >5000 时会 400。
      // 文案与下方 #expSelInfo 的结论保持一致。
      var tip;
      if (shownTotal > 5000) {
        tip = '仅显示前 ' + LIST_LIMIT + ' 条（共 ' + shownTotal + ' 条）；命中数超过单次勾选上限 500 条，'
          + '且超过筛选导出上限 5000 条，请先收窄筛选（筛选导出上限 5000 行）。';
      } else if (shownTotal > 500) {
        tip = '仅显示前 ' + LIST_LIMIT + ' 条（共 ' + shownTotal + ' 条）；命中数超过单次勾选上限 500 条，'
          + '请收窄筛选后分批导出/删除（每批≤500 条），或点「导出 Excel」按当前筛选导出全部。';
      } else {
        tip = '仅显示前 ' + LIST_LIMIT + ' 条（共 ' + shownTotal + ' 条）；勾选「全选」可批量导出/删除全部命中，'
          + '或点「导出 Excel」按当前筛选导出全部。';
      }
      h += '<div class="muted-note" style="margin-top:6px">' + tip + '</div>';
    }
    box.innerHTML = '<div class="exp-head">'
      + '<span class="card__label exp-head__label">查询结果</span>'
      + '<label class="exp-selall"><input type="checkbox" id="expSelAll"/>'
      + '<span id="expSelAllText">全选</span></label></div>'
      + '<div class="muted-note exp-selinfo" id="expSelInfo"></div>' + h;
    box.querySelectorAll('.exp-row').forEach(function (row, rowIdx) {
      var pid = ST.pid, ptid = row.dataset.pointId, tid = row.dataset.taskId;
      // G4：行与主按钮直达⑥结果页（⑧「点行还要回地图点点位」的链路打通）；
      // 「在地图上查看」保留为次要动作（核对点位位置仍需要地图）
      // 20261127 实测反馈：带上来来源标记，结果页顶栏「←」据此回到查询中心
      var act = function () { if (tid) go('p/' + pid + '/result/' + encodeURIComponent(tid) + '?from=export'); };
      // G1 事件分流三层（任一层失效都不误跳⑥）：① 复选框自身 stopPropagation；
      // ② 行级 closest 守卫（label 命中区/按钮区不触发行跳转）；③ 行内按钮自身
      // stopPropagation。撤掉 role/tabindex/onkeydown 后，键盘 Space 在复选框上
      // 只勾选、不会冒泡触发行跳转。
      row.onclick = function (ev) {
        if (epoch !== QUERY_SEQ) return;   // 旧查询的残留行不再响应
        var t = ev.target;
        if (t && t.closest && t.closest('.exp-row__ck, .exp-row__acts')) return;
        act();
      };
      var viewBtn = row.querySelector('.exp-row__view');
      if (viewBtn) viewBtn.onclick = function (ev) { ev.stopPropagation(); act(); };
      var btn = row.querySelector('.exp-row__go');
      if (btn) btn.onclick = function (ev) {
        ev.stopPropagation();
        // 20261210 实测反馈：从查询中心进地图后返回必须回到「筛选与导出」——
        // 带 from=export 来源标记，地图返回按钮据此回查询中心（筛选条件由
        // 模块级 ST 在同会话内自动保留，与结果页 ?from=export 同一机制）
        go('p/' + pid + '/map?focus=' + encodeURIComponent(ptid) + '&from=export');
      };
      var delBtn = row.querySelector('.exp-row__del');
      if (delBtn) delBtn.onclick = function (ev) {
        if (epoch !== QUERY_SEQ) return;
        ev.stopPropagation();
        confirmDeleteOne(row, tid);
      };
      // Stage 3：右侧 460px 快速核验抽屉（不跳页、不丢筛选；完整详单入口保留）
      var reviewBtn = row.querySelector('.exp-row__review');
      if (reviewBtn) reviewBtn.onclick = function (ev) {
        ev.stopPropagation();
        if (!(window.V3Workspace && window.V3Workspace.openDrawer)) return;
        var rec = (records && records[rowIdx]) || {};
        var lifecycle = window.V3Workspace.normalizeLifecycleStatus(
          rec.finalized ? { status: 'locked' } : rec);
        var riskKey = window.V3Workspace.normalizeRiskLevel(rec);
        window.V3Workspace.openDrawer({
          title: (rec.point_code || '记录') + (rec.point_name ? ' ' + rec.point_name : ''),
          subtitle: '判别人：' + (rec.owner_name || '—') + ' · ' + String(rec.created_at || '').replace('T', ' ').slice(0, 16),
          lifecycleStatus: lifecycle,
          bodyHtml:
            '<div class="v3-stripe-card" data-risk="' + riskKey + '">' +
            '<div style="font-weight:700;margin-bottom:6px">' + esc(rec.hazard || '未判别') +
            ' · ' + esc(rec.urgency || '未定级') + '</div>' +
            '<div style="font-size:13px;color:var(--v3-text-secondary)">点位：' + esc(rec.point_code || '—') +
            (rec.point_name ? ' ' + esc(rec.point_name) : '') + '</div>' +
            '<div style="font-size:13px;color:var(--v3-text-secondary);margin-top:4px">标签：' +
            ((rec.tags && rec.tags.length) ? esc(rec.tags.join('、')) : '无') + '</div></div>',
          footerHtml:
            '<button type="button" class="btn btn--secondary" data-drawer-close>关闭</button>' +
            '<button type="button" class="btn btn--primary" id="v3DrawerOpenFull">打开完整详单</button>'
        });
        var fullBtn = document.getElementById('v3DrawerOpenFull');
        if (fullBtn) fullBtn.onclick = function () { window.V3Workspace.closeDrawer(); act(); };
      };
    });
    // Stage 3：查询中心记录就绪 → 刷新顶部 KPI 驾驶舱（列表为分页样本；点位数
    // 取「点位」筛选下拉的真实候选数，第一项「全部点位」不计入）
    if (window.V3Workspace && window.V3Workspace.syncFromRecords) {
      try {
        var ptSel = $('expPoint');
        var ptCount = ptSel ? Math.max(0, ptSel.options.length - 1) : 0;
        window.V3Workspace.syncFromRecords({ pid: pid }, new Array(ptCount), records);
      } catch (e) {}
    }
    bindSelection();

    // Stage 3 补：KPI 卡点击 → 查询中心列表视觉联动（高危=E3/E4 高亮、待核验=
    // 未定稿高亮、其余降透明度；仅视觉呈现，不改选择集与导出范围——零逻辑风险）
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function'
        && !window.__ghzV3KpiFilterExportWired) {
      window.__ghzV3KpiFilterExportWired = true;
      window.addEventListener('v3:kpi-filter', function (e) {
        var filter = (e.detail && e.detail.filter) || 'all';
        var listBox = $('expResults');
        if (!listBox) return;
        listBox.querySelectorAll('.exp-row').forEach(function (row) {
          var txt = row.textContent || '';
          var isHigh = /E3|E4/.test(txt);
          var isFrozen = !!row.querySelector('.exp-frozen-badge');
          var dim = (filter === 'high_risk' && !isHigh)
                 || (filter === 'pending_review' && isFrozen);
          row.style.opacity = dim ? '0.35' : '';
          row.style.outline = (!dim && filter !== 'all') ? '2px solid var(--v3-brand-500, #2E74F5)' : '';
        });
      });
    }
  }

  // ====== G1：⑧批量勾选 / 全选 / 单行与批量删除 / 导出所选 ======
  // 记录主键是文本 task_id（project_tasks.task_id TEXT PRIMARY KEY，形如 ts_…），
  // 选择集只存字符串原值，绝不 parseInt/Number 转换。
  function selectedIds() {
    return Object.keys(ST.sel).filter(function (k) { return !!ST.sel[k]; });
  }
  function selectedCount() { return selectedIds().length; }

  function clearSelection() {
    ST.sel = {};
    ST.selErr = '';
    ST.selBusy = false;
    SEL_EPOCH = QUERY_SEQ;
    SEL_SEQ++;   // 作废在途的全选拉取
    syncSelection();
  }

  function loadedTaskIds() {
    var out = [], seen = {};
    Array.prototype.slice.call(document.querySelectorAll('#expResults .exp-ck')).forEach(function (c) {
      var id = String(c.dataset.taskId || '');
      if (id && !seen[id]) { seen[id] = true; out.push(id); }
    });
    return out;
  }

  // 勾选态渲染（每次 drawResults 后调用）：复选框 checked/行底色/两个批量按钮
  // 的 N 与置灰/全选三态（checked/indeterminate）/信息条文案，全部从 ST.sel 派生。
  function syncSelection() {
    var box = $('expResults');
    var cks = box ? Array.prototype.slice.call(box.querySelectorAll('.exp-ck')) : [];
    var n = selectedCount();
    var frozenSelected = selectedIds().filter(function (id) { return !!FROZEN[id]; }).length;
    var frozenNote = frozenSelected
      ? '；其中 ' + frozenSelected + ' 条仅可导出（定稿不可删）' : '';
    cks.forEach(function (c) {
      var id = String(c.dataset.taskId || '');
      var on = !!ST.sel[id];
      c.checked = on;
      // RCA #4：全选分批拉取在途时禁止行复选框交互（防回调整体覆盖用户取消）。
      // 注意：FROZEN 只限制删除，定稿记录仍可勾选导出，因此不在此禁用 ck。
      c.disabled = !!ST.selBusy;
      var row = c.closest ? c.closest('.exp-row') : null;
      if (row && row.classList) row.classList.toggle('exp-row--on', on);
    });
    var total = ST.total || 0;
    var over = total > 500;   // 与后端删除/选择集导出上限 XLSX_MAX_TASKS=500 同界
    var selAll = $('expSelAll'), selAllText = $('expSelAllText');
    if (selAll) {
      var pending = !!ST.selBusy;   // 50<total≤500：正在分批拉全量 id
      selAll.disabled = pending || over || total === 0;
      // pending 时保持勾选=true 作为「已受理」反馈，避免异步拉取期间复选框弹回
      selAll.checked = pending || (!over && total > 0 && n >= total);
      selAll.indeterminate = !pending && !over && n > 0 && n < total;   // 部分选中
      if (selAllText) {
        selAllText.textContent = pending ? '全选载入中…'
          : ((n >= total && total > 0) ? '取消全选' : '全选');
      }
      selAll.title = over ? ('命中 ' + total + ' 条，超过单次勾选上限 500 条') : '';
    }
    var busy = !!(ST.busy || ST.selBusy || ST.delBusy);
    var expBtn = $('expSelExport'), delBtn = $('expSelDelete');
    if (expBtn) {
      expBtn.disabled = busy || n === 0;          // 0 选中置灰
      expBtn.textContent = '导出所选(' + n + ')';  // N=勾选数
    }
    if (delBtn) {
      delBtn.disabled = busy || n === 0;
      delBtn.textContent = '删除所选(' + n + ')';
    }
    // RCA #7：主按钮始终表示「按当前筛选导出全部」；有勾选时改名，避免与
    // 「导出所选(N)」（14 列含照片）混淆——筛选导出是 13 列、全量命中。
    var mainBtn = $('expBtn');
    if (mainBtn && !ST.busy) {
      mainBtn.textContent = n > 0 ? '导出全部筛选结果' : '导出 Excel';
    }
    var info = $('expSelInfo');
    if (info) {
      // 20261127 用户反馈：「勾选记录后可批量导出或删除；改变筛选会清空已选」这类
      // 说明小字多余（按钮文案已自解释），无选中时不再显示任何提示，界面更干净。
      // 有选中/超限/错误等「当前状态」信息仍保留——那是操作结果反馈，不是说明文。
      if (over) {
        var overBase = '已选 ' + n + ' 条；命中 ' + total + ' 条，超过单次勾选上限 500 条，';
        if (total > 5000) {
          // 501~5000 可走筛选导出；>5000 连筛选导出也超限，不再承诺「导出 Excel」
          info.textContent = overBase + '且超过筛选导出上限 5000 条，请先收窄筛选'
            + frozenNote + '。';
        } else {
          info.textContent = overBase + '请收窄筛选后「全选」，或点「导出 Excel」按当前筛选导出全部'
            + frozenNote + '。';
        }
      } else if (ST.selBusy) {
        info.textContent = '正在载入全部命中记录…';
      } else if (ST.selErr) {
        info.textContent = ST.selErr;
      } else if (n === 0) {
        info.textContent = '';
      } else if (n >= total) {
        // 列表只渲染前 50 条；全选命中后必须明示「含未加载」，否则用户会以为
        // 只选了屏幕上的 50 条。
        info.textContent = '已选全部 ' + total + ' 条命中'
          + (total > LIST_LIMIT ? '（含未加载）' : '') + frozenNote + '。';
      } else {
        info.textContent = '已选 ' + n + ' 条（共 ' + total + ' 条命中）'
          + frozenNote + '。';
      }
    }
  }

  function bindSelection() {
    var box = $('expResults');
    if (!box) return;
    var epoch = QUERY_SEQ;   // 这批 DOM 的查询代际；旧代际不得再写选择集
    box.querySelectorAll('.exp-ck').forEach(function (ck) {
      var id = String(ck.dataset.taskId || '');
      ck.checked = !!ST.sel[id];
      // 双保险（同 ④ .rec-ck 口径）：复选框自身阻止冒泡；行级还有 closest 守卫。
      ck.onclick = function (ev) { ev.stopPropagation(); };
      ck.onchange = function () {
        // 打回修复：筛选已变（beginQuery 清空并换了结果区）时，旧行事件不得写 ST.sel
        if (epoch !== QUERY_SEQ) { syncSelection(); return; }
        // RCA #4：全选 pending 中行复选框已 disabled；此处再兜底还原，防程序化
        // change 事件把单条增删写进 ST.sel（回调整体会覆盖）。
        if (ST.selBusy) { ck.checked = !ck.checked; syncSelection(); return; }
        ST.selErr = '';
        if (ck.checked) {
          if (!id) { ck.checked = false; syncSelection(); return; }
          if (selectedCount() >= 500) {
            ck.checked = false;
            toast('单次最多勾选 500 条，请减少勾选');
            syncSelection();
            return;
          }
          ST.sel[id] = true;
        } else {
          delete ST.sel[id];
        }
        SEL_EPOCH = QUERY_SEQ;
        syncSelection();
      };
    });
    var selAll = $('expSelAll');
    if (selAll) {
      selAll.onchange = function () {
        if (epoch !== QUERY_SEQ) return;   // 同上：旧代际全选不得生成选择集
        if (selAll.disabled) return;
        ST.selErr = '';
        if (ST.total > 0 && selectedCount() >= ST.total) clearSelection();
        else selectAllHits();
      };
    }
    syncSelection();
  }

  // 全选语义（G1 盘点结论）：「当前筛选命中的全部」，不是「已加载的 50 条」。
  // (a) total ≤ 50：全部已加载，直接勾选；
  // (b) 50 < total ≤ 500：按 offset 每批 200 拉全量 task_id 后勾选（分档上限 500
  //     与后端删除/选择集导出 XLSX_MAX_TASKS=500 同界）；
  // (c) total > 500：全选置灰禁用，信息条提示收窄筛选或走「导出 Excel」筛选导出；
  // (d) total > 5000：筛选导出本身超上限，信息条额外提示先收窄。
  // 不采用「全选=已加载 50 条」：屏幕同时写「符合条件 N 条」会构成隐性少选。
  function selectAllHits() {
    var total = ST.total || 0;
    if (!total || ST.selBusy) return;
    if (total > 500) {
      toast('命中 ' + total + ' 条，超过单次勾选上限 500 条，请收窄筛选');
      return;
    }
    if (total <= LIST_LIMIT) {
      ST.sel = {};
      loadedTaskIds().forEach(function (id) { ST.sel[id] = true; });
      SEL_EPOCH = QUERY_SEQ;
      syncSelection();
      return;
    }
    ST.selBusy = true;
    var seq = SEL_SEQ;
    var query = ST.lastQuery || '';
    syncSelection();
    fetchAllTaskIds(query, total, seq, function (err, ids) {
      if (seq !== SEL_SEQ) return;   // 筛选已变/已取消：丢弃过期结果
      ST.selBusy = false;
      if (err) {
        ST.selErr = '全选失败：' + String(err.message || err);
        syncSelection();
        toast(ST.selErr);
        return;
      }
      ST.sel = {};
      ids.forEach(function (id) { ST.sel[id] = true; });
      SEL_EPOCH = QUERY_SEQ;
      syncSelection();
    });
  }

  // 按当前筛选分批拉全量 task_id：limit 封顶 200（project_auth.py:2392-2394），
  // 以进入全选时的 total 为界并去重；total 在翻页期间漂移时不越界（最多 500）。
  function fetchAllTaskIds(query, total, seq, done) {
    var ids = [], seen = {}, offset = 0;
    var step = function () {
      if (seq !== SEL_SEQ) return;
      var q = new URLSearchParams(query);
      q.set('limit', '200');
      q.set('offset', String(offset));
      callApi('/api/v2/projects/' + ST.pid + '/records?' + q.toString(), {}, 15000)
        .then(function (r) {
          if (seq !== SEL_SEQ) return;
          var rows = (r && r.records) || [];
          rows.forEach(function (rec) {
            var id = String((rec && rec.task_id) || '');
            if (id && !seen[id]) { seen[id] = true; ids.push(id); }
          });
          offset += rows.length;
          if (!rows.length || offset >= total || ids.length >= total || ids.length >= 500) {
            done(null, ids);
            return;
          }
          step();
        })
        .catch(function (e) {
          if (seq !== SEL_SEQ) return;
          done(e);
        });
    };
    step();
  }

  // RCA #5：从 409 detail（"记录已复核定稿，不可删除：ts_a、ts_b"）提取 task_id，
  // 命中行加徽标/禁用勾选与单删，并从 ST.sel 剔除；其余选中项保留以便重试。
  function parseFrozenIds(detail) {
    var out = [], seen = {};
    // 契约 task_id 允许 [A-Za-z0-9_-]{1,64}（record_routes.py:640），正则须含 - _
    var found = String(detail || '').match(/ts_[0-9A-Za-z_-]+/g) || [];
    found.forEach(function (id) {
      if (!seen[id]) { seen[id] = true; out.push(id); }
    });
    return out;
  }

  function markFrozenRows(ids) {
    ids.forEach(function (id) { FROZEN[id] = true; delete ST.sel[id]; });
    var box = $('expResults');
    if (box) {
      Array.prototype.slice.call(box.querySelectorAll('.exp-row')).forEach(function (row) {
        var id = String(row.dataset.taskId || '');
        if (!FROZEN[id]) return;
        row.classList.add('exp-row--frozen');
        var ck = row.querySelector('.exp-ck');
        // 仍取消 409 后的勾选，但不禁用：定稿记录可重新勾选导出，只是不可删除
        if (ck) { ck.checked = false; ck.title = '已定稿：可导出，不可删除'; }
        var del = row.querySelector('.exp-row__del');
        if (del) { del.disabled = true; del.title = '已定稿，不可删除'; }
        var meta = row.querySelector('.exp-row__meta');
        if (meta && !meta.querySelector('.exp-frozen-badge')) {
          var badge = document.createElement('span');
          badge.className = 'exp-frozen-badge';
          badge.textContent = '已定稿：可导出，不可删';
          meta.appendChild(document.createTextNode(' '));
          meta.appendChild(badge);
        }
      });
    }
    syncSelection();
  }

  function confirmDeleteOne(row, tid) {
    if (!tid || ST.delBusy || ST.selBusy || ST.busy) return;
    if (FROZEN[String(tid)]) { toast('该记录已复核定稿，不可删除'); return; }
    var confirmFn = window.__ghz && window.__ghz.confirmBox;
    if (!confirmFn) { toast('页面确认框不可用，已取消删除'); return; }
    // 二次确认（内嵌浏览器不支持原生 confirm，全站统一 confirmBox）
    confirmFn('删除后该条判别记录将不可恢复；已复核定稿的记录不可删除。确定删除？', '删除')
      .then(function (okd) {
        if (okd) deleteRecords([String(tid)], row);
      });
  }

  function deleteSelected() {
    if (ST.delBusy || ST.selBusy || ST.busy) return;
    if (SEL_EPOCH !== QUERY_SEQ) { clearSelection(); return; }   // 选择集不属于当前查询
    var ids = selectedIds();
    // RCA #4/#5：FROZEN 只限制删除资格——定稿记录可勾选导出，但不参与删除。
    var frozenCount = ids.filter(function (id) { return !!FROZEN[id]; }).length;
    ids = ids.filter(function (id) { return !FROZEN[id]; });
    if (!ids.length) {
      toast('所选均为定稿记录，不可删除；可勾选后使用「导出所选」');
      return;
    }
    if (ids.length > 500) { toast('单次最多删除 500 条，请减少勾选'); return; }
    var confirmFn = window.__ghz && window.__ghz.confirmBox;
    if (!confirmFn) { toast('页面确认框不可用，已取消删除'); return; }
    if (frozenCount) {
      confirmFn('已选 ' + (ids.length + frozenCount) + ' 条，其中 ' + frozenCount
        + ' 条定稿不参与删除，确定删除其余 ' + ids.length + ' 条？', '删除')
        .then(function (okd) {
          if (okd) deleteRecords(ids, null);
        });
    } else {
      confirmFn('删除所选 ' + ids.length + ' 条判别记录，删除后不可恢复；已复核定稿的记录不可删除。确定删除？', '删除')
        .then(function (okd) {
          if (okd) deleteRecords(ids, null);
        });
    }
  }

  // DELETE /api/v2/projects/{pid}/records?task_ids=ts_a,ts_b
  // 契约（record_routes.py:1728-1978）：1~500 个逗号分隔文本主键；成功
  // {ok:true, deleted:N, skipped:[{task_id,reason}]}（可选 warnings）；
  // 400/403/404/409/503 为**整批拒绝**（一条不合规则整批不删）。
  // 前端只按此契约调用：成功后从选择集剔除已删 id、按实际 deleted/skipped/warnings
  // 逐条如实反馈并刷新命中数；409 保留选择集供用户处理定稿记录。
  function deleteRecords(ids, singleRow) {
    ids = (ids || []).map(function (v) { return String(v == null ? '' : v); })
      .filter(function (v) { return v !== ''; });
    if (!ids.length || ST.delBusy || ST.selBusy) return;
    ids = ids.filter(function (id) { return !FROZEN[id]; });   // RCA #5：定稿记录永不送删
    if (!ids.length) { toast('所选记录已复核定稿，不可删除'); return; }
    if (SEL_EPOCH !== QUERY_SEQ) { syncSelection(); return; }   // 查询已变：不删旧任务
    if (ids.length > 500) { toast('单次最多删除 500 条，请减少勾选'); return; }
    ST.delBusy = true;
    ST.selErr = '';
    var msg = $('expBulkMsg');
    if (msg) msg.textContent = '删除中…';
    syncSelection();
    var q = new URLSearchParams();
    q.set('task_ids', ids.join(','));   // 文本主键原值，逗号分隔（不做整数转换）
    callApi('/api/v2/projects/' + ST.pid + '/records?' + q.toString(),
      { method: 'DELETE' }, 30000)
      .then(function (r) {
        var resp = r || {};
        var skipped = Array.isArray(resp.skipped) ? resp.skipped : [];
        var warnings = Array.isArray(resp.warnings) ? resp.warnings : [];
        var skippedIds = {};
        skipped.forEach(function (s) {
          var sid = String((s && s.task_id) || '');
          if (sid) skippedIds[sid] = true;
        });
        // 已删除的 id 从选择集剔除；skipped 保留勾选，用户可看到并处理
        ids.forEach(function (id) { if (!skippedIds[id]) delete ST.sel[id]; });
        var deleted = (typeof resp.deleted === 'number')
          ? resp.deleted : (ids.length - Object.keys(skippedIds).length);
        if (singleRow && deleted > 0 && !skippedIds[String(ids[0])]) {
          try { singleRow.remove(); } catch (e) {}   // 先移除该行，再刷新命中数/总数
        }
        var detail = skipped.map(function (s) {
          return String((s && s.task_id) || '') + '（' + String((s && s.reason) || '未说明') + '）';
        }).concat(warnings.map(function (s) {
          return String((s && s.task_id) || '') + '（' + String((s && s.reason) || '未说明') + '）';
        }));
        var text = '已删除 ' + deleted + ' 条记录';
        if (skipped.length) text += '；跳过 ' + skipped.length + ' 条：' + detail.slice(0, skipped.length).join('、');
        if (warnings.length) text += '；收尾告警 ' + warnings.length + ' 条：'
          + detail.slice(skipped.length).join('、');
        if (msg) msg.textContent = text;
        // toast 报「成功 N 条 / 跳过 M 条含原因」；逐条明细留在 #expBulkMsg
        var reasonCount = {};
        skipped.concat(warnings).forEach(function (s) {
          var reason = String((s && s.reason) || '未说明');
          reasonCount[reason] = (reasonCount[reason] || 0) + 1;
        });
        var reasonText = Object.keys(reasonCount).map(function (reason) {
          return reason + ' ×' + reasonCount[reason];
        }).join('、');
        if (deleted > 0) {
          toast('已删除 ' + deleted + ' 条' + (skipped.length + warnings.length
            ? '；跳过/告警 ' + (skipped.length + warnings.length) + ' 条（' + reasonText + '）' : ''));
        } else {
          toast('未删除任何记录' + (skipped.length
            ? '：跳过 ' + skipped.length + ' 条（' + reasonText + '）' : ''));
        }
        // 有实际删除才刷新（命中数/总数/列表）；整批 409 或全跳过时列表未变
        if (deleted > 0) refreshCount();
      }, function (e) {
        var st = Number(e && e.status);
        var d = String((e && e.detail) || '');
        if (st === 401) {
          // 与 doExport 同口径：清 token 回登录页
          try { localStorage.removeItem('ghz_token'); } catch (err) {}
          window.__ghzToken = '';
          location.href = '/login';
          return;
        }
        var text;
        if (st === 400) text = '删除参数不合法（已选记录需为 1~500 条）';
        else if (st === 403) text = '无权删除所选记录（他人记录仅作者或项目负责人/管理员可删）';
        else if (st === 404) text = '记录不存在或不属于本项目';
        else if (st === 409) {
          // RCA #5：把 detail 里的 ts_* 映射回行，取消定稿行勾选并标记；
          // 其余选中项保留，用户可直接重试删除（后端 409 是整批拒绝）。
          var frozenIds = parseFrozenIds(d);
          if (frozenIds.length) markFrozenRows(frozenIds);
          var remain = selectedCount();
          text = '所选记录含已复核定稿记录，整批未删除';
          if (frozenIds.length) {
            text += '；已取消 ' + frozenIds.length + ' 条定稿记录的勾选'
              + (remain ? '，其余 ' + remain + ' 条仍选中，可重试删除。' : '。');
            if (d) text += '（' + d + '）';
          } else if (d) {
            text += '：' + d;
          }
        }
        else if (st === 503) text = '删除服务暂不可用（存储/审计依赖异常），请稍后重试' + (d ? '：' + d : '');
        else text = '删除失败：' + String((e && e.message) || e);
        if (msg) msg.textContent = text;
        toast(text);
      })
      // 不用 .finally：成功/失败统一在链尾复位（401 跳转也照样复位）。
      .then(function () { ST.delBusy = false; syncSelection(); },
            function () { ST.delBusy = false; syncSelection(); });
  }

  // 「导出所选(N)」：选择集导出复用 doExport 的 fetchBlob/下载/错误分档，
  // 只把查询串换成 task_ids（契约：1~500 个逗号分隔文本主键；后端出现 task_ids
  // 即忽略其余筛选参数，列 = 13 列 + 末列「现场照片」）。
  function exportSelected() {
    if (ST.busy || ST.selBusy || ST.delBusy) return;
    if (SEL_EPOCH !== QUERY_SEQ) { clearSelection(); return; }   // 选择集不属于当前查询
    var ids = selectedIds();   // 定稿记录可导出（14 列含照片），不因 FROZEN 过滤
    if (!ids.length) return;
    if (ids.length > 500) { toast('单次最多导出 500 条，请减少勾选'); return; }
    var btn = $('expSelExport');
    if (!btn) return;
    EXPORT_OVERRIDE = { ids: ids.slice(), btn: btn, msg: $('expBulkMsg'),
                        label: '导出所选(' + ids.length + ')' };
    doExport();
  }

  // ====== 导出（Blob 下载；同参拼 export.xlsx）======
  function doExport() {
    if (ST.busy) return;   // 防重入（同 projSave/btnCreate 口径）
    var ov = EXPORT_OVERRIDE; EXPORT_OVERRIDE = null;
    var btn = (ov && ov.btn) || $('expBtn'), msg = (ov && ov.msg) || $('expMsg');
    if (!btn) return;
    ST.busy = true;
    btn.disabled = true; btn.textContent = '导出中…';
    if (msg) msg.textContent = '';
    var q;
    if (ov) {
      // 选择集模式：只发 task_ids（文本主键原值，逗号分隔）
      ST.filename = '';
      q = new URLSearchParams();
      q.set('task_ids', ov.ids.join(','));
    } else {
      q = buildQuery();
    }
    fetchBlob('/api/v2/projects/' + ST.pid + '/records/export.xlsx?' + q.toString())
      .then(function (blob) {
        var name = ST.filename || fallbackName();
        // a.download 值清洗（W4 评审）：解码后的项目名可能还原出 / 等字符——
        // 浏览器会清洗不写穿目录，此处显式兜底保持各端一致
        name = name.replace(/[\/:*?"<>|]/g, '_');
        var url = URL.createObjectURL(blob);
        var a = document.createElement('a');
        a.href = url; a.download = name;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
        toast('已导出：' + name);
        if (msg) msg.textContent = '';
      })
      .catch(function (e) {
        var st = Number(e && e.status);
        var d = String((e && e.detail) || '');
        if (st === 401) {
          // api() 本身不做 401 处理（401 清会话逻辑在 auth_ui 的会话恢复/特定调用路径），
          // fetchBlob 走原生 fetch 需自行补 401 清会话——此处与 auth_ui saveToken/logout
          // 口径一致：清 token 回登录页（W4 评审 #10 修正注释表述）
          try { localStorage.removeItem('ghz_token'); } catch (err) {}
          window.__ghzToken = '';
          location.href = '/login';
          return;
        }
        if (ov) {
          // 选择集导出错误分档（与 ④ exportRecordsXlsx 文案同源；前端只按契约映射）
          var selText;
          if (st === 400) selText = '导出参数不合法（已选记录需为 1~500 条）';
          else if (st === 403) selText = '无权导出该项目记录';
          else if (st === 404) selText = '记录不存在或不属于本项目';
          else if (st === 503) selText = 'Excel 导出组件缺失（openpyxl），请联系管理员';
          else selText = '导出失败：' + String((e && e.message) || e);
          if (msg) msg.textContent = selText;
          toast(selText);
          return;
        }
        // 行数上限（EXPORT_ROW_LIMIT=5000，超限 400）→ 收窄提示。现后端 detail 为
        // 英文「too many rows (>5000...)」，子串仅兜异常后端，主判定走 404/400 之外的
        // detail 关键词——from>to 等其它 400 落通用失败文案，不误报「记录过多」（W4 评审）
        if (st === 400 && (d.indexOf('narrow') >= 0 || d.indexOf('上限') >= 0 || d.indexOf('收窄') >= 0)) {
          if (msg) msg.textContent = '记录过多，请收窄筛选范围后导出';
        } else if (st === 404) {
          // 404 中文映射与命中数口径一致（W4 评审 #2/#12）：非成员/软删项目手输进入
          if (msg) msg.textContent = '无权访问该项目或项目不存在';
        } else {
          if (msg) msg.textContent = '导出失败：' + String((e && e.message) || e);
        }
      })
      .finally(function () {
        ST.busy = false;
        var b = $('expBtn');
        if (b) b.disabled = false;
        // 恢复 #expBtn 动态文案（有勾选时「导出全部筛选结果」）与批量按钮
        syncSelection();
      });
  }

  function fallbackName() {
    var d = new Date();
    var p = function (n) { return (n < 10 ? '0' : '') + n; };
    return 'records_p' + ST.pid + '_' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
      + p(d.getHours()) + p(d.getMinutes()) + '.xlsx';
  }

  // 带 Bearer 的 blob fetch（app.js api() 强制 r.json()，下载流走原生 fetch 同款错误语义）
  function fetchBlob(path) {
    var ctrl = new AbortController();
    var tid = setTimeout(function () { ctrl.abort(); }, 120000);
    // 与 app.js api() 同源口径：独立 API 部署（GEOHAZARD_API_BASE）下导出/命中数打到同源
    var base = window.GEOHAZARD_API_BASE || '';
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
      // 文件名优先取 Content-Disposition 的 filename* UTF-8 名（record_routes.py:181-189）
      var cd = res.headers.get('Content-Disposition') || '';
      var m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      if (m) { try { ST.filename = decodeURIComponent(m[1]); } catch (e) { ST.filename = ''; } }
      else {
        m = /filename="([^"]+)"/i.exec(cd);
        ST.filename = m ? m[1] : '';
      }
      return res.blob();
    }).catch(function (e) {
      clearTimeout(tid);
      if (e && e.name === 'AbortError') throw new Error('导出超时，请收窄筛选范围后重试');
      throw e;
    });
  }

  window.__ghzV2Export = { renderExport: renderExport, buildQuery: buildQuery };
})();
