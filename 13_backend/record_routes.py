"""
13_backend/record_routes.py - 记录筛选与 Excel/Word 导出（W3/定稿 D16、§四⑧ L168-181）

路由（前缀 /api/v2，经 _auth_v2+_require_task_access 两条契约 guard，同
project_routes.py:40-42）：
- GET  /projects/{pid}/records             记录筛选列表（点位/判别人/标签/时间，可组合）
- GET  /projects/{pid}/records/export.xlsx 按当前筛选导出 xlsx（13 列字面常量）；
                                          带 `?task_ids=ts_a,ts_b` 时改为「按选择集导出」：
                                          1~500 个文本主键、逗号分隔，**优先于筛选参数**，
                                          末尾追加「现场照片」列（G1）
- POST /projects/{pid}/records/export-docx 按选定 task_ids 导出多条 Word 快报（zip 打包）
- DELETE /projects/{pid}/records          批量硬删记录（G2「记录删除」票，决策 #18）：
                                          `?task_ids=ts_a,ts_b`（1~500、去重保序）；
                                          未定稿=创建者/owner/admin，定稿=409 不可删；
                                          先审计后删除（含复核/修改留档快照），
                                          unlink 前把 task JSON 快照到
                                          22_backup/trash/records-<ts>-<batch>/（9.7 留底，
                                          含 task_id/project_id/删除前 status/时间，保留 7 天）；
                                          task JSON 与图片引用由 app_v2 释放

取数与权限全部经 project_auth：require_project(uid, pid, 'read')（非成员/软删 404；
archived 可读可导出）+ list_records / export_record_rows（**同一 WHERE、同一 SELECT**，
保证「导出与当前筛选一致」，目标澄清§七.6）。**读侧**只走 SQLite，不扫
17_运行数据/tasks 盘（决策 #12）——docx 的报告字段读盘一律委托
app_v2._read_task（见 _load_task_payloads）。唯一例外是 G2 的 DELETE
`/records`（硬删，见文件末尾分段）：其 task JSON unlink 复用 app_v2 的
`_task_path`/`_task_lock` 单点（`_archive_and_unlink_task_json`），并在 unlink 前
把 JSON 原文 + 删除元数据写入 22_backup/trash/（9.7 留底，fail-closed）。本模块不
自行拼任务路径、不引用 `_task_json_path`/`task_identity`、不出现「17_运行数据」代码
常量（12_tests/e2e/test_records_filter_export.py:509-521 的 AST 门禁继续通过）。

**Word 快报（export-docx，G3+G8）**：标题居中/显式字号与中文字体/两列字段表/
分节标题/统一行距/页脚页码；照片经 image_refs 登记 + Pillow 压缩后插入
（≤6 张/条、宽 ≤1600px、JPEG q80、统一 14cm 宽、「现场照片 N」题注）。

导出列（定稿 L180，**字面常量**，实现与验收共用同一常量、逐序一一对应）：
点位编号、备注名、经纬度、点位状态、判别人、判别时间、标签、紧急等级、灾种、
专业描述、成因要点、治理方案要点、造价暂估——**不含「修改次数」「最近修改人」**
（D16 与目标澄清§六.3；目标澄清§三.7 的旧列清单以定稿为准，取舍登记见 W3 交付说明）。
「经纬度」按定稿为**单列**，值格式 '经度,纬度'（6 位小数，**gcj02 原值不转换**）——
顺序与坐标系是 W3 登记口径（定稿未定义），日后要拆两列或换 WGS84 需同步 W6 说明；
若日后要拆列，改本常量与 _export_cells 两处即可（登记为备选）。
「判别时间」归一为 'YYYY-MM-DD HH:MM:SS'（定稿未定义；原始 ISO 带 T 与时区在 Excel 里
无法排序，24 字符也不直观）；/records 列表的 created_at 仍为原始 ISO 文本（API 契约）。
「点位状态」两处表示不同是**有意口径**（W3 评审 #4）：列表出 DB 枚举原值
（active/abandoned，供前端映射颜色/标灰），导出出中文展示词（正常/已废弃），
未知枚举一律原样透出。

**xlsx 公式注入防护（W3 评审 #1，CWE-1236）**：所有单元格一律以文本写入
（显式 `cell.value=…` + `cell.data_type='s'`，不用 `ws.append` 自动判定类型）——
备注名/标签/描述等均为用户可控串，若为 formula 单元格则他人用 Excel/WPS 打开或
转发后打开时会求值（WEBSERVICE/HYPERLINK/DDE 可外带数据或起进程）。

分页参数错误码口径（W3 评审 #3/#16，与既有 project_routes/invite_routes 同款）：
非整数文本（如 `?limit=abc`）由 FastAPI query 解析层拦 422；数值越界/非法
（limit<1、offset<0）由 _records_page_args 判 400。

依赖：openpyxl>=3.1（requirements.txt）。导入在请求期执行，缺失 → 503
（工单 W3：不得 500）。导出端点为**同步 def**（FastAPI 放线程池执行）：
openpyxl 生成 5000 行约 0.5s，不得阻塞事件循环（W3 评审 #21）。
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import sys as _sys
import time
import urllib.parse
import uuid
import zipfile
from types import SimpleNamespace
from importlib import util as _u
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

if _sys.modules.get("project_auth") is not None:
    _pa = _sys.modules["project_auth"]
else:
    _spec = _u.spec_from_file_location(
        "project_auth", str(Path(__file__).resolve().parent / "project_auth.py"))
    _pa = _u.module_from_spec(_spec)
    _sys.modules["project_auth"] = _pa
    _spec.loader.exec_module(_pa)


router = APIRouter(
    prefix="/api/v2", tags=["v2-records"],
    dependencies=[Depends(_pa._auth_v2), Depends(_pa._require_task_access)])

XLSX_MEDIA_TYPE = ("application/vnd.openxmlformats-officedocument"
                   ".spreadsheetml.sheet")

# ====== 导出列定义（字面常量；实现与验收共用，逐序对应定稿 L180 的 13 项） ======
EXPORT_COLUMNS = ['点位编号', '备注名', '经纬度', '点位状态', '判别人', '判别时间',
                  '标签', '紧急等级', '灾种', '专业描述', '成因要点', '治理方案要点',
                  '造价暂估']

_DASH = "—"                     # 缺值占位（禁止猜值）
_COORD_DECIMALS = 6             # 与入库口径同（W1：gcj02 原值 6 位小数）
_TAG_JOINER = "、"              # 多标签在单元格内的连接符（定稿未定义，工程选择）
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"   # 导出「判别时间」归一格式（列表仍为原始 ISO）
# 点位状态展示词（列「点位状态」；DB 枚举 → 中文展示，未知值原样输出）
_POINT_STATUS_LABELS = {"active": "正常", "abandoned": "已废弃"}

# ====== xlsx 排版参数（G1：用户实测「无字号/无换行/无行高」的修复口径） ======
# 字号统一 11pt；中文字体显式声明（不声明时 Excel/WPS 走主题字体，中文会回退）。
XLSX_FONT_NAME = "宋体"
XLSX_FONT_SIZE = 11
XLSX_HEADER_FILL = "FFDDEBF7"      # 表头浅色底（浅蓝；浅色系不压黑色粗体字）
XLSX_MIN_COL_WIDTH = 8             # 列宽下限（与 W3 既有口径一致）
XLSX_MAX_COL_WIDTH = 40            # 列宽上限（既有边界测试钉死 ≤40）
XLSX_LONG_COL_MIN_WIDTH = 24       # 长文本列（备注名/描述/成因/治理）下限宽度
XLSX_ROW_LINE_PT = 15.0            # 11pt 正文单行行高（磅，≈20px）
XLSX_ROW_MIN_PT = 18.0             # 单行行高下限
XLSX_ROW_MAX_PT = 409.0            # Excel 行高硬上限（>409.5pt 会被客户端截断）
XLSX_ROW_PADDING_PT = 4.0          # 行高余量（防字体渲染差异裁字）

# ====== xlsx「按选择集导出」：task_ids 参数与照片列（G1） ======
# GET /records/export.xlsx?task_ids=ts_a,ts_b —— 逗号分隔文本主键，1~500 个；
# 与筛选参数同时出现时 **task_ids 优先**（筛选参数被忽略，见端点 docstring）。
XLSX_MAX_TASKS = 500               # 与 docx 的 DOCX_MAX_TASKS 同界（契约 1~500）
XLSX_PHOTO_COLUMN = "备注"         # 追加列的表头（20261117：两种导出模式统一出现；备注=上传图片）
XLSX_PHOTO_NONE_TEXT = "（未存照片）"   # 无照片/文件缺失/不可解码时的如实文案
XLSX_PHOTO_UNAVAILABLE_TEXT = "（照片组件缺失）"   # Pillow 缺失时的降级文案（不 503）
XLSX_PHOTO_EMBED_MAX = 300        # 筛选模式嵌入照片的行数上限（超出降级提示，防体积/耗时失控）
XLSX_PHOTO_TOO_MANY_TEXT = "（记录较多未嵌图，可勾选后导出所选）"
XLSX_PHOTO_HEIGHT_PX = 100         # 目标显示高度（等比缩放，高约 100px）
XLSX_PHOTO_MARGIN_PX = 8           # 行高留白（图高 + 8px）
XLSX_PHOTO_MAX_WIDTH_PX = 220      # 超宽全景图的宽度上限（防单图横向失控）
XLSX_PHOTO_MAX = 6                 # 每记录入表上限（与 docx 的 DOCX_PHOTO_MAX 同值）
XLSX_PHOTO_JPEG_QUALITY = 80
XLSX_PHOTO_MAX_BYTES = 2 * 1024 * 1024
XLSX_PHOTO_TOTAL_BUDGET = 64 * 1024 * 1024   # 全工作簿照片字节预算（防体积失控）
XLSX_PHOTO_COL_WIDTH = 26          # 照片列列宽（字符单位；多图向右溢出，Excel 照常渲染）
_EMU_PER_PX = 9525                 # OOXML 规定 1px = 9525 EMU


# XML 1.0 非法字符（含 NUL、竖向制表 \x0b、换页 \x0c、孤立代理与 FFFE/FFFF）：
# xlsx（_xlsx_safe_text）与 docx（_xml_safe_text）共用同一条正则，避免两套清洗口径。
_XML_ILLEGAL_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _import_workbook():
    """延迟导入 openpyxl（依赖可选场景）：缺失 → 503 'export dependency missing'
    （工单 W3：不得 500；requirements.txt 已声明 openpyxl>=3.1）。

    G1：一并取齐样式/图片锚点类。`openpyxl.drawing.image` 在 Pillow 缺失时
    只把 PILImage 置空（模块可导入，构造 XLImage 才抛 ImportError）——照片
    是否可用另由 `_import_imaging()` 判定，缺失时照片列降级为「（未存照片）」。"""
    try:
        from openpyxl import Workbook
        from openpyxl.drawing.image import Image as XLImage
        from openpyxl.drawing.spreadsheet_drawing import (
            AnchorMarker, OneCellAnchor, XDRPositiveSize2D)
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils.units import pixels_to_EMU
    except ImportError:
        raise HTTPException(status_code=503, detail="export dependency missing")
    return SimpleNamespace(Workbook=Workbook, XLImage=XLImage,
                           AnchorMarker=AnchorMarker, OneCellAnchor=OneCellAnchor,
                           XDRPositiveSize2D=XDRPositiveSize2D,
                           Alignment=Alignment, Font=Font, PatternFill=PatternFill,
                           pixels_to_EMU=pixels_to_EMU)


def _coord_pair(row: Dict[str, Any]) -> str:
    """「经纬度」单列值：'经度,纬度'（6 位小数，gcj02 原值不转换）；缺值 → '—'。"""
    lng, lat = row.get("lng"), row.get("lat")
    if lng is None or lat is None:
        return _DASH
    return f"{float(lng):.{_COORD_DECIMALS}f},{float(lat):.{_COORD_DECIMALS}f}"


def _export_time(value: Any) -> str:
    """导出「判别时间」归一：'YYYY-MM-DD HH:MM:SS'（无法解析时原样透出，不猜值）。"""
    s = str(value or "")
    if not s:
        return _DASH
    try:
        from datetime import datetime as _dt
        return _dt.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").strftime(_TIME_FORMAT)
    except ValueError:
        return s


def _export_cells(row: Dict[str, Any]) -> List[str]:
    """单行 13 列取值（与 EXPORT_COLUMNS 逐序一一对应；缺值一律 '—'，禁止猜值）。
    等级/灾种/四摘要取 project_tasks 摘要列（W2 已把 effective_record 同步入列），
    与 /records、GET /points/{id} 同源（验收 #5 三处逐字一致）。"""
    tags = row.get("tags") or []
    return [
        row.get("point_code") or _DASH,
        row.get("point_name") or _DASH,
        _coord_pair(row),
        _POINT_STATUS_LABELS.get(row.get("point_status") or "",
                                  row.get("point_status") or _DASH),
        row.get("owner_name") or _DASH,
        _export_time(row.get("created_at")),
        _TAG_JOINER.join(tags) if tags else _DASH,
        row.get("urgency") or _DASH,
        row.get("hazard") or _DASH,
        row.get("desc_digest") or _DASH,
        row.get("cause_digest") or _DASH,
        row.get("plan_digest") or _DASH,
        row.get("cost_digest") or _DASH,
    ]


def _text_width(value: Any) -> int:
    """显示宽度估算（W3 评审 #8）：CJK/全角按 2 计，其余按 1 计——避免中文字段列过窄。"""
    s = str(value)
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in s)


