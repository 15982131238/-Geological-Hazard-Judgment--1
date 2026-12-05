// utils/api.js — 云数据层（WorkBuddy Cloud Service 版）
// 与旧 FastAPI V2 版保持完全相同的方法签名与返回数据形状，页面无需感知后端已被替换。
// 登录：cloud.auth 邮箱验证码会话；业务数据：cloud.database（RLS 按用户隔离）；
// 现场照片：cloud.storage；智能判别 / 描述润色：cloud.llm（流式）。
// 严禁在此文件手写任何网络请求，一切走 utils/cloud.js 导出的唯一客户端。
const { cloud } = require('./cloud.js')

// ====== 常量与通用工具 ======

const ERROR_TEXTS = {
  search_rate_limit: '搜索过于频繁，请稍候重试',
  invite_cooldown: '对方近期拒绝过邀请，7 天后方可再次邀请。',
  invite_duplicate: '对方已有待接受的邀请，无需重复邀请。',
  already_member: '对方已加入本项目。',
  not_author: '仅判别人可修改本条记录。',
  frozen: '本条记录已通过复核，不能再修改。',
  no_location: '本次记录未挂点位，无法导出。',
  NOT_FOUND_OR_FORBIDDEN: '没有保存成功，这条记录可能已删除或无权修改',
  INVALID_ID: '缺少记录 id',
  UNAUTHENTICATED: '登录已过期，请重新登录',
  NOT_FOUND: '记录不存在或已被删除',
  NOT_SUPPORTED: '该模块将在后续版本开放'
}

let _inflightRecognize = null

function _err(message, code) {
  const e = new Error(message)
  if (code) e.code = code
  return e
}

function _abortError() {
  const e = new Error('请求已中断（页面离开）')
  e.aborted = true
  return e
}

function _unwrap(result, fallbackMsg) {
  if (!result) throw _err(fallbackMsg || '云服务无响应')
  if (result.error) {
    const e = result.error || {}
    const msg = (e.message || e.msg) || fallbackMsg || '云服务请求失败'
    const out = _err(msg, e.code || e.kind)
    out.statusCode = Number(e.status || e.statusCode) || 0
    throw out
  }
  return result.data
}

// 页面错误文案统一出口：机器码 → 云错误码 → HTTP 状态 → 兜底
function friendlyError(e, fallback) {
  const code = String((e && e.code) || '')
  const status = Number((e && e.statusCode) || 0)
  if (ERROR_TEXTS[code]) return ERROR_TEXTS[code]
  if (code === 'UNAUTHENTICATED' || status === 401) return '登录已过期，请重新登录'
  if (code === '42501' || status === 403) return '没有权限执行该操作'
  if (code === '42P01') return '云服务数据表尚未初始化，请联系管理员'
  if (code === '23505') return '该记录已存在，请勿重复提交'
  if (status === 404) return '目标不存在或你已不在该项目'
  if (status === 429) return '操作过于频繁，请稍候重试'
  if (status >= 500) return '服务暂时不可用，请稍后重试'
  const msg = String((e && e.message) || '')
  if (code.indexOf('quota_') === 0 || msg.indexOf('quota') >= 0) return '模型额度不足，请稍后再试'
  if (code.indexOf('auth_') === 0) return '云服务鉴权未通过，请检查小程序域名配置'
  if (status >= 400) return msg || fallback || '请求失败'
  if (msg) return msg
  return fallback || '请求失败'
}

// ====== 会话门（Mandatory Auth Gate）======

function _cacheUser(session) {
  const u = (session && session.user) || null
  if (!u) return null
  const uid = String(u.id || u.user_id || '')
  const snapshot = {
    id: uid,
    user_id: uid,
    name: u.name || (u.email ? String(u.email).split('@')[0] : '我'),
    email: u.email || ''
  }
  try { wx.setStorageSync('user', snapshot) } catch (e) {}
  return snapshot
}

async function _requireSession() {
  const r = await cloud.auth.getSession()
  const session = r && r.data
  if ((r && r.error) || !session) {
    const e = _err('登录已过期，请重新登录', 'UNAUTHENTICATED')
    e.statusCode = 401
    throw e
  }
  _cacheUser(session)
  return session
}

async function ensureSession() {
  const r = await cloud.auth.getSession()
  if (r && r.data) _cacheUser(r.data)
  return r
}

