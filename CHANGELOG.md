# Changelog

All notable changes to Hanish. Append-only, like the ledgers: a correction is
a new entry, never an edit to an old one.

## 0.2.3 — nothing is read from a damaged line

**What 0.2.2 got wrong.** It read the names inside a damaged line to judge
whether the line could have hidden a result, and let sequence numbers or a
resent result clear the doubt.

- One damaged byte could still turn a `MISS` into a `HIT`, or the other way
  round: through a retry numbered from 1 again, two lines merged into one and
  one of them resent, a `metadata` key named like a record field, or the newline
  at the end of the newest line.
- A live process and a reopened one could answer differently.
- Whole records that a reader couldn't use, from an unlisted source or with
  another value type, held back later results in a ledger with no damage. 0.2.1
  did not do this.
- With a damaged line, the time to resolve grew with the square of the ledger.

**Now one rule: only a line that doesn't parse as a JSON object is damage.** It
is skipped and only its place is kept.

- In `evidence.jsonl`, results recorded before the first damaged line decide as
  before. Results recorded after it decide nothing, and nothing is scored `MISS`
  for being absent.
- In `outcomes.jsonl`, after a damaged line no forecast gets a new `HIT` or
  `MISS`. Before, a lost verdict could be decided again the other way, a sealed
  `MISS` turning into a `HIT`; 0.2.1 does that too.
- Every line that parses is treated as in 0.2.1. So are lines with `NaN` or
  `Infinity`, which 0.1.2 could write: they are counted and skipped, and aren't
  damage.
- A last line that holds a whole record but no newline is kept and given one,
  instead of being truncated as a torn tail.
- A deeply nested line is counted as damage. It raised `RecursionError`.

**What it gives up.** Nothing recorded after a damaged line reaches a verdict,
for forecasts about any subject and for forecasts made later. Resending
the result no longer helps, and neither do sequence numbers. Start a new ledger
in a new directory.

**What it doesn't see.** This is wider than in 0.2.2. **Damage that still parses
as a JSON object isn't noticed**, even where no capture could have written the
line, such as one with a field renamed. Neither are removed or moved lines, a cut
or zeros that take whole lines at the end, or a damaged forecast line. Each of
these can change an answer. The guide lists them. The ledgers carry no
checksums.

On 500 random ledgers without damage, in which no writer died just before a
newline, the answers match 0.2.1. There is no format change and no new public
method. The core no longer imports `re` or `difflib`. The `damaged_lines` list
that 0.2.2 put on `Ledger` is replaced by `first_damaged`, a record count.

This is the first release under the Apache License 2.0; `LICENSE` and `NOTICE`
come with it.

The suite grows from 274 tests to 307. Tests that expected a resent result, or a
line about another subject, to clear damage now expect it to hold.
## License — Apache 2.0

Hanish had no license file. It is now under the Apache License 2.0, with the
full text in `LICENSE`. No code changes.

## Correction to 0.2.2 — safer answers from a damaged ledger

The heading below says more than 0.2.2 does. A damaged line that is still a
valid record can still change an answer, as its own "What it can't see" says.
No code changes.

## 0.2.2 — damage can't change an answer

**Fixed.** Hanish skips a damaged line in `evidence.jsonl`, as it should. But
what came after the line was then read as if the line had never been there:

- The retry behind a damaged first result decided. A `MISS` became a `HIT`, or
  the other way round. That could also happen to a settled forecast when its
  outcome's line was damaged too.
- A seal turned a damaged result into absence, and so into a `MISS`, when the
  result carried no `source_seq` or came from another source than the seal.

Now a damaged line that may have held a result for a forecast holds back every
result captured after it, and no seal turns it into absence. If the source sends
the lost result again, that one decides. If it doesn't, the forecast closes as
`UNRESOLVABLE`.

A damaged line holds nothing back when it clearly was a seal, or about another
subject or observable. The names in the line are read for that, never its value.
Numbered results from an observable's only source also still decide when no
number before them is missing.

**What it can't see.** A line whose bytes changed and that is still a valid
record looks like any other record. The ledgers carry no checksums.

Nothing changes for a ledger without damage, for settled outcomes whose line is
whole, or for the files on disk. The core now also imports `re` and `difflib`
from the standard library, and the test that lists its imports names them.

