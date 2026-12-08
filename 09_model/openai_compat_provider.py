"""
地灾隐患智能判读系统 v3.0 — Stage 5 OpenAI-Compatible 通用容灾模型适配器（零新增依赖）
适配：GLM-4V / GLM-4.5 / Qwen-VL / DeepSeek / 院内自建 vLLM 等所有 OpenAI Chat Completions 兼容接口。
环境变量配置：
  GEOHAZARD_FALLBACK_API_BASE  (如 https://open.bigmodel.cn/api/paas/v4)
  GEOHAZARD_FALLBACK_API_KEY
  GEOHAZARD_FALLBACK_MODEL     (如 glm-4v-plus 或 glm-4.5)
  GEOHAZARD_FALLBACK_TIMEOUT   (默认 30 秒)
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional


class ProviderCallError(RuntimeError):
    """带 HTTP 状态码与可重试标记的模型调用异常，供熔断路由器精准识别 429/5xx/超时"""

    def __init__(self, message: str, status_code: Optional[int] = None, retryable: bool = True):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class OpenAICompatProvider:
    name = "openai_compat"

    def __init__(
        self,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: Optional[float] = None,
    ):
        self.api_base = (api_base or os.getenv("GEOHAZARD_FALLBACK_API_BASE", "")).rstrip("/")
        self.api_key = api_key or os.getenv("GEOHAZARD_FALLBACK_API_KEY", "")
        self.model = model or os.getenv("GEOHAZARD_FALLBACK_MODEL", "glm-4v-plus")
        self.timeout_sec = float(timeout_sec or os.getenv("GEOHAZARD_FALLBACK_TIMEOUT", "30"))

    def is_configured(self) -> bool:
        return bool(self.api_base and self.api_key and self.model)

    @staticmethod
    def _encode_image_data_url(image_path: str | Path) -> str:
        p = Path(image_path)
        suffix = p.suffix.lower().lstrip(".")
        mime = "image/png" if suffix == "png" else "image/webp" if suffix == "webp" else "image/jpeg"
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"

    def build_messages(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: Optional[List[str | Path]] = None,
    ) -> List[Dict[str, Any]]:
        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        if image_paths:
            parts: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            for img in image_paths:
                url = str(img)
                if not url.startswith(("http://", "https://", "data:")):
                    url = self._encode_image_data_url(url)
                parts.append({"type": "image_url", "image_url": {"url": url}})
            messages.append({"role": "user", "content": parts})
        else:
            messages.append({"role": "user", "content": user_prompt})
        return messages

    def chat_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: Optional[List[str | Path]] = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> Dict[str, Any]:
        if not self.is_configured():
            raise ProviderCallError("OpenAI-compatible fallback provider is not configured", status_code=None, retryable=False)

        endpoint = self.api_base if self.api_base.endswith("/chat/completions") else f"{self.api_base}/chat/completions"
        payload = {
            "model": self.model,
            "messages": self.build_messages(system_prompt, user_prompt, image_paths),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            retryable = e.code in {408, 429, 500, 502, 503, 504}
            raise ProviderCallError(f"HTTP {e.code} from {self.model}: {e.reason}", status_code=e.code, retryable=retryable) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderCallError(f"Network/timeout error calling {self.model}: {e}", status_code=None, retryable=True) from e

        choices = body.get("choices") or []
        content = choices[0].get("message", {}).get("content", "") if choices else ""
        return {
            "provider": self.name,
            "model": self.model,
            "content": content,
            "usage": body.get("usage") or {},
        }
