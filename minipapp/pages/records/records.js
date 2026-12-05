// pages/records/records.js - ④ 点位记录 screen-records（定稿 §四④ L100-116 / D15 / D13）
// 条目仅：时间 / 判别人 / 紧急等级(带色) / 灾种 / 标签——**界面不呈现任何留痕字样**
// （留痕只进后台 record_revisions，D13）；顶部 ✎ 仅建点人（can_manage）可见 → 重命名/废弃。
const api = require('../../utils/api.js')
const levels = require('../../utils/levels.js')

// 严格整数解析（拒绝 '7.5'/'07'/' 7' 等非常规写法）
function _strictInt(raw) {
  if (raw === undefined || raw === null || raw === '') return 0
  const n = Number(raw)
  if (!Number.isInteger(n) || n <= 0) return 0
  if (String(n) !== String(raw).replace(/\s/g, '')) return 0
  return n
}

Page({
  data: {
    code: '',
    noteName: '',
    canManage: false,
    pointStatus: '',
    records: [],
    loading: false,
    error: ''
  },

  onLoad(opts) {
    // 严格整数校验（同 project-detail.js 口径）：拒 '7.5'/'07'/非数字，避免打到后端才 400
    const pid = _strictInt(opts && opts.pid)
    const pointId = _strictInt(opts && opts.point_id)
    if (!pid || !pointId) {
      this._bad = true                       // 评审 W5#28：校验失败须阻断 onShow，否则会
      wx.showToast({ title: '参数缺失或格式错误', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.pid = pid
    this.pointId = pointId
  },

  async onShow() {
    if (this._bad || !this.pid) return       // 参数非法：不再发起任何请求
    // 会话门：未登录直接回登录页
    let session = null
    try {
      const res = await getApp().ensureSession()
      session = res && res.data && !res.error ? res.data : null
    } catch (e) {
      session = null
    }
    if (!session) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.load()
  },

  // 评审 W6#31：④ 不持有 recognize/image-refs 请求，**不得**调全局单例 cancelInflight
  // （那会中断其它页面在途的识别）；取消只在 ⑤ capture / ⑥ result（真正的持有者）。

  load() {
    const self = this
    this.setData({ loading: true, error: '' })
    api.getPoint(this.pid, this.pointId).then((r) => {
      const point = (r && (r.point || r)) || {}
      const records = ((r && r.records) || []).map((it) => ({
        task_id: it.task_id,
        time_text: self._fmtTime(it.created_at),
        owner_name: it.owner_name || '—',
        urgency: it.urgency || '',
        urgency_text: it.urgency || '未判别',
        urgency_color: levels.levelColor(it.urgency),
        hazard: it.hazard || '—',
        tags: Array.isArray(it.tags) ? it.tags : []
      }))
      self.setData({
        loading: false,
        code: point.code || '',
        noteName: point.note_name || '',
        canManage: point.can_manage === true,
        pointStatus: point.status || 'active',
        records: records
      })
    }).catch((e) => {
      self.setData({ loading: false, error: api.friendlyError(e, '加载失败') })
    })
  },

  onRetry() {
    this.load()
  },

  _fmtTime(s) {
    const t = String(s || '')
    if (t.length >= 16) return t.slice(5, 16).replace('T', ' ')
    return t || '—'
  },

  // ✎ 仅建点人：重命名 / 废弃（定稿 L110；废弃二次确认，明确「记录保留可查」）
  onEdit() {
    const self = this
    wx.showActionSheet({
      itemList: ['重命名备注名', '废弃点位'],
      success: (res) => {
        if (res.tapIndex === 0) self._rename()
        if (res.tapIndex === 1) self._abandon()
      }
    })
  },

  _rename() {
    const self = this
    wx.showModal({
      title: '重命名备注名',
      editable: true,
      placeholderText: '备注名（≤50 字，留空即清除）',
      content: self.data.noteName || '',
      success: (r) => {
        if (!r.confirm) return
        api.patchPoint(self.pid, self.pointId, String(r.content || '')).then(() => {
          wx.showToast({ title: '已保存', icon: 'success' })
          self.load()
        }).catch((e) => {
          wx.showToast({ title: api.friendlyError(e, '保存失败'), icon: 'none' })
        })
      }
    })
  },

  _abandon() {
    const self = this
    wx.showModal({
      title: '废弃点位',
      content: '废弃后地图标记变灰、不可再判别；该点位已有判别记录保留可查（不删除）。确认废弃？',
      confirmText: '确认废弃',
      success: (r) => {
        if (!r.confirm) return
        api.abandonPoint(self.pid, self.pointId).then(() => {
          wx.showToast({ title: '已废弃', icon: 'success' })
          self.load()
        }).catch((e) => {
          wx.showToast({ title: api.friendlyError(e, '废弃失败'), icon: 'none' })
        })
      }
    })
  },

  // 底部主按钮：在此点位继续判别 → ⑤（评审 W5#30：废弃点位不得继续判别——
  // 与后端 require_point_for_task 409 及本页顶部文案一致，省掉一次图片上传）
  onContinue() {
    if (this.data.pointStatus === 'abandoned') {
      wx.showToast({ title: '该点位已废弃，不能新增判别记录', icon: 'none' })
      return
    }
    wx.navigateTo({
      url: '/pages/capture/capture?pid=' + this.pid + '&point_id=' + this.pointId
        + '&code=' + encodeURIComponent(this.data.code || '')
    })
  },

  onBack() {
    wx.navigateBack({ delta: 1 })
  }
})
