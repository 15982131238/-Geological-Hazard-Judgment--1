// _w6_js_runner.js - W6 评审 #19/#22：小程序页面函数级回归 runner（Node ≥18，零依赖）
// 由 12_tests/professional/test_minipapp_boundaries.py 以 subprocess 调用；
// stdout 输出 JSON {ok, checks}；任一 check 失败 → ok:false（pytest 断言失败明细）。
// 覆盖：_isDegraded 5 分支 / _refImage 2 分支 / 401 once-gate / recognize 超时真抛。
'use strict'
const path = require('path')

const ROOT = path.resolve(__dirname, '..', '..')
const checks = {}
function fail(msg) {
  process.stdout.write(JSON.stringify({ ok: false, error: msg, checks: checks }))
  process.exit(1)
}

// ====== wx / Page / getApp mocks ======
const storage = Object.create(null)
const navCalls = []
const modalCalls = []
let toastLog = []          // 评审 W6#30：toast 文案留痕（断言「不弹噪音提示」/中文错误提示）
let reLaunchCount = 0
let lastReLaunchUrl = ''
let requestBehavior = null   // (options) => void（success/fail 回调由用例决定）
const wxMock = {
  getStorageSync: (k) => (k in storage ? storage[k] : ''),
  setStorageSync: (k, v) => { storage[k] = v },
  removeStorageSync: (k) => { delete storage[k] },
  reLaunch: (o) => { reLaunchCount++; lastReLaunchUrl = (o && o.url) || '' },
  showToast: (o) => { toastLog.push((o && o.title) || '') },
  showLoading: () => {}, hideLoading: () => {},
  showModal: (o) => { modalCalls.push(o || {}) },
  navigateTo: (o) => { navCalls.push((o && o.url) || '') },
  navigateBack: () => { navCalls.push('back') },
  redirectTo: (o) => { navCalls.push((o && o.url) || '') },
  setClipboardData: () => {}, showActionSheet: () => {},
  getStorageInfoSync: () => ({ keys: Object.keys(storage) }),
  // W5：地图/定位/选点相关 API（页面 onLoad 会调用 locate()）
  getLocation: (o) => { if (o && o.success) o.success({ latitude: 30.5, longitude: 103.5 }) },
  openSetting: (o) => { if (o && o.success) o.success({ authSetting: { 'scope.userLocation': true } }) },
  createMapContext: () => ({
    getCenterLocation: (o) => { if (o && o.success) o.success({ latitude: 30.6, longitude: 103.6 }) },
    moveToLocation: () => {}
  }),
  chooseImage: (o) => { if (o && o.success) o.success({ tempFilePaths: ['/tmp/new.jpg'] }) },
  request: (o) => { if (requestBehavior) requestBehavior(o) },
  uploadFile: (o) => { if (requestBehavior) requestBehavior(o) }
}
global.wx = wxMock
const appMock = { globalData: {} }
global.getApp = () => appMock
global.getCurrentPages = () => [{ route: 'pages/result/result' }]
const pageCfgs = []
global.Page = (cfg) => {
  // 真机框架语义：cfg.data 为初始 data；setData 合并进 data
  cfg.setData = (o) => Object.assign(cfg.data, o || {})
  pageCfgs.push(cfg)
}

// ====== 1) result.js _isDegraded 5 分支（真调用） ======
require(path.join(ROOT, 'minipapp', 'pages', 'result', 'result.js'))
let pageCfg = pageCfgs[0]
if (!pageCfg) fail('Page config not captured from result.js')
const isDeg = (rep) => pageCfg._isDegraded.call({ data: {} }, rep)
checks.isDegraded_missing = isDeg(null) === true
checks.isDegraded_schema2 = isDeg({ schema_version: '2.0.0', hazard_type: {}, risk_assessment: {}, summary: 'x' }) === true
checks.isDegraded_legacy = isDeg({ hazard_candidates: [], hazard_type: {}, risk_assessment: {}, summary: 'x' }) === true
checks.isDegraded_missing_core = isDeg({}) === true
checks.isDegraded_fresh = isDeg({ hazard_type: {}, risk_assessment: {}, summary: 'x' }) === false

// ====== 2) _refImage 2 分支（真调用） ======
checks.refImage_empty = pageCfg._refImage.call({ data: { refs: [] } }, 0) === null
const ctx2 = { data: { refs: [{ upload_dir: 'up_a', stored_as: 'f.jpg' },
                               { upload_dir: 'up_b', stored_as: 'g.jpg' }] } }
checks.refImage_mod = (pageCfg._refImage.call(ctx2, 3) || {}).upload_dir === 'up_b'  // 3%2=1

// ====== 3) 401 once-gate（真调用 api.request 两次 401 → reLaunch 恰 1 次） ======
const api = require(path.join(ROOT, 'minipapp', 'utils', 'api.js'))
storage['token'] = 'tok'
requestBehavior = (o) => { setTimeout(() => o.success && o.success({ statusCode: 401, data: {} }), 0) }
const p1 = api.request('/api/v2/x').catch(() => 'rej1')
const p2 = api.request('/api/v2/y').catch(() => 'rej2')
Promise.all([p1, p2]).then(() => {
  checks.onceGate_reLaunch = reLaunchCount === 1
  checks.onceGate_url = lastReLaunchUrl === '/pages/login/login'
  checks.onceGate_tokenCleared = !('token' in storage)
  runChainRefsBehavior()
}).catch((e) => fail('401 once-gate case failed: ' + (e && e.message)))

// ====== 4) chainRefs 行为用例（W6 验收 #2：_loadRefs 后 data.chainRefs 必须回写
// '/api/v2/uploads/' 前缀 URL——此前返回值被丢弃、缩略图永不渲染） ======
function runChainRefsBehavior() {
  const fresh = {
    hazard_type: { primary: '崩塌', confidence: 0.9 },
    risk_assessment: { urgency_level: 'E2', overall_risk: 'high' },
    summary: '该段公路内侧岩质陡坡存在危岩落石隐患。',
    cause_chain: [
      { stage: '失稳机制', statement: '节理切割', source_ids: ['IMG-001'] },
      { stage: '当前活动迹象', statement: '掉块', source_ids: ['IMG-002', 'IMG-003'] }
    ]
  }
  appMock.globalData.result = { taskId: 'ts_chainrefs', report: fresh }
  // 先喂 vm（onShow 会调 _loadRefs；此时 image-refs mock 尚未配置→refs 空）
  requestBehavior = (o) => {
    const url = String(o.url || '')
    if (url.indexOf('/image-refs') >= 0) {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: {
        task_id: 'ts_chainrefs',
        refs: [{ upload_dir: 'up_r1', stored_as: 'a1.jpg' },
               { upload_dir: 'up_r2', stored_as: 'a2.jpg' },
               { upload_dir: 'up_r3', stored_as: 'a3.jpg' }]
      } }), 0)
    } else {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: {} }), 0)
    }
  }
  try {
    pageCfg._unloaded = false
    pageCfg.onShow.call(pageCfg)
  } catch (e) {
    fail('result onShow threw: ' + (e && e.message))
  }
  setTimeout(() => {
    const cr = pageCfg.data.chainRefs || []
    const flat = []
    cr.forEach((row) => (row || []).forEach((u) => flat.push(u)))
    checks.chainRefs_populated = flat.length >= 3 &&
      flat.every((u) => typeof u === 'string' && u.indexOf('/api/v2/uploads/') === 0)
    // 任意 (cidx,sidx) 均有 URL（验收 #2 的「有 image_refs→缩略图渲染」成立）
    checks.chainRefs_covers_source_ids = !!(cr.length === 2 &&
      (cr[0] || []).length === 1 && (cr[1] || []).length === 2 &&
      cr[0][0] && cr[1][0] && cr[1][1])
    runProjectDetailRole()
  }, 30)
}

