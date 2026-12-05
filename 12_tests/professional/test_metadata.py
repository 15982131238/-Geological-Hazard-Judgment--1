"""
12_tests/professional/test_metadata.py - 元数据抽取
"""
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
meta = _u.module_from_spec(_u.spec_from_file_location("c_m", str(ROOT / "03_core" / "metadata.py")))
sys.modules["c_m"] = meta
_u.spec_from_file_location("c_m", str(ROOT / "03_core" / "metadata.py")).loader.exec_module(meta)


def test_parse_jtg():
    p = meta.parse_standard_name("JTG D30-2015 公路路基设计规范.pdf")
    assert p["code"] == "JTG D30"
    assert p["year"] == "2015"
    assert "路基" in p["title"]


def test_parse_quoted():
    p = meta.parse_standard_name("《城镇化地区公路工程技术标准》（JTG 2112—2021）.pdf")
    assert p["code"] == "JTG 2112"
    assert p["year"] == "2021"
    assert "城镇化" in p["title"]


def test_parse_other_shapes():
    # 下划线 / 连字符 / 无分隔 / 书名号
    for name, want_code, want_year in [
        ("GB_T 15314-2024 工程测量规范.pdf",       "GB/T 15314", "2024"),
        ("JTG-T-D70-2010 《公路隧道设计细则》.pdf","JTG/T D70",  "2010"),
        ("JTGT3821-2018公路工程估算指标.pdf",       "JTG/T 3821", "2018"),
        ("JTG B01-2014 公路工程技术标准.pdf",       "JTG B01",    "2014"),
        ("JGJ 79-2012 建筑地基处理技术规范.pdf",    "JGJ 79",     "2012"),
        ("GB 50010-2010 混凝土结构设计规范.pdf",    "GB 50010",   "2010"),
    ]:
        r = meta.parse_standard_name(name)
        assert r["code"] == want_code, (name, r)
        assert r["year"] == want_year, (name, r)


def test_classify_domain():
    assert meta.classify_domain("JTG D30") == "highway"
    assert meta.classify_domain("GB 50010") == "national"
    assert meta.classify_domain("JGJ 79") == "construction"
    assert meta.classify_domain("DZ/T 0448") == "geology"
    assert meta.classify_domain("JTG/T 3332") == "highway"
    assert meta.classify_domain("GB/T 15314") == "national"
    assert meta.classify_domain("(unknown)") == "other"


def test_build_metadata():
    m = meta.build_metadata("05_standards/JTG D30-2015 公路路基设计规范.pdf", "abc123", page_count=80)
    assert m["code"] == "JTG D30"
    assert m["year"] == "2015"
    assert m["domain"] == "highway"
    assert m["status"] == "unknown"
