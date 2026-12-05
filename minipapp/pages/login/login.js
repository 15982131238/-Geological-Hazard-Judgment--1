// pages/login/login.js - 会话门 + 官方邮箱验证码登录组件
// 云会话由 SDK 管理（getApp().ensureSession），本页不再读写 token。
const api = require('../../utils/api.js')

Page({
  data: {
    // 'checking'：正在检查会话；'signed-out'：未登录，显示登录组件。
    // 已登录时 onShow 直接 reLaunch 到 projects，无第三态内容。
    authState: 'checking',
    loginError: ''
  },

  async onShow() {
    this.setData({ authState: 'checking', loginError: '' })
    let session = null
    try {
      const res = await getApp().ensureSession()
      session = res && res.data && !res.error ? res.data : null
    } catch (e) {
      session = null
    }
    if (session) {
      wx.reLaunch({ url: '/pages/projects/projects' })
      return
    }
    this.setData({ authState: 'signed-out' })
  },

  // login-panel 组件完成邮箱验证码校验后触发
  async onSignedIn() {
    getApp().resetSession()
    this.setData({ authState: 'checking', loginError: '' })
    wx.showLoading({ title: '登录中…' })
    try {
      await api.onSignedIn()
      wx.hideLoading()
      wx.reLaunch({ url: '/pages/projects/projects' })
    } catch (e) {
      wx.hideLoading()
      this.setData({
        authState: 'signed-out',
        loginError: api.friendlyError(e, '登录失败，请重试')
      })
    }
  }
})
