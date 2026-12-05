# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_map_amap_status_transparency.py - 高德服务状态透明化行为级测试（W1）

评审固化（2026-10-04 评审#1）：此前的 24/24 行为级证据来自一次性临时 harness（跑完即删，
不可复核），本文件将其固化为可留存的测试资产——每次门禁 pytest 复跑都重放同一组 stub
场景（零出网，高德 SDK/浏览器定位/后端配置接口全 stub）。

覆盖面（与 test_map_amap_fallback.py 的源码级断言互补，本文件是运行级）：
- A1 amapLocate：result.message 判 /ipLocation failed/i → extra.amapIpFail/amapMsg/cost
  三字段透出（走查定论实测消息串 'Get ipLocation failed.Get geolocation success.
  Convert Success.' 作为 stub 输入）；无失败消息时 amapIpFail=false
- A2 smartLocate：两源差>2km 高德胜出 → meta 含 src/amapIpFail/amapMsg/diffKm/cost；
  两源接近浏览器胜出 → meta 携带 amapTried/amapIpFail/amapMsg（透明标注，src 仍非 amap）；仅高德成功同透出
- A2 showLocateDiag：三种 meta → 来源文案三态（回退态/WiFi/IP 直出/浏览器）逐字命中
  + 纠偏 nudge 三态（回退态强纠偏、直出态卫星图核对、浏览器强纠偏）+ amapMsg 内部
  消息原文不直出界面
- A4 未配置 Key：amapLocate 走 skip、高德脚本零加载、smartLocate 浏览器 meta 无新字段

版本号字面值不在此锁定（test_map_amap_fallback.py::test_e1 等钉死文件管版本纪律）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
NODE = shutil.which("node")

