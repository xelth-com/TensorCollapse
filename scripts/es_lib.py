#!/usr/bin/env python3
"""
TensorCollapse Evolution Strategy core ((1+1)-ES with 1/5th-style step adaptation).

Replaces the old "uniform -= lr" pseudo-gradient with a real scalar-reward
optimizer over the latent manifold. The decoder (Hyperdecoder) stays frozen;
learning moves the latent coordinate z.

State layout inside base_model.safetensors:
  tensors:
    latent_manifold   -- the CANDIDATE z the pipeline evaluates next
  metadata (string->string, safetensors):
    es_mean           -- JSON list[float], current ES mean (best accepted point)
    es_sigma          -- float as str, current exploration step size
    es_generation     -- int as str, generation counter
    processed_run_ids -- telemetry watermark (owned by fleet_optimizer, untouched here)

Semantics:
  reject_step  -- candidate failed: keep mean, shrink sigma, sample a fresh candidate
  promote_step -- candidate won: mean <- candidate, grow sigma (encourage exploration
                  from the newly conquered point)

Windows note: tensors loaded via safetensors are mmap-backed; we clone on load so
os.replace() of the same file does not hit `os error 1224` (see TECH_DEBT.md).
"""

import json
import os

import torch
from safetensors import safe_open
from safetensors.torch import save_file, load_file

LATENT_KEY = "latent_manifold"
LATENT_DIM = 256

SIGMA_INIT = float(os.environ.get("TC_ES_SIGMA_INIT", "0.08"))
SIGMA_MIN = float(os.environ.get("TC_ES_SIGMA_MIN", "0.005"))
SIGMA_MAX = float(os.environ.get("TC_ES_SIGMA_MAX", "0.6"))
SIGMA_DECAY = float(os.environ.get("TC_ES_SIGMA_DECAY", "0.82"))
SIGMA_GROW = float(os.environ.get("TC_ES_SIGMA_GROW", "1.35"))


def _clamp_sigma(sigma):
    return max(SIGMA_MIN, min(SIGMA_MAX, sigma))


def load_state(base_model_path):
    """Returns (tensors: dict[str, Tensor] (cloned), metadata: dict[str, str]).

    If the base model does not exist, initializes a fresh blank-slate manifold
    (same convention as init_base_model.py)."""
    if os.path.exists(base_model_path):
        tensors = {k: v.clone() for k, v in load_file(base_model_path).items()}
        with safe_open(base_model_path, framework="pt") as f:
            metadata = dict(f.metadata() or {})
    else:
        tensors = {LATENT_KEY: torch.randn((1, LATENT_DIM), dtype=torch.float32) * 0.01}
        metadata = {}

    if LATENT_KEY not in tensors:
        raise ValueError(
            f"Base model at {base_model_path} has no '{LATENT_KEY}' tensor. "
            "Re-run scripts/init_base_model.py."
        )
    return tensors, metadata


def save_state(base_model_path, tensors, metadata):
    """Atomic save: tmp file + os.replace (crash-safe, watermark-compatible)."""
    os.makedirs(os.path.dirname(os.path.abspath(base_model_path)), exist_ok=True)
    tmp_path = base_model_path + ".tmp"
    save_file(tensors, tmp_path, metadata=metadata)
    os.replace(tmp_path, base_model_path)


def get_es(tensors, metadata):
    """Extracts (mean: Tensor, sigma: float, generation: int) from state.

    First call (no es_mean yet): the mean is initialized to the current
    candidate, i.e. the pre-existing manifold becomes generation 0."""
    candidate = tensors[LATENT_KEY]

    raw_mean = metadata.get("es_mean")
    if raw_mean is not None:
        mean = torch.tensor(json.loads(raw_mean), dtype=torch.float32).reshape(candidate.shape)
    else:
        mean = candidate.clone()

    sigma = float(metadata.get("es_sigma", SIGMA_INIT))
    if sigma != sigma or sigma <= 0.0:  # NaN / nonsense guard
        sigma = SIGMA_INIT
    sigma = _clamp_sigma(sigma)

    try:
        generation = int(metadata.get("es_generation", "0"))
    except ValueError:
        generation = 0

    return mean, sigma, generation


def put_es(tensors, metadata, mean, sigma, generation, candidate=None):
    """Writes ES variables back into (tensors, metadata) in place."""
    if candidate is not None:
        tensors[LATENT_KEY] = candidate
    metadata["es_mean"] = json.dumps([round(float(x), 8) for x in mean.flatten().tolist()])
    metadata["es_sigma"] = repr(_clamp_sigma(sigma))
    metadata["es_generation"] = str(generation)


def sample_candidate(mean, sigma):
    """mean + sigma * N(0, I) — an exploration offspring."""
    return mean + sigma * torch.randn_like(mean)


def reject_step(tensors, metadata, n_rejections=1):
    """Candidate was rejected (crash or human 'N').

    Shrinks sigma once per rejection (compounding), keeps the mean, and samples
    ONE fresh candidate (intermediate samples were never evaluated, so sampling
    more than once would be wasted randomness).

    Returns (candidate, sigma, generation) after the step."""
    mean, sigma, generation = get_es(tensors, metadata)

    for _ in range(max(1, n_rejections)):
        sigma = _clamp_sigma(sigma * SIGMA_DECAY)

    candidate = sample_candidate(mean, sigma)
    generation += 1
    put_es(tensors, metadata, mean, sigma, generation, candidate=candidate)
    return candidate, sigma, generation


def promote_step(tensors, metadata):
    """Candidate was accepted (human 'y' / measured success).

    mean <- candidate, sigma grows to keep exploring from the new point.
    Returns (mean, sigma, generation) after the step."""
    mean, sigma, generation = get_es(tensors, metadata)
    candidate = tensors[LATENT_KEY]

    mean = candidate.clone()
    sigma = _clamp_sigma(sigma * SIGMA_GROW)
    generation += 1
    put_es(tensors, metadata, mean, sigma, generation, candidate=candidate)
    return mean, sigma, generation


def accept_winner(tensors, metadata, winner):
    """Preference variant (A/B loop): an externally chosen winner z becomes
    both the new mean and the new candidate. Sigma grows mildly."""
    mean, sigma, generation = get_es(tensors, metadata)
    winner = winner.reshape(tensors[LATENT_KEY].shape).clone()

    sigma = _clamp_sigma(sigma * 1.1)
    generation += 1
    put_es(tensors, metadata, winner, sigma, generation, candidate=winner)
    return winner, sigma, generation
