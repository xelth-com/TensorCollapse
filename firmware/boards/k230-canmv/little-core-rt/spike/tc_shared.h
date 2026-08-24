/*
 * tc_shared.h - layout of the Linux <-> little-core shared window.
 *
 * Physical base: 0x7FF00000, size 1 MiB (see RESEARCH.md sec. 2.3).
 *   +0x0000 .. +0x0FFF   header (this struct, padded to 4 KiB)
 *   +0x1000 .. +0x4FFF   text log ring, 16 KiB circular ASCII
 *   +0x5000 .. +0xFFFFF  reserved (future rings, sec. 3.6)
 *
 * Every offset below is asserted at compile time in spike.c.  The same table
 * is reproduced in README.md and parsed by little_core.py.
 *
 * Endianness: little.  All fields are naturally aligned.
 * Coherency: the little core runs with the D-cache DISABLED (MHCR.DE = 0) and
 * additionally issues dcache.ciall + l2.iall + sync.is after every publish, so
 * plain physical stores are visible to Linux without any PTE attribute games.
 */
#ifndef TC_SHARED_H
/* Debug-zone map (phys): 0x7FF00000..0x7FF04FFF = this tc_hdr + text ring (spike/
 * tc_ring, magic TC20). 0x7FF20000..0x7FF30FFF = RESERVED for the xelixir Rust
 * rt-scaffold debug block (magic "XLTD", their layout) - agreed 2026-08-24. Keep
 * future tc_hdr growth below 0x7FF20000. */
#define TC_SHARED_H

#include <stdint.h>

#define TC_SHM_BASE        0x7FF00000UL
#define TC_SHM_SIZE        0x00100000UL
#define TC_RING_OFFSET     0x00001000UL
#define TC_RING_SIZE       0x00004000UL   /* 16 KiB */

#define TC_MAGIC           0x54433230U    /* "TC20" little-endian: '0','2','C','T' */
#define TC_VERSION         3U             /* spike.c (TCSPK003) */
/*
 * payload_ring.c (TCRNG005) publishes 7.  TC_VERSION stays at 3 on purpose so
 * spike.c's `_Static_assert(TC_VERSION == 3U)` keeps holding and the v3 spike
 * remains buildable byte for byte; the ring payload writes TC_VERSION_RING
 * into the same `version` field.  little_core.py accepts 1..6.
 *
 * 5 -> 6 because v7 (TCRNG004) appends a two-word v6 block at 0x400 for the
 * third abandoned mailbox half (dev0 R2M).  Append-only as always: a parser
 * that stops at 0x400 still decodes everything it knew about.
 *
 * 6 -> 7 because v8 (TCRNG005) appends a v7 block at 0x408: the isr/poll split
 * on the inbound doorbell and the L2R_BULK coalescing statistics.
 *
 * 7 -> 8 because v9 (TCRNG006) appends a v8 block at 0x440: the PLIC DELIVERY
 * CHAIN, link by link.  v8 restructured the inbound path and the external trap
 * STILL never fired (ipc_plic_src_count[110] == 0, db_rx_isr == 0, 100 % poll
 * fallback), so v9 stops guessing which link is broken and reports all of
 * them: source 110's priority, context 0's threshold, the enable word, the
 * PENDING word sampled at the moment INTSTS says a doorbell is sitting there,
 * mie/mstatus/mtvec as they actually are in the steady loop, and how long the
 * loop keeps MEIE masked.  Plus one honest arithmetic fix, ipc_coal_rings_tick
 * (see the field).  little_core.py accepts 1..8.
 *
 * 8 -> 9 because v10 (TCRNG007) appends a v9 block at 0x4A8.  v9's own run,
 * plus the Linux team's counter-experiments, moved the fault OUT of the
 * mailbox->PLIC link and INTO this payload's main loop:
 *
 *   - link 1 is INTACT.  Linux attached a driver to hwirq 110 with our INTEN
 *     0x00010001 untouched and took an interrupt INSTANTLY off the latched
 *     pending bit, then 5 rings = 6 irqs / 5 acks clean.  The mailbox does
 *     drive the PLIC at 109 + devn with the enables we programmed.
 *   - our v9 telemetry says meie_off_us_max = 28908.  The loop kept mie.MEIE
 *     masked for TWENTY-NINE MILLISECONDS - the 1 Hz serial log block sits
 *     inside the blanket mask - and the armed poll fallback drained the
 *     LEVEL source inside that window, so the request was retracted before
 *     the hart could ever be interrupted.  v7's mechanism, one layer out.
 *
 * The v9 block is therefore about proving the restructure: per-critical-
 * section MEIE accounting (meie_off_us_site / meie_cs_count), an
 * UNCONDITIONAL golden probe that can finally observe the pending-latched /
 * counter-drained state v9's INTSTS gate discarded (plic_probe_cell[],
 * plic_pending_word_or), the first-ISR-alive timestamp, and the coalescing
 * counters needed to state coalesced + rung == published as an identity.
 * little_core.py accepts 1..9.
 *
 * 9 -> 10 because v11 (TCRNG008) appends a v10 block at 0x4E8.  The v10 run was
 * GREEN everywhere except the one thing it was built to fix:
 *
 *   - meie_off_us_max = 45 us (v9: 28908), coalescing 8.08 blocks/wake at
 *     12.9 wakes/s, the identity HOLDS, 0.536 % of a core, 111 750 000 PLIC
 *     interrupts on the Linux side with 0 spurious, every zero-bar clean.
 *   - and plic_ext_trap_count is STILL 0.  db_rx_poll = 3990, db_rx_isr = 0.
 *
 * What v10 DID buy is the sticky OR, and it is the whole reason this revision
 * exists.  plic_pending_word_or came back 0x82040000: on the word that holds
 * sources 96..127, the little core saw bits 18, 25 and 31 - sources 114, 121
 * and 127 - pend at some point, and NEVER bit 14 (source 110).  Meanwhile
 * Linux, on the same nominal physical word 0xF0000100C, catches our INTEN'd
 * doorbells on hwirq 110 instantly, 11 for 11.  The mailbox asserts, the
 * gateway latches, and the SAME ADDRESS READS DIFFERENTLY FROM THE TWO CORES.
 *
 * There are exactly two ways that happens, and v11 is a DIAGNOSTIC build that
 * tests both at once:
 *
 *   THEORY A - PER-HART ALIAS.  The little core's PLIC window is a hart-local
 *   alias of the same instance, and the sources visible in it are the ones
 *   whose gateways route to this hart.  110 routes to the big core, so it can
 *   never appear here no matter how long we watch.
 *   THEORY B - A SECOND PLIC INSTANCE WITH ITS OWN SOURCE NUMBERING.  114 /
 *   121 / 127 are little-core peripherals, and the mailbox M2R devices sit at
 *   DIFFERENT indices on this PLIC.  If so the doorbell is pending right now,
 *   under a number nobody has ever watched.
 *
 * So the v10 block is three instruments:
 *
 *   (1) DUAL-BASE READ.  The 96..127 pending word read through the base
 *       derived from CSR 0xfc1 and through a compile-time literal
 *       0xF00000000, sample for sample, with a mismatch counter.  The two are
 *       expected to be the same arithmetic; this is the cheap control that
 *       says so on the record instead of by assertion.
 *   (2) FULL PENDING-ARRAY STICKY CAPTURE.  All eight words - sources 0..255
 *       - ORed in the same pre-drain window, plus a second, unconditional
 *       1 Hz baseline so ambient sources can be subtracted.  Under theory B
 *       one unexpected bit lights EXACTLY when INTSTS says a doorbell is
 *       sitting in the mailbox.
 *   (3) A ONE-SHOT CLAIM-IDENTIFICATION WINDOW, ~5 s after boot: every source
 *       0..255 enabled in context 0 at priority 1, the fallback poll drain
 *       SUSPENDED for up to 500 ms so the counter cannot be drained out from
 *       under the gateway, and every claimed id recorded into a 16-slot ring.
 *       If the mailbox is claimable on this PLIC under ANY number, this names
 *       it.  Afterwards the enable array is restored word for word and every
 *       priority we raised from 0 is put back to 0.
 *
 * little_core.py accepts 1..10.
 *
 * 10 -> 11 because v12 (TCRNG009) IS THE CLOSURE BUILD AND APPENDS NOTHING.
 * The v11 run answered the question the v8/v9/v10/v11 blocks were built to
 * ask, and the answer is that the little core CANNOT receive a mailbox
 * interrupt on this silicon: the dual-base probe found mismatch = 0 (one PLIC,
 * one numbering), the 500 ms claim window over all 255 sources with 220
 * priorities raised took ZERO claims, and bit 14 of the pending word was never
 * seen set in 5096 samples while Linux read the same physical word as
 * 0x00044000 and trapped on hwirq 110/111/112.  M2R interrupt outputs route to
 * the big-core PLIC plane only; R2M halves route nowhere.  IPC_SPEC amendment
 * 22 states it; RESEARCH.md marks the question RESOLVED.
 *
 * So v12 removes the inbound ISR, the PLIC init, every PLIC probe and window,
 * the CSR-0xfc1 read and all six MEIE critical sections, and makes inbound an
 * unconditional per-tick poll (worst case one ~1 ms tick).  The version bumps
 * because the BEHAVIOUR changed, not the layout: THIS REVISION MOVES NO FIELD
 * AND ADDS NO FIELD.  Every diagnostic field from the v8/v9/v10 blocks keeps
 * its offset and reads 0 - plic_prio_110, plic_ext_trap_count, plic_win_*,
 * plic_pending_or[], plic_dual_*, plic_csr_base_*, meie_off_us_*, meie_cs_count,
 * ipc_db_rx_isr, ipc_isr_*, ipc_poll_fallback, ipc_poll_yield.  A v10 parser
 * reading a v11 header is correct in every field it knows.
 *
 * Two fields keep their names and change meaning, deliberately, because the
 * header is append-only and renaming would break the layout contract:
 *   plic_probe_sts_last  - now simply the last dev1 M2R INTSTS the poll read
 *   plic_probe_samples   - now the number of inbound poll passes
 * Neither has anything to do with the PLIC any more.  The TC_CS_* ids below
 * also keep their values although nothing sets meie_off_us_site now.
 *
 * little_core.py accepts 1..11.
 */
