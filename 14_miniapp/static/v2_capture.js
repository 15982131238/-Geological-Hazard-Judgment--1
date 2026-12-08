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
    // Stage 4.1：切换点位/重进采图页时强制重置 EXIF 坐标缓存——杜绝 1 号边坡的
    // GPS 坐标串台污染到 2 号边坡（若 2 号图无 EXIF）
    CAP.exifWgs84 = null;
    CAP.exifGcj = null;
    CAP.ptLatLng = null;
    stage4Tags = [];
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
      + '<div class="v3-capture-slots" id="v3CaptureSlots">'
      + '<div class="v3-slot-pill" data-slot="overview"><span class="v3-slot-pill__title">1. 全景必拍</span><span class="v3-slot-pill__hint">含坡顶、坡脚与道路相对位置</span></div>'
      + '<div class="v3-slot-pill" data-slot="closeup"><span class="v3-slot-pill__title">2. 病害特写</span><span class="v3-slot-pill__hint">裂缝宽度、危岩节理或渗水点</span></div>'
      + '<div class="v3-slot-pill" data-slot="context"><span class="v3-slot-pill__title">3. 周边环境</span><span class="v3-slot-pill__hint">排水沟、既有挡墙或承灾体</span></div>'
      + '</div>'
      + '<div class="drop" id="drop" tabindex="0" role="button" aria-label="点击或拖拽上传图片"><b>+ 点击或拖拽上传图片</b><span class="drop__hint">jpg / png，单张 ≤ 20MB · 选图自动压缩省流</span></div>'
      + '<input type="file" id="file" accept="image/jpeg,image/png,image/jpg" multiple style="display:none"/>'
      + '<div class="thumbs" id="thumbs"></div>'
      + '<div class="v3-photo-telemetry" id="v3PhotoTelemetry" hidden></div>'
      + '</div>'
      + '<div class="card">'
      + '<div class="card__label">② 现场描述（可空，系统自动识别）</div>'
      + '<div class="v3-capsules-wrap" id="v3CapsulesWrap"><div class="v3-capsules-label">⚡ 单手工况快选（点击拼入描述，再点取消，不覆盖手写内容）</div><div class="v3-capsules-grid" id="v3CapsulesGrid"></div></div>'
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
      + '<div class="v3-offline-bar" id="v3OfflineBar" hidden><span id="v3OfflineMsg">离线草稿箱</span>'
      + '<span class="v3-offline-bar__actions">'
      + '<button type="button" class="btn--soft" id="capDraftSync">📥 一键同步判读</button>'
      + '<button type="button" class="btn--soft" id="capDraftClear">清空草稿</button>'
      + '</span></div>'
      + '<button type="button" class="btn btn--primary" id="capStart" disabled title="请先选择点位">开始识别 · 约1分钟</button>'
      + '<button type="button" class="btn--soft" id="capDraftSave" style="width:100%;margin-top:8px">📥 暂存离线草稿（断网/提交失败时先存本地，联网一键同步）</button>'
      + '<div id="capResult"></div>';

    $('capBack').onclick = function () { go(ptid ? 'p/' + pid + '/records/' + ptid : 'p/' + pid + '/map'); };

    bindUpload();
    bindDesc();
    bindTags(pid);
    bindStart();
    bindStage4();
    watchThumbsForStage4();
    refreshOfflineBar();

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
      // Stage 4.1：记录点位既有 GCJ02 坐标，作为「照片距当前测点约 X m」提示基准
      if (Number(p.lat) && Number(p.lng)) {
        CAP.ptLatLng = { lat: Number(p.lat), lng: Number(p.lng) };
      } else {
        CAP.ptLatLng = null;
      }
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

  // ====== Stage 4：8 工况胶囊 + 山区离线草稿箱（外业生死痛点③④）======
  // 胶囊幂等拼接（composeConditionNote 不覆盖手写正文）；草稿箱 IndexedDB 持久
  // （Blob 直存），同步成功才删除，失败保留并记 retryCount。
  var stage4Tags = [];

  function bindStage4() {
    var fc = window.V3FieldCapture;
    if (!fc) return;

    // 8 工况胶囊渲染 + 点击（toggleConditionTag → composeConditionNote 幂等写回）
    var grid = $('v3CapsulesGrid');
    if (grid) {
      grid.innerHTML = fc.CONDITION_CAPSULES.map(function (c) {
        return '<button type="button" class="v3-capsule-btn" data-cond="' + esc(c) + '">' + esc(c) + '</button>';
      }).join('');
      grid.querySelectorAll('.v3-capsule-btn').forEach(function (btn) {
        btn.addEventListener('click', function () {
          stage4Tags = fc.toggleConditionTag(stage4Tags, btn.dataset.cond);
          btn.classList.toggle('is-selected', stage4Tags.indexOf(btn.dataset.cond) >= 0);
          var desc = $('capDesc');
          if (desc) {
            desc.value = fc.composeConditionNote(stage4Tags, desc.value);
            var cnt = $('capCnt');
            if (cnt) cnt.textContent = desc.value.length;
          }
        });
      });
    }

    // 暂存离线草稿：压缩后的图片 Blob + 坐标 + 桩号 + 工况一并落盘 IndexedDB
    var saveBtn = $('capDraftSave');
    if (saveBtn) saveBtn.onclick = function () {
      var G = window.__ghz;
      var ready = (G.state.images || []).filter(function (im) { return im.status === 'ready'; });
      if (!ready.length) { toast('当前没有已就绪图片可暂存'); return; }
      var draftImages = ready.map(function (im, i) {
        return { name: 'draft-' + (i + 1) + '.jpg', b64: im.b64 };
      });
      var draft = {
        pid: CAP.pid, ptid: CAP.ptid || null, ptCode: CAP.ptCode || '',
        description: ($('capDesc') && $('capDesc').value) || '',
        note: ($('capDesc') && $('capDesc').value) || '',
        conditionTags: stage4Tags.slice(),
        tags: (CAP.tags || []).slice(),
        exifWgs84: CAP.exifWgs84 || null,
        exifGcj: CAP.exifGcj || null,
        images: draftImages,
      };
      saveBtn.disabled = true;
      fc.draftStore.save(draft).then(function (saved) {
        saveBtn.disabled = false;
        stage4Tags = [];
        if (window.__ghz && window.__ghz.state) { window.__ghz.state.images = []; }
        G.renderThumbs();
        refreshStage4CaptureUi();
        if (saved && saved.quotaWarning) {
          toast('已暂存；离线草稿已达 20 条，建议尽快「一键同步判读」释放空间');
        } else {
          toast('已暂存离线草稿（断网不丢数据），联网后可一键同步');
        }
        refreshOfflineBar();
      }).catch(function (e) {
        saveBtn.disabled = false;
        toast('暂存失败：' + esc(String(e && e.message || e)));
      });
    };

    // 一键同步判读：逐条复用上传→建任务→run 链路；成功才删，失败保留并计重试
    var syncBtn = $('capDraftSync');
    if (syncBtn) syncBtn.onclick = function () {
      syncBtn.disabled = true; syncBtn.textContent = '同步中…';
      fc.syncAllDrafts(fc.draftStore, uploadDraft, function (prog) {
        syncBtn.textContent = '同步中 ' + prog.index + '/' + prog.total + '…';
      }).then(function (res) {
        syncBtn.disabled = false; syncBtn.textContent = '📥 一键同步判读';
        if (res.authAborted) {
          toast('登录态已过期，请重新登录后同步（' + res.total + ' 条草稿已全部保留）');
        } else if (res.busy) {
          toast('同步正在进行中，请勿重复点击');
        } else {
          toast('同步完成：成功 ' + res.synced + ' 条' + (res.failed ? '，失败 ' + res.failed + ' 条（已保留待重试）' : ''));
        }
        refreshOfflineBar();
      }).catch(function (e) {
        syncBtn.disabled = false; syncBtn.textContent = '📥 一键同步判读';
        toast('同步异常：' + esc(String(e && e.message || e)));
      });
    };

    // 清空草稿
    var clearBtn = $('capDraftClear');
    if (clearBtn) clearBtn.onclick = function () {
      var confirmFn = window.__ghz && window.__ghz.confirmBox;
      var doClear = function () {
        fc.draftStore.list().then(function (rows) {
          return Promise.all(rows.map(function (r) { return fc.draftStore.remove(r.draftId); }));
        }).then(function () {
          toast('离线草稿已清空');
          refreshOfflineBar();
        });
      };
      if (confirmFn) confirmFn('确定清空全部离线草稿？未同步的判读数据将丢失。', '清空').then(function (ok) { if (ok) doClear(); });
      else if (window.confirm) { if (window.confirm('确定清空全部离线草稿？未同步的判读数据将丢失。')) doClear(); }
      else doClear();
    };

    // 联网状态变化 → 刷新横幅（node 沙箱 window 无 addEventListener 时防御）
    if (typeof window.addEventListener === 'function') {
      window.addEventListener('online', refreshOfflineBar);
      window.addEventListener('offline', refreshOfflineBar);
    }
  }

  // 离线草稿横幅刷新：有草稿或浏览器离线时显示
  function refreshOfflineBar() {
    var fc = window.V3FieldCapture;
    var bar = $('v3OfflineBar');
    if (!fc || !bar) return;
    fc.draftStore.count().then(function (n) {
      var offline = (typeof navigator !== 'undefined' && navigator.onLine === false);
      var msg = $('v3OfflineMsg');
      if (n > 0) {
        bar.hidden = false;
        if (msg) msg.textContent = '📥 离线草稿箱：暂存 ' + n + ' 条判读待同步'
          + (offline ? '（当前设备离线，回驻地联网后一键同步）' : '');
      } else if (offline) {
        bar.hidden = false;
        if (msg) msg.textContent = '当前设备离线：可正常暂存离线草稿，联网后一键同步判读';
      } else {
        bar.hidden = true;
      }
    }).catch(function () {});
  }

  // Stage 4.1：收集当前采图现场 → 离线草稿（含 EXIF 双坐标、工况胶囊、描述、图片 Blob）
  function saveCurrentAsOfflineDraft(msg) {
    var G = window.__ghz;
    var ready = (G.state.images || []).filter(function (im) { return im.status === 'ready'; });
    if (!ready.length) { toast(msg + '（无已就绪图片，未暂存）'); return; }
    var fc = window.V3FieldCapture;
    var desc = $('capDesc');
    // Stage 4.1：草稿图片改存 b64 字符串（100% 结构化序列化安全）——实测 Blob 经
    // IndexedDB 往返后在同步执行瞬间退化为普通 Object，FormData.append 报错
    var draftImages = ready.map(function (im, i) {
      return { name: 'draft-' + (i + 1) + '.jpg', b64: im.b64 };
    });
    var draft = {
      pid: CAP.pid, ptid: CAP.ptid || null, ptCode: CAP.ptCode || '',
      description: (desc && desc.value) || '',
      note: (desc && desc.value) || '',
      conditionTags: stage4Tags.slice(),
      tags: (CAP.tags || []).slice(),
      exifWgs84: CAP.exifWgs84 || null,
      exifGcj: CAP.exifGcj || null,
      images: draftImages,
    };
    fc.draftStore.save(draft).then(function (saved) {
      stage4Tags = [];
      if (window.__ghz && window.__ghz.state) { window.__ghz.state.images = []; }
      G.renderThumbs();
      refreshStage4CaptureUi();
      if (saved && saved.quotaWarning) {
        toast(msg + '；离线草稿已达 20 条，建议尽快一键同步');
      } else {
        toast(msg);
      }
      refreshOfflineBar();
    }).catch(function (e) {
      toast('暂存失败：' + esc(String(e && e.message || e)));
    });
  }

  // 草稿同步上传：复用 start() 的「uploads → 建任务 → run」真实链路
  async function uploadDraft(draft) {
    var uploads = (draft.images || []).map(function (img, i) {
      var form = new FormData();
      if (img.blob instanceof Blob) {
        form.append('files', img.blob, 'draft-' + Date.now() + '-' + Math.floor(Math.random() * 1e6) + '-' + i + '.jpg');
      } else if (img.b64) {
        var buf = atob(img.b64), arr = new Uint8Array(buf.length);
        for (var k = 0; k < buf.length; k++) arr[k] = buf.charCodeAt(k);
        form.append('files', new Blob([arr], { type: 'image/jpeg' }),
          'draft-' + Date.now() + '-' + Math.floor(Math.random() * 1e6) + '-' + i + '.jpg');
      } else {
        throw new Error('draft_image_missing: images[' + i + ']');
      }
      return callApi('/api/v2/uploads', { method: 'POST', body: form }, 120000);
    });
    var savedList = await Promise.all(uploads);
    var hashes = [];
    savedList.forEach(function (r) { (r.saved || []).forEach(function (s2) { hashes.push(s2.image_hash); }); });
    if (!hashes.length) throw new Error('图片上传失败');
    var t = await callApi('/api/v2/analysis-tasks', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        image_hashes: hashes, project_id: Number(draft.pid), point_id: Number(draft.ptid),
        tags: draft.tags || [],
        metadata: { user_question: draft.note || '请判断该边坡的地质灾害风险', description: draft.note,
          exif_wgs84: draft.exifWgs84 || null, exif_gcj02: draft.exifGcj || null }
      })
    }, 30000);
    if (!t || !t.task_id) throw new Error('建任务失败');
    var run = await callApi('/api/v2/analysis-tasks/' + t.task_id + '/run', { method: 'POST' }, 30000);
    if (!run || !run.task_id) throw new Error('识别触发失败');
    return run;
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
      if (e.target.files && e.target.files.length) handleStage4Files(e.target.files);
      e.target.value = '';
    };
    G.renderThumbs();   // 初始空态（大拖拽区）
  }

  // ====== Stage 4：选图预处理管线（先 EXIF 后压图，异常回退原流程）======
  // 外业生死痛点①②：手机原图自带 GPS 经纬度手抄易错 → EXIF 自动反读；
  // 6-12MB 原图弱网卡死 → Canvas 智能压缩（长边 1600 / q0.82）+ 小图豁免保护。
  function handleStage4Files(fileList) {
    var G = window.__ghz;
    var files = Array.prototype.slice.call(fileList || []);
    if (!files.length) return;
    var fc = window.V3FieldCapture;
    if (!fc || !fc.prepareFieldPhoto) { G.addImages(files); return; }   // 引擎未加载回退原流程
    var telemetry = $('v3PhotoTelemetry');
    if (telemetry) { telemetry.hidden = false; telemetry.textContent = '正在读取 EXIF / 智能压缩…'; }
    var results = [];
    var chain = Promise.resolve();
    files.forEach(function (f) {
      chain = chain.then(function () {
        return fc.prepareFieldPhoto(f, {}).then(function (res) {
          results.push(res);
          if (res.exif && res.exif.wgs84_lat != null) {
            // Stage 4.1：WGS84 与 GCJ02 双份缓存——前者进提交载荷/草稿（明确标注坐标系），
            // 后者仅用于与既有测点（GCJ02）做距离比对
            CAP.exifWgs84 = { lat: res.exif.wgs84_lat, lng: res.exif.wgs84_lon };
            if (window.__ghzWgs84) {
              try {
                var gcj = window.__ghzWgs84.wgs84ToGcj02(res.exif.wgs84_lon, res.exif.wgs84_lat);
                CAP.exifGcj = { lat: gcj.lat, lng: gcj.lng };
              } catch (e) {}
            }
          }
        });
      });
    });
    chain.then(function () {
      var okFiles = results.map(function (r) { return r.file; });
      if (okFiles.length) G.addImages(okFiles);
      // 遥测条明确标注 EXIF(WGS84) 坐标系，避免与高德 GCJ02 混淆；点位既有坐标
      // 与照片 EXIF 距离 >50m 时温和提示（不静默覆盖既有桩号坐标）
      var distanceHint = '';
      // 坐标系同基准契约：EXIF(WGS84) 已转 GCJ02 存于 exifGcj，测点坐标（ptLatLng）
      // 亦为 GCJ02（前端建点时 wgs84ToGcj02 后入库）——双方同系比对，严禁混算
      if (CAP.exifGcj && CAP.ptLatLng) {
        var dist = (fc.haversineMeters || Math.hypot) && fc.haversineMeters
          ? fc.haversineMeters(CAP.exifGcj.lat, CAP.exifGcj.lng, CAP.ptLatLng.lat, CAP.ptLatLng.lng)
          : null;
        if (dist != null && dist > 50) distanceHint = ' · 照片距当前测点约 ' + dist + ' m（如需更新坐标请人工核对）';
      }
      if (telemetry) {
        telemetry.innerHTML = results.map(function (r) {
          var bits = [];
          if (r.compressed) bits.push('已压缩 ' + r.originalKB + 'KB→' + r.finalKB + 'KB（-' + r.savedPct + '%）');
          else if (r.skipReason === 'already_compact') bits.push('已紧凑，免压直传');
          else if (r.skipReason === 'tiny_image_preserved' || r.skipReason === 'tiny_dimension_preserved') bits.push('极小图原样保留');
          else bits.push('原样直传');
          if (r.exif && r.exif.wgs84_lat != null) bits.push('已识别 EXIF(WGS84) 坐标 ' + r.exif.wgs84_lat + ', ' + r.exif.wgs84_lon);
          return '<span class="v3-photo-telemetry__tag">' + esc(bits.join(' · ')) + '</span>';
        }).join('');
        telemetry.hidden = false;
        if (distanceHint) {
          telemetry.innerHTML += '<span class="v3-photo-telemetry__tag">' + esc(distanceHint) + '</span>';
        }
      }
      // 注意：此处不调 refreshStage4CaptureUi——G.addImages 内部 FileReader 异步读图，
      // 此刻 state.images 尚未入列，抢跑刷新会误清遥测（0 张判定）；#thumbs 的
      // MutationObserver 会在缩略图渲染完成后触发正确的 refreshStage4CaptureUi。
    }).catch(function () {
      G.addImages(files);   // 引擎异常回退：绝不阻断上传
      if (telemetry) telemetry.hidden = true;
    });
  }

  // Stage 4.1 单一真相源刷新：选图后 / 删缩略图后 / 暂存草稿后 / 提交成功后 /
  // 重进采图页统一调用——严格按真实图片数点亮槽位；图片归零时彻底清零 EXIF
  // 缓存、隐藏遥测条并重置工况胶囊，杜绝跨点位坐标与工况串台。
  function refreshStage4CaptureUi() {
    var G = window.__ghz;
    var imgs = (G && G.state && G.state.images) || [];
    paintSlots(imgs.length);
    if (imgs.length === 0) {
      CAP.exifWgs84 = null;
      CAP.exifGcj = null;
      stage4Tags = [];
      var bar = $('v3PhotoTelemetry');
      if (bar) { bar.innerHTML = ''; bar.hidden = true; }
      var grid = $('v3CapsulesGrid');
      if (grid) {
        grid.querySelectorAll('.v3-capsule-btn.is-selected').forEach(function (b2) {
          b2.classList.remove('is-selected');
        });
      }
      var desc = $('capDesc');
      if (desc && /^\[现场工况：[^\]]*\]\s*\n?/.test(desc.value)) {
        desc.value = desc.value.replace(/^\[现场工况：[^\]]*\]\s*\n?/, '');
        var cnt = $('capCnt');
        if (cnt) cnt.textContent = desc.value.length;
      }
    }
  }

  // #thumbs 删缩略图（app.js renderThumbs 的 .thumb__rm）后反向联动：以
  // MutationObserver 监听子树变化，避免侵入 app.js 既有删图逻辑
  function watchThumbsForStage4() {
    var thumbs = $('thumbs');
    if (!thumbs || typeof MutationObserver !== 'function') return;
    new MutationObserver(function () { refreshStage4CaptureUi(); }).observe(thumbs, {
      childList: true, subtree: true,
    });
  }

  // Stage 4：3 槽引导条点亮（已选图片数 1/2/3 → 前 n 槽 is-filled）
  function paintSlots(count) {
    var box = $('v3CaptureSlots');
    if (!box) return;
    var pills = box.querySelectorAll('.v3-slot-pill');
    for (var i = 0; i < pills.length; i++) {
      pills[i].classList.toggle('is-filled', i < count);
    }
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
    // Stage 4.1 断网兜底：外业第一反应是点「开始识别」——断网时自动转存离线
    // 草稿箱（照片 Blob + 文字 + 工况 + EXIF 坐标全量保留），绝不白跑一趟
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      saveCurrentAsOfflineDraft('当前无网络，已自动转存到离线草稿箱（联网后可一键同步）');
      return;
    }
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
          metadata: { user_question: desc || '请判断该边坡的地质灾害风险', description: desc,
            exif_wgs84: CAP.exifWgs84 || null, exif_gcj02: CAP.exifGcj || null }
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
      // Stage 4.1 断网自动兜底：网络中断错误自动转存离线草稿（照片+文字+工况+EXIF 全量）
      var fc = window.V3FieldCapture;
      if (fc && fc.isNetworkOfflineError && fc.isNetworkOfflineError(e)) {
        saveCurrentAsOfflineDraft('网络连接中断，已自动转存到离线草稿箱（联网后可一键同步）');
        return;
      }
      btn.disabled = false; btn.textContent = '开始识别 · 约1分钟';
      $('capResult').innerHTML = '<div class="card"><div class="err-box">'
        + esc(String(e.message || e)) + '</div>'
        + '<div class="card__hint" style="margin-top:8px">弱网/断网？可点下方「📥 暂存离线草稿」先存本地，回驻地联网后一键同步判读。</div></div>';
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
      + '<div id="v3SsePanelBox" style="margin:10px 0"></div>'
      + '<ul class="stage-list" id="capStages">' + G.STAGES.map(function (s) { return '<li>' + esc(s) + '…</li>'; }).join('') + '</ul>'
      + '<div class="loading__hint" id="capHint">多图与详细分析约需 1–2 分钟，可先离开本页，识别不受影响</div></div></div>';
    paintStages();

    // Stage 6：5 步专家思维透明流（SSE + Bearer；异常静默，既有轮询仍是权威状态机）
    var enh = window.V3ResultEnhance;
    var token = window.__ghzToken;
    if (enh && typeof window.__ghzToken === 'string' && window.__ghzToken) {
      var panelHost = $('v3SsePanelBox');
      if (panelHost) {
        panelHost.innerHTML = enh.renderProgressTrackHtml('vision', 10, '1/5 任务已受理，准备提取现场照片病害特征...');
        enh.consumeProgressStream(
          '/api/v3/tasks/' + CAP.taskId + '/stream',
          { Authorization: 'Bearer ' + window.__ghzToken },
          {
            onProgress: function (d) {
              var panel = panelHost.querySelector('.v3-sse-panel');
              if (!panel) return;
              var nm = panel.querySelector('.v3-sse-msg');
              var pc = panel.querySelector('.v3-sse-pct');
              var fill = panel.querySelector('.v3-sse-bar__fill');
              if (nm && d.message) nm.textContent = d.message;
              if (pc) pc.textContent = (d.percent || 0) + '%';
              if (fill) fill.style.width = (d.percent || 0) + '%';
              var order = ['vision', 'rag', 'reasoning', 'cost_safety', 'complete'];
              var cur = order.indexOf(d.stage);
              panel.querySelectorAll('.v3-sse-step').forEach(function (st, i) {
                st.classList.toggle('is-done', i < cur);
                st.classList.toggle('is-active', i === cur);
              });
            },
            onComplete: function () {
              var fill = panelHost.querySelector('.v3-sse-bar__fill');
              if (fill) fill.style.width = '100%';
            }
          }
        ).catch(function () { /* SSE 异常静默：轮询兜底 */ });
      }
    }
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