async function onSignedIn() {
  try { if (getApp().resetSession) getApp().resetSession() } catch (e) {}
  const session = await _requireSession()
  return { ok: true, user: _cacheUser(session) }
}

function currentUser() {
  try { return wx.getStorageSync('user') || null } catch (e) { return null }
}

function _clearUserScopedStorage() {
  try {
    const info = wx.getStorageInfoSync ? wx.getStorageInfoSync() : null
    const keys = (info && info.keys) || []
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i]
      if (k.indexOf('points_') === 0 || k.indexOf('recent_tags_') === 0) {
        try { wx.removeStorageSync(k) } catch (e) {}
      }
    }
  } catch (e) {}
}

function _onUnauthorized() {
  try {
    wx.removeStorageSync('user')
    _clearUserScopedStorage()
    const pages = typeof getCurrentPages === 'function' ? getCurrentPages() : []
    const cur = pages && pages.length ? pages[pages.length - 1] : null
    if (!cur || cur.route !== 'pages/login/login') {
      wx.reLaunch({ url: '/pages/login/login' })
    }
  } catch (e) {}
}

async function signOut() {
  const r = await cloud.auth.signOut()
  try { wx.removeStorageSync('user') } catch (e) {}
  _clearUserScopedStorage()
  try { if (getApp().resetSession) getApp().resetSession() } catch (e) {}
  return r
}

function handleUnauthorized() { _onUnauthorized() }

function cancelInflight() {
  try { if (_inflightRecognize) _inflightRecognize.aborted = true } catch (e) {}
}

// ====== 数据库访问（所有写操作前都过会话门）======

function db(table) { return cloud.database.from(table) }

async function _select(table, build, fallbackMsg) {
  await _requireSession()
  let q = db(table).select('*')
  if (typeof build === 'function') q = build(q)
  const data = _unwrap(await q, fallbackMsg || '读取失败')
  return Array.isArray(data) ? data : []
}

async function _insert(table, row) {
  const s = await _requireSession()
  const u = (s && s.user) || {}
  const payload = Object.assign({}, row, {
    owner_name: u.name || (u.email ? String(u.email).split('@')[0] : null)
  })
  const data = _unwrap(await db(table).insert(payload).select(), '保存失败')
  if (!Array.isArray(data) || data.length === 0) {
    throw _err('保存未生效，可能无权写入', 'NOT_FOUND_OR_FORBIDDEN')
  }
  return data[0]
}

async function _update(table, id, patch) {
  await _requireSession()
  const data = _unwrap(
    await db(table).update(patch).eq('id', id).select(),
    '更新失败'
  )
  if (!Array.isArray(data) || data.length === 0) {
    throw _err('这条记录可能已删除或无权修改', 'NOT_FOUND_OR_FORBIDDEN')
  }
  return data[0]
}

async function _one(table, id) {
  const n = Number(id)
  if (!n) throw _err('缺少记录 id', 'INVALID_ID')
  const rows = await _select(table, (q) => q.eq('id', n).limit(1), '记录读取失败')
  if (!rows.length) throw _err('记录不存在或已被删除', 'NOT_FOUND')
  return rows[0]
}

// ====== 行 → 页面视图模型 ======

function _shortName(name) {
  const s = String(name || '').trim()
  return s.length > 6 ? s.slice(0, 6) : s
}

function _projectView(r, pointCount) {
  return {
    id: r.id,
    name: r.name,
    short_name: _shortName(r.name),
    description: r.description || '',
    my_role: 'owner',
    role: 'owner',
    point_count: Number(pointCount) || 0,
    member_count: 1,
    status: r.status || 'active',
    created_at: r.created_at
  }
}

function _pointCode(r) {
  const no = Number(r.point_no || r.id || 0)
  return 'P' + String(no).padStart(3, '0')
}

function _pointView(r, urgency) {
  return {
    id: r.id,
    code: _pointCode(r),
    lat: Number(r.lat),
    lng: Number(r.lng),
    note_name: r.note_name || '',
    status: r.status || 'active',
    last_urgency: urgency || '',
    point_no: r.point_no || r.id,
    can_manage: true,
    created_at: r.created_at
  }
}

// ====== 登录（云版：邮箱验证码会话；旧方法仅保留兼容导出）======

function _unsupported(name) {
  return Promise.reject(_err('该模块将在后续版本开放（' + name + '）', 'NOT_SUPPORTED'))
}

