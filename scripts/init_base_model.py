#!/usr/bin/env python3
"""
TensorCollapse: Genesis Script
Initializes the base_model.safetensors which defines the dimensions
of our continuous latent representation space.
"""

import os
import sys
try:
    import torch
    from safetensors.torch import save_file
except ImportError:
    print("Error: Missing torch or safetensors.", file=sys.stderr)
    sys.exit(1)

VAULT_DIR = os.environ.get("TC_VAULT_DIR", "tensor_cloud/skills")
LATENT_DIM = 256

def main():
    os.makedirs(VAULT_DIR, exist_ok=True)
    base_model_path = os.path.join(VAULT_DIR, "base_model.safetensors")

    print(f"[*] Initializing TensorCollapse Base Model (Latent Dim: {LATENT_DIM})")

    # We define the core latent manifold as a zero-centered normal distribution
    # This represents the "blank slate" behavioral state.
    tensors = {
        "latent_manifold": torch.randn((1, LATENT_DIM), dtype=torch.float32) * 0.01
    }

    save_file(tensors, base_model_path)
    print(f"[+] Base model successfully saved to {base_model_path}")
    print("[+] Future ingested skills will automatically match this shape.")

if __name__ == "__main__":
    main()
