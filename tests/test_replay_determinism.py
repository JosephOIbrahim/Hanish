"""Replay must describe the same history under distinct hash seeds.

The repo root goes first on each probe's PYTHONPATH, but a package in tests/
or a .pth that prepends to sys.path can still win the import, so each probe
reports which hanish it loaded and the test fails unless it is this
checkout's. G3 does the same.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROBE = Path(__file__).with_name("_replay_probe.py")
FIXTURE = Path(__file__).with_name("fixtures") / "replay_v1"
V2_FIXTURE = Path(__file__).with_name("fixtures") / "replay_v2"
PINNED_V1_DIGEST = "91448d2c15f6edbd4dd13e6828d2ca34250901caf316194b7ccdc0b60f8f894d"
PINNED_V2_DIGEST = "dd221e354720daaa1aab2f3c703591e8d55fb038be76de8b40458c57fd05de99"
CHECKOUT_INIT = ROOT / "hanish" / "__init__.py"


def _child_env(seed: int) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = str(seed)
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


def _run(probe: Path, seed: int, fixture: Path) -> dict:
    result = subprocess.run(
        [sys.executable, str(probe), str(fixture)],
        check=True,
        capture_output=True,
        text=True,
        env=_child_env(seed),
        timeout=120,
    )
    return json.loads(result.stdout)


def _probe(seed: int, fixture: Path, probe: Path = PROBE) -> dict:
    """The gate's run: the probe's payload, once it is known to come from this
    checkout's hanish."""
    payload = _run(probe, seed, fixture)
    assert _loaded_from_checkout(payload["hanish_file"]), (
        f"probe imported {payload['hanish_file']!r}, not {CHECKOUT_INIT}"
    )
    return payload


def test_v1_replay_is_hash_seed_independent(tmp_path):
    fixture = tmp_path / "replay_v1"
    shutil.copytree(FIXTURE, fixture)
    first = _probe(1, fixture)
    second = _probe(8675309, fixture)

    assert first["salted_hash"] != second["salted_hash"]
    assert first["canonical"] == second["canonical"]
    assert first["digest"] == second["digest"] == PINNED_V1_DIGEST


def test_mixed_v1_v2_replay_is_hash_seed_independent(tmp_path):
    fixture = tmp_path / "replay_v2"
    shutil.copytree(V2_FIXTURE, fixture)
    first = _probe(1, fixture)
    second = _probe(8675309, fixture)

    assert first["salted_hash"] != second["salted_hash"]
    assert first["canonical"] == second["canonical"]
    assert first["digest"] == second["digest"] == PINNED_V2_DIGEST


def test_a_shadowing_copy_is_caught(tmp_path, monkeypatch):
    """The gate's own check must fire on a real shadow. A copy of the package
    beside the probe wins the import even with the repo root first on
    PYTHONPATH, because a script's own folder is searched first. The copy
    replays the pinned history, so only the check can tell it apart.
    PYTHONSAFEPATH keeps that folder off the search path, so this test alone
    unsets it."""
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    shutil.copytree(
        ROOT / "hanish", tmp_path / "hanish",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    probe = tmp_path / PROBE.name
    shutil.copy2(PROBE, probe)
    fixture = tmp_path / "replay_v1"
    shutil.copytree(FIXTURE, fixture)
    payload = _run(probe, 1, fixture)

    assert payload["digest"] == PINNED_V1_DIGEST
    assert Path(payload["hanish_file"]).resolve() == (tmp_path / "hanish" / "__init__.py").resolve()
    with pytest.raises(AssertionError, match="probe imported"):
        _probe(1, fixture, probe)
