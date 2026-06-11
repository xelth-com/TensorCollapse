#!/usr/bin/env python3
import subprocess
import os
import sys

# Windows flag to open a new terminal window
CREATE_NEW_CONSOLE = 0x00000010

print("[*] Compiling orchestrator just in case...")
subprocess.run(["cargo", "build"])

print("[*] Launching 3 separate consoles on your desktop...")

# 1. Daemon Window
subprocess.Popen(
    ["cmd", "/k", "title Hyperdecoder Daemon && echo Starting FastAPI Daemon... && python scripts/hyperdecoder_daemon.py"],
    creationflags=CREATE_NEW_CONSOLE
)

# 2. Orchestrator Window
env = os.environ.copy()
env["TC_BIND_ADDR"] = "127.0.0.1:3099"
env["TC_MOCK_FINGERPRINT"] = "1"
env["TC_ADMIN_TOKEN"] = "hunter2"
env["TC_ESPTOOL_BIN"] = "esptool"  # Windows installs as `esptool.exe`, not `esptool.py`
# Keep run workspaces so promote_success.py can harvest the winning composite.
# Trainers (train_rlhf.py / train_ab.py) sweep stale ones each iteration.
env["TC_KEEP_WORKSPACE"] = "1"
# Prefer local embeddings from the daemon (graceful fallback to Jina/hash if
# sentence-transformers is not installed).
env["TC_EMBED_URL"] = "http://127.0.0.1:8000/embed"
subprocess.Popen(
    ["cmd", "/k", "title Rust Orchestrator && echo Starting Axum Server... && cargo run"],
    env=env,
    creationflags=CREATE_NEW_CONSOLE
)

# 3. Client Window
subprocess.Popen(
    ["cmd", "/k", "title E2E Client && python scripts/run_e2e_client.py"],
    creationflags=CREATE_NEW_CONSOLE
)

print("[+] Done! 3 windows should have popped up.")