def _xlsx_safe_text(value: Any) -> str:
    """xlsx 文本清洗（G1）：openpyxl 对 XML 1.0 非法字符直接把
    `IllegalCharacterError` 抛到 app.py:131-143 全局 handler → 500。与 docx 的
    `_xml_safe_text` 同口径：\\r\\n / \\r → \\n，非法控制字符（含 NUL/\\x0b/\\x0c/
    孤立代理）替换为空格；**不动** '='/'+'/'-'/'@' 开头的用户串（文本化写入
    已是公式注入防护，见 `_write_text_cell`）。"""
    s = str(value)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return _XML_ILLEGAL_RE.sub(" ", s)


def _write_text_cell(ws, row_idx: int, col_idx: int, value: Any, *,
                     font=None, alignment=None, fill=None):
    """以**文本**写入单元格（W3 评审 #1 公式注入防护）：显式 data_type='s'，
    禁用 openpyxl 的公式自动判定（'=' 开头的用户串不会成为 formula 单元格）；
    写入前经 `_xlsx_safe_text` 清洗 XML 非法字符（G1：控制字符不再 500）。
    样式对象由调用方复用（实测每格新建 Font/Alignment 5000 行 3.657s，
    共享对象 1.230s）。"""
    cell = ws.cell(row=row_idx, column=col_idx, value=_xlsx_safe_text(value))
    cell.data_type = "s"
    if font is not None:
        cell.font = font
    if alignment is not None:
        cell.alignment = alignment
    if fill is not None:
        cell.fill = fill
    return cell


def _wrapped_line_count(value: Any, col_width: float) -> int:
    """按列宽估算换行行数（CJK 计 2 宽；显式换行按段累加）。

    行高估算口径：定稿建议「中文每行约 22~26 字 × 行高系数」，此处把它折算成
    **按实际列宽**推导每行可容纳宽度（CJK 计 2 → 40 字符宽 ≈ 20 个全角字），
    长文本列宽 24~40 时每行 11~19 个全角字——比固定 22~26 字更保守（行数更多、
    行高更高，宁可留白也不裁字）；窄列（8 字符）按 3~4 个全角字换行同样成立。
    留 1 字符边距防 Excel/WPS 渲染差异把最后一个字挤到下一行。"""
    usable = max(4.0, float(col_width) - 1.0)
    total = 0
    for seg in str(value).split("\n"):
        total += max(1, int(math.ceil(_text_width(seg) / usable)))
    return max(1, total)


def _column_widths(all_cells: List[List[str]], headers: List[str]) -> List[float]:
    """列宽自适应（表头与内容样本取大，CJK 计 2）：长文本列给下限宽度
    （备注名/专业描述/成因要点/治理方案要点），全体夹在 [8, 40]——上限 40 与
    既有边界测试（test_w3_records_export_boundaries.py:324）同口径。"""
    long_cols = {2, 10, 11, 12}   # 1-based：备注名/专业描述/成因要点/治理方案要点
    widths: List[float] = []
    for idx, header in enumerate(headers, start=1):
        if idx > len(EXPORT_COLUMNS):        # 「现场照片」列：固定宽度（图片向右溢出）
            widths.append(float(XLSX_PHOTO_COL_WIDTH))
            continue
        width = _text_width(header)
        for cells in all_cells:
            width = max(width, _text_width(cells[idx - 1]))
        floor = XLSX_LONG_COL_MIN_WIDTH if idx in long_cols else XLSX_MIN_COL_WIDTH
        widths.append(float(min(max(width + 2, floor), XLSX_MAX_COL_WIDTH)))
    return widths


def _build_xlsx(rows: List[Dict[str, Any]], *,
                photos: Optional[Dict[str, List[bytes]]] = None,
                include_photo_column: bool = False,
                photos_unavailable: bool = False,
                photo_skip_reason: Optional[str] = None) -> bytes:
    """按 EXPORT_COLUMNS 生成 xlsx 字节流（G1 排版口径）。

    - 表头：加粗 + 浅色底 + 居中换行；冻结首行 `A2`；字号统一 11pt（宋体）。
    - 列宽：表头与内容样本自适应（CJK 计 2），长文本列下限 24、全体夹在 [8, 40]。
    - 单元格：全部 `wrap_text=True` + **居中（横向+纵向，20261117 用户实测要求）**；
      `photo_skip_reason` 非空时该列统一写降级文案（筛选模式行数超
      `XLSX_PHOTO_EMBED_MAX` 时使用）；行高按「显示宽度 / 列宽」估算
      换行数 × 15pt（11pt 宋体单行行高）并留 4pt 余量；照片行至少
      「图高 100px + 8px 边距」= 81pt。
      与「中文每行 22~26 字」的经验口径对齐：列宽上限 40 → 可用宽 39 个半角位
      ≈ 19.5 个全角字 < 22，故按列宽估算出的行数**恒 ≥** 固定 22 字口径的行数
      （估算只会更保守、不会把字裁掉）。
    - 照片列：`include_photo_column=True` 时在最后一列追加「现场照片」，
      按 `photos[task_id]` 逐个 add_image 锚定到该行（横向并排，每图独立
      BytesIO——openpyxl 的 `Image._data()` 会 close 流，复用同一个 BytesIO
      实测保存时报 'I/O operation on closed file'）；无图 → `（未存照片）`；
      `photos_unavailable=True`（Pillow 缺失）→ `（照片组件缺失）`。
      图片字节/文件名一律不进单元格文本（④防注入：路径不进表）。
    - 全部单元格仍以文本写入（显式 data_type='s'，公式注入防护零退化）；
      空结果 → 仅表头（200）。
    """
    deps = _import_workbook()
    wb = deps.Workbook()
    ws = wb.active
    ws.title = "判别记录"

    headers = list(EXPORT_COLUMNS) + ([XLSX_PHOTO_COLUMN] if include_photo_column else [])
    body_font = deps.Font(name=XLSX_FONT_NAME, size=XLSX_FONT_SIZE)
    head_font = deps.Font(name=XLSX_FONT_NAME, size=XLSX_FONT_SIZE, bold=True)
    head_fill = deps.PatternFill("solid", fgColor=XLSX_HEADER_FILL)
    # 20261117 用户实测反馈：全表内容一律居中（横向+纵向）；表头同为加粗居中。
    body_align = deps.Alignment(wrap_text=True, vertical="center", horizontal="center")
    head_align = deps.Alignment(wrap_text=True, vertical="center", horizontal="center")
    empty_photo_text = XLSX_PHOTO_UNAVAILABLE_TEXT if photos_unavailable \
        else XLSX_PHOTO_NONE_TEXT
    if photo_skip_reason:
        empty_photo_text = photo_skip_reason   # 大导出降级：备注列统一如实提示

    # 每行只算一次 _export_cells（评审 #8：原实现每行重复取值 14 次）
    all_cells: List[List[str]] = []
    photo_rows: List[bool] = []
    for row_idx, row in enumerate(rows, start=2):
        cells = _export_cells(row)
        blobs = (photos or {}).get(str(row.get("task_id") or ""), []) \
            if include_photo_column else []
        if include_photo_column:
            cells = cells + ["" if blobs else empty_photo_text]
        all_cells.append(cells)
        photo_rows.append(bool(blobs))
        for col_idx, value in enumerate(cells, start=1):
            if include_photo_column and col_idx == len(headers) and blobs:
                # 有图行的照片格由图片承载：只落样式，不写空串（否则产出空
                # inlineStr 节点，回读 data_type 不是 's'，污染 W3 的文本断言）
                blank = ws.cell(row=row_idx, column=col_idx)
                blank.font = body_font
                blank.alignment = body_align
                continue
            _write_text_cell(ws, row_idx, col_idx, value,
                             font=body_font, alignment=body_align)
        if blobs:
            _add_row_photos(deps, ws, row_idx, len(headers), blobs)

    widths = _column_widths(all_cells, headers)
    for col_idx, header in enumerate(headers, start=1):
        cell = _write_text_cell(ws, 1, col_idx, header,
                                font=head_font, alignment=head_align, fill=head_fill)
        ws.column_dimensions[cell.column_letter].width = widths[col_idx - 1]

    # 表头行高（单行 + 余量；列宽窄导致换行的表头按内容增高）
    ws.row_dimensions[1].height = min(max(
        max(_wrapped_line_count(h, widths[i]) for i, h in enumerate(headers))
        * XLSX_ROW_LINE_PT + XLSX_ROW_PADDING_PT, XLSX_ROW_MIN_PT), XLSX_ROW_MAX_PT)

    # 行高：按换行估算（含图的行至少 图高 + 8px 边距）
    photo_floor_pt = (XLSX_PHOTO_HEIGHT_PX + XLSX_PHOTO_MARGIN_PX) * 72.0 / 96.0
    for offset, cells in enumerate(all_cells):
        row_idx = offset + 2
        lines = max(_wrapped_line_count(v, widths[i]) for i, v in enumerate(cells))
        height = lines * XLSX_ROW_LINE_PT + XLSX_ROW_PADDING_PT
        if photo_rows[offset]:
            height = max(height, photo_floor_pt)
        ws.row_dimensions[row_idx].height = min(max(height, XLSX_ROW_MIN_PT),
                                                XLSX_ROW_MAX_PT)

    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _add_row_photos(deps, ws, row_idx: int, photo_col: int,
                    blobs: List[bytes]) -> None:
    """把一条记录的照片横向并排锚定到 `photo_col` 列（1-based）的该行。

    每张图**独立 BytesIO**（openpyxl 的 `Image._data()` 取完字节会 close 流，
    复用同一流保存时实测 'I/O operation on closed file'）；锚点用
    OneCellAnchor + 显式 ext（只给 AnchorMarker 时 ext 为 0×0，图片不显示）。
    单图解码失败 → 跳过该张（不裸 500），整行其余图照常出。

    **显示尺寸兜底**：`_xlsx_photo_plan` 已把高压到 100px，这里再夹一次
    （高 ≤100px、宽 ≤220px，等比）——防调用方传入未压缩字节时图片撑破行高
    并与相邻行重叠（行高按 100px 预算，超出的图必然是显示缺陷）。"""
    x_px = 2.0
    for blob in blobs:
        try:
            img = deps.XLImage(io.BytesIO(blob))
        except Exception:   # noqa: BLE001 - 单图异常降级（Pillow 缺失/损坏）
            continue
        w, h = float(img.width), float(img.height)
        if h > XLSX_PHOTO_HEIGHT_PX:
            ratio = XLSX_PHOTO_HEIGHT_PX / h
            w, h = w * ratio, float(XLSX_PHOTO_HEIGHT_PX)
        if w > XLSX_PHOTO_MAX_WIDTH_PX:
            ratio = XLSX_PHOTO_MAX_WIDTH_PX / w
            w, h = float(XLSX_PHOTO_MAX_WIDTH_PX), h * ratio
        img.width, img.height = max(1.0, round(w)), max(1.0, round(h))
        img.anchor = deps.OneCellAnchor(
            _from=deps.AnchorMarker(col=photo_col - 1, row=row_idx - 1,
                                    colOff=deps.pixels_to_EMU(x_px),
                                    rowOff=deps.pixels_to_EMU(2)),
            ext=deps.XDRPositiveSize2D(deps.pixels_to_EMU(img.width),
                                       deps.pixels_to_EMU(img.height)))
        ws.add_image(img)
        x_px += img.width + 4.0


def _content_disposition(project_name: str, stamp: str, pid: Any = "",
                         selected: bool = False) -> str:
    """UTF-8 文件名：{项目名}_{YYYYMMDDHHmm}.xlsx；filename* 用 RFC 5987 编码
    （**safe=''**：项目名可含 '/'，不得把路径分隔符带进 filename*，评审 #10/#21）；
    ASCII 回退名带项目 id（records_p{pid}_{stamp}.xlsx）——同一分钟内导出多个项目
    不再同名（微信转发可区分），且不含非 ASCII 字符。

    selected=True（G1 按选择集导出）：两个文件名都带 `selected` 标记
    （`{项目名}_selected_{stamp}.xlsx` / `records_selected_p{pid}_{stamp}.xlsx`），
    客户端与转发方可区分「按选择集」与「按筛选」两种产物。"""
    tag = "_selected" if selected else ""
    fname = f"{project_name or 'project'}{tag}_{stamp}.xlsx"
    quoted = urllib.parse.quote(fname, safe="")
    return (f"attachment; filename=\"records{tag}_p{pid}_{stamp}.xlsx\";"
            f" filename*=UTF-8''{quoted}")


# ====== 记录筛选 ======

@router.get("/projects/{pid}/records")
async def list_records(request: Request, pid: int, point_id: str = "",
                       owner_uid: str = "",
                       tag: List[str] = Query(default=[]),
                       date_from: str = "", date_to: str = "",
                       limit: Optional[int] = None,
                       offset: int = 0) -> Dict[str, Any]:
    """记录筛选列表（定稿§四⑧ L179 / 目标澄清§七.6）：{total, excluded_no_point,
    server_today, records:[{task_id, point_id, point_code, point_name, lat, lng,
    point_status, owner_uid, owner_name, created_at, tags, urgency, hazard,
    summary_text}]}。
    筛选可组合（point_id/owner_uid/tag/date_from/date_to）；仅列挂点位的记录
    （目标澄清 L22），无点位记录另计 excluded_no_point；created_at 倒序 + 分页。
    **tag 语义（W3 评审 #6）**：重复参数 `?tag=a&tag=b`，每个值按**完整标签精确匹配**
    （命中任一即算，OR），不做逗号拆分——含逗号的标签因此可被精确筛出。
    server_today=服务端本地日历日（⑧ 屏「今日/本月」预设的基准，避免设备端各算一套；
    日期筛选语义 = 服务端本地日历日，部署时区即业务时区）。
    权限：项目成员（read）；非成员/软删 → 404；archived 可读。
    错误码：point_id/owner_uid 不属于本项目 → 404；形态/日期非法 → 400；
    limit/offset 非整数文本 → 422（query 解析层），数值越界 → 400。
    """
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    return _pa.list_records(pid, point_id=point_id, owner_uid=owner_uid, tag=tag,
                            date_from=date_from, date_to=date_to, limit=limit,
                            offset=offset)


