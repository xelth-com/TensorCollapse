# Path 4 — sinc³ sigma-delta decimator on PolarFire SoC (MPFS095T)

**Status: `SINC3_SIM_OK` — 13/13 vectors bit-exact vs the Python oracle, on two
independent simulators. Synthesis + place & route complete on
MPFS095T-1FCSG325E: 241 4LUT / 137 DFF / 0 MACC / 0 RAM, Fmax 192.4 MHz.
No hardware involved.**

---

## What path 4 is

Paths B, C and D lowered TensorCollapse behaviour onto *sequential* silicon —
an ESP32-S31 core running instructions, with a byte-exact software oracle
deciding whether the lowering was faithful. Path 4 keeps the verification
pattern and swaps the substrate: the target is **spatial logic**, a lattice of
LUTs and flip-flops with no instruction stream at all.

The oracle discipline is identical:

| | paths B / C / D | path 4 |
|---|---|---|
| oracle | Python / xelixir model | `golden/sinc3_model.py` |
| implementation | firmware on the S31 | `rtl/sinc3.v` |
| equality checked | byte-exact protocol frames | bit-exact output samples |
| harness | on-target, USB/serial | `vsim -c`, file-driven vectors |
| pass token | `INBODY_SYNTH_HW_OK` | `SINC3_SIM_OK` |

The workload is a **sinc³ (CIC order 3) decimator for a 1-bit sigma-delta
bitstream** — the front end that turns a raw oversampled 1-bit stream into
16-bit samples. It was chosen because it is the smallest honest example of the
thing spatial logic is *for*: an operation that is trivial per clock, absurdly
parallel, and has to happen at the input clock rate whether or not anything
else in the system is busy. A CPU cannot help with it; an FPGA does it in
0.26 % of the fabric.

### What this proves without a board

- **Behaviour** — the RTL and the Python model agree on every output sample of
  every vector, exactly, including modular wraparound and the saturation code.
  This is the same claim paths B/C/D make, and it is the claim that actually
  transfers to silicon.
