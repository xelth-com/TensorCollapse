#!/usr/bin/env python3
"""
TensorCollapse Interpolation Validator
First-line test of the project's core hypothesis:
  "interpolation in latent space == interpolation of behavior"

Walks a straight line between two latent points, decodes every step through the
live Hyperdecoder daemon, and reports how the behavior schema (pin, period)
changes along the path. With the smooth collapse map, period_ms must vary
continuously and pin_index may only flip at argmax boundaries (few, clean
transitions — not chaotic).

Endpoints can be:
  - a vault skill name (loads <vault>/<skill>/latent.safetensors if present,
    else base + delta)
  - 'base'            (the current base_model latent)
  - a path to any .safetensors with a 'latent_manifold' tensor

Usage:
  python scripts/validate_interpolation.py base rlhf_win_g7 --steps 9
  python scripts/validate_interpolation.py a.safetensors b.safetensors
"""

import argparse
import json
import os
import sys
import tempfile
import urllib.request

import torch
from safetensors.torch import load_file, save_file

DAEMON_URL = os.environ.get("TC_DAEMON_URL", "http://127.0.0.1:8000/decode")
VAULT_DIR = os.environ.get("TC_VAULT_DIR", "tensor_cloud/skills")
LATENT_KEY = "latent_manifold"


def load_endpoint(spec):
    """Resolves an endpoint spec to a latent tensor."""
    if spec == "base":
        path = os.path.join(VAULT_DIR, "base_model.safetensors")
        return load_file(path)[LATENT_KEY], f"base ({path})"

    if spec.endswith(".safetensors") and os.path.exists(spec):
        t = load_file(spec)
        return t.get(LATENT_KEY, next(iter(t.values()))), spec

    # vault skill: prefer absolute snapshot, fall back to base + delta
    skill_dir = os.path.join(VAULT_DIR, spec)
    snapshot = os.path.join(skill_dir, "latent.safetensors")
    if os.path.exists(snapshot):
        return load_file(snapshot)[LATENT_KEY], f"skill '{spec}' (absolute snapshot)"

    delta_path = os.path.join(skill_dir, "delta.safetensors")
    if os.path.exists(delta_path):
        base = load_file(os.path.join(VAULT_DIR, "base_model.safetensors"))[LATENT_KEY]
        delta = load_file(delta_path)[LATENT_KEY]
        return base + delta, f"skill '{spec}' (base + delta)"

    sys.exit(f"[-] Cannot resolve endpoint '{spec}': not 'base', not a file, not a vault skill.")


def decode(z, workdir):
    """Round-trips a latent through the live daemon, returns the behavior schema."""
    path = os.path.join(workdir, "interp_point.safetensors")
    save_file({LATENT_KEY: z.contiguous()}, path)

    req = urllib.request.Request(
        DAEMON_URL,
        data=json.dumps({"input_path": path}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        mlir = resp.read().decode()

    for line in mlir.splitlines():
        if "TC_BEHAVIOR:" in line:
            return json.loads(line.split("TC_BEHAVIOR:", 1)[1])
    sys.exit("[-] Daemon response contains no TC_BEHAVIOR schema. Is the daemon up to date?")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("endpoint_a")
    parser.add_argument("endpoint_b")
    parser.add_argument("--steps", type=int, default=9, help="number of interpolation points (incl. endpoints)")
    args = parser.parse_args()

    za, label_a = load_endpoint(args.endpoint_a)
    zb, label_b = load_endpoint(args.endpoint_b)
    if za.shape != zb.shape:
        sys.exit(f"[-] Shape mismatch: {tuple(za.shape)} vs {tuple(zb.shape)}")

    print(f"[*] A = {label_a}")
    print(f"[*] B = {label_b}")
    print(f"[*] Walking {args.steps} points through the latent manifold...\n")

    rows = []
    with tempfile.TemporaryDirectory() as workdir:
        for i in range(args.steps):
            t = i / (args.steps - 1) if args.steps > 1 else 0.0
            z = (1.0 - t) * za + t * zb
            b = decode(z, workdir)
            rows.append((t, b["pin_index"], b["period_ms"]))
            print(f"  t={t:5.2f}   pin_index={b['pin_index']}   period_ms={b['period_ms']:5d}")

    # Smoothness verdict
    periods = [r[2] for r in rows]
    pins = [r[1] for r in rows]
    pin_flips = sum(1 for i in range(1, len(pins)) if pins[i] != pins[i - 1])
    max_jump = max((abs(periods[i] - periods[i - 1]) for i in range(1, len(periods))), default=0)
    span = max(periods) - min(periods)

    print("\n--- Verdict ---")
    print(f"  period span along path : {span} ms")
    print(f"  max single-step jump   : {max_jump} ms")
    print(f"  pin transitions        : {pin_flips}")
    if len(periods) > 2 and span > 0 and max_jump <= max(50, 3 * span // (len(periods) - 1)):
        print("  [+] Period varies SMOOTHLY along the latent path — collapse map is locally continuous.")
    elif span == 0:
        print("  [=] Period constant along path (endpoints decode to similar behavior).")
    else:
        print("  [!] Period jumps are large relative to the path — inspect the decoder.")
    if pin_flips <= 2:
        print(f"  [+] Pin changes {pin_flips}x — clean argmax boundaries, not chaotic.")
    else:
        print(f"  [!] Pin flips {pin_flips} times — boundaries are noisy for this path.")


if __name__ == "__main__":
    main()
