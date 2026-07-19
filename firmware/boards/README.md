# Board Fleet Layout

One folder per board *type*. A board folder holds its bring-up firmware and notes;
bring-up is a short stage with a hard exit criterion (a one-command script printing
`*_BRINGUP_OK`), after which the board graduates into its fleet role. Shared behavior
contract (`TC_BEHAVIOR` / `TC_TICK` / `TCOBS`, `scripts/behavior.py`) is NOT duplicated
here — boards differ only in pins, transport, and peripherals.

| Folder | Hardware | Fleet role | Bring-up |
|---|---|---|---|
| `c5-devkit/` | 2× ESP32-C5 devkit (COM6/COM7) | Phase-4/5 actor + observer pair | `scripts/bring_up_observer.py` (jumper GPIO4→GPIO5) |
| `coreboard-s31/` | ESP32-S31-Function-CoreBoard-1 (GbE RJ45, J2 header) | Gateway tc_server↔fleet; **first S31 bring-up** — validates the toolchain for all 5 S31 modules | `scripts/bring_up_coreboard.py` (jumper GPIO2→GPIO3 on J2) |
| `korvo-s31/` | ESP32-S31-Korvo-1 V1.1 (4.3" LCD, camera, mics; NO Ethernet) | Fleet console / live evolution dashboard | after coreboard |
| `wroom-s31/` | 3× bare ESP32-S31-WROOM-3 solder-down modules | Distributed actor swarm | FROZEN until carrier boards exist (needs 3.3V + USB-UART + EN/BOOT circuit; copy the Coreboard Auto-Prog schematic) |

Chip/toolchain facts: `.eck/files/ESP32-S31.md`; vendor PDFs: `docs/hw/esp32-s31/`.
