// pages/capture/capture.js - ⑤ 判别 screen-capture（定稿 §四⑤ L118-130 / D12）
// 顶部常显点位信息（结果自动挂该点位）；复用拍照/相册（compressed）+ 识别轮询；
// [✨润色描述] → POST /api/v2/polish（带鉴权 V2 面）；识别失败**在页面层重入 recognize**
// （create 恰一次发生在 api.recognize 闭包内，页面重试不复制 create 调用）。
const api = require('../../utils/api.js')

// 阶段清单（自原「快速识别」首页原样迁入；该页已按 D7 下线、目录已删除）
const STAGES = [
  '① 图片质量检查',
  '② 可见证据提取',
  '③ 灾害类型与成因研判',
  '④ 风险等级评估',
  '⑤ 治理与造价比选',
  '⑥ 规范与安全校核'
]
const ALLOWED_EXTS = ['jpg', 'jpeg', 'png']
// 服务端 task.status → 阶段清单索引（真实进度；未知状态不推进）
const STATUS_STAGE = {
  QUEUED: 0, ANALYZING: 2, GENERATING_REPORT: 4,
  WAITING_FOR_USER_INPUT: 2, PENDING_REVIEW: 5,
  PENDING_PROFESSIONAL_REVIEW: 5, COMPLETED: 5, FAILED: 5, CANCELLED: 5
}
const DESC_MAX = 300   // 与系统既有口径一致（03_core/intake_split.py 对 >300 静默截断）
const RETRY_MAX = 1   // 失败自动重试一次（定稿 L129「失败自动重试一次」）

