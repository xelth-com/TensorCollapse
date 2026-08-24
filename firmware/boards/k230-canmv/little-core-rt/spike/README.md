# K230 little-core (CPU0) bare-metal spike

Target: HiWonder / 01Studio **CanMV-K230, 2 GiB**, running the vendor
`k230_linux_sdk` image where **Linux is on the big core (CPU1)** and the
**little core (CPU0, T-Head C908, rv64imac, ~800 MHz) is parked in SPL's
`while(1) wfi`**.

This payload takes the little core over, proves the basic RT-subsystem
mechanics, and answers the open questions in
`firmware/boards/k230-canmv/little-core-rt/RESEARCH.md`.

**This is v3 (`TCSPK003`).** See §8 for what v3 changes and what to look at
first — the short version is: **`clint_jitter_*` is the deliverable**, the DW
APB timer fields are a diagnosis exercise that may still come back empty.

v2 (`TCSPK002`) ran on silicon on 2026-08-23; §8.1 is its results table.

**This was v2 (`TCSPK002`).** v1 ran on silicon on 2026-08-23 (board
`192.168.0.123`, kernel 6.6.36) and answered Q1, Q2, Q5, Q7, Q10 and Q12; the
full run log is `xelixir/crates/dno2_agent/BUILD_K230.md` §10. It also found
two defects, which v2 fixes:

1. **A 64-bit `ld` from CLINT `mtime` (`0x0F0400BFF8`) is broken on this bus** —
   it returns the low 32-bit word mirrored into both halves
   (`0x5F1D59785F1D5978`). That silently destroyed `uptime_ns`,
   `cpu_hz_measured` and the heartbeat pacing (which ran at ~150 Hz instead of
   1 Hz). v2 reads `mtime` as two 32-bit `lw` with the usual hi/lo/hi retry,
   and *records* the corruption in `mtime_ld64_raw` / `mtime_ld64_broken`.
2. **DW timer0 never counted** — its clock gates were never enabled by anyone,
   because the timer block is absent from this kernel's device tree and
   `clk_ignore_unused` only prevents Linux *disabling* gates that were already
   on. v2 enables them itself, in exactly three bits of one CMU register (§4.4).

v2 was again written and built **without hardware access**; only the v1 results
above are measured. Everything v2 claims about the timer is still a prediction
until the next run.

| File | What |
|---|---|
| `spike.bin` | raw image, load **and** entry at `0x78000000`, **14516 bytes** |
| `tc_ring.bin` / `.elf` | the TC-IPC payload, **v12 `TCRNG009`** — same load/entry `0x78000000` |
| `tc_ring_v11.bin` / `.elf` | the previous TC-IPC payload (`TCRNG008`), kept for rollback |
| `spike_v2.bin` / `.elf` | the previous payload (`TCSPK002`), kept for rollback |
| `spike_v1.bin` / `.elf` | the payload before that (`TCSPK001`), kept for rollback |
| `spike.elf` | same, with symbols + DWARF (for `objdump`/gdb) |
| `little_core.py` | Linux-side control from `/dev/mem` (python3, stdlib only) |
| `README.md` | this file |

Sources live in the repo at
`firmware/boards/k230-canmv/little-core-rt/spike/`
(`start.S`, `spike.c`, `tc_shared.h`, `link.ld`, `Makefile`).

**Toolchain:** Ubuntu (WSL) `riscv64-linux-gnu-gcc 13.2`, freestanding.
`-march=rv64imac_zicsr_zifencei -mabi=lp64 -mcmodel=medany -mno-relax
-nostdlib -nostartfiles`. The `*-linux-gnu` triple is irrelevant: no libc and
no libgcc are linked (the payload carries its own `memset`, `memcpy` and a
shift-and-subtract `udiv64`, so there is no `__udivdi3` reference to satisfy).
Rebuild with `make` in the source directory; `make CROSS=riscv64-unknown-elf-`
also works if you prefer a bare-metal toolchain.

Verified host-side: entry `0x78000000`, **no relocations, no GOT**, `.bin`
14516 B (< 64 KiB), clean `-Werror` build, `little_core.py selftest` 314 checks.

### Disassembly audit

Done on `objdump -d spike.elf` after every build, by a small register simulator
that resolves every load/store it can prove statically. The complete list of
**MMIO** blocks v3 touches, and the delta from v2:

| Address | Width | Access | New in v3? |
|---|---|---|---|
| `0x91100050` | 32 | `lw` + `sw` (RMW, bits 3/7/13 only) | no |
| `0x91100054` | 32 | **`lw` only** — the divider is read, never written | **yes** |
| `0x91101020` | 32 | 4×`lw`, 2×`sw` — the TIMER0 reset pulse, one bit | **yes** |
| `0x91104000…24` | 32 | mailbox device 0 | no |
| `0x91105800…10` | 32 | DW timer0 channel registers | no |
| `0x911058AC` | 32 | `lw` — `comp_version` | **yes** |
| `0x91402000…14` | 32 | UART2 | no |
| `0x0F00000004`, `0x0F00002000…98`, `0x0F00200000`, `0x0F00201000` | 32 | PLIC | no |
| `0x0F0400BFF8/BFFC` | 32 (+1 deliberate 64) | CLINT `mtime` | no |
| `0x0F04004000` | 32 (+1 deliberate 64) | CLINT `mtimecmp`, hart 0 | **yes** |

Every new entry is one of the four the v3 brief sanctioned. Nothing else moved.

64-bit accesses, exhaustively:

* **Exactly one 64-bit `ld` from CLINT `mtime`** — the v2 defect probe
  (`spike_main+0x…: ld  0x0F0400BFF8`). `mtime()` itself uses only `lw`.
* **Exactly one 64-bit `ld` from CLINT `mtimecmp`** — the new v3 probe,
  `ld a2,0(s1)` where `s1` is `g_clint_cmp`. `clint_set_mtimecmp()` is
  inlined twice (`clint_tick_init`, `trap_handler`) and both copies are three
  `sw`, never an `sd`.
* **One `sd` + one `ld` at `0x7FF00328`** — the `dram64_probe`. That is DRAM,
  not MMIO, and proving whether it round-trips is the point.
* Every other `ld`/`sd` in the binary targets the stack or the shared window.

The reset pulse decodes as `s1 = 0x4888081 << 5 = 0x91101020`, with the assert
being `sw (x & 0xff0fe)` and the release `sw ((x & 0xff0fe) | 1)` — i.e. the
`& mask_rw` then one-bit change that `reset-k230.c` does, and no other address
in the `0x91101000` page is touched at all.

---

## 1. Memory map this payload assumes

Per RESEARCH.md §2.3:

```
0x0000_0000 .. 0x7800_0000   1920 MiB   Linux
0x7800_0000 .. 0x7820_0000     2 MiB    spike text/rodata/data/bss + stack
                                        (stack top 0x78200000, grows down;
                                         a link-time ASSERT keeps bss clear of it)
0x7820_0000 .. 0x7FF0_0000              unused by the spike
0x7FF0_0000 .. 0x7FF0_5000     20 KiB   shared header (4 KiB) + log ring (16 KiB)
0x7FF0_5000 .. 0x8000_0000              reserved for the real rings (RESEARCH.md §3.6)
```

**Every address the spike touches, exhaustively:**

| Range | Why |
|---|---|
| `0x78000000 .. 0x78200000` | own text/data/bss/stack |
| `0x78100000 .. 0x78100008` | the `park` stub, written by Linux, executed only when parked (§4.3) |
| `0x7FF00000 .. 0x7FF05000` | shared header + log ring |
| `0x91100050` | **v2 only**: CMU `sysctl_clken_cfg`, **three bits, RMW, OR only** (§4.4) |
| `0x91104000 .. 0x91104027` | IPI device 0 registers **only** (never the hardlock array) |
| `0x91105800 .. 0x91105813` | DesignWare timer channel 0 |
| `0x91402000 .. 0x9140201F` | UART2 (DW 8250) |
| `0x0F00000000 ..` | PLIC priority / enable / threshold / claim |
| `0x0F0400BFF8` | CLINT `mtime` (as two 32-bit reads — see the intro) |

`0x91100050` is the **only** clock-block address the payload touches, and only
by read-modify-write of bits 3, 7 and 13; §4.4 has the citations and the rules.
It writes **nothing** in the reset block `0x91101000` — Linux owns that, and
the only reset the payload is involved in is the one Linux pulses on its behalf.
No other clock-enable register is touched anywhere: if Linux has gated UART2's
clock, the UART simply goes quiet (bounded spin, then `UART_DEAD` flag) and the
shared-memory ring remains the real log channel.

### Cache / coherency choice

The two C908 cores are **not** cache coherent (RESEARCH.md §3.5) and this spike
runs with the **MMU off**, so there are no PTE attribute bits available to mark
the shared window non-cacheable. Therefore:

* `MHCR` is programmed **`0x11fd`**, i.e. NuttX's `0x11ff` with the D-cache
  enable bit (DE, bit 1) **cleared**. I-cache stays on. Performance is
  irrelevant for a spike.
* Belt and braces against the private per-core L2: after every log line and
  every event the payload issues `fence iorw,iorw; dcache.ciall; l2.iall;
  sync.is` (`th_cache_publish`). That is **once per event**, not per store.
* Linux maps the window through `/dev/mem` with `O_SYNC`, i.e. uncached.

---

## 2. Shared window layout — exact byte offsets

Base `0x7FF00000`. Little-endian, every field naturally aligned. `spike.c`
carries a `_Static_assert` on every offset below and `little_core.py`'s
`selftest` re-checks the same table, so the three copies cannot drift.

| Offset | Type | Field | Meaning |
|---|---|---|---|
| `+0x000` | u32 | `magic` | `0x54433230` = `"TC20"`; written **last** at init |
| `+0x004` | u32 | `version` | `3` (v1 and v2 headers still parse — see below) |
| `+0x008` | u32 | `spike_boot_count` | `+1` on every start that finds a valid magic |
| `+0x00C` | u32 | `flags` | see flag table below |
| `+0x010` | u64 | `mhartid` | as read on the little core — **answers Q1** |
| `+0x018` | u64 | `timer_tick_count` | DW timer0 periods observed |
| `+0x020` | u64 | `jitter_min_ns` | min tick-to-tick interval (CLINT `mtime`, 27 MHz) |
| `+0x028` | u64 | `jitter_max_ns` | max tick-to-tick interval |
| `+0x030` | u64 | `jitter_last_ns` | last tick-to-tick interval |
| `+0x038` | u32 | `doorbell_rx_count` | R2M doorbells consumed |
| `+0x03C` | u32 | `doorbell_tx_count` | M2R doorbells echoed back |
| `+0x040` | u32 | `plic_last_claim_id` | last PLIC claim ID seen |
| `+0x044` | u32 | `plic_claim_count` | total PLIC claims |
| `+0x048` | u64 | `plic_context_base_used` | `0x200000` = ctx 0, `0x201000` = ctx 1, `0` = none |
| `+0x050` | u32 | `heartbeat_ring_head` | **monotonic total bytes** written to the ring |
| `+0x054` | u32 | `trap_count` | unexpected traps |
| `+0x058` | u64 | `trap_mcause` | |
| `+0x060` | u64 | `trap_mepc` | |
| `+0x068` | u64 | `trap_mtval` | |
| `+0x070` | u64 | `misa` | bit 21 (`V`) — must read **0** on the little core |
| `+0x078` | u64 | `mxstatus` | CSR `0x7c0` read back |
| `+0x080` | u64 | `mhcr` | CSR `0x7c1` read back — expect `0x11fd` |
| `+0x088` | u64 | `csr_plic_base` | CSR `0xfc1`, `0` if it trapped — **Q2** |
| `+0x090` | u64 | `cpu_hz_measured` | `mcycle` vs CLINT `mtime` — **answers Q11** |
| `+0x098` | u64 | `mtime_last` | CLINT `mtime` at the last heartbeat |
| `+0x0A0` | u64 | `heartbeat_count` | the `n=` in the heartbeat line |
| `+0x0A8` | u32 | `timer_load_count` | value written to TIMER0 `LOAD_COUNT` (`49999`) |
| `+0x0AC` | u32 | `timer_assumed_hz` | assumed DW timer clock (`50000000`) |
| `+0x0B0` | u64 | `uptime_ns` | since entry |
| `+0x0B8` | u32 | `ring_size` | `0x4000` |
| `+0x0BC` | u32 | `ring_offset` | `0x1000` |
| `+0x0C0` | u64 | `mailbox_r2m_sts_last` | last `R2M_INTSTS` read — **Q12** |
| `+0x0C8` | u32 | `mailbox_err_m2r` | `M2R_INTERR` |
| `+0x0CC` | u32 | `mailbox_err_r2m` | `R2M_INTERR` |
| `+0x0D0` | u64 | `build_id` | ASCII `"TCSPK003"` (v2 `"TCSPK002"`, v1 `"TCSPK001"`) |
| `+0x0D8` | u32 | `probe_trapped` | `1` if reading CSR `0xfc1` took an illegal-instruction trap |
| `+0x0DC` | u32 | `timer_plic_src` | PLIC source that carried the timer IRQ, `0` = unknown — **Q3** |
| `+0x0E0` | u32 | `plic_first_claim_id` | |
| `+0x0E4` | u32 | `plic_masked_count` | sources auto-masked because nobody claimed them |
| `+0x0E8` | u8[32] | `plic_seen_bitmap` | bit *n* set ⇒ source *n* was claimed at least once (sources 0..255) |

Everything above is **frozen forever**. The header is **append-only**: v2 adds
fields starting at `+0x108` and v3 from `+0x190`, each carved out of the old
`reserved[]` tail, so a v1 or v2 parser reading a v3 header still works and
`little_core.py` decides what to print off the `version` field. Offsets that
have shipped must never move again.

| Offset | Type | Field | Meaning (**v2 only**) |
|---|---|---|---|
| `+0x108` | u32 | `spike_version` | `3` in a v3 payload |
| `+0x10C` | u32 | `cmu_slots_used` | how many of the four `cmu_*` slots are valid (`3`) |
| `+0x110` | u32[4] | `cmu_reg_off` | byte offset from `0x91100000` of each register touched |
| `+0x120` | u32[4] | `cmu_bits` | the exact bits OR-ed into it |
| `+0x130` | u32[4] | `cmu_before` | the whole register value read *before* the RMW |
| `+0x140` | u32[4] | `cmu_after` | the whole register value read back *after* |
| `+0x150` | u32 | `timer_cur_value` | live TIMER0 `CURRENT_VALUE` sample (v1 saw `0xFFFFFFFF` forever) |
| `+0x154` | u32 | `timer_intr_stat` | live TIMER0 `INTR_STAT` sample |
| `+0x158` | u64 | `timer_hz_measured` | DW timer input clock **measured** against CLINT — proves or refutes the 50 MHz assumption |
| `+0x160` | u64 | `mtime_ld64_raw` | one deliberate 64-bit `ld` from `mtime`, kept as evidence |
| `+0x168` | u64 | `mtime_lw_pair` | the same instant composed from two 32-bit `lw` |
| `+0x170` | u32 | `mtime_ld64_broken` | `1` ⇒ the 64-bit load mirrors the low word |
| `+0x174` | u32 | `timer_running` | `1` once `CURRENT_VALUE` was seen to move |
| `+0x178` | u64 | `tick_isr_count` | timer ticks serviced from the PLIC ISR |
| `+0x180` | u64 | `tick_poll_count` | timer ticks serviced by polling `INTR_STAT` |
| `+0x188` | u32 | `timer_ctrl_readback` | TIMER0 `CONTROL` read back after arming (expect `0x3`) |
| `+0x18C` | u32 | `timer_load_readback` | TIMER0 `LOAD_COUNT` read back (**v3 expects `12499`**, not 49999 — see §8.3) |

v2's block is frozen too. v3 appends from `+0x190`:

| Offset | Type | Field | Meaning (**v3 only**) |
|---|---|---|---|
| `+0x190` | u64 | `clint_tick_count` | MTIP interrupts serviced |
| `+0x198` | u64 | `clint_jitter_min_ns` | min lateness vs the scheduled deadline — **the deliverable** |
| `+0x1A0` | u64 | `clint_jitter_max_ns` | max ditto |
| `+0x1A8` | u64 | `clint_jitter_last_ns` | last ditto |
| `+0x1B0` | u64 | `clint_jitter_sum_ns` | running sum; `status` divides it to a mean |
| `+0x1B8` | u64[8] | `clint_jitter_hist` | buckets, edges in `clint_hist_edges_us` |
| `+0x1F8` | u64 | `clint_period_ticks` | `mtimecmp` step in 27 MHz ticks (`27000` = 1 ms) |
| `+0x200` | u64 | `clint_mtimecmp_addr` | `CLINT + 0x4000 + 8×hartid` = `0x0F04004000` |
| `+0x208` | u64 | `clint_mtimecmp_ld64` | one deliberate 64-bit `ld` from `mtimecmp` |
| `+0x210` | u64 | `clint_mtimecmp_lw` | the same latch composed from two `lw` |
| `+0x218` | u32 | `clint_mtimecmp_ld64_broken` | `1` ⇒ the `mtime` bus defect covers `mtimecmp` too |
| `+0x21C` | u32 | `clint_late_count` | deadlines missed by ≥ 1 whole period |
| `+0x220` | u64 | `clint_isr_ns_max` | longest ISR body |
| `+0x228` | u64 | `clint_isr_ns_last` | |
| `+0x230` | u64 | `clint_stats_reset_tick` | tick at which min/max/hist were zeroed (end of the PLIC probe) |
| `+0x238` | u32[4] | `cmu_clr_bits` | bits AND-NOT-ed **out** of each CMU register — v3 clears the mux |
| `+0x248` | u32 | `rst_reg_off` | `0x20` — `SYSCTL_RESET_TIMER0`'s register, from `0x91101000` |
| `+0x24C` | u32 | `rst_bits` | `1 << 0`, `RW_0` ⇒ 0 asserts |
| `+0x250` | u32 | `rst_mask_rw` | `0xff0ff`, exactly `reset-k230.c`'s `mask_rw` |
| `+0x254` | u32 | `rst_before` | the whole register before we touched it |
| `+0x258` | u32 | `rst_asserted` | read back with reset asserted |
| `+0x25C` | u32 | `rst_after` | read back after release; must equal `rst_before` |
| `+0x260` | u32 | `rst_pulsed` | `1` = pulsed, `0` = refused (register did not match the vendor map) |
| `+0x264` | u32 | `rst_in_reset_on_entry` | `1` if TIMER0 was found **held** in reset — expected `0`, see §8.2 |
| `+0x268` | u32 | `timer_clk_cfg_raw` | `0x91100054` as Linux left it, **read only** |
| `+0x26C` | u32 | `timer_src_div` | `(raw & 7) + 1` |
| `+0x270` | u32 | `timer_src_parent_hz` | `pll0_div16` = 100 000 000 |
| `+0x274` | u32 | `timer_src_hz` | parent ÷ div ⇒ the real `timer0_clk` rate |
| `+0x278` | u32 | `timer_comp_version` | `0x911058AC`; `0x3231312A` = `"211*"` = v2.11 |
| `+0x27C` | u32 | `dwt_freerun_moved` | `CURRENT_VALUE` moved in **free-running** mode |
| `+0x280` | u32 | `dwt_userdef_moved` | `CURRENT_VALUE` moved in **user-defined** mode |
| `+0x284` | u32 | `dwt_step_count` | how many `dwt_dbg` triples are valid (`8`) |
| `+0x288` | u32[24] | `dwt_dbg` | 8 × `{CONTROL, LOAD_COUNT, CURRENT_VALUE}`, one per programming step (§8.4) |
| `+0x2E8` | u32[8] | `clint_hist_edges_us` | bucket upper edges in µs; the last is `0` = "and above" |
| `+0x308` | u32 | `mtime_at_boot_lo` | `mtime` sampled as the **first** thing the C entry does |
| `+0x30C` | u32 | `mtime_at_boot_hi` | |
| `+0x310` | u32 | `dram64_probe` | `0` = 64-bit `sd`/`ld` to the window round-trips; `1` = the load is broken; `2` = the store is broken |
| `+0x314` | u32 | `dram64_ld_lo` | readback via one `ld` |
| `+0x318` | u32 | `dram64_ld_hi` | |
| `+0x31C` | u32 | `dram64_lw_lo` | readback via two `lw` |
| `+0x320` | u32 | `dram64_lw_hi` | |
| `+0x324` | u32 | `dram64_pad` | |
| `+0x328` | u64 | `dram64_slot` | the scratch the probe's `sd` lands in (`0x0123456789ABCDEF`) |
| `+0x330` | — | reserved | zero, up to `+0x1000` |
| `+0x1000` | u8[16384] | log ring | circular ASCII; valid text = last `min(head, 16384)` bytes, starting at `head % 16384` when `head > 16384` |

`flags` bits:

| Bit | Name | Meaning |
|---|---|---|
| 0 | `PLIC_SILENT` | no external IRQ arrived on ctx 0 or ctx 1 within 3 s |
| 1 | `UART_DEAD` | UART2 `LSR.THRE` never came ready ⇒ clock gated — **answers Q7** |
| 2 | `TIMER_POLLED` | jitter measured by polling `INTR_STAT`, not from an ISR |
| 3 | `DCACHE_OFF` | always set; documents the coherency choice |
| 4 | `MBOX_VIA_PLIC` | at least one doorbell arrived as a PLIC interrupt |
| 5 | `TIMER_VIA_PLIC` | the timer's PLIC source was identified |
| 6 | `RUNNING` | the main loop was entered |
| 7 | `TIMER_RUNNING` | **v2**: TIMER0 `CURRENT_VALUE` was observed changing — the gate worked |
| 8 | `CMU_TOUCHED` | **v2**: at least one clock-gate bit was written (§4.4) |
| 9 | `MTIME_LD64_BAD` | **v2**: a 64-bit `ld` from CLINT `mtime` came back corrupt |
| 10 | `CLINT_TICKING` | **v3**: the CLINT `mtimecmp`/MTIP 1 ms tick is armed |
| 11 | `DWT_RESET_PULSED` | **v3**: `SYSCTL_RESET_TIMER0` was pulsed (see §8.4) |
| 12 | `DWT_FREERUN_OK` | **v3**: TIMER0 `CURRENT_VALUE` moved in **free-running** mode |
| 13 | `CMU_MUX_FIXED` | **v3**: `timer0_clk` was muxed **off** `timerx_pulse_in` |
| 14 | `DRAM64_OK` | **v3**: a 64-bit `sd`/`ld` to the shared window round-tripped |

---

## 3. Mailbox registers actually used

> **Superseded for the transport — see §10.11 (v7, amendments 18/19).** The
> table below is the **v1–v3 spike's** use of device 0 and is kept because §4's
> `ding` and `regs` commands still address exactly it. Two things in it are now
> known to be wrong. First, the "written by" column's premise: **only the `M2R`
> half of a device has a PLIC output at all**, at `source = 109 + devn`, and it
> belongs to whichever core enabled that source in its own PLIC context. The
> `R2M` half is a poll-only counter and interrupts nobody. So the spike's
> `M2R_INTSET` "echo out" was the little core interrupting **itself** — the real
> explanation of the PLIC 109 it saw — while `ding`'s write to `R2M_INTSET`
> reached no core whatever. Second, the init: **`INTEN` belongs to the consumer**
> (amendment 19), so writing it to *both* halves, as the spike does below, is
> half wasted and half interference. `little_core.py ding` refuses to run
> against a ring payload for exactly these reasons.

IPI device **0**, line **0**, both directions. Base `0x91104000 + 0x28*dev`
(RESEARCH.md §3.1/§3.2). Roles as the spike understood them:

