// 14_miniapp/static/v2_capture.js — W3：⑤判别页 screen-capture（定稿 L118-130、D8/D12）
// 提交链（与旧 /analyze 快速识别的本质差异）：压缩 b64 → multipart POST /api/v2/uploads
// → POST /analysis-tasks {image_hashes, project_id, point_id, tags, metadata}（项目内必挂
// 点位，缺→400、废弃点→409）→ POST run → 轮询 GET /analysis-tasks/{id}（3s×60）→ 终态进⑥。
// 复用 app.js 导出：addImages（共享 state.images，进屏清空防上轮残留）/renderThumbs/
// readAndCompress/STAGES/renderStageList/toast/esc；润色沿用 POST /polish。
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

  // 跨路由恢复（同 app.js lastResult 模式）：切到别的屏轮询不中断，回⑤恢复渲染；
  // COMPLETED 时若人不在⑤，toast 提醒（结果在⑥，task 不会丢）
  var CAP = { pid: null, ptid: null, taskId: null, running: false, timer: null,
              stageIdx: 0, failedMsg: null, tries: 0 };

  var STATUS_TXT = {
    ready: '已就绪', dup: '重复', error_format: '格式错误', error_size: '过大',
    error_read: '读取失败', error_tiny: '图片过小'
  };

  function currentRoute() { return window.__ghzCurrentRoute ? window.__ghzCurrentRoute() : ''; }
  function stopPoll() { if (CAP.timer) { clearInterval(CAP.timer); CAP.timer = null; } }

  // ====== 进屏 ======
  function renderCapture(main, pid, ptid) {
    pid = String(pid); ptid = ptid ? String(ptid) : null;
    // 共享 state.images 复位：防上一轮（或旧判别页）残留图片混入本轮提交
    if (window.__ghz && window.__ghz.state) {
      window.__ghz.state.images = [];
      window.__ghz.state.description = '';
    }
    // 跨项目串扰守卫（评审 W3#13）：pid 变化时丢弃旧项目的在跑任务态——
    // 否则 restoreOrIdle 会把项目 1 的轮询搬进项目 2 的屏（主按钮被旧任务禁用、
    // 完成跳转把两项目 id 拼进同一路由）
    if (CAP.pid !== null && CAP.pid !== pid && CAP.running) {
      stopPoll();
      CAP.running = false; CAP.taskId = null; CAP.failedMsg = null; CAP.tries = 0;
    }
    CAP.pid = pid; CAP.ptid = ptid; CAP.failedMsg = null; CAP.tries = 0;
    main.innerHTML =
      '<div class="map-topbar"><button type="button" class="map-back" id="capBack" aria-label="返回">←</button>'
      + '<span class="map-topbar__name" id="capTitle">判别</span>'
      + '<span class="map-topbar__ops"></span></div>'
      + '<div id="capPointBox"></div>'
      + '<div class="card">'
      + '<div class="card__label">① 上传现场照片 <span class="card__hint">支持多张，自动去重</span></div>'
      + '<div class="drop" id="drop" tabindex="0" role="button" aria-label="点击或拖拽上传图片"><b>+ 点击或拖拽上传图片</b><span class="drop__hint">jpg / png，单张 ≤ 20MB</span></div>'
      + '<input type="file" id="file" accept="image/jpeg,image/png,image/jpg" multiple style="display:none"/>'
      + '<div class="thumbs" id="thumbs"></div>'
      + '</div>'
      + '<div class="card">'
      + '<div class="card__label">② 现场描述（可空，系统自动识别）</div>'
      + '<textarea id="capDesc" placeholder="例如：公路边坡，昨天雨后开始掉石头，坡脚有裂缝，下面有住户…"></textarea>'
      + '<div class="desc-foot">'
      + '<button type="button" class="btn--soft" id="capPolish">✨ 润色描述</button>'
      + '<span class="counter"><span id="capCnt">0</span> 字</span>'
      + '</div>'
      + '<div id="capPolishPick" class="polish-pick" style="display:none"></div>'
      + '</div>'
      + '<div class="card">'
      + '<div class="card__label">③ 标签（自由输入，选填）</div>'
      + '<div class="cap-tags" id="capTags"></div>'
      + '<div class="cap-tag-add"><input id="capTagInput" type="text" maxlength="20" placeholder="输入标签后回车，如：坡脚"/>'
      + '<button type="button" class="btn--soft" id="capTagAdd">＋ 加标签</button></div>'
      + '<div class="cap-suggest" id="capSuggest"></div>'
      + '</div>'
      + '<button type="button" class="btn btn--primary" id="capStart" disabled title="请先选择点位">开始识别 · 约1分钟</button>'
      + '<div id="capResult"></div>';

    $('capBack').onclick = function () { go(ptid ? 'p/' + pid + '/records/' + ptid : 'p/' + pid + '/map'); };

    bindUpload();
    bindDesc();
    bindTags(pid);
    bindStart();

    // 点位信息常显（定稿⑤：判别结果自动挂该点位）；无 ptid 时先选点位
    if (ptid) {
      loadPointBrief(pid, ptid);
    } else {
      pickPoint(pid);
    }
    restoreOrIdle();
  }

  function loadPointBrief(pid, ptid) {
    callApi('/api/v2/projects/' + pid + '/points/' + ptid, {}, 15000).then(function (r) {
      var p = (r && r.point) || {};
      CAP.ptid = ptid;   // URL 直进（建点后自动进入/继续判别）与手选点位共用：锁定归属
      CAP.ptCode = p.code || '';
      var el = $('capTitle');
      if (el) el.textContent = '判别 · ' + (p.code || '');
      var box = $('capPointBox');
      if (box) box.innerHTML = '<div class="card cap-point"><b>' + esc(p.code || '') + '</b>'
        + (p.note_name ? ' ' + esc(p.note_name) : '')
        + '<span class="card__hint" style="margin-left:8px">判别结果将自动挂到该点位</span></div>';
      var sb = $('capStart');
      if (sb) sb.disabled = false;   // 点位就绪即恢复主按钮（与 pickPoint 手选口径一致）
    }).catch(function (e) {
      // 点位信息失败不再静默（评审 W3#14）：错误占位 + 重试（与 resRetry/recRetry 同口径）
      var box = $('capPointBox');
      if (!box) return;
      box.innerHTML = '<div class="card"><div class="err-box">点位信息加载失败：' + esc(String(e && e.message || e))
        + '</div><button type="button" class="btn btn--primary" id="capPtRetry" style="margin-top:10px">重试</button></div>';
      var rb = $('capPtRetry');
      if (rb) rb.onclick = function () { loadPointBrief(pid, ptid); };
    });
  }

  // 无 ptid 进入（②开始判别直达③建点的路径之外的手输/旧链）：选一个 active 点位
  function pickPoint(pid) {
    var box = $('capPointBox');
    if (box) box.innerHTML = '<div class="card cap-point">判别记录必须挂点位，请先选择：</div>';
    callApi('/api/v2/projects/' + pid + '/points', {}, 15000).then(function (r) {
      var pts = ((r && r.points) || []).filter(function (p) { return p.status !== 'abandoned'; });
      if (box) {
        box.innerHTML = '<div class="card cap-point">判别记录必须挂点位，请先选择：</div>'
          + (pts.length
            ? '<div class="card">' + pts.map(function (p) {
                return '<button type="button" class="proj-card" data-ptid="' + esc(p.id) + '">'
                  + '<div class="proj-card__name">' + esc(p.code || '') + (p.note_name ? ' ' + esc(p.note_name) : '') + '</div></button>';
              }).join('') + '</div>'
            : '<div class="card"><div class="muted-note">还没有可判别的点位，请先在地图选点。</div>'
              + '<button type="button" class="btn btn--primary" id="capGoPoint" style="margin-top:10px">去选点</button></div>');
        box.querySelectorAll('.proj-card').forEach(function (c) {
          c.onclick = function () {
            CAP.ptid = c.dataset.ptid;
            loadPointBrief(pid, CAP.ptid);
            var sb = $('capStart');
            if (sb) sb.disabled = false;   // 选定点位后恢复主按钮（唯一主按钮口径）
            var head = box.querySelector('.cap-point');
            if (head) head.remove();
            box.querySelectorAll('.proj-card').forEach(function (x) { if (x !== c) x.remove(); });
          };
        });
        var gp = $('capGoPoint');
        if (gp) gp.onclick = function () { go('p/' + pid + '/point'); };
      }
    }).catch(function () {});
  }

  // ====== 上传（复用 app.js addImages/renderThumbs：共享 state.images）======
  function bindUpload() {
    var G = window.__ghz;
    // id 复用 #drop/#file（W3 评审）：renderThumbs 的「＋继续添加」回调固定
    // #file.click()、有图态隐藏 #drop——同 id 即同源生效，避免 dead callback
    var file = $('file'), drop = $('drop');
    if (!file || !drop || !G) return;
    var trigger = function () { file.click(); };
    drop.onclick = trigger;
    drop.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); trigger(); } };
    drop.ondragover = function (e) { e.preventDefault(); drop.classList.add('drag'); };
    drop.ondragleave = function () { drop.classList.remove('drag'); };
    drop.ondrop = function (e) {
      e.preventDefault(); drop.classList.remove('drag');
      if (e.dataTransfer && e.dataTransfer.files) G.addImages(e.dataTransfer.files);
    };
    file.onchange = function (e) {
      if (e.target.files && e.target.files.length) G.addImages(e.target.files);
      e.target.value = '';
    };
    G.renderThumbs();   // 初始空态（大拖拽区）
  }

  // ====== 描述 + 润色（POST /polish 多版本选择不覆盖原文；⑤独立实现避免耦合 judge 页）======
  function bindDesc() {
    var desc = $('capDesc');
    desc.oninput = function () { $('capCnt').textContent = desc.value.length; };
    $('capPolish').onclick = doPolish;
  }

  function doPolish() {
    var btn = $('capPolish'), text = ($('capDesc').value || '').trim();
    if (!text) { toast('请先输入描述'); return; }
    btn.disabled = true; btn.textContent = '润色中…';
    callApi('/polish', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ description: text })
    }, 60000).then(function (r) {
      var opts = (r && r.options || []).filter(Boolean);
      if (!opts.length) { toast('润色未成功：' + (r && r.note || '模型暂无有效输出') + '。原文已保留'); return; }
      var box = $('capPolishPick');
      box.innerHTML = '<div class="card__label" style="margin:0 0 8px">选择一个润色版本（不会覆盖原文）：</div>'
        + opts.map(function (o, i) {
            return '<div class="opt-item" data-i="' + i + '" tabindex="0" role="button">'
              + '<div class="opt-tag">版本' + ('ABC'[i] || (i + 1)) + '</div>'
              + '<div class="opt-text">' + esc(String(o)) + '</div></div>';
          }).join('')
        + '<div class="polish-actions"><button type="button" class="btn--soft" id="capOptCancel">取消</button></div>';
      box.style.display = 'block';
      box.querySelectorAll('.opt-item').forEach(function (el) {
        el.onclick = function () {
          $('capDesc').value = opts[+el.dataset.i];
          $('capCnt').textContent = $('capDesc').value.length;
          box.style.display = 'none'; box.innerHTML = '';
          toast('已采用版本' + ('ABC'[+el.dataset.i] || (+el.dataset.i + 1)));
        };
      });
      $('capOptCancel').onclick = function () { box.style.display = 'none'; box.innerHTML = ''; };
    }).catch(function (e) {
      toast('润色失败：' + e.message);
    }).finally(function () { btn.disabled = false; btn.textContent = '✨ 润色描述'; });
  }

  // ====== 标签（自由输入 + /records/options 建议 chips）======
  function bindTags(pid) {
    CAP.tags = [];
    var box = $('capTags');
    var redraw = function () {
      box.innerHTML = CAP.tags.map(function (t, i) {
        return '<span class="cap-tag">' + esc(t) + '<button type="button" class="cap-tag__rm" data-i="' + i + '" aria-label="删除标签">×</button></span>';
      }).join('');
      box.querySelectorAll('.cap-tag__rm').forEach(function (b) {
        b.onclick = function () { CAP.tags.splice(+b.dataset.i, 1); redraw(); };
      });
    };
    var add = function () {
      var v = ($('capTagInput').value || '').trim();
      if (!v) return;
      if (v.length > 20) { toast('标签最长 20 字'); return; }
      if (CAP.tags.indexOf(v) < 0 && CAP.tags.length < 10) CAP.tags.push(v);
      $('capTagInput').value = '';
      redraw();
    };
    $('capTagAdd').onclick = add;
    $('capTagInput').onkeydown = function (e) { if (e.key === 'Enter') { e.preventDefault(); add(); } };
    redraw();
    // 建议标签（本项目出现过的常用标签；失败静默——建议属增强信息）。
    // 端点与出参核对：GET /api/v2/projects/{pid}/records/options → {tags:[...], owners:[...]}
    // （record_routes.py:222-231；建议属项目维度数据，须带 pid）
    callApi('/api/v2/projects/' + pid + '/records/options', {}, 15000).then(function (r) {
      var sug = (r && r.tags) || [];
      if (!sug.length) return;
      var el = $('capSuggest');
      el.innerHTML = '常用：<span class="cap-suggest__list">' + sug.slice(0, 8).map(function (t) {
        return '<button type="button" class="btn-mini" data-t="' + esc(t) + '">' + esc(t) + '</button>';
      }).join('') + '</span>';
      el.querySelectorAll('button[data-t]').forEach(function (b) {
        b.onclick = function () {
          var t = b.dataset.t;
          if (CAP.tags.indexOf(t) < 0 && CAP.tags.length < 10) { CAP.tags.push(t); redraw(); }
        };
      });
    }).catch(function () {});
  }

  // ====== 提交链：uploads → analysis-tasks → run → 轮询 ======
  function bindStart() {
    $('capStart').onclick = start;
  }

  function start() {
    if (CAP.running) return;
    var G = window.__ghz;
    var ready = (G.state.images || []).filter(function (im) { return im.status === 'ready'; });
    if (!CAP.ptid) { toast('请先选择点位'); return; }
    if (!ready.length) { toast('请先上传至少 1 张有效（已就绪）图片'); return; }
    var btn = $('capStart');
    btn.disabled = true; btn.textContent = '提交中…';
    var desc = ($('capDesc').value || '').trim();

    // ① 逐张 multipart 上传（压缩 b64 → Blob；app_v2 ALLOWED_EXTS 按 filename 后缀校验）
    var uploads = ready.map(function (im) {
      var buf = atob(im.b64), arr = new Uint8Array(buf.length);
      for (var i = 0; i < buf.length; i++) arr[i] = buf.charCodeAt(i);
      var form = new FormData();
      form.append('files', new Blob([arr], { type: 'image/jpeg' }), 'cap-' + Date.now() + '-' + Math.floor(Math.random() * 1e6) + '.jpg');
      return callApi('/api/v2/uploads', { method: 'POST', body: form }, 120000);
    });
    Promise.all(uploads).then(function (savedList) {
      var hashes = [];
      savedList.forEach(function (r) { (r.saved || []).forEach(function (s) { hashes.push(s.image_hash); }); });
      if (!hashes.length) throw new Error('图片上传失败，请重试');
      // ② 建任务（项目内必挂点位）
      return callApi('/api/v2/analysis-tasks', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          image_hashes: hashes, project_id: Number(CAP.pid), point_id: Number(CAP.ptid),
          tags: CAP.tags || [],
          metadata: { user_question: desc || '请判断该边坡的地质灾害风险', description: desc }
        })
      }, 30000);
    }).then(function (t) {
      if (!t || !t.task_id) throw new Error('建任务失败');
      CAP.taskId = t.task_id; CAP.running = true; CAP.stageIdx = 0; CAP.tries = 0;
      // ③ 触发识别（run 立即返回 ANALYZING）
      return callApi('/api/v2/analysis-tasks/' + t.task_id + '/run', { method: 'POST' }, 30000);
    }).then(function (r) {
      if (!r || !r.task_id) throw new Error('识别触发失败');
      renderPolling();
      startPoll();
    }).catch(function (e) {
      btn.disabled = false; btn.textContent = '开始识别 · 约1分钟';
      $('capResult').innerHTML = '<div class="card"><div class="err-box">'
        + esc(String(e.message || e)) + '</div></div>';
    });
  }

  // 阶段映射（status → STAGES 下标）：QUEUED→①质检、ANALYZING→②③提取/研判、
  // GENERATING_REPORT→④⑤⑥评估/造价/校核、COMPLETED→全完成
  function stageOf(status) {
    return { 'QUEUED': 0, 'ANALYZING': 2, 'GENERATING_REPORT': 4, 'COMPLETED': 6 }[status];
  }

  function renderPolling() {
    var G = window.__ghz;
    var box = $('capResult');
    if (!box) return;
    var tag = CAP.ptCode ? '（点位 ' + esc(CAP.ptCode) + '）' : '';
    box.innerHTML =
      '<div class="card"><div class="loading"><div class="spinner"></div>'
      + '<div>专业分析进行中' + tag + '</div>'
      + '<ul class="stage-list" id="capStages">' + G.STAGES.map(function (s) { return '<li>' + esc(s) + '…</li>'; }).join('') + '</ul>'
      + '<div class="loading__hint" id="capHint">多图与详细分析约需 1–2 分钟，可先离开本页，识别不受影响</div></div></div>';
    paintStages();
    var sb = $('capStart');
    if (sb) { sb.disabled = true; sb.textContent = '分析中…'; }
  }

  function paintStages() {
    var G = window.__ghz;
    var ul = $('capStages');
    if (!ul) return;
    ul.querySelectorAll('li').forEach(function (li, i) {
      li.className = i < CAP.stageIdx ? 'done' : (i === CAP.stageIdx ? 'active' : '');
      li.textContent = i < CAP.stageIdx ? ('✓ ' + G.STAGES[i]) : (G.STAGES[i] + (i === CAP.stageIdx ? '…' : ''));
    });
  }

  function startPoll() {
    stopPoll();
    var n = 0;
    CAP.timer = setInterval(function () {
      n++;
      if (n > 60) {   // 3s×60=3 分钟超时
        // 超时≠失败（评审 W3#12）：后端仍在 ANALYZING/GENERATING_REPORT（远未到
        // 600s 悬挂阈），此刻引导「重新识别」POST /run 必被 409 task_not_rerunnable
        // 拒绝、误导用户以为识别失败——改为如实告知仍在后台进行，不给重试入口
        stopPoll();
        CAP.running = false;
        failView('识别仍在后台进行（超过 3 分钟未出终态）。可稍后回到本点位记录查看结果；若确认已失败可稍后再试', false);
        return;
      }
      callApi('/api/v2/analysis-tasks/' + CAP.taskId, {}, 15000).then(function (t) {
        var st = t && t.status;
        var s = stageOf(st);
        if (typeof s === 'number' && s > CAP.stageIdx) { CAP.stageIdx = Math.min(s, 5); paintStages(); }
        if (st === 'COMPLETED') {
          stopPoll(); CAP.running = false;
          var sb = $('capStart');
          if (sb) { sb.disabled = false; sb.textContent = '开始识别 · 约1分钟'; }
          if (currentRoute().indexOf('capture') >= 0) {
            // 任务自身 project_id（出参 t.project_id）拼路由：防跨项目串扰时 CAP.pid 已变
            go('p/' + (t.project_id || CAP.pid) + '/result/' + CAP.taskId);   // 人在⑤：直达⑥
          } else {
            // 人不在⑤（登记设计：轮询跨路由不中断）：不拽屏，结果落在④点位记录可看
            toast('✅ 识别完成，结果见该点位记录');
          }
        } else if (st === 'FAILED') {
          stopPoll(); CAP.running = false;
          var detail = (t.failure && (t.failure.detail || t.failure.code)) || '识别失败';
          // 失败自动重试一次（⑤状态清单）：首次 FAILED 自动再 run
          if (CAP.tries < 1) {
            CAP.tries++;
            var hint = $('capHint');
            if (hint) hint.textContent = '首次识别未成功，正在自动重试…';
            callApi('/api/v2/analysis-tasks/' + CAP.taskId + '/run', { method: 'POST' }, 30000)
              .then(function () { CAP.running = true; startPoll(); })
              .catch(function () { failView(String(detail), false); });
          } else {
            failView(String(detail), true);
          }
        }
      }).catch(function () { /* 单次轮询失败静默：下个 3s 周期继续 */ });
    }, 3000);
  }

  function failView(msg, canRetry) {
    var G = window.__ghz;
    G.stopStageTimer();
    var sb = $('capStart');
    if (sb) { sb.disabled = false; sb.textContent = '开始识别 · 约1分钟'; }
    var box = $('capResult');
    if (box) box.innerHTML = '<div class="card"><div class="err-box">本次识别未成功（' + esc(msg)
      + '）。请稍后重试。不返回伪造结果。</div>'
      + (canRetry ? '<div class="res-actions"><button type="button" class="btn btn--primary" id="capRetry">🔄 重新识别</button></div>' : '')
      + '</div>';
    var rb = $('capRetry');
    if (rb) rb.onclick = function () {
      if (!CAP.taskId) return;
      rb.disabled = true;
      callApi('/api/v2/analysis-tasks/' + CAP.taskId + '/run', { method: 'POST' }, 30000)
        .then(function () { CAP.running = true; CAP.tries = 0; renderPolling(); startPoll(); })
        .catch(function (e) {
          rb.disabled = false;
          // 409 task_not_rerunnable：任务其实还在跑（未到悬挂阈），不是失败
          if (e && e.status === 409) { toast('任务仍在识别中，请稍候；可稍后在本点位记录查看结果'); return; }
          toast('重试失败：' + e.message);
        });
    };
  }

  // 跨路由恢复：回⑤时若任务仍在跑，恢复轮询界面；有终态不重复轮询
  function restoreOrIdle() {
    if (CAP.running && CAP.taskId) {
      renderPolling();
      startPoll();
    }
  }

  window.__ghzV2Capture = { renderCapture: renderCapture, stopPoll: stopPoll };
})();
