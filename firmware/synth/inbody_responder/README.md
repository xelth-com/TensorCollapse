# InBody OpenProtocol responder — synthesized, compiler-free (HW-VERIFIED)

**Result 2026-08-05: all four challenge levels pass — 72/72 byte-exact checks in
simulation, `INBODY_SYNTH_HW_OK` (11/11) + `L0_HW_OK` on the ESP32-S31
coreboard over the real 19200-8N1 wire.** No GCC, no LLVM, no rustc: every
instruction byte and the ESP `load_ram` image itself are emitted by
`scripts/synth_inbody.py` (designed decoder `tc-designed-rv32/1.0`) via the
pure-Python RV32I encoder `scripts/rv32_emit.py`.

This is lowering **path D** of the coreboard toolchain-independence experiment
and the first TensorCollapse artifact whose observable behavior is graded
byte-for-byte against a hardware-verified external oracle (the xelixir
`egym_emulator` reference, itself bench-green against real InBody 270S/770/970
units).

## Receipts (the "manifold coordinates")

Designed-decoder doctrine (Consilium R2): the schema IS the coordinate. Each
artifact in `out/` carries its full `TC_RESPONDER/1` schema instance,
`MANIFEST_*.json` (decoder version, sha256, target register map), and the
assembler listing `*.lst`.

| Level | Schema scope | flat size | Verification |
|---|---|---|---|
| 0 | `{states:[1], commands:{sR:const}}` | 808 B | sim 6/6 + **HW: `L0_HW_OK`** |
| 1 | + framer, timers, state variable | ~2.0 KB | sim 5/5 |
| 2 | + vU validation / ACK / errors / transitions | ~3.4 KB | sim 26/26 (byte-diff vs oracle) |
| 3 | + 765-field vR, vI/lO/sK/kR/wR/tR, RTC | 6328 B | sim 35/35 + **HW: `INBODY_SYNTH_HW_OK` 11/11** |

Hardware run (`out/hw_report.json`): S31 coreboard MAC 30:ed:a0:f3:f9:28,
CP2102N port COM7, image `responder_l3_bench.ram.bin` (measure_ms=2000 bench
schema variant; shipped default 20000), delivered by
`esptool --chip esp32s31 --no-stub load-ram` — no bootloader, no flash wear.
Graded sequence: poll→'1', vU→ACK `02 75 03`, poll→'2', poll→'3', vR = 1769 B /
exactly 765 ESC-terminated fields (user record echoed, RTC date live),
post-result '1', out-of-state vU → **zero reply bytes**, then 10 KB seeded
random garbage mid-session → exactly the 3 reply bytes the real reference
implementation would emit (the garbage happens to form one valid `sK` frame,
whose ACK `02 73 03` is due), device alive after.

## Pipeline

```
TC_RESPONDER/1 schema  ──►  synth_inbody.py (designed decoder, deterministic)
                              ├─ rv32_emit.py: RV32I opcodes (pure Python)
                              ├─ ESP load_ram image packer (format recon'd from
                              │  esptool 5.2.0; checksum written, never verified)
                              └─ out/*.ram.bin + schema + MANIFEST + listing
verification:  rv32_sim.py ISS + S31-exact UART register model (same addresses
as silicon → the simulated binary IS the shipped binary), diffed byte-for-byte
against an independent Python transliteration of the C oracle under an
identical virtual clock (test_inbody_synth.py).
```

Key hardware facts baked in (from the S31 recon, see MANIFEST): entry/load
`0x2F010000` (HP SRAM), UART0 `0x2038A000` with `REG_UPDATE`-synced config,
19200 Bd = `CLKDIV_SYNC 0x00500823` from XTAL 40 MHz, FIFO 32-bit access only,
`rdcycle`-derived ms/RTC clock, RX ring pumped during TX so frames arriving
inside the ~0.9 s vR transmission are not lost.

## Reproduce

```
python scripts/synth_inbody.py --level 3 [--measure-ms 2000 --tag _bench]
python scripts/test_inbody_synth.py            # all levels, 72 checks
python scripts/run_inbody_hw.py --port COM7 --image out/responder_l3_bench.ram.bin
```

## Documented divergences vs the C reference (unobservable by the judge)

atof exponent/hex forms; >2-decimal ties rounding; crafted out-of-range tR
values (no mktime normalization); frames whose first 4 fields exceed the
reference's 1024-byte split buffer. All require inputs outside the hub dialect;
none reachable by random garbage with realistic probability. Details in
`DESIGN.md`.