function wechatLogin() { return _unsupported('微信登录') }
function loginBound() { return _unsupported('微信登录') }
function passwordLogin() { return _unsupported('账号密码登录') }
function wechatBind() { return _unsupported('账号绑定') }
function request() { return _unsupported('自建后端接口') }
function upload() { return _unsupported('自建后端上传') }

// ====== 项目 ======

async function listProjects() {
  const rows = await _select('projects', (q) =>
    q.order('created_at', { ascending: false }).limit(20), '项目列表读取失败')
  let counts = {}
  try {
    const pts = await _select('points')
    ;(pts || []).forEach((p) => {
      const k = p.project_id
      counts[k] = (counts[k] || 0) + 1
    })
  } catch (e) { /* 统计失败不影响列表展示 */ }
  const list = rows.map((r) => _projectView(r, counts[r.id] || 0))
  return { projects: list, total: list.length, limit: 20, offset: 0 }
}

async function createProject(name, description) {
  const n = String(name || '').trim()
  if (!n) throw _err('请输入项目名称')
  const row = await _insert('projects', {
    name: n.slice(0, 60),
    description: String(description || '').slice(0, 200),
    status: 'active'
  })
  return { project: _projectView(row, 0), ok: true }
}

async function getProjectDetail(pid) {
  const r = await _one('projects', pid)
  const v = _projectView(r, 0)
  return { project: v, my_role: 'owner', ok: true }
}

async function listProjectTasks(pid) {
  const rows = await _select('analysis_tasks', (q) =>
    q.eq('project_id', Number(pid)).order('created_at', { ascending: false }).limit(50))
  const tasks = rows.map((r) => ({
    task_id: r.id, status: r.status, created_at: r.created_at,
    point_id: r.point_id, level_code: r.level_code || ''
  }))
  return { tasks: tasks, total: tasks.length }
}

function listMyInvitations() {
  return Promise.resolve({ total: 0, items: [], invitations: [] })
}

// ====== 点位 ======

async function listPoints(pid, status) {
  const rows = await _select('points', (q) => {
    let x = q.eq('project_id', Number(pid))
    if (status) x = x.eq('status', status)
    return x.order('created_at', { ascending: true })
  }, '点位列表读取失败')
  let urgency = {}
  try {
    const tasks = await _select('analysis_tasks', (q) => q.eq('project_id', Number(pid)))
    ;(tasks || []).forEach((t) => {
      if (t.point_id && t.level_code) urgency[t.point_id] = t.level_code
    })
  } catch (e) { /* 等级统计失败不影响点位展示 */ }
  const points = rows.map((r) => _pointView(r, urgency[r.id]))
  return { points: points, total: points.length }
}

async function createPoint(pid, lat, lng, noteName) {
  const existing = await _select('points', (q) => q.eq('project_id', Number(pid)))
  const row = await _insert('points', {
    project_id: Number(pid),
    lat: Number(lat),
    lng: Number(lng),
    note_name: noteName ? String(noteName).slice(0, 50) : '',
    point_no: (existing || []).length + 1,
    status: 'active'
  })
  return { point: _pointView(row), ok: true }
}

async function getPoint(pid, pointId) {
  const p = await _one('points', pointId)
  let tasks = []
  try {
    tasks = await _select('analysis_tasks', (q) =>
      q.eq('point_id', Number(pointId)).order('created_at', { ascending: false }).limit(50))
  } catch (e) { /* 记录列表为空时仍返回点位本身 */ }
  const records = (tasks || []).map((t) => ({
    task_id: t.id,
    created_at: t.created_at,
    owner_name: t.owner_name || '我',
    urgency: t.level_code || '',
    hazard: t.disaster_type || '',
    tags: Array.isArray(t.tags) ? t.tags : []
  }))
  return {
    point: Object.assign(_pointView(p), { can_manage: true }),
    records: records,
    total: records.length,
    ok: true
  }
}

async function patchPoint(pid, pointId, noteName) {
  const row = await _update('points', Number(pointId), {
    note_name: String(noteName == null ? '' : noteName).slice(0, 50)
  })
  return { point: _pointView(row), ok: true }
}

async function abandonPoint(pid, pointId) {
  await _update('points', Number(pointId), { status: 'abandoned' })
  return { ok: true }
}

