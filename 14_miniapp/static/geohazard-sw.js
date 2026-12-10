// geohazard-sw.js - PWA Service Worker
// v6：ASSETS 预缓存改为带 ?v= 的完整 URL（评审 W2：Cache.match 默认含 query 精确
// 匹配，无 ?v= 的预缓存条目永远命中不了 index.html 的版本化请求）。⚠ 维护口径：
// index.html 每次 bump 静态资源 ?v=N，必须同步更新下面 ASSETS 的对应条目并 bump
// CACHE（否则预缓存形同虚设，离线兜底退化为仅运行时缓存）。
// 应用页作用域：index.html 以 {scope:'/'} 注册，后端对 SW 文件下发
// Service-Worker-Allowed: /（app.py），否则默认作用域仅 /static/ 管不到主入口。
const CACHE = 'geohazard-v65';   // v65：文案与返回路径修复（五态第二态「AI初判」改名「初始智能判断」；查询中心→地图查看后 ← 回「筛选与导出」而非项目列表，带 ?from=export来源；bump v2_map v32/v2_ui v11/v2_export v17/v3_workspace v4/v3_result_enhance v4）   // v64：固定式工作台骨架   // v64：固定式工作台骨架（桌面顶栏/侧栏钉死视口，仅内容区滚动——修「下滚时左侧菜单跟着跑」；v3_layout v2，移动端维持既有横滑模式）   // v63：四景背景系统   // v63：四景背景系统（登录 bg-login / 工作区 bg-workspace【默认兜底】/ 管理统计 bg-admin / 个人中心 bg-profile，auth_ui.js 按路由组 data-route-group 自动切换）；资源 bump：v3_theme v6 / auth_ui v28；bg-1.jpg 退役   // v61：地图与进入画面修复   // v61：地图与进入画面修复（SW fetch 加跨域守卫——高德瓦片/JS API 等跨域请求一律直通网络，不再被 SW 拦截（灰屏根因）；登录页恢复 bg-1.jpg 实景背景并回归预缓存；资源 bump：styles v47/tokens v2/v3_theme v4/v3_workspace v3/v2_map v31/v2_capture v8/v2_ui v10；后端润色门槛 30→8 字并放行 [现场工况：…] 前缀）   // v60：Stage 6 收口（发布包密钥扫描误报修复——.v3-risk-badge 的 "sk-badge" 子串被 sk-[A-Za-z0-9_-]{10,} 误判为 API key，重命名 v3-level-badge；v3_theme css v3 / v3_result_enhance js v3 同步递增）   // v59：Stage 6 终审实机修复（v3_result_enhance js v2——annotations 契约归一化 {items:[...]}（原 r.annotations 非数组致真实链路 SVG 标注器永不挂载）+ 复核人 None 兜底 + 重复留痕卡去重 + 隐藏/显示标注按钮）+ 后端复核人姓名修复（project_auth.current_user 返回 {uid,role,name}，原运算符优先级致 reviewer="None"）   // v58：Stage 6 过程透明流+图文联动（登记：v2_result v9/v3_result css v1/v3_result_enhance js v1——SSE 5步透明流/照片SVG病害标注双向联动/规范胶囊溯源抽屉/50ms确定性重算/红蓝留痕卡；新增 css/v3_result.css?v=1 与 js/v3_result_enhance.js?v=4）；v57：任务A微修（v3_field_capture js v3/v2_capture v7——EXIF测距同基准契约+离线草稿≥20条quotaWarning）   // v57：任务A微修（登记：v3_field_capture js v3/v2_capture v7——EXIF测距同基准契约注释+离线草稿≥20条quotaWarning温和提醒；测距实现本已同系GCJ02比对，351m系测试造数混系假象）；v56：Stage 4.1 实战闭环补强（登记：v3_field_capture js v2——haversineMeters/isNetworkOfflineError/syncAllDrafts 并发锁+401熔断；v2_capture v6——refreshStage4CaptureUi 单一真相源/EXIF(WGS84)标注+>50m距离提示/切点位清零防串台/主提交断网自动转存草稿）   // v56：Stage 4.1 实战闭环补强（登记：v3_field_capture js v2——haversineMeters/isNetworkOfflineError/syncAllDrafts 并发锁+401熔断；v2_capture v6——refreshStage4CaptureUi 单一真相源/EXIF(WGS84)标注+>50m距离提示/切点位清零防串台/主提交断网自动转存草稿）；v55：Stage 4 外业极简采图（v2_capture v5/v3_capture css v1/v3_field_capture js v1）   // v55：Stage 4 外业 15 秒极简采图（登记：v2_capture v5/v3_capture css v1/v3_field_capture js v1；新增 css/v3_capture.css?v=1 与 js/v3_field_capture.js?v=1——EXIF 自动读坐标+智能压图+3槽引导+8工况胶囊+离线草稿箱）；v54：Stage 3 工作台骨架（登记：v2_map v30/v2_export v16/v2_ui v9/v3_theme v2/v3_layout v1/v3_workspace v2/v3_capture css v1/v3_field_capture js v2/v2_capture v6；新增 css/v3_layout.css?v=1 与 js/v3_workspace.js?v=1，v3_theme v2——补 BEM 蓝白覆盖；theme-color/manifest 换 #0F294A/#F4F7FA；KPI 驾驶舱+右侧460px复核抽屉+移动端单手底栏挂载）   // v54：Stage 3 工作台骨架（登记：v2_map v30/v2_export v16/v2_ui v9/v3_theme v2/v3_layout v1/v3_workspace v2/v3_capture css v1/v3_field_capture js v2/v2_capture v6；新增 css/v3_layout.css?v=1 与 js/v3_workspace.js?v=1，v3_theme v2——补 BEM 蓝白覆盖；theme-color/manifest 换 #0F294A/#F4F7FA；KPI 驾驶舱+右侧460px复核抽屉+移动端单手底栏挂载）；v53：Stage 2 蓝白工程视觉（新增 css/tokens.css?v=1 与 css/v3_theme.css?v=1，styles v46；移除 bg-1/2/5.jpg 预缓存条目——背景大图退役，浏览器对 bg-*.jpg 发出 0 次请求）；v52：标签「#」前缀彻底清除（捕获/编辑/筛选 chips 4 处）+ 登录回车提交（btnLogin type=submit）；v51：三方评审实测修复（标记实心方块/GPS抢视野/登录防重入/from=export返回）；v50：查询中心行信息层级（标签去#前缀/人员右侧/删说明小字）   // v53：Stage 2 蓝白工程视觉（新增 css/tokens.css?v=1 与 css/v3_theme.css?v=1，styles v46；移除 bg-1/2/5.jpg 预缓存条目——背景大图退役，浏览器对 bg-*.jpg 发出 0 次请求）；v52：标签「#」前缀彻底清除（捕获/编辑/筛选 chips 4 处）+ 登录回车提交（btnLogin type=submit）；v51：三方评审实测修复（标记实心方块/GPS抢视野/登录防重入/from=export返回）；v50：查询中心行信息层级（标签去#前缀/人员右侧/删说明小字）   // v52：标签「#」前缀彻底清除（捕获页/编辑页/查询中心筛选 chips 剩余 4 处）+ 登录回车可提交（btnLogin type=button→submit、移除重复 onclick 防双触发）；styles v45/v2_export v14/v2_capture v4/v2_edit v3）；v51：三方评审实测修复（标记实心方块/GPS抢视野/登录防重入等）   // v51：三方评审实测修复（排版/工程/落地专家）：①地图标记实心彩色方块（.lv-e* 全局背景色泄漏到 44px 标记容器→.pt-marker{background:none}）②查询中心→结果页返回跑错地方（带 ?from=export，顶栏←回查询中心）③GPS 晚到抢走视野（已 fitBounds 时定位只画蓝点不 panTo，避免 0/3 标记可见）④登录按钮无防重入（连点 5 次发 5 次请求→LOGIN_BUSY 门闩）；styles v44/auth_ui v26/v2_result v8/v2_export v13/v2_map v29）；v50：查询中心行信息层级（标签去#前缀/人员右侧/删说明小字）   // v50：查询中心行信息层级（用户反馈「#滑坡 为什么还有#这种符号」「勾选记录后可批量导出或删除；改变筛选会清空已选这种小字就不需要了」「导出Excel与导出所选均含末列备注照片（13列+备注）这种小字不需要」）：标签去「#」前缀（v2_export/v2_result/v2_map 三处）、行主行改「等级徽章+灾种+标签」+识别人员右侧（.exp-row__who）、删除 expModeHint 说明小字与选中数为0时的提示小字（保留已选N条/超限/错误等状态反馈）；styles v43/v2_export v12/v2_result v7/v2_map v28）；v49：全局排版与导航字号（用户反馈「整体排版和点击进入不够人性化」分支C）：.topbar__sub 顶栏副标题全视口 ≥12px（桌面 11→12、手机档 10→12，F-font 审计 11 条清零）、手机档 .sidenav button min-height 42→44（A-tap low 15 条清零；styles v42）   // v49：全局排版与导航字号（用户反馈「整体排版和点击进入不够人性化」分支C）：.topbar__sub 顶栏副标题全视口 ≥12px（桌面 11→12、手机 ≤768px 10→12，DOM 审计 F-font 11 条清零）、手机档 .sidenav button min-height 42→44（我的项目/个人信息/退出登录 364x42→44 达建议值，字号 13px 保留 ≥12，A-tap low 15 条清零；styles v42）；v48：首访无缓存点位全部落在容器外的 fitBounds 修复（新设备/清存储/无痕首访无 localStorage 点位缓存时初始化中心为成都默认，项目点位远离成都则标记全滚出地图容器被 ghz-off 收敛为 opacity:0，用户看到空地图须手动拖图找点；drawMarkers 每屏第一次绘制 fitBounds 一次（MAP.fitted 门闩，重绘不重置视野），pad 0.2+maxZoom 16+animate:false；同步修 ghz-off 收敛遗漏的 pointer-events:none——opacity:0 不脱离 hit-test，透明标记叠在可见标记上会拦截点击跳错记录页；v2_map v27/styles v41）；v47：项目地图页 DOM 审计阻塞项清零（用户反馈「点击定位后，地图上的图标稍微大点嘛，不然看不清」）：标记 28→44px/圆点视觉 40px≥36 点击区 44、标签收敛（备注截短 10 字+title+贴右缘翻转到标记左侧 --flip、滚出容器的标记 opacity:0）、#mapProjName 两行夹断+title（B-overflow high）、Leaflet 缩放钮 30→44、attribution「Leaflet」链 51x14→可点 ≥32（BSD 保留只放大不删）、电子/卫星钮高 27→36、#btnLocateMe 38→44、.map-op 40→44；styles v40/v2_map v26）；v46：UX 触控热区（DOM 审计 A-tap high 清零：复选框/单选/全选本体 13/18→36px≥32 硬门禁+20px 自绘视觉、.proj-del 42x22→44x40、.map-back→40、#fltChips 33→44、.hist-del→36；styles v39/auth_ui v25）；v45：导出统一 14 列（13+末列「备注」上传图片，两模式均含）+ 全表居中（record_routes，v2_export v11）；v44：查询中心底部动作组改随文卡片（去 fixed/spacer）+ 管理区 7 处原生 confirm 改页内确认框（v2_export v10/auth_ui v24/styles v38）   // v44：查询中心底部动作组改随文卡片（去 fixed/spacer）+ 管理区 7 处原生 confirm 改页内确认框（v2_export v10/auth_ui v24/styles v38）；v43：G1 ⑧批量操作 RCA 修复 #3/#4/#5/#6/#7/#8/#11（列表失败清选择集/全选 pending 禁改选/定稿可导出不可删的 FROZEN 语义拆分/底部固定动作组/主按钮动态文案/ts_ 正则含 -_/55 行全选导出覆盖；v2_export v9/styles v37）；v42：G3 ⑥结果页删除冗余底部「返回点位记录」按钮（顶栏 resBack 保留，v2_result v6）；G1 ⑧查询中心批量勾选/全选/行与批量删除/导出所选；G1 打回修复（弱网查询代际/加载态+截断提示 500/5000 三档；DELETE records?task_ids=，v2_export v8/styles v36）；v41：G3 ⑥现场照片区块（image-refs→Bearer blob 缩略图/放大/降级，v2_result v5）；v40：G2 ⑩邀请页部门联动（选部门即查候选 + 「全部成员」清除筛选，v2_invite v5）；v39：G1「导出所选」docx zip → xlsx 选择集（GET export.xlsx?task_ids=…，13 列+末列「现场照片」；v2_map v25）；v38：G1 顶栏图标配文字+G2 ④记录批量选择/导出所选(docx zip，v39 起改 xlsx)+G4 查询中心查看结果直达+G5 标记放大 28px（v2_map v24/v2_export v6/styles v35）；v37：再次识别按钮+L0缺费明示（v2_result v4/app.js v31）+依据说明常显；v36：confirm→页面内确认框（内嵌浏览器原生confirm不可用致删除无反应）   // v35：⑧往返保留筛选+截断按total精判+结果列表失败重试+④加载失败中文映射（v2_export v5/v2_map v22）；v34：删除项目/删除点位入口+⑧查询中心结果列表+②focus定位（v2_ui v7/v2_map v21/v2_export v4/styles v34）；v33：透明标注（浏览器胜出也携带高德回退状态，v2_map v19）；v31：W1评审修复（nudge按回退态细分强纠偏+amapLocate计时cost透出，v2_map v18）；v30：高德服务状态透明化（amapLocate透出amapIpFail/amapMsg+③屏来源两态文案，v2_map v17）；v29：诊断不被panTo回显覆盖（showPicked复用诊断上下文，v2_map v16）；v28：高德2.0 getCurrentPosition（IP库路径，enableHighAccuracy=false，v2_map v15）；v27：修高德2.0无getLngLatLocation致回退静默失效（锁1.4.15+接口兜底，v2_map v14）；v26：修 finish 单源空指针（skip 路径卡死）+Key 加载链修正（.geohazard_env）；v25：smartLocate 并行择优（差>2km判IP错城市采高德）；v24：高德网络定位回退接入（smartLocate+config/map下发，v2_map v11）；v23：W1 评审修复（在途定位不覆盖手动坐标+严格数值解析+交换阈值56+GCJ02口径自明+失败态手动指引，v2_map v16）；v22：③定位诊断五要素显示+手动输入坐标（v2_map v9）；v21：定位口径统一明示（蓝点=浏览器定位+野外用手机/拖图钉提醒，v2_map v8）；v20：定位来源按设备明示（v2_map v7）；v19：定位来源明示（v2_map v6）；v18：定位可信度反馈（蓝点精度标签+精度圈封顶2km+选点页精度提示，v2_map v5）；v17：地图增强（◎回到定位+电子|卫星底图切换，v2_map v4）；v16：走查修复（result 页 record 生效值覆盖报告原值，v2_result v3）；v15：走查修复（capture URL 直进解禁主按钮，v2_capture v3）；v14：W6 收口（members/invite v3 收尾）；v13：W5 评审修复（红点单落点/错误文案 esc/409 补码）；v12：W4 评审修复（v2_export v3）
const ASSETS = [
  '/static/styles.css?v=47', '/static/css/tokens.css?v=2', '/static/css/v3_theme.css?v=6', '/static/css/v3_layout.css?v=2', '/static/css/v3_capture.css?v=1', '/static/css/v3_result.css?v=1',
  '/static/app.js?v=31', '/static/auth_ui.js?v=28',
  '/static/js/v3_workspace.js?v=4', '/static/js/v3_field_capture.js?v=3', '/static/js/v3_result_enhance.js?v=4',
  '/static/v2_ui.js?v=11',
  '/static/assets/leaflet/leaflet.js?v=1', '/static/assets/leaflet/leaflet.css?v=1',
  '/static/assets/bg-login.jpg', '/static/assets/bg-workspace.jpg',
  '/static/assets/bg-admin.jpg', '/static/assets/bg-profile.jpg',
  '/static/levels.js?v=1', '/static/wgs84.js?v=1', '/static/v2_map.js?v=32',
  '/static/v2_capture.js?v=8', '/static/v2_result.js?v=9', '/static/v2_edit.js?v=3',
  '/static/v2_export.js?v=17',
  '/static/v2_members.js?v=4', '/static/v2_invite.js?v=5',
  '/static/icons/icon-192.png', '/static/icons/icon-512.png'
];
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});
self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET' || e.request.mode === 'navigate') return; // 页面导航直通网络
  // 跨域一律直通（地图瓦片与第三方地图 API 等外部域名）：
  // SW 缓存只服务同源静态资源；否则一旦跨域策略/网络抖动，.catch 兜底会把
  // 首页 HTML 当成图片/脚本返回，地图灰屏、外部接口全坏（20261209 实测）
  try { if (new URL(e.request.url).origin !== self.location.origin) return; } catch (err) { return; }
  // API 全部直通（W3 评审 high：cache-first 会冻结 ⑤轮询/⑥取数——GET
  // /api/v2/analysis-tasks/{id} 首响应被缓存后状态永远停在 ANALYZING，且刷新
  // 无法自愈）；/polish 同为模型接口。仅静态资源走缓存。
  if (e.request.url.includes('/api/') || e.request.url.includes('/polish')
      || e.request.url.includes('/analyze') || e.request.url.includes('/auth')) return;
  e.respondWith(caches.match(e.request).then((cached) => cached || fetch(e.request).then((res) => {
    if (res.ok) { const cp = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, cp)); }
    return res;
  }).catch(() => caches.match('/'))));
});
self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    // 清理旧版本缓存
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
    // 立即接管已打开页面：没有这一句，skipWaiting 激活的新 SW 要等下一次刷新
    // 才控制页面，用户会停在「旧页面 + 新缓存」的混搭态（20261209 实测反馈
    // 「界面乱糟糟」根因——版本连跳 v58→v60 时中间态持续一整轮刷新周期）
    await self.clients.claim();
  })());
});
