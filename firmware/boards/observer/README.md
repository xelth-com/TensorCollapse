# Two-board observer loop — ESP32-C5 pair

**One board performs a behaviour. The other board measures it. The host compares
the measurement to the schema. Nobody looks at an LED.**

This is the piece the whole Round-2 killer demo is standing on: until a second
board can *independently verify* what the first one does, every claim about
TensorCollapse behaviour is "the thing that generated it says it worked".

---

## Wire it (2 minutes, two jumper wires)

```
        ESP32-C5 #1  (DUT)                       ESP32-C5 #2  (OBSERVER)
     drives the behaviour                        measures the behaviour
   ┌───────────────────────┐                   ┌───────────────────────┐
   │                       │                   │                       │
   │   GPIO4  ●────────────┼───────────────────┼──────────────●  GPIO5 │
   │  (out)                │   signal wire     │                 (in)  │
   │                       │                   │                       │
   │   GND    ●────────────┼───────────────────┼──────────────●  GND   │
   │                       │  common ground    │                       │
   │                       │  (NOT optional)   │                       │
   │  [USB to host]        │                   │        [USB to host]  │
   └───────────┬───────────┘                   └───────────┬───────────┘
               │                                           │
               └──────────────► your PC ◄──────────────────┘
                      COMx                    COMy
```

| from (DUT, board 1) | to (OBSERVER, board 2) | why |
|---|---|---|
| `GPIO4` (silkscreen **4**) | `GPIO5` (silkscreen **5**) | the behaviour itself: a square wave |
| `GND` (silkscreen **G**) | `GND` (silkscreen **G**) | shared reference. Without it the observer sees noise, not edges |

Both boards also need their own USB cable to the PC — that is power *and* the
serial link.

**Finding the pins.** Go by the printed number, not by position: on
DevKitC-1 **v1.1** pins `4` and `5` sit on **J1** (positions 5 and 6); on
**v1.2** they moved to **J3** (positions 8 and 9). `G` appears several times on
both headers — any one of them will do.

**Why these two pins.** Neither is a strapping pin on the ESP32-C5 (those are
GPIO2/MTMS, GPIO3/MTDI, GPIO7, GPIO25–28), so the DUT may drive the wire even
while the observer is resetting without dropping it into download mode. Neither
is a USB or console pin (GPIO11/12 = UART0 TX/RX, GPIO13/14 = USB D−/D+). They
are MTCK and MTDO — pad-JTAG signals, which are inert here because the C5
defaults to USB-JTAG.

> **Note for anyone extending this:** `behavior.SAFE_PINS` still lists `GPIO12`
> and `GPIO13`, which on a C5 devkit are UART0 RX and USB D−. They are not safe.
> This loop uses index 1 (`GPIO4`), which is.

---

## Run it (one command)

```sh
python scripts/run_observer_loop.py --dut COM6 --observer COM7
```

Don't know the ports? COM numbers shift on this machine every re-plug, so probe
instead of guessing:

```sh
python scripts/probe_fleet.py
```

That listens to every serial port without resetting anything, prints a port map,
and suggests the exact `run_observer_loop.py` command. It skips Bluetooth ports,
reports busy ports instead of fighting for them, and refuses to touch the
Korvo when it is running `wifi_sim`.

Useful flags:

| flag | effect |
|---|---|
| `--evals 4` | sweep 4 different schemas back to back (mini behaviour sweep) |
| `--period-ms 300 --duty-pct 25` | run your own schema instead of the default |
| `--samples 16` | judge on more observer samples |
| `--tol-pct 0.5 --duty-tol-pp 3` | tighten or loosen the verdict |
| `--build` | rebuild both firmware images before flashing |
| `--force-flash` | reflash even if the boards already run the right firmware |
| `--json report.json` | write the full per-eval report |
| `--simulate` | run the entire host-side loop against simulated boards |

Exit codes: **0** all evals passed · **1** an eval failed · **2** could not run
at all (no boards, unsafe port).

### Expected output

```
[+] COM7 already runs the observer firmware - reusing it (no flash).
[*] Verifying chip identity on COM6 (esptool chip-id; this resets the board) ...
[+] COM6 is ESP32-C5.
[*] Flashing dut_firmware.bin -> COM6 (chip=esp32c5) at 0x10000 ...
[+] Flashed COM6.

[eval 1/1] schema {period_ms:500, duty_pct:50}
    DUT acknowledged (TC_SET, no reflash).
    PASS  {"status": "ok", "samples": 8, "period_mean_ms": 500.002, ... }

 #  SCHEMA                  MEASURED period ms        sigma     err%    duty%    reward  VERDICT
------------------------------------------------------------------------------------------------
 1  500ms/50%               500.002                   0.021    0.000    50.00  -0.00000  PASS

OBSERVER_LOOP_HW_OK
```

If the jumper is missing you get the honest version instead — the observer
firmware emits `TCOBS_IDLE` when the wire is quiet, so the host can tell
"observer dead" from "observer fine, nothing on the wire":

```
    observer reported TCOBS_IDLE x10: alive, but nothing on the wire.
    FAIL  {"status": "no_tcobs", ...}
    hint: no edges seen - check the GPIO4 -> GPIO5 jumper and the GND-GND wire
OBSERVER_LOOP_HW_FAIL
```

---

## What is on each board

