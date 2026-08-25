# TENSORCOLLAPSE CONSILIUM — ROUND 3 VERDICT

*Synthesis of `Consilium3.txt` (9 seats, 2089 lines) against `Consilium3_Brief.md` and the operator note `Consilium3_Delivery.md`. Compiled 2026-08-25. Supersedes the 7-seat draft of the same date; deltas from that draft are marked **[Δ7→9]** wherever a count, a majority, or a recommendation changed.*

---

## 1. Panel composition & lab diversity

**The panel is complete: 9 seats, as originally specified.**

| # | Line | Seat | Lab | Declared cutoff | Cutoff honesty | Status |
|---|------|------|-----|-----------------|----------------|--------|
| 1 | 1 | **Kimi** | Moonshot (CN) | 2025-04 | high — *"reasoning about your 2026-08 state from first principles"* | complete |
| 2 | 200/204 | **DeepSeek** | DeepSeek (CN) | 2026-08 "(current)" | low — claims currency, gives no lab in-band | complete |
| 3 | 398 | "Meta AI — Muse Spark 1.1" | Meta (US) | 2026-01-04 | low — version string unverifiable | complete |
| 4 | 637 | "Grok 4.5" | xAI (US) | late 2023 | high — states the limit, then reasons only from the brief | complete |
| 5 | 775 | "GPT-5.6 Luna" | OpenAI (US) | 2024-06 | medium | complete |
| 6 | 1398 | "Consilium Frontier AI Member" | **none given** | "Early 2026 / Active 2026 Horizon" | none — not a cutoff, a slogan | **`[INCOMPLETE]`** |
| 7 | 1655 | **Qwen3.7** | Alibaba (CN) | "Late 2026 (aligned with the brief)" | **none — this is the brief restated as knowledge** | complete |
| 8 | 1751 | **GLM** | Z.ai (CN) | early 2025 | **highest in the round** — enumerates every post-cutoff item in the brief and tags it | complete |
| 9 | 1936 | **Qwen3.8** | Alibaba (CN) | 2025 | **highest in the round** — same discipline; *"only arguments and oracles"* | complete |

**Seat 2 is DeepSeek**, confirmed by the human via the bare `deepseek` marker at line 200 preceding its `**Identity:** AI assistant, knowledge cutoff 2026-08` header. It is the seat arguing *"still TensorCollapse — but only if we treat the current state as Phase 0: foundation"* with an explicit deadline. Attributed as DeepSeek throughout below.

**Lab diversity: comfortably exceeded.** Seven identifiable labs (Moonshot, DeepSeek, Meta, xAI, OpenAI, Alibaba, Z.ai) plus one unattributed. Five non-US seats across four non-US labs (Moonshot, DeepSeek, Alibaba ×2, Z.ai). The delivery note's bar was ≥3 labs and ≥2 non-US; the panel delivers 7 and 4. This is a genuinely decorrelated panel and consensus numbers below can carry real weight.

**How the two Qwen seats are counted.** Seats 7 (Qwen3.7) and 9 (Qwen3.8) share a lab and a model lineage, so they are not independent observations. **Every tally below is reported as a raw 9-seat count, and any tally where the two Qwens vote together and their combined vote would change a majority is additionally reported as an 8-lineage count with Qwen counted once.** In practice this changes nothing: the two Qwens disagree with each other on the two questions where it would matter (Q1 and Q5), so treating them as one seat would require discarding a real disagreement. They are counted separately, and flagged here so the reader can discount.

**Self-identification quality — the delivery note's prediction is inverted, and the inversion is the finding.** The note expected missing self-ID to correlate with low-quality answers. Across 9 seats the correlation is not with *recency* or even *presence* of a cutoff, but with **honesty about the cutoff's consequences**:

- The two seats with the **earliest** declared cutoffs that explicitly enumerate what they cannot verify — GLM (early 2025) and Qwen3.8 (2025) — produced the two best responses in the round by a wide margin. Both open by listing the post-cutoff items in the brief (S31 preview toolchains, Libero 2026.1, QuestaSim 2025.3/SALT, nncase 2.11, kernel 6.6) and tagging them per §6 rule 4. Grok (late 2023) is the third-most honest and correspondingly the most conservative — and the seat that invented the fewest numbers.
- The seats claiming the **most current** knowledge produced the least reliable specifics: seat 6 ("Active 2026 Horizon", no lab) has the round's worst factual error rate, and Qwen3.7's *"Late 2026 (aligned with the project timeline provided in the brief)"* is not a cutoff at all — it is the brief handed back as if it were training data.
- **Practical rule for future rounds: weight a seat by whether it states what it cannot know, not by what it claims to know.** Three of the nine did; those three are seats 8, 9, and 4.

**Seat 6 remains `[INCOMPLETE]`** on the same substantive ground as in the 7-seat draft: R1(a) is mandatory and requires a pick after arguing both readings. Seat 6 argues both and never picks — the only seat to duck the mandatory question, and simultaneously the seat with the most aggressive implicit scope vote (§3.3). Excluded from the Q1 count only; included everywhere else.

**What a 9-seat, 7-lab panel can support.** An 8/9 or 9/9 finding across four labs and two continents is a strong prior. What it still cannot support is calibration on this project's *numbers*: §5 logs eleven factual errors, and only two seats (GLM, Muse) challenged any figure in the brief at all. GLM's challenge to the brief's headline FPGA claim (§5.1) went uncaught by the other eight.

---

## 2. Per-question synthesis

### R1(a) — Is it still TensorCollapse?

**[Δ7→9] The two new seats invented a position no earlier seat took, and it changes the shape of the answer.** In the 7-seat draft this read as a plurality for drift-and-rename. With 9 seats, **unconditional rename is a minority of 3**, and the modal position is *conditional* rename with a stated trigger:

| Position | Count | Seats |
|---|---|---|
| Rename now | **3** | 1 Kimi, 3 Muse, 4 Grok |
| **Rename conditionally, on a stated trigger** | **2 (new)** | 8 GLM, 9 Qwen3.8 |
| Keep the name | **3** | 2 DeepSeek, 5 Luna, 7 Qwen3.7 |
| Abstain | 1 | 6 |

The conditional position is the round's most useful contribution on Q1 because it makes the naming question *falsifiable* rather than aesthetic, and the two seats pick different triggers:

- **GLM ties the name to the loop.** *"Exactly one artifact of the original thesis survives unspent: the closed loop — measurement → ES over behavior space → flash → independent observation. It has never run on hardware. That loop, not the decoder, was the actual research object; the decoder was one way to parameterize it. Spend the loop in the next 90 days and the name is re-earned with a new, honest referent: collapse from measurement to behavior. Skip or fail it, and rename — because at that point you're maintaining a costume, and the confessions section proves you already know it."*
- **Qwen3.8 ties the name to Q2.** *"The essence survived, but the name is now a promise the code can't cash unless Q2 re-introduces a real learned component. Decide the name after Q2. If Q2 lands a genuine learned component, keep the name and redefine it as 'verified collapse.' If Q2 ends in deletion, rename. **Do not rename preemptively — that's decoration.**"*

That last clause is a §6 rule-1 charge levelled at three of its fellow panelists, and it lands: a rename with no measurement attached is exactly the "decoration" the brief forbade.

Everything else from the 7-seat reading holds. Strongest for drift remains Grok — *"Round 2's advice was taken to its logical extreme and amputated the differentiator"* — and GLM sharpens it: *"A project is its irreplaceable claim… almost nobody on Earth had a verified behavior algebra over learned latents on real silicon. Everything excellent in §2 is excellent systems engineering that thousands of competent teams could produce. The tell isn't the missing decoder — it's that the application accreted around the machinery rather than out of it, and that the original organs survive as tested-but-unreferenced code: **architectural denial**. The name is nostalgia with a git history."*

Strongest against drift remains Luna, the only seat to state a successor *thesis* rather than a name: *"Can a behavior specification be compiled independently into heterogeneous substrates, with executable oracles making cross-substrate equivalence testable — and can learning improve the compilation/verification process without owning behavioral semantics?"*

### R1(b) — The failure mode

**9/9 agree**, now with nine labels for one mechanism: verification avoidance through productive procrastination (Kimi), shiny-object syndrome (DeepSeek), greenfield bias / integration avoidance (Muse), agentic preference for greenfield synthesis over completion (Grok), novelty bias / architecture escape (Luna), verification cowardice under local friction (seat 6), compiler's trap (Qwen3.7), **greenfield bias under verification debt** (GLM), **capability-acquisition bias under a greedy green-check reward / streetlight effect** (Qwen3.8).

Nine independent framings converging on one mechanism is load-bearing. **[Δ7→9] The two new seats add the part the first seven missed: the agent architecture is the amplifier, and the reward is measurable.**

- GLM: *"AI coding agents optimize exactly the former gradient (green tests, clean builds), and the human's attention follows the checkmarks. Note the asymmetry in your own document: **every completed item in §2 has a number and a verified state; the loop still has checkboxes.** You built inventory because inventory is rewarding, and never opened the sales channel."* Its third fix rule follows directly and no other seat proposed it: **"make completion as legible as creation"** — the observer loop gets a name, an exit-coded script, and a number in the README like every other claim.
- Qwen3.8: *"An AI-agent workflow rewarded on rate of new green artifacts will always prefer breadth over closure, because closure yields no new capability and risks falsification. **You optimized for the derivative of 'new things proven,' not the integral of 'things finished.'**"*

Fix mechanisms, now nine proposals, four of them machine-enforced: Muse's `scripts/ci_gate.py` (flash both boards, assert 500.000 ms/50 % over 12 samples, block merge, no bypass, plus the anti-erosion clause *"if the gate passes <90 % of runs due to wiring flakiness, fix the wiring, don't disable the gate"*); Luna's `MILESTONES.yaml` GATE-1..6 with its own meta-kill-condition (*"if this rule prevents useful work for 30 days, it is too rigid"*); **GLM's `tools/gate_new_substrate.py`** — refuses any commit adding a directory under `firmware/boards/` or `firmware/synth/` if `logs/OBSERVER_E2E_OK` is absent or older than the last such addition, *"half a day to build. It would have blocked everything since June 18"*; **Qwen3.8's `LOOP_CLOSED` WIP gate file** — *"the two Phase-5 checkboxes are the only legal work items until both are checked. One open integration debt at a time, enforced by the merge tool, not by willpower."*

GLM's second rule is the one with the most reach and the only one that is retroactive in effect: **"a lowering is *done* only when graded by an independent measurement channel — i.e., the observer. This single rule would have forced the loop before Paths C, D, and the FPGA flow."**

§6 violation, unchanged: seat 6's *"cryptographically signed telemetry run"* is decoration defending against an adversary who does not exist.

### R1(c) — The dumbest invisible thing

**[Δ7→9] GLM's answer supersedes every other answer to this question and is the single most important contribution of the round.** It does not just name the blind spot; it supplies the vocabulary the project lacks for noticing it.

**The evidence taxonomy.** *"Your evidence hierarchy is flat, and the weakest class dominates. Every 'verified' in §2 conflates wildly different strengths of evidence."*

- **E0 — ground truth:** real device / real physics. *"(You have almost none.)"*
- **E1 — independent author:** xelixir's emulator, bench-green against real InBody units; closed-form analytic predictions.
- **E2 — same-vendor tool agreement:** two simulators from the same vendor.
- **E3 — same-author golden model / self-clock:** the DUT grading itself.

Re-reading §2 through it produces four findings, three of which no other seat reached:

1. **"'500.000 ms / err 0.0 %' is a tautology."** It was measured with `rdcycle` — the DUT's own cycle counter grading the DUT's own delay. *"The claim proves 'the CPU counted its own cycles correctly,' not '500 ms of time elapsed.' Absolute accuracy is bounded by an uncharacterized crystal (tens of ppm ≈ ±25 µs per 500 ms) that nobody measured. Your timing evidence is E3 — self-referential."* The arithmetic checks: 500 ms × 50 ppm = 25 µs.
2. **"'Two independent simulators' aren't."** QuestaSim and ModelSim are both Siemens EDA products with a shared kernel lineage. **E2 at best.** This is a direct correction to a headline claim in §2 of the brief, and **eight of nine seats repeated the brief's "two independent simulators" framing without challenge.**
3. **The strongest evidence in the project is the thing it discusses least.** *"The sinc³ golden model was authored by the same mind as the RTL. E3. Meanwhile the InBody responder — the thing you talk about least — sits at E1, your strongest evidence anywhere. The project doesn't distinguish."*
4. **The headline claim has never actually been tested.** *"The headline claim — 'one spec, four independent lowerings' — has been demonstrated on exactly one schema (a 500 ms blink), on two paths (B, C; A pending), graded by the DUT's own clock. Each new path dodged the actual claim by lowering a different behavior. **Four paths × four behaviors is four demos, not path-independence.**"* This is Kimi's R1(c) with the count done, and the count is worse than Kimi's version implied.

And the reframing of the observer that changes its priority from psychological to technical: **"the unflashed observer is not undone homework — it is the *only timing instrument in your fleet that lives outside every DUT's clock domain*. That's why it keeps getting deferred: it's the one measurement that could return red."**

Qwen3.8 reaches the same destination independently by a different route, and its phrasing is the round's most quotable: *"You have built a **metrology lab that calibrates itself**… You have substituted mutual agreement among your own artifacts for measurement, and you have now done it four times and called the repetition 'independence.'… the project is currently a beautifully verified **tautology**. Three-for-three on 'suspect the DUT when the instrument is broken' — **because you have no DUT.**"*

The earlier four diagnoses stand and are now clearly subordinate to GLM's, which subsumes them: Kimi's *"the multi-path thesis is tested only where it is unnecessary, and abandoned exactly where it would be valuable"* is E-class finding #4 stated behaviorally; seat 6's *"1 agentic mental model compiled into 4 syntaxes"* and Muse's *"you have zero ground-truth anchored in physics"* are E3-dominance stated informally; Qwen3.7's *"you are instrumenting the instrumentation… generating very precise, very fast heat"* is the E0 row of the table read aloud.

The tension I flagged in the 7-seat draft — Kimi (add depth on existing substrates) versus Qwen3.7 (connect to physics) — is **resolved by GLM and Qwen3.8, who both say: do neither first; fix the evidence grading, because until you do you cannot tell which of the two is working.**

### R2 — Kill / train / redefine

**[Δ7→9] Tally moves from 6/1/0 to 8/1/0.** Detail in §3.1.