@router.get("/projects/{pid}/records/options")
async def record_filter_options(request: Request, pid: int) -> Dict[str, Any]:
    """⑧ 屏筛选器候选集（W3 评审 #17/#18）：{tags:[...], owners:[{user_id, owner_name}]}。
    **与 /records 同一取数面**（仅挂点位记录）：tags=本项目出现过的去重标签
    （record_tags）、owners=记录里出现过的判别人（含已退出/被移除成员——列表能显示的
    人都能筛，口径与 _uid_in_project 一致）；无序值不猜、无标签/无记录 → 空数组。
    权限同 /records（read；非成员/软删 404）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    return _pa.record_filter_options(pid)


# ====== xlsx 按选择集导出（G1）：task_ids 查询参数解析 ======

def _parse_task_ids_param(raw: Optional[str]) -> Optional[List[str]]:
    """解析 `?task_ids=ts_a,ts_b,...`（逗号分隔文本主键）。

    返回 None = 未传该参数（走既有筛选导出，行为零变化）；返回列表 = 选择集模式。

    校验（契约 1~500，非法一律 400）：
    - 参数存在但解析后为空（`?task_ids=` / `?task_ids=,,`）→ 400（未选）；
    - 按**传入项数**判上限（与 docx `_normalize_task_ids` 同口径），>500 → 400；
    - 每项须匹配 `_TASK_ID_RE`（[A-Za-z0-9_-]{1,64}，不含 '.'，顺带排除 '..'）；
    - 重复 id 去重保序（同一记录只出一行）。
    """
    if raw is None:
        return None
    parts = [p.strip() for p in str(raw).split(",")]
    parts = [p for p in parts if p]
    if not parts:
        raise HTTPException(status_code=400, detail="task_ids must be a non-empty list")
    if len(parts) > XLSX_MAX_TASKS:
        raise HTTPException(
            status_code=400,
            detail=f"too many task_ids (>{XLSX_MAX_TASKS}, got {len(parts)})")
    out: List[str] = []
    seen = set()
    for tid in parts:
        if not _TASK_ID_RE.fullmatch(tid):
            raise HTTPException(status_code=400, detail="invalid task_id")
        if tid not in seen:
            seen.add(tid)
            out.append(tid)
    return out


def _compress_photo_for_xlsx(path, imaging) -> Optional[bytes]:
    """xlsx 用缩略图：EXIF 方向校正 → 按**高** 100px 等比缩放（宽超 220px 再压宽）
    → RGB JPEG q80。读不了/解码失败 → None（该图跳过，不使整单失败）。
    与 docx 的 `_compress_photo`（宽 1600px 原图级）分开：xlsx 是表格行内缩略图，
    体积必须小（50 张 320px 缩略实测 0.95s / 单张 ~23KB）。"""
    try:
        with imaging.Image.open(str(path)) as im:
            im.load()
            im = imaging.ImageOps.exif_transpose(im)
            if im.height > XLSX_PHOTO_HEIGHT_PX:
                ratio = XLSX_PHOTO_HEIGHT_PX / float(im.height)
                im = im.resize((max(1, int(round(im.width * ratio))),
                                XLSX_PHOTO_HEIGHT_PX),
                               imaging.Image.LANCZOS)
            if im.width > XLSX_PHOTO_MAX_WIDTH_PX:
                ratio = XLSX_PHOTO_MAX_WIDTH_PX / float(im.width)
                im = im.resize((XLSX_PHOTO_MAX_WIDTH_PX,
                                max(1, int(round(im.height * ratio)))),
                               imaging.Image.LANCZOS)
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG",
                                   quality=XLSX_PHOTO_JPEG_QUALITY, optimize=True)
            return buf.getvalue()
    except Exception:   # noqa: BLE001 - 单图解码失败降级跳过（不裸 500）
        return None


def _xlsx_photo_plan(task_ids: List[str], imaging) -> Dict[str, List[bytes]]:
    """每条记录的入表缩略图：{task_id: [jpeg bytes, ...]}（≤XLSX_PHOTO_MAX 张）。

    链路与 docx 完全同源（**不另写一套取图口径**）：image_refs 登记
    （`_task_photo_refs`，一次 IN 查询）→ `_safe_image_path`（GET /uploads 同款
    白名单 + 根校验，防目录穿越）→ Pillow 压缩。单图 >2MB 跳过；全工作簿照片
    总字节受 XLSX_PHOTO_TOTAL_BUDGET 约束；Pillow 缺失 → 空计划（端点据
    `imaging is None` 写「照片组件缺失」降级文案，不 500/503）。"""
    out: Dict[str, List[bytes]] = {tid: [] for tid in task_ids}
    if imaging is None or not task_ids:
        return out
    refs = _task_photo_refs(task_ids)
    total_bytes = 0
    for tid in task_ids:
        for ref in (refs.get(tid) or [])[:XLSX_PHOTO_MAX]:
            path = _safe_image_path(ref.get("upload_dir"), ref.get("stored_as"))
            if path is None:
                continue
            blob = _compress_photo_for_xlsx(path, imaging)
            if blob is None or len(blob) > XLSX_PHOTO_MAX_BYTES:
                continue
            if total_bytes + len(blob) > XLSX_PHOTO_TOTAL_BUDGET:
                break
            total_bytes += len(blob)
            out[tid].append(blob)
    return out


@router.get("/projects/{pid}/records/export.xlsx")
def export_records(request: Request, pid: int, point_id: str = "",
                   owner_uid: str = "", tag: List[str] = Query(default=[]),
                   date_from: str = "", date_to: str = "",
                   task_ids: Optional[str] = None) -> Response:
    """导出 xlsx。两种模式（**task_ids 出现即选择集模式，其余筛选参数被忽略**）：

    ① 筛选模式（默认）：列 = EXPORT_COLUMNS + 「备注」（20261117 起两种模式统一
       14 列，备注列即上传图片）；行数 ≤XLSX_PHOTO_EMBED_MAX(300) 时嵌入照片，
       超出则该列写文字降级提示（防体积/耗时失控）；内容跟随同一筛选（与 /records
       共用 project_auth.records_filters/_RECORDS_SELECT）；行数上限
       project_auth.EXPORT_ROW_LIMIT（超限 400 提示收窄筛选）。
    ② 选择集模式（G1，`?task_ids=ts_a,ts_b`，1~500 个逗号分隔文本主键）：
       列 = EXPORT_COLUMNS + 「备注」（最后一列，主表 13 列不变）；行集 =
       本项目内、挂点位、且 id 命中的记录（created_at 倒序，同列表口径）；
       照片经 image_refs → `_safe_image_path` → Pillow 缩略（高 100px）后
       add_image 锚定到该行照片列；无照片/文件缺失/不可解码 → 「（未存照片）」；
       Pillow 缺失 → 「（照片组件缺失）」（照片是增强面，不 503）。

    响应头 Content-Type=xlsx MIME、Content-Disposition 带 UTF-8 filename*
    （筛选模式 '{项目名}_{YYYYMMDDHHmm}.xlsx'；选择集模式
    '{项目名}_selected_{YYYYMMDDHHmm}.xlsx'，ASCII 回退名同样带 selected 标记）。
    全部单元格以文本写入（公式注入防护）；控制字符先清洗（不再 500）；
    openpyxl 缺失 → 503。**同步 def**：FastAPI 放线程池（W3 评审 #21）。

    错误码：参数非法（task_ids 空/超限/元素形态非法）→ 400；
    项目不可见/软删/非成员 → 404（require_project，与 /records 同语义，防探测）；
    选择集中不存在或不属于本项目的 id → 404（同 docx 口径，不区分成因）。
    """
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    project = _pa.get_project(pid) or {}
    stamp = time.strftime("%Y%m%d%H%M")
    ids = _parse_task_ids_param(task_ids)
    if ids is None:
        rows = _pa.export_record_rows(pid, point_id=point_id, owner_uid=owner_uid,
                                      tag=tag, date_from=date_from, date_to=date_to)
        # 20261117 用户实测反馈：筛选导出也必须带末列「备注」（上传图片）。
        # 行数超 XLSX_PHOTO_EMBED_MAX 时降级为文字提示，防大导出体积/耗时失控。
        imaging = _import_imaging()
        skip_reason = None
        if len(rows) > XLSX_PHOTO_EMBED_MAX:
            photos = {}
            skip_reason = XLSX_PHOTO_TOO_MANY_TEXT
        else:
            photos = _xlsx_photo_plan([str(r.get("task_id") or "") for r in rows], imaging)
        payload = _build_xlsx(rows, photos=photos, include_photo_column=True,
                              photos_unavailable=imaging is None,
                              photo_skip_reason=skip_reason)
        headers = {
            "Content-Disposition": _content_disposition(
                str(project.get("name") or ""), stamp, pid),
            "Content-Length": str(len(payload)),
        }
        return Response(content=payload, media_type=XLSX_MEDIA_TYPE, headers=headers)

    # ---- 选择集模式（G1）----
    rows = _docx_rows(pid, ids)          # 与 docx 同一 SELECT、同一取数范围
    if len(rows) != len(ids):
        # 不存在 / 跨项目 / 无点位统一 404（不区分成因，防跨项目探测；同 docx :1089）
        raise HTTPException(status_code=404, detail="record not found")
    imaging = _import_imaging()
    photos = _xlsx_photo_plan([r["task_id"] for r in rows], imaging)
    payload = _build_xlsx(rows, photos=photos, include_photo_column=True,
                          photos_unavailable=imaging is None)
    headers = {
        "Content-Disposition": _content_disposition(
            str(project.get("name") or ""), stamp, pid, selected=True),
        "Content-Length": str(len(payload)),
    }
    return Response(content=payload, media_type=XLSX_MEDIA_TYPE, headers=headers)


# ====== Word（docx）批量判读快报导出 ======
# 契约（A↔B）：POST /projects/{pid}/records/export-docx
#   body {"task_ids": [...]}（1~500 项，字符串数组；实库主键 TEXT，如 ts_6bd10f1e0add）
#   → 200 application/zip，文件名 records_docx_<YYYYmmdd_HHMMSS>.zip，
#     zip 内每条记录一个 docx_<taskId>.docx。
# 权限/错误语义与 xlsx 导出同源：read（非成员/软删 404）、参数 400、
# 任务不存在或跨项目 404、python-docx 缺失 503（延迟导入，同 openpyxl）。
# 取数面**与 xlsx 同一 SELECT**（_pa._RECORDS_SELECT）+ 同一取数范围
# （t.project_id=? AND t.point_id IS NOT NULL），只是把筛选换成显式 id 集；
# 单元格取值直接复用 _export_cells（坐标 6 位小数/时间归一/状态中文/缺值「—」），
# 保证 docx 与 xlsx 逐字同源，不另造一套格式化。
# **docx 公式注入防护（同 xlsx 的 CWE-1236 精神）**：python-docx 的
# paragraph/cell.text 只写 w:t 文本节点，不经域（fldSimple/instrText）解析，
# '=' 开头的用户串原样落文本；另对 XML 非法控制字符（\x00-\x08、\x0b、\x0c、
# \x0e-\x1f）做清洗——否则 lxml 抛 ValueError('All strings must be XML
# compatible') 会落 app.py 全局 handler 成 500（xlsx 侧同族问题见 W3 登记）。
# **同步 def**：与 xlsx 端点同款（FastAPI 放线程池）；500 条实测约 10s，
# 故上限走契约 500 条而非 project_auth.EXPORT_ROW_LIMIT（后者按 openpyxl
# 0.5s 量级设定）。

DOCX_MAX_TASKS = 500                     # 单次导出条数上限（契约 ≥1 ≤500）
ZIP_MEDIA_TYPE = "application/zip"
_TASK_ID_MAX_LEN = 64                    # 实库主键形态 ts_+12hex（auth_module.py:929）
# 仅 [A-Za-z0-9_-]：不含 '.'，顺带排除 '..' 形态（zip 条目名由 DB 值拼装）
_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,%d}" % _TASK_ID_MAX_LEN)
_STATUTORY_GRADE = "not_determinable_from_image"   # 同 03_core/safety.py:61（法定等级锁死）
_COMPLIANCE_TEXT = (
    "本快报由影像初筛生成，仅供辅助决策；不构成法定灾害等级认定或施工依据，"
    "需属地专业单位出具正式意见。法定等级：%s。" % _STATUTORY_GRADE)
# XML 1.0 非法字符正则 `_XML_ILLEGAL_RE` 定义在文件前部（xlsx/docx 共用一条，
# 见 `_xlsx_safe_text` 上方注释）。

# ====== Word 排版与照片参数（G8：用户实测「无字号/连排/无照片」的修复口径） ======
# 字号（磅）：Title 20 / 分节标题 14 / 正文 10.5（五号）/ 题注 9
DOCX_TITLE_PT = 20
DOCX_HEADING_PT = 14
DOCX_BODY_PT = 10.5
DOCX_CAPTION_PT = 9
DOCX_LINE_SPACING = 1.5                  # 正文统一行距（Word 倍数）
DOCX_TABLE_LABEL_CM = 3.2                # 字段表标签列宽（窄）
DOCX_TABLE_VALUE_CM = 12.8               # 字段表值列宽（宽）
DOCX_HEAD_FONT = "黑体"                   # 标题/分节标题中文字体
DOCX_BODY_FONT = "宋体"                   # 正文中文字体
DOCX_LATIN_FONT = "Times New Roman"
# 照片：每条 ≤6 张、宽 ≤1600px、JPEG q80、统一 14cm 宽；压缩后 >2MB 跳过并标注
DOCX_PHOTO_MAX = 6
DOCX_PHOTO_MAX_WIDTH_PX = 1600
DOCX_PHOTO_JPEG_QUALITY = 80
DOCX_PHOTO_MAX_BYTES = 2 * 1024 * 1024
DOCX_PHOTO_WIDTH_CM = 14
DOCX_PHOTO_TOTAL_BUDGET = 128 * 1024 * 1024   # 全部照片字节预算（防 zip 体积失控）
DOCX_PAGE_WIDTH_CM = 21.0                 # A4 纵向（公文体例）
DOCX_PAGE_HEIGHT_CM = 29.7
# 治理三档的档位标签（来源报告只有方案序、无档位语义时使用中性标号）
_TIER_LABELS = ("方案一", "方案二", "方案三")
# 段落样式 id 缓存（默认模板样式 id 恒定；避免每条记录重复查 styles.xml）
_DOCX_STYLE_IDS: Dict[str, Optional[str]] = {}


def _import_document():
    """延迟导入 python-docx（依赖可选场景）：缺失 → 503 'export dependency missing'
    （同 _import_workbook 口径，工单 W3：不得 500；requirements.txt 已声明
    python-docx>=1.1）。必须在请求期调用，不得放模块顶层——模块导入失败会被
    app.py:207-219 的 except 吞成「路由整体未挂载」（端点是 404 而非 503）。
    返回命名空间：Document/qn/Pt/Cm/氧化工具/对齐/行距枚举一次取齐。"""
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt
    except ImportError:
        raise HTTPException(status_code=503, detail="export dependency missing")
    return SimpleNamespace(Document=Document, qn=qn, Pt=Pt, Cm=Cm,
                           WD_ALIGN_PARAGRAPH=WD_ALIGN_PARAGRAPH,
                           OxmlElement=OxmlElement)


def _import_imaging():
    """延迟导入 Pillow（既有依赖，requirements.txt:Pillow>=10.0）：缺失不阻断
    文本报告——照片分节降级为「图片处理组件缺失」，仍 200（照片是增强面，
    不是契约必需面；只有 python-docx 缺失才 503）。"""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    return SimpleNamespace(Image=Image, ImageOps=ImageOps)


def _xml_safe_text(value: Any) -> str:
    """docx 文本清洗：替换 XML 1.0 非法控制字符为空格（不动合法字符与 \n/\t），
    统一 \r\n / \r → \n（python-docx 在 run 内按 <w:br/> 落换行）。"""
    s = str(value)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return _XML_ILLEGAL_RE.sub(" ", s)


def _style_run(run, deps, *, east: str = DOCX_BODY_FONT,
               size: float = DOCX_BODY_PT, bold: bool = False, color=None):
    """给 run 显式设西文字体 + 中文字体 + 字号（w:sz 落 document.xml，非仅样式表）。

    用户实测「w:sz 字号设置为 0 处」的根因：原实现只在 styles.xml 设样式，
    Word/WPS 对未显式标注的 run 走默认主题字号。这里每个 run 都显式设，
    同时 w:eastAsia 保证中文不回退到西文字体。"""
    run.font.name = DOCX_LATIN_FONT
    run.font.size = deps.Pt(size)
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    run._element.get_or_add_rPr().get_or_add_rFonts().set(deps.qn("w:eastAsia"), east)
    return run


def _add_body_para(doc, deps, text: Any, *, size: float = DOCX_BODY_PT,
                   east: str = DOCX_BODY_FONT, align=None, spacing=None,
                   space_after: float = 6, bold: bool = False, color=None):
    """正文段落（统一行距 + 显式字号）；文本一律经 _xml_safe_text 纯文本写入。"""
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = DOCX_LINE_SPACING if spacing is None else spacing
    p.paragraph_format.space_after = deps.Pt(space_after)
    if align is not None:
        p.alignment = align
    _style_run(p.add_run(_xml_safe_text(text if text is not None else "")), deps,
               east=east, size=size, bold=bold, color=color)
    return p


def _style_id(doc, deps, name: str) -> Optional[str]:
    """段落样式 id（按名查一次即缓存）：python-docx 每次 `add_paragraph(style=名)`
    都走 styles.xml 全量查找（实测约 1.1ms/次），500 条 × 10 个分节标题会白花
    ~5.5s。默认模板的样式 id 恒定（Title/Heading1/Heading2），故模块级缓存；
    查不到 → None（回退按名设置，不静默丢样式）。"""
    key = (name,)
    if key in _DOCX_STYLE_IDS:
        return _DOCX_STYLE_IDS[key]
    from docx.enum.style import WD_STYLE_TYPE
    try:
        sid = doc.part.get_style_id(name, WD_STYLE_TYPE.PARAGRAPH)
    except Exception:   # noqa: BLE001 - 样式表异常时回退按名设置
        sid = None
    _DOCX_STYLE_IDS[key] = sid
    return sid


def _add_para_with_style(doc, deps, name: str):
    """按样式名建段落（优先用缓存 id 直写 w:pStyle，避免重复样式查找）。"""
    p = doc.add_paragraph()
    sid = _style_id(doc, deps, name)
    if sid:
        p._p.style = sid
    else:
        p.style = doc.styles[name]
    return p


def _add_section_heading(doc, deps, text: str, level: int = 1):
    """分节标题（层级样式 Heading N + 显式中文字体/字号）。"""
    p = _add_para_with_style(doc, deps, f"Heading {level}")
    p.paragraph_format.space_before = deps.Pt(12)
    p.paragraph_format.space_after = deps.Pt(6)
    _style_run(p.add_run(_xml_safe_text(text)), deps, east=DOCX_HEAD_FONT,
               size=DOCX_HEADING_PT if level == 1 else DOCX_BODY_PT + 1, bold=True)
    return p


def _add_title(doc, deps, text: str):
    """文档标题：Title 样式 + 居中 + 显式黑体 20pt。"""
    p = _add_para_with_style(doc, deps, "Title")
    p.alignment = deps.WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = deps.Pt(6)
    _style_run(p.add_run(_xml_safe_text(text)), deps, east=DOCX_HEAD_FONT,
               size=DOCX_TITLE_PT, bold=True)
    return p


def _apply_docx_fonts(doc, deps) -> None:
    """显式设中文字体与页面（G14）：python-docx 默认模板只有西文字体，w:eastAsia
    不设时 Word/WPS 会按主题字体回退。标题黑体、正文宋体（公文体例）。"""
    for style_name, east, size in (("Normal", DOCX_BODY_FONT, DOCX_BODY_PT),
                                   ("Title", DOCX_HEAD_FONT, DOCX_TITLE_PT),
                                   ("Heading 1", DOCX_HEAD_FONT, DOCX_HEADING_PT),
                                   ("Heading 2", DOCX_HEAD_FONT, DOCX_BODY_PT + 1)):
        style = doc.styles[style_name]
        style.font.name = DOCX_LATIN_FONT
        style.font.size = deps.Pt(size)
        style.element.get_or_add_rPr().get_or_add_rFonts().set(deps.qn("w:eastAsia"), east)
    np = doc.styles["Normal"].paragraph_format
    np.line_spacing = DOCX_LINE_SPACING
    np.space_after = deps.Pt(6)
    section = doc.sections[0]
    section.page_width = deps.Cm(DOCX_PAGE_WIDTH_CM)
    section.page_height = deps.Cm(DOCX_PAGE_HEIGHT_CM)
    section.left_margin = deps.Cm(2.5)
    section.right_margin = deps.Cm(2.5)
    section.top_margin = deps.Cm(2.0)
    section.bottom_margin = deps.Cm(2.0)


def _append_field(paragraph, deps, instr: str, placeholder: str = "1") -> None:
    """在段落末尾注入 Word 域（w:fldSimple）——页脚页码用（python-docx 无原生
    page-number API）。域内容由 Word/WPS 打开时求值；placeholder 仅兜底。"""
    fld = deps.OxmlElement("w:fldSimple")
    fld.set(deps.qn("w:instr"), instr)
    run = deps.OxmlElement("w:r")
    rpr = deps.OxmlElement("w:rPr")
    rfonts = deps.OxmlElement("w:rFonts")
    rfonts.set(deps.qn("w:eastAsia"), DOCX_BODY_FONT)
    rpr.append(rfonts)
    sz = deps.OxmlElement("w:sz")
    sz.set(deps.qn("w:val"), str(int(DOCX_CAPTION_PT * 2)))
    rpr.append(sz)
    run.append(rpr)
    t = deps.OxmlElement("w:t")
    t.text = placeholder
    run.append(t)
    fld.append(run)
    paragraph._p.append(fld)


def _add_page_footer(doc, deps) -> None:
    """页脚页码「第 X 页 / 共 Y 页」（居中、9pt）：访问 section.footer 即创建
    footer 部件（python-docx 行为，实测产出 word/footer1.xml），再对
    w:fldSimple 注入 PAGE/NUMPAGES 域——Word/WPS 均按页求值。"""
    footer = doc.sections[0].footer
    p = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    p.alignment = deps.WD_ALIGN_PARAGRAPH.CENTER
    _style_run(p.add_run("第 "), deps, size=DOCX_CAPTION_PT)
    _append_field(p, deps, " PAGE ")
    _style_run(p.add_run(" 页 / 共 "), deps, size=DOCX_CAPTION_PT)
    _append_field(p, deps, " NUMPAGES ")
    _style_run(p.add_run(" 页"), deps, size=DOCX_CAPTION_PT)


def _fill_table_cell(cell, deps, text: Any, *, bold: bool = False, size: float = DOCX_BODY_PT):
    """表格单元格：清空默认段落→单个 run（显式字号/中文字体），行距 1.2。"""
    p = cell.paragraphs[0]
    p.paragraph_format.line_spacing = 1.2
    p.paragraph_format.space_after = deps.Pt(0)
    _style_run(p.add_run(_xml_safe_text(text if text is not None else "")), deps,
               size=size, bold=bold)


def _add_kv_table(doc, deps, items):
    """字段区两列表格：标签列窄（3.2cm）/值列宽（12.8cm），固定布局不自动撑开。"""
    table = doc.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    table.autofit = False
    for label, value in items:
        cells = table.add_row().cells
        cells[0].width = deps.Cm(DOCX_TABLE_LABEL_CM)
        cells[1].width = deps.Cm(DOCX_TABLE_VALUE_CM)
        _fill_table_cell(cells[0], deps, label, bold=True)
        _fill_table_cell(cells[1], deps, value)
    table.columns[0].width = deps.Cm(DOCX_TABLE_LABEL_CM)
    table.columns[1].width = deps.Cm(DOCX_TABLE_VALUE_CM)
    return table


# ====== 记录增强取数（照片 / 专业报告 / 治理三档 / 禁止行为 / 规范来源） ======
# 数据源（先读后写）：
# - 照片：image_refs 表按 task 登记（auth_module.py:1204-1216 表定义、
#   image_refs_for_task:1276-1285 查询）；物理文件定位与 GET /api/v2/uploads/
#   {upload_id}/{file} 同一套规则（app_v2.py:369-388）：UPLOAD_DIR_REL=
#   17_运行数据/uploads（app_v2.py:120）、路径 resolve_relative（:134-135）+
#   within_root（03_core/path_safety.py:54-62）。stored_as 形态白名单
#   ^[0-9a-f]{16}\.(jpg|jpeg|png)$（app_v2.py:131）与 ALLOWED_EXTS（:125）。
# - 报告字段：task JSON 的 professional_report（app_v2.py:600-631 GET
#   /analysis-tasks/{task_id} 出参同源；占位骨架判定 project_auth.py:2021-2028）。
#   本模块不直读 JSON 盘：由 app_v2._read_task 注入的行读取器（见
#   _record_docx_context），避免 record_routes 访问任务盘（决策 #12 与
#   12_tests/e2e/test_records_filter_export.py 的 AST 断言）。

def _txt(value: Any) -> str:
    """报告字段文本化（与 13_backend/app.py:1228-1233 的 _txt 同口径）：
    dict 取 description/text/name/statement/item；None → ''。"""
    if value is None:
        return ""
    if isinstance(value, dict):
        return str(value.get("description") or value.get("text") or value.get("name")
                   or value.get("statement") or value.get("item") or "")
    return str(value)


def _as_text_list(value: Any) -> List[str]:
    """列表文本化（与 13_backend/app.py:1221-1226 的 _as_list 同口径 + 逐项 _txt）：
    str → [str]；list → 逐项文本化并去空；其余 → []。"""
    if isinstance(value, str):
        items = [value.strip()] if value.strip() else []
    elif isinstance(value, list):
        items = [_txt(v).strip() for v in value]
    else:
        items = []
    return [s for s in items if s]


def _join_or_dash(items: List[str]) -> str:
    return "；".join(items) if items else _DASH


def _load_report(task: Dict[str, Any]) -> Dict[str, Any]:
    """取专业报告（仅认新 schema；占位骨架/非 dict → {}）。
    判定与 project_auth.report_summary_cols（:2031-2057）同口径：
    is_placeholder_report（:2021-2028）为真即视为无真实报告，禁止拿占位值当真值。"""
    pr = task.get("professional_report")
    if not isinstance(pr, dict) or not pr:
        return {}
    if _pa.is_placeholder_report(pr):
        return {}
    return pr


def _report_compliance(report: Dict[str, Any]) -> Dict[str, Any]:
    cs = report.get("compliance_statement")
    return cs if isinstance(cs, dict) else {}


def _report_standard_list(report: Dict[str, Any]) -> List[str]:
    """规范来源（标准号列表）：优先 compliance_statement.standard_basis
    （output.schema.json:1225-1230），其次顶层 normative_references 的
    standard_number（app.py:1471-1493 归一化产物；app.py:488-526 的 KB 兜底
    注入同样落这里）。只出标准号，名称另列。"""
    out: List[str] = []
    for s in _as_text_list(_report_compliance(report).get("standard_basis")):
        if s and s not in out:
            out.append(s)
    nrs = report.get("normative_references")
    for r in (nrs if isinstance(nrs, list) else []):
        if isinstance(r, dict):
            sn = str(r.get("standard_number") or "").strip()
            if sn and sn not in out:
                out.append(sn)
        elif isinstance(r, str) and r.strip() and r.strip() not in out:
            out.append(r.strip())
    return out


def _report_standard_names(report: Dict[str, Any]) -> List[str]:
    """规范名称列表（与标准号并列出，缺名称的标准号仍保留在标准号列）。"""
    out: List[str] = []
    nrs = report.get("normative_references")
    for r in (nrs if isinstance(nrs, list) else []):
        if isinstance(r, dict):
            nm = str(r.get("standard_name") or "").strip()
            if nm:
                out.append(nm)
    return out


def _report_prohibited(report: Dict[str, Any]) -> List[str]:
    """禁止行为：action_plan.prohibited_actions（output.schema.json:539/567-574，
    必填 minItems 1）；兼容顶层 prohibited_actions（app.py:1479 归一化产物）。"""
    ap = report.get("action_plan")
    items: List[str] = []
    if isinstance(ap, dict):
        items = _as_text_list(ap.get("prohibited_actions"))
    if not items:
        items = _as_text_list(report.get("prohibited_actions"))
    return items


def _report_observations(report: Dict[str, Any]) -> str:
    """现场观察摘要：observations_summary（prompt_builder.py:396-400 定义的
    2-4 句连贯段落）；缺失回落到 cause_chain 的 statement 拼接（同为报告真实字段）。"""
    s = str(report.get("observations_summary") or "").strip()
    if s:
        return s
    chain = []
    cc = report.get("cause_chain")
    for c in (cc if isinstance(cc, list) else []):
        if isinstance(c, dict):
            st = _txt(c.get("statement")).strip()
            if st:
                chain.append(st)
    return "；".join(chain)


def _report_treatment_tiers(report: Dict[str, Any]) -> List[Dict[str, str]]:
    """治理三档（方案名 + 适用条件一行）。数据源按 schema 依次：
    1) treatment_options.permanent_options（output.schema.json:670+ / prompt_builder.py:404-409：
       每项 {option_name, target_mechanism, applicable_when[], ...}）
    2) treatment_options.options（output.schema.json:695+：{option_id, strategy,
       applicable_hazards[], prerequisites[]}）
    3) app_v2.get_treatment_options 的缓存形态 {name, applies_when[]}（app_v2.py:1875-1905）
    最多 3 档；各档字段缺失一律「—」，不编造方案名。"""
    to = report.get("treatment_options")
    tiers: List[Dict[str, str]] = []
    if isinstance(to, dict):
        perm = to.get("permanent_options")
        for idx, opt in enumerate((perm if isinstance(perm, list) else [])[:3]):
            if not isinstance(opt, dict):
                continue
            name = (str(opt.get("option_name") or "").strip()
                    or _txt(opt.get("strategy")).strip()
                    or _TIER_LABELS[idx])
            cond = _as_text_list(opt.get("applicable_when"))
            if not cond:
                cond = _as_text_list(opt.get("prerequisites"))
            if not cond:
                mech = str(opt.get("target_mechanism") or "").strip()
                cond = [mech] if mech else []
            tiers.append({"label": _TIER_LABELS[idx], "name": name,
                          "condition": _join_or_dash(cond)})
        if not tiers:
            opts = to.get("options")
            for idx, opt in enumerate((opts if isinstance(opts, list) else [])[:3]):
                if not isinstance(opt, dict):
                    continue
                name = (_txt(opt.get("strategy")).strip()
                        or str(opt.get("name") or "").strip()
                        or _TIER_LABELS[idx])
                cond = _as_text_list(opt.get("prerequisites"))
                if not cond:
                    cond = _as_text_list(opt.get("applicable_hazards"))
                tiers.append({"label": _TIER_LABELS[idx], "name": name,
                              "condition": _join_or_dash(cond)})
    return tiers


def _report_immediate_actions(report: Dict[str, Any]) -> List[str]:
    """立即措施：treatment_options 的三段应急建议（prompt_builder.py:404：
    immediate_safety / within_24h / within_7d）+ action_plan.immediate_0_2h。"""
    out: List[str] = []
    to = report.get("treatment_options")
    if isinstance(to, dict):
        for key in ("immediate_safety", "within_24h", "within_7d"):
            out.extend(_as_text_list(to.get(key)))
    ap = report.get("action_plan")
    if isinstance(ap, dict):
        out.extend(_as_text_list(ap.get("immediate_0_2h")))
    out.extend(_as_text_list(report.get("immediate_actions")))
    dedup: List[str] = []
    for s in out:
        if s not in dedup:
            dedup.append(s)
    return dedup


# ====== 照片：登记取数 + 磁盘定位 + Pillow 压缩 ======

def _app_v2_module():
    """取 app_v2 实例（app.py:158-170 已装载并注册 sys.modules）。照片目录常量
    （UPLOAD_DIR_REL，app_v2.py:120）、路径解析（_abs→resolve_relative，
    app_v2.py:134-135）与任务读取（_read_task，app_v2.py:1444-1452）一律复用
    该模块的单点实现，不在本模块另写一套路径拼装。"""
    mod = _sys.modules.get("app_v2")
    if mod is not None:
        return mod
    from importlib import util as _u2
    from pathlib import Path as _Path
    spec = _u2.spec_from_file_location(
        "app_v2", str(_Path(__file__).resolve().parent / "app_v2.py"))
    mod = _u2.module_from_spec(spec)
    _sys.modules["app_v2"] = mod
    spec.loader.exec_module(mod)
    return mod


def _safe_image_path(upload_dir: str, stored_as: str):
    """按 GET /uploads/{upload_id}/{file} 的白名单 + 根目录校验定位物理文件
    （app_v2.py:376-388）：形态不符/越界/非文件 → None（不猜路径）。"""
    if not re.fullmatch(r"up_[0-9a-f]{12}", str(upload_dir or "")):
        return None
    if not re.fullmatch(r"[0-9a-f]{16}\.(jpg|jpeg|png)", str(stored_as or "")):
        return None
    v2 = _app_v2_module()
    root = v2._abs(str(v2.UPLOAD_DIR_REL)).resolve()
    p = (root / upload_dir / stored_as).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        return None
    return p if p.is_file() else None


def _task_photo_refs(task_ids: List[str]) -> Dict[str, List[Dict[str, str]]]:
    """批量取 image_refs（auth_module.image_refs_for_task 同表，一次 IN 查询）：
    返回 {task_id: [{upload_dir, stored_as, image_hash}, ...]}，按 id 升序
    （=登记序，与 GET …/image-refs 出参序一致，app_v2.py:391-399）。"""
    if not task_ids:
        return {}
    am = _pa._auth_module()
    out: Dict[str, List[Dict[str, str]]] = {}
    c = am._conn()
    try:
        am._ensure_image_ref_tables(c)
        rows = c.execute(
            "SELECT task_id, upload_dir, stored_as, image_hash FROM image_refs"
            " WHERE task_id IN (%s) ORDER BY id" % ",".join("?" * len(task_ids)),
            list(task_ids)).fetchall()
    finally:
        c.close()
    for r in rows:
        out.setdefault(r["task_id"], []).append({
            "upload_dir": r["upload_dir"], "stored_as": r["stored_as"],
            "image_hash": r["image_hash"]})
    return out


def _compress_photo(path, imaging) -> Optional[bytes]:
    """Pillow 压缩：EXIF 方向校正 → 宽 ≤1600px（等比）→ RGB JPEG q80。
    读不了/解码失败 → None（该图跳过，不使整单失败）。"""
    try:
        with imaging.Image.open(str(path)) as im:
            im.load()
            im = imaging.ImageOps.exif_transpose(im)
            if im.width > DOCX_PHOTO_MAX_WIDTH_PX:
                ratio = DOCX_PHOTO_MAX_WIDTH_PX / float(im.width)
                im = im.resize((DOCX_PHOTO_MAX_WIDTH_PX,
                                max(1, int(round(im.height * ratio)))),
                               imaging.Image.LANCZOS)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG",
                                   quality=DOCX_PHOTO_JPEG_QUALITY, optimize=True)
            return buf.getvalue()
    except Exception:   # noqa: BLE001 - 单图解码失败降级跳过（不裸 500）
        return None


def _collect_photos(task_ids: List[str], imaging) -> Dict[str, Dict[str, Any]]:
    """每条记录的出图计划：{task_id: {"photos": [(bytes, note)], "skipped": int,
    "truncated": int, "unreadable": int}}。上限见 DOCX_PHOTO_MAX；单图压缩后
    >2MB 跳过并计数；全部照片字节受 DOCX_PHOTO_TOTAL_BUDGET 预算约束。"""
    refs = _task_photo_refs(task_ids)
    out: Dict[str, Dict[str, Any]] = {}
    total_bytes = 0
    for tid in task_ids:
        plan = {"photos": [], "skipped": 0, "truncated": 0, "unreadable": 0}
        out[tid] = plan
        items = refs.get(tid) or []
        if len(items) > DOCX_PHOTO_MAX:
            plan["truncated"] = len(items) - DOCX_PHOTO_MAX
        for ref in items[:DOCX_PHOTO_MAX]:
            if imaging is None:
                plan["unreadable"] += 1
                continue
            path = _safe_image_path(ref["upload_dir"], ref["stored_as"])
            if path is None:
                plan["unreadable"] += 1
                continue
            blob = _compress_photo(path, imaging)
            if blob is None:
                plan["unreadable"] += 1
                continue
            if len(blob) > DOCX_PHOTO_MAX_BYTES:
                plan["skipped"] += 1
                continue
            if total_bytes + len(blob) > DOCX_PHOTO_TOTAL_BUDGET:
                plan["skipped"] += 1
                continue
            total_bytes += len(blob)
            plan["photos"].append(blob)
        plan["total"] = len(items)
    return out


def _normalize_task_ids(raw: Any) -> List[str]:
    """task_ids 入参校验与归一（契约 1~500 项）：
    - 非 list / 空 → 400 'task_ids must be a non-empty list'（未选）
    - 超过 DOCX_MAX_TASKS → 400（超限）
    - 元素接受 str（实库主键）与 int（契约字面「整数数组」写法，按十进制文本匹配），
      统一归一为 str；其它类型 / 空串 / 超 64 字符 / 含路径分隔符 → 400
    - 重复 id 去重保序（zip 内同一条记录只出一个文件）"""
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="task_ids must be a non-empty list")
    if not raw:
        raise HTTPException(status_code=400, detail="task_ids must be a non-empty list")
    if len(raw) > DOCX_MAX_TASKS:
        raise HTTPException(
            status_code=400,
            detail=f"too many task_ids (>{DOCX_MAX_TASKS}, got {len(raw)})")
    out: List[str] = []
    seen = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            raise HTTPException(status_code=400,
                                detail="each task_id must be a string or integer")
        tid = str(item).strip()
        if not tid or not _TASK_ID_RE.fullmatch(tid):
            raise HTTPException(status_code=400, detail="invalid task_id")
        if tid not in seen:
            seen.add(tid)
            out.append(tid)
    return out


def _docx_rows(pid: Any, task_ids: List[str]) -> List[Dict[str, Any]]:
    """按显式 task_id 集取记录行（**与 xlsx 导出同一 SELECT、同一取数范围**：
    project_id 限定 + point_id 非空；只把筛选条件换成 id 集）。
    缺失的 id（不存在/跨项目/无点位）由调用方统一判 404（不区分成因，防探测）。
    标签走 _pa._tags_for_tasks（与 /records、xlsx 同一标签取数面）；判别人显示名
    口径同 _pa.export_record_rows（_member_display，账号被删 → 「已注销用户」）。"""
    placeholders = ",".join("?" * len(task_ids))
    c = _pa._conn()
    try:
        rows = c.execute(
            _pa._RECORDS_SELECT
            + f" WHERE t.project_id=? AND t.point_id IS NOT NULL"
              f" AND t.task_id IN ({placeholders})"
              " ORDER BY t.created_at DESC, t.task_id DESC",
            [int(pid)] + list(task_ids)).fetchall()
        tag_map = _pa._tags_for_tasks(c, [r["task_id"] for r in rows])
    finally:
        c.close()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["tags"] = tag_map.get(d["task_id"], [])
        d["owner_name"] = _pa._member_display(
            ({"display_name": d.get("owner_display"), "real_name": d.get("owner_real"),
              "username": d.get("owner_uname")} if d.get("owner_uname") is not None else None))
        out.append(d)
    return out


def _load_task_payloads(task_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """批量取 task JSON（professional_report 等字段的唯一事实源）。
    读盘动作委托 app_v2._read_task（app_v2.py:1444-1452，含任务级锁与 404 语义），
    本模块不出现文件 I/O 调用——保持 record_routes 的「不扫任务盘」静态口径
    （12_tests/e2e/test_records_filter_export.py:477-523 的 AST 断言）。
    单条 JSON 读失败（被并发清理/损坏）→ 跳过该条（报告字段退化为全「—」），
    不让单条脏数据打崩整批导出。"""
    v2 = _app_v2_module()
    out: Dict[str, Dict[str, Any]] = {}
    for tid in task_ids:
        try:
            data = v2._read_task(tid)
        except HTTPException:
            continue
        except Exception:   # noqa: BLE001 - 单条损坏降级，不裸 500
            continue
        if isinstance(data, dict):
            out[tid] = data
    return out


def _build_docx_report(row: Dict[str, Any], project_name: str, stamp_text: str,
                       deps, *, report: Optional[Dict[str, Any]] = None,
                       photo_plan: Optional[Dict[str, Any]] = None) -> bytes:
    """单条记录的判读快报（Word 字节流）。

    排版（G8 用户实测问题逐项修复）：标题居中 20pt 黑体、字段区两列表格
    （标签列 3.2cm / 值列 12.8cm，固定布局）、分节标题 Heading 1 14pt 黑体、
    正文 10.5pt 宋体 + 1.5 倍行距、页脚「第 X 页 / 共 Y 页」。每个 run 显式写
    w:sz 与 w:eastAsia（不是只改样式表）。

    内容全部来自记录行与 task/professional_report 真实字段，缺值一律「—」：
    记录信息表 / 现场观察摘要 / 核心描述 / 立即措施 / 治理方案三档 /
    禁止行为 / 造价区间 / 规范来源 / 现场照片 / 合规声明。"""
    cols = dict(zip(EXPORT_COLUMNS, _export_cells(row)))
    task_id = _xml_safe_text(row.get("task_id") or _DASH)
    report = report or {}
    plan = photo_plan or {"photos": [], "skipped": 0, "truncated": 0,
                          "unreadable": 0, "total": 0}

    doc = deps.Document()
    _apply_docx_fonts(doc, deps)
    _add_page_footer(doc, deps)
    _add_title(doc, deps, "地质灾害判读快报")
    _add_body_para(doc, deps,
                   f"项目：{project_name or _DASH}　　记录编号：{task_id}　　"
                   f"生成时间：{stamp_text}",
                   align=deps.WD_ALIGN_PARAGRAPH.CENTER, size=DOCX_CAPTION_PT,
                   space_after=10)

    # ---- 一、记录信息（两列字段表） ----
    _add_section_heading(doc, deps, "一、记录信息")
    _add_kv_table(doc, deps, [
        ("紧急等级", cols["紧急等级"]),
        ("灾种", cols["灾种"]),
        ("判别时间", cols["判别时间"]),
        ("点位编号", cols["点位编号"]),
        ("点位备注名", cols["备注名"]),
        ("点位状态", cols["点位状态"]),
        ("位置（经纬度）", cols["经纬度"]),
        ("判别人", cols["判别人"]),
        ("标签", cols["标签"]),
        ("记录编号", task_id),
    ])

    # ---- 二、现场观察摘要（报告 observations_summary；缺失 → cause_chain 拼接） ----
    _add_section_heading(doc, deps, "二、现场观察摘要")
    _add_body_para(doc, deps, _report_observations(report) or _DASH)

    # ---- 三、核心描述与立即措施 ----
    _add_section_heading(doc, deps, "三、核心描述")
    _add_body_para(doc, deps, cols["专业描述"])
    _add_section_heading(doc, deps, "四、立即措施")
    immediate = _as_text_list(cols["治理方案要点"])
    actions = _report_immediate_actions(report)
    if actions:
        for idx, item in enumerate(actions, start=1):
            _add_body_para(doc, deps, f"{idx}. {item}", space_after=3)
    else:
        _add_body_para(doc, deps, _join_or_dash(immediate))

    # ---- 五、治理方案（三档：方案名 + 适用条件一行） ----
    _add_section_heading(doc, deps, "五、治理方案")
    tiers = _report_treatment_tiers(report)
    if tiers:
        _add_kv_table(doc, deps, [
            (f"{t['label']}：{t['name']}", t["condition"]) for t in tiers])
    else:
        _add_body_para(doc, deps, _DASH)

    # ---- 六、禁止行为 ----
    _add_section_heading(doc, deps, "六、禁止行为")
    prohibited = _report_prohibited(report)
    if prohibited:
        for idx, item in enumerate(prohibited, start=1):
            _add_body_para(doc, deps, f"{idx}. {item}", space_after=3)
    else:
        _add_body_para(doc, deps, _DASH)

    # ---- 七、造价区间 ----
    _add_section_heading(doc, deps, "七、造价区间")
    _add_body_para(doc, deps, cols["造价暂估"])

    # ---- 八、规范来源（标准号列表） ----
    _add_section_heading(doc, deps, "八、规范来源")
    standards = _report_standard_list(report)
    names = _report_standard_names(report)
    if standards:
        for idx, sn in enumerate(standards, start=1):
            line = f"{idx}. {sn}"
            if idx <= len(names) and names[idx - 1]:
                line += f"《{names[idx - 1]}》"
            _add_body_para(doc, deps, line, space_after=3)
    else:
        _add_body_para(doc, deps, _DASH)

    # ---- 九、现场照片（≤6 张、14cm 宽、题注「现场照片 N」） ----
    _add_section_heading(doc, deps, "九、现场照片")
    photos = plan.get("photos") or []
    if photos:
        for idx, blob in enumerate(photos, start=1):
            pic_para = doc.add_paragraph()
            pic_para.alignment = deps.WD_ALIGN_PARAGRAPH.CENTER
            pic_para.paragraph_format.space_after = deps.Pt(2)
            pic_para.add_run().add_picture(io.BytesIO(blob), width=deps.Cm(DOCX_PHOTO_WIDTH_CM))
            _add_body_para(doc, deps, f"现场照片 {idx}", size=DOCX_CAPTION_PT,
                           align=deps.WD_ALIGN_PARAGRAPH.CENTER, space_after=8)
    else:
        _add_body_para(doc, deps, "（该记录未存照片）")
    notes: List[str] = []
    if plan.get("truncated"):
        notes.append(f"另有 {plan['truncated']} 张照片超出单条 {DOCX_PHOTO_MAX} 张上限，"
                     f"未收录")
    if plan.get("skipped"):
        notes.append(f"{plan['skipped']} 张照片压缩后超过 "
                     f"{DOCX_PHOTO_MAX_BYTES // (1024 * 1024)}MB，已跳过")
    if plan.get("unreadable"):
        notes.append(f"{plan['unreadable']} 张照片文件缺失或无法解码，已跳过")
    for note in notes:
        _add_body_para(doc, deps, f"注：{note}", size=DOCX_CAPTION_PT, space_after=3)

    # ---- 十、合规声明 ----
    _add_section_heading(doc, deps, "十、合规声明")
    _add_body_para(doc, deps, _COMPLIANCE_TEXT)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_docx_zip(rows: List[Dict[str, Any]], project_name: str,
                    stamp_text: str, *,
                    reports: Optional[Dict[str, Dict[str, Any]]] = None,
                    photos: Optional[Dict[str, Dict[str, Any]]] = None) -> bytes:
    """按记录行生成 zip（每条一个 docx_<taskId>.docx）。依赖缺失 → 503（在生成
    循环前置触发导入，不白跑格式转换）；zip 用标准库 zipfile（ZIP_DEFLATED）。
    体积：无照片时 500 条约 17MB（单份 36KB，python-docx 模板固定开销约 34KB）；
    带照片时受 DOCX_PHOTO_MAX/DOCX_PHOTO_MAX_BYTES/DOCX_PHOTO_TOTAL_BUDGET 三重约束。
    reports/photos 为按 task_id 的预取结果（缺省空：无报告字段/无照片）。"""
    deps = _import_document()
    reports = reports or {}
    photos = photos or {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for row in rows:
            tid = row["task_id"]
            payload = _build_docx_report(
                row, project_name, stamp_text, deps,
                report=reports.get(tid) or {},
                photo_plan=photos.get(tid) or None)
            zf.writestr(f"docx_{tid}.docx", payload)
    return buf.getvalue()


def _zip_content_disposition(stamp: str) -> str:
    """zip 文件名（契约字面）：records_docx_<YYYYmmdd_HHMMSS>.zip；同时给 ASCII
    filename 与 RFC 5987 filename*（全 ASCII，safe='' 与 xlsx 同款编码口径）。"""
    fname = f"records_docx_{stamp}.zip"
    quoted = urllib.parse.quote(fname, safe="")
    return f"attachment; filename=\"{fname}\"; filename*=UTF-8''{quoted}"


@router.post("/projects/{pid}/records/export-docx")
def export_records_docx(request: Request, pid: int,
                        payload: Optional[Dict[str, Any]] = None) -> Response:
    """按选定记录批量导出 Word 判读快报（zip 打包，契约 A↔B）：
    body {"task_ids": ["ts_xxx", ...]}（1~500 项）；每条记录一个 docx_<taskId>.docx，
    内容 = 简洁判读快报（紧急等级/灾种/时间/点位与位置/核心描述/立即措施/造价区间/
    合规声明），取值经 _export_cells 与 xlsx 逐字同源，缺值「—」。
    权限：项目成员（read），非成员/软删 404（同 xlsx 导出）；archived 可导出。
    错误码：task_ids 未选/超限/元素非法 → 400；记录不存在/跨项目/无点位 → 404；
    python-docx 缺失 → 503 'export dependency missing'（**不得 500**）。
    请求体非 JSON 对象（如数组）/JSON 语法错误 → 422（FastAPI 解析层，与 xlsx
    端点非整数 query 文本 422 同口径）。
    **同步 def**：FastAPI 放线程池（500 条无照片实测约 28s / 单份 56ms，
    不得阻塞事件循环；有照片时另加压缩与嵌入开销）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    ids = _normalize_task_ids((payload or {}).get("task_ids"))
    rows = _docx_rows(pid, ids)
    if len(rows) != len(ids):
        # 不区分「不存在 / 跨项目 / 无点位」：统一 404，防跨项目探测（同 xlsx 口径）
        raise HTTPException(status_code=404, detail="record not found")
    project = _pa.get_project(pid) or {}
    stamp = time.strftime("%Y%m%d_%H%M%S")
    stamp_text = time.strftime("%Y-%m-%d %H:%M:%S")
    # 报告字段：task JSON 的 professional_report（仅新 schema，占位骨架→{}）
    payloads = _load_task_payloads([r["task_id"] for r in rows])
    reports = {tid: _load_report(t) for tid, t in payloads.items()}
    # 照片：image_refs 登记 → 磁盘定位 → Pillow 压缩（≤6 张/条，宽≤1600，q80）
    photos = _collect_photos([r["task_id"] for r in rows], _import_imaging())
    body = _build_docx_zip(rows, str(project.get("name") or ""), stamp_text,
                           reports=reports, photos=photos)
    headers = {
        "Content-Disposition": _zip_content_disposition(stamp),
        "Content-Length": str(len(body)),
    }
    return Response(content=body, media_type=ZIP_MEDIA_TYPE, headers=headers)


