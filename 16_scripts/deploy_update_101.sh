#!/usr/bin/env bash
# =====================================================================
# 16_scripts/deploy_update_101.sh — 云端 update-only 部署（工单 W3，评审加固版）
# 目标服务器：ubuntu@101.43.95.84（本脚本在【服务器上】以 root 执行）
# 用法：编排方先从当前仓库 HEAD 重新构建 release zip 并上传 /tmp/ghz_upd.zip
#   （历史 dist 包不含 W1/W2 修复——脚本 step2 的内容断言会把陈旧包挡下），
#   然后 root 运行：bash /home/ubuntu/deploy_update_101.sh
#
# 红线（update-only）：绝不触碰 11_runtime/、17_运行数据/、17_config/.env
# 现有密钥、07_kb_index/、05_standards/、09_model/、02_skills/。
# 部署面四个目标：13_backend/、03_core/、14_miniapp/static/、requirements.txt。
# （20261009：03_core 纳入——造价引擎参数提取/提示词互斥修复位于该目录，
#   只改 13_backend 不 ship 03_core 会让"空架子/缺金额"修复在线上不生效。）
# 先备份再覆盖：时间戳 tar 备份 + 旧 13_backend 整目录挪走 + .env 追加前快照。
# 停服窗口收窄：.env 追加与 pip 安装（对运行中服务均安全、start 时才读取）全部
# 前移到 systemctl stop 之前；窗口内只剩 mv+cp+rsync。trap 失败钩子保证异常退出
# 时恢复旧后端并拉起服务，不留「服务停止」的中间态。
# =====================================================================
set -euo pipefail

APP='/home/ubuntu/desktop/地质灾害辅助系统'
ZIP='/tmp/ghz_upd.zip'
SERVICE='geohazard'
PORT=1003                       # 17_config/config.yaml backend.port（系统完整说明文档.md:93）
TS="$(date +%Y%m%d_%H%M%S)"
BACKUP="/home/ubuntu/backup_pre_deploy_${TS}.tar.gz"
OLD_DIR="/home/ubuntu/old_13_backend_${TS}"
OLD_CORE="/home/ubuntu/old_03_core_${TS}"
ENV_BAK="/home/ubuntu/env_pre_${TS}.bak"
STAGE="$(mktemp -d /tmp/ghz_stage_XXXXXX)"
KEEP=3                          # 部署产物保留份数（backup/old_13_backend 各最近 3 份）
MIN_V2MAP=21                    # staged index 的 v2_map 版本下限（W2 查询中心起）
SERVICE_STOPPED=0
MOVED_OLD=0
MOVED_CORE=0

cleanup_on_fail() {
  local rc=$?
  if [[ $rc -ne 0 && $SERVICE_STOPPED -eq 1 ]]; then
    echo "[rollback] 部署失败（exit ${rc}）：恢复旧后端并拉起服务"
    if [[ $MOVED_OLD -eq 1 ]]; then
      rm -rf "$APP/13_backend"           # 半新代码不留在线上
      [[ -d "$OLD_DIR" ]] && mv "$OLD_DIR" "$APP/13_backend"
      echo "[rollback] 旧 13_backend 已复位"
    fi
    if [[ $MOVED_CORE -eq 1 ]]; then
      rm -rf "$APP/03_core"
      [[ -d "$OLD_CORE" ]] && mv "$OLD_CORE" "$APP/03_core"
      echo "[rollback] 旧 03_core 已复位"
    fi
    systemctl start "$SERVICE" || echo "[rollback] 警告：服务拉起失败，需人工介入"
  fi
  rm -rf "$STAGE"
}
trap cleanup_on_fail EXIT

log() { echo "[deploy $(date '+%F %T')] $*"; }

