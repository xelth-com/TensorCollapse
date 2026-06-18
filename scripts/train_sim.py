#!/usr/bin/env python3
"""
TensorCollapse Simulation-in-the-Loop Optimizer (Consilium R1c / R5).

The schema FULLY determines behavior, so the reward is analytic — there is no
reason to grind the optimizer against physical silicon at ~10 s/eval. This loop
runs (1+1)-ES in the DESIGNED latent space (6-D, identity decoder) against the
analytic reward in behavior.py. Thousands of evaluations per second; hardware is
reserved for final validation only.

Outputs the winning 6-D latent so the real pipeline (daemon in TC_DECODER_MODE=
designed) can flash it for a single confirming hardware run.

Usage:
  python scripts/train_sim.py --target-pin 2 --target-period 500
  python scripts/train_sim.py --target-pin 2 --target-period 500 \
         --write-base                 # overwrite base_model with the winner (6-D)
  python scripts/train_sim.py --benchmark   # measure evals-to-target, ES vs random
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch
from safetensors.torch import save_file

import behavior
import es_lib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_DIR = os.environ.get("TC_VAULT_DIR", os.path.join(REPO_ROOT, "tensor_cloud", "skills"))


def run_es(target, max_evals=5000, period_tol_ms=50, sigma0=None, seed=None, verbose=False):
    """(1+1)-ES in the 6-D designed latent. Returns (winner_params, schema, evals)."""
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

    params = mean.flatten().tolist()
    return params, schema_mean, evals


def run_random(target, max_evals=5000, period_tol_ms=50, seed=None):
    """Pure random search baseline over the same 6-D latent prior."""
    if seed is not None:
        torch.manual_seed(seed)
    for evals in range(1, max_evals + 1):
        cand = torch.randn(behavior.PARAM_COUNT)
        schema, _ = behavior.designed_decode(cand)
        if behavior.hits_target(schema, target, period_tol_ms):
            return evals
    return max_evals


def benchmark(target, trials=200):
    """Empirically answer the Consilium R5 question: how many evals does the
    designed-latent (1+1)-ES actually need to hit pin/period, vs random search?"""
    import statistics
    es_counts, rnd_counts = [], []
    for t in range(trials):
        _, schema, n = run_es(target, seed=t)
        es_counts.append(n if behavior.hits_target(schema, target) else float("nan"))
        rnd_counts.append(run_random(target, seed=10_000 + t))
    es_ok = [c for c in es_counts if c == c]
    print(f"\n--- BENCHMARK: target pin={target['pin_index']}, "
          f"period={target['period_ms']}±50ms over {trials} trials ---")
    print(f"  (1+1)-ES (6-D designed):  median={statistics.median(es_ok):.0f}  "
          f"mean={statistics.mean(es_ok):.1f}  max={max(es_ok):.0f}  "
          f"success={len(es_ok)}/{trials}")
    print(f"  random search (6-D):      median={statistics.median(rnd_counts):.0f}  "
          f"mean={statistics.mean(rnd_counts):.1f}  max={max(rnd_counts)}")
    print(f"  (each ES eval here is microseconds in sim; on hardware it would be ~10 s)")


def write_latent(params, path, dim):
    """Writes a `dim`-wide latent_manifold (first 6 dims = params, rest zero)."""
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
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    target = {"pin_index": args.target_pin % behavior.PIN_COUNT, "period_ms": args.target_period}

    if args.benchmark:
        benchmark(target)
        return

    print(f"[*] Sim-ES toward pin={target['pin_index']} ({behavior.SAFE_PINS[target['pin_index']]}), "
          f"period={target['period_ms']}±{args.tol}ms (designed 6-D latent, analytic reward)")
    params, schema, evals = run_es(target, max_evals=args.max_evals,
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
