// 14_miniapp/static/app.js — 单页同屏版 v4
// 修复：多图上传（FileList 快照）、润色多版本、结果内联、增强错误提示
(function () {
  'use strict';

  const useMock = false;
  // API 用同源相对路径：后端直接托管前端时，fetch('/analyze') 即同源；
  // 旧的双服务模式（8080→1003）通过 GEOHAZARD_API_BASE 兼容。
  const API = window.GEOHAZARD_API_BASE || '';

  const state = { images: [], description: '', analyzing: false, reading: 0, hasResult: false };
  // 顶部"开始识别"按钮可见性：分析中或已有结果时隐藏（结果页底部已有
  // "重新识别 / 清空并重新上传"两个入口，顶部按钮不再重复展示）
  function updateStartVisibility() {
    const btn = $('#start'); if (!btn) return;
    btn.style.display = (state.analyzing || state.hasResult) ? 'none' : '';
  }
  // 最近一次分析的输出（供润色引用图片识别信息，作为合法素材）
  let lastAnalysisContext = null;
  // 阶段定时器句柄提升为模块级：任何渲染路径（成功/失败/历史恢复/重新识别）先清理，
  // 防止定时器残留导致阶段提示在非分析状态下继续切换（防重复渲染防御护栏）
  let stageTimer = null;

  // ====== 跨页面分析状态（切到历史/个人信息再切回，识别不中断、可恢复）======
  // 分析请求由页面 JS 发起，SPA 内切换路由不会中断 fetch；这里把"进行中/结果/失败"
  // 提升为模块级状态，切回"灾害判断"时由 renderMain 按状态恢复渲染。
  const STAGES = [
    '① 图片质量检查',
    '② 可见证据提取',
    '③ 灾害类型与成因研判',
    '④ 风险等级评估',
    '⑤ 治理与造价比选',
    '⑥ 规范与安全校核',
  ];
  let stageIdx = 0;        // 当前推进到的阶段（模块级，定时器跨路由继续推进）
  let lastResult = null;   // 最近一次成功结果（完成但用户不在本页时先存这里）
  let lastFailedMsg = null; // 最近一次失败信息（切回来能看到失败原因并可重试）
  const currentRoute = () => (window.__ghzCurrentRoute ? window.__ghzCurrentRoute() : 'judge');
  const refreshNav = () => { if (window.__ghzRefreshNav) { try { window.__ghzRefreshNav(); } catch (e) {} } };

  const STATUS_TXT = {
    ready: '已就绪', dup: '重复', error_format: '格式错误', error_size: '过大', error_read: '读取失败', error_tiny: '图片过小'
  };

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function toast(msg, ms) {
    const t = $('#toast'); if (!t) return;
    t.textContent = msg; t.classList.add('show');
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), ms || 2400);
  }

  // 页面内确认框（替代原生 confirm）：内嵌浏览器（Electron webview 等）不支持原生
  // confirm 弹窗，静默返回 false 导致删除/移除类操作"点了没反应"（云端实测反馈）。
  // confirmBox(msg) → Promise<boolean>；同屏同时只存在一个确认框
  function confirmBox(msg, okText) {
    return new Promise((resolve) => {
      let box = document.getElementById('ghzConfirmBox');
      if (box) box.remove();
      box = document.createElement('div');
      box.id = 'ghzConfirmBox';
      box.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.45);'
        + 'display:flex;align-items:center;justify-content:center;padding:24px';
      const card = document.createElement('div');
      card.style.cssText = 'background:#fff;border-radius:14px;max-width:320px;width:100%;'
        + 'padding:20px 18px;box-shadow:0 12px 40px rgba(0,0,0,.25);font-size:14px;'
        + 'color:#333;line-height:1.6;white-space:pre-line';
      card.textContent = msg;
      const btns = document.createElement('div');
      btns.style.cssText = 'display:flex;gap:10px;margin-top:16px';
      const mkBtn = (txt, primary) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = txt;
        b.style.cssText = 'flex:1;padding:10px 0;border-radius:9px;border:0;font-size:15px;'
          + 'cursor:pointer;'
          + (primary ? 'background:#c0392b;color:#fff;' : 'background:#eef2f1;color:#555;');
        return b;
      };
      const ok = mkBtn(okText || '确定', true);
      const cancel = mkBtn('取消', false);
      btns.appendChild(ok); btns.appendChild(cancel);
      card.appendChild(btns);
      box.appendChild(card);
      document.body.appendChild(box);
      const done = (v) => { box.remove(); document.removeEventListener('keydown', onKey); resolve(v); };
      const onKey = (e) => { if (e.key === 'Escape') done(false); };
      document.addEventListener('keydown', onKey);
      ok.onclick = () => done(true);
      cancel.onclick = () => done(false);
      box.onclick = (e) => { if (e.target === box) done(false); };
    });
  }

  // 统一 fetch，带清晰错误信息
  async function api(path, opts, timeoutMs) {
    const ctrl = new AbortController();
    const tid = setTimeout(() => ctrl.abort(), timeoutMs || 60000);
    try {
      const opts2 = Object.assign({ signal: ctrl.signal }, opts);
      if (window.__ghzToken) {
        opts2.headers = Object.assign({}, opts2.headers, { 'Authorization': 'Bearer ' + window.__ghzToken });
      }
      const r = await fetch(API + path, opts2);
      if (!r.ok) {
        let body = null; try { body = await r.json(); } catch (e) {}
        const detail = (body && body.detail) || '';
        const dstr = (typeof detail === 'string') ? detail : JSON.stringify(detail);
        const err = new Error('服务器返回 ' + r.status + (dstr ? '：' + dstr : ''));
        err.status = r.status; err.detail = dstr; // 结构化状态码/明细：调用方按 err.status 分支，勿解析错误文案
        err.code = (body && typeof body.code === 'string') ? body.code : ''; // W3：APIError 机器码（⑦中文文案映射）
        throw err;
      }
      return await r.json();
    } catch (e) {
      if (e.name === 'AbortError') throw new Error('请求超时');
      if (e.message === 'Failed to fetch')
        throw new Error('无法连接后端（端口 1003）。请确认已运行 启动.bat，后端正在启动中请稍等');
      throw e;
    } finally { clearTimeout(tid); }
  }

  // ====== 图片压缩 ======
  function readAndCompress(file, maxDim, quality) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onerror = () => reject(new Error('读取失败'));
      fr.onload = () => {
        const img = new Image();
        img.onload = () => {
          let w = img.width, h = img.height;
          if (Math.min(w, h) < 100) { reject(new Error('TINY:' + w + 'x' + h)); return; }
          const s = Math.min(1, maxDim / Math.max(w, h));
          w = Math.round(w * s); h = Math.round(h * s);
          const cv = document.createElement('canvas');
          cv.width = w; cv.height = h;
          cv.getContext('2d').drawImage(img, 0, 0, w, h);
          const url = cv.toDataURL('image/jpeg', quality);
          resolve(url.split(',')[1]);
        };
        img.onerror = () => reject(new Error('图片解码失败'));
        img.src = fr.result;
      };
      fr.readAsDataURL(file);
    });
  }

  // 关键修复：先把 FileList 拍成数组快照，再异步压缩（避免 file.value='' 清空原列表）
  // 逐张记录状态：ready / dup / error_format / error_size / error_read
  async function addImages(fileList) {
    if (state.analyzing) { toast('分析中，已锁定上传'); return; }
    const files = Array.prototype.slice.call(fileList); // 快照
    for (const f of files) {
      if (!/image\/(jpeg|png|jpg)/.test(f.type)) { state.images.push({ status: 'error_format', name: f.name }); continue; }
      if (f.size > 20 * 1024 * 1024) { state.images.push({ status: 'error_size', name: f.name }); continue; }
      try {
        const b64 = await readAndCompress(f, 1280, 0.85);
        const thumb = await readAndCompress(f, 160, 0.7);
        // 去重：与已有 ready 图比对 base64
        const dup = state.images.some((im) => im.status === 'ready' && im.b64 === b64);
        state.images.push({ b64, thumb, name: f.name, status: dup ? 'dup' : 'ready' });
        if (dup) toast('图片重复，已标记：' + f.name);
      } catch (e) {
        if (e && typeof e.message === 'string' && e.message.indexOf('TINY:') === 0) {
          state.images.push({ status: 'error_tiny', name: f.name, tiny: e.message.slice(5) });
          toast('图片过小（' + e.message.slice(5) + ' 像素），请上传真实照片：' + f.name);
        } else { state.images.push({ status: 'error_read', name: f.name }); }
      }
    }
    renderThumbs();
  }

  const readyImages = () => state.images.filter((im) => im.status === 'ready');

  function renderThumbs() {
    const box = $('#thumbs');
    if (!box) return;
    const lock = state.analyzing;
    const hasImgs = state.images.length > 0;
    // 无图：只显示大拖拽区，隐藏"继续添加"和计数；
    // 有图：隐藏大拖拽区，显示缩略图 + "继续添加" + 计数。
    const drop = $('#drop');
    if (drop) drop.style.display = hasImgs ? 'none' : '';
    if (!hasImgs) { box.innerHTML = ''; return; }
    box.innerHTML = state.images.map((im, i) =>
      '<div class="thumb thumb--' + im.status + '">' +
        (im.thumb ? '<img src="data:image/jpeg;base64,' + im.thumb + '" alt=""/>' : '<div class="thumb__ph">' + esc(STATUS_TXT[im.status] || '') + '</div>') +
        '<span class="thumb__idx">' + (i + 1) + '</span>' +
        '<span class="thumb__st">' + esc(STATUS_TXT[im.status] || '') + '</span>' +
        '<button class="thumb__rm" data-i="' + i + '" aria-label="删除第' + (i + 1) + '张">×</button>' +
      '</div>').join('') +
      '<button class="thumb thumb--add" id="addMore" ' + (lock ? 'disabled' : '') + ' aria-label="继续添加图片">＋<span class="thumb__addtxt">继续添加</span></button>' +
      '<div class="thumbs__count">已选 ' + readyImages().length + ' 张有效图片</div>';
    box.querySelectorAll('.thumb__rm').forEach((b) => {
      b.onclick = (e) => { e.stopPropagation(); if (state.analyzing) return; state.images.splice(+b.dataset.i, 1); renderThumbs(); };
    });
    const am = $('#addMore');
    if (am) am.onclick = () => { if (!state.analyzing) $('#file').click(); };
  }

  // ====== 主界面（单页同屏）======
  function renderMain() {
    $('#main').innerHTML =
      '<div class="hero-banner"><div class="hero-banner__txt"><b>山区公路边坡智能初判</b><span>上传现场照片，约 1 分钟出结果 · 仅供初筛，以专业核查为准</span></div></div>' +
      '<div class="card">' +
        '<div class="card__label">① 上传图片 <span class="card__hint">支持多张，自动去重</span></div>' +
        '<div class="drop" id="drop" tabindex="0" role="button" aria-label="点击或拖拽上传图片"><b>+ 点击或拖拽上传图片</b><span class="drop__hint">jpg / png，单张 ≤ 20MB</span></div>' +
        '<input type="file" id="file" accept="image/jpeg,image/png,image/jpg" multiple style="display:none"/>' +
        '<div class="thumbs" id="thumbs"></div>' +
      '</div>' +
      '<div class="card">' +
        '<div class="card__label">② 现场描述</div>' +
        // 灾害类型三级联动选择器（必填）：工程大类 → 灾害子类 → 描述术语
        '<textarea id="desc" placeholder="例如：公路边坡，昨天雨后开始掉石头，坡脚有裂缝，下面有住户…（可不填，系统将自动识别）"></textarea>' +
        '<div class="desc-foot">' +
          '<button class="btn--soft" id="polish">✨ 润色描述</button>' +
          '<span class="counter"><span id="cnt">0</span> 字</span>' +
        '</div>' +
        '<div id="polishPick" class="polish-pick" style="display:none"></div>' +
      '</div>' +
      '<button class="btn btn--primary" id="start">开始识别</button>' +
      '<div id="result"></div>';

    const file = $('#file'), drop = $('#drop');
    const triggerFile = () => { if (!state.analyzing) file.click(); };
    drop.onclick = triggerFile;
    drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); triggerFile(); } };
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('drag'); };
    drop.ondragleave = () => drop.classList.remove('drag');
    drop.ondrop = (e) => {
      e.preventDefault(); drop.classList.remove('drag');
      if (e.dataTransfer && e.dataTransfer.files) addImages(e.dataTransfer.files);
    };
    file.onchange = (e) => {
      if (e.target.files && e.target.files.length) addImages(e.target.files);
      e.target.value = '';
    };

    // 回填现场描述（切到历史/个人信息再切回，输入内容不丢失）
    const desc = $('#desc');
    desc.oninput = () => { state.description = desc.value; $('#cnt').textContent = desc.value.length; };
    desc.value = state.description || '';
    $('#cnt').textContent = (state.description || '').length;
    $('#polish').onclick = doPolish;
    $('#start').onclick = doAnalyze;

    // 跨页面状态恢复：识别中→恢复进度卡片（定时器继续推进）；
    // 有失败→失败卡片；有结果→结果；都没有→初始空态
    if (state.analyzing) {
      renderLoadingCard();
    } else if (lastFailedMsg) {
      state.hasResult = true;
      renderErrorCard(lastFailedMsg);
    } else if (lastResult) {
      renderResult(lastResult); // renderResult 内部会设 hasResult=true
    } else {
      state.hasResult = false; // 真正的初始态才重置
    }
    updateStartVisibility();
    renderThumbs();
  }


  // ====== 润色（多版本选择，不直接覆盖原文，可恢复原文）======
  async function doPolish() {
    if (state.analyzing) return;
    const text = state.description.trim();
    if (!text) { toast('请先输入描述'); return; }
    if (useMock) { toast('[MOCK] 跳过'); return; }
    state.originalDesc = text; // 保留原文，供恢复
    const btn = $('#polish');
    btn.disabled = true; btn.textContent = '润色中…';
    try {
      const r = await api('/polish', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description: text, image_context: lastAnalysisContext || undefined })
      }, 60000);
      const opts = (r.options || []).filter(Boolean);
      // 降级识别：仅当"唯一选项就是原文"时才视为失败（守卫全剔除/模型失败返回原文）；
      // 剩 1 个真实润色版本时仍正常弹出选择框，让用户可选。
      const norm = (s) => (s || '').replace(/\s+/g, '');
      const onlyOriginal = opts.length === 1 && r.original && norm(opts[0]) === norm(r.original);
      const degraded = opts.length === 0 || (opts.length < 2 && onlyOriginal);
      if (degraded) {
        toast('润色未成功：' + (r.note || '模型暂无有效输出') + '。原文已保留，请稍后重试');
        return;
      }
      // 有版本被守卫剔除但仍有可选版本时，提示一次原因，随后正常弹出选择框
      if (r.note) toast(r.note);
      if (!opts.length) { toast(r.note || '润色未返回结果：模型暂无有效输出'); return; }
      showPolishOptions(opts);
    } catch (e) { toast('润色失败：' + e.message); }
    finally { btn.disabled = false; btn.textContent = '✨ 润色描述'; }
  }

  function showPolishOptions(opts) {
    const box = $('#polishPick');
    box.innerHTML = '<div class="card__label" style="margin:0 0 8px">选择一个润色版本（不会覆盖原文，可恢复）：</div>' +
      opts.map((o, i) =>
        '<div class="opt-item" data-i="' + i + '" tabindex="0" role="button">' +
          '<div class="opt-tag">版本' + ('ABC'[i] || (i + 1)) + '</div>' +
          '<div class="opt-text">' + esc(fixPunct(o)) + '</div></div>').join('') +
      '<div class="polish-actions">' +
        '<button class="btn--soft" id="optRestore">恢复原文</button>' +
        '<button class="btn--soft" id="optCancel">取消</button></div>';
    box.style.display = 'block';
    const pick = (i) => { applyDesc(opts[i]); box.style.display = 'none'; box.innerHTML = ''; toast('已采用版本' + ('ABC'[i] || (i + 1))); };
    box.querySelectorAll('.opt-item').forEach((el) => {
      const i = +el.dataset.i;
      el.onclick = () => pick(i);
      el.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(i); } };
    });
    $('#optRestore').onclick = () => { applyDesc(state.originalDesc || ''); box.style.display = 'none'; box.innerHTML = ''; toast('已恢复原文'); };
    $('#optCancel').onclick = () => { box.style.display = 'none'; box.innerHTML = ''; };
  }

  function applyDesc(v) {
    // 剥离润色版本前缀（如"版本A｜现象·过程型："），只保留正文
    v = fixPunct(v.replace(/^版本[A-ZＡ-Ｚ１-３]\s*[｜|]\s*[^:：]{0,20}[:：]\s*/, ''));

    $('#desc').value = v; state.description = v; $('#cnt').textContent = v.length;
  }

  // ====== 分析进度/失败卡片的可复用渲染（跨页面恢复用）======
  function renderStageList() {
    const ul = document.getElementById('stageList');
    if (!ul) return;
    ul.querySelectorAll('li').forEach((li, i) => {
      li.className = i < stageIdx ? 'done' : (i === stageIdx ? 'active' : '');
      li.textContent = i < stageIdx ? ('✓ ' + STAGES[i]) : (STAGES[i] + (i === stageIdx ? '…' : ''));
    });
  }
  function renderLoadingCard() {
    const box = $('#result'); if (!box) return;
    box.innerHTML =
      '<div class="card"><div class="loading"><div class="spinner"></div>' +
      '<div>专业分析进行中</div>' +
      '<ul class="stage-list" id="stageList">' + STAGES.map((s) => '<li>' + esc(s) + '…</li>').join('') + '</ul>' +
      '<div class="loading__hint" id="loadHint">多图与详细分析约需 1–2 分钟，请稍候（可先查看历史记录，识别不受影响）</div></div></div>';
    renderStageList();
  }
  function renderErrorCard(msg) {
    const box = $('#result'); if (!box) return;
    var tip = '请稍后重试。';
    if (/503/.test(msg)) tip = '模型服务未就绪或未配置，请联系管理员检查服务器密钥后重试。';
    else if (/402/.test(msg)) tip = '模型余额不足，请联系管理员充值后重试。';
    else if (/502/.test(msg)) tip = '模型返回异常，请重试一次；持续失败请联系管理员。';
    else if (/400/.test(msg)) tip = '请检查图片是否清晰合规后重试。';
    box.innerHTML =
      '<div class="card"><div class="err-box">本次分析未成功（' + esc(msg) + '）。' + tip + '不返回伪造结果。</div>' +
      '<div class="res-actions"><button class="btn btn--primary" id="btnRetryErr">🔄 重新识别</button></div></div>';
    const eb = $('#btnRetryErr'); if (eb) eb.onclick = doAnalyze;
  }

  // ====== 开始识别（结果内联；锁定上传；只提交有效图）======
  async function doAnalyze() {
    if (state.analyzing) return;
    if (state.reading > 0) { toast('图片仍在读取，请稍候'); return; }
    const ready = readyImages();
    if (ready.length === 0) { toast('请先上传至少 1 张有效（已就绪）图片'); return; }
    state.analyzing = true;
    // 新一轮分析：清掉上一轮的结果/失败状态，阶段从 0 开始
    lastResult = null; lastFailedMsg = null; stageIdx = 0;
    const btn = $('#start'); btn.disabled = true; btn.classList.add('is-loading'); btn.textContent = '分析中…';
    updateStartVisibility(); // 分析中隐藏顶部按钮，由加载卡片接管
    renderThumbs(); // 锁定上传/删除
    // W1 D7 后导航已无「灾害判断」项，「识别中」角标挂点暂缺（评审 W1#1）：
    // 保留 refreshNav 调用不破坏识别链；W2+ ⑤判别页落地时把「识别中」指示
    // 重建到导航项上（如挂「我的项目」项），届时恢复本调用的角标语义
    refreshNav();
    const desc = state.description.trim();

    // 专业分析阶段清单（勾选式推进：①做完显示✓，进行中的加省略号，不循环回①）
    renderLoadingCard();
    stageTimer = setInterval(() => {
      if (stageIdx < STAGES.length - 1) { stageIdx++; renderStageList(); }
    }, 4000);

    const callAnalyze = () => api('/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        images: ready.map((i) => i.b64),
        metadata: { user_question: desc || '请判断该边坡的地质灾害风险', description: desc, location: '' }
      })
    }, 240000);

    try {
      let j;
      if (useMock) { j = mockResult(); }
      else {
        try {
          j = await callAnalyze();
        } catch (e1) {
          // 首次失败 → 明确显示"正在重试"，自动重试一次
          const hint = document.getElementById('loadHint');
          if (hint) hint.textContent = '首次请求未成功，正在自动重试…';
          try { j = await callAnalyze(); } catch (e2) { throw e2; }
        }
      }
      clearInterval(stageTimer); stageTimer = null;
      lastResult = j; // 结果存全局：用户切到其他页面也能在切回后看到
      renderResult(j);
      if (window.__ghzOnDone) { try { window.__ghzOnDone(j, desc); } catch (e) {} }
      // 用户当时不在"灾害判断"页：toast 提醒（结果已在后台保存，切回即见）
      if (currentRoute() !== 'judge') toast('✅ 识别完成，请返回"灾害判断"查看结果');
    } catch (e) {
      clearInterval(stageTimer); stageTimer = null;
      var msg = String(e.message || '');
      lastFailedMsg = msg; // 失败信息存全局：切回来仍能看到并可重试
      state.hasResult = true; // 失败结果同样视为已有结果：顶部按钮保持隐藏，用底部"重新识别"重试
      renderErrorCard(msg);
      if (currentRoute() !== 'judge') toast('⚠ 识别未成功，请返回"灾害判断"查看原因');
    } finally {
      state.analyzing = false;
      const b2 = $('#start'); // 实时查询：页面可能在分析期间被路由重建过
      if (b2) { b2.disabled = false; b2.classList.remove('is-loading'); b2.textContent = '开始识别'; }
      // 识别完成后顶部按钮保持隐藏：结果末尾已有"重新识别 + 清空并重新上传"，入口足够
      updateStartVisibility();
      renderThumbs(); // 解锁
      refreshNav(); // 识别收尾刷新导航（W1 起角标挂点待 W2+ ⑤判别页重建，见上）
    }
  }

  // 清空当前输入，重新上传识别（二次识别入口）
  function resetForNew() {
    state.images = [];
    state.description = '';
    const desc = $('#desc'); if (desc) { desc.value = ''; $('#cnt').textContent = '0'; }
    renderThumbs();
    $('#result').innerHTML = '';
    lastAnalysisContext = null;
    lastResult = null; lastFailedMsg = null; // 同步清空跨页面保存的结果/失败状态
    state.hasResult = false; // 清空后回到上传态，顶部按钮恢复显示
    const btn = $('#start'); if (btn) btn.textContent = '开始识别';
    updateStartVisibility();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  // ====== 结果渲染 ======
  // 智能提取文本：对象取 description/text/name/item，字符串直接用；自动去掉 IMG 编号
  function txtOf(x) {
    let v = '';
    if (x == null) v = '';
    else if (typeof x === 'string') v = x;
    else if (typeof x === 'object') v = x.description || x.text || x.name || x.statement || x.item || x.note || '';
    else v = String(x);
    return cleanText(v);
  }
  function srcTag(st) {
    // 来源标签（图片可见/AI推断/规范依据等）不展示，界面更简洁专业；仅保留可信度
    return '';
  }
  // 重复/冲突标点收敛（模型输出或拼接可能产生"。；""。。""；；"等）
  // 规则：句末标点(。！？)后残留的分号/逗号/顿号 → 删；句末标点前残留的分号 → 删；
  //       连续重复的句末/句中标点 → 收敛为一个
  function fixPunct(s) {
    return String(s == null ? '' : s)
      .replace(/([。！？!?])\s*[；;，,、]+/g, '$1')
      .replace(/[；;，,、]\s*([。！？!?])/g, '$1')
      .replace(/([。！？!?])\s*\1+/g, '$1')
      .replace(/([；;，,、])\s*\1+/g, '$1');
  }
  function cleanText(s) {
    // 去掉正文中的 IMG-001 这类编号及连带前缀（如"IMG-001可见"→"可见"）
    return fixPunct(String(s == null ? '' : s)
      .replace(/IMG-\d+\s*[与和、，,]?\s*/g, '')
      .replace(/[（(]?\s*(?:如|见|可见)?\s*IMG-\d+\s*[)）]?/g, '')
      .replace(/\s{2,}/g, ' ')
      .replace(/^[：:，,；;、\s]+/, ''))
      .trim();
  }
  function confTag(c) {
    const m = { high: '高', medium: '中', low: '低', unknown: '待确认' };
    return '<span class="conf-tag conf-' + esc(c || 'unknown') + '">' + esc(m[c] || '待确认') + '</span>';
  }
  function liPlain(arr) {
    if (!arr || !arr.length) return '<li>（无）</li>';
    return arr.map((x, i) => '<li><span class="idx">' + (i + 1) + '.</span>' + esc(txtOf(x)) + '</li>').join('');
  }
  function escLevel(l) {
    return { low: '低', medium: '中', high: '高', extreme: '极高', very_high: '极高', unknown: '无法判断' }[l] || l;
  }

  // 把若干条内容合并成 2-4 句的连贯中文段落
  function toProse(items, pickers) {
    const parts = [];
    for (const it of (items || [])) {
      let s = '';
      for (const pk of pickers) {
        const v = cleanText(typeof pk === 'function' ? pk(it) : it[pk]);
        if (v) { s = v; break; }
      }
      if (s) {
        // 剥离条目首尾的所有标点（含句号——修复条目自带"。 "导致 join 后出现"。；"与段尾"。。"）
        s = s.replace(/^[，,；;:：、。！？!?\s]+/, '').replace(/[，,；;、。！？!?\s]+$/, '');
        if (s) parts.push(s);
      }
    }
    if (!parts.length) return '';
    // 条目间用"；"连接；收敛可能残留的重复标点，最后统一补一个句号
    return fixPunct(parts.join('；')) + '。';
  }

  // 地质条件：合并成几句话的连贯段落（不显示分维度标题与可信度标签）
  function renderGeo(items) {
    if (!items || !items.length) return '<div class="muted-note">（资料不足）</div>';
    const text = toProse(items, ['observation', 'interpretation', 'description', 'text']);
    return text ? '<div class="prose">' + esc(text) + '</div>' : '<div class="muted-note">（资料不足）</div>';
  }

  // 成因分析：合并成几句话的连贯段落
  function renderCause(items) {
    if (!items || !items.length) return '<div class="muted-note">（无）</div>';
    const text = toProse(items, ['statement', 'description', 'text']);
    return text ? '<div class="prose">' + esc(text) + '</div>' : '<div class="muted-note">（无）</div>';
  }

  // 治理：分时段 + 永久方案卡片
  function renderTreatment(to) {
    if (!to || typeof to !== 'object') return '<div class="muted-note">（无）</div>';
    let html = '';
    // 依据链说明：方案为概念性初判，依据照片要素与通用工程做法，非规范逐条推导
    html += '<div class="muted-note" style="font-size:12px;margin-bottom:8px">依据说明：以下为照片初筛的概念性方案（A 应急 / B 常规 / C 加强），依据现场照片要素与通用工程做法生成，仅供比选参考，实施前须经专业勘察设计确认。</div>';
    const seg = (title, arr) => {
      if (!arr || !arr.length) return '';
      return '<div class="treat-seg"><div class="treat-seg__title">' + esc(title) + '</div><ul>' + liPlain(arr) + '</ul></div>';
    };
    html += seg('立即安全措施', to.immediate_safety);
    html += seg('24 小时内临时控制', to.within_24h);
    html += seg('7 天内调查监测', to.within_7d);
    const po = to.permanent_options || [];
    if (po.length) {
      html += '<div class="treat-seg"><div class="treat-seg__title">永久治理备选方案</div>';
      html += po.map((o) => {
        const rl = { recommended: '推荐', alternative: '备选', not_recommended: '不推荐' }[o.recommendation_level] || o.recommendation_level;
        const rlCls = o.recommendation_level === 'not_recommended' ? 'rl-no' : (o.recommendation_level === 'recommended' ? 'rl-yes' : 'rl-alt');
        return '<div class="treat-opt">'
          + '<div class="treat-opt__head"><b>' + esc(o.option_name) + '</b><span class="rl-tag ' + rlCls + '">' + esc(rl) + '</span></div>'
          + (o.target_mechanism ? '<div class="treat-opt__row">针对机制：' + esc(o.target_mechanism) + '</div>' : '')
          + (o.applicable_when && o.applicable_when.length ? '<div class="treat-opt__row">适用：' + esc(fixPunct(o.applicable_when.join('；'))) + '</div>' : '')
          + (o.main_work_items && o.main_work_items.length ? '<div class="treat-opt__row">做法：' + esc(fixPunct(o.main_work_items.join('；'))) + '</div>' : '')
          + (o.construction_risks && o.construction_risks.length ? '<div class="treat-opt__row warn">施工风险：' + esc(fixPunct(o.construction_risks.join('；'))) + '</div>' : '')
          + (o.residual_risks && o.residual_risks.length ? '<div class="treat-opt__row warn">残余风险：' + esc(fixPunct(o.residual_risks.join('；'))) + '</div>' : '')
          + '</div>';
      }).join('');
      html += '</div>';
    }
    return html || '<div class="muted-note">（无）</div>';
  }

  // 规范来源主列表：只显示技术规范（主要依据/交叉参考），标准号《名称》+适用性标签；
  // 造价依据分离到造价卡；去页码/去重/不显示内部信息；无规范给缺失说明。
  function renderNormRefs(refs) {
    const tech = [];
    const seen = {};
    let hasKbHint = false;
    for (const r of mergeVolumes(refs || [])) {
      if (!r || !r.standard_number) continue;
      if ((r.applicability || '') === '造价依据') continue; // 造价依据在造价卡展示
      if (seen[r.standard_number]) continue;
      seen[r.standard_number] = 1;
      if (r.status === 'kb_retrieved') hasKbHint = true;
      tech.push(r);
    }
    if (!tech.length) {
      return '<div class="section"><h4>规范来源</h4>' +
        '<div class="muted-note">本次未匹配到可追溯技术规范，结论仅基于图片与经验，需人工补充规范核查。</div></div>';
    }
    const tagCls = { '主要依据': 'norm-major', '交叉参考': 'norm-cross' };
    // kb_retrieved = 系统知识库检索命中（模型未直接引用），单独标注供人工核查
    const tagOf = (r) => r.status === 'kb_retrieved'
      ? '<span class="norm-tag norm-cross" title="知识库检索命中，模型未直接引用，供人工核查参考">🔍 检索建议</span>'
      : '<span class="norm-tag ' + (tagCls[r.applicability] || 'norm-cross') + '">' + esc(r.applicability || '交叉参考') + '</span>';
    const hint = hasKbHint
      ? '<div class="muted-note" style="font-size:12px;margin-top:6px">标注「🔍 检索建议」者为系统知识库自动检索命中，模型未直接引用，供人工核查参考；正式判定请以规范原文为准。</div>'
      : '';
    return '<div class="section"><h4>规范来源</h4><ul>' + tech.map((r) =>
      '<li>' + esc(r.standard_number) + '《' + esc(r.standard_name) + '》' + tagOf(r) + '</li>'
    ).join('') + '</ul>' + hint + '</div>';
  }

  // ====== 造价参数一致性校验（阶段3：纯函数，不改变接口/Schema）======
  // 规则：同一结果只允许一套有效参数（坡长/坡高/面积/单价/金额）；
  // 结构化数据与自然语言冲突时不得静默展示，必须标记"需人工复核"；
  // 空参数不参与计算；不能可靠解析时不做误报。
  function parseNumRange(s) {
    if (s == null) return null;
    const t = String(s).trim();
    if (!t) return null;
    const m = t.match(/(\d+(?:\.\d+)?)\s*(?:～|~|－|—|–|-|至|到)\s*(\d+(?:\.\d+)?)/);
    if (m) return { low: parseFloat(m[1]), high: parseFloat(m[2]) };
    const n = t.match(/(\d+(?:\.\d+)?)/);
    if (n) return { low: parseFloat(n[1]), high: parseFloat(n[1]) };
    return null;
  }

  function numToWan(v) {
    if (v == null) return null;
    const s = String(v).trim();
    if (!s) return null;
    const n = parseFloat(s);
    if (isNaN(n)) return null;
    if (/万/.test(s)) return n;         // "30万元" / "30万" → 30
    if (/元/.test(s)) return n / 10000; // "300000元" → 30
    return n;                            // 无单位按万元
  }

  // 从文本提取参数区间：[{name, low, high}]（面积/单价用于数量级交叉校验）
  function collectTextParams(text) {
    const out = [];
    if (!text) return out;
    const t = String(text);
    const labels = [
      ['坡长', /(?:坡长|长度)\s*(?:约|约为|大约)?\s*(\d+(?:\.\d+)?)\s*(?:～|~|－|—|–|-|至|到)\s*(\d+(?:\.\d+)?)\s*(?:m|米)/],
      ['坡高', /(?:坡高|高度)\s*(?:约|约为|大约)?\s*(\d+(?:\.\d+)?)\s*(?:～|~|－|—|–|-|至|到)\s*(\d+(?:\.\d+)?)\s*(?:m|米)/],
      ['面积', /(?:面积|㎡|m²|m2)\s*(?:约|约为|大约)?\s*(\d+(?:\.\d+)?)\s*(?:～|~|－|—|–|-|至|到)\s*(\d+(?:\.\d+)?)\s*(?:㎡|m²|平方米|平米)/],
      ['综合单价', /单价\s*(?:约|约为|大约)?\s*(\d+(?:\.\d+)?)\s*(?:～|~|－|—|–|-|至|到)?\s*(\d+(?:\.\d+)?)?\s*元\s*\/\s*(?:㎡|m²|平方米|平米)/],
    ];
    for (const [name, re] of labels) {
      const rx = new RegExp(re.source, 'g');
      let m;
      while ((m = rx.exec(t))) {
        const hi = (m[2] !== undefined && m[2] !== '') ? parseFloat(m[2]) : parseFloat(m[1]);
        out.push({ name, low: parseFloat(m[1]), high: hi });
      }
    }
    return out;
  }

  // 返回 { consistent: boolean, reasons: string[] }
  function validateCostConsistency(ca) {
    if (!ca || typeof ca !== 'object') return { consistent: true, reasons: [] };
    const reasons = [];
    const pe = ca.preliminary_estimate || {};
    const cs = ca.cost_summary || {};
    const textBlob = [pe.basis, ca.quantity_basis, (ca.quantity_formulas || []).join('；')]
      .filter(Boolean).join('。');

    // 1. 结构化金额 low ≤ high
    if (pe.low != null && pe.high != null && Number(pe.low) > Number(pe.high)) {
      reasons.push('金额区间低值大于高值（' + pe.low + ' > ' + pe.high + '）');
    }
    // 2. parametric 明细 low ≤ base ≤ high
    if (cs.low_total != null && cs.base_total != null && cs.high_total != null) {
      const lo = Number(cs.low_total), base = Number(cs.base_total), hi = Number(cs.high_total);
      if (!(lo <= base && base <= hi)) reasons.push('明细金额区间不满足 低值≤基准≤高值');
    }
    // 3. 文本中同一参数出现多套不同区间（同一次结果多套参数）
    const params = collectTextParams(textBlob);
    const byName = {};
    for (const p of params) (byName[p.name] = byName[p.name] || []).push(p);
    for (const name of Object.keys(byName)) {
      const list = byName[name];
      if (list.length > 1) {
        const ref = list[0];
        const conflict = list.slice(1).some((p) =>
          Math.abs(p.low - ref.low) / Math.max(1, ref.low) > 0.05 ||
          Math.abs(p.high - ref.high) / Math.max(1, ref.high) > 0.05);
        if (conflict) reasons.push('文本中' + name + '出现多套不一致区间（' +
          list.map((p) => p.low + '–' + p.high).join('、') + '）');
      }
    }
    // 4. 面积×单价 与 金额区间 数量级交叉校验（仅当双方均可解析且单位匹配）
    const areas = byName['面积'] || [];
    const prices = byName['综合单价'] || [];
    if (areas.length && prices.length && (pe.low != null || pe.high != null)) {
      const a = areas[0], pr = prices[0];
      const estLo = (a.low * pr.low) / 10000;   // 万元
      const estHi = (a.high * pr.high) / 10000;
      const fLo = pe.low != null ? Number(pe.low) : null;
      const fHi = pe.high != null ? Number(pe.high) : null;
      const overlap = (fLo != null && fHi != null && estLo != null && estHi != null);
      if (overlap && (fHi < estLo / 10 || fLo > estHi * 10)) {
        reasons.push('面积×单价估算（约' + estLo.toFixed(0) + '–' + estHi.toFixed(0) +
          '万元）与暂估金额（' + fLo + '–' + fHi + '万元）数量级不一致');
      }
    }
    return { consistent: reasons.length === 0, reasons: reasons };
  }
  // ====== 规范显示归并（阶段5：上下册合并，后端原始引用保留）======
  function mergeVolumes(list) {
    const items = (list || []).filter(Boolean);
    const vols = {};      // key → {base, code, parts:Set}
    const singles = [];
    for (const b of items) {
      const key = String(b.standard_number || b.standard_name || '');
      const name = String(b.standard_name || '');
      const m = name.match(/^(.*?)[（(](上|下|上、下册?|上中下册?)[）)]\s*$/);
      if (m) {
        (vols[key] = vols[key] || { base: m[1], code: b.standard_number, parts: new Set() }).parts.add(m[2]);
      } else {
        singles.push(b);
      }
    }
    const merged = [];
    for (const key of Object.keys(vols)) {
      const v = vols[key];
      const hasUp = v.parts.has('上') || v.parts.has('上、下册') || v.parts.has('上中下册');
      const hasDown = v.parts.has('下') || v.parts.has('上、下册') || v.parts.has('上中下册');
      const partLabel = (hasUp && hasDown) ? '（上、下册）'
        : hasUp ? '（上册）'
        : hasDown ? '（下册）' : '';
      const src = items.find((b) => String(b.standard_number || b.standard_name || '') === key) || {};
      merged.push(Object.assign({}, src, { standard_name: v.base + partLabel }));
    }
    return singles.concat(merged);
  }
  // 测试钩子（内部前缀，供自动化测试在真实浏览器环境直接调用纯函数）
  if (typeof window !== 'undefined') {
    window.__geoCostConsistency = { parseNumRange, numToWan, collectTextParams, validateCostConsistency, isMissingStr, filterDesignParams, mergeVolumes };
  }

  // ====== L0 表达边界（阶段4）======
  // 缺失值归一字符串（"未知/unknown/null/无"等）视为缺失，不得作为显示内容
  const MISSING_STR_RE = /^(未知|unknown|null|无|none|n\/a|na)([（(].*)?$|^$/i;
  // 设计参数表达（锚杆长度/桩深/锚索吨位等）：L0 资料不足时不得给出确定性设计参数
  const DESIGN_PARAM_RE = /(?:锚杆|锚索|抗滑桩|锚钉|格构).{0,8}(?:长度|吨位|根数|排数|列数|深度|桩径|间距)|(?:长度|深度|吨位).{0,6}(?:锚杆|锚索|抗滑桩)/;
  function isMissingStr(v) {
    return v == null || MISSING_STR_RE.test(String(v).trim());
  }
  function filterDesignParams(list) {
    return (list || []).filter((x) => !DESIGN_PARAM_RE.test(String(x)));
  }

  // 造价三模式
  function renderCostNew(ca) {
    if (!ca || typeof ca !== 'object') return '';
    const modeName = { no_price: '暂估（经验估算）', parametric: '参数估算', quota_based: '定额预算' }[ca.mode] || ca.mode;
    // 20261213 审查：「就绪度 L0 资料不足」是内部术语，换成用户能理解的说法
    // 通俗说法为主，后面附上代号：非专业用户看得懂，内部沟通时仍可引用 L0/L1/L2
    const readyText = { L0: '仅凭照片估算', L1: '有部分实测数据', L2: '有勘察数据，可做预算' }[ca.readiness_level] || '';
    const ready = readyText ? readyText + '（' + ca.readiness_level + '）' : (ca.readiness_level || '');
    const isL0 = (ca.mode === 'no_price' || ca.readiness_level === 'L0');
    const pe = ca.preliminary_estimate;
    const vc = validateCostConsistency(ca);
    const conflictNote = (vc && vc.consistent === false)
      ? '<div class="cost-warn">⚠ 估算参数存在不一致，需人工复核：' + esc(fixPunct(vc.reasons.join('；'))) + '</div>' : '';

    // 1) 头部：估算方式 + 估算依据。
    // 20261213 审查：原文案「造价判断：暂估（经验估算）｜就绪度 L0 资料不足」对非专业
    // 用户不好理解。保留估算方式名称（它标明这是哪一种估算，且「L0 不得显示成参数
    // 估算或定额预算」的检查依赖它），把「就绪度」换成「估算依据」并改用通俗说法。
    // 暂估模式的造价卡加标记：foldCostDetail 据此判断是否折叠细节（不靠页面文字判断）
    let html = '<div class="cost-card' + (isL0 ? ' cost-card--l0' : '') + '"><div class="cost-card__head">💰 造价估算：<b>' + esc(modeName) + '</b>'
      + '<span class="cost-card__lvl">估算依据：' + esc(ready) + '</span></div>';

    // 2) 三档方案分别列出（仅 no_price；parametric/quota_based 由下方明细摘要显示）
    if (ca.mode === 'no_price' && pe && (pe.low != null || pe.high != null)) {
      // 20261213 审查：不再显示「暂估约 X–Y 万元」这个合并区间。它把只含临时措施的
      // 应急方案下限和加强方案上限拼在一起（实测跨度 56 倍），容易被读成
      // 「治理这座坡最低只要 3.6 万元」。应急措施是在常规或加强方案之外另外发生的
      // 费用，不是三选一的关系。三档方案在下方表格里分别列出。
      // 分方案造价范围（方案A应急/方案B常规/方案C加强各自估算）
      const perOpt = (ca.per_option_estimates || []).filter((o) => o && (o.low != null || o.high != null));
      if (perOpt.length) {
        html += '<div class="cost-opt"><div class="cost-sec">分方案造价范围（暂估，万元）</div><table class="cost-table cost-opt__table">'
          + '<thead><tr><th>治理方案</th><th>造价范围</th></tr></thead><tbody>'
          + perOpt.map((o) => '<tr><td>方案' + esc(o.key || '') + '（' + esc(o.label || '') + '）</td>'
              + '<td><b>' + esc(o.low != null ? o.low : '?') + '</b> ~ <b>' + esc(o.high != null ? o.high : '?') + '</b> 万元</td></tr>').join('')
          + '</tbody></table>'
          + '<div class="cost-row muted-note">以上为概念性暂估：三个方案按投入从低到高排列。应急方案只含警戒、临时防护等临时措施，通常与常规或加强方案叠加使用，不能替代永久治理。</div>'
          + '<div class="cost-row muted-note" style="font-size:12px">价格为系统内置的市场经验参考价，不是按定额算出的预算价；正式预算须依据勘察资料、当地定额和询价。</div></div>';
      } else {
        // 兜底：报告只有合并区间、没有分方案数据时（库里实测 7 条记录属于这种情况），
        // 仍然显示这个区间。否则这些记录的造价卡上会没有任何金额。
        const lo = pe.low != null ? pe.low : '?';
        const hi = pe.high != null ? pe.high : '?';
        html += '<div class="cost-opt"><div class="cost-card__amount">暂估约 <b>' + esc(lo) + '</b>–<b>' + esc(hi) + '</b> 万元</div>'
          + '<div class="cost-row muted-note">以上为概念性暂估：本次报告没有分方案的数据，只给出一个总区间。'
          + '价格为系统内置的市场经验参考价，不是按定额算出的预算价；正式预算须依据勘察资料、当地定额和询价。</div></div>';
      }
      // 估算思路（详细暂估依据）默认折叠
      if (pe.basis) {
        html += '<details class="cost-detail"><summary>估算思路（各分项的工程量与单价）</summary><div class="cost-detail__body">' + esc(pe.basis) + '</div></details>';
      }
      html += conflictNote;
    }

    // 3) 参考依据（分类分组：计价/定额 / 技术方案 / 交叉参考，上下册归并）
    const basis = mergeVolumes(ca.normative_basis || []);
    const costNorms = basis.filter((b) => (b.category || '') === '造价依据');
    const techNorms = basis.filter((b) => (b.category || '') === '主要依据');
    const crossNorms = basis.filter((b) => (b.category || '') !== '造价依据' && (b.category || '') !== '主要依据');
    if (costNorms.length) {
      // 20261213 审查：暂估模式下这些定额规范并没有参与计算，逐条平铺会让人以为
      // 金额是按定额算出来的。改为默认折叠，只留一句说明。
      const l0Hint = (ca.mode === 'no_price' || (ca.readiness_level || '').indexOf('L0') === 0)
        ? '<div class="muted-note" style="font-size:12px;margin-bottom:6px">当前为经验估算，未按定额计价。下列定额规范仅供正式预算阶段参考，没有用于计算上面的金额。</div>' : '';
      html += '<details class="cost-detail cost-basis"><summary>参考的计价规范</summary><div class="cost-detail__body">' + l0Hint
        + costNorms.map((b) => '<div>' + esc((b.standard_number || '') + '《' + (b.standard_name || '') + '》') + '</div>').join('')
        + '</div></details>';
    } else {
      html += '<div class="cost-row warn-note">本次未匹配到可追溯造价规范，当前金额仅为概念性暂估，不得作为正式预算。</div>';
    }
    if (techNorms.length) {
      html += '<div class="cost-row">技术方案依据：'
        + techNorms.map((b) => esc((b.standard_number || '') + '《' + (b.standard_name || '') + '》')).join('、') + '</div>';
    }
    if (crossNorms.length) {
      html += '<div class="cost-row">交叉参考：'
        + crossNorms.map((b) => esc((b.standard_number || '') + '《' + (b.standard_name || '') + '》')).join('、') + '</div>';
    }
    // 4) 价格来源/基期：仅在有值时显示（缺失不再展示"缺失（…）"类说明）
    const priceParts = [ca.price_source, ca.price_base_date].filter((v) => !isMissingStr(v));
    if (priceParts.length) {
      html += '<div class="cost-row">价格来源/基期：' + esc(priceParts.join(' / ')) + '</div>';
    }

    if (ca.mode === 'no_price') {
      // 5) 造价复杂度
      if (ca.cost_complexity) html += '<div class="cost-row">造价复杂度：' + esc(ca.cost_complexity) + '</div>';
      // 6) 主要费用组成（按方案分组：条目带"方案A/B/C"后缀的归入对应组，其余归公共费用）
      if (ca.main_cost_components && ca.main_cost_components.length) {
        const groups = { A: [], B: [], C: [], P: [] };
        const optLabel = { A: '方案A（应急）', B: '方案B（常规）', C: '方案C（加强）', P: '公共费用' };
        ca.main_cost_components.forEach((c) => {
          const t = txtOf(c);
          const m = t.match(/方案([ABC])/);
          // 只剥"方案X"标记本身，保留数量括号闭合（修复"（约500~1500m³"缺右括号问题）
          const strip = t.replace(/[，,]\s*方案[ABC]（[^）]*）$/, '').replace(/[，,]\s*方案[ABC]/, '');
          groups[m ? m[1] : 'P'].push(strip || t);
        });
        html += '<div class="cost-sec">主要费用组成</div>';
        ['A', 'B', 'C', 'P'].forEach((k) => {
          if (groups[k].length) {
            html += '<div class="cost-optgroup"><span class="cost-optgroup__name">' + esc(optLabel[k]) + '</span><div class="cost-tags">'
              + groups[k].map((c) => '<span class="cost-chip">' + esc(c) + '</span>').join('') + '</div></div>';
          }
        });
      }
      // 7) 主要影响因素（标签化短列表；L0 过滤设计参数）
      const drivers = filterDesignParams(ca.key_cost_drivers);
      if (drivers && drivers.length) {
        html += '<div class="cost-sec">主要影响因素</div><div class="cost-tags">'
          + drivers.map((d) => '<span class="cost-chip">' + esc(txtOf(d)) + '</span>').join('') + '</div>';
      }
      // 8) 工程量公式（L0 过滤设计参数公式）
      const formulas = filterDesignParams(ca.quantity_formulas);
      if (formulas && formulas.length) {
        html += '<div class="cost-sec">工程量估算公式</div><ul class="cost-list">'
          + formulas.map((f) => '<li>' + esc(txtOf(f)) + '</li>').join('') + '</ul>';
      }
      // 9) L0 全空兜底说明（用户实测反馈）：金额/组成/因素/公式全缺时，明示缺几何参数
      //    并引导补参"重新识别"，不再只列通用分类名装空架子
      const hasEst = !!(pe && (pe.low != null || pe.high != null));
      if (!hasEst && !(ca.main_cost_components && ca.main_cost_components.length)
          && !(drivers && drivers.length) && !(formulas && formulas.length)) {
        html += '<div class="cost-row muted-note" style="margin-top:6px">本次资料不足以生成暂估金额：'
          + '描述中写明治理段几何要素（如"坡高约40~50m、纵向延伸约30~40m、坡度约55~70°、方量约3~8m³"）'
          + '后，点下方「重新识别」即可得到经验暂估区间与费用组成。</div>';
      }
    } else {
      // parametric / quota_based：明细金额 + 费用明细表（默认展开，金额仍为第一重点）
      const cs = ca.cost_summary || {};
      if (ca.can_show_numeric_total && cs.base_total != null) {
        html += '<div class="cost-card__summary">' +
          '<div class="cost-card__amount">基准约 <b>' + esc(cs.base_total) + '</b> 万元</div>' +
          '<div class="cost-card__tags"><span class="cost-tag">区间 ' + esc(cs.low_total) + '–' + esc(cs.high_total) + ' 万元</span></div></div>';
      }
      const items = ca.cost_items || [];
      if (items.length) {
        html += '<div class="cost-sec">费用明细（工程量×单价）</div><table class="cost-table"><thead><tr><th>项目</th><th>单位</th><th>工程量</th><th>单价</th><th>小计</th></tr></thead><tbody>';
        html += items.map((it) => {
          const qty = it.quantity_base != null ? it.quantity_base : '-';
          const up = it.unit_price_base != null ? it.unit_price_base : '-';
          const sub = it.subtotal_base != null ? it.subtotal_base : '-';
          return '<tr><td>' + esc(it.name) + '</td><td>' + esc(it.unit) + '</td><td>' + esc(qty) + '</td><td>' + esc(up) + '</td><td>' + esc(sub) + '</td></tr>';
        }).join('');
        html += '</tbody></table>';
      }
      if (ca.accuracy_note) html += '<div class="cost-card__note">' + esc(ca.accuracy_note) + '</div>';
      html += conflictNote;
    }
    html += '</div>';
    return html;
  }

  // 把暂估模式造价卡中「头部 + 三档方案表」之外的内容，收进一个默认折叠的
  // 「查看详细依据」区块（20261213 审查：暂估模式的造价卡高约 1365px，而用户一眼
  // 需要看的只有估算依据和三档方案金额）。
  //
  // 按页面元素操作，而不是切分 HTML 字符串：切字符串的做法试过一次，靠数 </div>
  // 定位会把内容包错层级并丢掉折叠区里的内容。参数估算/定额预算不在此列——
  // 那两种模式的费用明细表是按设计默认展开的。
  // 首页识别页与项目结果页都调用它，两处显示因此保持一致。
  function foldCostDetail(root) {
    const scope = root || document;
    const card = scope.querySelector('.cost-card--l0');
    if (!card || card.querySelector('.res-cost-more')) return;   // 不是暂估模式，或已处理过
    const head = card.querySelector('.cost-card__head');
    const table = card.querySelector('.cost-opt');   // 三档方案表；没有时只保留头部
    const moved = [];   // 收进折叠区的内容（头部与方案表之外的全部内容）
    Array.prototype.slice.call(card.children).forEach((el) => {
      if (el === head || el === table) return;
      // 「估算参数存在不一致，需人工复核」是安全相关的提醒，必须始终可见，不折叠。
      if (el.classList && el.classList.contains('cost-warn')) return;
      moved.push(el);
    });
    // 方案表后面紧跟的说明行与表格同属一个区块（.cost-opt 内），已随表格保留；
    // 其余全部收起。造价卡里原有的两个折叠区块（估算思路 / 参考的计价规范）也收进去。
    if (!moved.length) return;
    const wrap = document.createElement('details');
    wrap.className = 'res-cost-more';
    const sum = document.createElement('summary');
    sum.textContent = '查看详细依据（规范出处、费用组成、工程量与单价）';
    const body = document.createElement('div');
    body.className = 'res-cost-more__body';
    moved.forEach((el) => body.appendChild(el));
    wrap.appendChild(sum);
    wrap.appendChild(body);
    card.appendChild(wrap);
  }
  // 纯 HTML 生成器：首屏卡 + 详情卡（无任何按钮/副作用，识别展示与历史只读快照共用）
  function buildResultHtml(j) {
    const out = (j && j.output) || {};
    const es = out.emergency_screening || {};
    const ra = out.risk_assessment || {};
    const level = es.level || ra.urgency_level || 'E1';
    const ht = out.hazard_type || {};
    const primary = ht.primary || '无法判断';
    const alts = ht.alternatives || [];
    const primaryDisp = (primary === '无法判断') ? '当前资料不足，暂时无法确定' : primary;

    // 降级提示：后端离线演示/降级数据（_note 或 degraded 标记）必须醒目提示，不与真实结果混淆
    const isDegraded = (j && j.mode) === 'degraded_to_mock' || out._degraded_from ||
      out._degrade_reason || out._ext_status === 'degraded_to_mock';
    const degradeNote = ((out._note || isDegraded)
          ? '<div class="err-box">ℹ️ ' + esc(out._note || out._degrade_reason ||
              ('本次结果由离线演示数据生成（' + esc(out._degraded_from || '模型服务') + ' 未返回有效结果），仅作功能演示，非真实分析结论。')) + '</div>'
          : '');

    const lvlBadge = (l) => escLevel(l);
    const exp = ra.exposure || {};
    const threat = cleanText(ht.dominant_threat || '');

    // 风险分级行：紧急程度与综合风险矛盾时不再并排显示两个互相冲突的等级
    // （20261213 审查：一份报告顶部「E3 明显危险」与「综合风险：低」同屏）。
    // 一致性判断与文案在 V3ResultEnhance 内；该模块未加载时退回原来的显示方式。
    const riskLineHtml = (window.V3ResultEnhance && window.V3ResultEnhance.renderRiskLineHtml)
      ? window.V3ResultEnhance.renderRiskLineHtml(level, ra)
      : '<div class="res-hazards">综合风险：<b>' + esc(lvlBadge((ra.overall_risk || {}).level)) + '</b>' +
        ' ｜ 危险性：<b>' + esc(lvlBadge((ra.hazard_likelihood || {}).level)) + '</b>' +
        ' ｜ 暴露度：<b>' + esc(lvlBadge(exp.level)) + '</b></div>';

    // 首屏：紧急/灾害/综合风险/可信度/主要威胁 + 立即措施/禁止行为 优先
    let html =
      degradeNote +
      '<div class="card res-first">' +
        '<div class="res-head">' +
          '<span class="badge" data-level="' + esc(level) + '">' + esc(level) + '</span>' +
          '<span style="font-weight:700">紧急程度</span>' +
          '<span class="level-cn">' + esc({ E0: '未见明显紧急迹象', E1: '一般关注', E2: '疑似隐患，需要核查', E3: '明显危险，立即警戒', E4: '即时威胁，立即撤离并报告' }[level] || '') + '</span>' +
        '</div>' +
        '<div class="res-hazards">疑似灾害：<b>' + esc(primaryDisp) + '</b>' + confTag(ht.confidence) +
          (alts.length ? ' <span class="card__hint">备选：' + esc(alts.join('、')) + '</span>' : '') + '</div>' +
        riskLineHtml +
        (threat ? '<div class="res-hazards">当前主要威胁：<b>' + esc(threat) + '</b></div>' : '') +
        (out.summary ? '<div class="summary">' + esc(cleanText(out.summary)) + '</div>' : '') +
        ((out.immediate_actions || []).length ? '<div class="section"><h4>立即措施</h4><ul>' + liPlain(out.immediate_actions) + '</ul></div>' : '') +
        ((out.prohibited_actions || []).length ? '<div class="section danger-list"><h4>禁止行为</h4><ul>' + liPlain(out.prohibited_actions) + '</ul></div>' : '') +
      '</div>';

    // 详情：地质/成因/观察 自然段（空则不显示标题）
    // 地质条件优先显示专业描述段落（geological_narrative），无则回退结构化维度合并
    const geoNarr = cleanText(out.geological_narrative || '');
    const hasGeo = geoNarr || (out.geological_conditions && out.geological_conditions.length);
    const geoHtml = geoNarr ? '<div class="prose">' + esc(geoNarr) + '</div>' : renderGeo(out.geological_conditions);
    const causeHtml = renderCause(out.cause_chain);
    const obsSum = cleanText(out.observations_summary);
    html += '<div class="card">' +
      (hasGeo ? '<div class="section"><h4>地质条件</h4>' + geoHtml + '</div>' : '') +
      (out.cause_chain && out.cause_chain.length ? '<div class="section"><h4>成因分析（因果链）</h4>' + causeHtml + '</div>' : '') +
      (obsSum ? '<div class="section"><h4>现场观察</h4><div class="obs-summary">' + esc(obsSum) + '</div></div>' : '') +
      renderTreatment(out.treatment_options) +
      renderCostNew(out.cost_assessment) +
      renderNormRefs(out.normative_references) +
      '</div>';
    return html;
  }

  // 历史记录只读详情：仅"上传照片 + 现场描述 + 判读结果"，无任何操作按钮，不支持修改
  // 由 auth_ui.js 在历史页容器内调用；兼容旧数据双重包裹（result.output 才是真 output）
  function renderHistoryDetailBox(host, rec) {
    if (!host) return;
    const result = (rec && rec.result) || {};
    const out = (result.output && typeof result.output === 'object') ? result.output : result;
    const meta = (rec && rec.meta) || {};
    const photos = ((rec && rec.photos) || []).filter((p) => typeof p === 'string' && p);
    let h = '<div class="card">' +
      '<div class="card__label">① 上传照片（' + photos.length + ' 张，只读）</div>';
    h += photos.length
      ? '<div class="thumbs">' + photos.map((p) =>
          '<div class="thumb thumb--ready"><img src="data:image/jpeg;base64,' + p + '" alt="现场照片"/></div>').join('') + '</div>'
      : '<div class="muted-note">（该记录保存时未存照片）</div>';
    h += '<div class="card__label" style="margin-top:12px">② 现场描述</div>';
    h += (meta.description || '').trim()
      ? '<div class="prose">' + esc(fixPunct(meta.description)) + '</div>'
      : '<div class="muted-note">（未填写）</div>';
    h += '</div>';
    h += '<div class="card"><div class="card__label">③ 判读结果（只读快照）</div></div>';
    h += buildResultHtml({ output: out, mode: result._degraded_from ? 'degraded_to_mock' : 'model_call' });
    host.innerHTML = h;
  }

function renderResult(j) {
    // 防御护栏：任何渲染路径（含历史恢复、重新识别）先清理阶段定时器，
    // 确保同一时刻只有一条分析流程在渲染，杜绝重复/残留渲染
    if (stageTimer) { clearInterval(stageTimer); stageTimer = null; }
    lastFailedMsg = null; // 成功出结果后清掉失败态，避免切页恢复时误显失败卡片
    state.hasResult = true; // 已有结果：顶部"开始识别"按钮隐藏（历史恢复路径同样生效）
    updateStartVisibility();

  // 记录本次分析输出，供润色作为图片识别素材
  const _outCtx = j.output || {};
  if (_outCtx && typeof _outCtx === 'object') { lastAnalysisContext = _outCtx; }
    $('#result').innerHTML = buildResultHtml(j) +
      '<div class="res-actions">' +
        '<button class="btn btn--soft" id="btnRetry">🔄 重新识别</button>' +
        '<button class="btn btn--soft" id="btnNew">＋ 清空并重新上传</button>' +
      '</div>';
    // 暂估模式的造价细节默认折叠（与项目结果页同一处理，两处显示保持一致）
    foldCostDetail($('#result'));
    $('#result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    const rbtn = $('#btnRetry'); if (rbtn) rbtn.onclick = doAnalyze;
    const nbtn = $('#btnNew'); if (nbtn) nbtn.onclick = resetForNew;
  }

  function mockResult() {
    return {
      mode: 'mock', model: 'mock', output: {
        emergency_screening: { level: 'E2' },
        hazard_candidates: [{ name: '崩塌/危岩/落石' }],
        observations: [{ description: '[MOCK] 坡面张拉裂缝与风化剥落。' }],
        immediate_actions: ['[MOCK] 设置警戒。'],
        prohibited_actions: ['[MOCK] 不要攀爬或自行清危。'],
        missing_information: ['[MOCK] 比例尺、降雨记录。'],
        summary: '[MOCK] 疑似危岩落石隐患。'
      }
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    renderMain();
  });

  // 导出给独立登录模块 auth_ui.js 使用
  window.__ghz = {
    api: api, renderMain: renderMain, renderResult: renderResult,
    renderHistoryDetailBox: renderHistoryDetailBox,
    toast: toast, esc: esc, state: state, confirmBox: confirmBox,
    hasPending: function () { return state.analyzing; }, // 供导航角标显示"识别中"
    // —— W3：⑤判别/⑥结果复用的内部能力（纯增量导出，零行为改动）——
    readAndCompress: readAndCompress,       // 图片压缩（⑤上传前）
    addImages: addImages,                   // 多图快照/去重/过小拦截（写共享 state.images）
    renderThumbs: renderThumbs,             // 缩略图渲染（操作 #thumbs/#drop 容器）
    buildResultHtml: buildResultHtml,       // 三层结果纯 HTML（⑥折叠改造底座）
    foldCostDetail: foldCostDetail,         // 暂估模式造价细节默认折叠（首页识别页 / 项目结果页共用）
    STAGES: STAGES,                         // 六阶段清单（⑤轮询阶段映射）
    renderStageList: renderStageList,       // 阶段勾选推进（⑤复用 #stageList 容器）
    renderLoadingCard: renderLoadingCard,   // 加载卡（写 #result 容器）
    stopStageTimer: function () {           // 受控清理：⑤⑥切屏/终态时停阶段推进
      if (stageTimer) { clearInterval(stageTimer); stageTimer = null; }
    }
  };
})();
