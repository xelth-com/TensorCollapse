#!/usr/bin/env python3
"""
TensorCollapse Schema-Level Composer (Consilium R1b).

Composition happens at the SCHEMA level, not in the (untrained) latent space.
Loads two vault skills' schema.json, composes their behaviors deterministically,
emits a Behavioral IR, and (optionally) compiles it to a flashable firmware via
compile_backend.py. Latent TIES composition stays available as a research
experiment, but this is the reliable path that actually produces the behavior
you asked for.

Usage:
  python scripts/compose_skills.py blink_1hz sos_fast --op blend
  python scripts/compose_skills.py a b --op blend --compile --out firmware.bin
  python scripts/compose_skills.py a b --op faster --alpha 0.5
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import behavior

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_DIR = os.environ.get("TC_VAULT_DIR", os.path.join(REPO_ROOT, "tensor_cloud", "skills"))


def load_skill_schema(name):
    path = os.path.join(VAULT_DIR, name, "schema.json")
    if not os.path.exists(path):
        sys.exit(f"[-] Skill '{name}' has no schema.json at {path}. "
                 "Promote it with promote_success.py (Phase-5) first.")
    with open(path) as f:
        bj = json.load(f)
    return {"schema_version": bj.get("schema_version", 1),
            "pin_index": int(bj["pin_index"]), "period_ms": int(bj["period_ms"])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("skill_a")
    parser.add_argument("skill_b")
    parser.add_argument("--op", default="blend", choices=["blend", "faster", "on_pin_b"])
    parser.add_argument("--alpha", type=float, default=0.5)
    parser.add_argument("--mlir-out", default=None, help="write the composed Behavioral IR here")
    parser.add_argument("--compile", action="store_true", help="run compile_backend.py to firmware.bin")
    parser.add_argument("--out", default=None, help="firmware.bin path (with --compile)")
    args = parser.parse_args()

    a = load_skill_schema(args.skill_a)
    b = load_skill_schema(args.skill_b)
    composed = behavior.compose_schemas(a, b, op=args.op, alpha=args.alpha)

    print(f"[*] {args.skill_a}: pin={a['pin_index']} period={a['period_ms']}ms")
    print(f"[*] {args.skill_b}: pin={b['pin_index']} period={b['period_ms']}ms")
    print(f"[=] compose(op={args.op}, alpha={args.alpha}) -> "
          f"pin={composed['pin_index']} ({behavior.SAFE_PINS[composed['pin_index']]}) "
          f"period={composed['period_ms']}ms")
    print(f"[!] This composed behavior was NEVER in the vault — it is synthesized "
          f"from the two parents at the schema level.")

    mlir = behavior.schema_to_mlir(composed)

    mlir_path = args.mlir_out
    tmpdir = None
    if mlir_path is None:
        tmpdir = tempfile.mkdtemp(prefix="tc_compose_")
        mlir_path = os.path.join(tmpdir, "behavioral_ir.mlir")
    with open(mlir_path, "w") as f:
        f.write(mlir)
    print(f"[+] Behavioral IR written: {mlir_path}")

    if args.compile:
        out_bin = args.out or os.path.join(tmpdir or ".", "firmware.bin")
        print("[*] Compiling composed behavior to firmware via compile_backend.py...")
        res = subprocess.run([sys.executable, os.path.join(REPO_ROOT, "scripts", "compile_backend.py"),
                              "--input", mlir_path, "--output", out_bin])
        if res.returncode == 0:
            print(f"[+] Firmware: {out_bin}")
            print(f"    Flash:  esptool --chip esp32c5 --port COM6 write_flash 0x10000 {out_bin}")
        else:
            sys.exit("[-] compile_backend.py failed.")


if __name__ == "__main__":
    main()