The suite grows from 259 tests to 274. Nine of the fifteen new ones fail on 0.2.1.

## 0.2.1 — the gates bite

The runtime is unchanged. No record, ledger, scoring rule or public API moves,
and the only edit under `hanish/` is one docstring. What changes is how much
three gates actually check. The suite grows from 207 tests to 259, and each new
check was first shown to fail on the case it exists to catch.

**Domain blindness (G5).** The gate passed on 0.2.0 while reading much less
than it claimed. It now walks every `.py` under `hanish/`, including nested
folders, `__init__.py` files and new top-level modules, and it fails on any
file that is neither placed in the core lattice nor registered as host-side.
Native modules, loose bytecode and symlinked modules in the core, which the
gate cannot read, fail too, and so does a missing package. Each file is read
the way the interpreter reads it, coding cookie included, and file suffixes are
matched without regard to case.

A domain noun now fails the gate inside a snake_case or camelCase name, in the
plural, after a `#` inside a string, and in a file or directory name. Every
spelling of a name is checked: as written, after NFKC normalization, and split
at camelCase and acronym boundaries. Relative imports, including the forms that
name no module, are now checked against zero-dep, the adapter rule and the
lattice.

A tripwire catches the plain ways to import without an import statement:
`__import__`, `exec`, `eval`, `compile`, `__builtins__`, and a payload kept in a
docstring and read back through `__doc__`. The bite tests run the gate's own
functions over small fake packages, so a bite test cannot drift from the gate.
`hanish/receipts.py` is registered host-side, because it names git objects and
only adapters and tests import it, and its docstring now says so.

**Once-only (G3) without an install.** The concurrency gate starts its probe as
a child process, and pytest's `pythonpath` setting reaches only the parent. The
child could import `hanish` only through an install, which CI always has, so
the gap never showed there. The test now puts the checkout first on the child's
`PYTHONPATH`, as the replay gate (G7) already did, and the whole suite runs from
a plain checkout with only pytest installed.

**Probe provenance (G3, G7).** A `hanish/` folder inside `tests/`, or a `.pth`
file that prepends to `sys.path`, could put another copy of the package ahead of
the checkout while both gates stayed green. Each probe now reports which
`hanish` it imported, and each gate fails unless it is the checkout's own. Each
gate has a bite test that plants a working copy beside its probe and expects the
gate's own check to reject it.

**Known limits.** These checks are tripwires, not sandboxes. G5 does not see a
name assembled at run time, such as `"__imp" + "ort__"`, or an inflection such
as `cooked`. Core code that copies `.__doc__`, as a hand-written decorator does,
now fails G5, and no core file does that today. A source file with an unknown
coding cookie makes G5 raise, just as the interpreter refuses to import it. A
symlink under `adapters/` is no longer flagged, while a core import of host-side
code is still caught by name. The provenance check works at package level, so a
copy that forges `__file__`, or a single planted submodule, is not covered, and
G3's bite test would not notice if that gate stopped calling its own check.

Gates G1 through G9, the demo and the research-integrity check pass on the
release tree. The full suite passes on Python 3.11, 3.12, 3.13 and 3.14 without
an install, and on Linux.

## 0.2.0 — the instrument becomes a host

Hanish closes the trust gaps found by the v7 adjudication without beginning
the Moneta + Octavius + Hanish temporal ablation. GitHub Actions is now a real
Host 0: it authors an operational forecast before evidence, records five
independently identified test/build legs, aggregates them at commit level,
seals completeness, and exports a replay-verified candidate receipt. The
forecast is deliberately `EXPOSED` and never calibration data.

**Provenance and exposure.** The documentation retracts the historical claim
of autonomous CI capture, and the unavailable `flight-past` runtime is not
reconstructed. A canonical, append-only exclusion record removes
`f_c57a1c3bc61f` from the published calibration corpus. Schema-v2 forecasts
derive `BLIND` only from complete, disjoint identities plus a named separation
control and host attestation; uncertainty defaults to `EXPOSED`. Digest-bound
amendments can only move `BLIND -> EXPOSED`, and replay folds that change
monotonically.

**Determinism and bounded work.** Fixed mixed-version ledgers replay to one
pinned semantic digest under distinct hash seeds. Evidence capture performs
one cold scan and then synchronizes only the appended byte tail. Resolution
uses key-local cursors and a deterministic dirty queue, preserving late
registration of pre-authored forecasts without rescanning settled history.
Concurrent outcome writes use the same monotone transition rules as replay.