# ====== G2：记录批量删除（硬删；决策 #18「记录删除」票） ======
# 契约：DELETE /api/v2/projects/{pid}/records?task_ids=ts_a,ts_b
#   - task_ids：逗号分隔文本主键（ts_ 前缀，非整数），1~500 项，去重保序；
#   - 成功：{ok:true, deleted:N, skipped:[{task_id, reason}]}（skipped=未删除的逐条原因）；
#   - 错误：参数非法/超限 400；非成员/跨项目/已软删 404；他人记录 403；
#     含已复核定稿记录 409（detail 列出不可删的 task_id）；
#     archived 项目 403（require_project('write')，与点位删除同口径）。
# 口径（20_docs/小程序项目协作优化方案.md:510/:979/:1264/:1343）：**硬删**——task
# JSON + project_tasks 行 + record_tags/record_revisions 同步清 + image_refs 引用
# 释放（物理文件按引用计数归零才删）。**先写审计（app_v2._audit，fail-closed）后删除**，
# 审计 payload 含操作人/时间/task_ids + 复核留痕/标签/修改留档/13 列导出快照——
# 「留痕不随任务销毁」。
# **本模块不扫任务盘**（决策 #12 + 12_tests/e2e/test_records_filter_export.py:509-521
# 静态门禁）：task JSON 的删除经 `_unlink_task_json` 复用 app_v2 的 `_task_path`/
# `_task_lock` 单点（既有 `_load_task_payloads` 委托 `_read_task` 的同款范式），图片引用
# 释放委托 `app_v2.release_task_image_refs`，行删除委托
# `project_auth.delete_record_rows`。


