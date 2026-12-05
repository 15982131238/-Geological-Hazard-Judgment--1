"""规范库全链路一致性审计。"""
import json
import subprocess
import sys

from conftest import ROOT


def test_kb_integrity_audit(tmp_path):
    out = tmp_path / "kb_integrity.json"
    result = subprocess.run(
        [sys.executable, str(ROOT / "16_scripts" / "audit_kb_integrity.py"), "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    body = json.loads(out.read_text(encoding="utf-8"))
    assert result.returncode == 0, result.stderr or result.stdout
    assert body["verdict"] == "PASS", body
    # 归档模式：PDF 移出项目后 pdf_count=0 属预期（notes 有说明），metadata/markdown 仍须一致
    if body.get("notes") and any("已归档" in x for x in body["notes"]):
        assert body["metadata_count"] == body["markdown_count"]
    else:
        assert body["pdf_count"] == body["metadata_count"] == body["markdown_count"]
    # 归档模式下 pdf_count 可为 0（notes 含说明），非归档模式必须 >=1
    if not (body.get("notes") and any("已归档" in x for x in body["notes"])):
        assert body["pdf_count"] >= 1
