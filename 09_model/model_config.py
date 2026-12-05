"""
09_model/model_config.py - 模型配置的统一入口

职责：
- 把"从环境变量 + 17_config/config.yaml 读取模型默认值"的逻辑集中到一处；
- 提供 get_default_provider()：按 MODEL_PROVIDER 决策返回 MiniMax 或 Mock；
- 不在任何位置持久化密钥；密钥只来自环境变量 MINIMAX_API_KEY。

为什么需要它：
- provider_router.get_provider() 不感知 config.yaml 的 model.* 默认值，
  导致 MINIMAX_BASE_URL 未设置时即使配了 key 也判为未配置。
- 本模块把 base_url / 默认模型名等回落到 config.yaml，再被环境变量覆盖，
  让"只设了 MINIMAX_API_KEY"也能跑通。
"""

from __future__ import annotations
import os
from typing import Any, Dict, Optional

from .base_provider import BaseProvider
from .mock_provider import MockProvider
from .MiniMax_provider import MiniMaxProvider


# —— config.yaml 中 model.* 字段的默认回落值 ——
# 与 17_config/config.yaml 的 model: 块保持一致
# 当前默认：MiniMax Anthropic 兼容入口 + 多模态模型 MiniMax-M3
_CONFIG_DEFAULTS: Dict[str, Any] = {
    "provider": "auto",
    "minimax_base_url": "https://api.minimaxi.com/anthropic",
    "vision_model": "MiniMax-M3",
    "text_model": "MiniMax-M3",
    "embedding_model": "",
    "rerank_model": "",
    "timeout": 240,
    "retry_count": 2,
}


def _load_model_config_from_yaml() -> Dict[str, Any]:
    """从 17_config/config.yaml 读取 model.* 字段。
    极简 YAML 解析，避免引入 PyYAML 依赖；解析失败返回空 dict。
    """
    try:
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        cfg = root / "17_config" / "config.yaml"
        if not cfg.exists():
            return {}
        out: Dict[str, Any] = {}
        in_model = False
        for raw in cfg.read_text(encoding="utf-8").splitlines():
            stripped = raw.rstrip()
            if not stripped or stripped.lstrip().startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip())
            # 顶层键
            if indent == 0:
                in_model = stripped.startswith("model:")
                continue
            if not in_model:
                continue
            # model: 下面的子键（缩进 > 0）
            line = raw.strip()
            key, sep, value = line.partition(":")
            if not sep:
                continue
            key = key.strip()
            value = value.strip()
            if value == "":
                continue
            # 类型转换
            if value.lower() in ("true", "false"):
                out[key] = value.lower() == "true"
            elif value == "null":
                out[key] = None
            else:
                try:
                    out[key] = int(value)
                except ValueError:
                    out[key] = value
        return out
    except Exception:
        return {}


# 进程内缓存（一次加载）
_yaml_model_cfg: Optional[Dict[str, Any]] = None


def _cfg_value(key: str) -> Any:
    """优先级：环境变量 > config.yaml > 内置默认。"""
    global _yaml_model_cfg
    if _yaml_model_cfg is None:
        _yaml_model_cfg = _load_model_config_from_yaml()
    env_key = key.upper()
    if env_key in os.environ and os.environ[env_key] != "":
        return os.environ[env_key]
    if key in (_yaml_model_cfg or {}):
        return _yaml_model_cfg[key]
    return _CONFIG_DEFAULTS.get(key)


def _allow_mock() -> bool:
    return (os.environ.get("ALLOW_MOCK") or "").strip() == "1"


def get_default_provider(force_name: Optional[str] = None) -> BaseProvider:
    """返回当前应使用的 Provider（生产严格模式：默认不降级到 Mock）。

    决策顺序：
    1. force_name=mock 且 ALLOW_MOCK=1 → Mock（仅本地测试）；
    2. 其它情况一律返回 MiniMaxProvider（未配置由调用方报 503，不伪造结果）。
    """
    name = (force_name or _cfg_value("provider") or "auto").strip().lower()
    _seed_minimax_env_from_config()
    if name == "mock" and _allow_mock():
        return MockProvider()
    return MiniMaxProvider()


def _seed_minimax_env_from_config() -> None:
    """把 config.yaml 中 model.* 的回落值写入环境变量（仅当该环境变量未设置时）。
    这样 MiniMaxProvider.__init__ 读环境变量时能拿到回落值，
    避免出现"设了 MINIMAX_API_KEY 但忘了 MINIMAX_BASE_URL 导致 is_configured()=False"。
    """
    mapping = {
        "MINIMAX_BASE_URL": "minimax_base_url",
        "VISION_MODEL": "vision_model",
        "TEXT_MODEL": "text_model",
        "EMBEDDING_MODEL": "embedding_model",
        "RERANK_MODEL": "rerank_model",
        "MODEL_TIMEOUT": "timeout",
        "MODEL_RETRY_COUNT": "retry_count",
    }
    for env_key, cfg_key in mapping.items():
        if not os.environ.get(env_key):
            val = _cfg_value(cfg_key)
            if val is not None and val != "":
                os.environ[env_key] = str(val)


def reload_config() -> None:
    """测试用：清空 YAML 配置缓存，强制下次重新读取。"""
    global _yaml_model_cfg
    _yaml_model_cfg = None
