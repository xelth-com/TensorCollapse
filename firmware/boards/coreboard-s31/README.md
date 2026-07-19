# ESP32-S31-Function-CoreBoard-1 — Gateway (first S31 bring-up)

The board with the Gigabit Ethernet RJ45 (YT8531DC PHY) and the 40-pin J2 GPIO header.
It carries the same ESP32-S31-WROOM-3 module as the Korvo and the 3 bare modules, so
passing bring-up here validates the toolchain for the whole S31 fleet.

## Bring-up stages (`scripts/bring_up_coreboard.py`)

1. **Probe** (no firmware needed): `python scripts/bring_up_coreboard.py --probe --port COMx`
   — esptool chip detection over the Type-C→UART port (CP2102N bridge, auto-program via
   DTR/RTS→EN+GPIO61). PASS = esptool identifies an ESP32-S31. This is the real toolchain
   gate: our esptool pin (`>=4.8`) predates the chip; upgrade to latest if the probe fails.
2. **Loopback**: jumper **GPIO2 → GPIO3** on J2, flash `main.rs` (needs an esp-hal esp32s31
   target — not released as of 2026-07-19; ESP-IDF blink is the fallback flash test), then
   `python scripts/bring_up_coreboard.py --port COMx` → expect `COREBOARD_BRINGUP_OK`.
3. **Ethernet** (gateway MVP, later): ESP-IDF ≥6.1 RGMII, deliver one telemetry line to
   `tc_server` over TCP.

## Pin facts (schematic p.1–3)

- J2 exposes GPIO 0–4, 20–25, 35–49, 58–61. Free & used for loopback: **GPIO2, GPIO3**.
- Reserved: 58/59 UART0, 60 RGB LED, 61 BOOT, 20–25 SD, 33/34 USB1.1, upper IOs = RGMII + I2S/I2C codec.
- Download mode manually: hold BOOT + press RESET. Flash offset unverified — script env
  `TC_FLASH_OFFSET` (default 0x10000), check against the ESP-IDF partition table on first flash.
