// app.js — 全局应用逻辑与云服务会话缓存
const { cloud } = require('./utils/cloud')

App({
  globalData: { result: null, imagePath: '' },

  // 会话只取一次；登录 / 退出后由 resetSession() 清空。
  ensureSession() {
    if (!this.sessionPromise) {
      this.sessionPromise = cloud.auth.getSession()
    }
    return this.sessionPromise
  },

  resetSession() {
    this.sessionPromise = null
  }
})
