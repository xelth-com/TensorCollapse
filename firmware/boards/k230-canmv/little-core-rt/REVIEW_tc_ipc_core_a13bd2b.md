# Review — xelixir `tc_ipc_core` + `rt-scaffold` @ a13bd2b

**Reviewer:** TensorCollapse (little-core-rt owner)
**Date:** 2026-08-24
**Subject:** `xelixir` `feat/intake270-lan`, commit `a13bd2b`
*"feat(tc-ipc): extract the transport into a no_std core, and a little-core scaffold on top of it"*
**Scope:** `crates/tc_ipc_core/`, `crates/dno2_agent/board/k230/rt-scaffold/` (note: the scaffold is
at `crates/dno2_agent/board/k230/rt-scaffold/`, not `board/k230/rt-scaffold/` as the brief had it),
`RUNBOOK.md` §6.
**Method:** read-only. Nothing in the xelixir tree was modified; no commits anywhere.
Working tree at review time was dirty in `crates/server`, `crates/xlt_*`, `.eck/` — **all outside
the reviewed paths**, so the checked-out state of the crate and scaffold is exactly `a13bd2b`.

---

## Verdict: **APPROVE-WITH-FIXES**

No critical findings. **Zero byte-compat divergence on any wire-visible field** — HELLO, BlockHdr,
TIME_SYNC, FAULT, the window header, the ring descriptor, the type map, the mailbox map and the
INTEN values all match `IPC_SPEC.md` and `spike/tc_ipc.h` field-for-field and value-for-value.

More than that: the RT discipline is not merely followed, it is documented *at each site with the
amendment that motivated it*. `fence.rs`, `window.rs`, `mailbox.rs` and `mmio.rs` read like the
hard-won rules were internalised rather than transcribed. The "no Atomics on the NC window" rule in
particular is stated with the correct *reason* (the peer is outside the Rust abstract machine), not
just as a prohibition.

Four majors, all small and local. None blocks a bring-up run:

* Fix **M2** and **M3** before deploy — five-line changes each.
* Fix **M4** before any image is flashed by hash.
* **M1 is an action on OUR header**, not theirs.

---

## Findings

