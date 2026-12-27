# Full guide

[Back to the README](../README.md)

The complete reference. The README is the short version.

---

## HANISH

### A scoreboard for the future — written in stone, tuned by the present.

Hanish is a tiny piece of software that **writes predictions down, watches
what actually happens, and keeps score**. It never lets a broken recording or
a missing answer turn into a lie.

Think of it as the smallest notebook that can't cheat itself.

```bash
python3 -m pytest tests/ -q      # v0.1.2 baseline: 41; the current suite must pass
python3 demo.py                  # three end-to-end scenarios, one read
```

Neither command needs Hanish installed. The tests need only `pytest`, and the
package itself needs nothing beyond the standard library of Python 3.11 or
newer.

---

## Plain English, no jargon

You're building something that depends on things *happening later*: a build
passing, a delivery arriving, a model being right.

So you **write the expectation down first**:

> *"The required checks on this commit will pass." — 70%*

Then the world runs. When the result arrives, Hanish **matches it against the
expectation** and writes the verdict next to it, hit or miss.

Then it does the one thing almost nobody does: **it keeps every piece of paper
forever, and it admits when it couldn't find one.** A missing answer is called
`UNRESOLVABLE`, and it is never quietly marked as a miss. That distinction is
the whole point, and the rest of this page is about keeping it.

**For the artist's eye:** think of Hanish as a *cognitive darkroom*. The ledger
is the negative: append-only, light-tight and never retouched.

`BLIND` versus `EXPOSED` isn't a metaphor; it *is* photography. `BLIND`
requires complete, disjoint accounts of who saw the forecast and who could
move its target, plus a named separation control and host attestation.
Missing or uncertain proof defaults to `EXPOSED`. An exposed image may be
interesting, but it cannot count as calibration.

---

## The shape of the system

The core is one lattice, ordered from oldest to newest, and **no layer looks
up**. The past can feed the future's vocabulary, and the present composes
them. A lower layer never reaches for a higher one.

```mermaid
flowchart LR
    subgraph CORE["core — standard library only, domain-blind"]
        T["time<br/>now · parse"] --> P["past<br/>ledgers · events"]
        P --> F["future<br/>claims · scoring"]
        F --> Pr["present<br/>the substrate"]
    end
    subgraph HOST["host side — may speak a host's language"]
        R["receipts.py<br/>hashed<br/>manifests"] --> AD["adapters<br/>ci · ci_cli ·<br/>ci_receipt ·<br/>omega"]
    end
    CORE --> AD
```

The `time` layer knows one thing, which is what *now* is. `past` holds what
happened, `future` holds what we claim, and `present` is the machine that does
the math.

Everything that knows about a particular host sits outside the core. The
adapters translate GitHub Actions (Host 0) and a deliberately hostile test host
(Host Ω). `receipts.py` binds a receipt's payload bytes into a hashed manifest
and applies the append-only calibration-exclusion policy. The core never
imports any of them, and the domain-blindness gate (G5) checks that on every
run.

## The loop — one forecast at a time

```mermaid
sequenceDiagram
    participant Host as the host system
    participant S as HANISH
    Host->>S: author(forecast) — "required checks pass" @ 70%
    Host->>S: capture(observation) — each result as it arrives
    Host->>S: process() — at a query, a flush or a finalizer
    Note over Host,S: the first valid terminal observation decides
    S->>Host: outcome — RESOLVED as HIT or MISS, or UNRESOLVABLE
    Note over Host,S: every outcome is appended<br/>a RESOLVED one carries its Brier score
```

Nothing runs on a timer. **Resolution happens when someone asks**: the host
calls `process()` at a query, a flush or a finalizer. If the system sits idle
for three weeks, nothing rots, and the next call drains the queue.

An `UNRESOLVABLE` closure is housekeeping rather than a verdict, so valid
in-time evidence that arrives later can still reopen it. A settled `RESOLVED`
outcome never changes.

## The two directions, and why they must never swap

Confusing these two is how prediction systems rot.

