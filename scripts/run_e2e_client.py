#!/usr/bin/env python3
import urllib.request
import json
import time
import subprocess
import os

print("--- WAITING FOR SERVERS TO BOOT (5 seconds) ---")
time.sleep(5)

print("\n--- RE-INGESTING HARDWARE SEED ---")
os.environ["TC_API_URL"] = "http://127.0.0.1:3099/ingest"
os.environ["TC_ADMIN_TOKEN"] = "hunter2"
subprocess.run(["python", "scripts/ingest_hardware_seeds.py", "--project", "../esp32c5-seed-testbed", "--name", "ftm_tracker", "--isa", "rv32imac"])

print("\n--- EXECUTING TCL PLAN (LATENT COLLAPSE) ---")
url = "http://127.0.0.1:3099/execute"
headers = {
    "Authorization": "Bearer hunter2",
    "Content-Type": "text/plain"
}
tcl_payload = '(plan :intent "Give me FTM capabilities" :target (:isa "rv32imac") :steps ((retrieve :query "wifi ftm tracker" :k 1) (compose :method "ties") (lower) (verify :on "qemu") (flash :device "COM6")))'

print(f"Payload: {tcl_payload}")
req = urllib.request.Request(url, data=tcl_payload.encode('utf-8'), headers=headers, method='POST')

try:
    with urllib.request.urlopen(req) as response:
        res = response.read().decode('utf-8')
        print(f"\n[+] SUCCESS!\nResponse:\n{res}")
except Exception as e:
    print(f"\n[-] Request failed: {e}")

print("\nAll done! You can close this window now.")
