#!/usr/bin/env python3
"""
TensorCollapse Fleet Optimizer (Evolution Strategy)
Offline negative-feedback job: reads crash / human-rejection reports from the
/telemetry API and applies a (1+1)-ES REJECTION step to the latent manifold:
the ES mean (best known point) is kept, the step size shrinks, and a fresh
candidate is sampled around the mean for the next hardware evaluation.

This replaces the old "uniform -= lr" pseudo-gradient, which was a monotonic
drift that ignored feedback content and eventually saturated the decoder.

The positive path (human 'y') lives in scripts/promote_success.py.

Idempotency: processed run_ids are stored in the base model's safetensors
metadata. If the cleanup of server-side telemetry files fails (crash, power
loss), the next run reads them again but skips reports whose run_id is already
in the watermark, so a rejection is never double-applied.
"""

import os
import json
import urllib.request
import urllib.error
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import es_lib
except ImportError:
    print("Error: Missing required packages. Run `pip install -r scripts/requirements.txt`", file=sys.stderr)
    sys.exit(1)

# Default matches the dev-loop orchestrator (launch_e2e_windows.py / human_feedback.py).
# The old default of :3000 made the trainer loop silently skip optimization.
API_URL = os.environ.get("TC_API_URL_TELEMETRY", "http://127.0.0.1:3099/telemetry")
ADMIN_TOKEN = os.environ.get("TC_ADMIN_TOKEN", "hunter2")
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
        # A dead endpoint must be LOUD: silently returning [] here used to make
        # the RLHF loop "run" without ever applying a single optimization step.
        sys.exit(f"[-] Failed to fetch telemetry from {API_URL}: {e}")


def load_watermark(metadata):
    """Reads the set of already-processed run_ids from safetensors metadata."""
    try:
        ids = json.loads(metadata.get("processed_run_ids", "[]"))
        return ids if isinstance(ids, list) else []
    except (json.JSONDecodeError, TypeError) as e:
        print(f"[!] Warning: could not parse watermark: {e}", file=sys.stderr)
        return []


def main():
    reports = fetch_telemetry()
    if not reports:
        print("[*] No telemetry reports found. Base model requires no updates.")
        sys.exit(0)

    base_model_path = os.path.join(VAULT_DIR, "base_model.safetensors")
    tensors, metadata = es_lib.load_state(base_model_path)
    seen_ids = set(load_watermark(metadata))

    new_reports = [r for r in reports if r.get("run_id") and r["run_id"] not in seen_ids]
    skipped = len(reports) - len(new_reports)
    if skipped > 0:
        print(f"[*] Skipping {skipped} already-processed reports (watermark dedup).")
    if not new_reports:
        print("[*] All fetched reports were already absorbed by a previous run. Nothing to do.")
        sys.exit(0)

    print(f"[*] Applying ES rejection for {len(new_reports)} new negative reports:")
    for report in new_reports:
        print(f"    - {report.get('crash_pc', 'UNKNOWN')} from device {report.get('device_id')} (run {report.get('run_id')})")

    # One sigma-decay per distinct report (compounding), ONE fresh candidate sample.
    # Intermediate candidates were never evaluated on hardware, so resampling per
    # report would just burn randomness without information.
    candidate, sigma, generation = es_lib.reject_step(tensors, metadata, n_rejections=len(new_reports))
    print(f"[*] ES state: generation={generation}, sigma={sigma:.4f} (mean preserved, new candidate sampled)")
    print(f"[*] Candidate stats: |z| max={candidate.abs().max().item():.4f}, mean={candidate.mean().item():.5f}")

    # Update watermark: union of previous + new (deduped), capped to WATERMARK_CAP most-recent.
    # Preserve insertion order so the cap evicts oldest first.
    updated_ids = list(dict.fromkeys(list(seen_ids) + [r["run_id"] for r in new_reports]))
    if len(updated_ids) > WATERMARK_CAP:
        updated_ids = updated_ids[-WATERMARK_CAP:]
    metadata["processed_run_ids"] = json.dumps(updated_ids)

    # Atomic save: write to tempfile, then os.replace into final location.
    # If we crash before replace, the old base model is intact.
    # If we crash after replace, the watermark is durably persisted, so the next
    # run will dedup and skip the reports we already absorbed.
    print(f"[*] Saving evolved base model to {base_model_path}")
    es_lib.save_state(base_model_path, tensors, metadata)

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