```mermaid
flowchart TD
    subgraph OUTWARD["OUTWARD — the substrate never raises into its host"]
        A["malformed<br/>evidence<br/>arrives"] --> B["it is counted,<br/>never thrown"]
        B --> C["losing an<br/>observation is<br/>OK, breaking<br/>a build is not"]
    end
    subgraph INWARD["INWARD — fail closed"]
        D["the horizon<br/>passes with no<br/>matching<br/>observation"] --> E{"sealed<br/>complete, on<br/>a channel<br/>that promises<br/>a value?"}
        E -->|no| U["UNRESOLVABLE,<br/>never MISS"]
        E -->|yes| M["MISS, because<br/>absence is<br/>now evidence"]
    end
```

The **completeness seal** is what makes the inward direction real. At a
natural boundary the host says *"this stream is finished, with exactly N
records."* Combined with a per-source sequence number, that makes a gap
detectable.

Even a seal is not always enough. Absence counts as a `MISS` only on a channel
that promises a value; on a sporadic channel it stays `UNRESOLVABLE`. Without a
seal, absence proves nothing, and Hanish says exactly that.

## The ledger — nothing is ever lost, nothing is ever faked

Each ledger holds one record per line. Records are appended with `fsync` and
are never edited or deleted. Everything else in the system is **derived** from
three files, the forecasts, evidence and outcomes ledgers, so a restart is
free: reopen and rebuild.

Damage is tolerated, counted and surfaced, and it never bricks a reopen.

```mermaid
flowchart LR
    L["the ledger"] --> Q{"how did a<br/>line die?"}
    Q -->|write cut mid-append| T["torn tail →<br/>truncated away<br/>tail_loss<br/>counted"]
    Q -->|damaged line| C["corruption →<br/>skipped<br/>corrupted<br/>counted"]
    Q -->|record from a<br/>newer schema| V["fails loud<br/>never misread"]
    T --> S["the ledger<br/>stays open"]
    C --> S
```

A torn tail is a crash that cut a write in half, which is a physical accident.
The system counts it and keeps going. A last line that holds a whole record and
only lacks its newline is not torn: it gets the newline and is read.

**Damage means a line that doesn't parse as a JSON object.** It is skipped and
counted, and nothing is read from it. A line with `NaN` or `Infinity`, which
0.1.2 could write, is skipped and counted too, but it isn't damage. A damaged
line could have held anything, so:

| Damaged ledger | What no longer happens |
| --- | --- |
| `evidence.jsonl` | Results recorded after the first damaged line decide nothing. Results recorded before it still decide. No forecast is scored `MISS` because nothing arrived. |
| `outcomes.jsonl` | No forecast gets a new verdict, `HIT` or `MISS`. The lost line may have been its verdict. |

Forecasts left open close as `UNRESOLVABLE` after their horizon. Outcomes that
can still be read stay as they are. Sending a result again doesn't clear this,
and neither do sequence numbers.

**This lasts for the life of the ledger, new forecasts included.** A capture may
carry any arrival time, so a line's place can't show which forecasts its result
could have answered. Start a new ledger in a new directory for new forecasts,
and keep the old one as it is: taking the damaged line out would let a later
result pass as the first.

**What isn't noticed.** The ledgers carry no checksums, so these can change an
answer with nothing held back:

- **Damage that still parses as a JSON object**, such as a changed value or
  name. The line is read as 0.2.1 reads it. A record this reader can't use is
  counted in `corrupted` and skipped, and later results still decide. If the
  lost record had a sequence number, its gap keeps a sealed stream from scoring
  a `MISS`. Without one, nothing shows that it is gone.
- **Lines that are removed or moved.**
- **Zeros or a cut at the end that take whole lines.** At most they are counted
  once, as one torn tail or one damaged line, however many lines are gone. A cut
  between two lines isn't counted at all.
- **A last line damaged both in its record and at its newline**, which also looks
  like a torn tail.
- **A damaged forecast line.** Nothing is held back. A lost amendment leaves the
  forecast `BLIND`. A lost forecast can be authored again with another rule, and
  an outcome recorded for the old one then shows under the new one.

