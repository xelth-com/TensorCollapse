#!/usr/bin/env python3
"""
TensorCollapse Hyperdecoder Daemon — DESIGNED decoder, torch-free.

Consilium R2 designed the decoder away: the latent's first 6 dims ARE the
collapse-map params (identity). Consilium R3 / D5 then moved the neural (MLP)
decoder to reserve. So the default serving path no longer imports PyTorch at
all — it reads the composite safetensors with safetensors.numpy and runs
behavior.designed_decode. Cold start is a few hundred ms instead of seconds.

The collapse map and MLIR emission live in behavior.py so the daemon, the
sim optimizer (train_sim.py), and the schema composer all agree byte-for-byte.

TC_DECODER_MODE:
  designed  (default, and the only mode served here)
  mlp       refused with a 501 that points at the reserve daemon:
            host/reserve/hyperdecoder/hyperdecoder_daemon.py (see its RESERVE.md)

Optional /embed endpoint serves local text embeddings via sentence-transformers
(if installed), letting the orchestrator drop the Jina dependency
(TC_EMBED_URL=http://127.0.0.1:8000/embed). Lazy-loaded — absent by default.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import uvicorn
from safetensors.numpy import load_file

import behavior

app = FastAPI(title="TensorCollapse Hyperdecoder (designed)")

DECODER_MODE = os.environ.get("TC_DECODER_MODE", "designed").lower()

RESERVE_HINT = (
    "The neural (MLP) decoder is in reserve, not on the default path. "
    "Run it instead: python host/reserve/hyperdecoder/hyperdecoder_daemon.py "
    "with TC_DECODER_MODE=mlp (see host/reserve/hyperdecoder/RESERVE.md)."
)


class DecodeRequest(BaseModel):
    input_path: str


@app.post("/decode", response_class=PlainTextResponse)
def decode(req: DecodeRequest):
    if DECODER_MODE != "designed":
        raise HTTPException(status_code=501, detail=RESERVE_HINT)
    if not os.path.exists(req.input_path):
        raise HTTPException(status_code=404, detail="Input safetensors not found")

    tensors = load_file(req.input_path)
    latent = tensors.get("latent_manifold", next(iter(tensors.values())))

    # Identity decoder: the first 6 latent dims are the params directly.
    schema, params = behavior.designed_decode(latent)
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
    if DECODER_MODE != "designed":
        print(f"[!] TC_DECODER_MODE={DECODER_MODE}: {RESERVE_HINT}")
    print(f"[*] Starting Hyperdecoder Daemon on port 8000 "
          f"(decoder mode: {DECODER_MODE}, torch-free)...")
    uvicorn.run(app, host="127.0.0.1", port=8000)
