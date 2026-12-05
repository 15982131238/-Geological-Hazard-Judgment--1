"""
path_safety.py - 项目路径安全核心
- 强制所有路径相对 PROJECT_ROOT
- 拒绝绝对路径越界
- 提供 resolve_relative(rel) / safe_join(rel) / within_root(p)
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import Iterable, Optional


class PathSafetyError(Exception):
    """路径越界或绝对路径违规"""


def _find_project_root() -> Path:
    """从当前文件回溯查找 .project-root（仅相对定位）。"""
    here = Path(__file__).resolve()
    for p in [here, *here.parents]:
        cand = p / ".project-root"
        if cand.exists():
            return p
    # fallback: 当前目录
    return Path.cwd()


PROJECT_ROOT: Path = _find_project_root()


def set_project_root(p: Path) -> None:
    """测试时显式注入"""
    global PROJECT_ROOT
    PROJECT_ROOT = Path(p).resolve()


def resolve_relative(rel: str | os.PathLike) -> Path:
    """把相对路径解析为 PROJECT_ROOT 之下的绝对路径。
    拒绝已经是绝对路径的输入（避免外部路径回灌）。
    """
    rel_str = os.fspath(rel).replace("\\", "/").lstrip("./")
    if os.path.isabs(rel_str):
        raise PathSafetyError(f"绝对路径不允许: {rel_str}")
    p = (PROJECT_ROOT / rel_str).resolve()
    return p


def safe_join(*parts: str) -> Path:
    """拼接多个相对段，最终仍在 PROJECT_ROOT 下。"""
    rel = "/".join(p.replace("\\", "/").strip("/") for p in parts if p)
    return resolve_relative(rel)


def within_root(p: Path) -> bool:
    """判断 p 是否在 PROJECT_ROOT 之内（防 ../../）"""
    try:
        p_res = p.resolve()
        PROJECT_ROOT.resolve()
        p_res.relative_to(PROJECT_ROOT.resolve())
        return True
    except (ValueError, OSError):
        return False


def project_rel(p: Path) -> str:
    """绝对路径 → 项目内相对路径（POSIX）。跨 root 抛错。"""
    p_res = p.resolve()
    try:
        return p_res.relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError as e:
        raise PathSafetyError(f"路径不在项目内: {p}") from e


def ensure_dir(rel: str) -> Path:
    """相对路径创建目录（项目内）"""
    p = safe_join(rel)
    p.mkdir(parents=True, exist_ok=True)
    return p


def ls_iter(rel: str, include_files: bool = True, include_dirs: bool = True) -> Iterable[Path]:
    base = safe_join(rel)
    if not base.exists():
        return []
    for p in base.iterdir():
        if p.is_file() and not include_files:
            continue
        if p.is_dir() and not include_dirs:
            continue
        yield p