| file | variant | role |
|---|---|---|
| `dut_main.rs` | `dut` | drives `GPIO4`. Schema settable at runtime over serial (`TC_SET`), so a K-schema sweep costs milliseconds and zero flash wear |
| `observer_main.rs` | `observer` | samples `GPIO5`, times rise-to-rise edges, prints `TCOBS` JSON lines. Drives nothing — it cannot be confused with the signal it measures |
| `selftest_main.rs` | `selftest` | the original single-board falsifier: one board drives *and* measures itself through a `GPIO4 → GPIO5` jumper. Used by `scripts/bring_up_observer.py` |

Build any variant on its own:

```sh
python scripts/observer_fw.py --variant observer
python scripts/observer_fw.py --variant dut --period-ms 300 --duty-pct 25
python scripts/observer_fw.py --variant dut --flash-to COM6     # build and flash
```

All three are drop-in `src/main.rs` for the `esp32c5-seed-testbed` crate
(esp-hal 1.1.1, `riscv32imac-unknown-none-elf`), built in
`../tc-observer-build` (override with `TC_OBS_BUILD_DIR`) and packaged with
`espflash save-image` for offset `0x10000`.

### Serial protocol

| line | direction | meaning |
|---|---|---|
| `TC_ROLE {"role":"observer","in_pin":"GPIO5"}` | board → host | identifies the firmware at boot; the runner uses it to skip a needless reflash |
| `TC_BEHAVIOR {"pin_index":1,"pin":"GPIO4","period_ms":500,"duty_pct":50,...}` | DUT → host | the schema currently being performed |
| `TC_SET {"period_ms":300,"duty_pct":25}` | host → DUT | change the schema now. The parser takes the first two integers on the line, so `TC_SET 300 25` is equivalent |
| `TC_ACK {"period_ms":300,"duty_pct":25}` | DUT → host | schema applied, wave restarted on a rising edge |
| `TCOBS {"period_ms":300,"period_us":300012,"high_us":75003,"duty_pct":25,"cycles":1}` | observer → host | one measured cycle |
| `TCOBS_IDLE {"in_pin":"GPIO5","level":0,"quiet_ms":2000}` | observer → host | alive, no edges — usually a missing jumper |

### Fallback if `TC_SET` never arrives

`esp-println` on the C5 auto-selects USB-Serial-JTAG or UART0 depending on
what's attached, and the DUT reads commands from USB-Serial-JTAG. If your cable
is on the **UART bridge** port instead, `TC_SET` will not reach it. The runner
detects the missing `TC_ACK`, says so, and falls back to rebuilding the DUT
image with the schema baked in (`TC_PERIOD_MS` / `TC_DUTY_PCT` build-time env
vars) and reflashing. Correct either way — just 8–12 s per eval instead of
milliseconds. Plug into the board's **USB** port for the fast path.

---

## Safety rules these scripts obey

The fleet shares a machine with boards that must not be disturbed.

1. **Never flash an unidentified board.** Before writing flash, the runner
   executes `esptool chip-id` and aborts unless the answer contains `C5`. An
   S31 or anything else is refused, loudly.
2. **Never touch the Korvo.** `probe_fleet.py` recognizes the `wifi_sim` banner
   and marks that port `PROTECTED`; both the probe and the runner refuse it
   even if you name it explicitly.
3. **Never reset by accident.** Every serial open in this loop goes through
   `probe_fleet.open_no_reset()`, which deasserts DTR and RTS *before* opening
   so the auto-reset circuit never fires. A stray reset would silently revert a
   running DUT to its compiled-in schema and quietly corrupt a sweep.
4. **Bluetooth ports are identified from their hardware id and never opened.**
5. **Busy ports are reported, not fought over.** A port held by another process
   (e.g. a live `wifi_sim` session) is skipped gracefully.

---

## What closing this loop means

The observer is the only instrument in the fleet that serves the core thesis
rather than an external consumer, and it was the only one still unflashed. With
it green on hardware:

- **The Round-2 killer demo becomes possible.** "Behaviour algebra verified by a
  second board" needs a second board that can actually verify. Composition
  (`compose_schemas`) can be checked by measurement rather than by assertion.
- **Reward stops needing a human.** `observer_host.reward_from_measurement`
  turns a `TCOBS` line into the same scalar the analytic simulator produces, so
  hardware and sim rewards are commensurable and overnight unattended evolution
  becomes possible.
- **CI gate D3 unblocks.** New lowering substrates can be admitted on the
  strength of a measured behaviour match instead of a hand-inspected blink.
- **The defect study gets its sensor.** The pre-registered per-path defect study
  is explicitly gated on this bring-up; the study is the observer's first real
  workload.

Pass token: **`OBSERVER_LOOP_HW_OK`**.

---

## Offline checks (no hardware)

Everything here is re-runnable with nothing plugged in:

```sh
python scripts/observer_fw.py       --selftest   # variants + pin contract + esptool spellings
python scripts/probe_fleet.py       --selftest   # banner rules, bluetooth guard, candidate filter
python scripts/observer_host.py     --selftest   # TCOBS parsing, aggregation, reward ordering
python scripts/bring_up_observer.py --selftest   # single-board verdict logic
python scripts/run_observer_loop.py --selftest   # schedule, TC_SET format, verdict, sweep table
python scripts/run_observer_loop.py --simulate --evals 4            # full loop, simulated boards
python scripts/run_observer_loop.py --simulate --unwired --evals 2  # and the missing-jumper path
```

`--simulate` models what the firmware actually does (whole-millisecond phase
splitting, edge-detection latency) and drives the real host-side sweep, so the
loop's decisions stay regression-tested even while the boards are unplugged.
