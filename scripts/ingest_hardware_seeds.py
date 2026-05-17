#!/usr/bin/env python3
import os
import subprocess
import json
import urllib.request
import urllib.error
import argparse
import sys

API_URL = os.environ.get("TC_API_URL", "http://127.0.0.1:3000/ingest")
ADMIN_TOKEN = os.environ.get("TC_ADMIN_TOKEN", "hunter2")

def run_command(cmd, cwd):
    print(f"[*] Running: {' '.join(cmd)} in {cwd}")
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"[-] Compilation failed:\n{result.stderr}", file=sys.stderr)
        sys.exit(1)
    return result.stdout

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="../esp32c5-seed-testbed")
    parser.add_argument("--name", default="ftm_tracker")
    parser.add_argument("--isa", default="rv32imac")
    args = parser.parse_args()

    project_dir = os.path.abspath(args.project)
    if not os.path.exists(project_dir):
        print(f"[-] Project directory not found: {project_dir}")
        sys.exit(1)

    print(f"[*] Building bare-metal seed project at {project_dir}...")
    run_command(["cargo", "build", "--release"], cwd=project_dir)

    project_name = os.path.basename(os.path.normpath(project_dir))
    target_triple = "riscv32imac-unknown-none-elf"
    bin_path = os.path.join(project_dir, "target", target_triple, "release", project_name)

    if not os.path.exists(bin_path):
        print(f"[-] Expected binary not found at {bin_path}")
        sys.exit(1)

    print(f"[+] Build successful. Artifact: {bin_path}")
    print(f"[*] Sending ingestion request to {API_URL}...")

    headers = {"Content-Type": "application/json"}
    if ADMIN_TOKEN:
        headers["Authorization"] = f"Bearer {ADMIN_TOKEN}"

    payload = {
        "name": args.name,
        "bin_path": bin_path,
        "target_isa": args.isa,
        "peripheral_deps": ["uart", "gpio", "wifi", "ftm"]
    }

    req = urllib.request.Request(API_URL, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')

    try:
        with urllib.request.urlopen(req) as response:
            res_body = json.loads(response.read().decode('utf-8'))
            print(f"[+] Ingestion successful: {res_body.get('message')}")
    except urllib.error.HTTPError as e:
        print(f"[-] HTTP Error {e.code}: {e.read().decode('utf-8')}")
    except Exception as e:
        print(f"[-] Request failed: {e}")

if __name__ == "__main__":
    main()
