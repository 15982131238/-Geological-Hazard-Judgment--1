#!/usr/bin/env bash
# =====================================================================
# 16_scripts/verify_deploy_101.sh — 云端部署后验收（工单 W3；【本机】运行）
# 用法：bash 16_scripts/verify_deploy_101.sh
# 前置：本机能解析 https://geologicaldisaster.jtsjai.host 且已配好到
#       ubuntu@101.43.95.84 的 ssh 免密（只读操作，不做任何写入）。
# 验收项：① 首页 HTTPS 200；② index.html 含 v2_map 新版本（>=21，W2 查询中心起）
#        ③ /api/v2/config/map 未认证 → 401（路由在位且挂鉴权，app_v2.py router guard）
#        ④ ssh 只读打印 users 计数（sqlite mode=ro，零写入）
# =====================================================================
set -euo pipefail

BASE='https://geologicaldisaster.jtsjai.host'
SSH_TARGET='ubuntu@101.43.95.84'
APP='/home/ubuntu/desktop/地质灾害辅助系统'
MIN_V2MAP=21    # W2 工单起前端进入查询中心版（本票交付 v2_map v22；只升不降）
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

log() { echo "[verify $(date '+%F %T')] $*"; }
fail() { echo "验收失败：$*"; exit 1; }

# ====== ① 首页 HTTPS 200，并留存 index.html 供版本检查 ======
CODE="$(curl -sS --max-time 15 -o "$TMP" -w '%{http_code}' "$BASE/")" \
  || fail "无法连接 $BASE（网络/DNS/证书/超时）"
[[ "$CODE" == '200' ]] || fail "首页 HTTP ${CODE}（期望 200）"
log "① 首页 HTTPS 200 ✅"

# ====== ② index.html 含 v2_map 新版本（提取 ?v= 数字，只升不降） ======
V="$(grep -oE 'v2_map\.js\?v=[0-9]+' "$TMP" | head -n 1 | grep -oE '[0-9]+$' || true)"
[[ -n "$V" ]] || fail "index.html 未找到 v2_map.js?v=N 版本化引用（可能是旧缓存页）"
# 十进制强解（10#$V）：防前导零（如 ?v=08）被按八进制解析报 base 错误
if (( 10#$V < MIN_V2MAP )); then
  fail "v2_map 版本过旧：v${V}（期望 >= v${MIN_V2MAP}，W2 查询中心版）"
fi
log "② index.html v2_map v${V}（>= v${MIN_V2MAP}）✅"

# ====== ③ /api/v2/config/map 未认证 → 401（存在性 + 鉴权挂载双重确认） ======
CODE2="$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' "$BASE/api/v2/config/map")" \
  || fail "无法连接 $BASE/api/v2/config/map（网络/DNS/证书/超时）"
[[ "$CODE2" == '401' ]] \
  || fail "/api/v2/config/map 未认证返回 ${CODE2}（期望 401；200=鉴权被绕过、404=路由缺失）"
log "③ /api/v2/config/map → 401（路由在位且挂鉴权）✅"

# ====== ④ ssh 只读打印 users 计数（sqlite mode=ro，零写入） ======
log "④ ssh ${SSH_TARGET} 只读查询 users 计数"
# BatchMode：免密未配置时立即失败（不挂起等密码）；远端命令仅只读 SELECT
ssh -o BatchMode=yes -o ConnectTimeout=10 "$SSH_TARGET" "python3 -c 'import sqlite3; c=sqlite3.connect(\"file:${APP}/11_runtime/users.db?mode=ro\", uri=True); print(\"users 计数:\", c.execute(\"SELECT COUNT(*) FROM users\").fetchone()[0]); c.close()'" \
  || fail "ssh 只读查询 users 计数失败（检查免密登录/路径）"

log "验收全部通过 ✅"