// ====== 5) project-detail my_role 取值（W6 验收 #3：my_role 在响应体顶层） ======
function runProjectDetailRole() {
  require(path.join(ROOT, 'minipapp', 'pages', 'project-detail', 'project-detail.js'))
  const pd = pageCfgs[1]
  if (!pd) fail('Page config not captured from project-detail.js')
  requestBehavior = (o) => {
    const url = String(o.url || '')
    if (url.indexOf('/tasks') >= 0) {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { total: 0, tasks: [] } }), 0)
    } else {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: {
        project: { id: 7, name: 'P7', owner_id: 1 },
        my_role: 'owner',
        members: [{ user_id: 1, username: 'u1', role: 'owner' }]
      } }), 0)
    }
  }
  try {
    // W5 评审 #4/#26：② 的取数入口改为 onShow（onLoad 只做校验/缓存预渲染/定位）
    pd.data = {}
    pd.onLoad.call(pd, { id: '7' })
    pd.onShow.call(pd)
  } catch (e) {
    fail('project-detail onLoad/onShow threw: ' + (e && e.message))
  }
  setTimeout(() => {
    // 评审 W6#9：② 不再派生 canInvite（死状态已删）；my_role 仍读响应顶层
    checks.pdRole_topLevel = pd.data.myRole === 'owner' && !('canInvite' in pd.data)
    runNoAbortControllerHappyPath()
  }, 30)
}

// ====== 6) 无 AbortController 全局时 recognize 仍可完成（W6 验收 #1：真机无 polyfill，
// 裸 new AbortController 会 ReferenceError——vm 沙箱删该全局复现真机） ======
function runNoAbortControllerHappyPath() {
  const hadAC = typeof global.AbortController !== 'undefined'
  const savedAC = global.AbortController
  global.AbortController = undefined   // typeof → 'undefined'，走 fallback 分支
  const realSetTimeout = global.setTimeout
  global.setTimeout = (cb) => realSetTimeout(cb, 0)
  requestBehavior = (o) => {
    const url = String(o.url || '')
    if (url.indexOf('/api/v2/uploads') >= 0) {
      setTimeout(() => o.success && o.success({
        statusCode: 200, data: JSON.stringify({ saved: [{ image_hash: 'cd'.repeat(32) }] })
      }), 0)
    } else if (url.indexOf('/analysis-tasks') >= 0 && url.endsWith('analysis-tasks')) {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { task_id: 'ts_ok', status: 'QUEUED' } }), 0)
    } else if (url.indexOf('/professional-report') >= 0) {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { hazard_type: { primary: '崩塌' }, risk_assessment: {}, summary: 'ok' } }), 0)
    } else {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { task_id: 'ts_ok', status: 'COMPLETED' } }), 0)
    }
  }
  storage['token'] = 'tok'
  api.recognize('/tmp/img2.jpg', '描述').then((res) => {
    global.setTimeout = realSetTimeout
    if (hadAC) global.AbortController = savedAC
    checks.noAC_recognize_ok = !!(res && res.taskId === 'ts_ok' && res.report &&
                                  res.report.hazard_type.primary === '崩塌')
    runRecognizeTimeout()   // 链尾：超时分支用例（其 catch 输出汇总 JSON）
  }).catch((e) => {
    global.setTimeout = realSetTimeout
    if (hadAC) global.AbortController = savedAC
    fail('no-AbortController recognize should resolve, got: ' + (e && e.message))
  })
}

// ====== 7) recognize 超时分支（真调用：轮询永不终态 → throw err.timeout===true；
// 评审 #22：把 throw 改成 return {timeout:true} 的回归在此被抓住） ======
function runRecognizeTimeout() {
  const realSetTimeout = global.setTimeout
  global.setTimeout = (cb) => realSetTimeout(cb, 0)   // 加速 60×3s 轮询
  requestBehavior = (o) => {
    const url = String(o.url || '')
    if (url.indexOf('/api/v2/uploads') >= 0) {
      setTimeout(() => o.success && o.success({
        statusCode: 200, data: JSON.stringify({ saved: [{ image_hash: 'ab'.repeat(32) }] })
      }), 0)
    } else if (url.indexOf('/analysis-tasks') >= 0 && url.endsWith('analysis-tasks')) {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { task_id: 'ts_poll', status: 'QUEUED' } }), 0)
    } else if (url.indexOf('/professional-report') >= 0) {
      setTimeout(() => o.fail && o.fail({ errMsg: 'should not reach' }), 0)
    } else {
      // 轮询 GET /analysis-tasks/{id}：恒非终态
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { task_id: 'ts_poll', status: 'ANALYZING' } }), 0)
    }
  }
  storage['token'] = 'tok'
  api.recognize('/tmp/img.jpg', '描述').then(() => {
    global.setTimeout = realSetTimeout
    fail('recognize 应超时 throw，而非 resolve')
  }).catch((e) => {
    global.setTimeout = realSetTimeout
    checks.recognizeTimeout_thrown = !!(e && e.timeout === true)
    checks.recognizeTimeout_msg = /超时|重试/.test((e && e.message) || '')
    runW5Checks()
  })

// ====== 4) W5 新增：等级取色 6 分支 / 地图重试退避 / 点位缓存优先 / can_manage / ⑤ 页面层重试 ======
// ====== 5) W5 评审修复项（#1/#2/#4/#5/#6/#30 + 静态断言点的函数级补强） ======
function runW5ReviewChecks(api, levels, capCfg, pdCfg, recCfg) {
  // #1（high）：离开页面后「失败自动重试」不得再触发（否则会新建一条用户未发起的记录）
  const realCreate2 = api.createTaskWithPoint
  let calls2 = 0
  api.createTaskWithPoint = () => { calls2++; return Promise.reject(new Error('boom')) }
  const capCtx2 = {
    data: { imagePath: '/tmp/a.jpg', description: 'd', tags: [], pointId: 9, code: 'X-1',
            analyzing: false, error: '' },
    pid: 5, _attempt: 0, _stageIdx: 0, _unloaded: false, _retryTimer: null, _stageTimer: null,
    setData(o) { Object.assign(this.data, o) }, onStageTick() {},
    _run: capCfg._run, onUnload: capCfg.onUnload
  }
  capCfg.onRecognize.call(capCtx2)
  global.setTimeout(() => {
    checks.captureRetry_afterUnload_cancelled = calls2 === 1   // unload 后未再起链路
    // 对照：不 unload 时重试确实会发生（保证上面的断言不是「重试根本没实现」的假绿）
    let calls3 = 0
    api.createTaskWithPoint = () => { calls3++; return Promise.reject(new Error('boom')) }
    const capCtx3 = {
      data: { imagePath: '/tmp/a.jpg', description: 'd', tags: [], pointId: 9, code: 'X-1',
              analyzing: false, error: '' },
      pid: 5, _attempt: 0, _stageIdx: 0, _unloaded: false, _retryTimer: null, _stageTimer: null,
      setData(o) { Object.assign(this.data, o) }, onStageTick() {},
      _run: capCfg._run, onUnload: capCfg.onUnload
    }
    capCfg.onRecognize.call(capCtx3)
    global.setTimeout(() => {
      checks.captureRetry_control_retries = calls3 === 2
      api.createTaskWithPoint = realCreate2
      runW5MoreChecks(api, levels, capCfg, pdCfg, recCfg)
    }, 1600)
  }, 1700)

  // #1 附带：onUnload 后 _retryTimer 必须被清（句柄为 null 且页面标记 _unloaded）
  capCfg.onUnload.call(capCtx2)
  checks.capture_retryTimer_cleared = capCtx2._retryTimer === null && capCtx2._unloaded === true
}

