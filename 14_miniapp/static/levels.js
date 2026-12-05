// 14_miniapp/static/levels.js — 紧急等级 E0~E4 的唯一映射源（定稿 D14/L14、D18/L257）
// 职责切分（评审 W1#11 统一登记处）：本文件只做「等级 → class 类名/文案」的逻辑映射，
// 色值唯一定义在 styles.css 的 .lv-* class（与既有 .badge[data-level]:78-83 同 token：
// E4=var(--danger) E3=#e2703a E2=var(--warn) E1=var(--info) E0=#8a9a95，工单口径：
// 色值沿用 styles.css:78-83 既有徽章色）——②地图标记与④记录徽章共用本映射，
// JS 内禁止再出现任何 E0~E4 等级色值硬编码（评审 W2#5 收窄口径：定位蓝点等
// 非等级颜色不在本规则约束面）。
// 色板决策登记（W3 评审 #8）：全局色板 = E0 灰绿 #8a9a95 / E1 蓝 var(--info) /
// E2 橙 var(--warn) / E3 橙红 #e2703a / E4 红 var(--danger)。定稿§一.4 字面为
// 「E1 黄」并括注「具体色值实施时统一定」——实施取 E1=蓝：黄色系与既有 --warn 橙
// 的警示语义冲突、且蓝在灰绿( E0)与橙(E2)之间的递进感知更清晰；此为色相级偏离，
// 待文档工单回写定稿 L14（或用户裁定改黄）前全局一致使用本板。
// 口径：
// - abandoned（废弃）优先于 last_urgency 变灰（point_routes.py:121-122/评审 #16，
//   定稿 L114 优于 L257）——resolve 传 status='abandoned' 即强制灰。
// - 未知/空等级 → 未判别灰（'' 键）。
(function () {
  'use strict';

  var LEVELS = {
    'E4': { text: 'E4 即时威胁，立即撤离', cls: 'lv-e4', order: 5 },
    'E3': { text: 'E3 明显危险，立即警戒', cls: 'lv-e3', order: 4 },
    'E2': { text: 'E2 疑似隐患，需要核查', cls: 'lv-e2', order: 3 },
    'E1': { text: 'E1 一般关注', cls: 'lv-e1', order: 2 },
    'E0': { text: 'E0 未见明显紧急迹象', cls: 'lv-e0', order: 1 },
    '':   { text: '未判别', cls: 'lv-none', order: 0 },
    'abandoned': { text: '已废弃', cls: 'lv-abandoned', order: 0 }
  };

  // 规范化取映射：废弃优先（status='abandoned' 强制灰，优先于任何 last_urgency）
  function resolve(level, status) {
    if (status === 'abandoned') return LEVELS['abandoned'];
    return LEVELS[level] || LEVELS[''];
  }

  // HTML 转义（本文件零依赖，自带同 app.js 实现的最小 esc）：
  // badgeHtml 是导出给⑥⑦屏复用的公共工具，level 插值点必须转义——
  // 当下调用方传后端白名单等级（E0~E4）不可利用，但任何未来以用户可控
  // 数据调用的点都不得成为 DOM-XSS 注入面（评审 W2 插值纪律拉齐）
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // 徽章 HTML（④记录条目用）：等级带色小徽章（D14/D15）
  function badgeHtml(level, status) {
    var m = resolve(level, status);
    return '<span class="lv-badge ' + m.cls + '" data-level="' + esc(level || '') + '">'
      + (level ? esc(level) : esc(m.text)) + '</span>';
  }

  // 地图标记色 class（②divIcon 用；结构断言定位面：标记元素含 lv-e3 等 class）
  function markerCls(level, status) {
    return resolve(level, status).cls;
  }

  window.__ghzLevels = {
    resolve: resolve,
    badgeHtml: badgeHtml,
    markerCls: markerCls,
    LEVELS: LEVELS
  };
})();