def _delete_skipped(task_id: str, reason: str) -> Dict[str, str]:
    return {"task_id": task_id, "reason": reason}


# ====== G2 硬删留底（9.7）：22_backup/trash/records-<ts>-<batch>/ ======
# 20_docs/小程序项目协作优化方案.md:1314「任务/记录硬删前将 task JSON 快照写入
# 22_backup/trash/（保留 7 天后清理）」、:1318「从 trash 找回单个误删任务 JSON
# （快照含删除前 status）」、:1320「硬删后 trash 有留底、可找回」。
# 留底根可用环境变量覆盖（同 app_v2 的 GEA_AUDIT_DB 范式）：测试/运维指向隔离目录，
# 未设置时落仓库内 22_backup/trash（16_scripts/migrate_v2_tasks.py:215 同款默认）。
TRASH_DIR_ENV = "GEA_TRASH_DIR"
_TRASH_RETENTION_DAYS = 7
# 只清理本端点命名的留底目录（records-YYYYmmdd-HHMMSS-<batch8>），杜绝误删他目录
_TRASH_DIR_RE = re.compile(r"^records-\d{8}-\d{6}-[0-9a-f]{8}$")


def _trash_root() -> Path:
    env = (os.environ.get(TRASH_DIR_ENV) or "").strip()
    return Path(env) if env else Path(_pa._ROOT) / "22_backup" / "trash"


