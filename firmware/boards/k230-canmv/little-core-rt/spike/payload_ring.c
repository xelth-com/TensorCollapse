/*
 * payload_ring.c - K230 little-core (T-Head C908) RT payload v12, "tc_ring",
 *                  build tag TCRNG009.  THE CLOSURE BUILD.
 *
 * ===========================================================================
 * v12 vs v11 (TCRNG008).  THE VERDICT IS IN AND THE QUESTION IS CLOSED.
 *
 * v4 through v11 were, in the end, one long experiment: can the little core
 * be interrupted by the K230 mailbox?  v11 answered it, and the answer is NO.
 * Not "not yet", not "not with these registers" - no, on this silicon, ever.
 *
 * THE EVIDENCE, in five lines (RESEARCH.md has the full corpus):
 *
 *   1. Dual-base probe: CSR 0xfc1 hands out the SAME PLIC base the literal
 *      0x0F00000000 names.  mismatch = 0 over the whole run.  There is no
 *      second PLIC instance with its own source numbering to look in.
 *   2. Claim window: 255 sources enabled in context 0, 220 priorities raised
 *      from 0 to 1, threshold 0, for 500 ms with the inbound drain suspended
 *      so nothing could retract a level.  ZERO claims.  Zero external traps.
 *   3. Pending array: bit 14 of word 3 - source 110 - was never once observed
 *      set, in 5096 samples taken before any INTCLR of the pass.
 *   4. Linux, reading the SAME physical word 0x0F0000100C, read 0x00044000
 *      and took real interrupts on hwirq 110, 111 and 112.
 *   5. Therefore the pending bits exist, and they are not visible to, nor
 *      claimable by, this hart.  The mailbox M2R interrupt outputs route to
 *      the BIG CORE's PLIC plane only.  The R2M halves route nowhere at all.
 *
 * IPC_SPEC.md amendment 22 states this as the closing amendment.
 *
 * SO: LITTLE-CORE INBOUND IS POLL-AS-TRANSPORT, BY DESIGN, NOT AS A FALLBACK.
 *
 * WHAT v12 REMOVES.  Every line of it is inbound-interrupt machinery that
 * cannot ever run, plus the instrumentation that proved so:
 *
 *   - trap_handler()'s mcause-11 arm: the claim loop, the dry-claim guard,
 *     the unproductive-claim guard, the per-source tallies, the seen bitmap;
 *   - plic_init(): every priority, threshold and enable write for 109..112;
 *   - plic_set_src(), plic_probe_pre_drain(), plic_baseline_tick(),
 *     plic_win_open(), plic_win_close(), plic_csr_base_init() and the
 *     CSR-0xfc1 read with its single-instruction step-over in trap_handler();
 *   - ipc_service_isr(), isr_alive_stamp(), poll_counter_armed() and the
 *     250 ms arm / stall gate that decided when the poll was allowed to run;
 *   - `csr_set(mie, MIE_MEIE)` - the payload never enables external
 *     interrupts, so mie reads 0x80 (MTIE) for the life of the run;
 *   - ALL SIX MEIE CRITICAL SECTIONS and their 1365/682 disassembly markers.
 *     They existed to serialise the transport against the doorbell ISR; with
 *     no ISR there is no second thread, and an audit of the ONE interrupt
 *     that remains - the CLINT MTIP tick - shows it writes only jitter
 *     counters, g_clint_next, mtimecmp and the private telemetry staging
 *     buffer.  No ring, no descriptor, no mailbox register.  Nothing to mask.
 *
 * ACCEPTANCE, and it is a subtractive bar for once: the disassembly contains
 * NO address in 0x0F0000xxx or 0x0F0200xxx.  The only 0x0F04xxxxx addresses
 * are CLINT mtime and mtimecmp, unchanged.  The 0x91104xxx store/load set is
 * byte for byte v7..v11's, because that page IS the peer contract.
 *
 * WHAT v12 KEEPS - which is to say, all of the transport:
 *
 *   - the CLINT mtimecmp / MTIP 1 ms tick and its full jitter statistics;
 *   - the three SPSC rings, sec. 4 framing, sec. 5 block framing, HELLO,
 *     TIME_SYNC, FAULT, the 100 ms keepalive, the consumer_state park
 *     handshake and the fence discipline, all verbatim;
 *   - the v10 L2R_BULK doorbell coalescer, watermark / age 75 ms / wake,
 *     with the v10 fixes (its own clock, retired windows, derived saved
 *     count) intact;
 *   - the OUTBOUND doorbell: dev2 M2R INTSET 0x91104054, value 0, one bare
 *     `sw zero`, which raises PLIC source 111 on the Linux core.  UNTOUCHED.
 *     Outbound is still a real interrupt and still lands in ~50 us.
 *   - INTEN on dev1 M2R (the half we consume) - the two-write reset-then-
 *     enable idiom, unchanged, because the counter must still count;
 *   - the self-describing register map, ipc_map_rev 15, unchanged: nothing
 *     about the peer-visible register set moved, so the Linux side needs no
 *     rebuild and validates exactly what it validated against v11.
 *
 * THE INBOUND PATH IS NOW FOUR LINES IN THE MAIN LOOP.  Every pass - one per
 * ~1 ms, because the MTIP tick wakes the wfi - reads dev1 M2R INTSTS, issues
 * one INTCLR per counted doorbell, and drains R2L.  Unconditionally.  No
 * arming, no disarming, no gate, no interlock.
 *
 * THE LATENCY CONTRACT (README 10.16 has the table):
 *
 *   outbound  little -> Linux   IRQ on PLIC 111          ~50 us
 *   inbound   Linux -> little   poll, <= 1 tick + work   <= ~1.5 ms
 *   TIME_SYNC round trip        their poll -> our tick    1-2 ms expected
 *
 * That last number is an expectation, not a regression: v11 MEASURED 0.79 ms
 * on silicon with the identical polling drain (the ISR never fired, so v11's
 * inbound was already this code with extra gates in front of it).  v12 is
 * expected to match it, and the honest wording is that the gates it removed
 * were never in the measured path.
 *
 * Header version 10 -> 11, build_id 0x000B0001 -> 0x000C0001, tag TCRNG009.
 * THE DEBUG HEADER IS APPEND-ONLY AND v12 ADDS NOTHING AND MOVES NOTHING.
 * Every dead diagnostic field - plic_prio_110, plic_win_*, plic_pending_or[],
 * plic_dual_*, meie_off_us_*, ipc_db_rx_isr, ipc_isr_*, ipc_poll_fallback -
 * keeps its offset and reads 0 (or its final v11-era value of 0) forever.
 * little_core.py parses every version 1..11 unchanged.
 *
 * ===========================================================================
 *
 * Everything below this point is v4 and still true.
 *
 * The first real TC-IPC implementation on the little side.  It is spike v3
 * (TCSPK003) with the diagnosis scaffolding stripped out and the transport
 * bolted on:
 *
 *   KEPT, unchanged and still the live health metric
 *     - the CLINT mtimecmp / MTIP 1 ms tick and its full jitter statistics
 *       (run 3 on silicon: jitter mean 518 ns, max 1.185 us, ISR max 2.3 us);
 *     - the spike debug header at 0x7FF00000 + its 16 KiB ASCII log ring,
 *       append-only, `version` bumped 3 -> 4 (tc_shared.h v4 block);
 *     - the mtime hi/lo/hi 32-bit read loop, the three-store mtimecmp write,
 *       start.S, link.ld, the trap frame.
 *
 *   DROPPED, because v4 does not use it and it writes registers Linux owns
 *     - the whole DW APB timer bring-up, the CMU clock-gate writes at
 *       0x91100050 and the SYSCTL_RESET_TIMER0 pulse at 0x91101020.  The DW
 *       timer is secondary by the run-3 verdict (its input measured ~50 MHz,
 *       not the 12.5 MHz the divider implies) and CLINT is the tick source, so
 *       v4 touches neither the CMU nor the reset block AT ALL.  This makes the
 *       MMIO audit delta versus v3 strictly negative except for the IPI
 *       device 1 registers.
 *     - the all-sources PLIC probe.  v4 enables exactly sources 109..112 in
 *       context 0 and never claims an interrupt that is not one of them, so it
 *       cannot steal a Linux interrupt even for a moment.
 *
 *   ADDED
 *     - TC-IPC v2 per ../IPC_SPEC.md: header + three SPSC byte rings at
 *       0x7F000000, sec. 9 init-ownership sequence, sec. 4 framing with
 *       attempt-monotonic seq and fully-costed SKIP, sec. 5 block framing,
 *       sec. 6 control types, sec. 7 doorbells + consumer_state handshake +
 *       fence discipline, sec. 8 HELLO / TIME_SYNC, sec. 9 heartbeat + fault.
 *     - a synthetic 4-channel 1 kS/s telemetry stream (type 0x0010) on
 *       L2R_BULK so the Linux intake path can be tested end to end with no
 *       sensors attached.  ~8 KB/s: deliberately modest, correctness first.
 *
 * Memory touched, exhaustively (compare with spike.c's list):
 *   0x78000000 .. 0x78200000   own text/data/bss/stack
 *   0x7F000000 .. 0x7F000FFF   TC-IPC header + ring descriptors
 *   0x7F010000 .. 0x7F01FFFF   R2L ring data      (read; tail written)
 *   0x7F020000 .. 0x7F02FFFF   L2R_PRIO ring data (written)
 *   0x7F040000 .. 0x7F43FFFF   L2R_BULK ring data (written)
 *   0x7FF00000 .. 0x7FF04FFF   spike debug header + log ring
 *   0x91104000 .. 0x91104027   IPI device 0 registers.  v7 WRITES NOTHING here
 *                              at all; it READS 0x9110400C and 0x91104020 as
 *                              stray probes.  (v6 wrote 0x91104014/0x91104018.)
 *   0x91104028 .. 0x9110404F   IPI device 1 registers.  v7 WRITES only the M2R
 *                              half (INTEN 0x91104028, INTCLR 0x91104030) and
 *                              READS 0x91104034 / 0x91104038 / 0x91104048.
 *   0x91104054                 IPI device 2, M2R INTSET.  The ONLY register of
 *                              device 2 v7 touches, and the ONLY thing it does
 *                              there is `sw zero`.  INTEN 0x91104050, INTCLR
 *                              0x91104058, INTSTS 0x9110405C are LINUX'S.
 *   0x91104060                 IPI device 2, M2R INTERR - READ only, diagnostic
 *                              mirror (amendment 15: it has no write-clear).
 *   0x91402000 .. 0x9140201F   UART2 (DW 8250), best effort
 *   (no PLIC)                  v12 touches NO PLIC register.  Not priority,
 *                              not enable, not threshold, not claim: the
 *                              mailbox cannot interrupt this core at all.
 *   0x0F0400BFF8 .. +7         CLINT mtime      (32-bit accesses only)
 *   0x0F04004000 .. +7         CLINT mtimecmp   (32-bit accesses only)
 * Nothing else.  In particular: no CMU, no reset block, no DW timer.
 *
 * ACCESS WIDTH RULE, unchanged from v3 for MMIO and relaxed for the window:
 * every MMIO access in this file is 32 bits wide, because a 64-bit ld from the
 * CLINT returns the low word mirrored into both halves.  Run 3 proved that
 * defect is the CLINT peripheral's and not the core's (dram64_probe = 0), so
 * IPC_SPEC sec. 5 now PERMITS 64-bit accesses to the window - but the layout
 * keeps every 64-bit value as an LE _lo/_hi u32 pair, which is byte-identical,
 * so this file simply stays 32-bit there too and both widths read the same.
 */

#include <stddef.h>
#include <stdint.h>

#include "tc_shared.h"
#include "tc_ipc.h"

/* ---------------------------------------------------------------- access -- */

static inline uint32_t rd32(uint64_t a) { return *(volatile uint32_t *)a; }
static inline void     wr32(uint64_t a, uint32_t v) { *(volatile uint32_t *)a = v; }

static inline uint16_t rd16(uint64_t a) { return *(volatile uint16_t *)a; }
static inline void     wr16(uint64_t a, uint16_t v) { *(volatile uint16_t *)a = v; }
static inline void     wr8 (uint64_t a, uint8_t v) { *(volatile uint8_t *)a = v; }

/*
 * IPC_SPEC sec. 7, three separate fences, never conflated:
 *   FENCE_WW    ring payload -> head publish
 *   FENCE_RR    head read    -> payload read
 *   FENCE_RWRW  head publish -> consumer_state read (and the consumer's mirror)
 *   FENCE_IORW  NC memory    -> the MMIO doorbell store.  `fence rw,rw` does
 *               NOT order a memory write before an I/O write on RISC-V.
 */
#define FENCE_WW()   __asm__ volatile ("fence w, w"       ::: "memory")
#define FENCE_RR()   __asm__ volatile ("fence r, r"       ::: "memory")
#define FENCE_RWRW() __asm__ volatile ("fence rw, rw"     ::: "memory")
#define FENCE_IORW() __asm__ volatile ("fence iorw, iorw" ::: "memory")

/* ------------------------------------------------------------ register map - */

#define CLINT_BASE       0x0F04000000UL
#define CLINT_MTIME      (CLINT_BASE + 0xBFF8UL)
#define CLINT_MTIME_LO   (CLINT_MTIME + 0UL)
#define CLINT_MTIME_HI   (CLINT_MTIME + 4UL)
#define MTIME_HZ         27000000ULL     /* nominal; Linux fits the real rate */
#define CLINT_MTIMECMP_OFF 0x4000UL
#define CLINT_TICK_US      1000U         /* 1 ms periodic tick */
#define CLINT_PERIOD_TICKS ((MTIME_HZ * (uint64_t)CLINT_TICK_US) / 1000000ULL)

/* v8: the tc_ipc.h millisecond constants, in mtime ticks. */
#define COAL_AGE_TICKS     ((MTIME_HZ * (uint64_t)TCIP_COAL_AGE_MS) / 1000ULL)
#define COAL_WAKE_IDLE_TICKS \
	((MTIME_HZ * (uint64_t)TCIP_COAL_WAKE_IDLE_MS) / 1000ULL)
#define MIE_MTIE           (1UL << 7)

