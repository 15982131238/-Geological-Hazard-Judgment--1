"""
12_tests/schema/test_schemas.py - 校验所有 schemas 是合法 JSON
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA_DIR = ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "schemas"


def test_all_schema_valid():
    for p in SCHEMA_DIR.glob("*.schema.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data.get("type") == "object"
        assert "properties" in data or p.name == "output.schema.json"


def test_demo_output_loads():
    p = ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "examples" / "synthetic_output.demo.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    # v2 demo 不一定有顶层 skill 字段，按结构断言
    assert "action_plan" in data
    assert "assessment_scope" in data
    assert "compliance_statement" in data
    assert "cost_estimate" in data
    assert "observations" in data or "observation" in data or data.get("assessment_scope", {}).get("mode") == "image_only_preliminary_screening"


def test_input_template_loads():
    p = ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "examples" / "input.template.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    assert "images" in data
    assert "metadata" in data