#define TC_VERSION_RING    11U

/*
 * VERSIONING RULE: this header is APPEND-ONLY.  Every offset that existed in
 * v1 (0x000 .. 0x107, up to and including plic_seen_bitmap) keeps its offset
 * forever; v2 fields start at 0x108, carved out of the old reserved[] tail.
 * A v1 parser reading a v2 header therefore still works, and little_core.py
 * decides what to print off the `version` field.
 */
#define TC_CMU_SLOTS       4U            /* clock gates we are allowed to touch */
#define TC_CLINT_BUCKETS   8U            /* jitter histogram buckets (v3) */
#define TC_DWT_STEPS       8U            /* DW-timer programming-order snapshots (v3) */
#define TC_DRAM64_PATTERN  0x0123456789ABCDEFULL   /* 64-bit DRAM access probe (v3) */
#define TC_IPC_PLIC_SRCS   4U            /* IPI PLIC sources 109..112 (v4).  v7
                                          * ENABLES only 109/110/112 in ctx 0:
                                          * 111 is Linux's inbound (dev2 M2R)
                                          * and claiming it would steal their
                                          * doorbell.  The count array still
                                          * covers all four. */

/* tc_hdr.flags bits */
#define TC_F_PLIC_SILENT   (1U << 0)  /* no external IRQ arrived in the probe window */
#define TC_F_UART_DEAD     (1U << 1)  /* UART2 THRE never went ready -> clock gated? */
#define TC_F_TIMER_POLLED  (1U << 2)  /* jitter measured by polling, not by ISR */
#define TC_F_DCACHE_OFF    (1U << 3)  /* always set by this spike; documents the choice */
#define TC_F_MBOX_VIA_PLIC (1U << 4)  /* at least one doorbell arrived as PLIC IRQ */
#define TC_F_TIMER_VIA_PLIC (1U << 5) /* timer source identified on the PLIC */
#define TC_F_RUNNING       (1U << 6)  /* set once the main loop is entered */
/* --- v2 --- */
#define TC_F_TIMER_RUNNING (1U << 7)  /* DW timer CURRENT_VALUE observed moving */
#define TC_F_CMU_TOUCHED   (1U << 8)  /* we wrote at least one clock gate bit */
#define TC_F_MTIME_LD64_BAD (1U << 9) /* a 64-bit ld from CLINT mtime is corrupt */
/* --- v3 --- */
#define TC_F_CLINT_TICKING (1U << 10) /* CLINT MTIP periodic tick is running */
#define TC_F_DWT_RESET_PULSED (1U << 11) /* we pulsed SYSCTL_RESET_TIMER0 */
#define TC_F_DWT_FREERUN_OK (1U << 12)   /* CURRENT_VALUE moved in free-running mode */
#define TC_F_CMU_MUX_FIXED (1U << 13) /* timer0 muxed OFF timerx_pulse_in onto timer0_clk_src */
#define TC_F_DRAM64_OK     (1U << 14) /* 64-bit sd/ld to the shared window round-trips */
/* --- v4 (payload_ring.c, TC-IPC v2) --- */
#define TC_F_IPC_UP        (1U << 15) /* TC-IPC window published, flags.bit0 set */
#define TC_F_IPC_HELLO_ACK (1U << 16) /* a HELLO_ACK (0x0002) arrived on R2L */
#define TC_F_IPC_LINUX_UP  (1U << 17) /* TC-IPC header flags.bit1 observed set */
#define TC_F_IPC_FAULT     (1U << 18) /* a trap was reported over TC-IPC, core parked */

/*
 * v11 (TCRNG008) diagnostic constants.  All five are parsed by little_core.py
 * and pinned by _Static_assert in payload_ring.c, so they live here.
 */
#define TC_PLIC_PEND_WORDS  8U      /* sources 0..255, 32 per word */
#define TC_PLIC_WIN_RING    16U     /* claim ids recorded in the window */
#define TC_PLIC_WIN_DELAY_MS  5000U /* window opens this long after boot */
#define TC_PLIC_WIN_LEN_MS     500U /* ... and closes this long after that */
#define TC_PLIC_WIN_SRC_MAX    256U /* sources swept: 1 .. TC_PLIC_WIN_SRC_MAX-1 */

