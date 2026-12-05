// pages/point/point.js - ③ 选点 screen-point（定稿 §四③ L86-98 / D6）
// 默认【定位到当前位置】一键取点；备用「固定中心图钉 + bindregionchange 取中心坐标」微调；
// 备注名选填；编号由服务端返回（前端不本地推算，W1 出参 code / 项目短名 short_name）。
const api = require('../../utils/api.js')

Page({
  data: {
    shortName: '',
    noteName: '',
    latitude: 30.0,
    longitude: 103.0,
    hasCoord: false,
    locatedByGps: false,   // true=GPS 成功；false+hasCoord=用户拖动地图取的中心
    creating: false,
    pinMode: false
  },

  async onLoad(opts) {
    // 会话门：未登录直接回登录页（本页取数在 onLoad 内，先拦再发请求）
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
    // 与 project-detail.js 同款严格整数校验
    const raw = opts && opts.pid
    const pidNum = Number(raw)
    if (!raw || !Number.isInteger(pidNum) || pidNum <= 0
        || String(pidNum) !== String(raw).replace(/\s/g, '')) {
      wx.showToast({ title: '项目参数缺失或格式错误', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.pid = pidNum
    // 项目简称用于「点位编号：X-序号（自动）」预览（getProjectDetail 出参 project.short_name）
    api.getProjectDetail(this.pid).then((d) => {
      const project = (d && (d.project || d)) || {}
      this.setData({ shortName: project.short_name || '' })
    }).catch((e) => {
      wx.showToast({ title: api.friendlyError(e, '项目信息加载失败'), icon: 'none' })
    })
    this.locate()
  },

  onBack() {
    wx.navigateBack({ delta: 1 })
  },

  // 评审 W6#31：③ 不持有 recognize/image-refs 请求，**不得**调全局单例 cancelInflight
  // （那会中断其它页面在途的识别）；取消只在 ⑤ capture / ⑥ result（真正的持有者）。

  // ① 默认首选：一键当前定位（gcj02；坐标缺失则不可确认——定稿 L98）
  locate() {
    const self = this
    wx.getLocation({
      type: 'gcj02',
      success: (res) => {
        // 定位成功：hasCoord 有效期开始（并置 _located 以便区分「默认为地图中心」）
        self.setData({
          latitude: res.latitude,
          longitude: res.longitude,
          hasCoord: true,
          locatedByGps: true
        })
        if (self._mapCtx) self._mapCtx.moveToLocation({ latitude: res.latitude, longitude: res.longitude })
      },
      fail: () => {
        wx.showModal({
          title: '定位失败',
          content: '请开启定位权限后重试（选点需要位置坐标）。',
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

  // ② 图钉式微调：**仅用户显式拖动**（causedBy=drag/gesture）才取中心坐标并置
  // hasCoord（评审 W5#32：被动 regionchange（初次渲染等）曾把硬编码默认中心当成
  // 有效坐标，使「坐标缺失不可确认」守卫失效）
  onRegionChange(e) {
    if (!e || e.type !== 'end') return
    const causedBy = String(e.causedBy || '')
    if (causedBy && causedBy !== 'drag' && causedBy !== 'gesture') return
    if (!this._mapCtx) this._mapCtx = wx.createMapContext('pinMap', this)
    this._mapCtx.getCenterLocation({
      success: (res) => {
        this.setData({
          latitude: res.latitude,
          longitude: res.longitude,
          hasCoord: true,
          pinMode: true
        })
      }
    })
  },

  onInputNote(e) {
    this.setData({ noteName: e.detail.value })
  },

  // [确认建点] → POST /points → 进 ⑤ 判别（携带 point_id）
  onConfirm() {
    if (!this.data.hasCoord) {
      wx.showToast({ title: '坐标缺失，请先定位', icon: 'none' })
      return
    }
    if (this.data.creating) return
    const self = this
    this.setData({ creating: true })
    api.createPoint(this.pid, this.data.latitude, this.data.longitude,
                    this.data.noteName).then((r) => {
      self.setData({ creating: false })
      const point = (r && (r.point || r)) || {}
      if (!point.id) {
        wx.showToast({ title: '建点失败：未返回编号', icon: 'none' })
        return
      }
      wx.redirectTo({
        url: '/pages/capture/capture?pid=' + self.pid + '&point_id=' + point.id
          + '&code=' + encodeURIComponent(point.code || '')
      })
    }).catch((e) => {
      self.setData({ creating: false })
      wx.showToast({ title: api.friendlyError(e, '建点失败'), icon: 'none' })
    })
  }
})
