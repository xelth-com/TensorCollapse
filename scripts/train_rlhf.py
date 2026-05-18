#!/usr/bin/env python3
"""
TensorCollapse Interactive RLHF Trainer
Automates the evolutionary loop:
Flash -> Monitor -> Ask User -> Punish -> Optimize -> Repeat
"""

import subprocess
import sys
import time

# Default COM port; can be overridden via args or env
COM_PORT = sys.argv[1] if len(sys.argv) > 1 else "COM6"

def run_cmd(cmd):
    result = subprocess.run(cmd)
    if result.returncode != 0:
        print(f"[-] Command failed: {' '.join(cmd)}")
        sys.exit(1)

def main():
    print("=====================================================")
    print("   TENSOR COLLAPSE: INTERACTIVE RLHF TRAINER   ")
    print("=====================================================")
    print(f"Target Port: {COM_PORT}")

    iteration = 1
    while True:
        print(f"\n\n>>> --- [ EVOLUTIONARY ITERATION {iteration} ] --- <<<")

        print("\n[*] Step 1: Executing Latent Collapse & Flashing...")
        run_cmd([sys.executable, "scripts/run_e2e_client.py"])

        print(f"\n[*] Step 2: Monitoring hardware output on {COM_PORT}...")
        # Give the chip a second to reboot after flash
        time.sleep(1)
        subprocess.run([sys.executable, "scripts/monitor_serial.py", COM_PORT])

        print("\n" + "="*50)
        ans = input("[?] Did the hardware behave as expected (e.g., LED is blinking)? (y/N): ").strip().lower()

        if ans == 'y':
            print("\n[+] SUCCESS! Latent space successfully aligned to human intent.")
            print("[+] Hardware behavior is now permanently encoded in the Tensor Vault.")
            break
        else:
            print("\n[-] Negative feedback received. Punishing the model...")
            run_cmd([sys.executable, "scripts/human_feedback.py"])

            print("\n[*] Optimizing latent manifold (applying gradients)...")
            run_cmd([sys.executable, "scripts/fleet_optimizer.py"])

            print("\n[*] Moving to next generation...")
            iteration += 1
            time.sleep(1)

if __name__ == "__main__":
    main()
