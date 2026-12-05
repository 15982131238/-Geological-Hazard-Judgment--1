"""
09_model/MiniMax_provider.py - MiniMax Provider（Anthropic 协议）

- 调用 MiniMax 的 Anthropic 兼容接口：POST /v1/messages
- 鉴权：x-api-key + anthropic-version 头（注意：不是 Bearer Token）
- 多模态：content 块支持 {"type":"image", "source":{...base64}} 与 {"type":"text","text":...}
- 结构化输出：Anthropic 用 tool_use（tools + tool_choice）约束，而非 response_format
- 严格使用环境变量读取密钥，不在任何位置持久化
"""

from __future__ import annotations
import os
import json
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional

from .base_provider import BaseProvider, ModelCallRequest, ModelCallResponse, ModelError


def _b64_url_mime(b64: str) -> str:
    """从 base64 头部推断 mime；推断失败默认 image/jpeg。"""
    head = b64[:32].lower()
    if head.startswith("/9j/"):
        return "image/jpeg"
    if head.startswith("ivbor"):
        return "image/png"
    if head.startswith("u3") or "uklgr" in head:
        return "image/webp"
    return "image/jpeg"


class MiniMaxProvider(BaseProvider):
    # 注意：类名保留 MiniMaxProvider 以兼容既有导入，但它实际是"Anthropic 兼容 Provider"，
    # 当前默认指向阿里云 MaaS 的 Anthropic 兼容入口（qwen3.8-max-preview，支持多模态）。
    # 历史名 name 仍用于降级提示；真实模型名以 API 返回的 model 字段为准。
    name = "MiniMax"

    # 默认 base_url（当 MINIMAX_BASE_URL 环境变量未设置时回落使用）
    # 当前默认：MiniMax Anthropic 兼容入口
    DEFAULT_BASE_URL = "https://api.minimaxi.com/anthropic"
    # 默认模型：MiniMax-M3（多模态，支持图片输入）
    DEFAULT_MODEL = "MiniMax-M3"
    ANTHROPIC_VERSION = "2023-06-01"

    def __init__(self):
        self.api_key = os.environ.get("MINIMAX_API_KEY")
        self.base_url = (os.environ.get("MINIMAX_BASE_URL") or self.DEFAULT_BASE_URL).rstrip("/")
        # 多模态模型同时支持 vision 与 text（统一用一个模型名）
        self.model = os.environ.get("VISION_MODEL") or os.environ.get("TEXT_MODEL") or self.DEFAULT_MODEL
        self.timeout = float(os.environ.get("MODEL_TIMEOUT") or "120")
        self.max_retries = int(os.environ.get("MODEL_RETRY_COUNT") or "2")
        # 思考模式：disabled（默认，快 ~5s）| enabled（慢 ~25s，推理更细）| off（不发送该字段）
        # qwen 系列默认开启 thinking 会显著拖慢结构化输出，初筛场景默认关闭。
        self.thinking_mode = (os.environ.get("MODEL_THINKING") or "disabled").strip().lower()

    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    # ---- Anthropic 调用 ----
    def chat(self, req: ModelCallRequest) -> ModelCallResponse:
        if not self.is_configured():
            raise ModelError(
                "model_not_configured",
                "MINIMAX_API_KEY 未设置；请在 .env 中配置或使用 mock_provider",
                retryable=False,
            )

        url = f"{self.base_url}/v1/messages"

        # 组装 content 块
        content: List[Dict[str, Any]] = []
        content.append({"type": "text", "text": req.prompt})
        if req.model_role == "vision" and req.images_base64:
            for b64 in req.images_base64:
                mime = _b64_url_mime(b64)
                content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime,
                        "data": b64,
                    },
                })

        # 组装 system（Anthropic 把 system 放顶层，不放 messages 里）
        # max_tokens 必须足够大：地灾 JSON 含详细地质条件/专业段落/治理建议，汉字输出可近 2 万 token；
