#!/usr/bin/env python3
"""
TensorCollapse Fleet Optimizer (Mock)
Simulates the offline RLHF / Fine-Tuning job.
Reads crash reports from the /telemetry API and updates the `base_model.safetensors`
in the Tensor Vault to apply negative gradients away from failure regions.
"""

import os
import json
import urllib.request
import urllib.error
import sys

try:
    import torch
    from safetensors.torch import save_file, load_file
except ImportError:
    print("Error: Missing required packages. Run `pip install -r scripts/requirements.txt`", file=sys.stderr)
    sys.exit(1)

API_URL = os.environ.get("TC_API_URL_TELEMETRY", "http://127.0.0.1:3000/telemetry")
ADMIN_TOKEN = os.environ.get("TC_ADMIN_TOKEN", "")
VAULT_DIR = os.environ.get("TC_VAULT_DIR", "tensor_cloud/skills")

def fetch_telemetry():
    print(f"[*] Fetching telemetry from {API_URL}...")
    headers = {}
    if ADMIN_TOKEN:
        headers["Authorization"] = f"Bearer {ADMIN_TOKEN}"

    req = urllib.request.Request(API_URL, headers=headers)
    try:
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read().decode('utf-8'))
    except Exception as e:
        print(f"[-] Failed to fetch telemetry: {e}", file=sys.stderr)
        return[]

def main():
    reports = fetch_telemetry()
    if not reports:
        print("[*] No telemetry reports found. Base model requires no updates.")
        sys.exit(0)

    print(f"[*] Analyzing {len(reports)} crash reports from the fleet...")

    base_model_path = os.path.join(VAULT_DIR, "base_model.safetensors")

    if os.path.exists(base_model_path):
        print(f"[*] Loading existing base model from {base_model_path}")
        # Clone tensors to detach from mmap so we can overwrite the same file on Windows
        tensors = {k: v.clone() for k, v in load_file(base_model_path).items()}
    else:
        print(f"[*] No base model found. Initializing a new (2, 2) base model.")
        tensors = {"layer.weight": torch.zeros((2, 2), dtype=torch.float32)}

    # Mock gradient update: We shift the weights slightly for each crash report
    # to simulate the model learning to avoid the latent space regions that caused crashes.
    learning_rate = 0.01

    for report in reports:
        print(f"    - Processing crash at PC: {report.get('crash_pc', 'UNKNOWN')} from device {report.get('device_id')}")
        for key in tensors:
            # Shift weights by a tiny mock gradient
            tensors[key] -= learning_rate

    print(f"[*] Saving optimized base model to {base_model_path}")
    os.makedirs(VAULT_DIR, exist_ok=True)
    save_file(tensors, base_model_path)

    # Cleanup processed telemetry to prevent double-counting
    telemetry_dir = os.path.join(os.path.dirname(os.path.abspath(VAULT_DIR)), "telemetry")
    if os.path.exists(telemetry_dir):
        cleaned_count = 0
        for f in os.listdir(telemetry_dir):
            if f.endswith(".json"):
                os.remove(os.path.join(telemetry_dir, f))
                cleaned_count += 1
        print(f"[*] Cleaned up {cleaned_count} processed telemetry reports.")

    print("[+] Fleet optimization complete. Global manifold adjusted.")

if __name__ == "__main__":
    main()
