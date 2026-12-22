"""Print the vulnerability ids that pip-audit may ignore, one per line (build.ps1 passes them on).

pip-audit has no severity filter and no expiry, so its waivers live in packaging/vuln-exceptions.json too, in the
"pip_audit" list. An entry counts only while it has not expired and while requirements.txt pins exactly the
version it names: after that, pip-audit stops the build again. tools/vuln_scan.py reports the expiry dates.

Usage: python tools/pip_audit_waivers.py
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pins(requirements: str) -> dict[str, str]:
    """{package: version} of the exact pins in a requirements file."""
    return {m[1].lower(): m[2] for m in re.finditer(r"^([A-Za-z0-9._-]+)==([^\s;#]+)", requirements, re.MULTILINE)}


def waived_ids(entries: list[dict], pinned: dict[str, str], today: dt.date) -> list[str]:
    return [e["id"] for e in entries
            if pinned.get(e["package"].lower()) == e["version"] and dt.date.fromisoformat(e["expires"]) >= today]


if __name__ == "__main__":
    data = json.loads((ROOT / "packaging" / "vuln-exceptions.json").read_text(encoding="utf-8"))
    pinned = pins((ROOT / "requirements.txt").read_text(encoding="utf-8"))
    print("\n".join(waived_ids(data.get("pip_audit", []), pinned, dt.date.today())))
