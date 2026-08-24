# TC-IPC v2 — Linux (big C908) ↔ RT payload (little C908) shared-memory transport

Status: v2, 2026-08-23 — v1 draft + xelixir review fully integrated; both sides signed off.
**Amended 2026-08-23** after the Linux-side phase-1 implementation review and the little-side
v4 implementation, and again after the **phase-2 kernel-driver hardware run** (amendments
13–15, which re-map the doorbell direction — interop-critical, read them first):
see [Amendments](#amendments-2026-08-23). The amendments are normative and
are already folded into §1–§10 below; the appendix is kept verbatim as the historical review
and is NOT updated (where it disagrees, §1–§10 win).
Implementation: little side = TensorCollapse payload; Linux side = xelixir (phase 1 `/dev/mem`
prototype `crates/dno2_agent/src/tc_ipc.rs`, phase 2 misc driver `/dev/tc_ipc`).

## 1. Window & memory layout

Three rings, moved to the spare region so the spike debug area at `0x7FF00000` survives
untouched:

| phys | size | contents |
|---|---|---|
| 0x7F00_0000 | 4 KiB | IPC header + 3 ring descriptors |
| 0x7F01_0000 | 64 KiB | **R2L** data (Linux → little: commands, bus TX) |
| 0x7F02_0000 | 64 KiB | **L2R_PRIO** data (little → Linux: bus RX, GPIO, triggers, log, faults) |
| 0x7F04_0000 | 4 MiB | **L2R_BULK** data (little → Linux: sample blocks) |
| 0x7F44_0000 | ~12 MiB | reserved (future bulk/DMA) |
| 0x7FF0_0000 | 1 MiB | spike debug area — unchanged, keeps its own magic |

**`mem=1920M` (or an equivalent carve-out) is a correctness prerequisite of TC-IPC, not a
memory-budget preference.** With `mem=1920M`, `/proc/iomem` reads
`00060000-77ffffff : System RAM` (BUILD_K230 §10, verified after reboot) —
`0x78000000..0x80000000` is **not** System RAM as far as the kernel is concerned.
Consequences, all of them the ones we want:

* The kernel never creates a **cacheable linear-map PTE** for that range, so there is no
  cached alias of the window anywhere in the system. This is the load-bearing fact: two
  mappings of one physical line with different cacheability is the exact bug class that
  ends careers on this SoC.
* RISC-V's `phys_mem_access_prot()` returns `pgprot_noncached` for non-RAM, so the
  `/dev/mem` mapping is **genuinely uncached**, not merely opened with `O_SYNC` and hoped
  over.
* `devmem_is_allowed()` permits it even under `CONFIG_STRICT_DEVMEM` (it is unset on this
  image anyway, per the spike).

The window is **not** System RAM, and the correctness of the non-coherent mapping rests
on that fact, not on Linux merely being asked nicely to leave it uncached: keep `O_SYNC`,
keep treating the data as non-coherent — but the reason is that the *cores* are not
coherent with each other, not that Linux might cache it. Linux cannot cache it. The agent
should refuse to attach if `/proc/iomem` shows System RAM overlapping the window — a cheap
check that turns a silent coherency corruption into a clear startup error
(`crates/dno2_agent/src/tc_ipc.rs` implements it).

Mapping rules:
- Linux side: `ioremap_wc()` (kernel) / for the `/dev/mem` prototype, plain `O_SYNC` mmap
  of `/dev/mem`, genuinely non-cacheable because the window is not System RAM (see above);
  production = kernel driver with `ioremap_wc`, or dma-noncoherent reserved-memory node.
- Little side: M-mode, MMU off, **D-cache off**. No cache maintenance is ever required on
  either side: both sides map the window non-cacheable (Linux `pgprot_noncached` via
  `O_SYNC` / `ioremap_wc`; little core `MHCR` D-cache off, or MAEE/Svpbmt NC PTEs later).
  No `cbo.*`, no `dcache.cva`, ever. Spike `MHCR = 0x11FD` with `trap_count = 0` and no torn
  or stale field over an `O_SYNC` mapping confirms it end to end.

## 2. Header (offset 0x7F00_0000, all LE)

| off | type | field |
|---|---|---|
| 0x00 | u32 | magic = 0x54434950 "TCIP" |
| 0x04 | u16 | version = 2 |
| 0x06 | u16 | flags — **bit0** little side up / publication barrier; **bit1** Linux side up; **bit2** fault (payload trapped and parked) |
| 0x08 | u32 | little_boot_count (incremented by payload on init) |
| 0x0C | u32 | linux_session_count (incremented by Linux on attach) |
| 0x10 | 2×u32 | little_feature_bits (lo 0x10, hi 0x14 — all 64-bit window values are 2×u32 LE) |
| 0x18 | 2×u32 | linux_feature_bits (lo 0x18, hi 0x1C) |
| 0x20 | u32 | max_msg = 16384 |
| 0x24 | u32 | little_heartbeat (incremented by payload's main loop at ≥10 Hz) |
| 0x28 | u32 | r2l_desc_off |
| 0x2C | u32 | l2r_prio_desc_off |
| 0x30 | u32 | l2r_bulk_desc_off |
| 0x34 | u32 | trap_count |
| 0x38 | 2×u32 | mcause (lo 0x38, hi 0x3C) |
| 0x40 | 2×u32 | mepc (lo 0x40, hi 0x44) |
| 0x48 | 2×u32 | mtval (lo 0x48, hi 0x4C) |
| 0x50..| — | reserved, zero |

This is the **amendment-4 layout**. The v1 draft's table double-booked 0x30 (it put a 2×u32
`mcause` at 0x2C *and* `mepc` at 0x30, and three 64-bit values cannot fit between 0x2C and
0x38). The descriptor offsets moved up to 0x28..0x33 and the whole fault block moved down to
0x34..0x4F, so nothing overlaps and every 64-bit value keeps its lo/hi pair. `version` stays
**2**: the corrected table is what both sides implement, and nothing shipped against the
broken one.

Ring descriptors live inside the same 4 KiB page, 0x40 apart so no two rings share a 64-byte
line: **r2l_desc_off = 0x0100, l2r_prio_desc_off = 0x0140, l2r_bulk_desc_off = 0x0180.**
Read them out of the header rather than hardcoding them.

All 64-bit window values (feature bits, fault slots, block timestamps) are defined as two
LE u32 halves (`_lo` at the lower offset, `_hi` at the next), written with two 32-bit
stores — see §5 for why. `max_msg`, ring descriptor offsets, and the fault/heartbeat slots
are all published header fields so neither side hardcodes them.

Compatibility rule: reader rejects if magic/version mismatch; feature bits negotiate
extensions without version bumps.

## 3. Ring descriptor (one per ring: R2L, L2R_PRIO, L2R_BULK)

SPSC, byte ring, single producer single consumer, indices are **free-running u32 byte
counters** (never wrapped by hand; masking with `size-1` on access — same trick as the
spike's ring_head, proven on hardware).

| off | type | field | written by |
|---|---|---|---|
| 0x00 | u32 | buf_off (from window base) | init (little) |
| 0x04 | u32 | size (power of two) | init (little) |
| 0x08 | u32 | head (bytes produced) | producer only |
| 0x0C | u32 | tail (bytes consumed) | consumer only |
| 0x10 | u32 | dropped_msgs | producer |
| 0x14 | u32 | doorbell_sent | producer |
| 0x18 | u32 | doorbell_rcvd | consumer |
| 0x1C | u32 | consumer_state (0 = draining, 1 = blocked/about to block) | consumer |
| 0x20 | u32 | dropped_bytes | producer |
| 0x24..| — | reserved | — |

Producer invariant, to be stated explicitly: **the producer never lets `head - tail`
exceed `size`.** Given that, the u32 wrap (every 87 min at 800 KB/s) is invisible, because
every comparison is a wrapping difference. In Rust, that means `head.wrapping_sub(tail)`
everywhere — a bare `head - tail` panics in debug builds and silently misbehaves in
release the first time it wraps, 87 minutes into a run, which is the worst possible time
to find out.

No ABA hazard: ABA needs a CAS to be fooled; SPSC with monotone counters and a single
writer per index has none. Torn 32-bit reads are not a hazard either: naturally-aligned
u32 loads/stores on RV64 are single indivisible bus transactions, and on an NC mapping
they reach DRAM as single transactions. Head, tail and every descriptor field are safe
with plain volatile accesses. Confirmed empirically: the spike's 30 s header dump came
back through `O_SYNC` `/dev/mem` with no torn or stale field.

Ordering: producer writes payload bytes, `fence w,w` (little), then head; consumer reads
head, `fence r,r`, then payload. See §7 for the full fence discipline including the
doorbell.

## 4. Framing (all rings)

```
u16 len      // of payload, 0 < len <= max_msg (16384)
u16 type
u32 seq      // per-ring, ATTEMPT-monotonic (see below)
payload[len]
pad to 8-byte boundary (zeros)
```

`len` ceiling is **16 KiB**, raised from the v1 draft's 4096 because a 4 KiB block plus
its 24 B block header needs room; the real limit is published as `max_msg` in the header
(§2) rather than hardcoded on either side. `u16 len` covers up to 65535, so the field does
not change.

**`seq` is attempt-monotonic**, so drops are visible in the stream: the producer
increments `seq` on every message it *attempted*, including the ones it dropped, so the
consumer detects a forward jump > 1 and knows exactly how many messages are missing and
exactly where the hole (gap) is. This is precisely the accounting `intake.rs` already does
for WiFi instruments (`gaps` = count of forward jumps, not of missing frames), so the TC
stream drops straight into the existing poll-body semantics with no new concepts. Keep
`dropped_msgs` as the cheap health counter; `dropped_bytes` sits alongside it in the
descriptor (§3).

**SKIP**, fully specified to avoid deadlocking a full ring:
- A SKIP record is **8 bytes, header only** (`type = 0xFFFF`); `len` carries the number of
  *payload* bytes to skip, i.e. `remaining - 8`; the consumer advances tail by `8 + len`.
  Since every message is padded to 8 and `size` is a power of two, `head` is always
  8-aligned and `remaining` is always a multiple of 8 and ≥ 8, so `len = 0` (skip exactly
  the header) is the degenerate case and works.
- The producer must count the SKIP itself in its fullness check, **at its full cost**.
  Writing a SKIP into a ring with `remaining` bytes free at the end but zero free space
  overall wedges the ring. Rule: with `skip_bytes = wrap ? remaining : 0`, a message is
  accepted only if
  `size - (head - tail) >= skip_bytes + 8 + len_padded`.
  (Amendment 12: the v1 draft wrote `+ (wrap ? 8 : 0)`, which undercounts every SKIP whose
  own `len` is > 0 — i.e. exactly the nearly-full-ring case the rule exists for. `remaining`
  is always a multiple of 8 and ≥ 8, so the corrected rule is strictly stricter and a
  producer that already used it was always safe.)
- SKIP carries no meaningful `seq`; set it to `0xFFFFFFFF` and have the consumer exclude
  it from sequence accounting.

Full ring: producer increments `dropped_msgs`/`dropped_bytes` and drops the NEW message
(telemetry rings) — R2L overflow is instead a hard fault, see §9.

**Unknown type** is *skipped by `len`* and counted, never fatal. That is what lets either
side add a stream without a version bump; feature bits then only need to gate things that
change *existing* framing.

## 5. Block framing for bulk/GPIO

No per-sample headers. One IPC message = one block:

```
msg header:  u16 len | u16 type | u32 seq            (8 B, as §4)
block header (24 B):
    u32 t0_lo, u32 t0_hi     // CLINT mtime tick of sample 0 (LE u32 pair; either
                             // access width is fine — see the amendment below)
    u32 period_ticks         // mtime ticks between consecutive samples of one channel
    u32 n_samples            // per channel
    u8  n_ch                 // 1..8, channels interleaved
    u8  fmt                  // 0=u16le 1=i16le 2=u32le 3=i32le 4=f32le
    u16 ch_map               // bit i = logical channel i present, LSB first in the interleave
    u32 seq_block            // block counter for this stream, monotonic, never reset
payload:     n_samples × n_ch × sizeof(fmt), interleaved sample-major
```

Sizing rule for the producer: **target 4 KiB of payload per block, flush early after
10 ms** so a slow channel is not stuck behind a size threshold. At 800 KB/s that is
200 blocks/s → 200 doorbells/s worst case, and 32 B of header per 4096 B payload =
**0.78 % overhead**.

GPIO events use the same block discipline: type 0x0300, records of
`{u32 delta_ticks, u8 pin, u8 level, u16 pad}` against the block's `t0`, with debounce and
a per-pin rate cap applied **on the little core** — an un-capped bouncing pin must not be
able to saturate the ring.

**RESOLVED by run 3 (2026-08-23, dram64_probe = 0):** 64-bit `sd`/`ld` to NC DRAM from
the little core work correctly (0x0123456789ABCDEF round-trip verified); the ld-mirror
defect is specific to the CLINT peripheral (mtime AND mtimecmp both affected), not the
core or DRAM path. Amended rule: **64-bit accesses to the window are PERMITTED on both
sides.** The layout keeps every 64-bit field as `_lo`/`_hi` u32 pairs (byte-identical LE,
so either access width reads the same bytes) and readers must accept either write width;
the head-publish fence remains the atomicity barrier. CLINT register accesses stay
STRICTLY 32-bit (hi/lo/hi loop) — that quirk is the peripheral's, forever.

## 6. Type-ID map

Type space is **global across all rings and both directions** (a type ID means one thing
everywhere), which is what makes a shared decoder possible.

| range | owner | contents |
|---|---|---|
| 0x0000 | shared | NOP / keepalive |
| 0x0001–0x000F | shared control | 0x0001 HELLO, 0x0002 HELLO_ACK, 0x0003 LOG_TEXT, 0x0004 TIME_SYNC_REQ, 0x0005 TIME_SYNC_RESP, 0x0006 STATS, 0x0007 FAULT |
| 0x0010–0x00FF | TC | sensor / telemetry streams (little → Linux). Allocated: 0x0010 = TC demo telemetry (tc_ring); **0x0011 = xelixir rt-scaffold hello-ring demo stream** (granted 2026-08-24) |
| 0x0100–0x01FF | xelixir | xlt commands (Linux → little) |
| 0x0200–0x02FF | xelixir | bus emulation: 0x0200 BUS_TX (L→l), 0x0201 BUS_RX (l→L), 0x0202 BUS_CFG, 0x0203 BUS_ERR |
| 0x0300–0x03FF | xelixir numbers, TC implements | 0x0300 GPIO_EDGE block, 0x0301 TRIG_FIRED, 0x0302 CAM_SYNC |
| 0x0400–0x04FF | reserved | future bulk/DMA descriptors |
| 0x0500–0xFEFF | reserved | must be dropped-with-count, never treated as an error |
| 0xFF00–0xFFFE | reserved | — |
| 0xFFFF | shared | SKIP |

Forward-compat rule: an unknown type is *skipped by `len`* and counted, never fatal (see
also §4). Type ranges 0x0100–0x03FF are xelixir's to allocate; concrete IDs beyond those
listed above are to be published by xelixir before implementation (see §10).

## 7. Doorbells (IPI @0x91104000)

**One IPI *device* per direction**, not both directions on device 0 as the v1 draft had
it. There are 4 devices on 4 PLIC sources (109–112) and we use two — one per direction.
The PLIC source is **per device**: `source = 109 + devn` (amendment 16). It is not per line
and not per direction.

Register map, one device = 0x28 bytes, two halves of 0x14: the **M2R** half starts at
`dev_base + 0x00` and the **R2M** half at `dev_base + 0x14`; within a half the order is
`+0x00 INTEN, +0x04 INTSET, +0x08 INTCLR, +0x0C INTSTS, +0x10 INTERR`
(RESEARCH.md §3.2, vendor `ipcm` + NuttX `k230_ipi.h`).

**ONLY THE `M2R` HALF OF A DEVICE HAS A PLIC OUTPUT** (amendment 18, measured). An `R2M`
half counts doorbells in its INTSTS and interrupts nobody — dev0 `R2M`, line 0 enabled and
its counter provably moving, pended **nothing** in sources 0..255 for **either** core. So
the halves are *not* per-interrupted-core as amendment 13 read them; there is only one
interrupting half per device, at source `109 + devn`, and **it belongs to whichever core
enabled that source in its own PLIC context**. Which core listens is a PLIC-enable
decision, not a hardware property of the half.

**`INTEN` is written by the CONSUMER** (amendment 19). A half whose own INTEN is `0` still
counts in INTSTS but never pulls the device's interrupt output, so the side that wants to be
woken is the side that must enable it. The side that *rings* writes `INTSET` and nothing
else.

Assign — **one device per direction, both on the `M2R` half**:

| direction | device / half | INTEN (consumer writes) | INTSET (producer writes) | INTCLR (consumer acks) | INTSTS | INTERR | PLIC |
|---|---|---|---|---|---|---|---|
| little → Linux | dev **2**, **M2R** | `0x91104050` (Linux) | **`0x91104054`** | **`0x91104058`** (Linux) | `0x9110405C` | `0x91104060` | **111** |
| Linux → little | dev **1**, **M2R** | `0x91104028` (little) | **`0x9110402C`** | **`0x91104030`** (little) | `0x91104034` | `0x91104038` | **110** |

Read the table strictly: on `little → Linux` the little payload's **entire** interaction
with device 2 is one 32-bit store of `0x0` to `0x91104054`. It must not write
`INTEN 0x91104050` (Linux's), must not ack `INTCLR 0x91104058` (Linux's), and **must not
enable PLIC source 111 in its own context** — doing so would let it claim the doorbell it
just sent, which is exactly the self-interrupt the spike suffered on 109.

Three halves are now **abandoned**: dev0 `M2R` (`0x91104000`–`0x91104010`, the pre-13 map
and the spike's self-interrupt), dev1 `R2M` (`0x9110403C`–`0x9110404C`, the pre-13 inbound)
and dev0 `R2M` (`0x91104014`–`0x91104024`, the v5/v6 outbound that amendment 18 retired).
Neither side writes any of them. The little payload reads all three INTSTS **read-only** as
stray probes, so a peer still built against an older map is visible (`ipc_stray_d0_m2r`,
`ipc_stray_d1_r2m`, `ipc_stray_d0_r2m` in the debug header) rather than silently unheard.

**Amendment 1 (superseded in part by amendment 13):** an earlier revision gave the little
core's ack address as `0x9110403C`. That address is dev1 `R2M_INTEN`, and acking there
would clear the enable instead of the interrupt — a silent storm. Amendment 1 corrected it
to `0x91104044`; amendment 13 then moved the whole incoming direction to dev1 `M2R`, so the
little core's ack is now **`0x91104030`**. The half-layout arithmetic amendment 1
established is unchanged and still normative.

**Amendment 6 (FINAL FORM, amendment 16 — supersedes every earlier revision of this
paragraph) — INTSET and INTCLR take a LINE NUMBER 0..15. `0` is a valid line, and it is
the line both sides use: both write `0x0`.** Not a bitmask, and nothing about line 0 is
reserved.

Evidence, all from sources (RESEARCH.md, "Mailbox→PLIC link", §B/§C):

* NuttX `arch/risc-v/src/k230/k230_ipi.h:53-70` states it outright — "The Set/Clear
  registers accepts values from 0..15 for 16 IPI lines" — and `k230_ipi.c:155` writes the
  bare line number.
* Vendor RT-Smart `platform_riscv_rtsmart.c:69-71` clears with **all sixteen values 0..15**
  in a loop. That is only meaningful if the value is an index, and it settles that `0` is a
  legal value rather than a no-op.
* Both vendor ends ring with `0`: `platform_riscv_linux.c:22-25` and
  `platform_riscv_rtsmart.c:25`. NuttX rptun uses `RPTUN_IPI_LINE 0` (`k230_rptun.c:94`).

The earlier "both sides write `0x1`, therefore line 1" revision of this amendment was
self-consistent but **wrong in effect**: line 1 is not enabled by any INTEN in the system
(see amendment 17), so its doorbells counted in INTSTS and never reached the PLIC. INTSTS
shows line 0's 2-bit counter at bits **[1:0]** (line *n* at bits `2n..2n+1`), and INTCLR is
written with the line number whose counter is nonzero — `0x0` for line 0.

**Amendment 7 — INTSTS is a per-line counter** (2 bits per line, line *n* at bits
`2n..2n+1`), not a level flag. A polling consumer reads it, counts the pending doorbells for
its line, and writes INTCLR *exactly that many times*; an ISR-driven consumer clears once per
interrupt. Either way: never more clears than sets, or `INTERR` lights an under-run.

**Amendment 3 (addresses updated by 13 and 18, semantics by 14, ownership settled by 19) —
each side enables the half it CONSUMES FROM, and only that one.** The payload writes dev1
`M2R_INTEN 0x91104028` at init: `0x00010003` first, then `0x00010001`. Linux writes dev2
`M2R_INTEN 0x91104050`, the same two values, before it requests IRQ 111. Neither side writes
INTEN on a half it only produces into — that write does nothing for the producer and
interferes with the consumer. Without the consumer's own INTEN write every incoming doorbell
is silently dropped: the counter moves, the interrupt output never asserts.

v5 and v6 also mirrored INTEN onto their produce half (dev0 `R2M_INTEN 0x91104014`),
copying the vendor drivers. That mirroring only looks symmetric because each vendor end
consumes one half and produces into the other half **of the same device**. It is withdrawn
by amendment 19.

**Amendment 14 (CORRECTED by amendment 17) — `INTEN` bit 1 is a COUNTER RESET.** Measured
on silicon, and it stands: writing `0x00010003` zeroes INTSTS *permanently* while doorbells
keep arriving; writing `0x00010001` restores counting. The two-write init sequence above is
therefore a **reset-then-enable** idiom, not "enable line *n*, twice".

**What is RETRACTED** is the further inference that "there is no per-line enable bit at all
— bit 16 is the device IRQ enable and that is the whole of it". That was an inference from
one measurement, not a measurement, and it is wrong. **Per-line enables do exist: bits
31..16.** See amendment 17 and the layout table below.

**Amendment 17 — the real `INTEN` bit layout** (NuttX `k230_ipi.h:53-70`, the only place any
tree writes it down; RESEARCH.md §B):

| bits | meaning |
|---|---|
| `31..16` | **per-line enable mask** — bit `16+L` enables line `L` |
| `1` | reset all line counters to zero (held at zero while set) |
| `0` | **device interrupt enable** — the gate onto PLIC source `109 + devn` |

The vendor's macro names (`INTR_RAW_EN_EABLE (1<<16)`, `INTR_SOFT_RST_VALID (1<<1)`,
`INTR_EN_EABLE (1<<0)`, `ipcm_platform.h:25-30`) are what misled amendment 14: bit 16 is not
a "raw enable", it is **line 0's** enable.

The values themselves are unchanged in both implementations — `0x00010003` then
`0x00010001` — because for line 0 the old expression and the correct one evaluate the same.
Read them as:

* `0x00010003` = line 0 enabled | counters reset | device interrupt enabled
* `0x00010001` = line 0 enabled | device interrupt enabled, counting

These are literally NuttX's own values (`k230_ipi.c:127-129` writes `(master ? 3 : 1) |
(mask << 16)` to **both** halves; `k230_rptun.c:94-95` sets the mask to line 0) and
RT-Smart's (`platform_riscv_rtsmart.c:74-75` writes `0x00010003` to both halves). NuttX's
own "disable" state is `2 | (mask << 16)` (`k230_ipi.c:169`) — line mask kept, counters
held at zero, **bit 0 cleared** — which is the documented way to mask the doorbell without
touching the PLIC.

**Consequence, and it was the bug (amendment 16):** a line that is not in bits 31..16 still
counts in INTSTS but contributes **nothing** to the device's interrupt output. `TCRNG002`
rang line 1 (value `0x1`) against `INTEN = 0x00010001`, which enables only line 0. The
transport worked perfectly on the polling path while the PLIC input never once asserted.

**Amendment 15 (extended by 19) — `INTERR` has NO write-clear, and it is PER LINE.**
Writing `0x2`, `0xFFFFFFFF` or `0x0` to it has no effect; the value survives an `rmmod` of
the kernel driver, and a reboot clears dev0's but not dev1 `R2M`'s. Bit `16+n` is line *n*'s
error latch — the same per-line geometry as INTEN's enable mask — so a value like
`0x00010000` names the line, not a magic constant. `INTERR` is **diagnostic-only**: a latch
nobody can reset from software. The "`INTERR` must stay 0" acceptance criterion is only
evaluable **from a clean boot** — a non-zero value on a warm system may be residue from any
earlier experiment and must not be read as a live under-run.

Reason for one device per direction, restated under amendment 18: a device has exactly
**one** interrupting half (`M2R`) on exactly **one** PLIC source (`109 + devn`), so the two
directions physically cannot share a device without aliasing onto the same source — both
cores would then have to disambiguate by reading INTSTS and guessing whose doorbell it was
(which is what NuttX's ISR does, `k230_ipi.c:54-57`, using the `R2M` half as a plain
poll-only counter for the reverse direction). The vendor's stack lives with that; we do not
have to, because separating them costs one device number. We use dev1 and dev2 and leave
dev0 (source 109) clear of spike-era tooling.

**PLIC assignment — settled from sources (amendment 16): `source = 109 + devn`, per
device.** Not per line, not per direction. NuttX `k230_ipi.c:18`
(`K230_IPI_IRQ(n) = K230_IRQ_IPI0 + n`, `K230_IRQ_IPI0 = MEXT + 16 + 93`), vendor
`ipcm_platform.h:32-35` (`IRQN_MAILBOX_CPUATOCPUB_{0,1,2,3} = 109..112`) and
`k230.dtsi:217-224` (`interrupts = <109>,<110>,<111>,<112>`, raw source numbers, one cell
each — so there is no trigger-type degree of freedom to sweep) all agree.

Amendment 18 supplies the missing half of the rule: the output exists **only on the `M2R`
half**, and the source is claimed by whichever core enabled it. Settled assignment:

| PLIC source | device / half | role | enabled by |
|---|---|---|---|
| **109** | dev 0, `M2R` | spike-era outbound / v3's self-interrupt. **Reserved, unused.** | little (detector only) |
| **110** | dev 1, `M2R` | **Linux → little** inbound | the little payload |
| **111** | dev 2, `M2R` | **little → Linux** inbound | **Linux only** |
| **112** | dev 3, `M2R` | unused | little (detector only) |

The spike's celebrated source **109** was it hearing **its own** dev0 `M2R` write — a
self-interrupt — which is consistent with the rule (dev0 → 109, and `M2R` is the half with
an output) and is the standing proof that the IPI→PLIC path physically exists and fires on
this silicon. 109 is left claimed by nobody so spike-era tooling stays diagnosable.

The little payload enables **109, 110 and 112** in its own context — every IPI source
**except 111** — and auto-reports which one actually fires (`ipc_plic_src_count[]`,
`ipc_plic_first_src`), so a peer ringing a stale device is counted rather than lost. It must
never enable 111: that is the source its own outbound doorbell raises, and claiming it would
both steal and delay Linux's wakeup. Per-hart enables were proven independent in the spike
(the payload claimed and masked Linux's sources 133 and 144 for 3 s with zero effect on
Linux), so the two cores enabling their own sources is safe.

**Measured, phase-2 driver, 2026-08-24:** dev2 `M2R`, line 0, value 0 → **200 INTSETs = 200
IRQs = 200 acks, 0 spurious**, on PLIC source 111. Doorbell → userspace wake: min 50.1 µs,
median 55.4 µs, p90 77.0 µs, max 129.6 µs (a Python harness sits inside every sample, so
the transport itself is faster than that).

Nothing outside the IPI register file gates any of this: no tree ungates a clock, de-asserts
a reset or writes a routing register for the mailbox in normal operation, and the counters
moving already proves the block is clocked and out of reset (RESEARCH.md §A). Note also that
`canaan-hardlock@91104000` overlaps the same 4 KiB `reg` window from `0x911040A0`, one lock
per 4 bytes, and a lock is **acquired by a plain read** — so never blind-scan this page;
the IPI file is exactly `0x91104000`–`0x9110409F` and is fully accounted for.

**Consumer priority (software rule, not hardware):** one IPI line suffices per direction
because L2R_PRIO and L2R_BULK share device 0. The consumer **always drains PRIO to empty
before touching BULK**. `L2R_BULK` coalesces (watermark or block-complete); `L2R_PRIO`
rings the doorbell on every message.

**Lost-wakeup fix.** The naive rule "producer rings the doorbell when the ring transitions
empty→nonempty" has a race: consumer drains to empty, publishes `tail`, is about to block.
Producer writes a message, publishes `head`, reads `tail` — sees the ring was *non*-empty
at the moment it looked (its own message is in it, or a stale `tail`), decides no doorbell
is needed. Consumer blocks. The message sits there until the keepalive. Fix, standard
idle-flag handshake, using `consumer_state` (§3):

```
descriptor += 0x1C  u32 consumer_state    // 0 = draining, 1 = blocked/about to block

consumer:  drain until head == tail; publish tail
           consumer_state = 1; fence rw,rw
           re-read head;  if head != tail { consumer_state = 0; goto drain }
           block
producer:  write payload; fence w,w; publish head; fence rw,rw
           if consumer_state == 1 { fence iorw,iorw; INTSET }
```

**Trigger type (amendment 20): the mailbox PLIC line is LEVEL.** It is asserted exactly
while an enabled line's counter is non-zero. Two consequences, both of which bit us:

* DT nodes pass a raw `4`. Configuring the line as edge appears to work but delivers each
  doorbell **twice** — the real one and an `IRQ_NONE` — so *exactly 2× interrupts with
  alternating `IRQ_NONE`* is the fingerprint of an edge misconfiguration, not of a noisy peer.
* **One owner per counter.** If a poller drains INTSTS while the ISR's claim is in flight,
  the level deasserts, the PLIC request is *retracted*, and the interrupt is never delivered
  at all. A consumer that both polls and takes the IRQ therefore silently degrades to
  polling. The little-core payload had this from v5 to v7: its main loop polled INTSTS once
  per millisecond against an ~11/s doorbell rate and `plic_claim_count` stayed at **0** for
  the whole run while `doorbell_rx` climbed normally. Fixed in `TCRNG005` (v8) by making the
  ISR the sole owner and gating the poll as a fallback armed only after 250 ms of ISR
  silence. See also amendment 21 for why the dry-claim guard must exempt the owned source.
  **All of that is now moot on the little side (amendment 22): the little core has no
  inbound ISR to starve, because it cannot have one.** The one-owner rule still binds
  *Linux*, whose inbound is a real IRQ on PLIC 111 and must not be polled alongside it.

**Amendment 22 (CLOSING, 2026-08-24) — the little core cannot receive a mailbox
interrupt on this silicon.** `M2R` interrupt outputs route to the **big-core PLIC plane
only**; `R2M` halves route **nowhere** (that half of it is amendment 18, unchanged). There
is no PLIC context, no enable bit and no priority the little core can program that makes a
mailbox doorbell claimable from the little core. **Little-core inbound is therefore
POLL-AS-TRANSPORT, by design and not as a fallback**: the payload drains dev1 `M2R` INTSTS
unconditionally once per ~1 ms tick, giving a worst-case inbound latency of one tick plus
processing (≤ ~1.5 ms). **Linux inbound is unchanged and remains IRQ-driven on PLIC 111**
(~50 µs), and the outbound doorbell — dev2 `M2R` INTSET `0x91104054`, value `0` — is
untouched in every respect. Nothing in the peer-visible register map changes: `ipc_map_rev`
stays **15**.

Evidence, `TCRNG008` (v11) run of 2026-08-24 plus the Linux-side experiments:

* **One PLIC, one numbering.** The base derived from T-Head CSR `0xfc1` and the compile-time
  literal `0x0F00000000` were read sample-for-sample: `plic_dual_mismatch = 0`. There is no
  second PLIC instance with its own source numbering to look in.
* **Zero claims with everything enabled.** A one-shot 500 ms window enabled **all 255**
  sources in context 0, raised **220** priorities from 0 to 1, set the threshold to 0, and
  suspended the inbound drain so nothing could retract a level. Result: `plic_win_claims =
  0`, `plic_ext_trap_count = 0`. If the mailbox were claimable here under *any* source
  number, this window named it. It did not.
* **The pending bit is never visible.** Bit 14 of pending word 3 (source 110) was not once
  observed set in **5096** pre-drain samples, while Linux — reading the same physical word
  `0x0F0000100C` — read `0x00044000` and took real interrupts on hwirq 110, 111 and 112.
* Therefore the gateways latch, and they latch somewhere this hart cannot see or claim.

Consequences for anyone writing to this spec:

* A little-side implementation **must not** program PLIC priority, enable or threshold for
  109..112, and must not enable machine-external interrupts at all. `TCRNG009` (v12) removes
  every one of those writes; its disassembly contains **no address in `0x0F0000xxx` or
  `0x0F0200xxx`**.
* §8's "first thing in its doorbell ISR" reads, for the little core, as "first thing in the
  tick that observes the request" — the ordering requirement is unchanged, only the thread.
* Anything that needs sub-millisecond inbound reaction on the little core must not go through
  the mailbox. The bus-emulation design in the appendix is unaffected: its ≤ 1 ms turnaround
  closes entirely on the little core against its own peripheral, and only its *configuration*
  arrives over TC-IPC.

**Implemented coalescing defaults (`TCRNG005`).** The `L2R_BULK` rule above is implemented
with these values, published by the payload at header `+0x430`/`+0x434` so a reader never has
to guess:

| knob | value | meaning |
|---|---|---|
| watermark | **32 KiB** | ring once this many unrung bytes have been published |
| age | **10 ms** | ring once the *oldest* unrung byte is this old — the same 10 ms the §5 flush rule already imposes on the data |
| wake-idle | **20 ms** | the empty→nonempty wake (rule (a)) is offered only to a stream that has been silent this long |

The wake-idle bound is the non-obvious one and it is deliberate. Rule (a) taken
unconditionally cancels coalescing outright: the Linux consumer drains `L2R_BULK` to empty
and re-parks between the payload's 10 ms blocks, so *every* block is an empty→nonempty
transition against a blocked consumer and the producer rings exactly as often as it did with
no rule at all. Deferring is safe because the lost-wakeup fix lives in the **consumer's**
idle-flag handshake (park, fence, re-read `head`, unpark if non-empty), which is untouched,
and the age bound caps the deferral at 10 ms. `L2R_PRIO` is unaffected and still rings every
message. The payload reports which rule fired (`ipc_coal_rings_wake` / `_wm` / `_age`) so the
regime is measured rather than assumed.

**Keepalive**: 100 ms, bidirectional (Linux keepalives too — it is also how the payload
notices Linux went away). With the fix above the keepalive is genuinely belt-and-braces,
not the correctness mechanism.

**INTCLR discipline (proven in spike):** exactly one INTCLR per interrupt (counter
semantics), **never speculative** — a clear without a matching set under-runs the counter
and lights `INTERR` — then a full drain of the ring (level-style processing so a lost
doorbell only delays, never deadlocks). Self-healing rationale: if a second INTSET lands
mid-drain, the counter is 2, the single INTCLR leaves it 1, the line stays asserted, the
ISR re-runs, finds the ring empty, clears again, converges. The spike confirms the counter
semantics (`ding 10` → rx = tx = 10, `INTERR` = 0 both ways).

**INTERR under a polling consumer (integration finding):** the per-line counter saturates
at 3; a producer ringing faster than the poller acks (e.g. 107 doorbells/s vs ~32 acks/s)
latches the overrun flag (`M2R_INTERR` bit17-style values observed) with ZERO data loss —
the ring, not the counter, carries the data. Rule: **an INTERR overrun latch is acceptable
in phase 1 (polling)**; the "INTERR = 0" cleanliness criterion applies only to phase 2
(ISR, one ack per interrupt). An INTERR *under-run* (more clears than sets) remains a bug
in any phase.

**Fence rules.** Three separate claims, because they get conflated:

1. No cache maintenance is ever required (§1) — both sides are non-cacheable, so there is
   nothing to flush.
2. **Ring-payload → head ordering: `fence w,w` suffices**, and that is exactly what
   `core::sync::atomic::fence` emits on RISC-V (`fence rw,rw` for `SeqCst`). So on the
   *instruction* level `fence(SeqCst)` is adequate here. What is *not* adequate is relying
   on Rust's abstract machine: the peer is another agent writing memory outside the Rust
   model, through a mapping the model knows nothing about. **Use raw pointers with
   `read_volatile`/`write_volatile` for every descriptor and ring access, plus explicit
   `core::arch::asm!("fence w, w")` / `("fence r, r")`.** Do not use `AtomicU32` on the
   window: the ordering it promises is about Rust threads, and it invites the optimiser to
   assume things about a location the compiler believes nothing else writes.
   Head-read ordering: `fence r,r` after reading head, before reading payload.
3. **Before ANY INTSET you need a different fence.** The ring lives in NC *memory*; the
   doorbell is an MMIO store to `0x91104000`, an *I/O* region. RISC-V orders those with
   separate predecessor/successor bits, so `fence rw,rw` does **not** order a memory write
   before an I/O write. Emit **`fence iorw, iorw`** before every INTSET. It happens ≤ a
   few hundred times a second; the cost is irrelevant and the ambiguity is not worth
   carrying.

## 8. Time

**Linux cannot read `mtime` at all.** `mmap`ing `0x0F0400BFF8` from userspace takes a load
access fault (`cause: 5`, OpenSBI PMP) — BUILD_K230 §10. The little core in M-mode is the
only agent that can see the CLINT. So this is not "both sides read mtime and compare"; it
is a **one-sided clock that Linux must estimate**.

**Little-core mtime read (mandatory form).** A single 64-bit `ld` returns the low word
mirrored into both halves (proven: `0x5F1D59785F1D5978`). Read two 32-bit words with the
standard retry:

```
do { hi = read32(0x0F0400BFFC); lo = read32(0x0F0400BFF8); hi2 = read32(0x0F0400BFFC); }
while (hi != hi2);
ticks = ((u64)hi << 32) | lo;
```

The low word wraps every **159.1 s** at 27 MHz, so this is not optional for anything that
lives longer than a couple of minutes.

**HELLO payload (type 0x0001, little → Linux).** Binary, not JSON — Linux parses it before
anything else works. **Byte-exact, 92 bytes** (amendment 2), every field LE `u32` except the
trailing tag, offsets from the start of the message *payload*:

| off | type | field |
|---|---|---|
| 0x00 | u32 | proto_rev = 2 |
| 0x04 | u32 | build_id |
| 0x08 | u32 | boot_count |
| 0x0C | u32 | timebase_hz_nominal = 27000000 (**nominal only** — fit the real rate, see below) |
| 0x10 | u32 | mtime_lo — stamped at HELLO send |
| 0x14 | u32 | mtime_hi |
| 0x18 | u32 | l2r_bulk_off |
| 0x1C | u32 | l2r_bulk_size |
| 0x20 | u32 | l2r_prio_off |
| 0x24 | u32 | l2r_prio_size |
| 0x28 | u32 | r2l_off |
| 0x2C | u32 | r2l_size |
| 0x30 | u32 | max_msg |
| 0x34 | u32 | feature_bits lo |
| 0x38 | u32 | feature_bits hi |
| 0x3C | char[32] | build_tag, NUL-padded (little side v4 sends `"TCRNG001"`) |

Order is off-then-size, rings in the order bulk → prio → r2l. Total 0x5C = **92** bytes; both
sides `static_assert` it.

**TIME_SYNC ping-pong (0x0004 / 0x0005).** Linux drives it. Field names are disambiguated per
amendment 8 — the REQ carries *Linux's* clock, the RESP carries *the little core's* ticks, and
nothing is echoed between them:

* Linux sends on **R2L**, doorbell:
  `TIME_SYNC_REQ { u32 token, u32 mono_ns_lo, u32 mono_ns_hi }` — 12 bytes,
  `mono_ns` = Linux `CLOCK_MONOTONIC_RAW` at transmit. The payload never reads or echoes it;
  it exists so a captured transcript is self-describing.
* Little core answers **first thing in the inbound service pass**, before draining anything
  else, on **L2R_PRIO**, doorbell:
  `TIME_SYNC_RESP { u32 token, u32 rx_ticks_lo, u32 rx_ticks_hi, u32 tx_ticks_lo, u32 tx_ticks_hi }`
  — 20 bytes. `rx_ticks` = little-core `mtime` when the REQ was received; `tx_ticks` = `mtime`
  immediately before the RESP's head publish. **Amendment 22:** that pass is a **poll**, not
  an ISR — the little core cannot take a mailbox interrupt on this silicon — so `rx_ticks` is
  stamped at the top of the tick that observes the request, and the REQ is answered **in the
  same tick it is seen**. The ordering guarantee is unchanged; only the thread is. Expect an
  RTT of **1–2 ms**, dominated by the two poll intervals. This is not a regression: v11
  measured **0.79 ms** on silicon with exactly this drain, because its ISR never fired.
* Linux stamps `mono_ns_rx` on receipt, computes `rtt` **from its own pair**
  (`mono_ns_rx - mono_ns_tx`), and pairs `mono ≈ mono_ns_tx + rtt/2` with
  `ticks ≈ (rx_ticks + tx_ticks)/2`.

Every 64-bit value in every message is the same LE `u32` lo/hi pair as in the window
(amendment 9); either access width reads the same bytes.

Cadence: a burst of 16 every 10 s, keep the **minimum-RTT** sample from each burst,
least-squares fit `mono_ns = a·ticks + b` over the last ~64 kept samples. This gives both
offset and **rate**.

**Fit the rate; do not hardcode 27 000 000.** The spike's six 10 s windows gave
26.979–27.015 MHz. Whether that spread is crystal error or the spike's own Linux-side
windowing, taking the nominal value on faith risks ~0.7 ‰ ≈ **0.7 ms of drift per second**
— which would destroy the very timestamps workload (a) exists to produce. The fitted `a`
also absorbs any real crystal offset for free.

**CLOCK_MONOTONIC_RAW for the fit** (unslewed), then record the raw→REALTIME offset once
per spool file. Realtime never enters the IPC.

**Open item:** does CLINT `mtime` keep counting across a little-core reset pulse? It
should — the CLINT is not in the core's reset domain — which would make `mtime` a
continuous timebase across payload restarts and considerably simplify resync. Being
answered by spike v3's `mtime_at_boot` probe (worth one line in the next payload's boot
log: `mtime` at entry vs `boot_count`).

## 9. Lifecycle & resync

At little-core boot the payload is the only thing running, which makes the ownership
handshake deterministic rather than racy:

* **At payload init the payload owns all six indices** (head+tail of all three rings) and
  zeroes them, *then* writes descriptors, *then* magic/version/feature bits, *then* bumps
  `boot_count`, *then* sets `flags.bit0`, `fence w,w`, then HELLO + doorbell.
  `flags.bit0` is the publication barrier for everything before it.
  **Amendment 23:** before setting `flags.bit0` the producer MUST self-check its own
  ring descriptors (read back buf_off/size/head/tail through the same window mapping
  it will produce through; verify sizes are powers of two inside the window and a
  test head-readback round-trips). Any failure -> FAULT (type 0x0007 + header fault
  slots + park), never a silent no-op. Rationale: a quiet-on-failure bounds check in
  the producer's own push path (correct for PEER-described windows) otherwise makes a
  broken producer descriptor invisible - observed once on first attach (both L2R
  heads frozen while blocks/heartbeat lived), not reproduced in 3 cycles; tripwires
  (per-pass ring-identity publish + post-publish head readback) stay in place.
* **Linux must treat the window as invalid** until `magic` and `version` match,
  `flags.bit0` is set, and `boot_count` reads the same value twice. Only then does it bump
  `session_count`, set `flags.bit1`, and start producing on R2L.
* **Every index is owned by exactly one side, and an owner never force-writes an index it
  does not own** (amendment 11). R2L's `head` is Linux's; after the payload's init has zeroed
  all six it will read 0, and Linux simply **continues from the published value** rather than
  writing 0 itself. If Linux attaches and finds a non-zero R2L `head`, that is not an error to
  paper over — it means it is re-attaching to a session the payload did not restart — so it
  logs it loudly and continues from that value.
* After that point the four "not mine" indices are strictly read-only to each side.

This removes any "reset tail to the peer's head" step entirely: after a restart every
index is 0, which is the only state both sides can agree on without a handshake.

**R2L overflow is a hard fault**, not a dropped message — Linux must never enqueue a
command it cannot see land. The Linux side blocks-with-timeout on a full R2L and surfaces
it, never silently drops.

**Liveness and fault reporting:**
* `little_heartbeat` (§2), incremented by the payload's main loop at ≥10 Hz, lets Linux
  distinguish "no samples because idle" from "payload wedged" without a ring message.
* Fault path: on a trap, the payload writes `trap_count`, `mcause`, `mepc`, `mtval` into
  the fixed header slots (§2), sets a `flags` bit, emits type 0x0007 FAULT on L2R_PRIO if
  it still can, and parks. Silence is the worst diagnostic; the spike already counts
  traps, so this is nearly free.

**Bus emulation lives entirely on the little core.** The ≤1 ms turnaround for legacy
instrument bus emulation is instrument-facing, and Linux cannot be in that path: the
measured Linux echo was 0.47–2.1 ms by itself, before any scheduling. So the response
logic — a frame/response table or a small programmable rule set — is uploaded once via
`BUS_CFG` (0x0202) and executed by the payload's ISR; Linux only ever sees the transcript
(`BUS_RX` 0x0201) and pushes new configuration. Anything the table cannot answer gets a
NAK or a deliberate timeout rather than a round-trip.

## 10. Open items

* ~~Which PLIC source the outbound doorbell raises~~ RESOLVED on silicon (amendment 18):
  **111**, dev2 `M2R`, with 200/200 IRQs and 0 spurious. The little core's own inbound source
  is **110** (dev1 `M2R`) and remains **predicted, pending one confirming run**: `TCRNG004`
  enables 109, 110 and 112 in its own context — deliberately **not** 111, which is Linux's —
  and reports which one fires (`ipc_plic_src_count[]`, `ipc_plic_first_src` in the debug
  header). Exactly one of them should be nonzero, and it should be 110.
  **`TCRNG004`'s run answered "none" — and that was the payload's own fault, not the
  hardware's** (amendment 20): its main-loop poll drained the level before any claim could
  land, so no external trap was ever taken. `TCRNG005` makes the ISR the counter's sole owner
  and splits `ipc_db_rx_isr` / `ipc_db_rx_poll` so the next run answers this for good: a
  healthy result is `ipc_plic_src_count[110] > 0`, `ipc_db_rx_poll == 0`, and
  `ipc_db_rx_isr == ipc_doorbell_rx`.
  **CLOSED, 2026-08-24 (amendment 22): the answer is "none", and it is the hardware after
  all.** v8's ISR ownership, v9's chain telemetry, v10's 45 µs mask and v11's all-sources
  claim window each removed one software explanation, and the last of them removed the last:
  `M2R` interrupt outputs route to the big-core PLIC plane only, so no source in 0..255 is
  claimable from the little core. Expect `ipc_plic_src_count[110] == 0`,
  `ipc_db_rx_isr == 0` and `ipc_db_rx_poll == ipc_doorbell_rx` **forever**. `TCRNG009` (v12)
  removes the ISR, the PLIC writes and the fallback gate, and polls unconditionally.
* ~~Whether the **producer** must write INTEN on the half it produces into~~ RESOLVED on
  silicon (amendment 19): **no — INTEN belongs to the consumer.** A half with `INTEN = 0`
  counts but never asserts, so the enable is only meaningful on the half you listen to.
  `TCRNG004` writes INTEN on dev1 `M2R` only and publishes `ipc_produce_inten = 0` to say so.
  The vendor drivers' both-halves write is an artefact of each end consuming one half and
  producing into the other half of the same device.
* Whether the little core can be woken by an `R2M` half **at all**, under any PLIC context
  configuration, is now believed to be **no** (amendment 18: no `R2M` half has an output).
  Nothing depends on it — both live directions use `M2R` — but if a future need arises for a
  third channel, the answer is one more `M2R` device (dev0 → 109 or dev3 → 112), not the
  other half of an existing one.
* The Linux side may switch its inbound to dev0 `M2R` / PLIC **109** via an `insmod`
  parameter. We default to dev2 / 111 to keep 109 clear of spike-era tooling, which still
  rings device 0 and would otherwise be indistinguishable from a real doorbell.
* ~~INTSET/INTCLR encoding~~ RESOLVED, final: **LINE NUMBER 0..15, and `0` is valid.** Both
  sides now write `0x0` = line 0 — the line INTEN's per-line mask enables and the line both
  vendor ends use. §7 amendment 6 rewritten one last time; see amendments 16 and 17. The
  earlier "keep writing `0x1` = line 1" resolution was the bug, not the fix.
* ~~2×u32 rule~~ RESOLVED run 3: 64-bit window access permitted (see §5); CLINT stays 32-bit.
* ~~mtime across reset~~ RESOLVED run 3: mtime_at_boot = 0x1EBEF75E8C at boot_count=4 —
  CLINT survives the little-core reset pulse; continuous timebase across payload restarts.
* Concrete xelixir type IDs within 0x0100–0x03FF (§6) to be published by xelixir before
  implementation.

---

## Amendments (2026-08-23)

Amendments 1–12 were raised by the Linux-side phase-1 implementation review
(`crates/dno2_agent/src/tc_ipc.rs`) and by the little-side v4 implementation
(`payload_ring.c`, tag `TCRNG001`) hitting the same sentences from the other direction.
**Amendments 13–15 are hardware findings from the phase-2 kernel-driver run** and are the
important ones: 13 re-maps the doorbell direction in both directions. **Amendments 20–21 (2026-08-24) come from the phase-2
IRQ-attached run**: 20 pins the mailbox PLIC trigger type as **LEVEL** and spells out what
that costs a consumer that polls and takes the interrupt at the same time; 21 is the
protocol-relevant consequence — the dry-claim guard must exempt the source a core owns.
**Amendments 16–17
(2026-08-24) are source findings** from the vendor Linux/RT-Smart `ipcm` driver, the NuttX
K230 IPI driver and `k230.dtsi` (RESEARCH.md, "Mailbox→PLIC link"); 16 is the root cause of
"the counters move but the PLIC never fires", and 17 retracts half of 14. **Amendments
18–19 (2026-08-24) are hardware findings** from the Linux team's follow-up run on the board
(RESEARCH.md, "Mailbox: only M2R halves interrupt"); 18 supersedes amendment 13's
*directional* reading of the halves and moves the outbound doorbell to dev2 `M2R`, and 19
settles who owns `INTEN`. **All nineteen are folded into §1–§10 above and are normative;**
they are listed here so a reader of an older copy can diff. The verbatim appendix below is
history and is deliberately not updated.

**Two independent faults, and that is the whole post-mortem of v5 and v6.** The outbound
doorbell was broken twice over: the wrong **line** (amendment 16, fixed in v6 and since
*confirmed correct* on silicon by the Linux team's line fix on the outbound counter path)
and the wrong **half** (amendment 18, fixed in v7). Fixing either alone could not produce an
interrupt, which is why v6 changed a constant, was right to, and still saw nothing.

| # | Was | Is now | §
|---|---|---|---|
| 1 | little acks incoming doorbells at `0x9110403C` | `0x9110403C` is dev1 `R2M_INTEN`; the ack is **`0x91104044`**. Half layout spelled out: INTEN/INTSET/INTCLR/INTSTS/INTERR at +0x00/04/08/0C/10 within a half, R2M half at dev_base+0x14, device stride 0x28 | §7 |
| 2 | HELLO given as a prose field list | byte-exact 92-byte table, off-then-size, bulk → prio → r2l, `static_assert`ed on both sides | §8 |
| 3 | INTEN ownership unstated | the **payload** writes its own dev1 `R2M_INTEN` (and dev0 `M2R_INTEN`); Linux writes no INTEN. Without it every doorbell is silently dropped | §7 |
| 4 | header table double-booked 0x30 (mcause 2×u32 at 0x2C *and* mepc at 0x30) | descriptor offsets moved to 0x28/0x2C/0x30, fault block to 0x34..0x4F, no overlaps, all lo/hi pairs intact. `version` stays 2 — nothing shipped against the broken table | §2 |
| 5 | "fault bit" unnumbered | flags **bit2** = fault (bit0 little up, bit1 Linux up) | §2 |
| 6 | INTSET/INTCLR value unspecified | **FINAL (see 16): the value is a LINE NUMBER 0..15; `0` is valid; both sides write `0x0` = LINE 0.** The intermediate "both sides write `0x1` = line 1" reading is withdrawn | §7 |
| 7 | INTSTS treated as a flag | it is a **2-bit-per-line counter**; a polling consumer clears exactly as many times as it counted | §7 |
| 8 | TIME_SYNC field names ambiguous about whose clock is whose | REQ = `{token, mono_ns_lo, mono_ns_hi}` (Linux `CLOCK_MONOTONIC_RAW`); RESP = `{token, rx_ticks_lo/hi, tx_ticks_lo/hi}` (little-core `mtime`). Linux computes `rtt` from its own pair | §8 |
| 9 | 2×u32 rule stated for the window only | it holds for **message payloads** too; either access width is fine, the bytes are identical | §5, §8 |
| 10 | §5 block snippet said "never a 64-bit store" | stale — contradicted by the run-3 amendment in the same section; removed | §5 |
| 11 | "start producing on R2L from head = 0" | Linux **continues from the published head** and never force-writes an index it does not own; a non-zero head on attach is logged loudly, not overwritten | §9 |
| 12 | fullness rule `>= 8 + len_padded + (wrap ? 8 : 0)` | `>= skip_bytes + 8 + len_padded`, `skip_bytes = wrap ? remaining : 0`. The draft undercounted every SKIP with `len > 0`, i.e. exactly the case the rule exists for | §4 |
| 13 | little → Linux = dev0 `M2R_INTSET 0x91104004`; Linux → little = dev1 `R2M_INTSET 0x91104040` | **both directions were backwards.** The M2R/R2M half selects **which core is interrupted**, not who writes: M2R interrupts the little core, R2M interrupts Linux. little → Linux = dev0 **R2M** (`INTEN 0x91104014`, INTSET **`0x91104018`**, Linux acks INTCLR **`0x9110401C`**, INTSTS `0x91104020`, INTERR `0x91104024`); Linux → little = dev1 **M2R** (`INTEN 0x91104028`, INTSET **`0x9110402C`**, little acks INTCLR **`0x91104030`**, INTSTS `0x91104034`, INTERR `0x91104038`). The abandoned halves are read-only stray probes. **The outbound half here is superseded by amendment 18** (dev2 `M2R`); the inbound half and the read-only-probe discipline stand | §7, §10 |
| 14 | INTEN written as `(1<<16) \| (1<<1) \| (1<<line)` — "device IRQ, counter reset, line" | **bit 1 is a counter RESET** — measured, and it stands: `0x00010003` zeroes INTSTS permanently while rings keep arriving, `0x00010001` restores counting; the two-write init is a **reset-then-enable** idiom. Its further claim that "there is no per-line enable at all" is **RETRACTED by 17** | §7 |
| 16 | doorbell rang value `0x1`; "the counters move but no PLIC source ever fires" was an open mystery, and 109–112 were suspected "not connected on this part" | **ROOT CAUSE.** `0x1` is **line 1** under the line-number encoding, and line 1's enable (INTEN bit 17) is set by nobody — so its INTSTS counter moved while the device's interrupt output stayed dead. Both sides now ring **line 0, value `0x0`**. Also settled: the **PLIC source is per DEVICE**, `109 + devn` (dev0 → 109 for Linux, dev1 → 110 for the little core), and the DT carries raw source numbers with no trigger-type cell — **but see amendment 18: only the `M2R` half of a device drives that source, and the listener is decided by PLIC enables, so the parenthetical "dev0 → 109 for Linux" no longer holds.** Evidence: RESEARCH.md "Mailbox→PLIC link" §A–§D (NuttX `k230_ipi.{c,h}`, `k230_rptun.c`; vendor `ipcm_platform.h`, `platform_riscv_linux.c`, `platform_riscv_rtsmart.c`, `k230.dtsi:217-224`) | §7, §10 |
| 17 | amendment 14: "there is no per-line enable bit at all — bit 16 is the device IRQ enable and that is the whole of it" | **RETRACTED.** `INTEN` bits **31..16 are a per-line enable mask** (bit `16+L` enables line `L`), bit **1** resets the counters (14's measured half, unchanged), bit **0** is the **device** interrupt enable — the gate onto `109+devn`. Bit 16 is line 0's enable, not a "raw enable"; the vendor macro names are what misled 14. The written values `0x00010003` / `0x00010001` are byte-identical either way. Evidence: NuttX `k230_ipi.h:53-70`, `k230_ipi.c:127-129,169`; RESEARCH.md §B | §7 |
| 18 | amendment 13: "the M2R/R2M half selects **which core is interrupted**"; little → Linux = dev0 **R2M** `INTSET 0x91104018` | **SUPERSEDED, and it was the second of two faults.** Only **`M2R` halves have a PLIC output at all**; `R2M` halves are poll-only counters. Measured: dev0 `R2M` with line 0 enabled and its counter moving pended **nothing in sources 0..255 for either core**. The halves are therefore *not* per-interrupted-core — there is one interrupting half per device, at `109 + devn`, claimed by **whichever core enabled that source in its own PLIC context**. little → Linux moves to dev **2** `M2R`: INTSET **`0x91104054`** (value `0x0`), Linux acks INTCLR **`0x91104058`**, INTSTS `0x9110405C`, INTERR `0x91104060`, INTEN `0x91104050` (Linux's, see 19), **PLIC 111**. Linux → little is unchanged on dev1 `M2R` / PLIC 110. The little side must **not** enable 111 in its own context. Proof run: 200 INTSETs = 200 IRQs = 200 acks, 0 spurious; doorbell → userspace wake median 55.4 µs | §7, §10 |
| 19 | amendment 3: the payload writes INTEN on **both** the half it consumes and the half it produces into; Linux writes no INTEN | **`INTEN` belongs to the CONSUMER.** A half whose own INTEN is `0` still **counts** in INTSTS but never pulls the device's interrupt output. So each side writes INTEN on exactly the half it *listens* to and nowhere else: the payload on dev1 `M2R` `0x91104028`, **Linux** on dev2 `M2R` `0x91104050` (`0x00010003` then `0x00010001`, before requesting IRQ 111). The v5/v6 produce-half mirror (dev0 `R2M_INTEN 0x91104014`) is withdrawn — the vendor drivers only look symmetric because each end consumes one half and produces into the other half *of the same device*. Also: **`INTERR` is per line too**, bit `16+n` = line *n*, still with no write-clear | §7 |
| 15 | "INTERR must stay 0" read as a live under-run flag | INTERR has **no write-clear** (`0x2` / `0xFFFFFFFF` / `0x0` all no-ops), survives `rmmod`, and a reboot clears dev0's but not dev1 `R2M`'s. It is **diagnostic-only**; the criterion is evaluable only **from a clean boot** on an amendment-13 build | §7 |
| 20 | the DT cells carry "raw source numbers with no trigger-type cell" (amendment 16), with the trigger type left unstated | **The mailbox PLIC line is LEVEL.** It is asserted exactly while an enabled line's counter is non-zero, and it deasserts when the counter reaches zero — so anything that drains the counter before the claim *retracts* the pending request. DT nodes pass a raw `4` and that is correct. Edge "works" but **doubles** the interrupt count: each real doorbell arrives twice, the second returning `IRQ_NONE`, which is the exact fingerprint of an edge misconfiguration. Measured phase-2, IRQ-attached on PLIC 111: **72 293 interrupts, 0 spurious, acks == interrupts**, doorbell → consume median **48 µs** (min 5, p90 89, max 5.06 ms), `INTERR` `0x0` on both working halves from a clean boot. Consequence for the producer side of a *consumer*: a poller that drains INTSTS concurrently with an enabled ISR will silently starve the ISR of claims — see 21 | §7 |
| 21 | the little core's "unproductive claim" guard masks **any** IPI source that claims 16 times in a row without draining a doorbell (v5..v7) | **The source a core OWNS is exempt.** The guard exists for a half we cannot ack, stuck at level, which would spin the claim loop; on our own inbound source a dry claim is a **race**, not a stuck level — with a LEVEL trigger (20) anything that drains the counter first leaves the in-flight claim with nothing to do. Masking it clears the PLIC enable bit and is permanent and silent. v8 (`TCRNG005`) exempts source **110** and counts the exempted claims in `ipc_plic_guard_exempt`; the guard still covers 109 and 112. Protocol-relevant because it is what makes an ISR-owned doorbell safe to run alongside a fallback poller at all | §7 |
| 22 | amendments 18–21 and §7/§8 assume the little core *will* take its inbound doorbell as a PLIC interrupt once the software is right (v8's ISR ownership, v10's 45 µs mask, v11's all-sources claim window were all attempts to make that happen) | **CLOSING AMENDMENT. It never can.** `M2R` interrupt outputs route to the **big-core PLIC plane only**; `R2M` halves route **nowhere**. The little core cannot receive a mailbox interrupt on this silicon (K230). Evidence: v11 run 2026-08-24 — dual-base probe `mismatch = 0` (one PLIC, one numbering); a 500 ms window with **all 255 sources enabled**, 220 priorities raised and the drain suspended took **0 claims and 0 external traps**; source 110's pending bit was never seen set in **5096** samples while Linux read the same physical word as `0x00044000` and trapped on hwirq **110/111/112**. **Little-core inbound is henceforth POLL-AS-TRANSPORT by design**: dev1 `M2R` INTSTS drained unconditionally every ~1 ms tick, worst case ≤ ~1.5 ms; TIME_SYNC_REQ answered in the same tick it is seen (RTT 1–2 ms; v11 measured 0.79 ms with the identical drain). **Linux inbound is unchanged: IRQ on PLIC 111, ~50 µs.** The outbound doorbell, the INTEN discipline and the whole peer-visible register map are untouched — `ipc_map_rev` stays **15**, so no peer rebuild is required. A conforming little-side build programs **no** PLIC register at all | §7, §8, §10 |
| 23 | a producer-side descriptor fault can be silently absorbed: push's bounds check no-ops quietly (correct for peer-described windows), so both L2R heads can freeze while heartbeat lives — seen once on first scaffold attach, unreproduced in 3 cycles | producer MUST self-check its own descriptors (readback + head round-trip) before setting `flags.bit0`; failure = FAULT + park, never silent. Tripwires normative: per-pass ring-identity publish and post-publish head readback | §9 |

**Evidence for amendment 13** (phase-2 kernel driver, on the board): driving dev0 `M2R_INTSET`
at **113 rings/s** with `M2R_INTSTS` reading `0x0C`, **no PLIC source in 0..223 ever pended for
Linux** — the M2R half does not reach the big cluster at all. And spike v3's celebrated
"PLIC source 109" was the little core hearing **its own** dev0 `M2R` write: a self-interrupt,
not an answer from Linux. Amendment 18 keeps both observations and rejects only the
*explanation*: dev0 `M2R` did not fail to reach Linux because it is "the little core's
half", but because Linux had not enabled source 109 in its own PLIC context while the little
core had.

**Evidence for amendments 18 and 19** (same driver, follow-up run, 2026-08-24): dev0 `R2M`
with line 0 enabled and its INTSTS counter provably advancing pended **nothing in sources
0..255** for either core — no `R2M` half has an interrupt output. Switching to dev2 `M2R`
with line 0 and value 0 gave **200 INTSETs = 200 IRQs = 200 acks, 0 spurious** on PLIC
source **111**, with doorbell → userspace wake latency min 50.1 / median 55.4 / p90 77.0 /
max 129.6 µs. And a half left with `INTEN = 0` counted normally while asserting nothing,
which is amendment 19. See RESEARCH.md, "Mailbox: only M2R halves interrupt (2026-08-24,
silicon)".

Amendments 1–3, **13**, **16**, **18** and **19** are **interop-critical**: a build predating
them cannot talk to one implementing them. 13 is a silent, symmetric deafness — both sides
ring into halves the other never reads. 16 is subtler and nastier: the transport still
works, because the polling path does not care which line was rung, but the interrupt path is
dead and a peer on the old constant rings a line this build's INTEN does not enable. 18 has
the same shape as 16 — the ring still counts, nobody is ever woken — and 19 is its mirror
image: enable the wrong half and the doorbell you *do* ring correctly still asserts nothing.
4 and 5 change the header layout. 6–9 pin down encodings that were implementable two ways.
10–12 are corrections to text that was self-contradictory or wrong. 14, 15 and 17 correct
what two mailbox registers actually do.

Amendment **22** closes the mailbox→PLIC investigation. It is **not** interop-critical — it
changes no register, no value and no wire format, only which thread on the little core reads
the doorbell — but it is **design-critical**: it forecloses any inbound-latency budget below
about 1.5 ms on the little side, and any future work that assumed a little-core mailbox ISR
has to be re-planned around the poll. RESEARCH.md marks the question **RESOLVED**.

Implementation status: the little side implements all nineteen as of `TCRNG004`
(`firmware/boards/k230-canmv/little-core-rt/spike/payload_ring.c`, `tc_ipc.h`), with a
compile-time assertion for every offset and size in the tables above — including
`TCIP_D2_M2R_INTSET == 0x91104054`, `TCIP_IPI_VAL == 0x0`, `TCIP_INTEN_STEADY ==
0x00010001`, `TCIP_INTEN_RESET == 0x00010003` and `TCIP_IPI_SRC_LINUX == 111` — and
publishes the map revision it is running (`ipc_map_rev = 15`) plus the three live doorbell
addresses and its INTEN values in the debug header at `0x3E8`..`0x3FC`, so a mismatched pair
is diagnosable without a rebuild. `ipc_produce_inten` now reads **0**, which is the
amendment-19 statement "we wrote no INTEN on the half we produce into" rather than a
missing value. The dev0 `R2M` half retired by amendment 18 is watched read-only through a
new debug-header pair at `0x400`/`0x404` (`ipc_stray_d0_r2m`), which is why the payload's
`version` field moves 5 → 6. The Linux-side tool (`spike/little_core.py`, v7) rings dev1
`M2R`, **consumes** dev2 `M2R` the way the driver does — it writes `INTEN 0x91104050` before
listening and acks `INTCLR 0x91104058` once per doorbell — and decodes the published INTEN
into its per-line mask, counter-reset and device-enable bits.

---

## Appendix: xelixir review of v1 (2026-08-23) — all items integrated above

Reviewed against `RESEARCH.md`, `dno2_agent/BUILD_K230.md` §10 (on-silicon spike, 2026-08-23)
and our intake path (`crates/dno2_agent/src/intake.rs`, `board_k230.rs`). Verdict: the shape
is right — two NC SPSC rings, fence → doorbell, INTCLR-once, magic/version. Sign-off below is
per §7 item, plus corrections found while checking §1–§6.

Our intended consumers, so the sizing arguments below have a subject:

| # | Workload | Volume | Latency requirement |
|---|---|---|---|
| a | Timestamped sensor streams → xlt intake spool | 1–8 ch × ≤50 kS/s × 2–4 B, worst case **800 KB/s** | none (throughput) |
| b | Legacy instrument bus emulation (RS-232/TTL, command/response) | ~KB/s | **≤1 ms turnaround** |
| c | GPIO edge/timestamp events | bursty, ≤10 k events/s | ms |
| d | Camera sync triggers | ≤1 kHz | ms, but exact timestamps |

---

### 1. Ring sizes — **CHANGE** (bigger, and three rings, not two)

**The math.** 8 ch × 50 kS/s × 2 B = 819 200 B/s.

| L2R size | buffering at 800 KB/s | at typical 80 KB/s (4 ch × 10 kS/s) |
|---|---|---|
| 256 KiB (draft) | **0.32 s** | 3.3 s |
| 1 MiB | 1.3 s | 13 s |
| **4 MiB (proposed)** | **5.2 s** | 52 s |

0.32 s is not enough, and the 100 ms keepalive is not the reason. The keepalive bounds
*notification* latency, not *drain* latency. The drain is a userspace Rust thread on a
Buildroot 6.6 kernel with no PREEMPT_RT, sharing the one Linux core with the WiFi dongle,
the SD writeback and our own poll/TLS work — a few hundred ms of non-scheduling is ordinary,
and 300 ms of it costs data with drop-new. 4 MiB buys the head-room to make an overflow an
incident report rather than a routine event. It costs nothing: the carve-out is 128 MiB and
§2.3's "15 MiB spare" is doing nothing.

**CHANGE — window and layout.** Move IPC to the spare region so the spike debug area at
`0x7FF00000` survives untouched, as §1 intends:

| phys | size | contents |
|---|---|---|
| 0x7F00_0000 | 4 KiB | IPC header + 3 ring descriptors |
| 0x7F01_0000 | 64 KiB | **R2L** data (Linux → little: commands, bus TX) |
| 0x7F02_0000 | 64 KiB | **L2R_PRIO** data (little → Linux: bus RX, GPIO, triggers, log, faults) |
| 0x7F04_0000 | 4 MiB | **L2R_BULK** data (little → Linux: sample blocks) |
| 0x7F44_0000 | ~12 MiB | reserved (future bulk/DMA) |
| 0x7FF0_0000 | 1 MiB | spike debug area — unchanged, keeps its own magic |

**ADD — a third ring is the point, not the size.** Workload (b) wants ≤1 ms and workload (a)
wants doorbell coalescing. Those are contradictory in one ring: coalesce the bulk stream at a
32 KiB watermark and a bus-response frame queued behind it waits up to 40 ms. Split them:
`L2R_BULK` coalesces (watermark or block-complete), `L2R_PRIO` rings the doorbell on every
message. The consumer **always drains PRIO to empty before touching BULK**. One IPI line still
suffices (see §3 below) — the priority is a consumer-side rule, not a hardware one.

**ADD — block-framing rule (accepted as proposed, specified concretely).** No per-sample
headers. One IPC message = one block:

```
msg header:  u16 len | u16 type | u32 seq            (8 B, as §4)
block header (24 B):
    u32 t0_lo, u32 t0_hi     // CLINT mtime tick of sample 0  (see §4 — never a 64-bit store)
    u32 period_ticks         // mtime ticks between consecutive samples of one channel
    u32 n_samples            // per channel
    u8  n_ch                 // 1..8, channels interleaved
    u8  fmt                  // 0=u16le 1=i16le 2=u32le 3=i32le 4=f32le
    u16 ch_map               // bit i = logical channel i present, LSB first in the interleave
    u32 seq_block            // block counter for this stream, monotonic, never reset
payload:     n_samples × n_ch × sizeof(fmt), interleaved sample-major
```

Sizing rule for the producer: **target 4 KiB of payload per block, flush early after 10 ms**
so a slow channel is not stuck behind a size threshold. At 800 KB/s that is 200 blocks/s →
200 doorbells/s worst case, and 32 B of header per 4096 B payload = **0.78 % overhead**.
GPIO events (c) use the same block discipline: type 0x0300, records of
`{u32 delta_ticks, u8 pin, u8 level, u16 pad}` against the block's `t0`, with debounce and a
per-pin rate cap applied **on the little core** — an un-capped bouncing pin must not be able to
saturate the ring.

**CHANGE — `len` cap.** `0 < len <= 4096` is too small for a 4 KiB block plus its 24 B block
header. Raise the ceiling to **16 KiB**, and publish the real limit as `max_msg` fields in the
header (§2) rather than hardcoding it on either side. `u16 len` covers up to 65535, so the
field does not change.

**CHANGE — R2L stays 64 KiB.** Agreed it is command-only. But it now also carries bus-emulation
TX frames, so state the rule: an R2L overflow is a **hard fault**, not a dropped message — Linux
must never enqueue a command it cannot see land. Our side will block-with-timeout on a full R2L
and surface it, not silently bump `dropped_msgs`.

**xelixir-side note you should know:** `intake.rs` today spools JSON lines verbatim, one file per
device, and that path stays for the WiFi instruments. The TC sample stream will **not** go
through it — 800 KB/s of JSON is not a thing, and the SD card cannot absorb 800 KB/s of anything
for long. The agent will write blocks to a binary sibling spool and put only the summary
(`dev`, `hz`, `frames`, `gaps`, `last_data`) into the poll body registry, exactly as an instrument
appears today. Default mode is decimated/summary; full-rate recording is opt-in per session.

---

### 2. Type-ID split — **ACCEPT, with reserved ranges added**

Type space is **global across all rings and both directions** (a type ID means one thing
everywhere), which is what makes a shared decoder possible.

| range | owner | contents |
|---|---|---|
| 0x0000 | shared | NOP / keepalive |
| **0x0001–0x000F** | **shared control** | 0x0001 HELLO, 0x0002 HELLO_ACK, 0x0003 LOG_TEXT, 0x0004 TIME_SYNC_REQ, 0x0005 TIME_SYNC_RESP, 0x0006 STATS, 0x0007 FAULT |
| 0x0010–0x00FF | **TC** | sensor / telemetry streams (little → Linux) |
| 0x0100–0x01FF | **xelixir** | xlt commands (Linux → little) |
| **0x0200–0x02FF** | **xelixir** | bus emulation: 0x0200 BUS_TX (L→l), 0x0201 BUS_RX (l→L), 0x0202 BUS_CFG, 0x0203 BUS_ERR |
| **0x0300–0x03FF** | **xelixir numbers, TC implements** | 0x0300 GPIO_EDGE block, 0x0301 TRIG_FIRED, 0x0302 CAM_SYNC |
| **0x0400–0x04FF** | reserved | future bulk/DMA descriptors |
| 0x0500–0xFEFF | reserved | must be dropped-with-count, never treated as an error |
| 0xFF00–0xFFFE | reserved | — |
| 0xFFFF | shared | SKIP |

**ADD — forward-compat rule:** an unknown type is *skipped by `len`* and counted, never fatal.
That is what lets either side add a stream without a version bump; feature bits then only need to
gate things that change *existing* framing.

---

### 3. Kernel driver ownership — **ACCEPT: xelixir writes it**

Phase 2 driver, our task, scope deliberately minimal:

* misc device `/dev/tc_ipc`
* `request_irq()` on the mailbox PLIC line; ISR does **INTCLR once**, `wake_up()`, returns
* `poll`/`epoll` readiness so the Rust agent blocks instead of spinning
* `mmap()` of the NC window straight to userspace (`pgprot_noncached`, `VM_IO | VM_PFNMAP`) so
  the agent gets **zero-copy** ring access
* one `write()`/ioctl that pokes INTSET for notify

The driver understands **nothing** about rings, framing or types. All ring logic lives in the
agent, identical in phase 1 and phase 2 — which is the whole reason the prototype is worth
building.

**Phase 1 = `/dev/mem` prototype inside the agent** (`crates/dno2_agent/src/tc_ipc.rs`,
feature-gated with `k230`): `O_SYNC` mmap of the window and of the mailbox page, SPSC reader and
writer, a polling thread at the 100 ms keepalive cadence. Proven viable — the spike drove exactly
this path (`CONFIG_STRICT_DEVMEM` unset, `little_core.py`), with the one gotcha that
`mmap.flush()` is `EINVAL` on a `VM_IO` mapping and is unnecessary anyway.

**Fences — the answer to your question in §3, and it is not "SeqCst is enough".**

Three separate claims, because they get conflated:

1. **No cache maintenance is ever required.** Both sides map the window non-cacheable
   (Linux `pgprot_noncached` via `O_SYNC` / `ioremap_wc`; little core `MHCR` D-cache off, or
   MAEE/Svpbmt NC PTEs later). No `cbo.*`, no `dcache.cva`, ever. Spike `MHCR = 0x11FD` with
   `trap_count = 0` and no torn or stale field over an `O_SYNC` mapping confirms it end to end.
2. **For ring-payload → head ordering, `fence w,w` suffices** and that is exactly what
   `core::sync::atomic::fence` emits on RISC-V (`fence rw,rw` for `SeqCst`). So on the
   *instruction* level `fence(SeqCst)` is adequate here. What is *not* adequate is relying on
   Rust's abstract machine: the peer is another agent writing memory outside the Rust model,
   through a mapping the model knows nothing about. **Use raw pointers with
   `read_volatile`/`write_volatile` for every descriptor and ring access, plus explicit
   `core::arch::asm!("fence w, w")` / `("fence r, r")`.** Do not use `AtomicU32` on the window:
   the ordering it promises is about Rust threads, and it invites the optimiser to assume things
   about a location the compiler believes nothing else writes.
3. **Before the doorbell you need a different fence.** The ring lives in NC *memory*; the
   doorbell is an MMIO store to `0x91104000`, an *I/O* region. RISC-V orders those with separate
   predecessor/successor bits, so `fence rw,rw` does **not** order a memory write before an I/O
   write. Emit **`fence iorw, iorw`** before every INTSET. It happens ≤ a few hundred times a
   second; the cost is irrelevant and the ambiguity is not worth carrying.

**CHANGE — use one IPI *device* per direction.** Draft §5 puts both directions on device 0.
There are 4 devices on 4 PLIC sources (109–112) and we need one. Assign:

* little → Linux: **device 0**, `M2R_INTSET 0x91104004`, Linux acks `M2R_INTCLR 0x91104008`
* Linux → little: **device 1**, `R2M_INTSET 0x91104018 + 0x28 = 0x91104040`, little acks
  `R2M_INTCLR 0x9110403C`

Reason: a PLIC source has one gateway, and we have not proven that a device's two directions
present as distinguishable interrupts to two different harts rather than aliasing onto the one
source. The vendor's stack works with both directions on device 0, so it probably is fine — but
"probably" costs a week when it is not, and separating them costs one constant. **This also
answers your open item 4:** expect the L2R doorbell to arrive on Linux as **PLIC source 109**,
claimed in Linux's own context (S-mode context 1), while the little core keeps 110 for R2M in
its context 0. Per-hart enables were proven independent in the spike (the payload claimed and
masked Linux's sources 133 and 144 for 3 s with zero effect on Linux), so both cores enabling
their own source is safe. Confirm the number in run 3 by watching `/proc/interrupts` — but do
not block the phase-1 prototype on it, since polling already works at 0.47–2.1 ms.

---

### 4. Time sync — **ADD, and it is more load-bearing than the draft assumes**

**The constraint the draft does not state: Linux cannot read `mtime` at all.** `mmap`ing
`0x0F0400BFF8` from userspace takes a load access fault (`cause: 5`, OpenSBI PMP) — BUILD_K230
§10. The little core in M-mode is the only agent that can see the CLINT. So this is not "both
sides read mtime and compare"; it is a **one-sided clock that Linux must estimate**.

**ADD — little-core mtime read (mandatory form).** A single 64-bit `ld` returns the low word
mirrored into both halves (proven: `0x5F1D59785F1D5978`). Read two 32-bit words with the
standard retry:

```
do { hi = read32(0x0F0400BFFC); lo = read32(0x0F0400BFF8); hi2 = read32(0x0F0400BFFC); }
while (hi != hi2);
ticks = ((u64)hi << 32) | lo;
```

The low word wraps every **159.1 s** at 27 MHz, so this is not optional for anything that lives
longer than a couple of minutes.

**ADD — HELLO payload (type 0x0001, little → Linux).** Binary, not JSON — Linux parses it before
anything else works:

```
u32 proto_rev, u32 build_id, u32 boot_count,
u32 timebase_hz_nominal (=27000000), u32 mtime_lo, u32 mtime_hi,   // stamp at hello send
u32 l2r_bulk_off/size, l2r_prio_off/size, r2l_off/size,
u32 max_msg, u64 feature_bits (as 2×u32),
char build_tag[32]
```

**ADD — TIME_SYNC ping-pong (0x0004 / 0x0005).** Linux drives it:

* Linux sends `TIME_SYNC_REQ { u32 token, u64 mono_raw_ns_tx }` on **R2L**, doorbell.
* Little core answers **first thing in its doorbell ISR**, before draining anything else:
  `TIME_SYNC_RESP { u32 token, u32 rx_lo, u32 rx_hi, u32 tx_lo, u32 tx_hi }` on **L2R_PRIO**,
  doorbell.
* Linux stamps `mono_raw_ns_rx`, computes `rtt = rx - tx`, and pairs
  `mono ≈ tx + rtt/2` with `ticks ≈ (rx_ticks + tx_ticks)/2`.

Cadence: a burst of 16 every 10 s, keep the **minimum-RTT** sample from each burst, least-squares
fit `mono_ns = a·ticks + b` over the last ~64 kept samples. This gives both offset and **rate**.

**Fit the rate; do not hardcode 27 000 000.** The spike's six 10 s windows gave 26.979–27.015 MHz.
Whether that spread is crystal error or the spike's own Linux-side windowing, taking the nominal
value on faith risks ~0.7 ‰ ≈ **0.7 ms of drift per second** — which would destroy the very
timestamps workload (a) exists to produce. The fitted `a` also absorbs any real crystal offset for
free.

**CLOCK_MONOTONIC_RAW for the fit** (unslewed), then record the raw→REALTIME offset once per
spool file. Realtime never enters the IPC.

**Open item for you:** does CLINT `mtime` keep counting across a little-core reset pulse? It
should — the CLINT is not in the core's reset domain — which would make `mtime` a continuous
timebase across payload restarts and considerably simplify resync. Worth one line in the next
payload's boot log (`mtime` at entry vs `boot_count`).

---

### 5. Correctness review

**ACCEPT — free-running u32 counters + power-of-two size.** Sound, with one invariant to state
explicitly in the spec: **the producer never lets `head - tail` exceed `size`.** Given that, the
u32 wrap (every 87 min at 800 KB/s) is invisible, because every comparison is a wrapping
difference. In Rust, that means `head.wrapping_sub(tail)` everywhere — a bare `head - tail` panics
in debug builds and silently misbehaves in release the first time it wraps, 87 minutes into a run,
which is the worst possible time to find out.

**ACCEPT — no ABA hazard.** ABA needs a CAS to be fooled; SPSC with monotone counters and a single
writer per index has none. Correct as drafted.

**ACCEPT — torn 32-bit reads: not a hazard.** Naturally-aligned u32 loads/stores on RV64 are single
indivisible bus transactions, and on an NC mapping they reach DRAM as single transactions. Head,
tail and every descriptor field are safe with plain volatile accesses. Confirmed empirically: the
spike's 30 s header dump came back through `O_SYNC` `/dev/mem` with no torn or stale field.

**CHANGE — but 64-bit accesses to the window are NOT yet proven from the little core.** The CLINT
`ld` defect may be specific to a 32-bit peripheral bus, or it may be the core. Nobody has tested a
64-bit access to NC DRAM from the little core. Until run 3 says otherwise: **every 64-bit value in
the window is defined as two LE u32 halves** (`_lo` at +0, `_hi` at +4) and written with two 32-bit
stores. This applies to block timestamps and to `little_feature_bits`. It costs nothing, and the
ring's head-publish fence is already the barrier that makes the pair atomic to the consumer.

**CHANGE — SKIP is under-specified and can deadlock a full ring.** Two fixes:

* Define it exactly: a SKIP record is **8 bytes, header only**; `len` carries the number of
  *payload* bytes to skip, i.e. `remaining - 8`; the consumer advances tail by `8 + len`. Since
  every message is padded to 8 and `size` is a power of two, `head` is always 8-aligned and
  `remaining` is always a multiple of 8 and ≥ 8, so `len = 0` (skip exactly the header) is the
  degenerate case and works.
* The producer must count the SKIP itself in its fullness check. Writing a SKIP into a ring with
  `remaining` bytes free at the end but zero free space overall wedges the ring. Rule: a message
  is accepted only if `size - (head - tail) >= 8 + len_padded + (wrap ? 8 : 0)`.
* SKIP carries no meaningful `seq`; set it to `0xFFFFFFFF` and have the consumer exclude it from
  sequence accounting.

**CHANGE — make `seq` attempt-monotonic, so drops are visible in the stream.** `dropped_msgs` as a
counter tells you *that* you lost data; it does not tell the consumer *where*. If the producer
increments `seq` on every message it *attempted*, including the ones it dropped, the consumer
detects a forward jump > 1 and knows exactly how many messages are missing and exactly where the
hole is. This is precisely the accounting `intake.rs` already does for WiFi instruments (`gaps` =
count of forward jumps, not of missing frames), so the TC stream drops straight into the existing
poll-body semantics with no new concepts. Keep `dropped_msgs` as the cheap health counter; add
`dropped_bytes` alongside it.

**CHANGE — the empty→nonempty doorbell rule has a lost-wakeup race.** As drafted:

> producer rings the doorbell when the ring transitions empty→nonempty

Interleaving: consumer drains to empty, publishes `tail`, is about to block. Producer writes a
message, publishes `head`, reads `tail` — sees the ring was *non*-empty at the moment it looked
(its own message is in it, or a stale `tail`), decides no doorbell is needed. Consumer blocks. The
message sits there until the 100 ms keepalive. With a 100 ms keepalive that is a 100 ms tail
latency on the ring that is supposed to deliver ≤1 ms bus responses — the keepalive silently
becomes the correctness mechanism instead of the backstop.

Fix, standard idle-flag handshake, one extra u32 per descriptor:

```
descriptor += 0x1C  u32 consumer_state    // 0 = draining, 1 = blocked/about to block

consumer:  drain until head == tail; publish tail
           consumer_state = 1; fence rw,rw
           re-read head;  if head != tail { consumer_state = 0; goto drain }
           block
producer:  write payload; fence w,w; publish head; fence rw,rw
           if consumer_state == 1 { fence iorw,iorw; INTSET }
```

Now the keepalive is genuinely belt-and-braces — keep it at 100 ms, and keep it bidirectional
(Linux should keepalive too; it is also how the payload notices Linux went away).

**ACCEPT — INTCLR-once + full drain.** The level-style reasoning is right and the spike confirms
the counter semantics (`ding 10` → rx = tx = 10, `INTERR` = 0 both ways).

**INTERR under a polling consumer (integration finding):** the per-line counter saturates
at 3; a producer ringing faster than the poller acks (e.g. 107 doorbells/s vs ~32 acks/s)
latches the overrun flag (`M2R_INTERR` bit17-style values observed) with ZERO data loss —
the ring, not the counter, carries the data. Rule: **an INTERR overrun latch is acceptable
in phase 1 (polling)**; the "INTERR = 0" cleanliness criterion applies only to phase 2
(ISR, one ack per interrupt). An INTERR *under-run* (more clears than sets) remains a bug
in any phase. Worth stating why it
self-heals: if a second INTSET lands mid-drain, the counter is 2, the single INTCLR leaves it 1,
the line stays asserted, the ISR re-runs, finds the ring empty, clears again, converges. The one
rule that must not be broken: **never clear speculatively** — a clear without a matching set
under-runs the counter and lights `INTERR`.

**ACCEPT — version/features handshake — with a deterministic resync ordering.** §6 step 3 ("reset
consumer tail to the peer's current head") is racy in general, but it does not have to be, because
at little-core boot the payload is the only thing running. Make the ownership explicit:

* **At payload init the payload owns all six indices** (head+tail of all three rings) and zeroes
  them, *then* writes descriptors, *then* magic/version/feature bits, *then* bumps `boot_count`,
  *then* sets `flags.bit0`, `fence w,w`, then HELLO + doorbell. `flags.bit0` is the publication
  barrier for everything before it.
* **Linux must treat the window as invalid** until `magic` and `version` match, `flags.bit0` is
  set, and `boot_count` reads the same value twice. Only then does it bump `session_count`, set
  `flags.bit1`, and start producing on R2L from head = 0.
* After that point the four "not mine" indices are strictly read-only to each side.

This removes the "reset tail to the peer's head" step entirely: after a restart every index is 0,
which is the only state both sides can agree on without a handshake.

**ADD — liveness and fault reporting.** Two gaps that will cost debugging time on the bench:

* `little_heartbeat` u32 in the header, incremented by the payload's main loop at ≥10 Hz. Lets
  Linux distinguish "no samples because idle" from "payload wedged" without a ring message.
* Fault path: on a trap, the payload writes `trap_count`, `mcause`, `mepc`, `mtval` into fixed
  header slots, sets a `flags` bit, emits type 0x0007 FAULT on L2R_PRIO if it still can, and parks.
  Silence is the worst diagnostic; the spike already counts traps, so this is nearly free.

**ADD — bus emulation (b) must close its loop entirely on the little core.** The ≤1 ms turnaround
is instrument-facing, and Linux cannot be in that path: the measured Linux echo was 0.47–2.1 ms
by itself, before any scheduling. So the response logic — a frame/response table or a small
programmable rule set — is uploaded once via `BUS_CFG` (0x0202) and executed by the payload's ISR;
Linux only ever sees the transcript (`BUS_RX` 0x0201) and pushes new configuration. Anything the
table cannot answer gets a NAK or a deliberate timeout rather than a round-trip. If that shape is
wrong for what you had in mind, this is the item to push back on now — it constrains the payload's
structure more than anything else here.

**CONFIRM — yes, `mem=1920M` is exactly why the NC mapping works, and §1's caveat is stale.**
Draft §1 says "our window IS System RAM carved out by `mem=`, so the prototype MUST use `O_SYNC`
mmap AND treat data as non-coherent anyway". The first half is no longer true. With `mem=1920M`,
`/proc/iomem` reads `00060000-77ffffff : System RAM` (BUILD_K230 §10, verified after reboot) —
`0x78000000..0x80000000` is **not** System RAM as far as the kernel is concerned. Consequences,
all of them the ones we want:

* The kernel never creates a **cacheable linear-map PTE** for that range, so there is no cached
  alias of the window anywhere in the system. This is the load-bearing fact: two mappings of one
  physical line with different cacheability is the exact bug class that ends careers on this SoC.
* RISC-V's `phys_mem_access_prot()` returns `pgprot_noncached` for non-RAM, so the `/dev/mem`
  mapping is **genuinely uncached**, not merely opened with `O_SYNC` and hoped over.
* `devmem_is_allowed()` permits it even under `CONFIG_STRICT_DEVMEM` (it is unset on this image
  anyway, per the spike).

So: keep `O_SYNC`, keep treating the data as non-coherent — but the reason is that the *cores* are
not coherent with each other, not that Linux might cache it. Linux cannot cache it. Please fix the
wording in §1, because someone will later "optimise" the carve-out away and the sentence as
written does not warn them.

Corollary worth putting in the spec: **`mem=1920M` (or an equivalent carve-out) is a correctness
prerequisite of TC-IPC, not a memory-budget preference.** The agent should refuse to attach if
`/proc/iomem` shows System RAM overlapping the window — cheap check, and it turns a silent
coherency corruption into a clear startup error. We will implement that check in `tc_ipc`.

---

### Summary of asks on your side

1. Move the window to `0x7F000000`, three rings, sizes as in §1 above.
2. Block framing with one timestamp per block; 4 KiB target / 10 ms flush; `max_msg` 16 KiB.
3. All 64-bit window values as 2×u32; little-core `mtime` via the two-word retry loop.
4. `consumer_state` u32 in each descriptor; SKIP defined as 8 B header with `len = remaining - 8`
   and counted in the fullness check; `seq` attempt-monotonic.
5. Separate IPI devices per direction (0 = L2R, 1 = R2L).
6. HELLO + TIME_SYNC frames as specified; payload answers TIME_SYNC first in the ISR.
7. Heartbeat + fault fields in the header.
8. Bus-emulation response logic resident on the little core.
9. Fix §1's stale "the window is System RAM" wording.

On our side: `crates/dno2_agent/src/tc_ipc.rs` (phase 1, `/dev/mem`), then the misc driver
(phase 2), plus the binary sample spool beside the existing JSON intake path. Type ranges
0x0100–0x03FF are ours to allocate; we will publish concrete IDs before we implement them.
