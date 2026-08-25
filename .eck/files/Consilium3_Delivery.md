# Consilium Round 3 — operator note

**Artifact to send:** `.eck/files/Consilium3_Brief.md` (~2,700 words, self-contained — paste the whole file, no attachments, no follow-up context).

## Panel composition (9 seats, as in Round 2)

Send the *identical* text to each, in a fresh chat with no prior project context. Do not answer clarifying questions — a model that needs more than the brief is giving you a data point.

| # | Seat | Why it's on the panel |
|---|---|---|
| 1 | Claude Opus (latest) | Architecture-level red team; Q1/Q3 |
| 2 | GPT-5-class flagship (OpenAI) | Q2 disposition of the neural core; sample-efficiency reasoning |
| 3 | Gemini (latest Pro/Ultra) | Long-context synthesis; Q4 fabric block selection |
| 4 | Grok (latest) | Contrarian; most likely to say "kill it" out loud |
| 5 | DeepSeek-R1-class reasoner | Q4/Q5 numeric sizing (LUT budget, NPU throughput arithmetic) |
| 6 | Qwen (latest, max reasoning) | Strong on RISC-V / embedded specifics |
| 7 | Mistral Large-class | European/independent lineage — decorrelates the panel |
| 8 | Llama-class open flagship | Cheapest seat; catches obvious blind spots the frontier models rationalize |
| 9 | Kimi / GLM / Minimax (pick one) | Hardware-adjacent training mix; second opinion on Q6 BIA |

Swap freely — the only rule that matters is **at least 3 distinct labs and at least 2 non-US labs**. A panel of one lab's models is a single opinion with error bars.

## Collecting responses

One file per model, in `.eck/files/consilium3/`:

```
.eck/files/consilium3/R3_<seat>_<model-slug>.md
    e.g. R3_01_claude-opus-4-6.md
         R3_05_deepseek-r1-0725.md
```

Each file starts with the model's own self-identification line and knowledge cutoff (the brief asks for it — if it's missing, note that in the filename with a `_noid` suffix; it correlates with low-quality answers). When all nine are in, concatenate into `.eck/files/Consilium3.md` in seat order, matching the Round-2 layout.

**Quality gate before filing a response:** it must contain an R1 and an R8 (both mandatory), and a TOP-3 list. A response missing any of those is filed but marked `[INCOMPLETE]` at the top and excluded from the consensus count.

## Three questions to watch for disagreement on

These are where the panel splitting matters more than the panel agreeing. Tally the split explicitly.

1. **Q2 — kill / train / redefine the neural core.** Round 2 was near-unanimous ("design, don't train") and that unanimity is what deleted the core. If Round 3 is unanimous again, be suspicious: a 9–0 vote to delete the project's name is either the correct call or the panel following the framing of the brief. Watch specifically for whether any model argues option (iii) — redefining what the learned component *does* — versus the two easy answers.

2. **Q3 — is path-independence verification or theater?** The independence assumption is genuinely contestable (all four paths descend from one schema, authored by one human plus agents). Expect a real split. The useful output is not the verdict but the *proposed experiment* — if two or more models independently converge on seeded-defect injection as the measurement, that's the next sprint regardless of who was right.

3. **Q5/Q6 — NPU and BIA, i.e. scope.** These are the two places a model can either bless the widening scope or call it out. Disagreement here maps directly onto the Q1 drift question: a model that finds a real job for the NPU *and* wants BIA as a product line is voting for the platform reading; a model that calls both distractions is voting for the synthesizer reading. Count that vote separately from the explicit Q1 answers and check whether the two counts agree — where they don't, the model is arguing against its own conclusion, which is the most informative thing in the whole round.
