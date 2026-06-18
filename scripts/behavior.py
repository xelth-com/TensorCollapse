#!/usr/bin/env python3
"""
TensorCollapse Behavior Schema — the single source of truth.

Consilium Round 2 verdict: the *schema* is the real representation; the latent
is (until trained) just an optimization substrate. So one module owns:

  - the canonical collapse map (decoder params -> schema)
  - the DESIGNED decoder (latent first-6-dims == params, identity, no MLP)
  - the analytic simulator (schema fully determines behavior -> reward is free)
  - the reward function
  - schema-level composition (compose behaviors, not latents)
  - schema <-> MLIR (so daemon, train_sim, and compose all emit identical IR)

Param layout (matches the historical Hyperdecoder output ordering):
  params[0:5] = pin logits  -> pin_index = argmax
  params[5]   = period channel -> period_ms = 100 + 1900 * sigmoid(x)

Keep this list in sync with SAFE_PINS in compile_backend.py.
"""

import json
import math

PIN_COUNT = 5
PARAM_COUNT = 6
PERIOD_MIN_MS = 100
PERIOD_SPAN_MS = 1900  # period in [100, 2000] ms
SAFE_PINS = ["GPIO2", "GPIO4", "GPIO8", "GPIO12", "GPIO13"]


def _sigmoid(x):
    # numerically stable
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


# ---------------------------------------------------------------------------
# Collapse map: raw decoder params -> behavior schema
# ---------------------------------------------------------------------------

def collapse_params_to_schema(params):
    """The smooth collapse map. params: iterable of >=6 floats."""
    params = list(params)
    while len(params) < PARAM_COUNT:
        params.append(0.0)
    pin_logits = params[:PIN_COUNT]
    pin_index = int(max(range(PIN_COUNT), key=lambda i: pin_logits[i]))
    period_raw = params[PIN_COUNT]
    period_ms = int(round(PERIOD_MIN_MS + PERIOD_SPAN_MS * _sigmoid(period_raw)))
    return {
        "schema_version": 1,
        "pin_index": pin_index,
        "period_ms": period_ms,
    }


def designed_decode(latent):
    """DESIGNED decoder: the latent's first 6 dims ARE the params (identity).

    No trained/random MLP. This is the consilium's 'design the map' — smooth,
    interpretable, zero training. latent: iterable of floats (>=6) or nested.
    """
    flat = _flatten(latent)
    return collapse_params_to_schema(flat[:PARAM_COUNT]), flat[:PARAM_COUNT]


def schema_to_params(schema):
    """Inverse of the collapse map: a canonical param vector that decodes back
    to this schema. pin -> one-hot (logit 4.0), period -> inverse-sigmoid.
    Used to seed the optimizer / write a designed latent from a target schema."""
    params = [0.0] * PARAM_COUNT
    params[schema["pin_index"] % PIN_COUNT] = 4.0
    frac = (schema["period_ms"] - PERIOD_MIN_MS) / PERIOD_SPAN_MS
    frac = min(max(frac, 1e-4), 1.0 - 1e-4)
    params[PIN_COUNT] = math.log(frac / (1.0 - frac))  # logit
    return params


def _flatten(x):
    if hasattr(x, "flatten"):  # torch tensor / numpy
        try:
            return [float(v) for v in x.flatten().tolist()]
        except Exception:
            pass
    out = []
    for v in x:
        if isinstance(v, (list, tuple)) or hasattr(v, "__iter__"):
            out.extend(_flatten(v))
        else:
            out.append(float(v))
    return out


# ---------------------------------------------------------------------------
# Behavior JSON + MLIR emission (identical across daemon / sim / compose)
# ---------------------------------------------------------------------------

def behavior_json(schema, params=None):
    j = {
        "schema_version": schema.get("schema_version", 1),
        "pin_index": schema["pin_index"],
        "period_ms": schema["period_ms"],
    }
    if params is not None:
        params = list(params)
        j["pin_logits"] = [round(float(v), 6) for v in params[:PIN_COUNT]]
        j["raw_params"] = [round(float(v), 6) for v in params]
    return j


