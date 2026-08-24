# wifi_sim — simulated WiFi measurement instrument (ESP32-S31-Korvo-1)

Firmware that pretends to be a body-composition style instrument: it joins WiFi,
opens **one TCP client connection** to a collector (the K230 Linux board) and
streams **JSON-lines** at a configurable rate. The collector can steer it back
over the same socket.

Built and hardware-verified on the Korvo-1 (COM6) against a PC-side collector on
2026-08-23 — see *Verification* at the bottom.

## Build / flash

```
. $HOME/esp/esp-idf/export.ps1            # PowerShell (Git Bash's python3 is 3.13; the IDF venv is 3.14)
idf.py --preview set-target esp32s31
idf.py --preview build
idf.py -p COM6 flash
```

> `CONFIG_COMPILER_CXX_RTTI=y` in `sdkconfig.defaults` is **required**: without it
> the esp-16.1.0 riscv toolchain fails to compile `nvs_flash`'s C++ sources
> (`bits/error_constants.h: No such file or directory`). Same workaround as `../sd_dump`.

Console/boot log is **115200 8N1** on the Type-C UART (unlike `sd_dump`, which
switches to 2 Mbps).

## Target selection

Default target is `192.168.0.123:7700` (the K230). An override is stored in NVS
and survives reflash. Over the UART0 console, `\n`-terminated:

| command             | effect                                                 |
|---------------------|--------------------------------------------------------|
| `HOST?`             | prints `HOST <ip> <port>`                              |
| `HOST <ip> <port>`  | store in NVS, drop the current connection, reconnect   |
| `HOSTCLR`           | erase the NVS override, back to `192.168.0.123:7700`   |
| `RESET`             | `esp_restart()` (software reset — keeps `seq`, see below) |

WiFi credentials are compiled in (`WIFI_SSID` / `WIFI_PASS` at the top of
`main/wifi_sim.c`).

## Wire protocol

UTF-8, one JSON object per `\n`-terminated line, both directions.

### Board → collector

```jsonc
// first frame after every connect
{"type":"hello","dev":"korvo-1","fw":"wifi_sim-1.0.0","proto":1,
 "sensors":["temp","imp50","imp250","load"],"hz":10}

{"type":"data","seq":1490,"t_ms":45228,"temp":36.327,"imp50":485.034,"imp250":413.460,"load":0.000}
{"type":"event","seq":48,"t_ms":5198,"name":"electrode_open","detail":{}}
{"type":"hb","seq":1021,"t_ms":100489,"rssi":-43,"free_heap":338072}   // every 5 s
{"type":"ack","cmd":"set","ok":true}
{"type":"ack","cmd":"set","ok":false,"err":"hz must be an integer in 1..200"}
{"type":"pong","seq":1080}
```

`seq` is a single monotonic `uint32` shared by **all** frame types.

### Collector → board

| command                                              | reply                                        |
|------------------------------------------------------|----------------------------------------------|
| `{"cmd":"set","hz":N}` , N ∈ 1..200                  | `{"type":"ack","cmd":"set","ok":true}`       |
| `{"cmd":"scenario","name":"normal\|fault\|burst\|silent"}` | `{"type":"ack","cmd":"scenario","ok":…}` |
| `{"cmd":"ping"}`                                     | `{"type":"pong","seq":…}`                    |

Parsing is deliberately lenient (key search + `sscanf`, no strict JSON parser),
so extra keys and whitespace are ignored. Unknown commands get
`{"type":"ack","cmd":"<name>","ok":false,"err":"unknown command"}`.

## Signals (default 10 Hz, `t` = seconds of uptime)

Noise is gaussian-ish: sum of 4 `esp_random()` uniforms, scaled to the stated σ.

| field    | model                                                    |
|----------|----------------------------------------------------------|
| `temp`   | `36.6 + 0.3·sin(2π t/60)` + noise σ=0.02                  |
| `imp50`  | `500 + 20·sin(2π t/8)` + noise σ=1                        |
| `imp250` | `0.85 ×` the *clean* imp50 + noise σ=1                    |
| `load`   | 60 s cycle: 0 → 2 s ramp → 30 s hold at 75.0±0.5 (target redrawn each cycle) → 2 s ramp → 0 |