function runW5MoreChecks(api, levels, capCfg, pdCfg, recCfg) {
  // #5/#22/#27：标签「常用建议」= 本机最近使用真正落盘并回读（≤6 个、最近在前）
  const tagCtx = {
    data: { tags: [], recentTags: [], tagInput: '坡脚' },
    setData(o) { Object.assign(this.data, o) },
    _tagStorageKey: capCfg._tagStorageKey, _loadRecentTags: capCfg._loadRecentTags,
    _rememberTag: capCfg._rememberTag, onAddTag: capCfg.onAddTag
  }
  storage['user'] = { id: 77 }
  tagCtx.onAddTag.call(tagCtx)
  const stored = storage['recent_tags_77'] || []
  checks.recentTags_written_and_suggested =
    stored.length === 1 && stored[0] === '坡脚' && tagCtx.data.recentTags[0] === '坡脚'
  for (let i = 0; i < 8; i++) {
    tagCtx.data.tagInput = 'T' + i
    tagCtx.onAddTag.call(tagCtx)
  }
  const six = storage['recent_tags_77'] || []
  checks.recentTags_capped_six = six.length === 6 && six[0] === 'T7'
  delete storage['user']

  // #30：废弃点位不得继续判别（records.onContinue 直接挡回，不发导航）
  const beforeNav = navCalls.length
  const recCtxAb = {
    data: { pointStatus: 'abandoned' }, pid: 5, pointId: 9,
    setData(o) { Object.assign(this.data, o) }, onContinue: recCfg.onContinue
  }
  recCfg.onContinue.call(recCtxAb)
  checks.recordsAbandonedBlocksContinue = navCalls.length === beforeNav
  const recCtxOk = { data: { pointStatus: 'active' }, pid: 5, pointId: 9, code: 'X-1' }
  recCfg.onContinue.call(recCtxOk)
  checks.recordsActiveAllowsContinue = navCalls.length === beforeNav + 1

  // #4/#26：② 补 onShow 刷新（返回地图即见最新点位/等级色）
  let loads = 0
  const pdCtxShow = {
    pid: 5, data: { noLocation: false },
    load() { loads++ }, locate() { loads += 100 }, setData(o) { Object.assign(this.data, o) }
  }
  pdCfg.onShow.call(pdCtxShow)
  checks.mapOnShow_refresh = loads === 1
  const pdCtxShow2 = {
    pid: 5, data: { noLocation: true }, load() { loads++ }, locate() { loads += 100 },
    setData(o) { Object.assign(this.data, o) }
  }
  pdCfg.onShow.call(pdCtxShow2)
  checks.mapOnShow_relocates_when_denied = loads === 102   // load 1 次 + locate 记 100

  // #2：地图重试改为 wx:if 重建（断言 mapVisible 真被翻转 + 重建后重渲染缓存）
  const pdCtxMap = {
    data: { mapVisible: true }, _mapRetry: 0, pid: 5,
    setData(o, cb) { Object.assign(this.data, o); if (cb) cb() },
    _renderCachedPoints() { this._reRendered = true }
  }
  const seq = []
  const realSetTimeoutX = global.setTimeout
  global.setTimeout = (fn) => { seq.push('schedule'); fn(); return 0 }
  pdCfg.onMapError.call(pdCtxMap)
  global.setTimeout = realSetTimeoutX
  checks.mapRetry_rebuildsComponent =
    pdCtxMap.data.mapVisible === true && pdCtxMap._reRendered === true && seq.length === 1

  // #5/#24：点位缓存键按用户隔离（points_<uid>_<pid>）
  storage['user'] = { id: 42 }
  checks.mapCacheKey_userScoped = pdCfg._cacheKey.call({ pid: 5 }) === 'points_42_5'
  delete storage['user']
  checks.mapCacheKey_anonymous = pdCfg._cacheKey.call({ pid: 5 }) === 'points_0_5'

  // #20 函数级：② 定位被拒 → openSetting 引导可重试（真调 locate 的失败分支）
  const realGetLocation = wxMock.getLocation
  const realOpenSetting = wxMock.openSetting
  const modalBefore = modalCalls.length
  let openedSetting = 0
  wxMock.openSetting = (o) => {
    openedSetting++
    if (o && o.success) o.success({ authSetting: { 'scope.userLocation': true } })
  }
  wxMock.getLocation = (o) => { if (o && o.fail) o.fail({ errMsg: 'auth deny' }) }
  const pdCtxLoc = {
    data: { noLocation: false }, setData(o) { Object.assign(this.data, o) },
    locate: pdCfg.locate   // openSetting 成功后页面会自调 locate 复检（真机上重试路径）
  }
  pdCfg.locate.call(pdCtxLoc)
  const guided = modalCalls.length === modalBefore + 1 &&
    /定位|设置/.test(modalCalls[modalCalls.length - 1].title || '')
  modalCalls[modalCalls.length - 1].success({ confirm: true })
  wxMock.getLocation = realGetLocation
  wxMock.openSetting = realOpenSetting
  checks.locateDenied_guidesOpenSetting = guided && openedSetting === 1 &&
    pdCtxLoc.data.noLocation === true

  // #20 函数级：⑥ canEdit —— 判别人本人 true / 非判别人 false（真调 result._loadRecord）
  const resCfg = pageCfgs.find((c) => c && typeof c._loadRecord === 'function')
  if (!resCfg) fail('result.js Page 配置未捕获（_loadRecord 缺失）')
  const realGetRecord = api.getRecord
  const mkResCtx = () => ({
    taskId: 'ts_x', data: { vm: {}, record: null, recordTags: [], canEdit: false,
                            canEditKnown: false, ownerLine: '', metaError: '' },
    setData(o) { Object.assign(this.data, o) }, _unloaded: false,
    _localUid: resCfg._localUid, _loadRecord: resCfg._loadRecord
  })
  storage['user'] = { id: 5 }
  api.getRecord = () => Promise.resolve({
    task_id: 'ts_x', owner_uid: 5, owner_name: '张三', created_at: '2026-09-28T10:12:00+0800',
    point: { id: 9, code: '马边-09', status: 'active' },
    record: { tags: ['坡脚'], urgency: 'E3', hazard: '危岩', description: '破碎',
              cause_summary: '节理发育', plan_summary: '设置警戒', cost_digest: '5~8万' }
  })
  // 作者本人（storage.user.id == owner_uid）——storage 必须在回调读完之后再改
  const resCtx = mkResCtx()
  resCfg._loadRecord.call(resCtx)
  global.setTimeout(() => {
    checks.canEdit_author_true = resCtx.data.canEdit === true &&
      resCtx.data.canEditKnown === true
    checks.result_record_overlay_applied =
      resCtx.data.vm.urgency === 'E3' && resCtx.data.vm.primary === '危岩' &&
      resCtx.data.vm.narrative === '破碎' && resCtx.data.vm.causeText === '节理发育' &&
      resCtx.data.vm.planText === '设置警戒' && resCtx.data.vm.costText === '5~8万'
    // 非判别人（storage.user.id != owner_uid）
    storage['user'] = { id: 6 }
    const resCtx2 = mkResCtx()
    resCfg._loadRecord.call(resCtx2)
    global.setTimeout(() => {
      checks.canEdit_nonAuthor_false = resCtx2.data.canEdit === false &&
        resCtx2.data.canEditKnown === true
      // #6：拉取失败 → canEditKnown=false（渲染重试入口而非「仅判别人可修改」否定态）
      api.getRecord = () => Promise.reject(new Error('net down'))
      const resCtx3 = mkResCtx()
      resCfg._loadRecord.call(resCtx3)
      global.setTimeout(() => {
        checks.result_meta_error_visible = resCtx3.data.canEditKnown === false &&
          !!resCtx3.data.metaError && resCtx3.data.canEdit === false
        api.getRecord = realGetRecord
        delete storage['user']
        // W6 收口：继续跑新增 4 屏 + 邀请通知的函数级检查（最终 write+exit 在 finishRunner）
        runW6Checks()
      }, 10)
    }, 10)
  }, 10)
}

