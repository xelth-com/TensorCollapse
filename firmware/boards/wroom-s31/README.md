# 3× ESP32-S31-WROOM-3 — Actor Swarm (FROZEN until carrier hardware)

These are bare solder-down modules, not boards: no USB, no regulator, no boot circuit.
The SAME module is soldered on the Coreboard and Korvo, so `coreboard-s31` bring-up
already answers every toolchain question for them.

To unfreeze, each module needs a carrier providing:
- 3.3 V supply (≥500 mA burst for WiFi TX),
- USB-UART bridge wired to U0TXD/U0RXD (GPIO58/59),
- EN + BOOT (GPIO61) auto-program circuit — copy the CP2102N DTR/RTS "Auto-Prog" block
  from the Coreboard schematic p.2 (`docs/hw/esp32-s31/esp32-s31-function-coreboard-1-schematics.pdf`),
- antenna keep-out per the WROOM-3 datasheet.

Options: cheap breakout PCBs to solder modules onto, or design one minimal "swarm node"
carrier (USB-C + CP2102N + LDO) and order 3.

Role once alive: population-based ES (3+ candidates in parallel), A/B/C preference
voting, behavior-algebra demos on multiple bodies.
