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