#define UART2_BASE       0x91402000UL
#define UART_RBR_THR_DLL (UART2_BASE + 0x00)
#define UART_IER_DLM     (UART2_BASE + 0x04)
#define UART_IIR_FCR     (UART2_BASE + 0x08)
#define UART_LCR         (UART2_BASE + 0x0C)
#define UART_MCR         (UART2_BASE + 0x10)
#define UART_LSR         (UART2_BASE + 0x14)
#define UART_CLK_HZ      50000000U
#define UART_BAUD        115200U
#define UART_TX_SPINS    200000U

#define csr_read(csr) ({ uint64_t __v; \
	__asm__ volatile ("csrr %0, " #csr : "=r"(__v) :: "memory"); __v; })
#define csr_write(csr, v) \
	__asm__ volatile ("csrw " #csr ", %0" :: "rK"((uint64_t)(v)) : "memory")
#define csr_set(csr, v) \
	__asm__ volatile ("csrs " #csr ", %0" :: "rK"((uint64_t)(v)) : "memory")
#define csr_clear(csr, v) \
	__asm__ volatile ("csrc " #csr ", %0" :: "rK"((uint64_t)(v)) : "memory")

#define MSTATUS_MIE (1UL << 3)
#define MIE_MEIE    (1UL << 11)

extern void th_cache_publish(void);

/* ------------------------------------------------------------------ state - */

static volatile struct tc_hdr *const H =
	(volatile struct tc_hdr *)TC_SHM_BASE;
static volatile uint8_t *const RING =
	(volatile uint8_t *)(TC_SHM_BASE + TC_RING_OFFSET);
static volatile struct tcip_hdr *const W =
	(volatile struct tcip_hdr *)TCIP_BASE;

static uint32_t g_ring_head;
static int      g_uart_ok = 1;
static uint64_t g_clint_cmp;
static uint64_t g_clint_next;
static uint64_t g_boot_mtime;
static int      g_stats_reset_done;
static int      g_in_fault;
static uint32_t g_intclr_enc = 0U;  /* 0 = write the line number (CORRECT, v6), 1 = (1 << line) */
static uint64_t g_db_rx_mtime;     /* mtime stamped at doorbell-ISR entry */
static uint32_t g_db_drained;      /* doorbells the last service() actually took */
static uint32_t g_coal_blocks;     /* v10: BULK BLOCKS published since the last ring */
static uint32_t g_coal_rung_head;  /* v10: BULK head at the last ring - the RUNG
                                    * BASELINE.  Everything published up to here
                                    * counts as rung, which is what makes the age
                                    * rule fire once per window instead of once
                                    * per block. */
static uint64_t g_coal_t0;         /* mtime of the OLDEST unrung L2R_BULK byte */
static uint64_t g_coal_last_ring;  /* mtime of the last L2R_BULK doorbell */
static int      g_sample_csrs;     /* 1 Hz: sample mie/mstatus OUTSIDE the mask */
static int      g_resync_log;      /* v10: r2l_resync() happened; the SERIAL line
                                    * is emitted by the main loop OUTSIDE the
                                    * critical section, never inside it */

static const uint32_t g_hist_edges_us[TC_CLINT_BUCKETS] = { 1, 2, 5, 10, 20, 50, 100, 0 };

/* --------------------------------------------------------- freestanding --- */

void *memset(void *d, int c, size_t n)
{
	uint8_t *p = (uint8_t *)d;
	while (n--) *p++ = (uint8_t)c;
	return d;
}

void *memcpy(void *d, const void *s, size_t n)
{
	uint8_t *p = (uint8_t *)d;
	const uint8_t *q = (const uint8_t *)s;
	while (n--) *p++ = *q++;
	return d;
}

static size_t str_len(const char *s) { size_t n = 0; while (s[n]) n++; return n; }

/* ------------------------------------------------------------------- time - */

/* CLINT mtime, hi/lo/hi with 32-bit accesses.  IPC_SPEC sec. 8 mandates this
 * exact form: a single 64-bit ld mirrors the low word into both halves. */
static uint64_t mtime(void)
{
	uint32_t hi, lo, hi2;
	int guard = 4;
	do {
		hi  = rd32(CLINT_MTIME_HI);
		lo  = rd32(CLINT_MTIME_LO);
		hi2 = rd32(CLINT_MTIME_HI);
	} while (hi != hi2 && --guard > 0);
	return ((uint64_t)hi << 32) | (uint64_t)lo;
}

static inline uint64_t ticks_to_ns(uint64_t t) { return (t * 1000ULL) / 27ULL; }

/* ------------------------------- no critical sections any more (v12) ------ *
 *
 * v10 replaced a blanket MEIE mask with six named TC_CS_* windows, each one
 * guarding shared state against the inbound doorbell ISR.  v11 proved that
 * ISR cannot exist on this silicon (IPC_SPEC amendment 22), so v12 removes
 * the ISR, the windows, the 1365/682 disassembly markers and the accounting
 * helper together: mie.MEIE is never set, so there is nothing to mask.
 *
 * The one interrupt still live is the CLINT MTIP tick.  Audited for shared
 * state, it writes: the jitter/isr counters in the debug header, g_clint_next,
 * the mtimecmp register, and the private telemetry staging buffer in .bss.
 * It touches no ring, no descriptor and no mailbox register, so none of the
 * transport needs masking against it - exactly the property that let v4..v11
 * leave MTIE unmasked throughout.
 *
 * meie_off_us_last / meie_off_us_max / meie_off_us_site / meie_cs_count keep
 * their offsets and read 0 for the life of the build.  The TC_CS_* ids in
 * tc_shared.h keep their values so an old parser still resolves them.
 */
/* --------------------------------------------------------------- CLINT ---- */

/* Three 32-bit stores, high word parked at all-ones first, so the compare can
 * never be transiently in the past.  32-bit only (CLINT bus quirk). */
static void clint_set_mtimecmp(uint64_t v)
{
	wr32(g_clint_cmp + 4UL, 0xFFFFFFFFU);
	wr32(g_clint_cmp + 0UL, (uint32_t)v);
	wr32(g_clint_cmp + 4UL, (uint32_t)(v >> 32));
}

static uint64_t clint_get_mtimecmp(void)
{
	uint32_t hi, lo, hi2;
	int guard = 4;
	do {
		hi  = rd32(g_clint_cmp + 4UL);
		lo  = rd32(g_clint_cmp + 0UL);
		hi2 = rd32(g_clint_cmp + 4UL);
	} while (hi != hi2 && --guard > 0);
	return ((uint64_t)hi << 32) | (uint64_t)lo;
}

static void clint_bucket(uint64_t ns)
{
	uint32_t i;
	for (i = 0; i < TC_CLINT_BUCKETS - 1U; i++)
		if (ns < (uint64_t)g_hist_edges_us[i] * 1000ULL) break;
	H->clint_jitter_hist[i] = H->clint_jitter_hist[i] + 1;
}

static void tel_sample(uint64_t sched);   /* fwd: the tick is the sample clock */

/*
 * MTIP handler.  Jitter is lateness against the ABSOLUTE schedule, and the
 * next deadline is computed from the previous DEADLINE, so the series cannot
 * drift.  The only v4 addition is tel_sample(), which writes ONLY the private
 * staging buffer in .bss - it touches no ring and no descriptor, which is what
 * lets the ring producers stay single-writer without masking MTIE.
 */
static void clint_tick_isr(void)
{
	uint64_t now   = mtime();
	uint64_t sched = g_clint_next;
	uint64_t done;

	H->clint_tick_count = H->clint_tick_count + 1;

	g_clint_next = sched + CLINT_PERIOD_TICKS;
	if ((int64_t)(now - g_clint_next) >= 0) {
		g_clint_next = now + CLINT_PERIOD_TICKS;
		H->clint_late_count = H->clint_late_count + 1;
	}
	clint_set_mtimecmp(g_clint_next);      /* also what clears mip.MTIP */

	if ((int64_t)(now - sched) >= 0) {
		uint64_t jit = ticks_to_ns(now - sched);
		H->clint_jitter_last_ns = jit;
		if (H->clint_jitter_min_ns == 0 || jit < H->clint_jitter_min_ns)
			H->clint_jitter_min_ns = jit;
		if (jit > H->clint_jitter_max_ns) H->clint_jitter_max_ns = jit;
		H->clint_jitter_sum_ns = H->clint_jitter_sum_ns + jit;
		clint_bucket(jit);
	}

	tel_sample(sched);

	done = mtime();
	H->clint_isr_ns_last = ticks_to_ns(done - now);
	if (H->clint_isr_ns_last > H->clint_isr_ns_max)
		H->clint_isr_ns_max = H->clint_isr_ns_last;
}

static void clint_tick_init(void)
{
	uint32_t i;
	uint64_t ld64, lw;

	g_clint_cmp = CLINT_BASE + CLINT_MTIMECMP_OFF + 8UL * (H->mhartid & 0xFFFFUL);
	H->clint_mtimecmp_addr = g_clint_cmp;
	H->clint_period_ticks  = CLINT_PERIOD_TICKS;
	for (i = 0; i < TC_CLINT_BUCKETS; i++)
		H->clint_hist_edges_us[i] = g_hist_edges_us[i];

	g_clint_next = mtime() + CLINT_PERIOD_TICKS;
	clint_set_mtimecmp(g_clint_next);

	ld64 = *(volatile uint64_t *)g_clint_cmp;   /* the documented broken read */
	lw   = clint_get_mtimecmp();
	H->clint_mtimecmp_ld64 = ld64;
	H->clint_mtimecmp_lw   = lw;
	if (ld64 != lw) H->clint_mtimecmp_ld64_broken = 1;

	csr_set(mie, MIE_MTIE);
	csr_set(mstatus, MSTATUS_MIE);
	H->flags |= TC_F_CLINT_TICKING;
}

static void clint_stats_reset(void)
{
	uint64_t mst;
	uint32_t i;
	__asm__ volatile ("csrrc %0, mstatus, %1" : "=r"(mst) : "rK"(MSTATUS_MIE) : "memory");
	H->clint_jitter_min_ns = 0;
	H->clint_jitter_max_ns = 0;
	H->clint_jitter_sum_ns = 0;
	H->clint_isr_ns_max    = 0;
	for (i = 0; i < TC_CLINT_BUCKETS; i++) H->clint_jitter_hist[i] = 0;
	H->clint_stats_reset_tick = H->clint_tick_count;
	if (mst & MSTATUS_MIE)
		__asm__ volatile ("csrs mstatus, %0" :: "rK"(MSTATUS_MIE) : "memory");
}

/* ------------------------------------------------------------------- UART - */

static void uart2_init(void)
{
	uint32_t div = UART_CLK_HZ / (16U * UART_BAUD);
	uint32_t spins = UART_TX_SPINS;
	wr32(UART_IER_DLM, 0);
	wr32(UART_LCR, 0x80);
	wr32(UART_RBR_THR_DLL, div & 0xFF);
	wr32(UART_IER_DLM, (div >> 8) & 0xFF);
	wr32(UART_LCR, 0x03);
	wr32(UART_IIR_FCR, 0x07);
	wr32(UART_MCR, 0x00);
	while (spins-- > 0U && !(rd32(UART_LSR) & 0x20U)) { }
	if (!(rd32(UART_LSR) & 0x20U)) { g_uart_ok = 0; H->flags |= TC_F_UART_DEAD; }
}

static void uart_putc(char c)
{
	uint32_t spins = UART_TX_SPINS;
	if (!g_uart_ok) return;
	while (spins-- > 0U && !(rd32(UART_LSR) & 0x20U)) { }
	if (!spins) { g_uart_ok = 0; H->flags |= TC_F_UART_DEAD; return; }
	wr32(UART_RBR_THR_DLL, (uint32_t)(uint8_t)c);
}

/* -------------------------------------------------------------- debug log - */

static void ring_write(const char *s, size_t n)
{
	uint32_t head = g_ring_head;
	size_t i;
	for (i = 0; i < n; i++)
		RING[(head + i) & (TC_RING_SIZE - 1)] = (uint8_t)s[i];
	g_ring_head = head + (uint32_t)n;
	H->heartbeat_ring_head = g_ring_head;
}

/*
 * Publish: v3's dcache.ciall + l2.iall + sync.is, kept verbatim and kept where
 * v3 had it (once per log line, never per store).  IPC_SPEC sec. 1 forbids
 * cache maintenance on the IPC WINDOW and none is done there - the fences are
 * the whole ordering story for the rings.  This call exists only for the spike
 * debug window, is belt-and-braces even there (D-cache is off), and was proven
 * harmless alongside plain DRAM stores across the whole of run 3.  v4 logs a
 * couple of lines a second, so it is off the hot path entirely.
 */
static void shm_publish(void) { th_cache_publish(); }

/*
 * v10 fix 1, THE SECOND HALF OF THE 29 MILLISECONDS.
 *
 * v9 masked mie.MEIE across this whole function - including the UART TX loop,
 * which spins on THRE at 115200 baud, ~87 us PER CHARACTER.  A single 130-char
 * line is 11 ms of deafness and the 1 Hz block emits four of them.  That mask
 * was there to stop the doorbell ISR interleaving bytes into the 16 KiB ASCII
 * ring, which is a cosmetic concern about a debug log; the price was the whole
 * inbound interrupt path.
 *
 * So v10 masks ONLY ring_write() - at most 192 byte stores plus one header
 * store, comfortably inside a microsecond - and runs the TX loop and the cache
 * publish with MEIE ON.  Worst case a serial line has ISR bytes spliced into
 * it; the machine-readable copy in the ring stays intact, and the interrupt
 * arrives on time.
 *
 * MTIE is not masked at either scope: the tick ISR touches no ring and the
 * tick's jitter is the number this payload exists to keep honest.
 */
static void log_raw(const char *s, size_t n)
{
	size_t i;

	ring_write(s, n);
	for (i = 0; i < n; i++) uart_putc(s[i]);
	shm_publish();
}

static void log_str(const char *s) { log_raw(s, str_len(s)); }

struct sb { char buf[192]; size_t len; };

static void sb_c(struct sb *b, char c) { if (b->len < sizeof(b->buf)) b->buf[b->len++] = c; }
static void sb_s(struct sb *b, const char *s) { while (*s) sb_c(b, *s++); }

static void sb_u(struct sb *b, uint64_t v)
{
	char t[24]; int n = 0;
	if (v == 0) { sb_c(b, '0'); return; }
	while (v) { t[n++] = (char)('0' + (v % 10ULL)); v /= 10ULL; }
	while (n--) sb_c(b, t[n]);
}

static void sb_x(struct sb *b, uint64_t v, int digits)
{
	static const char hx[] = "0123456789abcdef";
	int i;
	sb_s(b, "0x");
	for (i = digits - 1; i >= 0; i--) sb_c(b, hx[(v >> (4 * i)) & 0xf]);
}

static void sb_emit(struct sb *b) { sb_c(b, '\r'); sb_c(b, '\n'); log_raw(b->buf, b->len); }

/* ========================================================================== *
 *                                 TC-IPC v2                                  *
 * ========================================================================== */

/*
 * A ring, from this core's point of view.  `seq` is the producer's
 * ATTEMPT-monotonic counter (IPC_SPEC sec. 4): it advances on every message we
 * tried to send, dropped ones included, so a forward jump > 1 tells the
 * consumer exactly how many messages are missing and exactly where the hole
 * is.  `dropped_msgs` stays the cheap health counter beside it.
 */
struct ring {
	volatile struct tcip_desc *d;
	uint64_t base;        /* absolute address of the data buffer */
	uint32_t size;
	uint32_t mask;        /* size - 1, size is a power of two */
	uint32_t seq;
};

static struct ring g_r2l, g_prio, g_bulk;

static volatile struct tcip_desc *desc_at(uint32_t off)
{
	return (volatile struct tcip_desc *)(TCIP_BASE + off);
}

static void ring_bind(struct ring *r, uint32_t desc_off, uint32_t buf_off, uint32_t size)
{
	r->d    = desc_at(desc_off);
	r->base = TCIP_BASE + (uint64_t)buf_off;
	r->size = size;
	r->mask = size - 1U;
	r->seq  = 0;
}

static void ring_put_msg_hdr(uint64_t at, uint16_t len, uint16_t type, uint32_t seq)
{
	wr16(at + 0UL, len);
	wr16(at + 2UL, type);
	wr32(at + 4UL, seq);
}

static void ring_put_bytes(uint64_t at, const uint8_t *p, uint32_t n)
{
	uint32_t i;
	for (i = 0; i < n; i++) wr8(at + i, p[i]);
}

static void ring_put_zeros(uint64_t at, uint32_t n)
{
	uint32_t i;
	for (i = 0; i < n; i++) wr8(at + i, 0);
}

/*
 * Our outgoing doorbell: IPI device 2, M2R half, INTSET 0x91104054 (IPC_SPEC
 * sec. 7 as rewritten by amendments 18 and 19).
 *
 * ONE 32-bit store, and it is the whole of our interaction with device 2.  The
 * value is TCIP_IPI_VAL = the LINE NUMBER = 0 (amendment 6 final / 16), so this
 * compiles to a bare `sw zero`.  We deliberately do NOT write INTEN 0x91104050:
 * amendment 19 makes that the consumer's register and the Linux driver already
 * writes 0x00010003 / 0x00010001 there.  We also do not read INTSTS 0x9110405C
 * or ack INTCLR 0x91104058 - both are Linux's, and an INTCLR from here would
 * under-run a counter they are draining.
 *
 * Expect this store to raise PLIC source 111 (= 109 + dev2) on the Linux core,
 * which is why 111 is the one IPI source plic_init() leaves disabled for us.
 */
static void ipc_doorbell(struct ring *r)
{
	/*
	 * v12: no critical section.  These two counters had two writers in
	 * v10 - this loop and the doorbell ISR TIME_SYNC answer - and now
	 * have one, so ipc_doorbell_tx == ipc_db_prio_sent + ipc_db_bulk_sent
	 * is an identity for free.
	 */
	r->d->doorbell_sent = r->d->doorbell_sent + 1U;
	H->ipc_doorbell_tx  = H->ipc_doorbell_tx + 1U;
	FENCE_IORW();                       /* NC memory -> I/O store, sec. 7 rule 3 */
	wr32(TCIP_D2_M2R_INTSET, TCIP_IPI_VAL);
}

/*
 * ------------------------------------------------ L2R_BULK coalescing (v8) --
 *
 * IPC_SPEC sec. 7's producer rule for the BULK ring, which v4..v7 never
 * implemented: they rang for every block the consumer happened to be blocked
 * for, ~118/s.
 *
 * coal_decide() IS THE WHOLE RULE, and it is deliberately pure - no MMIO, no
 * globals, every threshold passed in - so that little_core.py can mirror it
 * line for line and `selftest` can pin the empty-transition / watermark / age
 * cases without a board.  Do not fold state into it.
 *
 *   (a) TCIP_COAL_WAKE  consumer says BLOCKED and the ring just went
 *                       empty -> non-empty.  The lost-wakeup protocol, kept
 *                       verbatim from sec. 7: this ring is not an optimisation
 *                       and must not be skipped.  It is tested FIRST, so a
 *                       wake-up is never mis-attributed to the watermark.
 *   (b) TCIP_COAL_WM    the unrung byte count reached the watermark.
 *   (c) TCIP_COAL_AGE   the OLDEST unrung byte is at least the age bound old.
 *                       Measured from the first unrung byte, not the last, so
 *                       a steady stream cannot starve the bound.
 *
 * Nothing unrung -> never ring: an empty ring has nobody to wake.
 */
static uint32_t coal_decide(uint32_t consumer_state, uint32_t was_empty,
                            uint32_t unrung_bytes, uint64_t unrung_age_ticks,
                            uint32_t watermark, uint64_t age_ticks)
{
	if (unrung_bytes == 0U)                    return TCIP_COAL_NONE;
	if (consumer_state == 1U && was_empty)     return TCIP_COAL_WAKE;
	if (unrung_bytes >= watermark)             return TCIP_COAL_WM;
	if (unrung_age_ticks >= age_ticks)         return TCIP_COAL_AGE;
	return TCIP_COAL_NONE;
}

/*
 * v10 fix 3, part (ii): the age of the oldest unrung byte, CLAMPED WITH A
 * SIGNED COMPARE.
 *
 * This is the whole of v9's coalescing bug.  bulk_coal_tick() was handed the
 * `now` sampled at the top of the loop iteration, while g_coal_t0 is stamped
 * from a LATER mtime() inside ring_send2() further down the SAME iteration.
 * `now - g_coal_t0` was therefore negative, and as a uint64_t that is ~2^64 -
 * always >= COAL_AGE_TICKS.  Result: rings_age == publishes == 65372 and
 * 1.00 blocks per wake.  v10 gives the sweep its own fresh clock AND clamps
 * here, so neither half of the mistake can come back on its own.
 */
static uint64_t coal_age(uint64_t now, uint64_t t0)
{
	int64_t d = (int64_t)(now - t0);
	return (d > 0) ? (uint64_t)d : 0ULL;
}

/*
 * v10 fix 4: ipc_db_coalesced is DERIVED, never accumulated.  It means "BULK
 * blocks that cost no doorbell", which is the only reading under which
 *
 *     ipc_db_coalesced + ipc_db_bulk_sent == ipc_coal_publishes
 *
 * is a real identity.  v9 accumulated it as "publish decisions that returned
 * NONE" and then let the age sweep ring for those very publishes a moment
 * later, so it reported savings that did not exist while still balancing.
 * Every ring requires at least one new unrung block, so bulk_sent is never
 * greater than publishes and this subtraction cannot underflow.
 */
static void coal_publish_identity(void)
{
	H->ipc_db_coalesced = H->ipc_coal_publishes - H->ipc_db_bulk_sent;
}

/* Unrung L2R_BULK bytes = published head - the rung baseline (sec. 3 wrapping
 * difference).  Deriving it from the head, instead of accumulating a counter,
 * is what makes "mark everything published so far as rung" a single store. */
static uint32_t coal_unrung_bytes(void)
{
	if (g_bulk.d == (volatile struct tcip_desc *)0) return 0U;
	return g_bulk.d->head - g_coal_rung_head;
}

/*
 * Ring the BULK doorbell and RETIRE THE WINDOW.  `why` is a TCIP_COAL_* code
 * and picks which counter moves.
 *
 * v10 fix 3, part (iii): everything published so far counts as rung.  The
 * baseline advances to the live head AND the age reference is re-stamped, so
 * the next age ring needs NEW data plus a fresh TCIP_COAL_AGE_MS.  v9 zeroed a
 * byte counter and left g_coal_t0 alone, which is half of why rule (c) fired
 * on every block.
 */
static void bulk_ring(struct ring *r, uint32_t why, uint64_t now)
{
	if (why == TCIP_COAL_WAKE)    H->ipc_coal_rings_wake = H->ipc_coal_rings_wake + 1U;
	else if (why == TCIP_COAL_WM) H->ipc_coal_rings_wm   = H->ipc_coal_rings_wm + 1U;
	else                          H->ipc_coal_rings_age  = H->ipc_coal_rings_age + 1U;

	g_coal_rung_head = r->d->head;      /* everything published is now rung */
	g_coal_blocks    = 0U;
	g_coal_t0        = now;             /* the age window restarts HERE */
	g_coal_last_ring = now;
	H->ipc_coal_unrung        = 0U;
	H->ipc_coal_blocks_unrung = 0U;

	ipc_doorbell(r);
	H->ipc_db_bulk_sent = H->ipc_db_bulk_sent + 1U;
	coal_publish_identity();
}

/*
 * Is rule (a) - the wake - on the table for this send?
 *
 * Only for a stream that started or resumed: no BULK doorbell for
 * TCIP_COAL_WAKE_IDLE_MS.  See the long note in tc_ipc.h; the short version is
 * that offering it unconditionally makes v8 ring once per block exactly like
 * v7, because Linux re-parks on an empty ring between our 10 ms blocks.
 */
static uint32_t coal_wake_armed(uint64_t now)
{
	return ((now - g_coal_last_ring) > COAL_WAKE_IDLE_TICKS) ? 1U : 0U;
}

/*
 * The age rule needs a clock, not a producer: if the stream pauses with bytes
 * unrung, no further ring_send2() will ever evaluate rule (c).  The main loop
 * therefore re-evaluates it once per iteration (<= 1 ms), which bounds the
 * worst-case unrung latency at TCIP_COAL_AGE_MS + one tick.
 *
 * was_empty is 0 here by construction: nothing was published, so no
 * empty -> non-empty transition happened at this instant.  That does NOT open
 * a lost-wakeup hole - sec. 7's consumer side re-reads head after publishing
 * consumer_state = 1, so a consumer that parks on a non-empty ring unparks
 * itself.
 */
static void bulk_coal_tick(void)
{
	uint64_t now;
	uint32_t unrung, why;

	unrung = coal_unrung_bytes();
	if (unrung == 0U) return;

	/*
	 * v10 fix 3, part (i): ITS OWN, FRESH CLOCK.  v9 took `now` as a parameter
	 * from the top of the loop iteration - before the telemetry publish that
	 * stamped g_coal_t0 - and that inversion is the bug.  A sweep that decides
	 * on age must read the clock at the moment it decides.
	 */
	now = mtime();
	why = coal_decide(g_bulk.d->consumer_state, 0U, unrung,
	                  coal_age(now, g_coal_t0), TCIP_COAL_WATERMARK,
	                  COAL_AGE_TICKS);
	/*
	 * v9 item (c), kept: a ring from HERE is not a publish decision.  Count it,
	 * so the publish-path ring count is recoverable as
	 * ipc_db_bulk_sent - ipc_coal_rings_tick and the coalescing statistics stop
	 * mixing two different denominators.  See tc_shared.h, v8 block.
	 */
	if (why != TCIP_COAL_NONE) {
		H->ipc_coal_rings_tick = H->ipc_coal_rings_tick + 1U;
		bulk_ring(&g_bulk, why, now);
	}
}

/*
 * The producer, IPC_SPEC sec. 4 + sec. 7.
 *
 * Payload is supplied as up to two fragments so a block-framed message can be
 * assembled without a bounce buffer (24 B block header + N B samples).
 *
 * Fullness, sec. 4 as corrected by amendment 12: a message is accepted only if
 *     free >= skip_bytes + 8 + len_padded
 * where skip_bytes is the FULL cost of the wrap SKIP (`remaining`, always a
 * multiple of 8 and >= 8), not the draft's flat 8.  The draft undercounted a
 * SKIP whose own len > 0, which is exactly the case that wedges a nearly-full
 * ring; this rule is strictly stricter, so anything accepted here would also
 * have been accepted by the draft.
 *
 * Ordering, sec. 7 rule 2 and 3, in this exact order and no other:
 *     payload stores ; fence w,w ; head ; fence rw,rw ; consumer_state ;
 *     [fence iorw,iorw ; INTSET]
 */
static int ring_send2(struct ring *r, uint16_t type,
                      const uint8_t *p0, uint32_t l0,
                      const uint8_t *p1, uint32_t l1,
                      uint32_t db_mode)
{
	uint32_t len  = l0 + l1;
	uint32_t head, tail, freeb, need, pos, rem, skip, seq, pad;
	uint32_t was_empty;

	if (len == 0U || len > TCIP_MAX_MSG)
		return 0;                        /* never a legal attempt: no seq burnt */

	head  = r->d->head;
	tail  = r->d->tail;
	was_empty = (head == tail) ? 1U : 0U;        /* pre-publish, for rule (a) */
	freeb = r->size - (uint32_t)(head - tail);   /* wrapping difference, sec. 3 */
	need  = 8U + ((len + 7U) & ~7U);
	pos   = head & r->mask;
	rem   = r->size - pos;                        /* always a multiple of 8, >= 8 */
	skip  = (rem < need) ? rem : 0U;

	seq = r->seq;
	r->seq = seq + 1U;                            /* ATTEMPT-monotonic */

	if (freeb < skip + need) {
		r->d->dropped_msgs  = r->d->dropped_msgs + 1U;
		r->d->dropped_bytes = r->d->dropped_bytes + need;
		return 0;
	}

	if (skip) {
		/* 8-byte header only; len = payload bytes to skip = remaining - 8;
		 * seq excluded from sequence accounting (sec. 4). */
		ring_put_msg_hdr(r->base + pos, (uint16_t)(skip - 8U),
		                 TCIP_T_SKIP, 0xFFFFFFFFU);
		pos = 0U;
	}

	ring_put_msg_hdr(r->base + pos, (uint16_t)len, type, seq);
	if (l0) ring_put_bytes(r->base + pos + 8U, p0, l0);
	if (l1) ring_put_bytes(r->base + pos + 8U + l0, p1, l1);
	pad = need - 8U - len;
	if (pad) ring_put_zeros(r->base + pos + 8U + len, pad);

	FENCE_WW();
	r->d->head = head + skip + need;
	FENCE_RWRW();

	if (db_mode == TCIP_DB_ALWAYS) {
		ipc_doorbell(r);
		H->ipc_db_prio_sent = H->ipc_db_prio_sent + 1U;
	} else if (db_mode == TCIP_DB_COALESCE) {
		uint64_t now = mtime();
		uint32_t unrung, why;

		/* The PRE-publish head equalling the rung baseline means nothing was
		 * unrung a moment ago, so this block carries the oldest unrung byte
		 * and the age window starts now. */
		if (head == g_coal_rung_head) g_coal_t0 = now;

		g_coal_blocks = g_coal_blocks + 1U;
		unrung = coal_unrung_bytes();
		H->ipc_coal_unrung        = unrung;
		H->ipc_coal_blocks_unrung = g_coal_blocks;
		if (unrung > H->ipc_coal_max_unrung)
			H->ipc_coal_max_unrung = unrung;
		if (g_coal_blocks > H->ipc_coal_max_blocks)
			H->ipc_coal_max_blocks = g_coal_blocks;

		/* Counted BEFORE the decision, so coal_publish_identity() below sees
		 * both terms of the identity at their final values whichever arm the
		 * decision takes. */
		H->ipc_coal_publishes = H->ipc_coal_publishes + 1U;

		why = coal_decide(r->d->consumer_state,
		                  was_empty & coal_wake_armed(now), unrung,
		                  coal_age(now, g_coal_t0), TCIP_COAL_WATERMARK,
		                  COAL_AGE_TICKS);
		if (why) bulk_ring(r, why, now);
		coal_publish_identity();
	}
	return 1;
}

static int ring_send(struct ring *r, uint16_t type, const void *p, uint32_t len,
                     uint32_t db_mode)
{
	return ring_send2(r, type, (const uint8_t *)p, len, (const uint8_t *)0, 0U,
	                  db_mode);
}

/* PRIO rings the doorbell on every message (sec. 7 consumer-priority rule).
 * BULK goes through coal_decide() - see the block above ring_send2(). */
static int prio_send(uint16_t type, const void *p, uint32_t len)
{
	int ok = ring_send(&g_prio, type, p, len, TCIP_DB_ALWAYS);
	if (ok) H->ipc_prio_sent = H->ipc_prio_sent + 1U;
	else    H->ipc_prio_dropped = H->ipc_prio_dropped + 1U;
	return ok;
}

static void ipc_log_text(const char *s)
{
	size_t n = str_len(s);
	if (n > 200U) n = 200U;
	(void)prio_send(TCIP_T_LOG_TEXT, s, (uint32_t)n);
}

/* ------------------------------------------------------------- telemetry -- */

/*
 * IPC_SPEC sec. 5.  One IPC message = one block: 24 B block header then
 * n_samples x n_ch u16, interleaved sample-major.  The MTIP tick at 1 kHz is
 * the sample clock, so period_ticks is exactly CLINT_PERIOD_TICKS and t0 is
 * the SCHEDULED mtime of sample 0 (not the ISR's `now`), which keeps the
 * timestamps free of ISR jitter.
 *
 * Double-buffered and lock-free: the ISR fills g_tel_cur and never touches a
 * buffer whose `ready` flag is set; the main loop sends a ready buffer and
 * only then clears the flag.  If the main loop has not drained by the time the
 * next block closes, the NEW block is dropped and ipc_tel_overrun counts it -
 * drop-new, same rule as the ring itself.
 */
struct tel_buf {
	uint16_t s[TCIP_TEL_MAX_SAMPLES * TCIP_TEL_NCH];
	uint64_t t0;
	uint32_t n;
	volatile uint32_t ready;
};

static struct tel_buf g_tel[2];
static uint32_t g_tel_cur;
static uint32_t g_tel_idx;         /* global sample index, drives the patterns */
static uint32_t g_tel_seq_block;
static int      g_tel_on;

/* 64-entry sine, 32768 +/- 20000, integer only (no FP anywhere in this file). */
static const uint16_t g_sine64[64] = {
	32768, 34728, 36670, 38574, 40422, 42196, 43879, 45456,
	46910, 48228, 49397, 50406, 51246, 51907, 52384, 52672,
	52768, 52672, 52384, 51907, 51246, 50406, 49397, 48228,
	46910, 45456, 43879, 42196, 40422, 38574, 36670, 34728,
	32768, 30808, 28866, 26962, 25114, 23340, 21657, 20080,
	18626, 17308, 16139, 15130, 14290, 13629, 13152, 12864,
	12768, 12864, 13152, 13629, 14290, 15130, 16139, 17308,
	18626, 20080, 21657, 23340, 25114, 26962, 28866, 30808,
};

/* Flush rule, sec. 5: 4 KiB of payload per block, but flush early after 10 ms
 * so a slow channel is not stuck behind a size threshold.  At 4 ch x u16 x
 * 1 kS/s the 10 ms rule always wins (10 samples = 80 B), which is the point:
 * v4 ships 100 blocks/s at ~8 KB/s and leaves headroom for real sensors. */
static uint32_t tel_flush_n(void)
{
	uint32_t by_time = TCIP_TEL_FLUSH_TICKS;
	uint32_t by_size = TCIP_TEL_MAX_SAMPLES;
	return (by_time < by_size) ? by_time : by_size;
}

static void tel_sample(uint64_t sched)
{
	struct tel_buf *b;
	uint32_t i, k;
	uint16_t tri;

	if (!g_tel_on) return;
	b = &g_tel[g_tel_cur];
	if (b->ready || b->n >= TCIP_TEL_MAX_SAMPLES) return;   /* cannot happen */

	if (b->n == 0U) b->t0 = sched;
	k = g_tel_idx;
	i = b->n * TCIP_TEL_NCH;

	/* ch0 sine (64-sample period = 15.625 Hz) */
	b->s[i + 0U] = g_sine64[k & 63U];
	/* ch1 triangle (100-sample period = 10 Hz), full scale */
	{
		uint32_t p = k % 100U;
		tri = (uint16_t)((p < 50U) ? (p * 1310U) : ((99U - p) * 1310U));
		b->s[i + 1U] = tri;
	}
	/* ch2 sawtooth (256-sample period), full scale */
	b->s[i + 2U] = (uint16_t)((k & 255U) * 257U);
	/* ch3 free-running counter */
	b->s[i + 3U] = (uint16_t)k;

	g_tel_idx = k + 1U;
	b->n = b->n + 1U;

	if (b->n >= tel_flush_n()) {
		uint32_t other = g_tel_cur ^ 1U;
		if (g_tel[other].ready) {
			/* the main loop is behind: drop the NEW block, keep the old */
			H->ipc_tel_overrun = H->ipc_tel_overrun + 1U;
			b->n = 0U;
			return;
		}
		/* The samples and t0 are plain stores; `ready` is the volatile flag
		 * the main loop spins on.  One barrier so the compiler cannot hoist
		 * the flag above the data it advertises.  (Single core, D-cache off:
		 * a compiler barrier is the whole requirement, but fence w,w carries
		 * the memory clobber and costs nothing at 100 Hz.) */
		FENCE_WW();
		b->ready = 1U;
		g_tel[other].n = 0U;
		g_tel_cur = other;
	}
}

static void tel_flush(void)
{
	uint32_t i;
	for (i = 0; i < 2U; i++) {
		struct tel_buf *b = &g_tel[i];
		struct tcip_block_hdr bh;
		uint32_t bytes;

		if (!b->ready) continue;
		bytes = b->n * TCIP_TEL_NCH * 2U;

		bh.t0_lo        = (uint32_t)b->t0;
		bh.t0_hi        = (uint32_t)(b->t0 >> 32);
		bh.period_ticks = (uint32_t)CLINT_PERIOD_TICKS;
		bh.n_samples    = b->n;
		bh.n_ch         = (uint8_t)TCIP_TEL_NCH;
		bh.fmt          = (uint8_t)TCIP_TEL_FMT;
		bh.ch_map       = (uint16_t)TCIP_TEL_CHMAP;
		bh.seq_block    = g_tel_seq_block;

		if (ring_send2(&g_bulk, TCIP_TEL_TYPE,
		               (const uint8_t *)&bh, (uint32_t)sizeof(bh),
		               (const uint8_t *)b->s, bytes, TCIP_DB_COALESCE)) {
			H->ipc_bulk_blocks = H->ipc_bulk_blocks + 1U;
			H->ipc_tel_seq_block = g_tel_seq_block;
		} else {
			H->ipc_bulk_dropped = H->ipc_bulk_dropped + 1U;
		}
		/* seq_block is monotonic and never reset - it advances even for a
		 * dropped block, so the consumer sees the hole (same rule as seq). */
		g_tel_seq_block = g_tel_seq_block + 1U;
		b->n = 0U;
		b->ready = 0U;
	}
}

/* ------------------------------------------------------------- control ---- */

/* IPC_SPEC sec. 8 HELLO, written field by field in wire order. */
static void ipc_send_hello(void)
{
	static const char tag[32] = "TCRNG009";
	struct tcip_hello h;
	uint64_t now = mtime();
	uint32_t i;

	h.proto_rev           = TCIP_PROTO_REV;
	h.build_id            = 0x000C0001U;        /* payload v12, build 1 */
	h.boot_count          = W->little_boot_count;
	h.timebase_hz_nominal = (uint32_t)MTIME_HZ;
	h.mtime_lo            = (uint32_t)now;
	h.mtime_hi            = (uint32_t)(now >> 32);
	h.l2r_bulk_off        = TCIP_BULK_OFF;
	h.l2r_bulk_size       = TCIP_BULK_SIZE;
	h.l2r_prio_off        = TCIP_PRIO_OFF;
	h.l2r_prio_size       = TCIP_PRIO_SIZE;
	h.r2l_off             = TCIP_R2L_OFF;
	h.r2l_size            = TCIP_R2L_SIZE;
	h.max_msg             = TCIP_MAX_MSG;
	h.feature_lo          = W->little_feature_lo;
	h.feature_hi          = W->little_feature_hi;
	for (i = 0; i < 32U; i++) h.build_tag[i] = tag[i];

	if (prio_send(TCIP_T_HELLO, &h, (uint32_t)sizeof(h)))
		H->ipc_hello_sent = H->ipc_hello_sent + 1U;
}

/* IPC_SPEC sec. 8 TIME_SYNC.  rx is stamped at doorbell-ISR entry, tx
 * immediately before the head publish, both as u32 lo/hi from the hi/lo/hi
 * mtime loop. */
static void ipc_answer_timesync(uint32_t token)
{
	struct tcip_tsync_rsp r;
	uint64_t tx = mtime();
	r.token       = token;
	r.rx_ticks_lo = (uint32_t)g_db_rx_mtime;
	r.rx_ticks_hi = (uint32_t)(g_db_rx_mtime >> 32);
	r.tx_ticks_lo = (uint32_t)tx;
	r.tx_ticks_hi = (uint32_t)(tx >> 32);
	if (prio_send(TCIP_T_TIME_SYNC_RSP, &r, (uint32_t)sizeof(r)))
		H->ipc_timesync_count = H->ipc_timesync_count + 1U;
}

/* IPC_SPEC sec. 9 fault path.  Header slots first (they survive even if the
 * ring is wedged), then the message, then the caller parks. */
static void ipc_emit_fault(uint64_t mcause, uint64_t mepc, uint64_t mtval)
{
	struct tcip_fault f;
	uint64_t now = mtime();

	W->trap_count = H->trap_count;
	W->mcause_lo  = (uint32_t)mcause;
	W->mcause_hi  = (uint32_t)(mcause >> 32);
	W->mepc_lo    = (uint32_t)mepc;
	W->mepc_hi    = (uint32_t)(mepc >> 32);
	W->mtval_lo   = (uint32_t)mtval;
	W->mtval_hi   = (uint32_t)(mtval >> 32);
	FENCE_WW();
	W->flags = (uint16_t)(W->flags | TCIP_FLAG_FAULT);
	H->flags |= TC_F_IPC_FAULT;

	f.trap_count = H->trap_count;
	f.mcause_lo  = (uint32_t)mcause;
	f.mcause_hi  = (uint32_t)(mcause >> 32);
	f.mepc_lo    = (uint32_t)mepc;
	f.mepc_hi    = (uint32_t)(mepc >> 32);
	f.mtval_lo   = (uint32_t)mtval;
	f.mtval_hi   = (uint32_t)(mtval >> 32);
	f.mtime_lo   = (uint32_t)now;
	f.mtime_hi   = (uint32_t)(now >> 32);

	if (prio_send(TCIP_T_FAULT, &f, (uint32_t)sizeof(f)))
		H->ipc_fault_emitted = H->ipc_fault_emitted + 1U;
}

/* ---------------------------------------------------------- R2L consumer -- */

/*
 * Read one record at `tail`.  Returns 1 = record, 0 = ring empty,
 * -1 = framing is impossible (which can only mean the peer misbehaved or the
 * window was stomped, so the caller resyncs tail := head and says so).
 *
 * A message header never straddles the end of the buffer: every record is
 * padded to 8, the ring size is a power of two, so head and tail are always
 * 8-aligned and `remaining` is always a multiple of 8.  Neither does a payload
 * - the producer inserts a SKIP rather than wrap one.
 */
static int r2l_peek(uint32_t tail, uint32_t head, uint32_t *pos,
                    uint16_t *type, uint16_t *len, uint32_t *seq, uint32_t *total)
{
	uint32_t avail = head - tail;             /* wrapping difference */
	uint32_t p;

	if (avail == 0U) return 0;
	if (avail < 8U || avail > g_r2l.size) return -1;

	p = tail & g_r2l.mask;
	*pos  = p;
	*len  = rd16(g_r2l.base + p + 0U);
	*type = rd16(g_r2l.base + p + 2U);
	*seq  = rd32(g_r2l.base + p + 4U);

	if (*type == TCIP_T_SKIP) *total = 8U + (uint32_t)*len;
	else                      *total = 8U + (((uint32_t)*len + 7U) & ~7U);

	if (*len > TCIP_MAX_MSG || *total > avail || (*total & 7U) != 0U) return -1;
	return 1;
}

/*
 * v10: the SERIAL line moved out.  r2l_drain() runs inside TC_CS_R2L, and a
 * 40-character log_str() there is 3.5 ms of UART spin with MEIE masked - the
 * very fault this revision exists to remove, hiding on an error path where it
 * would only ever be found by another silicon run.  The ring message (a few
 * hundred nanoseconds of stores) stays; the serial line is emitted by the main
 * loop after the critical section closes.
 */
static void r2l_resync(uint32_t head)
{
	H->ipc_r2l_resync = H->ipc_r2l_resync + 1U;
	g_r2l.d->tail = head;
	ipc_log_text("R2L framing error: tail resynced to head");
	g_resync_log = 1;
}

/*
 * Drain R2L to empty.  IPC_SPEC sec. 8: TIME_SYNC_REQ is answered FIRST, before
 * anything else is drained, so pass 1 is a read-only walk that answers every
 * pending request; pass 2 is the ordinary drain, which then skips them.
 *
 * Callers must hold the MEIE mask (main loop) or be the doorbell ISR itself:
 * those two are the only R2L consumers and the only L2R_PRIO producers.
 */
static void r2l_drain(void)
{
	uint32_t head = g_r2l.d->head;
	uint32_t tail = g_r2l.d->tail;
	uint32_t pos, total, seq, guard;
	uint16_t type, len;
	int rc;

	if (head == tail) return;
	FENCE_RR();                                /* head read -> payload read */

	/* pass 1: TIME_SYNC_REQ, answered before anything else (sec. 8) */
	guard = 4096U;
	{
		uint32_t t = tail;
		while (guard-- > 0U) {
			rc = r2l_peek(t, head, &pos, &type, &len, &seq, &total);
			if (rc <= 0) break;
			if (type == TCIP_T_TIME_SYNC_REQ)
				ipc_answer_timesync(len >= 4U ? rd32(g_r2l.base + pos + 8U) : 0U);
			t += total;
		}
	}

	/* pass 2: the ordinary drain */
	guard = 4096U;
	while (guard-- > 0U) {
		rc = r2l_peek(tail, head, &pos, &type, &len, &seq, &total);
		if (rc == 0) break;
		if (rc < 0) { r2l_resync(head); return; }

		H->ipc_r2l_msgs = H->ipc_r2l_msgs + 1U;

		if (type == TCIP_T_SKIP) {
			H->ipc_r2l_skips = H->ipc_r2l_skips + 1U;
		} else if (type <= TCIP_T_CTRL_LAST) {
			switch (type) {
			case TCIP_T_NOP:
				break;                     /* keepalive from Linux */
			case TCIP_T_HELLO_ACK:
				H->ipc_hello_ack_seen = H->ipc_hello_ack_seen + 1U;
				H->flags |= TC_F_IPC_HELLO_ACK;
				break;
			case TCIP_T_TIME_SYNC_REQ:
				break;                     /* already answered in pass 1 */
			default:
				/* HELLO, LOG_TEXT, TIME_SYNC_RESP, STATS, FAULT from
				 * Linux: recognised, nothing for the payload to do. */
				break;
			}
		} else if (type >= TCIP_T_XLT_FIRST && type <= TCIP_T_XLT_LAST) {
			/* xelixir's ranges.  Concrete IDs are still to be published
			 * (spec sec. 10), so v4 skips by len and counts - never fatal. */
			H->ipc_r2l_xlt = H->ipc_r2l_xlt + 1U;
		} else {
			H->ipc_r2l_unknown = H->ipc_r2l_unknown + 1U;
		}

		tail += total;
		g_r2l.d->tail = tail;              /* publish as we go */
	}
	g_r2l.d->tail = tail;
}

/* --------------------------------------------------------------- doorbell - */

static void ipc_mailbox_init(void)
{
	/*
	 * Reset-then-enable on EXACTLY ONE half: dev1 M2R, the half we consume.
	 *
	 * INTEN layout, NuttX k230_ipi.h:53-70 (RESEARCH.md sec. B), superseding the
	 * inferred half of amendment 14 (see amendment 17):
	 *
	 *   bits 31..16  per-line enable mask, bit 16+L enables line L
	 *   bit  1       reset all line counters to zero
	 *   bit  0       device interrupt enable - the gate onto PLIC source 109+devn
	 *
	 * So TCIP_INTEN_RESET = 0x00010003 is "line 0 enabled, counters reset, device
	 * enabled" and TCIP_INTEN_STEADY = 0x00010001 is "line 0 enabled, device
	 * enabled, counting".  Byte-for-byte the same values v5 wrote - amendment
	 * 14's MEASURED half (bit 1 zeroes INTSTS while doorbells keep arriving)
	 * stands, and the two-write idiom v3 inherited from the vendor RT-Smart
	 * driver is still exactly right.  What was missing was never here: it was
	 * that v5 rang line 1, which bit 17 of this value does not enable.
	 *
	 *   dev 1 M2R - the half we CONSUME from.  This is the one that must be
	 *               enabled or every doorbell is dropped.  It lives on dev1, so
	 *               its PLIC source is 110 (= 109 + devn), enabled in context 0.
	 *
	 * AMENDMENT 19 IS WHY THAT LIST HAS ONE ENTRY.  v6 also wrote INTEN on the
	 * half it PRODUCED into (dev0 R2M 0x91104014), mirroring the vendor ends.
	 * That was wrong twice over: INTEN gates the interrupt output for the
	 * LISTENER, and dev0 R2M has no interrupt output at all (amendment 18).  Our
	 * outbound half is now dev2 M2R and LINUX writes its INTEN 0x91104050; the
	 * payload issues no store anywhere in device 0 or device 2 except the single
	 * `sw zero` to INTSET 0x91104054 in ipc_doorbell().
	 *
	 * None of the three halves we do not own (dev0 M2R, dev0 R2M, dev1 R2M) is
	 * written here or anywhere else in v7 - they are read-only stray probes.
	 */
	wr32(TCIP_D1_M2R_INTEN, TCIP_INTEN_RESET);
	wr32(TCIP_D1_M2R_INTEN, TCIP_INTEN_STEADY);
	H->ipc_ipi_send_val   = TCIP_IPI_VAL;
	H->ipc_intclr_enc     = g_intclr_enc;
	H->ipc_consume_inten  = TCIP_INTEN_STEADY;
	H->ipc_produce_inten  = 0U;                /* amendment 19: we write none */
	H->ipc_db_out_addr    = (uint32_t)TCIP_D2_M2R_INTSET;
	H->ipc_db_in_sts_addr = (uint32_t)TCIP_D1_M2R_INTSTS;
	H->ipc_db_in_clr_addr = (uint32_t)TCIP_D1_M2R_INTCLR;
	H->ipc_map_rev        = 15U;               /* amendment-18/19 dev2 M2R out */
	/* v8: self-describing, so a status dump never has to guess which
	 * thresholds this binary was built with (fix 2). */
	H->ipc_coal_watermark = TCIP_COAL_WATERMARK;
	H->ipc_coal_age_ms    = TCIP_COAL_AGE_MS;
}

/*
 * Drain one mailbox half (one INTSTS/INTCLR pair) and return how many
 * doorbells were consumed.
 *
 * INTCLR discipline, proven in the spike and restated in sec. 7: exactly one
 * INTCLR per interrupt (the registers are per-line 2-bit counters), NEVER
 * speculative - a clear without a matching set under-runs the counter and
 * lights INTERR - and then a full drain, level-style, so a lost doorbell only
 * ever delays and never deadlocks.  If a second INTSET lands mid-drain the
 * counter is 2, one INTCLR leaves it 1, the line stays asserted, the ISR
 * re-runs, finds the ring empty, clears again, converges.
 *
 * Two robustness properties beyond the spec text, both free:
 *
 *  - ALL 16 line counters are scanned, not just line 0.  It costs one loop and
 *    it means a peer that rings a different line is heard rather than wedging
 *    us with a permanently-asserted PLIC source.  Our own line is line 0, so in
 *    normal operation the pending counter is INTSTS bits [1:0] and every other
 *    pair reads zero.  (v5 rang line 1, whose counter is bits [3:2] - which is
 *    what the 0x08 / 0x0C readings were.)
 *
 *  - The INTCLR value encoding auto-detects, and as of v6 it STARTS CORRECT.
 *    Amendment 6 is settled in its final form: the value is the LINE NUMBER, so
 *    acking line 0 means storing 0x0, and g_intclr_enc starts at 0.  The
 *    auto-detect is kept purely as a belt: clear with the current encoding,
 *    re-read INTSTS, and ONLY if the counter provably did not move, flip the
 *    encoding once and clear again.  A clear that did nothing cannot under-run
 *    a counter, so this does not violate the never-speculative rule, and the
 *    encoding in use is reported in ipc_intclr_enc - expect 0 for the whole
 *    run; a flip to 1 would falsify the vendor sources and is worth shouting
 *    about.
 */
static uint32_t ipi_drain_half(uint64_t sts_a, uint64_t clr_a)
{
	uint32_t n = 0U, guard = 64U;

	while (guard-- > 0U) {
		uint32_t sts = rd32(sts_a);
		uint32_t line;

		if (sts == 0U) break;
		for (line = 0U; line < TCIP_IPI_LINES; line++)
			if ((sts >> (2U * line)) & 0x3U) break;
		if (line >= TCIP_IPI_LINES) break;
		H->ipc_rx_line_mask |= (1U << line);

		wr32(clr_a, g_intclr_enc ? (1U << line) : line);
		if (rd32(sts_a) == sts) {
			/* that write demonstrably did nothing: try the other encoding
			 * exactly once, then give up rather than spin or under-run. */
			g_intclr_enc ^= 1U;
			H->ipc_intclr_enc = g_intclr_enc;
			H->ipc_intclr_flips = H->ipc_intclr_flips + 1U;
			wr32(clr_a, g_intclr_enc ? (1U << line) : line);
			if (rd32(sts_a) == sts) break;
		}
		n++;
	}
	return n;
}

/*
 * Read-only probe of the THREE halves v7 does not own.  A Linux side still
 * built against the v4 map rings dev1 R2M; a spike-era tool rings dev0 M2R; a
 * v5/v6-era peer (including this payload's own predecessors, and
 * little_core.py's `ding`) rings dev0 R2M.  Any of them would leave us deaf,
 * so we look, count, and say so.
 *
 * NOT drained, deliberately: we own none of them, an INTCLR there could
 * under-run a counter the other side is using, and the whole point of
 * amendments 13/18/19 is to stop touching halves we do not own.  A stuck level
 * from one of them is handled by the unproductive-claim guard in
 * trap_handler().
 */
static void ipc_stray_probe(void)
{
	uint32_t sts;

	sts = rd32(TCIP_D1_R2M_INTSTS);
	if (sts != 0U) {
		H->ipc_stray_d1_r2m     = H->ipc_stray_d1_r2m + 1U;
		H->ipc_stray_d1_r2m_sts = sts;
	}
	sts = rd32(TCIP_D0_M2R_INTSTS);
	if (sts != 0U) {
		H->ipc_stray_d0_m2r     = H->ipc_stray_d0_m2r + 1U;
		H->ipc_stray_d0_m2r_sts = sts;
	}
	sts = rd32(TCIP_D0_R2M_INTSTS);
	if (sts != 0U) {
		H->ipc_stray_d0_r2m     = H->ipc_stray_d0_r2m + 1U;
		H->ipc_stray_d0_r2m_sts = sts;
	}
	/* v4's field, kept live as the total so an old reader still sees trouble */
	H->ipc_stray_dev0 = H->ipc_stray_d1_r2m + H->ipc_stray_d0_m2r +
	                    H->ipc_stray_d0_r2m;
}

/*
 * THE INBOUND PATH.  v8 splits it into an owner and a fallback (fix 1).
 *
 *   from_isr      = 1 when called from the machine-external handler for source
 *                   110.  Selects which of ipc_db_rx_isr / ipc_db_rx_poll the
 *                   drained doorbells land in, refreshes the ISR liveness
 *                   stamp that disarms the fallback, and is the only caller
 *                   allowed to own the ipc_isr_ns_* timings.
 *   drain_counter = 1 to touch INTSTS/INTCLR at all.  THE ISR ALWAYS PASSES 1;
 *                   the main loop passes poll_counter_armed(), which is 0 for
 *                   the whole of a healthy run.  This is the entire fix: with
 *                   a LEVEL source (amendment 20), a poll that drains the
 *                   counter between the gateway asserting and the ISR claiming
 *                   retracts the interrupt, and v7 did exactly that on every
 *                   one of its <= 1 ms iterations.
 *
 * Everything below the drain - the stray probe, the INTERR mirrors and the R2L
 * drain - runs on BOTH paths unconditionally.  None of it races: R2L is
 * head/tail flow control, not a counter, and draining it twice is a no-op.  It
 * is also what keeps the transport alive if the doorbell is lost entirely.
 *
 * TIME_SYNC_REQ is answered inside r2l_drain()'s pass 1, before anything else
 * is consumed (sec. 8: "first thing in the doorbell ISR").  With v8 that
 * sentence is finally true of the real ISR and not just of the poller.
 */
/*
 * v12: THE COUNTER DRAIN, AND NOTHING ELSE.
 *
 * The only code in the payload that writes dev1 M2R INTCLR, and with the ISR
 * gone it has exactly one caller: the main loop unconditional per-tick poll.
 * No critical section, no from_isr split - every doorbell this payload will
 * ever see is drained by the poll, so ipc_db_rx_poll == ipc_doorbell_rx and
 * ipc_db_rx_isr stays 0 for the life of the build.
 */
static void ipc_drain_counter(uint64_t t0)
{
	(void)t0;
	g_db_drained = ipi_drain_half(TCIP_D1_M2R_INTSTS, TCIP_D1_M2R_INTCLR);
	if (!g_db_drained) return;

	H->ipc_doorbell_rx = H->ipc_doorbell_rx + g_db_drained;
	H->ipc_db_rx_poll  = H->ipc_db_rx_poll + g_db_drained;
	g_r2l.d->doorbell_rcvd = H->ipc_doorbell_rx;
}

/*
 * v10: the diagnostic mirrors.  PURE READS of four MMIO words plus counters
 * nothing else writes, so this runs with MEIE ON on the main-loop path and
 * needs no critical section at all.  Splitting it out of the old monolithic
 * ipc_service() is half of what shrank the masked window.
 */
static void ipc_mirrors(void)
{
	ipc_stray_probe();

	/* Amendment 15: INTERR has NO write-clear (0x2 / 0xFFFFFFFF / 0x0 all do
	 * nothing, and the value survives an rmmod), so these are diagnostic-only
	 * mirrors and the "INTERR == 0" criterion is evaluable only from a clean
	 * boot.  The field NAMES are v1-era and frozen: mailbox_err_m2r is the half
	 * we CONSUME (dev1 M2R 0x91104038) and mailbox_err_r2m is now the half we
	 * PRODUCE into (dev2 M2R 0x91104060), which is an M2R half despite the
	 * field's name.  Amendment 15's per-line note stands: INTERR bit 16+n is
	 * line n's error, and none of it is write-clearable. */
	H->mailbox_err_m2r = rd32(TCIP_D1_M2R_INTERR);
	H->mailbox_err_r2m = rd32(TCIP_D2_M2R_INTERR);
}

/* --------------------------------------------------- inbound, and no PLIC - */
/*
 * v12 (TCRNG009).  EVERYTHING BETWEEN HERE AND THE TRAP HANDLER USED TO BE
 * THE INBOUND INTERRUPT PATH, AND IT IS ALL GONE:
 *
 *   ipc_service_isr()      the machine-external service routine
 *   poll_counter_armed()   the 250 ms arm/stall gate that decided whether
 *                          the main loop was allowed to touch the counter
 *   isr_alive_stamp()      the ISR liveness timestamps
 *   plic_set_src()         enable-bit RMW
 *   plic_csr_base_init()   the CSR-0xfc1 dual-base probe (v11 instrument 1)
 *   plic_init()            priority / threshold / enable writes for 109..112
 *   plic_probe_pre_drain() the golden probe (v9/v10)
 *   plic_baseline_tick()   the 1 Hz sticky pending capture (v11 instrument 2)
 *   plic_win_open/close()  the 500 ms claim-identification window (v11 (3))
 *
 * The reason is the v11 run of 2026-08-24 and it is final.  Over 255 sources
 * with 220 priorities raised and the whole enable array set to all-ones, the
 * little core took ZERO claims; bit 14 of the pending word was never observed
 * set in 5096 samples while Linux, reading the SAME physical word, saw
 * 0x00044000 and trapped on hwirq 110/111/112; and the dual-base probe found
 * mismatch = 0, so there is no second PLIC instance to look in.  Mailbox M2R
 * interrupt outputs route ONLY to the big-core PLIC plane.  R2M halves route
 * nowhere at all.
 *
 * The little core therefore CANNOT receive a mailbox interrupt on this
 * silicon, and inbound is poll-as-transport by design.  The poll lives in the
 * main loop, runs unconditionally once per ~1 ms tick, and is the only caller
 * of ipc_drain_counter().  See IPC_SPEC.md amendment 22 and README 10.16.
 */

uint64_t trap_handler(uint64_t mcause, uint64_t mepc, uint64_t mtval)
{
	if ((int64_t)mcause < 0) {
		if ((mcause & 0xffUL) == 7UL) {          /* machine timer, CLINT MTIP */
			clint_tick_isr();
			return mepc;
		}
		/*
		 * v12: mcause 11 (machine external) IS NOT HANDLED, because it
		 * cannot be raised: mie.MEIE is never set, and even with it set
		 * v11 demonstrated that no mailbox source can reach this hart's
		 * PLIC context (IPC_SPEC amendment 22).  Any other asynchronous
		 * cause falls through to the `return mepc` below and is ignored,
		 * which is what v3..v11 did with them too.
		 */
		return mepc;
	}

	/* Synchronous exception.  IPC_SPEC sec. 9: record, report, park.  v3 used
	 * to step over the faulting instruction; a transport payload must not
	 * limp on with unknown state - silence is the worst diagnostic, but so is
	 * plausible-looking garbage. */
	H->trap_count = H->trap_count + 1;
	H->trap_mcause = mcause;
	H->trap_mepc = mepc;
	H->trap_mtval = mtval;

	if (!g_in_fault) {
		struct sb b;
		g_in_fault = 1;
		ipc_emit_fault(mcause, mepc, mtval);
		b.len = 0;
		sb_s(&b, "TRAP mcause="); sb_x(&b, mcause, 16);
		sb_s(&b, " mepc=");       sb_x(&b, mepc, 16);
		sb_s(&b, " mtval=");      sb_x(&b, mtval, 16);
		sb_s(&b, " -- PARKED");
		sb_emit(&b);
	}
	shm_publish();
	csr_write(mie, 0);
	for (;;) __asm__ volatile ("wfi");
}

/* ------------------------------------------------------------------- init - */

static void header_init(void)
{
	uint32_t boots = 1;
	if (H->magic == TC_MAGIC && H->version >= 1U && H->version <= TC_VERSION_RING)
		boots = H->spike_boot_count + 1;

	memset((void *)(uintptr_t)H, 0, sizeof(*H));
	memset((void *)(uintptr_t)RING, 0, TC_RING_SIZE);

	H->version = TC_VERSION_RING;
	H->spike_boot_count = boots;
	H->ring_size = TC_RING_SIZE;
	H->ring_offset = TC_RING_OFFSET;
	H->spike_version = TC_VERSION_RING;
	H->build_id = 0x393030474E524354ULL;   /* ASCII "TCRNG009" */
	H->flags = TC_F_DCACHE_OFF;
	H->ipc_base = TCIP_BASE;
	H->ipc_version = TCIP_VERSION;
	H->magic = TC_MAGIC;                       /* published last */
	g_ring_head = 0;
	shm_publish();
}

/*
 * IPC_SPEC sec. 9, the ownership handshake, in this order and no other:
 *   1. zero all six indices (the whole header page, which contains them)
 *   2. write the ring descriptors
 *   3. magic / version / feature bits
 *   4. bump little_boot_count
 *   5. set flags.bit0     <- the publication barrier for everything above
 *   6. fence w,w
 *   7. HELLO + doorbell
 * At little-core boot the payload is the only thing running, so this is
 * deterministic rather than racy, and after a restart every index is 0 - the
 * only state both sides can agree on with no handshake at all.
 */
static void ipc_init(void)
{
	uint32_t boots = 1U;
	uint64_t feat;
	uint32_t i;

	if (W->magic == TCIP_MAGIC && W->version == TCIP_VERSION)
		boots = W->little_boot_count + 1U;

	/* 1. everything, indices included, back to zero */
	for (i = 0; i < TCIP_HDR_SIZE; i += 4U)
		wr32(TCIP_BASE + i, 0);

	/* 2. descriptors */
	ring_bind(&g_r2l,  TCIP_R2L_DESC_OFF,  TCIP_R2L_OFF,  TCIP_R2L_SIZE);
	ring_bind(&g_prio, TCIP_PRIO_DESC_OFF, TCIP_PRIO_OFF, TCIP_PRIO_SIZE);
	ring_bind(&g_bulk, TCIP_BULK_DESC_OFF, TCIP_BULK_OFF, TCIP_BULK_SIZE);
	g_r2l.d->buf_off  = TCIP_R2L_OFF;   g_r2l.d->size  = TCIP_R2L_SIZE;
	g_prio.d->buf_off = TCIP_PRIO_OFF;  g_prio.d->size = TCIP_PRIO_SIZE;
	g_bulk.d->buf_off = TCIP_BULK_OFF;  g_bulk.d->size = TCIP_BULK_SIZE;

	W->r2l_desc_off      = TCIP_R2L_DESC_OFF;
	W->l2r_prio_desc_off = TCIP_PRIO_DESC_OFF;
	W->l2r_bulk_desc_off = TCIP_BULK_DESC_OFF;

	/* We are the consumer of R2L; declare ourselves draining until we block. */
	g_r2l.d->consumer_state = 0U;

	/* v10 fix 3: the coalescer's RUNG BASELINE starts at the BULK head as
	 * bound, so "unrung" is a wrapping head difference from the first block
	 * onwards and no publish is ever accounted against a baseline of zero
	 * that the ring happens to have wrapped past. */
	g_coal_rung_head = g_bulk.d->head;
	g_coal_blocks    = 0U;
	g_coal_t0        = mtime();
	g_coal_last_ring = g_coal_t0;

	/* 3. magic / version / features / max_msg */
	feat = TCIP_FEAT_TIMESYNC | TCIP_FEAT_LOG_TEXT | TCIP_FEAT_BLOCK_FRAMING |
	       TCIP_FEAT_SYNTH_TELEMETRY | TCIP_FEAT_FAULT_REPORT |
	       TCIP_FEAT_HEARTBEAT | TCIP_FEAT_KEEPALIVE |
	       TCIP_FEAT_DOORBELL_DEV1;
	W->little_feature_lo = (uint32_t)feat;
	W->little_feature_hi = (uint32_t)(feat >> 32);
	W->max_msg = TCIP_MAX_MSG;
	W->version = (uint16_t)TCIP_VERSION;
	W->magic   = TCIP_MAGIC;

	/* 4. boot count */
	W->little_boot_count = boots;
	H->ipc_boot_count = boots;

	/* 5. + 6. publication barrier */
	FENCE_WW();
	W->flags = (uint16_t)TCIP_FLAG_LITTLE_UP;
	FENCE_WW();

	H->flags |= TC_F_IPC_UP;
	H->ipc_flags = W->flags;

	/* 7. HELLO + doorbell (prio_send always rings). */
	ipc_send_hello();
}

/* ------------------------------------------------------------------- main - */

void spike_main(void)
{
	struct sb b;
	uint64_t boot_mtime, next_hb, next_ka, next_beat;
	uint32_t last_prio_sent;

	boot_mtime = mtime();

	header_init();
	H->mtime_at_boot_lo = (uint32_t)boot_mtime;
	H->mtime_at_boot_hi = (uint32_t)(boot_mtime >> 32);
	H->mhartid  = csr_read(mhartid);
	H->misa     = csr_read(misa);
	H->mxstatus = csr_read(0x7c0);
	H->mhcr     = csr_read(0x7c1);
	g_boot_mtime = boot_mtime;

	uart2_init();

	b.len = 0;
	sb_s(&b, "\r\n=== TC K230 little-core payload tc_ring (TCRNG009), boot #");
	sb_u(&b, H->spike_boot_count);
	sb_s(&b, " ===");
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "boot mtime="); sb_x(&b, boot_mtime, 16);
	sb_s(&b, " (");          sb_u(&b, (uint64_t)(ticks_to_ns(boot_mtime) / 1000000000ULL));
	sb_s(&b, " s of CLINT uptime) mhartid="); sb_u(&b, H->mhartid);
	sb_s(&b, " mhcr=");      sb_x(&b, H->mhcr, 8);
	sb_emit(&b);

	/* (A) the tick first, so the jitter series covers everything below it. */
	clint_tick_init();
	b.len = 0;
	sb_s(&b, "clint tick: mtimecmp="); sb_x(&b, H->clint_mtimecmp_addr, 16);
	sb_s(&b, " period=");              sb_u(&b, H->clint_period_ticks);
	sb_s(&b, " ticks broken_ld=");     sb_u(&b, H->clint_mtimecmp_ld64_broken);
	sb_emit(&b);

	/*
	 * (B) the transport.  ORDER MATTERS: the rings must be bound and published
	 * before anything can consume them.  v12 never sets mie.MEIE - there is no
	 * external interrupt to enable - so the only interrupt live in this payload
	 * is the CLINT MTIP tick, which is armed above in clint_tick_init().
	 */
	ipc_mailbox_init();
	ipc_init();
	csr_set(mstatus, MSTATUS_MIE);

	b.len = 0;
	sb_s(&b, "ipc: base=");     sb_x(&b, TCIP_BASE, 8);
	sb_s(&b, " ver=");          sb_u(&b, W->version);
	sb_s(&b, " boot=");         sb_u(&b, W->little_boot_count);
	sb_s(&b, " max_msg=");      sb_u(&b, W->max_msg);
	sb_s(&b, " feat=");         sb_x(&b, ((uint64_t)W->little_feature_hi << 32) |
	                                      W->little_feature_lo, 16);
	sb_emit(&b);
	b.len = 0;
	sb_s(&b, "ipc: map rev 15  out dev2 M2R INTSET="); sb_x(&b, TCIP_D2_M2R_INTSET, 8);
	sb_s(&b, " (linux acks ");                         sb_x(&b, TCIP_D2_M2R_INTCLR, 8);
	sb_s(&b, ", owns inten ");                         sb_x(&b, TCIP_D2_M2R_INTEN, 8);
	sb_s(&b, ", plic 111)");
	sb_emit(&b);
	b.len = 0;
	sb_s(&b, "ipc: in dev1 M2R INTSET=");              sb_x(&b, TCIP_D1_M2R_INTSET, 8);
	sb_s(&b, " INTCLR=");                              sb_x(&b, TCIP_D1_M2R_INTCLR, 8);
	sb_s(&b, " INTSTS=");                              sb_x(&b, TCIP_D1_M2R_INTSTS, 8);
	sb_s(&b, "  line=");                               sb_u(&b, TCIP_IPI_LINE);
	sb_s(&b, " ringval=");                             sb_x(&b, TCIP_IPI_VAL, 1);
	sb_s(&b, " inten=");                               sb_x(&b, TCIP_INTEN_STEADY, 8);
	sb_s(&b, "  no plic srcs enabled: M2R routes to the big-core plane only");
	sb_emit(&b);
	b.len = 0;
	sb_s(&b, "ipc: halves watched read-only: dev1 R2M INTSTS=");
	sb_x(&b, TCIP_D1_R2M_INTSTS, 8);
	sb_s(&b, " dev0 M2R INTSTS=");
	sb_x(&b, TCIP_D0_M2R_INTSTS, 8);
	sb_s(&b, " dev0 R2M INTSTS=");
	sb_x(&b, TCIP_D0_R2M_INTSTS, 8);
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "ipc: inbound is POLL-AS-TRANSPORT by silicon (amendment 22): dev1 M2R INTSTS drained every ");
	sb_u(&b, CLINT_TICK_US / 1000U);
	sb_s(&b, " ms tick, unconditionally; no mailbox interrupt can reach this core, mie.MEIE stays clear");
	sb_emit(&b);
	b.len = 0;
	sb_s(&b, "ipc: L2R_BULK doorbell coalescing ON: watermark ");
	sb_u(&b, TCIP_COAL_WATERMARK);
	sb_s(&b, " B / age ");
	sb_u(&b, TCIP_COAL_AGE_MS);
	sb_s(&b, " ms (");
	sb_u(&b, COAL_AGE_TICKS);
	sb_s(&b, " ticks), wake rule armed after ");
	sb_u(&b, TCIP_COAL_WAKE_IDLE_MS);
	sb_s(&b, " ms idle; L2R_PRIO still rings every message");
	sb_emit(&b);

	g_tel_on = 1;
	ipc_log_text("tc_ring TCRNG009 up: 4ch/1kSps synthetic stream on L2R_BULK");

	H->flags |= TC_F_RUNNING;
	shm_publish();

	next_hb   = mtime() + MTIME_HZ;                 /* 1 Hz debug log */
	next_beat = mtime() + MTIME_HZ / 100ULL;        /* 100 Hz heartbeat */
	next_ka   = mtime() + MTIME_HZ / 10ULL;         /* 100 ms keepalive */
	last_prio_sent = H->ipc_prio_sent;

	for (;;) {
		uint64_t now = mtime();

		/*
		 * v12 (TCRNG009).  THE LOOP IS SINGLE-THREADED AND UNMASKED.
		 *
		 * v10 removed the blanket MEIE mask and left six named critical
		 * sections guarding the transport against the inbound doorbell
		 * ISR.  v11 proved that ISR can never fire on this core: mailbox
		 * M2R interrupt outputs route only to the big-core PLIC plane.
		 * With the ISR gone the six races go with it, so v12 has NO
		 * critical sections at all - mie.MEIE is never even set.
		 *
		 * MTIE is still on and still unmasked, exactly as in v3..v11: the
		 * tick ISR writes jitter counters and the telemetry staging buffer
		 * and touches no ring, no descriptor and no mailbox register.
		 */

		/* ---- INBOUND: THE UNCONDITIONAL PER-TICK POLL ------------------- *
		 *
		 * This is the whole of v12 inbound and it has no state.  Every
		 * pass of this loop - one per ~1 ms, because the MTIP tick wakes
		 * the wfi at the bottom - reads dev1 M2R INTSTS, issues one INTCLR
		 * per counted doorbell, and drains R2L.  No arming, no disarming,
		 * no 250 ms gate, no trap-count interlock: there is no ISR to race
		 * with, so there is nothing for the poll to steal.
		 *
		 * WORST-CASE INBOUND LATENCY is therefore one tick plus the
		 * processing of the pass: ~1 ms + a few tens of microseconds,
		 * <= ~1.5 ms end to end.  TIME_SYNC_RESP is answered inside
		 * r2l_drain() in the SAME tick the request is seen.  Linux inbound
		 * is unaffected and stays IRQ-driven on PLIC 111 (~50 us).
		 *
		 * plic_probe_sts_last is kept as the INTSTS mirror the 1 Hz line
		 * renders - the name is v9-era and frozen by the header layout;
		 * nothing about it is PLIC any more.
		 */
		if (g_r2l.d != (volatile struct tcip_desc *)0) {
			H->plic_probe_sts_last = rd32(TCIP_D1_M2R_INTSTS);
			H->plic_probe_samples  = H->plic_probe_samples + 1U;
			g_db_rx_mtime = now;
			g_db_drained  = 0U;
			ipc_drain_counter(now);
		}

		/* ---- MEIE ON: pure reads, nothing races them -------------------- */
		ipc_mirrors();

		/* ---- R2L consume + L2R_PRIO produce ---------------------------- *
		 * v12: single-threaded.  The doorbell ISR that used to be the other
		 * consumer of R2L and the other producer on PRIO does not exist on
		 * this silicon, so the ring operations need no mask at all.  The
		 * MTIP tick ISR touches neither: it writes jitter counters and the
		 * private telemetry staging buffer, and nothing else. */
		if (g_r2l.d != (volatile struct tcip_desc *)0)
			r2l_drain();
		if (g_resync_log) {
			g_resync_log = 0;
			log_str("ipc: R2L framing error, resynced\r\n");
		}

		/* ---- MEIE ON: block build, ring memcpy, coalescing sweep -------- *
		 * g_bulk has exactly one producer - this loop - and the ISR never
		 * touches it, so none of this needs a mask.  It is also the bulk of
		 * the iteration's work, which is the point. */
		tel_flush();
		bulk_coal_tick();                /* v10 fix 3: its own fresh clock */

		if ((int64_t)(now - next_beat) >= 0) {
			next_beat += MTIME_HZ / 100ULL;
			if ((int64_t)(now - next_beat) >= 0) next_beat = now + MTIME_HZ / 100ULL;
			W->little_heartbeat = W->little_heartbeat + 1U;
			H->ipc_heartbeat = W->little_heartbeat;
			H->heartbeat_count = H->heartbeat_count + 1;
			H->mtime_last = now;
			H->uptime_ns = ticks_to_ns(now - g_boot_mtime);
			if (!H->ipc_linux_up && (W->flags & TCIP_FLAG_LINUX_UP)) {
				H->ipc_linux_up = 1U;
				H->flags |= TC_F_IPC_LINUX_UP;
			}
			H->ipc_flags = W->flags;
		}

		/* Keepalive, sec. 7: 100 ms, only if PRIO has been idle, and it rings
		 * the doorbell unconditionally - that is the entire point of it. */
		if ((int64_t)(now - next_ka) >= 0) {
			next_ka += MTIME_HZ / 10ULL;
			if ((int64_t)(now - next_ka) >= 0) next_ka = now + MTIME_HZ / 10ULL;
			if (H->ipc_prio_sent == last_prio_sent) {
				uint32_t ka = H->ipc_keepalive_count + 1U;
				int ok;
				/* len must be > 0 (sec. 4), so the NOP carries its own
				 * counter - which also makes a stalled keepalive visible.
				 * v12: no mask.  PRIO has exactly one producer now that
				 * there is no doorbell ISR - this loop. */
				ok = prio_send(TCIP_T_NOP, &ka, 4U);
				if (ok) H->ipc_keepalive_count = ka;
			}
			last_prio_sent = H->ipc_prio_sent;
		}

		if ((int64_t)(now - next_hb) >= 0) {
			next_hb += MTIME_HZ;
			if ((int64_t)(now - next_hb) >= 0) next_hb = now + MTIME_HZ;

			if (!g_stats_reset_done) {
				g_stats_reset_done = 1;
				clint_stats_reset();
			}
			g_sample_csrs = 1;   /* v9: taken below, outside the MEIE mask */

			/*
			 * v10: THIS BLOCK IS THE 29 MILLISECONDS, and it now runs with
			 * MEIE ON.  Four sb_emit() calls, each spinning on UART2's THRE
			 * bit at ~87 us per character.  Nothing here touches R2L or
			 * L2R_PRIO, so nothing here ever needed a mask; log_raw() takes
			 * a microsecond-scale TC_CS_LOGRING window around the ASCII ring
			 * stores alone and leaves the TX loop interruptible.
			 */

			b.len = 0;
			sb_s(&b, "alive n=");     sb_u(&b, H->heartbeat_count / 100U);
			sb_s(&b, " hb=");         sb_u(&b, W->little_heartbeat);
			sb_s(&b, " tick=");       sb_u(&b, H->clint_tick_count);
			sb_s(&b, " jit_ns min="); sb_u(&b, H->clint_jitter_min_ns);
			sb_s(&b, " max=");        sb_u(&b, H->clint_jitter_max_ns);
			sb_s(&b, " isr=");        sb_u(&b, H->clint_isr_ns_max);
			sb_emit(&b);

			b.len = 0;
			sb_s(&b, "  ipc prio=");  sb_u(&b, H->ipc_prio_sent);
			sb_s(&b, "/");            sb_u(&b, H->ipc_prio_dropped);
			sb_s(&b, " bulk=");       sb_u(&b, H->ipc_bulk_blocks);
			sb_s(&b, "/");            sb_u(&b, H->ipc_bulk_dropped);
			sb_s(&b, " r2l=");        sb_u(&b, H->ipc_r2l_msgs);
			sb_s(&b, " db rx=");      sb_u(&b, H->ipc_doorbell_rx);
			sb_s(&b, " (isr ");       sb_u(&b, H->ipc_db_rx_isr);
			sb_s(&b, "/poll ");       sb_u(&b, H->ipc_db_rx_poll);
			sb_s(&b, ") tx=");        sb_u(&b, H->ipc_doorbell_tx);
			sb_s(&b, " (prio ");      sb_u(&b, H->ipc_db_prio_sent);
			sb_s(&b, "/bulk ");       sb_u(&b, H->ipc_db_bulk_sent);
			sb_s(&b, " saved ");      sb_u(&b, H->ipc_db_coalesced);
			sb_s(&b, ")");
			sb_s(&b, " stray0=");     sb_u(&b, H->ipc_stray_dev0);
			sb_s(&b, " ts=");         sb_u(&b, H->ipc_timesync_count);
			sb_s(&b, " ka=");         sb_u(&b, H->ipc_keepalive_count);
			sb_s(&b, " linux=");      sb_u(&b, H->ipc_linux_up);
			sb_emit(&b);

			/*
			 * v12: the inbound line.  There is no chain to render any
			 * more - the doorbell is polled, once per tick, by design
			 * (IPC_SPEC amendment 22) - so this reports the poll and the
			 * CSR state that proves no external interrupt is armed.
			 * mie is expected to read 0x80 (MTIE only, MEIE clear) and
			 * meie_off_us / ext_trap are expected to stay 0 forever.
			 */
			b.len = 0;
			sb_s(&b, "  inbound POLL n=");  sb_u(&b, H->ipc_db_rx_poll);
			sb_s(&b, " sts=");             sb_x(&b, H->plic_probe_sts_last, 8);
			sb_s(&b, " mie=");             sb_x(&b, H->csr_mie_steady, 4);
			sb_s(&b, " mst=");             sb_x(&b, H->csr_mstatus_steady, 4);
			sb_s(&b, " ext_trap=");        sb_u(&b, H->plic_ext_trap_count);
			sb_s(&b, " meie_off_us=");     sb_u(&b, H->meie_off_us_max);
			sb_s(&b, " isr=");             sb_u(&b, H->ipc_db_rx_isr);
			sb_emit(&b);

			b.len = 0;
			sb_s(&b, "  coal pub=");       sb_u(&b, H->ipc_coal_publishes);
			sb_s(&b, " rung=");            sb_u(&b, H->ipc_db_bulk_sent);
			sb_s(&b, " (wake ");           sb_u(&b, H->ipc_coal_rings_wake);
			sb_s(&b, "/wm ");              sb_u(&b, H->ipc_coal_rings_wm);
			sb_s(&b, "/age ");             sb_u(&b, H->ipc_coal_rings_age);
			sb_s(&b, ", tick ");           sb_u(&b, H->ipc_coal_rings_tick);
			sb_s(&b, ") saved=");          sb_u(&b, H->ipc_db_coalesced);
			sb_s(&b, " unrung=");          sb_u(&b, H->ipc_coal_blocks_unrung);
			sb_s(&b, "blk/");              sb_u(&b, H->ipc_coal_unrung);
			sb_s(&b, "B max=");            sb_u(&b, H->ipc_coal_max_blocks);
			sb_s(&b, "blk");
			sb_emit(&b);
		}

		/*
		 * Consumer idle-flag handshake, IPC_SPEC sec. 7, verbatim:
		 *   drain until head == tail; publish tail
		 *   consumer_state = 1; fence rw,rw
		 *   re-read head; if head != tail { consumer_state = 0; goto drain }
		 *   block
		 * Our "block" is wfi, which the 1 ms MTIP wakes anyway - so a lost
		 * doorbell costs at most a millisecond even before the keepalive.
		 */
		{
			int busy;
			g_r2l.d->consumer_state = 1U;
			FENCE_RWRW();
			busy = (g_r2l.d->head != g_r2l.d->tail);
			if (busy) g_r2l.d->consumer_state = 0U;
			if (busy) continue;
		}
		/*
		 * v9 item (a), link 5.  v10 has no blanket mask, so mie reads what the
		 * field name says almost everywhere - but keep the sample HERE, at the
		 * one point that is guaranteed outside every critical section, so the
		 * field keeps meaning exactly what it meant in the v9 capture and the
		 * two runs stay comparable.
		 */
		if (g_sample_csrs) {
			g_sample_csrs = 0;
			H->csr_mie_steady     = csr_read(mie);
			H->csr_mstatus_steady = csr_read(mstatus);
		}
		__asm__ volatile ("wfi");
		g_r2l.d->consumer_state = 0U;
	}
}

/* ====================================================================== *
 *  Compile-time layout guards.  Every number here is quoted from
 *  IPC_SPEC.md; if one of these fires, the two sides have diverged.
 * ====================================================================== */

#define AT_HDR(f, o) \
	_Static_assert(__builtin_offsetof(struct tcip_hdr, f) == (o), "tcip_hdr." #f)
#define AT_DESC(f, o) \
	_Static_assert(__builtin_offsetof(struct tcip_desc, f) == (o), "tcip_desc." #f)

/* spec sec. 2 */
AT_HDR(magic,               0x00);
AT_HDR(version,             0x04);
AT_HDR(flags,               0x06);
AT_HDR(little_boot_count,   0x08);
AT_HDR(linux_session_count, 0x0C);
AT_HDR(little_feature_lo,   0x10);
AT_HDR(little_feature_hi,   0x14);
AT_HDR(linux_feature_lo,    0x18);
AT_HDR(linux_feature_hi,    0x1C);
AT_HDR(max_msg,             0x20);
AT_HDR(little_heartbeat,    0x24);
AT_HDR(r2l_desc_off,        0x28);      /* amendment 4 */
AT_HDR(l2r_prio_desc_off,   0x2C);
AT_HDR(l2r_bulk_desc_off,   0x30);
AT_HDR(trap_count,          0x34);
AT_HDR(mcause_lo,           0x38);
AT_HDR(mcause_hi,           0x3C);
AT_HDR(mepc_lo,             0x40);
AT_HDR(mepc_hi,             0x44);
AT_HDR(mtval_lo,            0x48);
AT_HDR(mtval_hi,            0x4C);
_Static_assert(sizeof(struct tcip_hdr) == TCIP_R2L_DESC_OFF,
               "tcip_hdr must run right up to the first descriptor");

/* spec sec. 3 */
AT_DESC(buf_off,        0x00);
AT_DESC(size,           0x04);
AT_DESC(head,           0x08);
AT_DESC(tail,           0x0C);
AT_DESC(dropped_msgs,   0x10);
AT_DESC(doorbell_sent,  0x14);
AT_DESC(doorbell_rcvd,  0x18);
AT_DESC(consumer_state, 0x1C);
AT_DESC(dropped_bytes,  0x20);
_Static_assert(sizeof(struct tcip_desc) == 0x40, "descriptor stride is 0x40");
_Static_assert(TCIP_PRIO_DESC_OFF - TCIP_R2L_DESC_OFF == 0x40, "descriptor spacing");
_Static_assert(TCIP_BULK_DESC_OFF - TCIP_PRIO_DESC_OFF == 0x40, "descriptor spacing");
_Static_assert(TCIP_BULK_DESC_OFF + 0x40 <= TCIP_HDR_SIZE,
               "descriptors must fit in the 4 KiB header page");

/* spec sec. 4 / sec. 5 */
_Static_assert(sizeof(struct tcip_msg_hdr) == 8, "message header is 8 bytes");
_Static_assert(sizeof(struct tcip_block_hdr) == 24, "block header is 24 bytes");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, t0_lo) == 0, "block t0_lo");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, t0_hi) == 4, "block t0_hi");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, period_ticks) == 8, "block period");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, n_samples) == 12, "block n_samples");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, n_ch) == 16, "block n_ch");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, fmt) == 17, "block fmt");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, ch_map) == 18, "block ch_map");
_Static_assert(__builtin_offsetof(struct tcip_block_hdr, seq_block) == 20, "block seq_block");