**Receipts and hostility.** Promoted experiment receipts bind every payload to
a non-circular SHA-256 manifest and are semantically replayed from a temporary
copy. CI rejects any edit, move, or deletion beneath `experiments/receipts/`
and permits the calibration-exclusion ledger to change only by complete valid
appends. Host Ω and `CIAdapter` run through the same adversarial conformance
contract. G9 now includes a real source-and-wheel package build.

Legacy schema-v1 records remain readable. Legacy and first-run worlds that
cannot be reconstructed are honestly `IDENTIFIABLE`, not `REPLAYABLE`. The
runtime core remains domain-blind, standard-library-only, append-only,
fail-open outward, and fail-closed inward.

## 0.1.2 — the waves

Two harness wave records land. No package change: `hanish/` is untouched and
the 41 tests are exactly what 0.1.1 shipped. What grew is the evidence layer —
the harness pointed at other repos, and at the external verdict, and both times
it found the system's own docs were less honest than the system's claims.

### The memory wave — `harness/waves/memory-scan.md` (commit `ae42274`)

The first wave aimed at the fleet: SYNAPSE, Moneta, Octavius, Harlo, SALUS,
cognitive-substrate. Six scouted, six adversarially challenged, **eight
mechanisms survived** into a scaffold. The deepest is the hash-chain root
commitment — a same-length byte flip that still parses as JSON is read as truth
today, the third damage class the ledger cannot see. It sequences behind a
seed-variance determinism gate (`tests/test_replay_determinism.py`), which
converts "deterministic replay" from assertion into proof and becomes the guard
every later change ships behind. The wave recorded its own damage with the same
honesty: run 1 lost five challenges plus the plan to an API 429 and was resumed
13/13; a classifier warning on the SYNAPSE scout was re-checked and the
surviving transfers re-verified per-file.

### The v7 adjudication — `harness/waves/verdict-adjudication.md` +
`adjudication-wave.js` (commit `2cec768`)

An external evaluator scored HANISH 8.5/10 on the V0.0–V0.1 foundation and
~3/10 on the full v7 program. The wave neither defended the repo nor accepted
the verdict — it adjudicated: 9 agents (4 scouts, 4 challengers, 1
synthesizer), every claim checked against the code with file:line, **9 of 12
survived**. The strongest findings were the ones the verdict missed:

- **The docs asserted a proof that never happened.** HARNESS.md and the digest
  both claim a CI result was captured; the evidence record carries a fabricated
  `run_id` ("flight-past"). Absence laundered into an assertion, by the
  system's own documentation.
- **The first self-forecast is not BLIND.** The instrument's only calibration
  sample was authored by the identity that directed the flight — and is already
  scored calibration-eligible HIT. Exposure integrity is a live defect, not a
  policy question.

Build order: **R2** (doc-honesty) and **R3** (exposure amendment) land **NOW**;
**R4–R8** (committed receipts, cold-capture watermark, the L7 hazard folded
into P6, WorldManifest-or-downgrade, the merged CI-host item with sequence
authority) land **NEXT**; all behind the determinism gate. The triad stays
deliberately not next until the instrument is trustworthy.

This entry exists because a landing without a changelog line is a landing that
did not happen. The waves landed; this is the formal record.

## 0.1.1 — the guardian verdict

The guardian attacked the v0.1.0 diff and found the laws were broken. Three
P0s, three mediums, four lows — all verified with live probes, all closed
here, each with a regression test in `tests/test_guardian.py`. The gates
were green and the laws were still broken; the gates are now wrong.

**P0-1 — a damaged record never bricks a rebuild.** `_rebuild` decoded each
ledger record bare. A record that parsed as JSON but failed its decoder
(missing fields, garbage enums) raised out of `Substrate.__init__`, and one
hostile record bricked every future reopen. Decoders are now guarded: a
record this build cannot interpret is corruption — skipped, counted
(`corrupted`), never a brick. G4's loud failure for a *newer* schema version
is preserved.