| Address | Name | Written by | Read/cleared by |
|---|---|---|---|
| `0x91104000` | `M2R_INTEN` | both, at init | — |
| `0x91104004` | `M2R_INTSET` | **little core** (echo out) | — |
| `0x91104008` | `M2R_INTCLR` | — | **Linux** (ack the echo) |
| `0x9110400C` | `M2R_INTSTS` | — | 2-bit counter per line |
| `0x91104010` | `M2R_INTERR` | — | over/under-run flags |
| `0x91104014` | `R2M_INTEN` | both, at init | — |
| `0x91104018` | `R2M_INTSET` | **Linux** (`ding`) | — |
| `0x9110401C` | `R2M_INTCLR` | — | **little core** (ack, exactly once per doorbell) |
| `0x91104020` | `R2M_INTSTS` | — | 2-bit counter per line |
| `0x91104024` | `R2M_INTERR` | — | over/under-run flags |

Init written by the spike, to **both** `INTEN` registers: `0x00010003`,
immediately followed by `0x00010001`.

> **What those two writes actually do** (IPC_SPEC amendments 14 and **17**;
> see §10.10). Bit **1** is a **counter reset** — measured, and it stands:
> `0x00010003` zeroes INTSTS permanently while doorbells keep arriving, and
> `0x00010001` restores counting. But the sentence that used to stand here,
> **"there is no per-line enable bit"**, is **RETRACTED**. The real layout is
> bits `31..16` = **per-line enable mask** (bit `16+L` enables line `L`), bit 1
> = counter reset, bit 0 = **device** interrupt enable, the gate onto PLIC
> source `109 + devn` (NuttX `k230_ipi.h:53-70`). So `0x00010001` means "line 0
> enabled, device enabled" — the original gloss was closer to right than its
> replacement. The bytes never changed; only the reading did, and reading it
> wrong is what cost v5 its interrupts.

The counters are 2 bits wide, so at most 3 doorbells can be outstanding on a
line; `little_core.py ding` therefore sends one at a time and waits for the
peer to consume it. **The 128-entry hardlock array that RESEARCH.md §3.4 says
also claims `0x91104000` is never touched — only the ten offsets above.**

---

## 4. Path A — from Linux, via `/dev/mem`

### 4.1 The carve-out — what actually works on this image

**`bootm_low` / `bootm_size` do NOT work on this U-Boot build.** Neither string
appears anywhere in the first 32 MiB of the boot device, so the
`ft_board_setup()` DT-trimming route described in RESEARCH.md §2.3 does
*nothing* here. `little_core.py` still *accepts* a trimmed `/proc/iomem` if it
ever sees one, but do not expect to get there this way.

`bootargs` is also not in the saved environment on this image — U-Boot carries
a hard-coded default. Setting `bootargs` in the environment **does** override
it (verified across a reboot). The working recipe, applied and in place on the
board:

```sh
fw_printenv > /var/lib/xlt/uboot_env.backup        # ALWAYS take this first
fw_setenv bootargs "root=/dev/mmcblk0p2 loglevel=8 rw rootdelay=4 rootfstype=ext4 console=ttyS0,115200 earlycon=sbi mem=1920M clk_ignore_unused cma=512M"
reboot
```

Note that the line repeats the image's own default bootargs verbatim: setting
the variable *replaces* U-Boot's built-in string rather than appending to it,
so anything you leave out is simply lost. `cma=512M` halves the default CMA reservation so the
board still boots with 1920 MiB of RAM.

Verified after reboot (back in ~18 s):

```
/proc/cmdline : ... mem=1920M clk_ignore_unused cma=512M
/proc/iomem   : 00060000-77ffffff : System RAM       (was 00060000-7fdfffff)
/proc/meminfo : CmaTotal 524288 kB                   (was 1048576 kB)
dmesg         : cma: Reserved 512 MiB at 0x0000000058000000
```

* `mem=1920M` = `0x78000000`: Linux stops exactly where the RT window starts.
  Without it `load` **refuses** (it will not scribble on live Linux RAM).
* `clk_ignore_unused` stops `clk_disable_unused()` gating UART2 out from under
  the RT core (RESEARCH.md Q7 — confirmed: UART2 stayed alive). It does **not**
  help the DW timer block: nothing ever enabled that gate in the first place,
  and `clk_ignore_unused` only prevents *disabling*. See §4.4.

**Rollback** (the default bootargs live in the U-Boot binary, so deleting the
variable is enough):

```sh
fw_setenv bootargs                       # no value => delete
reboot
# or wholesale:  fw_setenv -s /var/lib/xlt/uboot_env.backup
```

### 4.2 Commands (as root, on the board)

```sh
python3 little_core.py selftest             # sanity, no hardware needed
python3 little_core.py regs                 # raw dump of the registers we use
python3 little_core.py park                 # park CPU0 on the wfi stub FIRST
python3 little_core.py load spike.bin       # write + verify at phys 0x78000000
python3 little_core.py start                # rstvec = 0x78000000 + reset pulse
python3 little_core.py status               # header dump + last 2 KiB of the ring
python3 little_core.py log                  # follow the ring (Ctrl-C to stop)
python3 little_core.py ding 10              # 10 doorbells, echo latency
python3 little_core.py park                 # hand the core back
```

`reload spike.bin` is `park` + `load` + `start` in one go — use that for the
warm-restart loop of RESEARCH.md Q10. `restart` (no argument) is the bare reset
pulse, which re-enters whatever `cpu0_hart_rstvec` currently holds.

If `/dev/mem` fails or reads back zeros, the kernel likely has
`CONFIG_STRICT_DEVMEM=y` (RESEARCH.md Q5):

```sh
zcat /proc/config.gz | grep -i devmem
```

Mitigations: boot with `iomem=relaxed`, rebuild without `STRICT_DEVMEM`, or use
Path B below.

### 4.3 Reset-register semantics — pulse, not level

RESEARCH.md §1.3/§1.4 describes `SYSCTL_RESET_CPU0_CORE` (`0x91101004`) as a
level: bits 16..31 are write-enable masks for bits 0..15, bit 0 = reset, bit 12
= the "done" latch (write-enable at bit 28). The write-enable part is right.
**The "level" part is wrong, and v1 found that out on hardware.**

**Bit 0 is W1T — a self-clearing pulse.** Writing `0x00010001` does *not* hold
CPU0 down; the core goes through reset and immediately re-enters at
`cpu0_hart_rstvec`. v1's `stop` therefore *restarted* the payload, observed
directly as `spike_boot_count` going 1 → 2.

So there is no way to hold the core off with this register. The way to actually
silence it is to give it somewhere harmless to land: a two-instruction park
stub, planted in the carve-out, pointed to by the reset vector.

```
park:   0x78100000: 73 00 50 10          wfi        (0x10500073)
                    6f f0 df ff          j .-4      (0xFFDFF06F)
        writel(0x78100000, 0x91102100)   # cpu0_hart_rstvec -> the stub
        writel(0x10001000, 0x91101004)   # clear DONE  (bit12 + WE bit28)
        writel(0x00010001, 0x91101004)   # PULSE reset (bit0 + WE bit16)
        writel(0x00010000, 0x91101004)   # (no-op in practice; bit0 self-cleared)
        # CPU0 now sits in `wfi; j .-4`, drawing no bus traffic

start:  writel(0x78000000, 0x91102100)   # rstvec back to the payload
                                         #   (32-bit reg! entry must be < 4 GiB)
        ... same three writes to 0x91101004 ...

restart: the three writes to 0x91101004 alone — re-enters at whatever
         cpu0_hart_rstvec already holds.  This is v1's `stop`, honestly named.
```

`0x78100000` is 1 MiB above the payload's load address, well clear of its
text/data/bss/stack (which end below `0x78003000`) and inside the carve-out, so
`park` runs the same `/proc/iomem` / `mem=` check that `load` does before it
writes anything. `little_core.py selftest` derives both instruction encodings
from the RISC-V ISA field layout rather than trusting the literals.

`stop` is now an **alias of `park`**. The name is kept so old notes and scripts
keep working, but it no longer means what RESEARCH.md said it meant.

### 4.4 Clock gates the payload enables — the only write outside its own world

v1 deliberately wrote **nothing** in the clock block and TIMER0 never counted:
`LOAD_COUNT` and `CONTROL` read back correctly, but `CURRENT_VALUE` sat at
`0xFFFFFFFF` forever and `INTR_STAT` stayed 0. The DW timer block is not
instantiated in this kernel's device tree at all, so nothing ever turned its
gates *on*, and `clk_ignore_unused` only stops Linux turning gates *off*.

v2 enables them itself. **One register, three bits, read-modify-write, OR only:**

| Register | Bit | Name | What it does |
|---|---|---|---|
| `0x91100050` | 3 | `timer_pclk_gate` | APB/pclk for the whole DW timer block (timer0..5 @ `0x91105800`) |
| `0x91100050` | 7 | timer0 parent mux | `0` = `timer0_clk_src` (pll0_div16 ÷ N), **`1` = `timerx_pulse_in`** |
| `0x91100050` | 13 | `timer0_clk` | timer0 function-clock gate |

Written in that order (pclk, then mux, then function clock), so timer0 never
briefly runs off the wrong parent.

`0x91100050` is `sysctl_clken_cfg` in the CMU (`sysctl_clock`) at
`0x91100000`. It is a **plain RMW register with no write-enable bit** — that is
established three independent ways, see the citation block above
`cmu_enable_timer_clocks()` in `spike.c`:

* vendor RT-Smart `sysctl_clk.c:1904-1908` / `:1957-1962` does bare `|=` / `&=`
  on `sysctl_clken_cfg` for `TIMER_PCLK_GATE` (bit 3) and `TIMER_0_CLK` (bit 13);
  `:916-930` does the same for the bit-7 parent mux;
* the Linux DT clock map (`clock_provider.dtsi:2244-2257`, `:1989-1998`) gives
  `clk-gate-reg-offset = <0x50>` with `bit-enable = <13>` / `<3>` and
  `clk-parent-reg-value-shift = <7>`, and — unlike the `0x54` divider nodes —
  carries **no** `clk-*-write-enable-bit` property;
* `drivers/clk/canaan/clk-k230.c:508-514` enables gates with a bare
  `readl`/`|=`/`writel`; only the divider path (`:415`) and the PLL block at
  `0x91102000` use a write-enable bit.

**We mux timer0 onto `timerx_pulse_in` (bit 7 = 1) on purpose.** It is a fixed
50 MHz (`sysctl_clk.c:3425-3428`, and `clock_provider.dtsi:2215-2221` as a
`fixed-clock`), with no divider — so `0x91100054` (`timer_clk_cfg`, which
*does* need write-enable bit 31) never has to be written at all, and
`TIMER_ASSUMED_HZ = 50000000` is right by construction rather than by hope.
`timer_hz_measured` then *proves* it against the CLINT.

**Discipline, non-negotiable — Linux owns this register.** Read-modify-write
only; never a blind whole-register store; only ever OR the three bits in, never
clear anything. Neighbours in the same register that must survive untouched:
bit 1 `wdt0_pclk`, 2 `wdt1_pclk`, 4 `mailbox_pclk`, 5 `wdt0_clk`, 6 `wdt1_clk`,
8..12 timer1..5 mux, 14..18 timer1..5 clk, 19 `stc_clk`, 20 `iomux_pclk`,
21 `hdi_clk`. Every write is recorded in the header (`cmu_reg_off`,
`cmu_bits`, `cmu_before`, `cmu_after`) and `little_core.py status` flags any
delta that is not exactly the bits we asked for.

**If TIMER0 still does not count**, the next lever is the *reset* controller —
a different block, `sysctl_reset` at `0x91101000`, which has
`SYSCTL_RESET_TIMER0..TIMER5` and `SYSCTL_RESET_TIMER_APB`. v2 does not touch
it: taking a peripheral out of reset while Linux is up is a bigger commitment
than flipping a gate, and it should be a deliberate v3 decision, not a
speculative write.

---

## 5. Path B — from U-Boot, no Linux at all

The vendor U-Boot in this image already has the CPU0 branch of
`boot_baremetal` (RESEARCH.md §1.3), so nothing needs patching.

### 5.1 From the SD card (ext4 boot partition — same one the kernel is on)

```
=> ext4load mmc ${mmc_boot_dev_num}:1 0x78000000 /spike.bin
=> boot_baremetal 0 0x78000000 ${filesize}
```

FAT variant, if your boot partition is FAT:

```
=> fatload mmc 1:1 0x78000000 spike.bin
=> boot_baremetal 0 0x78000000 ${filesize}
```

From a USB stick:

```
=> usb start
=> fatload usb 0:1 0x78000000 spike.bin
=> boot_baremetal 0 0x78000000 ${filesize}
```

### 5.2 tftp-free, card-write-free variant — YMODEM over the U-Boot console

Nothing on the network, nothing written to the SD card. At the U-Boot prompt:

```
=> loady 0x78000000
```

then send `spike.bin` from the host over the same serial line (`sb --ymodem
spike.bin`, or minicom/teraterm "send YMODEM"). U-Boot sets `${filesize}` from
the transfer, so:

```
=> boot_baremetal 0 0x78000000 ${filesize}
```

(`loadx` / XMODEM works too if your terminal prefers it. `boot_baremetal`
flushes the cache over `[addr, addr+size)` before releasing the core, so no
manual `dcache flush` is needed for the payload itself.)

### 5.3 Reading the results without Linux

U-Boot on the big core runs with caches on, and the little core wrote the window
with its D-cache off, so turn U-Boot's D-cache off before looking:

```
=> dcache off
=> md.l 0x7ff00000 0x64          ; header: magic 0x54433230 at the first word,
                                 ; version 2 at +0x004, v2 fields from +0x108
=> md.b 0x7ff01000 0x400         ; first KiB of the ASCII log ring
```

You can ring the doorbell by hand too — this is exactly what `ding` does:

```
=> mw.l 0x91104018 0             ; R2M_INTSET, line 0  (Linux/big -> little)
=> md.l 0x7ff00038 2             ; doorbell_rx_count, doorbell_tx_count
=> md.l 0x9110400c 1             ; M2R_INTSTS: the little core's echo, line-0 counter
=> mw.l 0x91104008 0             ; M2R_INTCLR: ack it exactly once
```

Park the core again with (see §4.3 — the reset bit is a **pulse**, so you must
give it somewhere harmless to land or it just restarts the payload):

```
=> mw.l 0x78100000 0x10500073    ; wfi
=> mw.l 0x78100004 0xffdff06f    ; j .-4
=> mw.l 0x91102100 0x78100000    ; cpu0_hart_rstvec -> the park stub
=> mw.l 0x91101004 0x10001000    ; clear DONE
=> mw.l 0x91101004 0x10001       ; pulse reset
```

### 5.4 Making it the default boot payload (optional)

```
=> setenv rtload 0x78000000
=> setenv brt 'ext4load mmc ${mmc_boot_dev_num}:1 ${rtload} /spike.bin && boot_baremetal 0 ${rtload} ${filesize}'
=> setenv bootcmd 'run brt; run blinux;'
=> saveenv
```

---

## 6. What the spike does, second by second

1. Hart init (`start.S`): `sync.b`, `icache.iall`, `dcache.ciall`, `l2.iall`,
   then `MXSTATUS=0x438000`, `MHCR=0x11fd`, `MCOR=0x70013`, `MSMPR=1`,
   `MCCR2=0xe0000009`, `MHINT=0x6e30c` (all little-core values from
   NuttX `k230_hart.c`). `sp = 0x78200000`, `mtvec` set, `.bss` zeroed.
   `MENVCFG.PBMT` is deliberately **not** set — the MMU is off, there are no PTEs.
2. Header init: preserve + bump `spike_boot_count`, zero everything else, zero
   the ring, publish `magic` last.
3. Record `mhartid`, `misa`, `mxstatus`, `mhcr`; probe CSR `0xfc1` behind the
   trap handler (a trap there sets `probe_trapped`, not `trap_count`).
4. UART2 init (115200 8N1, divisor 27 from an assumed 50 MHz `sclk`; actual
   115740 baud, +0.47 % — well inside tolerance). Every TX byte waits for
   `LSR.THRE` for at most 200 000 spins, then gives up permanently and sets
   `UART_DEAD`.
5. Mailbox device 0 init.
6. **Clock gates** (v2, §4.4): RMW `0x91100050` three times to set bits 3, 7
   and 13 — timer pclk, timer0 mux → `timerx_pulse_in`, timer0 function clock.
   Each write's before/after is recorded and logged to the ring.
7. **Timer arm**: DW timer 0, periodic, `LOAD_COUNT = 49999` (1 ms at 50 MHz),
   then `CONTROL` / `LOAD_COUNT` are read back and `CURRENT_VALUE` is sampled
   in a bounded spin to see whether it actually *moves*. If it does,
   `timer_running` and `TIMER_RUNNING` are set. This is the single check v1
   lacked and the reason it reported a dead timer as if it were fine.
8. **PLIC probe**: enable *every* source (1..208) in **context 0**, threshold 0,
   `mie.MEIE` + `mstatus.MIE` on.
   * On each external IRQ: claim, record the ID into `plic_last_claim_id`, the
     bitmap and `plic_claim_count`. IDs 109..112 ⇒ mailbox. Otherwise, if
     timer0's `INTR_STAT` is set, that source *is* the timer (record it in
     `timer_plic_src` — **this is the answer to Q3**). Anything else is masked
     immediately so an unhandled level-triggered source cannot storm us.
   * No claim within 1.5 s ⇒ retry the whole thing on **context 1**.
   * No claim within another 1.5 s ⇒ disable everything, set `PLIC_SILENT` and
     `TIMER_POLLED`, and fall back to polling.
   * As soon as the PLIC does work, the enable set is pruned back to sources
     109..112 plus the identified timer source. **The window in which the spike
     has every PLIC source enabled is bounded to ~3 s.**
9. Steady state: poll the timer and the mailbox (with `MIE` masked so it cannot
   race the ISR), and once per second write

   ```
   alive hart=<mhartid> n=<counter>
     ticks=… jit_ns min=… max=… last=… cpu_hz=… db_rx=…
     tmr cur=… ist=… hz=… isr=… poll=… src=…
   ```

   to the ring **and** to UART2. `hz=` is `timer_hz_measured`; `isr=` / `poll=`
   split the ticks by how they were serviced, so a `poll=` that keeps climbing
   while `isr=` stays 0 means the timer's PLIC source was never found.

Jitter numbers are raw tick-to-tick intervals in ns measured against CLINT
`mtime`, so `jitter_last_ns` *is* the measured period and
`jitter_max - jitter_min` is the spread.

### Assumptions you should check against the numbers

* **`rdtime` is not used.** In M-mode there is nobody to emulate the `time` CSR
  if the hardware does not implement it, so the payload reads CLINT `mtime`
  MMIO at `0x0F0400BFF8` directly. **27 MHz is now confirmed on hardware**:
  taking the low 32 bits across six consecutive 10 s windows gave 26.979 /
  26.997 / 27.015 / 26.997 / 27.015 / 27.015 MHz, matching RESEARCH.md §1.4's
  `timebase-frequency = 27000000`.
* **`mtime` must be read 32 bits at a time.** A 64-bit `ld` from
  `0x0F0400BFF8` returns the low word mirrored into both halves. v2 reads it as
  two `lw` with a hi/lo/hi retry; `mtime_ld64_raw` / `mtime_lw_pair` /
  `mtime_ld64_broken` keep the evidence. Also note the CLINT is **not reachable
  from Linux at all** — `mmap`ing it from user space takes a load access fault
  (`cause: 5`, OpenSBI PMP). The little core in M-mode is the only way to see it.
* **DW timer input clock is assumed 50 MHz** (`timer_assumed_hz`) and v2 makes
  that assumption *self-fulfilling* by muxing timer0 onto `timerx_pulse_in`,
  which the vendor sources give as a fixed 50 MHz. `timer_hz_measured` is the
  proof: it back-computes the input clock from the observed tick rate against
  the (now trustworthy) CLINT. If it does not land within a fraction of a
  percent of 50 MHz, the mux bit or the pulse-in rate is not what we think it
  is. `little_core.py status` also still prints the older
  `(timer_load_count + 1) / jitter_last_ns` estimate as a cross-check.
* **UART2 `sclk` is assumed 50 MHz.** If the console is garbage but the ring is
  fine, that is the divisor. The ring is the authoritative log either way —
  nothing is physically wired to UART2 on this board.

### Open questions — what v1 answered on silicon

Measured 2026-08-23, board `192.168.0.123`, kernel 6.6.36. These are settled;
do not re-derive them.

| Q | Answer |
|---|---|
| **Q1** `mhartid` | **0** on the little core. `misa = 0x800000000094112F`, bit 21 (`V`) **clear** — the `MISA.V` core-discriminator works. |
| **Q2** PLIC context | **Context 0** (`plic_context_base_used = 0x200000`). CSR `0xfc1` reads `0xF00000000` and does **not** trap. Enables are genuinely **per-hart**: the 3 s all-sources probe claimed and masked Linux's own sources 133 (`90840000.vo`) and 144 (`mmc1`) in its context and Linux never missed a beat — both counters kept climbing and ssh stayed responsive. |
| **Q5** `CONFIG_STRICT_DEVMEM` | Unset. Path A (`/dev/mem`) works end to end. |
| **Q7** clock gating | UART2 stayed **alive** (`UART_DEAD` never set) with `clk_ignore_unused`. But see §4.4: `clk_ignore_unused` does nothing for a block that was never enabled in the first place. |
| **Q10** warm restart | Works. The reset pulse re-enters cleanly, `spike_boot_count` increments, Linux does not stall. |
| **Q12** mailbox | **Exactly as NuttX describes.** `ding 10` ⇒ `doorbell_rx_count = doorbell_tx_count = 10`, `lost = 0`, `M2R_INTERR = R2M_INTERR = 0`. Echo latency min 1715 µs / avg 1934 µs / max 2133 µs. The doorbell arrives as a **PLIC interrupt, source 109** — no polling needed. |
| CLINT timebase | **27 MHz confirmed** (±0.06 % over six 10 s windows). |
| CLINT 64-bit loads | **Broken.** An `ld` from `0x0F0400BFF8` mirrors the low word into both halves. Read `mtime` as two `lw`. The CLINT is also invisible from Linux user space (OpenSBI PMP, `cause: 5`). |
| Reset register | `SYSCTL_RESET_CPU0_CORE` bit 0 is **W1T, a pulse, not a level** — see §4.3. `cpu0_hart_rstvec` reads `0x91200000` before our load; `sysctl_rst_cpu0` idles at `0x7000`. |
| DW timer clock | The timer block is **absent from the Linux DT**, so its gates were never on. Fixed in v2 by writing three bits of `0x91100050` — see §4.4. |
| Traps | `trap_count = 0` throughout. The MMU-off / D-cache-off (`MHCR = 0x11FD`) coherency choice held: Linux read every field through an `O_SYNC` `/dev/mem` mapping without a single torn or stale value. |

### Open questions — what v2 must answer

