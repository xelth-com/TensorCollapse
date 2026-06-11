#!/usr/bin/env python3
"""
TensorCollapse E2E Client
Re-ingests the hardware seed and executes the full TCL plan
(retrieve -> compose -> lower -> verify -> flash <port>).

Writes tensor_cloud/last_run.json with the resulting run_id so that
promote_success.py / train_ab.py can locate the kept workspace.
"""

import argparse
import urllib.request
import json
import time
import subprocess
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAST_RUN_PATH = os.path.join(REPO_ROOT, "tensor_cloud", "last_run.json")

parser = argparse.ArgumentParser()
parser.add_argument("port", nargs="?", default="COM6", help="serial port for the flash step (default COM6)")
parser.add_argument("--no-wait", action="store_true", help="skip the 5s server-boot wait (loops/trainers)")
parser.add_argument("--no-ingest", action="store_true", help="skip re-ingesting the hardware seed")
args = parser.parse_args()

if not args.no_wait:
    print("--- WAITING FOR SERVERS TO BOOT (5 seconds) ---")
    time.sleep(5)

if not args.no_ingest:
    print("\n--- RE-INGESTING HARDWARE SEED ---")
    env = os.environ.copy()
    env["TC_API_URL"] = "http://127.0.0.1:3099/ingest"
    env.setdefault("TC_ADMIN_TOKEN", "hunter2")
    subprocess.run([sys.executable, os.path.join(REPO_ROOT, "scripts", "ingest_hardware_seeds.py"),
                    "--project", "../esp32c5-seed-testbed", "--name", "ftm_tracker", "--isa", "rv32imac"],
                   env=env)

print(f"\n--- EXECUTING TCL PLAN (LATENT COLLAPSE -> {args.port}) ---")
url = "http://127.0.0.1:3099/execute"
headers = {
    "Authorization": f"Bearer {os.environ.get('TC_ADMIN_TOKEN', 'hunter2')}",
    "Content-Type": "text/plain"
}
tcl_payload = (
    '(plan :intent "Give me FTM capabilities" :target (:isa "rv32imac") '
    ':steps ((retrieve :query "wifi ftm tracker" :k 1) (compose :method "ties") '
    f'(lower) (verify :on "qemu") (flash :device "{args.port}")))'
)

print(f"Payload: {tcl_payload}")
req = urllib.request.Request(url, data=tcl_payload.encode('utf-8'), headers=headers, method='POST')

try:
    with urllib.request.urlopen(req) as response:
        res = response.read().decode('utf-8')
        print(f"\n[+] SUCCESS!\nResponse:\n{res}")
        try:
            parsed = json.loads(res)
            os.makedirs(os.path.dirname(LAST_RUN_PATH), exist_ok=True)
            with open(LAST_RUN_PATH, "w") as f:
                json.dump({"run_id": parsed.get("run_id"), "port": args.port,
                           "timestamp": time.time(), "response": parsed}, f, indent=2)
            print(f"[*] run_id recorded in {LAST_RUN_PATH}")
        except json.JSONDecodeError:
            print("[!] Response was not JSON; last_run.json not updated.", file=sys.stderr)
except Exception as e:
    print(f"\n[-] Request failed: {e}")
    sys.exit(1)