// ====== 6) W6 收口：新增 4 屏 + 邀请通知的函数级回归 ======
function runW6Checks() {
  require(path.join(ROOT, 'minipapp', 'pages', 'projects', 'projects.js'))
  require(path.join(ROOT, 'minipapp', 'pages', 'edit', 'edit.js'))
  require(path.join(ROOT, 'minipapp', 'pages', 'export', 'export.js'))
  require(path.join(ROOT, 'minipapp', 'pages', 'members', 'members.js'))
  require(path.join(ROOT, 'minipapp', 'pages', 'invite-search', 'invite-search.js'))
  require(path.join(ROOT, 'minipapp', 'pages', 'invitations', 'invitations.js'))
  const projCfg = pageCfgs.find((c) => c && typeof c.onInvitations === 'function')
  const editCfg = pageCfgs.find((c) => c && typeof c.onSave === 'function')
  const expCfg = pageCfgs.find((c) => c && typeof c.onExport === 'function')
  const memCfg = pageCfgs.find((c) => c && typeof c.onRemove === 'function')
  // ⑩ 的唯一标识是 search()（members 页也有 onInvite，不能用 onInvite 单独判定）
  const srchCfg = pageCfgs.find((c) => c && typeof c.search === 'function'
                                       && typeof c.onInvite === 'function')
  const invCfg = pageCfgs.find((c) => c && typeof c.onAccept === 'function')
  if (!projCfg || !editCfg || !expCfg || !memCfg || !srchCfg || !invCfg) {
    fail('W6 页面 Page 配置未全部捕获')
  }

  // (1) ① 红点分支：pending total>0 才渲染红点（runner 断言 data.pendingCount）
  storage['token'] = 'tok'
  const realListMy = api.listMyInvitations
  let pendingResp = { total: 0, invitations: [] }
  api.listMyInvitations = () => Promise.resolve(pendingResp)
  api.listProjects = () => Promise.resolve({ total: 0, projects: [] })
  const projCtx = {
    data: { pendingCount: 0, projects: [], loading: false, error: '', creating: false },
    setData(o) { Object.assign(this.data, o) }, _reqId: 0,
    loadPendingBadge: projCfg.loadPendingBadge
  }
  projCtx.loadPendingBadge.call(projCtx)
  setTimeout(() => {
    checks.redDot_hidden_when_no_pending = projCtx.data.pendingCount === 0
    pendingResp = { total: 2, invitations: [] }
    projCtx.loadPendingBadge.call(projCtx)
    setTimeout(() => {
      checks.redDot_shown_when_pending = projCtx.data.pendingCount === 2
      runW6More(api, editCfg, expCfg, memCfg, srchCfg, invCfg, pendingResp,
                realListMy, projCfg)
    }, 10)
  }, 10)
}

function runW6More(api, editCfg, expCfg, memCfg, srchCfg, invCfg, pendingResp,
                   realListMy, projCfg) {
  // (2) ⑦ 修改页：非判别人 → 提示 + 返回（不进入表单）；判别人 → 表单回填
  const realGetRecord = api.getRecord
  const navBefore = navCalls.length
  const modalBefore = modalCalls.length
  const editCtx = {
    data: { ready: false, tags: [], levelIndex: 3, hazard: '', description: '',
            causeSummary: '', planSummary: '', costDigest: '' },
    taskId: 'ts_w6', pid: 5, setData(o) { Object.assign(this.data, o) },
    _localUid: editCfg._localUid, onLoad: editCfg.onLoad, load: editCfg.load,
    onSave: editCfg.onSave, _pickedLevel: editCfg._pickedLevel
  }
  storage['user'] = { id: 9 }
  api.getRecord = () => Promise.resolve({
    task_id: 'ts_w6', owner_uid: 7, owner_name: '别人', created_at: '2026-09-28T10:00:00+0800',
    record: { tags: ['坡脚'], urgency: 'E3', hazard: '危岩', description: 'd',
              cause_summary: 'c', plan_summary: 'p', cost_digest: '5~8万' }
  })
  editCfg.onLoad.call(editCtx, { task_id: 'ts_w6' })
  setTimeout(() => {
    // 非本人：先弹「不可修改」，用户确认后才返回（模拟确认回调）
    const blockedModal = modalCalls[modalCalls.length - 1]
    const blocked = editCtx.data.ready === false && modalCalls.length === modalBefore + 1 &&
      /不可修改|仅判别人/.test(JSON.stringify(blockedModal))
    if (blockedModal && blockedModal.success) blockedModal.success({ confirm: true })
    checks.edit_nonAuthor_blocked = blocked && navCalls.length === navBefore + 1
    const editCtx2 = {
      data: { ready: false, tags: [], levelIndex: 3, hazard: '', description: '',
              causeSummary: '', planSummary: '', costDigest: '' },
      taskId: 'ts_w6', setData(o) { Object.assign(this.data, o) },
      _localUid: editCfg._localUid, load: editCfg.load,
      onSave: editCfg.onSave, _pickedLevel: editCfg._pickedLevel
    }
    storage['user'] = { id: 7 }
    api.getRecord = () => Promise.resolve({
      task_id: 'ts_w6', owner_uid: 7, owner_name: '本人', created_at: '2026-09-28T10:00:00+0800',
      record: { tags: ['坡脚'], urgency: 'E3', hazard: '危岩', description: 'd',
                cause_summary: 'c', plan_summary: 'p', cost_digest: '5~8万' }
    })
    editCfg.onLoad.call(editCtx2, { task_id: 'ts_w6' })
    setTimeout(() => {
      checks.edit_author_form_filled = editCtx2.data.ready === true &&
        editCtx2.data.tags[0] === '坡脚' && editCtx2.data.levelIndex === 3 &&
        editCtx2.data.levelOffset === 0 && editCtx2.data.levelOptions.length === 5 &&
        editCtx2.data.hazard === '危岩' && editCtx2.data.costDigest === '5~8万'
      // 保存 → PATCH 仅发送白名单字段（不含 owner_uid/created_at）
      let savedBody = null
      const realPatch = api.patchRecord
      api.patchRecord = (tid, body) => { savedBody = body; return Promise.resolve({}) }
      editCfg.onSave.call(editCtx2)
      api.patchRecord = realPatch
      checks.edit_save_whitelist_only = !!savedBody &&
        Object.keys(savedBody).sort().join(',') ===
          'cause_summary,cost_digest,description,hazard,plan_summary,tags,urgency' &&
        savedBody.urgency === 'E3' && !('owner_uid' in savedBody) && !('created_at' in savedBody)
      // (2b) 评审 W6#1/#20：原记录**无等级**（effective_record urgency=''）→ picker 首位
      // 渲染「未判别」占位，保存体不得把它静默写成 E0；真调 api.patchRecord 断言线上载荷
      // 里没有 urgency 键（后端语义：不提交 = 不改等级，app_v2.py:631-632）
      const editCtx3 = {
        data: { ready: false, tags: [], levelIndex: 0, levelOffset: 0, levelOptions: [],
                hazard: '', description: '', causeSummary: '', planSummary: '', costDigest: '',
                loadError: '' },
        taskId: 'ts_w6u', setData(o) { Object.assign(this.data, o) },
        _localUid: editCfg._localUid, load: editCfg.load, _pickedLevel: editCfg._pickedLevel,
        onSave: editCfg.onSave
      }
      storage['user'] = { id: 8 }
      api.getRecord = () => Promise.resolve({
        task_id: 'ts_w6u', owner_uid: 8, owner_name: '本人',
        record: { tags: [], urgency: '', hazard: '', description: '旧', cause_summary: '',
                  plan_summary: '', cost_digest: '' }
      })
      editCfg.onLoad.call(editCtx3, { task_id: 'ts_w6u' })
      setTimeout(() => {
        checks.edit_unknown_urgency_placeholder =
          editCtx3.data.levelIndex === 0 && editCtx3.data.levelOffset === 1 &&
          editCtx3.data.levelOptions[0] === '未判别' && editCtx3.data.levelOptions.length === 6
        let savedBody3 = null
        const realPatch3 = api.patchRecord
        api.patchRecord = (tid, body) => { savedBody3 = body; return Promise.resolve({}) }
        editCfg.onSave.call(editCtx3)
        api.patchRecord = realPatch3
        checks.edit_unknown_urgency_omitted =
          !!savedBody3 && ('urgency' in savedBody3) && savedBody3.urgency === undefined
        // 线上载荷：api.patchRecord 剔除 undefined 键 → PATCH body 无 urgency
        let wire = null
        requestBehavior = (o) => {
          wire = o && o.data
          setTimeout(() => o.success && o.success({ statusCode: 200, data: { changed: true } }), 0)
        }
        api.patchRecord('ts_w6u', { tags: [], urgency: undefined, description: '旧' })
        setTimeout(() => {
          checks.edit_unknown_urgency_not_in_wire =
            !!wire && !('urgency' in wire) && wire.description === '旧'
          storage['user'] = { id: 7 }
          api.getRecord = realGetRecord
          runW6More2(api, expCfg, memCfg, srchCfg, invCfg, pendingResp, realListMy, projCfg)
        }, 10)
      }, 10)
    }, 10)
  }, 10)
}

