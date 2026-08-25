# 🚩 ACTIVE ROADMAP: TensorCollapse

## Phase 1: Bootstrapping the Safety Floor (COMPLETED)
- [x] **MLIR Backbone:** Setup MLIR + emitc targeting `rv32imc` and verify compilation logic.
- [x] **Fingerprint Encoder:** Build async Rust harness to run binaries in QEMU, capture the trace, and embed via Jina.
- [x] **TCL Prototype:** Implement the Rust/Axum orchestrator supporting schema-validated S-expression DSL parsing (`retrieve`, `compose`, `lower`, `verify`, `flash`).
- [x] **Environment Config:** Configurable vault storage and connection pooling via Axum `AppState`.

## Phase 2: Hyperdecoder & Task Arithmetic (COMPLETED)
- [x] Implement Linear Task Arithmetic logic in Rust using `candle-core` to merge `.safetensors`.
- [x] Integrate python subprocess lowering simulating Hyperdecoder mapping to MLIR.
- [x] **Semantic Retrieval:** Execute cosine similarity search over `Behavioral Fingerprints` in local vault.
- [x] **Execution Workspaces:** Isolate execution paths to `tensor_cloud/runs/<UUID>` to prevent concurrency hazard.

## Phase 3: Hardware-in-the-Loop & Maturation (IN PROGRESS)
- [x] Integrate actual Physical Flashing toolchain (`esptool.py` via `TclStep::Flash`, default chip `esp32c5`, override via `TC_ESPTOOL_CHIP`).
- [x] Replace Python mock with a real PyTorch Hyperdecoder (MVP Tensor-to-MLIR bridge implemented).
- [x] Real Compiler Backend (Transpile MLIR to Rust, package via espflash).
- [x] Initialize Base Model (Latent Space Manifold definition).
- [x] Semantic Skill Encoder (Derive non-zero deltas from Behavioral Fingerprints).
- [x] Persistent Hyperdecoder Daemon (FastAPI) to eliminate 34s cold-start.
- [x] Implement Fleet Learning (Batch failure telemetry collection for offline fine-tuning).
- [x] Human Feedback (RLHF) Loop integrated via `human_feedback.py`.
- [x] Interactive RLHF Trainer (Automated DOOM LOOP for hardware evolution).
- [x] Seed Corpus Generation Pipeline (Bridge external bare-metal compilation with Vault ingestion via `scripts/ingest_hardware_seeds.py`).

## Phase 4: Real Learning (IN PROGRESS)
- [x] **Smooth Collapse Map:** 5 pin logits (argmax) + sigmoid-bounded period channel replace the chaotic `abs % 5` mapping. Decoder `output_params=6`. Verified: period varies 1ms/step along latent paths, zero chaotic pin flips (`validate_interpolation.py`).
- [x] **Behavior Schema:** named `TC_BEHAVIOR` JSON (pin_index, period_ms, logits, raw params) carried inside the Behavioral IR; `compile_backend.py` consumes fields, not regexed floats. Legacy `dense<>` fallback retained.
- [x] **Evolution Strategy optimizer:** (1+1)-ES over the latent z (`scripts/es_lib.py`), replacing the uniform `-= lr` drift. Rejection: mean preserved, sigma decays, candidate resampled. State lives in base_model.safetensors metadata.
- [x] **Save-on-Success:** `promote_success.py` — ES promotion (mean ← winner, sigma grows) + vault skill (absolute `latent.safetensors` snapshot, compose-compatible `delta.safetensors`, manifest with description+embedding).
- [x] **A/B Preference Trainer:** `train_ab.py` — pairwise RLHF across both ESP32-C5 boards (COM6 vs COM7).
- [x] **Local Embedding Endpoint:** daemon `/embed` (optional sentence-transformers) + `TC_EMBED_URL` priority branch in `fingerprint.rs` (local → Jina → hash fallback).
- [x] **Offline Phase-4 regression test:** `scripts/test_phase4_e2e.py` (negative path, plan execution, positive path, watermark dedup — no hardware needed).
- [ ] **Hardware validation:** run `train_rlhf.py` / `train_ab.py` against the physical 2-board fleet.

