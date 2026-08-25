# SEEDED-DEFECT STUDY — PRE-REGISTRATION

**Status: COMMITTED BEFORE ANY DEFECT IS INJECTED.**
Compiled 2026-08-25 from nine Consilium seats' Part-A submissions (`Consilium3f.txt`).
Once this file is committed, the protocol below is frozen. Results are interpreted against *this* document and no other. Changing a threshold, a class list, or a decision rule after seeing data invalidates the study — say so out loud rather than editing this file.

---

## 0. Response accounting

The follow-up pack went to nine seats. **Six returned a substantive Part-A pre-registration.** Three did not, and their absence is recorded here because a pre-registration must be honest about its own sample:

| Seat | Part A | Note |
|---|---|---|
| Kimi (Moonshot) | ✅ | |
| DeepSeek | ✅ | |
| Grok (xAI) | ✅ | |
| Luna (OpenAI) | ❌ | Returned a ~10-line meta-acknowledgment (*"I would therefore treat the next response as `FU_08_luna.md`"*) and stopped. No metric, no threshold. |
| Seat 6 (unattributed) | ❌ | Re-pasted its original Round-3 R1–R8 verbatim. No Part A at all. |
| Muse Spark (Meta) | ✅ | |
| Qwen3.7 (Alibaba) | ❌ | Did not respond. |
| GLM (Z.ai) | ✅ | |
| Qwen3.8 (Alibaba) | ✅ | |

**Six submissions, five labs.** Sufficient to adjudicate; recorded so the convergence below is not overstated as 9/9.

**A tenth, non-independent submission arrived after the nine** (`R3_seat10_claude-fable.md`, the supervisor seat: it wrote the brief and synthesized the verdict). It is **excluded from every count in this document.** Its one substantive protocol proposal — stratify by author independence — is adjudicated in §2 Divergence 5 and integrated as **arm S4** (§3.7a) after correcting a confound in the submitted design.

---

## 1. The six submissions, side by side

Verbatim numbers. Empty cells mean the seat did not specify.

| | **Kimi** | **DeepSeek** | **Grok** | **Muse Spark** | **Qwen3.8** | **GLM** |
|---|---|---|---|---|---|---|
| **Metric** | *N-Path Detection Rate*: fraction of defects where **≥2 of 3 paths (A/B/C)** deviate from the analytic oracle by **>1 %** in period or duty, or hang (>2× expected period) | detection=1 if **≥3 of 4 paths agree with each other but disagree with the (mutated) oracle**; rate = detected/injections | count of defect **classes** where the set of failing paths is a **non-empty proper subset** of implementing paths | **IDR** = fraction of mutants that **pass their own path's oracle check** yet are **caught by cross-path disagreement** | **V_cross** = count of defects caught by cross-path disagreement that **no single path's oracle-differential would have caught** | **M = X/U**; U = 30 **case-control pre-filtered** mutants (behaviorally real ∧ invisible to committed vectors); X = flagged by **Net-X** (cross-sibling) but not **Net-S** (path vs oracle + own HW capture) |
| **Threshold** | **0.60** | **0.80** | **2** | **0.15** | **≥1** | **0.5** → **≥20/30 keep, ≤10/30 collapse** (exact binomial one-sided 5 %, P(X≥20\|n=30,p=.5)=0.0494); pooled **≥37/60 / ≤23/60** (P=0.047) |
| **Decision if above** | retain all 3; port `TC_RESPONDER/1` to Path C next | keep all 4 software paths | retain all shipping paths | keep A/B/C/D; gate merges on `ci_gate.py` (11/11 HW + 72/72 sim, all 4) | keep all paths | A+B+C become a **standing N-version CI gate**; every schema change re-lowered on all three, HW captures diffed against bands |
| **Decision if below** | **retire Path A** (most expensive, 42,400 B, HW-verify pending 5+ wks, least independent from B) | **retire Path A** (highest cost, lowest verification completeness) | **retire Paths A and B** (highest-maintenance, lowest-independence pair) | **retire A and B**; keep C (4.2 KB, `load_ram`, zero wear) and D (compiler-free) | **retire Path A** (only path with HW verify pending; redundant with C, which is HAL-free and already validated) | **retire A and C from the verification portfolio**; **B** becomes sole verification lowering; **A → build-only CI** (toolchain hedge at ~zero marginal cost); **C stays as deployment vehicle + D's substrate** but exits verification duty |
| **Classes × injections** | 5 × 3 = **15** | 5 × 10 = **50** | 6 × 3 = **18** | 6 × 15 × 4 paths = **360 mutants** | S=10, O=10, I=30/path×3=90 → **110** | S0 sanity 20 · S1 primary 6×5=**30** · S1′ reserve +30 · S2 common-mode 10 · S3 single-path 15 D + 15 RTL |
| **Where defects go** | **Implementations only** — never schema, never oracle | **Oracle only** (the analytic schema simulator) | **Schema only** | **Implementations only** — not schema, not oracle | **All three** — implementations *and* schema *and* oracle, the latter two **as the measurement of common-mode leakage** | **Implementations primary** (case-control); **S2 mutates schema + all oracles *together*** as a calibration arm; **oracle-alone excluded** (its dangerous mode, false PASS, is measured from the other side as S1/S3 escapes) |
| **Statistical basis** | Beta(1,1) prior; posterior SD ≤0.13 after 15; ~10 min wall-clock | <1 s/injection, sim only | 3/class "lets a single noisy miss still leave the class countable" | Wilson 95 % CI ±0.037 at p=0.15 (±0.052 worst case); 10–12 h parallelizable | **rule of three**: 0/30 bounds true cross-path catch rate **<10 % (95 % CI)**; ≥3/30 signals a real effect | exact binomial as above; n=30 powers the **pooled** rate only (95 % CI ±18 pp); per-class n=5 **reported as anecdote**; ~2 agent-days |
| **Ambiguity rule** | (0.40, 0.60) → +10 defects, recompute over 25; still <0.60 retire A; ≥0.60 revive A with a **7-day HW-verify deadline**, miss it and retire anyway | [0.50, 0.80) → +100 injections; still in band → retire A, "inconclusive but conservative" | boundary counts as **below**; "the study is binary; straddling is failure to clear the bar" | IDR ∈ [0.12, 0.18] → +240 mutants (600 total); still in band → **retire A/B**, "cheaper maintenance wins" | V_cross ∈ {1,2} unclear → **re-run with the oracle disabled** (pure cross-path majority vote); survives → count, vanishes → oracle-mediated, don't count; still ambiguous → **default V_cross=0**, retire A | 11–19/30 → S1′ **fresh seeds, no class re-selection** (*"gardening the data green is fraud"*); decide pooled at 60; 24–36/60 → **collapse**; **no third block, no re-runs, no new criteria** |
| **Pre-registered prediction** | — | — | — | — | **S → 0 cross-path catch; O → spurious unanimous failure** | **M̂ ≤ 10/30 → collapse.** *"If M̂ ≥ 20/30, I am wrong twice… and the standing N-version gate is adopted with my signature on it."* |