function runW6More2(api, expCfg, memCfg, srchCfg, invCfg, pendingResp, realListMy, projCfg) {
  // (3) ⑧ 导出页：筛选参数拼装（列表与导出同源）+ 下载失败提示
  const expCtx = {
    data: { points: [{ id: 0, label: '全部' }, { id: 7, label: '马边-07' }], pointIndex: 1,
            owners: [{ id: 0, label: '全部' }, { id: 3, label: '张三' }], ownerIndex: 1,
            tags: ['全部', '坡脚'], tagIndex: 1, dateFrom: '2026-09-01', dateTo: '2026-09-30',
            total: 0, exporting: false },
    pid: 5, setData(o) { Object.assign(this.data, o) },
    params: expCfg.params, loadCount: expCfg.loadCount, onExport: expCfg.onExport
  }
  const q = expCtx.params.call(expCtx)
  checks.export_filter_params =
    q.point_id === 7 && q.owner_uid === 3 && q.tag === '坡脚' &&
    q.date_from === '2026-09-01' && q.date_to === '2026-09-30'
  checks.export_url_has_query =
    api.exportUrl(5, q).indexOf('/records/export.xlsx?point_id=7') >= 0 &&
    api.exportUrl(5, q).indexOf('tag=%E5%9D%A1%E8%84%9A') >= 0
  // 空筛选 → 不带查询串
  expCtx.data.points[1] = { id: 0, label: '全部' }
  expCtx.data.owners[1] = { id: 0, label: '全部' }
  expCtx.data.tags[1] = '全部'
  expCtx.data.tagIndex = 0
  expCtx.data.dateFrom = ''; expCtx.data.dateTo = ''
  checks.export_params_empty_when_all = Object.keys(expCtx.params.call(expCtx)).length === 0

  // 下载失败 → 弹窗提示（不静默）；成功 → openDocument(fileType xlsx, showMenu)
  const realDownload = wxMock.downloadFile
  const realOpen = wxMock.openDocument
  const modalBefore = modalCalls.length
  let opened = null
  wxMock.downloadFile = (o) => { if (o && o.fail) o.fail({ errMsg: 'downloadFile:fail timeout' }) }
  wxMock.openDocument = (o) => { opened = o; if (o && o.success) o.success({}) }
  expCfg.onExport.call(expCtx)
  checks.export_download_fail_toasts = modalCalls.length === modalBefore + 1 &&
    /导出失败|重试/.test(JSON.stringify(modalCalls[modalCalls.length - 1]))
  wxMock.downloadFile = (o) => {
    if (o && o.success) o.success({ statusCode: 200, tempFilePath: '/tmp/x.xlsx' })
  }
  expCfg.onExport.call(expCtx)
  checks.export_open_document_xlsx = !!opened && opened.fileType === 'xlsx' &&
    opened.showMenu === true && opened.filePath === '/tmp/x.xlsx'
  // 下载请求带 Bearer 头（后端 W3 导出面需鉴权）
  let dlHeader = null
  wxMock.downloadFile = (o) => { dlHeader = o && o.header; if (o && o.success) o.success({ statusCode: 200, tempFilePath: '/tmp/x.xlsx' }) }
  expCfg.onExport.call(expCtx)
  checks.export_download_uses_bearer = !!dlHeader && /^Bearer /.test(dlHeader.Authorization || '')
  wxMock.downloadFile = realDownload
  wxMock.openDocument = realOpen

  // (3b) 评审 W6#3/#24：本月/近7天以**服务端** server_today 为基准（设备时钟不参与）；
  // 拿到基准前 timeReady=false（下拉禁用），拿到后按它重算并补一次计数
  const realListRecords = api.listRecords
  const expCtx2 = {
    data: { points: [{ id: 0, label: '全部' }], pointIndex: 0,
            owners: [{ id: 0, label: '全部' }], ownerIndex: 0,
            tags: ['全部'], tagIndex: 0, timeOptions: ['全部', '本月', '近7天', '自定义'],
            timeIndex: 1, timeReady: false, serverToday: '', customHint: '',
            dateFrom: '', dateTo: '', total: 0, loading: false, error: '',
            optionsError: '', exporting: false },
    pid: 5, setData(o) { Object.assign(this.data, o) },
    _shiftDays: expCfg._shiftDays, _timeRange: expCfg._timeRange, params: expCfg.params,
    loadCount: expCfg.loadCount, onTimeChange: expCfg.onTimeChange, onExport: expCfg.onExport,
    loadOptions: expCfg.loadOptions
  }
  let countCalls = 0
  api.listRecords = () => { countCalls++; return Promise.resolve({ total: 3, server_today: '2026-09-29' }) }
  expCfg.loadCount.call(expCtx2)
  setTimeout(() => {
    checks.export_server_today_sets_month =
      expCtx2.data.serverToday === '2026-09-29' && expCtx2.data.dateFrom === '2026-09-01' &&
      expCtx2.data.dateTo === '2026-09-29' && expCtx2.data.timeReady === true &&
      countCalls === 2   // 首次计数 + 基准到达后按「本月」补一次
    checks.export_time_range_from_server_day =
      expCfg._timeRange.call(expCtx2, 2, '2026-09-29').date_from === '2026-09-23'
    // 自定义：只切标签，不清空已选起止（评审 W6#4）
    expCtx2.data.dateFrom = '2026-08-01'
    expCtx2.data.dateTo = '2026-08-31'
    const before = countCalls
    expCfg.onTimeChange.call(expCtx2, { detail: { value: 3 } })
    checks.export_custom_keeps_dates =
      expCtx2.data.timeIndex === 3 && expCtx2.data.dateFrom === '2026-08-01' &&
      expCtx2.data.dateTo === '2026-08-31' && countCalls === before + 1
    // 筛选项加载失败 → optionsError（不静默吞，评审 W6#25）
    api.listPoints = () => Promise.reject(new Error('net down'))
    expCfg.loadOptions.call(expCtx2)
    setTimeout(() => {
      checks.export_options_error_visible = !!expCtx2.data.optionsError
      api.listRecords = realListRecords
      // 401 → 走 api.handleUnauthorized（与 request 同一套清 token/回登录，评审 W6#7）
      let unauth = 0
      const realHandle = api.handleUnauthorized
      api.handleUnauthorized = () => { unauth++ }
      const dl = wxMock.downloadFile
      wxMock.downloadFile = (o) => { if (o && o.success) o.success({ statusCode: 401 }) }
      expCfg.onExport.call(expCtx2)
      wxMock.downloadFile = dl
      api.handleUnauthorized = realHandle
      checks.export_401_uses_handle_unauthorized = unauth === 1 && expCtx2.data.exporting === false
      runW6More2b(api, memCfg, srchCfg, invCfg, pendingResp, realListMy, projCfg)
    }, 10)
  }, 10)
}