// ====== 云存储：现场照片 ======

function _extOf(filePath) {
  const m = String(filePath || '').toLowerCase().match(/\.(jpg|jpeg|png)$/)
  return m ? m[1] : 'jpg'
}

async function _uploadPhoto(filePath) {
  const s = await _requireSession()
  const ext = _extOf(filePath)
  const mime = ext === 'png' ? 'image/png' : 'image/jpeg'
  const key = 'photos/' + Date.now() + '_' + Math.random().toString(36).slice(2, 10) + '.' + ext
  const path = cloud.storage.userPath(String((s.user && s.user.id) || ''), key)
  let buffer
  try {
    buffer = wx.getFileSystemManager().readFileSync(filePath)
  } catch (e) {
    throw _err('读取现场照片失败，请重新选择')
  }
  let r
  try {
    r = await cloud.storage.upload(path, buffer, { contentType: mime, upsert: false })
  } catch (e) {
    throw _err((e && e.message) || '照片上传失败，请检查网络')
  }
  if (r && r.error) throw _err((r.error && r.error.message) || '照片上传失败')
  return path
}

async function _signedUrl(path, ttl) {
  if (!path) return ''
  try {
    const r = await cloud.storage.createSignedUrl(path, ttl || 600)
    const d = r && r.data
    if (typeof d === 'string') return d
    if (d && typeof d === 'object') return d.url || d.signedUrl || d.signed_url || ''
  } catch (e) {}
  return ''
}

async function getImageRefs(taskId) {
  const row = await _one('analysis_tasks', taskId)
  if (!row.image_path) return { refs: [] }
  const url = await _signedUrl(row.image_path)
  return { refs: url ? [{ url: url, path: row.image_path }] : [] }
}

// ====== 云 LLM：流式 + 结构化 JSON ======

let _modelId = null

async function _model() {
  if (_modelId) return _modelId
  let models = []
  try { models = await cloud.llm.models.list() } catch (e) {}
  if (!Array.isArray(models) || models.length === 0) {
    throw _err('当前没有可用的智能判别模型，请稍后再试')
  }
  const usable = models.filter((m) => m && m.id && m.enabled !== false && m.disabled !== true)
  const withImage = usable.filter((m) => m.supportsImages === true && m.disabledMultimodal !== true)
  const chosen = withImage[0] || usable[0]
  if (!chosen) throw _err('当前没有可用的智能判别模型，请稍后再试')
  _modelId = chosen.id
  return _modelId
}

// 每个调用点的 messages[0] 都是应用自有的 system 消息
async function _llmText(systemPrompt, userContent) {
  const model = await _model()
  const messages = [
    { role: 'system', content: systemPrompt },
    { role: 'user', content: userContent }
  ]
  let out = ''
  for await (const chunk of cloud.llm.chat.completions.create({
    model: model,
    messages: messages,
    stream: true
  })) {
    const choice = chunk && chunk.choices && chunk.choices[0]
    const delta = choice && choice.delta
    if (delta && delta.content) out += delta.content
  }
  return out
}

async function _llmJson(systemPrompt, userContent) {
  let text
  try {
    text = await _llmText(systemPrompt, userContent)
  } catch (e) {
    const code = String((e && e.error && e.error.code) || (e && e.code) || '')
    if (code.indexOf('quota_') === 0) throw _err('模型额度不足，请稍后再试', 'quota_exhausted')
    if (code.indexOf('gateway_') === 0 || code.indexOf('model_') === 0) {
      throw _err('模型服务暂时不可用，请点击重试')
    }
    throw _err((e && e.message) || '智能判别未完成，请重试')
  }
  const cleaned = String(text || '').replace(/```json/gi, '').replace(/```/g, '').trim()
  const start = cleaned.indexOf('{')
  const end = cleaned.lastIndexOf('}')
  if (start < 0 || end <= start) throw _err('智能判别返回格式异常，请重试')
  try {
    return JSON.parse(cleaned.slice(start, end + 1))
  } catch (e) {
    throw _err('智能判别结果解析失败，请重试')
  }
}

function _base64Of(filePath) {
  try {
    return wx.getFileSystemManager().readFileSync(filePath, 'base64')
  } catch (e) { return '' }
}

// ====== 描述润色 ======

