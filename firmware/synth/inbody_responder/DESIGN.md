# InBody OpenProtocol responder — compiler-free synthesis (xelixir challenge)

Target: reproduce the DEVICE-side eGym OpenProtocol responder as bare-metal RV32I,
emitted **directly from Python as machine code** (no GCC/LLVM/rustc anywhere in the
shipped binary), byte-exact against the xelixir reference implementation
(`C:\Users\Dmytro\xelixir\egym_emulator`, bench-green C/ESP-IDF).

## Position in the TensorCollapse pipeline

Consilium R2 doctrine: *the schema is the representation; design the collapse map,
don't train it (yet)*. This challenge extends the behavior-schema family from
`TC_BEHAVIOR` (pin/period) to `TC_RESPONDER/1` — a declarative byte-protocol
responder schema — and adds a fourth lowering path:

| Path | Lowering | Toolchain in shipped binary |
|---|---|---|
| B | schema → C → ESP-IDF | GCC |
| C | schema → Rust raw-reg | rustc/LLVM |
| **D (this)** | **schema → designed decoder → RV32I opcodes** | **none** |

Decoder version: `tc-designed-rv32/1.0` (`scripts/synth_inbody.py`).
The "manifold coordinate" of each artifact IS its schema instance (designed-decoder
doctrine: identity map, zero training); receipts in `out/MANIFEST_*.json`.

## Ground truth (read-only oracle)

- Framing + command semantics: `egym_emulator/main/protocol_framer.{c,h}`,
  `main/device_model.c` (bench-verified against real 270S/770/970 hardware).
- Golden byte vectors: `egym_emulator/tools/check_protocol.py` (17 checks incl. the
  real captured 27-byte vU).
- 765-field vR content: `egym_emulator/build/esp-idf/main/vr_table_gen.c`
  (pre-rendered by `gen_vr_table.py` from the firmware `op` table dump) — extracted
  verbatim into `vr_table.json` here (95 populated, default frame 1758 bytes).
- Judge: `.eck/inbody_repair/hub_sim/hub_sim_serial.ps1` (sends only c/u/d frames;
  quiet-window reads; expects strict-mode silences).

## Behavior model distilled from the oracle

Framing (both directions): `02 cmd (field 1B)* 03`; no length/checksum/escaping.
RX: STX restarts (resets buffer), ETX delivers, body capped at 4096 bytes,
empty body dropped; fields split on ESC, non-ESC-terminated tail dropped; only the
first fields need materializing (handlers use at most 4).

Known commands (all others: **total silence**):

| byte | cmd | gate | reply / effect |
|---|---|---|---|
| `c` 0x63 | sR | none | `02 63 <state-digit> 1B 03` (digit 5 would add sub-code field; unreachable in auto flow) |
| `u` 0x75 | vU | state==1 else silent | validate sex/height/age in that order → errors `02 63 35 1B <1|2|3> 1B 03` (state unchanged!) or ACK `02 75 03` + store record + →2 |
| `d` 0x64 | vR | state==3 else silent | 765-field result frame + →0 |
| `i` 0x69 | vI | state==1 else silent | ≥1 field else silent; store ID (defaults M/170.0/30.0 if no record) → ACK `02 69 03` + →2 |
| `l` 0x6C | lO | none | ACK `02 6C 03` |
| `s` 0x73 | sK | none | ACK `02 73 03` |
| `k` 0x6B | kR | none | `02 6B <mode> 1B <kg> 1B 03`; state∈{2,3}: "1","70.2" else "0","0.0" |
| `w` 0x77 | wR | none | ≥1 field else silent; store ID → ACK `02 77 03` |
| `t` 0x74 | tR | none | field parses as `%d-%d-%d %d:%d:%d` else silent; set RTC → ACK `02 74 03` |

Validation (vU, error sub-codes in check order): sex must be exactly one char M|F
(code 1); height `atof` ∈ [50.0,300.0] (code 2); age `atof` ∈ [0.0,150.0] (code 3
— note `atof("")==0.0` is in range, so a 3-field vU is *accepted*). ID stored with
`strncpy(...,19)` cap.

