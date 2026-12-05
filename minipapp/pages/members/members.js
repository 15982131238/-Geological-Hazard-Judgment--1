// pages/members/members.js - ⑨ 成员管理 screen-members（定稿 §四⑨ L183-195）
// 列表项 = 姓名（+账号名）+ 身份标注（创建者/成员/待接受）；待接受取自
// GET members?include_pending=1（W4）；[移除] 与 [＋邀请成员] **仅创建者**渲染
// （后端 DELETE/POST 独立校验兜底）；[＋邀请成员] → ⑩ 邀请搜索。
// ⚠ 已登记偏离（评审 W6#8/#29，需用户/文档 owner 确认）：定稿 §二 权限矩阵 L30 写
// 「邀请成员 / 移除成员：仅**项目创建者**」，本页按 `my_role ∈ {owner, admin}` 渲染
// 管理入口——全局 admin 的 my_role 由 project_auth 置为 'admin'（决策 #50 超集，
// 后端 require_project_admin 同样放行 owner/admin），前后端口径一致但比定稿宽一档；
// 若文档 owner 确认收紧，改此一处即可（后端仍独立校验，不影响越权面）。
const api = require('../../utils/api.js')

Page({
  data: {
    pid: 0,
    projectName: '',
    members: [],
    pending: [],
    isCreator: false,
    loading: false,
    error: ''
  },

  onLoad(opts) {
    const pid = Number(opts && opts.pid)
    if (!pid) {
      wx.showToast({ title: '参数缺失', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.pid = pid
  },

  onShow() {
    if (!this.pid) return
    this.load()
  },

  load() {
    const self = this
    this.setData({ loading: true, error: '' })
    Promise.all([api.getProjectDetail(this.pid), api.listMembers(this.pid, true)])
      .then(([d, m]) => {
        const project = (d && (d.project || d)) || {}
        const role = (d && d.my_role) || ''
        self.setData({
          loading: false,
          projectName: project.name || '成员',
          // 定稿 L192-194 写「仅创建者」；此处按 owner/admin 渲染（决策 #50 超集，
          // 见文件头「已登记偏离」——后端 require_project_admin 同口径）
          isCreator: role === 'owner' || role === 'admin',
          members: (m && m.members) || [],
          pending: (m && m.pending) || []
        })
      })
      .catch((e) => {
        self.setData({ loading: false, error: api.friendlyError(e, '加载失败') })
      })
  },

  onRetry() { this.load() },

  // [移除] 仅创建者渲染 + 二次确认；移除即时生效（被移除者旧令牌立刻失权）
  onRemove(e) {
    const uid = Number(e.currentTarget.dataset.uid)
    const name = String(e.currentTarget.dataset.name || '该成员')
    const self = this
    wx.showModal({
      title: '移除成员',
      content: '确认把「' + name + '」移出本项目？移除后其立即失去项目访问权限（其已提交的记录保留）。',
      confirmText: '确认移除',
      success: (r) => {
        if (!r.confirm) return
        api.removeMember(self.pid, uid).then(() => {
          wx.showToast({ title: '已移除', icon: 'success' })
          self.load()
        }).catch((err) => {
          wx.showToast({ title: api.friendlyError(err, '移除失败'), icon: 'none' })
        })
      }
    })
  },

  // [＋邀请成员] 仅创建者渲染 → ⑩
  onInvite() {
    wx.navigateTo({ url: '/pages/invite-search/invite-search?pid=' + this.pid })
  },

  onBack() { wx.navigateBack({ delta: 1 }) }
})