**P0-2 — a poison observation cannot deny resolution.** `accepts()` and the
`arrived_at`/`horizon` comparison sat outside the per-observation guard. One
garbage `validity` or `arrived_at` aborted the whole `process()` pass — and,
because the poison persists, every later pass too: a permanent, invisible
denial of resolution. They are now inside the guard, counted once
(`invalid_compare`), and the pass keeps draining.

**P0-3 — completeness is scoped to the observable's channel.** A seal used
to complete any stream whose epoch matched the forecast's subject. A seal
from a source that never emits the forecast's observable could turn absence
into MISS. `ObservableSpec` now declares which `sources` emit it; a seal
from any other source says nothing and absence stays UNRESOLVABLE.

**M-1** repair's read+truncate now runs under the append lock, so a
concurrent writer's record can never be eaten by a stale truncate. The
stress test that proved it found the lock protocol itself broken: the
contention probe (`_lock.__enter__` reading byte 0 to seed the byte the
runtime needs) collided with Windows' mandatory byte-range lock — while a
holder owns byte 0, every other handle that *reads* it raises
PermissionError instead of waiting. The probe now uses `getsize` (directory
metadata, region-free) and the seed write lands at EOF (append mode), so
contenders only ever wait on the lock itself.
**M-2** forecasts and outcomes are now `_v`-tagged and version-gated like
evidence — a future writer on any ledger fails loud. **M-3** an
UNRESOLVABLE closure is housekeeping, not a verdict: valid in-time evidence
may reopen it; a settled RESOLVED never changes. **L-1** `status(at)` no
longer raises on a malformed clock. **L-2** a whitespace torn tail is
truncated and counted like any other. **L-4** dead code (`locked()`,
`read()`) removed.

### Law status

The eight laws stand again. The guardian verified the soundness of
cross-process dedup, tail accounting, and domain-blindness while it was
here. The digest's "eight laws standing (guardian audit pending)" was
premature — it is amended in `harness/digest.md`.

## 0.1.0 — the lattice

The refactor target from HARNESS.md. The core becomes an explicit lattice,
oldest to newest, with no upward import edges:

    time ← past ← future ← present ← adapters

**Split.** The monolith becomes four layers. `time` knows only now/parse.
`past` owns the append-only ledgers and the event vocabulary. `future` owns
forecasts, resolution specs, and scoring — pure declaration, no I/O. `present`
composes both into the substrate. Adapters translate; nothing in the core
imports an adapter.

**Damage tolerance (G2).** The ledger distinguishes a torn tail from mid-file
corruption. A torn tail is a write that died before its newline: truncated
away and counted (`tail_loss`). A bad interior line is skipped and counted
(`corrupted`) — never fabricated, never a launder into a verdict. Both are
surfaced by `status()`; neither bricks a reopen. The integrity pass runs once,
at construction (`repair()`); replay (`raw()`) is read-only and never
re-counts.

**Cross-process once-only (G3).** Dedup decides under the append lock against
the file, so two hosts ingesting the same envelope cannot both win.

**Schema versioning (G4).** Records carry `_v`. Untagged records read as v1; a
record from a NEWER writer fails loud rather than being silently misread.

**Never-raise (G1).** `process()` and `capture()` are guaranteed not to raise
into the host. Malformed evidence is counted (`invalid_compare`,
`process_errors`) and surfaced, never thrown and never scored.

**The harness begins.** A 20-role hardening team runs on the substrate itself
(`harness/`), including the first self-forecast authored against the harness
commit. The digest (`harness/digest.md`) is the loop's handoff: you wake up to
a digest, not to a process.

### Gates landed

| gate | name | check |
|---|---|---|
| G1 | never-raise | `pytest -q tests/test_outward.py` |
| G2 | tail-toler | `pytest -q tests/test_tail.py` |
| G3 | once-only | `pytest -q tests/test_concurrency.py` |
| G4 | schema | `pytest -q tests/test_schema.py` |
| G5 | lattice | `pytest -q tests/test_domain_blindness.py` |
| G6/G7 | scoreable + replay | full suite + ruff + demo green |

## 0.0.0 — the seed (pre-release)

V0.0.0 was never published. The package grew through three commits under the
name `temporal_substrate`, then renamed to `hanish`: package layout, the
20-test guarantee suite (`tests/test_v00.py`), CI wiring, and a first design
that treated the whole system as a type system for time. The 20 tests survive
unchanged into 0.1.0 — replay-identical is a gate, not a coincidence.