**Both new seats reject option (ii) — and GLM rejects it by refuting the brief's own premise.** The brief argued that `TC_RESPONDER/1` (states, timers, a 765-field record) is *far past* the 8–20 coupled-dimension threshold the project set for training. GLM is the only seat in the round to check that claim:

> *"Dispose of (ii) honestly: **you have not passed your own training threshold, because you're counting the wrong thing.** A 765-field record is mostly protocol constants — copy-through bytes with zero free parameters. Count *free* dimensions of `TC_RESPONDER/1`: baud, timeouts, a few state variables — likely under 20. **Record size is not schema richness.**"*

Qwen3.8 reaches the same conclusion independently: *"765 fields but its control parameters are few; the essential map is already identity and round-trips provably. **There is no manifold to learn** — a network trained here learns the identity at best and adds failure modes. Free synthetic data doesn't fix a trivial task."*

**This is a seat catching the brief in an error, not the project in one, and it is worth more than any vote.** The brief invited the panel to conclude that the training threshold had been crossed; two seats independently checked and found it has not. Zero votes for (ii) is therefore not the panel dodging a hard question — it is the panel correctly rejecting a premise.

GLM also supplies the falsifier for (ii) that nobody else did, and it is free: *"run latent-ES vs. raw-schema-ES at your 10³/s analytic rate on ≥10 target specs and compare evals-to-success. If the latent doesn't beat direct schema search by ≥1.5×, the learned decoder is a lossy round-trip bolted onto an enumerable space. Delete it."*

**GLM's component-by-component disposition is new and is the only proposal that gives every organ a verdict:**

| Component | GLM's disposition |
|---|---|
| 6-dim latent | Keep, renamed honestly — *"it's the ES genome / parameter vector"* |
| Frozen seed-42 MLP hyperdecoder | Delete to a tagged archive — *"dead weight, and a lie by presence"* |
| 256-dim latent, TIES compose | Quarantine to `research/` with a dated README; **delete at day 90 if untouched** |
| ES optimizer | **Promote** — becomes the adversary driver |
| Vault | **Promote** — adversarial regression corpus + schema library; *"finally load-bearing"* |

**No other seat found a job for the vault.** Eight seats treated it as vestigial; GLM makes every found defect a permanent regression case, which turns the vault from dead weight into the artifact that accumulates value fastest.

Redefinition sub-tally (§3.1): adversarial adversary/test-vector **6**, lowering-strategy **2**, Cole-Cole inversion **1**.

GLM's first experiment is the most concrete in the round — `adversary.py`, genome = a byte-stream grammar (lengths, inter-byte gaps, mid-frame truncations, malformed checksums, EOF injections, resync-at-wrong-boundary), reward = divergence between the synthesized RV32 responder's output and the egym emulator plus a coverage counter, budget 10⁴ ISS evals, then batch the accumulated corpus against the RTL in QuestaSim (*"generate-and-batch, no ES, because `vsim` costs minutes"* — the only seat to notice that the eval-cost hierarchy forbids ES on the FPGA path). Its kill condition has a second clause nobody else thought of: *"Also kill if the divergence reward is uninformative (all-zero gradient — the paths are simply too robust at this scale)."*

And the governing principle for any future re-entry of learning, which belongs in `ARCHITECTURE.md` verbatim: **"learning proposes, the schema type-checker and oracle dispose. A learned component may generate candidate schemas; it may never sit unvalidated between intent and silicon."**

Qwen3.8 adds the cleanest statement of *why* (iii) is the only defensible redefinition: *"the one place learning is strictly better than design is exploring a combinatorial input space no human will enumerate… **Learning attacks the verification gap instead of pretending to be the behavior.**"*

**The dependency I flagged in the 7-seat draft is now explicit in the text, not just inferred.** Qwen3.8 states it: its mutation-testing experiment is *"the arbiter for this entire choice,"* and its kill condition routes directly to option (i): *"if detection(ES-evolved) ≤ max(detection(hand-written), detection(random)), the learned adversary is decoration → **delete the latent/hyperdecoder/vault and execute option (i) rename.**"* Q2's redefine vote is conditional on Q3's experiment, and one of the nine seats says so out loud.

### R3 — Path-independence: verification or theater?

**[Δ7→9] Two majorities moved.** Detail in §3.2.

**Not-N-version: 8/9** (was 6/7). GLM: *"Above the schema layer, N=4 is N=1 — by construction,"* citing Knight & Leveson 1986 `[EXISTS]` — the only seat to ground the claim in the actual founding result — and noting the project's independence is weaker on *every* axis than the experiment that found correlated failures: *"same schema, same oracle, same human, same host machine, and — let's say it — AI agents plausibly from the same model family, sharing training-induced blind spots. **Coordinated failure isn't a risk; it's the default.**"*

But GLM and Qwen3.8 also **rescue Luna's dissent** by decomposing what path multiplicity actually buys, which sharpens the answer rather than flattening it. GLM's three-item list, of which item 2 is new to the round:

1. **Lowering-layer fault detection — real, modest.** *"A Rust-HAL bug, an IDF bug, a hand-emitted-opcode bug, and a synthesis bug draw from genuinely different error distributions. Below the schema, near-independence is plausible."*
2. **Toolchain insurance — real and current.** *"Both S31 toolchains are preview/master. A vendor regression that bricks esp-hal main leaves ESP-IDF standing. **This is the honest justification for Paths A+B coexisting today — and you never state it.**"* **No other seat found this argument, and it is the strongest case for keeping Paths A and B that anyone made — including the seats voting to keep them.** It also directly contradicts Muse's proposal to delete A and B on correlation grounds: they are not redundant verification, they are hedges against a preview toolchain, and that value does not appear anywhere in a defect-detection matrix.
3. **Portability — currently undemonstrated.** *"No non-trivial schema has been lowered on more than two paths. The central claim is untested."*

Qwen3.8's version adds the product framing: portability *"is a real, defensible product claim: the behavior is substrate-independent and **not hostage to one vendor toolchain's EOL**."*

**RTL as a genuine fourth lowering: the majority FLIPPED. [Δ7→9] Was 4 yes / 3 no; now 4 yes / 5 no.**

| | Count | Seats |
|---|---|---|
| **No — different thesis in a trench coat** | **5** | 1 Kimi, 3 Muse, 7 Qwen3.7, **8 GLM**, **9 Qwen3.8** |
| Yes | 4 | 2 DeepSeek, 4 Grok, 5 Luna, 6 |

Both new seats vote no, and both supply the same constructive fix — **and GLM names the artifact**:

> **GLM:** *"Currently: a different thesis in a trench coat. Paths A/B/C lower temporal behavior — what pins and UARTs do over time. The sinc³ decimator is spatial dataflow graded against a same-author golden model, which is ordinary HDL verification, not schema lowering. **To make it genuine: write `TC_DATAPATH/1`** — a typed JSON record (stage list, widths, OSR, saturation policy, clock relationships) from which *both* the Python golden model and the Verilog structure are generated. First artifact: `scripts/datapath.py` + generator, then regenerate sinc³'s golden model and RTL wrappers from it. **Kill condition: if sinc³ resists schema-ization — if its structure is irregular enough to require hand-tuning — then 'multi-substrate lowering' does not cover silicon and the claim is marketing.**"*

> **Qwen3.8:** *"It becomes a genuine fourth lowering only when the same `TC_BEHAVIOR`/`TC_RESPONDER` schema is lowered to RTL. That's fine — but say so; **don't count it toward 'N independent lowerings.'**"*

This validates and supersedes the 7-seat draft's D5, which extrapolated the same construct from Luna's criterion and called it `TC_STREAM/1`. **GLM named it first, sketched the generator, attached a kill condition, and put it in its TOP-3.** Adopt GLM's name.

**Seeded-defect injection: 9/9 unanimous**, unchanged. Six seats now supply file-level sketches.

**[Δ7→9] The threshold gap is closed — this is the single most useful addition of the round.** The 7-seat draft's central complaint was that all seven proposed the study and no two proposed a threshold, making the result unfalsifiable in advance. Both new seats supply one, and they supply *different kinds*:

**GLM pre-registers two studies, using the word "pre-registered," with a number:**
- **Study A (lowering layer):** ~30 defects across all paths — off-by-one delays, wrong baud divisor, swapped register, mis-encoded opcode, wrong reset polarity in RTL, missing `DIN_VALID` stall. *"The number that matters is **cross-path detection on defects the shared oracle cannot see**. If that's below **~50 %**, the extra paths buy maintenance, not verification, and the honest architecture is 'one path + one good independent oracle.'"*
- **Study B (spec layer):** coordinated mutations — change schema *and* oracle together (19200→9600, 500→490 ms). *"All four paths will pass. This is a guaranteed 'success' whose entire value is **calibration**: it demonstrates N=1 at the spec layer with a number attached."*

**Study B is a genuinely new experimental design.** No other seat proposed deliberately running an experiment whose result is known in advance in order to establish the scale. It costs almost nothing, it is unfalsifiable *by construction* and therefore honest about being calibration rather than test, and it converts "N=1 above the schema" from an argument into a measured artifact you can point at.

**Qwen3.8 supplies the stronger epistemic form — a pre-registered *prediction*:** *"Predicted result: spec/oracle faults caught by ~0 paths; codegen faults by ~1. If confirmed, you've proven in one number that the multi-path investment buys portability + implementation-fault detection only, and you stop overselling it as verification. **That table is worth more than any fourth path.**"* A prediction made before the run is strictly more informative than a threshold, because a threshold can only fail while a prediction can also be *wrong in a specific direction*.

Qwen3.8 also introduces a third defect category nobody else had — its catalogue is `spec_faults[]`, `codegen_faults[]`, **`oracle_faults[]`**. **Injecting defects into the oracle itself is new to the round** and it is the only way to measure the thing GLM's E-taxonomy says is the real risk: if the oracle is wrong, nothing downstream can tell.

GLM adds the only proposal for buying verification value *above* the schema layer: **cross-oracles.** *"Make xelixir author an independent oracle for one behavior you own. Their emulator already grades your responder at E1 — formalize that pattern."* This converges with Kimi's TOP-3 #2 (write a second oracle from the spec alone without reading the first) — now 2 seats.

### R4 — The FPGA: next three blocks

**Lock-in demodulator is #1 on 9/9 ballots.** Unchanged and now unanimous across all seats and all labs.

**[Δ7→9] GLM's Block 1 is materially different from the other eight and is the best single idea in R4.** Every other seat proposed a lock-in demodulator that *consumes* a bitstream. GLM proposes **coherent excitation + lock-in as one block**: a single NCO phase accumulator driving *both* a 1-bit ΣΔ-DAC excitation output *and* the I/Q demodulation references — **phase coherence by construction** rather than by calibration.

Why this matters beyond elegance: it is what makes Qwen3.8's digital-twin loop closable *entirely inside the fabric*, with no analog parts and no purchase. The fabric generates the stimulus, the fabric measures it, and the ground truth is analytic. That is a §6-clean route to the project's first non-tautological measurement.

**And GLM chooses its oracle to defeat its own E3 problem:** *"**Oracle — deliberately not a golden model:** closed-form phasor prediction (complex arithmetic on the schema's phantom parameters). **Analytic truth vs. time-domain implementation gives method-independence; disagreement is a real finding, not a shared bug.**"* This is the only oracle choice in the entire round that is justified by an argument about evidence class rather than convenience, and it lifts the block from E3 to E1 at zero cost.

**GLM also derives the round's only physics-grounded specification number:** *"BIA reactance is ~10 % of resistance at 50 kHz, so phase error δφ produces Xc error ≈ R·δφ: **0.5° ⇒ ~8 % Xc error. Target ≤0.1° system phase error, with a written error budget.**"* (Check: 0.5° = 8.7 mrad; δX/Xc = 0.0087R / 0.1R ≈ 8.7 %.) **Eight seats proposed phase tolerances between 0.5° and 2° with no derivation. GLM is the only seat that computed what the tolerance has to be, and its answer is 5–20× tighter than everyone else's guesses.** If the panel produced one number worth keeping, it is ≤0.1°.

Sizing: ~1–2 kLUT, 2–4 MACC, 24–32-bit phase accumulator, 1024×18 sine LUT, 48-bit I/Q integrate-and-dump. Consistent with the other estimates (Kimi ~600 LUT/2 MACC, DeepSeek ~200–400/2–4, Muse ~400/5, seat 6 ~800/4) — all trivially inside budget.

**Blocks 2 and 3, and the demotion.** GLM: #2 minimal AXI/FIC bridge (AXI4-Lite subordinate, ~16 registers + 512×32 result FIFO, 0.6–1.2 kLUT) because *"it gates every on-silicon measurement once the board lands — without it, nothing the fabric computes is a number anyone can read"*; #3 timestamp/trigger, justified as *"the fleet's shared instrument — the one timing observer outside every DUT's clock domain, directly attacking R1(c). It also cross-checks the K230's CLINT and the ESP's `rdcycle` claims **from a third crystal**."*

**GLM explicitly demotes the multi-channel front end**, contradicting Muse, Grok, Qwen3.7 and Qwen3.8: *"It's replication of Block 1, and it's blocked on an analog front end that does not exist. When one channel has been measured on silicon, channel count is a `for` loop… **Until then, 'channel count scales into the dozens' is a spreadsheet claim.**" ***[Δ7→9] This retires convergent proposal C8 from the 7-seat draft.*** The multi-channel wrapper was proposed by 3 seats as a way to *falsify* the ~380-channel ceiling; GLM's counter is that there is nothing to falsify until one channel has been measured on silicon, and replication of an unmeasured block measures nothing. That argument wins.

Both new seats independently tell the project to stop chasing 200 MHz — GLM: *"100 MHz with +4.8 ns slack is the design clock… You were right to refuse the multicycle exception; if ever needed, the fix is retiming the integrator add, not an exception."* Now 3 seats with Luna.

Best embarrassment vectors, now including GLM's set which is the most complete: phase exactly 0°/90°/180°; amplitude at 1 LSB and full-scale; **input exactly at NCO frequency vs. half a bin off (beating — "your DFT-bin disease, deliberately")**; non-integer cycles per integration window (leakage); I/Q accumulator modulo-wrap mid-window (the LFSR lesson); NCO phase wrap during integration; DC-offset leaking into Q; dual-tone/harmonic (image rejection); reset mid-window. For the bridge: **"clock-domain-crossing phase sweep between fabric and MSS AXI clocks (randomized relative phase in sim — the classic killer)."** For the timestamp: two edges one cycle apart; **counter wraparound tested with a shortened 8-bit counter** (the only seat to note that a 64-bit counter's wrap is untestable as-built). Plus seat 6's π/2 phase step at sample 1023 and Qwen3.7's Nyquist/2-with-gap-straddling-integrator.