async function polish(description, imageContext) {
  await _requireSession()
  const text = String(description || '').trim()
  if (!text) throw _err('请先输入现场描述')
  const system = [
    '你是地质灾害野外调查记录员，负责把调查人员口语化的现场描述整理成规范、客观、简洁的专业记录。',
    '不得添加原文没有的事实、数据或结论；不得改变原意；每条控制在 120 字以内。',
    '只输出一个合法 JSON 对象，不要 Markdown 围栏或解释文字，格式固定为：',
    '{"options":["版本一","版本二","版本三"],"note":"一句话说明"}'
  ].join('')
  const user = '请给出 3 个不同详略程度的润色版本：\n' + text +
    (imageContext ? ('\n补充上下文：' + String(imageContext).slice(0, 200)) : '')
  try {
    const j = await _llmJson(system, user)
    const options = Array.isArray(j.options)
      ? j.options.slice(0, 3).map((v) => String(v || '').trim()).filter(Boolean)
      : []
    if (!options.length) return { options: [text], note: '模型未给出可用润色，已保留原文' }
    return { options: options, note: String(j.note || 'AI 润色，请人工核对') }
  } catch (e) {
    // 润色是辅助能力，失败时明确告知并保留原文，不阻断判别主链路
    return { options: [text], note: friendlyError(e, '润色服务暂不可用，已保留原文') }
  }
}

// ====== 智能判别：上传 → 建任务 → 多模态判别 → 落库 ======

function _judgePrompt(description, opts) {
  const o = opts || {}
  const system = [
    '你是地质灾害（滑坡、崩塌、泥石流、地面塌陷、地裂缝等）野外调查的资深工程师，',
    '根据现场照片与调查人员描述生成「现场影像智能辅助初判」结构化报告。',
    '严格约束：',
    '1. 结论仅作辅助初判，不替代专业鉴定；不确定的内容明确写「需人工复核」。',
    '2. 不得臆造规范编号、勘查数据或造价；无法判断时填空数组或 0。',
    '3. 只输出一个合法 JSON 对象，不要 Markdown 围栏或解释文字。',
    '4. JSON 字段固定为：',
    '{"image_quality":"照片清晰度与可用性简述","disaster_type":"主要灾害类型","confidence":"置信度",',
    '"alternatives":["备选类型"],"level_code":"E0|E1|E2|E3|E4","level_label":"风险等级中文说明",',
    '"summary":"结论概述，120字内","observations_summary":"可见证据归纳",',
    '"geological_narrative":"专业描述，200字内",',
    '"cause_chain":[{"stage":"阶段","statement":"成因链描述","source_ids":[]}],',
    '"geological_conditions":[{"dimension":"维度","observation":"现象","interpretation":"解释"}],',
    '"immediate_actions":["应立即采取的措施"],"prohibited_actions":["禁止行为"],',
    '"normative_references":[{"code":"规范号","title":"名称"}],',
    '"cause_summary":"成因一句话","plan_summary":"治理建议一句话","cost_low":0,"cost_high":0}',
    '其中 cost_low / cost_high 单位为万元，无法估算时填 0。'
  ].join('')
  const tags = Array.isArray(o.tags) ? o.tags.join('、') : ''
  const user = [
    '现场描述：' + (String(description || '').trim() || '（调查人员未填写，请主要依据照片判断）'),
    '点位信息：' + (o.pointCode || '未提供') + (o.projectName ? ('，项目：' + o.projectName) : ''),
    '标签：' + (tags || '无'),
    '请结合现场照片与以上信息生成报告；照片不可见时按描述给出保守初判并在 image_quality 中说明。'
  ].join('\n')
  return { system: system, user: user }
}

function _arr(v) { return Array.isArray(v) ? v : [] }
function _str(v) { return (v === undefined || v === null) ? '' : String(v) }

function _normalizeLevel(v) {
  const m = String(v || '').toUpperCase().match(/E[0-4]/)
  return m ? m[0] : 'E1'
}

function _buildRecord(j, row) {
  const level = _normalizeLevel(j.level_code)
  return {
    urgency: level,
    hazard: _str(j.disaster_type) || '待人工复核',
    description: String(row.description || ''),
    cause_summary: _str(j.cause_summary) ||
      _arr(j.cause_chain).map((x) => _str(x && x.statement)).filter(Boolean).join('；'),
    plan_summary: _str(j.plan_summary) ||
      _arr(j.immediate_actions).map(_str).filter(Boolean).join('；'),
    cost_digest: (Number(j.cost_low) || 0) + '~' + (Number(j.cost_high) || 0) + ' 万元（初步估算）',
    tags: Array.isArray(row.tags) ? row.tags : []
  }
}

