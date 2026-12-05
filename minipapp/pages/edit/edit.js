// pages/edit/edit.js - ⑦ 修改保存 screen-edit（定稿 §四⑦ L152-166 / D1/D2/D13 / §一.6）
// 入口仅从 ⑥ 的【修改】进入；**仅判别人本人**（onLoad 再校验 owner_uid == 本地 user.id，
// 非本人提示并返回；后端 PATCH 403 兜底）。可改：标签/紧急等级/灾种/专业描述/成因/方案/造价；
// 不可改：时间、判别人（界面不提供字段，后端 400 兜底）。保存即生效、可再次修改；
// 界面不展示任何留痕字段（§一.5：后台静默留档，前端不呈现任何留痕字样）。
const api = require('../../utils/api.js')
const levels = require('../../utils/levels.js')

const LEVELS = ['E0', 'E1', 'E2', 'E3', 'E4']
const UNSET_LABEL = '未判别'   // 覆盖层/报告都取不到等级时的占位（评审 W6#1/#20）

Page({
  data: {
    taskId: '',
    code: '',
    levelOptions: [],       // picker 文案（复用 levels.js 的单一映射；未判别时首位占位）
    levelIndex: 0,
    levelOffset: 0,         // levelOptions[levelIndex - levelOffset] 才是 LEVELS 下标
    tags: [],
    tagInput: '',
    hazard: '',
    description: '',
    causeSummary: '',
    planSummary: '',
    costDigest: '',
    saving: false,
    ready: false,
    loadError: ''           // 加载失败态（评审 W6#5：可重试，不停在「加载中…」）
  },

  onLoad(opts) {
    const taskId = String((opts && opts.task_id) || '')
    if (!taskId) {
      wx.showToast({ title: '参数缺失', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.taskId = taskId
    this.load()
  },

  load() {
    const self = this
    this.setData({ loadError: '' })
    api.getRecord(this.taskId).then((r) => {
      const me = self._localUid()
      const ownerUid = String((r && r.owner_uid) || '')
      if (!me || !ownerUid || me !== ownerUid) {
        // §七 L255：非判别人不可达（前端隐藏 + 后端独立校验双保险）
        wx.showModal({
          title: '不可修改',
          content: '仅判别人可修改本条记录。',
          showCancel: false,
          success: () => wx.navigateBack({ delta: 1 })
        })
        return
      }
      const rec = (r && r.record) || {}
      // 评审 W6#1/#20：effective_record 的 urgency 允许为空（旧 schema/占位报告/无报告）。
      // 空值**不得**静默折叠成 E0（那会把它写库并影响 D18 着色/⑧筛选/导出），
      // 改为在 picker 首位渲染「未判别」占位；用户不改等级时保存体不带 urgency 键
      // （后端语义：不提交 urgency = 不改等级，app_v2.py:631-632）。
      const lv = String(rec.urgency || '').toUpperCase()
      const idx = LEVELS.indexOf(lv)
      const known = idx >= 0
      self.setData({
        ready: true,
        code: (r && r.point && r.point.code) || '',
        tags: Array.isArray(rec.tags) ? rec.tags : [],
        levelOptions: (known ? [] : [UNSET_LABEL]).concat(LEVELS.map(levels.levelText)),
        levelIndex: known ? idx : 0,
        levelOffset: known ? 0 : 1,
        hazard: rec.hazard || '',
        description: rec.description || '',
        causeSummary: rec.cause_summary || '',
        planSummary: rec.plan_summary || '',
        costDigest: rec.cost_digest || ''
      })
    }).catch((e) => {
      // 拉取失败：渲染错误 + 重试（与 ⑥ result 的 canEditKnown/metaError 同口径）
      self.setData({ ready: false, loadError: api.friendlyError(e, '加载失败') })
    })
  },

  onRetry() { this.load() },

  _localUid() {
    // 云会话 uid 为文本，与 getRecord 返回的 owner_uid 按字符串比对
    const u = api.currentUser() || {}
    return String(u.id || u.user_id || '')
  },

  // 用户选中的等级；未判别占位（或任何越界值）→ undefined（保存时不提交该键）
  _pickedLevel() {
    const i = Number(this.data.levelIndex) - Number(this.data.levelOffset || 0)
    return (i >= 0 && i < LEVELS.length) ? LEVELS[i] : undefined
  },

  onLevelChange(e) {
    this.setData({ levelIndex: Number(e.detail.value) })
  },

  onInput(e) {
    const key = e.currentTarget.dataset.field
    const patch = {}
    patch[key] = e.detail.value
    this.setData(patch)
  },

  onTagInput(e) {
    this.setData({ tagInput: e.detail.value })
  },

  onAddTag() {
    const raw = String(this.data.tagInput || '').trim()
    if (!raw) return
    if (raw.length > 20) {
      wx.showToast({ title: '单个标签 ≤20 字', icon: 'none' })
      return
    }
    if (this.data.tags.length >= 10) {
      wx.showToast({ title: '标签最多 10 个', icon: 'none' })
      return
    }
    if (this.data.tags.indexOf(raw) >= 0) {
      this.setData({ tagInput: '' })
      return
    }
    this.setData({ tags: this.data.tags.concat([raw]), tagInput: '' })
  },

  onRemoveTag(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const tags = this.data.tags.slice()
    tags.splice(idx, 1)
    this.setData({ tags: tags })
  },

  // [保存并生效] → PATCH /analysis-tasks/{id}/record → 返回 ⑥（⑥ onShow 重新拉 record）
  onSave() {
    if (this.data.saving) return
    const self = this
    this.setData({ saving: true })
    api.patchRecord(this.taskId, {
      tags: this.data.tags,
      urgency: this._pickedLevel(),
      hazard: this.data.hazard,
      description: this.data.description,
      cause_summary: this.data.causeSummary,
      plan_summary: this.data.planSummary,
      cost_digest: this.data.costDigest
    }).then(() => {
      self.setData({ saving: false })
      wx.showToast({ title: '已保存并生效', icon: 'success' })
      setTimeout(() => wx.navigateBack({ delta: 1 }), 600)
    }).catch((e) => {
      self.setData({ saving: false })
      wx.showToast({ title: api.friendlyError(e, '保存失败'), icon: 'none' })
    })
  },

  onBack() {
    wx.navigateBack({ delta: 1 })
  }
})
