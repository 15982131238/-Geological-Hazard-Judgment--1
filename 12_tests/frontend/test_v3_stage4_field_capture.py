"""
Stage 4 外业 15 秒极简采图强制门禁测试：
1. 校验 v3_capture.css 与 v3_field_capture.js 存在、CSS 花括号配平、加载顺序正确且与 SW 逐字同步；
2. 校验 v2_capture.js 已接入 V3FieldCapture（EXIF/压缩/工况胶囊/离线草稿），且保留原有提交流程；
3. 若本机有 Node.js，真实执行 4 项功能断言：
   - 构造标准二进制 JPEG+EXIF GPS 字节流（30.89125°N, 103.65245°E），验证 extractExifMeta 精确提取；
   - 验证小图豁免规则（保护 tiny_image_guard）与 5MB 大图触发压缩判定；
   - 验证 8 个工况胶囊的幂等开关与手写文本保留；
   - 验证离线草稿箱保存、列表、部分失败保留与重试计数递增。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / "14_miniapp" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
SW_JS = STATIC_DIR / "geohazard-sw.js"
CAPTURE_CSS = STATIC_DIR / "css" / "v3_capture.css"
FIELD_JS = STATIC_DIR / "js" / "v3_field_capture.js"
V2_CAPTURE_JS = STATIC_DIR / "v2_capture.js"


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "link" and "stylesheet" in amap.get("rel", "").lower() and amap.get("href"):
            self.stylesheets.append(amap["href"])
        elif t == "script" and amap.get("src"):
            self.scripts.append(amap["src"])


def test_stage4_assets_mounted_in_order_and_sw_synced():
    for path in (CAPTURE_CSS, FIELD_JS):
        assert path.exists() and path.stat().st_size > 1000, f"Missing or too small Stage 4 asset: {path}"

    cleaned_css = re.sub(r"/\*.*?\*/", "", CAPTURE_CSS.read_text(encoding="utf-8"), flags=re.S)
    assert cleaned_css.count("{") == cleaned_css.count("}"), "Unbalanced braces in v3_capture.css"

    parser = _AssetParser()
    parser.feed(INDEX_HTML.read_text(encoding="utf-8"))

    css_bases = [h.split("?")[0] for h in parser.stylesheets]
    assert "/static/css/v3_capture.css" in css_bases, "v3_capture.css not linked in index.html"
    assert css_bases.index("/static/css/v3_layout.css") < css_bases.index("/static/css/v3_capture.css"), (
        "v3_capture.css must load after v3_layout.css"
    )

    js_bases = [s.split("?")[0] for s in parser.scripts]
    assert "/static/js/v3_field_capture.js" in js_bases, "v3_field_capture.js not loaded in index.html"
    assert js_bases.index("/static/js/v3_field_capture.js") < js_bases.index("/static/v2_capture.js"), (
        "v3_field_capture.js must load BEFORE v2_capture.js"
    )

    sw_text = SW_JS.read_text(encoding="utf-8")
    assert re.search(r"geohazard-v\d+", sw_text), "Missing SW cache version"
    assert not re.search(r",\s*,", sw_text), "Sparse array elision detected in geohazard-sw.js"
    for ref in parser.stylesheets + parser.scripts:
        if ref.startswith("/static/") and "?v=" in ref:
            assert ref in sw_text, f"geohazard-sw.js missing versioned asset: {ref}"


def test_v2_capture_wired_to_stage4_engine():
    text = V2_CAPTURE_JS.read_text(encoding="utf-8")
    assert "V3FieldCapture" in text, "v2_capture.js must integrate window.V3FieldCapture"
    assert "prepareFieldPhoto" in text, "v2_capture.js must call prepareFieldPhoto for EXIF + compression"
    assert "composeConditionNote" in text, "v2_capture.js must wire condition capsules via composeConditionNote"
    assert "syncAllDrafts" in text or "draftStore" in text, "v2_capture.js must wire offline draft queue"


def test_field_capture_engine_via_node():
    node_bin = shutil.which("node")
    if not node_bin:
        return

    node_script = f"""
    const fc = require({json.dumps(str(FIELD_JS))});

    // 1. 构造含真实 EXIF GPS IFD（四川坐标 30.89125°N, 103.65245°E）的合法 JPEG 字节流
    function buildSyntheticExifJpeg() {{
      const buf = Buffer.alloc(142, 0);
      buf.writeUInt16BE(0xFFD8, 0);   // SOI
      buf.writeUInt16BE(0xFFE1, 2);   // APP1
      buf.writeUInt16BE(136, 4);      // APP1 length (2 + 6 + 128)
      buf.write('Exif\\0\\0', 6, 'ascii');

      const t = 12; // TIFF header start
      buf.write('II', t, 'ascii');
      buf.writeUInt16LE(42, t + 2);
      buf.writeUInt32LE(8, t + 4);    // IFD0 offset

      // IFD0 at t + 8
      buf.writeUInt16LE(1, t + 8);
      buf.writeUInt16LE(0x8825, t + 10); // GPSInfoIFDPointer
      buf.writeUInt16LE(4, t + 12);      // LONG
      buf.writeUInt32LE(1, t + 14);
      buf.writeUInt32LE(26, t + 18);     // GPS IFD offset
      buf.writeUInt32LE(0, t + 22);

      // GPS IFD at t + 26 (4 entries)
      buf.writeUInt16LE(4, t + 26);
      // Entry 0: GPSLatitudeRef = 'N'
      buf.writeUInt16LE(0x0001, t + 28);
      buf.writeUInt16LE(2, t + 30);
      buf.writeUInt32LE(2, t + 32);
      buf.write('N', t + 36, 'ascii');
      // Entry 1: GPSLatitude -> offset 80
      buf.writeUInt16LE(0x0002, t + 40);
      buf.writeUInt16LE(5, t + 42);
      buf.writeUInt32LE(3, t + 44);
      buf.writeUInt32LE(80, t + 48);
      // Entry 2: GPSLongitudeRef = 'E'
      buf.writeUInt16LE(0x0003, t + 52);
      buf.writeUInt16LE(2, t + 54);
      buf.writeUInt32LE(2, t + 56);
      buf.write('E', t + 60, 'ascii');
      // Entry 3: GPSLongitude -> offset 104
      buf.writeUInt16LE(0x0004, t + 64);
      buf.writeUInt16LE(5, t + 66);
      buf.writeUInt32LE(3, t + 68);
      buf.writeUInt32LE(104, t + 72);
      buf.writeUInt32LE(0, t + 76);

      // Lat: 30° 53' 28.5" = 30.89125
      buf.writeUInt32LE(30, t + 80);   buf.writeUInt32LE(1, t + 84);
      buf.writeUInt32LE(53, t + 88);   buf.writeUInt32LE(1, t + 92);
      buf.writeUInt32LE(2850, t + 96); buf.writeUInt32LE(100, t + 100);

      // Lon: 103° 39' 8.82" = 103.65245
      buf.writeUInt32LE(103, t + 104); buf.writeUInt32LE(1, t + 108);
      buf.writeUInt32LE(39, t + 112);  buf.writeUInt32LE(1, t + 116);
      buf.writeUInt32LE(882, t + 120); buf.writeUInt32LE(100, t + 124);

      buf.writeUInt16BE(0xFFD9, 140); // EOI
      return buf;
    }}

    (async () => {{
      const exif = await fc.extractExifMeta(buildSyntheticExifJpeg());
      if (!exif) throw new Error('EXIF returned null');
      if (Math.abs(exif.wgs84_lat - 30.89125) > 0.0001 || Math.abs(exif.wgs84_lon - 103.65245) > 0.0001) {{
        throw new Error('EXIF GPS mismatch: ' + JSON.stringify(exif));
      }}

      // 非 JPEG 安全返回 null
      const nonJpeg = await fc.extractExifMeta(Buffer.from('not-a-jpeg'));
      if (nonJpeg !== null) throw new Error('Non-JPEG must return null');

      // 2. 小图豁免与大图压缩判定
      if (!fc.shouldSkipCompression(4096, 64, 64).skip) throw new Error('Tiny image must be skipped');
      if (!fc.shouldSkipCompression(180 * 1024, 1280, 960).skip) throw new Error('Compact image must be skipped');
      if (fc.shouldSkipCompression(6 * 1024 * 1024, 4032, 3024).skip) throw new Error('Large 6MB photo must compress');

      // 3. 8 工况胶囊幂等拼接
      if (fc.CONDITION_CAPSULES.length !== 8 || fc.PHOTO_SLOTS.length !== 3) {{
        throw new Error('Capsule/slot count mismatch');
      }}
      let tags = fc.toggleConditionTag([], '强降雨后');
      tags = fc.toggleConditionTag(tags, '危岩悬空');
      const note1 = fc.composeConditionNote(tags, '坡脚可见新鲜落石');
      const note2 = fc.composeConditionNote(tags, note1);
      if (note1 !== '[现场工况：强降雨后、危岩悬空]\\n坡脚可见新鲜落石' || note2 !== note1) {{
        throw new Error('Idempotent note failed: ' + note2);
      }}
      const noteCleared = fc.composeConditionNote([], note2);
      if (noteCleared !== '坡脚可见新鲜落石') throw new Error('Clear tags failed: ' + noteCleared);

      // 4. 离线草稿箱部分失败重试队列
      const store = fc.createMemoryDraftStore();
      await store.save({{ draftId: 'd1', note: 'ok-item' }});
      await store.save({{ draftId: 'd2', note: 'fail-item' }});
      const res = await fc.syncAllDrafts(store, async (item) => {{
        if (item.draftId === 'd2') throw new Error('offline_timeout');
      }});
      if (res.synced !== 1 || res.failed !== 1 || res.remaining !== 1) {{
        throw new Error('Sync result wrong: ' + JSON.stringify(res));
      }}
      const left = await store.list();
      if (left.length !== 1 || left[0].draftId !== 'd2' || left[0].retryCount !== 1) {{
        throw new Error('Remaining draft state wrong: ' + JSON.stringify(left));
      }}

      // 5. Stage 4.1：haversineMeters 精度 + isNetworkOfflineError 判定
      if (fc.haversineMeters(30.89125, 103.65245, 30.89125, 103.65245) !== 0) {{
        throw new Error('haversine same-point must be 0');
      }}
      const d2 = fc.haversineMeters(30.89, 103.65, 30.90, 103.66);
      if (d2 === null || d2 < 1000 || d2 > 3000) throw new Error('haversine range wrong: ' + d2);
      if (fc.haversineMeters('nan', 0, 0, 0) !== null) throw new Error('haversine NaN must be null');
      if (!fc.isNetworkOfflineError(new Error('Failed to fetch'))) throw new Error('offline err not detected');
      if (!fc.isNetworkOfflineError(new TypeError('Failed to fetch'))) throw new Error('TypeError offline not detected');
      if (fc.isNetworkOfflineError(new Error('409 conflict'))) throw new Error('non-offline misdetected');

      // 6. Stage 4.1：syncAllDrafts 并发互斥锁
      const store2 = fc.createMemoryDraftStore();
      await store2.save({{ draftId: 'c1', note: 'slow' }});
      const slow = async () => {{ await new Promise((r) => setTimeout(r, 120)); }};
      const p1 = fc.syncAllDrafts(store2, slow);
      const p2 = fc.syncAllDrafts(store2, slow);
      const ra = await p1; const rb = await p2;
      if (!rb.busy) throw new Error('concurrent sync must return busy: true');
      if (ra.synced !== 1) throw new Error('first sync must complete: ' + JSON.stringify(ra));

      // 7. Stage 4.1：401 鉴权失效快速熔断
      const store3 = fc.createMemoryDraftStore();
      await store3.save({{ draftId: 'a1' }});
      await store3.save({{ draftId: 'a2' }});
      const err401 = Object.assign(new Error('Unauthorized'), {{ status: 401 }});
      const res3 = await fc.syncAllDrafts(store3, async (item) => {{
        if (item.draftId === 'a1') throw err401;
      }});
      if (!res3.authAborted) throw new Error('401 must set authAborted');
      if (res3.remaining !== 2) throw new Error('401 must keep all drafts: ' + res3.remaining);
      const left3 = await store3.list();
      const a2 = left3.find((x) => x.draftId === 'a2');
      if (a2 && a2.retryCount !== 0) throw new Error('401 must not bump later retryCount');
      console.log('NODE_STAGE4_OK');
    }})().catch((e) => {{ console.error(e); process.exit(1); }});
    """
    proc = subprocess.run([node_bin, "-e", node_script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "NODE_STAGE4_OK" in proc.stdout, (
        f"Node Stage 4 test failed: stdout={proc.stdout!r}, stderr={proc.stderr!r}"
    )
