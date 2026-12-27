"""Damage is a line that doesn't parse as a JSON object. Nothing is read from it.

In evidence, results recorded after the first one decide nothing and no absence
counts. A line that parses holds nothing back, whatever is in it.
"""

from __future__ import annotations

import multiprocessing
from datetime import UTC, datetime, timedelta

import pytest

from hanish import Substrate
from hanish.future.claims import (
    Comparator,
    EmissionSemantics,
    Exposure,
    Forecast,
    ObservableSpec,
    ResolutionSpec,
)
from hanish.past.events import CompletenessSeal, ObservationEvent, Validity

START = datetime(2026, 1, 1, tzinfo=UTC)
END = "2100-01-01T00:00:00+00:00"


def at(minutes):
    return (START + timedelta(minutes=minutes)).isoformat()


def specs(sources=("s",), kind="bool"):
    return {"o": ObservableSpec("o", kind, EmissionSemantics.TERMINAL, tuple(sources))}


def forecast(fid="f", subject="sub", created=0):
    return Forecast(
        forecast_id=fid,
        subject_ref=subject,
        claim="c",
        probability=0.7,
        exposure=Exposure.EXPOSED,
        created_at=at(created),
        resolution=ResolutionSpec("o", Comparator.EQ, True, at(10**6)),
    )


def result(eid, value=True, subject="sub", minute=1, source="s", **fields):
    return ObservationEvent(
        source, eid, subject, "o", value, arrived_at=at(minute), **fields
    )


def seal(final, epoch):
    return CompletenessSeal("s", epoch, final, sealed_at=at(3), subject_ref="sub")


def change(sub, old, new):
    path = sub.evidence_l.path
    data = path.read_bytes()
    assert old in data
    path.write_bytes(data.replace(old, new, 1))


def answer(sub, fid="f", when=None):
    sub.process(when)
    outcome = sub.outcomes.get(fid)
    if outcome is None:
        return "open"
    return (outcome.verdict or outcome.terminal).value


def started(tmp_path, *records, declared=None):
    sub = Substrate(tmp_path, declared or specs())
    sub.author(forecast())
    for record in records:
        assert sub.capture(record)
    return sub


@pytest.mark.parametrize(
    "lost, retry",
    [
        ({"source_seq": 1, "epoch_ref": "run1"}, {"source_seq": 1, "epoch_ref": "run2"}),
        ({}, {"source_seq": 1, "epoch_ref": "run1"}),
        ({"source_seq": 1, "epoch_ref": "run1"}, {"source_seq": 1, "epoch_ref": "run1"}),
    ],
    ids=["new-epoch", "lost-line-unnumbered", "number-reused"],
)
def test_no_numbering_clears_a_damaged_line(tmp_path, lost, retry):
    sub = started(
        tmp_path, result("r1", True, **lost), result("r2", False, minute=2, **retry)
    )
    change(sub, b'"value": true', b'"value": tru#')

    assert answer(Substrate(tmp_path, specs())) == "open"


def test_resending_half_of_two_merged_lines_clears_nothing(tmp_path):
    later = result("r2", False, minute=2)
    sub = started(tmp_path, result("r1", True), later)
    change(sub, b"}\n{", b"}#{")

    reopened = Substrate(tmp_path, specs())
    assert answer(reopened) == "open"
    assert reopened.capture(later)
    assert answer(reopened) == "open"
    assert answer(Substrate(tmp_path, specs()), when=END) == "UNRESOLVABLE"


def test_a_seal_over_merged_lines_scores_no_miss(tmp_path):
    degraded = result(
        "r2", minute=2, source_seq=1, epoch_ref="e2", validity=Validity.DEGRADED
    )
    sub = started(tmp_path, result("r1", source_seq=1, epoch_ref="e"), degraded)
    change(sub, b"}\n{", b"}#{")

    reopened = Substrate(tmp_path, specs())
    assert reopened.capture(degraded)
    assert reopened.capture(seal(1, "e2"))
    assert answer(reopened, when=END) == "UNRESOLVABLE"


@pytest.mark.parametrize(
    "metadata, old, new",
    [
        ({"_kind": "seal"}, b'"_kind": "observation"', b'"_kind": "observatio#'),
        ({"event_id": "r2"}, b'"value": true', b'"value": tru#'),
    ],
)
def test_nothing_in_a_damaged_line_is_trusted(tmp_path, metadata, old, new):
    sub = started(
        tmp_path,
        result("r1", True, metadata=metadata),
        result("r2", False, minute=2),
    )
    change(sub, old, new)

    reopened = Substrate(tmp_path, specs())
    assert answer(reopened) == "open"
    assert reopened.status()["capture"]["corrupted"] == 1


