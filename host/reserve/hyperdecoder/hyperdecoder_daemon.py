#!/usr/bin/env python3
"""
TensorCollapse Hyperdecoder Daemon — RESERVE COPY (Consilium R3 / D5).

PARKED, NOT DELETED. This is the neural (PyTorch MLP) decoder daemon. The
default pipeline now runs scripts/hyperdecoder_daemon.py, which is torch-free
and serves the designed identity decoder only. See RESERVE.md next to this file
for why it was parked and the exact command to resurrect it.

Persistent FastAPI service to avoid PyTorch cold-starts during the Lowering phase.

Two decoder modes (TC_DECODER_MODE):
  designed (recommended, Consilium R2): the latent's first 6 dims ARE the
           decoder params (identity). Smooth, interpretable, zero training.
  mlp      (legacy): a frozen seed-42 MLP projects 256 -> 6. Untrained random map.

The collapse map and MLIR emission live in behavior.py so the daemon, the
sim optimizer (train_sim.py), and the schema composer all agree byte-for-byte.

Optional /embed endpoint serves local text embeddings via sentence-transformers
(if installed), letting the orchestrator drop the Jina dependency
(TC_EMBED_URL=http://127.0.0.1:8000/embed).
"""

import os
import sys

# behavior.py stays in scripts/ (schema is primary and shared); reach it from
# this reserve location: host/reserve/hyperdecoder/ -> <repo>/scripts
_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
sys.path.insert(0, os.path.join(_REPO_ROOT, "scripts"))

import torch
import torch.nn as nn
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import uvicorn
from safetensors.torch import load_file

import behavior

app = FastAPI(title="TensorCollapse Hyperdecoder")

DECODER_MODE = os.environ.get("TC_DECODER_MODE", "mlp").lower()


class HyperdecoderNetwork(nn.Module):
    def __init__(self, latent_dim=256, output_params=behavior.PARAM_COUNT):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(latent_dim, 128), nn.GELU(),
            nn.Linear(128, 64), nn.GELU(),
            nn.Linear(64, output_params)
        )
    def forward(self, x): return self.net(x)


# Deterministic initialization for the legacy MLP mode
torch.manual_seed(42)
model = HyperdecoderNetwork()
model.eval()


class DecodeRequest(BaseModel):
    input_path: str


@app.post("/decode", response_class=PlainTextResponse)
def decode(req: DecodeRequest):
    if not os.path.exists(req.input_path):
        raise HTTPException(status_code=404, detail="Input safetensors not found")

    tensors = load_file(req.input_path)
    latent_tensor = tensors.get("latent_manifold", next(iter(tensors.values())))

    if DECODER_MODE == "designed":
        # Identity decoder: first 6 latent dims are the params directly.
        schema, params = behavior.designed_decode(latent_tensor)
    else:
        with torch.no_grad():
            if latent_tensor.dim() == 1:
                latent_tensor = latent_tensor.unsqueeze(0)
            params = model(latent_tensor).flatten().tolist()
        schema = behavior.collapse_params_to_schema(params)

    return behavior.schema_to_mlir(schema, params)


# ---------------------------------------------------------------------------
# Optional local embedding service (replaces Jina when TC_EMBED_URL is set on
# the orchestrator). Lazy-loaded so the daemon works without the dependency.
# ---------------------------------------------------------------------------

_embed_model = None
_embed_error = None


class EmbedRequest(BaseModel):
    text: str


def _get_embed_model():
    global _embed_model, _embed_error
    if _embed_model is None and _embed_error is None:
        try:
            from sentence_transformers import SentenceTransformer
            model_name = os.environ.get("TC_EMBED_MODEL", "all-MiniLM-L6-v2")
            print(f"[*] Loading local embedding model '{model_name}' (first call only)...")
            _embed_model = SentenceTransformer(model_name)
        except Exception as e:  # ImportError or download failure
            _embed_error = str(e)
    return _embed_model


@app.post("/embed")
def embed(req: EmbedRequest):
    model = _get_embed_model()
    if model is None:
        raise HTTPException(
            status_code=503,
            detail=f"Local embeddings unavailable ({_embed_error}). "
                   "Install with: pip install sentence-transformers",
        )
    vector = model.encode(req.text[:8000], normalize_embeddings=True)
    return {"embedding": [float(v) for v in vector]}


if __name__ == "__main__":
    print(f"[*] Starting Hyperdecoder Daemon on port 8000 (decoder mode: {DECODER_MODE})...")
    uvicorn.run(app, host="127.0.0.1", port=8000)
