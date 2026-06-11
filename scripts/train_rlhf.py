#!/usr/bin/env python3
"""
TensorCollapse Interactive RLHF Trainer
Automates the evolutionary loop:
Flash -> Monitor -> Ask User -> (Promote | Punish+Optimize) -> Repeat

Phase 4 semantics:
  'y' -> promote_success.py  : ES mean <- winner, sigma grows, win saved as a
                               vault skill (latent snapshot + delta + manifest)
  'N' -> human_feedback.py   : negative telemetry report
         fleet_optimizer.py  : ES rejection (sigma shrinks, fresh candidate)

Prerequisites (separate windows, see launch_e2e_windows.py):
  - Hyperdecoder Daemon on :8000
  - Orchestrator on :3099 with TC_KEEP_WORKSPACE=1 (so wins can be harvested)
"""

import os
import shutil
import subprocess
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNS_DIR = os.path.join(REPO_ROOT, "tensor_cloud", "runs")

# Default COM port; can be overridden via args or env
COM_PORT = sys.argv[1] if len(sys.argv) > 1 else "COM6"


def run_cmd(cmd):
    result = subprocess.run(cmd)
    if result.returncode != 0:
        print(f"[-] Command failed: {' '.join(cmd)}")
        sys.exit(1)


def sweep_runs():
    """Removes leftover kept workspaces from previous iterations (rejected
    candidates nobody will harvest). The current iteration's run is created
    after this sweep, so the winner's workspace is never touched."""
    if os.path.isdir(RUNS_DIR):
        for entry in os.listdir(RUNS_DIR):
            shutil.rmtree(os.path.join(RUNS_DIR, entry), ignore_errors=True)


def main():
    print("=====================================================")
    print("   TENSOR COLLAPSE: INTERACTIVE RLHF TRAINER   ")
    print("=====================================================")
    print(f"Target Port: {COM_PORT}")

    iteration = 1
    while True:
        print(f"\n\n>>> --- [ EVOLUTIONARY ITERATION {iteration} ] --- <<<")

        sweep_runs()

        print("\n[*] Step 1: Executing Latent Collapse & Flashing...")
        run_cmd([sys.executable, os.path.join(REPO_ROOT, "scripts", "run_e2e_client.py"),
                 COM_PORT, "--no-wait"])

        print(f"\n[*] Step 2: Monitoring hardware output on {COM_PORT}...")
        # Give the chip a second to reboot after flash
        time.sleep(1)
        subprocess.run([sys.executable, os.path.join(REPO_ROOT, "scripts", "monitor_serial.py"), COM_PORT])

        print("\n" + "=" * 50)
        ans = input("[?] Did the hardware behave as expected (e.g., LED is blinking)? (y/N): ").strip().lower()

        if ans == 'y':
            print("\n[+] SUCCESS! Promoting winner and saving it to the Tensor Vault...")
            desc = input("[?] Short description of the confirmed behavior (optional): ").strip()
            promote_cmd = [sys.executable, os.path.join(REPO_ROOT, "scripts", "promote_success.py")]
            if desc:
                promote_cmd += ["--description", desc]
            run_cmd(promote_cmd)
            print("[+] Latent space aligned to human intent. Vault grew by one skill.")
            break
        else:
            print("\n[-] Negative feedback received. Punishing the model...")
            run_cmd([sys.executable, os.path.join(REPO_ROOT, "scripts", "human_feedback.py")])

            print("\n[*] Optimizing latent manifold (ES rejection step)...")
            run_cmd([sys.executable, os.path.join(REPO_ROOT, "scripts", "fleet_optimizer.py")])

            print("\n[*] Moving to next generation...")
            iteration += 1
            time.sleep(1)


if __name__ == "__main__":
    main()