@pytest.mark.parametrize(
    "old, new",
    [
        (b'"subject_ref": "sub"', b'"subject_reg": "sub"'),
        (b'"observable": "o"', b'"observable": "p"'),
        (b'"validity": "VALID"', b'"validity": "VALIC"'),
        (b'"_kind": "observation"', b'"_kind": "observatioN"'),
    ],
)
def test_damage_that_still_parses_is_not_noticed(tmp_path, old, new):
    """The stated limit: the line holds nothing, so the next result decides."""
    sub = started(tmp_path, result("r1", True), result("r2", False, minute=2))
    change(sub, old, new)

    assert answer(Substrate(tmp_path, specs())) == "MISS"


def test_a_whole_record_that_an_older_release_wrote_holds_nothing(tmp_path):
    """0.1.x could write a sequence number with no epoch."""
    sub = started(tmp_path, result("old", subject="other", source_seq=1, epoch_ref="e"))
    change(sub, b'"epoch_ref": "e"', b'"epoch_ref": null')

    reopened = Substrate(tmp_path, specs())
    assert reopened.capture(result("r", minute=2))
    assert answer(reopened) == "HIT"


@pytest.mark.parametrize("end", [b"", b"\n"])
def test_a_deeply_nested_line_is_damage_or_a_torn_tail(tmp_path, end):
    sub = started(tmp_path)
    sub.evidence_l.path.write_bytes(b'{"a": ' + b"[" * 100_000 + end)

    reopened = Substrate(tmp_path, specs())
    ledger = reopened.evidence_l
    # Python's version and stack size decide whether the depth can be judged. If
    # it can, this record was cut short, so without a newline it is a torn tail.
    torn = not end and ledger.tail_loss == 1
    assert (ledger.corrupted, ledger.tail_loss) == ((0, 1) if torn else (1, 0))
    assert len(ledger) == 0
    assert reopened.capture(result("r1"))
    assert answer(reopened) == ("HIT" if torn else "open")


def test_live_and_reopened_agree_about_a_held_result(tmp_path):
    sub = Substrate(tmp_path, specs())
    sub.author(forecast(subject="shot_010"))
    sub.capture(result("l", subject="shot_011"))
    change(sub, b'"value": true', b'"value": tru#')

    live = Substrate(tmp_path, specs())
    live.capture(result("r", subject="shot_010", minute=2))
    assert answer(live) == "open"
    live.capture(result("n", subject="shot_011", minute=3))
    assert answer(live) == "open"
    assert answer(Substrate(tmp_path, specs())) == "open"


@pytest.mark.parametrize("replacement", [b"#", b"\x00", b" "])
@pytest.mark.parametrize("live", [False, True])
def test_a_damaged_last_newline_is_not_a_torn_tail(tmp_path, live, replacement):
    sub = started(tmp_path, result("r1", True))
    path = sub.evidence_l.path
    path.write_bytes(path.read_bytes()[:-1] + replacement)

    if not live:
        sub = Substrate(tmp_path, specs())
    assert sub.capture(result("r2", False, minute=2))
    # A space leaves the record whole, so it is read and decides.
    expected = "HIT" if replacement == b" " else "open"
    assert answer(sub) == expected
    assert answer(Substrate(tmp_path, specs())) == expected
    assert sub.evidence_l.tail_loss == 0


def test_a_partial_record_is_still_a_torn_tail(tmp_path):
    sub = started(tmp_path, result("r1", True))
    path = sub.evidence_l.path
    path.write_bytes(path.read_bytes()[:-2])

    reopened = Substrate(tmp_path, specs())
    assert reopened.evidence_l.tail_loss == 1
    assert reopened.capture(result("r2", False, minute=2))
    assert answer(reopened) == "MISS"


@pytest.mark.parametrize("live", [False, True])
def test_a_whole_record_without_its_newline_is_kept_once(tmp_path, live):
    """The writer died between the record and its newline, then sent it again."""
    first = result("r1", True)
    sub = started(tmp_path)
    other = Substrate(tmp_path, specs()) if live else None
    assert sub.capture(first)
    path = sub.evidence_l.path
    path.write_bytes(path.read_bytes()[:-1])

    sub = other or Substrate(tmp_path, specs())
    assert sub.capture(first)
    assert path.read_bytes().count(b"\n") == 1
    assert (len(sub.evidence_l), sub.duplicates, sub.evidence_l.tail_loss) == (1, 1, 0)
    assert sub.evidence_l.corrupted == 0
    assert answer(sub) == "HIT"