def _prune_expired_trash(root: Path) -> None:
    """留底保留 7 天（20_docs/…:1314）：只清本端点生成的 `records-*` 目录（按目录
    mtime 计龄），不碰 `migrate-*` 等其他留底。best-effort：清理失败只告警，
    绝不影响删除主流程（清备份失败不应阻断业务，但也不能静默）。"""
    cutoff = time.time() - _TRASH_RETENTION_DAYS * 86400
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for d in entries:
        if not _TRASH_DIR_RE.fullmatch(d.name) or not d.is_dir():
            continue
        try:
            if d.stat().st_mtime >= cutoff:
                continue
            for f in d.iterdir():
                if f.is_file():
                    f.unlink()
            d.rmdir()
            _sys.stderr.write(f"[info] trash retention removed: {d}\n")
        except OSError as e:
            _sys.stderr.write(f"[warn] trash retention failed: {d}: {e}\n")


class _TrashSnapshotError(OSError):
    """留底写入失败（fail-closed：此时不得 unlink，表行也不得删）。"""


def _write_bytes_durable(path: Path, data: bytes) -> None:
    """fsync + 原子替换：快照要么完整可见，要么不存在（不留半个 JSON）。
    写失败（磁盘满/权限/只读）一律上抛 OSError，由调用方按 fail-closed 处理。"""
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def _trash_task_json(task_id: str, pid: int, caller: Dict[str, Any],
                     batch_id: str, src: Path,
                     final_snapshot: Dict[str, Any]) -> Path:
    """硬删前留底：task JSON **原文** + 元数据写入 22_backup/trash/。

    目录：`records-<YYYYmmdd-HHMMSS>-<batch8>/`；快照文件名保持 `<task_id>.json`
    （直接复制回任务目录即可找回），同名 `.meta.json` 记 task_id/project_id/
    删除前 status/删除时间/操作人/batch_id/project_tasks 行，以及**锁内最终快照**
    `final_snapshot`（删除前在同一把任务锁内重读的 row/tags/revisions/reviews/
    export_row——意图审计之后的并发编辑与退回复核结论也随留底持久化）。
    **fail-closed**：任何写失败上抛 OSError，调用方跳过该条（task JSON 与表行都不动），
    绝不「先毁后补」。"""
    status = final_snapshot.get("status")
    row = final_snapshot.get("project_task_row")
    root = _trash_root()
    root.mkdir(parents=True, exist_ok=True)
    _prune_expired_trash(root)
    d = root / f"records-{time.strftime('%Y%m%d-%H%M%S')}-{batch_id[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    raw = src.read_bytes()
    # 删除前 status 以 task JSON（决策 #12：事实存储）为准，取不到再退回索引行值
    try:
        data = json.loads(raw.decode("utf-8"))
        json_status = data.get("status") if isinstance(data, dict) else None
    except (ValueError, UnicodeDecodeError):
        json_status = None
    status_before = json_status if json_status else (status if status is not None else "")
    dst = d / f"{task_id}.json"
    _write_bytes_durable(dst, raw)
    meta = {
        "task_id": task_id,
        "project_id": int(pid),
        "status_before_delete": status_before,
        "status_in_json": json_status,
        "deleted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "deleted_by_uid": int(caller.get("uid") or 0),
        "deleted_by_name": caller.get("name") or "",
        "batch_id": batch_id,
        "snapshot_file": dst.name,
        "source_file": src.name,
        "project_task_row": row,
        "final_snapshot": final_snapshot,
        "retention_days": _TRASH_RETENTION_DAYS,
        "restore_hint": "将快照文件复制回任务 JSON 目录（tasks/<task_id>.json）即可找回；"
                        "表行与复核/标签/修改留档见同批 audit_event 的 payload。",
    }
    _write_bytes_durable(d / f"{task_id}.meta.json",
                         json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))
    return dst