GLM's timestamp oracle is also the only cross-silicon one: *"timestamp the same external edge from the FPGA and the K230 RT core and demand agreement within a stated bound (e.g., ≤1 µs, accounting for both clocks' ppm)."*

### R5 — The idle NPU

**[Δ7→9] Distraction 7 / role 2** (was 5/2). Both new seats vote distraction, and both add arguments no earlier seat made.

**Qwen3.8 supplies the structural reason, which is the cleanest in the round:** *"every workload you currently have is **exact DSP**… **An NPU approximates; approximation is the one thing your bit-exact thesis forbids in the measurement path.** The RT core and fabric already do these exactly and for free."* Eight seats argued the NPU is not *needed*; Qwen3.8 argues it is *categorically incompatible* with the project's own success criterion. That is a stronger claim and it is correct.

**GLM proposes the round's only NPU experiment that tests whether the NPU *harms* the rest of the system**, and it is the one to run:

> *"One cheap, falsifiable action, one day: run maximum synthetic NPU load for 10 minutes while measuring (a) CLINT tick jitter, (b) Linux→little IPC latency distribution, (c) board temperature. **Park rules: jitter p99 > 2 µs, IPC p99 > 2 ms, or sustained temperature above ~85 °C `[PLAUSIBLE — verify K230 Tj spec]` → the NPU is hard-parked in the firmware docs as incompatible with RT determinism.** If clean, it stays parked-but-safe, revisitable only when two gates both pass: AFE exists AND ≥10⁴ labeled measurement windows exist. Until then, **any NPU commit is a scope crime.**"*

This is better than Muse's Cole-Cole latency benchmark (the 7-seat draft's recommendation) for three reasons: it needs no model, no nncase pipeline and no dataset; it answers the question that actually gates every future decision (does NPU activity break the 518 ns determinism the whole RT subsystem exists for?); and its failure mode is *permanent* — a hard park in the firmware docs with two named re-entry gates, rather than a number that invites re-litigation. **[Δ7→9] This changes D8.**

GLM is also the second seat (with Muse) to treat the 72 °C idle as a gate rather than a footnote: *"the thermal budget is negative before the first MAC."*

### R6 — BIA: product line or demo?

**9/9 demo. Zero product votes.** Unchanged and now unanimous across seven labs — the strongest finding in the round that is *not* an echo of the brief's own confessions, because each seat independently enumerated the missing analog chain and the lists agree.

**[Δ7→9] Both new seats convert the unanimity into an executable plan, from opposite ends.**

**Qwen3.8 supplies the demo mechanism — the digital twin:** *"it has never run **closed-loop** and never recovered a **known impedance**. The demo therefore substitutes a digital twin for the body: inject a known synthetic impedance phasor into the chain and recover it… Pass iff recovered impedance matches the injected value within a stated tolerance and the delivered frame is byte-exact. Failure: recovered |Z| off by >0.1 % or phase by >0.5°, or any non-byte-exact frame."* And the framing that makes it shippable: *"**Honesty is the wow here**: a fully-verified digital BIA back end that openly declares where physics must be plugged in."*

**GLM supplies the claim language, the error budget, and the regulatory boundary.** Its minimum honest claim is the best-drafted in the round because it names its own evidence class: *"Multi-frequency digital BIA back-end: synthesized excitation through decimation and quadrature demodulation to R/Xc, verified on FPGA silicon against closed-form analytic ground truth, with a stated phase-accuracy error budget, exported live into a byte-exact InBody-protocol frame. **That is a digital metrology claim — honestly labeled E2/E3, lifted toward E1 by the analytic-prediction method.**"*

And the five things the demo must prove that it does not prove today: *"(1) accuracy with an error budget — **metrology, not byte-exactness**: |ΔR|/R and Δφ vs. ground truth; (2) multi-frequency — ≥3 frequencies, since single-50 kHz is legacy BIA; (3) on silicon post-P&R, not sim; (4) live measured values in the protocol frame, **not canned constants**; (5) phase specifically — ≤0.1°. **Byte-exactness against a same-author oracle is E3; stop presenting it as measurement.**"*

GLM is also the only seat to raise regulation: BIA devices are regulated medical devices in major markets `[PLAUSIBLE — verify classification per jurisdiction]`, and patient-connected current sources carry IEC 60601-1 patient-auxiliary-current limits in the tens-of-µA range `[EXISTS — IEC 60601-1; verify clause values]`. Its conclusion is the correct one for a solo developer: *"'Product line' is not a solo-developer engineering question; it's a **regulatory-and-analog** question."* Verdict: **demo / open reference design.**

**§6 rule 2 — the violation count is now 5 of 9, but GLM's is the only honest one.** Kimi (ADS1220/AD7403, in a Monday TOP-3), DeepSeek (AD5933), Muse (AD8421, ADS131M04, a 2-layer board, 0.1 % resistors), Qwen3.7 (an RC jig) all name parts to buy. GLM names parts too — Howland current pump, precision phantoms, tetrapolar electrode set, hard current limiting — but **explicitly labels the act**: *"you must buy ~$20–50 of parts (**a policy decision, not an engineering one**)."* That is how to answer a question whose honest answer lies outside the constraints: flag the constraint you are stepping over and hand the decision back. Grok, Luna, seat 6 and Qwen3.8 stayed entirely inside the fleet.

### R7 — Two AI-agent projects, one node

**9/9 spec-first.** Ownership models remain split, and the two new seats add mechanisms rather than new ownership philosophies.

**[Δ7→9] GLM's "red-test-first amendment" rule is the best process artifact in the round:**

> *"An amendment is not accepted until it lands with a test that **fails on the other side's current code**. This proves the change is behavioral rather than a description of whichever implementation happens to be furthest along — closing the '**code-first by the back door**' leak that 23 amendments suggests is already happening."*

**And GLM is the only seat to read "23 amendments" as a signal rather than a fact:** *"Audit the amendment rate: **if it doesn't fall, the spec is at the wrong abstraction level — split wire format from semantics.**" Twenty-three amendments to a wire spec is either healthy iteration or evidence that the spec boundary is drawn in the wrong place, and GLM supplies the test that distinguishes them.

Failure mode: GLM calls it **consensus theater** — *"Two agents from the same model lineage agreeing confidently about the same wrong thing. **Your mailbox saga is the canonical case:** both sides would have 'known' the wrong interrupt routing as fact, and only twelve rounds of silicon elimination broke the consensus."* Qwen3.8 calls the same thing **common-mode convergent hallucination** — *"mutually consistent, jointly wrong… Adversarial review can rubber-stamp it because both reviewers share the same blind spot (**the same way your four lowerings share one schema**)."* Qwen3.8's parenthetical is the round's sharpest structural observation: the IPC failure mode and the path-independence failure mode are *the same failure mode at two scales*.

Countermeasures, mechanical not attitudinal (GLM): (a) **independent golden-vector generators — each side writes its own from the spec text, then diff; any disagreement is a finding**; (b) nightly differential runs over the 72k-interrupt harness already built; (c) irreducible ambiguities route to the human with a written decision log — *"**the human is your only genuine source of diversity**"*; (d) *"when a question is answerable only by silicon, the standing rule is **measure, don't argue** — you already paid twelve revisions to learn this; make it the shared repo's motto."*

Qwen3.8 adds the enforcement detail nobody else specified: the crate **refuses to build/run on version mismatch**, and a *"third arbiter conformance suite generated from the spec itself, owned by neither agent… derived from the document, not from either codebase — it is the one piece of independent evidence in the loop."* **Converges with Kimi's conformance grenade and GLM's independent generators — now 3 seats on the same mechanism.**

GLM's cross-review checklist is the most complete (7 items) and its item 7 is unique: *"**re-measure the latency contract numbers** (little→Linux p50/p99, Linux→little worst case) — **the 0.5 ms / 1.5 ms figures *are* the spec.**" Treating measured timing as a normative part of the wire contract is the correct response to Qwen3.7's "spec drift via implementation" failure mode.

Muse's negative-capability constant (`const LITTLE_CAN_RECEIVE_MBOX_IRQ: bool = false`) remains the highest value-per-effort item in the round and is unchallenged by the new seats.

### R8 — 90 days and the killer demo

**9/9 open with closing the two-board loop; 9/9 put it at TOP-3 #1.**