def _resend(root):
    sub = Substrate(root, specs())
    sub.capture(result("r1", True))
    sub.capture(result("r2", False, minute=2))


def test_several_processes_keep_an_unterminated_record_once(tmp_path):
    sub = started(tmp_path, result("r1", True))
    path = sub.evidence_l.path
    path.write_bytes(path.read_bytes()[:-1])

    workers = [multiprocessing.Process(target=_resend, args=(tmp_path,)) for _ in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)
    assert [worker.exitcode for worker in workers] == [0] * 6

    reopened = Substrate(tmp_path, specs())
    assert (len(reopened.evidence_l), reopened.evidence_l.corrupted) == (2, 0)
    assert answer(reopened) == "HIT"


@pytest.mark.parametrize("sealed", [False, True])
def test_a_damaged_verdict_is_never_decided_again(tmp_path, sealed):
    sub = started(tmp_path)
    if sealed:
        assert sub.capture(seal(0, "e"))
    else:
        assert sub.capture(result("r1", False))
    assert answer(sub, when=END if sealed else None) == "MISS"
    assert sub.capture(result("late", True, minute=2))
    path = sub.outcomes_l.path
    path.write_bytes(b"#" + path.read_bytes()[1:])

    reopened = Substrate(tmp_path, specs())
    assert answer(reopened) == "open"
    reopened.author(forecast("new", subject="other"))
    assert reopened.capture(seal(0, "e3"))
    reopened.process(END)
    assert {o.terminal.value for o in reopened.outcomes.values()} == {"UNRESOLVABLE"}


@pytest.mark.parametrize(
    "writer, reader, first",
    [
        (specs(sources=("old",)), specs(), result("a", source="old")),
        (specs(kind="str"), specs(), result("a", "yes")),
        ({"p": ObservableSpec("p", "bool", EmissionSemantics.TERMINAL)}, specs(),
         ObservationEvent("s", "a", "sub", "p", True, arrived_at=at(1))),
    ],
    ids=["source-not-listed", "type-changed", "observable-not-declared"],
)
def test_an_intact_unusable_record_holds_nothing(tmp_path, writer, reader, first):
    """No byte is damaged. The answer is the one 0.2.1 gives."""
    assert Substrate(tmp_path, writer).capture(first)

    sub = Substrate(tmp_path, reader)
    sub.author(forecast())
    assert sub.capture(result("b", True, minute=2))
    assert answer(sub) == "HIT"
    assert answer(Substrate(tmp_path, reader)) == "HIT"


def test_held_results_are_not_compared(tmp_path):
    """One damaged line costs each forecast one look, however many results follow."""
    sub = started(tmp_path, result("lost"))
    change(sub, b'"value": true', b'"value": tru#')
    reopened = Substrate(tmp_path, specs())
    for n in range(20):
        reopened.author(forecast(f"g{n}"))
        reopened.capture(result(f"e{n}", minute=2))

    reopened.process()
    assert reopened.outcomes == {}
    assert reopened.evidence_comparisons == 0


def test_a_result_can_be_written_before_the_forecast_it_answers(tmp_path):
    """Why the hold covers forecasts made later too: a capture may give any
    arrival time, so a line's place says nothing about which forecasts its
    result could answer."""
    sub = Substrate(tmp_path, specs())
    assert sub.capture(result("early", True, minute=20))
    sub.author(forecast("later", created=10))
    assert answer(sub, "later") == "HIT"

    change(sub, b'"value": true', b'"value": tru#')
    reopened = Substrate(tmp_path, specs())
    reopened.author(forecast("newest", created=15))
    reopened.capture(result("retry", False, minute=30))
    assert answer(reopened, "newest") == "open"


@pytest.mark.parametrize(
    ("ledger", "number"),
    [("evidence", b"NaN"), ("evidence", b"Infinity"), ("outcomes", b"Infinity")],
)
def test_a_number_that_json_has_no_name_for_is_skipped_not_damage(tmp_path, ledger, number):
    """0.1.2 wrote these."""
    line = b'{"_v": 1, "_kind": "observation", "metadata": {"loss": %s}}\n' % number
    (tmp_path / f"{ledger}.jsonl").write_bytes(line)
    sub = Substrate(tmp_path, specs())
    sub.author(forecast())
    sub.capture(result("a"))
    assert sub.status()["capture"]["corrupted"] == 1
    assert answer(sub) == "HIT"
