# TensorCollapse

**One behavior spec. Many independent paths to silicon. Every path graded bit-exact against an oracle.**

A behavior is written once, as a small typed schema. It is then *lowered* onto real hardware
through mutually independent toolchains — and every lowering is judged byte- or bit-exact
against an executable reference. When two paths disagree, one of them is lying, and the
measurement says which.

| Lowering path | Substrate | Toolchain | Status |
|---|---|---|---|
| A | ESP32-S31 | Rust / esp-hal (git main) | builds, HW verify pending |
| B | ESP32-S31 | ESP-IDF C (master, preview) | **hardware-verified** |
| C | ESP32-S31 | Rust, raw registers, RAM-loaded (zero flash wear) | **hardware-verified** |
| D | ESP32-S31 | **compiler-free**: schema → RV32I opcodes emitted from Python — no GCC, no LLVM, no rustc | **hardware-verified**, 72/72 sim + 11/11 on silicon |
| 4 | PolarFire SoC FPGA | Verilog RTL, Libero/Synplify | **bit-exact vs golden model**, 13/13 × 2560 samples, 241 LUT (0.26 %), post-P&R 192 MHz — proven before the board arrived |

The flagship of path D speaks a real instrument protocol (InBody OpenProtocol, a 765-field
serial state machine) byte-exactly — graded against an emulator written by a *different
project*, which is itself bench-validated against real devices. Independent author,
independent oracle: the strongest evidence in the repo.

## What else lives here

- **`firmware/boards/k230-canmv/`** — a Kendryte K230 brought up as a heterogeneous node:
  vendor Linux on the big RISC-V core, a bare-metal RT payload on the little 800 MHz core
  (measured tick jitter: **mean 518 ns, max 1.19 µs** — PLC-class), and **TC-IPC**, a
  lock-free shared-memory transport between them (3 SPSC rings in a non-cacheable window,
  ~50 µs IRQ outbound). The spec carries 23 numbered amendments, each ratified only by a
  measurement on silicon — several of them by the *other* side's counter-experiments.
  The interrupt saga alone (12 payload revisions to discover that the mailbox IRQs
  physically route to one core only) is documented end to end in `little-core-rt/`.
- **`firmware/boards/korvo-s31/`** — an ESP32-S31 dev board turned programmable lab
  instrument: microSD read/write over UART, and a WiFi instrument simulator verified
  end-to-end into another system's ingest.
- **`firmware/boards/polarfire/`** — the FPGA path: a sinc³ sigma-delta decimator with a
  Python golden model validated against the closed-form CIC transfer function
  (DC gain = R³ exact, datapath reproduced bit-exact mod 2^W), headless Libero TCL flow.
- **`firmware/boards/observer/`** — the two-board loop: one ESP32-C5 runs a behavior,
  a second one watches its pins and reports measured reality back to the host.
  Automatic reward, no human in the loop.
- **`scripts/`** — the host side: schema, analytic simulator, oracles, optimizers
  (with a 900-seed comparison harness that retired our own evolution strategy:
  grid search beat it 900/900 vs 810/900 at 1/160th the wall clock), fleet tooling.

## The method is the product

This project is developed by a solo human directing AI agents, and its distinguishing
discipline is **adversarial verification between independent witnesses**:

- Two separate AI-agent projects co-develop the K230 node and are *encouraged* to refute
  each other's conclusions with counter-experiments. Several "settled" verdicts were
  overturned exactly this way.
- Architecture reviews are run as a **Consilium**: the same self-contained brief goes to
  ~9 frontier models from competing labs, independently; answers are tallied, follow-ups
  confront each seat with its own contradictions, and rigged-by-construction study
  designs get caught and rejected. Full transcripts of three rounds: `.eck/files/Consilium*`.
- The next experiment is **pre-registered before it runs**
  (`.eck/files/DEFECT_STUDY_PREREG.md`): seeded defects, a committed metric, a committed
  threshold, and the retirement decisions each outcome triggers — so the result cannot be
  rationalized after the fact.

## Honest status

The project began as a latent-to-silicon synthesizer (a 256-dim latent space, a neural
decoder, evolution strategies). Round 2 of the Consilium said *design the map, don't
train it* — that advice was executed completely, and it quietly deleted every learned
component from the shipping path. Round 3 confronted this head-on: the panel voted
8/1/0 to **redefine** the learned component's job (adversarial test-vector generation in
the toolchain) rather than train or bury it. The neural machinery is parked in
`host/reserve/`, restorable, with the measurements that parked it. A 90-day clock is
running: either the closed measurement→behavior→silicon→observation loop produces the
research result it was built for, or the project renames itself and says so out loud.

That clock, the confessions, and the tallies are all in the repo. If you read one file,
read `.eck/files/Consilium3_Verdict.md`.

## License

MIT. The hardware it runs on is listed in `firmware/boards/README.md`; nothing here
requires equipment beyond hobbyist dev boards — the FPGA results were produced entirely
in simulation and synthesis before the board existed on our desk.
