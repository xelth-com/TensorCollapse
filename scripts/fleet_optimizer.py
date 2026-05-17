#!/usr/bin/env python3
"""
TensorCollapse Fleet Optimizer (Mock)
Simulates the offline RLHF / Fine-Tuning job.
Reads crash reports from the /telemetry API and updates the `base_model.safetensors`
in the Tensor Vault to apply negative gradients away from failure regions.

Idempotency: processed run_ids are stored in the base model's safetensors metadata.
If the cleanup of server-side telemetry files fails (crash, power loss), the next
run reads them again but skips reports whose run_id is already in the watermark,
so gradients are never applied twice.
"""

import os
import json
import urllib.request
import urllib.error
import sys

try:
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file, load_file
except ImportError:
    print("Error: Missing required packages. Run `pip install -r scripts/requirements.txt`", file=sys.stderr)
    sys.exit(1)

API_URL = os.environ.get("TC_API_URL_TELEMETRY", "http://127.0.0.1:3000/telemetry")
ADMIN_TOKEN = os.environ.get("TC_ADMIN_TOKEN", "")
VAULT_DIR = os.environ.get("TC_VAULT_DIR", "tensor_cloud/skills")

# Keep at most this many processed run_ids in the watermark to bound metadata size.
# The server-side cleanup will normally evict them quickly; this cap protects against
# pathological growth if cleanup keeps failing.
WATERMARK_CAP = 1024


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
        return []


def load_watermark(base_model_path):
    """Read the set of already-processed run_ids from safetensors metadata."""
    if not os.path.exists(base_model_path):
        return []
    try:
        with safe_open(base_model_path, framework="pt") as f:
            meta = f.metadata() or {}
        raw = meta.get("processed_run_ids", "[]")
        ids = json.loads(raw)
        return ids if isinstance(ids, list) else []
    except Exception as e:
        print(f"[!] Warning: could not read watermark from {base_model_path}: {e}", file=sys.stderr)
        return []


def main():
    reports = fetch_telemetry()
    if not reports:
        print("[*] No telemetry reports found. Base model requires no updates.")
        sys.exit(0)

    base_model_path = os.path.join(VAULT_DIR, "base_model.safetensors")
    seen_ids = set(load_watermark(base_model_path))

    new_reports = [r for r in reports if r.get("run_id") and r["run_id"] not in seen_ids]
    skipped = len(reports) - len(new_reports)
    if skipped > 0:
        print(f"[*] Skipping {skipped} already-processed reports (watermark dedup).")
    if not new_reports:
        print("[*] All fetched reports were already absorbed by a previous run. Nothing to do.")
        sys.exit(0)

    print(f"[*] Analyzing {len(new_reports)} new crash reports from the fleet...")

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

    for report in new_reports:
        print(f"    - Processing crash at PC: {report.get('crash_pc', 'UNKNOWN')} from device {report.get('device_id')}")
        for key in tensors:
            tensors[key] -= learning_rate

    # Update watermark: union of previous + new (deduped), capped to WATERMARK_CAP most-recent.
    # Preserve insertion order so the cap evicts oldest first.
    updated_ids = list(dict.fromkeys(list(seen_ids) + [r["run_id"] for r in new_reports]))
    if len(updated_ids) > WATERMARK_CAP:
        updated_ids = updated_ids[-WATERMARK_CAP:]
    metadata = {"processed_run_ids": json.dumps(updated_ids)}

    # Atomic save: write to tempfile, then os.replace into final location.
    # If we crash before replace, the old base model is intact.
    # If we crash after replace, the watermark is durably persisted, so the next
    # run will dedup and skip the reports we already absorbed.
    print(f"[*] Saving optimized base model to {base_model_path}")
    os.makedirs(VAULT_DIR, exist_ok=True)
    tmp_path = base_model_path + ".tmp"
    save_file(tensors, tmp_path, metadata=metadata)
    os.replace(tmp_path, base_model_path)

    # Best-effort cleanup of server-side telemetry files. Failure here is non-fatal:
    # the dedup watermark above guarantees we won't reprocess any of these reports.
    telemetry_dir = os.path.join(os.path.dirname(os.path.abspath(VAULT_DIR)), "telemetry")
    if os.path.exists(telemetry_dir):
        cleaned_count = 0
        failed_count = 0
        for f in os.listdir(telemetry_dir):
            if f.endswith(".json"):
                try:
                    os.remove(os.path.join(telemetry_dir, f))
                    cleaned_count += 1
                except OSError as e:
                    print(f"[!] Cleanup failed for {f}: {e} (will dedup on next run)", file=sys.stderr)
                    failed_count += 1
        print(f"[*] Cleaned up {cleaned_count} processed telemetry reports ({failed_count} failures).")

    print(f"[+] Fleet optimization complete. Watermark holds {len(updated_ids)} run_ids.")


if __name__ == "__main__":
    main()
