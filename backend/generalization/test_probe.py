"""Generalisation probes: the code-only parts of the pipeline on datasets whose names, units and grain differ.

Pairs in gaps.KNOWN_GAPS are expected failures (xfail, not strict): a fix that turns one green shows up as XPASS, and the
entry should then be removed. Any OTHER failure is a regression."""
import pytest

from generalization import probes
from generalization.gaps import KNOWN_GAPS
from generalization.truths import FIXTURES

FIXTURE_NAMES = ["synthetic", *FIXTURES]
CASES = [(probe, fixture) for probe in probes.PROBES for fixture in FIXTURE_NAMES]


def _param(probe, fixture):
    gap = KNOWN_GAPS.get(f"{probe}|{fixture}")
    marks = [pytest.mark.xfail(strict=False, reason=gap)] if gap else []
    return pytest.param(probe, fixture, id=f"{probe}-{fixture}", marks=marks)


@pytest.mark.parametrize("probe,fixture", [_param(p, f) for p, f in CASES])
def test_probe(probe, fixture):
    status, detail = probes.run(probe, fixture)
    if status == "skip":
        pytest.skip(detail)
    assert status == "ok", detail


def test_the_synthetic_baseline_has_no_unlisted_failures():
    """The baseline dataset is the control: every probe that is not a known gap passes on it."""
    unlisted = [p for p in probes.PROBES if f"{p}|synthetic" not in KNOWN_GAPS and probes.run(p, "synthetic")[0] == "fail"]
    assert not unlisted, unlisted