function runW6More2b(api, memCfg, srchCfg, invCfg, pendingResp, realListMy, projCfg) {
  // (4) ⑨ 成员页：创建者可见 [移除]/[＋邀请]（isCreator 由 my_role 派生）
  const memCtx = {
    data: { members: [], pending: [], isCreator: false },
    pid: 5, setData(o) { Object.assign(this.data, o) }
  }
  let memLoadCalls = 0
  memCtx.load = () => { memLoadCalls++; return memCfg.load.call(memCtx) }
  const realDetail = api.getProjectDetail
  const realMembers = api.listMembers
  api.getProjectDetail = () => Promise.resolve({ project: { id: 5, name: 'P' }, my_role: 'member' })
  api.listMembers = () => Promise.resolve({ members: [{ user_id: 1, role_label: '成员' }], pending: [] })
  memCfg.load.call(memCtx)
  setTimeout(() => {
    checks.members_member_not_creator = memCtx.data.isCreator === false
    api.getProjectDetail = () => Promise.resolve({ project: { id: 5, name: 'P' }, my_role: 'owner' })
    api.listMembers = () => Promise.resolve({
      members: [{ user_id: 1, role_label: '创建者' }],
      pending: [{ user_id: 2, display_name: '待接受者', invitation_id: 9 }]
    })
    memCfg.load.call(memCtx)
    setTimeout(() => {
      checks.members_owner_is_creator = memCtx.data.isCreator === true &&
        memCtx.data.pending.length === 1
      // (4b) 评审 W6#19：⑨ 移除链路**真调用**——确认 → api.removeMember(pid,uid) + load 刷新；
      // 取消 → 零请求；失败 → 中文提示（不再只靠源码字符串断言）
      const realRemove = api.removeMember
      const removed = []
      api.removeMember = (pid, uid) => { removed.push([pid, uid]); return Promise.resolve({ ok: true }) }
      const modalBase = modalCalls.length
      const loadsBefore = memLoadCalls
      memCfg.onRemove.call(memCtx, { currentTarget: { dataset: { uid: 42, name: '张三' } } })
      const rmModal = modalCalls[modalCalls.length - 1]
      checks.members_remove_confirm_modal = modalCalls.length === modalBase + 1 &&
        /移除/.test((rmModal && rmModal.title) || '')
      if (rmModal && rmModal.success) rmModal.success({ confirm: false })
      checks.members_remove_cancel_no_request = removed.length === 0
      if (rmModal && rmModal.success) rmModal.success({ confirm: true })
      setTimeout(() => {
        checks.members_remove_calls_api_and_reloads =
          removed.length === 1 && removed[0][0] === 5 && removed[0][1] === 42 &&
          memLoadCalls === loadsBefore + 1
        // 失败分支：404 → 中文文案（不把响应体 JSON 透给用户，评审 W6#23）
        const err = new Error('HTTP 404: {"detail":"not found"}')
        err.statusCode = 404
        api.removeMember = () => Promise.reject(err)
        toastLog = []
        memCfg.onRemove.call(memCtx, { currentTarget: { dataset: { uid: 43, name: '李四' } } })
        modalCalls[modalCalls.length - 1].success({ confirm: true })
        setTimeout(() => {
          checks.members_remove_error_text =
            toastLog.length === 1 && toastLog[0] === '目标不存在或你已不在该项目'
          api.removeMember = realRemove
          api.getProjectDetail = realDetail
          api.listMembers = realMembers
          runW6More3(api, srchCfg, invCfg, pendingResp, realListMy, projCfg)
        }, 10)
      }, 10)
    }, 10)
  }, 10)
}