struct tc_hdr {
	/* 0x000 */ uint32_t magic;                 /* TC_MAGIC */
	/* 0x004 */ uint32_t version;               /* TC_VERSION */
	/* 0x008 */ uint32_t spike_boot_count;      /* +1 on every start with a valid magic */
	/* 0x00C */ uint32_t flags;                 /* TC_F_* */
	/* 0x010 */ uint64_t mhartid;               /* as read on the little core (Q1) */
	/* 0x018 */ uint64_t timer_tick_count;      /* DW timer0 periods observed */
	/* 0x020 */ uint64_t jitter_min_ns;         /* min observed tick-to-tick interval */
	/* 0x028 */ uint64_t jitter_max_ns;         /* max observed tick-to-tick interval */
	/* 0x030 */ uint64_t jitter_last_ns;        /* last observed tick-to-tick interval */
	/* 0x038 */ uint32_t doorbell_rx_count;     /* R2M doorbells consumed */
	/* 0x03C */ uint32_t doorbell_tx_count;     /* M2R doorbells emitted (echo) */
	/* 0x040 */ uint32_t plic_last_claim_id;    /* last PLIC claim seen */
	/* 0x044 */ uint32_t plic_claim_count;      /* total PLIC claims */
	/* 0x048 */ uint64_t plic_context_base_used;/* PLIC offset of the context that fired */
	/* 0x050 */ uint32_t heartbeat_ring_head;   /* MONOTONIC total bytes written to ring */
	/* 0x054 */ uint32_t trap_count;            /* unexpected traps */
	/* 0x058 */ uint64_t trap_mcause;
	/* 0x060 */ uint64_t trap_mepc;
	/* 0x068 */ uint64_t trap_mtval;
	/* 0x070 */ uint64_t misa;                  /* bit 21 (V) tells big vs little */
	/* 0x078 */ uint64_t mxstatus;              /* CSR 0x7c0 read back */
	/* 0x080 */ uint64_t mhcr;                  /* CSR 0x7c1 read back */
	/* 0x088 */ uint64_t csr_plic_base;         /* CSR 0xfc1, 0 if it trapped (Q2) */
	/* 0x090 */ uint64_t cpu_hz_measured;       /* mcycle vs CLINT mtime (Q11) */
	/* 0x098 */ uint64_t mtime_last;            /* CLINT mtime at last heartbeat */
	/* 0x0A0 */ uint64_t heartbeat_count;       /* n= in the heartbeat line */
	/* 0x0A8 */ uint32_t timer_load_count;      /* value written to TIMER0 LOAD_COUNT */
	/* 0x0AC */ uint32_t timer_assumed_hz;      /* assumed DW timer input clock */
	/* 0x0B0 */ uint64_t uptime_ns;             /* since entry, from CLINT mtime */
	/* 0x0B8 */ uint32_t ring_size;             /* TC_RING_SIZE */
	/* 0x0BC */ uint32_t ring_offset;           /* TC_RING_OFFSET */
	/* 0x0C0 */ uint64_t mailbox_r2m_sts_last;  /* last R2M_INTSTS read */
	/* 0x0C8 */ uint32_t mailbox_err_m2r;       /* M2R_INTERR */
	/* 0x0CC */ uint32_t mailbox_err_r2m;       /* R2M_INTERR */
	/* 0x0D0 */ uint64_t build_id;              /* ASCII "TCSPK001" */
	/* 0x0D8 */ uint32_t probe_trapped;         /* 1 if reading CSR 0xfc1 trapped */
	/* 0x0DC */ uint32_t timer_plic_src;        /* PLIC source that carried the timer, 0=unknown (Q3) */
	/* 0x0E0 */ uint32_t plic_first_claim_id;
	/* 0x0E4 */ uint32_t plic_masked_count;     /* sources auto-masked as unhandled */
	/* 0x0E8 */ uint8_t  plic_seen_bitmap[32];  /* bit n set => source n was claimed (256 srcs) */

	/* ---------------- v2 additions, append-only (see VERSIONING RULE) ------ */
	/* 0x108 */ uint32_t spike_version;         /* 2 for this payload */
	/* 0x10C */ uint32_t cmu_slots_used;        /* how many cmu_* slots are valid */
	/* 0x110 */ uint32_t cmu_reg_off[TC_CMU_SLOTS];  /* byte offset from 0x91100000 */
	/* 0x120 */ uint32_t cmu_bits[TC_CMU_SLOTS];     /* the exact bits we OR-ed in */
	/* 0x130 */ uint32_t cmu_before[TC_CMU_SLOTS];   /* register value read first */
	/* 0x140 */ uint32_t cmu_after[TC_CMU_SLOTS];    /* register value read back */
	/* 0x150 */ uint32_t timer_cur_value;       /* live TIMER0 CURRENT_VALUE sample */
	/* 0x154 */ uint32_t timer_intr_stat;       /* live TIMER0 INTR_STAT sample */
	/* 0x158 */ uint64_t timer_hz_measured;     /* DW timer input clock, measured (Q3/50MHz proof) */
	/* 0x160 */ uint64_t mtime_ld64_raw;        /* one 64-bit ld from CLINT mtime */
	/* 0x168 */ uint64_t mtime_lw_pair;         /* same instant, composed from two lw */
	/* 0x170 */ uint32_t mtime_ld64_broken;     /* 1 => the bus mirrors the low word */
	/* 0x174 */ uint32_t timer_running;         /* 1 once CURRENT_VALUE was seen to move */
	/* 0x178 */ uint64_t tick_isr_count;        /* ticks serviced from the PLIC ISR */
	/* 0x180 */ uint64_t tick_poll_count;       /* ticks serviced by polling INTR_STAT */
	/* 0x188 */ uint32_t timer_ctrl_readback;   /* TIMER0 CONTROL read back after arm */
	/* 0x18C */ uint32_t timer_load_readback;   /* TIMER0 LOAD_COUNT read back after arm */

	/* ---------------- v3 additions, append-only ---------------------------- */
	/* THE DELIVERABLE: a 1 ms periodic tick driven by the CLINT mtimecmp /
	 * MTIP machine-timer interrupt.  Completely independent of the DW APB
	 * timer block, so these numbers exist even if that block stays dead. */
	/* 0x190 */ uint64_t clint_tick_count;      /* MTIP interrupts serviced */
	/* 0x198 */ uint64_t clint_jitter_min_ns;   /* min (mtime_at_isr - scheduled) */
	/* 0x1A0 */ uint64_t clint_jitter_max_ns;   /* max ditto */
	/* 0x1A8 */ uint64_t clint_jitter_last_ns;  /* last ditto */
	/* 0x1B0 */ uint64_t clint_jitter_sum_ns;   /* running sum, for the mean */
	/* 0x1B8 */ uint64_t clint_jitter_hist[TC_CLINT_BUCKETS];
	                                            /* <1us,<2,<5,<10,<20,<50,<100,>=100 */
	/* 0x1F8 */ uint64_t clint_period_ticks;    /* mtimecmp step, in 27 MHz ticks */
	/* 0x200 */ uint64_t clint_mtimecmp_addr;   /* CLINT base + 0x4000 + 8*hartid */
	/* 0x208 */ uint64_t clint_mtimecmp_ld64;   /* readback via ONE 64-bit ld */
	/* 0x210 */ uint64_t clint_mtimecmp_lw;     /* same instant, two 32-bit lw */
	/* 0x218 */ uint32_t clint_mtimecmp_ld64_broken; /* 1 => the ld mirrors low word */
	/* 0x21C */ uint32_t clint_late_count;      /* deadlines missed by >= 1 period */
	/* 0x220 */ uint64_t clint_isr_ns_max;      /* longest ISR body, ns */
	/* 0x228 */ uint64_t clint_isr_ns_last;
	/* 0x230 */ uint64_t clint_stats_reset_tick;/* tick at which min/max/hist were zeroed */