def schema_to_mlir(schema, params=None):
    """Behavioral IR carrying the named TC_BEHAVIOR schema. compile_backend.py
    consumes the TC_BEHAVIOR line; the dense<> block is legacy provenance."""
    if params is None:
        params = schema_to_params(schema)
    bj = behavior_json(schema, params)

    lines = [
        "// Behavioral IR (TensorCollapse behavior schema)",
        f"// TC_BEHAVIOR: {json.dumps(bj)}",
        "module {",
        "  func.func @main() -> i32 {",
    ]
    discretized = [int(p * 10000) for p in params]
    for i, v in enumerate(discretized):
        lines.append(f"    %val{i} = arith.constant {v} : i32")
    dense_payload = ", ".join(f"{v}.0" for v in discretized)
    lines.append(f"    %behavioral = arith.constant dense<[{dense_payload}]> : tensor<{len(discretized)}xf32>")
    lines.append("    %0 = arith.constant 0 : i32")
    lines.append("    return %0 : i32")
    lines.append("  }")
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Analytic simulator + reward (the loop does NOT need hardware)
# ---------------------------------------------------------------------------

def simulate(schema):
    """Analytic behavior model. For {pin, period} the measured behavior IS the
    schema (deterministic). Structured so a sim-to-real noise model can be
    layered later without changing callers."""
    return {
        "pin_index": schema["pin_index"],
        "period_ms": float(schema["period_ms"]),
    }


def reward(schema, target, pin_penalty=1.0):
    """Scalar reward in (-inf, 0]. 0 = exact. Period error normalized by the
    full span so it is commensurate with the pin penalty."""
    meas = simulate(schema)
    r = -abs(meas["period_ms"] - target["period_ms"]) / PERIOD_SPAN_MS
    if "pin_index" in target and meas["pin_index"] != target["pin_index"]:
        r -= pin_penalty
    return r


def hits_target(schema, target, period_tol_ms=50):
    if "pin_index" in target and schema["pin_index"] != target["pin_index"]:
        return False
    return abs(schema["period_ms"] - target["period_ms"]) <= period_tol_ms


def schema_distance(a, b):
    d = abs(a["period_ms"] - b["period_ms"]) / PERIOD_SPAN_MS
    if a["pin_index"] != b["pin_index"]:
        d += 1.0
    return d


# ---------------------------------------------------------------------------
# Schema-level composition (compose behaviors, not latents)
# ---------------------------------------------------------------------------

def compose_schemas(a, b, op="blend", alpha=0.5):
    """Compose two behaviors at the SCHEMA level.

    op='blend'   : period = (1-alpha)*a + alpha*b; pin from the alpha-dominant
                   parent (a if alpha<0.5 else b).
    op='faster'  : a's pin/structure, period scaled by alpha (<1 = faster).
    op='on_pin_b': a's period on b's pin.

    Richer ops (parallel multi-pin, sequential, pattern OR) arrive with the
    duty/phase/pattern schema fields in Phase-5 R3.
    """
    if op == "blend":
        period = int(round((1 - alpha) * a["period_ms"] + alpha * b["period_ms"]))
        pin = a["pin_index"] if alpha < 0.5 else b["pin_index"]
    elif op == "faster":
        period = int(round(a["period_ms"] * alpha))
        pin = a["pin_index"]
    elif op == "on_pin_b":
        period = a["period_ms"]
        pin = b["pin_index"]
    else:
        raise ValueError(f"unknown compose op '{op}'")

    period = max(PERIOD_MIN_MS, min(PERIOD_MIN_MS + PERIOD_SPAN_MS, period))
    return {"schema_version": 1, "pin_index": pin % PIN_COUNT, "period_ms": period}
