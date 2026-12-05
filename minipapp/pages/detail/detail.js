// pages/detail/detail.js - 完整结构化报告
const app = getApp()

Page({
  data: { summary: null, report: null },

  onShow() {
    const r = (app.globalData && app.globalData.result) || null
    if (!r) return
    this.setData({ summary: r.summary || {}, report: r.report || {} })
  },

  onCopyAll() {
    const s = this.data.summary || {}, r = this.data.report || {}
    const lines = []
    const ta = r.task_id || r.report_id || 'task'
    lines.push('=== 报告: ' + ta + ' ===')
    lines.push(JSON.stringify(s, null, 2))
    wx.setClipboardData({
      data: lines.join('\n'),
      success: () => wx.showToast({ title: '已复制完整 JSON', icon: 'success' })
    })
  }
})
