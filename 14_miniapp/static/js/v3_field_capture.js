/**
 * 地灾隐患智能判读系统 v3.0 — Stage 4 外业 15 秒极简采图引擎（零依赖原生 JS）
 * 暴露全局单例 window.V3FieldCapture（同时兼容 Node CommonJS 导出供自动化单元测试）
 *
 * 核心能力：
 *  1. 零依赖 JPEG EXIF 解析（WGS84 经纬度 + 拍摄时间 + 方位角），务必在 Canvas 压图前执行；
 *  2. 智能客户端压图（长边 1600px, JPEG 0.82），内置小图豁免规则保护 tiny_image_guard；
 *  3. 公路地灾 3 槽拍摄引导 + 8 个高频工况快选胶囊幂等拼接；
 *  4. 山区断网 IndexedDB 离线草稿箱（支持无 IndexedDB 环境内存回退）与安全逐条同步队列。
 */
(function (global) {
  "use strict";

  const PHOTO_SLOTS = [
    { key: "overview", label: "1. 全景必拍", hint: "含坡顶、坡脚与道路相对位置" },
    { key: "closeup",  label: "2. 病害特写", hint: "裂缝宽度、危岩节理或渗水点" },
    { key: "context",  label: "3. 周边环境", hint: "排水沟、既有挡墙或承灾体" },
  ];

  const CONDITION_CAPSULES = [
    "强降雨后",
    "切坡路段",
    "临崖临水",
    "既有挡墙开裂",
    "危岩悬空",
    "影响行车",
    "坡顶有构筑物",
    "已发小型崩塌",
  ];

  const NOTE_PREFIX_RE = /^\[现场工况：[^\]]*\]\s*\n?/;

  /** 统一将 File / Blob / ArrayBuffer / Uint8Array / Node Buffer 转为 DataView（兼容 Buffer 内存池偏移） */
  async function toDataView(input, maxBytes) {
    const limit = maxBytes || 131072;
    if (!input) return null;
    if (input instanceof ArrayBuffer) {
      return new DataView(input, 0, Math.min(input.byteLength, limit));
    }
    if (ArrayBuffer.isView(input)) {
      return new DataView(input.buffer, input.byteOffset, Math.min(input.byteLength, limit));
    }
    if (typeof input.slice === "function" && typeof input.arrayBuffer === "function") {
      const buf = await input.slice(0, limit).arrayBuffer();
      return new DataView(buf);
    }
    return null;
  }

  function readAscii(view, start, length) {
    if (start < 0 || start + length > view.byteLength) return "";
    let out = "";
    for (let i = 0; i < length; i++) {
      const ch = view.getUint8(start + i);
      if (ch === 0) break;
      out += String.fromCharCode(ch);
    }
    return out.trim();
  }

  function readRational(view, offset, little) {
    if (offset < 0 || offset + 8 > view.byteLength) return null;
    const num = view.getUint32(offset, little);
    const den = view.getUint32(offset + 4, little);
    if (!den) return null;
    return num / den;
  }

  function parseGpsIfd(view, gpsStart, tiffStart, little) {
    if (gpsStart < tiffStart || gpsStart + 2 > view.byteLength) return null;
    const entries = view.getUint16(gpsStart, little);
    let latRef = "N";
    let lonRef = "E";
    let lat = null;
    let lon = null;
    let direction = null;

    for (let i = 0; i < entries; i++) {
      const entry = gpsStart + 2 + i * 12;
      if (entry + 12 > view.byteLength) break;
      const tag = view.getUint16(entry, little);
      const valPtr = tiffStart + view.getUint32(entry + 8, little);

      if (tag === 0x0001) {
        const ref = String.fromCharCode(view.getUint8(entry + 8));
        if (ref === "N" || ref === "S") latRef = ref;
      } else if (tag === 0x0003) {
        const ref = String.fromCharCode(view.getUint8(entry + 8));
        if (ref === "E" || ref === "W") lonRef = ref;
      } else if (tag === 0x0002 && valPtr + 24 <= view.byteLength) {
        const d = readRational(view, valPtr, little);
        const m = readRational(view, valPtr + 8, little);
        const s = readRational(view, valPtr + 16, little);
        if (d !== null && m !== null && s !== null) lat = d + m / 60 + s / 3600;
      } else if (tag === 0x0004 && valPtr + 24 <= view.byteLength) {
        const d = readRational(view, valPtr, little);
        const m = readRational(view, valPtr + 8, little);
        const s = readRational(view, valPtr + 16, little);
        if (d !== null && m !== null && s !== null) lon = d + m / 60 + s / 3600;
      } else if (tag === 0x0011 && valPtr + 8 <= view.byteLength) {
        const az = readRational(view, valPtr, little);
        if (az !== null && az >= 0 && az <= 360) direction = Number(az.toFixed(1));
      }
    }

    if (lat === null || lon === null) return null;
    const signedLat = latRef === "S" ? -lat : lat;
    const signedLon = lonRef === "W" ? -lon : lon;
    if (signedLat < -90 || signedLat > 90 || signedLon < -180 || signedLon > 180) return null;

    return {
      wgs84_lat: Number(signedLat.toFixed(6)),
      wgs84_lon: Number(signedLon.toFixed(6)),
      azimuth: direction,
    };
  }

  /**
   * 零依赖解析 JPEG EXIF 元数据（GPS 经纬度 / 拍摄方位角 / 拍摄时间）
   * 任何非 JPEG 或无 EXIF 图片均安全返回 null，绝不抛异常阻断上传。
   */
  async function extractExifMeta(input) {
    try {
      const view = await toDataView(input, 131072);
      if (!view || view.byteLength < 12) return null;
      if (view.getUint16(0, false) !== 0xffd8) return null; // 非 JPEG

      let offset = 2;
      while (offset + 4 <= view.byteLength) {
        const marker = view.getUint16(offset, false);
        offset += 2;
        if (marker === 0xffda || marker === 0xffd9) break; // SOS / EOI
        if ((marker & 0xff00) !== 0xff00) break;

        const segLen = view.getUint16(offset, false);
        if (segLen < 2 || offset + segLen > view.byteLength) break;

        if (marker === 0xffe1 && offset + 14 <= view.byteLength) {
          // 校验 "Exif\0\0"
          if (view.getUint32(offset + 2, false) === 0x45786966 && view.getUint16(offset + 6, false) === 0x0000) {
            const tiffStart = offset + 8;
            const endian = view.getUint16(tiffStart, false);
            if (endian !== 0x4949 && endian !== 0x4d4d) return null;
            const little = endian === 0x4949;
            if (view.getUint16(tiffStart + 2, little) !== 42) return null;

            const ifd0Offset = view.getUint32(tiffStart + 4, little);
            const ifd0Start = tiffStart + ifd0Offset;
            if (ifd0Start + 2 > view.byteLength) return null;

            const entries = view.getUint16(ifd0Start, little);
            let gpsPtr = null;
            let dateTime = null;

            for (let i = 0; i < entries; i++) {
              const entry = ifd0Start + 2 + i * 12;
              if (entry + 12 > view.byteLength) break;
              const tag = view.getUint16(entry, little);
              if (tag === 0x8825) {
                gpsPtr = view.getUint32(entry + 8, little);
              } else if (tag === 0x0132) {
                const count = view.getUint32(entry + 4, little);
                const ptr = tiffStart + view.getUint32(entry + 8, little);
                dateTime = readAscii(view, ptr, Math.min(count, 32));
              }
            }

            const gps = gpsPtr !== null ? parseGpsIfd(view, tiffStart + gpsPtr, tiffStart, little) : null;
            if (!gps && !dateTime) return null;
            return {
              wgs84_lat: gps ? gps.wgs84_lat : null,
              wgs84_lon: gps ? gps.wgs84_lon : null,
              azimuth: gps ? gps.azimuth : null,
              captured_at: dateTime || null,
            };
          }
        }
        offset += segLen;
      }
    } catch (_err) {
      return null;
    }
    return null;
  }

  /**
   * 小图保护与跳过策略：
   *  - 极小图（宽或高 < 128px 或体积 < 15KB）：原样透传，100% 保留给后端 tiny_image_guard 判定；
   *  - 本身已经很轻的合规图（<= 260KB 且长边 <= 1600px）：无需二次重编码损耗画质。
   */
  function shouldSkipCompression(fileSizeBytes, width, height, opts) {
    const o = opts || {};
    const maxEdge = o.maxEdge || 1600;
    const minGuardPx = o.minGuardPx || 128;
    const minGuardBytes = o.minGuardBytes || 15 * 1024;
    const skipUnderBytes = o.skipUnderBytes || 260 * 1024;

    if (fileSizeBytes < minGuardBytes) return { skip: true, reason: "tiny_image_preserved" };
    if (width > 0 && height > 0 && (width < minGuardPx || height < minGuardPx)) {
      return { skip: true, reason: "tiny_dimension_preserved" };
    }
    if (fileSizeBytes <= skipUnderBytes && Math.max(width || 0, height || 0) <= maxEdge) {
      return { skip: true, reason: "already_compact" };
    }
    return { skip: false, reason: "compress_recommended" };
  }

  /**
   * 完整选图预处理管线：先提 EXIF（防止 Canvas 抹除 GPS），再按需智能压图。
   * 返回 { file, exif, compressed, originalKB, finalKB, savedPct, skipReason }
   */
  async function prepareFieldPhoto(file, opts) {
    const o = opts || {};
    const maxEdge = o.maxEdge || 1600;
    const quality = o.quality || 0.82;
    const origBytes = (file && file.size) || 0;
    const originalKB = Number((origBytes / 1024).toFixed(1));

    // 第 1 步：必须先抽 EXIF
    const exif = await extractExifMeta(file);

    // 非浏览器图片解码环境直接透传
    if (!file || typeof document === "undefined" || typeof createImageBitmap !== "function") {
      return { file, exif, compressed: false, originalKB, finalKB: originalKB, savedPct: 0, skipReason: "no_canvas_env" };
    }

    const preCheck = shouldSkipCompression(origBytes, 0, 0, o);
    if (preCheck.skip && preCheck.reason === "tiny_image_preserved") {
      return { file, exif, compressed: false, originalKB, finalKB: originalKB, savedPct: 0, skipReason: preCheck.reason };
    }

    try {
      const bitmap = await createImageBitmap(file);
      const w = bitmap.width;
      const h = bitmap.height;
      const decision = shouldSkipCompression(origBytes, w, h, o);
      if (decision.skip) {
        bitmap.close();
        return { file, exif, compressed: false, originalKB, finalKB: originalKB, savedPct: 0, skipReason: decision.reason };
      }

      const scale = Math.min(1, maxEdge / Math.max(w, h));
      const targetW = Math.max(1, Math.round(w * scale));
      const targetH = Math.max(1, Math.round(h * scale));

      const canvas = document.createElement("canvas");
      canvas.width = targetW;
      canvas.height = targetH;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(bitmap, 0, 0, targetW, targetH);
      bitmap.close();

      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
      if (!blob || blob.size >= origBytes) {
        return { file, exif, compressed: false, originalKB, finalKB: originalKB, savedPct: 0, skipReason: "not_smaller" };
      }

      const newName = (file.name || "field_photo.jpg").replace(/\.[^.]+$/, "") + ".jpg";
      const outFile = new File([blob], newName, { type: "image/jpeg", lastModified: file.lastModified || Date.now() });
      const finalKB = Number((outFile.size / 1024).toFixed(1));
      const savedPct = origBytes > 0 ? Math.max(0, Math.round((1 - outFile.size / origBytes) * 100)) : 0;

      return {
        file: outFile,
        exif,
        compressed: true,
        originalKB,
        finalKB,
        savedPct,
        skipReason: null,
      };
    } catch (_err) {
      return { file, exif, compressed: false, originalKB, finalKB: originalKB, savedPct: 0, skipReason: "decode_fallback" };
    }
  }

  /** 工况胶囊幂等拼接：重复开关不会产生重复前缀，完全保留工程师手写正文 */
  function composeConditionNote(selectedTags, manualText) {
    const cleanTags = Array.from(
      new Set((Array.isArray(selectedTags) ? selectedTags : []).map((t) => String(t || "").trim()).filter(Boolean))
    );
    const body = String(manualText || "").replace(NOTE_PREFIX_RE, "").trim();
    if (!cleanTags.length) return body;
    const prefix = `[现场工况：${cleanTags.join("、")}]`;
    return body ? `${prefix}\n${body}` : prefix;
  }

  function toggleConditionTag(currentTags, tag) {
    const set = new Set(Array.isArray(currentTags) ? currentTags : []);
    if (set.has(tag)) set.delete(tag);
    else set.add(tag);
    return Array.from(set);
  }

  // ===================== 山区断网离线草稿箱（IndexedDB + 内存回退） =====================
  const IDB_NAME = "geohazard_offline_drafts_v3";
  const IDB_STORE = "drafts";

  function createMemoryDraftStore() {
    const map = new Map();
    return {
      backend: "memory",
      async save(draft) {
        if (map.size >= 20) draft.quotaWarning = true;   // 离线队列 ≥20 条：温和提醒尽快同步
        const id = draft.draftId || `draft_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const record = Object.assign({ retryCount: 0, lastError: "", savedAt: Date.now() }, draft, { draftId: id });
        map.set(id, record);
        return record;
      },
      async list() {
        return Array.from(map.values()).sort((a, b) => (a.savedAt || 0) - (b.savedAt || 0));
      },
      async remove(draftId) {
        return map.delete(draftId);
      },
      async count() {
        return map.size;
      },
    };
  }

  function createIndexedDbDraftStore() {
    if (typeof indexedDB === "undefined") {
      return createMemoryDraftStore();
    }

    function openDb() {
      return new Promise((resolve, reject) => {
        const req = indexedDB.open(IDB_NAME, 1);
        req.onupgradeneeded = () => {
          const db = req.result;
          if (!db.objectStoreNames.contains(IDB_STORE)) {
            db.createObjectStore(IDB_STORE, { keyPath: "draftId" });
          }
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
    }

    return {
      backend: "indexeddb",
      async save(draft) {
        const db = await openDb();
        const id = draft.draftId || `draft_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const record = Object.assign({ retryCount: 0, lastError: "", savedAt: Date.now() }, draft, { draftId: id });
        const cnt = await this.count();
        if (cnt >= 20) record.quotaWarning = true;   // 离线队列 ≥20 条：温和提醒尽快同步
        return new Promise((resolve, reject) => {
          const tx = db.transaction(IDB_STORE, "readwrite");
          tx.objectStore(IDB_STORE).put(record);
          tx.oncomplete = () => resolve(record);
          tx.onerror = () => reject(tx.error);
        });
      },
      async list() {
        const db = await openDb();
        return new Promise((resolve, reject) => {
          const tx = db.transaction(IDB_STORE, "readonly");
          const req = tx.objectStore(IDB_STORE).getAll();
          req.onsuccess = () => {
            const rows = (req.result || []).sort((a, b) => (a.savedAt || 0) - (b.savedAt || 0));
            resolve(rows);
          };
          req.onerror = () => reject(req.error);
        });
      },
      async remove(draftId) {
        const db = await openDb();
        return new Promise((resolve, reject) => {
          const tx = db.transaction(IDB_STORE, "readwrite");
          tx.objectStore(IDB_STORE).delete(draftId);
          tx.oncomplete = () => resolve(true);
          tx.onerror = () => reject(tx.error);
        });
      },
      async count() {
        const rows = await this.list();
        return rows.length;
      },
    };
  }

  /** 计算两组 WGS84 坐标球面距离（米），用于判断照片 EXIF 与既有测点偏差 */
  function haversineMeters(lat1, lon1, lat2, lon2) {
    const nums = [lat1, lon1, lat2, lon2].map(Number);
    if (nums.some((n) => !Number.isFinite(n))) return null;
    const R = 6371000;
    const toRad = (d) => (d * Math.PI) / 180;
    const dLat = toRad(nums[2] - nums[0]);
    const dLon = toRad(nums[3] - nums[1]);
    const a =
      Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(toRad(nums[0])) * Math.cos(toRad(nums[2])) *
      Math.sin(dLon / 2) * Math.sin(dLon / 2);
    return Math.round(2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
  }

  /** 判断是否为断网/网络中断错误，供主提交按钮自动转存离线草稿使用 */
  function isNetworkOfflineError(err) {
    if (typeof navigator !== "undefined" && navigator.onLine === false) return true;
    const msg = String((err && err.message) || err || "");
    return /Failed to fetch|NetworkError|Load failed|ERR_INTERNET_DISCONNECTED|offline/i.test(msg);
  }

  let _syncLock = false;

  /**
   * 升级版安全同步队列（Stage 4.1）：
   *  - 并发互斥锁（防弱网双击同一条草稿并发上传、建出重复任务）；
   *  - 401/403 鉴权失效快速熔断：立即停止并保留全部草稿，后续条目不递增 retryCount。
   */
  async function syncAllDrafts(store, uploadFn, onProgress) {
    if (_syncLock) {
      const cnt = await (store || defaultDraftStore).count();
      return { total: cnt, synced: 0, failed: 0, remaining: cnt, busy: true, authAborted: false, errors: [] };
    }
    _syncLock = true;
    try {
      const activeStore = store || defaultDraftStore;
      let synced = 0;
      let failed = 0;
      let authAborted = false;
      const errors = [];
      let drafts = [];

      drafts = await activeStore.list();
      for (let i = 0; i < drafts.length; i++) {
        const item = drafts[i];
        if (typeof onProgress === "function") {
          onProgress({ index: i + 1, total: drafts.length, draftId: item.draftId });
        }
        try {
          await uploadFn(item);
          await activeStore.remove(item.draftId);
          synced += 1;
        } catch (err) {
          const status = err && (err.status || err.statusCode);
          const msg = (err && err.message) ? String(err.message) : String(err || "同步失败");
          if (status === 401 || status === 403 || /\b401\b|\b403\b|未登录|登录已过期/.test(msg)) {
            authAborted = true;
            errors.push({ draftId: item.draftId, error: "登录态已过期，请重新登录后继续同步" });
            break;
          }
          failed += 1;
          errors.push({ draftId: item.draftId, error: msg });
          await activeStore.save(Object.assign({}, item, {
            retryCount: (item.retryCount || 0) + 1,
            lastError: msg,
          }));
        }
      }

      const remaining = await activeStore.count();
      return { total: drafts.length, synced, failed, remaining, busy: false, authAborted, errors };
    } finally {
      _syncLock = false;
    }
  }

  const defaultDraftStore = createIndexedDbDraftStore();

  const api = {
    PHOTO_SLOTS,
    CONDITION_CAPSULES,
    extractExifMeta,
    shouldSkipCompression,
    prepareFieldPhoto,
    composeConditionNote,
    toggleConditionTag,
    createMemoryDraftStore,
    createIndexedDbDraftStore,
    draftStore: defaultDraftStore,
    syncAllDrafts,
    haversineMeters,
    isNetworkOfflineError,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (global) {
    global.V3FieldCapture = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