	/* CMU: v3 also CLEARS a bit (the timer0 parent mux), so the OR-only mask
	 * of v2 is no longer sufficient to describe what happened. */
	/* 0x238 */ uint32_t cmu_clr_bits[TC_CMU_SLOTS]; /* bits AND-NOT-ed out */

	/* Reset block 0x91101000 - the ONE line we are allowed to pulse. */
	/* 0x248 */ uint32_t rst_reg_off;           /* 0x20 (SYSCTL_RESET_TIMER0 group) */
	/* 0x24C */ uint32_t rst_bits;              /* 1 << 0  (TIMER0), RW_0 => 0 asserts */
	/* 0x250 */ uint32_t rst_mask_rw;           /* 0xff0ff, exactly reset-k230.c */
	/* 0x254 */ uint32_t rst_before;
	/* 0x258 */ uint32_t rst_asserted;          /* value read back with reset asserted */
	/* 0x25C */ uint32_t rst_after;             /* value read back after release */
	/* 0x260 */ uint32_t rst_pulsed;            /* 1 = done, 0 = refused (see README) */
	/* 0x264 */ uint32_t rst_in_reset_on_entry; /* 1 if TIMER0 was found held in reset */

	/* DW timer clock chain, decoded on the core instead of assumed. */
	/* 0x268 */ uint32_t timer_clk_cfg_raw;     /* CMU 0x54 (timer_clk_cfg) */
	/* 0x26C */ uint32_t timer_src_div;         /* (raw & 7) + 1 */
	/* 0x270 */ uint32_t timer_src_parent_hz;   /* pll0_div16, 100 MHz */
	/* 0x274 */ uint32_t timer_src_hz;          /* parent / div  => timer0_clk_src */
	/* 0x278 */ uint32_t timer_comp_version;    /* 0x911058AC, "1.12" => APB alive */
	/* 0x27C */ uint32_t dwt_freerun_moved;     /* CURRENT moved in free-running mode */
	/* 0x280 */ uint32_t dwt_userdef_moved;     /* CURRENT moved in user-defined mode */
	/* 0x284 */ uint32_t dwt_step_count;        /* how many dwt_dbg triples are valid */
	/* 0x288 */ uint32_t dwt_dbg[3U * TC_DWT_STEPS]; /* {CONTROL, LOAD_COUNT, CURRENT} */
	/* 0x2E8 */ uint32_t clint_hist_edges_us[TC_CLINT_BUCKETS]; /* upper edge, us; 0 = inf */

	/* --- v3, second batch (IPC spec review) ------------------------------- */
	/*
	 * mtime sampled as the very first thing the C entry does, before anything
	 * else is initialised.  A large non-zero value here on a WARM restart
	 * (spike_boot_count > 1) proves the CLINT counter lives outside the little
	 * core's reset domain and therefore survives `little_core.py restart` -
	 * which is what lets a future IPC layer use mtime as a shared timebase.
	 * Stored as two u32 because that is how it is read (v2 defect 1).
	 */
	/* 0x308 */ uint32_t mtime_at_boot_lo;
	/* 0x30C */ uint32_t mtime_at_boot_hi;

	/*
	 * Is the 64-bit-load defect a property of the CLINT's bus, or of this core?
	 * Store a known 64-bit pattern into dram64_slot with one `sd`, read it back
	 * with one `ld` and with two `lw`, and classify:
	 *     0  ld and lw both give the pattern back  -> 64-bit DRAM access is FINE
	 *     1  lw pair is correct, ld is not         -> the LOAD is the broken half
	 *     2  the lw pair is already wrong          -> the STORE is broken too
	 * This decides whether the IPC ring may ever use 64-bit accesses to the
	 * shared window.  dram64_slot is inside the header on purpose, so Linux can
	 * read exactly the bytes the core wrote.
	 */
	/* 0x310 */ uint32_t dram64_probe;      /* 0 / 1 / 2 as above */
	/* 0x314 */ uint32_t dram64_ld_lo;      /* low  word of the single `ld` */
	/* 0x318 */ uint32_t dram64_ld_hi;      /* high word of the single `ld` */
	/* 0x31C */ uint32_t dram64_lw_lo;      /* low  word read with `lw` */
	/* 0x320 */ uint32_t dram64_lw_hi;      /* high word read with `lw` */
	/* 0x324 */ uint32_t dram64_pad;
	/* 0x328 */ uint64_t dram64_slot;       /* the scratch the `sd` lands in */

