// utils/cloud.js — WorkBuddy 云服务客户端（全工程唯一实例）
// 所有页面与数据层共用这一个 client；不要在别处再次初始化。
const { createMiniProgramWorkBuddyCloud } = require('@tencent-ai/workbuddy-cloud-sdk/miniprogram')
const { createDiagnosticWx } = require('./workbuddy-cloud-diagnostics')

// 由 workbuddy_cloud_service 的 activate 结果提供，均为终端用户可见的公开配置，
// 允许随小程序前端代码一起发布。底层环境 ID 与服务端密钥一律不落到前端。
const publicConfig = {
  endpoint: 'https://mp-api.app.workbuddy.host',
  publishableKey: 'wbpk_JeEFrX3mLzRa5hs4OFojpX_HNCpb5EnlrJ5R9caT3UGpv5HkLSrhBpY'
}

const cloud = createMiniProgramWorkBuddyCloud({
  endpoint: publicConfig.endpoint,
  publishableKey: publicConfig.publishableKey,
  wx: createDiagnosticWx(wx)
})

module.exports = { cloud, publicConfig }
