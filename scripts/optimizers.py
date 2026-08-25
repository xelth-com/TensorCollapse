#!/usr/bin/env python3
"""
TensorCollapse TC_BEHAVIOR search — pluggable optimizers.

Consilium R3 decision D5. Muse's follow-up arithmetic (verified): on the
analytic simulator, (1+1)-ES beats uniform random search by ~23 ms of wall
clock per behavior. The historical "speedup" belonged to the simulator, not to
the optimizer, so the ES is no longer the default — it is kept behind a flag,
in reserve, exactly comparable (scripts/compare_optimizers.py).

Selection (in precedence order):
  explicit `mode=` argument  >  $TC_OPTIMIZER  >  DEFAULT_MODE ("random")

Modes:
  random  DEFAULT. Uniform over the schema's own valid ranges
          (pin in [0, PIN_COUNT), period in [PERIOD_MIN, PERIOD_MIN+SPAN] ms).
          Torch-free.
  grid    Coarse-to-fine lattice: enumerate every pin against a coarse period
          lattice, then repeatedly refine the period bracket around the best
          point. Deterministic, torch-free.
  es      The historical (1+1)-ES over the 6-D designed latent, algorithm
          untouched (es_lib sigma schedule). Imports torch lazily — nothing on
          the default path pulls it in.

Every mode returns the same record so the comparison harness can put them all
in one table.
"""

import os
import random as _random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import behavior

DEFAULT_MODE = "random"
MODES = ("random", "grid", "es")

PERIOD_MIN = behavior.PERIOD_MIN_MS
PERIOD_MAX = behavior.PERIOD_MIN_MS + behavior.PERIOD_SPAN_MS

# Grid tuning: pins are categorical and fully enumerated at level 0; the period
# bracket then shrinks geometrically around the incumbent.
GRID_PERIOD_POINTS = int(os.environ.get("TC_GRID_POINTS", "9"))
GRID_SHRINK = float(os.environ.get("TC_GRID_SHRINK", "0.34"))


def resolve_mode(mode=None):
    """explicit arg > $TC_OPTIMIZER > DEFAULT_MODE. Unknown values raise."""
    picked = (mode or os.environ.get("TC_OPTIMIZER") or DEFAULT_MODE).strip().lower()
    if picked not in MODES:
        raise ValueError(
            "unknown TC_OPTIMIZER " + repr(picked)
            + " (expected one of " + ", ".join(MODES) + ")"
        )
    return picked


def _result(mode, params, schema, evals, target, period_tol_ms):
    return {
        "mode": mode,
        "params": [float(p) for p in params],
        "schema": schema,
        "evals": evals,
        "hit": behavior.hits_target(schema, target, period_tol_ms),
    }


# ---------------------------------------------------------------------------
# random — uniform over the schema's valid ranges
# ---------------------------------------------------------------------------

def run_random(target, max_evals=5000, period_tol_ms=50, seed=None, verbose=False):
    rng = _random.Random(seed)
    best_schema, best_r = None, None

    for evals in range(1, max_evals + 1):
        schema = {
            "schema_version": 1,
            "pin_index": rng.randrange(behavior.PIN_COUNT),
            "period_ms": int(round(rng.uniform(PERIOD_MIN, PERIOD_MAX))),
        }
        r = behavior.reward(schema, target)
        if best_r is None or r > best_r:
            best_schema, best_r = schema, r
        if verbose and evals % 25 == 0:
            print(f"  eval {evals:4d}: best pin={best_schema['pin_index']} "
                  f"period={best_schema['period_ms']} reward={best_r:.4f}")
        if behavior.hits_target(schema, target, period_tol_ms):
            return _result("random", behavior.schema_to_params(schema), schema,
                           evals, target, period_tol_ms)

    return _result("random", behavior.schema_to_params(best_schema), best_schema,
                   max_evals, target, period_tol_ms)


# ---------------------------------------------------------------------------
# grid — coarse-to-fine lattice
# ---------------------------------------------------------------------------

def _lattice(lo, hi, n):
    if n < 2 or hi <= lo:
        return [int(round((lo + hi) / 2.0))]
    step = (hi - lo) / (n - 1)
    return sorted({int(round(lo + i * step)) for i in range(n)})


