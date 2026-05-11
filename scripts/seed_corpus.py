#!/usr/bin/env python3
"""
TensorCollapse Seed Corpus Generator
Automates the ingestion of dummy skills into the local Tensor Vault
to facilitate end-to-end testing of composition and retrieval.
"""

import os
import json
import urllib.request
import urllib.error
import tempfile

API_URL = os.environ.get("TC_API_URL", "http://127.0.0.1:3000/ingest")
ADMIN_TOKEN = os.environ.get("TC_ADMIN_TOKEN", "")

# 5 basic skills to populate the vault
SKILLS =[
    {"name": "gpio_blink", "isa": "rv32imc", "deps": ["gpio", "timer"]},
    {"name": "timer_isr", "isa": "rv32imc", "deps": ["timer", "plic"]},
    {"name": "uart_tx", "isa": "rv32imc", "deps": ["uart"]},
    {"name": "i2c_read", "isa": "rv32imc", "deps": ["i2c"]},
    {"name": "spi_dma", "isa": "rv32imc", "deps": ["spi", "dma"]},
]

def main():
    print(f"[*] Seeding Tensor Vault via {API_URL}")
    if not ADMIN_TOKEN:
        print("[!] Warning: TC_ADMIN_TOKEN not set. API calls may fail if secured.")

    headers = {
        "Content-Type": "application/json",
    }
    if ADMIN_TOKEN:
        headers["Authorization"] = f"Bearer {ADMIN_TOKEN}"

    success_count = 0
    for skill in SKILLS:
        # We need a dummy binary that passes the 16-byte sanity check AND is unique per skill
        # so the mock fingerprint generator produces distinct embeddings for semantic search.
        dummy_bin_content = b'\x13\x00\x00\x00' * 8 + skill["name"].encode('utf-8')

        with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as tmp_bin:
            tmp_bin.write(dummy_bin_content)
            tmp_bin_path = tmp_bin.name

        payload = {
            "name": skill["name"],
            "bin_path": tmp_bin_path,
            "target_isa": skill["isa"],
            "peripheral_deps": skill["deps"]
        }

        req = urllib.request.Request(
            API_URL,
            data=json.dumps(payload).encode('utf-8'),
            headers=headers,
            method='POST'
        )

        try:
            with urllib.request.urlopen(req) as response:
                res_body = json.loads(response.read().decode('utf-8'))
                print(f"[+] Ingested '{skill['name']}': {res_body.get('status')}")
                success_count += 1
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode('utf-8')
            print(f"[-] Failed to ingest '{skill['name']}': HTTP {e.code} - {err_msg}")
        except Exception as e:
            print(f"[-] Request failed for '{skill['name']}': {e}")
        finally:
            os.unlink(tmp_bin_path)

    print(f"\n[*] Seeded {success_count}/{len(SKILLS)} skills successfully.")

if __name__ == "__main__":
    main()
