"""
12_tests/unit/test_audit.py - 审计
"""
from pathlib import Path
from importlib import util as _u
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent.parent
audit = _u.module_from_spec(_u.spec_from_file_location("c_a", str(ROOT / "03_core" / "audit.py")))
sys.modules["c_a"] = audit
_u.spec_from_file_location("c_a", str(ROOT / "03_core" / "audit.py")).loader.exec_module(audit)


def test_init_audit(tmp_path):
    db = tmp_path / "t.db"
    audit.init_audit(db)
    assert db.exists()


def test_write_and_list(tmp_path):
    db = tmp_path / "t.db"
    audit.init_audit(db)
    eid = audit.write_event(db, "x", "y", {"k": 1}, actor="t")
    events = audit.list_events(db)
    assert len(events) == 1
    assert events[0]["id"] == eid


def test_write_trace(tmp_path):
    db = tmp_path / "t.db"
    traces = tmp_path / "tr"
    audit.init_audit(db)
    eid = audit.write_event(db, "x", "y", {"k": 1, "trace": True})
    p = audit.write_trace_file(traces, eid, {"big": "data"})
    assert p.exists()