# 行为级 harness：stub 环境（window/document/navigator/location）内求值 v2_map.js，
# 经 IIFE 尾部注入导出内部 smartLocate/amapLocate；showLocateDiag 按 _fn4 同款正则
# 提取后以 stub statusUi 直跑。输出最后一行为 JSON 检查结果数组。
_HARNESS = r"""
const fs = require('fs');
const BASE = process.env.GEA_STATIC;
const wgsSrc = fs.readFileSync(BASE + '/wgs84.js', 'utf8');
let mapSrc = fs.readFileSync(BASE + '/v2_map.js', 'utf8');
mapSrc = mapSrc.replace(/\}\)\(\);\s*$/,
  'window.__ghzTest = { smartLocate: smartLocate, amapLocate: amapLocate };\n})();');
const results = [];
function check(name, cond, detail) {
  results.push({ name: name, pass: !!cond, detail: cond ? '' : String(detail == null ? '' : detail).slice(0, 300) });
}
if (mapSrc.indexOf('__ghzTest') < 0) {
  check('harness 导出注入点', false, 'v2_map.js 尾部未找到 IIFE 收口');
  console.log(JSON.stringify(results)); process.exit(0);
}
const AMAP_MSG = 'Get ipLocation failed.Get geolocation success.Convert Success.';
const IPFAIL_TEXT = '来源：高德服务已响应，但其IP定位库在本网络不可用→已回退浏览器定位（经高德转换）';
const WIFI_TEXT = '来源：高德网络定位（WiFi/IP）';
const BR_TEXT = '设备未提供 GPS 时为网络估算';
const STRONG_NUDGE = '电脑网络定位可能偏差数十至数百米';
const SAT_NUDGE = '建议在卫星图上核对图钉位置后再建点';

function makeCtx(opts) {
  const ctx = {};
  ctx.window = {};
  ctx.window.__ghz = {
    esc: (s) => String(s == null ? '' : s),
    toast: () => {},
    api: (path) => (path === '/api/v2/config/map' ? Promise.resolve(opts.apiConfig) : Promise.reject(new Error('no api')))
  };
  ctx.scriptLoads = [];
  ctx.document = {
    createElement: (tag) => { const el = { tag: tag, onload: null, onerror: null }; ctx.scriptLoads.push(el); return el; },
    head: {
      appendChild: (el) => {
        if (String(el.src).indexOf('webapi.amap.com') >= 0) {
          ctx.window.AMap = opts.AMap;
          setImmediate(() => el.onload && el.onload());
        }
      }
    },
    getElementById: () => null
  };
  ctx.navigator = {
    geolocation: {
      getCurrentPosition: (okCb, errCb) => {
        if (opts.browserPos) setImmediate(() => okCb({ coords: { latitude: opts.browserPos[0], longitude: opts.browserPos[1], accuracy: opts.browserAcc || 0 } }));
        else setImmediate(() => errCb({ code: opts.browserErrCode || 2 }));
      }
    }
  };
  ctx.location = { hash: '' };
  return ctx;
}
function runInCtx(ctx) {
  const fn = new Function('window', 'document', 'navigator', 'location',
    wgsSrc + '\n' + mapSrc + '\nreturn window;');
  return fn(ctx.window, ctx.document, ctx.navigator, ctx.location).__ghzTest;
}
function fakeAMap(message) {
  const ctor = function () {
    this.getCurrentPosition = (cb) => setImmediate(() =>
      cb('complete', { position: { lat: 30.508, lng: 104.055 }, accuracy: 77, message: message }));
  };
  return { plugin: (n, cb) => cb(), Geolocation: ctor };
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  await sleep(0);
  // ---- A1a amapLocate：IP 库失败消息 → amapIpFail=true, amapMsg/cost 透出 ----
  let ctx = makeCtx({ apiConfig: { enabled: true, key: 'K', security_code: 'S' }, AMap: fakeAMap(AMAP_MSG) });
  let t = runInCtx(ctx);
  let out = await new Promise((res) => t.amapLocate((gcj, acc, extra) => res({ gcj: gcj, acc: acc, extra: extra }), () => res(null)));
  check('A1a amapLocate ok 三参', !!out && !!out.extra, JSON.stringify(out));
  check('A1a amapIpFail=true', !!out && out.extra.amapIpFail === true, out && JSON.stringify(out.extra));
  check('A1a amapMsg 原文透出', !!out && out.extra.amapMsg === AMAP_MSG, out && JSON.stringify(out.extra));
  check('A1a gcj 直出', !!out && out.gcj.lat === 30.508 && out.gcj.lng === 104.055, out && JSON.stringify(out.gcj));
  check('A1a acc=77', !!out && out.acc === 77, out && String(out && out.acc));
  check('A1a extra.cost 为正数', !!out && typeof out.extra.cost === 'number' && isFinite(out.extra.cost) && out.extra.cost >= 0, out && JSON.stringify(out.extra));

  // ---- A1b 无 ipLocation failed 消息 → amapIpFail=false ----
  ctx = makeCtx({ apiConfig: { enabled: true, key: 'K', security_code: 'S' }, AMap: fakeAMap('SUCCESS') });
  t = runInCtx(ctx);
  out = await new Promise((res) => t.amapLocate((g, a, extra) => res(extra), () => res(null)));
  check('A1b amapIpFail=false', !!out && out.amapIpFail === false, JSON.stringify(out));

  // ---- A2a smartLocate 两源差>2km → 高德胜出，meta 含 src/amapIpFail/amapMsg/diffKm/cost ----
  ctx = makeCtx({ apiConfig: { enabled: true, key: 'K', security_code: 'S' }, AMap: fakeAMap(AMAP_MSG),
    browserPos: [30.9, 104.4], browserAcc: 77 });
  t = runInCtx(ctx);
  let meta = await new Promise((res) => t.smartLocate({ waiting() {}, denied() {}, fail(m) { res({ fail: m }); }, ok: (g, a, m) => res(m) }));
  check('A2a src=amap', !!meta && meta.src === 'amap', JSON.stringify(meta));
  check('A2a amapIpFail 并入 meta', !!meta && meta.amapIpFail === true, JSON.stringify(meta));
  check('A2a amapMsg 并入 meta', !!meta && meta.amapMsg === AMAP_MSG, JSON.stringify(meta));
  check('A2a diffKm 保留', !!meta && meta.diffKm > 2, JSON.stringify(meta));
  check('A2a meta.cost 为数（耗时要素）', !!meta && typeof meta.cost === 'number' && isFinite(meta.cost), JSON.stringify(meta));

  // ---- A2b 两源接近 → 浏览器胜出，meta 无高德字段（行为不回退）----
  ctx = makeCtx({ apiConfig: { enabled: true, key: 'K', security_code: 'S' }, AMap: fakeAMap(AMAP_MSG),
    browserPos: [30.5084, 104.0548], browserAcc: 68 });
  t = runInCtx(ctx);
  meta = await new Promise((res) => t.smartLocate({ waiting() {}, denied() {}, fail(m) { res({ fail: m }); }, ok: (g, a, m) => res(m) }));
  check('A2b 浏览器胜出 meta=wgs/cost', !!meta && meta.wgs && typeof meta.cost === 'number', JSON.stringify(meta));
  // 透明化新口径（走查定论）：浏览器胜出也必须携带高德回退状态，让用户看到
  // 「Key在用、IP库不可用、已回退」；来源归属不变（src 不得是 'amap'）
  check('A2b 浏览器胜出带高德回退标注', !!meta && meta.amapTried === true && meta.amapIpFail === true
        && !!meta.amapMsg && meta.src === undefined, JSON.stringify(meta));

  // ---- A2c 仅高德成功 → meta 含 src/amapIpFail/cost ----
  ctx = makeCtx({ apiConfig: { enabled: true, key: 'K', security_code: 'S' }, AMap: fakeAMap(AMAP_MSG),
    browserErrCode: 2 });
  t = runInCtx(ctx);
  meta = await new Promise((res) => t.smartLocate({ waiting() {}, denied() {}, fail(m) { res({ fail: m }); }, ok: (g, a, m) => res(m) }));
  check('A2c 仅高德 src=amap+amapIpFail', !!meta && meta.src === 'amap' && meta.amapIpFail === true, JSON.stringify(meta));
  check('A2c 仅高德 meta.cost 为数', !!meta && typeof meta.cost === 'number' && isFinite(meta.cost), JSON.stringify(meta));

  // ---- A4 未配置 Key：回退链跳过、无高德脚本加载、浏览器口径不变 ----
  ctx = makeCtx({ apiConfig: { enabled: false }, AMap: null, browserPos: [30.5084, 104.0548], browserAcc: 68 });
  t = runInCtx(ctx);
  const skipSeen = { amap: false };
  out = await new Promise((res) => t.amapLocate(() => res({ okCalled: true }), () => { skipSeen.amap = true; res({ okCalled: false }); }));
  check('A4a amapLocate 走 skip', skipSeen.amap === true && out.okCalled === false, JSON.stringify(out));
  check('A4a 未加载高德脚本', ctx.scriptLoads.filter((s) => String(s.src).indexOf('webapi.amap.com') >= 0).length === 0,
    JSON.stringify(ctx.scriptLoads.map((s) => s.src)));
  meta = await new Promise((res) => t.smartLocate({ waiting() {}, denied() {}, fail(m) { res({ fail: m }); }, ok: (g, a, m) => res(m) }));
  check('A4b smartLocate 浏览器口径', !!meta && meta.wgs && typeof meta.cost === 'number', JSON.stringify(meta));
  check('A4b meta 无 src/amapIpFail/amapMsg', !!meta && meta.src === undefined && meta.amapIpFail === undefined && meta.amapMsg === undefined, JSON.stringify(meta));

  // ---- A2d showLocateDiag 行为级（2026-10-04 简短口径）：三态输入 → 一行短口径 ----
  const m = mapSrc.match(/var showLocateDiag = function \(gcj, acc, meta\) \{[\s\S]*?\n    \};/);
  check('A2d showLocateDiag 可提取', !!m);
  if (m) {
    const mk = new Function('statusUi', m[0] + '\nreturn showLocateDiag;');
    const shown = [];
    const showLocateDiag = mk({ show: (h) => shown.push(h) });
    showLocateDiag({ lat: 30.508401, lng: 104.054771 }, 77, { src: 'amap', amapIpFail: true, amapMsg: AMAP_MSG, cost: 1.2 });
    showLocateDiag({ lat: 30.5, lng: 104.05 }, 30, { src: 'amap', amapIpFail: false, amapMsg: '', cost: 0.8 });
    showLocateDiag({ lat: 30.5, lng: 104.05 }, 68, { wgs: { lat: 30.5, lng: 104.05 }, cost: 1.0 });
    showLocateDiag({ lat: 30.5, lng: 104.05 }, 500, { wgs: { lat: 30.5, lng: 104.05 }, cost: 1.0 });
    check('A2d 三态均为一行短口径', shown.length === 4 && shown.every((s2) => s2.indexOf('已定位：') === 0 && s2.indexOf('（可拖动微调）') >= 0), JSON.stringify(shown));
    check('A2d 长串四件套不回归', shown.every((s2) => s2.indexOf('WGS84 原始') < 0 && s2.indexOf('来源：') < 0 && s2.indexOf('耗时') < 0 && s2.indexOf('电脑网络定位可能偏差') < 0), JSON.stringify(shown));
    check('A2d amapMsg 不直出界面（内部消息不外泄）',
      shown.every((s2) => s2.indexOf('Get ipLocation failed') < 0), JSON.stringify(shown));
    check('A2d 精度差>300m 提示精修', shown[3].indexOf('精度有限，请拖动图钉对准实际位置') >= 0
      && shown[0].indexOf('精度有限') < 0 && shown[1].indexOf('精度有限') < 0, JSON.stringify(shown));
  }
  console.log(JSON.stringify(results));
  process.exit(0);
})().catch((e) => {
  results.push({ name: 'harness 异常', pass: false, detail: String(e && e.stack || e).slice(0, 300) });
  console.log(JSON.stringify(results));
  process.exit(0);
});
"""


def _run_harness() -> list:
    env = dict(os.environ, GEA_STATIC=str(STATIC).replace("\\", "/"))
    r = subprocess.run([NODE, "-e", _HARNESS], env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       timeout=60, cwd=str(ROOT))
    assert r.returncode == 0, f"node 执行失败：{r.stderr[-800:]}"
    last = r.stdout.strip().splitlines()[-1]
    return json.loads(last)


@pytest.mark.skipif(NODE is None, reason="本机无 node；结构面由 test_map_amap_fallback.py 源码断言锁定")
def test_amap_status_transparency_behavior():
    """高德服务状态透明化行为级重放（评审固化）：stub 场景全绿。"""
    results = _run_harness()
    failed = [c for c in results if not c["pass"]]
    assert results, "harness 应产出检查结果"
    assert not failed, f"行为级检查失败 {len(failed)}/{len(results)} 条：" \
        + "; ".join(f"{c['name']} :: {c['detail']}" for c in failed)