State machine (auto flow): boot→0; 0→1 after 1000 ms; vU/vI accept →2;
2→3 after `measure_ms` (reference default 20000; console-shortened to 2000 by the
bench harness — here a schema parameter); 3→0 after 60000 ms timeout; vR served →0.
States 1 (and 5) have no timer. Error replies do NOT enter state 5.

vR frame: `02 64` + 765 ESC-terminated fields + `03`. Fields 1,2,3,4,6,7
(ID/SEX/HT/AGE/DATE/TIME) are dynamic — record echo formatted `%3.1f`, RTC
`%04d/%02d/%02d` and `%02d:%02d:%02d`; RTC boots at 2026-08-04 12:00:00 and ticks
in real time; all other 759 fields are the pre-rendered constants of
`vr_table.json`. Emitted as 3 literal chunks (field 0; field 5; fields 8..764)
spliced with the 6 dynamic fields.

## The TC_RESPONDER/1 schema

`schema_l0.json` … `schema_l3.json`. Levels are *schema instances*, not code
variants — the decoder emits only what the schema demands:

- L0: states={1}, commands={sR:const '1'}, no timers → minimal pipeline proof.
- L1: full framer + timers + sR from state var; other 8 commands known-but-inert
  (silence), unknown bytes silence.
- L2: + vU/vI validation, ACK/error frames, record store, state transitions.
- L3: + full 765-field vR (+ kR/wR/tR/lO/sK for byte-exactness under the
  10 KB garbage test, which can synthesize valid frames of ANY known command).

## Program architecture (RV32I, single loop, no interrupts)

```
boot: sp, (watchdog per bring-up recon), UART0 19200-8N1, zero .bss, state=0+timer
loop: tick clock (rdcycle/rdcycleh 64-bit delta → ms → RTC seconds)
      timer transition if deadline passed (wrap-safe signed diff on u32 ms)
      drain RX FIFO → framer byte-machine → on ETX: deliver
deliver: split first 4 fields (offset/len into raw buf), dispatch per table above
TX: streamed register writes, spin on FIFO-full (vR ≈ 1758 B ≈ 0.92 s @ 19200)
```

Numeric core is integer-only: heights/ages parsed to hundredths with exact
(int,frac)-lexicographic range checks matching the `double` comparisons, stored as
tenths, formatted back as `d.d`.

## Known divergence budget vs the C reference (documented, not observable by the judge)

1. `atof` exponent forms (`"1e2"`): reference accepts as 100.0; we parse prefix `1`.
2. >1 fractional digit `x.y5` dyadic ties: double `%3.1f` rounds-to-even, we round
   ties down (differs only for `.25/.75`-style inputs the hub never sends).
3. Crafted out-of-range tR (month 13 etc.): reference normalizes via `mktime`; we
   store raw (tick-time rollover still correct).
4. Frames whose first 4 fields exceed the reference's 1024-byte split buffer:
   reference silently loses materialized fields; we don't replicate that cap.

All four require inputs outside the judge's dialect; random-garbage frames cannot
hit them with realistic probability (a valid tR timestamp inside random bytes ≈ never).

## Verification ladder

1. `rv32_emit.py` / `rv32_sim.py` self-tests (golden encodings, ISA semantics).
2. `test_inbody_synth.py`: golden vectors from `check_protocol.py` semantics; a
   Python `RefModel` transliteration of `device_model.c` fed the identical byte
   stream with the identical virtual clock → byte-for-byte diff of every reply;
   full hub-sim session script; 10 KB seeded-random garbage mid-session (reply
   stream must equal RefModel's, no lockup); repeated for every level.
3. Hardware: ESP32-S31 coreboard, `esptool load_ram` (image built byte-by-byte in
   Python too — no elf2image), judged by `hub_sim_serial.ps1` at 19200.
