"""The PRESENT. The substrate.

It knows there are named observables, claims about them, an append-only
evidence history, and outcomes. It knows nothing else -- not what any name
means, not what units anything is in, not what actions exist, not whether
anything is good.

Two failure directions, and they point opposite ways:

    OUTWARD   the substrate may never raise into its host.
              Losing an observation is acceptable. Breaking a build is not.
    INWARD    incomplete evidence may never become knowledge.
              A missing observation is UNRESOLVABLE, never MISS.

No scheduler on the epistemic path: resolution happens when someone asks.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterator
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path

from ..future.claims import (
    Adjudication,
    Exposure,
    ExposureAmendment,
    Forecast,
    ObservableSpec,
    exposure_amendment_from_dict,
    forecast_from_dict,
    validate_world_contract,
)
from ..future.scoring import brier, compare
from ..past.events import (
    CompletenessSeal,
    ObservationEvent,
    Outcome,
    Terminal,
    Verdict,
    observation_from_dict,
    outcome_from_dict,
    seal_from_dict,
)
from ..past.ledger import LEDGER_SCHEMA, AtomicAppendResult, Ledger, LedgerSyncResult, to_json
from ..time import now, parse

_SCHEMA_V2 = 2
_FORECAST_KIND = "forecast"
_AMENDMENT_KIND = "exposure_amendment"
_OUTCOME_KIND = "outcome"
_MAX_SOURCE_SEQ = 1_000_000
_VALUE_TYPES = {
    "bool": bool,
    "int": int,
    "float": float,
    "str": str,
}



def _quoted(name: str) -> bytes:
    """A name as it stands in a ledger line."""
    return json.dumps(name).encode()


def _named(line: bytes, field: str) -> set[bytes]:
    """The strings a line, damaged or not, gives for ``field``."""
    return set(re.findall(rb'"%s"\s*:\s*("(?:[^"\\]|\\.)*")' % field.encode(), line))


def _is_copy_of(line: bytes, event: ObservationEvent) -> bool:
    return _quoted(event.event_id) in _named(line, "event_id") and _quoted(
        event.source_ref
    ) in _named(line, "source_ref")


def _names_another(line: bytes, field: str, name: str, known: set[bytes], whole: bool) -> bool:
    """True when the line's ``field`` is surely another name than ``name``.

    In a damaged line the name itself may be damaged. One that nothing else
    carries and that still looks like ``name`` may have been ``name``.
    """
    ours = _quoted(name)
    found = _named(line, field)
    if not found or ours in found:
        return False
    return whole or all(
        other in known or SequenceMatcher(None, other, ours, autojunk=False).ratio() <= 0.5
        for other in found
    )


class Substrate:
    """File-backed, derived state. Everything is derived from the three
    ledgers, so restart is free: reopen and rebuild."""

    def __init__(self, root: str | Path, observables: dict[str, ObservableSpec] | None = None):
        self.root = Path(root)
        self.forecasts_l = Ledger(self.root / "forecasts.jsonl")
        self.evidence_l = Ledger(self.root / "evidence.jsonl")
        self.outcomes_l = Ledger(self.root / "outcomes.jsonl")

        self.observables: dict[str, ObservableSpec] = dict(observables or {})

        # Derived state. All of it rebuilt from the ledgers on construction.
        self.forecasts: dict[str, Forecast] = {}
        self.index: dict[tuple, list[str]] = {}      # (subject, observable) -> [forecast_id]
        self.outcomes: dict[str, Outcome] = {}
        self.amendments: list[ExposureAmendment] = []
        self._forecast_versions: dict[str, int] = {}
        self._forecast_digests: dict[str, str] = {}
        self._base_exposure: dict[str, Exposure] = {}
        self._effective_exposure: dict[str, Exposure] = {}
        self._exposure_quarantined: set[str] = set()
        self._seen: set[tuple] = set()               # (source_ref, event_id)
        self._observations: list[ObservationEvent] = []
        self._observation_payloads: dict[tuple, dict] = {}
        self._observations_by_key: dict[tuple, list[ObservationEvent]] = {}
        self._subjects: set[bytes] = set()           # every subject a whole record names
        self._evidence_count = 0                     # evidence records read so far
        self._position: dict[tuple, int] = {}        # dedup key -> its place among them
        self._unusable_evidence: list[tuple] = []    # (place, line, True): JSON, no valid record
        self._sequence_values: dict[tuple, list[object]] = {}
        self._sequence_invalid: set[tuple] = set()
        self._seals: dict[tuple, CompletenessSeal] = {}   # (source_ref, epoch_ref)
        self._seal_payloads: dict[tuple, dict] = {}
        self._seal_versions: dict[tuple, int] = {}
        self._cursor_by_forecast: dict[str, int] = {}
        self._dirty: dict[str, None] = {}
        self._outcome_records: dict[str, list[dict]] = {}

        # Capture health. Not epistemic -- operational.
        self.dropped = 0
        self.duplicates = 0
        self.identity_conflicts = 0
        self.seal_conflicts = 0
        self.outcome_conflicts = 0
        self.invalid_compare = 0
        self.evidence_comparisons = 0
        self.process_errors = 0
        self._invalid: set[tuple] = set()            # (obs_key, forecast_id)

        for spec in self.observables.values():
            self._validate_observable_spec(spec)
        self._rebuild()

    # -- rebuild ------------------------------------------------------------

    def _clear_derived_state(self) -> None:
        """Discard every value derived from ledger contents.

        Operational host counters such as drops and process errors survive a
        storage-generation change.  Counters and cursors derived from durable
        records are rebuilt with the replacement snapshot so removed history
        cannot remain visible as a ghost.
        """

        self.forecasts.clear()
        self.index.clear()
        self.outcomes.clear()
        self.amendments.clear()
        self._forecast_versions.clear()
        self._forecast_digests.clear()
        self._base_exposure.clear()
        self._effective_exposure.clear()
        self._exposure_quarantined.clear()
        self._seen.clear()
        self._observations.clear()
        self._subjects.clear()
        self._evidence_count = 0
        self._position.clear()
        self._unusable_evidence.clear()
        self._observation_payloads.clear()
        self._observations_by_key.clear()
        self._sequence_values.clear()
        self._sequence_invalid.clear()
        self._seals.clear()
        self._seal_payloads.clear()
        self._seal_versions.clear()
        self._cursor_by_forecast.clear()
        self._dirty.clear()
        self._outcome_records.clear()
        self._invalid.clear()
        self.identity_conflicts = 0
        self.seal_conflicts = 0
        self.outcome_conflicts = 0
        self.invalid_compare = 0
        self.evidence_comparisons = 0

    def _rebuild(self) -> None:
        """Rebuild all derived state from the three ledgers.

        No single damaged record may brick the rebuild -- not a torn tail,
        not an interior corruption, and not a record that parses as JSON
        but is not a valid forecast/observation/seal/outcome. A record this
        build cannot interpret is corruption: skipped and counted
        (corrupted), the same way the ledger counts a bad line, and the
        ledger's own promise stands: 'a damaged byte is not allowed to
        brick a rebuild.'

        The one intentional exception is schema versioning: a record from a
        NEWER writer fails loud (G4), because silently misreading a future
        format is how corruption enters a calibration feed."""
        for ledger in (self.forecasts_l, self.evidence_l, self.outcomes_l):
            ledger.reset_semantic_corruption()
        self._clear_derived_state()
        pending_amendments: list[tuple[ExposureAmendment | None, str | None]] = []
        for record in self.forecasts_l.snapshot():
            version = self._record_version(record, self.forecasts_l)
            if version is None:
                pending_amendments.append((None, record.get("forecast_id")))
                continue
            kind = record.get("_kind")
            payload = _without_envelope(record)
            if version == 1:
                if kind is not None or {
                    "exposure_basis",
                    "world_commitment",
                }.intersection(payload):
                    self.forecasts_l.mark_semantic_corruption()
                    pending_amendments.append((None, payload.get("forecast_id")))
                    continue
                record_kind = _FORECAST_KIND
            else:
                record_kind = kind
            if record_kind == _FORECAST_KIND:
                try:
                    forecast = forecast_from_dict(payload, schema_version=version)
                except (KeyError, TypeError, ValueError):
                    self.forecasts_l.mark_semantic_corruption()
                    pending_amendments.append((None, payload.get("forecast_id")))
                    continue
                if forecast.forecast_id in self.forecasts:
                    # Forecast identity is first-write authoritative.  A
                    # conflicting later declaration makes the identity unsafe
                    # for calibration but never replaces history.
                    self.forecasts_l.mark_semantic_corruption()
                    self._quarantine_exposure(forecast.forecast_id)
                    continue
                if (
                    version == _SCHEMA_V2
                    and forecast.exposure is Exposure.BLIND
                    and forecast.structural_exposure is not Exposure.BLIND
                ):
                    self.forecasts_l.mark_semantic_corruption()
                    self._exposure_quarantined.add(forecast.forecast_id)
                self._register(
                    forecast,
                    version=version,
                    digest=_canonical_record_digest(record),
                )
            elif version == _SCHEMA_V2 and record_kind == _AMENDMENT_KIND:
                target_hint = payload.get("forecast_id")
                try:
                    amendment = exposure_amendment_from_dict(payload)
                except (KeyError, TypeError, ValueError):
                    self.forecasts_l.mark_semantic_corruption()
                    pending_amendments.append((None, target_hint))
                    continue
                pending_amendments.append((amendment, amendment.forecast_id))
            else:
                self.forecasts_l.mark_semantic_corruption()
                target_hint = payload.get("forecast_id")
                pending_amendments.append((None, target_hint))

        # A correction can only be interpreted after its target declaration.
        # Folding in a second pass also makes duplicate amendments idempotent.
        for amendment, target_hint in pending_amendments:
            if amendment is None:
                if isinstance(target_hint, str):
                    self._quarantine_exposure(target_hint)
                continue
            self._apply_amendment(amendment, rebuilding=True)

        for record in self.evidence_l.snapshot():
            self._ingest_evidence_record(record, rebuilding=True)

        for record in self.outcomes_l.snapshot():
            self._ingest_outcome_record(record, rebuilding=True)

        # Rebuild cursors only for work that can still change. Settled
        # forecasts are final; unresolved/provisional forecasts replay their
        # key-local history exactly once after reopen.
        for forecast_id, forecast in self.forecasts.items():
            existing = self.outcomes.get(forecast_id)
            if existing is not None and existing.terminal is not Terminal.UNRESOLVABLE:
                key = (forecast.subject_ref, forecast.resolution.observable)
                self._cursor_by_forecast[forecast_id] = len(
                    self._observations_by_key.get(key, ())
                )
                self._dirty.pop(forecast_id, None)

    @staticmethod
    def _record_version(rec: dict, ledger: Ledger) -> int | None:
        """Return a supported record version without mutating its payload."""
        version = rec.get("_v", 1)
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version <= 0
        ):
            ledger.mark_semantic_corruption()
            return None
        if version > _SCHEMA_V2:
            raise ValueError(
                f"ledger written by schema v{version}; this reader "
                f"understands up to v{_SCHEMA_V2}"
            )
        return version

    @staticmethod
    def _validate_observable_spec(spec: ObservableSpec) -> None:
        if not isinstance(spec, ObservableSpec):
            raise TypeError("observable declarations must be ObservableSpec values")
        if not isinstance(spec.name, str) or not spec.name.strip():
            raise ValueError("observable name must be a non-empty string")
        if spec.value_type not in _VALUE_TYPES:
            raise ValueError(f"unsupported observable value type {spec.value_type!r}")
        if not isinstance(spec.sources, tuple):
            raise TypeError("observable sources must be a tuple")
        if (
            any(not isinstance(source, str) or not source.strip() for source in spec.sources)
            or len(set(spec.sources)) != len(spec.sources)
        ):
            raise ValueError("observable sources must be unique non-empty strings")

    @staticmethod
    def _strict_value(value: object, value_type: str) -> bool:
        expected = _VALUE_TYPES.get(value_type)
        if expected is None or type(value) is not expected:
            return False
        return expected is not float or math.isfinite(value)

    @staticmethod
    def _timestamp_is_aware(value: object) -> bool:
        try:
            parsed = parse(value)
        except (TypeError, ValueError):
            return False
        return parsed.tzinfo is not None and parsed.utcoffset() is not None

    def _event_well_formed(self, event: ObservationEvent) -> bool:
        for value in (
            event.source_ref,
            event.event_id,
            event.subject_ref,
            event.observable,
        ):
            if not isinstance(value, str) or not value.strip():
                return False
        spec = self.observables.get(event.observable)
        if spec is None or not self._strict_value(event.value, spec.value_type):
            return False
        if not isinstance(event.metadata, dict):
            return False
        if spec.sources and event.source_ref not in spec.sources:
            return False
        if event.source_seq is not None and (
            type(event.source_seq) is not int
            or event.source_seq < 1
            or event.source_seq > _MAX_SOURCE_SEQ
            or not isinstance(event.epoch_ref, str)
            or not event.epoch_ref.strip()
        ):
            return False
        if event.epoch_ref is not None and (
            not isinstance(event.epoch_ref, str) or not event.epoch_ref.strip()
        ):
            return False
        if not self._timestamp_is_aware(event.arrived_at):
            return False
        if event.emitted_at is not None and not self._timestamp_is_aware(event.emitted_at):
            return False
        return True

    @staticmethod
    def _seal_well_formed(seal: CompletenessSeal) -> bool:
        if type(seal.complete) is not bool:
            return False
        if (
            type(seal.final_source_seq) is not int
            or seal.final_source_seq < 0
            or seal.final_source_seq > _MAX_SOURCE_SEQ
        ):
            return False
        if not Substrate._timestamp_is_aware(seal.sealed_at):
            return False
        return True

    @staticmethod
    def _stream_key(
        source_ref: object,
        epoch_ref: object,
        subject_ref: object,
    ) -> tuple | None:
        if not all(
            isinstance(value, str) and value.strip()
            for value in (source_ref, epoch_ref, subject_ref)
        ):
            return None
        return (source_ref, epoch_ref, subject_ref)

    def _mark_raw_stream_invalid(self, payload: dict) -> None:
        key = self._stream_key(
            payload.get("source_ref"),
            payload.get("epoch_ref"),
            payload.get("subject_ref", payload.get("epoch_ref")),
        )
        if key is not None:
            self._sequence_invalid.add(key)

    def _mark_unusable(self, record: dict) -> None:
        line = json.dumps(record).encode()
        self._unusable_evidence.append((self._evidence_count, line, True))
        self._mark_raw_stream_invalid(record)

    def _ingest_observation(self, event: ObservationEvent, record: dict) -> None:
        existing = self._observation_payloads.get(event.dedup_key)
        if existing is not None:
            if _canonical_json(existing) != _canonical_json(record):
                self.identity_conflicts += 1
                self._mark_raw_stream_invalid(existing)
                self._mark_raw_stream_invalid(record)
            return

        self._seen.add(event.dedup_key)
        self._position[event.dedup_key] = self._evidence_count
        self._observation_payloads[event.dedup_key] = dict(record)
        self._observations.append(event)
        self._subjects.add(_quoted(event.subject_ref))
        key = (event.subject_ref, event.observable)
        self._observations_by_key.setdefault(key, []).append(event)

        stream_key = self._stream_key(event.source_ref, event.epoch_ref, event.subject_ref)
        if stream_key is not None:
            self._sequence_values.setdefault(stream_key, []).append(event.source_seq)

        for forecast_id in self.index.get(key, ()):
            existing_outcome = self.outcomes.get(forecast_id)
            if (
                existing_outcome is None
                or existing_outcome.terminal is Terminal.UNRESOLVABLE
            ):
                self._dirty[forecast_id] = None

    def _ingest_seal(self, seal: CompletenessSeal, record: dict, version: int) -> None:
        key = (seal.source_ref, seal.epoch_ref)
        existing = self._seal_payloads.get(key)
        if existing is not None:
            if _canonical_json(existing) != _canonical_json(record):
                self.seal_conflicts += 1
                self._mark_raw_stream_invalid(existing)
                self._mark_raw_stream_invalid(record)
            return
        self._seals[key] = seal
        self._seal_payloads[key] = dict(record)
        self._seal_versions[key] = version

    def _ingest_evidence_record(self, record: dict, *, rebuilding: bool) -> None:
        self._evidence_count += 1
        version = self._record_version(record, self.evidence_l)
        if version is None:
            self._mark_unusable(record)
            return
        kind = record.get("_kind")
        payload = _without_envelope(record)
        if kind == "observation":
            try:
                event = observation_from_dict(payload)
            except (KeyError, TypeError, ValueError):
                self.evidence_l.mark_semantic_corruption()
                self._mark_unusable(record)
                return
            if not self._event_well_formed(event):
                self.evidence_l.mark_semantic_corruption()
                self._mark_unusable(record)
                return
            before = self.identity_conflicts
            self._ingest_observation(event, record)
            if rebuilding and self.identity_conflicts > before:
                self.evidence_l.mark_semantic_corruption()
            return
        if kind == "seal":
            try:
                seal = seal_from_dict(payload, schema_version=version)
            except (KeyError, TypeError, ValueError):
                self.evidence_l.mark_semantic_corruption()
                self._mark_unusable(record)
                return
            if not self._seal_well_formed(seal):
                self.evidence_l.mark_semantic_corruption()
                self._mark_unusable(record)
                return
            before = self.seal_conflicts
            self._ingest_seal(seal, record, version)
            if rebuilding and self.seal_conflicts > before:
                self.evidence_l.mark_semantic_corruption()
            return
        self.evidence_l.mark_semantic_corruption()
        self._mark_unusable(record)

    def _merge_evidence_tail(self, records: tuple[dict, ...]) -> None:
        for record in records:
            self._ingest_evidence_record(record, rebuilding=False)

    def _sync_evidence_tail(self) -> None:
        self._apply_sync_batch(
            self.evidence_l,
            self.evidence_l.synchronize(),
            self._merge_evidence_tail,
        )

    def _decode_outcome_record(self, record: dict) -> Outcome | None:
        version = self._record_version(record, self.outcomes_l)
        if version is None:
            return None
        kind = record.get("_kind")
        if (version == 1 and kind is not None) or (
            version == _SCHEMA_V2 and kind != _OUTCOME_KIND
        ):
            self.outcomes_l.mark_semantic_corruption()
            return None
        try:
            return outcome_from_dict(_without_envelope(record))
        except (KeyError, TypeError, ValueError):
            self.outcomes_l.mark_semantic_corruption()
            return None

    def _ingest_outcome_record(self, record: dict, *, rebuilding: bool) -> None:
        outcome = self._decode_outcome_record(record)
        if outcome is None:
            return
        if outcome.forecast_id not in self.forecasts:
            self.outcomes_l.mark_semantic_corruption()
            return
        history = self._outcome_records.setdefault(outcome.forecast_id, [])
        canonical = _canonical_json(record)
        if any(_canonical_json(existing) == canonical for existing in history):
            return

        authoritative = self.outcomes.get(outcome.forecast_id)
        allowed = authoritative is None or (
            authoritative.terminal is Terminal.UNRESOLVABLE
            and outcome.terminal is not Terminal.UNRESOLVABLE
        )
        if not allowed:
            self.outcome_conflicts += 1
            if rebuilding:
                self.outcomes_l.mark_semantic_corruption()
            return

        history.append(dict(record))
        self.outcomes[outcome.forecast_id] = self._fold_outcome_exposure(outcome)
        if outcome.terminal is not Terminal.UNRESOLVABLE:
            self._dirty.pop(outcome.forecast_id, None)

    def _merge_outcome_tail(self, records: tuple[dict, ...]) -> None:
        for record in records:
            self._ingest_outcome_record(record, rebuilding=False)

    def _sync_outcome_tail(self) -> None:
        self._apply_sync_batch(
            self.outcomes_l,
            self.outcomes_l.synchronize(),
            self._merge_outcome_tail,
        )

    def _register(self, f: Forecast, *, version: int, digest: str) -> None:
        self.forecasts[f.forecast_id] = f
        self._forecast_versions[f.forecast_id] = version
        self._forecast_digests[f.forecast_id] = digest
        base = f.exposure if version == 1 else f.structural_exposure
        self._base_exposure[f.forecast_id] = base
        self._effective_exposure[f.forecast_id] = (
            Exposure.EXPOSED
            if f.forecast_id in self._exposure_quarantined
            else base
        )
        key = (f.subject_ref, f.resolution.observable)
        self.index.setdefault(key, []).append(f.forecast_id)
        self._subjects.add(_quoted(f.subject_ref))
        self._cursor_by_forecast[f.forecast_id] = 0
        self._dirty[f.forecast_id] = None

    # -- declaration ----------------------------------------------------------

    def declare(self, spec: ObservableSpec) -> None:
        self._validate_observable_spec(spec)
        existing = self.observables.get(spec.name)
        if existing is not None and existing != spec:
            raise ValueError(f"observable namespace collision for {spec.name!r}")
        self.observables[spec.name] = spec

    # -- authoring ------------------------------------------------------------

    def author(self, forecast: Forecast) -> str:
        """Well-formedness gate. A forecast whose condition names an
        observable the host does not declare cannot be authored -- not
        rejected later, not resolved UNRESOLVABLE later. Refused here.

        An unfalsifiable claim is free to produce and therefore worthless."""
        if not isinstance(forecast, Forecast):
            raise TypeError("author() requires a Forecast")
        payload = _tag_v2(forecast, _FORECAST_KIND)
        # Register the value decoded from the exact bytes about to be
        # persisted, never the caller-owned object.  This also validates that
        # every nested value survives canonical serialization.
        detached = forecast_from_dict(
            _without_envelope(payload),
            schema_version=_SCHEMA_V2,
        )
        obs_name = detached.resolution.observable
        if obs_name not in self.observables:
            raise ValueError(
                f"undeclared observable {obs_name!r}: a forecast must name "
                f"something the host actually emits"
            )
        observable = self.observables[obs_name]
        if not self._strict_value(detached.resolution.threshold, observable.value_type):
            raise ValueError(
                f"resolution threshold must have strict type {observable.value_type}"
            )
        if (
            detached.exposure is Exposure.BLIND
            and detached.structural_exposure is not Exposure.BLIND
        ):
            raise ValueError("BLIND forecast requires a complete, disjoint exposure basis")
        validate_world_contract(detached, schema_version=_SCHEMA_V2)
        self._sync_forecast_tail()
        if detached.forecast_id in self.forecasts:
            raise ValueError(f"forecast {detached.forecast_id} already exists")
        result = self.forecasts_l.append_unique(
            payload,
            ("_kind", "forecast_id"),
        )
        self._apply_append_result(
            self.forecasts_l,
            result,
            self._merge_forecast_tail,
        )
        if result.conflict or not result.appended:
            raise ValueError(f"forecast {detached.forecast_id} already exists")
        return detached.forecast_id

    def forecast_digest(self, forecast_id: str) -> str:
        """Canonical digest to which an exposure amendment must bind."""
        self._sync_forecast_tail()
        try:
            return self._forecast_digests[forecast_id]
        except KeyError:
            raise KeyError(f"unknown forecast {forecast_id}") from None

    def effective_exposure(self, forecast_id: str) -> Exposure:
        """Exposure after structural validation and monotone amendments."""
        self._sync_forecast_tail()
        try:
            return self._effective_exposure[forecast_id]
        except KeyError:
            raise KeyError(f"unknown forecast {forecast_id}") from None

    def amend_exposure(self, amendment: ExposureAmendment) -> None:
        """Append a digest-bound BLIND -> EXPOSED correction.

        This is an authoring API, not a host capture path: malformed requests
        raise before anything is appended.  Replaying the same valid
        amendment remains effect-idempotent.
        """
        if not isinstance(amendment, ExposureAmendment):
            raise TypeError("amend_exposure() requires an ExposureAmendment")
        self._sync_forecast_tail()
        payload = _tag_v2(amendment, _AMENDMENT_KIND)
        detached = exposure_amendment_from_dict(_without_envelope(payload))
        error = self._amendment_error(detached)
        if error is not None:
            raise ValueError(error)
        result = self.forecasts_l.compare_and_append(
            payload,
            ("_kind", "forecast_id", "target_forecast_digest"),
            lambda _existing, _candidate: True,
        )
        # compare_and_append synchronized the complete durable tail under the
        # same lock as its decision.  Merge every discovered record, not just
        # our candidate, so a race cannot disappear until restart.
        self._apply_append_result(
            self.forecasts_l,
            result,
            self._merge_forecast_tail,
        )
        if result.conflict:
            raise ValueError("conflicting exposure amendment transition")

    def _amendment_error(self, amendment: ExposureAmendment) -> str | None:
        forecast = self.forecasts.get(amendment.forecast_id)
        if forecast is None:
            return f"unknown forecast {amendment.forecast_id}"
        if self._forecast_digests[amendment.forecast_id] != amendment.target_forecast_digest:
            return "exposure amendment target digest does not match forecast"
        if self._base_exposure[amendment.forecast_id] is not Exposure.BLIND:
            return "exposure amendment target was not structurally BLIND"
        try:
            if parse(amendment.amended_at) < parse(forecast.created_at):
                return "exposure amendment predates its target forecast"
        except (TypeError, ValueError):
            return "exposure amendment timestamp cannot be compared with target"
        return None

    def _apply_amendment(
        self,
        amendment: ExposureAmendment,
        *,
        rebuilding: bool,
    ) -> bool:
        error = self._amendment_error(amendment)
        if error is not None:
            if amendment.forecast_id in self.forecasts:
                self._quarantine_exposure(amendment.forecast_id)
            if rebuilding:
                self.forecasts_l.mark_semantic_corruption()
                return False
            raise ValueError(error)
        if amendment not in self.amendments:
            self.amendments.append(amendment)
        self._effective_exposure[amendment.forecast_id] = Exposure.EXPOSED
        existing = self.outcomes.get(amendment.forecast_id)
        if existing is not None:
            self.outcomes[amendment.forecast_id] = self._fold_outcome_exposure(existing)
        return True

    def _merge_forecast_tail(self, records: tuple[dict, ...]) -> None:
        """Fold forecast-ledger records discovered by an atomic append."""
        pending: list[tuple[ExposureAmendment | None, str | None]] = []
        for record in records:
            version = self._record_version(record, self.forecasts_l)
            if version is None:
                pending.append((None, record.get("forecast_id")))
                continue
            kind = record.get("_kind")
            payload = _without_envelope(record)
            if version == 1:
                if kind is not None or {
                    "exposure_basis",
                    "world_commitment",
                }.intersection(payload):
                    self.forecasts_l.mark_semantic_corruption()
                    pending.append((None, payload.get("forecast_id")))
                    continue
                record_kind = _FORECAST_KIND
            else:
                record_kind = kind

            if record_kind == _FORECAST_KIND:
                try:
                    forecast = forecast_from_dict(payload, schema_version=version)
                except (KeyError, TypeError, ValueError):
                    self.forecasts_l.mark_semantic_corruption()
                    pending.append((None, payload.get("forecast_id")))
                    continue
                digest = _canonical_record_digest(record)
                existing_digest = self._forecast_digests.get(forecast.forecast_id)
                if existing_digest is not None:
                    if existing_digest != digest:
                        self.forecasts_l.mark_semantic_corruption()
                        self._quarantine_exposure(forecast.forecast_id)
                    continue
                if (
                    version == _SCHEMA_V2
                    and forecast.exposure is Exposure.BLIND
                    and forecast.structural_exposure is not Exposure.BLIND
                ):
                    self.forecasts_l.mark_semantic_corruption()
                    self._exposure_quarantined.add(forecast.forecast_id)
                self._register(forecast, version=version, digest=digest)
            elif version == _SCHEMA_V2 and record_kind == _AMENDMENT_KIND:
                target_hint = payload.get("forecast_id")
                try:
                    decoded = exposure_amendment_from_dict(payload)
                except (KeyError, TypeError, ValueError):
                    self.forecasts_l.mark_semantic_corruption()
                    pending.append((None, target_hint))
                    continue
                pending.append((decoded, decoded.forecast_id))
            else:
                self.forecasts_l.mark_semantic_corruption()
                pending.append((None, payload.get("forecast_id")))

        for discovered, target_hint in pending:
            if discovered is None:
                if isinstance(target_hint, str):
                    self._quarantine_exposure(target_hint)
                continue
            self._apply_amendment(discovered, rebuilding=True)

    def _rebuild_after_reset(self, reset_ledger: Ledger) -> None:
        """Replace derived state after one ledger changed generation.

        The resetting ledger already owns a complete in-memory snapshot. Sync
        the other two once, then rebuild from all three snapshots without a
        second disk scan.
        """

        for ledger in (self.forecasts_l, self.evidence_l, self.outcomes_l):
            if ledger is not reset_ledger:
                ledger.synchronize()
        self._rebuild()

    def _apply_sync_batch(
        self,
        ledger: Ledger,
        batch: LedgerSyncResult,
        merge,
    ) -> None:
        if batch.reset:
            self._rebuild_after_reset(ledger)
            return
        merge(batch.records)

    def _apply_append_result(
        self,
        ledger: Ledger,
        result: AtomicAppendResult,
        merge,
    ) -> None:
        self._apply_sync_batch(
            ledger,
            LedgerSyncResult(records=result.records, reset=result.reset),
            merge,
        )

    def _sync_forecast_tail(self) -> None:
        self._apply_sync_batch(
            self.forecasts_l,
            self.forecasts_l.synchronize(),
            self._merge_forecast_tail,
        )

    def _sync_all_tails(self) -> None:
        """Synchronize every ledger once, folding forecasts before decisions."""

        batches = (
            (self.forecasts_l, self.forecasts_l.synchronize(), self._merge_forecast_tail),
            (self.evidence_l, self.evidence_l.synchronize(), self._merge_evidence_tail),
            (self.outcomes_l, self.outcomes_l.synchronize(), self._merge_outcome_tail),
        )
        if any(batch.reset for _ledger, batch, _merge in batches):
            # Every Ledger snapshot is already current at its synchronization
            # boundary; no additional read is necessary.
            self._rebuild()
            return
        for _ledger, batch, merge in batches:
            merge(batch.records)

    def _quarantine_exposure(self, forecast_id: str) -> None:
        self._exposure_quarantined.add(forecast_id)
        if forecast_id in self._effective_exposure:
            self._effective_exposure[forecast_id] = Exposure.EXPOSED
        existing = self.outcomes.get(forecast_id)
        if existing is not None:
            self.outcomes[forecast_id] = self._fold_outcome_exposure(existing)

    # -- capture (host path) --------------------------------------------------

    def capture(self, event: ObservationEvent | CompletenessSeal) -> bool:
        """Called from the host's own path. MUST NOT RAISE.

        Returns True if the record was durably accepted. A False here means
        the substrate lost something and knows it -- which is the only
        acceptable kind of loss.

        Cross-process once-only: when the in-memory dedup set misses (a fresh
        process racing with another), the decision is made under the append
        lock against the file, so two hosts capturing the same envelope
        cannot both win."""
        try:
            if isinstance(event, ObservationEvent):
                payload = _tag(event, "observation")
                detached = observation_from_dict(_without_envelope(payload))
                if not self._event_well_formed(detached):
                    self.dropped += 1
                    return False
                result = self.evidence_l.sync_observation_once(
                    payload, detached.dedup_key
                )
                self._apply_append_result(
                    self.evidence_l,
                    result,
                    self._merge_evidence_tail,
                )
                if result.conflict:
                    self.identity_conflicts += 1
                    self._mark_raw_stream_invalid(payload)
                    if result.winner is not None:
                        self._mark_raw_stream_invalid(result.winner)
                    self.dropped += 1
                    return False
                if not result.appended:
                    self.duplicates += 1
                return True
            elif isinstance(event, CompletenessSeal):
                payload = _tag(event, "seal")
                detached = seal_from_dict(
                    _without_envelope(payload), schema_version=_SCHEMA_V2
                )
                if not self._seal_well_formed(detached):
                    self.dropped += 1
                    return False
                result = self.evidence_l.append_unique(
                    payload, ("_kind", "source_ref", "epoch_ref")
                )
                self._apply_append_result(
                    self.evidence_l,
                    result,
                    self._merge_evidence_tail,
                )
                if result.conflict:
                    self.seal_conflicts += 1
                    self._mark_raw_stream_invalid(payload)
                    if result.winner is not None:
                        self._mark_raw_stream_invalid(result.winner)
                    self.dropped += 1
                    return False
                if not result.appended:
                    self.duplicates += 1
                return True
            self.dropped += 1
            return False
        except Exception:                 # noqa: BLE001 -- deliberate
            self.dropped += 1
            return False

    # -- resolution ------------------------------------------------------------

    def process(self, at: str | None = None) -> list[Outcome]:
        """Drain evidence against the index, then sweep expiry.

        Called at explicit boundaries -- query, flush, a host finalizer.
        Nothing in the system requires a process to be running.

        Guaranteed not to raise. An internal defect is counted in
        process_errors and surfaced by status(), never thrown at the host."""
        at = at or now()
        produced: list[Outcome] = []
        try:
            # A process may have been idle while another host captured or
            # resolved. Synchronize durable tails before making any decision.
            self._sync_all_tails()
            produced += self._resolve_from_evidence()
            produced += self._sweep_expired(at)
        except Exception:                 # noqa: BLE001 -- OUTWARD law
            self.process_errors += 1
        return produced

    def _resolve_from_evidence(self) -> list[Outcome]:
        produced: list[Outcome] = []
        dirty = tuple(self._dirty)
        self._dirty.clear()
        for forecast_id in dirty:
            forecast = self.forecasts.get(forecast_id)
            if forecast is None:
                continue
            existing = self.outcomes.get(forecast_id)
            if existing is not None and existing.terminal is not Terminal.UNRESOLVABLE:
                continue

            key = (forecast.subject_ref, forecast.resolution.observable)
            observations = self._observations_by_key.get(key, ())
            cursor = min(self._cursor_by_forecast.get(forecast_id, 0), len(observations))
            while cursor < len(observations):
                observation = observations[cursor]
                cursor += 1
                self.evidence_comparisons += 1
                try:
                    arrived = parse(observation.arrived_at)
                    if not forecast.resolution.accepts(observation.validity):
                        continue
                    # Law 5 is strict in both directions: the rule and claim
                    # must predate eligible evidence, which must arrive no
                    # later than the predeclared horizon.
                    if not (
                        parse(forecast.created_at)
                        < arrived
                        <= parse(forecast.resolution.horizon)
                    ):
                        continue
                except (TypeError, ValueError, KeyError):
                    if (observation.dedup_key, forecast_id) not in self._invalid:
                        self._invalid.add((observation.dedup_key, forecast_id))
                        self.invalid_compare += 1
                    continue
                if self._damage_may_hide_an_earlier_one(observation):
                    continue
                assert (
                    forecast.resolution.adjudication
                    is Adjudication.FIRST_VALID_TERMINAL
                )
                try:
                    candidate = self._score(forecast, observation)
                except (TypeError, ValueError):
                    if (observation.dedup_key, forecast_id) not in self._invalid:
                        self._invalid.add((observation.dedup_key, forecast_id))
                        self.invalid_compare += 1
                    continue

                authoritative, appended = self._emit(candidate)
                if authoritative is None:
                    break
                if appended:
                    produced.append(authoritative)
                if authoritative.terminal is not Terminal.UNRESOLVABLE:
                    break
            self._cursor_by_forecast[forecast_id] = cursor
        return produced

    def _damaged_results(self, subject_ref: str, observable: str) -> Iterator[tuple[int, bytes]]:
        """(place, line) of each damaged evidence line that may have held a
        result for ``observable`` on ``subject_ref``.

        The line's value is never read. Its names are, only to rule it out: it
        was a seal, or it belongs to another subject or observable.
        """
        lines = [(at, line, False) for at, line in self.evidence_l.damaged_lines]
        for at, line, whole in lines + self._unusable_evidence:
            kinds = _named(line, "_kind")
            if b'"seal"' in kinds and b'"observation"' not in kinds:
                continue
            if _names_another(line, "subject_ref", subject_ref, self._subjects, whole):
                continue
            known = {_quoted(name) for name in self.observables}
            if _names_another(line, "observable", observable, known, whole):
                continue
            yield at, line

    def _damage_may_hide_an_earlier_one(self, observation: ObservationEvent) -> bool:
        """True when a damaged evidence line may have held an earlier result.

        A damaged line is skipped, so the retry behind it would look like the
        first result and decide the forecast the other way. An observation
        captured after such a line decides nothing, and the forecast stays open
        until it closes as UNRESOLVABLE. Two things clear it: it is the damaged
        result, sent again, or its source is the only one and numbers its
        results with none missing before it.
        """
        position = self._position[observation.dedup_key]
        return any(
            at < position and not _is_copy_of(line, observation)
            for at, line in self._damaged_results(observation.subject_ref, observation.observable)
        ) and not self._nothing_missing_before(observation)

    def _damage_may_hide_any(self, f: Forecast) -> bool:
        """True when a damaged evidence line may have held a result for ``f``
        that was not sent again. Then its absence is no evidence."""
        key = (f.subject_ref, f.resolution.observable)
        return any(
            not any(_is_copy_of(line, event) for event in self._observations_by_key.get(key, ()))
            for _, line in self._damaged_results(*key)
        )

    def _nothing_missing_before(self, observation: ObservationEvent) -> bool:
        seq = observation.source_seq
        spec = self.observables.get(observation.observable)
        stream_key = self._stream_key(
            observation.source_ref, observation.epoch_ref, observation.subject_ref
        )
        if seq is None or stream_key is None or spec is None or len(spec.sources) != 1:
            return False
        seen = self._sequence_values[stream_key]
        earlier = {v for v in seen[: seen.index(seq)] if v is not None and v < seq}
        return len(earlier) == seq - 1

    def _score(self, f: Forecast, obs: ObservationEvent) -> Outcome:
        held = compare(obs.value, f.resolution.comparator, f.resolution.threshold)
        y = 1.0 if held else 0.0
        outcome = Outcome(
            forecast_id=f.forecast_id,
            terminal=Terminal.RESOLVED,
            verdict=Verdict.HIT if held else Verdict.MISS,
            observation_key=obs.dedup_key,
            predicted=f.probability,
            observed=obs.value,
            brier=brier(f.probability, y),
            reason="first valid terminal observation",
            # An EXPOSED forecast was visible to something that could move
            # its target. It may be interesting. It is not calibration data.
            calibration_eligible=(
                self._effective_exposure.get(f.forecast_id) is Exposure.BLIND
            ),
        )
        return outcome

    def _sweep_expired(self, at: str) -> list[Outcome]:
        """Housekeeping, not the epistemic path. May lag arbitrarily.

        An UNRESOLVABLE closure is a housekeeping closure, not a verdict:
        valid in-time evidence that arrives later may reopen it (see
        _resolve_from_evidence). A settled RESOLVED can never be changed."""

        produced: list[Outcome] = []
        for fid, f in self.forecasts.items():
            existing = self.outcomes.get(fid)
            if existing is not None and existing.terminal is not Terminal.UNRESOLVABLE:
                continue
            if parse(at) <= parse(f.resolution.horizon):
                continue

            spec = self.observables.get(f.resolution.observable)
            complete = self._stream_complete(f)

            if spec and spec.absence_is_informative() and complete:
                # The channel promised a value, the channel is sealed, and
                # nothing matching arrived. Absence is now evidence.
                candidate = Outcome(
                    forecast_id=fid,
                    terminal=Terminal.RESOLVED,
                    verdict=Verdict.MISS,
                    predicted=f.probability,
                    observed=None,
                    brier=brier(f.probability, 0.0),
                    reason="horizon passed; stream sealed complete; no matching observation",
                    calibration_eligible=(
                        self._effective_exposure.get(f.forecast_id) is Exposure.BLIND
                    ),
                )
            else:
                # We do not know whether it did not happen or whether the
                # channel died. Fail closed.
                candidate = Outcome(
                    forecast_id=fid,
                    terminal=Terminal.UNRESOLVABLE,
                    predicted=f.probability,
                    reason=(
                        "horizon passed; evidence completeness unknown"
                        if not complete else
                        "horizon passed; absence carries no information for this observable"
                    ),
                    calibration_eligible=False,
                )
            # A provisional closure is already the durable statement that
            # completeness is unknown. Repeated sweeps must not append an
            # equivalent provisional record; only newly sufficient evidence
            # may advance it to the one settled outcome.
            if (
                existing is not None
                and candidate.terminal is Terminal.UNRESOLVABLE
            ):
                continue
            authoritative, appended = self._emit(candidate)
            if authoritative is not None and appended:
                produced.append(authoritative)
        return produced

    def _stream_complete(self, f: Forecast) -> bool:
        """A stream is complete only if the observable's OWN channel sealed
        it AND every source_seq from 1..final_source_seq was received.

        A seal names a (source, epoch). A forecast is about an OBSERVABLE,
        and only a seal from a source that actually emits that observable
        can certify the channel's end. A seal from an unrelated source --
        even one that legitimately closed its own stream for this epoch --
        says nothing about this forecast, and must never turn its absence
        into a MISS. A host that declares no sources for an observable
        forfeits absence-as-MISS entirely.

        A drop counter alone is insufficient: it only knows about failures
        it observed."""
        spec = self.observables.get(f.resolution.observable)
        if spec is None or not spec.sources:
            return False                        # channel identity unknown: fail closed
        if self._damage_may_hide_any(f):
            return False                        # a lost line may be the missing result
        allowed = spec.sources
        for (source_ref, epoch_ref), seal in self._seals.items():
            if not seal.complete:
                continue
            if seal.subject_ref != f.subject_ref:
                continue
            if source_ref not in allowed:
                continue                        # not this observable's channel
            if not self._seal_well_formed(seal):
                continue
            try:
                if parse(f.created_at) >= parse(seal.sealed_at):
                    continue                    # completion evidence must follow the claim
            except (TypeError, ValueError):
                continue
            stream_key = (source_ref, epoch_ref, seal.subject_ref)
            if stream_key in self._sequence_invalid:
                continue
            sequence_values = self._sequence_values.get(stream_key, [])
            if any(
                type(value) is not int
                or value < 1
                or value > _MAX_SOURCE_SEQ
                for value in sequence_values
            ):
                continue
            # Set equality alone hides duplicate slots. Exact count and
            # uniqueness are both required before absence may become a MISS.
            if (
                len(sequence_values) == seal.final_source_seq
                and len(set(sequence_values)) == len(sequence_values)
                and set(sequence_values) == set(range(1, seal.final_source_seq + 1))
            ):
                return True
        return False

    @staticmethod
    def _outcome_transition_allowed(
        existing: tuple[dict, ...], candidate: dict
    ) -> bool:
        if not existing:
            return True
        terminals: list[Terminal] = []
        try:
            for record in existing:
                version = record.get("_v", 1)
                kind = record.get("_kind")
                if (
                    isinstance(version, bool)
                    or not isinstance(version, int)
                    or version <= 0
                    or (version == 1 and kind is not None)
                    or (version == _SCHEMA_V2 and kind != _OUTCOME_KIND)
                ):
                    continue
                if version > _SCHEMA_V2:
                    return False
                try:
                    decoded = outcome_from_dict(_without_envelope(record))
                except (KeyError, TypeError, ValueError):
                    continue
                terminals.append(decoded.terminal)
            candidate_terminal = outcome_from_dict(
                _without_envelope(candidate)
            ).terminal
        except (KeyError, TypeError, ValueError):
            return False
        if any(terminal is not Terminal.UNRESOLVABLE for terminal in terminals):
            return False
        return candidate_terminal is not Terminal.UNRESOLVABLE

    def _emit(self, outcome: Outcome) -> tuple[Outcome | None, bool]:
        payload = _tag_v2(outcome, _OUTCOME_KIND)
        detached = outcome_from_dict(_without_envelope(payload))
        result = self.outcomes_l.compare_and_append(
            payload,
            ("forecast_id",),
            self._outcome_transition_allowed,
        )
        self._apply_append_result(
            self.outcomes_l,
            result,
            self._merge_outcome_tail,
        )
        if result.conflict:
            self.outcome_conflicts += 1
        return self.outcomes.get(detached.forecast_id), result.appended

    def _fold_outcome_exposure(self, outcome: Outcome) -> Outcome:
        """Eligibility can only stay unchanged or become false."""
        eligible = bool(outcome.calibration_eligible) and (
            self._effective_exposure.get(outcome.forecast_id) is Exposure.BLIND
        )
        if outcome.calibration_eligible is eligible:
            return outcome
        return replace(outcome, calibration_eligible=eligible)

    # -- health -------------------------------------------------------------

    def status(self, at: str | None = None) -> dict:
        """Three numbers that matter, then drill-down.

        Separating closure from scoreability from capture integrity is what
        lets 'closure 99%, scoreable 71%, drop 0.1%' be told apart from
        'closure 72%, scoreable 71%, drop 27%'. Very different failures."""
        try:
            self._sync_all_tails()
        except Exception:                 # noqa: BLE001 -- health is outward-facing
            self.process_errors += 1
        at = at or now()
        try:
            parsed_at = parse(at)
        except (TypeError, ValueError):
            parsed_at = parse(now())            # a broken clock is still a clock
        due = [f for f in self.forecasts.values()
               if parsed_at > parse(f.resolution.horizon)]
        terminal = [f for f in due if f.forecast_id in self.outcomes]
        scoreable = [f for f in due
                     if (o := self.outcomes.get(f.forecast_id))
                     and o.terminal is Terminal.RESOLVED
                     and o.calibration_eligible]
        captured = len(self._observations) + self.duplicates + self.dropped

        return {
            "closure_rate":   _rate(len(terminal), len(due)),
            "scoreable_rate": _rate(len(scoreable), len(due)),
            "capture": {
                "accepted": len(self._observations),
                "duplicates": self.duplicates,
                "dropped": self.dropped,
                "identity_conflicts": self.identity_conflicts,
                "seal_conflicts": self.seal_conflicts,
                "outcome_conflicts": self.outcome_conflicts,
                "drop_rate": _rate(self.dropped, captured),
                "sealed_epochs": len(self._seals),
                "invalid_compare": self.invalid_compare,
                "evidence_comparisons": self.evidence_comparisons,
                "process_errors": self.process_errors,
                "tail_loss": (
                    self.forecasts_l.tail_loss
                    + self.evidence_l.tail_loss
                    + self.outcomes_l.tail_loss
                ),
                "generation_resets": (
                    self.forecasts_l.generation_resets
                    + self.evidence_l.generation_resets
                    + self.outcomes_l.generation_resets
                ),
                "corrupted": (
                    self.forecasts_l.corrupted
                    + self.evidence_l.corrupted
                    + self.outcomes_l.corrupted
                ),
            },
            "forecasts": {
                "total": len(self.forecasts),
                "due": len(due),
                "active": len(self.forecasts) - len(self.outcomes),
                "prediction_debt": len(due) - len(terminal),
            },
            "outcomes": _tally(self.outcomes.values()),
            "index": {
                "keys": len(self.index),
                "max_watchers": max((len(v) for v in self.index.values()), default=0),
                "dirty_forecasts": len(self._dirty),
            },
        }


# --------------------------------------------------------------------------

def _tag(record, kind: str) -> dict:
    """Evidence ledger holds two record types; tag them on the way in."""
    payload = json.loads(to_json(record))
    payload["_kind"] = kind
    payload["_v"] = _SCHEMA_V2 if kind == "seal" else LEDGER_SCHEMA
    return payload


def _tag_v2(record, kind: str) -> dict:
    """Envelope a schema-v2 record with an explicit semantic kind."""
    payload = json.loads(to_json(record))
    payload["_kind"] = kind
    payload["_v"] = _SCHEMA_V2
    return payload


def _without_envelope(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in {"_kind", "_v"}}


def _canonical_record_digest(record: dict) -> str:
    canonical = _canonical_json(record)
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def _canonical_json(record: dict) -> str:
    return json.dumps(
        record,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _rate(num: int, den: int) -> float | None:
    return None if den == 0 else round(num / den, 4)


def _tally(outcomes) -> dict:
    out: dict[str, int] = {}
    for o in outcomes:
        key = o.terminal.value if o.verdict is None else f"{o.terminal.value}/{o.verdict.value}"
        out[key] = out.get(key, 0) + 1
    return out
