// utils/levels.js - 紧急等级 → 颜色/文案 单一映射点（定稿 §一.4 L14、D14 L237、D18 L241、L114）
// 色值集中本文件，改色只改这里；页面（②地图 markers / ④记录条目 / ⑥结果）一律引用本模块。
// 取色优先级（定稿 L114 优于 L241，W1 出参注释同口径）：
//   1) point.status === 'abandoned' → 灰（废弃后②中标记变灰，不得再按等级上色）
//   2) point.last_urgency ∈ E0~E4 → 对应色（W1 读侧：该点最近一次**出了等级**的判别）
//   3) 其余（未判别 / 全在途）→ 灰（未判别为灰）
const LEVEL_COLORS = {
  E4: '#8B0000',        // 深红
  E3: '#D32F2F',        // 红
  E2: '#F57C00',        // 橙
  E1: '#FBC02D',        // 黄
  E0: '#8BC34A',        // 灰绿
  UNKNOWN: '#9E9E9E',   // 未判别（灰）
  ABANDONED: '#9E9E9E'  // 已废弃（灰；与未判别同色但文案不同）
}

const LEVEL_TEXTS = {
  E4: 'E4 极高',
  E3: 'E3 较高',
  E2: 'E2 中等',
  E1: 'E1 较低',
  E0: 'E0 很低',
  UNKNOWN: '未判别',
  ABANDONED: '已废弃'
}

// 等级 → 色（未知/空 → 未判别灰）
function levelColor(level) {
  const lv = String(level || '').toUpperCase()
  return LEVEL_COLORS[lv] || LEVEL_COLORS.UNKNOWN
}

// 点位标记取色（6 分支：E0~E4 + 未判别灰 + 已废弃灰）
function markerColor(point) {
  if (!point) return LEVEL_COLORS.UNKNOWN
  if (point.status === 'abandoned') return LEVEL_COLORS.ABANDONED   // 定稿 L114 优先
  return levelColor(point.last_urgency)
}

// 点位/记录等级文案（已废弃点在记录页仍显示其历史等级，仅地图标记走灰）
function levelText(level) {
  const lv = String(level || '').toUpperCase()
  return LEVEL_TEXTS[lv] || LEVEL_TEXTS.UNKNOWN
}

// 点位标记文案：已废弃 → 「已废弃」；未判别 → 「未判别」；有等级 → 「E3」等
function markerLabel(point) {
  if (!point) return LEVEL_TEXTS.UNKNOWN
  if (point.status === 'abandoned') return LEVEL_TEXTS.ABANDONED
  const lv = String(point.last_urgency || '').toUpperCase()
  return LEVEL_TEXTS[lv] ? lv : LEVEL_TEXTS.UNKNOWN
}

// ② 地图 marker 数组构造（label 显示 code，颜色由 markerColor 派生）
function buildMarkers(points, opts) {
  const o = opts || {}
  const list = Array.isArray(points) ? points : []
  return list.map((p) => ({
    id: Number(p.id),
    latitude: Number(p.lat),
    longitude: Number(p.lng),
    width: o.width || 26,
    height: o.height || 26,
    label: {
      content: (p.code || '') + (p.status === 'abandoned' ? '（已废弃）' : ''),
      fontSize: 11,
      color: '#ffffff',
      bgColor: markerColor(p),
      padding: 3,
      borderRadius: 3,
      textAlign: 'center'
    },
    // 点击标记的气泡文案（等级/未判别/已废弃；D18 一眼识别高危点）
    callout: { content: markerLabel(p), fontSize: 11, borderRadius: 4, padding: 4,
               display: 'BYCLICK' },
    _color: markerColor(p),
    _status: p.status || 'active'
  }))
}

module.exports = {
  LEVEL_COLORS: LEVEL_COLORS,
  LEVEL_TEXTS: LEVEL_TEXTS,
  levelColor: levelColor,
  levelText: levelText,
  markerColor: markerColor,
  markerLabel: markerLabel,
  buildMarkers: buildMarkers
}