def _archive_and_unlink_task_json(task_id: str, pid: int,
                                  caller: Dict[str, Any], batch_id: str,
                                  final_snapshot: Dict[str, Any]) -> bool:
    """持任务锁完成「留底 → unlink」；返回是否真实 unlink。

    为什么路径/锁不在本模块另写：`app_v2._task_path`（app_v2.py:455）与
    `app_v2._task_lock`（app_v2.py:1459）是任务 JSON 路径解析与任务级互斥的唯一
    实现；本模块只需 `_app_v2_module()` 取实例后调用（同 `_load_task_payloads`
    委托 `_read_task` 的既有范式）。静态门禁
    12_tests/e2e/test_records_filter_export.py:509-521 只禁「17_运行数据」字面量与
    `_task_json_path`/`task_identity` 符号——本条经 v2 模块属性访问，不命中。

    留底写失败 → OSError 上抛（fail-closed；调用方跳过该条）。task JSON 本就不存在
    → 返回 False（无内容可留底，调用方仍可继续删表行）。调用方在更外层还持同一把
    RLock（app_v2._task_lock 可重入），用于把「锁内复核定稿 → 留底 → unlink」收成
    一个原子段。

    **顺序红线**（盘点 gap #6）：必须在删 project_tasks 行**之前**执行本函数。
    `project_auth.task_identity` 在索引无行时会回读 task JSON 并 `INSERT OR IGNORE`
    补行（project_auth.py:1108-1129），反序会被并发请求把索引行补回来（复活）。"""
    v2 = _app_v2_module()
    p = v2._task_path(task_id)      # 形态非法 → 400（调用方已按 _TASK_ID_RE 校验）
    with v2._task_lock(task_id):
        if not p.is_file():
            return False
        try:
            _trash_task_json(task_id, pid, caller, batch_id, p, final_snapshot)
        except Exception as e:   # noqa: BLE001 - 任何留底失败都不得继续 unlink
            raise _TrashSnapshotError(str(e)) from e
        p.unlink()   # 留底已成功；unlink 失败按 OSError 由调用方逐条上报
        return True


