// pages/project-detail/project-detail.js - ② 项目内地图首页 screen-map
// （定稿 §四② L67-84 / D9 不降级 / D18 着色 / L114 废弃灰）
// 取数：GET /projects/{pid}（项目名 + my_role）、GET /projects/{pid}/tasks（统计行）、
//       GET /projects/{pid}/points（点位 → markers）。
// 稳定性（D9 不降级）：点位数据 wx.setStorageSync 缓存（进入先渲染缓存再刷新）；
// 地图 binderror → 指数退避自动重试（≤3 次）+ toast；定位失败/授权被拒 → openSetting 引导可重试。
const api = require('../../utils/api.js')
const levels = require('../../utils/levels.js')

const MAP_RETRY_MAX = 3

Page({
  data: {
    projectName: '',
    myRole: '',
    pointCount: 0,
    recordCount: 0,
    markers: [],
    latitude: 30.0,
    longitude: 103.0,
    hasPoints: false,
    loading: false,
    error: '',
    noLocation: false,
    mapVisible: true   // #2：binderror 重试用 wx:if 真重建地图组件
  },
  _reqId: 0,
  _mapRetry: 0,

  onLoad(opts) {
    // pid 存在性 + 格式校验（原评审 #5 口径保留）
    const raw = opts && opts.id
    if (raw === undefined || raw === null || raw === '' || raw === 'undefined' || raw === 'null') {
      wx.showToast({ title: '项目参数缺失', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    const pidNum = Number(raw)
    if (!Number.isInteger(pidNum) || pidNum <= 0 || String(pidNum) !== String(raw).replace(/\s/g, '')) {
      wx.showToast({ title: '项目参数格式错误', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.pid = pidNum
    this._ready = false
    this._renderCachedPoints()   // 先缓存后刷新（弱网/离线可见上次点位）
    // 定位放到 onShow 会话门之后，避免未登录态触发定位授权弹窗
  },

  // #4/#26（评审 W5）：② 是项目内首页，返回时必须刷新——否则 ③建点/⑥判别后回到地图，
  // markers 与「N个点位·M条记录」仍是进入前快照（D18「一眼识别高危点」在主链路失效）。
  // 首屏也走本入口（onLoad 只做校验 + 缓存预渲染）。
  async onShow() {
    if (!this.pid) return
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
    // 首屏定位一次；定位未开启时每次回到本页复检一次（可重试、不降级）
    if (!this._locatedOnce || this.data.noLocation) {
      this._locatedOnce = true
      this.locate()
    }
    this.load()
  },

  // 点位缓存（D9：自动重试 + 本地缓存保数据不丢）
  // 评审 W5#5：缓存键按**用户**隔离（points_<uid>_<pid>）——共用设备/成员被移出后
  // 不得把上一账号的点位画到地图上；401 时 api.js 会清 points_* 前缀键。
  _cacheKey() {
    // 云会话 uid 是文本，不能 Number() 化，否则共用设备会把上一账号的点位画到地图上
    const u = api.currentUser() || {}
    const uid = String(u.id || u.user_id || 'anonymous')
    return 'points_' + uid + '_' + this.pid
  },

  _renderCachedPoints() {
    try {
      const cached = wx.getStorageSync(this._cacheKey())
      if (cached && cached.length) this._applyPoints(cached)
    } catch (e) {}
  },

  load() {
    const reqId = ++this._reqId
    const self = this
    this.setData({ loading: true, error: '' })
    wx.showLoading({ title: '加载中' })
    Promise.all([
      api.getProjectDetail(this.pid),
      api.listProjectTasks(this.pid)
    ]).then(([d, t]) => {
      if (reqId !== self._reqId) return
      wx.hideLoading()
      const project = (d && (d.project || d)) || {}
      const role = (d && d.my_role) || ''
      const tasks = ((t && (t.tasks || (t.data && t.data.tasks))) || [])
      // 评审 W6#9：② 不再派生邀请权限（原 canInvite 无消费方，已删）——👥 直接进 ⑨，
      // 由 ⑨ 按 my_role 渲染 [移除]/[＋邀请成员]（定稿 L192-194）
      self.setData({
        projectName: project.name || '项目地图',
        myRole: role,
        recordCount: (t && t.total) || (Array.isArray(tasks) ? tasks.length : 0)
      })
      return api.listPoints(self.pid)
    }).then((r) => {
      if (!r || reqId !== self._reqId) return
      const points = (r && r.points) || []
      self._applyPoints(points)
      try { wx.setStorageSync(self._cacheKey(), points) } catch (e) {}
    }).catch((e) => {
      if (reqId !== self._reqId) return
      // 评审 W5#5：加载失败不得保留旧 markers（错误态只叠遮罩会让上一账号/旧数据
      // 看起来仍然有效）——清空点位并保留重试入口
      self.setData({ error: api.friendlyError(e, '加载失败'), markers: [], hasPoints: false,
                     pointCount: 0 })
    }).then(() => {
      // #9：loading 收口到统一出口（原实现两个提前 return 分支泄漏 loading）
      if (reqId === self._reqId) { wx.hideLoading(); self.setData({ loading: false }) }
    })
  },

  _applyPoints(points) {
    const markers = levels.buildMarkers(points)
    this.setData({
      markers: markers,
      hasPoints: markers.length > 0,
      pointCount: markers.length
    })
  },

  onRetry() {
    this.load()
  },

  // 定位：默认蓝点显示由 show-location 负责；失败/被拒 → openSetting 引导（可重试，不降级）
  locate() {
    const self = this
    wx.getLocation({
      type: 'gcj02',
      success: (res) => {
        self.setData({ latitude: res.latitude, longitude: res.longitude, noLocation: false })
      },
      fail: () => {
        self.setData({ noLocation: true })
        wx.showModal({
          title: '需要定位权限',
          content: '地图需要定位才能显示当前位置与一键取点，请在设置中开启后重试。',
          confirmText: '去设置',
          success: (r) => {
            if (!r.confirm) return
            wx.openSetting({
              success: (s) => {
                if (s && s.authSetting && s.authSetting['scope.userLocation']) self.locate()
              }
            })
          }
        })
      }
    })
  },

  // 地图加载失败 → 指数退避重试 ≤3 次（D9：自动重试，不做降级）
  // 评审 W5#2：官方 map 组件**没有可变 key 属性**（仅 subkey 且不支持动态修改），
  // 原实现 setData({mapKey}) 只产生一次 diff、不会重建地图 → 改为 wx:if 切换
  // mapVisible 真销毁/重建组件，并在重建前清空 markers 让缓冲数据重新渲染。
  onMapError() {
    if (this._mapRetry >= MAP_RETRY_MAX) {
      wx.showToast({ title: '地图加载失败，请检查网络后重进', icon: 'none' })
      return
    }
    this._mapRetry++
    const delay = Math.pow(2, this._mapRetry) * 300   // 600/1200/2400ms
    wx.showToast({ title: '地图重连中…', icon: 'none' })
    const self = this
    setTimeout(() => {
      self.setData({ mapVisible: false }, () => {
        self.setData({ mapVisible: true })
        self._renderCachedPoints()
      })
    }, delay)
  },

  onBack() {
    wx.navigateBack({ delta: 1 })
  },

  // 点标记 → ④ 该点位记录（定稿 L81）
  onMarkerTap(e) {
    const pointId = e && e.detail && e.detail.markerId
    if (!pointId && pointId !== 0) return
    wx.navigateTo({
      url: '/pages/records/records?pid=' + this.pid + '&point_id=' + pointId
    })
  },

  // 【开始判别】唯一主按钮 → ③ 选点（定稿 L80）
  onStartJudge() {
    wx.navigateTo({ url: '/pages/point/point?pid=' + this.pid })
  },

  // 👥 成员管理 / ⋱ 筛选与导出：对应页面已从路由移除，点击给提示而非跳转失败
  onMembers() {
    wx.showToast({ title: '该模块将在后续版本开放', icon: 'none' })
  },

  onFilterExport() {
    wx.showToast({ title: '该模块将在后续版本开放', icon: 'none' })
  }
})
