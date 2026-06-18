#!/usr/bin/env python3
"""
TensorCollapse Success Promoter (the positive RLHF path)
Called when the human (or an automatic observer) confirms the hardware did the
right thing. Until Phase 4, success saved NOTHING — the vault only ever
received punishment. This script:

  1. ES promotion: mean <- winning candidate, sigma grows (es_lib.promote_step)
  2. Persists the win as a new vault skill:
       <vault>/<name>/latent.safetensors  -- ABSOLUTE winning composite z
                                             (ground truth for interpolation
                                             experiments, survives base drift)
       <vault>/<name>/delta.safetensors   -- composite - new_mean
                                             (compose-compatible task vector)
       <vault>/<name>/manifest.toml       -- name/isa/deps/description/embedding
  3. Consumes the kept run workspace (composite + verification trace), then
     deletes it.

The exact winning composite is read from tensor_cloud/runs/<run_id>/ — the
orchestrator must run with TC_KEEP_WORKSPACE=1 (launch_e2e_windows.py sets it).
If the workspace is gone, falls back to the base candidate with a warning.

Usage:
  python scripts/promote_success.py --name blink_1hz_gpio4 --description "1 Hz blink on GPIO4"
  python scripts/promote_success.py                      # auto name rlhf_win_g<gen>
  python scripts/promote_success.py --run-id <uuid>      # explicit run override
"""

import argparse
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import es_lib
import behavior
from safetensors.torch import load_file, save_file

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_DIR = os.environ.get("TC_VAULT_DIR", os.path.join(REPO_ROOT, "tensor_cloud", "skills"))
RUNS_DIR = os.path.join(os.path.dirname(os.path.abspath(VAULT_DIR)), "runs")
LAST_RUN_PATH = os.path.join(os.path.dirname(os.path.abspath(VAULT_DIR)), "last_run.json")


def parse_schema_from_mlir(mlir_path):
    """Extracts the TC_BEHAVIOR schema from a kept workspace's Behavioral IR."""
    try:
        with open(mlir_path) as f:
            content = f.read()
    except OSError:
        return None
    m = re.search(r'//\s*TC_BEHAVIOR:\s*(\{.*\})', content)
    if not m:
        return None
    try:
        bj = json.loads(m.group(1))
        return {"schema_version": bj.get("schema_version", 1),
                "pin_index": int(bj["pin_index"]),
                "period_ms": int(bj["period_ms"])}
    except (json.JSONDecodeError, KeyError, ValueError):
        return None


def toml_escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def write_manifest(skill_dir, name, description, embedding, target_isa, peripheral_deps):
    lines = [
        f'name = "{toml_escape(name)}"',
        f'target_isa = "{toml_escape(target_isa)}"',
        "peripheral_deps = [" + ", ".join(f'"{toml_escape(p)}"' for p in peripheral_deps) + "]",
    ]
    if description:
        lines.append(f'description = "{toml_escape(description)}"')
    if embedding:
        # repr(float(v)) guarantees a decimal point so the Rust TOML parser sees floats
        lines.append("embedding = [" + ", ".join(repr(float(v)) for v in embedding) + "]")
    with open(os.path.join(skill_dir, "manifest.toml"), "w") as f:
        f.write("\n".join(lines) + "\n")