| # | Sev | Where | Finding | Fix |
|---|---|---|---|---|
| M1 | major | `layout.rs:319` vs `spike/tc_ipc.h:95` | `T_XLT_LAST = 0x01FF` vs our `TCIP_T_XLT_LAST = 0x03FF`. **They match the spec; we don't.** `IPC_SPEC.md:235-237` splits 0x0100–0x01FF (xlt commands) from 0x0200–0x02FF (bus) and 0x0300–0x03FF. No *ID* differs, so nothing on the wire changes — but if either side uses `XLT_FIRST..=XLT_LAST` as a routing predicate the two disagree about 0x0200–0x03FF. | **Ours.** Rename `TCIP_T_XLT_LAST` → `TCIP_T_XLT_CMD_LAST = 0x01FF`, add `TCIP_T_XLT_OWNED_LAST = 0x03FF`. |
| M2 | major | `main.rs:397` (read) / `main.rs:573` (write) | **ISR/main sharing is wider than documented.** `on_tick` reads `s.seq_block`; `publish_telemetry` writes it *outside* the mask. `RUNBOOK.md:262` claims "the ISR touches only `ticks` and the current telemetry buffer". Benign in practice (aligned u32; worst case a stale ch3 value) but the stated invariant is false — exactly the drift Q6's hardening exists to prevent. | Stamp `seq_block` into `TelBuf` at swap time, or drop ch3's dependence on it. |
| M3 | major | `main.rs:480,508` vs `main.rs:665` | **`doorbell_sent` under-counts on L2R_PRIO.** `drain_r2l` pushes TIME_SYNC_RESP and rings, but never calls `prio.note_doorbell_sent(w)` — `prio_send` does. The descriptor counter Linux audits doorbells with drifts low by one per TIME_SYNC. | Call `note_doorbell_sent` alongside `ring_out` in `drain_r2l`. |
| M4 | major | `build.sh:9-11`, repo root | **Build is not reproducible; no toolchain pin.** `build.sh` claims `--gap-fill 0` makes "two builds of the same source byte-identical". My rebuild from identical source gave **10003 B / `d8910cbd…`** against their committed **9987 B / `a21c3d9b…`**. Same source, different toolchain. There is no `rust-toolchain.toml`. For an image flashed to a coreboard by hash, that matters. | Commit `rust-toolchain.toml` pinning the exact rustc; record objcopy vendor+version beside the hash in the RUNBOOK. |
| m5 | minor | `layout.rs:544` | **`cargo clippy` fails.** `HELLO_LEN == 0x5C && HELLO_LEN == 92` trips deny-by-default `eq_op`. Both operands *are* equal — that is the line's purpose — but any CI running clippy is red. | `#[allow(clippy::eq_op)]`, or split into two asserts. |
| m6 | minor | `seq.rs:121,128` | **seq wrap read as a producer restart.** Plain `>` rather than a wrapping distance: 0xFFFFFFFE→0x00000001 takes the `Some(_)` arm and silently reports no gap. ~8 months at 200 msg/s — but the rest of the crate is scrupulous about `wrapping_sub` for precisely this reason, and seq is the one index that isn't. | `let d = seq.wrapping_sub(prev); if d == 1 {…} else if d < 0x8000_0000 { gap }`. |
| m7 | minor | `ring.rs:326`, `seq.rs:113`, `main.rs:566,662` | **A producer seq of 0xFFFFFFFF collides with `SKIP_SEQ`.** Nothing stops a real message being pushed with the sentinel — the scaffold's counters are plain `wrapping_add(1)` — and that message is then silently excluded from sequence accounting. | Producer skips the sentinel (`if seq == SKIP_SEQ { seq = 0 }`), or `push()` rejects it. |
| m8 | minor | `main.rs:385` | **Silent, uncounted sample loss with a corrupted timebase.** `if b.n < DEMO_MAX_SAMPLES` drops the sample with no counter. Since the block header declares a fixed `period_ticks` from `t0`, a sample dropped mid-buffer silently mis-times every later sample in that block. Unreachable at shipped numbers (512-sample ceiling = 5.12 s vs a 100 ms flush) but it is a correctness cliff with no alarm. | Add a `tel_overrun` counter to the debug block; a non-zero one means the block's timebase is not trustworthy. |
| m9 | minor | `mailbox.rs:214-215` | **`MAX_ACKS_PER_PASS` is dead code.** INTSTS is masked to 2 bits, so `pending` is 0..3 and can never reach the clamp of 16. Harmless, but it reads as a live bound and would mislead anyone who later widens the line mask. | Drop it, or assert the relationship. |
| m10 | minor | `mmio.rs:89,98`; `RUNBOOK.md:197` | **`mask_us_max` mostly measures its own instrumentation.** Each `mtime()` is a 3-read hi/lo/hi loop, so the bracket costs 6 CLINT accesses around a 2-store window. Conservative as claimed, but dominated by the probe — "single digits" is not an acceptance bar for the *mask*. | See §6 answer (7). |
| n11 | nit | `lib.rs:52` | `#![cfg_attr(not(test), no_std)]` means the 45 host tests run against a **std** build; the `no_std` path is covered only by cross-compilation. | Add a CI step for `--target riscv64imac-unknown-none-elf --no-default-features` (I ran it; clean). |
| n12 | nit | `ring.rs:149` | `Ring::free()` is a non-wrapping `size - used` — the one subtraction in a module whose doc comment is about exactly that. Safe for both owners given the read order (`head` read before `tail`, and `tail` only advances, so `used` can only be under-estimated). | Comment the read-order argument, or make it saturating. |
| n13 | nit | `main.rs:304-305` | `coal_t0` is never initialised in `ipc_init` (`coal_rung_head` and `coal_last_ring` are). It happens to be set before first use only because `publish_telemetry` runs before `bulk_coalesce` in `service()`. Correct today, fragile. | Initialise it to `boot_mtime` alongside the others. |
| n14 | nit | `RUNBOOK.md:230` | §6 is described as six open questions; it contains **seven**. All seven are answered below. | — |

---

## Checklist

