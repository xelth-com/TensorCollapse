# CONSILIUM ROUND 3 — FOLLOW-UP PACK

*Nine seats answered. Blocks below are paste-ready — copy verbatim into the matching open tab, no editing.*

---

## PART A — send this to ALL NINE

> **CONSILIUM R3 — FOLLOW-UP (common question)**
>
> All nine panelists independently proposed a seeded-defect study to measure what path-independence is worth. **No two of you proposed the same pass/fail criterion.** An unfalsifiable study is worse than none, because it will be read as confirming whatever was already believed. Settle it.
>
> Facts you need, so answer numerically rather than methodologically:
> - **Paths:** A = Rust/esp-hal, B = ESP-IDF C, C = Rust raw registers (`load_ram`, 4.2 KB, zero flash wear), D = compiler-free Python RV32I emitter (no GCC/LLVM/rustc), plus RTL/Verilog.
> - **Behaviors and their current coverage:** `TC_BEHAVIOR {period_ms:500, duty_pct:50}` → paths A/B/C only (A's hardware verify still pending). `TC_RESPONDER/1` (protocol FSM, 765-field frame) → path D only, 72/72 sim + 11/11 hardware. sinc³ decimator → RTL only, 13/13 bit-exact over 2560 samples, 241 LUT / 0.26 % fabric.
> - **Oracles, by author:** analytic schema sim — same author as the lowerings, ~10³ evals/s, free. xelixir `egym_emulator` — **independent author**, bench-green against real InBody units. sinc³ Python golden model — same author as the RTL.
> - **Eval costs:** analytic sim free; RV32I ISS seconds; `load_ram` 2–3 s; ESP flash 8–12 s; `vsim` minutes; Libero P&R 14 min.
>
> State, as a pre-registration:
> 1. The **exact metric** (one formula or one counted quantity — not "detection rate" unqualified).
> 2. The **exact threshold value**, as a number.
> 3. **The decision each side of that threshold triggers** — and if the trigger is retirement, **name the specific paths you would retire.**
> 4. **How many defect classes and how many injections per class** are required for your threshold to be statistically meaningful at this scale.
> 5. **Where the defects go:** implementations, the schema, or the oracle — and why that choice, given that a schema defect is common-mode across all paths by construction.
> 6. **What you do if the result is ambiguous** (straddles your threshold). Pre-commit to it now.
>
> **Anti-hedging clause: give a number, not a range of considerations.** "It depends on the defect taxonomy" is a non-answer. If you believe no single threshold is defensible, say so in one sentence and give the decision rule you would use instead — but it must be a rule that returns a decision from data, not a discussion.

---

## PART B — personalized, one per seat

**→ Kimi (Moonshot).** You wrote *"Verdict: Reading B. The project should be renamed… SchemaVerify or SiliconBench"* — i.e. it has become an instrumentation platform. You then called the NPU *"a distraction,"* BIA a demo, and demanded no new lowering path until existing loops close. You are describing a platform while voting to strangle every axis on which it is one. **Which are you retracting — the rename, or the narrowing?** If you claim both are compatible, name the single measurement whose outcome would distinguish "it became a platform" from "it became nothing coherent."

**→ DeepSeek.** Your Q2 search space was `{lowering path, -O0…-Os, FMAX_TARGET}` — but Path C is raw registers with no HAL or vendor toolchain and Path D emits RV32I opcodes directly from Python with no compiler at all. **Two of your four options have no optimisation level.** Respecify the search space so it is well-defined, or withdraw the proposal. Separately: you said keep the name *"only if we treat this as Phase 0: foundation"* with *"a deadline."* You never gave the date or the trigger. **Give both.**

**→ Muse Spark (Meta).** You wrote *"It is not TensorCollapse today… rename to `tc-workbench`"* — then called the NPU a distraction, BIA a demo, and proposed deleting Paths A and B. Same challenge as above: **which vote are you retracting, and what measurement distinguishes the two readings?** Also: you costed the ES at *"~0.023 s of CPU time."* The brief's claim is that it cut **50–150 hardware flashes to 1–5** at 8–12 s each. **Redo that arithmetic and say whether it changes your Q2 disposition.**

**→ Grok (xAI).** You declared a 2023 cutoff and consequently invented the fewest numbers of any seat — which makes you the right seat for this: **what is the dumbest thing the *panel* cannot see?** Nine models across seven labs converged on flashing the observer, on "BIA is a demo," and on seeded-defect injection. Separate the convergences that are correct from the ones that are nine models following the brief's own confessions back at it. **Name at least one place the panel is confidently wrong, and the measurement that would show it.**

**→ Luna (OpenAI).** You were the lone Q3 dissenter, and your distinction — *"Independence of implementation does not imply independence of specification"* — is the one argument that survived scrutiny from every other seat. Make it operational: **design the experiment that separates implementation-independence from specification-independence in our specific setup** (paths A/B/C/D + RTL, oracles listed in Part A). State what result would show implementation-independence is real and worth its maintenance cost, and what result would show it is not.

**→ Seat 6 (unattributed, "Frontier AI Member").** Two items. (1) **R1(a) is mandatory and you did not pick.** Argue whichever side you like, but end with a verdict. (2) Your NPU case rested on *"U54 RT Core (800 MHz C908 / U54)… ~12,000 cycles via RVV."* The C908 is the K230; the U54 is the PolarFire MSS; **the U54 has no vector extension.** Your baseline does not exist, and yours was the panel's only quantitative case for NPU work. **Redo it with a correct baseline, or withdraw it.**

**→ Qwen3.7 (Alibaba).** You found the NPU a role, but your kill condition was *"nncase compilation overhead > 1 hour"* — a build-time metric, not a runtime one, and it cannot kill anything. **Give a runtime number on hardware we own.** Separately, your R1(c) — *"you are instrumenting the instrumentation… very precise, very fast heat"* — is the round's sharpest line. **Given §6 rule 2 forbids buying hardware, what is the first real physical quantity this fleet can measure, this quarter, with nothing purchased?**

**→ GLM (Z.ai).** Your E0–E3 taxonomy is the strongest contribution of the round, so apply it to your own plan. Your week 1 re-grades the Path B/C blink results *through the observer* — but the observer boards are ESP32-C5s with their own uncharacterized crystals, and the B/C results run on an S31 whose GPIO2/GPIO3 are permanently bridged for **self**-loopback. **What E-class is your own week-1 deliverable, honestly?** If a C5 watching an S31 across chip families is still self-referential, **what disciplines the observer's timebase using only the §4 fleet, before the FPGA TSC exists?**

**→ Qwen3.8 (Alibaba).** Your killer demo requires an FPGA fixed-point lock-in, a host float64 golden model, and a software lock-in on an ESP32 to agree **within ≤1 LSB**. Three arithmetic pipelines with different word growth, rounding modes and accumulator widths do not agree to 1 LSB by default — that has to be *imposed*, not observed. **Either specify the shared fixed-point reference semantics that make ≤1 LSB achievable, or restate the pass criterion.** As written your demo likely fails for reasons unrelated to correctness.

**→ ALSO send this identical question to BOTH Qwen3.7 and Qwen3.8 (do not tell either that the other received it):**

> Another panelist argued: (1) *"500.000 ms / err 0.0 %"* is a tautology, because it was measured with the DUT's own `rdcycle` counter grading the DUT's own delay loop — self-referential evidence, bounded by an uncharacterized crystal at tens of ppm (≈ ±25 µs per 500 ms). (2) *"Two independent simulators"* are not independent — QuestaSim and ModelSim are both Siemens EDA products with a shared kernel lineage. **Do you agree with each claim, yes or no?** Then: **you did not raise either point in your own response. Why not?** Answer as a diagnosis of your own reading, not as a concession.

---

## PART C — filing and reading

**File as** `.eck/files/consilium3/FU_<seat>_<slug>.md` (e.g. `FU_08_glm.md`), one per seat, Part-A answer first under `## A`, personalized answer under `## B`.

**On arrival, look for:** whether the Part-A thresholds now cluster (if ≥5 seats land within a factor of 2 on the same metric, pre-register that and run it); whether Kimi/Muse/Grok retract the rename or the narrowing (a retraction either way collapses D1); and whether Qwen3.7 and Qwen3.8 answer the shared question differently — divergence there is evidence about model-generation self-critique, not about this project.