function runW6More3(api, srchCfg, invCfg, pendingResp, realListMy, projCfg) {
  // (5) ⑩ 邀请搜索：[邀请] 仅 invitable 渲染 + 无 phone 字段 + 原文引导
  const realSearch = api.searchUsers
  api.searchUsers = () => Promise.resolve({ users: [
    { user_id: 1, display_name: '张三', username: 'u1', department: '地灾所',
      org: '地灾所', member_status: 'joined' },
    { user_id: 2, display_name: '李四', username: 'u2', department: '地灾所',
      member_status: 'invited_pending' },
    { user_id: 3, display_name: '王五', username: 'u3', department: '检测中心',
      member_status: 'invitable' }
  ] })
  const sCtx = {
    data: { q: '张', departments: ['全部', '地灾所'], deptIndex: 0, users: [], searching: false,
            searched: false, error: '', hasMore: false, deptError: '' },
    pid: 5, setData(o) { Object.assign(this.data, o) }, search: srchCfg.search,
    loadDepartments: srchCfg.loadDepartments, onDeptChange: srchCfg.onDeptChange,
    onInvite: srchCfg.onInvite
  }
  srchCfg.search.call(sCtx)
  setTimeout(() => {
    const rows = sCtx.data.users || []
    checks.search_status_and_invite_gate =
      rows.length === 3 && rows[0].canInvite === false && rows[1].canInvite === false &&
      rows[2].canInvite === true && rows[1].status_text === '待接受'
    checks.search_no_phone_field = rows.every((r) => !('phone' in r))
    const wxml = require('fs').readFileSync(
      path.join(ROOT, 'minipapp', 'pages', 'invite-search', 'invite-search.wxml'), 'utf8')
    checks.search_guidance_text =
      wxml.indexOf('确认对方已注册并通过管理员审核；否则请对方先在网页版注册') >= 0
    checks.search_no_phone_rendering = wxml.indexOf('phone') < 0
    checks.search_has_more_hint = wxml.indexOf('仅显示前 20 条') >= 0 &&
      sCtx.data.hasMore === false   // 本轮 has_more=false → 不提示（对照）
    api.searchUsers = realSearch

    // (5b) 评审 W6#2/#18/#22/#6/#23：has_more 真读入 + 429 中文文案 + 部门加载失败可见 +
    // 空关键词切部门不弹噪音 toast + [邀请] 确认/取消/冷却分支（函数级真调用）
    const realSearch2 = api.searchUsers
    api.searchUsers = () => Promise.resolve({ users: rows, has_more: true })
    srchCfg.search.call(sCtx)
    setTimeout(() => {
      checks.search_has_more_read_from_response = sCtx.data.hasMore === true
      const err429 = new Error('HTTP 429: {"detail":"search rate limit exceeded","code":"search_rate_limit"}')
      err429.statusCode = 429
      err429.code = 'search_rate_limit'
      api.searchUsers = () => Promise.reject(err429)
      srchCfg.search.call(sCtx)
      setTimeout(() => {
        checks.search_429_chinese_text =
          sCtx.data.error === '搜索过于频繁，请稍候重试' &&
          sCtx.data.error.indexOf('{') < 0 && sCtx.data.users.length === 0
        api.searchUsers = realSearch2
        const realDepts = api.listDepartments
        const errDept = new Error('HTTP 429: {"detail":"search rate limit exceeded","code":"search_rate_limit"}')
        errDept.statusCode = 429
        errDept.code = 'search_rate_limit'
        api.listDepartments = () => Promise.reject(errDept)
        srchCfg.loadDepartments.call(sCtx)
        setTimeout(() => {
          checks.search_dept_error_visible = sCtx.data.deptError === '搜索过于频繁，请稍候重试'
          api.listDepartments = () => Promise.resolve({ departments: ['地灾所'] })
          srchCfg.loadDepartments.call(sCtx)
          setTimeout(() => {
            checks.search_dept_loaded = sCtx.data.departments.length === 2 &&
              sCtx.data.deptError === ''
            api.listDepartments = realDepts
            // 空关键词切部门：只更新选项，不弹 toast（评审 W6#30）
            sCtx.data.q = ''
            toastLog = []
            srchCfg.onDeptChange.call(sCtx, { detail: { value: 1 } })
            checks.search_dept_change_without_q_no_toast =
              toastLog.length === 0 && sCtx.data.deptIndex === 1
            // [邀请] 链路：确认 → createInvitation(pid,uid) + 重搜；取消 → 零请求；冷却 → 中文
            sCtx.data.q = '张'    // 前面空 q 用例把关键词清空过，重搜需要非空
            const realCreateInv = api.createInvitation
            const invited = []
            let searchCalls = 0
            api.searchUsers = () => { searchCalls++; return Promise.resolve({ users: rows, has_more: false }) }
            api.createInvitation = (pid, uid) => { invited.push([pid, uid]); return Promise.resolve({ ok: true }) }
            const modalBase = modalCalls.length
            srchCfg.onInvite.call(sCtx, { currentTarget: { dataset: { uid: 3, name: '王五' } } })
            const invModal = modalCalls[modalCalls.length - 1]
            checks.search_invite_confirm_modal = modalCalls.length === modalBase + 1 &&
              /邀请/.test((invModal && invModal.title) || '')
            if (invModal && invModal.success) invModal.success({ confirm: false })
            checks.search_invite_cancel_no_request = invited.length === 0 && searchCalls === 0
            if (invModal && invModal.success) invModal.success({ confirm: true })
            setTimeout(() => {
              checks.search_invite_calls_api_and_researches =
                invited.length === 1 && invited[0][0] === 5 && invited[0][1] === 3 &&
                searchCalls === 1
              const errCool = new Error('HTTP 409: {"detail":"cooldown","code":"invite_cooldown"}')
              errCool.statusCode = 409
              errCool.code = 'invite_cooldown'
              api.createInvitation = () => Promise.reject(errCool)
              srchCfg.onInvite.call(sCtx, { currentTarget: { dataset: { uid: 4, name: '赵六' } } })
              modalCalls[modalCalls.length - 1].success({ confirm: true })
              setTimeout(() => {
                checks.search_invite_cooldown_text =
                  /7 天/.test(JSON.stringify(modalCalls[modalCalls.length - 1]))
                api.createInvitation = realCreateInv
                api.searchUsers = realSearch2
                runW6Invitations(api, invCfg, realListMy)
              }, 10)
            }, 10)
          }, 10)
        }, 10)
      }, 10)
    }, 10)
  }, 10)
}

// ====== 6b) 邀请通知载体页（评审 W6#16：⑥→⑦ 入口；⑪ 列表/接受/拒绝 真调用） ======
function runW6Invitations(api, invCfg, realListMy) {
  // ⑥ 结果页【修改】入口 → ⑦ edit（此前无任何用例覆盖该入口）
  const resCfg2 = pageCfgs.find((c) => c && typeof c.onEdit === 'function')
  if (!resCfg2) fail('result.js Page 配置未捕获（onEdit 缺失）')
  const navBeforeEntry = navCalls.length
  resCfg2.onEdit.call({ taskId: 'ts_entry' })
  checks.result_edit_entry_navigates =
    navCalls.length === navBeforeEntry + 1 &&
    navCalls[navCalls.length - 1] === '/pages/edit/edit?task_id=ts_entry'
  // (6) 邀请通知载体页：列表渲染 + 接受/拒绝 → 相应端点 + 该项移除
  const sent = []
  const realRespond = api.respondInvitation
  api.respondInvitation = (iid, accept) => { sent.push([iid, accept]); return Promise.resolve({ ok: true }) }
  let listResp = { total: 2, invitations: [
    { id: 11, status: 'pending', created_at: '2026-09-28T09:00:00+0800',
      project: { id: 5, name: '马边地质灾害调查' },
      inviter: { user_id: 3, display_name: '张三' } },
    { id: 12, status: 'pending', created_at: '2026-09-28T08:00:00+0800',
      project: { id: 6, name: '另一个项目' },
      inviter: { user_id: 4, display_name: '李四' } }
  ] }
  api.listMyInvitations = () => {
    const r = listResp
    listResp = { total: 1, invitations: [r.invitations[1]] }   // 接受后 pending 递减
    return Promise.resolve(r)
  }
  const iCtx = {
    data: { invitations: [], loading: false, error: '' },
    setData(o) { Object.assign(this.data, o) }, load: invCfg.load,
    _respond: invCfg._respond, onAccept: invCfg.onAccept, onReject: invCfg.onReject
  }
  invCfg.load.call(iCtx)
  setTimeout(() => {
    checks.invitations_list_rendered = iCtx.data.invitations.length === 2 &&
      iCtx.data.invitations[0].project_name === '马边地质灾害调查' &&
      iCtx.data.invitations[0].inviter_name === '张三' &&
      !!iCtx.data.invitations[0].invited_at
    invCfg.onAccept.call(iCtx, { currentTarget: { dataset: { iid: 11 } } })
    setTimeout(() => {
      checks.invitations_accept_calls_api = sent.length === 1 && sent[0][0] === 11 &&
        sent[0][1] === true
      checks.invitations_item_removed = iCtx.data.invitations.length === 1 &&
        iCtx.data.invitations[0].id === 12
      invCfg.onReject.call(iCtx, { currentTarget: { dataset: { iid: 12 } } })
      setTimeout(() => {
        checks.invitations_reject_calls_api = sent.length === 2 && sent[1][0] === 12 &&
          sent[1][1] === false
        checks.invitations_item_removed_after_reject = iCtx.data.invitations.length === 0
        api.respondInvitation = realRespond
        api.listMyInvitations = realListMy
        api.getRecord = api.getRecord   // 已在上面恢复
        delete storage['user']
        finishRunner()
      }, 10)
    }, 10)
  }, 10)
}

function finishRunner() {
  process.stdout.write(JSON.stringify({ ok: true, checks: checks }))
  process.exit(0)
}