| Q | Look at | Expected / meaning |
|---|---|---|
| **Q3** timer PLIC source | `+0x0DC timer_plic_src`, `+0x0E8 plic_seen_bitmap`, `+0x178 tick_isr_count` | v1's bitmap was `[26,27,28,29,30,31,109,114,133,144]` with the timer dead. A source that appears in the v2 bitmap and **not** in that list is the timer. `timer_plic_src` non-zero and `tick_isr_count` climbing ⇒ answered; `tick_poll_count` climbing alone ⇒ the timer works but its PLIC source was not identified. |
| **Q11** little-core clock | `+0x090 cpu_hz_measured` | v1 reported 0 (killed by the `mtime` defect). Expect ~800 000 000 if the core really is at 800 MHz. Measured over a rolling ≤64 s window so the intermediate product cannot overflow 64 bits. |
| DW timer input clock = 50 MHz? | `+0x158 timer_hz_measured`, `+0x174 timer_running`, flag `TIMER_RUNNING` | should land within a fraction of a percent of 50 000 000. If `timer_running` is still 0, the gate write did not take and the reset controller at `0x91101000` is the next lever (§4.4). |
| Did the gate write disturb Linux? | `+0x130 cmu_before` / `+0x140 cmu_after`, `little_core.py status` | `after == before \| bits` for all three slots, and nothing else in the register changed. `status` prints `!! unexpected delta` if it did. |
| Is the `mtime` quirk really the bus? | `+0x160 mtime_ld64_raw`, `+0x170 mtime_ld64_broken` | `mtime_ld64_raw` should show the mirrored low word while `uptime_ns` and the 1 Hz heartbeat are now correct. |

---

## 7. Known risks

* ~~**The little core may not be startable cold.**~~ **Settled on hardware:**
  `load` + `start` from SPL's `while(1) wfi` park loop works cold, first try,
  and warm restarts work too. No `park` beforehand is required — though doing
  it is still good hygiene when you are about to overwrite the payload.
* ~~**The 3-second all-sources PLIC probe could steal a Linux interrupt.**~~
  **Measured: it does, and Linux does not care.** The v1 probe claimed and
  masked Linux's own sources 133 (`90840000.vo`) and 144 (`mmc1`) inside its
  own context; both drivers' counters kept climbing and ssh stayed responsive
  throughout. PLIC enables really are per-hart on this part. The probe is still
  time-boxed to ~3 s and still masks unhandled sources on sight.
* **Clock gating — v2 writes one clock register, and this is the sharpest edge
  in the payload.** `0x91100050` belongs to Linux's clock driver. v2 touches
  three bits of it by read-modify-write (§4.4) and nothing else, ever. If you
  extend this, obey the rules in §4.4 literally: RMW only, OR only, and record
  what you touched. A blind `writel` there would take out `mailbox_pclk`, both
  watchdogs and `iomux_pclk` in one go.

  Two consequences worth stating plainly. **(a)** Linux's clock framework does
  not know timer0 is now on; if a future kernel *did* claim the timer block,
  `clk_disable_unused()` or a driver probe could gate it back off underneath
  us. On this image the block is not in the DT at all, so nothing will.
  **(b)** `clk_ignore_unused` is still required for UART2 — it protects gates
  that were already on, which is a different problem from the one §4.4 solves.
* **Hardlock conflict avoided by construction.** RESEARCH.md §3.4 flags that
  `0x91104000` is claimed by both the mailbox and a 128-entry hardlock array.
  The spike touches only the ten documented IPI offsets and never reads or
  writes anything else in that page, so it cannot take or corrupt a lock.
* **`CONFIG_STRICT_DEVMEM`** may block Path A entirely. Path B needs no kernel
  cooperation at all.
* **Warm restart over dirty DRAM.** `start.S` re-zeroes `.bss` on every entry,
  and `.data` is only 4 bytes, which the image reload restores — but always
  `load` before `start` when re-running, not `start` alone. Note that `start`
  now explicitly rewrites `cpu0_hart_rstvec` to `0x78000000`, so it recovers
  correctly from a `park` (which leaves the vector pointing at the stub).
* **The park stub is not protected.** `park` writes eight bytes at
  `0x78100000`. Anything else that decides to use that address inside the
  carve-out will fight it. It is deliberately 1 MiB clear of the payload, but
  keep it in mind when the RT window grows a real allocator.
* **Ring vs. header race.** The ring head is a plain monotonic counter updated
  with `MIE` masked. A reader can still catch a torn line; it cannot lose
  ordering.
---

## 8. v3 (`TCSPK003`) — the CLINT tick, and what actually killed the DW timer

### 8.1 What the v2 run measured (2026-08-23, on silicon)

These are settled. Do not re-derive them.

| Question | v2 answer |
|---|---|
| **Q11** little-core clock | **`cpu_hz_measured = 800 000 024`** — 800 MHz confirmed to 3 parts in 10⁸. |
| CLINT `mtime` `lw`-pair fix | **Works.** `mtime_ld64_broken = 1`, `mtime_ld64_raw` shows the mirrored low word, and the composed `lw` pair is sane. |
| 1 Hz heartbeat pacing | **Exact** now that `mtime` is honest. |
| `park` / `load` / `start` | All work; `spike_boot_count` reached 3 across warm restarts. |
| Mailbox echo | 10/10 doorbells, **latency 0.5–2.1 ms** measured from the Linux polling side. Linux stayed healthy throughout. |
| PLIC sources seen | `[18, 26..31, 114, 133, 142, 144]`. 18 and 142 are new since v1. **The timer is not among them — it never ticked.** |
| **DW TIMER0** | **Still dead.** `CONTROL = 0x3`, `LOAD_COUNT = 0xC34F` (both our writes, read back), `CURRENT_VALUE = 0xFFFFFFFF` static, `INTR_STAT = 0`. All six channels read `0xFFFFFFFF`. |
| Clock gates | **Were already on.** `0x91100050` read **`0x003FFFFE`** *before* v2's read-modify-write: bits 3, 7 and 13 were all already set. The gates were never the problem, and v2's OR of bit 7 changed nothing. |
| Linux `clk_summary` | `timer_pclk_gate` on @ 100 MHz; `timer0..5_clk` enable=1 rate=50 000 000 parent `timerx_pulse_in`; `timer0_clk_src` exists at **12.5 MHz** but the mux is not on it. |
| APB path | **Alive.** `0x911058AC` (`comp_version`) reads `0x3231312A` = ASCII `"211*"` = DW_apb_timer **v2.11**. A block whose APB is dead cannot answer that. |

So: the block is addressable, its gates are on, its registers latch what we
write — and its counter does not move. That leaves exactly two candidates,
*reset* and *functional clock*, and v3 answers both.

### 8.2 Is TIMER0 held in reset? **No.**

The reset block is `SYSCTL_RST_BASE_ADDR = 0x91101000`. From
`k230_sdk/src/little/linux/drivers/reset/canaan/reset-k230.c`, table `k_reset[]`
(lines with `SYSCTL_RESET_TIMER*`):

```c
{SYSCTL_RESET_TIMER0,    RW_0, 0x20, 0,    0, 0xff0ff}
{SYSCTL_RESET_TIMER1..5, RW_0, 0x20, 1..5, 0, 0xff0ff}
{SYSCTL_RESET_TIMER_APB, RW_0, 0x20, 6,    0, 0xff0ff}
{SYSCTL_RESET_MAILBOX,   RW_0, 0x20, 17,   0, 0xff0ff}
```

`RW_0` semantics, straight out of the same file:

```c
/* k230_reset_assert()   */  else if(type & RW_0) data &= ~(1 << reset_bit);
/* k230_reset_deassert() */  if(type & RW_0)      data |=  (1 << reset_bit);
```

so **a 0 in the bit asserts reset and a 1 releases it**, it is a level and not
a pulse, and there is **no** `WE` flag on these entries — no write-enable bit is
involved. The driver's read-modify-write is
`data = readl(reg) & mask_rw` and then the single bit change, i.e. the bits
*outside* `0xff0ff` are deliberately written back as **zero** (they are W1C
"done" latches belonging to other blocks in the same register).

**Decoding the read-only dump the board gave us:**

```
0x91101020 = 0x000FF0FF
```

`0xff0ff` is exactly `mask_rw`, so that value is *every writable bit in the
register set*:

| Bits | Block | State |
|---|---|---|
| 0..5 | `TIMER0`..`TIMER5` | `1` ⇒ **released** |
| 6 | `TIMER_APB` | `1` ⇒ **released** |
| 7 | `HDI` | `1` ⇒ released |
| 8..11 | *(outside `mask_rw`, read 0)* | n/a |
| 12..15 | `WDT0`, `WDT1`, `WDT0_APB`, `WDT1_APB` | `1` ⇒ released |
| 16 | `TS_APB` | `1` ⇒ released |
| 17 | `MAILBOX` | `1` ⇒ released (consistent — the mailbox works) |
| 18 | `STC` | `1` ⇒ released |
| 19 | `PMU` | `1` ⇒ released |

**Answer: TIMER0 (bit 0) reads 1. It is NOT held in reset, and never was.**
The reset block was a dead end, the same way the clock gates were.

v3 still pulses the line — the brief sanctioned it explicitly, and it is worth
having the block start from a clean state now that it finally gets a clock:

* register `0x91101020`, **bit 0 only** (`SYSCTL_RESET_TIMER0`);
  `TIMER_APB` (bit 6) is deliberately **not** touched, because the APB is
  demonstrably alive and resetting it would hit all six channels;
