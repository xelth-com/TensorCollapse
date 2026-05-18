#!/usr/bin/env python3
"""
TensorCollapse Human Feedback (RLHF)
Sends a negative reward to the telemetry endpoint for the most recent run.
This drives the Fleet Optimizer to shift the latent space away from the current state.
"""

import os
import json
import urllib.request
import urllib.error
import sys

API_URL = os.environ.get("TC_API_URL_TELEMETRY", "http://127.0.0.1:3099/telemetry")
ADMIN_TOKEN = os.environ.get("TC_ADMIN_TOKEN", "hunter2")
RUNS_DIR = os.path.abspath("tensor_cloud/runs")
TELEMETRY_DIR = os.path.abspath("tensor_cloud/telemetry")

def main():
    print("[*] Initiating Human Feedback (RLHF Penalty)...")

    # In a real system, we'd pass the exact run_id. For our local dev loop,
    # we just generate a generic crash report for a generic "human_eval" run
    # to force the optimizer to apply a gradient.
    import uuid
    dummy_run_id = f"human_eval_{uuid.uuid4().hex[:8]}"

    payload = {
        "run_id": dummy_run_id,
        "device_id": "ESP32-C5-DevKit",
        "crash_pc": "HUMAN_REJECTION",
        "trace_log": "The human observer noted that the hardware output did not match intent (e.g., LED did not blink)."
    }

    headers = {"Content-Type": "application/json"}
    if ADMIN_TOKEN:
        headers["Authorization"] = f"Bearer {ADMIN_TOKEN}"

    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode('utf-8'),
        headers=headers,
        method='POST'
    )

    try:
        with urllib.request.urlopen(req) as response:
            res_body = json.loads(response.read().decode('utf-8'))
            print(f"[+] Penalty accepted by Orchestrator: {res_body.get('message')}")
            print("\n[!] Next steps:")
            print("    1. Run `python scripts/fleet_optimizer.py` to shift the base_model weights.")
            print("    2. Re-run the E2E client to compile the newly evolved latent behavior.")
    except Exception as e:
        print(f"[-] Request failed: {e}")

if __name__ == "__main__":
    main()