## Scenarios

Scenario phase is measured from the moment the scenario is selected, not from
absolute uptime — so a `fault` or `burst` window opens **immediately** on the
command (verified: first `electrode_open` 0.10 s after the `scenario` command).

- **normal** — as above.
- **fault** — every 20 s, for 3 s: `imp50` and `imp250` are pinned to `9999`,
  with an `electrode_open` event at the start and `electrode_close` at the end.
- **burst** — every 30 s (period not specified by the spec; 30 s chosen), for 5 s
  the rate goes to 200 Hz and back, bracketed by `burst_start` / `burst_end`
  events carrying `{"hz":…}`.
- **silent** — TCP stays up, only `hb` frames are sent.

## Reconnect and buffering

- One TCP client connection. On failure: retry with backoff **1 → 2 → 4 → 8 → 10 s**
  (doubling, capped at 10 s), reset to 1 s on a successful connect.
- Frames are always produced into a **ring buffer** (≤1000 lines, plus a 96 KB
  heap cap; oldest dropped on overflow). The network task drains it. So while
  disconnected the board keeps generating, and after reconnect the order is
  **hello → backlog → live** with no seq gap (verified across a forced drop:
  last seq before the drop 1489, first data frame on the new connection 1490).
- `ack` / `pong` replies bypass the ring and go out immediately.

## `seq` persistence

`seq` lives in `RTC_NOINIT_ATTR` guarded by a magic word, so it does **not**
reset on a soft reset and starts at 0 on power-on.

Measured on this silicon:

| reset kind                          | `esp_reset_reason()` | `seq` |
|-------------------------------------|----------------------|-------|
| `esp_restart()` (console `RESET`)   | 3 (`ESP_RST_SW`)     | **continues** |
| DTR/RTS pulse on the USB bridge (EN pin) | 1 (`ESP_RST_POWERON`) | restarts at 0 |

On the S31 an EN-pin reset is reported as a power-on reset and the RTC domain is
cleared, so it is indistinguishable from a power cycle — use `RESET` on the
console to exercise soft-reset persistence.

## Verification (2026-08-23, Korvo-1 on COM6, AP `123456789`, board IP 192.168.0.39)

Against a Python collector on the PC (`192.168.0.206:7700`):

- WiFi join + `wifi got IP`, then backoff retries toward the K230 at exactly 1/2/4/8/10 s.
- `hello` is the first frame on every connection; `data` measured **10.00 Hz**,
  `hb` interval **5.00 s** with real `rssi` (−43) and `free_heap` (≈338 KB).
- `{"cmd":"ping"}` → `pong` ; `{"cmd":"set","hz":50}` acked in 9 ms, measured
  **49.99 Hz**, back to **10.00 Hz** after `hz:10` ; `{"cmd":"set","hz":999}`
  → `ok:false` with an error string.
- `scenario fault` acked in 4 ms, `electrode_open` +0.10 s, 30 frames at
  `imp50=imp250=9999`, `electrode_close` at +3 s.
- `scenario burst` → `burst_start` +0.1 s, **200.2 Hz** for 5 s, `burst_end`,
  back to 10.0 Hz.
- `scenario silent` → 12 s produced only `hb` frames (plus the `ack`).
- Forced disconnect → reconnect, `hello` then the buffered backlog, seq gap-free.
- `imp250/imp50 ≈ 0.85` confirmed on live samples (485.03 → 413.46).

Left running with the default target `192.168.0.123:7700`; with nothing listening
there the expected steady state is the connection-refused retry loop at 10 s.

## Known quirk
ack/pong frames consume the same `seq` counter as data/event/hb frames. The K230 intake
accounts for this; a stricter protocol would give replies no seq (or a separate counter).
Accepted by the consumer 2026-08-23 — change only if the protocol is ever revised.
