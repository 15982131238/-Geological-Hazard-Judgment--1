"""
config.py - 极简 YAML 加载（仅依赖标准库）
"""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List

from .path_safety import resolve_relative


def _load_yaml(path: Path) -> Dict[str, Any]:
    """非常轻量的 YAML 解析：
    - 顶层 / 二级缩进
    - 键值对 key: value
    - 短横线列表（仅一级）
    - 字符串 / 数字 / true / false / null
    """
    if not path.exists():
        return {}
    out: Dict[str, Any] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    stack: List = [(-1, out)]
    pending_list_key = None
    pending_list = None
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.lstrip().startswith("- "):
            if pending_list_key is None:
                continue
            item = raw.lstrip()[2:].strip()
            pending_list.append(_coerce(item))
            continue
        indent = len(raw) - len(raw.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        pending_list_key = None
        pending_list = None
        key, _, value = raw.lstrip().partition(":")
        key = key.strip()
        value = value.strip()
        cur = stack[-1][1]
        if value == "":
            # 可能是 map 也可能是 list
            # 探测下一行
            nxt = None
            for j in range(stack[-1][0] + 2, len(lines)):
                lt = lines[j]
                if not lt.strip() or lt.lstrip().startswith("#"):
                    continue
                nxt = lt
                break
            if nxt and nxt.lstrip().startswith("- "):
                new = []
                cur[key] = new
                pending_list_key = key
                pending_list = new
            else:
                new = {}
                cur[key] = new
                stack.append((indent, new))
        else:
            cur[key] = _coerce(value)
    return out


def _coerce(v: str) -> Any:
    if v == "" or v.lower() == "null":
        return None
    if v.lower() == "true":
        return True
    if v.lower() == "false":
        return False
    if (v.startswith("[") and v.endswith("]")) or (v.startswith("- ")):
        if v.startswith("["):
            inner = v[1:-1].strip()
            if not inner:
                return []
            return [_coerce(x.strip()) for x in inner.split(",")]
    if v.startswith('"') and v.endswith('"'):
        return v[1:-1]
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1]
    try:
        if "." in v:
            return float(v)
        return int(v)
    except ValueError:
        return v


class Config:
    """配置加载器。单例加载 config.yaml + logging.yaml。"""

    def __init__(self, root: str = "17_config"):
        self.root = resolve_relative(root)
        self.main = _load_yaml(self.root / "config.yaml")
        self.logging = _load_yaml(self.root / "logging.yaml")

    def get(self, *keys, default=None):
        cur = self.main
        for k in keys:
            if cur is None:
                return default
            cur = cur.get(k) if isinstance(cur, dict) else None
        return cur if cur is not None else default

    def as_dict(self) -> Dict[str, Any]:
        return {"main": self.main, "logging": self.logging}


def load_config() -> Config:
    return Config()