# ====== 0) 前置断言（防在错误机器/错误目录上执行） ======
[[ $EUID -eq 0 ]] || { echo '必须以 root 执行'; exit 1; }
[[ -f "$ZIP" ]] || { echo "缺少更新包：$ZIP（先由编排方从仓库 HEAD 构建并上传）"; exit 1; }
[[ -d "$APP" ]] || { echo "应用目录不存在：$APP"; exit 1; }
# 受保护路径必须在位——缺失说明目录不对，宁可中止不可误部署
for p in "$APP/11_runtime/users.db" "$APP/17_config/.env" "$APP/17_运行数据" \
         "$APP/07_kb_index" "$APP/05_standards" "$APP/09_model" "$APP/02_skills"; do
  [[ -e "$p" ]] || { echo "受保护路径缺失（疑似目标目录不对，中止）：$p"; exit 1; }
done
command -v rsync  >/dev/null || { echo '需要 rsync';  exit 1; }
command -v unzip  >/dev/null || { echo '需要 unzip';  exit 1; }
command -v python3 >/dev/null || { echo '需要 python3'; exit 1; }

# ====== 1) 时间戳备份（先备份再覆盖：13_backend + 14_miniapp/static + requirements.txt） ======
log "备份 → $BACKUP"
tar -czf "$BACKUP" -C "$APP" 13_backend 03_core 14_miniapp/static requirements.txt
[[ -s "$BACKUP" ]] || { echo '备份文件为空，中止'; exit 1; }

# ====== 2) 解包更新包到暂存区 + 内容断言（任何改动服务器的动作之前完成全部校验） ======
log "解包 $ZIP → $STAGE"
unzip -q -o "$ZIP" '13_backend/*' '03_core/*' '14_miniapp/static/*' 'requirements.txt' -d "$STAGE"
# 完整性：四目标在位，且后端入口与前端首页在位（残缺包不得进入破坏性步骤）
[[ -d "$STAGE/13_backend" && -d "$STAGE/03_core" && -d "$STAGE/14_miniapp/static" && -f "$STAGE/requirements.txt" ]] \
  || { echo '更新包内容不完整：需含 13_backend/、03_core/、14_miniapp/static/、requirements.txt'; exit 1; }
[[ -f "$STAGE/13_backend/run_server.py" ]] \
  || { echo '更新包缺 13_backend/run_server.py（后端不完整），中止'; exit 1; }
[[ -f "$STAGE/14_miniapp/static/index.html" ]] \
  || { echo '更新包缺 14_miniapp/static/index.html（前端不完整），中止'; exit 1; }
