"""tools/pip_audit_waivers.py: a waiver ends with its date and with the package version it names."""

import datetime as dt
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "pip_audit_waivers", Path(__file__).resolve().parents[1] / "tools" / "pip_audit_waivers.py")
waivers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(waivers)

ENTRY = {"id": "CVE-1", "package": "pillow", "version": "13.0.0", "expires": "2027-01-31"}


def test_waiver_needs_the_exact_version_and_a_date_that_has_not_passed():
    pinned = waivers.pins("# comment\nPillow==13.0.0  # images\nnumpy==2.5.5; python_version > '3'\n")
    assert pinned == {"pillow": "13.0.0", "numpy": "2.5.5"}
    assert waivers.waived_ids([ENTRY], pinned, dt.date(2027, 1, 31)) == ["CVE-1"]
    assert waivers.waived_ids([ENTRY], pinned, dt.date(2027, 2, 1)) == []
    assert waivers.waived_ids([ENTRY], {"pillow": "13.1.0"}, dt.date(2026, 12, 22)) == []
    assert waivers.waived_ids([ENTRY], {}, dt.date(2026, 12, 22)) == []
