# ESP32-S31-Function-CoreBoard-1 — Gateway + Path-Independence Experiment

The board with the Gigabit Ethernet RJ45 (YT8531DC PHY) and the 40-pin J2 GPIO header.
Same ESP32-S31-WROOM-3 module as the Korvo and the 3 bare modules: one green probe
clears the toolchain for the whole S31 fleet.

## The experiment: one schema, three lowerings

The collapse pipeline's real representation is the behavior schema, not any particular
codegen. To *prove* the lowering is interchangeable, the identical schema
(`{"period_ms":500,"duty_pct":50}`, jumper **GPIO2 → GPIO3**, TC_EXPECT/TCOBS protocol)
is implemented three independent ways. If all three produce the same TCOBS statistics
within tolerance, behavior is path-independent — свобода выбора бэкенда доказана, а не
предположена. Any divergence is itself data (e.g. path C's clock-guess error).

| Path | Folder | Toolchain | Status 2026-07-19 | Run |
|---|---|---|---|---|
| A: esp-hal (Rust) | `path-a-esp-hal/` | esp-hal **git main** (`esp32s31` since 2026-07-17, no crates.io release yet) + espflash 4.5.0 | ✅ **BUILDS 2026-08-22**: `main.rs` unchanged, 42,400 B image validates (`image-info` Chip ID 32); flash pending board on COM | `--label esp-hal` |
| B: ESP-IDF (C) | `path-b-esp-idf/` | ESP-IDF master, `idf.py --preview set-target esp32s31 && idf.py --preview build` (`--preview` обязателен — без него молчаливый откат на esp32/Xtensa) | ✅ **HW-VERIFIED 2026-07-20**: `COREBOARD_BRINGUP_OK`, 500.000 ms / 50%, err 0.0% | `--label esp-idf` |
| C: micro-HAL (Rust, raw regs) | `path-c-micro-hal/` | none — `cargo build --release` + esptool | ✅ **HW-VERIFIED 2026-07-20**: `COREBOARD_BRINGUP_OK`, 500.000 ms / 50%, err 0.0% (4.2 KB image, `--no-stub load-ram`, CPU@40 MHz XTAL confirmed) | `--ram --label micro-hal` |

**RESULT 2026-07-20: paths B and C produce IDENTICAL measured behavior (500.000 ms / 50% both) —
path-independence of the schema demonstrated on silicon.** Board: rev v0.0, MAC 30:ed:a0:f3:f9:28.

Path C is pure ISA + register table (from ESP-IDF master soc headers = de-facto TRM):
timing via the RISC-V `rdcycle` CSR, image executed from SRAM via `esptool load_ram` —
no bootloader, no flash wear, no vendor toolchain.

**Path D (2026-08-05, different behavior domain): compiler-free synthesis.** The
xelixir InBody OpenProtocol responder challenge — a byte-exact serial protocol state
machine — lowered `TC_RESPONDER/1` schema → RV32I opcodes emitted directly from Python
(`scripts/synth_inbody.py` + `rv32_emit.py`, zero GCC/LLVM/rustc), delivered over the
same `load_ram` route on this board. HW-VERIFIED: `INBODY_SYNTH_HW_OK` 11/11 at
19200 Bd on the CP2102N port. See `firmware/synth/inbody_responder/README.md`.

## Bring-up stages (`scripts/bring_up_coreboard.py`)

1. **Probe** (no firmware): `python scripts/bring_up_coreboard.py --probe --port COMx`
   → `S31_PROBE_OK`. Talks to the factory ROM loader via the Type-C→UART port (CP2102N,
   auto-program DTR/RTS→EN+GPIO61). Upgrade esptool first: `pip install -U esptool`.
2. **Loopback** per path (jumper GPIO2→GPIO3 on J2):
   - C: `esptool --chip esp32s31 elf2image --version 3 -o bringup.bin <elf>` then
     `python scripts/bring_up_coreboard.py --port COMx --ram --bin bringup.bin --label micro-hal`
   - B: FIRST flash of a fresh board must deliver all three images (from `path-b-esp-idf/`):
     `python -m esptool --chip esp32s31 -b 460800 --before default-reset --after hard-reset --no-stub write-flash "@build/flash_args"`
     (S31 map: bootloader @0x2000, partition table @0x8000, app @0x10000; note `--no-stub`).
     Re-flashing just the app afterwards: `python scripts/bring_up_coreboard.py --port COMx --bin path-b-esp-idf/build/coreboard_bringup.bin --label esp-idf`
   - A: built 2026-08-22, awaiting `COREBOARD_BRINGUP_OK` on hardware (see `path-a-esp-hal/README.md`)
   → `COREBOARD_BRINGUP_OK`, report JSON carries `lowering_path`.
3. **Ethernet gateway MVP** (later): ESP-IDF ≥6.1 RGMII, one telemetry line into `tc_server`.

## Hardware mod on our unit (2026-07-20)

J2 pins «2» and «3» are **permanently bridged** (bent together by the operator) — the
self-loopback needs no jumper and unattended runs are possible. Constraint: any future
firmware for THIS board must keep GPIO2=output, GPIO3=input (never drive both as
opposing outputs). Stability: 12/12 samples at 500.000 ms / 50%, zero jitter.

## Pin facts (schematic p.1–3)

- J2 exposes GPIO 0–4, 20–25, 35–49, 58–61; loopback pair GPIO2→GPIO3 is free.
- Reserved: 58/59 UART0, 60 RGB LED, 61 BOOT, 20–25 SD, 33/34 USB1.1, upper IOs RGMII + codec.
- Manual download mode: hold BOOT + press RESET. Flash offset unverified (default 0x10000,
  env `TC_FLASH_OFFSET`).