def run_grid(target, max_evals=5000, period_tol_ms=50, seed=None, verbose=False):
    """seed is accepted (and ignored) so all modes share one call signature."""
    evals = 0
    best_schema, best_r = None, None
    lo, hi = float(PERIOD_MIN), float(PERIOD_MAX)
    pins = list(range(behavior.PIN_COUNT))

    while evals < max_evals:
        for pin in pins:
            for period in _lattice(lo, hi, GRID_PERIOD_POINTS):
                schema = {"schema_version": 1, "pin_index": pin,
                          "period_ms": max(PERIOD_MIN, min(PERIOD_MAX, period))}
                r = behavior.reward(schema, target)
                evals += 1
                if best_r is None or r > best_r:
                    best_schema, best_r = schema, r
                if behavior.hits_target(schema, target, period_tol_ms):
                    return _result("grid", behavior.schema_to_params(schema), schema,
                                   evals, target, period_tol_ms)
                if evals >= max_evals:
                    break
            if evals >= max_evals:
                break

        # Refine: pins were fully enumerated, so lock onto the incumbent pin and
        # shrink the period bracket around it.
        pins = [best_schema["pin_index"]]
        half = max(1.0, (hi - lo) * GRID_SHRINK)
        lo = max(PERIOD_MIN, best_schema["period_ms"] - half)
        hi = min(PERIOD_MAX, best_schema["period_ms"] + half)
        if verbose:
            print(f"  eval {evals:4d}: refine pin={pins[0]} bracket=[{lo:.0f},{hi:.0f}] "
                  f"best={best_schema['period_ms']} reward={best_r:.4f}")
        if hi - lo < 1.0:
            break

    return _result("grid", behavior.schema_to_params(best_schema), best_schema,
                   evals, target, period_tol_ms)


# ---------------------------------------------------------------------------
# es — the historical (1+1)-ES, kept in reserve behind TC_OPTIMIZER=es
# ---------------------------------------------------------------------------

def run_es(target, max_evals=5000, period_tol_ms=50, sigma0=None, seed=None, verbose=False):
    """(1+1)-ES in the 6-D designed latent. Algorithm unchanged from the
    original train_sim.run_es; torch/es_lib are imported here, not at module
    import time, so the default path never loads them."""
    import torch
    import es_lib

    if seed is not None:
        torch.manual_seed(seed)
    sigma = sigma0 if sigma0 is not None else es_lib.SIGMA_INIT

    mean = torch.zeros(behavior.PARAM_COUNT)
    schema_mean, _ = behavior.designed_decode(mean)
    f_mean = behavior.reward(schema_mean, target)
    evals = 1

    for _ in range(max_evals):
        if behavior.hits_target(schema_mean, target, period_tol_ms):
            break
        cand = es_lib.sample_candidate(mean, sigma)
        schema_cand, _ = behavior.designed_decode(cand)
        f_cand = behavior.reward(schema_cand, target)
        evals += 1
        if f_cand >= f_mean:
            mean, f_mean, schema_mean = cand, f_cand, schema_cand
            sigma = min(es_lib.SIGMA_MAX, sigma * es_lib.SIGMA_GROW)
        else:
            sigma = max(es_lib.SIGMA_MIN, sigma * es_lib.SIGMA_DECAY)
        if verbose and evals % 25 == 0:
            print(f"  eval {evals:4d}: best pin={schema_mean['pin_index']} "
                  f"period={schema_mean['period_ms']} reward={f_mean:.4f} sigma={sigma:.3f}")

    return _result("es", mean.flatten().tolist(), schema_mean, evals, target, period_tol_ms)


RUNNERS = {"random": run_random, "grid": run_grid, "es": run_es}


def search(target, mode=None, max_evals=5000, period_tol_ms=50, seed=None, verbose=False):
    """Single entry point. Returns {mode, params, schema, evals, hit}."""
    picked = resolve_mode(mode)
    return RUNNERS[picked](target, max_evals=max_evals, period_tol_ms=period_tol_ms,
                           seed=seed, verbose=verbose)
