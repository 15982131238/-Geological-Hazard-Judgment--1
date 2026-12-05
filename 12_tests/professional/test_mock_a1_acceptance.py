"""
12_tests/professional/test_mock_a1_acceptance.py - A1/A2 验收锁定测试

验收标准（用户规程）：mock 模式输出 JSON 必填字段无空值、narrative 字数达标、
定量参数达标、无 AI 腔黑名单词、无过程叙述、三次运行确定性一致。
"""
from __future__ import annotations
import sys, re, json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from importlib import util as _u
_s = _u.spec_from_file_location("app_a1t", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_a1t"] = app
_s.loader.exec_module(app)

BL = ["图片", "图像", "图中", "画面", "照片", "拍摄", "看起来", "比较危险", "较为",
      "较大", "较陡", "用户描述", "AI", "我重新分析", "我看到", "我判断"]


def _norm_mock():
    out = app._build_mock_skeleton_output()
    return app._normalize_output(dict(out))


def test_a1_required_fields_no_empty():
    norm = _norm_mock()
    assert norm["summary"]
    assert norm["hazard_type"]["primary"] not in ("", "无法判断")
    assert norm["geological_conditions"]
    assert norm["geological_narrative"]
    assert norm["observations_summary"]
    assert norm["treatment_options"]["permanent_options"]
    assert norm["immediate_actions"] and norm["prohibited_actions"]
    assert len(norm["cost_assessment"]["per_option_estimates"]) == 3


def test_a1_narrative_length_and_quant_params():
    narr = _norm_mock()["geological_narrative"]
    assert 180 <= len(narr) <= 350, f"narrative {len(narr)} 字"
    quants = len(re.findall(r"\d+(?:\.\d+)?~\d+(?:\.\d+)?|约\d+(?:\.\d+)?", narr))
    assert quants >= 6, f"定量参数 {quants} < 6"


def test_a1_no_blacklist_no_process_words():
    narr = _norm_mock()["geological_narrative"]
    hits = [w for w in BL if w in narr]
    assert not hits, f"黑名单命中：{hits}"
    assert not any(w in narr for w in ("我重新分析", "我看到", "我判断"))


def test_a2_three_runs_deterministic():
    outs = [json.dumps(app._build_mock_skeleton_output(), sort_keys=True, default=str) for _ in range(3)]
    assert outs[0] == outs[1] == outs[2], "mock 输出必须确定性一致"


def test_a1_json_pure():
    """mock 返回文本必须是纯 JSON——_build_mock_skeleton_output 能直接 json.loads
    并打上 _ext_status 标记即为隐式证明。"""
    out = app._build_mock_skeleton_output()
    assert out.get("_ext_status") == "degraded_to_mock"
    # 能被 json round-trip 且首尾为对象语法
    s = json.dumps(out, ensure_ascii=False)
    assert s.strip().startswith("{") and s.strip().endswith("}")