| Rule | Result | Evidence |
|---|---|---|
| No Atomics on the NC window (volatile + explicit fences only) | **PASS** | `window.rs:134-140` states the rule with the correct reason; `grep` finds no `Atomic` on any window path. |
| `fence w,w` before head publish | **PASS** | `ring.rs:345-346` — payload, fence, then `D_HEAD`. |
| `fence iorw,iorw` before INTSET | **PASS** | `mailbox.rs:202-203`. |
| All 64-bit window values lo/hi u32 pairs; reader accepts either width | **PASS** | `window.rs:195-207`; every codec encodes as pairs. |
| CLINT strictly 32-bit hi/lo/hi | **PASS** | `mmio.rs:35-44`. `mtimecmp` is also 32-bit *and* written high-first-to-sentinel (`mmio.rs:52-56`) — better than required. |
| Mask windows µs-scale, NEVER containing UART/log | **PASS** | Only masked region is the two-store buffer swap (`main.rs:539-547`). `debugblk.rs:16-19` states the single-owner rule; the ISR contains no log call. |
| Little-core inbound per-tick poll; NO PLIC code at all | **PASS** (structurally) | Zero PLIC addresses in scaffold source; `mie` only ever receives bit 7 / MTIE (`mmio.rs:120`), MEIE never set. My own objdump canary on **both** their committed `.dis` and my rebuild: clean for `0x0F0000xxx` / `0x0F0200xxx`. |
| Doorbell value = line NUMBER 0x0 | **PASS** | `layout.rs:447-449`, asserted `layout.rs:514`. |
| INTEN written by consumer only | **PASS** | `mailbox.rs:190-191` writes only `D1_M2R_INTEN` (our consume half). dev2 INTEN never written; asserted as Linux's at `layout.rs:477-480`. |
| Header/descriptor offsets pinned by asserts | **PASS** | 134 static asserts; every offset matches `tc_ipc.h` field-for-field. |
| `wrapping_sub`-only index math | **PASS** for ring indices (`ring.rs:143,185,194,201`); exceptions at m6, n12. |
| SKIP fullness = `skip_bytes + 8 + len_padded` | **PASS** | `ring.rs:314-316` is exactly the amendment-12 rule, with a named regression test. |
| seq attempt-monotonic incl. drops | **PASS** | `main.rs:566` bumps before the push and on the `Err` arm. |
| Mailbox map (0x91104054 / 0x34 / 0x30 / 0x28; 0x00010003 then 0x00010001) | **PASS** | All four addresses and both INTEN values exact and asserted. |

### Byte-compat cross-check — `layout.rs` vs `IPC_SPEC.md` vs `spike/tc_ipc.h`

Every item below verified numerically against **both** references. **Zero mismatches.**

* Window: base `0x7F000000`, hdr `0x1000`, R2L `+0x10000`/64K, PRIO `+0x20000`/64K, BULK `+0x40000`/4M.
* Descriptors: `0x100`/`0x140`/`0x180`, stride `0x40`, defined length `0x24` — incl. **`consumer_state` @ +0x1C**.
* Header `0x00`–`0x50`: magic/version/flags/boot/session/features(lo,hi)×2/max_msg/heartbeat/three desc offsets/trap_count/mcause/mepc/mtval — the full amendment-4 layout.
* `MAGIC 0x54434950`, `VERSION 2`, `PROTO_REV 2`, `MAX_MSG 16384`, flags bit0/1/2, all 8 feature bits.
* **HELLO 92 B** — field-for-field against `IPC_SPEC.md:25-42` and `struct tcip_hello`: off-then-size, rings bulk→prio→r2l, tag @0x3C len 32.
* **BlockHdr 24 B** — `t0_lo/hi`, `period_ticks`, `n_samples`, `n_ch@0x10`, `fmt@0x11`, `ch_map@0x12`, `seq_block@0x14`. FMT 0–4.
* **TIME_SYNC 12 / 20 B**, **FAULT 36 B** — match `struct tcip_tsync_req/rsp` and `struct tcip_fault` exactly.
* Type map: matches `IPC_SPEC.md:232-241` exactly (see M1 re: our own header).
* SKIP: `len` = payload bytes to skip, consumer advances `8 + len`, sentinel seq `0xFFFFFFFF` — `ring.rs:190-198` / `320-327`.
* IPI: all 20 register addresses, `IPI_LINE 0`, `IPI_VAL 0x0`, `INTEN_RESET 0x00010003`, `INTEN_STEADY 0x00010001`, sources 109–112.
* CLINT `0x0F0400BFF8/BFFC`. Coalescing `WATERMARK 32768`, `AGE_MS 75`, `WAKE_IDLE_MS 150`, `KEEPALIVE_MS 100`.

---

## Test & build results