def _review_records_for_tasks(task_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """批量取复核留痕（删除前审计快照用；**一次 IN 查询**，不逐条 N+1）。
    取数面同 `auth_module.list_review_records`（同表同序），只是把单条换成批量。"""
    out: Dict[str, List[Dict[str, Any]]] = {tid: [] for tid in task_ids}
    if not task_ids:
        return out
    am = _pa._auth_module()
    c = _pa._conn()
    try:
        am._ensure_review_records(c)
        rows = c.execute(
            "SELECT * FROM review_records WHERE task_id IN (%s) ORDER BY task_id, round"
            % ",".join("?" * len(task_ids)), list(task_ids)).fetchall()
    finally:
        c.close()
    for r in rows:
        out[r["task_id"]].append(dict(r))
    return out


def _record_delete_audit_payload(pid: int, caller: Dict[str, Any], ids: List[str],
                                 snap: Optional[Dict[str, Dict[str, Any]]] = None,
                                 batch_id: str = "") -> Dict[str, Any]:
    """删除前审计快照（**只读**，不写任何表）：操作人/时间/task_ids + 逐条留痕。

    逐条内容全部取自既有取数面，不新造口径：
    - export_row：`_export_cells`（13 列字面常量）与 EXPORT_COLUMNS 逐序 zip；
    - review_records：review_records 全轮 verdict/reason/comment/reviewer_uid/
      reviewed_at/round（删后不可复原——20_docs/…:540 要求快照）；
    - record_tags / record_revisions：project_auth.delete_records_snapshot
      （record_revisions 全仓无 SELECT 的只写表，changes_json 一并留档）；
    - images：image_refs 行（release_task_image_refs 的输入面）。
    """
    snap = snap if snap is not None else _pa.delete_records_snapshot(pid, ids)
    export_rows = {r["task_id"]: r for r in _docx_rows(pid, ids)}
    reviews = _review_records_for_tasks(ids)
    image_refs = _task_photo_refs(ids)
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    records: List[Dict[str, Any]] = []
    for tid in ids:
        item = snap.get(tid) or {"row": None, "tags": [], "revisions": []}
        row = export_rows.get(tid)
        records.append({
            "task_id": tid,
            "project_id": pid,
            "owner_uid": int((item.get("row") or {}).get("owner_uid") or 0),
            "point_id": (item.get("row") or {}).get("point_id"),
            "status": (item.get("row") or {}).get("status") or "",
            "export_row": (dict(zip(EXPORT_COLUMNS, _export_cells(row)))
                           if row else None),
            "review_records": reviews.get(tid) or [],
            "record_tags": item.get("tags") or [],
            "record_revisions": item.get("revisions") or [],
            "images": image_refs.get(tid) or [],
        })
    return {"phase": "intent", "batch_id": batch_id,
            "uid": int(caller.get("uid") or 0), "actor_name": caller.get("name") or "",
            "role": caller.get("role") or "", "project_id": pid, "ts": now,
            "task_ids": list(ids), "requested": len(ids), "records": records}


def _record_delete_result_payload(batch_id: str, pid: int, caller: Dict[str, Any],
                                  ids: List[str], deleted: List[str],
                                  skipped: List[Dict[str, str]],
                                  warnings: List[Dict[str, str]],
                                  json_removed: List[str],
                                  final_records: Optional[List[Dict[str, Any]]] = None,
                                  error: Optional[str] = None,
                                  aborted: Optional[str] = None,
                                  rows_rolled_back: bool = False) -> Dict[str, Any]:
    """删除**结束后**的结果审计 payload（与先写的 `record_delete` 意图审计同
    batch_id 成对）：事后可区分「真删 / 跳过 / 回滚」。

    意图审计（action='record_delete'，删除前写）只能证明「准备删哪些」；删除过程中
    锁内复核定稿、留底失败、并发已删、表删回滚都会让事实偏离意图。本 payload 的
    `deleted`/`skipped`/`warnings`/`json_removed`/`rows_rolled_back`/`error` 全部
    按**实际结果**填写（20_docs/…:510「谁删的、删了什么…可查」/:553「前后状态」）。
    `final_records` 为**锁内最终快照**（同一把任务锁内、unlink 前重读的
    row/tags/revisions/reviews/export_row）：意图审计之后并发提交的 PATCH 与
    submit/review 留痕不会因「快照早于锁」被无审计销毁；同一快照同时写入该批
    trash 的 .meta.json（删除前持久化）。"""
    return {
        "phase": "result", "batch_id": batch_id,
        "uid": int(caller.get("uid") or 0), "actor_name": caller.get("name") or "",
        "role": caller.get("role") or "", "project_id": int(pid),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "task_ids": list(ids), "requested": len(ids),
        "ok": error is None and aborted is None,
        "deleted": list(deleted), "deleted_count": len(deleted),
        "skipped": list(skipped), "skipped_count": len(skipped),
        "warnings": list(warnings), "json_removed": list(json_removed),
        # 锁内最终快照：意图审计之后、unlink 之前的并发编辑/复核结论（若有）在此，
        # 与 trash .meta.json 的 final_snapshot 同源（20_docs:510/:553 的原子留痕）。
        "final_records": list(final_records or []),
        "rows_rolled_back": bool(rows_rolled_back),
        "aborted": aborted, "error": error,
    }


def _audit_delete_result(v2, pid: int, payload: Dict[str, Any]) -> Optional[str]:
    """补写结果审计（独立 action='record_delete_result'，与意图审计同 batch_id）。

    返回告警文本（写失败时），由成功路径并入响应 warnings；503 路径只落 stderr——
    结果审计写失败不得把「已删除但收尾告警」的 503 变成裸 500，也不得谎报成功。"""
    try:
        v2._audit("record_delete_result", str(pid), payload,
                  actor=f"uid:{payload.get('uid') or 0}")
        return None
    except Exception as e:   # noqa: BLE001 - 审计不可用：不静默，不改变已发生的删除事实
        _sys.stderr.write(f"[warn] record_delete_result audit failed: {e}\n")
        return f"删除结果审计写入失败，请联系管理员核查：{e!r}"


@router.delete("/projects/{pid}/records")
def delete_records(request: Request, pid: int,
                   task_ids: Optional[str] = None) -> Dict[str, Any]:
    """批量删除项目内判别记录（G2「记录删除」票，决策 #18）。

    请求：`?task_ids=ts_a,ts_b`（逗号分隔文本主键，1~500 项，去重保序；复用
    `_parse_task_ids_param` 的形态/上限/去重校验）。成功：
    {ok:true, deleted:N, skipped:[{task_id, reason}]}；`skipped` 逐条如实反馈未删成的
    记录（并发下已被他人删掉 / 锁内复检已定稿 / trash 留底或任务文件删除失败），
    不含被 4xx 闸门整批拒绝的情形
    （400/403/404/409 是**整批**拒绝：一条不合规则该批一条都不删，语义与
    「选择集导出」的 404 一致，避免前端误以为已部分生效）。

    权限（20_docs/…:409-412，与 remove_member/delete_point 同口径「他人 403、
    非成员/跨项目 404」）：
    - 先 `require_project(uid, pid, 'write')`：非成员/软删 → 404（不泄漏存在性）、
      archived → 403（只读）。**登记**：20_docs/…:979 写「软删/归档项目下 403」，
      本票沿用既有 `require_project` 与 `delete_point` 的「软删 404 / 归档 403」
      （决策 #16「不可见→404」优先，避免软删项目暴露存在性）。
    - 未定稿记录：创建者本人可删；项目 owner/全局 admin 可删他人（= task_write_ok，
      project_auth.py:1172-1179）；项目 member 删他人 → 403；
    - 已复核定稿（review_records 存在 verdict='pass' 的复核轮）：**一律 409**
      （工程红线「定稿记录禁止删除」，detail=中文原因 + 不可删的 task_id 清单）。
      判据 = `project_auth.finalized_task_ids`（**任一轮 pass 即命中**，比
      auth_module.has_pass_review 的「最新一轮」取严——正常链路 pass 后不可能再产生
      新轮次（submit 在 app_v2.py:1149-1150 已 409 拦），故两者在可达数据上等价；
      取严只为堵住直插库/解冻重提把已定稿记录变回「可删」的边界，见其 docstring）。
      登记：方案 4.3/7.2 曾写「定稿后仅 manage 可删」，本票按工单红线收严为
      「定稿即不可删（含 owner/admin）」；
    - 本端点路径无 {task_id} 占位，故 router 级 `_require_task_access` 不介入
      （project_auth.py:267-271），归属判定全部在本 handler 内完成。

    删除顺序（**红线**，盘点 gap #6）：快照 → 意图审计（action='record_delete'，
    失败即中止，fail-closed）→ 逐条「锁内复核定稿 → 锁内重读最终快照 → trash 留底
    → unlink task JSON」（`_archive_and_unlink_task_json`，复用 app_v2 的任务路径/
    锁）→ users.db 单事务删
    record_tags/record_revisions/review_records/project_tasks → 事务提交后逐条
    `release_task_image_refs`（删 image_refs 行 + 计数归零才 unlink 物理文件）→
    结果审计（action='record_delete_result'，按实际 deleted/skipped/warnings 回填）。
    必须先删 JSON 再删表行：`task_identity` 在 project_tasks 无行时会回读
    JSON 并 INSERT OR IGNORE 补行（project_auth.py:1108-1129），反序会被并发请求
    复活索引行。

    **硬删留底（9.7，20_docs/…:1314/:1318/:1320）**：每条 JSON 在 unlink 前把原文
    写入 22_backup/trash/records-<ts>-<batch8>/<task_id>.json，同名 .meta.json 记
    task_id/project_id/删除前 status/删除时间/操作人/project_tasks 行与**锁内最终
    快照**（final_snapshot）；保留 7 天后由
    `_prune_expired_trash` 只清理本端点生成的 records-* 目录（不碰 migrate-*）。
    留底根可用 `GEA_TRASH_DIR` 覆盖（测试隔离）。**留底写失败 = fail-closed**：该条
    进 skipped（reason=留底或删除失败），JSON 与表行均不动；不整批静默销毁。

    **审计两段（事后可核对事实）**：删除前 `record_delete` 记意图（含 13 列导出/
    复核/标签/修改留档快照）；删除后 `record_delete_result` 记结果（deleted/
    skipped/warnings/json_removed/rows_rolled_back/error + **final_records**），
    两者同 `batch_id` 成对。`final_records` 是**持任务锁后、unlink 前**重读的快照：
    意图审计与删除锁之间若有并发 PATCH（record_revisions/record_tags）或
    submit/review（review_records/status）提交，其留痕也随结果审计与该批 trash 的
    .meta.json 一并留存，不会被无审计销毁（20_docs/…:510/:553）。
    锁内复检命中定稿 → 该条 skipped（不整批 409，避免已删前序记录后再报整批失败）；
    锁内复检遇存储异常 → 503，detail 列出**已 unlink** 的 task_id（表行未动，重试可
    收口）；表删事务失败 → 回滚后 503，detail 同样列出已 unlink 的 task_id。两种 503
    都不裸 500、不谎报成功，且结果审计照常补写（error 字段带异常原文）。

    对导出/统计/图片的影响（硬删口径，已在交付说明登记）：行立即从 /records、
    /options、xlsx、docx 消失（三处读面全部以 project_tasks.task_id 回联），已下载的
    历史导出文件不受影响但**无法再复现**（13 列快照已进审计）；`_stats.task_count`、
    `list_projects.task_count/last_task_at`、`_POINT_SELECT.task_count/last_urgency`
    即时下降（删掉某点最新带等级记录会让地图着色回退到上一条）；删到该点无记录后
    `delete_point` 的 409 闸门会放开（点位治理面被动打开）；review_records 无外键、
    不随删自动消失——先全轮快照进审计 payload，再随三张关联表同事务删除
    （20_docs/…:510「留痕不随任务销毁」）；record_revisions 删即彻底失去（唯一留档
    进审计）。**task JSON 本身可在 22_backup/trash/records-* 找回（7 天）**；表行
    不会从 trash 自动回灌——找回单个任务后由 `task_identity` 按 JSON 回读重建索引行
    （project_auth.py:1108-1129），复核轮/标签/修改留档需按审计 payload 人工恢复，
    故 trash 是「反悔药」，不替代定期备份。

    在途任务：允许删除（方案只要求前端提示「删除将中止识别」）；后台线程下一次
    `_read_task` 得 404 即退出，不会复活 JSON（盘点 gap #13）。
    """
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "write")   # 非成员/软删 404、archived 403
    ids = _parse_task_ids_param(task_ids)
    if ids is None:   # 契约：缺 task_ids = 未选 → 400（不得当作「删全部」）
        raise HTTPException(status_code=400, detail="task_ids must be a non-empty list")
    batch_id = uuid.uuid4().hex   # 意图/结果审计对照键；同批 trash 目录名也用它防撞
    # ---- 1) 归属与存在性：全部 id 必须属本项目（缺失/跨项目/无行一律 404，防探测）
    try:
        snap = _pa.delete_records_snapshot(pid, ids)
        missing = [tid for tid in ids if not (snap.get(tid) or {}).get("row")]
        if not missing:
            # ---- 2) 逐条权限（身份先于状态）：创建者本人，或项目 owner/全局 admin
            forbidden = [tid for tid in ids
                         if not _pa.task_write_ok(snap[tid]["row"], caller)]
            # ---- 3) 定稿闸门：含任一 pass 记录 → 整批 409，detail 列出不可删的 task_id
            finalized = _pa.finalized_task_ids(ids)
    except _pa.sqlite3.Error as e:   # 存储不可用 → 503（不裸 500；未做任何写入）
        raise HTTPException(status_code=503,
                            detail=f"record store unavailable; delete aborted: {e!r}")
    if missing:
        raise HTTPException(status_code=404, detail="record not found")
    if forbidden:
        raise HTTPException(
            status_code=403,
            detail="only the record author or project owner/admin can delete the record")
    if finalized:
        raise _pa.APIError(
            status_code=409,
            detail=f"{_pa._FINALIZED_DETAIL}：" + "、".join(finalized),
            code="frozen", extra={"task_ids": finalized})
    # ---- 4) 先审计（fail-closed：审计写失败即中止删除）
    v2 = _app_v2_module()
    try:
        v2._audit("record_delete", str(pid),
                  _record_delete_audit_payload(pid, caller, ids, snap, batch_id),
                  actor=f"uid:{caller['uid']}")
    except Exception as e:   # noqa: BLE001 - 审计不可用不得静默销毁（fail-closed）
        raise HTTPException(status_code=503,
                            detail=f"audit unavailable; delete aborted: {e!r}")
    # ---- 5) 持任务锁：复核定稿 → trash 留底 → unlink task JSON；失败逐条进 skipped
    # 锁内二次复核定稿：首次闸门（步骤 3）到 unlink 之间，review 可能把记录判 pass
    # （review 与 submit 都持同一把 v2._task_lock）；这里在锁内复查，命中即跳过，
    # 绝不因竞态删掉定稿记录（逐条如实反馈，而不是整批 409——避免已删前序记录后
    # 再抛 409 造成不一致）。
    # 存储异常：逐条 sqlite 查询同样可能抛（每次新开连接），必须捕获后转 503 并列出
    # 已 unlink 的 task_id——否则全局兜底会裸 500，且留下「JSON 已删、行还在」却无
    # 任何告知的部分状态（验收打回点⑥）。
    failed: Dict[str, str] = {}
    json_removed: List[str] = []
    final_records: List[Dict[str, Any]] = []
    recheck_store_error: Optional[BaseException] = None
    for tid in ids:
        with v2._task_lock(tid):
            try:
                is_finalized = tid in _pa.finalized_task_ids([tid])
            except _pa.sqlite3.Error as e:
                recheck_store_error = e
                break
            if is_finalized:
                failed[tid] = "记录已复核定稿，不可删除"
                continue
            # 锁内最终快照（验收打回③）：意图审计生成于锁外，其后的 PATCH
            # （record_revisions/record_tags）与 submit/review（review_records/status）
            # 可能已在这把锁内提交并返回 200；必须在 unlink/删表前重读，不能让
            # 「复核退回结论/修改留档」被无审计销毁（20_docs/…:510、:553）。
            try:
                snap_one = _pa.delete_records_snapshot(pid, [tid]).get(tid) or {
                    "row": None, "tags": [], "revisions": []}
                final_row = snap_one.get("row") or {}
                if not final_row:   # 并发下记录已被他人删掉：不 unlink、不删行
                    failed[tid] = "记录已不存在"
                    continue
                reviews_one = _review_records_for_tasks([tid]).get(tid) or []
                export_one = next(iter(_docx_rows(pid, [tid])), None)
            except _pa.sqlite3.Error as e:
                recheck_store_error = e
                break
            final_snapshot: Dict[str, Any] = {
                "task_id": tid,
                "project_id": pid,
                "owner_uid": int(final_row.get("owner_uid") or 0),
                "point_id": final_row.get("point_id"),
                "status": final_row.get("status") or "",
                "project_task_row": final_row,
                "export_row": (dict(zip(EXPORT_COLUMNS, _export_cells(export_one)))
                               if export_one else None),
                "review_records": reviews_one,
                "record_tags": snap_one.get("tags") or [],
                "record_revisions": snap_one.get("revisions") or [],
                "snapshot_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "snapshot_phase": "in_lock",
            }
            final_records.append(final_snapshot)
            try:
                # 已不存在 → False，仍视为可继续删表行；留底失败 → 自定义 OSError
                _archive_and_unlink_task_json(
                    tid, pid, caller, batch_id, final_snapshot)
            except _TrashSnapshotError as e:
                _sys.stderr.write(f"[warn] trash snapshot failed: {tid}: {e}\n")
                failed[tid] = "任务 JSON 留底失败，记录未删除"
                continue
            except OSError as e:
                _sys.stderr.write(f"[warn] task json unlink failed: {tid}: {e}\n")
                failed[tid] = "任务文件删除失败，记录未删除"
                continue
        json_removed.append(tid)
    if recheck_store_error is not None:
        skipped_abort: List[Dict[str, str]] = [
            _delete_skipped(tid, failed[tid]) for tid in ids if tid in failed]
        _audit_delete_result(v2, pid, _record_delete_result_payload(
            batch_id, pid, caller, ids, [], skipped_abort, [], json_removed,
            final_records=final_records,
            error=repr(recheck_store_error), aborted="finalized_recheck_store_error"))
        raise HTTPException(
            status_code=503,
            detail="record store unavailable during in-lock recheck; delete aborted;"
                   " task files already removed:"
                   f" {', '.join(json_removed) or '(none)'}; project rows untouched;"
                   f" retry to finish cleanup: {recheck_store_error!r}")
    # ---- 6) users.db 单事务删关联表（record_tags/record_revisions/review_records）
    # 与 project_tasks（全部本任务行）
    deleted_ids: List[str] = []
    c = None
    try:
        c = _pa._conn()
        _pa._auth_module()._ensure_review_records(c)   # 老化库兜底建表（DELETE 前置）
        with c:
            for tid in json_removed:
                if _pa.delete_record_rows(c, tid) == 0:   # 并发下已被他人删掉
                    failed[tid] = "记录已不存在"
                    continue
                deleted_ids.append(tid)
    except Exception as e:   # noqa: BLE001 - 表删失败时 JSON 已删，必须如实上报
        # 事务已整体回滚（行仍在），但 task JSON 已 unlink：该批索引行成为无 JSON 的
        # 残留（task_identity 不会再补行——行还在，只是详情 404）。不静默、不谎报成功。
        # 归 503（存储不可用，可重试：重试时 JSON 已不存在 → 直接删表行即可收口），
        # 不抛裸 500（工程铁律 5）。结果审计照写：deleted=[] / rows_rolled_back=true。
        skipped_now: List[Dict[str, str]] = [
            _delete_skipped(tid, failed[tid]) for tid in ids if tid in failed]
        _audit_delete_result(v2, pid, _record_delete_result_payload(
            batch_id, pid, caller, ids, [], skipped_now, [], json_removed,
            final_records=final_records,
            error=repr(e), aborted="record_rows_delete_failed",
            rows_rolled_back=True))
        raise HTTPException(
            status_code=503,
            detail="record rows delete failed and rolled back; task files already"
                   f" removed: {', '.join(json_removed) or '(none)'};"
                   f" retry to finish cleanup: {e!r}")
    finally:
        if c is not None:
            c.close()
    skipped: List[Dict[str, str]] = [
        _delete_skipped(tid, failed[tid]) for tid in ids if tid in failed]
    # ---- 7) 事务提交后释放图片引用（删行 + 计数归零才 unlink 物理文件）
    warnings: List[Dict[str, str]] = []
    for tid in deleted_ids:
        try:
            v2.release_task_image_refs(tid)
        except Exception as e:   # noqa: BLE001 - 记录已删，物理文件收尾失败如实上报
            _sys.stderr.write(f"[warn] release_task_image_refs failed: {tid}: {e}\n")
            warnings.append(_delete_skipped(tid, "图片引用释放失败，请联系管理员清理"))
    # ---- 8) 结果审计（最后写，按实际结果回填；与意图审计同 batch_id 成对）
    audit_warning = _audit_delete_result(v2, pid, _record_delete_result_payload(
        batch_id, pid, caller, ids, deleted_ids, skipped, warnings, json_removed,
        final_records=final_records))
    if audit_warning:
        warnings.append(_delete_skipped("*", audit_warning))
    out: Dict[str, Any] = {"ok": True, "deleted": len(deleted_ids), "skipped": skipped}
    if warnings:
        out["warnings"] = warnings
    return out


def mount_record_routes(app) -> None:
    app.include_router(router)