* assert = `sw (readl & 0xff0ff) & ~1`, wait 1 ms (the vendor's `msleep(1)`),
  release = `sw (readl & 0xff0ff) | 1`, wait another 100 µs;
* recorded in `rst_before` / `rst_asserted` / `rst_after` / `rst_pulsed`, and
  `rst_in_reset_on_entry` reports what the bit said before we touched it;
* **and it is skipped outright** if any bit outside `mask_rw` reads 1, because
  that would mean some other block latched something we do not understand.
  `rst_pulsed = 0` in the header if that happened.

### 8.3 What actually killed it: `timerx_pulse_in` is an **external pad**

The mux at `0x91100050` bit 7 chooses `timer0_clk`'s parent:

```
                        +-+
pll0_div16----->DIV---->|M \
                        |U |---GATE--->timer0 core clk
timerx_pulse_in-------->|X /
                        +-+
```
(`k230_sdk/src/little/linux/arch/riscv/boot/dts/kendryte/clock_provider.dtsi`,
the ASCII diagram at lines 2158-2192.)

And immediately under that diagram, line **2195**:

> `1. timerx_pulse_in: external input, maxsize is 50MHz;`

The RT-Smart clock driver says the same thing, in a comment on the very
question of what `timerx_pulse_in`'s parent even is
(`.../interdrv/sysctl/sysctl_clock/sysctl_clk.c:1285`): *"because pulse is an
external input signal — how do we define its parent clock here?"*

**`timerx_pulse_in` is a pin.** The device tree models it as a
`fixed-clock` at 50 MHz (`clock_provider.dtsi:2215-2220`) purely so the mux has
a second parent to name; that 50 MHz is a *maximum rating for the pad*, not a
clock the SoC generates. Nothing on the CanMV-K230 drives it.

Bit 7 of `0x91100050` **was already 1 at boot** (v2 measured `0x003FFFFE`).
So `timer0_clk` has been selected onto a floating pad since power-on, which is
exactly the observed symptom: APB alive, registers latch, counter frozen. And
v2's `|= (1 << 7)` was a no-op *in the wrong direction*.

**v3 CLEARS bit 7.** That selects `timer0_clk_src`, whose parent is
`pll0_div16` and whose divider is `0x91100054[2:0] + 1`
(`clock_provider.dtsi:2223-2243`, `sysctl_clk.c:3338`). This is also the first
thing the vendor's own timer driver does.

This is the one place where v2's "OR bits in, never clear anything" discipline
is deliberately broken. It is a single bit, the neighbouring mux bits 8..12
(`timer1..5`) are untouched, and it is recorded separately in the new
`cmu_clr_bits[]` array so the Linux side can audit it as a *clear*.

`0x91100054` is **read and never written**: it is Linux's register, it has a
write-enable bit at 31, and we have no business touching it. v3 decodes what
Linux left there and sizes `LOAD_COUNT` from it:

```
timer_src_hz = 100 MHz / ((0x91100054 & 7) + 1)
LOAD_COUNT   = timer_src_hz / 1000 - 1        (1 ms)
```

With the `/8` that `clk_summary` reports, that is 12.5 MHz and
`LOAD_COUNT = 12499` — **not** the 49999 v1/v2 used. `timer_hz_measured` then
proves the rate on silicon instead of anyone assuming it.

Where 100 MHz comes from, three independent ways: `pll0_div16` is
`timer0_clk_src`'s only parent in the DT; Linux's `clk_summary` reports
`timer_pclk_gate` (same `pclk`, same PLL leg) at 100 MHz and `timer0_clk_src`
at 12.5 MHz, which is 100/8; and RT-Smart's `drv_timer.c` declares
`maxfreq 100000000, minfreq 12500000` for exactly this divider's `/1`..`/8`
range.

### 8.4 The vendor init sequence, replicated

`k230_sdk .../interdrv/hwtimer/drv_timer.c`, the two functions that matter:

```c
static void kd_timer_clk_set(rt_hwtimer_t* timer)          /* :52 */
{
    clk = SYSCTL_CLK_TIMER_0_CLK + id * 2;
    src = SYSCTL_CLK_TIMER_0_SRC + id * 2;
    sysctl_clk_set_leaf_parent(clk, src);                  /* mux OFF pulse_in */
    sysctl_clk_set_leaf_div(src, 1, div);                  /* 0x54[2:0]        */
}

static rt_err_t kd_timer_start(...)                        /* :77 */
{
    reg->channel[id].load_count = cnt;
    reg->channel[id].control &= ~(TIMER_CR_INTERRUPT_MASK);
    reg->channel[id].control |= (TIMER_CR_USER_MODE | TIMER_CR_ENABLE);
}
```

Two things to note. First, the *parent* is set before anything else — v3 does
the same. Second, the register order is **LOAD_COUNT, then unmask, then
mode|enable**, which is what v3's two writes add up to because `CONTROL` is 0
at that point.

Control bits, from `drv_timer.h:31-37`:

| Bit | Name | v3 uses |
|---|---|---|
| 0 | `ENABLE` | set |
| 1 | mode: 0 = free-running, 1 = user-defined | both, in that order |
| 2 | `INTERRUPT_MASK` | set for the free-run probe, clear when armed |
| 3 | `PWM_ENABLE` | never |

`HW_TIMER_BASE_ADDR = 0x91105800` (`board.h:168`) and
`IRQN_TIMER_0_INTERRUPT = 16 + 85 = 101` (`drv_timer.h:39`) — so **101** is the
PLIC source to expect if TIMER0 ever fires.

The full v3 sequence, with a `{CONTROL, LOAD_COUNT, CURRENT_VALUE}` snapshot
into `dwt_dbg[]` at each numbered point:

| # | Step |
|---|---|
| 0 | entry — exactly as Linux left it |
| — | pulse `SYSCTL_RESET_TIMER0` |
| 1 | after the reset pulse |
| — | CMU: set pclk gate (3), **clear mux (7)**, set timer0 gate (13); read `0x54` |
| 2 | after the clock fix |
| — | `CONTROL = 0`, read `EOI` |
| 3 | disarmed |
| — | `CONTROL = ENABLE\|INTMASK` — **free-running probe**, mode bit clear |
| 4 | free-running (`dwt_freerun_moved` says whether `CURRENT` moved) |
| — | `CONTROL = 0` |
| 5 | disarmed again |
| — | `LOAD_COUNT = timer_src_hz/1000 - 1` |
| 6 | loaded, still disabled |
| — | `CONTROL = ENABLE\|USER_MODE`, interrupt unmasked |
| 7 | armed (`dwt_userdef_moved`) |

The free-running probe is the diagnostic that matters if this still fails:

* `dwt_freerun_moved = 0` ⇒ the counter is **still unclocked**. The mux/gate
  fix did not take, or there is a fourth gate nobody has found. Not a mode
  problem.
* `dwt_freerun_moved = 1`, `dwt_userdef_moved = 0` ⇒ the **clock is fine** and
  the fault is in the reload path. That would be the single most useful thing
  this payload could report.
* both `1` ⇒ it works. Check `timer_hz_measured` against `timer_src_hz`.

### 8.5 The deliverable: a CLINT tick that cannot be gated

`mtimecmp` is at `CLINT + 0x4000 + 8 × hartid` — `CLINT_TIMER_CMP_OFF` in this
SoC's own kernel (`src/little/linux/drivers/clocksource/timer-clint.c:29`),
alongside the `0xbff8` `mtime` offset v2 already proved on hardware. For
`mhartid = 0` that is **`0x0F04004000`**.

It is written as **three 32-bit stores**: high word = `0xFFFFFFFF`, then the
low word, then the real high word. Parking the high word at all-ones first
means the compare is never transiently *earlier* than `mtime`, so a spurious
MTIP between the halves is impossible — and it sidesteps the question of
whether 64-bit stores to this block are as broken as 64-bit loads. (v3 also
answers that question: `clint_mtimecmp_ld64` vs `clint_mtimecmp_lw`. Unlike
`mtime`, `mtimecmp` is a latch, so the comparison is exact.)

The tick is 1 ms = **27000** `mtime` ticks. `mie.MTIE` and `mstatus.MIE` are
set in `clint_tick_init()`, which runs *before* the PLIC probe; the trap
handler dispatches `mcause & 0xff == 7` to the tick and `== 11` to the existing
PLIC path, and the two coexist. The two places that used to write `mie`
wholesale now `csrs`/`csrc` only `MEIE`, so the timer survives the probe's
teardown.

**Jitter is lateness against an absolute schedule**, not period error: the ISR
compares `mtime` on entry against the deadline the tick was *due* at, and the
next deadline is `deadline + period` — never `now + period` — so the series
cannot drift. If a whole period is missed the ISR resyncs and bumps
`clint_late_count`.

One deliberate consequence: `log_raw()` masks **only `mie.MEIE`**, not
`mstatus.MIE`. A full log line takes milliseconds to clock out of the UART at
115200, and masking globally for that long would make the payload the dominant
source of its own tick jitter. The tick handler touches neither the ring nor
the formatting buffer, so letting MTIP through there is safe — and the number
that comes out is real interrupt latency rather than an artefact of our own
logging. The mailbox ISR, which *does* log, is still excluded.

The first seconds of a run are the all-sources PLIC probe, during which the
payload deliberately claims and masks Linux's interrupts. That is not steady
state, so `min`/`max`/histogram are **zeroed once** when the probe ends;
`clint_stats_reset_tick` records where the honest window starts, and the log
ring still carries the pre-reset numbers.

### 8.6 What to look at, in order

1. **`clint_jitter_min_ns` / `_max_ns` / the histogram.** This is the number the
   whole spike exists to produce. `status` prints the histogram as a bar chart;
   the buckets are `<1 µs, <2, <5, <10, <20, <50, <100, ≥100 µs`. Also check
   `clint_late_count = 0` and `clint_isr_ns_max` (the ISR body itself).
2. **`flags`** — `CLINT_TICKING` must be set. `CMU_MUX_FIXED` says the parent
   mux write took.
3. **`dram64_probe`** — 0 means the IPC ring may use 64-bit accesses to the
   shared window; 1 or 2 means stay 32-bit. Raw values in `dram64_ld_*` /
   `dram64_lw_*` / `dram64_slot`.
4. **`mtime_at_boot`** with `spike_boot_count > 1` — a large non-zero value on a
   warm restart proves the CLINT counter lives outside the little core's reset
   domain and can be a shared timebase.
5. **`clint_mtimecmp_ld64_broken`** — does the 64-bit MMIO defect cover
   `mtimecmp` too?
6. *Then* the DW timer: `dwt_freerun_moved`, `dwt_userdef_moved`,
   `timer_hz_measured`, `dwt_dbg[]`, and `timer_plic_src` / `plic_seen`
   (expect **101** if it fires). **If all of this is still zero the run is
   still a success** — the tick is the deliverable.
7. **Audit the writes**: `status` prints every CMU slot as
   `set … clr … : before -> after` and flags `!! unexpected delta` if any bit
   moved that we did not name. Same for the reset pulse:
   `rst_after` must equal `rst_before`, and `rst_asserted ^ rst_before` must be
   exactly `0x1`.

### 8.7 Running it

```sh
cd /root/little-core
python3 little_core.py selftest            # 314 checks, no hardware needed
python3 little_core.py park                # stop whatever is running
python3 little_core.py load spike.bin      # verified write at phys 0x78000000
python3 little_core.py start
sleep 30
python3 little_core.py status
python3 little_core.py ding 10             # mailbox echo, unchanged from v2
python3 little_core.py regs                # now also dumps 0x91100054, 0x91101020,
                                           # 0x911058AC
```

### 8.8 Rollback

The shared header is append-only, so an older payload under the newer script
still parses and `status` says which version it found.

```sh
cd /root/little-core
python3 little_core.py park
python3 little_core.py load spike_v2.bin   # back to TCSPK002
python3 little_core.py start
# or, all the way back:
python3 little_core.py load spike_v1.bin   # TCSPK001
python3 little_core.py start
```

To leave the board quiet: `python3 little_core.py park` and stop there.
To undo the carve-out entirely, see §4.1's `fw_setenv` rollback.

**What rolling back does *not* undo:** the CMU write. `0x91100050` bit 7 stays
cleared and bits 3/13 stay set until something else changes them or the board
is power-cycled — v2 will simply set bit 7 again on its next start, putting
`timer0_clk` back on the dead pad. Nothing else in the system uses
`timer0_clk`, so this is inert either way. The reset pulse is self-undoing by
construction (`rst_after == rst_before`).

---

## 9. v4 (`TCRNG001`) — the first real TC-IPC implementation

> **v4's doorbell map is wrong in both directions.** IPC_SPEC amendment 13,
> measured on the board, moved the outgoing doorbell to dev0 **R2M**
> `0x91104018` and the incoming one to dev1 **M2R** `0x9110402C`. Everything
> else in this section — framing, rings, telemetry, lifecycle, the test
> procedure — is unchanged and still current. **§10 is the delta**; read it
> before running anything. `tc_ring.bin` now builds v5 (`TCRNG002`); the v4
> binary is preserved as `tc_ring_v4.bin` in the deploy directory.

v1–v3 were diagnosis. v4 is the transport: it implements **TC-IPC v2**
([`../IPC_SPEC.md`](../IPC_SPEC.md), including the 2026-08-23 amendments) on the
little side, so the xelixir agent (`crates/dno2_agent/src/tc_ipc.rs`) has
something real to attach to. The spike debug window at `0x7FF00000` is still
there, still append-only, still running the CLINT tick and its jitter
statistics — that tick is now the payload's live health metric *and* the sample
clock for the demo telemetry stream.

`spike.bin` (v3) is untouched and still builds. The two payloads share
`start.S` and `link.ld`, both load at `0x78000000`, and only one runs at a time.

### 9.1 Scope

**In v4:**

| | |
|---|---|
| IPC window | header + 3 SPSC byte rings at `0x7F000000`, published with the §9 init-ownership sequence |
| Framing | §4: `u16 len \| u16 type \| u32 seq \| payload \| pad8`, attempt-monotonic `seq`, SKIP with the amendment-12 fullness rule |
| Block framing | §5: 24-byte block header, one IPC message = one block |
| Doorbells | §7: out on IPI **device 0** M2R, in on IPI **device 1** R2M, `consumer_state` idle-flag handshake, `fence iorw,iorw` before every INTSET, INTCLR-once + full drain |
| Control | §6/§8: HELLO on init, HELLO_ACK recognised, TIME_SYNC answered **first thing** in the doorbell handler, LOG_TEXT for key events, FAULT + header slots on a trap, 100 ms keepalive NOP, `little_heartbeat` at 100 Hz |
| Telemetry | type `0x0010`: 4 channels × u16 × 1 kS/s, sine / triangle / sawtooth / counter, block-framed on L2R_BULK, ~8 KB/s |
| Consumer | R2L drained to empty; control types handled, `0x0100–0x03FF` skipped-and-counted (xelixir has not published concrete IDs yet), anything else skipped-and-counted |

**Not in v4, deliberately:**

* **GPIO / edge events (type `0x0300`)** — there is nothing wired to the board's
  pins yet, so an implementation could not be tested and would only be a
  liability. The block discipline it needs is already proven by the telemetry
  stream.
* **Bus emulation (`0x0200`–`0x0203`)** — waiting on xelixir's concrete type IDs
  and a `BUS_CFG` table format (IPC_SPEC §10).
* **The DW APB timer.** Run 3 measured its input at ~50 MHz where the divider
  implies 12.5 MHz, and the CLINT is the tick source regardless. v4 therefore
  does not bring it up at all — see the register-map delta below.
* **STATS (`0x0006`).** Everything it would carry is already in the descriptors
  and in the debug header.

### 9.2 Register-map delta vs v3

The only **new** MMIO in v4 is the IPI **device 1** register block. Everything
else in v4's map is a subset of v3's:

| | v3 (`spike.bin`) | v4 (`tc_ring.bin`) |
|---|---|---|
| IPI dev 0 `0x91104000..27` | yes (both halves) | yes — M2R is our outgoing doorbell; R2M stays enabled purely as a **stray probe** |
| IPI dev 1 `0x91104028..4F` | — | **NEW**: `R2M_INTEN 0x9110403C`, `R2M_INTSET 0x91104040` (Linux writes), `R2M_INTCLR 0x91104044` (we ack), `R2M_INTSTS 0x91104048`, `R2M_INTERR 0x9110404C` |
| CMU `0x91100050` / `0x91100054` | read-modify-write of 3 bits | **not touched at all** |
| Reset block `0x91101020` | one bit pulsed | **not touched at all** |
| DW timer `0x91105800..` | full bring-up | **not touched at all** |
| PLIC | *all* sources enabled for a 3 s probe | only sources **109–112**, in context 0, for the whole run |
| CLINT `0x0F0400BFF8` / `0x0F04004000` | 32-bit only | unchanged, 32-bit only |
| UART2 `0x91402000` | best-effort log | unchanged, but v4 logs ~2 lines/second |
| Window | `0x7FF00000..0x7FF04FFF` | plus `0x7F000000..0x7F43FFFF` (IPC) |

> **The address the brief got wrong.** The task brief (and IPC_SPEC §7 before
> amendment 1) gave our incoming-ack address as `0x9110403C`. By the mailbox
> register map — dev stride `0x28`, R2M half at `dev_base + 0x14`, and within a
> half `INTEN/INTSET/INTCLR/INTSTS/INTERR` at `+0x00/04/08/0C/10` — `0x9110403C`
> is dev1 **`R2M_INTEN`**. Acking there would have cleared the enable and never
> the interrupt: a silent storm. v4 acks at **`0x91104044`**, and both
> `payload_ring.c` and `little_core.py selftest` assert every one of these
> addresses as a literal.

> **INTSET/INTCLR values.** Amendment 6 says write `1 << line`, i.e. `0x1`.
> RESEARCH.md §3.2 reads the vendor code as writing the *line number*, and spike
> v3 demonstrably rang the doorbell writing `0` — which a pure bitmask would
> have made a no-op. Writing `0x1` is self-consistent under **both** readings,
> which is why `0x1` is what both sides use. The payload additionally scans all
> 16 INTSTS line counters instead of only line 0, and auto-detects the INTCLR
> encoding the first time a clear provably does nothing — so it is immune to the
> ambiguity either way. `little_core.py status` reports the verdict:
> `ipc_intclr_flips == 0` with a non-zero `ipc_doorbell_rx` confirms the bitmask
> reading on silicon and closes the open item.

MMIO audit, the same discipline as v1–v3 — every peripheral address reachable
from the binary, straight out of the disassembly:

```sh
make audit          # or: grep -ohE '0x9[0-9a-f]{7}' tc_ring.dis | sort -u
```

The allowed set is exactly: `0x91104000`–`0x9110404F` (IPI devices 0 and 1) and
`0x91402000`–`0x9140201F` (UART2). Anything else in that output is a bug.

### 9.3 Build

```sh
cd firmware/boards/k230-canmv/little-core-rt/spike
make                 # both payloads
make tc_ring         # v4 only  -> tc_ring.{elf,bin,dis,map}
make spike           # v3 only  -> spike.{elf,bin,dis,map}
```

Same toolchain as v3 (Ubuntu/WSL `riscv64-linux-gnu-gcc` 13.x, `-Werror` clean,
no libc, no libgcc). `tc_ring.bin` is ~9.5 KiB — comfortably under the 128 KiB
budget, and smaller than v3 because the DW timer diagnosis is gone.

Host-side unit tests, no board required:

```sh
python3 little_core.py selftest      # 1360 checks: header parsers, TC-IPC
                                     # framing round-trips, SKIP fullness
                                     # vectors, block/HELLO/TIME_SYNC layouts,
                                     # doorbell addresses
```

### 9.4 Test procedure — stage 1, `little_core.py` alone

This stage needs **no Rust**, no `tc_ipc.rs`, nothing from xelixir. It is the
gate the payload must pass before their side is worth wiring up.

```sh
# on the board, as root, in /root/little-core
python3 little_core.py park                 # quiesce whatever was running
python3 little_core.py load tc_ring.bin     # NOTE: tc_ring.bin, not spike.bin
python3 little_core.py start

python3 little_core.py status               # v4 block at the bottom
```

Expect, within a second of `start`:

* `version = 4`, `build_id = TCRNG001`, flags include `RUNNING|IPC_UP|CLINT_TICKING`;
* `clint_tick_count` climbing at 1 kHz with the run-3 jitter profile (mean
  ~0.5 µs, max ~1.2 µs) — if this degrades, the transport is stealing time from
  the tick and that is a bug, not a tradeoff;
* `ipc_hello_sent = 1`, `ipc_prio_sent` climbing at ~10/s (the keepalive),
  `ipc_bulk_blocks` climbing at ~100/s.

```sh
python3 little_core.py ipc                  # the window itself
```

Expect: `magic = 0x54434950`, `version = 2`, `flags = 0x0001 LITTLE_UP`,
`little_feature` with `TIMESYNC|LOG_TEXT|BLOCK_FRAMING|SYNTH_TELEMETRY|…`, three
descriptors at `0x100/0x140/0x180` with the right `buf_off`/`size`, and the
L2R_PRIO tail showing the decoded `HELLO` (92 bytes, tag `TCRNG001`) plus
`LOG_TEXT`, and the L2R_BULK tail showing decoded 24-byte block headers with
`period=27000 n=10 nch=4 fmt=u16le chmap=0x000F` and sensible sample values.

`L2R_BULK`'s `head` climbs and its `tail` does **not** — nothing is consuming it
yet. That is correct: at ~8 KB/s the 4 MiB ring takes ~8 minutes to fill, after
which `dropped_msgs` starts counting and `seq` (which is attempt-monotonic) keeps
advancing so the eventual consumer sees exactly where the hole is. If you want a
long soak, run `ipc` occasionally rather than leaving it unconsumed for hours.

```sh
python3 little_core.py ipc-nop 4            # cheapest liveness proof
python3 little_core.py ipc-hello            # attach: session_count++, flags.bit1
python3 little_core.py ipc-ding 16          # TIME_SYNC round trips
```

* `ipc-nop` must report the ring drained, i.e. R2L `head == tail`.
* `ipc-hello` must flip `flags` to `LITTLE_UP|LINUX_UP` and, on the next
  `status`, set `IPC_HELLO_ACK` and `ipc_linux_up = 1`.
* `ipc-ding` must report `lost = 0`, `R2M_INTERR = 0`, and a **payload
  turnaround** (the `rx_ticks → tx_ticks` interval the payload itself measured)
  in the low tens of microseconds. The Linux-side round trip will be far larger
  and far noisier — that is Python and the scheduler, not the transport.

Failure triage:

| symptom | look at |
|---|---|
| `ipc` says magic is wrong | payload not started, or `load` wrote the wrong file |
| `flags.bit0` clear | payload trapped during init — check `status` for `trap_count` |
| `ipc-nop` does not drain | doorbells not arriving *and* the poll path is wedged; check `ipc_doorbell_rx`, `ipc_stray_dev0`, `ipc_db_rx_plic` |
| `ipc_stray_dev0` climbing | v4 reading: the doorbell is landing on IPI device **0**, not device 1 — a Linux-side address bug. **On v5 this field is the total of the two stray probes; read `ipc_stray_d1_r2m` / `ipc_stray_d0_m2r` instead (§10.3).** |
| `ipc_doorbell_rx` climbs but `ipc_db_rx_plic` stays 0 | the PLIC line is not reaching us; the payload is running entirely off its poll path, which works but adds up to 1 ms of latency |
| `ipc_intclr_flips > 0` | the mailbox SET/CLEAR registers take the *line number*, not a bitmask — tell xelixir, and amend IPC_SPEC §7 |
| `ipc_r2l_resync > 0` | R2L framing was corrupted — a producer bug on the Linux side, or the carve-out is wrong and something else owns that memory |
| `trap_count > 0`, `IPC_FAULT` set | the payload trapped and parked by design; `mcause/mepc/mtval` are in both headers and in the FAULT message |

### 9.5 Test procedure — stage 2, with `tc_ipc.rs`

Prerequisite, and it is a correctness prerequisite rather than a memory-budget
preference: the kernel must be booted with `mem=1920M` (or an equivalent
carve-out) so `/proc/iomem` shows `00060000-77ffffff : System RAM` and the
window is **not** System RAM. `tc_ipc.rs` refuses to attach otherwise, and it is
right to. See IPC_SPEC §1.

1. Start the payload exactly as in stage 1 and confirm `little_core.py ipc` is
   clean. Do not skip this: it separates "the payload is broken" from "the agent
   is broken" in one command.
2. Start the agent. It must validate `magic`/`version`/`flags.bit0`, read
   `little_boot_count` twice, bump `linux_session_count`, set `flags.bit1`, and
   send `HELLO_ACK` — the same sequence `ipc-hello` performs.
3. Watch `/proc/interrupts` for a new count on PLIC source **109** (Linux's L2R
   doorbell) while `ipc_doorbell_tx` climbs on our side. This closes IPC_SPEC
   §10's first open item.
4. The agent should see: one `HELLO`, a `LOG_TEXT` banner, a `NOP` keepalive
   every 100 ms whenever PRIO is otherwise idle, and ~100 telemetry blocks per
   second on BULK with `seq_block` strictly incrementing by 1.
5. Once the agent is draining BULK, `little_core.py ipc` must show its `tail`
   tracking `head` — but note the two tools are then both walking the same ring;
   `ipc` never advances a `tail` it does not own, so it is safe to run alongside
   the agent.

`little_core.py` and `tc_ipc.rs` can coexist for read-only inspection. They must
**not** both produce on R2L: `ipc-nop`, `ipc-hello` and `ipc-ding` write R2L's
`head`, which belongs to whoever is acting as the Linux-side producer. Stop the
agent, or accept the interleaving, before using them.

### 9.6 Rollback matrix

Every earlier payload is preserved and each is a single `load` away. Nothing v4
does needs undoing: it writes no CMU register, pulses no reset line, and leaves
no state outside the two windows and the mailbox enables.

| goal | command |
|---|---|
| stop everything | `python3 little_core.py park` |
| back to v3 (CLINT tick + DW timer diagnosis) | `park` → `load spike_v3.bin` → `start` (`spike.bin` is the same bytes, kept under its original name) |
| back to v2 | `park` → `load spike_v2.bin` → `start` |
| back to v1 | `park` → `load spike_v1.bin` → `start` |
| forward to v4 | `park` → `load tc_ring.bin` → `start` |
| undo the carve-out entirely | §4.1's `fw_setenv` rollback |

Notes on what survives a rollback:

* The **debug header is append-only**, so a v3 payload started after v4 simply
  writes `version = 3` and the v4 block goes stale. `little_core.py status`
  keys off `version` and stops printing the v4 block, so there is nothing to
  clean up.
* The **IPC window is not cleared** by rolling back to v3 — v3 does not know it
  exists. A subsequent v4 start zeroes and republishes it from scratch (§9 init
  ownership), so a stale window can never be mistaken for a live one: `flags` is
  zeroed before `magic` is rewritten, and `little_boot_count` increments.
* The **mailbox enables** stay on. They are enables, not sources; nothing rings
  a doorbell that no one sends.
* The v3-era **CMU write** noted at the end of §8 is still the one piece of
  system state a rollback does not undo — but only v2/v3 write it at all, and v4
  never touches it, so going *forward* to v4 changes nothing there either.

---

## 10. v5 (`TCRNG002`, `tc_ring.bin`) — the doorbell direction map, corrected

v5 is v4 with one change and its consequences: **the doorbell halves were
backwards, in both directions.** Everything else — the rings, the framing, the
telemetry stream, the CLINT tick, the lifecycle — is byte-for-byte the v4 logic.

### 10.1 The hardware finding (IPC_SPEC amendment 13)

Measured by the Linux side with the phase-2 kernel driver, on the board:

* The **M2R / R2M half selects which core gets interrupted**, not which core is
  allowed to write. `M2R` interrupts the **little** core; `R2M` interrupts
  **Linux**. Either core may write either half.
* Driving dev0 `M2R_INTSET` at **113 rings/s**, with `M2R_INTSTS` reading
  `0x0C`, **no PLIC source in 0..223 ever pended for Linux.** The M2R half does
  not reach the big cluster at all.
* Spike v3's celebrated **PLIC source 109** was the little core hearing its
  *own* dev0 `M2R` write — a self-interrupt, not an answer from Linux. That
  datum therefore says nothing about which source carries the incoming line,
  and the PLIC question is **open again**.

Both directions move:

| direction | device / half | INTEN | INTSET (producer) | INTCLR (consumer acks) | INTSTS | INTERR |
|---|---|---|---|---|---|---|
| little → Linux | dev 0, **R2M** | `0x91104014` | **`0x91104018`** (us) | **`0x9110401C`** (Linux) | `0x91104020` | `0x91104024` |
| Linux → little | dev 1, **M2R** | `0x91104028` (us) | **`0x9110402C`** (Linux) | **`0x91104030`** (us) | `0x91104034` | `0x91104038` |

The value written is unchanged: **`0x1`** on both sides, in both directions.

### 10.2 Register-map delta vs v4

Audited from `tc_ring.dis` by resolving every `lui`/`addi`/`slli` base and
listing every load and store that lands in the mailbox page:

| address | half | v4 | v5 |
|---|---|---|---|
| `0x91104000` | dev0 `M2R_INTEN` | write | — |
| `0x91104004` | dev0 `M2R_INTSET` | write | — |
| `0x9110400C` | dev0 `M2R_INTSTS` | — | **read** (stray probe) |
| `0x91104010` | dev0 `M2R_INTERR` | read | — |
| `0x91104014` | dev0 `R2M_INTEN` | write | write (produce-half mirror) |
| `0x91104018` | dev0 `R2M_INTSET` | — | **write** (our doorbell) |
| `0x91104020` | dev0 `R2M_INTSTS` | read+clear (probe) | — |
| `0x91104024` | dev0 `R2M_INTERR` | — | **read** |
| `0x91104028` | dev1 `M2R_INTEN` | — | **write** |
| `0x91104030` | dev1 `M2R_INTCLR` | — | **write** (our ack) |
| `0x91104034` | dev1 `M2R_INTSTS` | — | **read** |
| `0x91104038` | dev1 `M2R_INTERR` | — | **read** |
| `0x9110403C` | dev1 `R2M_INTEN` | write | — |
| `0x91104044` | dev1 `R2M_INTCLR` | write (v4's ack) | — |
| `0x91104048` | dev1 `R2M_INTSTS` | read | **read** (stray probe) |
| `0x9110404C` | dev1 `R2M_INTERR` | read | — |

**No v5 write remains to dev0 `M2R_INTSET` or anywhere in the dev1 `R2M` half.**
Nothing outside the mailbox page changed; v5's map is otherwise identical to
v4's, which was already a strict subset of v3's.

### 10.3 The abandoned halves are watched, not written

A Linux side still built against the v4 map would ring dev1 `R2M`, and the two
sides would go **symmetrically deaf** with no error anywhere. So the payload
reads — never writes — the INTSTS of both halves it gave up, once per doorbell
service:

| header | meaning |
|---|---|
| `+0x3D0 ipc_stray_d1_r2m` / `+0x3D4 …_sts` | dev1 `R2M_INTSTS` seen non-zero: **the peer is stale, rebuild it** |
| `+0x3D8 ipc_stray_d0_m2r` / `+0x3DC …_sts` | dev0 `M2R_INTSTS` seen non-zero: a spike-era tool is ringing, or v4-era doorbells were never drained |
| `+0x37C ipc_stray_dev0` | v4's field, kept live as the **total** of the two so an old reader still sees trouble |

It cannot ack what it does not own, so a stuck level on one of those halves
would storm the PLIC claim loop. Guard: an IPI source that claims
`TCIP_PLIC_DRY_LIMIT` (16) times in a row while dev1 `M2R` drains **nothing**
is masked and reported — `+0x3E0 ipc_plic_unproductive`, `+0x3E4
ipc_plic_ipi_masked` (bit *k* = source 109+*k*). A genuine burst never produces
more than one or two dry claims in a row, because a drain takes every coalesced
doorbell at once. If the guard ever fires the transport keeps working by
polling, and `little_core.py status` says so in one line.

### 10.4 Two more register facts, from the same run

* **Amendment 14 — `INTEN` bit 1 is a counter RESET.** Writing `0x00010003`
  zeroes INTSTS *permanently* while doorbells keep arriving; `0x00010001`
  restores counting. That half is measured and stands, and the two-write init
  sequence v3 inherited from the vendor driver is a **reset-then-enable**
  idiom.
  **RETRACTED (amendment 17, §10.10):** the claim in this bullet that "there
  is no per-line enable bit — bit 16 is the device IRQ enable and that is all"
  is wrong. `INTEN` bits `31..16` **are** a per-line enable mask; bit 16 is
  line 0's enable and bit **0** is the device gate. That retracted sentence is
  precisely the bit v5 needed and did not have.
* **Amendment 15 — `INTERR` has no write-clear.** `0x2`, `0xFFFFFFFF` and `0x0`
  are all no-ops; the value survives an `rmmod`, and a reboot clears dev0's but
  not dev1 `R2M`'s. `mailbox_err_m2r` / `mailbox_err_r2m` are therefore
  **diagnostic-only** mirrors, and the "`INTERR == 0`" acceptance criterion is
  evaluable **only from a clean boot** on a v5 build. A non-zero value on a warm
  system is residue, not a live under-run.

### 10.5 Debug header — the v5 block

Append-only after v4's `0x3CF`, so every v4 offset is untouched and a v4 reader
still parses a v5 header. `TC_VERSION_RING` is now **5**; `little_core.py`
accepts `1..5` and prints the v5 block only when `version >= 5`.

| offset | field |
|---|---|
| `0x3D0`–`0x3DF` | the two stray counters and their last INTSTS values (§10.3) |
| `0x3E0` | `ipc_plic_unproductive` |
| `0x3E4` | `ipc_plic_ipi_masked` |
| `0x3E8` / `0x3EC` | `ipc_produce_inten` / `ipc_consume_inten` — the INTEN values actually written |
| `0x3F0` / `0x3F4` / `0x3F8` | `ipc_db_out_addr` / `ipc_db_in_sts_addr` / `ipc_db_in_clr_addr` — the live doorbell addresses, self-describing |
| `0x3FC` | `ipc_map_rev` = **13** |

`0x3F0`..`0x3FC` exist so a mismatched pair is diagnosable **without a
rebuild**: `little_core.py status` compares what the payload publishes against
what the tool would ring and says which of the two is stale.

> **Where these offsets live (consumer feedback).** Every offset in this table,
> `0x3F0`..`0x3FC` included, is relative to the **DEBUG zone base
> `0x7FF00000`** — the self-describing map fields are read at
> `0x7FF003F0`..`0x7FF003FC`. They are **not** in the IPC window, and reading
> `0x3F0` off the IPC window base gets you ring payload bytes that happen to
> parse as plausible addresses. A reader that got `ipc_map_rev` from the wrong
> base is the single most likely cause of a bogus "map rev mismatch" report.

### 10.6 Linux-side changes (`little_core.py`)

* `ipc-hello` / `ipc-ding` / `ipc-nop` stand in for the Linux side, so they now
  ring **dev1 `M2R_INTSET` `0x9110402C`** and touch dev1 `R2M` nowhere.
  `selftest` asserts that by intercepting the register write.
* `ding` (the spike-era probe) **refuses to run against a v5 payload**: it rings
  `0x91104018`, which is now the payload's own outgoing doorbell. Use
  `ipc-ding`.
* `regs` dumps both halves of both devices, labelled `d0`/`d1`.
* `ipc-ding` prints both halves' INTSTS/INTERR and the amendment-15 caveat.

### 10.7 Open items this run should settle

1. **Which PLIC source** carries the incoming line now that it is dev1 `M2R`.
   All four of 109–112 stay enabled in context 0; read `ipc_plic_src_count[]`
   and `ipc_plic_first_src`. ~~Expect the 109 or 111 family — do not assume.~~
   **Superseded by §10.10:** the source is per device, `109 + devn`, so expect
   **110**. Still reported rather than assumed.
2. **Does the producer need `INTEN` on its own half?** Unknown. v5 writes dev0
   `R2M_INTEN 0x91104014`, mirroring what v4 did for its produce-half, rather
   than changing two things at once. One run with that write removed settles it.
3. **`INTERR` from a clean boot** — the first v5 run on a freshly booted board
   is the only chance to read those two registers as a real signal (§10.4).

### 10.8 Running it

```sh
make tc_ring                                   # v5 -> tc_ring.{elf,bin,dis,map}
python3 little_core.py park
python3 little_core.py load tc_ring.bin
python3 little_core.py start
python3 little_core.py status                  # expect version = 5, TCRNG002
python3 little_core.py ipc-hello
python3 little_core.py ipc-ding 20
```

Success looks like: `version = 5`, `build_id = TCRNG002`, `map rev 13`, the
out/in addresses matching the table in §10.1, `ipc_doorbell_rx` climbing with
`ipc-ding`, **both stray counters at 0**, and exactly one of `ipc_plic_srcs`
non-zero. Both stray counters at zero is the proof that the two sides agree on
the map; a non-zero `ipc_stray_d1_r2m` means the Linux side is a v4 build.

### 10.9 Rollback

`tc_ring_v4.bin` is preserved in the deploy directory: `park` →
`load tc_ring_v4.bin` → `start` restores the v4 payload exactly, and its
`version = 4` makes `little_core.py` stop printing the v5 block. Note that a v4
payload will **not** hear a v5 Linux side and vice versa — amendment 13 is
interop-critical, and both sides must move together.

---

## 10.10 v6 (`TCRNG003`, `tc_ring.bin`) — the line-0 fix

v6 is **one constant**. The doorbell value written to `INTSET` (and the value
the payload writes to `INTCLR` to ack) changes from `0x1` to `0x0`. Every
address is unchanged, both `INTEN` values are unchanged, the rings, the
telemetry and the fence discipline are untouched.

### What was wrong

Sources-only research on 2026-08-24 (`../RESEARCH.md`, section
"Mailbox→PLIC link") read the vendor Linux `ipcm` driver, the vendor RT-Smart
driver, `k230.dtsi` and NuttX's `k230_ipi.{c,h}` / `k230_rptun.c`, and settled
the two encodings that had been ambiguous since v1:

* **`INTSET` / `INTCLR` take a plain LINE NUMBER, 0..15** — not a bitmask —
  and **`0` is a valid line**. NuttX says so in words (`k230_ipi.h:53-70`) and
  writes the bare number (`k230_ipi.c:155`); vendor RT-Smart clears with all
  sixteen values `0..15` in a loop (`platform_riscv_rtsmart.c:69-71`), which is
  only meaningful for an index; and both vendor ends ring with `0`.
* **`INTEN` bits `31..16` are a per-line enable mask** (bit `16+L` enables line
  `L`), bit 1 resets the counters, bit 0 is the **device** interrupt enable —
  the gate onto PLIC source `109 + devn` (`k230_ipi.h:53-70`,
  `k230_ipi.c:127-129`).

Put together: v5's steady `INTEN = 0x00010001` enabled **line 0**, while v5's
doorbell value `0x1` rang **line 1**, whose enable (bit 17) nobody ever set.
An unenabled line still increments its 2-bit `INTSTS` counter — which is why
the transport worked flawlessly on the polling path — but contributes nothing
to the device's interrupt output, so the PLIC input never asserted and no claim
was ever possible. The reported `INTSTS` progression `0x08 → 0x0C` is line 1's
counter at bits `[3:2]` going 2 → 3, i.e. already **saturated**; under the old
"free-running counter" reading that sequence was inexplicable.

`BUILD_K230.md`'s conclusion that PLIC sources 109–112 are "not connected on
this part" is therefore also wrong, and is withdrawn: v2/v3 got a real claim on
109 exactly once, by ringing value `0` from U-Boot (`mw.l 0x91104018 0`).

### Retraction

The statement in §3 and §10.4 of this document that **"there is no per-line
enable bit"** (IPC_SPEC amendment 14's inferred half) is **retracted** by
IPC_SPEC amendment 17. Amendment 14's *measured* half — bit 1 is a counter
reset — stands unchanged, as does the reset-then-enable init idiom. Only the
inference drawn beyond the measurement was wrong.

### What changed in the tree

| file | change |
|---|---|
| `tc_ipc.h` | `TCIP_IPI_VAL` is now `TCIP_IPI_LINE` = **`0x0`** (was `1 << line` = `0x1`); new `TCIP_IPI_LINE_MASK`, used **only** as `mask << 16`; `TCIP_INTEN_{RESET,STEADY}` re-expressed as `(LINE_MASK << 16) \| …` — same bytes, correct meaning; encoding and PLIC comments rewritten |
| `payload_ring.c` | tag `TCRNG003`, `build_id 0x00060001`, `ipc_map_rev = 14`; `g_intclr_enc` now **starts at 0** (line-number encoding) instead of 1; banner prints line, ring value and `INTEN`; new `_Static_assert`s pin `TCIP_IPI_VAL == 0x0`, `TCIP_INTEN_STEADY == 0x00010001`, `TCIP_INTEN_RESET == 0x00010003` |
| `little_core.py` | v6; rings `0x0`; `TCIP_MAP_REV = 14`; decodes the published `INTEN` into mask / reset / device-enable and warns if the line it rings is not enabled; warns on any `ipc_rx_line_mask` other than `0x0001`; selftest vectors updated (doorbell value `0x0`, `INTCLR` value `0x0`, line-0 counter at bits `[1:0]`) |
| `../IPC_SPEC.md` | amendment 6 rewritten to its final form; amendment 14 corrected; amendments **16** and **17** added; §7 gains the `INTEN` layout table and the `109 + devn` PLIC table |

The bytes on the bus that did **not** change are worth stating: `INTEN` is still
`0x00010003` then `0x00010001` on dev1 `M2R_INTEN 0x91104028` and dev0
`R2M_INTEN 0x91104014`; the outgoing store is still to `0x91104018` and the ack
still to `0x91104030`. Disassembly of `tc_ring.elf` shows the doorbell as a
literal `sw zero, 24(a5)` with `a5 = 0x91104000`.

### Expected first-run outcome

```sh
make tc_ring                                   # v6 -> tc_ring.{elf,bin,dis,map}
python3 little_core.py park
python3 little_core.py load tc_ring.bin
python3 little_core.py start
python3 little_core.py status                  # expect version = 5, TCRNG003
python3 little_core.py ipc-hello
python3 little_core.py ipc-ding 20
```

Success looks like everything v5 already produced, **plus** the interrupt path:

* `build_id = TCRNG003`, `map rev 14`, `INTSET value=0x0`, `lines seen=0x0001`;
* `ipc_plic_srcs` with **exactly one non-zero entry, and it is 110**
  (`ipc_plic_srcs[110-109]`), because the source is `109 + devn` and we consume
  dev1. `ipc_plic_first_src = 110`;
* `via PLIC` (`ipc_db_rx_plic`) **climbing with `ipc-ding`** — doorbells
  arriving as real PLIC claims, not only through the poller. This is the whole
  point of the run: v5's `ipc_db_rx_plic` was 0 forever;
* `ipc_plic_ipi_masked = 0` and `ipc_plic_unproductive = 0`;
* `ipc_intclr_flips = 0` — the encoding was right from the first ack. A flip
  to `1` would falsify the vendor sources and must be reported before anything
  else here is believed;
* both stray counters still 0; on the Linux side, source **109** appearing in
  `/proc/interrupts` for the ipcm node.

**Do not judge this by `INTSTS`.** Line 0's counter lives at bits `[1:0]`, and
the payload's drain consumes a doorbell within microseconds, so Linux sampling
even 300 ms later reads `0x00000000`. Judge it by `ipc_doorbell_rx` and
`ipc_db_rx_plic`.

If `ipc_db_rx_plic` stays 0 with everything else nominal, the enable-mask theory
is falsified outright and the next step is E4/E5 in `../RESEARCH.md` §E — not
another guess at the ring value.

### 10.10.1 Rollback

| restore | how | notes |
|---|---|---|
| **v5** (`TCRNG002`) | `park` → `load tc_ring_v5.bin` → `start` | preserved in the deploy directory. Reverts to the line-1 doorbell: the transport keeps working, the PLIC path goes dead again. `little_core.py` v6 still rings line 0, which a v5 payload's drain scan **does** hear (it scans all 16 lines), so the pair stays interoperable in the polling sense |
| **v4** (`TCRNG001`) | `park` → `load tc_ring_v4.bin` → `start` | pre-amendment-13 map; **not** interoperable with any v5/v6 Linux side |
| source | revert `tc_ipc.h` + `payload_ring.c` | the fix is one constant plus comments |

---

## 10.11 v7 (`TCRNG004`, `tc_ring.bin`) — the outbound doorbell moves to dev2 `M2R`

v7 is **one address**: the outgoing doorbell store moves from dev0 `R2M_INTSET`
`0x91104018` to dev2 `M2R_INTSET` **`0x91104054`**, and the payload stops
writing `INTEN` on the half it produces into. IPC_SPEC **amendments 18 and 19**,
measured on the board by the Linux team on 2026-08-24 (`../RESEARCH.md`,
"Mailbox: only M2R halves interrupt").

### 10.11.1 The two-faults post-mortem

The outbound doorbell was broken **twice, independently**, which is why fixing
one at a time kept producing "the counters move and nothing happens":

| fault | what was wrong | fixed in | status |
|---|---|---|---|
| **line** | v5 rang value `0x1` = **line 1**, whose enable (INTEN bit 17) nobody ever set. Line 1's 2-bit INTSTS counter moved, so the polling transport worked flawlessly, while the device's interrupt output stayed dead | **v6** (`TCRNG003`), value `0x0` = line 0 | **CONFIRMED CORRECT on silicon.** The Linux team's line fix held on the outbound counter path. Necessary — just not sufficient |
| **half** | v3/v4 rang dev0 `M2R` (which interrupts *us* — the spike's famous PLIC 109 was its own echo); v5/v6 rang dev0 `R2M`, which interrupts **nobody**: no `R2M` half has a PLIC output at all | **v7** (`TCRNG004`), dev2 `M2R` | fixed here |

Amendment 13's *observations* all survive; only its *explanation* is retracted.
dev0 `M2R` really did fail to reach Linux — but not because "M2R is the little
core's half". It failed because **Linux had not enabled source 109 in its own
PLIC context while the little core had.** The half is not directional: only
`M2R` has an output, at `source = 109 + devn`, and it belongs to whichever core
enabled that source. Which side listens is a PLIC-enable decision, full stop.

Amendment 19 is the mirror-image trap: `INTEN` gates the interrupt output **for
the listener**. A half whose own `INTEN` is `0` still counts in INTSTS and never
asserts. So v6's habit of mirroring `INTEN` onto its produce half (dev0
`R2M_INTEN 0x91104014`) achieved exactly nothing, and doing the same thing on
dev2 would now be active interference with Linux's driver. v7 writes `INTEN` on
**one** half: dev1 `M2R 0x91104028`, the half it consumes.

Their proof run on the new half: dev2 `M2R`, line 0, value 0 → **200 INTSETs =
200 IRQs = 200 acks, 0 spurious**, PLIC source **111**; doorbell → userspace wake
min 50.1 / median 55.4 / p90 77.0 / max 129.6 µs (a Python harness sits inside
every sample, so the transport is better than that).

### 10.11.2 The map

| direction | device / half | INTEN (consumer) | INTSET | INTCLR | INTSTS | INTERR | PLIC |
|---|---|---|---|---|---|---|---|
| little → Linux | dev **2** `M2R` | `0x91104050` **(Linux)** | **`0x91104054`** (payload, `sw zero`) | `0x91104058` (Linux) | `0x9110405C` | `0x91104060` | **111**, Linux's |
| Linux → little | dev **1** `M2R` | `0x91104028` **(payload)** | `0x9110402C` (Linux) | `0x91104030` (payload) | `0x91104034` | `0x91104038` | **110**, ours |

The payload's **entire** interaction with device 2 is one 32-bit `sw zero` to
`0x91104054`. It does not write `INTEN` there, does not ack, does not even read
INTSTS — only `INTERR 0x91104060`, read-only, as a diagnostic mirror.

### 10.11.3 Register-map delta vs v6

Audited the same way as §10.2 — every `lui`/`addi`/`slli` base in `tc_ring.dis`
resolved, then every load and store landing in `0x91104000`–`0x91104FFF` listed:

| address | half | v6 | v7 |
|---|---|---|---|
| `0x9110400C` | dev0 `M2R_INTSTS` | read (stray probe) | read (stray probe) |
| `0x91104014` | dev0 `R2M_INTEN` | write (produce-half mirror) | **—** (amendment 19) |
| `0x91104018` | dev0 `R2M_INTSET` | **write** (our doorbell) | **—** (amendment 18) |
| `0x91104020` | dev0 `R2M_INTSTS` | — | **read** (new stray probe) |
| `0x91104024` | dev0 `R2M_INTERR` | read | **—** |
| `0x91104028` | dev1 `M2R_INTEN` | write ×2 | write ×2 (unchanged) |
| `0x91104030` | dev1 `M2R_INTCLR` | write (our ack) | write (our ack) |
| `0x91104034` | dev1 `M2R_INTSTS` | read | read |
| `0x91104038` | dev1 `M2R_INTERR` | read | read |
| `0x91104048` | dev1 `R2M_INTSTS` | read (stray probe) | read (stray probe) |
| `0x91104054` | dev2 `M2R_INTSET` | — | **write** (`sw zero`, our doorbell) |
| `0x91104060` | dev2 `M2R_INTERR` | — | **read** |

**v7 issues no store anywhere in device 0.** The complete store set in the
mailbox page is three addresses: `0x91104028` (INTEN ×2), `0x91104030` (ack) and
`0x91104054` (doorbell). `0x91104050` never appears as a store target — the
`little_core.py selftest` scans `payload_ring.c` and fails if it ever does.

PLIC context 0 now enables **109, 110 and 112 — not 111.** Enabling 111 would
let the payload claim the doorbell it just sent: the spike's self-interrupt bug
pointed the other way, and this time it would also delay a real consumer. 109
and 112 stay enabled purely as detectors for a peer ringing a stale device.

### 10.11.4 Debug header — the v6 block

`version` moves **5 → 6** because two fields are appended (append-only as
always, so a v5 parser still decodes everything it knew):

| offset | field | meaning |
|---|---|---|
| `0x400` | `ipc_stray_d0_r2m` | times dev0 `R2M_INTSTS` was non-zero — the half v5/v6 rang, and the half a spike-era `ding` still rings |
| `0x404` | `ipc_stray_d0_r2m_sts` | last non-zero value read there |

Repointed within the existing v5 block:

* `ipc_db_out_addr` (`0x3F0`) now reads **`0x91104054`**;
* `ipc_map_rev` (`0x3FC`) now reads **15**;
* `ipc_produce_inten` (`0x3E8`) now reads **0**, which means *"we wrote no INTEN
  on the half we produce into"* — not "we wrote zero". `little_core.py status`
  prints it as `none (amendment 19: the consumer owns INTEN)` and warns if a
  payload reports a non-zero value;
* `mailbox_err_r2m` (`0x0CC`) now mirrors dev2 `M2R_INTERR 0x91104060`. The
  field name is v1-era and frozen; both mirrors are `M2R` halves now.
* `ipc_stray_dev0` (`0x37C`) is the total of all **three** stray counters.

### 10.11.5 Linux-side changes (`little_core.py` v7)

* Constants for dev2 `M2R` (`TCIP_IPI_DEV2`, `0x91104050`–`0x91104060`),
  `TCIP_MAP_REV = 15`, `TCIP_IPI_SRC_LINUX = 111`, `TC_VERSION = 6`.
* **New consumer-side emulation of the kernel driver**, because amendment 19
  makes that our job: `_tcip_consumer_arm()` writes `INTEN 0x91104050` with
  `0x00010003` then `0x00010001` *before listening*, and
  `_tcip_consumer_drain()` scans INTSTS `0x9110405C` (line 0 = bits `[1:0]`,
  all 16 lines scanned) and acks `INTCLR 0x91104058` with the **line number**
  `0x0`, exactly once per doorbell, never speculatively. `ipc-ding` arms, drains
  the backlog, then reports how many doorbells it acked.
* The Linux→little producers (`ipc-hello`, `ipc-ding`, `ipc-nop` → dev1
  `M2R_INTSET 0x9110402C`, value `0x0`) are **unchanged**.
* `ding` (the spike-era probe) still refuses to run against a ring payload; the
  reason is now amendment 18 rather than 13.
* `selftest` gained the dev2 address table, a fake-mailbox exercise of the arm
  and drain paths, a v6-block fixture, and a **source scan of `payload_ring.c`**
  asserting the payload's only `_INTEN` write is `TCIP_D1_M2R_INTEN` and its
  only `_INTSET` write is `TCIP_D2_M2R_INTSET`. **1455 checks, no hardware.**

### 10.11.6 A note on dev0 / source 109

The Linux side can move its inbound to **dev0 `M2R` / PLIC 109** via an `insmod`
parameter; the map is otherwise identical. We default to **dev2 / 111** to keep
109 clear of spike-era tooling, which still rings device 0 (`ding`, and the v1–v3
spike's own echo path) and would otherwise be indistinguishable from a real
doorbell on the same source. Nothing in the payload assumes 111 beyond *not*
enabling it, so switching sides costs one constant in `tc_ipc.h` and one row in
`plic_init()`'s skip test.

### 10.11.7 Running it

```sh
make tc_ring                                   # v7 -> tc_ring.{elf,bin,dis,map}
python3 little_core.py selftest                # 1455 checks, runs anywhere
python3 little_core.py park
python3 little_core.py load tc_ring.bin
python3 little_core.py start
python3 little_core.py status                  # expect version = 6, TCRNG004
python3 little_core.py ipc-hello
python3 little_core.py ipc-ding 20
```

Success looks like everything v6 produced on the polling path, **plus** a live
interrupt in **both** directions:

* `build_id = TCRNG004`, `map rev 15`, `out INTSET=0x91104054`, `INTSET
  value=0x0`, `lines seen=0x0001`, `INTEN written: produce-half=none`;
* `ipc_plic_srcs` with **exactly one non-zero entry, and it is 110** —
  `ipc_plic_first_src = 110`. **111 must never appear**; `status` shouts if it
  does, because that means the payload is claiming its own outbound doorbell;
* `ipc_db_rx_plic` climbing with `ipc-ding` — inbound doorbells arriving as real
  PLIC claims, not only through the poller;
* `ipc-ding` reporting `acked N` on dev2 `M2R` equal to the number of replies —
  outbound doorbells reaching a listener, which is the thing v5 and v6 never
  achieved;
* `ipc_plic_ipi_masked = 0`, `ipc_plic_unproductive = 0`, `ipc_intclr_flips = 0`;
* on the Linux side, source **111** in `/proc/interrupts` for the ipcm node.

**Do not judge this by `INTSTS`** — line 0's counter is bits `[1:0]` and both
consumers drain within microseconds, so a sample even 300 ms later reads
`0x00000000`. Judge it by `ipc_doorbell_rx` / `ipc_db_rx_plic` inbound and by
`ipc-ding`'s ack count outbound.

`ipc_stray_d0_r2m` non-zero is expected the first time on a warm board: those
are leftover counts from a v5/v6 payload on a half nobody drains any more. It is
only a signal if it *keeps climbing* while v7 is running.

### 10.11.8 Rollback

| restore | how | notes |
|---|---|---|
| **v6** (`TCRNG003`) | `park` → `load tc_ring_v6.bin` → `start` | preserved in the deploy directory. Reverts the outbound doorbell to dev0 `R2M` — the transport keeps working, the outbound PLIC path goes dead again, and `little_core.py` v7 warns (`the payload rings 0x91104018, but this tool listens on dev2 M2R`). The inbound direction stays fully interoperable |
| **v5** (`TCRNG002`) | `park` → `load tc_ring_v5.bin` → `start` | additionally reverts to the line-1 doorbell (amendment 16). Polling-interoperable only |
| **v4** (`TCRNG001`) | `park` → `load tc_ring_v4.bin` → `start` | pre-amendment-13 map; **not** interoperable with any v5+ Linux side |
| source | revert `tc_ipc.h` + `payload_ring.c` + `tc_shared.h` | the change is one address, one deleted `INTEN` write, one PLIC skip, plus the appended v6 header block |

---

## 10.12 v8 (`TCRNG005`, `tc_ring.bin`) — the doorbell finally arrives as an interrupt

**Register map: unchanged.** Rev **15**, the same store/load set in `0x91104xxx` as v7 —
stores `0x91104028` (×2, the `INTEN` reset-then-enable), `0x91104030` (INTCLR) and
`0x91104054` (the outbound `sw zero`); loads `0x9110400C`, `0x91104020`, `0x91104034`,
`0x91104038`, `0x91104048`, `0x91104060`. That identity **is** the acceptance bar for this
build: both v8 changes are pure control flow, and if the mailbox audit shows any delta,
something else changed by accident.

Two fixes, both of them things `IPC_SPEC.md` has said since the draft and the payload never
did.

### 10.12.1 Fix 1 post-mortem — the poll was eating the interrupt

The phase-2 run measured, on a clean boot, with Linux ringing dev1 `M2R` about 11 times a
second:

| observation | value |
|---|---|
| `ipc_doorbell_rx` | climbing in step with Linux's rings |
| strays on the three halves we do not own | 0 |
| `INTEN` at `0x91104028` | `0x00010001` — correct |
| source 110 in PLIC context 0 | **enabled** |
| `plic_claim_count` | **0** |
| `ipc_plic_src_count[]` | all zero — "PLIC sources fired = none" |

The transport worked perfectly and the interrupt never happened once.

**The suspect was the v5-era unproductive-claim guard**, on the theory that the main loop's
poll drained the counter first, every claim looked dry, and 110 got masked during a startup
burst and stayed masked. **That is refuted, and the run's own numbers refute it.** Masking is
reached only from *inside* the claim loop, after `plic_claim_count` has already been
incremented, and it works by clearing the source's PLIC enable bit. A masked 110 would have
left `plic_claim_count ≥ 16`, `ipc_plic_unproductive ≥ 16`, `ipc_plic_ipi_masked` non-zero
and the context-0 enable bit for 110 at **zero**. The run shows 0, 0, 0 and the bit still
**set**. The guard never ran, because nothing ever claimed.

**The real bug is one level further out, and the LEVEL trigger is what turned a race into a
permanent outage.** Spec amendment 20: the mailbox PLIC line is asserted exactly while an
enabled line's counter is non-zero. v7's main loop cleared `mie.MEIE` and called
`ipc_doorbell_service()` at the top of every iteration — at least once per millisecond,
against a doorbell rate of ~11/s. So essentially every doorbell was drained by the **poll**
while the external interrupt was masked; draining the counter deasserts the line; deasserting
a level source **retracts** the pending PLIC request. By the time `MEIE` came back there was
nothing left to deliver. The trap was never taken and `claim()` was never reached.

It hid for three revisions precisely because nothing broke: the poller is a correct consumer,
so the data flowed, the counters looked healthy, and the only symptom was a `0` in a
diagnostic field and up to a millisecond of latency on a path that exists to cost microseconds.

**The fix is ownership, not more polling.** v8 gives the counter exactly one owner:

* the machine-external handler for 110 drains INTSTS/INTCLR itself, answers `TIME_SYNC_REQ`
  first (§8 — `r2l_drain()`'s pass 1, which is now genuinely *in the doorbell ISR* and not
  merely in the poller), and drains R2L;
* the main loop still runs the R2L drain, the stray probe and the `INTERR` mirrors **every
  iteration** — none of those race anything and they are what keeps the transport alive if
  the doorbell is lost entirely — but it touches INTSTS/INTCLR only when the fallback is
  **armed**: 110 masked, or no ISR doorbell within 250 ms of boot, or none for 250 ms. Both
  bounds are 2.5× the keepalive period, so a healthy run never arms it;
* amendment 21 exempts 110 from the dry-claim guard outright. A dry claim on the one source
  we own is a race, never a stuck level, and masking it clears a PLIC enable bit permanently
  and silently. The guard still covers 109 and 112, which we cannot ack.

`ipc_db_rx_isr` / `ipc_db_rx_poll` split every doorbell by the path that took it, so the next
run *proves* the fix instead of implying it.

### 10.12.2 Fix 2 — `L2R_BULK` doorbell coalescing

v7 rang on every bulk block the consumer was blocked for: ~118/s for an 8 KB/s stream, 1.67 %
of a Linux core burnt in the agent's IRQ path. §7 has always said `L2R_BULK` coalesces.

| knob | `tc_ipc.h` | value | published at |
|---|---|---|---|
| watermark | `TCIP_COAL_WATERMARK` | 32 KiB | header `+0x430` |
| age of the oldest unrung byte | `TCIP_COAL_AGE_MS` | 10 ms | header `+0x434` |
| wake-rule idle bound | `TCIP_COAL_WAKE_IDLE_MS` | 20 ms | (logged at init) |

The decision is `coal_decide()` — pure, no MMIO, no globals, every threshold a parameter — so
`little_core.py selftest` pins it case by case without a board, and `little_core.py` carries a
line-for-line mirror.

**The wake-idle bound is the non-obvious part.** Rule (a) — ring when the consumer is blocked
and the ring went empty→non-empty — cancels the whole feature if taken unconditionally: Linux
drains `L2R_BULK` to empty and re-parks between our 10 ms blocks, so *every* block is a
transition against a blocked consumer and v8 would ring exactly as often as v7. The selftest
pins that too (`un-gated, rule (a) fires on every block ... 200 doorbells for 200 blocks`).
Deferring is safe because §7's lost-wakeup fix lives in the **consumer's** idle-flag handshake
— park, fence, re-read `head`, unpark if non-empty — which v8 does not touch, and rule (c)
caps the deferral at 10 ms, the same 10 ms the §5 flush rule already imposes on the data. So
rule (a) is offered only to a stream that genuinely started or resumed (20 ms of silence, two
age bounds so tick jitter cannot re-arm it), and in steady state (b)/(c) decide.

`L2R_PRIO` is untouched and still rings every message, so control-plane latency stays
IRQ-fast.

### 10.12.3 Expected first-run numbers

Be honest about the arithmetic rather than hoping: at 4 ch × u16 × 1 kS/s flushed every 10 ms
a block is 8 + 24 + 80 = **112 B**, so the 32 KiB watermark is unreachable and rule (c) owns
the decision. One doorbell per two blocks.

| metric | v7 measured | v8 expected |
|---|---|---|
| `ipc_plic_src_count[110]` | **0** | > 0, and the only non-zero entry |
| `ipc_db_rx_isr` / `ipc_db_rx_poll` | n/a | `== ipc_doorbell_rx` / **0** |
| `ipc_poll_fallback` | n/a | 0, or 1 from a pre-Linux boot window |
| `ipc_plic_ipi_masked` | 0 | 0 — and now guaranteed for 110 |
| `ipc_plic_guard_exempt` | n/a | small; large means the fallback is still racing |
| bulk doorbells | ~118/s | **~59/s** (`ipc_coal_rings_age` dominant, `_wm` 0) |
| `ipc_db_coalesced` | n/a | ~ equal to `ipc_db_bulk_sent` |
| Linux agent CPU | 1.67 % | ~0.9 %, plus whatever the ISR path saves over the poller |
| PRIO doorbell latency | up to 1 ms (poller) | microseconds (median 48 µs measured on 111) |

A **2×** reduction, not the order of magnitude a bigger age bound would buy. `TCIP_COAL_AGE_MS`
is the single knob; the reason to leave it at 10 ms for this run is that it matches the flush
cadence, so the doorbell rate is bounded by the data rate and not by an independent timer.
Raise it only with a measurement in hand — and `ipc_coal_rings_wake` / `_wm` / `_age` is that
measurement.

If `ipc_coal_rings_wake` comes back *dominant*, the wake gate is being re-armed by a consumer
that is not keeping up; if `ipc_db_rx_poll` comes back non-zero, the IRQ path stalled and
`ipc_poll_fallback` says how many separate episodes.

### 10.12.4 Debug header — the v7 block

`TC_VERSION_RING` is **7**; the block is appended at `0x408` and `reserved[]` now starts at
`0x440`. Append-only as always, and `little_core.py` still parses every version from 1.

| off | field | meaning |
|---|---|---|
| `+0x408` | `ipc_db_rx_isr` | doorbells drained by the PLIC ISR |
| `+0x40C` | `ipc_db_rx_poll` | doorbells drained by the fallback poll — **non-zero is a bug report** |
| `+0x410` | `ipc_poll_fallback` | fallback arm *episodes* |
| `+0x414` | `ipc_plic_guard_exempt` | dry claims on 110 ignored instead of masking (amendment 21) |
| `+0x418` | `ipc_db_coalesced` | bulk blocks published without a doorbell |
| `+0x41C` | `ipc_db_bulk_sent` | doorbells rung for `L2R_BULK` |
| `+0x420` | `ipc_db_prio_sent` | doorbells rung for `L2R_PRIO`; `bulk + prio == ipc_doorbell_tx` |
| `+0x424` | `ipc_coal_rings_wake` | rings attributed to rule (a) |
| `+0x428` | `ipc_coal_rings_wm` | rings attributed to rule (b) |
| `+0x42C` | `ipc_coal_rings_age` | rings attributed to rule (c) |
| `+0x430` | `ipc_coal_watermark` | the watermark this binary was built with |
| `+0x434` | `ipc_coal_age_ms` | the age bound this binary was built with |
| `+0x438` | `ipc_coal_max_unrung` | high-water of unrung bulk bytes |
| `+0x43C` | `ipc_coal_unrung` | unrung bulk bytes right now |

### 10.12.5 Running it

```
make tc_ring                # -Werror clean, in WSL
python little_core.py selftest
python little_core.py park
python little_core.py load  tc_ring.bin
python little_core.py start
python little_core.py status
```

`status` prints two new sections — *fix 1: who takes the inbound doorbell* and *fix 2:
L2R_BULK doorbell coalescing* — and warns loudly if `ipc_db_rx_poll` is non-zero, if source
110 is masked, if doorbells are arriving while nothing has claimed 110 (the v7 fingerprint),
or if `prio + bulk != doorbell_tx`.

The 1 Hz UART line now carries the split inline:

```
  ipc prio=... bulk=... r2l=... db rx=N (isr N/poll 0) tx=M (prio A/bulk B saved C) ...
```

### 10.12.6 Rollback

| restore | how | notes |
|---|---|---|
| **v7** (`TCRNG004`) | `park` → `load tc_ring_v7.bin` → `start` | preserved in the deploy directory. Same register map, same wire protocol — v7 and v8 are fully interoperable in both directions. Reverting costs you the interrupt path (back to ≤ 1 ms polled doorbell latency) and the bulk coalescing (back to ~118 doorbells/s), nothing else |
| **v6** (`TCRNG003`) | `park` → `load tc_ring_v6.bin` → `start` | reverts the outbound doorbell to dev0 `R2M`; outbound PLIC path goes dead again |
| **v5** (`TCRNG002`) | `park` → `load tc_ring_v5.bin` → `start` | additionally reverts to the line-1 doorbell. Polling-interoperable only |
| **v4** (`TCRNG001`) | `park` → `load tc_ring_v4.bin` → `start` | pre-amendment-13 map; not interoperable with any v5+ Linux side |
| source | revert `tc_ipc.h` + `payload_ring.c` + `tc_shared.h` + `little_core.py` | no address changes to undo: v8 is `ipc_service(from_isr, drain_counter)`, `poll_counter_armed()`, the guard exemption, `coal_decide()`/`bulk_ring()`/`bulk_coal_tick()`, and the appended v7 header block |

## 10.13 v9 (`TCRNG006`, `tc_ring.bin`) — every link in the interrupt chain, on the record

v8 restructured the inbound doorbell so that the PLIC ISR owns it and the
`INTSTS` poll is a gated fallback. On silicon the Linux half of that came out
excellent — `PRIO` doorbell→consume median **7 µs**, 300 000 IRQs with **0**
spurious, **0.98 %** CPU — and the payload half did not move at all:

```
ipc_plic_src_count[110] = 0        no claim, ever
ipc_db_rx_isr           = 0        no doorbell taken by the ISR
ipc_db_rx_poll          = 9879     100 % fallback
```

The transport is intact — 9879 doorbells were consumed and nothing was lost —
but **the external interrupt never fires on the little core**. That is now four
payload revisions in a row of fixing a *different* thing each time and finding
the same silence afterwards. v9 stops proposing a fifth hypothesis and instead
**publishes every link of the delivery chain as a live field**, so that the next
run identifies the break whether or not v9's own fix happens to be the right
one.

Three items, from the consuming team, after the v8 run:

| item | what | where |
|---|---|---|
| (a) | find why no external trap; instrument the whole chain | §10.13.1 |
| (b) | `TCIP_COAL_AGE_MS` 10 → 75 | §10.13.2 |
| (c) | fix the "published without a doorbell" statistic | §10.13.4 |

### 10.13.1 Item (a) — the priority hypothesis, and why the code refutes it

The team's prime hypothesis was precise and mechanically correct:

> A PLIC source asserts only if its `PRIORITY` register (`PLIC_BASE + 4×src`) is
> **strictly greater** than the context `THRESHOLD`. Linux's driver sets priority
> for its own sources — which is why 111 works for Linux. Does our payload ever
> write a priority for 110?

**It does, and it has since v4.** `plic_init()` in `payload_ring.c` has always
run

```c
for (s = 109; s <= 112; s++) {
        if (s == 111) continue;          /* Linux's, hands off */
        wr32(PLIC_PRIO(s), 1);           /* <-- the priority write */
        plic_set_src(0, s, 1);
}
wr32(PLIC_THRESH(0), 0);                 /* <-- and the threshold */
```

The disassembly agrees. A register-level audit of the shipped **v8** binary
(the one that ran, `k230_deploy/little-core/tc_ring.elf`) resolves a **store** to
`0xF000001B8` — which is exactly `PLIC_BASE + 4×110`, source 110's priority word
— and a store to `0xF00200000`, context 0's threshold. So the mechanism the team
named is real, and this binary was never missing it.

The hypothesis was right about the *mechanism* and wrong about *this payload*.
That is a useful result, not a wasted one: it eliminates the most plausible
remaining candidate, and it is why v9's response is instrumentation rather than
another single-point fix.

#### Archaeology: what let v2/v3 claim, if not our priority writes?

The v3 spike's probe (`plic_enable_all()` in `spike.c`) is still in the tree:

```c
static void plic_enable_all(uint32_t ctx)
{
        for (s = 1; s <= 208; s++)  wr32(PLIC_PRIO(s), 1);      /* ALL sources */
        for (s = 0; s < 7; s++)     wr32(PLIC_ENABLE(ctx) + 4*s, 0xffffffff);
        wr32(PLIC_THRESH(ctx), 0);                              /* ctx0 -> 0 */
}
```

So the probe **did** set priorities to 1 *and* zero the context-0 threshold — the
answer the item asked for. But note what it claimed: **sources 133 and 144**,
which are Linux's peripheral interrupts, not ours. Never 109, never 110.

That settles the archaeology cleanly and it is worth stating plainly, because it
has been mis-remembered as "it worked in v2/v3 and then stopped":

* **What v2/v3 proved:** context 0's output *is* wired to the little core's
  machine-external line, and this hart *can* take an `mcause = 11` trap and
  claim from `0xF00200004`. The PLIC-side plumbing is alive.
* **What v2/v3 did NOT prove:** that source 110 ever asserts. It never did, not
  even under an all-sources, all-priorities, zero-threshold probe. The claims
  v3 got came from sources that assert for *Linux's* devices and happened to be
  visible because pending is global while enables are per-context.

So there is no regression to find. Source 110 has been silent for the entire
history of this payload, and the "worked once" memory is really "the probe
claimed *something* once".

#### The missing-COMPLETE theory, also checked

A claimed-but-never-completed source wedges its gateway permanently, which would
produce exactly a "worked once, then never again" signature. v8's handler does
it correctly: the `wr32(PLIC_CLAIM(0), id)` completion is the **last statement of
the `while` body**, outside every branch of the `if/else` above it, so even a
source the handler just masked is completed. v9 keeps it there and says so in a
comment, since it is not obvious at a glance that the masking path falls through
to it. Not the bug either.

#### What v9 actually does

**The fix, as asked.** Source 110's priority write is hoisted out of the loop and
issued on its own, so it is a distinct instruction in the disassembly; the
threshold is now **read first and written only if it is nonzero** (v8 wrote 0
unconditionally, which is harmless but destroys the evidence — a threshold found
at 7 and a threshold found at 0 are different diagnoses); enables are left
exactly as v8 had them.

**The instrumentation, which is the real content.** Every link gets a field, and
`little_core.py status` renders a verdict per link:

| link | question | field(s) |
|---|---|---|
| 1 | does the mailbox gateway drive its PLIC input? | `plic_pending_word_110`, `plic_pending_seen_1/_0`, `plic_pending_samples` |
| 2 | does the source have a priority? | `plic_prio_110_before` → `plic_prio_110` |
| 3 | does context 0 enable it? | `plic_enable_word_110` |
| 4 | does the threshold let it through? | `plic_ctx0_thresh_before` → `plic_ctx0_threshold`, `plic_thresh_written` |
| 5 | does the hart unmask it? | `csr_mie_steady`, `csr_mstatus_steady`, `meie_off_us_max/_last` |
| 6 | does the trap land? | `plic_ext_trap_count`, `plic_ext_trap_dry`, `csr_mtvec` |

**The golden probe is link 1 against link 6.** `plic_chain_sample()` runs on the
main-loop side of `ipc_service()` and, *whenever dev1 M2R `INTSTS` is nonzero* —
i.e. exactly when a doorbell is provably sitting in the mailbox — reads the
PLIC's global pending word for source 110. Both reads are non-destructive
(`INTSTS` does not clear on read, the pending array has no write path), so the
probe cannot perturb what it measures. Two outcomes, two completely different
next steps:

* **pending bit SET, `plic_ext_trap_count == 0`** → the gateway asserts and the
  PLIC holds the request, but nothing is delivered. The break is in links 2–5 or
  in the context-0 → hart routing. Everything is programmable from our side.
* **pending bit CLEAR while `INTSTS != 0`** → the mailbox is *counting* doorbells
  but not *driving* its PLIC input. The break is the `INTEN` gate / the device's
  interrupt output, **upstream of the PLIC entirely**, and no PLIC programming
  will ever fix it. That would redirect the whole investigation to the mailbox
  device and its clock/reset domain.

Link 5 has one subtlety worth writing down. The main loop masks `mie.MEIE` for
its whole body — the doorbell ISR is the other writer of `L2R_PRIO` and `R2L`,
so it must. Sampling `mie` at the 1 Hz log point would therefore have reported
`MEIE = 0` every single second and been worse than useless. v9 sets a flag at
the 1 Hz point and takes the sample **after the restore, immediately before
`wfi`** — the one instant in the loop where the reading means what the field
name says. `meie_off_us_max` separately bounds how long the mask is actually
held; **microseconds is the pass mark**, and anything approaching the 1 ms tick
period is a finding in its own right (it would mean the loop, not the PLIC, ate
the doorbell).

### 10.13.2 Item (b) — `TCIP_COAL_AGE_MS` 10 → 75

**Why 10 ms bought nothing.** The synthetic stream flushes a block roughly every
**8.3 ms** on silicon (88 137 blocks over the v8 run). An age bound of 10 ms is
therefore shorter than 1.2 block periods: the oldest unrung byte ages past the
bound before the *second* block of the batch is even produced. Measured yield:
**1.10 blocks per wake** — a rounding error against one doorbell per block.
Coalescing was on and doing nothing, because the bound had been set at the same
order of magnitude as the thing it was meant to batch.

The consuming team's budget is **+50–100 ms on BULK latency**, `PRIO` untouched.
`PRIO` still rings on every message (sec. 7 consumer-priority rule), so control
latency does not move at all.

**Expected numbers at 75 ms.** The age sweep (`bulk_coal_tick()`) runs on every
main-loop pass, i.e. at the 1 ms tick, so the doorbell is rung as soon as the
oldest unrung byte turns 75 ms old — *not* at the next block boundary. A batch
therefore lasts 75 ms of wall clock:

| quantity | v8 (10 ms) | v9 (75 ms) |
|---|---|---|
| blocks per consumer wake | 1.10 measured | **75 / 8.3 = 9.0** |
| consumer wakes per second | ~118 | **1000 / 75 = 13.3** |
| worst-case added BULK latency | ≤ 11 ms | **≤ 76 ms** (bound + one sweep tick) |
| `ipc_coal_rings_age` share | dominant | **essentially the whole run** |
| `ipc_coal_rings_wm` | 0 | **0** — 9 blocks is 9 × 80 B = 720 B against a 32 KiB watermark |
| `ipc_coal_rings_wake` | small | **a handful** — the idle bound follows the age bound to 150 ms, which is 18 block periods, so steady-state jitter cannot re-arm rule (a) |

`coal_expected_blocks_per_wake()` in `little_core.py` encodes both regimes (with
and without the sweep) and `selftest` pins the numbers above.

### 10.13.3 Register-map delta vs v8

**The `0x91104xxx` mailbox page is byte-for-byte unchanged.** Both binaries were
disassembled and every load/store in the page resolved to an absolute address by
constant propagation. The two sets are identical:

| address | v8 | v9 | what |
|---|---|---|---|
| `0x9110400C` | R | R | dev0 M2R `INTSTS` (stray probe) |
| `0x91104020` | R | R | dev0 R2M `INTSTS` (stray probe) |
| `0x91104028` | W | W | dev1 M2R `INTEN` (reset, then steady) |
| `0x91104030` | W | W | dev1 M2R `INTCLR` (our ack) |
| `0x91104034` | R | R | dev1 M2R `INTSTS` (poll + the golden probe's gate) |
| `0x91104038` | R | R | dev1 M2R `INTERR` mirror |
| `0x91104048` | R | R | dev1 R2M `INTSTS` (stray probe) |
| `0x91104054` | W | W | dev2 M2R `INTSET` — the outbound doorbell |
| `0x91104060` | R | R | dev2 M2R `INTERR` mirror |

The PLIC page is where v9 changes, and only as instrumentation:

| address | v8 | v9 | what |
|---|---|---|---|
| `0xF000001B4` | W | W | priority, source 109 (detector) |
| `0xF000001B8` | W | **R**W | **priority, source 110** — v9 adds the *read-back* |
| `0xF000001C0` | W | W | priority, source 112 (detector) |
| `0xF0000100C` | — | **R** | **NEW: pending word holding bit 110** (read-only) |
| `0xF000200C` | RW | RW | context-0 enable word holding bit 110 (unchanged) |
| `0xF00200000` | W | **R**W | context-0 threshold — v9 **reads** it, writes 0 only if nonzero |
| `0xF00200004` | R+W | R+W | context-0 claim / complete (unchanged) |

`110 mod 32 = 14`, so the bit in both the pending and enable words is `0x4000`.
All four addresses are pinned by `_Static_assert` at the bottom of
`payload_ring.c` and re-derived independently in `little_core.py`'s `selftest`,
so a typo in either place fails the build or the test rather than the run.

The coarse `make audit` `lui`-set diff agrees: the only new immediate is `0xf00`
(the PLIC base for the two new reads); `0x1ee`/`0x3dd`/`0xd2f` appear and `0x84`
disappears, which are the item-(b) constants — `COAL_AGE_TICKS` moves from
270 000 to 2 025 000 and `COAL_WAKE_IDLE_TICKS` from 540 000 to 4 050 000.

### 10.13.4 Item (c) — the "published without a doorbell" statistic

The v8 status line said

```
=> 49.8 % of bulk blocks published without a doorbell
```

in the same breath as reporting that the three ring-cause counters summed to the
number of blocks published. Those two statements cannot both describe the same
population, so one of them was wrong.

**The arithmetic was genuinely wrong — a mixed denominator, not a double count.**
The line computed

```
ipc_db_coalesced / (ipc_db_bulk_sent + ipc_db_coalesced)
```

but those two counters are in **different units**:

* `ipc_db_coalesced` counts **publish decisions** that chose not to ring. It is
  incremented in exactly one place, the `else` arm in `ring_send2()`.
* `ipc_db_bulk_sent` counts **doorbells**, and doorbells come from *two*
  producers: a publish that decided to ring (`ring_send2()` → `bulk_ring()`) and
  the age sweep (`bulk_coal_tick()` → `bulk_ring()`), which is not a publish at
  all.

Adding them yields a number that is neither blocks nor doorbells. Nothing was
double-counted inside the payload; the ratio was simply built out of two
populations, and the sweep's rings were the term that made it drift.

**The fix** is one new counter, `ipc_coal_rings_tick` (+0x4A0), which makes the
missing term explicit, plus `ipc_coal_publishes` (+0x4A4) as a cross-check. With
them, one identity must hold exactly:

```
ipc_db_coalesced + (ipc_db_bulk_sent − ipc_coal_rings_tick)
    == ipc_bulk_blocks == ipc_coal_publishes
```

and status reports two statistics that each mean something, in place of the one
that meant nothing:

* **`% of publishes coalesced away`** = `ipc_db_coalesced / ipc_bulk_blocks`.
  Renamed as well as re-derived: a high number here is **the point of the
  feature**, not an anomaly, and the old wording invited it to be read as a
  fault report.
* **`blocks per consumer wake`** = `ipc_bulk_blocks / ipc_db_bulk_sent`. This is
  the number item (b) exists to raise: 1.10 in v8, ~9.0 expected in v9.

If the identity ever fails, status says so explicitly and names it as a payload
bug rather than a rendering one.

### 10.13.5 Debug header — the v8 block

Append-only as always: `0x000..0x43F` is untouched, `TC_VERSION_RING` goes 7 → 8,
and a v7-aware parser still decodes everything it knew about.

| offset | field | notes |
|---|---|---|
| `+0x440` | `plic_prio_110_before` | priority as **found**, read before `plic_init()` writes anything — the archaeology field |
| `+0x444` | `plic_prio_110` | read back after the write; **0 here means the register is not writable from this hart, and that is the break** |
| `+0x448` | `plic_ctx0_thresh_before` | threshold as found |
| `+0x44C` | `plic_ctx0_threshold` | read back after |
| `+0x450` | `plic_enable_word_110` | context-0 enable word, read back (bit 14) |
| `+0x454` | `plic_pending_word_110` | last sample of the global pending word (bit 14) |
| `+0x458` | `plic_pending_samples` | samples taken, i.e. main-loop passes with `INTSTS != 0` |
| `+0x45C` | `plic_pending_seen_1` | …of which bit 110 was SET |
| `+0x460` | `plic_pending_seen_0` | …of which bit 110 was CLEAR |
| `+0x464` | `plic_ext_trap_count` | traps taken with `mcause == 11`. **The one number that says whether v9 fixed anything** |
| `+0x468` | `plic_ext_trap_dry` | …of which the first `CLAIM` read 0 (spurious external) |
| `+0x46C` | `plic_thresh_written` | 1 if the threshold was nonzero and had to be written |
| `+0x470` | `csr_mie_steady` | `mie` sampled **outside** the loop's mask |
| `+0x478` | `csr_mstatus_steady` | `mstatus`, same instant |
| `+0x480` | `csr_mtvec` | where an external trap would land |
| `+0x488` | `plic_prio_addr` | `0xF000001B8`, published so status quotes the real word |
| `+0x490` | `plic_pending_addr` | `0xF0000100C`, likewise |
| `+0x498` | `meie_off_us_max` | longest contiguous window the loop kept `MEIE` masked |
| `+0x49C` | `meie_off_us_last` | most recent such window |
| `+0x4A0` | `ipc_coal_rings_tick` | item (c): BULK doorbells rung by the age sweep |
| `+0x4A4` | `ipc_coal_publishes` | item (c): publish-path decisions; must equal `ipc_bulk_blocks` |

Block ends at `0x4A8`.

### 10.13.6 Running it, and the acceptance criteria

```
# on the board
park ; load tc_ring.bin ; start
./little_core.py status
```

The chain block prints six verdicts in delivery order and names the **first**
break; everything after a break is marked "not evaluable", because a broken link
makes every later link untestable.

Read the run in this order:

1. **`plic_ext_trap_count > 0`** — the primary criterion. Nonzero means the
   external interrupt now fires at all; combined with `ipc_db_rx_isr > 0` and
   `ipc_db_rx_poll == 0` it means item (a) is closed.
2. **If it is still 0, read link 1.** `plic_pending_seen_1 > 0` moves the
   investigation to the PLIC/CSR side; `plic_pending_seen_0 > 0` with
   `plic_pending_seen_1 == 0` moves it to the mailbox `INTEN` gate and closes
   the PLIC line of enquiry for good. Either way the next run has a target
   instead of a hypothesis.
3. **`plic_prio_110` should read 1** and `plic_ctx0_threshold` 0. If the
   before-values differ from the after-values in a surprising way, that is
   itself the finding.
4. **`meie_off_us_max` in the tens of microseconds.** Three digits is a
   yellow flag; four is a red one, and would mean the loop, not the PLIC, is
   the culprit.
5. **`blocks per consumer wake ≈ 9`** and **~13 wakes/s**, with
   `ipc_coal_rings_wm == 0` and `ipc_coal_rings_wake` in the single digits.
   That closes item (b).
6. **The coalescing identity holds** (status is silent about it when it does).
   That closes item (c).

Unchanged from v8 and still required: `ipc_prio_dropped == 0`,
`ipc_bulk_dropped == 0`, `ipc_intclr_flips == 0`, `ipc_stray_*` all 0,
`ipc_plic_ipi_masked == 0`, `trap_count == 0`, and the `PRIO`
doorbell→consume median at or below the 7 µs v8 measured.

### 10.13.7 Rollback

| restore | how | notes |
|---|---|---|
| **v8** (`TCRNG005`) | `park` → `load tc_ring_v8.bin` → `start` | preserved in the deploy directory. **Same register map** in `0x91104xxx`, same wire protocol — v8 and v9 are fully interoperable in both directions. Reverting costs you the chain instrumentation and puts the BULK age bound back to 10 ms (≈118 consumer wakes/s instead of ≈13); it changes nothing a consumer can observe on the wire |
| **v7** (`TCRNG004`) | `park` → `load tc_ring_v7.bin` → `start` | additionally reverts the ISR-first inbound path and coalescing |
| **v6** (`TCRNG003`) | `park` → `load tc_ring_v6.bin` → `start` | reverts the outbound doorbell to dev0 `R2M`; outbound PLIC path goes dead again |
| **v5** (`TCRNG002`) | `park` → `load tc_ring_v5.bin` → `start` | additionally reverts to the line-1 doorbell. Polling-interoperable only |
| **v4** (`TCRNG001`) | `park` → `load tc_ring_v4.bin` → `start` | pre-amendment-13 map; not interoperable with any v5+ Linux side |
| source | revert `tc_ipc.h` + `payload_ring.c` + `tc_shared.h` + `spike.c` (offset guards only) + `little_core.py` | the only address change to undo is the pair of PLIC **reads** at `0xF0000100C` and `0xF00200000`; everything else is counters, one hoisted store, and the appended v8 header block |

**`IPC_SPEC.md` is unchanged.** Nothing in v9 is protocol-visible: no new message
type, no descriptor change, no doorbell semantics change, and the one behavioural
change — a longer BULK coalescing window — is already covered by sec. 7's
statement that BULK doorbells are advisory and the consumer's `consumer_state`
handshake is what makes deferral safe.

---

## 10.14 v10 (`TCRNG007`, `tc_ring.bin`) — the 29 millisecond mask

**The inbound-IRQ bug was ours, and it was the main loop.** Nothing in the
mailbox → PLIC link was ever broken. Three revisions of increasingly elaborate
hardware hypotheses were chasing a `csrrc mie, MEIE` at the top of
`spike_main()`'s loop body.

### 10.14.1 Post-mortem — what held `MEIE` for 28 903 µs

v9 opened the iteration with

```c
meie_off_t0 = now;
__asm__ volatile ("csrrc %0, mie, %1" : "=r"(mie_old) : "rK"(MIE_MEIE) : "memory");
```

and did not close it until the park handshake at the bottom, ~130 lines later.
Everything in between ran with the external interrupt masked:

| inside the mask | cost |
|---|---|
| `ipc_service(0, armed)` — the fallback `INTSTS`/`INTCLR` drain | µs |
| `tel_flush()` — block header build + `ring_put_bytes()` into `L2R_BULK` | µs |
| `bulk_coal_tick()` | µs |
| heartbeat / keepalive `prio_send()` | µs |
| **the 1 Hz debug block — four `sb_emit()` → `log_raw()` → `uart_putc()`** | **~29 ms** |

`uart_putc()` spins on UART2's `LSR` THRE bit at 115 200 baud, i.e. **~87 µs per
character**, and the 1 Hz block pushes several hundred characters. `log_raw()`
masked `MEIE` a *second* time on its own account, around exactly that TX loop —
so even a caller who had not masked would have been deaf for the whole line.

That is the entire fault, and it is v7's mechanism one layer out. The mailbox
PLIC line is **LEVEL** (amendment 20): it is asserted exactly while an enabled
line's `INTSTS` counter is non-zero. With the fallback poll armed — and it was
armed for the whole v9 run, because `poll_counter_armed()` required an
*ISR-drained doorbell* to disarm and the ISR could never run — every inbound
doorbell was drained inside the masked window. Draining deasserts the line;
deasserting a LEVEL source retracts the pending request; by the time `MEIE` came
back there was nothing left to deliver. `plic_ext_trap_count` stayed 0, which
kept the poll armed, which kept eating the interrupt. A closed loop.

v9 measured this itself and we read past it: **`meie_off_us_max = 28908`**.
Section 10.13.6 called four digits "a red flag … would mean the loop, not the
PLIC, is the culprit". It was.

### 10.14.2 Credit — the Linux-side falsification

The v9 payload could not have settled this on its own, because its own probe was
blind (10.14.4). What settled it was three measurements from the Linux side,
and they are now the authoritative facts on the link:

| # | experiment | result |
|---|---|---|
| **F1** | attach a Linux driver to **hwirq 110** — *our* inbound source, our `dev1 M2R INTEN 0x00010001` left untouched | **instant** interrupt from an already-latched pending bit, then 5 rings = 6 irqs / 5 acks, clean |
| **F2** | `dev3 M2R` with `INTEN = 0x00010001` | asserts **PLIC source 112** — `109 + devn` holds for a second device with our `INTEN` value |
| **F3** | read the same physical word we sample, `0xF0000100C`, from Linux | **`0x00044000`** — bit 14 (source 110) **SET**, while our golden probe reported bit = 0 in 4401 samples |

F1 is the exoneration: **link 1 is intact**, our `INTEN` value is correct, and
the pending bit had been sitting there the whole time waiting for a hart that
never unmasked. F3 is the indictment of our instrumentation.

### 10.14.3 Fix 1 — the mask, restructured

**There is no blanket mask in v10.** The loop body runs with `MEIE` **on**. Only
these sites mask it, each a handful of instructions, each accounted separately:

| `TC_CS_*` | what is inside | why it must be masked |
|---|---|---|
| `POLL_DRAIN` (1) | `ipc_drain_counter(0, now)` | the only writer of `dev1 M2R INTCLR` |
| `R2L` (2) | `r2l_drain()` | the doorbell ISR is the other R2L consumer and the other `L2R_PRIO` producer |
| `PRIO` (3) | the 100 ms keepalive `prio_send()` | `L2R_PRIO` seq/head, shared with the ISR's `TIME_SYNC` answer |
| `PARK` (4) | the sec. 7 `consumer_state` handshake | 5 instructions of head/tail bookkeeping |
| `DOORBELL` (5) | `ipc_doorbell()` | `doorbell_sent` / `ipc_doorbell_tx`, RMW'd by both paths |
| `LOGRING` (6) | `ring_write()` **only** | the ASCII ring, ≤192 byte stores. The UART TX loop and the cache publish are **outside** |

Everything else — block generation, `L2R_BULK` ring copies, the coalescing
sweep, the heartbeat, and the entire 1 Hz log — now runs unmasked. `g_bulk` has
exactly one producer (this loop) and the ISR never touches it, so none of that
ever needed a mask in the first place.

Two rules on the counter's ownership, both asked for explicitly:

* **(a) the ISR owns the drain once it is proven alive.** `poll_counter_armed()`
  now disarms on `plic_ext_trap_count != 0` — the *trap*, not the drained
  doorbell. v9 required a drained doorbell, so a trap that arrived and found the
  counter already emptied by the poll left the poll armed, which emptied the
  next one too.
* **(b) the poll is not merely time-gated.** It snapshots `plic_ext_trap_count`
  before the arm decision and re-checks it *inside* the critical section; if a
  real trap landed in between, the drain is skipped and `ipc_poll_yield` counts
  it.

`wfi` is unchanged and still sits outside every critical section, with `MEIE`
on, so the standard `csrs mie` / `wfi` sequence leaves no masked stretch.

**How the restructure is verified without a board.** Every window is bracketed
in the machine code by two distinctive markers, immediately inside the
`csrrc`/`csrs` pair:

```
li  zero,1365     # 55500013 — CS open
...
li  zero,682      # 2aa00013 — CS close
```

`objdump -d tc_ring.elf` contains exactly **six** of each, and extracting the
regions between them gives:

| region | function | instructions | calls inside |
|---|---|---|---|
| 1 | `ipc_doorbell` | 12 | — |
| 2 | `log_raw` | 23 (`ring_write` inlined) | — |
| 3 | `spike_main` | 2 | `r2l_drain` |
| 4 | `spike_main` | 10 | — (`TC_CS_PARK`) |
| 5 | `spike_main` | 5 + one outlined block | `ipc_drain_counter` |
| 6 | `spike_main` | 15 (`prio_send` inlined) | `ring_send2` |

and the call closure of those regions is `{r2l_peek, ring_send2, bulk_ring,
ipc_doorbell}` — **no `uart_putc`, no `log_raw`, no `tel_flush`, no telemetry
copy**. `ipi_drain_half()` is inlined into `ipc_drain_counter` and calls
nothing.

One error path had to move: `r2l_resync()` used to emit a 40-character
`log_str()` from inside `r2l_drain()`, i.e. 3.5 ms of UART spin inside
`TC_CS_R2L`. It now sets a flag and the main loop emits the line after the
section closes.

### 10.14.4 Fix 2 — the golden probe was blind, not wrong

The v9 probe's **address arithmetic is provably correct**. The v9 disassembly
builds the address as `lui 0xf00 / addi 1 / slli 12 / lw 12(a5)` = `0x0F0000100C`
and tests the bit as `slli 0x31 / bgez`, which is bit 14. Same word, same bit as
F3. The bug is *when* it looked:

```c
if (rd32(TCIP_D1_M2R_INTSTS) == 0U) return;     /* v9 */
```

That gate discards the entire **pending-latched / counter-already-drained**
state — and with the fallback draining on every pass, that *was* the payload's
steady state, and it is exactly the state Linux read as `0x00044000`. 4401
samples of the one state the probe was permitted to see is not evidence about
link 1. (Under a LEVEL source the general rule is: a probe that drains before it
reads always reads 0.)

v10 stops gating:

* `plic_probe_pre_drain()` is called **from `spike_main()`, at the top of the
  loop body, ahead of the `TC_CS_POLL_DRAIN` section** — the pre-drain ordering
  is now a fact of the call graph, not a comment inside a function that also
  drains;
* both words are read as a pair on **every** pass and tallied into four cells;
* every sample is OR'd into `plic_pending_word_or`, a sticky accumulator no
  sampling phase can defeat.

| cell | `INTSTS` | pend 110 | meaning |
|---|---|---|---|
| 0 | 0 | 0 | idle |
| **1** | **0** | **1** | **latched and undelivered** — links 2..5 or `mie`. The cell v9 could not see; the one Linux read |
| 2 | ≠0 | 0 | the device counts but does not assert — link 1 / `INTEN` |
| 3 | ≠0 | 1 | chain healthy, pre-delivery |

`little_core.py`'s link-1 verdict is rewritten on top of these, and a v8-era
header's link-1 `BREAK` verdict now prints an explicit caveat telling you not to
trust it.

### 10.14.5 Fix 3 — one doorbell per age window

v9 reported `rings_age = 65372 == ipc_coal_publishes` and **1.00 blocks per
wake**: the age sweep rang on every single block. The cause is arithmetic, and
it survives any fix to the mask.

`bulk_coal_tick()` was handed the `now` sampled at the **top** of the loop
iteration, while `g_coal_t0` is stamped from a **later** `mtime()` inside
`ring_send2()` further down the same iteration. So `now - g_coal_t0` was
negative — and as a `uint64_t` that is ~2⁶⁴, always ≥ `COAL_AGE_TICKS`. Every
publish was followed immediately by an age ring.

v10 fixes it three ways, so neither half of the mistake can come back alone:

1. `bulk_coal_tick()` takes **no `now` parameter** and reads its own fresh
   `mtime()` at the moment it decides;
2. `coal_age()` clamps with a **signed** compare, so a `t0` in the future reads
   as age zero;
3. `bulk_ring()` **retires the window**: the rung baseline advances to the
   published head (`g_coal_rung_head = r->d->head` — everything published so far
   counts as rung) *and* the age reference is re-stamped (`g_coal_t0 = now`), so
   the next age ring needs **new data plus a fresh 75 ms**. v9 zeroed a byte
   counter and left the age reference where it was.

"Unrung" is now a wrapping head difference (`head - g_coal_rung_head`) rather
than an accumulator, which is what makes "mark everything rung" a single store.

Expected regime: **~13 wakes/s at ~118 blocks/s, ~9 blocks per wake.**

### 10.14.6 Fix 4 — an identity that can fail

v9's counters balanced while being meaningless: `saved == published == rung`,
because `ipc_db_coalesced` accumulated "publish decisions that chose not to
ring" for publishes whose doorbell the sweep rang microseconds later.

v10 counts **blocks** and **derives** the saved count:

```
ipc_db_coalesced  =  ipc_coal_publishes - ipc_db_bulk_sent
```

so the identities are

```
ipc_db_coalesced + ipc_db_bulk_sent == ipc_coal_publishes == ipc_bulk_blocks
ipc_db_bulk_sent == rings_wake + rings_wm + rings_age
ipc_coal_rings_tick <= ipc_db_bulk_sent
```

Every ring needs at least one new unrung block, so `bulk_sent <= publishes`
always and the subtraction cannot underflow. v9's published numbers **violate**
this (65372 + 65372 ≠ 65372) while satisfying v9's own weaker identity — which
is precisely why the counters had to change and not just the coalescer. Both
directions are pinned by `little_core.py selftest`
(`coal_identity_v9_regression`), along with a pure simulation of the coalescer
(`coal_window_sim()`) that reproduces v9's one-ring-per-block pathology from the
stale clock alone.

### 10.14.7 Register-map delta vs v9 — none

The acceptance bar is the v8/v9 one again, and it holds. Resolved from the
disassembly, `tc_ring.elf` v9 vs v10:

| page | v9 | v10 |
|---|---|---|
| `0x91104xxx` loads | `0C, 20, 34, 38, 48, 60` | **identical** |
| `0x91104xxx` stores | `28` ×2, `30` ×3, `54` | **identical** |
| PLIC | `0xF000100C` ld, `0xF000200C` ld/st, `0xF0200000` ld/st, `0xF0200004` ld/st, `0xF00001B8` (in `plic_init`, untouched) | **identical** |
| `lui` immediate set | 42 values | **identical, value for value** |

Everything in v10 is control flow and arithmetic.

### 10.14.8 Debug header — the v9 block

`TC_VERSION_RING` 8 → 9, append-only at `0x4A8`, `HDR_V9_LEN = 0x4E8`. A v8
parser still decodes everything it knew.

| offset | field | why |
|---|---|---|
| `0x4A8` | `meie_off_us_site` | which `TC_CS_*` set the maximum — a regression says *where* |
| `0x4AC` | `meie_cs_count` | critical sections entered, as a sanity rate |
| `0x4B0` | `plic_pending_word_or` | sticky OR of every pending sample |
| `0x4B4` | `plic_probe_sts_last` | `dev1 M2R INTSTS` at the probe |
| `0x4B8` | `plic_probe_cell[4]` | the four-cell tally |
| `0x4C8` | `plic_probe_samples` | unconditional probe passes |
| `0x4CC` | `ipc_isr_first_ns` | "ISR ALIVE since t_ns" |
| `0x4D4` | `ipc_isr_alive_ns` | most recent — a gap means it came up and died |
| `0x4DC` | `ipc_poll_yield` | rule (b): polls that stood down for a real trap |
| `0x4E0` | `ipc_coal_blocks_unrung` | the live accumulator, in blocks |
| `0x4E4` | `ipc_coal_max_blocks` | its high-water |

### 10.14.9 Running it, and the acceptance criteria

```
# on the board
park ; load tc_ring.bin ; start
./little_core.py status
```

| # | criterion | pass | v9 measured |
|---|---|---|---|
| 1 | `meie_off_us_max` | **< 100 µs** | 28 908 µs |
| 2 | `plic_ext_trap_count` | **> 0** | 0 |
| 3 | `ipc_db_rx_isr` / `ipc_db_rx_poll` | **> 0 / ≈ 0** | 0 / 100 % |
| 4 | status prints **`ISR ALIVE since t_ns=…`** | yes | n/a |
| 5 | probe cell 2 (`INTSTS`≠0, pend 0) | **0** | unmeasurable |
| 6 | `plic_pending_word_or & 0x4000` | **set** | unmeasurable |
| 7 | blocks per consumer wake | **≈ 9** (≈13 wakes/s) | 1.00 |
| 8 | `ipc_coal_rings_age` | **≈ 13 × runtime\_s** | == publishes |
| 9 | coalescing identity | **holds** (v10 rule) | held, meaninglessly |
| 10 | `ipc_coal_rings_wm` | 0 | 0 |

Unchanged from v8/v9 and still required: `ipc_prio_dropped == 0`,
`ipc_bulk_dropped == 0`, `ipc_intclr_flips == 0`, `ipc_stray_* == 0`,
`ipc_plic_ipi_masked == 0`, `trap_count == 0`, CLINT jitter max in the low
microseconds.

If criterion 2 still fails while criterion 1 passes and cell 1 is non-zero, the
break is genuinely between the PLIC's context-0 output and this hart's external
line — a routing question — and for the first time that will be a supported
claim rather than an inference from a blind probe.

### 10.14.10 Rollback

| restore | how | notes |
|---|---|---|
| **v9** (`TCRNG006`) | `park` → `load tc_ring_v9.bin` → `start` | preserved in the deploy directory. **Same register map**, same wire protocol — fully interoperable in both directions. Reverting reinstates the 29 ms `MEIE` mask (i.e. the inbound-IRQ outage), the one-ring-per-block age sweep, and the blind probe; it changes nothing a consumer can observe on the wire |
| **v8** (`TCRNG005`) | `park` → `load tc_ring_v8.bin` → `start` | additionally reverts the chain instrumentation and puts the BULK age bound back to 10 ms |
| **v7** (`TCRNG004`) | `park` → `load tc_ring_v7.bin` → `start` | additionally reverts the ISR-first inbound path and coalescing |
| **v6 / v5 / v4** | as 10.13.7 | unchanged |
| source | revert `payload_ring.c` + `tc_shared.h` + `little_core.py` | **no address change to undo at all** — v10 touches exactly the words v9 touched. It is control flow, arithmetic and an appended header block |

**`IPC_SPEC.md` is unchanged.** Nothing in v10 is protocol-visible: no new
message type, no descriptor change, no doorbell semantics change. The BULK
coalescing window is the same 75 ms sec. 7 already covers; v10 merely makes the
payload actually honour it.


## 10.15 v11 (`TCRNG008`, `tc_ring.bin`) — a DIAGNOSTIC build: where is the little core's PLIC?

**This revision is not meant to ship.** It changes no transport behaviour, adds
no message type and moves no doorbell. Every line of v10 is intact; v11 only
adds observation, plus one deliberate, bounded, one-shot experiment that stalls
inbound commands for half a second.

### 10.15.1 What v10 settled, and the one thing it did not

The v10 run was green on every criterion it owned:

| | v9 | **v10** |
|---|---|---|
| `meie_off_us_max` | 28 908 µs | **45 µs** (`@site` r2l) |
| blocks per consumer wake | 1.00 | **8.08** at 12.9 wakes/s |
| coalescing identity | held meaninglessly | **holds** |
| little-core CPU | — | **0.536 %** |
| Linux-side PLIC | — | 111 750 000 irqs, **0 spurious** |
| `ipc_prio_dropped` / `_bulk_dropped` / `_intclr_flips` / `_stray_*` / `_ipi_masked` / `trap_count` | — | **all 0** |
| **`plic_ext_trap_count`** | 0 | **still 0** — `db_rx` 3990 poll / **0 isr** |

So the 29 ms mask was real and it is gone, and the inbound interrupt *still*
never arrives. What v10 bought instead is the sticky OR, and it is worth more
than the fix:

* **G1** `plic_pending_word_or = 0x82040000`. On the word holding sources
  96..127 the **little core** saw bits 18, 25 and 31 pend — sources **114, 121,
  127** — and **never bit 14, source 110**. The read works, the address
  arithmetic works, the word is not stuck at zero.
* **G2** Linux, with a driver on **hwirq 110** and our `INTEN 0x00010001`
  untouched, catches our doorbells **instantly**: 11 rings, 11 interrupts.
* **G3** Both cores name the **same physical word `0xF0000100C`** and read
  **different contents** out of it.

### 10.15.2 The two theories

**Theory A — per-hart alias.** CSR `0xfc1` (`= 0xF00000000` on the little core)
hands this hart a *hart-local alias* of one PLIC instance, and only the sources
whose gateways route to **this** hart are visible in it. 110 routes to the big
core. Watching bit 14 here can never succeed, no matter how short the `MEIE`
window gets. *(the Linux team's hypothesis)*

**Theory B — a second PLIC instance with its own source numbering.** 114 / 121
/ 127 are little-core peripherals on a little-core PLIC, and the four mailbox
`M2R` devices sit at **different indices** on it. The historical "claim 109 on
the little core" observation stays consistent if dev0 `M2R` happens to be 109
on both. If B holds, dev1 `M2R` is pending **right now**, under a number this
project has never looked at. *(the stronger variant, and the reason v11 sweeps
all 256 sources rather than watching one bit harder)*

A third outcome has to be nameable too, because it is the one that decides the
architecture:

**Theory C — the line is genuinely not routed to this hart.** Not under 110,
not under any other number. The little core cannot take the doorbell as an
interrupt at all, and the poll fallback is not a workaround — it *is* the
transport.

### 10.15.3 Three instruments

**(1) Dual-base read.** In the same pre-drain window v10's golden probe already
occupies, the sources-96..127 pending word is read twice: once through
`(CSR 0xfc1 & ~0xFFF) + 0x100C` and once through the compile-time literal
`0xF0000100C`. Both are stickily ORed and every differing pair is counted.

The two are *expected* to be identical arithmetic. That is the point: it is the
cheap control that puts "the CSR is not handing us a different window" on the
record instead of assuming it. `payload_ring.c` had never read CSR `0xfc1` at
all — only the v3 spike had — so its raw value is now published next to the
literal it is being compared against, in `plic_csr_base_raw` (`+0x500`) and in
the v1 field `csr_plic_base` (`+0x088`) that has sat at zero since v4. The
`csrr` may not exist on this hart; `start.S` already carries it at a known
label with `a0` pre-loaded to 0, and `trap_handler()` steps over it — **the one
synchronous exception this payload does not park on**, and only while
`plic_csr_base_init()` holds the flag.

A CSR value is *used* only if it is 4 KiB aligned and ≥ `0x10000000`; anything
else falls back to the literal, so a garbage CSR degrades the dual read into a
harmless self-comparison rather than into a wild pointer.

**(2) Full pending-array sticky capture, twice.** All **eight** pending words —
sources **0..255** — ORed in the same gated window, and the *same eight words*
ORed again once a second with **no gate at all**. The reading is a
subtraction: a bit present in the gated capture and absent from the ambient
baseline lit up **exactly when a doorbell was sitting in the mailbox**. Under
theory B, that bit *is* the doorbell.

`little_core.py status` prints both arrays, then annotates every set source
against the table this project actually knows — 26..31 spike-era probe, 101 DW
timer, 109..112 mailbox, 114 / 121 / 127 (little-core ambient) and 133 / 142 /
144 (seen on the Linux side) — and anything else prints as
`UNKNOWN - this project has never named it` with a **`<== NEW SOURCE FOUND: N`**
callout.

**(3) The one-shot claim-identification window.** 5 s after boot, once, for at
most **500 ms**:

1. journal the eight context-0 enable words exactly as found;
2. sweep sources 1..255 — source 0 does not exist in a PLIC — and raise to
   priority 1 **only those that read 0**. A source at priority 0 is globally
   disabled, so it is nobody's; a source someone else has already configured is
   left strictly alone and merely counted. That is what makes the restore a
   one-liner instead of a 256-word journal;
3. enable everything except bit 0 in context 0;
4. **suspend the fallback poll drain.**

Step 4 is the experiment. Our inbound source is **LEVEL**: if the poll drains
the mailbox counter, the gateway retracts the request and no claim can ever
name it. With the drain suspended, a doorbell that arrives inside the window
stays asserted for the whole window, and the keepalive at ~11/s guarantees at
least four of them.

Every claim lands in a 16-slot ring in claim order. Everything that is **not**
source 110 is masked on its first claim (old guard style) **and completed**,
for two hard reasons: 255 enabled `LEVEL` sources we cannot ack is an interrupt
storm, and a 500 ms storm starves the loop; and letting 109 / 111 / 112 run the
dry-claim guard would light `ipc_plic_ipi_masked`, which is one of v10's
zero-bars. The window must not be able to fail an acceptance criterion it has
nothing to do with.

Closing is ordered so it cannot race the ISR: enable words back **first** (after
which only 109..112 can deliver, so nothing can mask anything), then the raised
priorities back to 0, then a word-for-word read-back into
`plic_win_en_after[]`. Neither half takes a `TC_CS_*` window — putting ~500
MMIO accesses inside one would wreck v10's `meie_off_us_max < 100 µs` bar for a
one-shot probe. The six `li zero,1365` / `li zero,682` critical-section markers
are unchanged, six of each.

> **⚠ The one cost, stated plainly.** Inbound R2L commands **stall for up to
> 500 ms, once, about five seconds into the run**. Outbound telemetry, the
> heartbeat and the keepalive are untouched. The stall is counted in
> `plic_win_db_stalled`, so it is visible in the header rather than inferred
> from a gap in the timestamps. A second hazard is worth naming: source **111
> is Linux's inbound** and the window enables it in context 0. If context 0 is
> genuinely ours this costs nothing; if it is shared, Linux may miss up to one
> doorbell during those 500 ms — which their own keepalive covers, and which is
> itself a theory-A datum.

### 10.15.4 What each outcome looks like

`status` prints one of five verdict codes. This is the table to read the run
against:

| verdict | the shape of the evidence | what it means | what to do next |
|---|---|---|---|
| **`works`** | `plic_ext_trap_count > 0` **and** `ipc_db_rx_isr > 0` | the chain delivers on this hart after all; something v10 or v11 changed fixed it | drop the diagnostics, ship a v12 that is v10 plus nothing |
| **`B`** | `plic_win_new_src != 0` (a source outside 109..112 was **claimed**), **or** a bit set in `plic_pending_or` and absent from `plic_pending_base_or` | **theory B**: the mailbox is reachable here under a different source numbering, and v11 names the number | point `TCIP_IPI_SRC_IN` at that number, re-run v10 unchanged; expect `ipc_db_rx_isr` to come alive immediately |
| **`A`** | `plic_dual_mismatch != 0`, nothing novel pending, nothing claimable | **theory A**: CSR `0xfc1` addresses a hart-local alias and 110's gateway does not route into it | a routing question for the vendor firmware / devicetree — not something the payload can fix |
| **`C`** | window closed after the full 500 ms, `plic_win_claims` names no mailbox source, no novel bit, `plic_dual_mismatch == 0` | **theory C**: the dev1 `M2R` line is not routed to this hart on any numbering | stop treating the poll as a fallback. Make it the transport, document the latency bound, and delete the ISR path |
| **`nodata`** | `plic_win_state != 2` | the window has not closed yet | re-read `status` after t+5.5 s |

Theories A and B are not mutually exclusive; when both fire, v11 reports **B**,
because a named source number is the more actionable of the two.

Two secondary readings are worth taking off the same capture:

* if `plic_dual_mismatch == 0` (the expected case), theory A — if it holds at
  all — holds *inside one PLIC*, i.e. as gateway routing rather than as an
  addressing artefact. That is a materially different bug report;
* `plic_win_prio_nonzero` counts the sources someone else had already
  configured. On a hart with its own PLIC instance that number should be small;
  a large one is evidence the window is looking at the *shared* PLIC.

### 10.15.5 Register-map delta vs v10

The `0x91104xxx` acceptance bar **holds**, and it is the bar that matters:

| page | v10 | **v11** |
|---|---|---|
| `0x91104xxx` **stores** | `28` ×2, `30` ×3, `54` ×1 | **identical, address for address** |
| `0x91104xxx` **loads** | `0C, 20, 34, 38, 48, 60` | **same six addresses** |
| `lui` immediate set | 42 values | 45 — **3 added, 0 dropped** |
| CS markers | 6 × `li zero,1365`, 6 × `li zero,682` | **identical** |

The three new `lui` immediates are all named constants, not addresses:
`0x10000` (the `≥ 0x10000000` sanity floor on the CSR base), `0x80bf`
(135 000 000 ticks = 5 s at 27 MHz, the window's open time) and `0x8d9f`
(148 500 000 ticks = 5.5 s, its close time, which GCC folded).

The `0x91104038` and `0x91104060` *load multiplicity* drops from 3 static
copies to 2. Those are `dev1 M2R INTERR` and `dev2 M2R INTERR`, both read-only
diagnostic mirrors read once per pass from `ipc_mirrors()`; the count is how
many times GCC inlined the main-loop body, and the `if (plic_win_state == 1)`
branch changed that clone count. **No address appears or disappears and no
store changes.**

New PLIC MMIO, all of it either read-only or written only inside the one-shot
window:

| address(es) | access | where |
|---|---|---|
| `0xF00001000` .. `0xF0000101C` | **read only**, 8 words | the sticky capture (unrolled on purpose, so every word is a literal in the disassembly) and the 1 Hz baseline |
| `0xF00002000` .. `0xF0000201C` | read at open, all-ones store at open, restore store at close, read-back after | the ctx-0 enable array. `0xF0000200C` is v8's word and its access pattern is a superset of v8's |
| `0xF00000004` .. `0xF000003FC` | read + conditional store 1 at open; store 0 at close for the ones raised | the priority sweep. **Loop bounds: `src = 1 .. TC_PLIC_WIN_SRC_MAX-1` (255) in both `plic_win_open()` and `plic_win_close()`.** The base register is computed, so these do **not** resolve to literals in a static audit; both ends are pinned by `_Static_assert` instead |
| *(CSR `0xfc1` base)* `+ 0x100C` | read only | the dual-base read. Its base comes out of a CSR, so by construction it cannot appear as a literal either — that is the whole point of it |
| `0xF0200000` / `0xF0200004` | **unchanged** | threshold and claim/complete keep exactly the v9/v10 pattern |

### 10.15.6 Debug header — the v10 block

`TC_VERSION_RING` 9 → 10, append-only at `0x4E8`, `HDR_V10_LEN = 0x610`. A v9
parser still decodes everything it knew.

| offset | field | why |
|---|---|---|
| `0x4E8` | `plic_pend_csr_base` | the 96..127 word via the CSR-derived base |
| `0x4EC` | `plic_pend_lit_base` | …and via the literal `0xF0000100C` |
| `0x4F0` | `plic_dual_samples` | pairs taken |
| `0x4F4` | `plic_dual_mismatch` | **pairs that differed — non-zero proves theory A** |
| `0x4F8` / `0x4FC` | `plic_dual_or_csr` / `_lit` | sticky OR through each base |
| `0x500` | `plic_csr_base_raw` | CSR `0xfc1` as read by *this* payload |
| `0x508` | `plic_csr_base_trapped` | 1 if the `csrr` took an illegal-instruction trap |
| `0x50C` | `plic_csr_base_differs` | 1 if the usable base ≠ the literal |
| `0x510` | `plic_pending_or[8]` | **sources 0..255, sticky, gated** |
| `0x530` | `plic_pending_base_or[8]` | …the unconditional 1 Hz ambient baseline |
| `0x550` / `0x554` | `_or_samples` / `_base_samples` | sample counts for both |
| `0x558` | `plic_win_state` | 0 armed / 1 running / 2 done |
| `0x55C` | `plic_win_start_ns` | when it opened, ns since boot |
| `0x564` | `plic_win_dur_us` | how long it actually ran |
| `0x568` / `0x56C` | `plic_win_claims` / `_traps` | what happened inside it |
| `0x570` | `plic_win_ring[16]` | **the claimed ids, in order** |
| `0x5B0` | `plic_win_ring_n` | slots written |
| `0x5B4` / `0x5B8` / `0x5BC` | `_prio_set` / `_prio_restored` / `_prio_nonzero` | the priority sweep, and its undo |
| `0x5C0` / `0x5E0` | `plic_win_en_before[8]` / `_after[8]` | the enable journal and its read-back |
| `0x600` | `plic_win_en_restore_ok` | 1 if `after == before`, all eight words |
| `0x604` | `plic_win_masked` | foreign sources masked on first claim |
| `0x608` | `plic_win_new_src` | **the first claimed id outside 109..112 — "NEW SOURCE FOUND"** |
| `0x60C` | `plic_win_db_stalled` | main-loop passes whose drain was suspended |

### 10.15.7 Running it, and the acceptance criteria

```
# on the board
park ; load tc_ring.bin ; start
sleep 8                       # the window opens at t+5 s, closes at t+5.5 s
./little_core.py status
./little_core.py selftest     # host-side, no board needed
```

v11 is a diagnostic, so its acceptance bars are about **not breaking v10** plus
**having actually run the experiment**:

| # | criterion | pass |
|---|---|---|
| 1 | every v10 bar | unchanged: `meie_off_us_max < 100`, ≈8 blocks/wake, identity holds, all zero-bars 0 |
| 2 | `plic_win_state` | **2** (the window opened and closed) |
| 3 | `plic_win_dur_us` | ≈ 500 000 |
| 4 | `plic_win_en_restore_ok` | **1** |
| 5 | `plic_win_prio_set == plic_win_prio_restored` | **yes** |
| 6 | `plic_dual_samples` | **> 0** (the control actually sampled) |
| 7 | `plic_pending_base_samples` | ≈ runtime in seconds |
| 8 | `trap_count` | **0** — the CSR probe must not have parked the core |
| 9 | `ipc_plic_ipi_masked` | **0** — the window must not have tripped the dry-claim guard |
| 10 | `status` prints a verdict | one of `works` / `A` / `B` / `C` |

`plic_masked_count` **will** be non-zero after the window (it counts the
foreign sources masked on first claim) and that is expected, not a fault;
`plic_win_masked` is the same number attributed to the window.

### 10.15.8 Rollback

| restore | how | notes |
|---|---|---|
| **v10** (`TCRNG007`) | `park` → `load tc_ring_v10.bin` → `start` | preserved in the deploy directory. **Same wire protocol**, fully interoperable in both directions. Reverting drops the three instruments and the 500 ms one-shot stall, and nothing else — v11 changes no transport behaviour, so there is nothing else to lose |
| **v9** (`TCRNG006`) | `park` → `load tc_ring_v9.bin` → `start` | additionally reinstates the 29 ms `MEIE` mask and the one-ring-per-block sweep |
| **v8 / v7 / v6 / v5 / v4** | as 10.14.10 | unchanged |
| source | revert `payload_ring.c` + `tc_shared.h` + `little_core.py` + `spike.c` | `spike.c` only moves its `reserved` layout assertion from `0x4E8` to `0x610`; it publishes none of the v10 block |

**`IPC_SPEC.md` is unchanged.** Nothing in v11 is protocol-visible. The one
observable difference on the wire is that inbound R2L commands are not serviced
for up to 500 ms starting at t+5 s — a latency event, not a protocol change,
and the consumer's own retry/keepalive covers it.


## 10.16 v12 (`TCRNG009`, `tc_ring.bin`) — CLOSURE: inbound is poll-as-transport

v4 through v11 were, in the end, one long experiment with one question: can the
little core be interrupted by the K230 mailbox? v11 answered it. The answer is
**no** — not "not yet", not "not with these registers", but no, on this
silicon, ever. v12 is the build that acts on that answer.

### 10.16.1 The verdict

**Mailbox `M2R` interrupt outputs route to the big-core PLIC plane only. `R2M`
halves route nowhere. The little core cannot receive a mailbox interrupt on
this part.** There is no PLIC context, no enable bit, no priority and no
alternate base that changes it. `IPC_SPEC.md` amendment 22 is the protocol
statement; RESEARCH.md marks the mailbox→PLIC question **RESOLVED**.

### 10.16.2 The evidence corpus, in five lines

1. **One PLIC, one numbering.** T-Head CSR `0xfc1` hands out the same base the
   literal `0x0F00000000` names: `plic_dual_mismatch = 0` over the whole run.
   Theory B — a second PLIC instance with its own source numbering — is dead.
2. **Zero claims with everything enabled.** A one-shot 500 ms window enabled all
   **255** sources in context 0, raised **220** priorities from 0 to 1, set the
   threshold to 0 and suspended the inbound drain so nothing could retract a
   level: `plic_win_claims = 0`, `plic_ext_trap_count = 0`.
3. **The pending bit is never visible here.** Bit 14 of pending word 3 (source
   110) was never observed set in **5096** pre-drain samples.
4. **It is plainly visible there.** Linux, reading the same physical word
   `0x0F0000100C`, read `0x00044000` and took real interrupts on hwirq 110, 111
   and 112.
5. **So the gateways latch, somewhere this hart cannot see or claim.** Every
   software explanation was removed first, one per revision: v8 gave the ISR
   sole ownership of the counter, v9 put every link of the chain on the record,
   v10 cut the `MEIE` mask from 28 908 µs to 45 µs and made the golden probe
   unconditional, v11 swept the whole source space. Nothing was left.

### 10.16.3 What v12 removes

Everything below is inbound-interrupt machinery that can never run, plus the
instrumentation that proved so:

| removed | was |
|---|---|
| `trap_handler()` mcause-11 arm | the claim loop, dry-claim guard, unproductive-claim guard, per-source tallies, `plic_seen_bitmap` |
| `plic_init()` | priority / threshold / enable writes for sources 109..112 |
| `plic_set_src()` | the enable-bit read-modify-write |
| `plic_probe_pre_drain()` | v9/v10's golden probe |
| `plic_baseline_tick()` | v11 instrument (2), the 1 Hz sticky pending capture |
| `plic_win_open()` / `plic_win_close()` | v11 instrument (3), the claim window |
| `plic_csr_base_init()` + the CSR-`0xfc1` step-over in `trap_handler()` | v11 instrument (1), the dual-base probe |
| `ipc_service_isr()`, `isr_alive_stamp()` | the external-interrupt service path |
| `poll_counter_armed()` | the 250 ms arm / stall gate on the fallback poll |
| `csr_set(mie, MIE_MEIE)` | machine-external interrupts are never enabled; `mie` reads `0x80` (MTIE only) for the life of the run |
| **all six `MEIE` critical sections** and their `1365`/`682` markers | `TC_CS_POLL_DRAIN`, `_R2L`, `_PRIO`, `_PARK`, `_DOORBELL`, `_LOGRING` — they serialised the transport against the doorbell ISR, and there is no doorbell ISR |

The critical sections deserve their own note, because removing a lock is
normally how you introduce a bug. They are safe to remove because the payload
is now genuinely single-threaded: the **only** interrupt still live is the CLINT
MTIP tick, and an audit of `clint_tick_isr()` shows it writes exactly the
jitter/ISR counters in the debug header, `g_clint_next`, the `mtimecmp` register
and the private telemetry staging buffer in `.bss`. No ring, no descriptor, no
mailbox register. That is the same property that let v4..v11 leave MTIE unmasked
throughout — v12 just no longer has a second writer to guard against.

**The acceptance bar is subtractive for once:** the disassembly must contain
**no address in `0x0F0000xxx` or `0x0F0200xxx`**. Verified — v11 resolves to 28
distinct PLIC addresses, v12 to **zero**. The only `0x0F04xxxxx` addresses left
are CLINT `mtime` (`0x0F0400BFF8`) and `mtimecmp`, unchanged.

### 10.16.4 What v12 keeps — which is all of the transport

The CLINT 1 ms tick and its jitter statistics; the three SPSC rings; §4 framing
with attempt-monotonic `seq` and fully-costed SKIP; §5 block framing; HELLO,
TIME_SYNC, FAULT, the 100 ms keepalive; the `consumer_state` park handshake and
the whole fence discipline; the v10 `L2R_BULK` coalescer (watermark, age 75 ms,
wake rule, its own clock, retired windows, derived saved count); the outbound
doorbell at dev2 `M2R` INTSET `0x91104054` value `0`; `INTEN` on dev1 `M2R`.

**Nothing peer-visible moved.** `ipc_map_rev` stays **15**, the `0x91104xxx`
store set is byte-for-byte v7..v11's, and the Linux side needs no rebuild.

### 10.16.5 The inbound path, in full

```c
if (g_r2l.d != NULL) {
        H->plic_probe_sts_last = rd32(TCIP_D1_M2R_INTSTS);   /* mirror */
        H->plic_probe_samples  = H->plic_probe_samples + 1U; /* pass count */
        g_db_rx_mtime = now;
        g_db_drained  = 0U;
        ipc_drain_counter(now);      /* INTSTS -> INTCLR per count */
}
...
r2l_drain();                         /* TIME_SYNC answered in pass 1 */
```

That is the whole of it. Every pass of the main loop — one per ~1 ms, because
the MTIP tick wakes the `wfi` at the bottom — unconditionally. No arming, no
disarming, no 250 ms gate, no trap-count interlock, no window suspension.

Two header fields keep their names and change meaning, deliberately, because
the debug header is append-only and a rename would break the layout contract:

| field | offset | v12 meaning |
|---|---|---|
| `plic_probe_sts_last` | `0x4B4` | the last dev1 `M2R` INTSTS the poll read. Nothing to do with the PLIC |
| `plic_probe_samples` | `0x4C8` | the number of inbound poll passes |

### 10.16.6 The latency contract

| direction | mechanism | expected |
|---|---|---|
| **outbound** little → Linux consume | IRQ, PLIC source 111 (dev2 `M2R`) | **~50 µs** (measured phase-2: min 5, median 48, p90 89 µs over 72 293 interrupts, 0 spurious) |
| **inbound** Linux → payload consume | poll, ≤ 1 tick + processing | **≤ ~1.5 ms** worst case; ~0.5 ms mean (uniform arrival within a 1 ms tick) |
| **TIME_SYNC** round trip | their poll → our tick → our doorbell | **1–2 ms** expected |

The RTT row is an expectation, not a regression, and the honest wording matters:
**v11 measured 0.79 ms on silicon with this exact drain.** v11's ISR never
fired, so v11's inbound was already this code with two gates in front of it, and
the gates were never in the measured path. v12 is expected to match 0.79 ms, and
1–2 ms is the number to quote as a contract rather than as a measurement.

The inbound number is a **hard floor** set by the tick period, and it is the one
design consequence of the verdict: nothing needing sub-millisecond inbound
reaction on the little core can go through the mailbox. The bus-emulation work
is unaffected — its ≤ 1 ms turnaround closes entirely on the little core against
its own peripheral, and only its *configuration* arrives over TC-IPC.

### 10.16.7 Debug header — nothing appended

**v12 adds no field and moves no field.** `version` goes 10 → 11 because the
*behaviour* changed, not the layout. Every diagnostic field from the v8/v9/v10
blocks keeps its offset and reads 0: `plic_prio_110`, `plic_ext_trap_count`,
`plic_win_*`, `plic_pending_or[]`, `plic_dual_*`, `plic_csr_base_*`,
`meie_off_us_*`, `meie_cs_count`, `ipc_db_rx_isr`, `ipc_isr_*`,
`ipc_poll_fallback`, `ipc_poll_yield`. A v10 parser reading a v11 header is
correct in every field it knows about, and `little_core.py` parses versions
1..11.

### 10.16.8 Running it, and the acceptance criteria

```
make clean && make            # WSL, -Werror clean
python3 little_core.py selftest
python3 little_core.py park
python3 little_core.py load tc_ring.bin
python3 little_core.py start
python3 little_core.py status
```

Bars, all of them zero-bars or identities:

* `version == 11`, `build_id == "TCRNG009"`, `ipc_map_rev == 15`.
* `mie == 0x80` — MTIE only, MEIE clear. This is the CSR-level proof that no
  external interrupt is armed.
* `plic_ext_trap_count == 0`, `plic_claim_count == 0`, `ipc_db_rx_isr == 0`,
  `meie_off_us_max == 0`, `meie_cs_count == 0` — all structurally unreachable
  now, and they should read as such.
* `ipc_db_rx_poll == ipc_doorbell_rx` — the poll is the only consumer.
* `ipc_doorbell_tx == ipc_db_prio_sent + ipc_db_bulk_sent` — the v10 identity,
  now free rather than defended by a critical section.
* CLINT jitter unchanged from v10/v11 (mean ~0.5 µs, max ~1.2 µs): removing the
  masks must not have perturbed the tick.
* TIME_SYNC RTT ≤ 2 ms, and expected to land near v11's 0.79 ms.

### 10.16.9 Rollback

| restore | how | notes |
|---|---|---|
| **v11** (`TCRNG008`) | `park` → `load tc_ring_v11.bin` → `start` | preserved in the deploy directory. **Same wire protocol**, fully interoperable in both directions. Reverting reinstates the PLIC writes, the six `MEIE` critical sections, the three v11 instruments and the 500 ms one-shot inbound stall at t+5 s. There is no reason to do it except to re-run the diagnosis |
| **v10** (`TCRNG007`) | `park` → `load tc_ring_v10.bin` → `start` | as 10.15.8 |
| **v9 / v8 / v7 / v6 / v5 / v4** | as 10.14.10 | unchanged |
| source | revert `payload_ring.c` + `tc_shared.h` + `little_core.py` + `IPC_SPEC.md` + `RESEARCH.md` | `spike.c` is **untouched** by v12 and still builds byte-for-byte; `start.S` keeps `th_read_plic_base` because `spike.c` (v3) still uses it — only `payload_ring.c` stopped calling it |

**`IPC_SPEC.md` changes** — unlike every revision since v7. Amendment 22 is the
closing amendment, §7 and §8 are re-worded where they promised a little-side
ISR, and §10's "which source carries our inbound doorbell" item is closed with
"none". None of it is interop-critical: no register, no value and no wire format
moved, so a v11 peer and a v12 payload interoperate in both directions.

### 10.16.10 `ipc_tel_overrun` (the BULK-line `overrun=` field) — expected health counter

`ipc_tel_overrun` (0x39C) counts DEMO-TELEMETRY STAGING drops, upstream of the ring:
the 1 kHz tick ISR fills a lock-free double buffer; if the main loop has not shipped
the previous block by the time the next 10 ms block closes, the NEW block is dropped
(drop-new, same policy as the ring) and this counter increments. It is NOT a ring
overflow — `ipc_bulk_dropped` stays 0 and ring accounting is untouched. The staging
drop happens before seq_block assignment, so it is invisible in seq/gaps; this counter
is the only witness. Expected magnitude with the v12 payload: ~2-3/s, correlated with
the 1 Hz UART debug log (~25-30 ms of unmasked main-loop stall = 2-3 block closures
against a 2-deep buffer). Rising far above that = the main loop is stalling somewhere
new. Listed as a health counter, not an acceptance bar; if the ~2 % demo-stream loss
ever matters, the knobs are: shorter/less frequent UART log, or a deeper staging pool.