---

## 2. Where they converge, and where they genuinely differ

### Convergence 1 — the metric is settled (3 seats, 3 labs, independently)

Muse's **IDR**, Qwen3.8's **V_cross**, and GLM's **M = X/U** are the same quantity in three notations:

> *Of the defects that a single path plus its own oracle would have missed, what fraction does cross-path disagreement catch?*

This is also Luna's Round-3 "unique detection contribution," now operationalized by three seats without its author. **Adopt it.** It is the only formulation that isolates the causal claim ("N paths add verification") from oracle quality, which is what every other metric on the table accidentally measures instead.

Kimi's metric is a plain detection rate ("≥2 of 3 deviate from the oracle") and therefore mostly measures the oracle: a defect the oracle catches is counted as a success for path-independence even though one path would have sufficed. GLM names the problem exactly: *"'detection rate' is three questions in a trench coat — oracle quality, marginal value of redundancy, and common-mode blindness. Nine seats priced three different questions."*

### Convergence 2 — common-mode blindness is a theorem, not a hypothesis

All six agree that a defect in the schema or in the oracle propagates identically to every path. They differ only on what to *do* about that, which is §2's real dispute. Nobody contests the fact.

### Convergence 3 — Path A is the retirement candidate

Five of six name Path A first (Kimi, DeepSeek, Qwen3.8 name it alone; Grok and Muse pair it with B; GLM retires A and C from verification but keeps A as a build-only hedge). Its HW verify has been pending since before 2026-07-17 and it is the most expensive path in the fleet. **No seat proposed retiring D or the RTL path on this study's evidence** — both are correctly treated as different behavior domains, not redundant lowerings.

### Divergence 1 — WHERE THE DEFECTS GO (the adjudication the coordinator flagged)

Four incompatible instructions:

| Position | Seats |
|---|---|
| Implementations only, never schema/oracle | Kimi, Muse |
| Schema only | Grok |
| Oracle only | DeepSeek |
| All three, schema/oracle as an explicit common-mode measurement | Qwen3.8 |
| Implementations primary; schema **+** oracle mutated *together* in a separate calibration arm; oracle-alone excluded | GLM |

**Adjudication — and the two designs that must be rejected outright, because they are rigged by construction:**

