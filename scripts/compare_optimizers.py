#!/usr/bin/env python3
"""
TC_BEHAVIOR optimizer comparison harness (Consilium R3 / decision D5).

This IS the "потом сравним" of the reserve decision: the (1+1)-ES was not
deleted, it was parked behind TC_OPTIMIZER=es. Run this any time to re-measure
whether parking it still costs nothing — and if the ES ever wins meaningfully
on a richer behavior space, flip the default back with one env var.

Task: the same target-hitting task the June regression uses — reach
{pin_index, period_ms ± tol} from a cold start, against the ANALYTIC simulator
in behavior.py (no hardware, no torch on the default path).

Each optimizer gets N independent seeds per target; we report median/p90
evals-to-target, success rate, and median/total wall clock. Wall clock is the
column that matters: the sim evaluates a behavior in microseconds, so fewer
evals does not automatically mean less time.

Usage:
  python scripts/compare_optimizers.py
  python scripts/compare_optimizers.py --seeds 500 --tol 50
  python scripts/compare_optimizers.py --target 2:500 --target 4:1750
  python scripts/compare_optimizers.py --json out.json
"""

import argparse
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import behavior
import optimizers

DEFAULT_TARGETS = ["2:500", "0:180", "4:1750"]


def _percentile(values, q):
    """Nearest-rank percentile (q in [0, 1]); no numpy dependency."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * len(ordered) + 0.5)) - 1))
    return float(ordered[idx])


def parse_target(spec):
    pin, period = spec.split(":")
    return {"pin_index": int(pin) % behavior.PIN_COUNT, "period_ms": int(period)}


def measure(mode, target, seeds, max_evals, tol):
    evals, times, hits = [], [], 0
    for seed in range(seeds):
        t0 = time.perf_counter()
        res = optimizers.search(target, mode=mode, max_evals=max_evals,
                                period_tol_ms=tol, seed=seed)
        dt = time.perf_counter() - t0
        times.append(dt)
        if res["hit"]:
            hits += 1
            evals.append(res["evals"])
    return {
        "mode": mode,
        "seeds": seeds,
        "hits": hits,
        "median_evals": statistics.median(evals) if evals else float("nan"),
        "p90_evals": _percentile(evals, 0.90),
        "median_ms": statistics.median(times) * 1000.0,
        "p90_ms": _percentile(times, 0.90) * 1000.0,
        "total_s": sum(times),
    }


def print_table(target, rows):
    label = (f"pin={target['pin_index']} ({behavior.SAFE_PINS[target['pin_index']]}), "
             f"period={target['period_ms']}ms")
    print(f"\n  target: {label}")
    print(f"  {'optimizer':<12}{'success':>10}{'med evals':>12}{'p90 evals':>12}"
          f"{'med ms':>10}{'p90 ms':>10}{'total s':>10}")
    print("  " + "-" * 76)
    for r in rows:
        tag = r["mode"] + ("*" if r["mode"] == optimizers.DEFAULT_MODE else "")
        print(f"  {tag:<12}{r['hits']}/{r['seeds']:<8}{r['median_evals']:>12.0f}"
              f"{r['p90_evals']:>12.0f}{r['median_ms']:>10.3f}{r['p90_ms']:>10.3f}"
              f"{r['total_s']:>10.3f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=200,
                        help="independent seeds per optimizer per target")
    parser.add_argument("--tol", type=int, default=50, help="period tolerance ms")
    parser.add_argument("--max-evals", type=int, default=5000)
    parser.add_argument("--target", action="append", default=None,
                        help="pin:period_ms (repeatable); default: " + " ".join(DEFAULT_TARGETS))
    parser.add_argument("--modes", default=",".join(optimizers.MODES),
                        help="comma-separated subset of " + ",".join(optimizers.MODES))
    parser.add_argument("--json", default=None, help="also write the raw rows to this path")
    args = parser.parse_args()

    targets = [parse_target(s) for s in (args.target or DEFAULT_TARGETS)]
    modes = [m.strip().lower() for m in args.modes.split(",") if m.strip()]
    for m in modes:
        optimizers.resolve_mode(m)  # validates

    print("=== TC_BEHAVIOR optimizer comparison (analytic simulator, no hardware) ===")
    print(f"  seeds/optimizer/target: {args.seeds}   tol: +/-{args.tol} ms   "
          f"max evals: {args.max_evals}")
    print(f"  default optimizer (TC_OPTIMIZER): {optimizers.resolve_mode()}   "
          "* marks the default")

    payload = []
    for target in targets:
        rows = [measure(m, target, args.seeds, args.max_evals, args.tol) for m in modes]
        print_table(target, rows)
        payload.append({"target": target, "rows": rows})

    # Aggregate wall-clock verdict: this is the number the D5 decision rests on.
    print("\n  --- aggregate wall clock per behavior (all targets pooled) ---")
    per_mode = {m: 0.0 for m in modes}
    runs = 0
    for entry in payload:
        for r in entry["rows"]:
            per_mode[r["mode"]] += r["total_s"]
        runs += args.seeds
    baseline = per_mode.get(optimizers.DEFAULT_MODE)
    for m in modes:
        avg_ms = per_mode[m] / runs * 1000.0
        delta = ""
        if baseline is not None and m != optimizers.DEFAULT_MODE:
            # positive = this optimizer costs MORE wall clock than the default
            diff_ms = (per_mode[m] - baseline) / runs * 1000.0
            delta = f"   ({diff_ms:+.2f} ms/behavior vs default)"
        print(f"  {m:<8} {avg_ms:8.2f} ms/behavior{delta}")

    if args.json:
        with open(args.json, "w") as f:
            json.dump({"seeds": args.seeds, "tol_ms": args.tol, "results": payload}, f, indent=2)
        print(f"\n  raw rows -> {args.json}")

    print("\nCOMPARE_OPTIMIZERS_OK")


if __name__ == "__main__":
    main()