| Run | Result |
|---|---|
| `cargo test` (default = `timefit`) | **45 passed**, 0 failed — matches their claim exactly |
| `cargo test --all-features` | **45 passed**, 0 failed |
| `cargo test --no-default-features` | **39 passed**, 0 failed (6 are the TimeFit tests) |
| `cargo build --release --target riscv64imac-unknown-none-elf --no-default-features` | **clean** (target added via rustup; was not installed here) |
| `cargo build --release --target riscv64imac-unknown-none-elf` (timefit) | **clean** — no `libm`, as claimed |
| `cargo build --release` (scaffold) | **clean**, ELF 198344 B |
| `cargo clippy` (crate) | **FAILS** — 1 error (`eq_op`, m5) + 10 warnings (mostly `is_multiple_of`) |
| `cargo clippy --release` (scaffold) | 1 warning, no errors |
| Binary reproduction | **DIFFERS** — mine 10003 B `d8910cbd…`, theirs 9987 B `a21c3d9b…` (M4). rustc 1.97.0 + llvm-objcopy here vs their GNU objcopy/unknown rustc. |
| PLIC canary — their committed `rt_scaffold.dis` | **clean** |
| PLIC canary — my own rebuild + `llvm-objdump -d` | **clean** |
| PLIC structural check | **0 PLIC addresses in scaffold source**; `mie` never receives MEIE. Stronger than the grep. |

The 45-test claim is accurate. The scaffold builds from a clean checkout with only `rustup target add`.

---

## RUNBOOK §6 — recommended answers

*Recommendations only; the final call is the supervisor's.*

**(1) Demo flush cadence, 100 ms.**
The real problem isn't 100 ms vs the spec's 10 ms floor — it's that **at 100 ms the two bounds are
inverted against our coalescing age of 75 ms**: every block is already older than `COAL_AGE_MS` when
the next arrives, so rule (c) fires on essentially every block, the watermark rule (b) is dead at
this rate, and the demo rings ~10 doorbells/s while never actually coalescing anything.
*Recommend* dropping the flush to **25 ms**, so ~3 blocks batch under the 75 ms age bound and the
coalescer is genuinely exercised — the scaffold exists to demonstrate the discipline, and a demo
that never coalesces doesn't demonstrate it. Do **not** chase the size bound: 4 KiB at 100 S/s is
5.12 s. If 100 ms is kept, say so in the RUNBOOK and don't read the demo's doorbell rate as evidence
the coalescer works.

**(2) Debug block at 0x7FF20000 with magic "XLTD".**
**Keep it exactly as is — do not publish a `tc_hdr` subset.** v12 actually spans
`0x7FF00000..0x7FF04FFF` (`tc_shared.h:4-7`: 4 KiB header + 16 KiB ring at +0x1000);
`0x7FF05000..0x7FFFFFFF` is declared "reserved (future rings)". Their block and its 64 KiB log ring
(`0x7FF20000`, `0x7FF21000..0x7FF30FFF`) sit in that reserved span — no live collision, and the two
images never run simultaneously anyway, so the only real hazard is a host tool misparsing. A
distinct magic is the correct defence; a half-implemented `tc_hdr` would be strictly worse, because
`little_core.py status` would then decode a header whose fields mostly don't exist.
**Action on us:** amend `tc_shared.h` to reserve `0x7FF20000..0x7FF30FFF` for the xelixir scaffold so
a future spike ring cannot land there.

**(3) Type 0x0011.**
**Confirmed free — but it is ours to grant, not theirs to take.** §6 gives 0x0010–0x00FF to TC
(little→Linux telemetry); 0x0010 is our synth demo (`tc_ipc.h:93`), 0x0011 is unallocated. Direction
and range are both right. *Recommend* we formally allocate **`0x0011` = "xelixir rt-scaffold demo
telemetry (XLTRUST01)"** in the §6 table so it cannot be double-booked, and restate that further
TC-range IDs come from us while 0x0100–0x03FF stays theirs.

**(4) No R2L production.**
**Correct and intentional; no change.** R2L is Linux→little, so the little side is the consumer and
the "R2L overflow is a hard fault" rule (§9) binds *their agent*. Right call to flag it. Two asks:
implement the rule agent-side, and note that `ipc_init`'s comment (`main.rs:258-263`) describes the
amendment-11 "log loudly on a non-zero R2L head you did not zero" behaviour but **the code does not
actually check it** — worth adding, it is three lines.