Page({
  data: {
    code: '',
    pointId: 0,
    imagePath: '',
    description: '',
    tags: [],
    tagInput: '',
    stages: STAGES,
    stage: STAGES[0],
    recentTags: [],       // 常用建议（本机历史；标准词表属待定项，目标澄清§六.2）
    descMax: DESC_MAX,    // 与系统既有 300 字口径一致（评审 W5#29）
    abandoned: false,     // 废弃点位前置拦截（评审 W5#30：避免上传后才 409）
    polishOptions: [],    // 润色候选（自定义弹层，避免 ActionSheet 截断长文本）
    polishLoading: false,
    analyzing: false,
    retrying: false,
    error: '',
    canSubmit: false
  },

  async onLoad(opts) {
    // 会话门：未登录直接回登录页（本页有前置点位查询，先拦再发请求）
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
    const self = this
    this._unloaded = false
    const pid = Number(opts && opts.pid)
    const pointId = Number(opts && opts.point_id)
    if (!pid || !pointId) {
      wx.showToast({ title: '参数缺失：请从点位进入判别', icon: 'none' })
      wx.navigateBack({ delta: 1 })
      return
    }
    this.pid = pid
    this.setData({ pointId: pointId, code: decodeURIComponent((opts && opts.code) || ''),
                   recentTags: this._loadRecentTags() })
    this._stageTimer = null
    this._retryTimer = null
    // ⑤ 前置拦截：废弃点位不得新增判别（与④页文案一致，省掉一次图片上传 + 409）
    api.getPoint(pid, pointId).then((r) => {
      const pt = (r && (r.point || r)) || {}
      if (pt.status === 'abandoned') {
        self.setData({ abandoned: true, canSubmit: false })
      }
    }).catch((e) => {
      wx.showToast({ title: api.friendlyError(e, '点位信息加载失败'), icon: 'none' })
    })
  },

  onUnload() {
    // 页面离开：置 _unloaded 并清掉全部定时器（评审 W5#1：失败重试的 1.2s 定时器
    // 若不清，会在用户返回上一页后仍触发 _run → 上传图片并建一条用户未发起的判别
    // 记录，还会继续轮询），再取消 inflight 轮询（评审 #8 口径沿用）
    this._unloaded = true
    try { api.cancelInflight() } catch (e) {}
    if (this._stageTimer) { clearInterval(this._stageTimer); this._stageTimer = null }
    if (this._retryTimer) { clearTimeout(this._retryTimer); this._retryTimer = null }
  },

  // 拍照 / 相册（compressed）：照片不合规拦截提示
  onChooseImage(e) {
    const sourceType = (e && e.currentTarget && e.currentTarget.dataset.source) === 'album'
      ? ['album'] : ['camera']
    const self = this
    wx.chooseImage({
      count: 1,
      sourceType: sourceType,
      sizeType: ['compressed'],
      success: (res) => {
        const p = (res.tempFilePaths || [])[0] || ''
        const ext = (p.split('.').pop() || '').toLowerCase()
        if (!p) return
        if (ALLOWED_EXTS.indexOf(ext) < 0) {
          // 不合规拦截：只支持 jpg/jpeg/png（与后端 uploads 白名单一致）
          wx.showToast({ title: '照片格式不支持（仅 jpg/png）', icon: 'none' })
          self.setData({ imagePath: '', canSubmit: false })
          return
        }
        self.setData({ imagePath: p, canSubmit: true, error: '' })
      },
      fail: (err) => {
        if (err && err.errMsg && err.errMsg.indexOf('cancel') < 0) {
          wx.showToast({ title: '选取图片失败', icon: 'none' })
        }
      }
    })
  },

  onInput(e) {
    this.setData({ description: e.detail.value, canSubmit: !!this.data.imagePath })
  },

  onTagInput(e) {
    this.setData({ tagInput: e.detail.value })
  },

  // 标签：自由输入 + 常用建议（前端本地最近使用；标准词表属待定项）
  onAddTag() {
    const raw = String(this.data.tagInput || '').trim()
    if (!raw) return
    if (raw.length > 20) {
      wx.showToast({ title: '单个标签 ≤20 字', icon: 'none' })
      return
    }
    if (this.data.tags.length >= 10) {
      wx.showToast({ title: '标签最多 10 个', icon: 'none' })
      return
    }
    if (this.data.tags.indexOf(raw) >= 0) {
      this.setData({ tagInput: '' })
      return
    }
    const tags = this.data.tags.concat([raw])
    this.setData({ tags: tags, tagInput: '', recentTags: this._rememberTag(raw) })
  },

  // 常用建议（本机历史，≤6 个，最近在前；目标澄清§三.5「自由输入+常用建议」）
  _tagStorageKey() {
    // 云会话 uid 是文本（如 EchhGX...），不能 Number() 化，
    // 否则所有用户都会落到 recent_tags_0 而串数据。
    const u = api.currentUser() || {}
    const uid = String(u.id || u.user_id || 'anonymous')
    return 'recent_tags_' + uid
  },

  _loadRecentTags() {
    try {
      const arr = wx.getStorageSync(this._tagStorageKey())
      return Array.isArray(arr) ? arr.slice(0, 6) : []
    } catch (e) { return [] }
  },

  _rememberTag(tag) {
    try {
      const cur = this._loadRecentTags().filter((x) => x !== tag)
      const next = [tag].concat(cur).slice(0, 6)
      wx.setStorageSync(this._tagStorageKey(), next)
      return next
    } catch (e) { return this.data.recentTags }
  },

  onPickRecent(e) {
    const tag = String(e.currentTarget.dataset.tag || '').trim()
    if (!tag || this.data.tags.indexOf(tag) >= 0) return
    if (this.data.tags.length >= 10) {
      wx.showToast({ title: '标签最多 10 个', icon: 'none' })
      return
    }
    this.setData({ tags: this.data.tags.concat([tag]) })
  },

  onRemoveTag(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const tags = this.data.tags.slice()
    tags.splice(idx, 1)
    this.setData({ tags: tags })
  },

  // [✨润色描述] → POST /api/v2/polish（V2 带鉴权面；未配置模型时原样返回）
  onPolish() {
    const text = String(this.data.description || '').trim()
    if (!text) {
      wx.showToast({ title: '请先输入现场描述', icon: 'none' })
      return
    }
    const self = this
    wx.showLoading({ title: '润色中…' })
    api.polish(text).then((r) => {
      wx.hideLoading()
      const options = ((r && r.options) || []).slice(0, 3)
      if (!options.length) {
        wx.showToast({ title: '暂时没有可用润色结果', icon: 'none' })
        return
      }
      // 自定义弹层预览（ActionSheet 会截断长版本，用户无法逐字比较；工单 ⑤「UI 选版本」）
      self.setData({
        polishOptions: options.map((v, i) => ({ idx: i, text: v })),
        polishNote: (r && r.note) || ''
      })
    }).catch((e) => {
      wx.hideLoading()
      wx.showToast({ title: api.friendlyError(e, '润色失败'), icon: 'none' })
    })
  },

  onUsePolish(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const opt = (this.data.polishOptions || [])[idx]
    if (!opt) return
    this.setData({ description: opt.text, polishOptions: [], polishNote: '' })
  },

  onClosePolish() {
    this.setData({ polishOptions: [], polishNote: '' })
  },

  onStageTick() {
    const idx = Math.min(this._stageIdx || 0, STAGES.length - 1)
    this.setData({ stage: STAGES[idx] })
    this._stageIdx = Math.min(idx + 1, STAGES.length - 1)
  },

  // [开始识别]：复用 api.recognize（上传 → create(带 point_id/tags) → 轮询 → 报告）
  onRecognize() {
    if (!this.data.imagePath) {
      wx.showToast({ title: '请先拍照或选图', icon: 'none' })
      return
    }
    if (this.data.analyzing) return
    const self = this
    this._attempt = 0
    this._run(this.data.imagePath)
  },

  _run(filePath) {
    if (this._unloaded) return          // 页面已离开：不得再起链路（评审 W5#1 守卫）
    const self = this
    this._stageIdx = 0
    this.setData({ analyzing: true, error: '', stage: STAGES[0] })
    this._stageTimer = setInterval(() => self.onStageTick(), 8000)
    const onStage = (taskRow) => {
      // 优先用服务端真实 stage（评审 W5#16：8s 固定轮播仅作兜底）
      const st = String((taskRow && taskRow.status) || '')
      if (!st) return
      const idx = STATUS_STAGE[st]
      if (idx === undefined) return
      self._stageIdx = Math.min(idx, STAGES.length - 1)
      self.onStageTick()
    }
    api.createTaskWithPoint(filePath, this.data.description, this.data.pointId,
                            this.data.tags, this.pid, onStage).then((r) => {
      if (self._stageTimer) clearInterval(self._stageTimer)
      self.setData({ analyzing: false })
      const app = getApp()
      app.globalData = app.globalData || {}
      app.globalData.result = {
        taskId: r.taskId,
        report: r.report || {},
        task: r.task || {},
        pointCode: self.data.code,
        pointId: self.data.pointId,
        pid: self.pid
      }
      wx.navigateTo({ url: '/pages/result/result?task_id=' + r.taskId })
    }).catch((e) => {
      if (self._stageTimer) clearInterval(self._stageTimer)
      if (e && e.aborted) return          // 页面离开：不提示
      // 失败自动重试一次（页面层重入 recognize；create 仍在 api 闭包内恰一次）
      if (self._attempt < RETRY_MAX) {
        self._attempt++
        self.setData({ retrying: true, analyzing: true,
                       error: '识别失败，正在自动重试一次…' })
        self._retryTimer = setTimeout(() => {     // 句柄可清（onUnload 清场）
          self._retryTimer = null
          if (self._unloaded) return              // 回调内再校验页面存活
          self.setData({ retrying: false })
          self._run(filePath)
        }, 1200)
        return
      }
      const msg = api.friendlyError(e, '判别失败')
      self.setData({
        analyzing: false,
        error: msg
      })
      wx.showToast({ title: msg, icon: 'none' })
    })
  },

  onRetry() {
    if (this.data.analyzing) return
    if (!this.data.imagePath) {
      wx.showToast({ title: '请先拍照或选图', icon: 'none' })
      return
    }
    this._attempt = RETRY_MAX   // 手动重试不再自动重试（避免连环重试）
    this._run(this.data.imagePath)
  },

  onBack() {
    wx.navigateBack({ delta: 1 })
  }
})