/* spec sec. 8 */
_Static_assert(sizeof(struct tcip_hello) == 92, "HELLO payload is 92 bytes");
_Static_assert(__builtin_offsetof(struct tcip_hello, build_tag) == 60, "HELLO build_tag");
_Static_assert(sizeof(struct tcip_tsync_req) == 12, "TIME_SYNC_REQ is 12 bytes");
_Static_assert(sizeof(struct tcip_tsync_rsp) == 20, "TIME_SYNC_RESP is 20 bytes");
_Static_assert(sizeof(struct tcip_fault) == 36, "FAULT payload is 36 bytes");
_Static_assert(sizeof(struct tcip_block_hdr) + 4096U <= TCIP_MAX_MSG,
               "a 4 KiB block plus its header must fit in max_msg");

/* spec sec. 1 - ring geometry */
_Static_assert((TCIP_R2L_SIZE  & (TCIP_R2L_SIZE  - 1U)) == 0U, "R2L size is 2^n");
_Static_assert((TCIP_PRIO_SIZE & (TCIP_PRIO_SIZE - 1U)) == 0U, "PRIO size is 2^n");
_Static_assert((TCIP_BULK_SIZE & (TCIP_BULK_SIZE - 1U)) == 0U, "BULK size is 2^n");
_Static_assert(TCIP_R2L_OFF  == 0x00010000U && TCIP_R2L_SIZE  == 0x00010000U, "R2L @+64K/64K");
_Static_assert(TCIP_PRIO_OFF == 0x00020000U && TCIP_PRIO_SIZE == 0x00010000U, "PRIO @+128K/64K");
_Static_assert(TCIP_BULK_OFF == 0x00040000U && TCIP_BULK_SIZE == 0x00400000U, "BULK @+256K/4M");
_Static_assert(TCIP_BASE + TCIP_BULK_OFF + TCIP_BULK_SIZE <= 0x7F440000UL,
               "the rings must stay clear of the reserved region at 0x7F440000");