- **That the oracle itself is right** — `golden/cic_closed_form.py` grades the
  model against the *analytic* CIC transfer function
  `H(z) = ((1−z^−RM)/(1−z^−1))^N`, not against a simulation. Without it,
  "RTL == model" could not distinguish a correct pair from a pair that shares a
  bug; with it, the model is pinned to mathematics that predates both. See
  [Closed-form validation](#closed-form-validation-of-the-oracle).
- **Cost** — 241 4LUTs, 137 DFFs, zero MACC blocks, zero block RAM. Real
  post-place-and-route numbers from the real device model.
- **Speed** — 192.4 MHz worst-case (slow / low-V / high-T corner), with the
  critical path identified.
- **The toolchain and the license work.** This was the first live use of the
  Libero SoC 2026.1 install and the node-locked license on this machine.
  Everything that fought back is written down in [`NOTES.md`](NOTES.md).

### What still waits for the board

- I/O: pin assignment, I/O standards, a PDC. This run let the placer choose
  pins, which is fine for characterisation and meaningless for a bitstream.
- A real clock source (PLL/CCC), reset sequencing, and the `PFSOC_INIT_MONITOR`
  handshake the Discovery Kit reference design uses.
- Integration: an actual 1-bit source (PDM mic, external modulator) and a
  consumer of `DOUT` on the MSS side (FIC / AXI).
- Bitstream generation and programming — deliberately not attempted.

---

## The design

```
DIN ─┬─► [ ∫ ]─►[ ∫ ]─►[ ∫ ] ──┬──► ÷OSR ──► [comb]─►[comb]─►[comb] ──► scale ──► DOUT[15:0]
     │   i1     i2     i3      │                c1     c2     c3       + sat
   1 bit,    input rate     every OSR-th sample          output rate = fs/OSR
```

Parameters (`OSR` is the only knob, 32…256, default 64):

| quantity | rule | OSR=64 |
|---|---|---|
| CIC DC gain `G` | `(R·M)^N = R³` | 262144 |
| `GBITS` | `ceil(3·log2 R)` | 18 |
| register width `W` | `GBITS + 1` (Hogenauer, `B_in`=1) | 19 |
| output shift | `(y << SHL) >> SHR`, aligning `R³` to 2¹⁶ | `>> 2` |

**Input convention.** `DIN=1` means +1 (positive full scale), `DIN=0` means −1.
The integrators accumulate the *unsigned* 0/1 value, which is a pure affine
change of variable (`v_pm1 = 2b − 1`) and lands the result directly in
**offset binary**. That is also what makes the classic `B_in = 1` bit-growth
bound apply.

**Arithmetic.** Every stage is `W` bits, all arithmetic modulo 2^W. Integrator
wraparound is intentional and correct — the comb chain undoes it exactly, which
is the whole point of Hogenauer's bound. The `prbs` vector exists specifically
to drive the integrators through wraparound, which a well-behaved modulator
never does.

**Output truncation — exact rule, no rounding.** `scaled = (c3 << SHL) >> SHR`,
a plain right shift (floor, toward −∞), then saturate to `0xFFFF`. `DOUT` is
16-bit offset binary: `0x0000` = −FS, `0x8000` = mid, `0xFFFF` = +FS. A signed
sample is `DOUT − 32768`; the normalized analog estimate is `DOUT/32768 − 1`.
The saturation code is reachable only by a sustained all-ones window (the
`rail_high` vector does exactly that).

**Timing.** `DIN` is consumed on every `CLK` edge where `DIN_VALID` is high;
idle cycles do not advance any state. `DOUT_VALID` pulses for one cycle every
`OSR` accepted bits.

---

## Layout

```
golden/sinc3_model.py   oracle: bit-exact sinc3 + 2nd-order SD modulator +
                        stimulus generator + self-test + RTL comparator
golden/cic_closed_form.py
                        grades the oracle against the analytic CIC transfer
                        function (DC gain, |H(f)|, nulls, droop) — no simulator
rtl/sinc3.v             synthesizable Verilog-2001, no vendor primitives
tb/tb_sinc3.v           file-driven testbench, one case per vsim invocation
vectors/                generated: *_stimulus.txt, *_golden_out.txt, *_rtl_out.txt
run_sim.sh / .bat       headless regression (self-test → vectors → sim → compare)
synth/build_sinc3.tcl   Libero SoC flow: project, SDC, synthesis, P&R, timing
synth/run_synth.sh      driver, one Libero run per target frequency
synth/parse_reports.py  Libero artifacts → results table
synth/reports/          resources, timing, Synplify log, summary.txt
NOTES.md                first-run friction log: license + Libero + Verilog traps
```

---

## How to run

Everything is headless and scripted. Nothing below opens a GUI.

### Simulation (the bit-exact check)

```sh
cd firmware/boards/polarfire/sinc3
./run_sim.sh                  # QuestaSim Pro (default)
./run_sim.sh --sim modelsim   # ModelSim Pro fallback
```

on cmd.exe: `run_sim.bat` / `run_sim.bat modelsim`.

The script (1) runs the golden model's own self-test, (2) regenerates all
vectors, (3) compiles `rtl/` + `tb/` and runs one `vsim -c` per case, (4)
diffs RTL output against golden. Prints `SINC3_SIM_OK` on success.

Model-only checks, no simulator needed:

```sh
python golden/sinc3_model.py selftest        # empirical: modulator -> model -> FFT
python golden/cic_closed_form.py             # analytic: model vs the CIC closed form
```

`cic_closed_form.py` prints a PASS/FAIL table and exits non-zero on any
failure, so it drops straight into CI next to the vsim regression. Options:
`--osr N` (repeatable), `--points N` for a denser frequency sweep,
`--no-simulated` for the analytic checks only.

### Synthesis + place & route

```sh
cd firmware/boards/polarfire/sinc3/synth
./run_synth.sh            # 100 MHz and 200 MHz targets
./run_synth.sh 100        # one target
```

~14 min per target (P&R plus SmartTime multi-corner verification). Results land
in `synth/reports/summary.txt`.

### License

Node-locked **uncounted** — **no daemon required**, the tools read
`C:\Users\Dmytro\flexlm\License.dat` directly. The scripts export
`LM_LICENSE_FILE`, `SNPSLMD_LICENSE_FILE`, `MGLS_LICENSE_FILE` **and**
`SALT_LICENSE_SERVER`. That last one is not optional: QuestaSim Pro in Libero
2026.1 is Siemens 2025.3 and uses SALT licensing — with only the FlexLM
variables set, `vlog` succeeds and `vsim` dies with *"Invalid license
environment"*. See [`NOTES.md §1.1`](NOTES.md).

---

## Results

### Golden model self-test

| check | result |
|---|---|
| bit growth `W = 3·log2(OSR)+1` for OSR ∈ {32,64,128,256} | 16 / 19 / 22 / 25 — ok |
| DC recovery, modulator → sinc³, levels −0.9 … +0.9 | max error **1.4e-5** |
| passband droop vs analytic `\|sin(πfR)/(R sin πf)\|³` | max rel. error **1.3e-4** |
| end-to-end SNR (OSR=64, 2nd-order SD), amp 0.25 / 0.5 / 0.9 | **67.5 / 72.9 / 75.9 dB** |
| rails | all-ones → `0xffff`, all-zeros → `0x0000` |

### Closed-form validation of the oracle

`python golden/cic_closed_form.py` — **76 / 76 checks PASS** (`CIC_CLOSED_FORM: PASS`),
run for OSR ∈ {32, 64, 128, 256}. Nothing here is simulated except the last row.

| check | what is compared | result |
|---|---|---|
| `h-exact` | impulse response `h = rect_R ⊛ rect_R ⊛ rect_R`: length `N(RM−1)+1`, symmetry, peak vs the inclusion-exclusion value | exact integers |
| `dc-gain` | `Σh == (R·M)^N == R³`, **and** the model's own settled all-ones output `== R³` | exact, **no tolerance** (262144 at OSR=64) |
| `datapath` | the model's raw comb output vs `conv(h)` then decimate, **mod 2^W**, over `prbs` / `sine` / `dc` / `rails` | bit-exact, 21/21 samples per stream |
| `freq-resp` | `\|FFT(h)\|/R³` vs `\|sin(πfR)/(R sin πf)\|³` | max abs err **≤ 5.6e-16**; max rel err **≤ 5.5e-11** where `\|H\| > 1e-6` |
| `nulls` | `\|H\|` at the analytic nulls `f = m/R` | **0.0** (exactly) |
| `droop` | exact DTFT of `h` vs the closed form at the output Nyquist `f = 1/(2R)`, and at `f/2`, `f/4` | rel err **≤ 5e-16**; **−11.767 / −2.736 / −0.673 dB** |
| `droop` asymptote | edge droop → `(2/π)³ = −11.767 dB` as R grows | −11.757 dB at OSR=32 → −11.767 dB at OSR=256 |
| `simulated` | full pipeline (2nd-order SD modulator → model → coherent DFT) vs the closed form, 5 tones | max rel err **5.3e-4** |

**Why this matters.** `SINC3_SIM_OK` says the RTL reproduces the model. That is
worth nothing if the model is wrong — it is one oracle checked against one
implementation, which is why the FPGA result was classed **E3**. The table above
consults a third party that neither was written against: the textbook CIC
transfer function. The `datapath` row is the sharp one — it reproduces the
model's *modulo-2^W* output from a plain FIR convolution, which is a direct
test of Hogenauer's claim that the comb chain exactly undoes integrator
wraparound. That moves the result to **E1**.

The check is falsifiable, not decorative: injecting a +1 error into the comb
output of the model makes `dc-gain` and all four `datapath` rows fail
immediately.

### RTL vs golden — zero mismatching samples

| case | OSR | out samples | gaps | result |
|---|---|---|---|---|
| `dc_mid`, `dc_p05`, `dc_m05`, `dc_p09`, `dc_m09` | 64 | 256 each | — | bit-exact |
| `sine` (0.7 FS, 8 cycles) | 64 | 256 | — | bit-exact |
| `ramp` (−0.9 → +0.9) | 64 | 256 | — | bit-exact |
| `prbs` (LFSR, forces integrator wraparound) | 64 | 256 | ✔ | bit-exact |
| `rail_high` / `rail_low` (saturation) | 64 | 16 each | — | bit-exact |
| `osr32_dc` | 32 | 256 | ✔ | bit-exact |
| `osr128_dc` | 128 | 128 | — | bit-exact |
| `osr256_sine` | 256 | 96 | — | bit-exact |

**2560 output samples, 0 mismatches**, identical under QuestaSim Pro 2025.3 and
ModelSim Pro. The "gaps" column marks cases run with pseudo-random idle cycles
inserted between input bits (`DIN_VALID` low, `DIN` driven with garbage): the
output stream is required to be *identical* to the gapless run, which is the
`DIN_VALID` gating test.

### Synthesis and place & route — MPFS095T-1FCSG325E

Speed −1, FCSG325, EXT range, 1.0 V die, OSR=64. Libero SoC 2026.1,
Synplify Pro, timing-driven high-effort P&R, SmartTime multi-corner.

| | 100 MHz target | 200 MHz target |
|---|---|---|
| 4LUT | 241 / 93516 (0.26 %) | 243 / 93516 (0.26 %) |
| DFF | 137 / 93516 (0.15 %) | 137 / 93516 (0.15 %) |
| **Math (MACC)** | **0 / 292** | **0 / 292** |
| LSRAM / uSRAM | 0 / 0 | 0 / 0 |
| Global | 1 / 48 | 1 / 48 |
| User I/O | 21 / 80 | 21 / 80 |
| Synplify Pro estimate | 201.5 MHz | 198.8 MHz |
| SmartTime slack (slow_lv_ht) | **+4.803 ns — MET** | **−0.466 ns — VIOLATED** |
| min period → **Fmax** | 5.197 ns → **192.4 MHz** | 5.466 ns → 182.9 MHz |
| critical path | `c2_d1[0]` → `DOUT_Z[5]` | `c1_d1[0]` → `DOUT_Z[15]` |

**Read:** the design closes comfortably at 100 MHz and lands at ~192 MHz
worst-case. 200 MHz misses by 0.47 ns. Zero MACC blocks is the expected and
desired result — a CIC has no multipliers by construction, which is exactly why
it is the right structure for the front end.

The critical path in both runs is the **comb chain**: three cascaded 19-bit
subtractors plus the output scale/saturate, all combinational between the comb
delay registers and `DOUT`. Two things would move it, neither attempted here:

1. **Pipeline the comb stages** (register `c1`, `c2` individually). They run at
   the decimated rate, so this costs 2 extra output-sample latency and nothing
   else — but it changes the sample alignment the vectors assume, so it is a
   deliberate follow-up, not a free win.
2. **Drop the I/O.** ~1.3 ns of the clock path is `IOPAD_IN` + global buffer
   insertion delay that exists only because this is a standalone top-level with
   real pins. Instantiated as an internal block, that disappears.

At OSR=64 a 192 MHz input clock is a 3.0 MSPS output rate, which is far past
anything a sigma-delta front end needs — the block is not the bottleneck in any
plausible integration.

---

## Deviations from the brief

- **`report -type {timing}` / `-type {status}` produce nothing headless.**
  Rather than depend on them, `build_sinc3.tcl` copies the artifacts the tools
  write themselves and `parse_reports.py` extracts the numbers. Same data,
  reproducible. See [`NOTES.md §2.4`](NOTES.md).
- **The 200 MHz stretch target does not close** (−0.466 ns). Reported as a real
  result rather than papered over with a multicycle constraint — the comb chain
  genuinely is a single-cycle path from `i3`, so a multicycle exception on the
  comb-to-comb paths would not be the honest fix. Pipelining is.
- **The stimulus generator's `prbs` case is not a physical bitstream.** It is a
  raw LFSR, included deliberately to drive the modulo-2^W wraparound paths that
  a stable modulator never reaches. The other twelve cases all come from the
  software 2nd-order sigma-delta modulator.