function runW5Checks() {
  const levels = require(path.join(ROOT, 'minipapp', 'utils', 'levels.js'))
  // ④/⑤ 页面 Page 配置捕获（模块顶层 Page({...}) 会 push 进 pageCfgs）
  require(path.join(ROOT, 'minipapp', 'pages', 'records', 'records.js'))
  require(path.join(ROOT, 'minipapp', 'pages', 'capture', 'capture.js'))
  checks.levelColor_E4 = levels.levelColor('E4') === '#8B0000'
  checks.levelColor_E3 = levels.levelColor('E3') === '#D32F2F'
  checks.levelColor_E2 = levels.levelColor('E2') === '#F57C00'
  checks.levelColor_E1 = levels.levelColor('E1') === '#FBC02D'
  checks.levelColor_E0 = levels.levelColor('E0') === '#8BC34A'
  checks.levelColor_unknown = levels.levelColor('') === '#9E9E9E' &&
    levels.levelColor('E9') === '#9E9E9E'
  // 废弃优先于等级色（定稿 L114 > D18）；文案区分「已废弃 / 未判别」
  checks.markerColor_abandoned_priority =
    levels.markerColor({ status: 'abandoned', last_urgency: 'E3' }) === '#9E9E9E'
  checks.markerLabel_abandoned_text =
    levels.markerLabel({ status: 'abandoned', last_urgency: 'E3' }) === '已废弃' &&
    levels.markerLabel({ status: 'active', last_urgency: '' }) === '未判别' &&
    levels.markerLabel({ status: 'active', last_urgency: 'E2' }) === 'E2'
  const ms = levels.buildMarkers([
    { id: 1, code: '马边-01', lat: 30.1, lng: 103.1, status: 'active', last_urgency: 'E3' },
    { id: 2, code: '马边-02', lat: 30.2, lng: 103.2, status: 'abandoned', last_urgency: 'E4' }
  ])
  checks.buildMarkers_label_and_color =
    ms.length === 2 && ms[0].label.content === '马边-01' &&
    ms[0].label.bgColor === '#D32F2F' &&
    ms[1].label.content.indexOf('已废弃') >= 0 && ms[1].label.bgColor === '#9E9E9E'

  // 地图重试退避：4 次 binderror → 3 次调度（600/1200/2400ms）+ 第 4 次停（toast）
  const pdCfg = pageCfgs.find((c) => c && typeof c.onMapError === 'function')
  if (!pdCfg) fail('project-detail.js Page 配置未捕获（onMapError 缺失）')
  const delays = []
  const realTimeout = global.setTimeout
  toastLog = []                      // 本轮只统计地图重试相关 toast（评审 W6#30 复用同一数组）
  const toasts = toastLog
  global.setTimeout = (fn, ms) => { delays.push(ms); return 0 }
  const pdCtx = { data: {}, setData(o) { Object.assign(this.data, o) }, _mapRetry: 0 }
  for (let i = 0; i < 4; i++) pdCfg.onMapError.call(pdCtx)
  global.setTimeout = realTimeout
  checks.mapRetry_backoff_then_stop =
    delays.length === 3 && delays[0] === 600 && delays[1] === 1200 && delays[2] === 2400 &&
    toasts.length === 4 && /重连/.test(toasts[0]) && /检查网络/.test(toasts[3])

  // 点位缓存优先：进入页面先用缓存渲染 markers，再走网络刷新
  const cacheKey = pdCfg._cacheKey.call({ pid: 5 })     // points_<uid>_<pid>
  storage[cacheKey] = [{ id: 9, code: '马边-09', lat: 30.9, lng: 103.9, status: 'active', last_urgency: '' }]
  const cacheCtx = { data: {}, pid: 5, setData(o) { Object.assign(this.data, o) },
                     _applyPoints: pdCfg._applyPoints, _cacheKey: pdCfg._cacheKey }
  pdCfg._renderCachedPoints.call(cacheCtx)
  checks.pointsCache_applied =   // 缓存键 points_<uid>_<pid>（评审 #5/#24）；
  // 「先缓存后网络」的调用序由 test_minipapp_points_ui.py 的源码位置比较承担（评审 #19）
    Array.isArray(cacheCtx.data.markers) && cacheCtx.data.markers.length === 1 &&
    cacheCtx.data.hasPoints === true

  // can_manage 可见性（④ 点位记录）：真调用 load（打桩 api.getPoint）
  const recCfg = pageCfgs.find((c) => c && typeof c._fmtTime === 'function')
  if (!recCfg) fail('records.js Page 配置未捕获（_fmtTime 缺失）')
  const realGetPoint = api.getPoint
  const recCtx = { data: {}, pid: 5, pointId: 9,
                   setData(o) { Object.assign(this.data, o) }, _fmtTime: recCfg._fmtTime }
  api.getPoint = () => Promise.resolve({
    point: { id: 9, code: '马边-09', note_name: '坡脚', can_manage: true, status: 'active' },
    records: [{ task_id: 'ts_a', created_at: '2026-09-28T10:12:00+0800', owner_name: '张三',
                urgency: 'E3', hazard: '危岩', tags: ['坡脚'] }]
  })
  recCfg.load.call(recCtx)
  setTimeout(() => {
    checks.canManage_true = recCtx.data.canManage === true &&
      recCtx.data.records.length === 1 &&
      recCtx.data.records[0].urgency_color === '#D32F2F' &&
      recCtx.data.records[0].time_text === '09-28 10:12'
    api.getPoint = () => Promise.resolve({
      point: { id: 9, code: '马边-09', can_manage: false, status: 'active' }, records: []
    })
    recCfg.load.call(recCtx)
    setTimeout(() => {
      checks.canManage_false = recCtx.data.canManage === false
      api.getPoint = realGetPoint

      // ⑤ capture：页面层重试一次（createTaskWithPoint 连续失败 → 页面重入 _run 一轮后置错误）
      // 用真实 1.2s 重试计时器（不 stub），只断言调用次数与终态
      const capCfg = pageCfgs.find((c) => c && typeof c.onRecognize === 'function')
      if (!capCfg) fail('capture.js Page 配置未捕获（onRecognize 缺失）')
      const realCreate = api.createTaskWithPoint
      let calls = 0
      api.createTaskWithPoint = () => { calls++; return Promise.reject(new Error('boom')) }
      const capCtx = {
        data: { imagePath: '/tmp/a.jpg', description: 'd', tags: [], pointId: 9,
                code: 'X-1', analyzing: false, error: '' },
        pid: 5, _attempt: 0, _stageIdx: 0,
        setData(o) { Object.assign(this.data, o) },
        onStageTick() {},
        _run: capCfg._run,        // 页面方法需显式绑定到 mock ctx
        onUnload: capCfg.onUnload
      }
      capCfg.onRecognize.call(capCtx)
      setTimeout(() => {
        checks.capture_retry_once_then_error =
          calls === 2 && !!capCtx.data.error && capCtx.data.analyzing === false
        if (capCtx._stageTimer) { clearInterval(capCtx._stageTimer); capCtx._stageTimer = null }
        let cancelled = 0
        const realCancel = api.cancelInflight
        api.cancelInflight = () => { cancelled++ }
        capCfg.onUnload.call(capCtx)
        api.cancelInflight = realCancel
        api.createTaskWithPoint = realCreate
        checks.capture_unload_cancels_inflight = cancelled === 1
        api.createTaskWithPoint = realCreate
        // 最终 write+exit 在 runW5MoreChecks 的最内层回调（评审补充检查为异步链）
        runW5ReviewChecks(api, levels, capCfg, pdCfg, recCfg)
      }, 1500)
    }, 10)
  }, 10)
}
}