function _buildReport(j, row) {
  const level = _normalizeLevel(j.level_code)
  return {
    schema_version: '2.1.0',
    generated_at: new Date().toISOString(),
    image_quality: { overall: _str(j.image_quality) || '现场照片已存档，建议人工复核' },
    hazard_type: {
      primary: _str(j.disaster_type) || '待人工复核',
      confidence: _str(j.confidence) || 'AI 辅助初判',
      alternatives: _arr(j.alternatives).map(_str)
    },
    summary: _str(j.summary) || '本次为 AI 辅助初判，请结合现场实际情况人工复核。',
    risk_assessment: {
      urgency_level: level,
      overall_risk: _str(j.level_label) || '需人工复核'
    },
    observations_summary: _str(j.observations_summary),
    cause_chain: _arr(j.cause_chain).map((x) => ({
      stage: _str(x && x.stage),
      statement: _str(x && x.statement),
      source_ids: _arr(x && x.source_ids)
    })),
    geological_narrative: _str(j.geological_narrative),
    geological_conditions: _arr(j.geological_conditions),
    cost_assessment: {
      mode: 'preliminary',
      preliminary_estimate: { low: Number(j.cost_low) || 0, high: Number(j.cost_high) || 0 }
    },
    treatment_options: { immediate_safety: _arr(j.immediate_actions).map(_str) },
    immediate_actions: _arr(j.immediate_actions).map(_str),
    prohibited_actions: _arr(j.prohibited_actions).map(_str),
    normative_references: _arr(j.normative_references),
    record: _buildRecord(j, row)
  }
}

function _stage(opts, status) {
  if (opts && typeof opts.onStage === 'function') {
    try { opts.onStage({ status: status }) } catch (e) {}
  }
}

async function recognize(filePath, description, opts) {
  const o = opts || {}
  const ctl = _inflightRecognize = { aborted: false }
  try {
    if (ctl.aborted) throw _abortError()
    await _requireSession()
    _stage(o, 'QUEUED')

    // 1) 现场照片存入云存储（必须登录后操作用户路径）
    const imagePath = await _uploadPhoto(filePath)
    if (ctl.aborted) throw _abortError()
    _stage(o, 'ANALYZING')

    // 2) 建判别任务行
    const row = await _insert('analysis_tasks', {
      project_id: o.projectId ? Number(o.projectId) : null,
      point_id: o.pointId ? Number(o.pointId) : null,
      image_path: imagePath,
      description: String(description || '').slice(0, 300),
      tags: Array.isArray(o.tags) ? o.tags.slice(0, 10) : [],
      status: 'ANALYZING',
      stage: 'uploaded'
    })
    const taskId = row.id

    // 3) 云 LLM 判别：优先多模态（照片），失败自动降级为纯文本，保证链路可用
    let j = null
    let lastError = null
    const prompt = _judgePrompt(description, o)
    const b64 = _base64Of(filePath)
    if (b64 && b64.length < 1500000) {
      const ext = _extOf(filePath)
      const mime = ext === 'png' ? 'image/png' : 'image/jpeg'
      const withImage = [
        { type: 'text', text: prompt.user },
        { type: 'image_url', image_url: { url: 'data:' + mime + ';base64,' + b64 } }
      ]
      try {
        j = await _llmJson(prompt.system, withImage)
      } catch (e) { lastError = e }
    }
    if (!j) {
      if (ctl.aborted) throw _abortError()
      try {
        j = await _llmJson(prompt.system, prompt.user)
      } catch (e) { lastError = e }
    }
    if (!j) {
      await _update('analysis_tasks', taskId, {
        status: 'FAILED', stage: 'llm_failed',
        error_message: (lastError && lastError.message) || '智能判别失败',
        updated_at: new Date().toISOString()
      }).catch(() => {})
      throw lastError || _err('智能判别未完成，请重试')
    }
    if (ctl.aborted) throw _abortError()
    _stage(o, 'GENERATING_REPORT')

    // 4) 结构化报告 + 记录覆盖层落库
    const report = _buildReport(j, row)
    const record = report.record
    const level = _normalizeLevel(j.level_code)
    await _update('analysis_tasks', taskId, {
      status: 'COMPLETED',
      stage: 'done',
      disaster_type: _str(j.disaster_type),
      level_code: level,
      level_label: _str(j.level_label),
      summary: report.summary,
      report: report,
      record: record,
      finalized: false,
      updated_at: new Date().toISOString()
    })
    _stage(o, 'COMPLETED')

    return {
      task: {
        task_id: taskId, id: taskId, status: 'COMPLETED',
        level_code: level, disaster_type: _str(j.disaster_type),
        created_at: row.created_at
      },
      report: report,
      taskId: taskId
    }
  } finally {
    if (_inflightRecognize === ctl) _inflightRecognize = null
  }
}

