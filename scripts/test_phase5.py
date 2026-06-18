#!/usr/bin/env python3
"""
Phase 5 offline regression — all four Consilium-driven changes, no hardware.

  1. behavior.py        : collapse map, designed decode, round-trip, reward, compose
  2. train_sim.py       : sim-ES converges to a target in few evals; benchmark sane
  3. compose (schema)   : compose_schemas + schema_to_mlir parse back identically
  4. observer_host.py   : selftest (parsing + reward ordering)
  + promote schema parse : parse_schema_from_mlir round-trips daemon MLIR

Run: python scripts/test_phase5.py
"""

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import behavior
import train_sim
import compose_skills  # noqa: F401  (import sanity)
import observer_host
from promote_success import parse_schema_from_mlir

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_behavior():
    # collapse map: argmax pin + sigmoid period
    s = behavior.collapse_params_to_schema([0, 9, 0, 0, 0, 0])
    assert s["pin_index"] == 1, s
    assert s["period_ms"] == 1050, s  # sigmoid(0)=0.5 -> 100+950

    # designed decode round-trips a target schema through schema_to_params
    for pin in range(5):
        for period in (100, 250, 500, 1000, 2000):
            tgt = {"pin_index": pin, "period_ms": period}
            params = behavior.schema_to_params(tgt)
            back, _ = behavior.designed_decode(params)
            assert back["pin_index"] == pin, (tgt, back)
            assert abs(back["period_ms"] - period) <= 2, (tgt, back)

    # reward monotonic + ordering
    tgt = {"pin_index": 2, "period_ms": 500}
    assert behavior.reward({"pin_index": 2, "period_ms": 500}, tgt) == 0.0
    near = behavior.reward({"pin_index": 2, "period_ms": 520}, tgt)
    far = behavior.reward({"pin_index": 2, "period_ms": 1500}, tgt)
    wrong_pin = behavior.reward({"pin_index": 3, "period_ms": 500}, tgt)
    assert 0 > near > far, (near, far)
    assert wrong_pin < near, (wrong_pin, near)

    # compose stays in bounds and is deterministic
    a = {"pin_index": 0, "period_ms": 200}
    b = {"pin_index": 3, "period_ms": 1000}
    c = behavior.compose_schemas(a, b, op="blend")
    assert c["period_ms"] == 600 and c["pin_index"] in (0, 3), c
    f = behavior.compose_schemas(a, b, op="faster", alpha=0.5)
    assert f["period_ms"] == 100 and f["pin_index"] == 0, f
    print("[1] behavior.py: collapse/designed/roundtrip/reward/compose OK")


def test_mlir_roundtrip():
    schema = {"pin_index": 4, "period_ms": 777}
    mlir = behavior.schema_to_mlir(schema)
    # write + parse via the promote path
    import tempfile
    p = os.path.join(tempfile.mkdtemp(), "behavioral_ir.mlir")
    with open(p, "w") as f:
        f.write(mlir)
    back = parse_schema_from_mlir(p)
    assert back["pin_index"] == 4 and back["period_ms"] == 777, back
    print("[2] schema -> MLIR -> parse_schema_from_mlir round-trip OK")


def test_sim_es():
    target = {"pin_index": 2, "period_ms": 500}
    params, schema, evals = train_sim.run_es(target, seed=1)
    assert behavior.hits_target(schema, target), (schema, evals)
    assert evals < 500, f"sim-ES took {evals} evals (expected well under 500)"

    # designed-latent ES should not be dramatically worse than random here,
    # and both must actually find the target.
    rnd = train_sim.run_random(target, seed=1)
    assert rnd < 5000, rnd
    print(f"[3] train_sim: (1+1)-ES hit pin=2/500ms in {evals} evals "
          f"(random baseline {rnd}); both converge")


def test_observer_host():
    observer_host.selftest()
    print("[4] observer_host.py: selftest passed")


def test_designed_daemon_consistency():
    # The designed decoder (daemon mode) and behavior.designed_decode must agree:
    # first 6 latent dims are the params, identity.
    latent = [0.0, 5.0, 0.0, 0.0, 0.0, 2.0] + [99.0] * 250  # extra dims ignored
    schema, params = behavior.designed_decode(latent)
    assert schema["pin_index"] == 1, schema
    assert params == [0.0, 5.0, 0.0, 0.0, 0.0, 2.0], params
    print("[5] designed decoder ignores dims beyond the first 6 (effective 6-D) OK")


def main():
    test_behavior()
    test_mlir_roundtrip()
    test_sim_es()
    test_observer_host()
    test_designed_daemon_consistency()
    print("\nPHASE5_OK: all offline assertions passed.")


if __name__ == "__main__":
    main()