Records also carry a schema version. A record written by a *newer* Hanish fails
loudly instead of being silently misread by an older one.

## The identities — don't collapse them

Collapsing any two of these corrupts calibration.

| identity | answers | example |
|---|---|---|
| `source_ref` | who emitted it | `github-actions:JosephOIbrahim/Hanish` |
| `event_id` | which emission is this | `run-481:attempt-2:leg-python-3.13` |
| `subject_ref` | what it's about | `git:abc123` |
| `epoch_ref` | which bounded stream emitted it | repository + workflow + run + attempt |
| `world_ref` | what was known when authored | `world:sha256:<64 hex>` |

Two CI attempts on one commit are **two events about one subject**, not
duplicates. Only the first *valid* one scores. Retrying until green is the
largest calibration-laundering vector there is, so Hanish records the retry
and does not let it rescore.

## The eight laws

A change that survives the harness answers to all eight:

1. **never-raise** — the substrate never throws into its host
2. **fail-closed** — incomplete evidence is `UNRESOLVABLE`, never `MISS`
3. **append-only** — a correction is a new record, never an edit
4. **domain-blind** — the core imports nothing from adapters
5. **adjudication precedes evidence** — the resolution spec is written first
6. **zero-dep** — no runtime dependencies, nothing to rot
7. **first-valid-terminal** — the first valid result decides
8. **exposure** — `EXPOSED` is never calibration data

## Health — three numbers

Separating these tells a real failure from a confusing one.

- **closure_rate** — did the bookkeeping actually finish?
- **scoreable_rate** — did we *learn* anything?
- **capture integrity** — did the evidence arrive intact? `status()` reports
  what was accepted, duplicated and dropped, how many epochs are sealed, and
  the conflict, tail-loss and corruption counts.

## The frontier

Historical correction: the 20-role harness was a design and operator-driven
session, not an autonomous second host. Its first self-forecast,
`f_c57a1c3bc61f`, was labelled `BLIND` even though its author directed work
capable of moving the target gates. The evidence used a synthetic
`run_id="flight-past"`, and CI did not capture it autonomously.

The gitignored raw root is unavailable, so Hanish does not invent its bytes,
timestamps, or a receipt. The append-only policy record in
`experiments/calibration-exclusions.jsonl` excludes it. The published
calibration corpus therefore contains zero eligible samples.

V0.2 turned the CI-compatible adapter into a real Host 0 path, and it publishes
verified, immutable receipts for authoritative runs. Its operational forecast
is deliberately `EXPOSED`: the first receipt proves capture and completeness,
not calibration.

## Deliberately absent

These are not oversights. Each one belongs to a later version, and adding it
now would freeze a design that nothing has run against yet.

`decay` · `calibration buckets` · `Brier aggregation` · `tiers` · `promotion` ·
`drift` · `model calls` · `distributed transport in the core` ·
`InterventionEvent` · USD

The prospective component formerly called **Prospect** is now **Hanish**.
Historical wave prompts retain the former name as quoted provenance. The
Moneta + Octavius + Hanish temporal ablation has not started.

## SYNAPSE integration

SYNAPSE v5.67.2 uses Hanish for an optional observational memory LOOP. The
[integration record](synapse-loop.md) documents the qualified sources,
forecast/evidence contract and host-owned adapter. This does not start the
separate temporal ablation or establish predictive calibration.

## Next

- **V0.1** — done: the lattice, damage tolerance, cross-process once-only,
  schema versioning, never-raise.
- **V0.2** — trustworthy exposure, deterministic replay, bounded capture,
  autonomous Host 0, immutable receipts, and Host Ω adversarial conformance.
  **Hard gate: V0.3 cannot begin until every V0.2 gate is green.**
- **V0.3** — model-authored forecasts, sealed `BLIND` by construction. First
  publishable result.

---

[CHANGELOG](../CHANGELOG.md) · [harness](../harness) · v0.1.2 baseline: 41 tests;
run the current gates for the live count
