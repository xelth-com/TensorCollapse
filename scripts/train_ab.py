#!/usr/bin/env python3
"""
TensorCollapse A/B Preference Trainer (uses BOTH ESP32-C5 boards)
True preference-based RLHF: each generation samples two offspring of the ES
mean, flashes candidate A to port A and candidate B to port B, and asks the
human which behavior is closer to intent. A pairwise preference carries far
more information than the old solo y/N verdict.

Loop:
  1. A = mean + sigma*eps1, B = mean + sigma*eps2
  2. flash A -> PORT_A, flash B -> PORT_B (full latent-collapse pipeline each)
  3. human verdict:
       a / b -- winner becomes the new ES mean (sigma grows mildly)
       n     -- both bad: mean kept, sigma shrinks
       p     -- promote current winner to the vault (promote_success.py) & exit
       q     -- quit without promotion
  4. repeat

Prerequisites: daemon on :8000, orchestrator on :3099 with TC_KEEP_WORKSPACE=1.

Usage:
  python scripts/train_ab.py            # COM6 vs COM7
  python scripts/train_ab.py COM6 COM7 --no-monitor
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import es_lib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNS_DIR = os.path.join(REPO_ROOT, "tensor_cloud", "runs")
LAST_RUN_PATH = os.path.join(REPO_ROOT, "tensor_cloud", "last_run.json")
VAULT_DIR = os.environ.get("TC_VAULT_DIR", os.path.join(REPO_ROOT, "tensor_cloud", "skills"))
BASE_MODEL = os.path.join(VAULT_DIR, "base_model.safetensors")
SCRIPTS = os.path.join(REPO_ROOT, "scripts")


def set_candidate(z):
    """Writes z as the pipeline's next candidate without touching ES bookkeeping."""
    tensors, metadata = es_lib.load_state(BASE_MODEL)
    tensors[es_lib.LATENT_KEY] = z.contiguous()
    es_lib.save_state(BASE_MODEL, tensors, metadata)


def run_pipeline(port, first_run):
    """Full collapse+flash for the current candidate. Returns run_id or None."""
    cmd = [sys.executable, os.path.join(SCRIPTS, "run_e2e_client.py"), port, "--no-wait"]
    if not first_run:
        cmd.append("--no-ingest")
    if subprocess.run(cmd).returncode != 0:
        return None
    try:
        with open(LAST_RUN_PATH) as f:
            return json.load(f).get("run_id")
    except (OSError, json.JSONDecodeError):
        return None


def monitor(port, enabled):
    if enabled:
        time.sleep(1)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "monitor_serial.py"), port])


def drop_workspace(run_id):
    if run_id:
        shutil.rmtree(os.path.join(RUNS_DIR, run_id), ignore_errors=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("port_a", nargs="?", default="COM6")
    parser.add_argument("port_b", nargs="?", default="COM7")
    parser.add_argument("--no-monitor", action="store_true", help="skip serial monitoring between flashes")
    args = parser.parse_args()

    print("=====================================================")
    print("   TENSOR COLLAPSE: A/B PREFERENCE TRAINER")
    print(f"   Board A: {args.port_a}    Board B: {args.port_b}")
    print("=====================================================")

    generation_local = 1
    first_run = True
    while True:
        print(f"\n>>> --- [ PREFERENCE GENERATION {generation_local} ] --- <<<")

        tensors, metadata = es_lib.load_state(BASE_MODEL)
        mean, sigma, es_gen = es_lib.get_es(tensors, metadata)
        print(f"[*] ES state: generation={es_gen}, sigma={sigma:.4f}")

        z_a = es_lib.sample_candidate(mean, sigma)
        z_b = es_lib.sample_candidate(mean, sigma)

        print(f"\n[*] Flashing candidate A -> {args.port_a} ...")
        set_candidate(z_a)
        run_a = run_pipeline(args.port_a, first_run)
        first_run = False
        if run_a is None:
            sys.exit("[-] Pipeline failed for candidate A. Are daemon + orchestrator running?")
        monitor(args.port_a, not args.no_monitor)

        print(f"\n[*] Flashing candidate B -> {args.port_b} ...")
        set_candidate(z_b)
        run_b = run_pipeline(args.port_b, False)
        if run_b is None:
            sys.exit("[-] Pipeline failed for candidate B.")
        monitor(args.port_b, not args.no_monitor)

        print("\n" + "=" * 50)
        print(f"  [a] board on {args.port_a} is better")
        print(f"  [b] board on {args.port_b} is better")
        print("  [n] both bad (shrink search radius)")
        print("  [p] promote the better one to the vault and finish")
        print("  [q] quit")
        ans = input("[?] Verdict: ").strip().lower()

        if ans in ("a", "b"):
            winner_z, winner_run, loser_run = (z_a, run_a, run_b) if ans == "a" else (z_b, run_b, run_a)
            tensors, metadata = es_lib.load_state(BASE_MODEL)
            _, sigma_new, gen_new = es_lib.accept_winner(tensors, metadata, winner_z)
            es_lib.save_state(BASE_MODEL, tensors, metadata)
            drop_workspace(loser_run)
            drop_workspace(winner_run)
            print(f"[+] Winner accepted as new ES mean (generation={gen_new}, sigma={sigma_new:.4f}).")
        elif ans == "n":
            tensors, metadata = es_lib.load_state(BASE_MODEL)
            es_lib.reject_step(tensors, metadata)
            es_lib.save_state(BASE_MODEL, tensors, metadata)
            drop_workspace(run_a)
            drop_workspace(run_b)
            print("[-] Both rejected: search radius shrunk around the unchanged mean.")
        elif ans == "p":
            pick = input(f"[?] Promote which board? (a={args.port_a} / b={args.port_b}): ").strip().lower()
            winner_z, winner_run, loser_run = (z_a, run_a, run_b) if pick == "a" else (z_b, run_b, run_a)
            name = input("[?] Skill name (blank = auto): ").strip()
            desc = input("[?] Description (optional): ").strip()
            set_candidate(winner_z)  # promote_step promotes the CURRENT candidate
            cmd = [sys.executable, os.path.join(SCRIPTS, "promote_success.py"), "--run-id", winner_run or ""]
            if name:
                cmd += ["--name", name]
            if desc:
                cmd += ["--description", desc]
            subprocess.run(cmd)
            drop_workspace(loser_run)
            print("[+] Done. The preferred behavior now lives in the Tensor Vault.")
            break
        else:
            drop_workspace(run_a)
            drop_workspace(run_b)
            print("[*] Quit without promotion. ES state unchanged this generation.")
            break

        generation_local += 1


if __name__ == "__main__":
    main()
