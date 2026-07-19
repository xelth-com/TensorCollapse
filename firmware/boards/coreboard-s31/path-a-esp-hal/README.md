# Path A — esp-hal (Rust), waiting on the esp32s31 target

`main.rs` is a drop-in `src/main.rs` for an esp-hal crate, same API as the C5
observer toolchain (`../tc-observer-build`). **Blocked**: esp-hal has no esp32s31
target as of 2026-07-19 (official support list stops at S3/C6/H2 + our local C5).

When the target lands:
1. Clone the C5 build crate layout into `../tc-s31-build`, switch the esp-hal
   feature to `esp32s31`, copy this `main.rs` in.
2. `cargo build --release && espflash save-image --chip esp32s31 <elf> coreboard_firmware.bin`
3. `python scripts/bring_up_coreboard.py --port COMx --label esp-hal`

Watch: https://github.com/esp-rs/esp-hal (S31 tracking issue / releases).