	/* ---------------- v4 additions, append-only ---------------------------- *
	 * TC-IPC v2 health, mirrored into the spike debug window so the whole
	 * transport can be inspected with `little_core.py status` even when the
	 * IPC window itself looks wrong.  The IPC window at 0x7F000000 remains the
	 * authority (tc_ipc.h); these are counters and probe results only.
	 * Written by payload_ring.c (TCRNG001), which reports version = 4.
	 */
	/* 0x330 */ uint32_t ipc_version;        /* TCIP_VERSION published (2) */
	/* 0x334 */ uint32_t ipc_flags;          /* mirror of the TC-IPC header flags */
	/* 0x338 */ uint64_t ipc_base;           /* TCIP_BASE, 0x7F000000 */
	/* 0x340 */ uint32_t ipc_boot_count;     /* TC-IPC little_boot_count */
	/* 0x344 */ uint32_t ipc_hello_sent;     /* HELLO messages emitted */
	/* 0x348 */ uint32_t ipc_r2l_msgs;       /* R2L records consumed (incl. SKIP) */
	/* 0x34C */ uint32_t ipc_r2l_unknown;    /* unknown types skipped by len */
	/* 0x350 */ uint32_t ipc_r2l_xlt;        /* 0x0100..0x03FF skipped, counted */
	/* 0x354 */ uint32_t ipc_r2l_skips;      /* SKIP records consumed */
	/* 0x358 */ uint32_t ipc_r2l_resync;     /* corrupt framing -> tail := head */
	/* 0x35C */ uint32_t ipc_prio_sent;      /* messages published on L2R_PRIO */
	/* 0x360 */ uint32_t ipc_prio_dropped;   /* PRIO messages dropped (ring full) */
	/* 0x364 */ uint32_t ipc_bulk_blocks;    /* blocks published on L2R_BULK */
	/* 0x368 */ uint32_t ipc_bulk_dropped;   /* BULK blocks dropped (ring full) */
	/* 0x36C */ uint32_t ipc_timesync_count; /* TIME_SYNC_REQ answered */
	/* 0x370 */ uint32_t ipc_keepalive_count;/* 100 ms NOP keepalives sent */
	/* 0x374 */ uint32_t ipc_doorbell_tx;    /* outgoing INTSETs issued.
	                                          * v4: dev0 M2R.  v5/v6: dev0 R2M,
	                                          * 0x91104018.  v7 (amendment 18):
	                                          * dev2 M2R, 0x91104054. */
	/* 0x378 */ uint32_t ipc_doorbell_rx;    /* incoming doorbells consumed.
	                                          * v4: dev1 R2M.  v5: dev1 M2R,
	                                          * INTSTS 0x91104034. */
	/* 0x37C */ uint32_t ipc_stray_dev0;     /* v4: R2M doorbells seen on dev 0.
	                                          * v5+: TOTAL strays observed on the
	                                          * halves we no longer own, i.e.
	                                          * ipc_stray_d1_r2m + ipc_stray_d0_m2r
	                                          * (+ ipc_stray_d0_r2m from v7).
	                                          * See 0x3D0 and 0x400. */
	/* 0x380 */ uint32_t ipc_plic_src_count[TC_IPC_PLIC_SRCS]; /* srcs 109..112 */
	/* 0x390 */ uint32_t ipc_plic_first_src; /* first of 109..112 that ever fired */
	/* 0x394 */ uint32_t ipc_hello_ack_seen; /* HELLO_ACKs received */
	/* 0x398 */ uint32_t ipc_tel_seq_block;  /* telemetry seq_block last published */
	/* 0x39C */ uint32_t ipc_tel_overrun;    /* staging double-buffer overruns */
	/* 0x3A0 */ uint64_t ipc_isr_ns_max;     /* longest doorbell ISR body, ns */
	/* 0x3A8 */ uint64_t ipc_isr_ns_last;
	/* 0x3B0 */ uint32_t ipc_linux_up;       /* 1 once flags.bit1 was observed */
	/* 0x3B4 */ uint32_t ipc_fault_emitted;  /* FAULT messages emitted */
	/* 0x3B8 */ uint32_t ipc_heartbeat;      /* mirror of little_heartbeat */
	/* 0x3BC */ uint32_t ipc_db_rx_plic;     /* doorbells that arrived as a PLIC IRQ */
	/* 0x3C0 */ uint32_t ipc_intclr_enc;     /* INTCLR value encoding in use:
	                                          *   0 = line number, 1 = (1 << line).
	                                          * v6: starts at 0, the CORRECT one
	                                          * (amendment 6 final / 16), and flips
	                                          * ONCE if a clear provably did
	                                          * nothing.  A flip would falsify the
	                                          * vendor sources.  ipi_drain_half(). */
	/* 0x3C4 */ uint32_t ipc_rx_line_mask;   /* bit n = INTSTS line n was ever pending */
	/* 0x3C8 */ uint32_t ipc_ipi_send_val;   /* the value we write to INTSET */
	/* 0x3CC */ uint32_t ipc_intclr_flips;   /* how often the encoding auto-flipped */

	/* ---------------- v5 additions, append-only ---------------------------- *
	 * IPC_SPEC amendment 13 flipped the doorbell direction map: the M2R / R2M
	 * half selects WHICH CORE IS INTERRUPTED, not who writes.  v5 therefore
	 * produces into dev0 R2M and consumes dev1 M2R.  The two halves v4 used
	 * (dev1 R2M as the incoming half, dev0 M2R as the outgoing one) are now
	 * watched READ-ONLY: if a Linux side built against the v4 map is loaded,
	 * its doorbells land there and these counters make that visible instead of
	 * the payload just going deaf.  Nothing here is ever written back to the
	 * mailbox - v5 issues no MMIO write to either abandoned half.
	 * Written by payload_ring.c (TCRNG002 and up, currently TCRNG004), which
	 * reports version = 6 as of v7.
	 */
	/* 0x3D0 */ uint32_t ipc_stray_d1_r2m;    /* times dev1 R2M INTSTS (0x91104048,
	                                           * v4's incoming half) was non-zero */
	/* 0x3D4 */ uint32_t ipc_stray_d1_r2m_sts;/* last non-zero value read there */
	/* 0x3D8 */ uint32_t ipc_stray_d0_m2r;    /* times dev0 M2R INTSTS (0x9110400C,
	                                           * v3/v4's outgoing half, and the
	                                           * self-interrupt of the spike) was
	                                           * non-zero */
	/* 0x3DC */ uint32_t ipc_stray_d0_m2r_sts;/* last non-zero value read there */
	/* 0x3E0 */ uint32_t ipc_plic_unproductive;/* IPI PLIC claims that drained no
	                                            * doorbell from dev1 M2R - a stuck
	                                            * level on a half we cannot ack */
	/* 0x3E4 */ uint32_t ipc_plic_ipi_masked; /* bit k = source 109+k was masked
	                                           * after storming unproductively */
	/* 0x3E8 */ uint32_t ipc_produce_inten;   /* v5/v6: value written to dev0 R2M
	                                           * INTEN, the produce-half mirror.
	                                           * v7: ALWAYS 0 - amendment 19 says
	                                           * INTEN belongs to the consumer, so
	                                           * the payload writes no INTEN on the
	                                           * half it produces into.  0 here
	                                           * means "we wrote none", not "we
	                                           * wrote zero". */
	/* 0x3EC */ uint32_t ipc_consume_inten;   /* value written to dev1 M2R INTEN */
	/* 0x3F0 */ uint32_t ipc_db_out_addr;     /* self-describing: v5/v6 0x91104018,
	                                           * v7 0x91104054 (dev2 M2R INTSET) */
	/* 0x3F4 */ uint32_t ipc_db_in_sts_addr;  /* 0x91104034 */
	/* 0x3F8 */ uint32_t ipc_db_in_clr_addr;  /* 0x91104030 */
	/* 0x3FC */ uint32_t ipc_map_rev;         /* 13 = amendment-13 direction map;
	                                           * 14 = + amendment-16/17 line-0
	                                           * doorbell (value 0x0);
	                                           * 15 = + amendment-18/19 outbound
	                                           * on dev2 M2R 0x91104054, INTEN
	                                           * written by the consumer only */

	/* ---------------- v7 additions, append-only ---------------------------- *
	 * IPC_SPEC amendments 18 and 19: only M2R halves have a PLIC output, and
	 * INTEN belongs to the consumer.  v7's outbound doorbell therefore moved
	 * again, from dev0 R2M to dev2 M2R (0x91104054), and dev0 R2M joined the
	 * set of halves we watch READ-ONLY.  It is the half a spike-era `ding` and
	 * any v5/v6-era peer still writes, so it earns its own counter rather than
	 * being folded anonymously into ipc_stray_dev0.
	 * Written by payload_ring.c (TCRNG004), which reports version = 6.
	 */
	/* 0x400 */ uint32_t ipc_stray_d0_r2m;    /* times dev0 R2M INTSTS (0x91104020,
	                                           * v5/v6's outgoing half) was
	                                           * non-zero */
	/* 0x404 */ uint32_t ipc_stray_d0_r2m_sts;/* last non-zero value read there */