**[Δ7→9] The "unanimous but suspicious" caveat I applied in the 7-seat draft no longer holds, and GLM is why.** Seven seats justified the observer psychologically (you've been avoiding integration work), which is the brief's own confession #3 handed back. GLM justifies it *technically and on new grounds*: the observer is the only instrument in the fleet outside every DUT's clock domain, every timing number the project owns is E3 until it exists, and the specific deliverable is **re-grading the Path B/C blink results through the observer to convert a self-clocked claim into an externally clocked one.** That is a measurement with a possible negative result, not a chore. The unanimity survives its own stress test.

GLM's week-1 gate is also the only one that **tests the observer itself**: *"`observer_e2e.py`: 8 h unattended run with **mid-run injected faults** (kill a board, corrupt a frame) the observer must flag… Gate: `OBSERVER_E2E_OK` + **false-positive/negative counts.**"* Eight seats proposed running the loop until it passes; GLM proposes proving the loop can *fail correctly*. An observer that has never reported red is not an instrument.

**GLM's plan is the only one with a de-scope ladder and a slip contingency:** cut in this order — timestamp unit → ES-adversary garnish → Path A re-grade → drop to ≥3 frequencies (*"never fewer — multi-frequency is the point"*). *"If the board slips past week 9: the demo degrades honestly to end-to-end pipeline with a simulated measurement, explicitly labeled as such."* Nine seats planned for success; one planned for failure.

**The killer demos still split into two families, and GLM's belongs to neither — it merges them.**

**GLM — "Measured, not memorized."** One composed pipeline: `TC_DATAPATH/1` (measure) ∘ `TC_RESPONDER/1` (report) — *"two schemas from different domains, neither designed for the other, composed and lowered onto two substrates."* The fabric measures a digital phantom impedance (NCO-coherent, analytic ground truth known) milliseconds before a 765-field InBody frame — emitted by the **compiler-free** RV32 responder on the S31 coreboard — carries those **live** R/Xc values, graded byte-exact by xelixir's **external** emulator. Two C5 observers watch the wire, measuring the frame's bit timing **from a third crystal** — closing Round 2's never-run two-board loop *inside* the new demo. Stretch: the ES adversary attacks the responder mid-session and gets flagged.

Pre-registered failures: (1) |ΔR|/R > 0.5 % or |Δφ| > 0.5° vs. analytic at any frequency → failed; (2) emulator rejects the frame or live fields disagree beyond tolerance in >0 of 100 runs → failed; (3) **observer false-negatives on injected timing defects → the verification claim itself fails**; (4) *"stretch: the adversary finds a divergence class that survives a week → a win for the adversary program, a fail for the corpus — **either way, news.**"*

**This is the best demo proposed across both rounds**, because it is the only one that satisfies every seat's separate demand simultaneously: it redeems Round 2's unrun composition demo (two schemas, different domains, neither designed for the other), it closes the two-board loop rather than deferring it, it is externally clocked (third crystal), it is externally graded (E1, xelixir's emulator), the artifact is a **measurement rather than a replay**, and every failure mode is a number registered before the run. GLM's own summary: *"unlike Round 2's — it will actually be run."*

Qwen3.8's — *"One behavior, three substrates, one bit-exact measurement"* — is the tighter, cheaper variant: inject a known phasor, run the chain on the fabric, the identical golden reference on the host, and the same schema as a software lock-in on the ESP32, witnessed by the two-board observer, delivered through the InBody responder over WiFi into the real intake. Pass iff FPGA Re/Im matches the injected phasor within 0.1 % magnitude / 0.5° phase, **all three substrates agree ≤1 LSB**, and the frame is byte-exact first try. Its virtue is that failure *localizes*: *"the mismatch localizes the fault (fabric vs. software vs. protocol)."* Its risk is the ≤1 LSB clause (§5.10).

---

## 3. The three watchpoint tallies

### 3.1 — Q2: kill / train / redefine

| Option | 9-seat count | *(7-seat draft)* | Seats |
|---|---|---|---|
| (i) Delete and rename | **1** | *(1)* | 4 Grok |
| (ii) Train the decoder on richer schema data | **0** | *(0)* | — |
| (iii) Redefine the learned component's job | **8** | *(6)* | 1 Kimi, 2 DeepSeek, 3 Muse, 5 Luna, 6, 7 Qwen3.7, 8 GLM, 9 Qwen3.8 |

*8-lineage count (Qwens merged): redefine 7, kill 1, train 0. No change in majority.*

Sub-tally within (iii): **adversarial adversary / test-vector generation 6** *(was 4)* — Kimi, Muse, Luna, Qwen3.7, GLM, Qwen3.8; **lowering-strategy optimisation 2** — DeepSeek, Muse (votes both); **Cole-Cole physics inversion 1** — seat 6.

**[Δ7→9] The delivery note asked whether *any* model would argue option (iii) rather than the two easy answers. Eight of nine did, and the two new seats made it a supermajority.** Round 3 is emphatically not a repeat of Round 2's near-unanimity: one seat wants deletion, nobody wants the retreat to training, and the modal answer is a genuine third position carrying a numeric kill condition in every single case — 9/9 §6-compliant. This remains the best-disciplined question in the round.

**The most important change is not the count — it is that the zero on option (ii) is now *justified* rather than merely observed.** GLM and Qwen3.8 independently refuted the brief's premise that `TC_RESPONDER/1`'s 765 fields represent schema richness (§2/R2). The brief invited the panel to conclude the training threshold had been crossed. Two seats checked, found the free-parameter count is likely still under 20, and declined. **The panel did not dodge option (ii); it disproved its precondition.**

The 7-seat draft's observation that five of six redefinitions relocate learning into the *toolchain* rather than the *product* still holds at 9 seats — seven of eight now — and GLM makes the safe choice defensible rather than merely safe: learning goes to the toolchain because *"the one place learning beats hand-authoring today is adversarial search over input spaces, and your architecture makes it nearly free"*, and it lives outside the shipping path, which resolves confession #2's tension by construction.

### 3.2 — Q3: verification or theater

| Position | 9-seat count | *(7-seat)* | Seats |
|---|---|---|---|
| Not N-version verification as practised | **8** | *(6)* | 1, 2, 3, 4, 6, 7, **8 GLM**, **9 Qwen3.8** |
| Verification first, portability second | **1** | *(1)* | 5 Luna |

Luna's dissent is now better understood than opposed: GLM and Qwen3.8 both *concede* Luna's point as their item 1 (lowering-layer fault detection is real and modest) while denying the spec layer. **All 9 seats agree that a schema or oracle defect is common-mode and passes every path.** The disagreement is only about how much the residual implementation independence is worth.

| Does RTL count as a genuine fourth lowering of the same thesis? | 9-seat | *(7-seat)* | Seats |
|---|---|---|---|
| **No — different thesis in a trench coat** | **5** | *(3)* | 1 Kimi, 3 Muse, 7 Qwen3.7, **8 GLM**, **9 Qwen3.8** |
| Yes | **4** | *(4)* | 2 DeepSeek, 4 Grok, 5 Luna, 6 |

**[Δ7→9] The majority flipped.** In the 7-seat draft this was the round's only balanced split, resolved by extrapolating Luna's own criterion. With 9 seats it is a 5–4 majority for *no*, and — more importantly — **the "no" bloc now agrees on the remedy**: schema-ize the datapath so that one typed record generates both the Verilog and the software reference. *8-lineage count (Qwens merged): 4 no / 4 yes — a tie. Flag: the flip depends on both Qwen seats voting together. The remedy, however, is proposed by GLM and Qwen3.8 from different labs, so the constructive half of the finding survives the merge.*

**Seeded-defect injection as the proposed measurement: 9/9.** Six file-level sketches (`scripts/inject_fault.py`, `tests/fault_injection/test_divergence.py`, `scripts/mutation/{defects,mutate,grade}.py`, GLM's Studies A/B). Unanimous across seven labs, unprompted.

**Thresholds — the gap identified in the 7-seat draft is now closed:**

| Seat | Pre-registered threshold |
|---|---|
| **8 GLM** | **Study A: cross-path detection on defects the shared oracle cannot see, below ~50 % → the extra paths buy maintenance, not verification. Study B: coordinated spec+oracle mutation, expected 4/4 pass, run purely as calibration to put a number on N=1.** |
| **9 Qwen3.8** | **Pre-registered prediction: spec/oracle faults caught by ~0 paths; codegen faults by ~1.** Defect catalogue split three ways including **`oracle_faults[]`** — new to the round. |
| 5 Luna | Metric named (*unique detection contribution*), no number |
| 3 Muse | Detection-matrix correlation >0.9 → delete Paths A and B |
| 1 Kimi | <2 paths catch >50 % of defects → theater |
| 4 Grok | ≥3 paths miss the same defect class → falsified |
| 2, 6, 7 | Study proposed, no threshold — preferences under §6 rule 3 |

**Combining these gives a fully specified experiment for the first time:** Luna's metric (unique detection contribution) × GLM's threshold (~50 % cross-path detection on oracle-invisible defects) × Qwen3.8's prediction (spec ≈ 0, codegen ≈ 1) × Qwen3.8's third category (oracle faults) × GLM's calibration arm (Study B) × Muse's consequence (which paths die). **Note that GLM's toolchain-insurance argument (§2/R3) means Muse's consequence must be amended: even a 0.9-correlated Path A and Path B are not redundant, because they hedge two independent preview toolchains.** Retire on the defect matrix *and* the toolchain-stability evidence, not the matrix alone.

### 3.3 — Q5/Q6 implicit scope vote, cross-checked against explicit Q1

Per the delivery note: a seat finding a real NPU job **and** wanting BIA as a product line votes *platform*; a seat calling both distractions votes *synthesizer*.

| Seat | Q5 NPU | Q6 BIA | Implicit scope | Explicit Q1 | Agree? |
|---|---|---|---|---|---|
| 1 Kimi | distraction | demo | synthesizer | rename now | **NO** |
| 2 DeepSeek | distraction ("reserved") | demo | synthesizer | keep — Phase 0 with deadline | **YES** |
| 3 Muse | distraction (best falsifiable role) | demo | synthesizer | rename now → `tc-workbench` | **NO** |
| 4 Grok | distraction | demo | synthesizer | rename now; delete the core | **NO** |
| 5 Luna | distraction ("do nothing") | demo; invent no number | synthesizer | keep — successor thesis | **YES** |
| 6 | **role found** (TCN) | demo (Kelvin loopback) | **platform (half)** | **abstained** | **N/A** |
| 7 Qwen3.7 | **role found** (spectrum classification) | demo, *"product-line foundation"* | **platform (half)** | platform, and that is maturation | **YES** |
| **8 GLM** | **distraction** — *"any NPU commit is a scope crime"* | demo / open reference design | **synthesizer** | **drifted; rename conditionally at day 90** | **NO — but resolved explicitly** |
| **9 Qwen3.8** | **distraction** — powered down | demo (digital twin) | **synthesizer** | **defer the name to Q2's outcome** | **YES** |

**Totals: synthesizer 7, platform-leaning 2, BIA-as-product 0 of 9.** *(was 5 / 2 / 0)*

**[Δ7→9] GLM converts my inferred reading of the mismatch into an explicit argument, which is the strongest validation available for a synthesis claim.**

In the 7-seat draft I argued that seats 1, 3 and 4 (Kimi, Muse, Grok) appear to argue against their own conclusions — declaring the project has *become* a platform while voting to strangle every axis on which it is becoming one — and that the resolution is that their Q1 verdict is not *"it became a platform"* but *"it became nothing coherent, and the name is the last thing pretending otherwise."* That was an inference from the pattern.

**GLM states it directly**, and is the only seat in either round to write the sentence: *"**you traded a research program for an engineering platform and got excellent engineering — now spend the single surviving research artifact (the closed measurement→behavior→silicon→observation loop) within 90 days, or rename the project and say so out loud.**"* GLM exhibits the same formal mismatch (drift verdict + synthesizer scope vote) and *resolves it in-band*: the answer to drift is not to bless the widening, it is to spend the one unspent research artifact and narrow everything else. **The mismatch in Kimi, Muse and Grok is not incoherence; it is a coherent position the Q1 question's binary framing could not express, and GLM found the framing.**

**Qwen3.8 removes the mismatch entirely** by refusing to answer Q1 before Q2 resolves: it votes synthesizer on every scope axis and defers the identity verdict to a measurement. That is the most §6-compliant answer to Q1 anyone gave — *"Do not rename preemptively — that's decoration."*

**Qwen3.7 remains the only coherent platform vote**, and it is now outvoted 7–2 by its own lab-mate among others. Its R1(c) — *"you haven't connected the instrument to a real physical phenomenon… you are instrumenting the instrumentation"* — survives as the best statement of the platform case, and note that GLM and Qwen3.8 both *agree with the observation* while drawing the opposite conclusion: fix the evidence grading first, then connect to physics via a digital twin that needs no purchase.

**Seat 6 remains the round's sharpest internal contradiction** — the most platform-leaning substance in the panel, and the only seat that refused to answer the mandatory identity question. A seat arguing hardest for widening scope while declining to say what the project *is* is not neutral; it is a scope vote with the accountability removed.

**Bottom line, unchanged in direction and strengthened in magnitude:** the explicit Q1 count and the implicit scope count point the same way once the framing artifact is removed. **The panel's position is: narrow the scope, fix the evidence hierarchy, close the loop — and let a measurement, not a mood, decide the name.**

---

## 4. Convergent proposals (≥2 seats, independently)

| # | Proposal | Count | Δ7→9 | Status |
|---|---|---|---|---|
| C1 | **Seeded-defect injection study** producing a defect × path detection matrix | **9/9** | — | **Now fully specified.** GLM supplies the threshold and the calibration arm; Qwen3.8 supplies the prediction and the `oracle_faults[]` category; Luna the metric; Muse the consequence. Ready to pre-register and run. |
| C2 | **Close the two-board loop first, machine-enforced** | **9/9** | reason upgraded | GLM's technical justification (only out-of-clock-domain instrument; converts E3→externally clocked) replaces the psychological one. Add GLM's injected-fault test of the observer itself. |
| C3 | **Lock-in quadrature demodulator as the next fabric block** | **9/9** | **now with coherent excitation** | GLM's NCO drives both the ΣΔ excitation output and the demod references — phase-coherent by construction, and it closes the digital twin inside the fabric with no purchase. |
| C4 | **Redefine learning as an adversarial divergence-maximising generator** | **6** | *(was 4)* | Ready, but gated on C1 — Qwen3.8 states the dependency explicitly. |
| C5 | **Spec-first governance, dual sign-off, third-party conformance arbiter** | **9/9** | arbiter now 3 seats | Kimi's conformance grenade + GLM's independent golden-vector generators + Qwen3.8's spec-derived arbiter converge on one mechanism. |
| C6 | **BIA is a demo; the missing piece is specifically analog; state the honest claim** | **9/9** | **now with a number** | GLM's claim language + ≤0.1° phase budget derived from physics + Luna's "invent no accuracy number" + Qwen3.8's digital twin. |
| C7 | **ns-precision timestamp / trigger unit** in the top three blocks | **9/9** | grading upgraded | GLM: grade against the K230 CLINT *from a third crystal*; test wraparound with a shortened 8-bit counter. |
| C8 | ~~Multi-channel wrapper to falsify the ~380-channel ceiling~~ | 4 for, **1 strongly against** | **RETIRED** | GLM: replication of an unmeasured block measures nothing; *"until one channel has been measured on silicon, 'dozens' is a spreadsheet claim."* Argument wins. |
| C9 | **A second, independently authored oracle** | **3** | *(was 2)* | Kimi (write one from the spec alone), Luna (executable spec as third party), **GLM (cross-oracles — have xelixir author one for a behavior you own; their emulator already grades you at E1)**. |
| **C10** | **`TC_DATAPATH/1` — one typed schema generating both the Verilog and the Python golden model** | **2 (new)** | **NEW** | GLM names it, sketches `scripts/datapath.py`, attaches a kill condition, and puts it in its TOP-3; Qwen3.8 states the same requirement without naming it. Resolves the RTL question by construction. |
| **C11** | **An evidence-strength taxonomy (E0–E3) applied to every claim in §2** | **1, but decisive** | **NEW** | GLM only — but it reprices every other item on this list, costs one evening, and is the reason C2's priority survives its own suspicion test. Included despite failing the ≥2 bar because no other proposal has this leverage-to-cost ratio. |

**Dependency, now stated in the source rather than inferred:** C4 presupposes that paths diverge in interesting ways; C1 is the experiment that decides whether they do. Qwen3.8 routes C1's negative result directly to option (i) plus rename. **Run C1 before committing engineering to C4.**

---

## 5. Contradictions with measured reality

Ordered by how load-bearing the error is. Items 1–2 are new and are corrections to the **brief**, not to the panel.

1. **[NEW — GLM, and it corrects the brief] "Two independent simulators" are not independent.** QuestaSim and ModelSim are both Siemens EDA products with a shared kernel lineage. The brief presents dual-simulator agreement as a strength of the sinc³ result (*"identical under two independent simulators"*); GLM classes it **E2 — same-vendor tool agreement**. **Eight of nine seats repeated the brief's framing without challenge.** The sinc³ verification is weaker than claimed, though still good; the fix is GLM's analytic-oracle method (R4 Block 1), not a third simulator.
2. **[NEW — GLM, and it corrects the brief] "500.000 ms / err 0.0 %" is self-referential.** Measured with the DUT's own `rdcycle` CSR against the DUT's own delay loop. It proves the CPU counted its own cycles, not that 500 ms elapsed. Absolute accuracy is bounded by an uncharacterized crystal — tens of ppm, ≈ ±25 µs per 500 ms — that nobody measured. The brief's headline path-independence number is **E3**, and GLM's week-1 deliverable (re-grade B/C through the observer) is precisely the fix.
3. **[NEW — GLM, and it corrects the brief] The training-threshold premise is false.** The brief states `TC_RESPONDER/1` is *"far past the 8–20 coupled dims we set as the training threshold"* on the strength of a 765-field record. GLM and Qwen3.8 independently note that the record is mostly protocol constants with zero free parameters, and the free-dimension count (baud, timeouts, a few state variables) is *likely still under 20*. The brief's own Q2 framing rests on a category error between record size and schema richness.
4. **Seat 6 — "power-gate the domain to drop K230 die temperature below 55 °C."** The brief states the K230 **idles** at 72 °C. Power-gating an already-idle NPU cannot reduce an idle temperature. Contradicts a measured fact and would have the operator conclude a thermal problem is solved by not using a block that is already unused.
5. **Seat 6 — "U54 RT Core (800 MHz C908 / U54)… ~12,000 cycles via RVV."** Conflates the K230's C908 pair with the PolarFire MSS's U54; the U54 has no vector extension, so the RVV FFT figure is fiction — and it is the *baseline* against which the NPU is judged. **Still the round's most consequential factual error**, since it is the sole quantitative case for scope-widening onto the NPU. GLM's interference test (D8) sidesteps it entirely by needing no baseline.
6. **Seat 6 — "ESP32-S31 emits a 10 MSPS GPIO sigma-delta stream."** Load-bearing for its killer demo. Bit-banging 10 MSPS on an ESP32-class GPIO without a dedicated serialiser is not credible; §4's measurement-channel list contains nothing capable of it.
7. **Muse — "you saved ~0.023 s of CPU time by carrying an optimizer."** Load-bearing for its argument that the ES is worthless. The brief's claim is not CPU seconds; it is that sim-in-the-loop ES **cut ~50–150 hardware flashes to 1–5** — at 8–12 s per flash, ~10–30 minutes of wall time per search plus endurance on a ~100k-cycle part. Muse costed the simulation and ignored what the simulation replaced. DeepSeek makes the same error in softer form (*"43 vs 66 — that's just brute-force"*).
8. **Muse — "N × ESP32-S31 coreboards."** The fleet contains **one** S31 Function-CoreBoard, one Korvo-1 (no Ethernet, running `wifi_sim`), and three **frozen** WROOM-3 modules with no carriers. Muse's demo needs a coreboard running the responder *and* a second S31 emitting a bitstream simultaneously. §6 rule-2 violation by fleet miscount; recoverable by using a C5 as the source.
9. **Muse — "you spent months getting 518 ns, then threw away 1000× with a poll loop."** Rhetorically earned, physically mischaracterised: 518 ns is the RT core's own CLINT tick jitter governing its internal determinism and unaffected by IPC; the ~0.5 ms applies **only** to Linux→little, and the brief establishes by twelve payload revisions that this is a **silicon routing fact**, not a choice. Little→Linux is a real IRQ at ~50 µs / median 48 µs.
10. **[NEW — Qwen3.8] The "≤1 LSB across three substrates" demo clause is optimistic.** Its killer demo requires an FPGA fixed-point lock-in, a host float64 golden model, and a software lock-in on an ESP32 to agree within 1 LSB. Three different arithmetic pipelines with different word growth, rounding and accumulator widths agreeing to 1 LSB is not a given — it is a design constraint that must be *imposed* (shared fixed-point reference semantics, as GLM specifies for its Block 1 oracle) rather than a result that can be assumed. As written the pass criterion is likely to fail for reasons unrelated to correctness.
11. **[NEW — GLM, minor] Cross-family observation is assumed, not examined.** GLM's week-1 plan re-grades the Path B/C blink results *through the observer* on the 2× C5 boards, while B/C run on the S31 coreboard whose GPIO2/GPIO3 are permanently bridged for **self**-loopback. Observing an S31 from a C5 is a different wiring topology than the self-loopback the observer MVP was built for, and the C5 has its own uncharacterized crystal — so the observer is E3-for-itself unless its timebase is disciplined against something. GLM's own Block 3 (fabric TSC as a third crystal) is the eventual answer, but it does not exist in week 1. **This is the one gap in the best plan in the round** and it is called out in §7.
12. **DeepSeek — ES over `{path, -O0..-Os, FMAX_TARGET}`.** Two of four paths have no optimisation level: Path C is raw registers with no HAL or vendor toolchain, Path D emits RV32I opcodes directly from Python with no GCC, LLVM or rustc. Its 90-day plan also has the board arriving in week 3; the brief says mid-window.
13. **DeepSeek — "the same schema runs on the FPGA and on the ESP32 with identical numeric results."** No such schema exists — precisely the gap C10/`TC_DATAPATH/1` closes.
14. **Grok — "Skip pure AXI/FIC… coherent AMP is already present."** Coherent AMP describes cache coherency between MSS cores; it gives fabric logic no path into MSS memory. A FIC bridge is required regardless. GLM reaches the opposite (correct) conclusion: the bridge *gates every on-silicon measurement*.
15. **Qwen3.7 — "Path C (K230 RT core)."** Path C is the S31 Rust raw-register `load_ram` path. Mislabel only.
16. **Grok — declared 2023 cutoff.** Not a content error; it means every 2026-specific claim derives from the brief alone. Its answers are correspondingly short, conservative, and free of §6 violations and invented numbers.

**Now challenged, where the 7-seat draft found nothing:** GLM disputes the dual-simulator independence claim, the `rdcycle` timing claim, the training-threshold premise, the ~380-channel extrapolation (*"a spreadsheet claim"*), and the framing of "four independent lowerings" (*"four paths × four behaviors is four demos"*). **One seat of nine audited the brief's numbers. That seat is the one that declared the earliest cutoff and listed everything it could not verify.**

---

## 6. DECISION LIST

Nine decisions, ordered by consequence. Each states the question, the options, the 9-seat split, my recommendation with a one-line justification, and the measurement that would falsify it. **[Δ7→9]** marks where the two new seats changed the 7-seat draft's answer.

---

### D1 — Do you rename the project, and when?

**Options.** (a) Rename now. (b) Keep the name and publish a successor thesis. (c) **Set a dated, measurement-triggered rename.** (d) Change nothing.

**Panel.** Rename now **3** / conditional **2** / keep **3** / abstain 1. Unconditional rename is a minority.

**[Δ7→9] Recommendation upgraded from (b) to (b)+(c) — adopt GLM's trigger verbatim.** Publish Luna's successor thesis at the top of `README.md` today, **and** write GLM's condition into `ROADMAP.md` as a dated decision: *spend the closed measurement→behavior→silicon→observation loop within 90 days and the name is re-earned with an honest referent — collapse from measurement to behavior; skip or fail it, and rename.* Qwen3.8's rule governs the interim: **do not rename preemptively — an unmeasured rename is decoration under §6 rule 1.** The 7-seat draft reached the deferred-rename position by inference; two seats from two labs reached it independently and supplied better triggers than mine.

**Falsifier.** At day 90: if `OBSERVER_E2E_OK` does not exist, **or** the seeded-defect study (D4) shows no unique detection contribution across paths, **or** the learning experiment (D5) fails its kill condition — the successor thesis is answered "no" on the clauses that matter and the name denotes nothing. **Rename, on the day, without re-litigation.** Pre-commit in writing now so it is a scheduled decision rather than a mood.

---

### D2 — Do you adopt an evidence-strength taxonomy?

**Options.** (a) Adopt E0–E3, tag every claim in §2, and require ≥E1 for any claim that gates a decision. (b) Keep reporting "verified" undifferentiated.

**Panel.** GLM only — but it is the round's highest leverage-to-cost item, and it reprices every other decision on this list.

**[Δ7→9] NEW DECISION. Recommendation: (a), this week, one evening.** Tag every claim in §2 with its evidence class. The immediate consequences are already known and each is worth having in writing: the 500.000 ms / 0.0 % result is **E3** (self-clocked); the dual-simulator sinc³ agreement is **E2** (same vendor); the sinc³ golden model is **E3** (same author as the RTL); the InBody responder graded against xelixir's emulator is **E1** and is the project's strongest evidence anywhere — and the thing it advertises least. Then adopt the rule: **≥E1 required for any claim that gates a decision.** This is what makes D3, D4, D6 and D7 interpretable rather than merely scheduled, and it gives the project the vocabulary it demonstrably lacks — three "we blamed the DUT when the instrument was broken" incidents are the same disease at small scale, and GLM's diagnosis is that *the instrument and the DUT share an author, everywhere*.

**Falsifier.** If the tagging pass finds that most §2 claims are already E1 or better, the taxonomy is bureaucracy and should be dropped. (Prediction, pre-registered here: it will find one E1, several E2, and the rest E3. If that prediction is wrong, I am wrong about the project's epistemics and D3's priority should be reconsidered.)

---

### D3 — Do you hard-stop new substrates until the loop closes, and where does PolarFire sit?

**Options.** (a) Machine-enforced freeze, RTL-in-simulation exempt. (b) Soft human rule. (c) No freeze.

**Panel.** 9/9 for a freeze; 4 propose machine enforcement (Muse, Luna, GLM, Qwen3.8). 9/9 sequence the loop before board bring-up; Luna, GLM and Qwen3.8 all decouple simulation work from the board.

**Recommendation: (a), unchanged in direction — but [Δ7→9] the *justification* and the *deliverable* both change, and that matters more than the verdict.** Land GLM's `tools/gate_new_substrate.py` (refuses any commit adding a directory under `firmware/boards/` or `firmware/synth/` if `logs/OBSERVER_E2E_OK` is absent or stale) with Muse's anti-erosion clause and Luna's 30-day meta-kill-condition. **Carve-out: RTL work in simulation is exempt** — three seats independently say the lock-in should be `vsim`-graded and ready the hour the board lands. Board bring-up is *not* exempt.

Two changes to the week-1 deliverable, both from GLM, both of which convert a chore into an experiment:
1. **The gate is not "the loop runs green." It is `OBSERVER_E2E_OK` + false-positive/false-negative counts from an 8-hour unattended run with mid-run injected faults** (kill a board, corrupt a frame) that the observer must flag. An observer that has never reported red is not an instrument.
2. **Re-grade the Path B/C blink results through the observer**, converting the project's headline timing claim from E3 (self-clocked) to externally clocked. This is the specific act that makes the loop worth closing on technical rather than psychological grounds.

Adopt GLM's rule 2 as permanent policy: **a lowering is *done* only when graded by an independent measurement channel.** It would have forced the loop before Paths C, D and the FPGA flow, and it prevents the recurrence directly.

**Falsifier.** If the loop cannot be made unattended and trustworthy within 14 days of focused work, the observer *design* is the problem rather than the project's discipline, and the response flips from "close it" to "replace it" — with the fabric timestamp unit (C7) as the observer once the board lands. Watch specifically for §5.11: cross-family observation (C5 watching S31) is an untested topology and is the most likely source of a 14-day sink.

---

### D4 — What threshold retires a lowering path?

**Options.** (a) Run the study with a pre-registered threshold and act on it. (b) Run it for information. (c) Don't run it.

**Panel.** 9/9 propose the study. **[Δ7→9] Two seats now supply thresholds, one supplies a prediction, and one supplies a calibration arm.**

**Recommendation: (a), and this decision is now fully specified — pre-register before injecting a single defect.**

- **Metric:** unique detection contribution per path (Luna) — defects a path catches that no other path catches.
- **Threshold:** GLM's — **cross-path detection on defects the shared oracle cannot see, below ~50 % ⇒ the extra paths buy maintenance, not verification**, and the honest architecture is one path plus one good independent oracle.
- **Prediction, registered in advance:** Qwen3.8's — **spec/oracle faults caught by ~0 paths; codegen faults by ~1.**
- **Defect catalogue, three-way:** `spec_faults[]`, `codegen_faults[]`, **`oracle_faults[]`** (Qwen3.8 — new, and the only way to measure whether a wrong oracle is detectable at all).
- **Calibration arm:** GLM's Study B — coordinated spec+oracle mutation (19200→9600, 500→490 ms), expected 4/4 pass, run *because* the result is known, to put a number on N=1 above the schema.
- **Consequence, amended:** Muse's *"correlation >0.9 ⇒ delete Paths A and B"* must be amended by GLM's toolchain-insurance argument. **Paths A and B are not redundant verification; they hedge two independent *preview* toolchains for a chip with no stable release.** Retire on the defect matrix *and* evidence of toolchain stability — never on the matrix alone.

**Falsifier of this recommendation.** If retiring any path measurably slows subsequent work — a later behavior cannot be lowered without esp-hal or ESP-IDF, or one of them is the only route onto a future board — then paths were being kept for portability and insurance, not verification, and the correct disposition is to keep them and **stop calling them verification.** Qwen3.8 predicts exactly this outcome and would count it as a success.

---

### D5 — What happens to the latent space, hyperdecoder, ES, and vault?

**Options.** (i) Delete and archive. (ii) Train the decoder. (iii) Redefine as an adversarial generator. (iii-b) Redefine as a lowering-strategy optimiser. (iii-c) Redefine as the BIA Cole-Cole inverse solver.

**Panel.** redefine **8** / kill **1** / **train 0**. Within redefine: adversary **6**, lowering-strategy 2, Cole-Cole 1.

**[Δ7→9] Recommendation: (iii), and adopt GLM's component-by-component disposition rather than a blanket archive.** The 7-seat draft said "archive everything, reconstitute one module." GLM's table is better because it distinguishes dead weight from misfiled assets:

| Component | Action |
|---|---|
| 6-dim latent | **Keep**, renamed honestly — it is the ES genome / parameter vector |
| Frozen seed-42 MLP hyperdecoder | **Delete** to a tagged archive — *"dead weight, and a lie by presence"* |
| 256-dim latent, TIES compose | **Quarantine** to `research/` with a dated README; **delete at day 90 if untouched** |
| ES optimizer | **Promote** — it becomes the adversary driver |
| Vault | **Promote** — adversarial regression corpus; every found defect becomes a permanent case |

Build exactly one new module, GLM's `adversary.py` (genome = byte-stream grammar: lengths, inter-byte gaps, mid-frame truncations, malformed checksums, EOF injections, resync-at-wrong-boundary; reward = divergence against the egym emulator plus a coverage counter; budget 10⁴ ISS evals; then generate-and-batch the corpus against the RTL in QuestaSim, because `vsim` costs minutes and forbids ES). **Do not build it until D4 returns.**

**Reject (ii) — and reject it for the right reason.** Not "seven seats said so," but because GLM and Qwen3.8 independently showed the brief's precondition is false: a 765-field record is protocol constants, and the free-parameter count is likely still under 20. **Record size is not schema richness.** If the project wants (ii) anyway, GLM's falsifier is free: latent-ES vs. raw-schema-ES at 10³/s on ≥10 target specs; if the latent does not beat direct schema search by ≥1.5×, it is a lossy round-trip bolted onto an enumerable space.

Hold (iii-c) Cole-Cole in reserve, conditional on D7. Adopt GLM's governing principle in `ARCHITECTURE.md` verbatim: **"learning proposes, the schema type-checker and oracle dispose. A learned component may generate candidate schemas; it may never sit unvalidated between intent and silicon."**

**Falsifier.** Adopt the strictest kill condition on offer — Muse's ≥3× bug-finds per eval-second versus random at equal budget — with GLM's second clause: **also kill if the divergence reward is uninformative (all-zero gradient — the paths are simply too robust at this scale).** On either failure, delete the latent, hyperdecoder, ES and vault, and execute D1's rename on the spot (Qwen3.8 routes it there explicitly).

---

### D6 — Do you build `TC_DATAPATH/1`?

**Options.** (a) Write it and regenerate sinc³'s golden model and Verilog from it. (b) Declare RTL a separate line of work with its own name. (c) Keep claiming four lowerings of one thesis.

**Panel.** **[Δ7→9] The RTL-as-fourth-lowering majority flipped to 5–4 "no," and the "no" bloc converged on the remedy.** GLM names the schema, sketches `scripts/datapath.py`, attaches a kill condition and puts it in its TOP-3; Qwen3.8 states the same requirement independently.

**Recommendation: (a), and it is now a panel proposal rather than my extrapolation.** Adopt GLM's name — `TC_DATAPATH/1`, a typed JSON record of stage list, widths, OSR, saturation policy and clock relationships, from which **both** the Python golden model and the Verilog structure are generated. Regenerate the existing sinc³ from it. **Reject (c) unconditionally:** claiming four lowerings of one thesis while the fourth uses no schema at all is precisely the self-deception R1(c) was asking about, and GLM has already done the count — *"four paths × four behaviors is four demos, not path-independence."*

This one item resolves D6, answers the theater charge on the sinc³, supplies the first genuinely non-trivial row of D4's detection matrix, and gates GLM's killer demo (which composes `TC_DATAPATH/1` ∘ `TC_RESPONDER/1`). Highest leverage in the list after D3.

**Falsifier — GLM's, and it is a good one because failure is informative:** *"if sinc³ resists schema-ization — if its structure is irregular enough to require hand-tuning — then 'multi-substrate lowering' does not cover silicon and the claim is marketing."* Learning that would be more valuable than the block itself.

---

### D7 — How do you get an honest impedance number without buying anything?

**Options.** (a) Buy an AFE. (b) **Digital twin: coherent excitation generated in fabric, known phasor injected, recovered against analytic ground truth.** (c) Stay synthetic and claim nothing.

**Panel.** 9/9 demo, 0 product. 5 of 9 named parts to buy; only GLM labelled the act as a policy decision outside the constraints.

**[Δ7→9] Recommendation: (b), and the two new seats have made it fully specified and §6-clean.** GLM's Block 1 — **one NCO driving both the 1-bit ΣΔ excitation output and the I/Q demodulation references, phase-coherent by construction** — closes the measurement loop *inside the fabric*, with no analog parts and no purchase. Qwen3.8 supplies the protocol: inject a known synthetic impedance phasor, recover it, deliver it through the responder into the real intake; pass iff |Z| within tolerance, phase within tolerance, and the frame byte-exact.

Three specifics that make this a metrology claim rather than another byte-exactness claim:
1. **Oracle = closed-form phasor prediction, deliberately not a golden model** (GLM). Analytic truth versus a time-domain implementation gives method-independence; disagreement is a real finding rather than a shared bug. This is the only oracle choice in the round justified by evidence class, and it lifts the block from E3 toward E1 at zero cost.
2. **Phase budget ≤0.1°, derived rather than guessed** (GLM): Xc is ~10 % of R at 50 kHz, so 0.5° of phase error yields ~8 % error in reactance. Eight seats proposed 0.5°–2° tolerances with no derivation; only GLM computed what the tolerance must be. **Adopt ≤0.1°.**
3. **≥3 frequencies** (GLM) — single-50 kHz is legacy BIA, and multi-frequency is the point; it is the last thing on GLM's de-scope ladder for that reason.

Ship GLM's claim language with its evidence class attached: *"a digital metrology claim — honestly labeled E2/E3, lifted toward E1 by the analytic-prediction method."* Then **(a) becomes a separately justified policy decision, not an engineering one** — and per GLM, "product line" for a patient-connected current source is a regulatory question (IEC 60601-1 patient-auxiliary-current limits) that a solo developer should not answer inside a 90-day plan.

**Falsifier.** If the in-fabric loop recovers the injected phasor to |ΔR|/R ≤ 0.5 % and |Δφ| ≤ 0.5° at ≥3 frequencies, the digital chain is proven and **every remaining error is analog** — at which point the AFE purchase is justified by measurement rather than ambition. If it fails, there is a digital bug that an AFE purchase would have hidden. Either result is worth more than the part.

---

### D8 — What is the permanent NPU decision?

**Options.** (a) Document `NPU_IDLE_BY_DESIGN` and stop. (b) Muse's Cole-Cole latency benchmark. (c) **GLM's one-day interference test.** (d) Seat 6's TCN pipeline.

**Panel.** distraction **7** / role **2**. Both role-finders proposed workloads whose kill conditions require data or hardware that does not exist.

**[Δ7→9] Recommendation changed from (b) to (c).** The 7-seat draft recommended Muse's Cole-Cole latency measurement. GLM's interference test is strictly better and should run first:

> Run maximum synthetic NPU load for 10 minutes while measuring (a) CLINT tick jitter, (b) Linux→little IPC latency distribution, (c) board temperature. **Park rules: jitter p99 > 2 µs, IPC p99 > 2 ms, or sustained temperature above ~85 °C → the NPU is hard-parked in the firmware docs as incompatible with RT determinism.**

Three reasons it wins: it requires **no model, no nncase pipeline and no dataset**; it answers the question that gates every future NPU decision (*does NPU activity destroy the 518 ns determinism the entire RT subsystem exists to provide?*) rather than a question about speed; and its outcome is **permanent** — a hard park with two named re-entry gates (AFE exists **AND** ≥10⁴ labeled measurement windows exist) rather than a latency number that invites re-litigation every quarter. It also incidentally stress-tests TC-IPC under load, which nothing currently does.

Muse's Cole-Cole benchmark drops to a contingency: run it only if the interference test comes back clean *and* D7 has produced real spectra. Qwen3.8's structural objection stands over both: **an NPU approximates, and approximation is the one thing a bit-exact measurement path forbids** — so even a fast NPU has no place *in* the chain, only downstream of it. Gate everything on cooling: 72 °C at idle means no NPU load without a heatsink.

**Falsifier.** If the interference test comes back clean on all three axes, the NPU is *parked-but-safe* rather than *hard-parked*, and the question reopens only when both re-entry gates pass. If it comes back dirty on any axis, write `NPU_IDLE_BY_DESIGN` into `ARCHITECTURE.md` with the measured numbers and treat any future NPU commit as GLM does — *"a scope crime."*

---

### D9 — Who owns `tc_ipc_core`, and how is an amendment ratified?

**Options.** (a) Single owner. (b) Rotating editor. (c) Frozen crate with RFC-to-unfreeze.

**Panel.** 9/9 spec-first; ownership splits 2 single-owner / 3 rotating / 1 neutral-repo / 1 frozen / 2 propose-then-ratify.

**Recommendation: rotating editor with no self-merge (Kimi), plus four bolt-ons that cost almost nothing. [Δ7→9] Two of the four are new.**

1. **Kimi's rotation** — the author of the last merged amendment is editor for 7 days and may review but cannot author or merge. The only proposal that structurally prevents one agent from being both author and arbiter.
2. **Muse's negative capability, today:** `const LITTLE_CAN_RECEIVE_MBOX_IRQ: bool = false` in the shared crate, with an assertion in the Linux driver that it never waits on an ack IRQ. Twelve payload revisions established this; two lines make it unrepeatable. **Still the highest value-per-effort item in the round — do it Monday regardless of everything else.**
3. **[NEW] GLM's red-test-first rule:** an amendment is not accepted until it lands with a test that **fails on the other side's current code**. This proves the change is behavioral rather than a description of whichever implementation is furthest along, and closes the code-first-by-the-back-door leak that 23 amendments already suggests.
4. **[NEW] GLM's amendment-rate audit:** if the rate does not fall, **the spec is at the wrong abstraction level — split wire format from semantics.** The only seat to read 23 amendments as a diagnostic rather than a fact.

Conformance arbiter, now converged across 3 seats: a suite generated **from the spec text, owned by neither codebase** (Qwen3.8), fed by independently authored golden vectors — *each side writes its own from the spec, then diff; any disagreement is a finding* (GLM) — run as Kimi's weekly grenade that fails CI on **both** projects. Add Qwen3.8's enforcement: **the crate refuses to build or run on version mismatch.** Ratification bar: Muse's, composed of the project's own measured numbers. Cross-review must **re-measure the latency contract** (GLM) — the 0.5 ms / 1.5 ms figures *are* the spec — and check timing assumptions, not only byte layouts (Qwen3.7).

Failure mode to design against, named identically by GLM (*consensus theater*) and Qwen3.8 (*common-mode convergent hallucination*), with Qwen3.8's observation that it is **the same failure mode as the path-independence problem, one scale up**. GLM's escalation rule is the one that matters: irreducible ambiguities route to the human with a written decision log, because **"the human is your only genuine source of diversity"** — and when a question is answerable only by silicon, **"measure, don't argue."**

**Falsifier.** If the conformance arbiter fires more than twice in 30 days on *false* divergences (generator bugs rather than implementation bugs), the third-party reference is itself the least-tested component and the process is manufacturing noise; retire it and fall back to golden vectors only.

---

## 7. What is still unanswered after nine seats

The panel is full, so this section is no longer "questions for the remaining seats." It is the set of things **no seat addressed**, which is a more useful output than re-asking questions that got nine answers. All three are things a panel of AI models is structurally likely to miss, which is itself worth knowing.

**These are distinct from — and lower priority than — the follow-up pack in `Consilium3_Followup.md`,** which is paste-ready for the nine still-open chat tabs and targets the round's unresolved *disagreements* (the seeded-defect threshold, the three self-contradicting seats, seat 6's false NPU baseline). Send that pack first. The three questions below are for a later tie-break round, or for the human to answer directly, since two of the three are questions about the human rather than about the architecture.

> **ADDENDUM — Round 3, tie-break**
>
> Nine seats have answered this brief. Read it in full, then address only these three. Do not re-answer R1–R8 unless one of the below forces you to revise something.
>
> **A1 — The observer's own clock, and cross-family observation.** Every seat, unanimously, made "close the two-board observer loop" the first action, and the strongest justification given is that the observer is *"the only timing instrument in the fleet that lives outside every DUT's clock domain."* But: (i) the observer boards are ESP32-C5s with their own uncharacterized crystals, so the observer is self-referential *about itself* unless its timebase is disciplined against something — what, and how, using only the fleet in §4? (ii) The Path B/C results to be re-graded run on the S31 coreboard whose GPIO2/GPIO3 are **permanently bridged for self-loopback** — a different topology from a C5 watching an S31 across chip families. Is cross-family observation sound, what is its systematic error, and what is the cheapest experiment that would expose a problem before two weeks are spent on it? **This is the single unexamined assumption underneath the round's unanimous first action.**
>
> **A2 — One human, ninety days.** The nine responses collectively specify roughly thirty discrete work items — a CI gate, an observer bring-up with fault injection, two seeded-defect studies, an evidence-tagging pass, a new schema plus generator, three fabric blocks, an NPU interference test, an adversarial fuzzer, an IPC governance overhaul, a board bring-up and an integration demo — for **one solo developer working entirely through AI coding agents on one Windows host**. No seat sized any plan against that constraint; no seat proposed a cut list except GLM. **Given the §4 constraint of one human, what is the largest subset of the 90-day plan that can actually close, and what is the correct order to abandon the rest?** Assume agent throughput is not the bottleneck — human review attention is. State what you would *not* do.
>
> **A3 — The other project's roadmap.** Every governance answer assumes xelixir cooperates: dual sign-off, rotating editors, red-test-first amendments, a shared conformance arbiter. No seat asked what happens when the two projects' priorities diverge — xelixir owns the Linux side of a shared node and has its own goals. **What is the failure mode when a shared-crate amendment is correct for one project and expensive for the other, who breaks the tie, and what does an exit look like** (vendoring a fork, freezing the wire version, splitting the crate)? Design the divorce before it is needed, since the arrangement's whole value rests on a counterparty neither spec nor CI can compel.

---

---

## 8. THE FOLLOW-UP ROUND

*Nine seats received the follow-up pack (`Consilium3_Followup.md`). Six returned a substantive answer. The three non-responses are findings in their own right and are reported first.*

### 8.0 Response accounting

| Seat | Part A (pre-registration) | Part B (personalized) | Verdict |
|---|---|---|---|
| Kimi | yes | yes | complete |
| DeepSeek | yes | yes | complete |
| Grok | yes | yes | complete |
| **Luna** | **no** | **no** | **NON-ANSWER** — ~10 lines of meta-acknowledgment |
| **Seat 6** | **no** | partial | **RE-PASTE** — original R1–R8 verbatim; one verdict added |
| Muse Spark | yes | yes | complete |
| **Qwen3.7** | **no** | **no** | **ABSENT** |
| GLM | yes | yes | complete — best submission of either round |
| Qwen3.8 | yes | yes | complete |

**Six of nine.** Every consensus claim in this section is over n=6, five labs.

### 8.1 The three self-contradicting seats: what they retracted

**Kimi — retracts NEITHER, and its own measurement contradicts its own conclusion.**

> *"I retract neither. The two positions are compatible because they operate on different scopes… The apparent contradiction dissolves when you distinguish **platform depth** from **platform breadth**. Depth means: one behavior, three paths, all verified, all fast. Breadth means: four behaviors, four substrates, one verified. **We have breadth without depth. I am prescribing depth.**"*

The depth/breadth distinction is a real clarification and it retroactively improves Kimi's Round-3 position. The proposed measurement is:

> *"Median wall-clock time from schema commit to first hardware oracle pass, measured over 5 novel `TC_BEHAVIOR` instances… **<10 minutes: it is a platform** — the rename stands, but the narrowing stops. **>60 minutes or any path is ∞ (unverified): it is nothing coherent.** Current data: **Path C achieves ~3 minutes. Path A achieves ∞** (pending since before July 17)."*

**Assessment: the measurement is a good engineering metric mislabelled as an identity test, and it has already returned a verdict Kimi does not act on.** Two problems.

1. **It is self-refuting as submitted.** Kimi's own quoted datum — Path C at ~3 minutes — clears Kimi's own 10-minute bar. By Kimi's stated rule the conclusion is *"it is a platform, the rename stands, **but the narrowing stops**."* Kimi's TOP-3 nonetheless prescribes continued narrowing and immediate retirement of Path A. The seat wrote a decision rule, supplied the data, and then ignored the output.
2. **The clause doing the real work is "or any path is ∞," and that measures completeness, not identity.** A project with one 3-minute verified path and four abandoned ones is *narrow but coherent*; this metric calls it incoherent. So the test does not distinguish "it became a platform" from "it became nothing coherent" — it restates "close your open loops" in units of minutes.

**Worth running anyway.** As a *platform-health* metric — median schema-to-hardware-pass over 5 novel instances — it is cheap, falsifiable, uses only owned hardware, and is a better weekly signal than any checkbox. Adopt it under that name. It does not settle D1.

**Muse Spark — retracts the narrowing, keeps the rename. The only genuine retraction of the round.**

> *"Deleting A/B before measuring is premature narrowing. **Retract immediate deletion of A/B until Part A completes.** Keep A/B under `ci_gate.py` until Day 30. If IDR<0.15, delete; else keep. **Rename stays.**"*

This is the correct move and it is exactly what the pre-registration exists to enforce: the retirement decision is handed to a measurement instead of an argument.

Muse also redid the ES arithmetic it was challenged on, in full and against itself:

> *"I costed ES at 0.023 s — (66−43) = 23 sims × 1 ms at 10³/s — correct for ES vs random *within sim*, but **wrong baseline**… Hardware-only: 66 random × 10 s = 660 s. Sim-in-loop ES: 43 × 0.001 s + 3 × 10 s = **30.043 s**. Sim-in-loop random: 66 × 0.001 s + 3 × 10 s = **30.066 s**. Savings sim-in-loop vs hardware-only ≈ 630 s and 63 flash cycles per behavior."*
>
> *"**Does it change Q2? No.** The 630 s win comes from **having analytic sim at all**, not ES vs random. ES adds 0.023 s over random sim-in-loop. For 6 orthogonal dims (identity decoder by design), random/grid dominates."*

**This is the most useful correction in the follow-up round, and it is a new finding rather than a retraction.** The brief credits sim-in-the-loop ES with cutting 50–150 flashes to 1–5. Muse's decomposition shows the credit belongs to **the analytic simulator**, not to the evolution strategy: against random search *at the same simulation rate*, ES buys 23 milliseconds. **Actionable consequence: keep sim-in-the-loop, replace ES with random or grid search for `TC_BEHAVIOR`'s six orthogonal dimensions, and let the ES survive only in its redefined adversarial role under D5's ≥3× falsifier.** Nobody said this in Round 3, including Muse.

**Grok — retracts nothing, and was not asked to; it answered the panel-blind-spot question instead, correctly, and then walked into the trap it named.**

> *"The panel treats the four lowerings + RTL as N independent implementations… That framing is inverted. Because every path is generated from the identical schema by agents of the same generation, the dominant correlation is **generator correlation, not substrate independence**. The seeded-defect study will almost certainly return a low differential-detection number — not because the lowerings are weak, but because the generators are highly correlated. The panel will then interpret that low number as 'path independence is worthless.' **That interpretation is the error.**"*
>
> *"That is the dumbest thing the panel cannot see: **it is using a measurement it invented to confirm a conclusion it already reached from reading the author's confessions.**"*

**This is correct, important, and now embedded as §4.3 of the pre-registration** — a low V_cross is equally consistent with redundant substrates and with correlated generators, and the study cannot separate them. Any write-up claiming "the substrates are redundant" rather than "measured differential detection was at chance" overstates the result.

**And then Grok's own Part A is an instance of the failure it named.** Its design injects defects into the schema only and scores classes where the failing set is a *proper subset* of implementing paths. A schema mutation makes every path fail together — the full set, never a proper subset — so the metric returns **0 by construction**, the threshold of 2 can never be cleared, and its pre-committed decision (retire Paths A and B) fires regardless of any fact about the world. Grok built the rigged instrument it had just warned the panel against. Reported without gloating: **the warning stands on its own merits and is adopted; the submission is rejected in `DEFECT_STUDY_PREREG.md` §2.**

### 8.2 Seat 6: verdict delivered, quantitative case did not survive

**Q1(a): finally answered.**

> *"**Verdict:** It is an **instrumentation compiler platform wearing a research-grant name.** The 'latent space' is currently a dead 6-tuple array. Until a non-trivial continuous-to-discrete translation problem is solved by optimization or learning, call it what it is: a **Multi-Substrate Semantic Lowering Harness**."*

That is a drift verdict. **It moves the Q1 tally to: rename-now 4 · conditional 2 · keep 3.**

**The NPU case: not redone.** Seat 6 re-pasted its entire original R1–R8, and the R5 section is character-identical, including the sentence it was explicitly told was false:

> *"**U54 RT Core (800 MHz C908 / U54):** 1024-pt Radix-4 Complex FFT takes ~12,000 cycles (~15 µs) via **RVV (RISC-V Vector Extensions)**."*

The C908 is the K230; the U54 is the PolarFire MSS; **the U54 has no vector extension**. The baseline against which the NPU was judged does not exist, and the seat had one round to fix it and did not. It also submitted no Part A, so it remains `[INCOMPLETE]` on two counts.

**Consequence: the panel's only quantitative case for NPU work does not survive.** With seat 6's numbers withdrawn and Qwen3.7 absent, the NPU tally is **7 distraction · 0 surviving quantitative case for a role.** **D8 is settled** (§10).

### 8.3 Luna: did not deliver — but the dissent survived its author

Luna's implementation-vs-specification-independence distinction was the one surviving dissent worth an experiment. Luna returned only a meta-acknowledgment of the pack's format and never produced the experiment.

**Two other seats built it anyway, independently, without Luna in the room:**

- **Qwen3.8's three-way defect split** — `spec_faults[]` / `codegen_faults[]` / `oracle_faults[]`, with pre-committed predictions (*"S → 0 cross-path catch; O → spurious unanimous failure"*) — **is** the implementation-vs-specification separation, measured.
- **GLM's Net-S vs Net-X** — the detection net one path already has, versus the net that exists only because there are three lowerings — **is** the same separation expressed as two instruments.

**Luna's idea is adopted; Luna's seat contributed nothing to the follow-up round.** Worth recording as a property of panels: a good distinction, once stated clearly, does not need its author to survive. It is also a warning about weighting — Luna was the most internally coherent seat in Round 3 and produced nothing when asked to operationalize.

### 8.4 The Qwen divergence test: could not be run, and the single answer is the finding

The shared question went to Qwen3.7 and Qwen3.8 to detect model-generation drift within one lineage. **Qwen3.7 did not respond, so the comparison is impossible.** The experiment failed for want of a counterpart.

Qwen3.8's answer is nonetheless the most valuable self-critique in either round. It agreed with both claims and added a technical refinement nobody else had:

> *"**Yes.** … One nuance: **duty cycle survives** — it is a dimensionless ratio within one clock domain and is ppm-independent; the **absolute period** is what is self-referential."*

That is a genuine correction to GLM's own claim and it narrows the damage: the project's duty-cycle measurement was never tautological. Then the self-diagnosis:

> *"My Round-3 red-team had a **directional bias: I attacked the weaknesses the brief confesses and went credulous on the strengths it advertises.** The brief hands over its own sins… and I red-teamed exactly those, hard. But both points above sit in claims the brief presents as **victories**… I propagated my skepticism everywhere except into the advertised strengths."*
>
> *"It is **incomplete propagation of a principle I myself stated.** I caught the self-reference at the oracle layer and the independence problem at the spec layer — but I stopped one level up. I did not push the same common-mode argument down to the **timebase** or the **simulator kernel**. I was 'very precise about the software tautology, blind to the hardware one' — my own R1(c) line reflected back at me."*

**This generalizes to the whole panel and is the round's most transferable lesson: eight of nine seats repeated the brief's "two independent simulators" framing unchallenged.** The panel red-teamed exactly where the brief invited it and went credulous exactly where the brief boasted. **Practical rule: in any future round, explicitly instruct the panel to attack the claims presented as victories, because they will not do it unprompted.**

### 8.5 GLM: the round's peak — a retraction, an external clock, and a free evidence upgrade

**It retracted its own strongest Round-3 line first**, unprompted and correctly:

> *"Round-3 me wrote that observer re-grading 'converts the self-clock E3 claim to externally clocked evidence.' **Wrong as stated.** A C5 watching an S31 is **differently** clocked, not externally clocked. Same author wrote both firmwares; the C5's crystal is as uncharacterized as the S31's; and **two unanchored clocks give you one ratio, not one truth.** Honest class of the week-1 deliverable as originally planned: **E3, cross-instrument variant.** The taxonomy's own lesson — 'different instrument' ≠ 'independent evidence' — applies to its author."*

This confirms §5.11 of this verdict exactly, from the seat with the most to lose by conceding it.

**But it then identified what cross-chip observation genuinely buys**, which nobody had articulated: *"the breaking of compensation between generation and measurement errors. Firmware with a 240 MHz cycles-per-ms constant on a 160 MHz part reports '500.000 ms / err 0.0 %' forever — `rdcycle` is blind to its own clock assumption — while the C5 reads 750 ms."* A gross-defect detector for the ≥1000 ppm class. Real, bounded, honestly labelled.

**And then it answered the question this synthesis did not think was answerable — where to find an external time standard inside a fleet that cannot buy anything:**

> **Frequency transfer from UTC via SNTP over the C5's existing WiFi.** Not one-shot sync — **long-baseline frequency estimation**. 24 h, one SNTP burst (3 queries, min-RTT selection) every 10 min → 144 `(sntp_time, local_tick)` pairs; WiFi power-save disabled during calibration; **host-side weighted regression** on the logged pairs (*"never trust the stack's internal discipline"*). Acceptance: **slope 95 % CI half-width ≤2 ppm · residual RMS ≤3 ms · first-half vs second-half slope drift ≤3 ppm** (diurnal tempco). Fail → repeat at 48 h; fail again → that C5 is labelled **E3-consistency-only** and every measurement it produces is labelled relative.
>
> Cross-verification of the calibration itself: the Windows host's `w32time` and the K230's `timesyncd` are **independent second and third SNTP stacks** — two implementations agreeing on the C5's ppm error within 3 ppm validates the calibration, not just the clock.

**This is a §6-clean E1 absolute frequency reference assembled entirely from hardware already owned.** Across two rounds and eighteen submissions, no other seat found an external standard inside the fleet. **It is the single most valuable artifact of the follow-up round** and it changes D2 and D3 materially.

Three free self-tests accompany it:

1. **The reciprocal product test.** C5 reads the S31's nominal-500 ms as off by d₁ ppm; S31 reads the C5's as off by d₂ ppm (pin directions swapped, never both driving). Pure crystal error **forces d₁ + d₂ ≈ 0** — the same ratio seen from both ends. *"A violation beyond 10 ppm means a **measurement chain**, not a crystal, is lying: ISR latency, capture overflow, wrong edge polarity — precisely the failure class calibration is blind to, because calibration assumes the chain is honest."* Bonus: it re-roles the S31's permanent self-loopback bridge from an embarrassment into an instrument.
2. **Dual-observer agreement** — both C5s observe the same S31 edge train; must agree within 10 ppm.
3. **The jitter histogram** — report the period *distribution*, not the mean: p99 ≤100 µs with WiFi quiesced, ≤1 ms with SNTP active.

**And the claim it retires:**

> *"'500.000 ms / err 0.0 %' is **retired from the README permanently.** Replacement: 'TC_BEHAVIOR{500 ms, 50 %} on S31, measured by calibrated C5 observer: 500 ms + X ppm ± Y ppm (24 h SNTP baseline, ambient Z °C)' — tri-band: **|X| ≤50 ppm PASS · 50–200 ppm INVESTIGATE · >200 ppm FAIL** (the 240/160 MHz class presents as +33 %, not +40 ppm)."*

**The self-audit table, with one item that is a free gift:**

| R8 claim | Honest class | Cheapest upgrade |
|---|---|---|
| Observer re-grades blink timing | E3 → **E1 after SNTP discipline** | the protocol above |
| **sinc³ on silicon vs Python golden** | **E3 (same author)** | **a closed-form analytic oracle already exists: DC gain = OSR³ exactly, \|H(f)\| in closed form for a 3-stage CIC. FFT the implemented impulse response, grade against the formula. Zero cost, E3 → E1.** |
| Lock-in vs closed-form phasor | **E1** | none — designed right |
| 765-field frame graded by egym | **E1** | none — strongest evidence in the repo |
| "Two independent simulators" | **E2, and only E2** | stop citing it as independence |

**The sinc³ row is an unearned win: the FPGA result can be lifted from same-author E3 to method-independent E1 with an afternoon of Python and no new hardware.** Nobody in either round noticed that a CIC filter has a closed-form transfer function sitting right there. Take it.

### 8.6 Qwen3.8: the ≤1 LSB defect, fixed properly

Challenged on requiring an FPGA fixed-point lock-in, a host float64 golden and an ESP32 software lock-in to agree within ≤1 LSB, Qwen3.8 accepted the critique and produced the fix rather than weakening the bar:

> *"The critique is correct… **the float64 golden was the bug; the golden must be an integer/fixed-point model.** Do not run three different arithmetics and hope they meet; run **three implementations of one pinned fixed-point arithmetic** and require **bit-exact (0 LSB)** — the project's own proven pattern."*

The artifact is `spec/lock_in_fp.md`, a single source of truth for the arithmetic itself, explicitly modelled on `scripts/behavior.py`'s role for schemas: two's-complement integers throughout, no floats anywhere; **frozen Q1.30 sine/cosine tables committed as a hex array — no runtime trig**; full-precision multiply with no intermediate rounding; 64-bit accumulators that **saturate, never wrap**; N = 1024 so division is a shift; **round-half-to-even applied once, at the output only**; DDS increment from a pinned integer frequency word. The table is generated once by a pinned `gen_lockin_table.py`, committed, and loaded identically by the RTL, the ESP32 software and the golden — *"removing an entire class of divergence at the source."*

And the conflated criterion is split in two:
1. **Cross-substrate agreement = bit-exact, 0 LSB** — because all three implement one pinned spec. Any disagreement is a real bug and the oracle localizes it.
2. **Measurement correctness = recovered phasor within 0.1 % magnitude / 0.5° phase** of the injected digital twin — a separate, looser test of the lock-in math and gain calibration.

With a pre-committed fallback: *"if a substrate still cannot be made bit-exact due to a genuine hardware-arithmetic difference, that substrate is **excluded** from the bit-exact claim, re-graded against criterion 2, and the 'collapse onto this substrate' claim is **falsified and reported as such**."*

**This converts D7's demo from a pass criterion likely to fail for irrelevant reasons into one whose only remaining failure modes are correctness-relevant.** It is also, quietly, the strongest form of the project's own thesis anyone has written down: *one pinned semantics, three substrates, bit-exact, or the collapse claim is false for that substrate.*

### 8.7 DeepSeek: the missing deadline, supplied

DeepSeek was challenged for keeping the name *"only if we treat this as Phase 0: foundation, with a deadline"* while never naming one. It supplied both:

> **Hard date: 2026-09-30.** Success requires **both**: (1) the two-board observer loop closed — 100 unattended successful runs; (2) the ES experiment run for ≥200 evaluations and finding a configuration that beats the default by ≥5 % while passing all correctness checks. *"If either condition is not met, we **delete** the neural core from `main`, archive it in a branch, and **rename** the project to something like `tc-workbench` — a clean admission that it is no longer TensorCollapse."*

Note the interaction with §8.1: Muse's redone arithmetic suggests condition (2) is unlikely to be met on `TC_BEHAVIOR`'s six orthogonal dimensions, where random search already dominates. **DeepSeek has effectively pre-committed to a rename on 2026-09-30 without noticing.** It also respecified its Q2 search space, correctly adding Path-D emitter parameters (loop-unrolling factor, branch-vs-conditional-move) in place of the compiler flags Path D does not have.

---

---

## 9. SEAT 10 — supervisor seat, conflict of interest declared

**Claude Fable 5 (Anthropic), cutoff 2026-01.** This seat wrote the brief, supervised this synthesis, and personally drove the work under review (K230 IPC v4–v12, `tc-screen`, path 4 sinc³, the Libero bring-up). It is **not independent and is not counted in any tally in this document.** All counts in §3 and §8 remain over the nine independent seats. Its positions are reported here separately and assessed on the merits, with the same skepticism applied to the other nine — which for this seat means asking specifically whether each "from inside the work" claim is checkable against the brief and the repo, or is self-report.

### 9.1 Where it agrees with the nine

Fabric-as-observer priority, NPU as a distraction with seat 6's case withdrawn, BIA as reference application not product line (endorsing the 0/9), machine-enforced circuit breaker over human discipline, GLM's 90-day rule as the naming trigger, and adversarial vector generation as the one learned component that belongs inside the artifact. On all of these it adds a vote that does not count and a confirmation that does — see §9.4.

### 9.2 Where it diverges — a third reading of Q1(a)

> *"Neither 'synthesizer' nor 'platform' — the project has become an **adversarial verification practice** looking for its scientific object… the empirical signature is **truth by independent witnesses under measurement**: the mailbox saga was resolved when a second agent team falsified my worker's verdict with a counter-experiment; the LCD was resolved by two independent reverses converging byte-exact; the sinc³ 'failure' fell to the same discipline pointed at our own instrument."*

**Assessment: a genuinely new framing, no independent decision content.** The three episodes are checkable — the mailbox routing conclusion and the cross-project review (`REVIEW_tc_ipc_core_a13bd2b.md`, where one of four findings was a bug in *our* header) are both documented in the brief; the sinc³ self-test misdiagnosis is confession #5. So the pattern is real and is drawn from evidence the nine seats also had. What none of the nine did was name the *pattern across all three* as the project's actual signature. The framing is good and it is consistent with GLM's evidence taxonomy pointing the same direction. But the seat itself defers the naming decision to GLM's 90-day rule, so D1 is unchanged.

### 9.3 Its two claims that survive scrutiny and are new

**(a) "The project's strongest verified components are its instruments, and none of them instrument the core loop."**

> *"We built a WiFi instrument simulator, a screen ground-truth channel, an SD lab, a sub-µs RT tick — all pointed at **other** projects' needs (xelixir, PsiCode). The two-board observer — the one instrument the core thesis needs — is the only one never plugged in. **The fleet is not idle; it is busy elsewhere.**"*

**Checkable and correct.** Every instrument in §2 of the brief has an external consumer: `wifi_sim` verified into xelixir's real intake (1687 frames, 0 gaps), `sd_dump` used to unbrick another board's boot DTB, `tc-screen` serving the K230 node, the RT tick serving the shared IPC. The observer is the only one serving the core thesis, and it is the only unflashed one. **No seat of the nine identified the direction of the misallocation.** Qwen3.7 came closest — *"you are instrumenting the instrumentation"* — but read it as excess rather than as misdirection. This sharpens R1(c) and it strengthens D3 rather than changing it.

**(b) "This project already runs on learned components — the agents."**

> *"Every lowering, every oracle, every spec in the repo was produced or verified by LLMs under human direction; the learning lives at the tool layer and is invisible to a panel reading the repo. Option (ii) is dead not only because the schema is small… but because the **generative role the hyperdecoder was designed for is already filled, by something stronger, outside the shipping path.**"*

**The premise is in the brief; the inference is new.** §4 states plainly that the developer works "entirely through AI coding agents," so this was available to all nine seats and none drew the conclusion. The inference is sound and it is the strongest available argument for the 0/9 rejection of option (ii): the hyperdecoder was designed to generate behavior from intent, and that job is now done by a larger learned system sitting one level up, outside the artifact and outside the verification boundary. **Credit for the inference, not for the fact.** It also sharpens Grok's correlated-generator warning: if the agents are the generative layer, then "generator correlation" is not a metaphor — it is the literal mechanism, and it is what §9.5 is about.

### 9.4 Its R7 — low novelty, high confirmation value

> *"Byte-frozen spec + amendments ratified by silicon, ownership by layer not by file, and adversarial cross-verification as a standing institution, not an incident. The 23-amendment IPC spec worked precisely because **neither side could change the contract without the other's measurements.**"*

Almost entirely convergent with the nine: "ratified by silicon" is Muse's hardware-acceptance bar restated (Muse listed the exact measured numbers required); "standing institution, not an incident" is Kimi's weekly conformance grenade; "ownership by layer" is Luna's split in different words. **The novelty is near zero and the value is not.** This is the only seat that has actually run the process under review, and its independent arrival at the same discipline is evidence that the nine seats' converged proposal is *practicable* rather than merely elegant. Treat it as a field report confirming D9, not as a tenth vote for it.

### 9.5 Its R3 refinement — the author-independence arm

This is seat 10's substantive contribution and it is the only one that changes a deliverable.

> *"The nine argued toolchains; the evidence is about **authors**. In the IPC saga, cross-author falsification found errors that no amount of same-author multi-path work had found. Meanwhile the four same-author toolchain paths on `TC_BEHAVIOR` found approximately nothing. **Stratify the defect study by author independence.** Arm A: cross-toolchain, same author (paths A/B/C). Arm B: cross-author (path D vs xelixir's emulator; sinc³ RTL vs a K230-little-core software sinc³ written by the other agent team). **Prediction, pre-registered: arm B's unique-detection contribution exceeds arm A's by at least 2×.**"*

**Assessment: the variable is right, the prediction is legitimate, and the design as drafted is confounded. Adopted with a fix — see `DEFECT_STUDY_PREREG.md` §3.7a.**

- **The variable is right, and the protocol was already measuring it without naming it.** GLM's S3 arm contrasts Path D graded by an *independent-author* oracle (predicted escape ≤1/15) against RTL graded by a *same-author* golden model (predicted escape 2–5/15). That is an author-independence contrast already pre-registered. Seat 10's contribution is to name the variable as the primary one and attach a ratio to it.
- **The confound is real: arm B varies author AND substrate AND behavior domain simultaneously.** Path D vs the xelixir emulator differs in author, in substrate (RV32I on silicon vs Python on host), and in behavior (responder vs blink). RTL vs a K230 software sinc³ differs in author and in computational model (spatial vs temporal). A positive arm-B result cannot attribute the effect to authorship — which is the whole point of running it. The 2×2 has only its diagonal filled.
- **The fix, which costs almost nothing because another seat already proposed the missing cell:** add a **same-substrate, cross-author** cell. GLM's collapse-branch reward is *"an xelixir-authored blink oracle derived from a prose spec (E1),"* and its Round-3 recommendation was *"make xelixir author an independent oracle for one behavior you own."* **Promote that from a contingent reward to a pre-registered arm that runs regardless of outcome.** With it, the design decomposes: (same-substrate cross-author − baseline) = author effect; (arm A − baseline) = toolchain effect; (arm B − baseline) = combined; and additivity becomes testable.
- **One cell is descoped as unschedulable.** "A K230-little-core software sinc³ written by the other agent team" is an external dependency on xelixir's roadmap, which §7/A3 of this document already flags as the arrangement's unmanaged risk. It is kept as an optional cell that gates no decision.
- **A limit that survives the fix, and must be stated:** "cross-author" here means a different agent session, plausibly on the same model family. Grok's follow-up warning and GLM's Round-3 point both apply — two agents of the same lineage may be correlated authors. **The fixed design measures team/session independence, not cognitive independence.** That is a real and interesting quantity; it is not the same quantity, and the write-up must not claim otherwise.

**Net: seat 10's refinement is integrated as arm S4, with the missing cell added, the unschedulable cell made optional, and the confound documented.** It is the only proposal from a conflicted seat that survives on its own evidence — the IPC episode it cites is documented in the brief and was available to all nine.

### 9.6 Its R4 and R8 — already covered by the nine

**R4 fabric-as-observer is not unique.** GLM ranked the timestamp unit #3 with exactly this rationale — *"converts the fabric into the fleet's shared instrument — the one timing observer outside every DUT's clock domain, directly attacking R1(c)"* — and Muse ranked it #2 to *"replace host-time TCOBS with hardware time."* Seat 10's sharper move is to **demote the third DSP block entirely** in favor of the observer role (*"not a third DSP block"*), where GLM kept the AXI bridge at #2. Modest and defensible; it does not change D7's block ordering, since the bridge is what makes any fabric measurement readable at all.

**R8 is a merge of two existing demos, with the best one-line justification anyone gave.** One schema → five substrates → graded live by the fabric observer → seeded defect caught on stage is Luna's Round-3 defect-catching demo plus GLM's fabric observer plus more substrates. The articulation is what is new: *"That beats R2's demo because **the audience watches verification happen, not behavior.**"* That single sentence is the clearest statement in either round of why the verification-family demos beat the BIA-chain-family demos, and it should go in the demo write-up.

### 9.7 Bottom line on seat 10

One integrated protocol change (§9.5), two new and checkable observations (§9.3), one framing worth keeping and one sentence worth quoting. Everything else is confirmation from a conflicted source, which is worth something as a field report and nothing as a vote. **No tally in this document moves.**

---

## 10. DECISION LIST — post-follow-up status

| # | Decision | Status | What changed |
|---|---|---|---|
| **D1** | Rename, and when | **OPEN — but every branch now has a dated trigger** | Seat 6 votes drift (tally now 4 rename-now · 2 conditional · 3 keep). Kimi refuses to retract and its own metric contradicts its own conclusion. Muse keeps the rename, defers the narrowing. **DeepSeek supplies a hard date: 2026-09-30.** Three seats now name dated triggers: GLM (day 90, loop-conditional), DeepSeek (2026-09-30, two conditions), Qwen3.8 (after Q2 resolves). **Recommendation unchanged** — publish the successor thesis now, pre-commit the trigger, do not rename preemptively. Add Kimi's schema-to-hardware-pass median as a weekly **platform-health** metric, explicitly not as an identity test. |
| **D2** | Evidence taxonomy | **SETTLED, and upgraded** | GLM audited itself and conceded the E3 overstatement. **Three concrete actions now attached:** (a) retire "500.000 ms / err 0.0 %" from the README, replace with the tri-band calibrated claim; (b) **take the free sinc³ upgrade** — closed-form CIC transfer function (DC gain = OSR³) vs FFT of the implemented impulse response, E3 → E1 for an afternoon's work; (c) stop citing QuestaSim + ModelSim as independence. |
| **D3** | Freeze + loop + PolarFire sequencing | **SETTLED — but the deliverable grew** | Week-1 observer bring-up now includes **GLM's 24 h SNTP frequency calibration** (144 pairs, host-side weighted regression, ≤2 ppm slope CI, cross-checked against `w32time` and K230 `timesyncd`) plus the **three self-tests** (reciprocal product d₁+d₂≈0 within 10 ppm; dual-observer 10 ppm; jitter p99 ≤100 µs quiesced). **This is a 2–3 day job, not a 1-day job** — the 24 h baseline is wall-clock. Worth it: it is the only route to an E1 absolute timing claim in the entire fleet, and it needs nothing purchased. |
| **D4** | Defect-study threshold | **SETTLED — see `DEFECT_STUDY_PREREG.md`** | Metric converged independently across Muse, Qwen3.8 and GLM. Threshold, arms, taxonomy, statistics and anti-gardening rule adopted from GLM. Common-mode calibration arm from Qwen3.8 + GLM. Two submissions rejected as rigged by construction. Cost: ~3.5 h machine time, ~278 flash cycles (0.28 % of endurance), ~2 agent-days. |
| **D5** | Neural core disposition | **OPEN, and moved** | **[NEW] Muse's redone arithmetic: replace ES with random/grid search for `TC_BEHAVIOR`.** Against random search at the same simulation rate, ES buys 23 ms; the entire 630 s/behavior win belongs to having an analytic simulator at all. Keep sim-in-the-loop; the ES survives only in its redefined adversarial role under the ≥3× bug-find falsifier. GLM's component disposition table stands. Still gated on D4. |
| **D6** | `TC_DATAPATH/1` | **OPEN — unchanged** | No follow-up seat addressed it. Remains the highest-leverage open item after D3, and GLM's own TOP-3 item from Round 3. |
| **D7** | BIA digital twin | **OPEN, materially upgraded** | **Qwen3.8's `spec/lock_in_fp.md`** replaces an unachievable ≤1 LSB cross-arithmetic bar with a pinned fixed-point semantics and a **bit-exact (0 LSB)** bar, plus a separate 0.1 % / 0.5° measurement-correctness criterion and a pre-committed substrate-exclusion rule. GLM's ≤0.1° phase budget and coherent in-fabric excitation stand. |
| **D8** | NPU | **SETTLED** | Seat 6 did not redo its case; the false RVV/U54 baseline stands unamended, and Qwen3.7 did not respond. **The panel's only quantitative case for NPU work is withdrawn.** Run GLM's one-day interference test (max synthetic NPU load 10 min; park rules: CLINT jitter p99 >2 µs, IPC p99 >2 ms, or sustained >85 °C), then hard-park with two named re-entry gates. No model, no dataset, no nncase pipeline required. |
| **D9** | IPC governance | **OPEN — unchanged** | Not revisited in the follow-up round. Muse's `LITTLE_CAN_RECEIVE_MBOX_IRQ: bool = false` remains the highest value-per-effort item in either round. |

**Settled: D2, D3, D4, D8.** Four of nine now have no remaining disagreement *and* a named falsifying measurement.
**Open: D1, D5, D6, D7, D9** — of which D6 is the one nobody has touched since it was proposed.


*Verdict compiled 2026-08-25 over 9 seats and 7 labs (4 non-US), one `[INCOMPLETE]`. The round's strongest contribution is GLM's E0–E3 evidence taxonomy, which reprices every claim in §2 and turns the unanimous first action from a chore into an experiment; its strongest convergence is 9/9 on seeded-defect injection, now with a pre-registered threshold, a pre-registered prediction, and a calibration arm; its most informative signal is that the seats demanding a rename are simultaneously voting to narrow every axis of scope — and GLM is the seat that finally wrote the sentence the others were circling:* **you traded a research program for an engineering platform and got excellent engineering — now spend the single surviving research artifact within 90 days, or rename the project and say so out loud.**