**(5) Keepalive body.**
*Recommend* a small stats digest over the single zero byte. A 1-byte NOP is spec-legal (len > 0) but
wastes a guaranteed 100 ms slot. Suggest **16 bytes — `u32 ticks, u32 blocks, u32
dropped_msgs_bulk, u32 mask_us_max`** — giving the consumer liveness *and* the three numbers it
would otherwise read out of `/dev/mem`, at zero cost at 10 msg/s. If the body becomes normative,
move it to **type 0x0006 STATS**, which §6 already reserves for exactly this; keep 0x0000 only while
the body stays a filler byte.

**(6) ISR/main sharing: convention vs `UnsafeCell` + critical-section token.**
What is *actually* shared today: `ticks` (ISR writes, main reads); `tel[tel_cur]` + `tel_cur`
(ownership handed over inside the mask — the part that is done right); and **`seq_block`** (ISR reads
`main.rs:397`, main writes unmasked `main.rs:573` — undocumented, finding M2).
Given the little core needs **no external ISR at all** (poll-only, amendment 22) and the only ISR is
the CLINT tick, an `UnsafeCell` + critical-section token is heavier than the problem.
*Recommend the minimal sound structure:* split `Rt` into `TickState { ticks, tel: [TelBuf;2],
tel_cur }` and `MainState { … }`, hand the ISR a `&'static mut TickState` and the main loop a
`&'static mut MainState`, and make the buffer handover a single `AtomicU32` generation counter **in
ordinary core-local DRAM** — the no-Atomics rule is about the shared *NC window*, and this is not
that, so an atomic here is both sound and correct. Then **delete the mask entirely**: the swap
becomes one atomic store and the image has no masked region left, which is a strictly better answer
to the mask-window rule than measuring it. Fix `seq_block` by stamping it into `TelBuf` at swap time.

**(7) `mask_us_max` conservative accounting.**
Keep the conservative number but relabel it — **as built it mostly measures itself** (6 CLINT reads
bracketing a 2-store window). If (6) is taken and the mask disappears, drop the field rather than
leave it reading 0. If the mask stays, rename it **`mask_us_max_incl_probe`** in the RUNBOOK table so
nobody reads a single-digit value as the true window width.

---

## Interop plan

**The structural win is already banked.** Both ends link the same crate — the agent pulls it with
`features = ["std"]` behind its `k230` feature (`dno2_agent/Cargo.toml:31,71`, used in
`src/tc_ipc.rs`), the scaffold with `default-features = false`. HELLO / BlockHdr / FAULT / TIME_SYNC
framing is **one implementation, not two**, so the entire class of "two sides disagree about one
table" bug is absent by construction rather than by review.

**Bring-up order, when cleared.** Park v12 → `load rt_scaffold.bin` → `start`, then run
`little_core.py ipc --walk` **from the host first** — *our* decoder against *their* producer — before
pointing their agent at it. That is the real interop test. Pass condition: HELLO decodes with tag
`XLTRUST01`, and 0x0011 blocks decode with `n_ch=4`, `fmt=0`, `ch_map=0x000F`,
`period_ticks=270000`, `seq_block` incrementing by exactly 1.

**What to watch**

* `dropped_msgs` / `dropped_bytes` must stay **0**. Anything else means our drain is slower than
  their ~10 blocks/s, which would be alarming on its own.
* **Stray probes at debug `0x5C`/`0x60`/`0x64` — GROWTH is the alarm.** A mailbox-map mismatch is the
  one failure that otherwise looks exactly like success. Settled non-zero counts after a warm start
  are fine; only growth signals.
* `doorbell_sent` on PRIO vs the host's observed doorbell count: **expect a drift low by exactly the
  TIME_SYNC count until M3 is fixed.** Do not file that as a mailbox bug.
* `trap_count` = 0 and `mcause`/`mepc`/`mtval` = 0. `mcause = 0xFFFFFFFFFFFFFFFF` is a Rust panic,
  not a hardware fault.
* The demo pattern (ramp / `0xFFFF-ramp` / triangle / `seq_block`) — this is what separates a decode
  bug from a transport bug with no instrument attached. Use it.
* Before blaming the scaffold for "doorbells sent, consumer never wakes": confirm **the agent** wrote
  dev2 M2R INTEN `0x91104050` and claimed PLIC 111. INTEN belongs to the consumer (amendment 19), and
  that is the agent's job, not the scaffold's. `RUNBOOK.md:224` already names this failure mode.

**Regression guard.** v12 (`tc_ring.bin`) stays one `little_core.py reload` away throughout; the
RUNBOOK documents the path back. The board stays on v12 until these fixes land — which is exactly
what their own STATUS block already says.
