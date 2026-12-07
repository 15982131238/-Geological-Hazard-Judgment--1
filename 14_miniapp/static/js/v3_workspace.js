/**
 * 地灾隐患智能判读系统 v3.0 — Stage 3 工程工作台控制器（零依赖原生 JS）
 * 暴露全局单例 window.V3Workspace（同时兼容 Node CommonJS 导出供自动化单元测试）
 *
 * 核心能力：
 *  1. 项目级 4 格 KPI 聚合统计与点击筛选联动（v3:kpi-filter 自定义事件）；
 *  2. 五态工程闭环流转进度条渲染（草稿 -> AI初判 -> 工程师复核 -> 已锁定 -> 已销号）；
 *  3. 右侧 460px 滑出式复核抽屉（ESC/遮罩关闭、焦点管理、XSS 转义）；
 *  4. 移动端单手 3 入口底栏状态联动。
 */
(function (global) {
  "use strict";

  const LIFECYCLE_STAGES = [
    { key: "draft",      label: "外业草稿" },
    { key: "ai_initial", label: "AI初判" },
    { key: "reviewed",   label: "工程师复核" },
    { key: "locked",     label: "已锁定上报" },
    { key: "closed",     label: "治理销号" },
  ];

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /** 将后端多种风险/紧急程度编码归一化为 critical / high / medium / low */
  function normalizeRiskLevel(record) {
    const raw = String(
      (record && (record.risk_level || record.urgency_level || record.urgency || record.last_urgency || record.grade)) || ""
    ).trim().toUpperCase();

    if (/^(E4|极高|CRITICAL|特别重大|红色)/.test(raw)) return "critical";
    if (/^(E3|高|HIGH|重大|橙色)/.test(raw)) return "high";
    if (/^(E2|中|MEDIUM|较大|黄色)/.test(raw)) return "medium";
    if (/^(E1|E0|低|LOW|一般|绿色)/.test(raw)) return "low";
    return "medium";
  }

  /** 将记录状态映射到五态闭环 key */
  function normalizeLifecycleStatus(record) {
    if (!record || typeof record !== "object") return "ai_initial";
    if (record.is_closed || record.status === "closed" || record.status === "resolved") return "closed";
    if (record.is_locked || record.locked || record.status === "locked") return "locked";
    if (
      record.reviewed_at ||
      record.reviewed_by ||
      record.is_reviewed ||
      record.status === "reviewed" ||
      record.status === "verified"
    ) {
      return "reviewed";
    }
    if (record.status === "draft" || record.is_draft) return "draft";
    return "ai_initial";
  }

  /** 从单条记录安全提取推荐造价（单位：万元） */
  function extractEstimatedCostWan(record) {
    if (!record || typeof record !== "object") return 0;
    const candidates = [
      record.recommended_cost_wan,
      record.estimated_cost_wan,
      record.cost_recommended_wan,
      record.cost_wan,
    ];
    for (const c of candidates) {
      const n = Number(c);
      if (Number.isFinite(n) && n > 0) return n;
    }
    // 兼容按“元”存储的字段
    const yuan = Number(record.recommended_cost_yuan || record.estimated_cost_yuan || 0);
    if (Number.isFinite(yuan) && yuan > 0) return yuan / 10000;
    return 0;
  }

  /** 纯函数：根据点位与记录数组计算顶部 4 格 KPI 指标（支持 Node 单元测试直接调用） */
  function computeKpiStats(points, records) {
    const pts = Array.isArray(points) ? points : [];
    const recs = Array.isArray(records) ? records : [];

    let highRiskCount = 0;
    let pendingReviewCount = 0;
    let totalCostWan = 0;

    for (const rec of recs) {
      const risk = normalizeRiskLevel(rec);
      if (risk === "critical" || risk === "high") highRiskCount += 1;

      const stage = normalizeLifecycleStatus(rec);
      if (stage === "draft" || stage === "ai_initial") pendingReviewCount += 1;

      totalCostWan += extractEstimatedCostWan(rec);
    }

    return {
      pointCount: pts.length,
      recordCount: recs.length,
      highRiskCount,
      pendingReviewCount,
      totalCostWan: Number(totalCostWan.toFixed(1)),
    };
  }

  /** 渲染五态流转进度胶囊 HTML */
  function renderLifecycleHtml(statusKey) {
    const idx = Math.max(0, LIFECYCLE_STAGES.findIndex((s) => s.key === statusKey));
    return (
      '<div class="v3-lifecycle" role="list" aria-label="隐患闭环处置状态">' +
      LIFECYCLE_STAGES.map((stage, i) => {
        const cls = i < idx ? "is-done" : i === idx ? "is-current" : "";
        const arrow = i < LIFECYCLE_STAGES.length - 1 ? '<span class="v3-lifecycle__arrow" aria-hidden="true">→</span>' : "";
        return `<span class="v3-lifecycle__step ${cls}" role="listitem">${escapeHtml(stage.label)}</span>${arrow}`;
      }).join("") +
      "</div>"
    );
  }

  function formatCostWan(wan) {
    const n = Number(wan || 0);
    if (!Number.isFinite(n) || n <= 0) return "待核定";
    if (n >= 10000) return `${(n / 10000).toFixed(2)} 亿元`;
    return `${n.toFixed(1)} 万元`;
  }

  // ===================== DOM 运行时控制器 =====================
  const state = {
    activeFilter: "all",
    drawerOpen: false,
    initialized: false,
  };

  function getEl(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  function setActiveFilter(filterKey) {
    state.activeFilter = filterKey || "all";
    const bar = getEl("v3ProjectKpiBar");
    if (bar) {
      bar.querySelectorAll(".v3-kpi-card").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.kpiFilter === state.activeFilter);
      });
    }
    if (typeof window !== "undefined" && typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent("v3:kpi-filter", { detail: { filter: state.activeFilter } }));
    }
  }

  function renderKpiBar(stats, projectName) {
    const bar = getEl("v3ProjectKpiBar");
    if (!bar) return;

    const s = stats || { pointCount: 0, recordCount: 0, highRiskCount: 0, pendingReviewCount: 0, totalCostWan: 0 };
    bar.hidden = false;
    bar.innerHTML = `
      <button type="button" class="v3-kpi-card ${state.activeFilter === "all" ? "is-active" : ""}" data-kpi-filter="all">
        <span class="v3-kpi-card__label">排查点位 / 记录</span>
        <span class="v3-kpi-card__value">${escapeHtml(s.pointCount)} / ${escapeHtml(s.recordCount)}</span>
        <span class="v3-kpi-card__sub">${escapeHtml(projectName || "当前项目全部数据")}</span>
      </button>
      <button type="button" class="v3-kpi-card v3-kpi-card--danger ${state.activeFilter === "high_risk" ? "is-active" : ""}" data-kpi-filter="high_risk">
        <span class="v3-kpi-card__label">高危隐患（极高 / E3-E4）</span>
        <span class="v3-kpi-card__value">${escapeHtml(s.highRiskCount)}</span>
        <span class="v3-kpi-card__sub">点击联动筛查高危点</span>
      </button>
      <button type="button" class="v3-kpi-card v3-kpi-card--warn ${state.activeFilter === "pending_review" ? "is-active" : ""}" data-kpi-filter="pending_review">
        <span class="v3-kpi-card__label">待工程师核验</span>
        <span class="v3-kpi-card__value">${escapeHtml(s.pendingReviewCount)}</span>
        <span class="v3-kpi-card__sub">点击定位未复核记录</span>
      </button>
      <button type="button" class="v3-kpi-card v3-kpi-card--cost ${state.activeFilter === "cost_view" ? "is-active" : ""}" data-kpi-filter="cost_view">
        <span class="v3-kpi-card__label">累计估算治理投资</span>
        <span class="v3-kpi-card__value">${escapeHtml(formatCostWan(s.totalCostWan))}</span>
        <span class="v3-kpi-card__sub">推荐方案估算汇总</span>
      </button>
    `;

    bar.querySelectorAll(".v3-kpi-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.kpiFilter || "all";
        setActiveFilter(key === state.activeFilter && key !== "all" ? "all" : key);
      });
    });
  }

  function hideKpiBar() {
    const bar = getEl("v3ProjectKpiBar");
    if (bar) bar.hidden = true;
  }

  function openDrawer(options) {
    const drawer = getEl("v3ReviewDrawer");
    const backdrop = getEl("v3DrawerBackdrop");
    if (!drawer || !backdrop) return;

    const opts = options || {};
    const titleEl = drawer.querySelector("[data-drawer-title]");
    const subEl = drawer.querySelector("[data-drawer-sub]");
    const bodyEl = drawer.querySelector("[data-drawer-body]");
    const footerEl = drawer.querySelector("[data-drawer-footer]");

    if (titleEl) titleEl.textContent = opts.title || "隐患快速核验";
    if (subEl) subEl.textContent = opts.subtitle || "";
    if (bodyEl) {
      const statusHtml = opts.lifecycleStatus ? renderLifecycleHtml(opts.lifecycleStatus) : "";
      bodyEl.innerHTML = statusHtml + (opts.bodyHtml || "");
    }
    if (footerEl) {
      footerEl.innerHTML = opts.footerHtml || '<button type="button" class="btn btn--secondary" data-drawer-close>关闭</button>';
      footerEl.querySelectorAll("[data-drawer-close]").forEach((b) => b.addEventListener("click", closeDrawer));
    }

    state.drawerOpen = true;
    drawer.setAttribute("aria-hidden", "false");
    drawer.classList.add("is-open");
    backdrop.classList.add("is-open");
  }

  function closeDrawer() {
    const drawer = getEl("v3ReviewDrawer");
    const backdrop = getEl("v3DrawerBackdrop");
    state.drawerOpen = false;
    if (drawer) {
      drawer.classList.remove("is-open");
      drawer.setAttribute("aria-hidden", "true");
    }
    if (backdrop) backdrop.classList.remove("is-open");
  }

  function syncMobileNavVisibility() {
    const nav = getEl("v3MobileNav");
    const layout = getEl("layout");
    if (!nav || !layout) return;
    const layoutShown = layout.style.display !== "none";
    nav.classList.toggle("is-visible", layoutShown);
  }

  function init() {
    if (state.initialized || typeof document === "undefined") return;
    state.initialized = true;

    const backdrop = getEl("v3DrawerBackdrop");
    const drawer = getEl("v3ReviewDrawer");
    if (backdrop) backdrop.addEventListener("click", closeDrawer);
    if (drawer) {
      drawer.querySelectorAll("[data-drawer-close]").forEach((btn) => btn.addEventListener("click", closeDrawer));
    }
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.drawerOpen) closeDrawer();
    });

    // 移动端单手底栏点击事件派发（由 v2_ui.js 桥接到真实视图切换）
    const mobileNav = getEl("v3MobileNav");
    if (mobileNav) {
      mobileNav.querySelectorAll("[data-mobile-nav]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const target = btn.dataset.mobileNav;
          mobileNav.querySelectorAll("[data-mobile-nav]").forEach((b) => {
            b.classList.toggle("is-active", b === btn && !b.classList.contains("v3-mobile-nav__btn--primary"));
          });
          window.dispatchEvent(new CustomEvent("v3:mobile-nav", { detail: { target } }));
        });
      });
    }

    // 监听 #layout 显隐，自动开关移动端底栏
    const layout = getEl("layout");
    if (layout && typeof MutationObserver === "function") {
      new MutationObserver(syncMobileNavVisibility).observe(layout, {
        attributes: true,
        attributeFilter: ["style", "class"],
      });
      syncMobileNavVisibility();
    }
  }

  const api = {
    LIFECYCLE_STAGES,
    escapeHtml,
    normalizeRiskLevel,
    normalizeLifecycleStatus,
    extractEstimatedCostWan,
    computeKpiStats,
    renderLifecycleHtml,
    formatCostWan,
    renderKpiBar,
    hideKpiBar,
    setActiveFilter,
    openDrawer,
    closeDrawer,
    syncFromRecords(projectMeta, points, records) {
      const stats = computeKpiStats(points, records);
      renderKpiBar(stats, projectMeta && (projectMeta.name || projectMeta.project_name));
      return stats;
    },
    init,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (global) {
    global.V3Workspace = api;
  }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})(typeof window !== "undefined" ? window : globalThis);
