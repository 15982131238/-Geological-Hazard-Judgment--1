/**
 * 地灾隐患智能判读系统 v3.0 — Stage 6 过程透明流与图文联动输出引擎（零依赖原生 JS）
 * 暴露 window.V3ResultEnhance（同时支持 Node CommonJS 导出供自动化单测）
 *
 * 5 大核心能力：
 *  1. 5 步专家分析透明进度条 + 支持 Bearer 鉴权的 fetch SSE 帧解析器；
 *  2. 照片 SVG 病害标注叠加层（兼容数组/对象双坐标格式、防越界、开关标注、点击联动高亮证据）；
 *  3. 规范标号胶囊 -> 调用 /api/v3/kb/clause 弹出右侧 V3Workspace 原文抽屉；
 *  4. 动态追问现场参数卡 -> 50ms 调用 /api/v3/cost/recalculate 即时更新三档造价；
 *  5. “AI 初判 vs 工程师复核”红蓝双轨留痕对比卡。
 */
(function (global) {
  "use strict";

  const PROGRESS_STEPS = [
    { key: "vision",      label: "1. 视觉病害定位" },
    { key: "rag",         label: "2. 公路规范检索" },
    { key: "reasoning",   label: "3. 机理风险定级" },
    { key: "cost_safety", label: "4. 方案造价校验" },
    { key: "complete",    label: "5. 合规终检输出" },
  ];

  const SEVERITY_COLORS = {
    critical: "#DC2626",
    high:     "#EA580C",
    medium:   "#CA8A04",
    low:      "#16A34A",
  };

  function escapeHtml(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /** 将任意合法/半合法标注坐标安全归一化到 SVG 0..1000 坐标系，防止脏数据炸裂视图 */
  function normalizeBboxTo1000(ann) {
    if (!ann || typeof ann !== "object") return null;
    let x1, y1, x2, y2;

    const rawBox = ann.bbox || ann.box || ann.rect;
    if (Array.isArray(rawBox) && rawBox.length >= 4) {
      [x1, y1, x2, y2] = rawBox.map(Number);
    } else if (rawBox && typeof rawBox === "object") {
      if ("x1" in rawBox && "x2" in rawBox) {
        x1 = Number(rawBox.x1); y1 = Number(rawBox.y1);
        x2 = Number(rawBox.x2); y2 = Number(rawBox.y2);
      } else if ("x" in rawBox && "w" in rawBox) {
        x1 = Number(rawBox.x); y1 = Number(rawBox.y);
        x2 = x1 + Number(rawBox.w); y2 = y1 + Number(rawBox.h || rawBox.height || 0);
      } else if ("x" in rawBox && "width" in rawBox) {
        x1 = Number(rawBox.x); y1 = Number(rawBox.y);
        x2 = x1 + Number(rawBox.width); y2 = y1 + Number(rawBox.height || 0);
      }
    } else if ("x1" in ann && "x2" in ann) {
      x1 = Number(ann.x1); y1 = Number(ann.y1);
      x2 = Number(ann.x2); y2 = Number(ann.y2);
    }

    if ([x1, y1, x2, y2].some((v) => !Number.isFinite(v))) return null;

    // 自动识别 0..1 归一化坐标与 0..1000 坐标
    const maxCoord = Math.max(Math.abs(x1), Math.abs(y1), Math.abs(x2), Math.abs(y2));
    const scale = maxCoord <= 1.05 ? 1000 : maxCoord <= 100.5 ? 10 : 1;

    const clamp = (v) => Math.max(0, Math.min(1000, Math.round(v * scale)));
    const nx1 = clamp(Math.min(x1, x2));
    const ny1 = clamp(Math.min(y1, y2));
    const nx2 = clamp(Math.max(x1, x2));
    const ny2 = clamp(Math.max(y1, y2));
    const rw = Math.max(24, nx2 - nx1);
    const rh = Math.max(24, ny2 - ny1);

    return {
      x: Math.min(nx1, 1000 - rw),
      y: Math.min(ny1, 1000 - rh),
      w: rw,
      h: rh,
    };
  }

  function normalizeSeverity(ann) {
    const raw = String((ann && (ann.severity || ann.level || ann.risk)) || "").toLowerCase();
    if (/critical|e4|极高|严重|red/.test(raw)) return "critical";
    if (/high|e3|高|较重|orange/.test(raw)) return "high";
    if (/low|e1|e0|低|轻微|green/.test(raw)) return "low";
    return "medium";
  }

  /** 解析单个 SSE 文本块（event + data），供 fetch 流式消费器与单元测试共用 */
  function parseSseBlock(block) {
    const lines = String(block || "").split(/\r?\n/);
    let eventName = "message";
    const dataLines = [];
    for (const line of lines) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!dataLines.length) return null;
    const rawData = dataLines.join("\n");
    try {
      return { event: eventName, data: JSON.parse(rawData) };
    } catch (_err) {
      return { event: eventName, data: { raw: rawData } };
    }
  }

  /** 渲染 5 步专家分析透明进度轨道 HTML */
  function renderProgressTrackHtml(activeStage, percent, message) {
    const pct = Math.max(0, Math.min(100, Number(percent) || 0));
    const activeIdx = Math.max(0, PROGRESS_STEPS.findIndex((s) => s.key === activeStage));
    const stepsHtml = PROGRESS_STEPS.map((s, idx) => {
      const cls = idx < activeIdx ? "is-done" : idx === activeIdx ? "is-active" : "";
      return `<div class="v3-sse-step ${cls}" data-step-key="${s.key}">${escapeHtml(s.label)}</div>`;
    }).join("");

    return `
      <div class="v3-sse-panel" role="status" aria-live="polite">
        <div class="v3-sse-head">
          <span class="v3-sse-msg">${escapeHtml(message || "正在执行多阶段公路地灾判读...")}</span>
          <span class="v3-sse-pct v3-tabular">${pct}%</span>
        </div>
        <div class="v3-sse-bar"><div class="v3-sse-bar__fill" style="width:${pct}%"></div></div>
        <div class="v3-sse-steps">${stepsHtml}</div>
      </div>
    `;
  }

  /** 使用 fetch + ReadableStream 消费需 Bearer 鉴权的 SSE 进度流 */
  async function consumeProgressStream(url, headers, callbacks) {
    const cbs = callbacks || {};
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const resp = await fetch(url, {
      method: "GET",
      headers: Object.assign({ Accept: "text/event-stream" }, headers || {}),
      signal: controller ? controller.signal : undefined,
    });
    if (!resp.ok || !resp.body) {
      throw new Error(`SSE stream unavailable (HTTP ${resp.status})`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";

      for (const blk of blocks) {
        const parsed = parseSseBlock(blk);
        if (!parsed) continue;
        if (parsed.event === "progress" && cbs.onProgress) cbs.onProgress(parsed.data);
        else if (parsed.event === "complete" && cbs.onComplete) cbs.onComplete(parsed.data);
        else if (parsed.event === "error" && cbs.onError) cbs.onError(parsed.data);
        else if (parsed.event === "timeout" && cbs.onTimeout) cbs.onTimeout(parsed.data);
      }
    }
    return { aborted: false };
  }

  /**
   * 渲染“照片 SVG 病害标注叠加层”，并绑定双向高亮联动：
   * 返回 { highlightIndex(idx) } 供右侧证据卡点击反向闪烁照片对应框。
   */
  function mountPhotoAnnotator(containerEl, imageUrl, annotations, onSelect) {
    if (!containerEl || typeof document === "undefined") return { highlightIndex: () => {} };
    const list = Array.isArray(annotations) ? annotations : [];
    const normalized = list
      .map((ann, idx) => ({
        idx,
        box: normalizeBboxTo1000(ann),
        severity: normalizeSeverity(ann),
        label: String((ann && (ann.label || ann.feature || ann.title)) || `病害特征 #${idx + 1}`),
        evidenceId: ann && (ann.evidence_id || ann.evidence_index),
        raw: ann,
      }))
      .filter((item) => item.box !== null);

    containerEl.innerHTML = `
      <div class="v3-annotator-stage">
        <img class="v3-annotator-img" src="${escapeHtml(imageUrl)}" alt="现场病害核验图"/>
        <svg class="v3-annotator-svg" viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-label="AI病害标注层"></svg>
        <div class="v3-annotator-toolbar">
          <span class="v3-annotator-count">${normalized.length ? `已定位 ${normalized.length} 处病害特征` : "原图模式（无坐标框）"}</span>
          ${normalized.length ? '<button type="button" class="v3-annotator-toggle" data-toggle-svg>隐藏标注</button>' : ""}
        </div>
      </div>
    `;

    const svg = containerEl.querySelector(".v3-annotator-svg");
    const svgNs = "http://www.w3.org/2000/svg";
    const groupMap = new Map();

    normalized.forEach((item) => {
      const color = SEVERITY_COLORS[item.severity] || SEVERITY_COLORS.medium;
      const { x, y, w, h } = item.box;
      const tagText = `#${item.idx + 1} ${item.label.slice(0, 12)}`;
      const tagW = Math.min(420, Math.max(120, tagText.length * 24 + 28));
      const tagY = y >= 40 ? y - 36 : y + 4;

      const g = document.createElementNS(svgNs, "g");
      g.setAttribute("class", "v3-ann-group");
      g.setAttribute("data-ann-idx", String(item.idx));
      g.innerHTML = `
        <rect class="v3-ann-rect" x="${x}" y="${y}" width="${w}" height="${h}" rx="8"
              fill="${color}22" stroke="${color}" stroke-width="6"/>
        <rect x="${x}" y="${tagY}" width="${tagW}" height="34" rx="6" fill="${color}"/>
        <text x="${x + 10}" y="${tagY + 24}" fill="#FFFFFF" font-size="22" font-weight="700">${escapeHtml(tagText)}</text>
      `;
      g.addEventListener("click", () => {
        highlightIndex(item.idx);
        if (typeof onSelect === "function") onSelect(item);
      });
      svg.appendChild(g);
      groupMap.set(item.idx, g);
    });

    const toggleBtn = containerEl.querySelector("[data-toggle-svg]");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        const hidden = svg.style.display === "none";
        svg.style.display = hidden ? "block" : "none";
        toggleBtn.textContent = hidden ? "隐藏标注" : "显示标注";
      });
    }

    function highlightIndex(targetIdx) {
      groupMap.forEach((g, idx) => {
        g.classList.toggle("is-highlighted", idx === targetIdx);
      });
    }

    return { highlightIndex, count: normalized.length };
  }

  /**
   * 风险分级一致性检查。
   *
   * 背景（20261213 审查发现）：一份报告顶部写「E3 明显危险，立即警戒」，同一屏
   * 却写「综合风险：低 ｜ 危险性：无法判断」，而紧急程度自己的理由原文是
   * 「综合风险为 medium」。把互相矛盾的等级并排显示，会被读成「不紧急、低风险」。
   * 报告里的等级无法事后修正，所以这里不做猜测，只在结论互相矛盾时明确提示。
   *
   * 判定口径：把紧急程度与综合风险都换算成 0~3 的序号再比较，允许相差 1 档
   * （E2 可对应「低」或「中」），相差 2 档及以上视为矛盾。危险性为「无法判断」
   * 或综合风险缺失时不判矛盾，但记为「待核实」。
   */
  const _URGENCY_RANK = { E0: 0, E1: 0, E2: 1, E3: 2, E4: 3 };
  const _RISK_RANK = { low: 0, medium: 1, high: 2, extreme: 3, very_high: 3 };
  const _RISK_LABEL = { low: "低", medium: "中", high: "高", extreme: "极高", very_high: "极高" };

  function checkRiskConsistency(emergencyLevel, riskAssessment) {
    const ra = (riskAssessment && typeof riskAssessment === "object") ? riskAssessment : {};
    const urgency = String(emergencyLevel || "").trim().toUpperCase();
    const overall = String(((ra.overall_risk || {}).level) || "").trim().toLowerCase();
    const likelihood = String(((ra.hazard_likelihood || {}).level) || "").trim().toLowerCase();
    const exposure = String(((ra.exposure || {}).level) || "").trim().toLowerCase();

    const uRank = _URGENCY_RANK[urgency];
    const oRank = _RISK_RANK[overall];
    let status = "ok";
    if (urgency === "E4" || urgency === "E3") {
      if (oRank === undefined) status = "unknown";
      else if (uRank - oRank >= 2) status = "conflict";
    } else if (uRank !== undefined && oRank !== undefined && Math.abs(uRank - oRank) >= 2) {
      status = "conflict";
    }
    return {
      status,
      urgency,
      overall: _RISK_LABEL[overall] || overall || "",
      likelihood: likelihood === "unknown" ? "待现场核实" : (_RISK_LABEL[likelihood] || likelihood || "待现场核实"),
      exposure: _RISK_LABEL[exposure] || exposure || "",
      likelihoodKnown: likelihood !== "" && likelihood !== "unknown",
    };
  }

  /** 首屏的风险行：一致时显示三个分级；矛盾或无法判断时只给一句明确提示。 */
  function renderRiskLineHtml(emergencyLevel, riskAssessment) {
    const c = checkRiskConsistency(emergencyLevel, riskAssessment);
    if (c.status === "conflict") {
      return '<div class="res-hazards v3-risk-conflict">分级不一致：紧急程度为 <b>' + escapeHtml(c.urgency) +
        '</b>，综合风险却标为「' + escapeHtml(c.overall) + '」。<b>请以紧急程度为准先期处置</b>，' +
        '风险等级需由工程师现场核实后确定。</div>';
    }
    if (c.status === "unknown") {
      return '<div class="res-hazards v3-risk-unknown">综合风险等级' + (c.overall ? '暂无法给出' : '尚未评定') +
        '，危险性待现场核实。请先按紧急程度 <b>' + escapeHtml(c.urgency) + '</b> 处置。</div>';
    }
    const parts = [];
    if (c.overall) parts.push('综合风险：<b>' + escapeHtml(c.overall) + '</b>');
    parts.push('危险性：<b>' + escapeHtml(c.likelihood) + '</b>');
    if (c.exposure) parts.push('暴露度：<b>' + escapeHtml(c.exposure) + '</b>');
    return '<div class="res-hazards">' + parts.join(' ｜ ') + '</div>';
  }

  /** 渲染可点击规范溯源胶囊 HTML */
  function renderNormChipsHtml(citations) {
    const list = Array.isArray(citations) ? citations : [];
    if (!list.length) return "";
    return (
      '<div class="v3-norm-chips" aria-label="可点击溯源规范条款">' +
      list.map((c, idx) => {
        const code = typeof c === "string" ? c : (c.standard_code || c.code || c.title || `规范依据 #${idx + 1}`);
        const clause = typeof c === "object" && c.clause_no ? ` §${c.clause_no}` : "";
        const chunkId = typeof c === "object" && c.chunk_id ? c.chunk_id : "";
        return `<button type="button" class="v3-norm-chip" data-norm-chunk="${escapeHtml(chunkId)}" data-norm-query="${escapeHtml(code + clause)}">${escapeHtml(code + clause)}</button>`;
      }).join("") +
      "</div>"
    );
  }

  /** 渲染“AI 初始判断 vs 工程师复核”红蓝双轨留痕对比 HTML */
  function renderReviewDiffHtml(reviewAudit) {
    if (!reviewAudit || !reviewAudit.diff || !reviewAudit.diff.has_changes) return "";
    const changes = Array.isArray(reviewAudit.diff.changes) ? reviewAudit.diff.changes : [];
    const reviewer = escapeHtml(reviewAudit.reviewer || "复核工程师");
    const reviewedAt = escapeHtml(String(reviewAudit.reviewed_at || "").slice(0, 16).replace("T", " "));
    const rows = changes.map((c) => `
      <div class="v3-diff-row">
        <div class="v3-diff-field">${escapeHtml(c.label || c.field)}</div>
        <div class="v3-diff-pair">
          <div class="v3-diff-ai"><span class="v3-diff-tag">AI 初始判断</span><s>${escapeHtml(c.ai_value)}</s></div>
          <div class="v3-diff-human"><span class="v3-diff-tag">人工复核</span><span>${escapeHtml(c.verified_value)}</span></div>
        </div>
      </div>
    `).join("");

    return `
      <details class="v3-diff-card">
        <summary class="v3-diff-summary">
          <span>已由 <b>${reviewer}</b> 复核${reviewedAt ? `（${reviewedAt}）` : ""} · 对比 AI 原判</span>
          <span class="v3-diff-badge">${changes.length} 处修订</span>
        </summary>
        <div class="v3-diff-body">${rows}</div>
      </details>
    `;
  }

  /** 渲染现场实测参数 50ms 确定性重算卡片 HTML */
  function renderRecalcPanelHtml(geometry, isLocked) {
    // 预设值取报告造价实际采用的坡长、坡高（后端 cost_engine.report_geometry 给出）；
    // 取不到就留空由用户填写——此前写死 12m/30m，与报告结论不一致（20261213 审查）
    const g = geometry || {};
    const num = (v) => (Number.isFinite(Number(v)) && Number(v) > 0 ? String(Number(v)) : "");
    const height = num(g.slope_height_m);
    const length = num(g.slope_length_m);
    const disabledAttr = isLocked ? "disabled" : "";

    return `
      <details class="v3-recalc-card" data-v3-recalc-card>
        <summary class="v3-recalc-head">
          <span class="v3-recalc-title">按实测坡长、坡高重算造价</span>
          <span class="v3-recalc-sub">选填。仅在实地量过坡长和坡高后填写。</span>
          ${isLocked ? '<span class="v3-level-badge v3-level-badge--medium">已锁定，不可修改</span>' : ""}
        </summary>
        <div class="v3-recalc-body">
          <div class="v3-recalc-grid">
            <label class="v3-recalc-field">
              <span>坡长 (米)</span>
              <input type="number" min="1" max="5000" step="1" placeholder="实测坡长" value="${length}" data-recalc-field="affected_length_m" ${disabledAttr}/>
            </label>
            <label class="v3-recalc-field">
              <span>坡高 (米)</span>
              <input type="number" min="1" max="120" step="1" placeholder="实测坡高" value="${height}" data-recalc-field="slope_height_m" ${disabledAttr}/>
            </label>
          </div>
          <div class="v3-recalc-actions">
            <button type="button" class="btn btn--secondary" data-recalc-submit ${disabledAttr}>重算造价</button>
            <span class="v3-recalc-status" data-recalc-status></span>
          </div>
          <div class="v3-recalc-output" data-recalc-output hidden></div>
        </div>
      </details>
    `;
  }

  // Stage 6 接线：四大结果页增强（红蓝留痕/规范胶囊/50ms重算/SVG标注联动）
  function mountStage6Enhancements(pid, taskId, task, mine) {
    var enh = window.V3ResultEnhance;
    var box = document.getElementById('resBox');
    if (!enh || !box) return;
    var pr = (task && task.professional_report) || {};
    var isLocked = !!(task && (task.finalized || task.status === 'locked'));

    // -- 红蓝留痕折叠卡（置顶，有修订才渲染且不重复插入）--
    var ext6 = (task && task.stage_extensions) || {};
    var reviewAudit = ext6.review_audit || (task && task.review_audit) || null;
    if (reviewAudit && reviewAudit.diff && reviewAudit.diff.has_changes && !box.querySelector('.v3-diff-card')) {
      var dh = renderReviewDiffHtml(reviewAudit);
      if (dh) box.insertAdjacentHTML('afterbegin', dh);
    }

    // -- 规范胶囊 --
    var normRefs = (pr && pr.normative_references) || [];
    if (normRefs.length) {
      var citations = normRefs.map(function (x) {
        return { standard_code: x.standard_number || '', clause_no: x.clause_no || '',
                 chunk_id: x.chunk_id || '', title: x.standard_name || '' };
      }).filter(function (c) { return c.standard_code; });
      var chipsHtml = renderNormChipsHtml(citations);
      var firstCard = box.querySelector('.card');
      if (firstCard) firstCard.insertAdjacentHTML('afterend', chipsHtml);
      box.querySelectorAll('.v3-norm-chip').forEach(function (chip) {
        chip.addEventListener('click', function () {
          var cid = chip.dataset.normChunk;
          var q = chip.dataset.normQuery || chip.textContent;
          var token = window.__ghzToken || '';
          var url = cid ? '/api/v3/kb/clause/' + encodeURIComponent(cid)
            : '/api/v3/kb/clause-lookup?q=' + encodeURIComponent(q);
          fetch(url, { headers: { Authorization: 'Bearer ' + token } })
            .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)); })
            .then(function (d) {
              var cl = d.clause || {};
              if (window.V3Workspace && window.V3Workspace.openDrawer) {
                window.V3Workspace.openDrawer({
                  title: cl.standard_code || chip.textContent,
                  subtitle: cl.standard_title || '',
                  bodyHtml: '<div class="v3-stripe-card"><div style="white-space:pre-wrap;font-size:13px;line-height:1.7">'
                    + escapeHtml(cl.text || '') + '</div></div>',
                  footerHtml: '<button type="button" class="btn btn--secondary" data-drawer-close>关闭</button>',
                });
              }
            })
            .catch(function (e) {
              if (window.toast) window.toast('规范原文获取失败：' + e.message);
            });
        });
      });
    }

    // -- 按实测坡长、坡高重算造价（默认折叠、选填）--
    // 仅在已有报告时显示：未出结果的记录没有造价可重算。
    var hasReport = !!(pr && (pr.emergency_screening || pr.hazard_type));
    if (hasReport) {
      var recalcHost = document.createElement('div');
      recalcHost.innerHTML = renderRecalcPanelHtml(task.rpt_geometry, isLocked);
      var shell = box.querySelector('#resShell');
      if (shell && shell.parentElement) {
        shell.parentElement.appendChild(recalcHost);
      } else {
        box.appendChild(recalcHost);
      }
      var submitBtn = recalcHost.querySelector('[data-recalc-submit]');
      if (submitBtn) submitBtn.addEventListener('click', function () {
        var params = {};
        recalcHost.querySelectorAll('[data-recalc-field]').forEach(function (inp) {
          params[inp.dataset.recalcField] = inp.value;
        });
        var statusEl = recalcHost.querySelector('[data-recalc-status]');
        var outEl = recalcHost.querySelector('[data-recalc-output]');
        if (statusEl) statusEl.textContent = '重算中…';
        var payload = {
          record_id: taskId,
          hazard_type: String((task.record && task.record.hazard) || (pr.hazard_type && pr.hazard_type.primary) || ''),
          urgency_level: String((task.record && task.record.urgency) || ''),
          field_parameters: params,
          ai_initial_snapshot: ext6.ai_initial_snapshot || undefined,
          // 第一步只预览，不写回记录。写回须由用户点「采用此结果」明确确认——
          // 此前只要是记录所有者，点一下就会覆盖记录里的造价并生成一条复核留痕。
          persist: false,
          reason: '按实测坡长、坡高重算造价',
        };
        var request = function (persist) {
          payload.persist = !!persist;
          return fetch('/api/v3/cost/recalculate', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' },
              window.__ghzToken ? { Authorization: 'Bearer ' + window.__ghzToken } : {}),
            body: JSON.stringify(payload),
          }).then(function (r) {
            if (!r.ok) return r.json().then(function (d) { throw new Error(d.detail || ('HTTP ' + r.status)); });
            return r.json();
          });
        };
        request(false).then(function (d) {
          var est = d.cost_estimation || {};
          var plans = est.plans || {};
          if (statusEl) statusEl.textContent = '';
          if (!outEl) return;
          var rows = ['A', 'B', 'C'].filter(function (k) { return plans[k]; }).map(function (k) {
            var pl = plans[k];
            var short = k === 'A' ? '应急（临时措施）' : k === 'B' ? '常规治理' : '加强治理';
            return '<div class="v3-recalc-row"><span>' + short + '</span><b>'
              + escapeHtml(pl.min_wan) + '~' + escapeHtml(pl.max_wan) + ' 万元</b></div>';
          }).join('');
          var canAdopt = !!mine && !isLocked;
          outEl.hidden = false;
          outEl.innerHTML = rows
            + '<p class="v3-recalc-note">' + escapeHtml(est.basis_note || '') + '</p>'
            + (canAdopt ? '<button type="button" class="btn btn--primary" data-recalc-adopt>采用此结果，更新到记录</button>' : '');
          var adoptBtn = outEl.querySelector('[data-recalc-adopt]');
          if (adoptBtn) adoptBtn.addEventListener('click', function () {
            adoptBtn.disabled = true;
            request(true).then(function (d2) {
              adoptBtn.remove();
              var audit = d2.review_audit;
              if (!audit) return;
              var oldCard = box.querySelector('.v3-diff-card');
              var dh2 = renderReviewDiffHtml(audit);
              if (dh2) { if (oldCard) oldCard.remove(); box.insertAdjacentHTML('afterbegin', dh2); }
            }).catch(function (e) {
              adoptBtn.disabled = false;
              if (window.toast) window.toast('未能更新到记录：' + e.message);
            });
          });
        }).catch(function (e) {
          if (statusEl) statusEl.textContent = '';
          if (outEl) { outEl.hidden = false; outEl.innerHTML = ''; }
          if (window.toast) window.toast('重算失败：' + e.message);
        });
      });
    }
    // -- 照片 SVG 标注 + 证据条联动 --
    var callApiLocal = (window.__ghz && window.__ghz.api) || null;
    if (callApiLocal) {
      callApiLocal('/api/v2/analysis-tasks/' + taskId + '/annotations', {}, 15000).then(function (r) {
        // 契约兼容：后端 GET /annotations 返回 {task_id, version, items:[...]}
        // （app_v2.py task_annotations 直接展开 ann）；同时兼容纯数组与 boxes 两种历史形态。
        var anns = [];
        if (Array.isArray(r)) {
          anns = r;
        } else if (r && Array.isArray(r.items)) {
          anns = r.items;
        } else if (r && Array.isArray(r.annotations)) {
          anns = r.annotations;
        } else if (r && r.annotations && Array.isArray(r.annotations.items)) {
          anns = r.annotations.items;
        } else if (r && Array.isArray(r.boxes)) {
          anns = r.boxes;
        }
        if (!anns.length) return;
        var tries = 0;
        var waitImg = setInterval(function () {
          var first = document.querySelector('#resPhotosBody img');
          if (!first || !first.src) {
            if (++tries > 40) clearInterval(waitImg);
            return;
          }
          clearInterval(waitImg);
          var stageCard = document.createElement('div');
          stageCard.className = 'card';
          stageCard.innerHTML = '<div class="card__label">AI 视觉病害标注（点击色框或下方证据双向联动）</div>'
            + '<div id="v3AnnotatorHost"></div><div id="v3EvidenceList" style="margin-top:10px"></div>';
          var photoCard = box.querySelector('.res-photos');
          if (photoCard && photoCard.parentElement) photoCard.parentElement.insertBefore(stageCard, photoCard);
          var host = stageCard.querySelector('#v3AnnotatorHost');
          var mounted = mountPhotoAnnotator(host, first.src, anns, function (item) {
            var ev = document.querySelector('.v3-evidence-item[data-evidence-idx="' + item.idx + '"]');
            if (ev) {
              document.querySelectorAll('.v3-evidence-item.is-linked-active').forEach(function (x) { x.classList.remove('is-linked-active'); });
              ev.classList.add('is-linked-active');
              ev.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            }
          });
          var evList = stageCard.querySelector('#v3EvidenceList');
          if (evList && mounted.count) {
            evList.innerHTML = anns.map(function (a, i) {
              var sev = normalizeSeverity(a);
              var label = escapeHtml(String(a.label || a.feature || ('#' + (i + 1))).slice(0, 24));
              return '<div class="v3-evidence-item" data-evidence-idx="' + i + '" style="padding:7px 10px;border:1px solid var(--v3-border-subtle);border-radius:8px;margin-bottom:6px;cursor:pointer;font-size:13px">'
                + '<b style="color:var(--v3-brand-700)">#' + (i + 1) + '</b> ' + label
                + ' <span style="float:right;font-size:11px;color:var(--v3-text-muted)">' + sev + '</span></div>';
            }).join('');
            evList.querySelectorAll('.v3-evidence-item').forEach(function (ev) {
              ev.addEventListener('click', function () {
                var idx = Number(ev.dataset.evidenceIdx);
                mounted.highlightIndex(idx);
                evList.querySelectorAll('.v3-evidence-item').forEach(function (x) { x.style.background = ''; });
                ev.style.background = 'var(--v3-brand-50)';
              });
            });
          }
        }, 300);
      }).catch(function () { /* annotations fetch failed silently */ });
    }
  }

  const api = {
    PROGRESS_STEPS,
    SEVERITY_COLORS,
    escapeHtml,
    normalizeBboxTo1000,
    normalizeSeverity,
    parseSseBlock,
    renderProgressTrackHtml,
    consumeProgressStream,
    mountPhotoAnnotator,
    renderNormChipsHtml,
    renderReviewDiffHtml,
    renderRecalcPanelHtml,
    checkRiskConsistency,
    renderRiskLineHtml,
    mountStage6Enhancements: mountStage6Enhancements,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (global) {
    global.V3ResultEnhance = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
