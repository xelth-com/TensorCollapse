#!/usr/bin/env python3
"""
Phase 4 offline regression test (no hardware required).

Exercises the full learning loop against a real orchestrator instance with an
isolated temp vault:

  1. boot orchestrator (mock fingerprints, kept workspaces, port 3777)
  2. ingest a skill
  3. negative path : POST telemetry -> fleet_optimizer -> assert ES rejection
                     (mean preserved, sigma decayed, candidate resampled,
                      watermark deduped)
  4. execute TCL plan (retrieve -> compose -> lower -> verify) -> kept workspace
  5. positive path : promote_success -> assert ES promotion (mean <- candidate,
                     sigma grew) + vault skill (latent/delta/manifest) + the
                     manifest parses as TOML
  6. dedup check   : fleet_optimizer again -> no double-apply

Prerequisites:
  - cargo build done (target/debug/tensor_collapse.exe exists)
  - Hyperdecoder daemon running on :8000 (python scripts/hyperdecoder_daemon.py)

Run: python scripts/test_phase4_e2e.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch
from safetensors.torch import save_file

import es_lib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 3777
TOKEN = "phase4-test-token"
BASE_URL = f"http://127.0.0.1:{PORT}"


def http(method, path, payload=None, raw=None):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw.encode()
        headers["Content-Type"] = "text/plain"
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


def main():
    exe = os.path.join(REPO_ROOT, "target", "debug", "tensor_collapse.exe")
    if not os.path.exists(exe):
        exe = os.path.join(REPO_ROOT, "target", "debug", "tensor_collapse")
    if not os.path.exists(exe):
        sys.exit("[-] Build the orchestrator first: cargo build")

    try:
        urllib.request.urlopen("http://127.0.0.1:8000/docs", timeout=2)
    except Exception:
        sys.exit("[-] Hyperdecoder daemon is not running on :8000. Start it first.")

    tmp = tempfile.mkdtemp(prefix="tc_phase4_")
    vault = os.path.join(tmp, "skills")
    os.makedirs(vault)
    base_path = os.path.join(vault, "base_model.safetensors")
    torch.manual_seed(123)
    save_file({"latent_manifold": torch.randn((1, 256)) * 0.01}, base_path)

    env = os.environ.copy()
    env.update({
        "TC_BIND_ADDR": f"127.0.0.1:{PORT}",
        "TC_VAULT_DIR": vault,
        "TC_MOCK_FINGERPRINT": "1",
        "TC_ADMIN_TOKEN": TOKEN,
        "TC_KEEP_WORKSPACE": "1",
    })
    server = subprocess.Popen([exe], env=env, cwd=REPO_ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                http("GET", "/skills")
                break
            except Exception:
                time.sleep(0.5)
        else:
            sys.exit("[-] Orchestrator never came up.")
        print("[1] Orchestrator up with isolated temp vault.")

        # --- ingest a skill (mock fingerprint) -------------------------------
        res = http("POST", "/ingest", payload={
            "name": "test_skill", "bin_path": "dummy.bin",
            "target_isa": "rv32imac", "peripheral_deps": ["gpio"]})
        assert res["status"] == "success", res
        print("[2] Skill ingested.")

        # --- negative path ----------------------------------------------------
        _, meta0 = es_lib.load_state(base_path)
        t0, m0 = es_lib.load_state(base_path)
        cand0 = t0[es_lib.LATENT_KEY].clone()
        mean0, sigma0, gen0 = es_lib.get_es(t0, m0)

        http("POST", "/telemetry", payload={
            "run_id": "test-neg-1", "device_id": "offline-test",
            "crash_pc": "HUMAN_REJECTION", "trace_log": "test rejection"})

        opt_env = os.environ.copy()
        opt_env.update({"TC_API_URL_TELEMETRY": f"{BASE_URL}/telemetry",
                        "TC_ADMIN_TOKEN": TOKEN, "TC_VAULT_DIR": vault})
        r = subprocess.run([sys.executable, os.path.join(REPO_ROOT, "scripts", "fleet_optimizer.py")],
                           env=opt_env, cwd=REPO_ROOT)
        assert r.returncode == 0

        t1, m1 = es_lib.load_state(base_path)
        mean1, sigma1, gen1 = es_lib.get_es(t1, m1)
        cand1 = t1[es_lib.LATENT_KEY]
        assert torch.allclose(mean1, mean0, atol=1e-6), "rejection must NOT move the mean"
        assert sigma1 < sigma0, "rejection must shrink sigma"
        assert not torch.allclose(cand1, cand0, atol=1e-6), "rejection must resample the candidate"
        assert "test-neg-1" in json.loads(m1["processed_run_ids"]), "watermark missing run_id"
        print(f"[3] Negative path OK: sigma {sigma0:.4f} -> {sigma1:.4f}, mean preserved, candidate resampled.")

        # --- plan execution (no flash) ----------------------------------------
        plan = ('(plan :intent "test" :target (:isa "rv32imac") '
                ':steps ((retrieve :query "test skill" :k 1) (compose :method "ties") '
                '(lower) (verify :on "qemu")))')
        res = http("POST", "/execute", raw=plan)
        assert res["status"] == "success", res
        run_id = res["run_id"]
        workspace = os.path.join(tmp, "runs", run_id)
        assert os.path.isdir(workspace), "workspace must be kept (TC_KEEP_WORKSPACE=1)"
        assert os.path.exists(os.path.join(workspace, "composite_output.safetensors"))
        print(f"[4] Plan executed, workspace kept (run {run_id[:8]}...).")

        with open(os.path.join(tmp, "last_run.json"), "w") as f:
            json.dump({"run_id": run_id}, f)

        # --- positive path ----------------------------------------------------
        r = subprocess.run([sys.executable, os.path.join(REPO_ROOT, "scripts", "promote_success.py"),
                            "--name", "test_win", "--description", "offline regression win"],
                           env=opt_env, cwd=REPO_ROOT)
        assert r.returncode == 0

        t2, m2 = es_lib.load_state(base_path)
        mean2, sigma2, gen2 = es_lib.get_es(t2, m2)
        assert torch.allclose(mean2, t2[es_lib.LATENT_KEY], atol=1e-6), "promotion: mean must equal candidate"
        assert torch.allclose(mean2, cand1, atol=1e-6), "promotion: mean must be the evaluated candidate"
        assert sigma2 > sigma1, "promotion must grow sigma"

        skill_dir = os.path.join(vault, "test_win")
        for fname in ("latent.safetensors", "delta.safetensors", "manifest.toml"):
            assert os.path.exists(os.path.join(skill_dir, fname)), f"missing {fname}"
        with open(os.path.join(skill_dir, "manifest.toml"), "rb") as f:
            manifest = tomllib.load(f)
        assert manifest["name"] == "test_win"
        assert isinstance(manifest["embedding"], list) and len(manifest["embedding"]) > 0
        assert all(isinstance(v, float) for v in manifest["embedding"]), "embedding must be TOML floats"
        assert not os.path.isdir(workspace), "winner workspace must be consumed"
        print(f"[5] Positive path OK: sigma {sigma1:.4f} -> {sigma2:.4f}, skill 'test_win' in vault, manifest valid.")

        # --- watermark dedup ---------------------------------------------------
        r = subprocess.run([sys.executable, os.path.join(REPO_ROOT, "scripts", "fleet_optimizer.py")],
                           env=opt_env, cwd=REPO_ROOT, capture_output=True, text=True)
        t3, m3 = es_lib.load_state(base_path)
        mean3, sigma3, _ = es_lib.get_es(t3, m3)
        assert torch.allclose(mean3, mean2, atol=1e-6) and abs(sigma3 - sigma2) < 1e-9, \
            "second optimizer run must be a no-op (telemetry consumed / deduped)"
        print("[6] Dedup OK: re-running the optimizer changed nothing.")

        print("\nPHASE4_E2E_OK: all assertions passed.")
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
