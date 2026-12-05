"""
09_model/base_provider.py - 模型 Provider 抽象层 V2

约束：
- API Key 一律来自环境变量，禁止写入代码
- 超时 / 重试通过环境变量配置
- 调用结构化 JSON 输出必须经 Schema 校验
- Schema 失败时可执行一次自修复 (re-prompt)
- 修复失败绝不输出伪造结果
- 每次调用都记录 model / prompt / latency / cost / status 入审计
"""

from __future__ import annotations
import json
import time
import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class ModelError(Exception):
    """Provider 调用相关错误"""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class ModelCallRequest:
    """一次模型调用的完整请求"""
    model_role: str          # "vision" | "text" | "embedding" | "reranker"
    prompt: str              # 完整 prompt
    images_base64: List[str] = field(default_factory=list)  # 视觉模型可携带图
    response_schema_name: Optional[str] = None     # 要求结构化 JSON
    response_schema: Optional[Dict[str, Any]] = None  # JSON Schema
    timeout: float = 30.0
    max_retries: int = 2
    temperature: float = 0.2
    top_p: float = 0.9
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelCallResponse:
    text: str
    parsed: Optional[Dict[str, Any]] = None
    schema_pass: Optional[bool] = None
    model_name: str = ""
    model_version: str = ""
    latency_ms: int = 0
    cost_estimate_cny: float = 0.0
    raw: Dict[str, Any] = field(default_factory=dict)


class BaseProvider:
    name: str = "base"

    def is_configured(self) -> bool: ...
    def chat(self, req: ModelCallRequest) -> ModelCallResponse: ...

    # ---- helpers ----
    def ask_structured(
        self,
        req: ModelCallRequest,
        on_schema_fail_repair: Optional[Any] = None,
    ) -> ModelCallResponse:
        """带 Schema 校验的自修复调用；第二次失败抛 ModelError。"""
        resp = self.chat(req)
        if not req.response_schema:
            return resp
        parsed = _try_parse_json(resp.text)
        if parsed is None:
            if on_schema_fail_repair is not None:
                fix = on_schema_fail_repair(req, "返回不是合法 JSON。")
                resp = self.chat(fix)
                parsed = _try_parse_json(resp.text)
            if parsed is None:
                raise ModelError(
                    "schema_malformed_json",
                    "Model returned non-JSON even after repair attempt",
                    retryable=False,
                )
        ok = _validate_schema(parsed, req.response_schema)
        resp.schema_pass = ok
        if not ok:
            if on_schema_fail_repair is not None:
                fix = on_schema_fail_repair(
                    req,
                    "JSON 不符合 Schema。" + _summarize_schema_errors(parsed, req.response_schema),
                )
                resp = self.chat(fix)
                parsed2 = _try_parse_json(resp.text)
                if parsed2 is not None and _validate_schema(parsed2, req.response_schema):
                    resp.parsed = parsed2
                    resp.schema_pass = True
                    return resp
            raise ModelError(
                "schema_invalid",
                "Model returned JSON that fails Schema after repair",
                retryable=False,
            )
        resp.parsed = parsed
        return resp


# ====== 工具：JSON / Schema 简化校验 ======

def _try_parse_json(text: str) -> Optional[Dict[str, Any]]:
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else None
    except Exception:
        # 尝试剥离 ```json ... ``` 包装
        s = text.strip()
        if s.startswith("```"):
            s = s.strip("`")
            if s.startswith("json"):
                s = s[4:]
            try:
                v = json.loads(s)
                return v if isinstance(v, dict) else None
            except Exception:
                return None
        return None


def _validate_schema(obj: Dict[str, Any], schema: Dict[str, Any]) -> bool:
    """极简 Schema 校验：避免引入 jsonschema 依赖；
    仅校验 required、enum、type、pattern、const、minimum/maximum。
    """
    try:
        return _validate(obj, schema, path="$")
    except Exception:
        return False


def _validate(value: Any, schema: Dict[str, Any], path: str) -> bool:
    if not isinstance(schema, dict):
        return True
    # const
    if "const" in schema:
        if value != schema["const"]:
            return False
    # type
    if "type" in schema:
        t = schema["type"]
        if isinstance(t, str):
            types = [t]
        else:
            types = list(t)
        if not any(_type_ok(value, tt) for tt in types):
            return False
    # enum
    if "enum" in schema and value not in schema["enum"]:
        return False
    # required
    if "required" in schema and isinstance(value, dict):
        for r in schema["required"]:
            if r not in value:
                return False
    # properties
    if "properties" in schema and isinstance(value, dict):
        for k, sub in schema["properties"].items():
            if k in value:
                if not _validate(value[k], sub, f"{path}.{k}"):
                    return False
    # items
    if "items" in schema and isinstance(value, list):
        sub = schema["items"]
        for i, v in enumerate(value):
            if not _validate(v, sub, f"{path}[{i}]"):
                return False
    # additionalProperties: false
    if schema.get("additionalProperties") is False and isinstance(value, dict):
        allowed = set(schema.get("properties", {}).keys()) | set(
            (schema.get("patternProperties") or {}).keys()
        )
        for k in value.keys():
            if k not in allowed:
                return False
    # pattern
    if "pattern" in schema and isinstance(value, str):
        import re
        if not re.match(schema["pattern"], value):
            return False
    # minimum/maximum
    if "minimum" in schema and isinstance(value, (int, float)):
        if value < schema["minimum"]:
            return False
    if "maximum" in schema and isinstance(value, (int, float)):
        if value > schema["maximum"]:
            return False
    # minLength
    if "minLength" in schema and isinstance(value, str):
        if len(value) < schema["minLength"]:
            return False
    if "maxLength" in schema and isinstance(value, str):
        if len(value) > schema["maxLength"]:
            return False
    return True


def _type_ok(value: Any, t: str) -> bool:
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    if t == "null":
        return value is None
    return True


def _summarize_schema_errors(obj: Any, schema: Dict[str, Any]) -> str:
    """简短错误描述，便于在 re-prompt 中加入。"""
    msgs = []
    if "required" in schema and isinstance(obj, dict):
        for r in schema["required"]:
            if r not in obj:
                msgs.append(f"missing field '{r}'")
                if len(msgs) >= 3:
                    break
    return "; ".join(msgs)


def text_hash(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()