_Static_assert(TCIP_BASE + TCIP_BULK_OFF + TCIP_BULK_SIZE <= TC_SHM_BASE,
               "the rings must not reach the spike debug window");
_Static_assert(TCIP_MAX_MSG == 16384U, "max_msg is 16 KiB");
_Static_assert(TCIP_MAGIC == 0x54434950U, "magic is \"TCIP\"");

/* spec sec. 7 as rewritten by amendments 18 + 19 - every address, as a literal */
_Static_assert(TCIP_D2_M2R_INTSET == 0x91104054UL, "our outgoing INTSET (little -> Linux)");
_Static_assert(TCIP_D2_M2R_INTCLR == 0x91104058UL, "Linux acks our doorbell here");
_Static_assert(TCIP_D2_M2R_INTSTS == 0x9110405CUL, "Linux reads our count here");
_Static_assert(TCIP_D2_M2R_INTERR == 0x91104060UL, "our outgoing INTERR mirror, read-only");
_Static_assert(TCIP_D2_M2R_INTEN  == 0x91104050UL,
               "LINUX's register (amendment 19): the payload must never store here");
_Static_assert(TCIP_D1_M2R_INTSET == 0x9110402CUL, "Linux rings us here");
_Static_assert(TCIP_D1_M2R_INTCLR == 0x91104030UL, "we ack here");
_Static_assert(TCIP_D1_M2R_INTSTS == 0x91104034UL, "we poll here");
_Static_assert(TCIP_D1_M2R_INTEN  == 0x91104028UL, "consume-half INTEN, ours to write");
/* the three halves we do not own: read-only probes, never written */
_Static_assert(TCIP_D1_R2M_INTSTS == 0x91104048UL, "v4's incoming half, now a probe");
_Static_assert(TCIP_D0_M2R_INTSTS == 0x9110400CUL, "v3/v4's outgoing half, now a probe");
_Static_assert(TCIP_D0_R2M_INTSTS == 0x91104020UL, "v5/v6's outgoing half, now a probe");
_Static_assert(TCIP_D0_R2M_INTSET == 0x91104018UL, "v5/v6 rang here; v7 never writes it");
/* PLIC: ours is 110, Linux's is 111 and must stay out of our context */
_Static_assert(TCIP_IPI_SRC_IN    == 110U, "dev1 M2R -> 109 + 1");
_Static_assert(TCIP_IPI_SRC_LINUX == 111U, "dev2 M2R -> 109 + 2, Linux's to claim");
_Static_assert(TCIP_IPI_SRC_LINUX > TCIP_IPI_SRC_FIRST &&
               TCIP_IPI_SRC_LINUX < TCIP_IPI_SRC_LAST,
               "the skipped source must lie inside the enable loop's range");
