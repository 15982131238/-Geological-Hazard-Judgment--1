// 14_miniapp/static/v2_edit.js — W3：⑦修改保存 screen-edit（定稿 L152-166、D1/D2/D13）
// 可修改=全部识别内容（标签 chips 增删/紧急等级下拉/灾种/描述/成因/方案/造价摘要）；
// 不可修改=时间与判别人（不提供输入、提交体恒不含 owner_uid/created_at——后端
// locked_field 400 双保险，app_v2.py:637-640）。
// 空语义同文（app_v2.py:631-632）：tags:[] 清空标签；文本 '' 清空覆盖层回落识别原值
// （输入框下附提示）；urgency 未改动时不提交该键（缺键=不改）。
// 失败机器码→中文映射逐码覆盖 app_v2.py:628-632 的 11 个 code；保存即直接生效，
// changed:false（幂等）亦按成功处理；成功回⑥并重取任务。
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

  // 失败机器码 → 中文文案（逐码覆盖 app_v2.py:628-632 清单）
  var CODE_MSG = {
    not_author: '仅判别人本人可修改自己的记录',
    frozen: '该记录已复核定稿，内容已冻结不可修改',
    locked_field: '时间与判别人是记录固有属性，不可修改',
    unknown_fields: '提交了不支持修改的字段',
    tags_invalid: '标签格式不合法',
    tags_limit: '标签最多 10 条',
    tag_invalid: '单个标签需 1~20 字',
    tag_too_long: '单个标签最长 20 字',
    urgency_invalid: '紧急等级取值不合法（E0~E4）',
    field_invalid: '修改内容格式不合法',
    field_too_long: '修改内容超长（单字段 ≤2000 字）'
  };

  function renderEdit(main, pid, taskId) {
    pid = String(pid); taskId = String(taskId);
    main.innerHTML = '<div id="editBox"><div class="loading"><div class="spinner"></div>'
      + '<div>正在加载记录…</div></div></div>';
    callApi('/api/v2/analysis-tasks/' + taskId, {}, 20000).then(function (task) {
      if (!$('editBox')) return;
      draw(pid, taskId, task || {});
    }).catch(function (e) {
      var box = $('editBox');
      if (!box) return;
      box.innerHTML = '<div class="card"><div class="err-box">记录加载失败：' + esc(String(e.message || e)) + '</div>'
        + '<button type="button" class="btn btn--primary" id="editRetry" style="margin-top:12px">重试</button></div>';
      var rb = $('editRetry');
      if (rb) rb.onclick = function () { renderEdit(main, pid, taskId); };
    });
  }

  function draw(pid, taskId, task) {
    var point = task.point || {};
    var rec = task.record || {};
    var me = window.__ghzCurrentUser ? window.__ghzCurrentUser() : null;
    var mine = !!(me && me.id != null && Number(task.owner_uid) === Number(me.id));

    // 非判别人路由守卫不可达（前端隐藏 + 后端 PATCH 403 双保险，定稿 L149/§七 UI 验收）
    if (!mine) {
      $('editBox').innerHTML = '<div class="card edit-denied"><div class="card__label">仅判别人可修改</div>'
        + '<div class="muted-note">这条记录的判别人是 ' + esc(task.owner_name || '其他成员')
        + '，仅判别人本人可修改自己的记录。</div>'
        + '<button type="button" class="btn btn--primary" id="editDeniedBack" style="margin-top:14px">← 返回结果</button></div>';
      $('editDeniedBack').onclick = function () {
        // 返回只消费来路栈、不压栈（经 go() 会把刚离开的屏压回栈，来回跳）
        window.__ghzNavBack('p/' + pid + '/result/' + taskId);
      };
      return;
    }

    var title = (point.code || '修改') + (point.note_name ? ' ' + point.note_name : '');
    var when = String(task.created_at || '').replace('T', ' ').slice(0, 16);
    $('editBox').innerHTML =
      '<div class="map-topbar"><button type="button" class="map-back" id="editBack" aria-label="返回结果">←</button>'
      + '<span class="map-topbar__name">修改 · ' + esc(title) + '</span>'
      + '<span class="map-topbar__ops"></span></div>'
      + '<div class="card">'
      + '<div class="card__label">标签 <span class="card__hint">≤10 条，每条 1~20 字；全部删除后保存即清空标签</span></div>'
      + '<div class="cap-tags" id="editTags"></div>'
      + '<div class="cap-tag-add"><input id="editTagInput" type="text" maxlength="20" placeholder="输入标签后回车"/>'
      + '<button type="button" class="btn--soft" id="editTagAdd">＋ 加标签</button></div>'
      + '</div>'
      + '<div class="card">'
      + '<div class="pt-form__row"><span class="pt-form__k">紧急等级</span>'
      + '<select id="editUrgency" class="proj-input" style="width:auto;min-width:120px">'
      + '<option value="">' + (rec.urgency ? esc(rec.urgency) + '（不修改）' : '（不修改，当前未定级）') + '</option>'
      + ['E0', 'E1', 'E2', 'E3', 'E4'].map(function (u) {
          return '<option value="' + u + '"' + (rec.urgency === u ? ' selected' : '') + '>' + u + '</option>';
        }).join('')
      + '</select></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">灾种</span>'
      + '<input id="editHazard" class="proj-input" type="text" maxlength="2000" value="' + esc(rec.hazard || '') + '"/></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">专业描述</span>'
      + '<textarea id="editDesc" class="proj-input" rows="3" maxlength="2000">' + esc(rec.description || '') + '</textarea></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">成因要点</span>'
      + '<textarea id="editCause" class="proj-input" rows="2" maxlength="2000">' + esc(rec.cause_summary || '') + '</textarea></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">治理方案要点</span>'
      + '<textarea id="editPlan" class="proj-input" rows="2" maxlength="2000">' + esc(rec.plan_summary || '') + '</textarea></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">造价暂估</span>'
      + '<textarea id="editCost" class="proj-input" rows="2" maxlength="2000">' + esc(rec.cost_digest || '') + '</textarea></div>'
      + '<div class="muted-note">文本框留空保存 = 清除该项修改，恢复识别原值；'
      + '紧急等级未改动时不提交（保持识别原值）。</div>'
      + '</div>'
      // 时间与判别人是记录固有属性：不提供输入控件、不提交（后端 locked_field 400 兜底）
      + '<div class="card"><div class="pt-form__row"><span class="pt-form__k">判别人</span><span class="pt-form__v">'
      + esc(task.owner_name || '—') + '</span></div>'
      + '<div class="pt-form__row"><span class="pt-form__k">判别时间</span><span class="pt-form__v">'
      + esc(when) + '</span></div></div>'
      + '<div class="muted-note" id="editMsg"></div>'
      + '<button type="button" class="btn btn--primary map-cta" id="editSave">保存并生效</button>'
      + '<button type="button" class="btn--soft map-cta" id="editCancel" style="width:100%">取消</button>';

    $('editBack').onclick = function () {
      // 返回只消费来路栈、不压栈（经 go() 会把刚离开的屏压回栈，来回跳）
      window.__ghzNavBack('p/' + pid + '/result/' + taskId);
    };
    // 「取消」语义等同返回：走同一入口，只消费来路栈、不压栈
    $('editCancel').onclick = function () { window.__ghzNavBack('p/' + pid + '/result/' + taskId); };

    // 标签 chips 增删
    var tags = (rec.tags || []).slice();
    var tagBox = $('editTags');
    var redraw = function () {
      tagBox.innerHTML = tags.map(function (t, i) {
        return '<span class="cap-tag">' + esc(t) + '<button type="button" class="cap-tag__rm" data-i="' + i + '" aria-label="删除标签">×</button></span>';
      }).join('');
      tagBox.querySelectorAll('.cap-tag__rm').forEach(function (b) {
        b.onclick = function () { tags.splice(+b.dataset.i, 1); redraw(); };
      });
    };
    var addTag = function () {
      var v = ($('editTagInput').value || '').trim();
      if (!v) return;
      if (v.length > 20) { toast('标签最长 20 字'); return; }
      if (tags.indexOf(v) < 0 && tags.length < 10) tags.push(v);
      $('editTagInput').value = '';
      redraw();
    };
    $('editTagAdd').onclick = addTag;
    $('editTagInput').onkeydown = function (e) { if (e.key === 'Enter') { e.preventDefault(); addTag(); } };
    redraw();

    $('editSave').onclick = function () {
      var msg = $('editMsg'), btn = $('editSave');
      if (btn.disabled) return;   // 防重入（同 projSave/btnCreate 口径）
      btn.disabled = true;
      msg.textContent = '保存中…';
      // 提交体恒为 7 字段白名单；urgency 未改动时不提交（缺键=不改，同文实现）
      var body = {
        tags: tags,   // tags:[] 即清空标签（同文实现）
        hazard: $('editHazard').value,
        description: $('editDesc').value,
        cause_summary: $('editCause').value,
        plan_summary: $('editPlan').value,
        cost_digest: $('editCost').value
      };
      var u = $('editUrgency').value;
      if (u) body.urgency = u;
      callApi('/api/v2/analysis-tasks/' + taskId + '/record', {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      }, 30000).then(function (r) {
        // changed:false（幂等）亦按成功处理：回⑥并重取任务
        toast('已保存并生效，项目成员可见');
        go('p/' + pid + '/result/' + taskId);
      }).catch(function (e) {
        btn.disabled = false;
        msg.textContent = failMsg(e);
      });
    };
  }

  // 失败机器码 → 中文（逐码映射 + HTTP 状态兜底）
  function failMsg(e) {
    var m = /code[=:：]\s*([a-z_]+)/i.exec(String(e && e.detail || ''));
    var code = (e && e.code) || (m && m[1]);
    if (code && CODE_MSG[code]) return CODE_MSG[code];
    var st = e && e.status;
    if (st === 403) return '仅判别人本人可修改自己的记录';
    if (st === 400) return '提交内容不合法：' + String(e.detail || '').replace(/^服务器返回 400：/, '');
    return '保存失败：' + String((e && e.message) || e);
  }

  window.__ghzV2Edit = { renderEdit: renderEdit, CODE_MSG: CODE_MSG };
})();
