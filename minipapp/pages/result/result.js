// pages/result/result.js - 三层呈现最小版（工单 W6④⑤合并）
// L1 结论速览：summary / hazard_type / image_quality
// L2 关键依据：risk_assessment / cause_chain / observations_summary
// L3.① 专业描述（决策重点，默认展开——方案 6.1，评审 #26）
// L3 完整报告折叠：geological_conditions / treatment_options / cost_assessment
//                 / immediate_actions / prohibited_actions / normative_references
// 字段唯一事实源：output_structure.md:10-22；旧 schema/缺字段降级占位（图号渲染：
// 有 image_refs→缩略图，无→纯文本「图N」）。401→login 跳转由 request() 拦截。
// 评审 #6：wxml 不再做 report.summary.<object_path> 多层嵌套取值——本页在 onShow
// 把扁平化视图模型 vm 一次性算好写 data，wxml 只读 vm.*（data-src 标注数据源字段）。
const app = getApp()
const api = require('../../utils/api.js')

Page({
  data: {
    vm: null,             // 扁平化视图模型（评审 #6）
    summary: null,        // 兼容字段：归一后的对象形 summary
    report: null,         // 原始报告（归一化后）
    refs: [],             // image_refs（图号→缩略图渲染用）
    chainRefs: [],        // 评审 #12：cause_chain[cidx].source_ids[sidx] → ref URL 预映射
    degraded: false,      // 旧 schema/缺字段时降级占位
    l3Expanded: false,    // L3 折叠展开（L3.① 专业描述不受此控，默认展开）
    flattenText: '',
    // ====== W5（定稿 §四⑥ L141-150 / ⑦ W2 映射表）：人工修改字段展示面 ======
    record: null,         // GET /analysis-tasks/{id}.record（effective 7 字段，服务端单点函数）
    canEdit: false,       // 仅判别人本人可见 [修改]（task.owner_uid === 本地 user.id）
    canEditKnown: false,  // 拉取成功才为 true：未知态渲染「加载中/重试」而非否定态（#6）
    metaError: '',        // 记录元信息拉取失败信息（#6）
    mapVisible: true,     // 占位（本页不用地图；保持 data 形状稳定）
    recordTags: [],       // 底部标签行（record.tags）
    ownerLine: ''         // 「判别人：X 时间」
  },
  _unloaded: false,       // 评审 #8：离开页面后丢弃迟到的 setData

  async onShow() {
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
    const r = (app.globalData && app.globalData.result) || null
    if (!r || !r.taskId) {
      wx.showToast({ title: '暂无结果', icon: 'none' })
      return
    }
    this.taskId = r.taskId
    const rep = r.report || {}
    const degraded = this._isDegraded(rep)
    const vm = this._buildVm(rep)
    // 评审 #6：归一化——report.summary 字符串形态不再进视图链路
    const normSummary = {
      hazard_type: rep.hazard_type || {},
      risk_assessment: rep.risk_assessment || {},
      summary: vm.summaryText === '—' ? '' : vm.summaryText,
      image_quality: rep.image_quality || {}
    }
    const chainRefs = this._buildChainRefs(vm.causeChain, [])
    this.setData({
      vm: vm,
      summary: normSummary,
      report: rep,
      degraded: degraded,
      chainRefs: chainRefs,
      flattenText: this._flatten(normSummary, rep)
    })
    this._loadRefs().catch((e) => {
      wx.showToast({ title: api.friendlyError(e, '图片引用加载失败'), icon: 'none' })
    })
    this._loadRecord()
  },

  // W5：拉 GET /analysis-tasks/{id} 取 record（effective 7 字段）覆盖 vm，并判定 [修改] 可见性。
  // 前端只赋值不做派生（映射表见 project_auth.RECORD_EDIT_SLOTS）：urgency→vm.urgency、
  // hazard→vm.primary、description→vm.narrative、cause_summary→vm.causeText、
  // plan_summary→vm.planText、cost_digest→vm.costText；tags→底部标签行。
  _loadRecord() {
    const self = this
    if (!this.taskId || typeof api.getRecord !== 'function') return Promise.resolve()
    return api.getRecord(this.taskId).then((r) => {
      if (self._unloaded || !r) return
      const rec = r.record || {}
      const vm = Object.assign({}, self.data.vm || {})
      if (rec.urgency) vm.urgency = rec.urgency
      if (rec.hazard) vm.primary = rec.hazard
      if (rec.description) vm.narrative = rec.description
      // 评审 W5#35：**不再页面内二次派生**——服务端 effective_record 已按
      // 「record 覆盖层优先 → 报告派生 → 两都无空串」给出最终文本（project_auth
      // 模块头即要求「全部读侧统一经本函数，禁止各处自行派生」），前端只赋值。
      vm.causeText = rec.cause_summary || ''
      vm.planText = rec.plan_summary || ''
      vm.costText = rec.cost_digest || ''
      const me = self._localUid()
      const ownerUid = String((r && r.owner_uid) || '')
      const tail = String(r.created_at || '').slice(0, 16).replace('T', ' ')
      self.setData({
        vm: vm,
        record: rec,
        recordTags: Array.isArray(rec.tags) ? rec.tags : [],
        canEdit: !!(me && ownerUid && me === ownerUid),
        ownerLine: '判别人：' + ((r && r.owner_name) || '—') + '  ' + tail,
        recordPoint: (r && r.point) || null,
        metaError: '',
        canEditKnown: true
      })
    }).catch((e) => {
      // 评审 W5#6：拉取失败不得静默吞——否则判别人本人看到「仅判别人可修改」（假阴性）
      // 且底部判别人/标签退化为占位。置 canEditKnown=false 让 ⑥ 渲染重试入口而非否定态。
      if (self._unloaded) return
      self.setData({ canEditKnown: false, metaError: api.friendlyError(e, '记录信息加载失败') })
    })
  },

  onRetryMeta() {
    this._loadRecord()
  },

  _localUid() {
    // 云会话 uid 为文本，与 getRecord 返回的 owner_uid 按字符串比对
    const u = api.currentUser() || {}
    return String(u.id || u.user_id || '')
  },

  // [修改] → 修改页：该页已从路由移除，点击给提示而非跳转失败
  onEdit() {
    wx.showToast({ title: '该模块将在后续版本开放', icon: 'none' })
  },

  onUnload() {
    // 评审 #N：离开结果页清空，避免同 session 复访 result 时渲染上一次的报告
    this._unloaded = true
    if (app.globalData) app.globalData.result = null
    // 评审 #8：取消正在进行的轮询与图片 refs 请求
    try { api.cancelInflight() } catch (e) {}
  },

  // 评审 #6：扁平化视图模型（唯一取值面；wxml 只读 vm.*，data-src 标注字段来源）
  _buildVm(rep) {
    const pick = (o, k, d) => (o && o[k] !== undefined && o[k] !== null && o[k] !== '') ? o[k] : d
    const ra = rep.risk_assessment || {}
    const ht = rep.hazard_type || {}
    const ca = rep.cost_assessment || {}
    const pe = ca.preliminary_estimate || {}
    const summaryText = typeof rep.summary === 'string'
      ? rep.summary
      : (rep.summary && typeof rep.summary === 'object' ? pick(rep.summary, 'summary', '') : '')
    return {
      imageQuality: pick(rep.image_quality, 'overall', '—'),
      primary: pick(ht, 'primary', '—'),
      confidence: pick(ht, 'confidence', ''),
      urgency: pick(ra, 'urgency_level', '—'),
      overallRisk: pick(ra, 'overall_risk', '—'),
      summaryText: summaryText || '—',
      observations: pick(rep, 'observations_summary', '—'),
      causeChain: Array.isArray(rep.cause_chain) ? rep.cause_chain : [],
      geoConditions: Array.isArray(rep.geological_conditions) ? rep.geological_conditions : [],
      narrative: pick(rep, 'geological_narrative', ''),
      // W5（W2 映射表）：人工修改字段（record 覆盖层）落在这三个槽；默认空串，
      // 由 _loadRecord 按「record 优先，回落报告派生」赋值（前端只赋值不做派生）
      causeText: '',
      planText: '',
      costText: '',
      costMode: pick(ca, 'mode', '—'),
      costLow: (pe.low !== undefined && pe.low !== null) ? pe.low : null,
      costHigh: (pe.high !== undefined && pe.high !== null) ? pe.high : null,
      treatmentImmediate: (rep.treatment_options && Array.isArray(rep.treatment_options.immediate_safety))
        ? rep.treatment_options.immediate_safety : [],
      immediate: Array.isArray(rep.immediate_actions) ? rep.immediate_actions : [],
      prohibited: Array.isArray(rep.prohibited_actions) ? rep.prohibited_actions : [],
      normative: Array.isArray(rep.normative_references) ? rep.normative_references : []
    }
  },

  _isDegraded(report) {
    // 旧 schema 或缺关键字段：缺少 hazard_type/risk_assessment/summary 等核心键，
    // 或出现旧 schema 标记键（hazard_candidates/emergency_screening 等 W5 标记 degraded）
    if (!report) return true
    if (report.schema_version === '2.0.0') return true
    const legacyKeys = ['hazard_candidates', 'emergency_screening', 'cost_estimate']
    for (const k of legacyKeys) {
      if (report[k]) return true
    }
    const required = ['hazard_type', 'risk_assessment', 'summary']
    for (const k of required) {
      if (!report[k]) return true
    }
    return false
  },

  _loadRefs() {
    const self = this
    return api.getImageRefs(this.taskId).then((r) => {
      if (self._unloaded) return   // 评审 #8：迟到响应丢弃
      const refs = (r && r.refs) || []
      // W6 验收 #2：_buildChainRefs 返回值必须 setData 回写——此前返回值被丢弃，
      // data.chainRefs 永远停留在 onShow 用空 refs 构建的全空串映射，有 image_refs
      // 也永不渲染缩略图。
      self.setData({
        refs: Array.isArray(refs) ? refs : [],
        chainRefs: self._buildChainRefs(self.data.vm ? self.data.vm.causeChain : [],
                                        Array.isArray(refs) ? refs : [])
      })
    })
  },

  // 评审 #12：refs 就绪后把 cause_chain 各条 source_ids → ref URL 预映射写 data
  // （wxml 直接读 chainRefs[cidx][sidx]，不再行内 refs[idx % refs.length]——评审 #1）
  _buildChainRefs(chain, refs) {
    const list = Array.isArray(chain) ? chain : []
    const rfs = Array.isArray(refs) ? refs : []
    return list.map(function (it, cidx) {
      const ids = (it && it.source_ids) || []
      return ids.map(function () {
        if (rfs.length === 0) return ''
        const ref = rfs[cidx % rfs.length]
        // 云版 getImageRefs 返回项已带 url（已签名的云存储下载地址），直接用即可
        return ref ? (ref.url || '') : ''
      })
    })
  },

  _flatten(summary, report) {
    // 按"适合直接复制粘贴"的格式拼接纯文本
    const lines = []
    lines.push('===== 现场影像智能辅助初判报告 =====')
    lines.push('说明：本报告仅供现场辅助初判参考，不替代专业鉴定。')
    lines.push('')
    if (this.data.degraded) {
      lines.push('[兼容模式] 检测到旧 schema 报告，部分字段以降级占位展示。')
      lines.push('')
    }
    const ht = summary.hazard_type || {}
    if (ht.primary) {
      lines.push('【主要类型】' + ht.primary)
      if (ht.confidence) lines.push('【置信度】' + ht.confidence)
      if (ht.alternatives && ht.alternatives.length) lines.push('【备选】' + ht.alternatives.join('、'))
    } else { lines.push('【主要类型】—') }
    const ra = summary.risk_assessment || {}
    if (ra.urgency_level) lines.push('【紧急程度】' + ra.urgency_level)
    if (ra.overall_risk) lines.push('【综合风险】' + (ra.overall_risk.level || ra.overall_risk))
    const sm = summary.summary || ''
    lines.push('')
    lines.push('【概述】' + (sm || '—'))
    const gn = report.geological_narrative || ''
    if (gn) {
      lines.push('')
      lines.push('【专业描述】')
      lines.push(gn)
    }
    return lines.join('\n')
  },

  onToggleL3() {
    this.setData({ l3Expanded: !this.data.l3Expanded })
  },

  // 图号渲染：data.chainRefs[c][i] 已在 onShow + _loadRefs 后由 _buildChainRefs 预映射
  // （评审 #12：wxml 行内不再重算，避免 #1 索引覆盖类回归）。保留 _refImage 薄壳兼容
  // 旧链式调用——内部按已加载 refs 取模返回。
  _refImage(idx) {
    const refs = this.data.refs || []
    if (refs.length === 0) return null
    return refs[idx % refs.length]
  },

  onCopyAll() {
    wx.setClipboardData({
      data: this.data.flattenText,
      success: () => wx.showToast({ title: '已复制全部文本', icon: 'success' })
    })
  },

  onViewDetail() { wx.showToast({ title: '该模块将在后续版本开放', icon: 'none' }) },

  onAgain() { wx.navigateBack({ delta: 1 }) }
})