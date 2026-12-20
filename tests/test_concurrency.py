"""G3 -- effect-once under an at-least-once transport, even across processes.

Two hosts capturing the same envelope from two processes must yield exactly
one durable record. The in-memory dedup set cannot see across processes, so
the decision happens under the append lock against the file.

The probe is run as a subprocess (not spawned as a pickled function) so the
test is bulletproof across Windows and Linux. The repo root goes first on the
child's PYTHONPATH, as in the replay gate, so the probe needs no install and
wins over an inherited PYTHONPATH or a stale installed copy. A package in
tests/ or a .pth that prepends to sys.path can still win the import, so each
probe reports which hanish it loaded and the test fails unless it is this
checkout's. G7 does the same.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hanish import Substrate
from hanish.adapters.ci import CIAdapter

ROOT = Path(__file__).resolve().parents[1]
PROBE = Path(__file__).resolve().parent / "_concurrency_probe.py"
CHECKOUT_INIT = ROOT / "hanish" / "__init__.py"


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        value for value in (str(ROOT), env.get("PYTHONPATH", "")) if value
    )
    return env


def _loaded_from_checkout(hanish_file: object) -> bool:
    """True only when a child imported this checkout's hanish. The same file,
    not merely one under ROOT: a package in tests/ is under ROOT too."""
    return (
        isinstance(hanish_file, str)
        and Path(hanish_file).resolve() == CHECKOUT_INIT.resolve()
    )


def _report(out: str) -> dict:
    """The gate's check on one probe's output: it must have imported this
    checkout's hanish."""
    report = json.loads(out)
    assert _loaded_from_checkout(report["hanish_file"]), (
        f"probe imported {report['hanish_file']!r}, not {CHECKOUT_INIT}"
    )
    return report


def test_cross_process_effect_once(tmp_path):
    env = _child_env()
    procs = [
        subprocess.Popen(
            [sys.executable, str(PROBE), str(tmp_path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=env,
        )
        for _ in range(2)
    ]
    results = [p.communicate(timeout=120) for p in procs]
    for p, (out, err) in zip(procs, results, strict=True):
        assert p.returncode == 0, f"probe failed: {err}"
        report = _report(out)
        assert report["accepted"] is True, f"unexpected probe output: {out!r}"

    sub = Substrate(tmp_path, observables=CIAdapter().observable_specs())
    matches = [
        r for r in sub.evidence_l.raw()
        if r.get("_kind") == "observation"
        and r.get("source_ref") == "github-actions"
        and r.get("event_id") == "run-7:attempt-1:required_checks"
    ]
    assert len(matches) == 1                 # once. not twice. not zero.


def test_a_shadowing_copy_is_caught(tmp_path, monkeypatch):
    """The gate's own check must fire on a real shadow. A copy of the package
    beside the probe wins the import even with the repo root first on
    PYTHONPATH, because a script's own folder is searched first. The copy
    works, so only the check can tell it apart. PYTHONSAFEPATH keeps that
    folder off the search path, so this test alone unsets it."""
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    shutil.copytree(
        ROOT / "hanish", tmp_path / "hanish",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    probe = tmp_path / PROBE.name
    shutil.copy2(PROBE, probe)
    ledgers = tmp_path / "ledgers"
    ledgers.mkdir()
    result = subprocess.run(
        [sys.executable, str(probe), str(ledgers)],
        check=True, capture_output=True, text=True, env=_child_env(), timeout=120,
    )
    report = json.loads(result.stdout)

    assert report["accepted"] is True
    assert Path(report["hanish_file"]).resolve() == (tmp_path / "hanish" / "__init__.py").resolve()
    with pytest.raises(AssertionError, match="probe imported"):
        _report(result.stdout)