**Grok's schema-only design returns 0 tautologically.** Mutate the schema and every path lowers the mutated schema faithfully; all paths then disagree with the unmutated oracle *together*. Grok's metric counts only classes where the failing set is a **proper subset** of implementing paths. A schema mutation produces the **full** set, never a proper subset. So the metric is 0 for every injection, the threshold of 2 can never be cleared, and the pre-committed decision — retire Paths A and B — fires regardless of any fact about the world. This is not a criticism of Grok's reasoning about correlation, which is correct and valuable (§4); it is a defect in the instrument.

**DeepSeek's oracle-only design returns ≈1.0 tautologically, in the opposite direction.** Mutate the oracle and all correct paths fail it together. DeepSeek scores detection=1 when ≥3 of 4 paths *agree with each other* and disagree with the oracle — which is precisely what four paths descending from one schema will do on essentially every oracle mutation. The rate approaches 1.0, clears the 0.80 threshold, and fires "keep all four paths" regardless of any fact about the world.

**These two submissions are mirror-image failures of the same kind, and catching them is the main reason the pre-registration exercise was worth running.** Both would have produced a confident number and a decisive retirement/retention call from an instrument that could not have returned anything else. Neither seat would have noticed after the fact, because both results would have looked exactly like evidence.

**The Kimi/Muse position and the GLM/Qwen3.8 position are *not* actually in conflict**, and averaging them would have been wrong. The reconciliation:

- Kimi and Muse are right that **schema and oracle defects must not enter the decision metric.** Muse states the reason precisely: injecting into the schema *"yields IDR = 0 tautologically and tests oracle quality, not independence."* That is the same argument that disqualifies Grok's design.
- Qwen3.8 and GLM are right that **schema and oracle defects belong in the study anyway — in a separate arm that produces a number, not a decision.** Qwen3.8: *"included precisely because they are common-mode by construction — they are the measurement of common-mode leakage, not a flaw in the design."* GLM: *"Common-mode blindness is a theorem of single-source-of-truth architectures, not a hypothesis — it gets a demonstration arm, not a decision."*

**Adopted: implementations only in the decision arm; schema-and-oracle-mutated-together in a calibration arm (S2) that gates nothing.** This satisfies both positions in full. It is a genuine merge, not a compromise.

One refinement adopted from GLM over Qwen3.8: **oracle-alone mutation is excluded.** Qwen3.8 would mutate the oracle by itself (10 injections) and predicts the result — "spurious unanimous failure." GLM's counter is that this measures nothing new: the oracle's dangerous failure mode is a false **PASS**, not a false FAIL, and false passes are already measured from the other side as escapes in S1 and S3. Qwen3.8's own predicted outcome confirms it — an experiment whose result you can derive from the design is a demonstration, and we already have one (S2). Excluding it saves 10 injections and loses no information.

### Divergence 2 — threshold value (0.15 vs 0.5 vs ≥1)

Not comparable as stated, because the **denominators differ**. Muse's 0.15 and Qwen3.8's ≥1 are computed over unfiltered mutants — a population diluted by defects the oracle catches anyway, which say nothing about the value of N paths. GLM's 0.5 is computed over a **case-control pre-filtered** population: each mutant confirmed to (a) change behavior somewhere in simulation and (b) be **invisible to the committed vector suite**. That filtering is the key design move in the entire round: it makes the measured population exactly *"defects in the thin-coverage regions — which is where the redundancy claim lives."*

**Adopted: GLM's construction and GLM's 0.5.** Once the population is pre-filtered to oracle-invisible defects, a coin-flip threshold is the right bar — marginal detection statistically indistinguishable from chance does not justify maintaining three toolchains.

### Divergence 3 — sim-only vs hardware-in-the-loop

Qwen3.8's study runs entirely in sim/ISS/`load_ram`: *"no flash, no hardware."* GLM's requires hardware captures per path and is explicitly gated on the week-1 observer bring-up: *"Precondition is week-1 observer bring-up — it is Net-X's sensor, so the study doubles as the observer's first real workload."*

**Adopted: GLM's, and the reason matters.** GLM's defect class 5 is *"startup/reset/first-period and stall behavior the analytic model does not represent — the predicted Net-S blind spot,"* and GLM predicts that class 5 and class 6 are where **all** of the marginal value lives. A sim-only study cannot see class 5 by definition. It would return a low number, appear to confirm GLM's prior, and confirm it for the wrong reason — the exact circularity Grok warned about. **A sim-only pilot is still run first as the S0 ABORT gate** (free, immediate, needs no observer), but the decision arm requires hardware.

### Divergence 4 — study size (15 → 360)

Kimi's 15 and Muse's 360 differ by 24×. Muse's design is statistically the most powerful (Wilson CI ±0.037) and costs 10–12 hours plus ~360 flash cycles on the vendor-toolchain paths. Kimi's costs ~10 minutes and yields a posterior SD of 0.13, which cannot separate 0.4 from 0.6. **Adopted: GLM's 30 + 30 reserve**, which buys a defensible exact-binomial decision at ~2 agent-days. Muse's precondition — port `TC_RESPONDER/1` to A/B/C so four paths share one behavior — is correct and valuable but is a **prerequisite for a future responder-domain study**, not for this one; it is scheduled in §7, not here.

