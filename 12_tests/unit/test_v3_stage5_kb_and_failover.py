"""
Stage 5 知识库换芯（SQLite FTS5 + 领域加权 + 空壳降权）与多模型熔断容灾强制门禁测试
"""
from __future__ import annotations

import importlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FTS5_DB = ROOT / "07_kb_index" / "kb_fts5.db"
REPAIR_MANIFEST = ROOT / "07_kb_index" / "kb_repair_manifest.json"

kb_fts5 = importlib.import_module("03_core.kb_fts5")
provider_router = importlib.import_module("09_model.provider_router")
compat_mod = importlib.import_module("09_model.openai_compat_provider")


def test_fts5_db_and_repair_manifest_exist_and_compact():
    assert FTS5_DB.exists(), f"Missing FTS5 index database: {FTS5_DB}"
    assert REPAIR_MANIFEST.exists(), f"Missing KB repair manifest: {REPAIR_MANIFEST}"

    manifest = json.loads(REPAIR_MANIFEST.read_text(encoding="utf-8"))
    assert manifest.get("schema_version") == "v3.stage5.kb_repair.1"
    assert manifest.get("total_chunks", 0) > 1000, "FTS5 chunk count unexpectedly low"
    assert manifest.get("p0_count", 0) > 0, "Expected P0 highway geohazard stubs classified"


def test_fts5_landslide_query_latency_and_domain_precision():
    store = kb_fts5.FTS5KnowledgeStore(FTS5_DB)
    query = "滑坡 后缘 拉张裂缝 抗滑桩 勘查 危险性评估"

    # 延迟门禁测「稳态检索能力」，不测一次性磁盘抖动：
    # 全量混跑（12_tests/ 含 e2e 浏览器+子进程 uvicorn 并发写盘）时，单次冷查询
    # 可被 IO 争用放大到数百 ms（实测 734ms），而稳定态仅 4~6ms。因此先预热一次
    # 建立页缓存，再取 5 次采样的最小值作为门禁指标——最小值排除噪声，仍能捕获
    # 「索引退化为全表扫描」这类真实性能回归（那会让最小值同样爆表）。
    store.search(query, top_k=5)   # 预热：消除首次连接/页缓存冷启动
    samples = []
    for _ in range(5):
        t0 = time.perf_counter()
        hits = store.search(query, top_k=5)
        samples.append((time.perf_counter() - t0) * 1000)
    elapsed_ms = min(samples)

    assert len(hits) >= 3, f"Too few FTS5 hits: {len(hits)}"
    assert elapsed_ms < 80.0, (
        f"FTS5 query too slow: best-of-5 {elapsed_ms:.1f}ms "
        f"(samples={[round(s, 1) for s in samples]})"
    )

    # Top-3 中至少有 2 条来自公路地灾/路基领域，且 Top-1 绝不能被房建钢结构/混凝土标准污染
    top3_domains = [h["domain"] for h in hits[:3]]
    assert hits[0]["domain"] in {"geohazard", "highway_subgrade"}, (
        f"Top-1 drifted to wrong domain: {hits[0]['standard_code']} ({hits[0]['domain']})"
    )
    assert sum(d in {"geohazard", "highway_subgrade"} for d in top3_domains) >= 2, (
        f"Top-3 domain drift detected: {[(h['standard_code'], h['domain']) for h in hits[:3]]}"
    )

    # 校验 get_chunk_by_id 精确原文溯源（支撑 Stage 6 规范弹窗）
    exact = store.get_chunk_by_id(hits[0]["chunk_id"])
    assert exact is not None and exact["chunk_id"] == hits[0]["chunk_id"] and len(exact["text"]) >= 20


def test_stub_downranking_in_isolated_db(tmp_path):
    store = kb_fts5.FTS5KnowledgeStore(tmp_path / "mini_fts5.db")
    store.rebuild_from_chunks([
        {
            "chunk_id": "stub_doc::c0001",
            "doc_id": "JTG D30-2015",
            "standard_code": "JTG D30-2015",
            "standard_title": "公路路基设计规范",
            "clause_no": "封面目录",
            "domain": "highway_subgrade",
            "is_stub": True,
            "raw_text": "公路路基边坡滑坡防治设计规范目录总则",
        },
        {
            "chunk_id": "full_doc::c0001",
            "doc_id": "GB_T 32864-2016",
            "standard_code": "GB/T 32864-2016",
            "standard_title": "滑坡防治工程勘查规范",
            "clause_no": "5.2.3",
            "domain": "geohazard",
            "is_stub": False,
            "raw_text": "滑坡防治工程勘查应查明滑体边界、后缘拉张裂缝、滑带土抗剪强度与地下水分布，作为抗滑桩支护设计依据。",
        },
    ])
    hits = store.search("滑坡 防治 边坡 设计 勘查", top_k=2)
    assert len(hits) == 2
    assert hits[0]["chunk_id"] == "full_doc::c0001" and hits[0]["is_stub"] is False


def test_resilient_router_failover_and_circuit_breaker():
    calls = {"primary": 0, "fallback": 0}

    def failing_primary(*_args, **_kwargs):
        calls["primary"] += 1
        raise compat_mod.ProviderCallError("HTTP 429 rate limit", status_code=429, retryable=True)

    def healthy_fallback(*_args, **_kwargs):
        calls["fallback"] += 1
        return {"ok": True, "source": "fallback_glm"}

    router = provider_router.ResilientExecutor(
        failure_threshold=2,
        cooldown_sec=60.0,
    )

    # 第 1、2 次主模型 429 -> 自动切备用模型成功
    res1, audit1 = router.execute(failing_primary, healthy_fallback, primary_name="minimax", fallback_name="glm_compat")
    assert res1["source"] == "fallback_glm"
    assert audit1["failover_triggered"] is True
    assert audit1["provider_used"] == "glm_compat"

    res2, audit2 = router.execute(failing_primary, healthy_fallback, primary_name="minimax", fallback_name="glm_compat")
    assert res2["source"] == "fallback_glm"
    assert calls["primary"] == 2

    # 第 3 次已触发熔断冷却 -> 直接走备用，不再浪费时间请求主模型
    res3, audit3 = router.execute(failing_primary, healthy_fallback, primary_name="minimax", fallback_name="glm_compat")
    assert res3["source"] == "fallback_glm"
    assert audit3["circuit_open"] is True
    assert calls["primary"] == 2  # 主模型未被再次调用
    assert calls["fallback"] == 3
