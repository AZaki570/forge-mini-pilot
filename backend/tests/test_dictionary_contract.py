"""Static contract test: app code must not decide what a column MEANS from its name or its data.

The dictionary is the only source (see backend/generalization/REPORT.md, 'Roles API'). This scans backend/ and forge/ for the
banned patterns (contract_scan.py). KNOWN violations are listed in generalization/known_violations.py and may only SHRINK:
a NEW violation fails this test; so does a stale entry (fix landed -> regenerate with
`python backend/generalization/contract_scan.py --write`).
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "generalization"))
import contract_scan  # noqa: E402
import known_violations  # noqa: E402


def _keys(rows):
    return Counter((r[0], r[1], r[2]) for r in rows)


def test_no_new_violations_of_the_dictionary_contract():
    new = _keys(contract_scan.scan()) - _keys(known_violations.KNOWN)
    assert not new, "NEW dictionary-contract violations (ask column_info/level_of/is_binary/... in dataset_roles instead):\n" + \
        "\n".join(f"  {f}: {rule}: {text}" for (f, rule, text), _ in sorted(new.items()))


def test_known_violations_list_only_shrinks():
    stale = _keys(known_violations.KNOWN) - _keys(contract_scan.scan())
    assert not stale, "fixed violations still listed; regenerate known_violations.py:\n" + \
        "\n".join(f"  {f}: {rule}: {text}" for (f, rule, text), _ in sorted(stale.items()))


def test_scanner_catches_each_banned_pattern(tmp_path):
    src = tmp_path / "x.py"
    src.write_text(
        "import re\n"
        "a = frame.groupby(e)[c].nunique().max()\n"
        "b = set(s.dropna().unique()) <= {0, 1}\n"
        "c = re.search(r'age', name)\n"
        "d = 'patient_id'\n")
    (tmp_path / "data").mkdir(exist_ok=True)
    root = contract_scan.ROOT
    contract_scan.ROOT = tmp_path
    try:
        rules = {r[1] for r in contract_scan.scan_file(src)}
    finally:
        contract_scan.ROOT = root
    assert rules == {"nunique-level", "binary-detect", "name-regex", "column-literal"}
