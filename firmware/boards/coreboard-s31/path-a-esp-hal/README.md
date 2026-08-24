# Path A — esp-hal (Rust) — BUILDS (2026-08-22)

**Unblocked.** esp-rs/esp-hal#5922 "Add ESP32-S31 support" merged 2026-07-17; the
`esp32s31` feature lives on **git main only** — no crates.io release carries it
(esp-hal 1.1.2 of 2026-08-05 stops at S3/C5/C6/C61/H2). Hence the git `rev` pins in
`Cargo.toml`. Peripheral coverage is still landing weekly (PSRAM, ADC, RMT, SDMMC,
MPLL all merged 2026-08-18..21); GPIO + systimer, which is all this firmware
needs, are in.

Status 2026-08-22: `main.rs` compiles **unchanged** (same esp-hal 1.x API as the C5
observer), 5 min cold build, 178 KB ELF → 42,400 B app image, `esptool image-info`
validates (Chip ID 32 = ESP32-S31, checksum + SHA valid). **Not yet flashed** —
no board on a COM port at build time. Next: `COREBOARD_BRINGUP_OK` with
`--label esp-hal`, which would make path A the third hardware-verified lowering.

## Build

Target triple is `riscv32imafc-unknown-none-elf` (S31 has FPU + Zc; path C's
`imac` is the lowest common denominator, not what esp-hal wants).

```
rustup target add riscv32imafc-unknown-none-elf
cargo install espflash --version 4.5.0 --locked   # 4.4.0 has no esp32s31
mkdir ../../../../../tc-s31-build && cp -r Cargo.toml .cargo rust-toolchain.toml ../../../../../tc-s31-build/
mkdir ../../../../../tc-s31-build/src && cp main.rs ../../../../../tc-s31-build/src/main.rs
cd ../../../../../tc-s31-build
cargo build --release
espflash save-image --chip esp32s31 target/riscv32imafc-unknown-none-elf/release/tc-s31-build coreboard_firmware.bin
python <repo>/scripts/bring_up_coreboard.py --port COMx --label esp-hal
```

Build dir is `<repo>/../tc-s31-build` (= `TC_S31_BUILD_DIR` default in the script),
kept out of the repo like `tc-observer-build`.

## Gotchas

- **`esptool elf2image` fails** on this ELF ("Segment loaded at 0x40002770 lands in
  same 64 KB flash mapping as 0x40000020"): esp-hal puts `.rodata` and `.text` in
  one flash-mapped window at 0x4000_0000 and esptool won't merge them. espflash
  4.5.0 `save-image` handles it. Path C's `elf2image --version 3` recipe does not
  transfer here.
- `esp-radio` has **no** `esp32s31` yet → no Wi-Fi/BLE in no_std Rust on S31; anything
  needing radio stays on path B (ESP-IDF). `esp-rtos`, `esp-println`,
  `esp-backtrace`, `esp-storage` do have it.
- The PAC crate `esp32s31` 0.2.0 *is* on crates.io (2026-08-21); it's esp-hal itself
  that hasn't been released with the feature.

Watch: https://github.com/esp-rs/esp-hal/pulls?q=S31 for the first release tag that
includes `esp32s31`, then drop the `rev` pins.