	/* ---------------- v8 additions, append-only ---------------------------- *
	 * payload v8 (TCRNG005), which reports version = 7.  Two fixes, both of
	 * them things the spec always said and the code never did:
	 *
	 *  1. The inbound doorbell is taken by the PLIC ISR, and the main-loop
	 *     INTSTS poll is a gated FALLBACK rather than a peer racing the ISR
	 *     for the same 2-bit counter.  The isr/poll split below is how the
	 *     next run PROVES which path took each doorbell: on healthy silicon
	 *     ipc_db_rx_poll must stay 0 and ipc_db_rx_isr must track
	 *     ipc_doorbell_rx exactly.
	 *  2. L2R_BULK coalesces its doorbells (sec. 7 producer rule); L2R_PRIO
	 *     still rings every message.  The watermark and age bound actually
	 *     compiled in are published here so the reader never has to guess.
	 */
	/* 0x408 */ uint32_t ipc_db_rx_isr;       /* doorbells drained by the PLIC ISR */
	/* 0x40C */ uint32_t ipc_db_rx_poll;      /* doorbells drained by the fallback
	                                           * poll.  NON-ZERO IS A BUG REPORT:
	                                           * it means the IRQ path went quiet
	                                           * for TCIP_POLL_STALL_MS. */
	/* 0x410 */ uint32_t ipc_poll_fallback;   /* times the fallback poll was ARMED
	                                           * (arm episodes, not iterations) */
	/* 0x414 */ uint32_t ipc_plic_guard_exempt;/* dry claims on source 110 that the
	                                            * unproductive-claim guard ignored
	                                            * instead of masking (amendment 21) */
	/* 0x418 */ uint32_t ipc_db_coalesced;    /* BULK blocks published WITHOUT a
	                                           * doorbell = doorbells saved */
	/* 0x41C */ uint32_t ipc_db_bulk_sent;    /* doorbells rung for L2R_BULK */
	/* 0x420 */ uint32_t ipc_db_prio_sent;    /* doorbells rung for L2R_PRIO.
	                                           * bulk_sent + prio_sent ==
	                                           * ipc_doorbell_tx */
	/* 0x424 */ uint32_t ipc_coal_rings_wake; /* rule (a): blocked + empty->nonempty */
	/* 0x428 */ uint32_t ipc_coal_rings_wm;   /* rule (b): watermark reached */
	/* 0x42C */ uint32_t ipc_coal_rings_age;  /* rule (c): oldest unrung too old */
	/* 0x430 */ uint32_t ipc_coal_watermark;  /* TCIP_COAL_WATERMARK as compiled */
	/* 0x434 */ uint32_t ipc_coal_age_ms;     /* TCIP_COAL_AGE_MS as compiled */
	/* 0x438 */ uint32_t ipc_coal_max_unrung; /* high-water of unrung bulk bytes */
	/* 0x43C */ uint32_t ipc_coal_unrung;     /* unrung bulk bytes right now */