_Static_assert(TCIP_IPI_LINE == 0U, "we ring line 0, the line INTEN enables");
_Static_assert(TCIP_IPI_VAL == 0x0U,
               "INTSET/INTCLR take a LINE NUMBER: line 0 is value 0x0 (amendment 6/16)");
_Static_assert(TCIP_INTEN_STEADY == 0x00010001U,
               "line-0 enable (bit 16) | device interrupt enable (bit 0)");
_Static_assert(TCIP_INTEN_RESET  == 0x00010003U,
               "the steady value plus bit 1, the counter reset (amendment 14)");

/* the debug window is unchanged and still exactly 4 KiB */
_Static_assert(sizeof(struct tc_hdr) == 0x1000, "tc_hdr must be exactly 4 KiB");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_version) == 0x330, "v4 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_plic_src_count) == 0x380, "v4 plic counts");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_db_rx_plic) == 0x3BC, "v4 plic mirror");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_intclr_flips) == 0x3CC, "v4 block end");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_stray_d1_r2m) == 0x3D0, "v5 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_plic_unproductive) == 0x3E0, "v5 plic guard");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_map_rev) == 0x3FC, "v5 block end");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_stray_d0_r2m) == 0x400, "v6 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_stray_d0_r2m_sts) == 0x404, "v6 block end");
/* v9 (TCRNG006): the v7 block ends at 0x440 and the v8 PLIC-chain block
 * starts there.  Append-only, so every offset above is untouched. */
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_db_rx_isr) == 0x408, "v7 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_coal_unrung) == 0x43C, "v7 block end");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_prio_110_before) == 0x440, "v8 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_prio_110) == 0x444, "v8 prio readback");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_ctx0_threshold) == 0x44C, "v8 threshold");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_enable_word_110) == 0x450, "v8 enable word");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pending_word_110) == 0x454, "v8 pending word");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_ext_trap_count) == 0x464, "v8 mcause-11 tally");
_Static_assert(__builtin_offsetof(struct tc_hdr, csr_mie_steady) == 0x470, "v8 csr block");
_Static_assert(__builtin_offsetof(struct tc_hdr, csr_mtvec) == 0x480, "v8 mtvec");
_Static_assert(__builtin_offsetof(struct tc_hdr, meie_off_us_max) == 0x498, "v8 meie window");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_coal_rings_tick) == 0x4A0, "v8 item (c)");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_coal_publishes) == 0x4A4, "v8 block end");
/* v10 (TCRNG007): the v9 block starts at 0x4A8.  Append-only, so every offset
 * above is untouched and a v9 parser still decodes everything it knew. */
