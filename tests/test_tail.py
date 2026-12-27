"""G2 -- a torn tail may not brick the substrate.

Flight PAST found P3: a single partial final line made reopen raise
JSONDecodeError. The ledger is the source of truth; a crash that cut a write
in half is a physical accident, not a reason the whole system stops.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from hanish import Substrate
from hanish.adapters.ci import REQUIRED_CHECKS_PASS, CIAdapter
from hanish.future.claims import (
    Comparator,
    Exposure,
    Forecast,
    ResolutionSpec,
)
from hanish.past.events import CompletenessSeal, Terminal, Verdict
from tests._support import created_before

SHA = "abc123"
LATER = (datetime.now(UTC) + timedelta(hours=1)).isoformat()


def build(tmp_path):
    ci = CIAdapter()
    sub = Substrate(tmp_path, observables=ci.observable_specs())
    f = Forecast(
        subject_ref=ci.subject_ref(SHA),
        claim="tail recovery keeps the substrate open",
        probability=0.7,
        exposure=Exposure.EXPOSED,
        created_at=created_before(LATER),
        world_ref=ci.world_ref(SHA, "wf1", "lock1"),
        world_ref_capability=ci.world_ref_capability,
        resolution=ResolutionSpec(
            observable=REQUIRED_CHECKS_PASS,
            comparator=Comparator.EQ,
            threshold=True,
            horizon=LATER,
        ),
    )
    return ci, sub, f


def test_torn_tail_recovers_on_reopen(tmp_path):
    """P3 repro. A partial final line used to brick the substrate."""
    ci, sub, f = build(tmp_path)
    sub.author(f)
    sub.capture(ci.checks_result(SHA, "481", 1, passed=False))

    with open(sub.evidence_l.path, "a", encoding="utf-8") as fh:
        fh.write('{"torn_off')                     # crash mid-append: no newline got out

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    assert reopened.evidence_l.tail_loss == 1
    assert reopened.status()["capture"]["tail_loss"] == 1
    # The ledger is whole again and still works. FIRST_VALID_TERMINAL: the
    # surviving first observation (passed=False) resolves the forecast to
    # MISS before the retry arrives -- the torn byte neither bricked the
    # rebuild nor laundered the observation away.
    reopened.capture(ci.checks_result(SHA, "481", 2, passed=True))
    o = reopened.process()[0]
    assert o.verdict is Verdict.MISS
    assert reopened.status()["capture"]["tail_loss"] == 1   # counted once


def test_mid_history_corruption_is_counted_not_fatal(tmp_path):
    """A damaged line between valid records is skipped and counted, never
    fabricated and never allowed to brick reopen. A skipped observation
    shows up as a source_seq gap, so a damaged line can never become a MISS."""
    ci, sub, f = build(tmp_path)
    sub.author(f)
    sub.capture(ci.checks_result(SHA, "481", 1, passed=False))
    sub.capture(ci.checks_result(SHA, "481", 2, passed=True))
    good_lines = sub.evidence_l.path.read_text().splitlines()

    # splice a corrupt line between two valid records (truly mid-history)
    mid = good_lines[:1] + ['{"broken'] + good_lines[1:]
    sub.evidence_l.path.write_text("\n".join(mid) + "\n", encoding="utf-8")

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    assert reopened.evidence_l.corrupted == 1
    assert reopened.status()["capture"]["corrupted"] == 1
    assert reopened.status()["capture"]["tail_loss"] == 0   # nothing torn
    # the surviving valid records rebuilt the state
    assert len(reopened._observations) == 2


def _unnumbered(event):
    return dataclasses.replace(event, source_seq=None, epoch_ref=None)


def _damage(ledger, index, old=None, new=b"#"):
    """Overwrite the first byte of a line, or ``old`` in it."""
    lines = ledger.path.read_bytes().split(b"\n")
    old = old or lines[index][:1]
    assert old in lines[index]
    lines[index] = lines[index].replace(old, new, 1)
    ledger.path.write_bytes(b"\n".join(lines))


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("damaged", [0, 1])
@pytest.mark.parametrize("numbered", [True, False])
def test_a_retry_never_decides_in_place_of_a_damaged_first_result(
    tmp_path, first, damaged, numbered
):
    """First valid result decides. When its line is damaged, the retry behind
    it is not the first one, whether or not its source numbers its results."""
    ci, sub, f = build(tmp_path)
    sub.author(f)
    result = ci.checks_result(SHA, "481", 1, passed=first)
    retry = ci.checks_result(SHA, "481", 2, passed=not first)
    if not numbered:
        result, retry = _unnumbered(result), _unnumbered(retry)
    sub.capture(result)
    sub.capture(retry)
    _damage(sub.evidence_l, damaged)

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    out = reopened.process()
    if damaged == 1:  # the first result is whole, and it still decides
        assert [o.verdict for o in out] == [Verdict.HIT if first else Verdict.MISS]
        return
    assert out == []
    assert reopened.process(at="2100-01-01T00:00:00+00:00")[0].terminal is Terminal.UNRESOLVABLE

    # The source sends the lost result again: it decides, also after a reopen.
    reopened.capture(result)
    again = Substrate(tmp_path, observables=ci.observable_specs())
    assert [o.verdict for o in again.process()] == [Verdict.HIT if first else Verdict.MISS]
    assert again.status()["capture"]["process_errors"] == 0


def test_a_damaged_line_elsewhere_leaves_other_forecasts_alone(tmp_path):
    """A damaged line about another subject holds nothing back."""
    ci, sub, f = build(tmp_path)
    sub.author(f)
    sub.capture(ci.checks_result("0" * 40, "480", 1, passed=False))
    _damage(sub.evidence_l, 0)
    assert sub.capture(_unnumbered(ci.checks_result(SHA, "481", 1, passed=True)))

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    assert reopened.evidence_l.corrupted == 1
    assert [o.verdict for o in reopened.process()] == [Verdict.HIT]
    assert reopened.status()["capture"]["process_errors"] == 0


@pytest.mark.parametrize(
    "old, new",
    [
        (SHA.encode(), b"ab#123"),            # the subject's own name is damaged
        (b'"value": false', b'"value": "no"'),  # whole JSON, no valid result
        (b'"_v": 1', b'"_v": 0'),             # whole JSON, no valid version
    ],
)
def test_a_line_damaged_in_other_places_holds_the_retry_back_too(tmp_path, old, new):
    ci, sub, f = build(tmp_path)
    sub.author(f)
    sub.capture(_unnumbered(ci.checks_result(SHA, "481", 1, passed=False)))
    sub.capture(_unnumbered(ci.checks_result(SHA, "481", 2, passed=True)))
    _damage(sub.evidence_l, 0, old, new)
    if new == b"ab#123":
        _damage(sub.evidence_l, 0)

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    assert reopened.process() == []
    assert reopened.status()["capture"]["process_errors"] == 0


def test_a_settled_forecast_does_not_settle_the_other_way_after_damage(tmp_path):
    """The outcome's line and the first result's line are both damaged."""
    ci, sub, f = build(tmp_path)
    sub.author(f)
    sub.capture(ci.checks_result(SHA, "481", 1, passed=False))
    assert [o.verdict for o in sub.process()] == [Verdict.MISS]
    sub.capture(ci.checks_result(SHA, "481", 2, passed=True))
    _damage(sub.evidence_l, 0)
    _damage(sub.outcomes_l, 0)

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    assert reopened.process() == []


@pytest.mark.parametrize("sent_again", [False, True])
def test_a_seal_never_turns_a_damaged_result_into_absence(tmp_path, sent_again):
    """An unnumbered result leaves no gap, so the seal alone looks complete."""
    ci, sub, f = build(tmp_path)
    sub.author(f)
    result = _unnumbered(ci.checks_result(SHA, "481", 1, passed=True))
    sub.capture(result)
    seal = CompletenessSeal(result.source_ref, "481", 0, subject_ref=result.subject_ref)
    assert sub.capture(seal)
    _damage(sub.evidence_l, 0)

    reopened = Substrate(tmp_path, observables=ci.observable_specs())
    if sent_again:
        reopened.capture(result)
    out = reopened.process(at="2100-01-01T00:00:00+00:00")
    if sent_again:
        assert [o.verdict for o in out] == [Verdict.HIT]
    else:
        assert [o.terminal for o in out] == [Terminal.UNRESOLVABLE]