	/*
	 * ---- v8 block (payload v9 / TCRNG006): THE PLIC DELIVERY CHAIN ----
	 *
	 * Every link between "Linux stores to dev1 M2R INTSET" and "trap_handler()
	 * runs with mcause == 11" gets a live field, so the next silicon run
	 * pinpoints the break even if v9's fix misses again.  Read them in order;
	 * little_core.py renders a per-link verdict off exactly these words.
	 *
	 *   1. the mailbox gateway asserts   -> plic_pending_word_110 bit 110
	 *   2. the source has a priority     -> plic_prio_110 (> threshold, or dead)
	 *   3. the context enables it        -> plic_enable_word_110 bit 110
	 *   4. the context threshold lets it -> plic_ctx0_threshold (must be < prio)
	 *   5. the hart unmasks it           -> csr_mie_steady bit 11 (MEIE),
	 *                                       csr_mstatus_steady bit 3 (MIE)
	 *   6. the trap lands somewhere sane -> csr_mtvec, plic_ext_trap_count
	 *
	 * The GOLDEN PROBE is link 1 against link 6: plic_pending_word_110 is
	 * sampled on the main-loop path at the moment dev1 M2R INTSTS is nonzero,
	 * i.e. exactly when a doorbell is provably waiting.
	 *
	 *   pending bit SET   + ext_trap_count == 0  -> links 2..5, a PLIC-side or
	 *                                               CSR-side mask
	 *   pending bit CLEAR + INTSTS nonzero       -> link 1, the gateway/INTEN
	 *                                               side: the device is
	 *                                               counting doorbells but not
	 *                                               driving its PLIC input
	 */
	/* 0x440 */ uint32_t plic_prio_110_before; /* PLIC_PRIO(110) as we FOUND it,
	                                            * read before plic_init writes
	                                            * anything.  The archaeology
	                                            * field: nonzero means the
	                                            * vendor/Linux left a priority
	                                            * there, zero means we are the
	                                            * only writer it ever had. */
	/* 0x444 */ uint32_t plic_prio_110;       /* read back AFTER the write.  A
	                                           * readback of 0 here means the
	                                           * priority register is not
	                                           * writable from this hart and
	                                           * THAT is the break. */
	/* 0x448 */ uint32_t plic_ctx0_thresh_before; /* PLIC_THRESH(0) as found */
	/* 0x44C */ uint32_t plic_ctx0_threshold; /* read back after (we only write
	                                           * it if it was nonzero) */
	/* 0x450 */ uint32_t plic_enable_word_110;/* read back of the ctx-0 enable
	                                           * word holding bit 110 */
	/* 0x454 */ uint32_t plic_pending_word_110;/* last sample of the global
	                                            * pending word holding bit 110 */
	/* 0x458 */ uint32_t plic_pending_samples;/* samples taken (INTSTS != 0) */
	/* 0x45C */ uint32_t plic_pending_seen_1; /* ... of which bit 110 was SET */
	/* 0x460 */ uint32_t plic_pending_seen_0; /* ... of which bit 110 was CLEAR */
	/* 0x464 */ uint32_t plic_ext_trap_count; /* traps taken with mcause == 11.
	                                           * The one number that decides
	                                           * whether v9 fixed anything. */
	/* 0x468 */ uint32_t plic_ext_trap_dry;   /* ... of which the FIRST claim
	                                           * read 0 (spurious external) */
	/* 0x46C */ uint32_t plic_thresh_written; /* 1 if the threshold was nonzero
	                                           * and we had to write it */
	/* 0x470 */ uint64_t csr_mie_steady;      /* mie sampled in the steady loop
	                                           * AFTER MEIE is restored, not
	                                           * inside the masked window */
	/* 0x478 */ uint64_t csr_mstatus_steady;  /* mstatus, same instant */
	/* 0x480 */ uint64_t csr_mtvec;           /* where an external trap lands */
	/* 0x488 */ uint64_t plic_prio_addr;      /* PLIC_PRIO(110), full 64-bit */
	/* 0x490 */ uint64_t plic_pending_addr;   /* the pending word we sample */
	/* 0x498 */ uint32_t meie_off_us_max;     /* longest contiguous window the
	                                           * main loop kept MEIE masked.
	                                           * Must be microseconds; a
	                                           * millisecond here means the
	                                           * loop, not the PLIC, ate the
	                                           * doorbell. */
	/* 0x49C */ uint32_t meie_off_us_last;    /* the most recent such window */
	/*
	 * v9 item (c): ipc_db_bulk_sent counts BULK doorbells from BOTH producers
	 * of them - ring_send2()'s publish path and bulk_coal_tick()'s age sweep -
	 * while ipc_db_coalesced only ever counts publish-path decisions.  v8's
	 * status line divided one by the sum of the two and called the result "%
	 * of bulk blocks published without a doorbell", which is a ratio over a
	 * MIXED denominator.  This field is the missing term: with it,
	 *
	 *     ipc_db_coalesced + (ipc_db_bulk_sent - ipc_coal_rings_tick)
	 *         == ipc_bulk_blocks
	 *
	 * is a checkable identity, and the honest statistics are
	 * ipc_db_coalesced / ipc_bulk_blocks (publishes coalesced away, which is
	 * the POINT of coalescing, not an anomaly) and
	 * ipc_bulk_blocks / ipc_db_bulk_sent (blocks per consumer wake).
	 */
	/* 0x4A0 */ uint32_t ipc_coal_rings_tick; /* BULK doorbells rung by the age
	                                           * sweep rather than by a publish */
	/* 0x4A4 */ uint32_t ipc_coal_publishes;  /* publish-path decisions counted
	                                           * by the coalescer; must equal
	                                           * ipc_bulk_blocks */
	/*
	 * ---- v9 block (payload v10 / TCRNG007) ----------------------------
	 *
	 * (1) THE MEIE WINDOW, PER SITE.  v9 measured one number for one blanket
	 * mask that wrapped the entire loop body; v10 has no blanket mask at all,
	 * only named critical sections a handful of instructions long, and each
	 * one is accounted separately.  meie_off_us_site names the site that set
	 * the current maximum, so a regression says WHERE, not just "somewhere".
	 * Acceptance for v10 is meie_off_us_max < 100.
	 */
	/* 0x4A8 */ uint32_t meie_off_us_site;    /* TC_CS_* id that set the max */
	/* 0x4AC */ uint32_t meie_cs_count;       /* critical sections entered */
	/*
	 * (2) THE GOLDEN PROBE, UNCONDITIONAL.  v9 sampled only when dev1 M2R
	 * INTSTS was nonzero, which structurally DISCARDED the one state the
	 * Linux side actually measured: pending latched (bit 14 of 0xF0000100C
	 * set) while the counter had already been drained.  v10 samples INTSTS
	 * and the pending word as a pair on EVERY main-loop pass, before any
	 * INTCLR of that pass, and tallies all four combinations:
	 *
	 *   cell[0]  INTSTS == 0, pend 110 == 0   idle, nothing to say
	 *   cell[1]  INTSTS == 0, pend 110 == 1   LATCHED AND UNDELIVERED.  The
	 *                                         gateway asserted, the request
	 *                                         is still queued in the PLIC and
	 *                                         no trap took it: links 2..5 or
	 *                                         mie.  This is the cell v9 could
	 *                                         not see and Linux read directly.
	 *   cell[2]  INTSTS != 0, pend 110 == 0   the device counts but does not
	 *                                         assert: link 1 / INTEN.
	 *   cell[3]  INTSTS != 0, pend 110 == 1   chain healthy, pre-delivery.
	 *
	 * plic_pending_word_or is the OR of every sample ever taken: a sticky
	 * accumulator cannot be defeated by sampling phase, so a single bit 14
	 * anywhere in a run is recoverable even if every tallied sample missed.
	 */
	/* 0x4B0 */ uint32_t plic_pending_word_or; /* OR of every pending sample */
	/* 0x4B4 */ uint32_t plic_probe_sts_last;  /* dev1 M2R INTSTS at the probe */
	/* 0x4B8 */ uint32_t plic_probe_cell[4];   /* [INTSTS!=0][pend bit] tally */
	/* 0x4C8 */ uint32_t plic_probe_samples;   /* unconditional probe passes */
	/*
	 * (3) ISR LIVENESS AS A TIMESTAMP, not just a count.  status prints
	 * "ISR ALIVE since t_ns" off ipc_isr_first_ns; ipc_isr_alive_ns is the
	 * most recent one, so a died-after-N-seconds ISR is visible as a gap.
	 * Both are ns since boot (the same clock as uptime_ns).
	 */
	/* 0x4CC */ uint32_t ipc_isr_first_ns_lo;
	/* 0x4D0 */ uint32_t ipc_isr_first_ns_hi;
	/* 0x4D4 */ uint32_t ipc_isr_alive_ns_lo;
	/* 0x4D8 */ uint32_t ipc_isr_alive_ns_hi;
	/* 0x4DC */ uint32_t ipc_poll_yield;      /* poll passes that declined to
	                                           * drain because a real external
	                                           * trap had landed since the arm
	                                           * decision (v10 rule b) */
	/*
	 * (4) COALESCING, IN BLOCKS, WITH A CHECKABLE IDENTITY.
	 *
	 * v9's arithmetic was self-consistent but meaningless, because the age
	 * sweep rang on EVERY block: rings_age == ipc_coal_publishes == 65372 and
	 * ipc_db_coalesced counted "publishes that did not ring" for publishes
	 * whose doorbell was rung microseconds later by the sweep.  Nothing was
	 * saved and the counters still balanced.
	 *
	 * v10 counts BLOCKS and defines the identity over doorbells:
	 *
	 *     ipc_db_coalesced + ipc_db_bulk_sent == ipc_coal_publishes
	 *     ipc_db_bulk_sent == ipc_coal_rings_wake + _wm + _age
	 *     ipc_coal_rings_tick <= ipc_db_bulk_sent
	 *
	 * ipc_db_coalesced is now DERIVED (publishes - rings), i.e. "blocks that
	 * cost no doorbell", so it cannot be inflated by a ring that happens a
	 * moment later.  Every ring needs at least one new unrung block, so
	 * rings <= publishes always and the subtraction never underflows.
	 * ipc_coal_blocks_unrung is the live accumulator, ipc_coal_max_blocks its
	 * high-water; blocks-per-wake is ipc_coal_publishes / ipc_db_bulk_sent
	 * and should be ~9 at 118 blocks/s with a 75 ms age bound.
	 */
	/* 0x4E0 */ uint32_t ipc_coal_blocks_unrung; /* BULK blocks published but
	                                              * not yet rung for */
	/* 0x4E4 */ uint32_t ipc_coal_max_blocks;    /* high-water of the above */
	/*
	 * ---- v10 block (payload v11 / TCRNG008) ---------------------------
	 *
	 * DIAGNOSTIC ONLY.  Nothing below changes the transport; every field is
	 * an observation, and the three instruments are described at length in
	 * the TC_VERSION_RING comment above and in README 10.15.
	 *
	 * (1) THE DUAL-BASE CONTROL.  plic_pend_csr_base is the 96..127 pending
	 * word read through (CSR 0xfc1 & ~0xFFF) + 0x100C; plic_pend_lit_base is
	 * the same word read through the compile-time literal 0xF0000100C.  Both
	 * are sampled as a pair, in the pre-drain window, whenever there is
	 * anything to see (dev1 M2R INTSTS != 0 OR the literal word non-zero).
	 * plic_dual_mismatch is the number of pairs that DIFFERED - and if it is
	 * ever non-zero, the CSR hands out a hart-local alias and theory A is
	 * proven by construction rather than by inference.
	 */
	/* 0x4E8 */ uint32_t plic_pend_csr_base;   /* via CSR-0xfc1-derived base */
	/* 0x4EC */ uint32_t plic_pend_lit_base;   /* via the literal 0xF0000100C */
	/* 0x4F0 */ uint32_t plic_dual_samples;    /* pairs taken */
	/* 0x4F4 */ uint32_t plic_dual_mismatch;   /* ... of which the two differed */
	/* 0x4F8 */ uint32_t plic_dual_or_csr;     /* sticky OR through the CSR base */
	/* 0x4FC */ uint32_t plic_dual_or_lit;     /* sticky OR through the literal */
	/* 0x500 */ uint64_t plic_csr_base_raw;    /* CSR 0xfc1 exactly as read by
	                                            * THIS payload (the v3 spike read
	                                            * it into csr_plic_base at 0x088
	                                            * and payload_ring never did) */
	/* 0x508 */ uint32_t plic_csr_base_trapped;/* 1 if the csrr took an
	                                            * illegal-instruction trap */
	/* 0x50C */ uint32_t plic_csr_base_differs;/* 1 if the usable CSR-derived
	                                            * base != PLIC_BASE literal */
	/*
	 * (2) THE FULL PENDING ARRAY, STICKY, TWICE.
	 *
	 * plic_pending_or[i] is the OR of pending word i (sources 32i..32i+31)
	 * over every pre-drain sample taken while there was something to see.
	 * plic_pending_base_or[i] is the OR of the same word sampled once a
	 * second UNCONDITIONALLY - the ambient traffic of this hart's PLIC.
	 *
	 * The reading is a subtraction.  A bit that appears in plic_pending_or
	 * and NOT in plic_pending_base_or lit up exactly when the mailbox had a
	 * doorbell in it, and under theory B that bit IS the mailbox, under a
	 * source number this project has never watched.  A bit in both is
	 * ambient (114 / 121 / 127 / 133 / 142 / 144 in the v10 capture).
	 */
	/* 0x510 */ uint32_t plic_pending_or[TC_PLIC_PEND_WORDS];
	/* 0x530 */ uint32_t plic_pending_base_or[TC_PLIC_PEND_WORDS];
	/* 0x550 */ uint32_t plic_pending_or_samples;   /* gated samples taken */
	/* 0x554 */ uint32_t plic_pending_base_samples; /* baseline samples taken */
	/*
	 * (3) THE ONE-SHOT CLAIM-IDENTIFICATION WINDOW.
	 *
	 * ~5 s after boot, ONCE, for at most 500 ms: every source 1..255 whose
	 * priority reads 0 is raised to 1, the whole context-0 enable array is
	 * set (bit 0 excepted - source 0 does not exist), and the fallback poll
	 * drain is SUSPENDED so that a LEVEL doorbell cannot be retracted before
	 * the PLIC can deliver it.  The keepalive alone guarantees >= 4 inbound
	 * doorbells inside the window at ~11/s.
	 *
	 * Every claim taken during the window lands in plic_win_ring[] in order.
	 * Foreign ids (outside 109..112) are masked on their first claim, exactly
	 * as the v4-era guard did, and completed properly - a claimed source whose
	 * completion is skipped wedges its gateway forever.
	 *
	 * COST, stated plainly: inbound commands stall for up to 500 ms, once,
	 * ~5 s into the run.  L2R telemetry is unaffected.
	 *
	 * RESTORATION is by construction, not by hope: the enable array is
	 * written back word for word from plic_win_en_before[] and read back into
	 * plic_win_en_after[] (plic_win_en_restore_ok is the word-for-word
	 * compare), and only priorities that READ 0 at window start are touched,
	 * so putting them back to 0 restores the exact prior state without having
	 * to journal 256 words.
	 */
	/* 0x558 */ uint32_t plic_win_state;       /* 0 armed, 1 running, 2 done */
	/* 0x55C */ uint32_t plic_win_start_ns_lo; /* ns since boot, window open */
	/* 0x560 */ uint32_t plic_win_start_ns_hi;
	/* 0x564 */ uint32_t plic_win_dur_us;      /* how long it actually ran */
	/* 0x568 */ uint32_t plic_win_claims;      /* claims taken in the window */
	/* 0x56C */ uint32_t plic_win_traps;       /* mcause == 11 traps in it */
	/* 0x570 */ uint32_t plic_win_ring[TC_PLIC_WIN_RING]; /* claimed ids, in order */
	/* 0x5B0 */ uint32_t plic_win_ring_n;      /* ids written into the ring */
	/* 0x5B4 */ uint32_t plic_win_prio_set;    /* sources raised 0 -> 1 */
	/* 0x5B8 */ uint32_t plic_win_prio_restored; /* ... put back to 0 */
	/* 0x5BC */ uint32_t plic_win_prio_nonzero;/* sources found non-zero and
	                                            * therefore LEFT ALONE */
	/* 0x5C0 */ uint32_t plic_win_en_before[TC_PLIC_PEND_WORDS];
	/* 0x5E0 */ uint32_t plic_win_en_after[TC_PLIC_PEND_WORDS];
	/* 0x600 */ uint32_t plic_win_en_restore_ok; /* 1 if after == before, all 8 */
	/* 0x604 */ uint32_t plic_win_masked;      /* foreign sources masked on
	                                            * their first claim */
	/* 0x608 */ uint32_t plic_win_new_src;     /* the FIRST claimed id outside
	                                            * 109..112.  Non-zero here is
	                                            * "NEW SOURCE FOUND" and it is
	                                            * the whole point of v11. */
	/* 0x60C */ uint32_t plic_win_db_stalled;  /* main-loop passes whose poll
	                                            * drain was suspended */
	/* 0x610 */ uint8_t  reserved[0x1000 - 0x610];
};

/*
 * meie_off_us_site codes.  Every masked window in payload v10 is one of
 * these and nothing else; TC_CS_NONE means no window has been taken yet.
 */
#define TC_CS_NONE       0U
#define TC_CS_POLL_DRAIN 1U   /* the armed fallback INTSTS/INTCLR drain */
#define TC_CS_R2L        2U   /* r2l_drain(): R2L consume + PRIO produce */
#define TC_CS_PRIO       3U   /* the 100 ms keepalive prio_send() */
#define TC_CS_PARK       4U   /* the sec. 7 consumer_state park handshake */
#define TC_CS_DOORBELL   5U   /* ipc_doorbell(): tx counters + the INTSET */
#define TC_CS_LOGRING    6U   /* log_raw(): the 16 KiB ASCII ring stores only */

#endif /* TC_SHARED_H */
