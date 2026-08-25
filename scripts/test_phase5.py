#!/usr/bin/env python3
"""
Phase 5 offline regression — all four Consilium-driven changes, no hardware.

  1. behavior.py        : collapse map, designed decode, round-trip, reward, compose
  2. train_sim.py       : sim search converges to a target in few evals
  2b. optimizers.py     : TC_OPTIMIZER=random|grid|es all hit; default random (R3/D5)
  2c. torch-free proof  : designed daemon + default optimizer never import torch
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


def test_optimizer_flag():
    # TC_OPTIMIZER selects the search; default is random (ES is in reserve).
    import optimizers
    assert optimizers.DEFAULT_MODE == "random"
    assert optimizers.resolve_mode() in optimizers.MODES
    assert optimizers.resolve_mode("es") == "es"
    try:
        optimizers.resolve_mode("nonesuch")
        raise AssertionError("unknown optimizer must raise")
    except ValueError:
        pass

    target = {"pin_index": 3, "period_ms": 900}
    for mode in optimizers.MODES:
        res = optimizers.search(target, mode=mode, seed=3)
        assert res["hit"], (mode, res["schema"], res["evals"])
        assert behavior.hits_target(res["schema"], target), (mode, res)
    print("[3b] optimizers.py: random/grid/es all hit pin=3/900ms; default is random")


def test_torch_free_default_path():
    # The designed daemon and the default optimizer must not pull in PyTorch.
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "import hyperdecoder_daemon, optimizers;"
        "optimizers.search({'pin_index': 1, 'period_ms': 700}, seed=0);"
        "print('torch' in sys.modules)"
        % os.path.join(REPO_ROOT, "scripts")
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False", f"default path imported torch: {out.stdout} {out.stderr}"
    print("[3c] default path (designed daemon + default optimizer) is torch-free")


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
    test_optimizer_flag()
    test_torch_free_default_path()
    test_observer_host()
    test_designed_daemon_consistency()
    print("\nPHASE5_OK: all offline assertions passed.")


if __name__ == "__main__":
    main()