_Static_assert(__builtin_offsetof(struct tc_hdr, meie_off_us_site) == 0x4A8, "v9 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, meie_cs_count) == 0x4AC, "v9 cs count");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pending_word_or) == 0x4B0, "v9 sticky OR");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_probe_sts_last) == 0x4B4, "v9 probe sts");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_probe_cell) == 0x4B8, "v9 probe cells");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_probe_samples) == 0x4C8, "v9 probe samples");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_isr_first_ns_lo) == 0x4CC, "v9 isr first");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_isr_alive_ns_lo) == 0x4D4, "v9 isr alive");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_poll_yield) == 0x4DC, "v9 poll yield");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_coal_blocks_unrung) == 0x4E0, "v9 blocks");
_Static_assert(__builtin_offsetof(struct tc_hdr, ipc_coal_max_blocks) == 0x4E4, "v9 block end");
_Static_assert(TC_VERSION_RING == 11U, "little_core.py expects version 11");

/* v11 (TCRNG008): the v10 block starts at 0x4E8.  Append-only, so every offset
 * above is untouched and a v10 parser still decodes everything it knew. */
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pend_csr_base) == 0x4E8, "v10 block base");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pend_lit_base) == 0x4EC, "v10 dual literal");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_dual_samples) == 0x4F0, "v10 dual n");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_dual_mismatch) == 0x4F4, "v10 dual mismatch");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_dual_or_csr) == 0x4F8, "v10 dual OR csr");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_dual_or_lit) == 0x4FC, "v10 dual OR lit");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_csr_base_raw) == 0x500, "v10 csr raw");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_csr_base_trapped) == 0x508, "v10 csr trapped");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_csr_base_differs) == 0x50C, "v10 csr differs");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pending_or) == 0x510, "v10 sticky array");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pending_base_or) == 0x530, "v10 baseline array");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pending_or_samples) == 0x550, "v10 sticky n");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_pending_base_samples) == 0x554, "v10 baseline n");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_state) == 0x558, "v10 window state");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_ring) == 0x570, "v10 claim ring");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_ring_n) == 0x5B0, "v10 claim ring n");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_en_before) == 0x5C0, "v10 enable journal");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_en_after) == 0x5E0, "v10 enable readback");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_new_src) == 0x608, "v10 NEW SOURCE");
_Static_assert(__builtin_offsetof(struct tc_hdr, plic_win_db_stalled) == 0x60C, "v10 block end");