def resolve_run(run_id_arg):
    """Returns (run_id, workspace_dir or None)."""
    run_id = run_id_arg
    if not run_id and os.path.exists(LAST_RUN_PATH):
        try:
            with open(LAST_RUN_PATH) as f:
                run_id = json.load(f).get("run_id")
        except (json.JSONDecodeError, OSError) as e:
            print(f"[!] Could not read {LAST_RUN_PATH}: {e}", file=sys.stderr)

    if not run_id:
        return None, None

    workspace = os.path.join(RUNS_DIR, run_id)
    return run_id, workspace if os.path.isdir(workspace) else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default=None, help="vault skill name (default: rlhf_win_g<generation>)")
    parser.add_argument("--description", default="", help="human description of the confirmed behavior")
    parser.add_argument("--run-id", default=None, help="run whose workspace holds the winning composite")
    parser.add_argument("--no-skill", action="store_true", help="only update ES state, skip vault skill creation")
    args = parser.parse_args()

    base_model_path = os.path.join(VAULT_DIR, "base_model.safetensors")
    if not os.path.exists(base_model_path):
        sys.exit(f"[-] No base model at {base_model_path}. Nothing to promote.")

    # --- 1. ES promotion -----------------------------------------------------
    tensors, metadata = es_lib.load_state(base_model_path)
    mean, sigma, generation = es_lib.promote_step(tensors, metadata)
    es_lib.save_state(base_model_path, tensors, metadata)
    print(f"[+] ES promoted: generation={generation}, sigma={sigma:.4f}, mean <- winning candidate.")

    if args.no_skill:
        return

    # --- 2. Recover the winning composite + SCHEMA + fingerprint -------------
    # The SCHEMA is the durable ground truth (Consilium R1c): latent snapshots
    # are keyed to whatever decoder produced them and go stale when it changes.
    # The schema (pin, period, ...) is what the silicon actually did.
    run_id, workspace = resolve_run(args.run_id)
    composite = None
    embedding = None
    schema = None
    if workspace:
        comp_path = os.path.join(workspace, "composite_output.safetensors")
        trace_path = os.path.join(workspace, "verification_trace.json")
        mlir_path = os.path.join(workspace, "behavioral_ir.mlir")
        if os.path.exists(comp_path):
            comp_tensors = load_file(comp_path)
            composite = comp_tensors.get(es_lib.LATENT_KEY,
                                         next(iter(comp_tensors.values()))).clone()
            print(f"[+] Winning composite recovered from run {run_id}.")
        if os.path.exists(mlir_path):
            schema = parse_schema_from_mlir(mlir_path)
            if schema:
                print(f"[+] Behavior schema recovered: pin={schema['pin_index']}, "
                      f"period={schema['period_ms']}ms")
        if os.path.exists(trace_path):
            try:
                with open(trace_path) as f:
                    embedding = json.load(f).get("embedding")
            except (json.JSONDecodeError, OSError):
                pass

    if composite is None:
        print("[!] Run workspace not found (was the server started with TC_KEEP_WORKSPACE=1?).")
        print("[!] Falling back to the base candidate as the skill snapshot (approximation).")
        composite = tensors[es_lib.LATENT_KEY].clone()

    if schema is None:
        # Derive the schema from the composite via the designed decoder so the
        # vault always carries a schema, even if the MLIR is missing.
        schema, _ = behavior.designed_decode(composite)
        print(f"[!] Schema not in workspace; derived from composite (designed decode): "
              f"pin={schema['pin_index']}, period={schema['period_ms']}ms")

    # --- 3. Persist the skill -------------------------------------------------
    name = args.name or f"rlhf_win_g{generation}"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        sys.exit(f"[-] Invalid skill name '{name}'. Allowed: [A-Za-z0-9_-]+")

    skill_dir = os.path.join(VAULT_DIR, name)
    os.makedirs(skill_dir, exist_ok=True)

    # PRIMARY: the schema — durable, decoder-independent ground truth.
    with open(os.path.join(skill_dir, "schema.json"), "w") as f:
        json.dump(behavior.behavior_json(schema), f, indent=2)
    # SECONDARY: latent snapshot + task delta (valid only for the current decoder).
    save_file({es_lib.LATENT_KEY: composite.contiguous()},
              os.path.join(skill_dir, "latent.safetensors"))
    delta = (composite.reshape(mean.shape) - mean).contiguous()
    save_file({es_lib.LATENT_KEY: delta}, os.path.join(skill_dir, "delta.safetensors"))
    write_manifest(skill_dir, name, args.description, embedding,
                   target_isa="rv32imac", peripheral_deps=["gpio"])

    print(f"[+] Skill '{name}' saved to vault:")
    print(f"      schema.json         (PRIMARY: pin={schema['pin_index']}, period={schema['period_ms']}ms)")
    print(f"      latent.safetensors  (secondary snapshot, |z| max={composite.abs().max().item():.4f})")
    print(f"      delta.safetensors   (secondary task vector vs current mean)")
    print(f"      manifest.toml       (embedding: {'yes' if embedding else 'none'})")

    # --- 4. Consume the workspace ---------------------------------------------
    if workspace:
        shutil.rmtree(workspace, ignore_errors=True)
    if os.path.exists(LAST_RUN_PATH):
        try:
            os.remove(LAST_RUN_PATH)
        except OSError:
            pass

    print("[+] Success permanently encoded in the Tensor Vault. For real this time.")


if __name__ == "__main__":
    main()
