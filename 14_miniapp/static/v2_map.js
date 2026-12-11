// 14_miniapp/static/v2_map.js — 项目内地图与点位（W2：②screen-map ③screen-point ④screen-records）
// 依据：20_docs/项目UI结构设计-定稿.md §四②③④、D6/D9/D11/D14/D15/D18；目标澄清 L27（弱网数据不丢）。
// 地图：vendor Leaflet 1.9.4（/static/assets/leaflet/，零 CDN）；瓦片=高德 webrd 在线
// （GCJ02）；后端点位坐标即 GCJ02 原值（point_routes.py:23-24）→ 标记与瓦片同系免转换。
// 坐标系关键口径：navigator.geolocation 返回 WGS84，必须经 wgs84.js 转 GCJ02 后方可
// 入库/上图（地图点击/图钉微调所得 latlng 已是 GCJ02，免转换）。
(function () {
  'use strict';

  var lv = window.__ghzLevels;
  var wgs = window.__ghzWgs84;
  var $ = function (id) { return document.getElementById(id); };
  // esc：app.js 先于本文件加载（window.__ghz.esc 已在）；本地兜底同实现
  var esc = (window.__ghz && window.__ghz.esc) || function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g,
      function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; });
  };
  // 动态取 api/toast/go：与 v2_ui.js 同口径（auth_ui.js 加载期覆写 api 做 401 兜底）
  function callApi(path, opts, timeoutMs) {
    var f = (window.__ghz && window.__ghz.api);
    return f(path, opts, timeoutMs);
  }
  function toast(msg, ms) {
    if (window.__ghz && window.__ghz.toast) { try { window.__ghz.toast(msg, ms); } catch (e) {} }
  }
  function go(r) {
    if (window.__ghzNav && window.__ghzNav.go) { window.__ghzNav.go(r); return; }
    try { location.hash = '#' + r; } catch (e) {}
  }

  // ====== 地图实例管理（SPA 换屏必须销毁重建，防 Leaflet 实例/定时器泄漏）======
  var MAP = null;   // {map, layer, pid, role:'view'|'pick', focusId, markers, blue, acc}
  var FOCUS_TIMER = null;   // focus 气泡/高亮消退定时器（换屏须清，防操作已销毁地图）

  function destroyMap() {
    if (FOCUS_TIMER) { try { clearTimeout(FOCUS_TIMER); } catch (e) {} FOCUS_TIMER = null; }
    if (MAP && MAP.map) { try { MAP.map.remove(); } catch (e) {} }
    MAP = null;
  }

  // 高德在线瓦片（GCJ02，与点位入库坐标系同源，卫星图不产生偏移）；
  // kind: 'street'=电子路网(webrd style=8) | 'sat'=卫星影像(webst style=6)；
  // D9：瓦片加载失败自动重载重试（不降级）
  function amapTileLayer(kind) {
    var url = kind === 'sat'
      ? 'https://webst0{s}.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}'
      : 'https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}';
    var layer = L.tileLayer(url,
      { subdomains: '1234', maxZoom: 18, minZoom: 4, attribution: '© 高德地图' });
    var fails = 0, timer = null;
    layer.on('tileerror', function () {
      fails++;
      if (fails === 6) {
        var s = $('mapStatus') || $('ptStatus');
        if (s) {
          s.innerHTML = '底图瓦片加载受阻，请检查网络或点击 <button type="button" class="btn-mini ok" onclick="location.reload()">刷新重试</button>';
          s.style.display = 'block';
        }
      }
      if (timer || fails > 24) return;
      timer = setTimeout(function () { timer = null; try { layer.redraw(); } catch (e) {} }, 2500);
    });
    layer.on('tileload', function () { fails = 0; });
    return layer;
  }

  // 地图右下角增强控件（②③通用）：◎ 回到我的定位 + 电子|卫星底图切换。
  // ◎ 仅重定位视图与蓝点，不改选点页图钉坐标（用户走查反馈：挪远后回不去）。
  function buildMapExtras(map, state) {
    var Ctrl = L.Control.extend({
      options: { position: 'bottomright' },
      onAdd: function () {
        var box = L.DomUtil.create('div', 'ghz-mapx');
        box.style.cssText = 'display:flex;flex-direction:column;gap:8px;align-items:flex-end;z-index:500';
        var seg = L.DomUtil.create('div', '', box);
        seg.style.cssText = 'display:flex;border:1px solid #cfd8d5;border-radius:16px;overflow:hidden;'
          + 'box-shadow:0 2px 6px rgba(0,0,0,.18)';
        var bE = L.DomUtil.create('button', '', seg);
        bE.type = 'button'; bE.textContent = '电子';
        var bS = L.DomUtil.create('button', '', seg);
        bS.type = 'button'; bS.textContent = '卫星';
        var loc = L.DomUtil.create('button', '', box);
        loc.type = 'button'; loc.id = 'btnLocateMe'; loc.title = '回到我的定位';
        loc.textContent = '◎';
        var paint = function () {
          var on = 'background:#176B63;color:#fff', off = 'background:#fff;color:#176B63';
          // 20261118 UX 触控热区（DOM 审计 A-tap medium 27px 高 <32）：
          // 电子/卫星分段钮高 27→36（水平 padding 撑宽），#btnLocateMe 38→44
          bE.style.cssText = 'border:0;padding:0 14px;height:36px;font-size:13px;cursor:pointer;'
            + (state.base === 'street' ? on : off);
          bS.style.cssText = 'border:0;padding:0 14px;height:36px;font-size:13px;cursor:pointer;'
            + (state.base === 'sat' ? on : off);
          loc.style.cssText = 'width:44px;height:44px;border-radius:50%;border:1px solid #cfd8d5;'
            + 'background:#fff;color:#176B63;font-size:20px;line-height:1;'
            + 'box-shadow:0 2px 6px rgba(0,0,0,.18);cursor:pointer';
        };
        bE.onclick = function () { state.setBase('street'); paint(); };
        bS.onclick = function () { state.setBase('sat'); paint(); };
        loc.onclick = function () {
          locate({
            waiting: function () { toast('正在定位…'); },
            ok: function (gcj, acc) {
              drawBlueDot(map, gcj, acc);
              try { map.flyTo([gcj.lat, gcj.lng], Math.max(map.getZoom(), 16)); } catch (e) {}
            },
            denied: function () { toast('定位授权被拒：请在浏览器站点设置允许「位置」后重试'); },
            fail: function (msg) { toast(msg); }
          });
        };
        paint();
        L.DomEvent.disableClickPropagation(box);
        return box;
      }
    });
    new Ctrl().addTo(map);
  }

  function buildMap(container, center, zoom) {
    if (!window.L) {
      // D9：Leaflet 库未加载（离线且本地无缓存首访）——不提供降级地图，给刷新重试
      // 入口；返回 null，调用方跳过地图初始化（状态条/表单/点位数据仍可用）
      var box = (typeof container === 'string') ? document.getElementById(container) : container;
      if (box) box.innerHTML = '<div class="map-fatal">地图组件加载失败，请检查网络后 '
        + '<button type="button" class="btn-mini ok" onclick="location.reload()">刷新重试</button></div>';
      return null;
    }
    var map = L.map(container, { zoomControl: true, attributionControl: true });
    map.setView(center, zoom);
    var street = amapTileLayer('street').addTo(map);
    var sat = null;
    var state = { base: 'street' };
    state.setBase = function (kind) {
      if (kind === state.base) return;
      try { map.removeLayer(kind === 'sat' ? street : sat); } catch (e) {}
      if (kind === 'sat') { if (!sat) sat = amapTileLayer('sat'); sat.addTo(map); }
      else { street.addTo(map); }
      state.base = kind;
    };
    buildMapExtras(map, state);
    setTimeout(function () { try { map.invalidateSize(); } catch (e) {} }, 80);
    if (typeof ResizeObserver === 'function') {
      var boxEl = (typeof container === 'string') ? document.getElementById(container) : container;
      if (boxEl) {
        var ro = new ResizeObserver(function () { try { map.invalidateSize(); } catch (e) {} });
        ro.observe(boxEl);
        map.on('unload', function () { try { ro.disconnect(); } catch (e) {} });
      }
    }
    return map;
  }

  // ====== 项目信息（②顶条项目名/③编号预览取 short_name）======
  // short_name 读 GET /projects/{pid}（project_routes.py:87），前端不得自行推导简称
  // （point_routes.py:101-102）；localStorage 缓存弱网兜底（目标澄清 L27）。
  function projCacheKey(pid) { return 'ghz_proj_' + pid; }

  function loadProjectBrief(pid, cb) {
    var cache = null;
    try { cache = JSON.parse(localStorage.getItem(projCacheKey(pid)) || 'null'); } catch (e) {}
    if (cache && cache.name) { cb(cache, true); }
    callApi('/api/v2/projects/' + pid, {}, 15000).then(function (r) {
      var brief = { name: (r.project && r.project.name) || '', short_name: (r.project && r.project.short_name) || '' };
      try { localStorage.setItem(projCacheKey(pid), JSON.stringify(brief)); } catch (e) {}
      cb(brief, false);
    }).catch(function () { if (!cache) cb({ name: '', short_name: '' }, false); });
  }

  // ====== 点位列表（②标记取数面；失败落 localStorage 缓存=弱网数据不丢）======
  function ptsCacheKey(pid) { return 'ghz_points_' + pid; }

  function savePtsCache(pid, points) {
    try { localStorage.setItem(ptsCacheKey(pid), JSON.stringify({ at: Date.now(), points: points })); } catch (e) {}
  }
  function readPtsCache(pid) {
    try { return JSON.parse(localStorage.getItem(ptsCacheKey(pid)) || 'null'); } catch (e) { return null; }
  }

  // ====== 定位（D9 状态机：不降级；授权被拒→引导开启+重试）======
  // geolocation 返回 WGS84 → wgs84.js 转 GCJ02（工单关键修正：不转则整体偏移 300-500m）。
  // 诊断留痕（目标澄清·定位修复 §三1）：转换前留存原始 WGS84、发起即计时，经 ui.ok
  // 第三参 meta 交调用方做五要素显示；②屏等旧调用方只取前两参，签名兼容不受影响
  function locate(ui) {
    if (!navigator.geolocation) { ui.fail('当前浏览器不支持定位'); return; }
    ui.waiting();
    var t0 = Date.now();
    navigator.geolocation.getCurrentPosition(function (pos) {
      var c = pos.coords || {};
      var wgsRaw = { lat: c.latitude, lng: c.longitude };   // 原始 WGS84（转换前留存）
      var gcj = wgs.wgs84ToGcj02(c.longitude, c.latitude);
      ui.ok(gcj, c.accuracy || 0, { wgs: wgsRaw, cost: (Date.now() - t0) / 1000 });
    }, function (err) {
      if (err && err.code === 1) ui.denied();
      else ui.fail(err && err.code === 3 ? '定位超时，请到空旷处重试' : '定位不可用，请重试');
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 20000 });
  }

  // ====== 高德网络定位回退（定位增强 2026-10：电脑 IP 定位错城市的走查反馈）======
  // 高德 JS API 走其自研 WiFi/IP 指纹库（街道级），不经谷歌定位服务；返回坐标天然
  // GCJ02 与点位/底图同源免转换。Key 由 /api/v2/config/map 下发（服务端环境变量
  // AMAP_JS_KEY/AMAP_SECURITY_CODE），未配置时回退链静默跳过、行为与旧版一致。
  var AMAP_CFG_PROMISE = null;
  function amapConfig() {
    if (!AMAP_CFG_PROMISE) {
      AMAP_CFG_PROMISE = callApi('/api/v2/config/map', {}, 10000)
        .then(function (r) { return (r && r.enabled && r.key) ? r : null; })
        .catch(function () { return null; });
    }
    return AMAP_CFG_PROMISE;
  }
  function loadAmap(cfg) {
    return new Promise(function (resolve, reject) {
      if (window.AMap) { resolve(window.AMap); return; }
      if (cfg.security_code) {
        window._AMapSecurityConfig = { securityJsCode: cfg.security_code };
      }
      var s = document.createElement('script');
      // JS API 2.0（高德已把 1.4 加载请求自动升级到 2.0，锁版本无意义）；
      // 2.0 的 Geolocation 仅暴露单一混合定位接口（浏览器+高德IP库）
      s.src = 'https://webapi.amap.com/maps?v=2.0&key=' + encodeURIComponent(cfg.key)
        + '&plugin=AMap.Geolocation,AMap.Geocoder';
      s.onload = function () { window.AMap ? resolve(window.AMap) : reject(new Error('高德JS加载异常')); };
      s.onerror = function () { reject(new Error('高德JS加载失败')); };
      document.head.appendChild(s);
    });
  }
  // amapLocate(ok, skip)：成功回调 ok(gcj, acc, extra)（GCJ02 直出）；任何失败走 skip()。
  // extra={amapIpFail, amapMsg}：把高德服务内部状态透明化（走查定论 2026-10-04：
  // 服务响应 SUCCESS 但 message 含 'Get ipLocation failed...'——高德 IP 定位库在
  // 本网络不可用，高德内部回退浏览器定位再转 GCJ02，结果仍与其一致），调用方
  // （smartLocate→③屏）据此在界面明示「Key 在用、IP 库失败、已回退」
  function amapLocate(ok, skip) {
    var t0 = Date.now();   // 端到端计时（配置链+脚本加载+定位）：高德态诊断「耗时」要素（评审：旧版恒显 '?秒'）
    amapConfig().then(function (cfg) {
      if (!cfg) { skip(); return null; }
      return loadAmap(cfg).then(function (AMap) {
        AMap.plugin('AMap.Geolocation', function () {
          var geo = new AMap.Geolocation({ enableHighAccuracy: false, timeout: 10000, noIpLocate: 0 });
          // 该接口（2.0 唯一接口）：返回即 GCJ02（高德体系内），
          // 不走 wgs84 转换链（转换入口唯一性不破坏）；enableHighAccuracy=false
          // 让高德走自身 IP/WiFi 库而非内嵌浏览器定位（后者正是错值来源）
          geo.getCurrentPosition(function (status, result) {
            if (status === 'complete' && result && result.position
                && isFinite(result.position.lat) && isFinite(result.position.lng)) {
              // status=complete 仍可能带 'Get ipLocation failed.Get geolocation
              // success.Convert Success.' 类内部消息（成功但走了回退路径）；
              // message 截 120 字防异常超长串进界面
              var msg = (result && typeof result.message === 'string') ? result.message : '';
              ok({ lat: result.position.lat, lng: result.position.lng }, Number(result.accuracy) || 0,
                { amapIpFail: /ipLocation failed/i.test(msg), amapMsg: msg.slice(0, 120),
                  cost: (Date.now() - t0) / 1000 });
            } else { skip(); }
          });
        });
      });
    }).catch(function () { skip(); });
  }

  // 两定位相差超过 2km 判定浏览器为「IP 错城市」→ 采用高德（走查实证：本机浏览器
  // 自报"精度77米"但实际错到网络出口城市；自报精度不可信，不能当择优依据）
  // 反向地名回显（正向核对）：AMap.Geocoder 把 GCJ02 坐标翻译成可读地址，
  // 让用户一眼判断定位准不准（用户需求：正向测试，确保准确）。失败静默不阻塞。
  // 竞态防护：只回填「最近一次」定位请求的地址
  var RG_SEQ = 0;
  function reverseGeocode(gcj) {
    var seq = ++RG_SEQ;
    amapConfig().then(function (cfg) {
      if (!cfg) return null;
      return loadAmap(cfg).then(function (AMap) {
        AMap.plugin('AMap.Geocoder', function () {
          try {
            var geo = new AMap.Geocoder({});
            geo.getAddress([gcj.lng, gcj.lat], function (status, result) {
              if (seq !== RG_SEQ) return;   // 过期响应丢弃
              if (status === 'complete' && result && result.regeocode
                  && result.regeocode.formattedAddress) {
                var el = $('ptStatus') || $('mapStatus');
                if (el && /已定位：/.test(el.textContent || '')) {
                  var addr = String(result.regeocode.formattedAddress);
                  el.innerHTML = esc(el.textContent)
                    + '<br><span class="muted-note">📍 附近：' + esc(addr) + '（仅供核对）</span>';
                }
              }
            });
          } catch (e) {}
        });
      });
    }).catch(function () {});
  }

  var LOC_CMP_DIFF_KM = 2;
  function _kmBetween(a, b) {
    var dx = (a.lng - b.lng) * 111 * Math.cos((a.lat + b.lat) / 2 * Math.PI / 180);
    var dy = (a.lat - b.lat) * 111;
    return Math.sqrt(dx * dx + dy * dy);
  }
  // smartLocate(ui)：浏览器定位与高德网络定位并行发起、按距离差择优。
  // - 高德未配置/失败 → 只走浏览器（行为与旧版一致）
  // - 两者都成功：差 ≤2km 采用浏览器（GPS 可能，且耗时已花）；差 >2km 采用高德
  //   （浏览器疑似 IP 错城市——自报精度不可信，不能作为择优依据）
  // - 仅浏览器成功 → 用浏览器；仅高德成功 → 用高德
  function smartLocate(ui) {
    var settled = false;
    var br = null, am = null;
    function finish() {
      if (settled) return;
      settled = true;
      var brOk = !!(br && br.gcj);
      var amOk = !!(am && am.gcj);
      // 高德成功路径 meta：{src:'amap'} 并入 amapLocate 透出的内部状态
      // （amapIpFail/amapMsg/cost）——③屏 showLocateDiag 据此区分「高德IP库直出」
      // 与「IP库失败→高德内部回退浏览器定位」两种来源；择优场景保留 diffKm
      function amMeta(diffKm) {
        var extra = (am && am.extra) || {};
        var m = { src: 'amap', amapIpFail: !!extra.amapIpFail, amapMsg: extra.amapMsg || '' };
        if (extra.cost != null) m.cost = extra.cost;
        if (diffKm != null) m.diffKm = Math.round(diffKm);
        return m;
      }
      // 高德尝试过的内部状态并入被采用值（走查定论：本网络高德IP库失败→回退浏览器，
      // 该状态必须随浏览器值透出，否则用户永远看不到「Key在用但IP库不可用」）
      var amState = (am && am.extra && am.extra.amapMsg)
        ? { amapTried: true, amapIpFail: !!am.extra.amapIpFail, amapMsg: am.extra.amapMsg } : null;
      if (brOk && amOk) {
        var diffKm = _kmBetween(br.gcj, am.gcj);
        if (diffKm > LOC_CMP_DIFF_KM) ui.ok(am.gcj, am.acc, amMeta(diffKm));
        else ui.ok(br.gcj, br.acc, Object.assign({}, br.meta, amState));
      } else if (brOk) {
        ui.ok(br.gcj, br.acc, Object.assign({}, br.meta, amState || (am ? { amapTried: true } : {})));
      } else if (amOk) {
        ui.ok(am.gcj, am.acc, amMeta());
      } else if (br && br.failed) {
        ui.fail(br.msg);
      }
      // 其他组合（am failed 且 br 在途等）：由在途回调再次触发 finish
    }
    // 浏览器定位：失败（非权限拒绝）不立即报错——等高德结果再定性
    var brDone = false;
    locate({
      waiting: ui.waiting,
      denied: function () { brDone = true; settled = true; ui.denied(); },   // 权限拒绝即时反馈（高德不替用户绕授权）
      fail: function (msg) {
        brDone = true;
        br = { failed: true, msg: msg };
        if (am) finish();           // 高德已有结果 → 用高德
        else if (!AMAP_CFG_PROMISE) { settled = true; ui.fail(msg); }   // 未启用高德：按旧口径报错
        // 已启用高德：等它（waiting 由 amapLocate 期间沿用 ui.waiting 提示）
      },
      ok: function (gcj, acc, meta) {
        brDone = true;
        br = { gcj: gcj, acc: acc, meta: meta || {} };
        if (am) finish();
      }
    });
    // 高德网络定位：未配置时 skip 仅标记，不触发 finish（避免抢在浏览器前 settled）；
    // 第三参 extra={amapIpFail,amapMsg} 原样存入 am（finish 时并入高德 meta）
    amapLocate(function (gcj, acc, extra) {
      am = { gcj: gcj, acc: acc, extra: extra || {} };
      if (brDone || br) finish();
    }, function () {
      am = { failed: true };
      if (br) finish();
      // 若浏览器还在途，等它（此时无回退必要，正常等待即可）
    });
    // 兜底：若高德未配置（skip 路径）且浏览器在途，br 完成时 finish 由 ok 触发——已覆盖
  }

  function drawBlueDot(map, gcj, accuracy) {
    if (MAP && MAP.blue) { try { MAP.map.removeLayer(MAP.blue); } catch (e) {} }
    if (MAP && MAP.acc) { try { MAP.map.removeLayer(MAP.acc); } catch (e) {} }
    var dot = L.circleMarker([gcj.lat, gcj.lng], {
      radius: 7, color: '#fff', weight: 2, fillColor: '#1a73e8', fillOpacity: 1
    }).addTo(map);
    // 精度圈封顶 2000m（走查反馈）：IP 粗定位 accuracy 可达数十公里，原样画会
    // 出现遮天大圈，视觉上等同「定位坏了」；圈只示意量级，真实数值挂标签
    var accR = Math.min(Number(accuracy) || 0, 2000);
    var acc = accR > 0 ? L.circle([gcj.lat, gcj.lng], {
      radius: accR, color: '#1a73e8', weight: 1, fillOpacity: 0.08
    }).addTo(map) : null;
    var accM = Math.round(Number(accuracy) || 0);
    dot.bindTooltip(accM > 0 ? ('定位点 · 精度约 ' + accM + ' 米')
      : '定位点', { direction: 'top', offset: [0, -8] });
    if (MAP) { MAP.blue = dot; MAP.acc = acc; }
    return dot;
  }

  // ====== ② 项目内地图 screen-map（定稿 L67-83）======
  // 顶条：← 项目名  👥成员  ⋱筛选导出；地图：D18 着色标记 + 定位蓝点；
  // 底部唯一主按钮【开始判别】→③；点标记→④。
  // focus（云端实测反馈③）：⑧结果行「在地图上查看」跳 #p/{pid}/map?focus={point_id}
  // （v2_ui.renderRoute 解析 query 传入）——标记绘制完成后 flyTo 该点并以气泡+高亮
  // 提示（5 秒后消退）；focus 点不存在（已删/跨项目）时静默跳过，不报错。
  function renderMapScreen(main, pid, focus, from) {
    destroyMap();
    // 来源感知返回（20261210 实测反馈：从「筛选与导出」点击地图查看后，
    // 按 ← 必须回查询中心，而不是弹到项目列表）
    var backTo = (from === 'export') ? ('p/' + pid + '/export') : 'projects';
    var backLabel = (from === 'export') ? '返回筛选与导出' : '返回项目列表';
    main.innerHTML =
      '<div class="map-topbar">'
      + '<button type="button" class="map-back" id="mapBack" aria-label="' + backLabel + '">←</button>'
      + '<span class="map-topbar__name" id="mapProjName">加载中…</span>'
      // 顶栏入口图标配文字（G1）：触屏无 hover，title 不可见；可见文字承担语义，
      // 图标 aria-hidden 避免读屏重复播报（按钮本身带 aria-label）
      + '<span class="map-topbar__ops">'
      + '<button type="button" class="map-op" id="mapMembers" title="成员" aria-label="成员">'
      + '<span class="map-op__ico" aria-hidden="true">👥</span><span class="map-op__txt">成员</span></button>'
      + '<button type="button" class="map-op" id="mapExport" title="筛选与导出" aria-label="筛选与导出">'
      + '<span class="map-op__ico" aria-hidden="true">⋱</span><span class="map-op__txt">筛选导出</span></button>'
      + '</span>'
      + '</div>'
      + '<div class="map-stage">'
      + '<div id="mapBox" class="map-box"></div>'
      + '<div class="map-status" id="mapStatus" style="display:none"></div>'
      + '<div class="map-empty" id="mapEmpty" style="display:none">还没有点位，点开始判别建第一个点</div>'
      + '</div>'
      + '<button type="button" class="btn btn--primary map-cta" id="mapStart">开始判别</button>';

    $('mapBack').onclick = function () { go(backTo); };
    $('mapMembers').onclick = function () { go('p/' + pid + '/members'); };
    $('mapExport').onclick = function () { go('p/' + pid + '/export'); };
    $('mapStart').onclick = function () { go('p/' + pid + '/point'); };

    loadProjectBrief(pid, function (brief) {
      if (!MAP || MAP.pid !== pid) return;   // 在途响应落错屏守卫（评审 W2#1）
      var el = $('mapProjName');
      // 20261118 DOM 审计 B-overflow(high)：手机项目名两行夹断后仍可能被裁——
      // title 挂全名供悬停/长按查看（配合 styles.css .map-topbar__name 两行夹断）
      if (el) { el.textContent = brief.name || '项目地图'; el.title = brief.name || ''; }
      // Stage 3 补传：项目中文名透传 KPI 驾驶舱第 1 格副标题（点位缓存已就绪）
      if (window.V3Workspace && window.V3Workspace.syncFromRecords) {
        try {
          window.__ghzV3ProjName = brief.name || '';
          var c3 = readPtsCache(pid);
          window.V3Workspace.syncFromRecords({ pid: pid, name: window.__ghzV3ProjName },
            (c3 && c3.points) || [], []);
        } catch (e) {}
      }
    });

    var statusUi = {
      show: function (html) { var s = $('mapStatus'); if (s) { s.innerHTML = html; s.style.display = 'block'; } },
      hide: function () { var s = $('mapStatus'); if (s) s.style.display = 'none'; }
    };
    var retryLocate = function () { smartLocate(locUi()); };
    function locUi() {
      return {
        ok: function (gcj, acc) {
          var accM = Math.round(Number(acc) || 0);
          // 无条件明示定位来源与选点口径（走查反馈：电脑网络定位可能"自信地错"，
          // 与其按设备/精度猜，不如统一提醒作业方式）；8 秒后自动收起
          statusUi.show('蓝点 = 浏览器定位（精度约 ' + accM + ' 米）。野外选点请在手机上'
            + '使用（GPS 准确），电脑上请拖动图钉对准位置');
          setTimeout(function () {
            var s = $('mapStatus');
            if (s && s.textContent.indexOf('蓝点 = 浏览器定位') >= 0) s.style.display = 'none';
          }, 8000);
          if (MAP && MAP.map) {
            drawBlueDot(MAP.map, gcj, acc);
            // 20261127 实测反馈（落地效果专家 high #3）：GPS 晚到会抢走用户视野——
            // 首绘已按点位 fitBounds 后，2-3 秒迟到的定位若仍无条件 panTo，会把
            // 项目标记全部推出视野（实测 0/3 可见，恰好抵消本轮 fitBounds 修复）。
            // 规则：只有「视野尚未适配过点位」时才跟随定位；已适配则只画蓝点不移动。
            if (!MAP.fitted) { try { MAP.map.panTo([gcj.lat, gcj.lng]); } catch (e) {} }
          }
        },
        denied: function () {
          statusUi.show('定位授权被拒绝。请在浏览器地址栏的站点设置中允许「位置」权限后'
            + '<button type="button" class="btn-mini ok" id="locRetry">重试定位</button>');
          var b = $('locRetry'); if (b) b.onclick = retryLocate;
        },
        fail: function (msg) {
          statusUi.show(esc(msg) + ' <button type="button" class="btn-mini ok" id="locRetry">重试定位</button>');
          var b = $('locRetry'); if (b) b.onclick = retryLocate;
        },
        waiting: function () { statusUi.show('正在定位…'); }
      };
    }
    smartLocate(locUi());   // D9：进入地图即定位；被拒引导开启，不降级

    // 地图初始化（默认中心：成都附近 GCJ02；有缓存点位则以首点为中心）
    var cached = readPtsCache(pid);
    var center = [30.65, 104.07], zoom = 12;
    if (cached && cached.points && cached.points.length) {
      center = [cached.points[0].lat, cached.points[0].lng]; zoom = 15;
    }
    MAP = { map: buildMap($('mapBox'), center, zoom), layer: null, pid: pid, role: 'view',
            focusId: (focus != null && focus !== '') ? String(focus) : null,
            markers: {}, blue: null, acc: null };

    renderPoints(pid, false);
  }

  // 拉点位并渲染标记（②；fromCache=true 表示本次来自用户点「重试」）
  // 弱网一致性（评审 W2#1）：在途响应落错屏时不得渲染——成功/失败回调均先查屏存活
  function renderPoints(pid, fromCache) {
    var s = $('mapStatus');
    if (s) { s.innerHTML = '正在加载点位…'; s.style.display = 'block'; }   // 在途提示（评审 W2#17）
    callApi('/api/v2/projects/' + pid + '/points', {}, 15000).then(function (r) {
      if (!MAP || MAP.pid !== pid || MAP.role !== 'view') return;   // 屏已切走：丢弃在途响应
      var points = (r && r.points) || [];
      savePtsCache(pid, points);
      drawMarkers(points);
      // Stage 3：地图数据就绪 → 驱动顶部 KPI 驾驶舱（点位兼判别面：高危数按
      // last_urgency 归一化；记录级造价/复核态全量统计在查询中心页提供）
      if (window.V3Workspace && window.V3Workspace.syncFromRecords) {
        try { window.V3Workspace.syncFromRecords({ pid: pid, name: window.__ghzV3ProjName || '' }, points, points); } catch (e) {}
      }
      if (s && s.textContent === '正在加载点位…') s.style.display = 'none';   // 不覆盖定位提示
    }).catch(function (e) {
      if (!MAP || MAP.pid !== pid || MAP.role !== 'view') return;
      var cached = readPtsCache(pid);
      if (cached && cached.points && cached.points.length) {
        // 弱网兜底：上次数据继续可用（目标澄清 L27「本地缓存点位数据保数据不丢」）
        drawMarkers(cached.points, true);
        // 离线提示（评审 W2#16）：旧数据静默渲染易与加载失败混淆
        if (s) { s.innerHTML = '当前为本地缓存数据，网络恢复后自动更新'; s.style.display = 'block'; }
      } else {
        // 错误态带重试入口（评审 W2#14，与①projRetry/④recRetry 同口径）
        var box = $('mapEmpty');
        if (box) {
          box.innerHTML = '点位列表加载失败：' + esc(e.message || '')
            + ' <button type="button" class="btn-mini ok" id="ptsRetry">重试</button>';
          box.style.display = 'block';
          var rb = $('ptsRetry');
          if (rb) rb.onclick = function () { renderPoints(pid, false); };
        }
      }
    });
  }

  // D18 上色：divIcon 标记（编号+色圈，class 由 levels.js 生成=结构断言定位面；
  // 废弃点灰优先于 last_urgency——levels.resolve 内处理）
  // G5 尺寸：16→28px 易点易认（iconAnchor 取 iconSize 一半，否则点位整体偏移）；
  // 20261118 用户反馈「点击定位后，地图上的图标稍微大点嘛，不然看不清」+ DOM 审计
  // A-tap(medium 28<32)：28→44px（视觉圆点 40px≥36、点击区 44≥44），仍须与
  // styles.css 的 .pt-marker/.pt-dot/.pt-label 同步改，只改一处会错位——
  // Leaflet _setIconStyles 会把 iconSize 写成内联 width/height（覆盖 CSS 尺寸）
  // 标签文本收敛（DOM 审计 G-edge medium：桌面溢出视口右缘 178px）：备注名展示截短
  // 到 10 字符（CSS 不做 max-width/省略——宽度截断会触发 B-overflow 审计口径），
  // 完整值挂 title，focus 气泡仍显全名
  function pointIcon(p) {
    var cls = lv.markerCls(p.last_urgency, p.status);
    var code = esc(p.code || '');
    var note = p.note_name ? String(p.note_name) : '';
    var shown = note.length > 10 ? note.slice(0, 10) + '…' : note;
    var full = code + (note ? '·' + esc(note) : '');
    var label = code + (shown ? '·' + esc(shown) : '');
    return L.divIcon({
      className: 'pt-marker-wrap',
      html: '<div class="pt-marker ' + cls + '" data-point-id="' + esc(p.id) + '" data-level="' + esc(p.last_urgency || '') + '">'
        + '<span class="pt-dot"></span><span class="pt-label" title="' + full + '">' + label + '</span></div>',
      iconSize: [44, 44],
      iconAnchor: [22, 22]
    });
  }

  // 标记右缘收敛（20261118 DOM 审计 G-edge medium 清零）：.pt-label 默认向右展开，
  // 未翻转位置（标记左缘 + 46px 偏移 + 标签宽）将越出地图容器右缘时给 .pt-marker
  // 加 --flip（标签改挂标记左侧，styles.css .pt-marker--flip .pt-label）；按未翻转
  // 位置判定避免「翻→量→再翻」抖动。整枚标记滚出容器（左侧留 240px 标签余量：
  // 标记在容器左缘外但标签仍伸入可视区的保留）或贴出视口右缘时挂 .ghz-off 收敛
  // （styles.css 通配把 wrap 与后代 computed opacity 逐层归零——opacity 不继承，
  // 只藏 wrap 挡不住后代自身的可见性判定）。容器 overflow:hidden 本就裁掉这些
  // 标记，视觉等价（不用 display:none：保留 Leaflet 的 tabindex/role 焦点语义与
  // 既有测试的可见性口径，几何测量仍可用）
  function tameMarkerEdges() {
    var map = (MAP && MAP.map) || null;
    if (!map || !MAP.markers) return;
    var box;
    try { box = map.getContainer().getBoundingClientRect(); } catch (e) { return; }
    var vw = window.innerWidth || 0;
    Object.keys(MAP.markers).forEach(function (id) {
      var entry = MAP.markers[id];
      var el = (entry.marker && entry.marker.getElement) ? entry.marker.getElement() : null;
      if (!el) return;
      var r = el.getBoundingClientRect();
      var off = (r.right + 240 < box.left) || (r.left > box.right)
        || (r.right > vw + 4) || (r.bottom < box.top) || (r.top > box.bottom);
      el.classList.toggle('ghz-off', off);
      var badge = el.querySelector('.pt-marker');
      var labelEl = badge ? badge.querySelector('.pt-label') : null;
      if (!badge || !labelEl) return;
      var flip = (r.left + 46 + labelEl.getBoundingClientRect().width) > box.right - 2;
      if (flip !== badge.classList.contains('pt-marker--flip'))
        badge.classList.toggle('pt-marker--flip', flip);
    });
  }

  // Stage 3：KPI 驾驶舱点击联动（high_risk → flyTo 首个高危点弹气泡；
  // pending_review → 飞到首个待判别点位）。挂 window 一次，防地图重绘叠加。
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function' && !window.__ghzV3KpiFilterWired) {
    window.__ghzV3KpiFilterWired = true;
    window.addEventListener('v3:kpi-filter', function (e) {
      var filter = e.detail && e.detail.filter;
      if (!MAP || !MAP.markers) return;
      if (filter === 'high_risk' || filter === 'pending_review') {
        var first = null;
        Object.keys(MAP.markers).forEach(function (id) {
          var entry = MAP.markers[id];
          var lv = String((entry.p && (entry.p.last_urgency || entry.p.urgency)) || '').toUpperCase();
          var hit = (filter === 'high_risk') ? (lv === 'E3' || lv === 'E4') : true;
          if (!first && hit) first = entry;
        });
        if (first) { try { focusPoint(first); } catch (err) {} }
      }
    });
  }

  function drawMarkers(points, offline) {
    if (!(MAP && MAP.map)) return;
    // 跨项目守卫（评审 W2#1）：弱网下 A 项目在途响应落到 B 项目地图屏时丢弃
    // （条目自带 project_id，与当前屏 MAP.pid 比对；两侧统一 String 后比较——
    // 路由捕获的 pid 是字符串、后端 project_id 是数值，直接 !== 恒不等会丢弃全部标记）
    var first = (points || [])[0];
    if (first && String(MAP.pid) !== String(first.project_id)) return;
    var map = MAP.map;
    if (MAP.layer) { try { map.removeLayer(MAP.layer); } catch (e) {} }
    var group = L.featureGroup();
    MAP.markers = {};   // focus 取数面：按点位 id 索引标记（⑧「在地图上查看」flyTo 用）
    (points || []).forEach(function (p) {
      try {
        var mk = L.marker([p.lat, p.lng], { icon: pointIcon(p) }).addTo(group)
          .on('click', function () { go('p/' + p.project_id + '/records/' + p.id); });
        MAP.markers[String(p.id)] = { marker: mk, p: p };
      } catch (e) {}
    });
    group.addTo(map);
    MAP.layer = group;
    // 首访视野适配（20261118 检察复核返工缺陷）：renderMapScreen 初始化中心是成都
    // 默认（仅 localStorage 缓存命中才以首点为中心），新设备/清存储/无痕首访无缓存
    // 时，项目点位远离成都则全部落在地图容器外被 tameMarkerEdges 收敛为 opacity:0
    // ——用户看到空地图，必须手动拖图找点（实测 390/1440 双视口全中）。每屏实例只在
    // 第一次绘制 fitBounds 一次（MAP.fitted 门闩；MAP 在 renderMapScreen 每次重建、
    // destroyMap 清空，换屏重进会重新适配一次属预期），后续重绘（数据刷新/重试/离线
    // 缓存兜底）不得再 fit——用户可能已手动平移，重置视野同样不人性化。在线成功与
    // 离线兜底两条路径都经本函数首绘，门闩天然全覆盖。pad(0.2) 留边、maxZoom 16 防
    // 单点项目过度放大；animate:false 同步落位（tameMarkerEdges 紧随其后按新视野
    // 收敛，几何断言可稳定测）；focus 定位在函数末尾才 flyTo，天然胜出（顺序：先
    // fit 落位 → 后 focus 飞行）。空点位列表不消耗门闩：无可 fit，且刷新出点后仍
    // 允许适配一次（用户在找点，属期望行为）
    if (!MAP.fitted && (points || []).length) {
      // 工程评审：门闩只在 fit 真正成功后置位——若首绘点位含非法坐标（NaN），
      // Leaflet 抛「Bounds are not valid」，此时不得消耗门闩（否则该屏再也不自适应）。
      try {
        map.fitBounds(group.getBounds().pad(0.2), { maxZoom: 16, animate: false });
        MAP.fitted = true;
      } catch (e) {}
    }
    // 右缘收敛：初次落图 + 其后每次平移/缩放落定后重算（挂地图实例一次防重绘叠加）
    if (!map.__ghzTame) { map.__ghzTame = true; map.on('moveend zoomend', tameMarkerEdges); }
    tameMarkerEdges();
    var empty = $('mapEmpty');
    if (empty) {
      if (!(points || []).length) {
        empty.textContent = offline ? '还没有点位（当前为离线缓存）' : '还没有点位，点开始判别建第一个点';
        empty.style.display = 'block';
      } else empty.style.display = 'none';
    }
    // focus 定位（云端实测反馈③）：仅应用一次（重绘不重复弹），点不存在静默跳过
    if (MAP.focusId != null && MAP.markers[MAP.focusId]) {
      var entry = MAP.markers[MAP.focusId];
      MAP.focusId = null;
      focusPoint(entry);
    }
  }

  // focus 高亮：flyTo 该标记 + 气泡显示编号/备注名 + 标记加高亮描边，5 秒后消退
  //（定时器先清后设：连续多次 focus 不叠加；换屏 destroyMap 统一清）
  function focusPoint(entry) {
    var map = (MAP && MAP.map) || null;
    if (!map) return;
    var p = entry.p;
    try { map.flyTo([p.lat, p.lng], Math.max(map.getZoom(), 16)); } catch (e) {}
    var el = (entry.marker.getElement) ? entry.marker.getElement() : null;
    var badge = el ? el.querySelector('.pt-marker') : null;
    if (badge) badge.classList.add('pt-marker--focus');
    var popup = L.popup({ closeButton: false, autoPan: false, offset: [0, -12] })
      .setLatLng([p.lat, p.lng])
      .setContent('<b>' + esc(p.code || '') + '</b>' + (p.note_name ? ' ' + esc(p.note_name) : ''))
      .openOn(map);
    if (FOCUS_TIMER) { try { clearTimeout(FOCUS_TIMER); } catch (e) {} }
    FOCUS_TIMER = setTimeout(function () {
      FOCUS_TIMER = null;
      try { map.closePopup(popup); } catch (e) {}
      if (badge) badge.classList.remove('pt-marker--focus');
    }, 5000);
  }

  // ====== ③ 选点 screen-point（定稿 L85-98，D6：默认一键当前定位）======
  function renderPointScreen(main, pid) {
    destroyMap();
    main.innerHTML =
      '<div class="map-topbar"><button type="button" class="map-back" id="ptBack" aria-label="返回地图">←</button>'
      + '<span class="map-topbar__name">选点</span><span class="map-topbar__ops"></span></div>'
      + '<div class="map-stage">'
      + '<div id="ptMap" class="map-box"></div>'
      + '<div class="pin-overlay" aria-hidden="true"><span class="pin-overlay__pin">📌</span></div>'
      + '<div class="map-status" id="ptStatus" style="display:none"></div>'
      + '</div>'
      + '<div class="card pt-form">'
      + '<button type="button" class="btn btn--primary" id="btnLocate">◎ 定位到当前位置</button>'
      // 主按钮口径登记（评审 W2#15 豁免选项）：定稿③线框本身含两按钮（L89/L93），
      // 「定位到当前位置」承担 L253「默认高亮」验收、「确认建点」承担主任务且初始
      // disabled（disabled 不构成可见双主按钮）；定位成功后为双 primary，属③双主
      // 操作屏的登记豁免（④已按「展开降级」口径处理）
      + '<div class="pt-form__row"><span class="pt-form__k">点位编号</span>'
      + '<span class="pt-form__v" id="ptCode">加载中…</span></div>'
      + '<label class="pt-form__row"><span class="pt-form__k">备注名（选填）</span>'
      + '<input class="proj-input" id="ptNote" type="text" maxlength="50" placeholder="≤50字，如：坡脚排水口"/></label>'
      // 手动输入坐标（目标澄清·定位修复 §三2）：默认折叠的高级项——电脑浏览器定位
      // 走网络估算时绕开定位源偏差的精确建点途径。WGS84 默认勾选（决策 D-B：手持
      // GPS/坐标来源多为 WGS84，入库前转 GCJ02）；不勾选视为已是 GCJ02 直接入库
      + '<details class="pt-manual" id="ptManual" style="margin:10px 0 2px;border:1px solid #dfe7e4;'
      + 'border-radius:8px;padding:8px 12px;background:#fafcfb">'
      + '<summary style="cursor:pointer;font-size:13px;font-weight:600;color:#176B63">高级：手动输入坐标</summary>'
      + '<label class="pt-form__row"><span class="pt-form__k">纬度</span>'
      + '<input class="proj-input" id="ptLatIn" type="text" inputmode="decimal" placeholder="如 30.5109"/></label>'
      + '<label class="pt-form__row"><span class="pt-form__k">经度</span>'
      + '<input class="proj-input" id="ptLngIn" type="text" inputmode="decimal" placeholder="如 104.0523"/></label>'
      + '<div class="pt-form__row" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px">'
      + '<button type="button" class="btn-mini ok" id="ptPaste">解析粘贴</button>'
      + '<label style="display:flex;align-items:center;gap:6px;margin:0">'
      + '<input type="checkbox" id="ptWgsChk" checked/>坐标为 WGS84（GPS/手持设备）</label>'
      + '</div>'
      + '<button type="button" class="btn--soft" id="ptUseCoord" style="width:100%;margin-top:8px">使用此坐标</button>'
      + '<div class="muted-note" style="margin-top:6px">可粘贴「30.5109,104.0523」或「30.5109 104.0523」后点解析粘贴自动拆分</div>'
      + '</details>'
      + '<div class="muted-note" id="ptMsg"></div>'
      + '<button type="button" class="btn btn--primary" id="btnCreate" disabled>确认建点</button>'
      + '</div>';

    $('ptBack').onclick = function () {
      // 返回只消费来路栈、不压栈（经 go() 会把刚离开的屏压回栈，来回跳）
      window.__ghzNavBack('p/' + pid + '/map');
    };

    var statusUi = {
      show: function (html) { var s = $('ptStatus'); if (s) { s.innerHTML = html; s.style.display = 'block'; } },
      hide: function () { var s = $('ptStatus'); if (s) s.style.display = 'none'; }
    };
    // D6：默认高亮「定位到当前位置」一键；坐标缺失不可确认（定稿 L97）
    var latlng = null;
    // 在途定位竞态守卫（评审 W1#1）：③屏进场即自动定位（timeout 10s），用户若在
    // 回调返回前完成手动输入点「使用此坐标」，迟到的回调不得用网络估算值覆盖
    // latlng/平移/状态条；用户再点「定位到当前位置」视为主动改用定位路径，复位标志
    var manualChosen = false;
    // 最近一次定位的诊断上下文：panTo 触发的 moveend 回显走 showPicked 时仍能
    // 带出精度/来源五要素（走查发现：定位诊断被 panTo 的 moveend 即时覆盖丢失）
    // 坐标回显（评审 W2）：误触拖动/定位后有明确反馈，防未察觉偏移即以错误中心建点
    var showPicked = function (c) {
      statusUi.show('已选位置：' + Number(c.lat).toFixed(6) + ','
        + Number(c.lng).toFixed(6) + '（可拖动微调）');
    };
    // 定位成功回显（走查反馈 2026-10-04：五要素长串占屏、看着奇怪——整体删除）。
    // 界面只留一行简短口径；完整诊断（WGS84/来源/高德内部消息）转 console 排查用。
    // 新增反向地名回显（AMap.Geocoder，Key 复用）：显示「📍 附近：地址」供用户
    // 正向核对定位准不准（用户需求：正向测试，确保准确）
    var showLocateDiag = function (gcj, acc, meta) {
      var accM = Math.round(Number(acc) || 0);
      var warn = accM > 300 ? '（精度有限，请拖动图钉对准实际位置）' : '';
      statusUi.show('已定位：' + gcj.lat.toFixed(6) + ',' + gcj.lng.toFixed(6) + warn + '（可拖动微调）');
      if (meta) {
        try { console.log('[定位诊断]', { gcj: gcj, acc: accM, meta: meta }); } catch (e) {}
      }
      if (typeof reverseGeocode === 'function') reverseGeocode(gcj);   // 「📍 附近：地址」正向核对
    };
    var afterLocate = function (gcj, acc, meta) {
      if (manualChosen) return;   // 手动坐标优先：在途自动定位迟到不覆盖（评审 W1#1）
      latlng = gcj;
$('btnCreate').disabled = false;
      if (MAP && MAP.map) { drawBlueDot(MAP.map, gcj, acc || 0); try { MAP.map.panTo([gcj.lat, gcj.lng]); } catch (e) {} }
      showLocateDiag(gcj, acc, meta);   // 简短回显 + 反向地名正向核对
    };
    // 失败态坐标回显（评审 W1#11）：重试期间 latlng 保留上次成功值且建点仍解锁，
    // 状态条补一行当前将使用的坐标，避免用户看不到将以何值建点
    var curCoordNote = function () {
      return latlng ? ('<br>当前将以 ' + Number(latlng.lat).toFixed(6)
        + ',' + Number(latlng.lng).toFixed(6) + ' 建点') : '';
    };
    var locUi = function () {
      return {
        ok: afterLocate,
        denied: function () {
          statusUi.show('定位授权被拒绝。请在浏览器站点设置中允许「位置」权限，'
            + '或展开「高级：手动输入坐标」直接建点'
            + '<button type="button" class="btn-mini ok" id="ptLocRetry">重试定位</button>'
            + curCoordNote());
          var b = $('ptLocRetry'); if (b) b.onclick = function () { smartLocate(locUi()); };
        },
        fail: function (msg) {
          statusUi.show(esc(msg) + '，或展开「高级：手动输入坐标」直接建点'
            + ' <button type="button" class="btn-mini ok" id="ptLocRetry">重试定位</button>'
            + curCoordNote());
          var b = $('ptLocRetry'); if (b) b.onclick = function () { smartLocate(locUi()); };
        },
        waiting: function () { statusUi.show('正在定位…'); }
      };
    };
    $('btnLocate').onclick = function () { manualChosen = false; smartLocate(locUi()); };

    MAP = { map: buildMap($('ptMap'), [30.65, 104.07], 14), pid: pid, role: 'pick', blue: null, acc: null };
    // 图钉微调：拖动地图使中心图钉对准位置（D6 备用路径）。
    // 解锁口径（评审 W2#10，贴合定稿 L97「坐标缺失不可确认」）：latlng 随 moveend
    // 持续更新，但 invalidateSize/setView 同样会 fire moveend——确认建点解锁须
    // 「用户真实拖动/缩放」（dragstart/zoomstart 标记）或「定位成功」，防初始化
    // 自动触发把默认中心（成都）误当用户选点
    var userMoved = false;
    var markUserMoved = function () { userMoved = true; };
    if (MAP.map) MAP.map.on('dragstart', markUserMoved);
    if (MAP.map) MAP.map.on('zoomstart', markUserMoved);
    if (MAP.map) MAP.map.on('moveend', function () {
      var c = MAP.map.getCenter();
      latlng = { lat: +c.lat.toFixed(6), lng: +c.lng.toFixed(6) };   // 地图 latlng 即 GCJ02，免转换
      if (userMoved) {
        $('btnCreate').disabled = false;
        showPicked(latlng);   // 坐标回显（评审 W2）：拖动选点后明示中心坐标
      }
    });
    smartLocate(locUi());   // 默认一键定位（D6）

    // 编号预览：{short_name}-预计（真实编号以 POST 出参为准）
    loadProjectBrief(pid, function (brief) {
      if (!MAP || MAP.pid !== pid || MAP.role !== 'pick') return;   // 在途响应落错屏守卫
      var el = $('ptCode');
      if (el) el.textContent = (brief.short_name || '…') + '-预计';
    });

    var note = $('ptNote');
    note.oninput = function () {
      if (note.value.length > 50) note.value = note.value.slice(0, 50);
    };

    // ====== 手动输入坐标（目标澄清·定位修复 §三2）======
    // 不走 locate()（绕开浏览器定位源偏差）；校验通过才置 latlng 并解锁确认建点，
    // 非法输入 toast 报错且不解锁。WGS84 勾选（默认）→ wgs84ToGcj02 转换后置
    // latlng（建点 POST 仍直用 GCJ02 latlng，后端零改动）；不勾选视为已是 GCJ02
    // 严格数值（评审 W1#3）：拒绝 '30.5109abc' 类 parseFloat 截断穿透；
    // parseCoordPair 自包含内联同款正则——Node 单测按函数体 eval 提取，不得引用外部闭包
    var strictNum = function (s) {
      var t = String(s == null ? '' : s).trim();
      return /^[+-]?\d+(\.\d+)?$/.test(t) ? parseFloat(t) : NaN;
    };
    var parseCoordPair = function (text) {
      var parts = String(text || '').trim().split(/[\s,，、;；]+/).filter(function (s) { return s !== ''; });
      if (parts.length !== 2) return null;
      var NUM = /^[+-]?\d+(\.\d+)?$/;
      var a = NUM.test(parts[0]) ? parseFloat(parts[0]) : NaN;
      var b = NUM.test(parts[1]) ? parseFloat(parts[1]) : NaN;
      if (!isFinite(a) || !isFinite(b)) return null;
      // 顺序容错：纬度在前为工单口径。交换阈值取中国纬度上界 56（wgs84.js outOfChina
      // 上界 55.8271）：中国经度全域 72~137.8 均 >56，凡首值>56 必非中国纬度——
      // 「87.6,43.8」（乌鲁木齐）类西部「经度,纬度」串也能正确交换（评审 W1#2）
      if (Math.abs(a) > 56 && Math.abs(b) <= 56) { var t = a; a = b; b = t; }
      return { lat: a, lng: b };
    };
    var fillManualInputs = function (pair) {
      $('ptLatIn').value = String(pair.lat);
      $('ptLngIn').value = String(pair.lng);
    };
    // 「解析粘贴」：优先读剪贴板拆分填入；剪贴板不可用（HTTP 部署/未授权）时兜底
    // 解析纬度框里直接 Ctrl+V 的「纬度,经度」串——确定性路径，不依赖剪贴板权限
    var splitFromLatField = function () {
      var pair = parseCoordPair($('ptLatIn').value);
      if (!pair) { toast('未解析到坐标：请粘贴「纬度,经度」，如 30.5109,104.0523'); return; }
      fillManualInputs(pair);
      toast('已拆分填入纬度/经度');
    };
    $('ptPaste').onclick = function () {
      if (navigator.clipboard && navigator.clipboard.readText) {
        navigator.clipboard.readText().then(function (t) {
          var pair = parseCoordPair(t);
          if (pair) { fillManualInputs(pair); toast('已解析填入纬度/经度'); }
          else splitFromLatField();
        }).catch(splitFromLatField);
      } else splitFromLatField();
    };
    $('ptUseCoord').onclick = function () {
      var lat = strictNum($('ptLatIn').value), lng = strictNum($('ptLngIn').value);
      if (!isFinite(lat) || !isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) {
        toast('坐标不合法：请输入数值，纬度 -90~90、经度 -180~180；'
          + '若粘贴了整串或经纬颠倒，点「解析粘贴」可自动拆分'); return;
      }
      if (wgs.outOfChina(lng, lat)) {   // 中国范围粗判复用 wgs84.js（境外无偏移、无图可对）
        toast('坐标在中国范围外，请核对是否把经度填进了纬度框'); return;
      }
      var asWgs = $('ptWgsChk').checked;
      var gcj = asWgs ? wgs.wgs84ToGcj02(lng, lat) : { lat: lat, lng: lng };
      latlng = { lat: +gcj.lat.toFixed(6), lng: +gcj.lng.toFixed(6) };   // 与 moveend 回显同精度
      manualChosen = true;   // 在途自动定位迟到后不得覆盖（评审 W1#1）
      $('btnCreate').disabled = false;
      if (MAP && MAP.map) {
        drawBlueDot(MAP.map, latlng, 0);   // 手动坐标无精度概念，画 0 不出精度圈
        try { MAP.map.panTo([latlng.lat, latlng.lng]); } catch (e) {}
      }
      statusUi.show('手动坐标：' + latlng.lat + ',' + latlng.lng
        + (asWgs ? '（已按 WGS84 转换为 GCJ02）' : '')   // 对数口径自明（评审 W1#13）
        + '（请核对卫星图上位置正确）');
    };

    $('btnCreate').onclick = function () {
      var m = $('ptMsg'), btn = $('btnCreate');
      if (!latlng) { m.textContent = '请先定位或拖动地图确认位置'; return; }
      if (btn.disabled) return;   // 防重入（同 W1 创建项目口径）
      btn.disabled = true;
      m.textContent = '建点中…';
      var body = { lat: latlng.lat, lng: latlng.lng };
      var nv = note.value.trim();
      if (nv) body.note_name = nv;
      callApi('/api/v2/projects/' + pid + '/points', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      }, 15000).then(function (r) {
        var p = (r && r.point) || {};
        try {   // 新点并入列表缓存，回②立即可见
          var cached = readPtsCache(pid);
          if (cached && cached.points) { cached.points.push(p); savePtsCache(pid, cached.points); }
        } catch (e) {}
        toast('已建点 ' + (p.code || ''));
        // 定稿§三导航树③→（确认建点）→⑤（W3 评审：⑤已落地，回头对齐导航树，
        // 消除 W2 期「先落④」的时序取舍；新点必为 active，⑤顶部常显挂点）
        go('p/' + pid + '/capture/' + p.id);
      }).catch(function (e) {
        btn.disabled = false;
        var st = (e && e.status != null) ? e.status : null;
        if (st === null) {
          var mm = /^服务器返回 (\d{3})/.exec(String((e && e.message) || ''));
          if (mm) st = +mm[1];
        }
        // 错误序 404/403→400（point_routes.py:13-16）：404 非成员/软删、403 已归档
        if (st === 404) m.textContent = '项目不存在或您已不在该项目中';
        else if (st === 403) m.textContent = '项目已归档，暂不能建点';
        else if (st === 400) m.textContent = '坐标或备注名不合法（备注名≤50字），请调整后重试';
        else m.textContent = '建点失败：' + String((e && e.message) || '');
      });
    };
  }

  // ====== ④ 点位记录 screen-records（定稿 L100-117，D11/D15）======
  // 条目恰为：时间/判别人/紧急等级(带色)/灾种/标签（D15，无修改痕迹）
  function renderRecordsScreen(main, pid, ptid) {
    destroyMap();
    main.innerHTML = '<div id="recBox"><div class="loading"><div class="spinner"></div><div>正在加载点位…</div></div></div>';
    callApi('/api/v2/projects/' + pid + '/points/' + ptid, {}, 15000).then(function (r) {
      drawRecords(pid, ptid, r || {});
    }).catch(function (e) {
      var box = $('recBox');
      if (!box) return;
      // 404/403 按 status 映射中文（本票删点位/删项目同款口径，不透传英文 detail；
      // 404 覆盖「点位已删除」与「非成员」两态，其余保留原文案+重试）
      var st = (e && e.status != null) ? e.status : null;
      var msg = (st === 404) ? '点位不存在或已被删除'
        : (st === 403) ? '无权访问该点位'
        : ('点位加载失败：' + esc(e.message || ''));
      box.innerHTML = '<div class="card"><div class="err-box">' + msg + '</div>'
        + '<button type="button" class="btn btn--primary" id="recRetry" style="margin-top:12px">重试</button></div>';
      var rb = $('recRetry');
      if (rb) rb.onclick = function () { renderRecordsScreen(main, pid, ptid); };
    });
  }

  function drawRecords(pid, ptid, data) {
    var point = data.point || {};
    var records = data.records || [];
    var abandoned = point.status === 'abandoned';
    var title = esc(point.code || '') + (point.note_name ? ' ' + esc(point.note_name) : '');
    var h = '<div class="map-topbar"><button type="button" class="map-back" id="recBack" aria-label="返回地图">←</button>'
      + '<span class="map-topbar__name">' + title + (abandoned ? lv.badgeHtml('', point.status) : '') + '</span>'
      + '<span class="map-topbar__ops">' + (point.can_manage ? '<button type="button" class="map-op" id="recEdit" title="重命名/废弃">✎</button>' : '') + '</span></div>';
    // ✎ 仅建点人可见（can_manage=true；admin 亦 false，point_routes.py:19-22）
    // 删除点位（云端实测反馈②）：仅建点人（同 ✎ 口径）；无判别记录（task_count==0）
    // 可硬删；有记录置灰并提示走废弃（后端 409 code='point_has_records' 兜底）
    var canDel = !(point.task_count > 0);
    if (point.can_manage) {
      h += '<div class="card rec-manage" id="recManage" style="display:none">'
        + '<div class="card__label">点位管理</div>'
        + '<label class="pt-form__row"><span class="pt-form__k">备注名</span>'
        + '<input class="proj-input" id="recNote" type="text" maxlength="50" value="' + esc(point.note_name || '') + '" placeholder="≤50字"/></label>'
        + '<div class="proj-form-actions"><button type="button" class="btn btn--primary" id="recRename" style="width:auto;padding:10px 22px">保存备注名</button>'
        + (abandoned ? '' : '<button type="button" class="btn--soft" id="recAbandon" style="color:var(--danger)">废弃此点位</button>')
        + '<button type="button" class="btn--soft" id="recDelPoint" style="color:var(--danger)"'
        + (canDel ? '' : ' disabled') + '>删除点位</button>'
        + (canDel ? '' : '<span class="muted-note">已有判别记录，请使用废弃</span>')
        + '<span class="muted-note" id="recMsg"></span></div></div>';
    }
    // G2：标题行左「判别记录」右「全选」；每条记录左侧复选框；底部批量导出条
    //（无记录时不渲染批量条：0 条无导出语义，空态只留引导）。
    // 全选默认不勾（导出是重动作，默认 0 选中→按钮置灰，防误触批量下载）
    h += '<div class="card"><div class="rec-head">'
      + '<span class="card__label rec-head__label">判别记录（时间倒序）</span>'
      + (records.length ? '<label class="rec-selall"><input type="checkbox" id="recSelAll"/>全选</label>' : '')
      + '</div><div id="recList"></div></div>';
    if (records.length) {
      // btn--soft 而非 primary：全局规则「每屏底部唯一主按钮」——④ 主按钮是
      // recContinue（管理卡展开时还会降级），导出只能走软按钮，不抢主操作位
      h += '<div class="rec-bulk">'
        + '<button type="button" class="btn btn--soft rec-bulk__btn" id="recExport" disabled>导出所选(0)</button>'
        + '<span class="muted-note" id="recExportMsg"></span></div>';
    }
    if (!abandoned) {
      h += '<button type="button" class="btn btn--primary map-cta" id="recContinue">在此点位继续判别</button>';
      // 废弃点不渲染入口（后端 409 兜底：project_auth.py require_point_for_task
      // 对已废弃点建任务拒绝，评审 W2#20 修正引用）
    }
    var box = $('recBox');
    if (!box) return;   // 悬挂回调守卫（评审 W2#1）：离开④后响应到达不抛 TypeError
    box.innerHTML = h;
    $('recBack').onclick = function () {
      // 返回只消费来路栈、不压栈（经 go() 会把刚离开的屏压回栈，来回跳）
      window.__ghzNavBack('p/' + pid + '/map');
    };

    // 条目：D15 五字段（时间/判别人/等级徽章/灾种/标签）；levels.js 取色
    var list = $('recList');
    if (!records.length) {
      // 空态引导（定稿 L115）；废弃点无 recContinue，引导不得指向不存在的按钮（评审 W2）
      list.innerHTML = abandoned
        ? '<div class="muted-note rec-empty">该点还没判过；点位已废弃，不可再判别。</div>'
        : '<div class="muted-note rec-empty">该点还没判过，点下方按钮完成第一次判别。</div>';
    } else {
      list.innerHTML = records.map(function (rec) {
        // 20261127 用户反馈：标签前的「#」多余，去掉前缀只留灾种词
        var tags = (rec.tags || []).map(function (t) { return '<span class="rec-tag">' + esc(t) + '</span>'; }).join('');
        // 条目可点 → ⑥结果页（W3 评审 high：⑥唯一入口不能只有⑤自动跳转，
        // 否则判别人离开⑥后既无法回看结果也无法再进⑦修改——D2「可再改」闭环）。
        // 非 COMPLETED 任务加状态标注（评审 W3#6 的「禁点或标注」两案取标注案）：
        // 运行态/失败任务进⑥会按占位骨架渲染，标注让用户对内容有正确预期；
        // 全部可点是因为 pytest 进程无法改子进程库的 project_tasks 行——回归锁
        // （QUEUED 造数）与禁点案不能共存，标注案两者兼顾
        var stTag = rec.status === 'COMPLETED' ? ''
          : (rec.status === 'FAILED'
            ? '<span class="rec-tag" style="color:var(--danger)">识别失败</span>'
            : '<span class="rec-tag">识别中…</span>');
        // G2：复选框与条目**并列**（不复用原 button 作外壳）——button 内嵌 input 属
        // 非法/不可聚焦结构（同类陷阱 v2_ui.js:120-121 已登记）。并列后点复选框不会
        // 冒泡到条目按钮，天然满足「勾选不触发行跳转」
        var tid = esc(rec.task_id);
        return '<div class="rec-row" data-task-id="' + tid + '">'
          + '<label class="rec-row__ck"><input type="checkbox" class="rec-ck" data-task-id="' + tid
          + '" title="选择此记录"/></label>'
          + '<button type="button" class="rec-item" data-task-id="' + tid + '">'
          + '<div class="rec-item__meta">' + esc((rec.created_at || '').replace('T', ' ').slice(0, 16))
          + ' · ' + esc(rec.owner_name || '') + stTag + '</div>'
          + '<div class="rec-item__main">' + lv.badgeHtml(rec.urgency || '')
          + ' <b>' + esc(rec.hazard || '—') + '</b> ' + tags + '</div>'
          + '</button></div>';
      }).join('');
      list.querySelectorAll('.rec-item').forEach(function (el) {
        el.onclick = function () { go('p/' + pid + '/result/' + el.dataset.taskId); };
      });
      bindRecordBulkExport(pid);
    }

    var manage = $('recManage');
    if (manage) {
      $('recEdit').onclick = function () {
        var opening = manage.style.display === 'none';
        manage.style.display = opening ? 'block' : 'none';
        // 唯一主按钮（评审 W2，同①「收起」降级口径）：管理卡展开时底部主按钮
        // 降级软按钮，保证任一时刻屏内只有「保存备注名」一个可用主按钮
        var cont = $('recContinue');
        if (cont) cont.className = opening ? 'btn btn--soft map-cta' : 'btn btn--primary map-cta';
      };
      $('recRename').onclick = function () {
        var msg = $('recMsg'), btn = $('recRename');
        if (btn.disabled) return;
        btn.disabled = true;
        msg.textContent = '保存中…';
        callApi('/api/v2/projects/' + pid + '/points/' + ptid, {
          method: 'PATCH', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ note_name: $('recNote').value.trim() })
        }, 15000).then(function () {
          toast('备注名已保存');
          renderRecordsScreen($('main'), pid, ptid);   // 重拉刷新标题
        }).catch(function (e) {
          btn.disabled = false;
          msg.textContent = '保存失败：' + String((e && e.message) || '');
        });
      };
      var ab = $('recAbandon');
      if (ab) ab.onclick = function () {
        // D11：废弃不可逆、记录保留可查（页面内确认框——原生 confirm 在内嵌浏览器
        // 不可用，云端实测反馈），重复废弃后端 409
        if (ab.disabled) return;   // 防重入（评审 W2，同 recRename 口径：在途禁点防重复 POST）
        window.__ghz.confirmBox('废弃后此点位标记变灰、不可再判别，已有记录保留可查。确认废弃？', '废弃')
          .then(function (okd) {
            if (!okd) return;
            var msg = $('recMsg');
            ab.disabled = true;
            msg.textContent = '废弃中…';
            callApi('/api/v2/projects/' + pid + '/points/' + ptid + '/abandon', { method: 'POST' }, 15000)
              .then(function () { toast('已废弃'); renderRecordsScreen($('main'), pid, ptid); })
              .catch(function (e) {
                ab.disabled = false;
                var st = (e && e.status != null) ? e.status : null;
                msg.textContent = (st === 409) ? '该点位已废弃' : ('废弃失败：' + String((e && e.message) || ''));
              });
          });
      };
      // 删除点位（云端实测反馈②）：仅建点人；无记录硬删后回②（标记消失）；有记录
      // 置灰走不到这里（后端 409 兜底，文案与后端 detail 同源）
      var delp = $('recDelPoint');
      if (delp) delp.onclick = function () {
        if (delp.disabled) return;   // 有记录置灰（disabled 拦截），409 为后端兜底
        // 页面内确认框（原生 confirm 在内嵌浏览器不可用，云端实测反馈）
        window.__ghz.confirmBox('删除后此点位及其地图标记将消失（不可恢复）；已有的判别记录保留。确定删除？', '删除')
          .then(function (okd) {
        if (!okd) return;
        var msg = $('recMsg');
        delp.disabled = true;
        if (msg) msg.textContent = '删除中…';
        callApi('/api/v2/projects/' + pid + '/points/' + ptid, { method: 'DELETE' }, 15000)
          .then(function () {
            // 本地缓存同步剔除（弱网兜底缓存不得复活已删点的标记）
            try {
              var cached = readPtsCache(pid);
              if (cached && cached.points) {
                cached.points = cached.points.filter(function (p) { return String(p.id) !== String(ptid); });
                savePtsCache(pid, cached.points);
              }
            } catch (e) {}
            toast('点位已删除');
            go('p/' + pid + '/map');   // 删后返回地图（重拉点位，标记消失）
          })
          .catch(function (e) {
            delp.disabled = false;
            var st = (e && e.status != null) ? e.status : null;
            if (!msg) return;
            if (st === 409) msg.textContent = '该点位已有判别记录，请使用废弃功能';
            else if (st === 403) msg.textContent = '仅点位创建者可删除';
            else if (st === 404) msg.textContent = '点位不存在或已被删除';
            else msg.textContent = '删除失败：' + String((e && e.message) || '');
          });
          });   // confirmBox.then 收口
      };
    }
    var cont = $('recContinue');
    if (cont) cont.onclick = function () { go('p/' + pid + '/capture/' + ptid); };   // W3：带点位进⑤（顶部常显挂点）
  }

  // ====== G2：④记录批量选择（全选/单选/底部导出所选）======
  // 与条目按钮并列渲染（.rec-row 内含 .rec-row__ck + button.rec-item），
  // 复选框点击不冒泡到条目 → 勾选不会触发行跳转；处置函数挂在复选框自身。
  function bindRecordBulkExport(pid) {
    var list = $('recList');
    var btn = $('recExport');
    if (!list || !btn) return;   // 非④屏（悬挂回调）直接退出
    var selAll = $('recSelAll');
    var cks = Array.prototype.slice.call(list.querySelectorAll('.rec-ck'));

    var sync = function () {
      var on = cks.filter(function (c) { return c.checked; });
      btn.disabled = on.length === 0;                   // 0 选中置灰
      btn.textContent = '导出所选(' + on.length + ')';
      cks.forEach(function (c) {
        var row = c.parentNode ? c.parentNode.parentNode : null;   // label → .rec-row
        if (row && row.classList) row.classList.toggle('rec-row--on', c.checked);
      });
      if (selAll) {
        selAll.checked = cks.length > 0 && on.length === cks.length;
        selAll.indeterminate = on.length > 0 && on.length < cks.length;   // 部分选中
      }
    };

    cks.forEach(function (c) {
      // 双保险：复选框点自己时阻止冒泡（并列结构本不会冒到条目按钮，
      // 防未来样式改动把 label 覆盖到条目上后误触发行跳转）
      c.onclick = function (ev) { ev.stopPropagation(); };
      c.onchange = sync;
    });
    if (selAll) {
      selAll.checked = false;
      selAll.indeterminate = false;
      selAll.onchange = function () {
        var on = selAll.checked;
        cks.forEach(function (c) { c.checked = on; });
        sync();
      };
    }
    btn.onclick = function () {
      if (btn.disabled) return;    // 防重入（同 doExport/recRename 口径）
      // 原样发送 rec.task_id 字符串：记录主键即文本（auth_module.py:929
      // `task_id TEXT PRIMARY KEY`，实值形如 ts_6bd10f1e0add），**绝不做类型
      // 转换、绝不臆造整数 id**（契约已按真实主键修正为字符串数组）
      var ids = cks.filter(function (c) { return c.checked; }).map(function (c) {
        return String(c.dataset.taskId || '');
      }).filter(function (v) { return v !== ''; });   // 空 task_id 不送（防脏值进请求体）
      if (!ids.length) return;
      if (ids.length > 500) {      // 契约上限 ≤500（后端 400 兜底，前端先拦）
        toast('单次最多导出 500 条，请减少勾选');
        return;
      }
      exportRecordsXlsx(pid, ids, btn, $('recExportMsg'));
    };
    sync();
  }

  // GET /api/v2/projects/{pid}/records/export.xlsx?task_ids=ts_a,ts_b → xlsx（Blob 下载）
  // 契约（A 侧，G1）：task_ids 为**逗号分隔的文本主键**（1~500 个，实库
  // `project_tasks.task_id TEXT PRIMARY KEY`，形如 ts_6bd10f1e0add —— 绝不做
  // 类型转换、绝不臆造整数 id）；后端出现 task_ids 即按选择集导出（优先于筛选
  // 参数），列 = 既有 13 列 + 末列「现场照片」。
  // Bearer 鉴权；响应 application/vnd.openxmlformats-officedocument.spreadsheetml.sheet，
  // Content-Disposition 文件名带 selected 标记（选择集与筛选两种产物可区分）。
  // 错误语义与筛选导出同源：400 参数 / 403 权限 / 404 记录不存在或跨项目 /
  // 503 依赖缺失（openpyxl）。**前端只按此契约调用，不自造字段**。
  function exportRecordsXlsx(pid, ids, btn, msg) {
    var label = btn.textContent;
    var ctrl = new AbortController();
    var tid = setTimeout(function () { ctrl.abort(); }, 120000);
    btn.disabled = true;
    btn.textContent = '导出中…';
    if (msg) msg.textContent = '';
    // 同 v2_export.fetchBlob 口径：api() 强制 r.json()，下载流走原生 fetch + Bearer
    // （令牌只进 Authorization 头，绝不进查询串——避免进历史/代理日志）
    var base = window.GEOHAZARD_API_BASE || '';
    var q = 'task_ids=' + encodeURIComponent(ids.join(','));
    fetch(base + '/api/v2/projects/' + pid + '/records/export.xlsx?' + q, {
      method: 'GET',
      headers: {
        'Authorization': 'Bearer ' + (window.__ghzToken || '')
      },
      signal: ctrl.signal
    }).then(function (res) {
      clearTimeout(tid);
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (j) {
          var err = new Error('服务器返回 ' + res.status + (j.detail ? '：' + j.detail : ''));
          err.status = res.status;
          err.detail = j.detail || '';
          throw err;
        });
      }
      var cd = res.headers.get('Content-Disposition') || '';
      var m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      var name = '';
      if (m) { try { name = decodeURIComponent(m[1]); } catch (e) { name = ''; } }
      if (!name) { m = /filename="([^"]+)"/i.exec(cd); name = m ? m[1] : ''; }
      if (!name) name = xlsxFallbackName();
      return res.blob().then(function (blob) { return { blob: blob, name: name }; });
    }).then(function (r) {
      var name = String(r.name || '').replace(/[\/:*?"<>|]/g, '_');
      var url = URL.createObjectURL(r.blob);
      var a = document.createElement('a');
      a.href = url; a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
      toast('已导出：' + name);
    }).catch(function (e) {
      clearTimeout(tid);
      var st = Number(e && e.status);
      var text;
      if (e && e.name === 'AbortError') {
        text = '导出超时，请减少勾选条数后重试';
      } else if (st === 400) {
        text = '导出参数不合法（已选记录需为 1~500 条）';
      } else if (st === 403) {
        text = '无权导出该项目记录';
      } else if (st === 404) {
        text = '记录不存在或不属于本项目';
      } else if (st === 503) {
        text = 'Excel 导出组件缺失（openpyxl），请联系管理员';
      } else if (st === 401) {
        // 与 v2_export.doExport 同口径：清 token 回登录页
        try { localStorage.removeItem('ghz_token'); } catch (err) {}
        window.__ghzToken = '';
        location.href = '/login';
        return;
      } else {
        text = '导出失败：' + String((e && e.message) || e);
      }
      if (msg) msg.textContent = text;
      toast(text);
    }).finally(function () {
      // 屏已切走时 btn 可能已脱离文档；恢复文案仍需做（重进④会重建）
      btn.textContent = label;
      btn.disabled = false;
      var list = $('recList');
      if (list) {
        var n = list.querySelectorAll('.rec-ck:checked').length;
        btn.disabled = n === 0;
        btn.textContent = '导出所选(' + n + ')';
      }
    });
  }

  function xlsxFallbackName() {
    var d = new Date();
    var p = function (n) { return (n < 10 ? '0' : '') + n; };
    return 'records_selected_' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
      + '_' + p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds()) + '.xlsx';
  }

  // 导出给 v2_ui.js 调度
  window.__ghzV2Map = {
    destroyMap: destroyMap,
    renderMapScreen: renderMapScreen,
    renderPointScreen: renderPointScreen,
    renderRecordsScreen: renderRecordsScreen
  };
})();