# 16384 会被随机截断导致 JSON 不可解析（已实测），提升至 32768。
        # 过小会导致 JSON 在末尾被截断，解析失败而误降级。默认给到 16384。
        body: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(req.extra.get("max_tokens", 32768)),
            "temperature": req.temperature,
            "top_p": req.top_p,
            "messages": [{"role": "user", "content": content}],
        }
        system = req.extra.get("system")
        if system:
            body["system"] = system

        # 思考模式控制：qwen 默认开 thinking 会把结构化输出拖到 20-35 秒；
        # 关闭后约 3-5 秒且判读质量足够初筛用。disabled=发送关闭指令，off=不发送。
        if self.thinking_mode == "disabled":
            body["thinking"] = {"type": "disabled"}
        elif self.thinking_mode == "enabled":
            body["thinking"] = {"type": "enabled", "budget_tokens": int(req.extra.get("thinking_budget", 1024))}

        # 注意：Anthropic 兼容入口对 tools/tool_choice 支持不稳定，
        # 模型经常忽略 tool_choice 直接以文本返回 JSON（含 ```json 代码块）。
        # 因此这里不传 tools，改由 prompt 强约束 + JSON 提取兜底，更可靠。

        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": self.ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        attempts = max(0, self.max_retries) + 1
        last_err: Optional[str] = None
        t0 = time.time()
        for i in range(attempts):
            try:
                req_obj = urllib.request.Request(url, data=payload, headers=headers, method="POST")
                with urllib.request.urlopen(req_obj, timeout=req.timeout or self.timeout) as r:
                    raw = r.read().decode("utf-8", errors="replace")
                latency = int((time.time() - t0) * 1000)
                obj = json.loads(raw)
                text, parsed = self._extract_text_and_tool_input(obj)
                return ModelCallResponse(
                    text=text,
                    parsed=parsed,
                    schema_pass=bool(parsed is not None) if req.response_schema else None,
                    model_name=self.model,
                    model_version=self.model,
                    latency_ms=latency,
                    cost_estimate_cny=_estimate_cost(obj),
                    raw=obj,
                )
            except urllib.error.HTTPError as e:
                body_text = e.read().decode("utf-8", errors="replace")[:300]
                last_err = f"HTTP {e.code}: {body_text}"
                # 4xx（除 429 外）通常不可重试
                if 400 <= e.code < 500 and e.code != 429:
                    code_map = {
                        401: "model_unauthorized",
                        402: "model_insufficient_balance",
                        403: "model_forbidden",
                        404: "model_not_found",
                        400: "model_bad_request",
                        413: "model_payload_too_large",
                    }
                    raise ModelError(
                        code_map.get(e.code, "model_client_error"),
                        last_err,
                        retryable=False,
                    )
            except urllib.error.URLError as e:
                last_err = f"URLError: {e}"
            except Exception as e:  # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
            # 连接类失败（拒绝连接/超时）用更长退避，给网络恢复窗口
            _conn = any(k in str(last_err) for k in ("10061", "refused", "timed out", "Connection", "URLError"))
            time.sleep(3.0 * (i + 1) if _conn else min(1.5, 0.3 * (i + 1)))
        raise ModelError("model_call_failed", last_err or "unknown", retryable=True)

    @staticmethod
    def _extract_text_and_tool_input(obj: Dict[str, Any]) -> tuple[str, Optional[Dict[str, Any]]]:
        """从 Anthropic 响应中提取文本与（可能的）tool_input JSON。
        优先返回 tool_use.input（结构化场景），否则拼接所有 text 块。
        """
        content = obj.get("content") or []
        tool_input: Optional[Dict[str, Any]] = None
        text_parts: List[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text_parts.append(block.get("text", ""))
            elif btype == "tool_use":
                inp = block.get("input")
                if isinstance(inp, dict):
                    tool_input = inp
        if tool_input is not None:
            # 优先用 tool_input 作为 parsed；text 仍保留用于审计
            return json.dumps(tool_input, ensure_ascii=False), tool_input
        text = "\n".join(text_parts)
        return text, None


def _estimate_cost(obj: Dict[str, Any]) -> float:
    """粗略费用估算：input_tokens + output_tokens，单价按 ¥0.002/1k tokens。"""
    usage = obj.get("usage") or {}
    input_tokens = int(usage.get("input_tokens", 0))
    output_tokens = int(usage.get("output_tokens", 0))
    return float(input_tokens + output_tokens) / 1000.0 * 0.002
