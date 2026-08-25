#!/usr/bin/env python3
"""
TensorCollapse Simulation-in-the-Loop Optimizer (Consilium R1c / R5).

The schema FULLY determines behavior, so the reward is analytic — there is no
reason to grind the optimizer against physical silicon at ~10 s/eval. This loop
searches the DESIGNED behavior space (6-D, identity decoder) against the
analytic reward in behavior.py. Thousands of evaluations per second; hardware is
reserved for final validation only.

Consilium R3 / D5: the search strategy is now pluggable (see optimizers.py).
TC_OPTIMIZER=random (default) | grid | es. The (1+1)-ES is kept in reserve
behind the flag — the entire historical speedup belonged to the simulator, not
to the optimizer (~23 ms of wall clock per behavior). Re-measure any time with
scripts/compare_optimizers.py.

Outputs the winning 6-D latent so the real pipeline (daemon in TC_DECODER_MODE=
designed) can flash it for a single confirming hardware run.

Usage:
  python scripts/train_sim.py --target-pin 2 --target-period 500
  python scripts/train_sim.py --target-pin 2 --target-period 500 \
         --write-base                 # overwrite base_model with the winner (6-D)
  python scripts/train_sim.py --optimizer es          # resurrect the ES for one run
  python scripts/train_sim.py --benchmark             # evals-to-target, all modes
  python scripts/compare_optimizers.py                # full harness (evals + wall time)
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import behavior
import optimizers

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_DIR = os.environ.get("TC_VAULT_DIR", os.path.join(REPO_ROOT, "tensor_cloud", "skills"))


def run_search(target, mode=None, max_evals=5000, period_tol_ms=50, seed=None, verbose=False):
    """Runs whichever optimizer TC_OPTIMIZER (or `mode`) selects.

    Returns (winner_params, schema, evals) — the historical run_es tuple."""
    res = optimizers.search(target, mode=mode, max_evals=max_evals,
                            period_tol_ms=period_tol_ms, seed=seed, verbose=verbose)
    return res["params"], res["schema"], res["evals"]


def run_es(target, max_evals=5000, period_tol_ms=50, sigma0=None, seed=None, verbose=False):
    """(1+1)-ES in the 6-D designed latent (RESERVE — see optimizers.run_es).
    Returns (winner_params, schema, evals)."""
    res = optimizers.run_es(target, max_evals=max_evals, period_tol_ms=period_tol_ms,
                            sigma0=sigma0, seed=seed, verbose=verbose)
    return res["params"], res["schema"], res["evals"]


def run_random(target, max_evals=5000, period_tol_ms=50, seed=None):
    """Random search baseline (the DEFAULT optimizer). Returns evals-to-target."""
    return optimizers.run_random(target, max_evals=max_evals,
                                 period_tol_ms=period_tol_ms, seed=seed)["evals"]


def benchmark(target, trials=200):
    """Quick three-way sanity benchmark. The real comparison harness — with
    wall-clock columns and p90 — is scripts/compare_optimizers.py."""
    import statistics
    rows = []
    for mode in optimizers.MODES:
        counts = []
        for t in range(trials):
            res = optimizers.search(target, mode=mode, seed=t)
            counts.append(res["evals"] if res["hit"] else float("nan"))
        ok = [c for c in counts if c == c]
        rows.append((mode, ok, trials))
    print(f"\n--- BENCHMARK: target pin={target['pin_index']}, "
          f"period={target['period_ms']}±50ms over {trials} trials ---")
    for mode, ok, n in rows:
        star = " (DEFAULT)" if mode == optimizers.DEFAULT_MODE else ""
        print(f"  {mode:<8}{star:<10} median={statistics.median(ok):.0f}  "
              f"mean={statistics.mean(ok):.1f}  max={max(ok):.0f}  success={len(ok)}/{n}")
    print("  (each eval here is microseconds in sim; on hardware it would be ~10 s)")


def write_latent(params, path, dim):
    """Writes a `dim`-wide latent_manifold (first 6 dims = params, rest zero).

    torch/safetensors are imported lazily: the search itself is torch-free."""
    import torch
    from safetensors.torch import save_file

    vec = torch.zeros(dim)
    vec[:behavior.PARAM_COUNT] = torch.tensor(params[:behavior.PARAM_COUNT])
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    save_file({"latent_manifold": vec.reshape(1, dim).contiguous()}, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-pin", type=int, default=2)
    parser.add_argument("--target-period", type=int, default=500)
    parser.add_argument("--tol", type=int, default=50, help="period tolerance ms")
    parser.add_argument("--max-evals", type=int, default=5000)
    parser.add_argument("--dim", type=int, default=behavior.PARAM_COUNT,
                        help="latent width to write (6 for pure designed; 256 for legacy base)")
    parser.add_argument("--out", default=None, help="path to write the winning latent.safetensors")
    parser.add_argument("--write-base", action="store_true",
                        help="overwrite <vault>/base_model.safetensors with the winner (sets dim)")
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--optimizer", choices=optimizers.MODES, default=None,
                        help="search strategy; default comes from $TC_OPTIMIZER "
                             f"(currently '{optimizers.resolve_mode()}')")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    target = {"pin_index": args.target_pin % behavior.PIN_COUNT, "period_ms": args.target_period}

    if args.benchmark:
        benchmark(target)
        return

    mode = optimizers.resolve_mode(args.optimizer)
    print(f"[*] Sim search ({mode}) toward pin={target['pin_index']} "
          f"({behavior.SAFE_PINS[target['pin_index']]}), "
          f"period={target['period_ms']}±{args.tol}ms (designed 6-D latent, analytic reward)")
    params, schema, evals = run_search(target, mode=mode, max_evals=args.max_evals,
                                       period_tol_ms=args.tol, seed=args.seed, verbose=True)
    hit = behavior.hits_target(schema, target, args.tol)
    print(f"\n[{'+' if hit else '!'}] {'Converged' if hit else 'Stopped'} after {evals} evals "
          f"(~{evals * 10}s if these had been hardware flashes).")
    print(f"    schema: pin={schema['pin_index']} ({behavior.SAFE_PINS[schema['pin_index']]}), "
          f"period={schema['period_ms']}ms")

    if args.write_base:
        path = os.path.join(VAULT_DIR, "base_model.safetensors")
        write_latent(params, path, args.dim)
        print(f"[+] Wrote winning latent to base model: {path} (dim={args.dim})")
        print("[!] Flash it with the daemon in designed mode:")
        print("      set TC_DECODER_MODE=designed on the Hyperdecoder daemon, then run the pipeline.")
    elif args.out:
        write_latent(params, args.out, args.dim)
        print(f"[+] Wrote winning latent to {args.out} (dim={args.dim})")


if __name__ == "__main__":
    main()