function createTaskWithPoint(filePath, description, pointId, tags, projectId, onStage) {
  return recognize(filePath, description, {
    pointId: pointId, tags: tags, projectId: projectId, onStage: onStage
  })
}

// ====== 记录 ======

async function getRecord(taskId) {
  const row = await _one('analysis_tasks', taskId)
  const rec = row.record || {}
  return {
    record: Object.assign({
      urgency: row.level_code || '',
      hazard: row.disaster_type || '',
      description: row.description || '',
      cause_summary: '',
      plan_summary: '',
      cost_digest: '',
      tags: Array.isArray(row.tags) ? row.tags : []
    }, rec),
    owner_uid: row.owner_id || '',
    owner_name: row.owner_name || '我',
    created_at: row.created_at,
    point: row.point_id ? { id: row.point_id } : null,
    finalized: !!row.finalized,
    status: row.status,
    task_id: row.id,
    report: row.report || {},
    ok: true
  }
}

async function patchRecord(taskId, patch) {
  const row = await _one('analysis_tasks', taskId)
  const next = Object.assign({}, row.record || {})
  Object.keys(patch || {}).forEach((k) => {
    if (patch[k] !== undefined) next[k] = patch[k]
  })
  await _update('analysis_tasks', Number(taskId), {
    record: next, updated_at: new Date().toISOString()
  })
  return { ok: true, record: next }
}

// ====== 最小版未提供能力的兼容导出（对应页面已从 app.json 隐藏）======

function _emptyList() { return Promise.resolve({ items: [], records: [], total: 0, options: { tags: [], owners: [] } }) }
function listRecords() { return _emptyList() }
function recordsOptions() { return Promise.resolve({ tags: [], owners: [] }) }
function exportUrl() { return '' }
function authHeader() { return {} }
function listMembers() { return Promise.resolve({ members: [], total: 0 }) }
function removeMember() { return _unsupported('成员管理') }
function searchUsers() { return Promise.resolve({ users: [], has_more: false }) }
function listDepartments() { return Promise.resolve({ departments: [] }) }
function createInvitation() { return _unsupported('邀请成员') }
function respondInvitation() { return _unsupported('邀请通知') }

module.exports = {
  BASE_URL: '',
  request: request,
  upload: upload,
  wechatLogin: wechatLogin,
  loginBound: loginBound,
  passwordLogin: passwordLogin,
  wechatBind: wechatBind,
  listProjects: listProjects,
  createProject: createProject,
  getProjectDetail: getProjectDetail,
  listProjectTasks: listProjectTasks,
  getImageRefs: getImageRefs,
  recognize: recognize,
  cancelInflight: cancelInflight,
  handleUnauthorized: handleUnauthorized,
  friendlyError: friendlyError,
  listPoints: listPoints,
  createPoint: createPoint,
  getPoint: getPoint,
  patchPoint: patchPoint,
  abandonPoint: abandonPoint,
  createTaskWithPoint: createTaskWithPoint,
  getRecord: getRecord,
  patchRecord: patchRecord,
  polish: polish,
  listRecords: listRecords,
  recordsOptions: recordsOptions,
  exportUrl: exportUrl,
  authHeader: authHeader,
  listMembers: listMembers,
  removeMember: removeMember,
  searchUsers: searchUsers,
  listDepartments: listDepartments,
  createInvitation: createInvitation,
  listMyInvitations: listMyInvitations,
  respondInvitation: respondInvitation,
  // 云会话
  ensureSession: ensureSession,
  onSignedIn: onSignedIn,
  signOut: signOut,
  currentUser: currentUser
}
