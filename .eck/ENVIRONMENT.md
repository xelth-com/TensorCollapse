# ENVIRONMENT

project_type: rust
agent_id: local_dev
rust_edition: "2024"

## Runtime Environment Variables

### Server config
- `TC_BIND_ADDR` — TCP socket the Axum server binds to. Default: `0.0.0.0:3000`
- `TC_VAULT_DIR` — absolute or relative path to the read-only skill vault. Default: `tensor_cloud/skills`
- `TC_KEEP_WORKSPACE` — set to `1` or `true` to disable per-request workspace cleanup (debug only). Default: unset (GC enabled)

### Subprocess config
- `TC_PYTHON_BIN` — name/path of the Python interpreter used to invoke `scripts/hyperdecoder.py`. Default: `python3`

### Behavior search / decoder (Consilium R3 / D5)
- `TC_OPTIMIZER` — TC_BEHAVIOR search strategy: `random` (default) | `grid` | `es`. The `(1+1)-ES` is in reserve behind this flag; compare any time with `python scripts/compare_optimizers.py`
- `TC_DECODER_MODE` — `designed` (default, and the only mode `scripts/hyperdecoder_daemon.py` serves; torch-free identity decoder). `mlp` requires the reserve daemon `host/reserve/hyperdecoder/hyperdecoder_daemon.py` — see its `RESERVE.md`
- `TC_GRID_POINTS` / `TC_GRID_SHRINK` — coarse-to-fine lattice tuning for `TC_OPTIMIZER=grid`. Defaults: `9`, `0.34`

### Third-party APIs
- `JINA_API_KEY` — Jina Embeddings v2 API key. If unset, `embed_text` returns a dummy `[0.1; 768]` vector (sufficient for boot but renders semantic retrieval degenerate)

## Internal constants (not env-configurable yet)
- QEMU command: `qemu-system-riscv32 -nographic -machine virt -bios none -kernel <bin> -d in_asm,cpu`
- QEMU timeout: 5 seconds
- Hyperdecoder timeout: 60 seconds
- Trace truncation before embedding: 8000 chars
- Embedding dimension: 768
- Skill name regex: `[a-zA-Z0-9_-]+`
- Flash device regex: `[a-zA-Z0-9/_-]+`