/*
 * v12 (TCRNG009), THE CLOSURE BUILD: THERE ARE NO PLIC ADDRESSES LEFT.
 *
 * v9/v10/v11 pinned the PLIC words they touched here so the disassembly
 * audit had literals to diff against.  v12 touches none, so the audit bar
 * inverts: the acceptance criterion is that NO address in 0x0F0000xxx or
 * 0x0F0200xxx appears in tc_ring.dis at all, and the only 0x0F04xxxxx
 * addresses are the CLINT mtime / mtimecmp words the 1 ms MTIP tick needs.
 * There is nothing left to _Static_assert about: an assert would have to
 * name a constant, and naming it would put it back in the binary.
 *
 * The 0x91104xxx bar is UNCHANGED and still the peer contract: stores at
 * 0x91104028 (INTEN x2), 0x91104030 (ack) and 0x91104054 (the outbound
 * doorbell, a bare `sw zero`), loads at 0x91104034 / 0x91104038 / 0x91104048
 * / 0x9110400C / 0x91104020 / 0x91104060.  Nothing in device 0 or device 2
 * is written except that one INTSET.
 */

/* v9 item (b): the age bound the consuming team asked for, and the wake bound
 * that follows it.  If either moves, the expected block/wake arithmetic in
 * README 10.13.2 and little_core.py's selftest moves with it. */
_Static_assert(TCIP_COAL_AGE_MS == 75U, "v9 item (b): 10 -> 75 ms");
_Static_assert(TCIP_COAL_WAKE_IDLE_MS == 150U, "wake idle bound tracks the age bound");
_Static_assert(COAL_AGE_TICKS == 2025000ULL, "75 ms at 27 MHz");
_Static_assert(CLINT_PERIOD_TICKS == 27000ULL, "1 ms at 27 MHz is 27000 ticks");
_Static_assert(TCIP_TEL_MAX_SAMPLES == 512U, "4 KiB / (4 ch x u16)");