## Phase 5: Consilium R2 Corrections (IN PROGRESS)
Driven by the 9-model Consilium Round 2 panel (`.eck/files/Consilium2.md`). Near-unanimous: schema is the real representation, design the map (don't train the random MLP), move the optimizer off 256D and off hardware, build the observer board.
- [x] **Canonical behavior schema (`scripts/behavior.py`):** single source of truth — collapse map, DESIGNED decoder (first-6-latent-dims = params, identity, zero training), analytic simulator, reward, schema↔MLIR, schema-level composition. Daemon, sim optimizer, composer, promoter all import it.
- [x] **Designed decoder mode:** daemon `TC_DECODER_MODE=designed` bypasses the frozen random MLP. Verified end-to-end: a target schema round-trips through `/decode` exactly.
- [x] **Sim-in-the-loop optimizer (`scripts/train_sim.py`):** (1+1)-ES in the 6-D designed latent against the analytic reward — thousands of evals/sec, hardware reserved for final validation. Cuts ~50-150 HW flashes → 1-5. Measured benchmark: ES median 43 evals to pin=2/500±50ms (random baseline 66); exposes that argmax-pin-in-latent occasionally stalls (→ direct schema search is cleaner; now measurable, not guessed).
- [x] **Schema-level composition (`scripts/compose_skills.py`):** `compose(schema_a, schema_b)` (blend/faster/on_pin_b) — composition lives at the schema level (latent TIES stays as the research experiment). Produces flashable IR; never-seen behaviors synthesized from two parents.
- [x] **Vault stores schema as PRIMARY (`promote_success.py`):** `schema.json` (pin, period) is the durable, decoder-independent ground truth; latent snapshot + delta demoted to secondary (they go stale when the decoder changes — "graveyard of lottery tickets" fix).
- [x] **Observer firmware MVP (`firmware/observer_main.rs`):** single-board self-loopback (drive OUT→jumper→IN, measure own square wave) — validates the closed-loop-verification stack before wiring board 2. Emits `TCOBS {...}` JSON over UART. Compiles clean on esp-hal 1.1.1 (2026-07-07, `tc-observer-build`), `.bin` packaged via espflash.
- [x] **Observer host (`scripts/observer_host.py`):** parses `TCOBS` lines → behavioral fingerprint + dense scalar reward (replaces human y/N → unattended evolution). Selftest passes offline.
- [x] **Offline Phase-5 regression (`scripts/test_phase5.py`):** behavior, sim-ES convergence, MLIR round-trip, compose, observer parsing — all no-hardware.
- [ ] **Observer firmware hardware bring-up:** compile ✅ (clean on esp-hal 1.1.1, `.bin` at `../tc-observer-build/observer_firmware.bin`) + one-command flash/verify script ✅ (`scripts/bring_up_observer.py`, offline selftest green). REMAINING (needs operator): plug board into USB (COM6), jumper GPIO4→GPIO5, run `python scripts/bring_up_observer.py --port COM6` → expect `OBSERVER_BRINGUP_OK` (<0.1% period, ±2pp duty).
- [ ] **Two-board automatic reward:** wire COM7 observer → COM6 actor, close the loop unattended overnight.
- [ ] **Decoder training (deferred):** only once behavior space exceeds ~8-20 coupled dims; train on FREE synthetic schema data in sim, then the midpoint-interpolation experiment on silicon (core-hypothesis validation). The strategic A/B fork (ship designed-map demo vs test the radical learned-manifold thesis) is recorded in memory `consilium2-verdict`.

## Consilium R3 decisions (Dmytro, 2026-08-25)

- **D1 RENAME: deferred with a clock.** GLM's rule adopted formally: by **2026-11-23**
  the closed measurement→behavior→silicon→observation loop must be SPENT (observer loop
  closed + pre-registered defect study run + one learned component passing its falsifier
  of >=1 divergence per 10^3 adversarial vectors not found by hand-written suites).
  If not met -> rename out loud (candidates: tc-workbench, SchemaVerify).
- **D5 LATENT/ES/VAULT: reserve, not delete.** Hyperdecoder archived out of the active
  path but kept restorable (flag/dir, git history); ES on TC_BEHAVIOR replaced by
  random/grid search WITH a comparison harness so the swap is measurable and reversible
  ("потом сравним — если что, вернём"). Vault stays schema-primary. Learned-component
  slot redefined: adversarial vector generation, deadline inside the D1 window.
- **D6 TC_DATAPATH/1: approved**, starts after observer bring-up (order per D3 spirit).
- **D7: approved.** (a) closed-form CIC transfer validation now (free E3->E1 for the
  sinc3 result); (b) SNTP/UTC frequency transfer over C5 WiFi later, when a C5 frees up.
- **D9: approved to propose** to xelixir: byte-frozen spec, amendments ratified by
  silicon only, ownership by layer, standing adversarial cross-verification.
- **D2/D3/D4/D8 (settled by panel):** evidence-strength taxonomy; machine-enforced CI
  gate — no new substrates until the two-board loop closes; defect-study thresholds per
  DEFECT_STUDY_PREREG.md; NPU = one-day interference test then hard-park.
- **MONDAY ACTION: flash the observer.** Deadline = PolarFire shipping time.
