// pages/invite-search/invite-search.js - ⑩ 邀请搜索 screen-invite-search（定稿 §四⑩ L197-218 / D17）
// 搜索框（姓名模糊/账号）+ 部门下拉（W4 GET users/departments，需 project_id）+
// 结果项 = 姓名 · 部门/单位 + 账号名 + [邀请]；状态标注走 member_status 三态
// （已加入/待接受不渲染 [邀请]，定稿 L214「不可重复邀请」）；**不渲染手机号**（L213/决策 #23）；
// 找不到时给出 L215 原文引导；[邀请] → POST /projects/{pid}/invitations（带 project_id 上下文）。
// 评审 W6#2/#18/#22：读响应 has_more 并在列表尾部提示「仅显示前 20 条」（后端缺省 10、上限 20，
// api.searchUsers 显式传 limit=20）——定稿 L210「一定要找得到人」不得被静默截断误导。
// 评审 W6#6/#23：错误按机器码/状态码映射中文（429 → 「搜索过于频繁，请稍候重试」），
// 不把响应体 JSON 原文渲染到界面（原文留 console）。
const api = require('../../utils/api.js')

const STATUS_TEXT = { joined: '已加入', invited_pending: '待接受', invitable: '可邀请' }
const PAGE_LIMIT = 20   // 与 api.searchUsers 的 limit 对齐（用于 has_more 提示文案）

Page({
  data: {
    pid: 0,
    q: '',
    departments: ['全部'],
    deptIndex: 0,
    deptError: '',        // 部门下拉加载失败（评审 W6#25：不静默吞）
    users: [],
    hasMore: false,
    searching: false,
    searched: false,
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
    this.loadDepartments()
  },

  loadDepartments() {
    const pid = this.pid
    const self = this
    this.setData({ deptError: '' })
    api.listDepartments(pid).then((r) => {
      self.setData({ departments: ['全部'].concat((r && r.departments) || []) })
    }).catch((e) => {
      self.setData({ deptError: api.friendlyError(e, '部门加载失败') })
    })
  },

  onDeptRetry() { this.loadDepartments() },

  onInput(e) { this.setData({ q: e.detail.value }) },

  // 评审 W6#30：未输入关键词时切部门只更新选项、不弹 toast（原实现报「请输入姓名或账号」，
  // 对「先按部门看看」的用户是纯噪音）；提示改为下拉下方静态说明。
  onDeptChange(e) {
    this.setData({ deptIndex: Number(e.detail.value) })
    if (String(this.data.q || '').trim()) this.search()
  },

  // 搜索（姓名模糊/账号；部门筛选；带 project_id 才有三态）
  search() {
    const q = String(this.data.q || '').trim()
    if (!q) {
      wx.showToast({ title: '请输入姓名或账号（至少 1 字）', icon: 'none' })
      return
    }
    const self = this
    const dept = this.data.departments[this.data.deptIndex]
    this.setData({ searching: true, error: '' })
    api.searchUsers(q, dept === '全部' ? '' : dept, this.pid).then((r) => {
      const users = ((r && r.users) || []).map((u) => ({
        user_id: u.user_id,
        display_name: u.display_name,
        username: u.username,
        department: u.department || u.org || '',
        member_status: u.member_status || '',
        status_text: STATUS_TEXT[u.member_status] || '',
        // 已加入/待接受 → 不可再邀请（不渲染 [邀请]）
        canInvite: u.member_status === 'invitable'
      }))
      self.setData({ searching: false, searched: true, users: users,
                     hasMore: !!(r && r.has_more) })
    }).catch((e) => {
      self.setData({ searching: false, searched: true, users: [], hasMore: false,
                     error: api.friendlyError(e, '搜索失败') })
    })
  },

  // [邀请] → POST /projects/{pid}/invitations（后端：已成员 409/重复 pending 409/冷却 409）
  onInvite(e) {
    const uid = Number(e.currentTarget.dataset.uid)
    const name = String(e.currentTarget.dataset.name || '该用户')
    const self = this
    wx.showModal({
      title: '邀请成员',
      content: '邀请「' + name + '」加入本项目？对方在「邀请通知」中接受后即可进入项目。',
      confirmText: '发送邀请',
      success: (r) => {
        if (!r.confirm) return
        api.createInvitation(self.pid, uid).then(() => {
          wx.showToast({ title: '已发送邀请', icon: 'success' })
          self.search()
        }).catch((err) => {
          // 冷却/已成员/重复 pending 都是 409：按机器码给可读原因（api.friendlyError）
          wx.showModal({
            title: '邀请未发送',
            content: api.friendlyError(err, '邀请失败，请稍后重试'),
            showCancel: false
          })
        })
      }
    })
  },

  onBack() { wx.navigateBack({ delta: 1 }) }
})
