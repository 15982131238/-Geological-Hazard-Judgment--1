// pages/export/export.js - ⑧ 筛选与导出 screen-export（定稿 §四⑧ L168-181 / D16 / 目标澄清§七.6）
// 四筛选（点位/判别人/标签/时间，可组合）+ 实时命中条数（GET /records 的 total）+
// [导出 Excel] → wx.downloadFile（带 Bearer）→ wx.openDocument({fileType:'xlsx', showMenu:true}）
// 允许转发；下载/打开失败给明确提示并可重试。导出列定义以后端 W3 的 EXPORT_COLUMNS 为单一来源
// （前端不复制列清单）。时间下拉：本月/近7天/全部 + 自定义（date picker，前端细化，登记）。
// 评审 W6#3/#24：本月/近7天的「今天」基准取 **服务端** server_today（W3 契约，部署时区=业务时区），
// 不用设备时钟各算一套；未拿到基准前时间下拉禁用。
const api = require('../../utils/api.js')

Page({
  data: {
    pid: 0,
    points: [],
    pointIndex: 0,          // 0 = 全部
    owners: [],
    ownerIndex: 0,
    tags: [],
    tagIndex: 0,
    timeOptions: ['全部', '本月', '近7天', '自定义'],
    timeIndex: 1,           // 定稿 §四⑧ 线框 L172：默认「本月」
    timeReady: false,       // 拿到 server_today 才允许选本月/近7天
    serverToday: '',        // 服务端日历日（W3 出参，时间预设的唯一基准）
    customHint: '',
    dateFrom: '',
    dateTo: '',
    total: 0,
    loading: false,
    error: '',
    optionsError: '',       // 筛选项（点位/判别人/标签）加载失败（评审 W6#25：不静默吞）
    exporting: false
  },

  onLoad(opts) {
    const pid = Number(opts && opts.pid)
    if (!pid) {
      wx.showToast({ title: '参数缺失', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.pid = pid
    this._serverDayApplied = false
    this.loadOptions()
    this.loadCount()
  },

  // 候选集：点位（listPoints）+ 筛选选项（W3 /records/options：tags/owners，同一取数面）
  loadOptions() {
    const self = this
    this.setData({ optionsError: '' })
    Promise.all([api.listPoints(this.pid), api.recordsOptions(this.pid)]).then(([p, o]) => {
      const points = ((p && p.points) || []).map((it) => ({ id: it.id, label: it.code + (it.note_name ? ' ' + it.note_name : '') }))
      const owners = ((o && o.owners) || []).map((it) => ({ id: it.user_id, label: it.owner_name }))
      const tags = (o && o.tags) || []
      self.setData({
        points: [{ id: 0, label: '全部' }].concat(points),
        owners: [{ id: 0, label: '全部' }].concat(owners),
        tags: ['全部'].concat(tags)
      })
    }).catch((e) => {
      // 评审 W6#25：区分「本项目确实没有标签」与「请求失败」——后者给可重试入口
      self.setData({ optionsError: api.friendlyError(e, '筛选项加载失败') })
    })
  },

  onOptionsRetry() { this.loadOptions() },

  _shiftDays(iso, delta) {
    const p = String(iso || '').split('-')
    if (p.length !== 3) return ''
    const t = Date.UTC(Number(p[0]), Number(p[1]) - 1, Number(p[2])) + delta * 86400000
    const d = new Date(t)
    const pad = (n) => (n < 10 ? '0' + n : '' + n)
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate())
  },

  // 时间预设 → 起止（基准 = 服务端 server_today；idx 3 自定义保留用户已选日期，不静默清空）
  _timeRange(idx, today) {
    const base = String(today || this.data.serverToday || '')
    if (idx === 1) return { date_from: base ? base.slice(0, 8) + '01' : '', date_to: base }
    if (idx === 2) return { date_from: this._shiftDays(base, -6), date_to: base }
    return { date_from: '', date_to: '' }
  },

  // 当前筛选 → 查询参数（列表与导出共用同一拼装，保证「导出与筛选一致」）
  params() {
    const q = {}
    const pt = this.data.points[this.data.pointIndex]
    const ow = this.data.owners[this.data.ownerIndex]
    const tg = this.data.tags[this.data.tagIndex]
    if (pt && pt.id) q.point_id = pt.id
    if (ow && ow.id) q.owner_uid = ow.id
    if (tg && tg !== '全部') q.tag = tg
    if (this.data.dateFrom) q.date_from = this.data.dateFrom
    if (this.data.dateTo) q.date_to = this.data.dateTo
    return q
  },

  loadCount() {
    const self = this
    this.setData({ loading: true, error: '' })
    api.listRecords(this.pid, this.params()).then((r) => {
      const today = String((r && r.server_today) || '')
      const prevFrom = this.data.dateFrom
      const prevTo = this.data.dateTo
      const patch = { loading: false, total: (r && r.total) || 0,
                      excluded: (r && r.excluded_no_point) || 0 }
      if (today && !self._serverDayApplied) {
        // 首次拿到服务端日历日：以它为基准重算时间预设，并按新条件补一次计数
        self._serverDayApplied = true
        const range = self._timeRange(self.data.timeIndex, today)
        patch.serverToday = today
        patch.timeReady = true
        patch.dateFrom = range.date_from
        patch.dateTo = range.date_to
        self.setData(patch)
        if (range.date_from !== prevFrom || range.date_to !== prevTo) self.loadCount()
        return
      }
      self.setData(patch)
    }).catch((e) => {
      self.setData({ loading: false, error: api.friendlyError(e, '加载失败') })
    })
  },

  onPointChange(e) { this.setData({ pointIndex: Number(e.detail.value) }); this.loadCount() },
  onOwnerChange(e) { this.setData({ ownerIndex: Number(e.detail.value) }); this.loadCount() },
  onTagChange(e) { this.setData({ tagIndex: Number(e.detail.value) }); this.loadCount() },
  onTimeChange(e) {
    const idx = Number(e.detail.value)
    if (idx === 1 || idx === 2) {
      if (!this.data.serverToday) {
        wx.showToast({ title: '时间基准加载中，请稍候', icon: 'none' })
        return
      }
      const range = this._timeRange(idx)
      this.setData({ timeIndex: idx, dateFrom: range.date_from, dateTo: range.date_to,
                     customHint: '' })
      this.loadCount()
      return
    }
    if (idx === 3) {
      // 评审 W6#4：选「自定义」只切标签，**不清空**已选起止；未选日期时给出静态提示
      const none = !this.data.dateFrom && !this.data.dateTo
      this.setData({ timeIndex: 3, customHint: none ? '请选择起止日期（未选=不限）' : '' })
      this.loadCount()
      return
    }
    this.setData({ timeIndex: idx, dateFrom: '', dateTo: '', customHint: '' })
    this.loadCount()
  },
  onDateFrom(e) { this.setData({ dateFrom: e.detail.value, timeIndex: 3, customHint: '' }); this.loadCount() },
  onDateTo(e) { this.setData({ dateTo: e.detail.value, timeIndex: 3, customHint: '' }); this.loadCount() },

  // [导出 Excel]：服务端按当前筛选生成 xlsx（W3 export.xlsx）→ 下载 → 打开（可转发）
  onExport() {
    if (this.data.exporting) return
    const self = this
    this.setData({ exporting: true })
    const url = api.exportUrl(this.pid, this.params())
    wx.downloadFile({
      url: url,
      header: api.authHeader(),
      success: (res) => {
        // 评审 W6#7/#28：按状态码分支（不再一律「收窄筛选」误导用户）
        if (res.statusCode === 401) {
          self.setData({ exporting: false })
          api.handleUnauthorized()   // 与 request() 同一套：清 token/缓存 + 回登录页
          wx.showToast({ title: '登录已过期，请重新登录', icon: 'none' })
          return
        }
        if (res.statusCode === 404) {
          self.setData({ exporting: false })
          wx.showToast({ title: '导出失败：你已不在该项目', icon: 'none' })
          return
        }
        if (res.statusCode !== 200) {
          self.setData({ exporting: false })
          const narrow = (res.statusCode === 400 || res.statusCode === 413)
          wx.showToast({ title: '导出失败（HTTP ' + res.statusCode + '）'
            + (narrow ? '，请收窄筛选后重试' : '，请稍后重试'), icon: 'none' })
          return
        }
        wx.openDocument({
          filePath: res.tempFilePath,
          fileType: 'xlsx',
          showMenu: true,          // 允许右上角转发给他人
          success: () => self.setData({ exporting: false }),
          fail: (err) => {
            self.setData({ exporting: false })
            wx.showModal({
              title: '打开失败',
              content: '文件已下载，但打开失败：' + ((err && err.errMsg) || '未知原因') + '。可重试导出。',
              showCancel: false
            })
          }
        })
      },
      fail: (err) => {
        self.setData({ exporting: false })
        wx.showModal({
          title: '导出失败',
          content: ((err && err.errMsg) || '下载失败') + '，请检查网络后重试。',
          showCancel: false
        })
      }
    })
  },

  onRetry() { this.loadCount() },

  onBack() { wx.navigateBack({ delta: 1 }) }
})
