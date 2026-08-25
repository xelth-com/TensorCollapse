# RESERVE — Neural Hyperdecoder (PyTorch MLP)

**Status:** parked, not deleted. Restorable in one command, comparable in one harness.
**Decision:** Consilium R3, decision D5. Owner's instruction, verbatim:
*«оставить в запасе на всякий случай, потом сравним, если что вернём».*

## What this was

`hyperdecoder_daemon.py` in this folder is the original TensorCollapse lowering
service: a persistent FastAPI daemon on `127.0.0.1:8000` whose `/decode`
endpoint loaded a composite `.safetensors` latent and pushed it through a
**frozen, seed-42, untrained 3-layer MLP** (`256 -> 128 -> 64 -> 6`) to produce
the six collapse-map params, which `behavior.py` then turned into a
`TC_BEHAVIOR` schema and MLIR. `TC_DECODER_MODE=mlp` selected that path;
`TC_DECODER_MODE=designed` bypassed the MLP entirely.

Nothing else moved with it. `behavior.py` (the schema, collapse map, analytic
simulator, reward) stays in `scripts/` — the schema is primary. The vault layout
and the `(1+1)-ES` in `scripts/es_lib.py` are untouched and still reachable.

## Why it is parked

1. **The R2 identity-decoder decision.** The consilium's verdict was
   *design the map, don't train it*. `behavior.designed_decode` makes the
   latent's first 6 dims **be** the params — smooth, interpretable, zero
   training. The MLP was a random projection standing between the optimizer and
   a map we can simply write down. It never earned its keep on a 6-parameter
   behavior space.
2. **Muse's follow-up arithmetic (R3, verified).** On `TC_BEHAVIOR` with the
   analytic simulator, `(1+1)-ES` beats uniform random search by roughly
   **23 ms of wall clock per behavior**. The entire historical speedup belonged
   to the *simulator*, not to the optimizer — and by extension not to the
   learned latent geometry the decoder was supposed to provide. Re-measured
   here at reserve time with `scripts/compare_optimizers.py` (300 seeds × 3
   targets): ES is *slower* than random on this space (≈38 ms/behavior vs
   ≈0.24 ms, driven by torch tensor overhead per eval) **and** less reliable
   — 810/900 seeds hit the target versus 900/900 for both random and grid,
   because the sigma floor lets it stall on the wrong pin.
3. **Cost on the default path.** Importing this daemon pulls in PyTorch:
   ~5–9 s of startup versus ~1.4–2.4 s for the torch-free designed daemon, plus
   a hard `torch` dependency for every host that only ever blinks a pin.

The default lowering service is now `scripts/hyperdecoder_daemon.py`:
designed decoder only, reads safetensors via `safetensors.numpy`, **never
imports torch**.

## How to resurrect it

```bash
# 1) neural decoder daemon on the usual port 8000 (stop the designed one first)
python host/reserve/hyperdecoder/hyperdecoder_daemon.py          # TC_DECODER_MODE defaults to mlp here

# Windows / PowerShell, explicit:
$env:TC_DECODER_MODE = "mlp"
python host\reserve\hyperdecoder\hyperdecoder_daemon.py

# 2) the ES optimizer alongside it (it never left scripts/)
$env:TC_OPTIMIZER = "es"      # random | grid | es ; default random
python scripts/train_sim.py --target-pin 2 --target-period 500 --write-base
```

The orchestrator needs no change: `src/lower.rs` just POSTs to
`http://127.0.0.1:8000/decode`, so whichever daemon holds that port serves the
pipeline. To restore the old layout permanently, move the file back to
`scripts/hyperdecoder_daemon.py` (git tracks it as a rename) and drop the
`_REPO_ROOT` path shim added at the top.

## When to reconsider this decision

Bring it back when the designed mapping actually fails — per the consilium,
that means a behavior space with **more than ~20 genuinely coupled free
parameters**, where "genuinely coupled" is the operative word: a hand-written
collapse map stops being writable when the parameters interact rather than
decompose (e.g. multi-pin phase relationships, pattern schedules, timing
budgets that trade against each other), so a learned projection could buy real
structure instead of noise.

Concrete trigger checklist:

- [ ] The `TC_BEHAVIOR` schema exceeds ~20 free params **and** they are coupled,
      not independent knobs.
- [ ] `behavior.schema_to_params` can no longer be written as a closed-form
      inverse of the collapse map.
- [ ] `python scripts/compare_optimizers.py` on that richer space shows a
      gradient-free search losing badly to something that exploits latent
      geometry — i.e. random/grid stop hitting targets within budget.

If those hold, flip the optimizer back with one env var (`TC_OPTIMIZER=es`),
restart this daemon, and re-run the harness to prove the win before making
either the default again.

## Comparison harness (the «потом сравним»)

`scripts/compare_optimizers.py` — same target-hitting task the June offline
regression uses, N seeds per optimizer, analytic simulator, no hardware.
Reports success rate, median/p90 evals-to-target, and median/p90/total wall
clock per optimizer. That harness is the standing evidence for keeping this
folder parked; it is also what would justify unparking it.
