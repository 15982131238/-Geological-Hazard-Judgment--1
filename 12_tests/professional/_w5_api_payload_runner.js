// _w5_api_payload_runner.js - W5 函数级：recognize(opts) → create(POST /api/v2/analysis-tasks) 载荷
//
// 由 12_tests/professional/test_minipapp_w5_ui_boundaries.py 以 subprocess 调用。
// 目的（验收 #11 中「create 带 point_id/tags」的实现面，现有 runner 未覆盖）：
// 真调用 api.recognize，捕获 wx.request 发出的建任务请求体，断言
//   - 有 opts 时：point_id / project_id / tags（≤10 条切片）随 create 一次性提交
//   - 无 opts 时：body 不含 point_id/project_id/tags（不发送 null/空值）
// 全程 mock wx（零出网、零模型）；stdout 输出 JSON {ok, checks}。
'use strict'
const path = require('path')

const ROOT = path.resolve(__dirname, '..', '..')
const checks = {}
function finish(ok, err) {
  process.stdout.write(JSON.stringify({ ok: ok, error: err || '', checks: checks }))
}

const storage = { token: 'tok', user: { id: 7 } }
const createBodies = []
global.wx = {
  getStorageSync: (k) => (k in storage ? storage[k] : ''),
  setStorageSync: (k, v) => { storage[k] = v },
  removeStorageSync: (k) => { delete storage[k] },
  reLaunch: () => {}, showToast: () => {}, showLoading: () => {}, hideLoading: () => {},
  showModal: () => {}, navigateTo: () => {}, navigateBack: () => {}, redirectTo: () => {},
  setClipboardData: () => {}, showActionSheet: () => {},
  getCurrentPages: () => [{ route: 'pages/capture/capture' }],
  request: (o) => {
    const url = String(o.url || '')
    const method = String(o.method || 'GET').toUpperCase()
    if (url.indexOf('/api/v2/analysis-tasks') >= 0 && method === 'POST') {
      createBodies.push(o.data)
      setTimeout(() => o.success && o.success({
        statusCode: 200, data: { task_id: 'ts_w5pay', status: 'QUEUED' } }), 0)
    } else if (url.indexOf('/professional-report') >= 0) {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: { schema_version: '2.1.0' } }), 0)
    } else if (url.indexOf('/analysis-tasks/') >= 0) {
      setTimeout(() => o.success && o.success({
        statusCode: 200, data: { task_id: 'ts_w5pay', status: 'COMPLETED' } }), 0)
    } else {
      setTimeout(() => o.success && o.success({ statusCode: 200, data: {} }), 0)
    }
  },
  uploadFile: (o) => setTimeout(() => o.success && o.success({
    statusCode: 200, data: JSON.stringify({ saved: [{ image_hash: 'h_w5pay' }] }) }), 0)
}
// recognize 轮询间隔 3000ms：为控制用例时长，缩短本质是定时器的等待（不改 api.js）
const realSetTimeout = global.setTimeout
global.setTimeout = (fn, ms) => realSetTimeout(fn, ms >= 3000 ? 5 : ms)

const api = require(path.join(ROOT, 'minipapp', 'utils', 'api.js'))
const TAGS12 = ['t1', 't2', 't3', 't4', 't5', 't6',
                't7', 't8', 't9', 't10', 't11', 't12']

api.recognize('/tmp/w5a.jpg', '坡脚描述', { pointId: 9, projectId: 3, tags: TAGS12 })
  .then(() => {
    const b = createBodies[0] || {}
    checks.create_calls_so_far = createBodies.length === 1
    checks.create_point_id = b.point_id === 9
    checks.create_project_id = b.project_id === 3
    checks.create_tags_sliced_to_10 = Array.isArray(b.tags) && b.tags.length === 10 &&
      b.tags[0] === 't1' && b.tags[9] === 't10'
    checks.create_image_hash = Array.isArray(b.image_hashes) && b.image_hashes[0] === 'h_w5pay'
    checks.create_metadata_question = !!(b.metadata && b.metadata.user_question === '坡脚描述')
    return api.recognize('/tmp/w5b.jpg', '无点位描述')
  })
  .then(() => {
    const b = createBodies[1] || {}
    checks.no_opts_no_point_id = !('point_id' in b)
    checks.no_opts_no_project_id = !('project_id' in b)
    checks.no_opts_no_tags = !('tags' in b)
    checks.two_create_calls = createBodies.length === 2
    finish(Object.keys(checks).every((k) => checks[k] === true))
  })
  .catch((e) => finish(false, String((e && e.message) || e)))
