// pages/projects/projects.js - ① 主界面：我的项目
// 云会话由 SDK 管理（getApp().ensureSession），不再读写 token。
const api = require('../../utils/api.js')

Page({
  data: {
    loading: false,
    error: '',
    creating: false,
    pendingCount: 0,      // 待处理邀请红点（最小版恒为 0，不发起请求）
    projects: []
  },
  // 竞态保护：仅最新一次请求的回调能写 data
  _reqId: 0,

  async onShow() {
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

  // 邀请通知 / 关于本工具：对应页面已从路由移除，点击给提示而非跳转失败
  onInvitations() {
    wx.showToast({ title: '该模块将在后续版本开放', icon: 'none' })
  },

  onAbout() {
    wx.showToast({ title: '该模块将在后续版本开放', icon: 'none' })
  },

  // 退出登录：清云会话缓存并回登录页
  async onSignOut() {
    try {
      await api.signOut()
    } catch (e) {}
    getApp().resetSession()
    wx.reLaunch({ url: '/pages/login/login' })
  },

  load() {
    const reqId = ++this._reqId
    this.setData({ loading: true, error: '' })
    api.listProjects().then((r) => {
      if (reqId !== this._reqId) return
      const list = (r && (r.projects || (r.data && r.data.projects))) || []
      this.setData({ loading: false, projects: Array.isArray(list) ? list : [] })
    }).catch((e) => {
      if (reqId !== this._reqId) return
      this.setData({ loading: false, error: api.friendlyError(e, '加载失败') })
    })
  },

  onRetry() {
    this.load()
  },

  // ＋创建新项目 → 云数据层 createProject
  onCreate() {
    if (this.data.creating) return
    const self = this
    wx.showModal({
      title: '创建新项目',
      editable: true,
      placeholderText: '项目名称（2-50 字，如：马边地质灾害调查）',
      success: (res) => {
        if (!res.confirm) return
        const name = String(res.content || '').trim()
        if (name.length < 2 || name.length > 50) {
          wx.showToast({ title: '项目名称需 2-50 字', icon: 'none' })
          return
        }
        self.setData({ creating: true })
        api.createProject(name).then(() => {
          self.setData({ creating: false })
          wx.showToast({ title: '创建成功', icon: 'success' })
          self.load()
        }).catch((e) => {
          self.setData({ creating: false })
          wx.showToast({ title: api.friendlyError(e, '创建失败'), icon: 'none' })
        })
      }
    })
  },

  onOpen(e) {
    const pid = e.currentTarget.dataset.id
    wx.navigateTo({ url: '/pages/project-detail/project-detail?id=' + pid })
  }
})
