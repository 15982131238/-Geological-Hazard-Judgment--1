"""
09_model/provider_router.py - 路由 + 降级
- 优先 MiniMax（如配置）
- 未配置 → mock
- 失败重试 → 主 → 备用 → mock
"""

from __future__ import annotations
import os
from typing import Optional

from .base_provider import BaseProvider, ModelCallRequest, ModelCallResponse, ModelError
from .mock_provider import MockProvider
from .MiniMax_provider import MiniMaxProvider


def get_provider(name: Optional[str] = None, force: bool = False) -> BaseProvider:
    """生产严格模式：始终返回 MiniMax；Mock 仅 ALLOW_MOCK=1 时可用。"""
    if (name == "mock" or (force and name is None and os.environ.get("MODEL_PROVIDER") == "mock")) \
            and (os.environ.get("ALLOW_MOCK") or "").strip() == "1":
        return MockProvider()
    return MiniMaxProvider()


def fallback_chain(req: ModelCallRequest) -> ModelCallResponse:
    """生产严格模式：只调 MiniMax，失败直接抛错，不降级到 Mock。"""
    p = MiniMaxProvider()
    if not p.is_configured():
        raise ModelError("model_not_configured", "未配置 MINIMAX_API_KEY，无法分析。请联系管理员配置后重试。", retryable=False)
    return p.chat(req)


# =====================================================================
# Stage 5：主备熔断路由器（ResilientExecutor）
# 汛期高并发/上游 429/5xx/超时时毫秒级切换至 OpenAI 兼容备线，零人工干预。
# 行为契约（test_v3_stage5_kb_and_failover.py 锁定）：
#   - failure_threshold 次连续可重试失败后打开熔断；
#   - 冷却期（cooldown_sec）内直接走备用线，不再浪费主模型请求；
#   - 冷却期结束后恢复主线探测（本轮未实现半开探测，由连续失败计数重置承接）。
# =====================================================================
import time as _time


class ResilientExecutor:
    """主备熔断执行器：execute(primary_fn, fallback_fn) -> (result, audit_meta)。"""

    def __init__(self, failure_threshold: int = 2, cooldown_sec: float = 60.0):
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_sec = float(cooldown_sec)
        self._consecutive_failures = 0
        self._circuit_opened_at: Optional[float] = None

    def _circuit_open(self) -> bool:
        if self._consecutive_failures < self.failure_threshold:
            return False
        if self._circuit_opened_at is None:
            return True
        return (_time.time() - self._circuit_opened_at) < self.cooldown_sec

    def execute(self, primary_fn, fallback_fn, primary_name: str = "primary",
                fallback_name: str = "fallback"):
        circuit_open = self._circuit_open()
        if not circuit_open:
            try:
                result = primary_fn()
                self._consecutive_failures = 0
                self._circuit_opened_at = None
                return result, {
                    "failover_triggered": False,
                    "provider_used": primary_name,
                    "circuit_open": False,
                }
            except Exception as e:
                retryable = bool(getattr(e, "retryable", True))
                if not retryable:
                    raise   # 不可重试错误（如未配置/参数错）直接上抛，不计熔断
                self._consecutive_failures += 1
                if self._consecutive_failures >= self.failure_threshold:
                    self._circuit_opened_at = _time.time()

        result = fallback_fn()
        return result, {
            "failover_triggered": True,
            "provider_used": fallback_name,
            "circuit_open": circuit_open,
        }
