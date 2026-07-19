# ESP32-S31-Korvo-1 V1.1 — Fleet Console (planned)

4.3" 800×480 LCD subboard + OV3660 camera + 2-mic array + 2×3W speakers. **No Ethernet**
(the RJ45 lives on the Coreboard). Module: ESP32-S31-WROOM-3, 16 MB flash + 16 MB PSRAM.

Role: live evolution dashboard — current `TC_BEHAVIOR` schema, ES state (sigma/generation),
reward curve, fleet status — on the desk without a laptop.

Bring-up (after coreboard-s31 proves the toolchain):
1. Flash via the Type-C UART port (bridge up to 3 Mbps), same probe flow as
   `scripts/bring_up_coreboard.py --probe --port COMx`.
2. LCD "hello": render a static TC banner (ESP-IDF master required; LCD is 8–24-bit parallel).
3. Console MVP: subscribe to telemetry (WiFi → tc_server, or UART) and render `TC_TICK` live.

Vendor docs: `docs/hw/esp32-s31/esp32-s31-korvo-1-schematics.pdf`, digest `.eck/files/ESP32-S31.md`.
