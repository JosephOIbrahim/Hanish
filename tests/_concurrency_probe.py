"""G3 probe: one process half of the cross-process once-only test.

Run by the parent test as a subprocess (never imported as a module). Every
probe constructs the identical envelope and captures it against the same
root, then prints one JSON line: whether the substrate accepted it, and the
file hanish was imported from, so the parent can check it tested this
checkout.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace

import hanish
from hanish import Substrate
from hanish.adapters.ci import CIAdapter


def main(root: str) -> None:
    ci = CIAdapter()
    event = replace(
        ci.checks_result("abc123", run_id="7", attempt=1, passed=True),
        arrived_at="2026-01-01T00:00:00+00:00",
    )
    sub = Substrate(root, observables=ci.observable_specs())
    ok = sub.capture(event)
    report = {"accepted": bool(ok), "hanish_file": getattr(hanish, "__file__", None)}
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