# 新鲜度（防陈旧包「部署成功但修复没上线」）：
#   a) staged index.html 的 v2_map 版本 >= 21（W2 查询中心起）
V="$(grep -oE 'v2_map\.js\?v=[0-9]+' "$STAGE/14_miniapp/static/index.html" | head -n 1 | grep -oE '[0-9]+$' || true)"
[[ -n "$V" ]] || { echo 'staged index.html 无 v2_map.js?v=N 版本化引用，疑似陈旧包，中止'; exit 1; }
if (( 10#$V < MIN_V2MAP )); then
  echo "更新包过旧：staged v2_map v${V} < v${MIN_V2MAP}（W2 前端修复未入包），中止——请从仓库 HEAD 重新构建"; exit 1
fi
#   b) staged point_routes.py 含 @router.delete（W1 删除修复：项目删+点位删）
grep -q '@router.delete("/projects/{pid}")' "$STAGE/13_backend/project_routes.py" \
  || { echo '更新包 project_routes.py 缺 @router.delete("/projects/{pid}")（W1 删项目未入包），中止'; exit 1; }
grep -q '@router.delete("/projects/{pid}/points/{point_id}")' "$STAGE/13_backend/point_routes.py" \
  || { echo '更新包 point_routes.py 缺 @router.delete("/projects/{pid}/points/{point_id}")（W1 删点位未入包），中止'; exit 1; }
log "内容断言通过：staged v2_map v${V}、删项目/删点位路由在包内"
# 新鲜度（20261009 修复批次）：03_core 引擎/提示词修复 + v2 结果页"再次识别"按钮
# + 后端观察去重护栏必须在包内，防陈旧包"部署成功但修复没上线"
grep -q '纵向延伸' "$STAGE/03_core/cost_engine.py" \
  || { echo '更新包过旧：03_core/cost_engine.py 缺"纵向延伸"二级坡长提取（L0缺金额修复未入包），中止'; exit 1; }
grep -q '重复率过高' "$STAGE/03_core/prompt_builder.py" \
  || { echo '更新包过旧：03_core/prompt_builder.py 缺现场观察互斥约束（重复修复未入包），中止'; exit 1; }
grep -q 'ratio() >= 0.60' "$STAGE/13_backend/app.py" \
  || { echo '更新包过旧：13_backend/app.py 缺观察与地质条件去重护栏，中止'; exit 1; }
grep -q 'resRerun' "$STAGE/14_miniapp/static/v2_result.js" \
  || { echo '更新包过旧：v2_result.js 缺"再次识别"按钮，中止'; exit 1; }
log "新鲜度断言通过：纵向延伸提取/观察互斥/去重护栏/再次识别按钮在包内"

# ====== 3) 停服前的非破坏性准备（对运行中服务安全，start 时才生效；失败不打停机窗） ======
# 3a) .env 快照（追加写前的兜底备份，红线文件改动纳入可回滚面）
cp -a "$APP/17_config/.env" "$ENV_BAK"
# 3b) .env 幂等追加 AMAP（grep 守卫：已存在则跳过，绝不修改既有行/既有密钥）
append_env_key() {
  local key="$1" val="$2"
  if grep -q "^${key}=" "$APP/17_config/.env"; then
    log "17_config/.env 已有 ${key}，跳过（不触碰现有值）"
  else
    printf '\n%s=%s\n' "$key" "$val" >> "$APP/17_config/.env"
    log "17_config/.env 追加 ${key}"
  fi
}
append_env_key 'AMAP_JS_KEY'       '192e82acb7d1b93a46e99db2151213a1'
append_env_key 'AMAP_SECURITY_CODE' '19392be6679ddd3e991557db595bc571'
# 3c) 依赖（幂等）：openpyxl 缺失时导出端点 503（record_routes.py 延迟导入）；
#     python-docx 缺失时 Word 批量导出端点 503（同款延迟导入）——两行都必须装；
#     放在停服前——pip 需 PyPI 外网，失败不得放大成停机
log "安装 openpyxl>=3.1（幂等）"
"$APP/.venv/bin/pip" install -q 'openpyxl>=3.1'
log "安装 python-docx>=1.1（幂等）"
"$APP/.venv/bin/pip" install -q 'python-docx>=1.1'

# ====== 4) 停服 → 换码 → 起服（窗口内仅 mv+cp+rsync，失败由 trap 回滚） ======
log "停止服务 $SERVICE"
systemctl stop "$SERVICE"
SERVICE_STOPPED=1

# 停服后取 users.db 指纹（无并发写，前后比对才是确定性断言）
USERS_MD5_BEFORE="$(md5sum "$APP/11_runtime/users.db" | awk '{print $1}')"

log "旧 13_backend → $OLD_DIR（保留回滚）"
mv "$APP/13_backend" "$OLD_DIR"
MOVED_OLD=1
log "部署新 13_backend"
cp -a "$STAGE/13_backend" "$APP/13_backend"

log "旧 03_core → $OLD_CORE（保留回滚）"
mv "$APP/03_core" "$OLD_CORE"
MOVED_CORE=1
log "部署新 03_core（判读引擎/提示词）"
cp -a "$STAGE/03_core" "$APP/03_core"

log "rsync --delete 同步 14_miniapp/static（仅此目录允许删除式同步）"
rsync -a --delete "$STAGE/14_miniapp/static/" "$APP/14_miniapp/static/"

log "更新 requirements.txt"
cp -a "$STAGE/requirements.txt" "$APP/requirements.txt"

# ====== 4b) 受保护面断言（update-only 红线，起服前判定；7 项与前置断言对齐） ======
USERS_MD5_AFTER="$(md5sum "$APP/11_runtime/users.db" | awk '{print $1}')"
[[ "$USERS_MD5_BEFORE" == "$USERS_MD5_AFTER" ]] \
  || { echo '红线：11_runtime/users.db 在部署中被改动，中止'; exit 1; }
for p in "$APP/11_runtime/users.db" "$APP/17_config/.env" "$APP/17_运行数据" \
         "$APP/07_kb_index" "$APP/05_standards" "$APP/09_model" "$APP/02_skills"; do
  [[ -e "$p" ]] || { echo "红线：受保护路径丢失：$p"; exit 1; }
done
log "受保护面断言通过（users.db 指纹未变，7 项受保护路径在位）"

log "启动服务 $SERVICE"
systemctl start "$SERVICE"
SERVICE_STOPPED=0

# ====== 5) 自检（任一失败退出码 1） ======
# 绑定等待改为轮询（20261009：冷启动加载 BM25 索引首绑可超 3s，sleep 3 曾误判
# 自检失败——改为最多 20s 内每秒探测 openapi.json，绑上即继续）
log "自检"
systemctl is-active --quiet "$SERVICE" \
  || { echo '自检失败：geohazard.service 未 active'; exit 1; }

_bind_ok=0
for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  sleep 1
  _tmp="$(mktemp /tmp/ghz_openapi_XXXXXX)"
  if curl -fsS --max-time 10 "http://127.0.0.1:${PORT}/openapi.json" > "$_tmp" 2>/dev/null; then
    _bind_ok=1
    rm -f "$_tmp"
    break
  fi
  rm -f "$_tmp"
done
[[ "$_bind_ok" == 1 ]] || { echo '自检失败：openapi.json 拉取失败（20s 内服务未完成绑定）'; exit 1; }
OPENAPI="$(curl -fsS --max-time 15 "http://127.0.0.1:${PORT}/openapi.json")" \
  || { echo '自检失败：openapi.json 复拉失败'; exit 1; }
# 方法级断言（防「路径在但 DELETE 缺」的半新包假绿）：项目删+点位删两个 DELETE、
# 点位集合/详情路由、config/map 逐项核验
python3 - "$OPENAPI" << 'PYEOF' || { echo '自检失败：openapi 方法级断言未通过'; exit 1; }
import json
import sys

spec = json.loads(sys.argv[1])["paths"]


def need(path: str, method: str = None) -> None:
    node = spec.get(path)
    assert node, f"openapi 缺路由 {path}"
    if method is not None:
        assert method in node, f"openapi 路由 {path} 缺 {method.upper()} 方法"


need("/api/v2/projects/{pid}", "delete")                       # W1 删项目
need("/api/v2/projects/{pid}/points")                          # 点位集合
need("/api/v2/projects/{pid}/points/{point_id}", "delete")     # W1 删点位
need("/api/v2/projects/{pid}/records/export-docx", "post")      # Word 批量导出（python-docx）
need("/api/v2/config/map")                                     # 高德配置下发
print("openapi 方法级断言通过：删项目 DELETE / 删点位 DELETE / 点位路由 / config/map")
PYEOF

CODE="$(curl -s --max-time 15 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/")"
[[ "$CODE" == '200' ]] || { echo "自检失败：首页 HTTP ${CODE}"; exit 1; }

log "users 计数（sqlite 只读模式，零写入）"
python3 - "$APP/11_runtime/users.db" << 'PYEOF' || { echo '自检失败：users 只读查询失败'; exit 1; }
import sqlite3
import sys

conn = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    n = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    print(f"users 计数：{n}")
finally:
    conn.close()
PYEOF

# ====== 6) 部署产物保留策略（成功后各保留最近 KEEP 份，防无界占盘） ======
log "清理旧部署产物（各保留最近 ${KEEP} 份）"
ls -1dt /home/ubuntu/backup_pre_deploy_*.tar.gz 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
ls -1dt /home/ubuntu/old_13_backend_* 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -rf
ls -1dt /home/ubuntu/old_03_core_* 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -rf

log "部署完成 ✅  备份：$BACKUP  .env 快照：$ENV_BAK  旧后端：$OLD_DIR"
