// pages/invitations/invitations.js - 邀请通知载体页（W6 必要增量，定稿只写「邀请通知」未定载体）
// 数据：GET /invitations?status=pending（我收到的待处理邀请，红点同源）；行 = 项目名 +
// 邀请人 + 时间 + [接受][拒绝]；接受/拒绝 → POST /invitations/{iid}/accept|reject →
// 成功后该项从列表移除；接受后返回 ①（onShow 重拉）→ 项目立即出现在项目列表。
const api = require('../../utils/api.js')

Page({
  data: {
    invitations: [],
    hiddenCount: 0,     // 出参 total 超出本页条数（分页截断提示，评审 W6#22）
    loading: false,
    error: ''
  },

  onShow() {
    this.load()
  },

  load() {
    const self = this
    this.setData({ loading: true, error: '' })
    api.listMyInvitations('pending').then((r) => {
      const rows = ((r && r.invitations) || []).map((it) => ({
        id: it.id,
        project_name: (it.project && it.project.name) || '（项目）',
        inviter_name: (it.inviter && it.inviter.display_name) || '—',
        invited_at: String(it.created_at || '').slice(0, 16).replace('T', ' '),
        status: it.status
      }))
      // 评审 W6#22：本页 limit=50（api 层），超出的按出参 total 提示——
      // 避免「红点亮着但列表少了几条」被误读为丢数据
      const total = Number((r && r.total) || rows.length) || 0
      self.setData({ loading: false, invitations: rows,
                     hiddenCount: Math.max(0, total - rows.length) })
    }).catch((e) => {
      self.setData({ loading: false, error: api.friendlyError(e, '加载失败') })
    })
  },

  _respond(e, accept) {
    const iid = Number(e.currentTarget.dataset.iid)
    const self = this
    api.respondInvitation(iid, accept).then(() => {
      wx.showToast({ title: accept ? '已接受' : '已拒绝', icon: 'success' })
      // 成功后该项从列表移除（重新拉 pending，被处理项不再返回）
      self.setData({ invitations: (self.data.invitations || []).filter((x) => x.id !== iid) })
      if (accept) self.load()
    }).catch((err) => {
      wx.showToast({ title: api.friendlyError(err, '操作失败'), icon: 'none' })
    })
  },

  onAccept(e) {
    this._respond(e, true)
  },

  onReject(e) {
    this._respond(e, false)
  },

  onRetry() { this.load() },

  onBack() { wx.navigateBack({ delta: 1 }) }
})