### Divergence 5 — the late, non-independent tenth submission: author vs toolchain independence

The supervisor seat (conflicted, uncounted) argued that every arm above varies the wrong variable: *"The nine argued toolchains; the evidence is about **authors**."* Its proposed arm B pairs cross-author comparisons (Path D vs xelixir's `egym_emulator`; RTL sinc³ vs a K230 software sinc³ by the other agent team) against arm A (paths A/B/C, cross-toolchain, same author), predicting arm B's unique-detection contribution exceeds arm A's by **≥2×**.

**Adjudication: variable adopted, design corrected, one cell descoped.**

- **The variable is right, and this protocol was already measuring it without naming it.** GLM's S3 arm contrasts an independent-author oracle (Path D / `egym_emulator`, predicted escape ≤1/15) against a same-author golden model (RTL sinc³, predicted 2–5/15). That is an author-independence contrast, pre-registered before the variable was named.
- **The submitted design is confounded.** Arm B varies **author, substrate, and behavior domain at once**. A positive result could not be attributed to authorship — which is the entire purpose of running it. The 2×2 has only its diagonal filled.
- **Fix: add the missing same-substrate, cross-author cell (C2).** xelixir authors a `TC_BEHAVIOR` oracle from a one-page prose spec — GLM's own Round-3 recommendation, promoted from a contingent reward to a pre-registered arm. C2 grades **the same 30 mutants** as S1, so the two cells differ in exactly one variable. Full design in §3.7a.
- **Descoped:** "a K230 software sinc³ written by the other agent team" is an external dependency on xelixir's roadmap and gates no decision. Optional.
- **Limit that survives the fix:** "cross-author" here means a different agent session, plausibly on the same model family. Grok's correlated-generator warning applies. **S4 measures team/session independence, not cognitive independence** — a real quantity, but not the one the phrase implies.

---

## 3. THE PROTOCOL WE WILL RUN

Executable as written. No further interpretation required.

### 3.1 Scope

**`TC_BEHAVIOR` on Paths A, B, C only.** This is the only place a genuine cross-path differential exists today: `TC_RESPONDER/1` is lowered on Path D alone and sinc³ on RTL alone. Qwen3.8: *"A study that pretends all four paths lower one spec would be unfalsifiable garbage."* Path D and the RTL path are measured in a separate arm (S3) that grades **oracle quality**, not path retirement.

**Precondition: week-1 observer bring-up complete (`OBSERVER_E2E_OK`), including the SNTP frequency calibration in `Consilium3_Verdict.md` §D3.** Net-X's sensor is the observer. The study is the observer's first real workload.

### 3.2 The metric — one formula

```
V_cross  =  X / U

U = 30   mutants, case-control pre-filtered. Each candidate mutant is admitted
         to U only if BOTH hold:
           (a) it changes behavior somewhere, confirmed by analytic simulation;
           (b) it is INVISIBLE to the currently committed vector suite.
         Expected pre-filter survival 50-60%, so generate ~55 candidates.

X = |{ m in U :  flagged by Net-X  AND  NOT flagged by Net-S }|

Net-S  (the net one path alone already has):
         mutant path vs. analytic oracle, AND its own hardware capture vs.
         analytic prediction, at the standing tolerance bands.

Net-X  (the net that exists ONLY because there are three lowerings):
         mutant path's captured outputs vs. the two unmutated siblings'
         captured outputs, on the same frozen vector set.
```

**Frozen vector set** (committed **before** mutant seeds are drawn):
periods {7, 63, 499, 501, 1000, 60000} ms × duty {0, 1, 33, 50, 95, 100} %, plus three composed schemas (`blend` / `faster` / `on_pin_b`) — **12 schemas captured on hardware per path.**

**Disagreement bands, pre-set:** **200 ppm period · 1 % duty · 100 µs jitter-p99.**
Justification (GLM): correct paths agree within ~50 ppm (two unselected crystals); injected defects are ≥500 ppm by grammar. The band must sit between the noise ceiling and the defect floor. 200 ppm does.

**Declared resolution floor:** a crystal-disciplined hardware net sees nothing below ~5 ppm after calibration (≈2.5 µs at 500 ms). Cycle-level off-by-one (~0.001 ppm) is **out of scope for hardware nets** and is declared so. The injection grammar forbids sub-floor injections, and the floor is reported alongside the result.

**Anti-leakage rule:** the vector set is committed before mutant seeds are drawn. Class-level coupling between thin coverage and defect location is *preserved* — that correlation is real and belongs in the measurement. Instance-level tuning — choosing vectors that catch chosen mutants — is **forbidden** and would make the study circular.

### 3.3 The threshold — one number

**0.5**, operationalized as counts so no judgment enters at analysis time:

| Result | Decision |
|---|---|
| **X ≥ 20 / 30** | **KEEP** |
| **X ≤ 10 / 30** | **COLLAPSE** |
| 11–19 / 30 | run reserve block S1′, decide pooled |
| pooled **≥ 37 / 60** | **KEEP** |
| pooled **≤ 23 / 60** | **COLLAPSE** |
| pooled 24–36 / 60 | **COLLAPSE** (burden of proof sits on the redundancy) |

Exact binomial, one-sided 5 % under H₀ M = 0.5: P(X ≥ 20 | n=30, p=.5) = 0.0494; pooled P = 0.047.

### 3.4 Arms

| Arm | n | Measures | Gate |
|---|---|---|---|
| **S0 sanity** | 20 (10 blink, 5 D, 5 RTL), all in-coverage | that the gate fires at all | **≥18/20 caught, else ABORT the study** |
| **S1 primary** | 30 = 6 classes × 5, blink, paths A/B/C | V_cross = X/U | ≥20 keep · ≤10 collapse |
| **S1′ reserve** | +30, same grammar, **fresh seeds, no class re-selection** | pooled V_cross | ≥37/60 keep · ≤23/60 collapse · else collapse |
| **S2 common-mode** | 10 (schema **+** all oracles mutated *together*) | intent-anchor quality | **calibration only — gates nothing** |
| **S3 single-path** | 15 Path D + 15 RTL | oracle quality: independent-author vs same-author | vector-extension rule, **not** path retirement |
| **S4 author-independence** | 0 new (re-grades S1's 30) | `X_C2` vs `X_A2`: author vs toolchain independence | **decides where freed capacity goes — does not retire paths** (§3.7a) |

**S0 is not optional.** If a deliberately in-coverage defect is not caught ≥18/20 times, the harness is broken and every subsequent number is noise. Abort and fix the harness.

### 3.5 Defect taxonomy — six classes × 5 injections

| # | Class | Detail |
|---|---|---|
| 1 | **Time-base mis-scale** ≥1000 ppm | clock assumption, divisor, cycles-per-ms constant |
| 2 | **Observable-scale off-by-one** ≥500 ppm | period/duty arithmetic |
| 3 | **Polarity / pin / rail inversion** | set↔clear swap, wrong GPIO mask |
| 4 | **Width / truncation / order** | (D: field offsets, checksum position; RTL: wrap, saturation) |
| 5 | **Startup / reset / first-period and stall behavior** | ***the predicted Net-S blind spot*** — not represented in the analytic model |
| 6 | **Parameter-conditional logic** | correct on tested values, wrong on untested corners |

Injection target: **the per-path codegen/lowering stage of A, B, C** — after schema parse. One defect per mutant, one path per mutant; the other two paths receive the canonical schema. Mutants generated by `scripts/inject_fault.py` operating on the esp-hal wrapper (A), the ESP-IDF driver (B), and the raw-register driver (C).

**Per-class n = 5 is reported as anecdote.** n = 30 powers the pooled rate only (95 % CI ±18 pp). Any per-class claim in the write-up must carry that label.

### 3.6 S2 — the common-mode calibration arm

Ten mutations that change **the schema and every oracle together** (e.g. 19200→9600 baud, 500→490 ms), so that all paths pass and all oracles agree.

**Purpose: put a number on a theorem, and test the one cheap intent anchor.** The anchor is a **one-page prose requirements document for `TC_BEHAVIOR`** with a derived tolerance alarm. Five of the ten S2 mutations are beyond prose tolerance; five within.

**Pre-committed predictions:**
- **0/10** caught by any intent-blind gate (every path reads the same schema; a spec defect propagates identically and N lowerings cannot verify the spec).
- **≥4/5** of the beyond-tolerance mutations caught by the prose alarm. *If not, the prose spec is not derivable into a check — and fixing that becomes the first task of any cross-author oracle work.*

If S2 produces genuine cross-path catches, that is a notable finding and **overrides the predictions in this document** — report it prominently rather than explaining it away.

### 3.7 S3 — single-path arm (oracle quality only)

| Path | Oracle | Predicted escape | Rule if exceeded |
|---|---|---|---|
| **D** (`TC_RESPONDER/1`) | xelixir `egym_emulator` — **independent author**, bench-green vs real InBody units | **≤1/15** | extend the 72 vectors (ISS-seconds, free). **A second responder lowering is never justified by detection alone** — its best possible net already exists. |
| **RTL** (sinc³) | Python golden — **same author** | **2–5/15** (manifestations outside the 13 committed cases: OSR ∉ {32,64,128,256}, reset-value corners, untested gap patterns) | two vector-extension rounds, re-measure. Escape **>6/15 after saturation** ⇒ the layer's detection problem is structural ⇒ *only then* is a second, differently-structured RTL lowering on the table. |

S3's purpose is to price the difference between an independent-author oracle and a same-author one with a number. It **cannot** retire a path.

### 3.7a S4 — author-independence arm (added post-submission; see §2 Divergence 5)

**The variable.** Every other arm varies *toolchain* while holding *author* constant. The project's own history suggests the dominant variable may be authorship: cross-author falsification resolved the mailbox routing question and found a defect in our own IPC header (`REVIEW_tc_ipc_core_a13bd2b.md`), while the same-author multi-toolchain paths on `TC_BEHAVIOR` have, to date, found approximately nothing. S4 measures that directly.

**The 2×2, and the confound this arm exists to avoid.**

| | **same author** | **cross author** |
|---|---|---|
| **same substrate** | A1 — baseline (one path + its oracle) = **Net-S** | **C2 — NEW, the fix cell** |
| **cross substrate** | A2 — **= S1 primary**, paths A/B/C (Net-X) | B2 — Path D vs `egym_emulator` |

A design that measured only A2 versus B2 would vary **author, substrate, and behavior domain simultaneously** and could not attribute any observed effect to authorship. **C2 is what makes the decomposition possible**, and it is cheap because another seat already proposed the artifact.

**C2 — cross-author, same-substrate cell.** xelixir authors an **independent `TC_BEHAVIOR` oracle derived from a one-page prose requirements document** — never from our code, our schema module, or our analytic simulator. This is GLM's Round-3 recommendation (*"make xelixir author an independent oracle for one behavior you own"*) and its collapse-branch reward, **promoted here to a pre-registered arm that runs regardless of the S1 outcome.** The prose document is the same one S2 uses as its intent anchor, so it is written once and serves both arms.

**Shared denominator — the reason this arm is comparable at all.** C2 grades **the same U = 30 pre-filtered mutants from S1**, on the surviving verification path, using the xelixir oracle as an additional net. No new mutants are generated. A2 and C2 therefore differ in exactly one variable — which additional net is applied to an identical defect population.

```
X_A2 = |{ m in U : flagged by Net-X (sibling paths)      AND NOT flagged by Net-S }|   (= X from §3.2)
X_C2 = |{ m in U : flagged by the xelixir prose oracle   AND NOT flagged by Net-S }|

R_author = X_C2 / X_A2
```

**Pre-registered prediction (seat 10):** `R_author ≥ 2` — cross-author unique detection exceeds cross-toolchain unique detection by at least a factor of two.

**Decision rule. S4 does not retire paths — S1 does. S4 decides where freed capacity goes.**

| Result | Decision |
|---|---|
| `R_author ≥ 2` (and `X_C2 ≥ 3`) | **Author independence is the variable worth buying.** Cross-author oracles become standing policy: every non-trivial behavior gets one externally authored oracle derived from prose. Capacity freed by an S1 collapse goes here first, ahead of `TC_DATAPATH/1`. |
| `X_A2 = 0` and `X_C2 ≥ 3` | Same decision (ratio undefined, effect unambiguous). `X_C2 ≥ 3/30` is the rule-of-three signal threshold. |
| `R_author < 2`, both `X > 0` | Both forms of independence contribute. Keep both, change no priorities. Seat 10's prediction is falsified and the cheap toolchain paths retain their case. |
| `X_A2 = X_C2 = 0` | **Neither form of independence adds anything over one path plus one oracle.** The binding constraint is vector coverage, not independence — invest in vector hardening at 10³ evals/s. |
| both `X ≤ 2`, neither zero | **Declare underpowered.** Report both raw counts, publish no ratio, make no reprioritization. |

**Statistical honesty, stated in advance.** With a shared n = 30 and small expected counts, `R_author` is fragile: this arm is powered to distinguish "one net catches things the other does not" from "neither does," and **nothing finer**. Report `X_A2` and `X_C2` as counts in every write-up; the ratio is a summary, never the evidence.

**B2 — cross-author, cross-substrate.** The existing half is free and already scheduled: Path D graded by xelixir's `egym_emulator` is exactly this cell, and its escape rate is measured in **S3** (predicted ≤1/15, against RTL's same-author 2–5/15 — an author-independence contrast that was already pre-registered before this arm was named). **The proposed second half — a K230-little-core software sinc³ authored by the other agent team — is descoped to OPTIONAL.** It is an external dependency on xelixir's roadmap, which `Consilium3_Verdict.md` §7/A3 flags as this collaboration's unmanaged risk. It gates no decision here and is run only if xelixir independently agrees to it.

**Cost.** One prose requirements document (shared with S2, ~1 page). One externally authored oracle (xelixir, small). Grading 30 mutants against it: analytic, ~10³/s, **free**. No new mutants, no new hardware captures, no additional flash cycles.

### 3.8 Decisions

**KEEP (V_cross ≥ threshold).** Paths A + B + C become a **standing N-version gate in CI**: every schema change is re-lowered on all three and hardware captures are diffed against the bands. The redundancy becomes load-bearing and is paid for. Port `TC_RESPONDER/1` to a second path next (Kimi's priority; Path C — fastest, compiler-free, zero flash wear).

**COLLAPSE (V_cross ≤ threshold).**
- **Path A → build-only CI.** It already builds; keeping the build is a near-zero-cost hedge against an esp-hal-git-main regression on a chip with no stable release. It exits verification duty.
- **Path C → deployment vehicle and Path D's substrate.** Retains `load_ram` (2–3 s, zero flash wear). Exits verification duty.
- **Path B → the sole verification lowering** for temporal behaviors.
- **Freed capacity goes to the net the common-mode arm will prove missing:** an **xelixir-authored blink oracle derived from a prose spec** (evidence class E1 — the pattern already working for the responder), plus vector hardening at 10³ evals/s.

*Adopted from GLM over the simpler "retire A" (Kimi/DeepSeek/Qwen3.8) and "retire A and B" (Grok/Muse), because it is the only proposal that separates three distinct roles — verification portfolio, deployment vehicle, toolchain hedge — and it preserves the toolchain-insurance argument GLM itself established in Round 3. Recorded tension: Path C is the most independent software path, so retiring it from verification while keeping B is counter-intuitive; the justification is that if V_cross is at or below chance, cross-path verification adds nothing and the surviving verification path should be the cheapest to run in CI, while C is retained anyway for deployment.*

### 3.9 Ambiguity rule — pre-committed

1. **11–19/30** → run **S1′**: fresh seeds, same grammar, **no class re-selection**. GLM: *"gardening the data green is fraud."*
2. Decide pooled at n = 60. **24–36/60 → COLLAPSE.**
3. **No third block. No re-runs. No new criteria.**
4. For an *individual* borderline catch whose provenance is unclear, apply Qwen3.8's tiebreak: **re-run that exact injection with the oracle disabled** (pure cross-path majority vote). Survives → count it as genuinely incremental. Vanishes → it was oracle-mediated, do not count it.
5. If still ambiguous after (4), **default to the collapse side.** The burden of proof sits on "multi-path adds verification."

### 3.10 Pre-registered predictions (falsifiable against their authors)

- **GLM: M̂ ≤ 10/30 → collapse.** Mechanism: the analytic oracle is exact in every sim-visible dimension for this behavior class; marginal value can only come from physics the analytic model omits (class 5) and untested parameter corners (class 6) — at most 10 of 30 by construction. *"If M̂ ≥ 20/30, I am wrong twice — about the value of the paths and about where it lives — and the standing N-version gate is adopted with my signature on it."*
- **Qwen3.8: S → 0 cross-path catch; O → spurious unanimous failure.**
- **This synthesis: agrees with GLM.** Expect collapse. Stated here so that a collapse result cannot later be presented as a surprising discovery, and so that a KEEP result is recognized as the genuinely informative outcome.

---

## 4. What this study CANNOT tell us

Every seat that addressed the question agreed on the first item. The rest follow from the design.

1. **Whether the schema is right.** A schema defect propagates identically to every path. No number produced here verifies the specification. S2 measures the size of this blind spot; it does not close it. The only known closure is a **cross-author oracle** — the pattern already working for `TC_RESPONDER/1` via xelixir's emulator.
2. **Whether the oracle is right.** Same argument. A false-PASS oracle is invisible to a study that grades against that oracle. S3 prices the independent-author vs same-author difference; it does not eliminate it.
3. **Whether low differential detection means "substrates are redundant" or "generators are correlated."** This is **Grok's contribution, and it survives the rejection of Grok's design.** All paths were authored by the same human plus agents of the same generation from one schema, so a low V_cross is equally consistent with (a) the substrates genuinely offering no independent failure surface, and (b) the substrates offering one that correlated generators failed to exploit. **This study cannot separate those.** Grok: *"the panel has already decided what the result will mean."* The pre-committed decision rule here is the defense — the decision fires on the number regardless of which mechanism produced it — but the *interpretation* must stay agnostic, and any write-up claiming "substrates are redundant" rather than "measured differential detection was at chance" overstates the result.
4. **Anything below ~5 ppm.** Declared resolution floor of the hardware net. Cycle-level off-by-one is invisible here and belongs to sim oracles or a common timebase.
5. **Anything about `TC_RESPONDER/1` or sinc³ path-independence.** Both are single-path today. S3 grades their *oracles*, not their redundancy.
6. **Whether "cross-author" means cognitively independent.** S4's cross-author cells are authored by a different agent session, plausibly on the same underlying model family. Two agents of one lineage may share blind spots exactly as two lowerings of one schema do — Grok's warning at one level up. S4 measures **team/session independence**; do not report it as cognitive or organizational independence.
7. **Absolute timing truth**, until the observer's SNTP calibration is complete. Before that, the hardware net compares two uncharacterized crystals and yields a **ratio**, not a truth (GLM's own retraction, `Consilium3_Verdict.md` §D2/D3).

---

## 5. Cost estimate

Using the brief's per-path figures: analytic sim ~10³/s free · RV32I ISS seconds · `load_ram` 2–3 s zero wear · ESP flash 8–12 s · `vsim` minutes.

| Item | Loads/flashes | Machine time |
|---|---|---|
| Baselines: 12 schemas × 3 paths | 12 C (`load_ram`) + 24 flash | ~4 min load + ~4 min capture |
| S0 sanity: 20 in-coverage | ~14 flash + 6 load | ~30 min |
| S1 primary: 30 mutants × 12 captures, one path each (~10 per path) | 120 load (C) + 240 flash (A, B) | ~46 min load + ~36 min capture ≈ **1.4 h** |
| S1′ reserve (if triggered) | same again | **+1.4 h** |
| S2 common-mode: 10 | 0 — analytic sim only | free |
| S3: 15 D (ISS) + 15 RTL (`vsim`) | 0 | ~10 min + ~30 min |
| S4/C2: 30 mutants vs xelixir prose oracle | 0 — analytic sim only | free (external: 1 oracle) |
| **Total (no reserve)** | **~278 flash cycles, ~138 `load_ram`** | **~3.5 h machine time** |
| **Total (with reserve)** | **~518 flash cycles, ~258 `load_ram`** | **~5.5 h machine time** |

**Flash endurance impact: ~0.28 % of a 100k-cycle budget without the reserve block, ~0.52 % with it.** Negligible. Path C contributes zero wear.

**Agent time ≈ 2 days**, dominated by authoring `scripts/inject_fault.py`, the mutant pre-filter, and the Net-S/Net-X capture-diff harness — not by execution. This matches GLM's own estimate.

*For comparison, Muse's 360–600-mutant design was costed by its author at 10–12 h parallelizable and would consume roughly 10× the flash cycles. It buys a tighter CI (±0.037 vs ±0.18) than the decision requires: the threshold is a coin flip, not a fine gradation.*

---

## 6. Execution checklist

- [ ] `OBSERVER_E2E_OK` exists, including 24 h SNTP frequency calibration and the three observer self-tests
- [ ] Frozen vector set committed (12 schemas) — **before** mutant seeds are drawn
- [ ] `scripts/inject_fault.py` + mutant pre-filter + Net-S/Net-X capture-diff harness authored
- [ ] ~55 candidate mutants generated, pre-filtered to U = 30
- [ ] **S0 run. ≥18/20 or ABORT.**
- [ ] Baselines captured: 12 schemas × 3 paths
- [ ] S1 run, X counted, decision read off §3.3 **without discussion**
- [ ] S1′ only if 11–19/30
- [ ] One-page prose requirements doc for `TC_BEHAVIOR` written (serves S2 **and** S4/C2)
- [ ] xelixir-authored prose-derived oracle received; C2 graded on the same 30 mutants; `X_A2` and `X_C2` reported **as counts**
- [ ] S2 and S3 run and reported — **neither gates a decision**
- [ ] Result written up with: the resolution floor, the per-class "anecdote" label, and the §4 limits restated verbatim

---

## 7. Scheduled follow-on (not part of this study)

**Muse's precondition, deferred.** Porting `TC_RESPONDER/1` to Paths A/B/C so that four lowerings share one non-trivial behavior is the single change that would make a *second*, far more informative study possible — it is also Kimi's KEEP-branch priority and it directly answers Kimi's Round-3 charge that the multi-path thesis is tested only where it is unnecessary. It is out of scope here because it does not exist yet. **If this study returns KEEP, that port is the next task. If it returns COLLAPSE, the port is cancelled and the freed capacity goes to the cross-author oracle instead.**

---

*Committed 2026-08-25, before any defect injection. Six of nine seats submitted a pre-registration; five labs represented. Metric adopted from the independent convergence of Muse Spark, Qwen3.8 and GLM. Case-control construction, threshold, arm structure, class taxonomy, statistical basis and anti-gardening rule adopted from GLM. Common-mode calibration arm adopted from Qwen3.8 and GLM jointly. Oracle-disabled tiebreak adopted from Qwen3.8. Retirement structure adopted from GLM. Two submissions (Grok's schema-only, DeepSeek's oracle-only) were rejected as rigged by construction, with reasons given in §2. Arm S4 (author independence) was adopted from the non-independent tenth seat with its confound corrected and one cell descoped; that seat is counted in nothing.*
