/*
 * spike.c - K230 little-core (T-Head C908) bare-metal bring-up spike, v3.
 *
 * v3 (2026-08-23) does two things.
 *
 * (A) THE DELIVERABLE: a 1 ms periodic tick built on the CLINT mtimecmp /
 *     MTIP machine-timer interrupt.  It needs no peripheral clock, no PLIC and
 *     no reset line - just the 27 MHz mtime the v2 run already proved good -
 *     so real ISR jitter numbers exist whatever the DW APB timer does.
 *     mtimecmp for hart N is CLINT + 0x4000 + 8*N (CLINT_TIMER_CMP_OFF in
 *     k230_sdk src/little/linux/drivers/clocksource/timer-clint.c:29), i.e.
 *     0x0F04004000 for mhartid 0.  It is written as three 32-bit stores
 *     (hi = all ones, then lo, then the real hi) so the compare can never
 *     transiently be in the past, and because the 64-bit MMIO path to this
 *     block is known broken (v2 defect 1).  v3 also measures whether the
 *     64-bit *read* of mtimecmp is corrupt in the same way mtime's is.
 *
 * (B) The DW APB timer diagnosis.  v2 proved the clock GATES were already on
 *     (0x91100050 read 0x003FFFFE before we touched it) and the reset-block
 *     dump proved TIMER0 is NOT held in reset (0x91101020 = 0x000FF0FF; see
 *     the RST_* block below for the decode).  The actual defect is the PARENT
 *     MUX, and v2 set it the wrong way on purpose:
 *
 *       k230_sdk src/little/linux/arch/riscv/boot/dts/kendryte/
 *         clock_provider.dtsi:2195
 *           "1. timerx_pulse_in: external input, maxsize is 50MHz;"
 *       .../rt-smart/.../sysctl/sysctl_clock/sysctl_clk.c:1285
 *           comment on SYSCTL_CLK_TIMERX_PULSE_IN's parent: "pulse is an
 *           external input signal - how do we even define its parent clock?"
 *
 *     timerx_pulse_in is a PAD, not a PLL leg.  The DT models it as a
 *     fixed-clock at 50 MHz purely to give the mux a second parent
 *     (clock_provider.dtsi:2215-2220); on the CanMV-K230 nothing drives that
 *     pad, so a timer muxed onto it has no functional clock at all - exactly
 *     what we measured (CURRENT_VALUE stuck at 0xFFFFFFFF while the APB side
 *     answered fine, comp_version = 0x3231312A = ASCII "211*" = v2.11).  Bit
 *     0x91100050 was ALREADY 1 out of reset, so timer0 has never had a clock
 *     on this board, and v2's OR of bit 7 was a no-op in the wrong direction.
 *     v3 CLEARS bit 7, selecting timer0_clk_src = pll0_div16 /
 *     ((0x91100054 & 7) + 1), which is also the first thing the vendor
 *     RT-Smart driver does:
 *       k230_sdk .../interdrv/hwtimer/drv_timer.c:62
 *         sysctl_clk_set_leaf_parent(SYSCTL_CLK_TIMER_0_CLK,
 *                                    SYSCTL_CLK_TIMER_0_SRC);
 *
 *     v3 additionally: pulses SYSCTL_RESET_TIMER0 (and only that line), probes
 *     free-running mode before user-defined mode, and snapshots
 *     {CONTROL, LOAD_COUNT, CURRENT_VALUE} at eight points of the programming
 *     order into dwt_dbg[].
 *
 * v2 (2026-08-23) fixed the two defects found on the first silicon run
 * (BUILD_K230.md section 10):
 *
 * v2 (2026-08-23) fixes the two defects found on the first silicon run
 * (BUILD_K230.md section 10):
 *   1. CLINT mtime must be read as two 32-bit lw.  A 64-bit ld from
 *      0x0F0400BFF8 comes back with the LOW word mirrored into both halves
 *      (0x5F1D59785F1D5978 &c), which silently destroyed uptime_ns,
 *      cpu_hz_measured and the 1 Hz heartbeat pacing (it ran at ~150 Hz).
 *      mtime() now does the standard hi/lo/hi loop with 32-bit accesses, and
 *      the corruption is measured and reported (mtime_ld64_*).
 *   2. DW timer0 never counted: its clock gate is off and the block is absent
 *      from the Linux DT, so clk_ignore_unused could not save it.  v2 enables
 *      exactly the timer gate bits in the CMU at 0x91100000 by
 *      read-modify-write, records what it touched, and leaves every other bit
 *      of every other register alone.
 *
 * Answers RESEARCH.md open questions Q1 (mhartid), Q2 (PLIC context),
 * Q3 (timer PLIC source), Q7 (clock gating of UART2), Q11 (little-core clock),
 * Q12 (mailbox counter semantics), and produces a first ISR-jitter number.
 *
 * Runs in M-mode, MMU off, D-cache OFF (see start.S).  Everything it reports is
 * written to the shared window at 0x7FF00000 (struct tc_hdr + a 16 KiB ASCII
 * ring); UART2 output is a best-effort duplicate that dies silently if Linux
 * gated the UART clock.
 *
 * Memory touched, exhaustively:
 *   0x78000000 .. 0x78200000   own text/data/bss/stack
 *   0x7FF00000 .. 0x7FF05000   shared header + log ring
 *   0x91104000 .. 0x91104027   IPI device 0 registers ONLY (no hardlocks)
 *   0x91105800 .. 0x91105813   DW timer channel 0 + 0x911058a0..0x911058ab globals
 *   0x91402000 .. 0x9140201F   UART2 (DW 8250)
 *   0x0F00000000 .. PLIC       priority / enable / threshold / claim
 *   0x0F0400BFF8               CLINT mtime
 *   0x91100050                 CMU sysctl_clken_cfg - THREE BITS ONLY,
 *                              read-modify-write: SET 3 (timer pclk gate),
 *                              CLEAR 7 (timer0 parent mux), SET 13 (timer0
 *                              function-clock gate).  See
 *                              cmu_program_timer_clocks().
 *   0x91100054                 timer_clk_cfg - READ ONLY, never written; we
 *                              only decode the divider Linux left there.
 *   0x91101020                 v3 ONLY: SYSCTL_RESET_TIMER0, bit 0, pulsed
 *                              low-then-high with the exact read-modify-write
 *                              mask reset-k230.c uses (0xff0ff).  This is the
 *                              only write to the reset block, it moves one
 *                              bit, and it is skipped outright if the register
 *                              does not look the way the vendor map says.
 *   0x0F04004000 .. +7         v3 ONLY: CLINT mtimecmp for hart 0.
 * Nothing else.
 */

#include <stdint.h>
#include <stddef.h>
#include "tc_shared.h"

/* ------------------------------------------------------------------ MMIO -- */

/*
 * EVERY MMIO access in this file is 32 bits wide.  This is not style: a 64-bit
 * ld from the CLINT at 0x0F0400BFF8 returns the low 32-bit word mirrored into
 * both halves on this SoC (measured, BUILD_K230.md section 10 defect 1).  We
 * do not know how far that bus quirk extends, so there are no 64-bit MMIO
 * accesses at all.  (64-bit stores to the shared window at 0x7FF00000 are
 * plain DRAM, not MMIO, and are fine - Linux read them back intact.)
 */
static inline uint32_t rd32(uint64_t a) { return *(volatile uint32_t *)a; }
static inline void     wr32(uint64_t a, uint32_t v) { *(volatile uint32_t *)a = v; }

/* Deliberately NOT inlined and deliberately the ONLY 64-bit MMIO load in the
 * binary: used once, to document the bus quirk in the header. */
static uint64_t rd64_broken_probe(uint64_t a) { return *(volatile uint64_t *)a; }

/*
 * The DRAM twin of the probe above: one `sd` and one `ld` against the shared
 * window, which is ordinary (uncached, D-cache-off) DRAM rather than MMIO.
 * Deliberately not inlined, and deliberately the only 64-bit DRAM round trip
 * that is *tested*, so the objdump audit can find it.
 */
static void wr64_dram_probe(uint64_t a, uint64_t v) { *(volatile uint64_t *)a = v; }
static uint64_t rd64_dram_probe(uint64_t a) { return *(volatile uint64_t *)a; }

/* Defined with the ring, below; needed this early by the two probes. */
static void shm_publish(void);

/* --------------------------------------------------------------- addresses - */

/* CLINT: RESEARCH.md sec. 1.4 (CLINT 0x0F04000000, timebase 27 MHz). */
#define CLINT_BASE       0x0F04000000UL
#define CLINT_MTIME      (CLINT_BASE + 0xBFF8UL)
#define CLINT_MTIME_LO   (CLINT_MTIME + 0UL)
#define CLINT_MTIME_HI   (CLINT_MTIME + 4UL)
#define MTIME_HZ         27000000ULL     /* CONFIRMED on hardware, +/-0.06 % */

/*
 * CLINT mtimecmp.  Offset 0x4000, 8 bytes per hart - the standard SiFive/ACLINT
 * layout, and exactly what this SoC's own kernel uses:
 *   k230_sdk src/little/linux/drivers/clocksource/timer-clint.c:29
 *       #define CLINT_TIMER_CMP_OFF  0x4000
 *   ...:30  #define CLINT_TIMER_VAL_OFF  0xbff8   <- the mtime offset we already
 *                                                   proved on hardware in v2.
 * mhartid is 0 on the little core (v2 run), but the address is computed from
 * the CSR anyway, so a future move to the big core cannot silently stamp on a
 * neighbour's compare register.
 */
#define CLINT_MTIMECMP_OFF 0x4000UL
#define CLINT_TICK_US      1000U         /* 1 ms periodic tick */
#define CLINT_PERIOD_TICKS ((MTIME_HZ * (uint64_t)CLINT_TICK_US) / 1000000ULL)
#define MIE_MTIE           (1UL << 7)

/* PLIC: RESEARCH.md sec. 4 (0x0F00000000, thead,c900-plic, ndev = 208). */
#define PLIC_BASE        0x0F00000000UL
#define PLIC_PRIO(src)   (PLIC_BASE + 4UL * (src))
#define PLIC_PENDING     (PLIC_BASE + 0x1000UL)
#define PLIC_ENABLE(ctx) (PLIC_BASE + 0x2000UL + 0x80UL * (ctx))
#define PLIC_CTXOFF(ctx) (0x200000UL + 0x1000UL * (ctx))
#define PLIC_THRESH(ctx) (PLIC_BASE + PLIC_CTXOFF(ctx))
#define PLIC_CLAIM(ctx)  (PLIC_BASE + PLIC_CTXOFF(ctx) + 4UL)
#define PLIC_NDEV        208

/* UART2: RESEARCH.md sec. 4 peripheral inventory. DW_apb_uart, reg-shift 2. */
#define UART2_BASE       0x91402000UL
#define UART_RBR_THR_DLL (UART2_BASE + 0x00)
#define UART_IER_DLM     (UART2_BASE + 0x04)
#define UART_IIR_FCR     (UART2_BASE + 0x08)
#define UART_LCR         (UART2_BASE + 0x0C)
#define UART_MCR         (UART2_BASE + 0x10)
#define UART_LSR         (UART2_BASE + 0x14)
#define UART_CLK_HZ      50000000U      /* DT says clk 50 MHz; ASSUMPTION */
#define UART_BAUD        115200U
#define UART_TX_SPINS    200000U        /* bounded: a gated clock must not hang us */

/* DW apb timers: RESEARCH.md sec. 4 (0x91105800, 6 ch, stride 0x14). */
#define TIMER_BASE       0x91105800UL
#define TIMER_CH         0               /* whole block is absent from the Linux DT */
#define TIMER_CH_BASE    (TIMER_BASE + 0x14UL * TIMER_CH)
#define TIMER_LOAD_COUNT (TIMER_CH_BASE + 0x00)
#define TIMER_CUR_VALUE  (TIMER_CH_BASE + 0x04)
#define TIMER_CONTROL    (TIMER_CH_BASE + 0x08)
#define TIMER_EOI        (TIMER_CH_BASE + 0x0C)
#define TIMER_INTR_STAT  (TIMER_CH_BASE + 0x10)
#define TIMERS_EOI_ALL   (TIMER_BASE + 0xA4)
#define TIMER_CTL_ENABLE (1U << 0)
#define TIMER_CTL_USERDEF (1U << 1)      /* user-defined (periodic reload) mode */
#define TIMER_CTL_INTMASK (1U << 2)
#define TIMER_VERSION    (TIMER_BASE + 0xACUL)  /* comp_version; v2 read 0x3231312A
                                          * = ASCII "211*" = DW_apb_timer v2.11 */
#define TIMER_PERIOD_US  1000U

/*
 * v3: the DW timer input clock is DERIVED, not assumed.  timer0_clk's parent
 * mux (0x91100050 bit 7) is forced to timer0_clk_src, whose parent is
 * pll0_div16 and whose divider is 0x91100054[2:0] + 1:
 *   clock_provider.dtsi:2223-2243  timer0_clk_src, clocks = <&pll0_div16>,
 *       clk-rate-reg-offset 0x54, div shift 0, mask 0x7, write-enable bit 31
 *   clock_provider.dtsi:2244-2260  timer0_clk, parent mux at 0x50 shift 7,
 *       mask 0x1, gate at 0x50 bit 13, gate-bit-reverse 0
 *   sysctl_clk.c:3338              1.0/(((timer_clk_cfg >> 0) & 0x7) + 1)
 *   drv_timer.c _info              maxfreq 100000000, minfreq 12500000
 *       => pll0_div16 = 100 MHz and the divider spans /1../8.  That agrees
 *          with Linux's own clk_summary on this board (timer_pclk_gate at
 *          100 MHz, timer0_clk_src at 12.5 MHz, i.e. the divider is at /8).
 * 0x91100054 is READ, never written: it is Linux's register and it has a
 * write-enable bit we have no business touching.  timer_hz_measured then
 * proves the derived rate on silicon instead of trusting any of the above.
 */
#define TIMER_SRC_PARENT_HZ 100000000U   /* pll0_div16 */
#define TIMER_ASSUMED_HZ 50000000U       /* v1/v2 assumption; kept for the header */

/* IPI / mailbox device 0: RESEARCH.md sec. 3.1/3.2.  Device 0 only, line 0. */
#define IPI_BASE(n)      (0x91104000UL + 0x28UL * (n))
#define IPI_DEV          0
#define IPI_LINE         0
#define M2R_INTEN        (IPI_BASE(IPI_DEV) + 0x00)  /* little -> big */
#define M2R_INTSET       (IPI_BASE(IPI_DEV) + 0x04)
#define M2R_INTCLR       (IPI_BASE(IPI_DEV) + 0x08)
#define M2R_INTSTS       (IPI_BASE(IPI_DEV) + 0x0C)
#define M2R_INTERR       (IPI_BASE(IPI_DEV) + 0x10)
#define R2M_INTEN        (IPI_BASE(IPI_DEV) + 0x14)  /* big -> little */
#define R2M_INTSET       (IPI_BASE(IPI_DEV) + 0x18)
#define R2M_INTCLR       (IPI_BASE(IPI_DEV) + 0x1C)
#define R2M_INTSTS       (IPI_BASE(IPI_DEV) + 0x20)
#define R2M_INTERR       (IPI_BASE(IPI_DEV) + 0x24)
#define IPI_SRC_FIRST    109
#define IPI_SRC_LAST     112

/* DW timer0 PLIC source, if it ever fires: drv_timer.h:39
 *     #define IRQN_TIMER_0_INTERRUPT   16+85      => 101 */
#define TIMER0_SRC_EXPECTED 101

/*
 * Reset block.  SYSCTL_RST_BASE_ADDR = 0x91101000 (RESEARCH.md sec. 1.4).
 * From k230_sdk src/little/linux/drivers/reset/canaan/reset-k230.c, table
 * k_reset[], verbatim:
 *     {SYSCTL_RESET_TIMER0,    RW_0, 0x20, 0,    0, 0xff0ff}
 *     {SYSCTL_RESET_TIMER1..5, RW_0, 0x20, 1..5, 0, 0xff0ff}
 *     {SYSCTL_RESET_TIMER_APB, RW_0, 0x20, 6,    0, 0xff0ff}
 *     {SYSCTL_RESET_MAILBOX,   RW_0, 0x20, 17,   0, 0xff0ff}
 * RW_0 means the bit is a LEVEL and 0 ASSERTS reset -
 *   k230_reset_assert():   else if(type & RW_0) data &= ~(1 << reset_bit);
 *   k230_reset_deassert(): if(type & RW_0)      data |=  (1 << reset_bit);
 * There is no WE flag on these entries, so no write-enable bit is involved;
 * the driver's read-modify-write is `data = readl(reg) & mask_rw` followed by
 * the single bit change, i.e. the bits OUTSIDE 0xff0ff are deliberately
 * written back as zero (they are W1C "done" latches belonging to other
 * blocks).  We reproduce that byte for byte.
 *
 * DECODE OF THE READ-ONLY DUMP TAKEN BEFORE THIS PAYLOAD EXISTED:
 *     0x91101020 = 0x000FF0FF
 *   which is mask_rw (0xff0ff) with EVERY writable bit SET.  Under RW_0 that
 *   means TIMER0..5, TIMER_APB, HDI, WDT0/1 (+their APBs), TS_APB, MAILBOX,
 *   STC and PMU are all RELEASED.  TIMER0 (bit 0) reads 1 => NOT held in
 *   reset.  ANSWER: the reset block was never the problem.  v3 pulses the line
 *   anyway, and only that line, so the block starts from a clean state now
 *   that it finally has a functional clock.
 */
#define RST_BASE          0x91101000UL
#define RST_TIMER_OFF     0x20U
#define RST_TIMER_MASK_RW 0x000FF0FFU    /* reset-k230.c mask_rw for this entry */
#define RST_TIMER0_BIT    (1U << 0)      /* SYSCTL_RESET_TIMER0, RW_0 */

/* --------------------------------------------------------------- CSR glue - */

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
extern uint64_t th_read_plic_base(void);
extern char _plic_base_probe_insn[];

/* ------------------------------------------------------------------ state - */

static volatile struct tc_hdr *const H = (volatile struct tc_hdr *)TC_SHM_BASE;
static volatile uint8_t  *const RING = (volatile uint8_t *)(TC_SHM_BASE + TC_RING_OFFSET);

static uint32_t g_ring_head;         /* monotonic byte count */
static int      g_uart_ok = 1;
static int      g_probing_plic_csr;
static uint32_t g_plic_ctx;          /* context currently armed */
static int      g_plic_armed;
static uint64_t g_last_tick_mtime;
static int      g_have_last_tick;
static uint64_t g_boot_mtime;
static uint64_t g_boot_mcycle;
static uint64_t g_cpu_base_mtime;    /* rebased periodically so dc*MTIME_HZ cannot overflow */
static uint64_t g_cpu_base_mcycle;
static uint64_t g_hz_base_mtime;     /* window for timer_hz_measured */
static uint64_t g_hz_base_ticks;
/* --- v3 --- */
static uint64_t g_clint_cmp;         /* mtimecmp address for this hart */
static uint64_t g_clint_next;        /* absolute mtime the next tick is due at */
static int      g_clint_armed;
static int      g_stats_reset_done;
static uint32_t g_dwt_step;
static uint32_t g_timer_load_val;    /* derived at runtime in v3, not a macro */

/* Jitter histogram upper edges, microseconds; the last one is "and above". */
static const uint32_t g_hist_edges_us[TC_CLINT_BUCKETS] = { 1, 2, 5, 10, 20, 50, 100, 0 };

/* --------------------------------------------------------------- freestanding */

void *memset(void *d, int c, size_t n)
{
	uint8_t *p = (uint8_t *)d;
	while (n--) *p++ = (uint8_t)c;
	return d;
}

void *memcpy(void *d, const void *s, size_t n)
{
	uint8_t *p = (uint8_t *)d; const uint8_t *q = (const uint8_t *)s;
	while (n--) *p++ = *q++;
	return d;
}

static size_t str_len(const char *s) { size_t n = 0; while (s[n]) n++; return n; }

/* 64-bit unsigned divide without libgcc (we link -nostdlib and the host gcc
 * has no rv64imac/lp64 libgcc multilib). Only used for non-constant divisors. */
static uint64_t udiv64(uint64_t n, uint64_t d)
{
	uint64_t q = 0, r = 0;
	int i;
	if (d == 0) return 0;
	for (i = 63; i >= 0; i--) {
		r = (r << 1) | ((n >> i) & 1);
		if (r >= d) { r -= d; q |= (1ULL << i); }
	}
	return q;
}

/* ------------------------------------------------------------------- time - */

/*
 * CLINT mtime, read as two 32-bit words with the classic hi/lo/hi retry.  See
 * the file banner: the 64-bit load is broken on this bus.  The retry loop is
 * bounded (the hi word only changes every ~159 s at 27 MHz, so it can spin at
 * most twice in practice, but we cap it anyway - nothing here may hang).
 */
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

static inline uint64_t mcycle(void) { return csr_read(mcycle); }

/* Bounded busy-wait on the CLINT.  Used only during timer bring-up, where the
 * vendor reset driver does msleep(1).  Nothing here may hang, hence the spin
 * cap as well as the deadline. */
static void delay_ticks(uint64_t t)
{
	uint64_t end = mtime() + t;
	uint32_t spins = 20000000U;
	while (spins-- > 0U && (int64_t)(mtime() - end) < 0) { }
}

/* CLINT ticks -> ns at 27 MHz.  Constant divisor => gcc emits mulhu, no libgcc. */
static inline uint64_t ticks_to_ns(uint64_t t) { return (t * 1000ULL) / 27ULL; }

/* --------------------------------------------------------- 64-bit DRAM probe */
/*
 * v2 proved a 64-bit `ld` from the CLINT comes back with the low word mirrored
 * into both halves.  Everything since has been 32-bit-only out of caution.
 * This settles whether that caution has to extend to the shared window, which
 * is where the IPC ring will live: write the pattern once with `sd`, read it
 * back once with `ld` and once as two `lw`, and classify the result.
 */
static void dram64_probe_run(void)
{
	volatile uint32_t *w = (volatile uint32_t *)&H->dram64_slot;
	uint64_t back;
	uint32_t lo, hi;

	wr64_dram_probe((uint64_t)(uintptr_t)&H->dram64_slot, TC_DRAM64_PATTERN);
	shm_publish();
	back = rd64_dram_probe((uint64_t)(uintptr_t)&H->dram64_slot);
	lo = w[0];
	hi = w[1];

	H->dram64_ld_lo = (uint32_t)back;
	H->dram64_ld_hi = (uint32_t)(back >> 32);
	H->dram64_lw_lo = lo;
	H->dram64_lw_hi = hi;

	if (lo != (uint32_t)TC_DRAM64_PATTERN || hi != (uint32_t)(TC_DRAM64_PATTERN >> 32)) {
		H->dram64_probe = 2;            /* the store itself did not land */
	} else if (back != TC_DRAM64_PATTERN) {
		H->dram64_probe = 1;            /* store fine, 64-bit load is not */
	} else {
		H->dram64_probe = 0;            /* 64-bit access to the window is fine */
		H->flags |= TC_F_DRAM64_OK;
	}
	shm_publish();
}

/* ------------------------------------------------------- CLINT periodic tick */
/*
 * The guaranteed jitter path.  mtimecmp is the only periodic source on this
 * core that depends on nothing outside the CPU complex: no CMU gate, no reset
 * line, no PLIC, no pad.  It is therefore what the RT design will actually be
 * built on, and the DW APB timer work below is a diagnosis exercise, not a
 * dependency.
 */

/*
 * Write mtimecmp with THREE 32-bit stores.  Parking the high word at all-ones
 * first guarantees the compare is never transiently EARLIER than mtime, so we
 * can never take a spurious MTIP between the two halves.  32-bit only: the
 * 64-bit MMIO load from this block mirrors the low word into both halves
 * (v2 defect 1, measured), and we do not assume the store direction is any
 * healthier than the load direction.
 */
static void clint_set_mtimecmp(uint64_t v)
{
	wr32(g_clint_cmp + 4UL, 0xFFFFFFFFU);
	wr32(g_clint_cmp + 0UL, (uint32_t)v);
	wr32(g_clint_cmp + 4UL, (uint32_t)(v >> 32));
}

/* mtimecmp is a latch, not a counter, so a plain hi/lo pair would do - but we
 * keep the same retry shape as mtime() so the two read paths cannot drift. */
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

/*
 * MTIP handler.  Jitter is measured against the ABSOLUTE schedule (the mtime
 * the tick was due at), not against the previous tick, so it is lateness and
 * not period error: a series that is uniformly 3 us late still reports 3 us,
 * and the deadline series itself never drifts because the next deadline is
 * computed from the previous DEADLINE, not from `now`.
 *
 * No shm_publish() here.  It runs at 1 kHz and the D-cache is off, so stores
 * land in DRAM directly; the once-a-second heartbeat publishes for the L2.
 */
static void clint_tick_isr(void)
{
	uint64_t now   = mtime();
	uint64_t sched = g_clint_next;
	uint64_t done;

	H->clint_tick_count = H->clint_tick_count + 1;

	g_clint_next = sched + CLINT_PERIOD_TICKS;
	if ((int64_t)(now - g_clint_next) >= 0) {
		/* A whole period or more behind: resync rather than spin through a
		 * backlog of already-missed deadlines, and say so. */
		g_clint_next = now + CLINT_PERIOD_TICKS;
		H->clint_late_count = H->clint_late_count + 1;
	}
	clint_set_mtimecmp(g_clint_next);      /* this is also what clears mip.MTIP */

	if ((int64_t)(now - sched) >= 0) {
		uint64_t jit = ticks_to_ns(now - sched);
		H->clint_jitter_last_ns = jit;
		if (H->clint_jitter_min_ns == 0 || jit < H->clint_jitter_min_ns)
			H->clint_jitter_min_ns = jit;
		if (jit > H->clint_jitter_max_ns) H->clint_jitter_max_ns = jit;
		H->clint_jitter_sum_ns = H->clint_jitter_sum_ns + jit;
		clint_bucket(jit);
	}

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

	/* Does the 64-bit-load defect extend to mtimecmp?  Unlike mtime this is a
	 * latch, so the comparison is exact: one deliberate 64-bit load against
	 * the 32-bit pair of the same, unchanging value. */
	ld64 = rd64_broken_probe(g_clint_cmp);
	lw   = clint_get_mtimecmp();
	H->clint_mtimecmp_ld64 = ld64;
	H->clint_mtimecmp_lw   = lw;
	if (ld64 != lw) H->clint_mtimecmp_ld64_broken = 1;

	csr_set(mie, MIE_MTIE);
	csr_set(mstatus, MSTATUS_MIE);
	g_clint_armed = 1;
	H->flags |= TC_F_CLINT_TICKING;
	shm_publish();
}

/*
 * The first seconds of the run are the all-sources PLIC probe, during which we
 * deliberately claim and mask Linux's own interrupts.  That is not steady
 * state, so the min/max/histogram are zeroed once when the probe finishes and
 * clint_stats_reset_tick records where the honest window starts.  The log ring
 * still carries the pre-reset numbers.
 */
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
	uint32_t div = (UART_CLK_HZ + (8U * UART_BAUD)) / (16U * UART_BAUD);
	if (div == 0) div = 1;
	wr32(UART_IER_DLM, 0);
	wr32(UART_LCR, 0x80);                 /* DLAB = 1 */
	wr32(UART_RBR_THR_DLL, div & 0xff);
	wr32(UART_IER_DLM, (div >> 8) & 0xff);
	wr32(UART_LCR, 0x03);                 /* 8N1, DLAB = 0 */
	wr32(UART_IIR_FCR, 0x07);             /* FIFO enable + clear rx/tx */
	wr32(UART_MCR, 0x03);                 /* DTR | RTS */
	wr32(UART_IER_DLM, 0);                /* no UART interrupts */
}

static void uart_putc(char c)
{
	uint32_t spins = UART_TX_SPINS;
	if (!g_uart_ok) return;
	while (!(rd32(UART_LSR) & (1U << 5))) {
		if (--spins == 0) { g_uart_ok = 0; H->flags |= TC_F_UART_DEAD; return; }
	}
	wr32(UART_RBR_THR_DLL, (uint32_t)(uint8_t)c);
}

/* ------------------------------------------------------------------- ring - */

static void ring_write(const char *s, size_t n)
{
	uint32_t head = g_ring_head;
	size_t i;
	for (i = 0; i < n; i++)
		RING[(head + i) & (TC_RING_SIZE - 1)] = (uint8_t)s[i];
	g_ring_head = head + (uint32_t)n;
	H->heartbeat_ring_head = g_ring_head;
}

/* Publish: drain the store buffer and push L1/L2 out, so Linux (which maps the
 * window uncached) sees it.  D-cache is already off; this is belt and braces
 * against the private, per-core L2 (RESEARCH.md sec. 3.5).  Called once per
 * log line / event, NOT per store. */
static void shm_publish(void) { th_cache_publish(); }

/*
 * Log lines are emitted from both the main loop and the PLIC ISR (the mailbox
 * echo logs), so the ring head update has to exclude that ISR.
 *
 * v3 masks ONLY mie.MEIE, not mstatus.MIE.  A full line can take milliseconds
 * to clock out of the UART at 115200, and masking globally for that long would
 * make the payload the dominant source of its own tick jitter - which is the
 * one number this spike exists to measure.  The CLINT tick handler touches
 * neither the ring nor the sb buffer, so letting MTIP through here is safe,
 * and the jitter it then reports is real interrupt latency rather than an
 * artefact of our own logging.
 */
static void log_raw(const char *s, size_t n)
{
	uint64_t mie_old;
	size_t i;
	__asm__ volatile ("csrrc %0, mie, %1" : "=r"(mie_old) : "rK"(MIE_MEIE) : "memory");
	ring_write(s, n);
	for (i = 0; i < n; i++) uart_putc(s[i]);
	shm_publish();
	if (mie_old & MIE_MEIE)
		__asm__ volatile ("csrs mie, %0" :: "rK"(MIE_MEIE) : "memory");
}

static void log_str(const char *s) { log_raw(s, str_len(s)); }

/* ------------------------------------------------------------ formatting -- */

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

/* ------------------------------------------------------------------- PLIC - */

static void plic_enable_all(uint32_t ctx)
{
	uint32_t s;
	for (s = 1; s <= PLIC_NDEV; s++) wr32(PLIC_PRIO(s), 1);
	for (s = 0; s < (PLIC_NDEV / 32 + 1); s++) wr32(PLIC_ENABLE(ctx) + 4UL * s, 0xffffffffU);
	wr32(PLIC_THRESH(ctx), 0);
	g_plic_ctx = ctx;
	g_plic_armed = 1;
}

static void plic_disable_all(uint32_t ctx)
{
	uint32_t s;
	wr32(PLIC_THRESH(ctx), 7);
	for (s = 0; s < (PLIC_NDEV / 32 + 1); s++) wr32(PLIC_ENABLE(ctx) + 4UL * s, 0);
}

static void plic_set_src(uint32_t ctx, uint32_t src, int on)
{
	uint64_t a = PLIC_ENABLE(ctx) + 4UL * (src / 32U);
	uint32_t v = rd32(a);
	if (on) v |= (1U << (src % 32U)); else v &= ~(1U << (src % 32U));
	wr32(a, v);
}

/* --------------------------------------------------------------- mailbox -- */

static void mailbox_init(void)
{
	/* Enable line 0 + device IRQ, with the counter-reset bit (RT-Smart does
	 * this), then rewrite without the reset bit in case it is a level bit. */
	wr32(M2R_INTEN, (1U << 16) | (1U << 1) | (1U << 0));
	wr32(R2M_INTEN, (1U << 16) | (1U << 1) | (1U << 0));
	wr32(M2R_INTEN, (1U << 16) | (1U << 0));
	wr32(R2M_INTEN, (1U << 16) | (1U << 0));
}

/* Consume every pending R2M doorbell and echo one M2R back per doorbell. */
static int mailbox_service(void)
{
	int handled = 0;
	uint32_t sts;
	while (((sts = rd32(R2M_INTSTS)) >> (2U * IPI_LINE)) & 0x3U) {
		struct sb b;
		H->mailbox_r2m_sts_last = sts;
		wr32(R2M_INTCLR, IPI_LINE);        /* exactly one clear per doorbell */
		H->doorbell_rx_count = H->doorbell_rx_count + 1;
		wr32(M2R_INTSET, IPI_LINE);        /* echo */
		H->doorbell_tx_count = H->doorbell_tx_count + 1;
		H->mailbox_err_m2r = rd32(M2R_INTERR);
		H->mailbox_err_r2m = rd32(R2M_INTERR);
		b.len = 0;
		sb_s(&b, "ding rx="); sb_u(&b, H->doorbell_rx_count);
		sb_s(&b, " tx=");     sb_u(&b, H->doorbell_tx_count);
		sb_s(&b, " sts=");    sb_x(&b, sts, 8);
		sb_emit(&b);
		handled = 1;
		if (H->doorbell_rx_count > 100000U) break;   /* runaway guard */
	}
	return handled;
}

/* ------------------------------------------------------------------- CMU -- */
/*
 * Clock gates for the DW timer block.  v1 wrote nothing here and TIMER0 never
 * counted: the block is absent from this kernel's device tree, so nothing ever
 * turned its gates on, and `clk_ignore_unused` only stops Linux turning gates
 * OFF.  v2 therefore enables them itself.
 *
 * Register: CMU (a.k.a. sysctl_clock) sysctl_clken_cfg at 0x91100000 + 0x50.
 * It is a PLAIN read-modify-write register with NO write-enable bit.  Sources,
 * two fully independent vendor implementations that agree bit for bit:
 *
 *   k230_sdk src/big/rt-smart/.../interdrv/sysctl/sysctl_clock/sysctl_clk.h:35,58-59
 *       SYSCTL_BASE_ADDR 0x91100000; struct field sysctl_clken_cfg at 0x50,
 *       timer_clk_cfg at 0x54.
 *   .../sysctl_clk.c:1904-1908   SYSCTL_CLK_TIMER_PCLK_GATE -> clken_cfg |= (1 << 3)
 *   .../sysctl_clk.c:1957-1962   SYSCTL_CLK_TIMER_0_CLK     -> clken_cfg |= (1 << 13)
 *   .../sysctl_clk.c:916-930     timer0 parent mux, bit 7:
 *                                0 = timer0_clk_src (pll0_div16 / N via 0x54)
 *                                1 = timerx_pulse_in
 *   .../sysctl_clk.c:3425-3428   SYSCTL_CLK_TIMERX_PULSE_IN == 50000000 Hz
 *   linux arch/riscv/boot/dts/kendryte/clock_provider.dtsi:2244-2257 (timer0_clk)
 *       clk-gate-reg-offset = <0x50>, clk-gate-reg-bit-enable = <13>,
 *       clk-parent-reg-offset = <0x50>, ...-value-shift = <7>, ...-mask = <0x1>,
 *       clk-gate-reg-bit-reverse = <0>  (1 means enabled, not inverted)
 *   clock_provider.dtsi:1989-1998 (timer_pclk_gate) offset 0x50, bit 3
 *   clock_provider.dtsi:2215-2221 timerx_pulse_in fixed-clock, 50000000
 *   drivers/clk/canaan/clk-k230.c:508-514  gate enable is a bare RMW, no WE
 *       bit; only the *divider* path (line 415) and the PLL block at
 *       0x91102000 use a write-enable bit.  0x50 has none.
 *
 * We mux timer0 onto timerx_pulse_in (bit 7 = 1) deliberately: it is a fixed
 * 50 MHz with no divider, so 0x91100054 never has to be written and
 * TIMER_ASSUMED_HZ is exactly right by construction.  timer_hz_measured then
 * *proves* the 50 MHz on hardware instead of assuming it.
 *
 * DISCIPLINE, non-negotiable - Linux owns this register:
 *   - read-modify-write only, never a blind whole-register store;
 *   - only ever OR IN the three bits below, never clear anything;
 *   - neighbours in the same register that must survive untouched:
 *     bit 1 wdt0_pclk, 2 wdt1_pclk, 4 mailbox_pclk, 5 wdt0_clk, 6 wdt1_clk,
 *     8..12 timer1..5 mux, 14..18 timer1..5 clk, 19 stc_clk, 20 iomux_pclk,
 *     21 hdi_clk.
 * Every write is recorded in the header (cmu_reg_off / cmu_bits / cmu_before /
 * cmu_after) so the Linux side can audit exactly what changed.
 */
#define CMU_BASE             0x91100000UL
#define CMU_CLKEN_CFG_OFF    0x50U
#define CMU_TIMER_PCLK_GATE  (1U << 3)   /* APB/pclk for the whole timer block */
#define CMU_TIMER0_MUX_PULSE (1U << 7)   /* 1 => timerx_pulse_in, THE DEAD PAD */
#define CMU_TIMER0_CLK_GATE  (1U << 13)  /* timer0 function clock */
#define CMU_TIMER_CLK_CFG_OFF 0x54U      /* timer0..5_clk_src dividers, READ ONLY */

/*
 * v3 CORRECTION to the v2 comment above.  The hardware said:
 *   - 0x91100050 already read 0x003FFFFE before v2 touched it, so bits 3, 7
 *     and 13 were ALL already set: the gates were never the problem, and
 *     v2's OR of bit 7 changed nothing.
 *   - bit 7 = 1 selects timerx_pulse_in, which is an EXTERNAL PAD
 *     (clock_provider.dtsi:2195 "timerx_pulse_in: external input"), not a
 *     PLL leg.  Nothing drives it on the CanMV-K230.  That is why the block
 *     answered on the APB (comp_version = "1.12", LOAD_COUNT read back) while
 *     CURRENT_VALUE never moved: no functional clock, ever.
 * So v3 CLEARS bit 7.  This is the one place where the OR-only discipline is
 * deliberately broken, it is a single bit, and it is recorded separately in
 * cmu_clr_bits[] so the Linux side can audit it as such.  The neighbouring
 * mux bits 8..12 (timer1..5) are NOT touched, so no other timer changes
 * parent.
 */
static void cmu_rmw(uint32_t slot, uint32_t off, uint32_t set, uint32_t clr)
{
	uint64_t a = CMU_BASE + off;
	uint32_t before = rd32(a);

	wr32(a, (before | set) & ~clr);         /* RMW: these bits and no others */

	if (slot < TC_CMU_SLOTS) {
		H->cmu_reg_off[slot]  = off;
		H->cmu_bits[slot]     = set;
		H->cmu_clr_bits[slot] = clr;
		H->cmu_before[slot]   = before;
		H->cmu_after[slot]    = rd32(a);
		H->cmu_slots_used     = slot + 1;
	}
	H->flags |= TC_F_CMU_TOUCHED;
}

static void cmu_program_timer_clocks(void)
{
	uint32_t cfg;

	/* 1. APB/pclk for the whole timer block (sysctl_clk.c:1904, bit 3). */
	cmu_rmw(0, CMU_CLKEN_CFG_OFF, CMU_TIMER_PCLK_GATE, 0);
	/* 2. THE FIX: parent mux off the dead pad onto timer0_clk_src.  Vendor
	 *    order too - drv_timer.c:62 sets the parent before anything else. */
	cmu_rmw(1, CMU_CLKEN_CFG_OFF, 0, CMU_TIMER0_MUX_PULSE);
	if (!(H->cmu_after[1] & CMU_TIMER0_MUX_PULSE))
		H->flags |= TC_F_CMU_MUX_FIXED;
	/* 3. timer0 function-clock gate (sysctl_clk.c:1959, bit 13). */
	cmu_rmw(2, CMU_CLKEN_CFG_OFF, CMU_TIMER0_CLK_GATE, 0);

	/* 0x54 is READ, never written - it is Linux's, and it has a write-enable
	 * bit at 31 we have no business touching.  We only decode what is there. */
	cfg = rd32(CMU_BASE + CMU_TIMER_CLK_CFG_OFF);
	H->timer_clk_cfg_raw   = cfg;
	H->timer_src_div       = (cfg & 0x7U) + 1U;
	H->timer_src_parent_hz = TIMER_SRC_PARENT_HZ;
	H->timer_src_hz        = TIMER_SRC_PARENT_HZ / H->timer_src_div;
	shm_publish();
}

/* -------------------------------------------------------------- reset ---- */

static void dw_timer_reset_pulse(void)
{
	uint64_t a = RST_BASE + RST_TIMER_OFF;
	uint32_t before = rd32(a);
	uint32_t v;

	H->rst_reg_off = RST_TIMER_OFF;
	H->rst_bits    = RST_TIMER0_BIT;
	H->rst_mask_rw = RST_TIMER_MASK_RW;
	H->rst_before  = before;
	/* RW_0: a 0 in the bit means the block is HELD in reset. */
	H->rst_in_reset_on_entry = (before & RST_TIMER0_BIT) ? 0U : 1U;

	/*
	 * Refuse to touch the register at all unless it looks exactly the way the
	 * vendor map says it should.  reset-k230.c writes the bits outside
	 * mask_rw back as 0; if any of them read 1 here, some other block has
	 * latched something we do not understand and we are not going to be the
	 * ones who clear it.
	 */
	if (before & ~RST_TIMER_MASK_RW) {
		H->rst_pulsed = 0;
		return;
	}

	v = (before & RST_TIMER_MASK_RW) & ~RST_TIMER0_BIT;   /* assert  (RW_0 => 0) */
	wr32(a, v);
	H->rst_asserted = rd32(a);
	delay_ticks(MTIME_HZ / 1000ULL);                      /* 1 ms == msleep(1) */
	v = (rd32(a) & RST_TIMER_MASK_RW) | RST_TIMER0_BIT;   /* release (RW_0 => 1) */
	wr32(a, v);
	H->rst_after  = rd32(a);
	H->rst_pulsed = 1;
	H->flags |= TC_F_DWT_RESET_PULSED;
	delay_ticks(MTIME_HZ / 10000ULL);                     /* 100 us to settle */
	shm_publish();
}

/* ----------------------------------------------------------------- timer -- */

/* Snapshot {CONTROL, LOAD_COUNT, CURRENT_VALUE} at one point of the
 * programming order.  Eight slots; the sequence is documented in README.md. */
static void dwt_snap(void)
{
	uint32_t i = g_dwt_step;
	if (i >= TC_DWT_STEPS) return;
	H->dwt_dbg[3U * i + 0U] = rd32(TIMER_CONTROL);
	H->dwt_dbg[3U * i + 1U] = rd32(TIMER_LOAD_COUNT);
	H->dwt_dbg[3U * i + 2U] = rd32(TIMER_CUR_VALUE);
	g_dwt_step = i + 1U;
	H->dwt_step_count = g_dwt_step;
}

/* Bounded: at 12.5 MHz a decrement is 80 ns, so if the counter is clocked this
 * returns almost immediately, and if it is not it terminates anyway. */
static int timer_cur_moves(void)
{
	uint32_t a = rd32(TIMER_CUR_VALUE);
	uint32_t spins;
	for (spins = 0; spins < 200000U; spins++)
		if (rd32(TIMER_CUR_VALUE) != a) return 1;
	return 0;
}

static void timer_init(void)
{
	uint32_t hz;

	H->timer_comp_version = rd32(TIMER_VERSION);
	H->timer_assumed_hz   = TIMER_ASSUMED_HZ;
	dwt_snap();                             /* 0: exactly as Linux left it */

	dw_timer_reset_pulse();
	dwt_snap();                             /* 1: after the TIMER0 reset pulse */

	cmu_program_timer_clocks();             /* THE FIX is in here (mux bit 7) */
	dwt_snap();                             /* 2: after the clock fix */

	hz = H->timer_src_hz;
	if (hz < 1000000U || hz > 200000000U) hz = TIMER_ASSUMED_HZ;   /* sanity net */
	g_timer_load_val = (hz / 1000000U) * TIMER_PERIOD_US - 1U;
	H->timer_assumed_hz = hz;               /* v3: derived, no longer assumed */

	wr32(TIMER_CONTROL, 0);                 /* disable while programming */
	(void)rd32(TIMER_EOI);                  /* clear any stale interrupt */
	dwt_snap();                             /* 3: disarmed */

	/*
	 * Free-running probe.  Mode bit clear => the counter reloads 0xFFFFFFFF
	 * and free-runs; the interrupt is MASKED so it cannot reach the PLIC.
	 * If CURRENT moves here but not in user-defined mode below, the clock is
	 * fine and the fault is in the reload path - which would be the single
	 * most useful thing this payload could report.
	 */
	wr32(TIMER_CONTROL, TIMER_CTL_ENABLE | TIMER_CTL_INTMASK);
	H->dwt_freerun_moved = (uint32_t)timer_cur_moves();
	if (H->dwt_freerun_moved) H->flags |= TC_F_DWT_FREERUN_OK;
	dwt_snap();                             /* 4: free-running, masked */

	wr32(TIMER_CONTROL, 0);
	dwt_snap();                             /* 5: disarmed again */

	/*
	 * Vendor order, drv_timer.c kd_timer_start():
	 *     reg->channel[id].load_count = cnt;
	 *     reg->channel[id].control &= ~TIMER_CR_INTERRUPT_MASK;
	 *     reg->channel[id].control |= (TIMER_CR_USER_MODE | TIMER_CR_ENABLE);
	 * i.e. LOAD_COUNT first, then unmask, then mode|enable - which is what the
	 * two writes below add up to, since CONTROL is 0 at this point.
	 */
	wr32(TIMER_LOAD_COUNT, g_timer_load_val);
	H->timer_load_count = g_timer_load_val;
	dwt_snap();                             /* 6: loaded, still disabled */

	wr32(TIMER_CONTROL, TIMER_CTL_ENABLE | TIMER_CTL_USERDEF);  /* unmasked */
	H->timer_ctrl_readback = rd32(TIMER_CONTROL);
	H->timer_load_readback = rd32(TIMER_LOAD_COUNT);
	H->dwt_userdef_moved = (uint32_t)timer_cur_moves();
	dwt_snap();                             /* 7: armed, user-defined */

	H->timer_cur_value = rd32(TIMER_CUR_VALUE);
	H->timer_intr_stat = rd32(TIMER_INTR_STAT);
	if (H->dwt_userdef_moved) {
		H->timer_running = 1;
		H->flags |= TC_F_TIMER_RUNNING;
	}
	shm_publish();
}

/* Returns 1 if a tick was consumed.  Safe to call from the ISR and (with
 * interrupts masked) from the main loop. */
static int timer_service(int from_isr)
{
	uint64_t now, d;
	if (!(rd32(TIMER_INTR_STAT) & 1U)) return 0;
	(void)rd32(TIMER_EOI);                  /* read-to-clear */
	now = mtime();
	H->timer_tick_count = H->timer_tick_count + 1;
	if (from_isr) H->tick_isr_count  = H->tick_isr_count + 1;
	else          H->tick_poll_count = H->tick_poll_count + 1;
	if (g_have_last_tick) {
		d = ticks_to_ns(now - g_last_tick_mtime);
		H->jitter_last_ns = d;
		if (H->jitter_min_ns == 0 || d < H->jitter_min_ns) H->jitter_min_ns = d;
		if (d > H->jitter_max_ns) H->jitter_max_ns = d;
	}
	g_last_tick_mtime = now;
	g_have_last_tick = 1;
	return 1;
}

/* ------------------------------------------------------------------- trap - */

uint64_t trap_handler(uint64_t mcause, uint64_t mepc, uint64_t mtval)
{
	if ((int64_t)mcause < 0) {
		/* interrupt */
		if ((mcause & 0xffUL) == 7UL) {       /* machine timer (CLINT MTIP) */
			clint_tick_isr();
			return mepc;
		}
		if ((mcause & 0xffUL) == 11UL) {      /* machine external */
			uint32_t id;
			while ((id = rd32(PLIC_CLAIM(g_plic_ctx))) != 0) {
				H->plic_claim_count = H->plic_claim_count + 1;
				H->plic_last_claim_id = id;
				if (H->plic_first_claim_id == 0) H->plic_first_claim_id = id;
				H->plic_context_base_used = PLIC_CTXOFF(g_plic_ctx);
				if (id < 256) H->plic_seen_bitmap[id >> 3] |= (uint8_t)(1U << (id & 7));

				if (id >= IPI_SRC_FIRST && id <= IPI_SRC_LAST) {
					H->flags |= TC_F_MBOX_VIA_PLIC;
					mailbox_service();
				} else if (timer_service(1)) {
					/* the timer had a pending interrupt when this
					 * source fired => this IS the timer source (Q3) */
					H->timer_plic_src = id;
					H->flags |= TC_F_TIMER_VIA_PLIC;
				} else {
					/* Unknown, unhandled and possibly level-triggered:
					 * mask it so it cannot storm us. */
					plic_set_src(g_plic_ctx, id, 0);
					H->plic_masked_count = H->plic_masked_count + 1;
				}
				wr32(PLIC_CLAIM(g_plic_ctx), id);   /* complete */
			}
			shm_publish();
		}
		return mepc;
	}

	/* synchronous exception */
	if (g_probing_plic_csr && mepc == (uint64_t)(uintptr_t)_plic_base_probe_insn) {
		H->probe_trapped = 1;
		shm_publish();
		return mepc + 4;        /* skip the csrr */
	}

	H->trap_count = H->trap_count + 1;
	H->trap_mcause = mcause;
	H->trap_mepc = mepc;
	H->trap_mtval = mtval;
	{
		struct sb b; b.len = 0;
		sb_s(&b, "TRAP mcause="); sb_x(&b, mcause, 16);
		sb_s(&b, " mepc=");       sb_x(&b, mepc, 16);
		sb_s(&b, " mtval=");      sb_x(&b, mtval, 16);
		sb_emit(&b);
	}

	/* Instruction-fetch faults cannot be stepped over safely. */
	if (mcause == 1UL || mcause == 12UL) {
		for (;;) __asm__ volatile ("wfi");
	}
	/* Otherwise skip the faulting instruction (2 bytes if compressed). */
	return mepc + (((*(volatile uint16_t *)mepc) & 0x3U) == 0x3U ? 4UL : 2UL);
}

/* ------------------------------------------------------------------- main - */

static void header_init(void)
{
	uint32_t boots = 1;
	/* Accept a v1 or v2 header when counting warm restarts - the payload may
	 * have been swapped underneath a still-valid window. */
	if (H->magic == TC_MAGIC && H->version >= 1U && H->version <= TC_VERSION)
		boots = H->spike_boot_count + 1;

	memset((void *)(uintptr_t)H, 0, sizeof(*H));
	memset((void *)(uintptr_t)RING, 0, TC_RING_SIZE);

	H->version = TC_VERSION;
	H->spike_boot_count = boots;
	H->ring_size = TC_RING_SIZE;
	H->ring_offset = TC_RING_OFFSET;
	H->timer_assumed_hz = TIMER_ASSUMED_HZ;
	H->spike_version = 3;
	H->build_id = 0x3330304B50534354ULL;   /* ASCII "TCSPK003" */
	H->flags = TC_F_DCACHE_OFF;
	H->magic = TC_MAGIC;                    /* published last */
	g_ring_head = 0;
	shm_publish();
}

void spike_main(void)
{
	struct sb b;
	uint64_t next_hb, probe_deadline;
	uint64_t boot_mtime;
	int phase;

	/*
	 * FIRST, before anything else touches anything: sample mtime.  header_init()
	 * is about to zero the window, so it is stashed in a local and written back
	 * immediately afterwards.  On a warm restart this proves whether the CLINT
	 * kept counting through the reset pulse.
	 */
	boot_mtime = mtime();

	header_init();
	H->mtime_at_boot_lo = (uint32_t)boot_mtime;
	H->mtime_at_boot_hi = (uint32_t)(boot_mtime >> 32);

	H->mhartid = csr_read(mhartid);
	H->misa    = csr_read(misa);
	H->mxstatus = csr_read(0x7c0);
	H->mhcr     = csr_read(0x7c1);

	g_probing_plic_csr = 1;
	H->csr_plic_base = th_read_plic_base();
	g_probing_plic_csr = 0;

	/* Document defect 1 from the run of 2026-08-23: compare one 64-bit ld
	 * against the composed 32-bit pair taken immediately around it. */
	{
		uint64_t lw_a = mtime();
		uint64_t ld64 = rd64_broken_probe(CLINT_MTIME);
		uint64_t lw_b = mtime();
		H->mtime_ld64_raw = ld64;
		H->mtime_lw_pair  = lw_b;
		/* The counter advances a few ticks between the three reads, so compare
		 * structurally: the quirk mirrors the low word into the high word,
		 * which a real mtime value never does at this uptime. */
		if ((uint32_t)(ld64 >> 32) == (uint32_t)ld64 &&
		    (uint32_t)(lw_a >> 32) != (uint32_t)lw_a) {
			H->mtime_ld64_broken = 1;
			H->flags |= TC_F_MTIME_LD64_BAD;
		} else if (ld64 < lw_a || ld64 - lw_a > MTIME_HZ) {
			H->mtime_ld64_broken = 1;      /* not monotone with the lw pair */
			H->flags |= TC_F_MTIME_LD64_BAD;
		}
	}

	g_boot_mtime = mtime();
	g_boot_mcycle = mcycle();
	g_cpu_base_mtime = g_boot_mtime;
	g_cpu_base_mcycle = g_boot_mcycle;

	uart2_init();

	b.len = 0;
	sb_s(&b, "\r\n=== TC K230 little-core spike, boot #"); sb_u(&b, H->spike_boot_count);
	sb_s(&b, " ===");
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "boot mtime=");  sb_x(&b, boot_mtime, 16);
	sb_s(&b, " boot_count="); sb_u(&b, H->spike_boot_count);
	sb_s(&b, " (");           sb_u(&b, udiv64(ticks_to_ns(boot_mtime), 1000000000ULL));
	sb_s(&b, " s of CLINT uptime)");
	sb_emit(&b);

	dram64_probe_run();
	b.len = 0;
	sb_s(&b, "dram64 probe=");  sb_u(&b, H->dram64_probe);
	sb_s(&b, " sd=");           sb_x(&b, TC_DRAM64_PATTERN, 16);
	sb_s(&b, " ld=");           sb_x(&b, ((uint64_t)H->dram64_ld_hi << 32) |
	                                      (uint64_t)H->dram64_ld_lo, 16);
	sb_s(&b, " lw=");           sb_x(&b, ((uint64_t)H->dram64_lw_hi << 32) |
	                                      (uint64_t)H->dram64_lw_lo, 16);
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "mhartid="); sb_u(&b, H->mhartid);
	sb_s(&b, " misa=");   sb_x(&b, H->misa, 16);
	sb_s(&b, " (V=");     sb_u(&b, (H->misa >> 21) & 1ULL);
	sb_s(&b, ") mxstatus="); sb_x(&b, H->mxstatus, 8);
	sb_s(&b, " mhcr=");   sb_x(&b, H->mhcr, 8);
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "csr_plic_base(0xfc1)="); sb_x(&b, H->csr_plic_base, 16);
	sb_s(&b, " trapped="); sb_u(&b, H->probe_trapped);
	sb_emit(&b);

	mailbox_init();
	b.len = 0;
	sb_s(&b, "mailbox dev0 line0: R2M_INTSTS="); sb_x(&b, rd32(R2M_INTSTS), 8);
	sb_s(&b, " M2R_INTSTS=");                    sb_x(&b, rd32(M2R_INTSTS), 8);
	sb_emit(&b);

	/* Arm PLIC context 0 with every source enabled (probe, RESEARCH.md Q2/Q3).
	 * This is time-boxed: after 3 s we prune down to the sources we know,
	 * so the window in which we could steal a Linux interrupt is bounded. */
	/* (A) The guaranteed tick, armed BEFORE the PLIC probe so the jitter
	 * series covers the noisy window too (and is re-zeroed once it ends). */
	clint_tick_init();
	b.len = 0;
	sb_s(&b, "clint tick: mtimecmp="); sb_x(&b, H->clint_mtimecmp_addr, 16);
	sb_s(&b, " period=");              sb_u(&b, H->clint_period_ticks);
	sb_s(&b, " ticks (");              sb_u(&b, CLINT_TICK_US);
	sb_s(&b, " us) ld64=");            sb_x(&b, H->clint_mtimecmp_ld64, 16);
	sb_s(&b, " lw=");                  sb_x(&b, H->clint_mtimecmp_lw, 16);
	sb_s(&b, " broken=");              sb_u(&b, H->clint_mtimecmp_ld64_broken);
	sb_emit(&b);

	plic_enable_all(0);
	csr_set(mie, MIE_MEIE);            /* v3: SET, so MTIE above survives */
	csr_set(mstatus, MSTATUS_MIE);

	timer_init();
	g_hz_base_mtime = mtime();
	g_hz_base_ticks = H->timer_tick_count;

	{
		uint32_t i;
		for (i = 0; i < H->cmu_slots_used; i++) {
			b.len = 0;
			sb_s(&b, "cmu +");    sb_x(&b, H->cmu_reg_off[i], 3);
			sb_s(&b, " set ");    sb_x(&b, H->cmu_bits[i], 8);
			sb_s(&b, " clr ");    sb_x(&b, H->cmu_clr_bits[i], 8);
			sb_s(&b, " : ");      sb_x(&b, H->cmu_before[i], 8);
			sb_s(&b, " -> ");     sb_x(&b, H->cmu_after[i], 8);
			sb_emit(&b);
		}
	}

	b.len = 0;
	sb_s(&b, "rst +");        sb_x(&b, H->rst_reg_off, 3);
	sb_s(&b, " bit0 TIMER0 RW_0: before="); sb_x(&b, H->rst_before, 8);
	sb_s(&b, " in_reset=");   sb_u(&b, H->rst_in_reset_on_entry);
	sb_s(&b, " asserted=");   sb_x(&b, H->rst_asserted, 8);
	sb_s(&b, " after=");      sb_x(&b, H->rst_after, 8);
	sb_s(&b, " pulsed=");     sb_u(&b, H->rst_pulsed);
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "timer clk: cfg54="); sb_x(&b, H->timer_clk_cfg_raw, 8);
	sb_s(&b, " div=");             sb_u(&b, H->timer_src_div);
	sb_s(&b, " src_hz=");          sb_u(&b, H->timer_src_hz);
	sb_s(&b, " load=");            sb_u(&b, g_timer_load_val);
	sb_s(&b, " ver=");             sb_x(&b, H->timer_comp_version, 8);
	sb_emit(&b);

	b.len = 0;
	sb_s(&b, "timer0: ctl="); sb_x(&b, H->timer_ctrl_readback, 8);
	sb_s(&b, " load=");       sb_u(&b, H->timer_load_readback);
	sb_s(&b, " cur=");        sb_x(&b, H->timer_cur_value, 8);
	sb_s(&b, " freerun=");    sb_u(&b, H->dwt_freerun_moved);
	sb_s(&b, " userdef=");    sb_u(&b, H->dwt_userdef_moved);
	sb_s(&b, " running=");    sb_u(&b, H->timer_running);
	sb_emit(&b);

	{
		uint32_t i;
		for (i = 0; i < H->dwt_step_count; i++) {
			b.len = 0;
			sb_s(&b, "  dwt["); sb_u(&b, i);
			sb_s(&b, "] ctl=");  sb_x(&b, H->dwt_dbg[3U * i + 0U], 8);
			sb_s(&b, " load=");  sb_x(&b, H->dwt_dbg[3U * i + 1U], 8);
			sb_s(&b, " cur=");   sb_x(&b, H->dwt_dbg[3U * i + 2U], 8);
			sb_emit(&b);
		}
	}

	b.len = 0;
	sb_s(&b, "mtime ld64=");  sb_x(&b, H->mtime_ld64_raw, 16);
	sb_s(&b, " lw=");         sb_x(&b, H->mtime_lw_pair, 16);
	sb_s(&b, " broken=");     sb_u(&b, H->mtime_ld64_broken);
	sb_emit(&b);

	log_str("plic probe ctx=0\r\n");

	phase = 0;
	probe_deadline = mtime() + MTIME_HZ + MTIME_HZ / 2;   /* 1.5 s */
	next_hb = mtime() + MTIME_HZ;
	H->flags |= TC_F_RUNNING;
	shm_publish();

	for (;;) {
		uint64_t now = mtime();

		/* Poll paths (also active during the probe, so jitter data accrues
		 * even if the PLIC never fires).  Mask MIE so we cannot race the ISR. */
		csr_clear(mstatus, MSTATUS_MIE);
		timer_service(0);
		mailbox_service();
		if (g_plic_armed || g_clint_armed) csr_set(mstatus, MSTATUS_MIE);

		if (phase == 0 && (int64_t)(now - probe_deadline) >= 0) {
			if (H->plic_claim_count) {
				phase = 2;
			} else {
				log_str("plic ctx0 silent, trying ctx1\r\n");
				csr_clear(mstatus, MSTATUS_MIE);
				plic_disable_all(0);
				plic_enable_all(1);
				csr_set(mstatus, MSTATUS_MIE);
				phase = 1;
				probe_deadline = now + MTIME_HZ + MTIME_HZ / 2;  /* +1.5 s */
			}
		} else if (phase == 1 && (int64_t)(now - probe_deadline) >= 0) {
			if (H->plic_claim_count) {
				phase = 2;
			} else {
				csr_clear(mstatus, MSTATUS_MIE);
				plic_disable_all(1);
				csr_clear(mie, MIE_MEIE);   /* v3: MTIE must survive */
				csr_set(mstatus, MSTATUS_MIE);
				g_plic_armed = 0;
				H->flags |= TC_F_PLIC_SILENT | TC_F_TIMER_POLLED;
				phase = 3;
				log_str("plic silent on ctx0 and ctx1: polling mode\r\n");
			}
		}

		if (phase == 2) {
			/* PLIC works.  Prune the enable set back to what we own. */
			uint32_t s;
			csr_clear(mstatus, MSTATUS_MIE);
			plic_disable_all(g_plic_ctx);
			for (s = IPI_SRC_FIRST; s <= IPI_SRC_LAST; s++)
				plic_set_src(g_plic_ctx, s, 1);
			if (H->timer_plic_src) plic_set_src(g_plic_ctx, H->timer_plic_src, 1);
			else H->flags |= TC_F_TIMER_POLLED;
			wr32(PLIC_THRESH(g_plic_ctx), 0);
			csr_set(mstatus, MSTATUS_MIE);
			b.len = 0;
			sb_s(&b, "plic alive ctx=");   sb_u(&b, g_plic_ctx);
			sb_s(&b, " ctxoff=");          sb_x(&b, H->plic_context_base_used, 8);
			sb_s(&b, " first=");           sb_u(&b, H->plic_first_claim_id);
			sb_s(&b, " last=");            sb_u(&b, H->plic_last_claim_id);
			sb_s(&b, " claims=");          sb_u(&b, H->plic_claim_count);
			sb_s(&b, " timer_src=");       sb_u(&b, H->timer_plic_src);
			sb_s(&b, " masked=");          sb_u(&b, H->plic_masked_count);
			sb_emit(&b);
			phase = 3;
		}

		if (phase == 3 && !g_stats_reset_done) {
			g_stats_reset_done = 1;
			clint_stats_reset();
			log_str("clint jitter stats zeroed: steady state starts here\r\n");
		}

		if ((int64_t)(now - next_hb) >= 0) {
			uint64_t dt = now - g_cpu_base_mtime;
			uint64_t dc = mcycle() - g_cpu_base_mcycle;

			/* Pacing.  `now` is honest again in v2 (defect 1), so a plain
			 * += period is right; catch up rather than spin if we fell far
			 * behind. */
			next_hb += MTIME_HZ;
			if ((int64_t)(now - next_hb) >= 0) next_hb = now + MTIME_HZ;

			H->heartbeat_count = H->heartbeat_count + 1;
			H->mtime_last = now;
			H->uptime_ns = ticks_to_ns(now - g_boot_mtime);

			/* dc * MTIME_HZ must not overflow 64 bits, so the window is
			 * rebased every 64 s: 64 * 1.6e9 * 2.7e7 = 2.8e18 < 1.8e19. */
			if (dt) H->cpu_hz_measured = udiv64(dc * MTIME_HZ, dt);
			if (dt >= 64ULL * MTIME_HZ) {
				g_cpu_base_mtime = now;
				g_cpu_base_mcycle = mcycle();
			}

			/* Measured DW timer input clock: dtk ticks means
			 * dtk * (LOAD_COUNT + 1) timer cycles in (now - base) CLINT
			 * ticks.  This proves or refutes timerx_pulse_in = 50 MHz. */
			{
				uint64_t dtk = H->timer_tick_count - g_hz_base_ticks;
				uint64_t dth = now - g_hz_base_mtime;
				if (dtk && dth) {
					uint64_t cyc = dtk * (uint64_t)(g_timer_load_val + 1U);
					H->timer_hz_measured = udiv64(cyc * MTIME_HZ, dth);
				}
				if (dth >= 16ULL * MTIME_HZ) {
					g_hz_base_mtime = now;
					g_hz_base_ticks = H->timer_tick_count;
				}
			}
			H->timer_cur_value = rd32(TIMER_CUR_VALUE);
			H->timer_intr_stat = rd32(TIMER_INTR_STAT);
			if (!H->timer_running && H->timer_cur_value != 0xFFFFFFFFU &&
			    H->timer_cur_value != 0U) {
				H->timer_running = 1;
				H->flags |= TC_F_TIMER_RUNNING;
			}

			b.len = 0;
			sb_s(&b, "alive hart="); sb_u(&b, H->mhartid);
			sb_s(&b, " n=");         sb_u(&b, H->heartbeat_count);
			sb_emit(&b);

			b.len = 0;
			sb_s(&b, "  ticks=");    sb_u(&b, H->timer_tick_count);
			sb_s(&b, " jit_ns min="); sb_u(&b, H->jitter_min_ns);
			sb_s(&b, " max=");        sb_u(&b, H->jitter_max_ns);
			sb_s(&b, " last=");       sb_u(&b, H->jitter_last_ns);
			sb_s(&b, " cpu_hz=");     sb_u(&b, H->cpu_hz_measured);
			sb_s(&b, " db_rx=");      sb_u(&b, H->doorbell_rx_count);
			sb_emit(&b);

			b.len = 0;
			sb_s(&b, "  CLINT n=");   sb_u(&b, H->clint_tick_count);
			sb_s(&b, " jit_ns min="); sb_u(&b, H->clint_jitter_min_ns);
			sb_s(&b, " max=");        sb_u(&b, H->clint_jitter_max_ns);
			sb_s(&b, " last=");       sb_u(&b, H->clint_jitter_last_ns);
			sb_s(&b, " late=");       sb_u(&b, H->clint_late_count);
			sb_s(&b, " isr_ns=");     sb_u(&b, H->clint_isr_ns_max);
			sb_emit(&b);

			{
				uint32_t i;
				b.len = 0;
				sb_s(&b, "  CLINT hist");
				for (i = 0; i < TC_CLINT_BUCKETS; i++) {
					sb_c(&b, ' ');
					if (g_hist_edges_us[i]) { sb_c(&b, '<'); sb_u(&b, g_hist_edges_us[i]); }
					else                     sb_s(&b, ">=");
					sb_c(&b, ':');
					sb_u(&b, H->clint_jitter_hist[i]);
				}
				sb_emit(&b);
			}

			b.len = 0;
			sb_s(&b, "  tmr cur=");   sb_x(&b, H->timer_cur_value, 8);
			sb_s(&b, " ist=");        sb_u(&b, H->timer_intr_stat);
			sb_s(&b, " hz=");         sb_u(&b, H->timer_hz_measured);
			sb_s(&b, " isr=");        sb_u(&b, H->tick_isr_count);
			sb_s(&b, " poll=");       sb_u(&b, H->tick_poll_count);
			sb_s(&b, " src=");        sb_u(&b, H->timer_plic_src);
			sb_emit(&b);
		}
	}
}

/* ------------------------------------------------ layout self-assertions -- */
/* These must match the table in README.md and the struct in little_core.py. */
#define TC_ASSERT_OFF(f, o) \
	_Static_assert(__builtin_offsetof(struct tc_hdr, f) == (o), "tc_hdr." #f)
TC_ASSERT_OFF(magic,                 0x000);
TC_ASSERT_OFF(version,               0x004);
TC_ASSERT_OFF(spike_boot_count,      0x008);
TC_ASSERT_OFF(flags,                 0x00C);
TC_ASSERT_OFF(mhartid,               0x010);
TC_ASSERT_OFF(timer_tick_count,      0x018);
TC_ASSERT_OFF(jitter_min_ns,         0x020);
TC_ASSERT_OFF(jitter_max_ns,         0x028);
TC_ASSERT_OFF(jitter_last_ns,        0x030);
TC_ASSERT_OFF(doorbell_rx_count,     0x038);
TC_ASSERT_OFF(doorbell_tx_count,     0x03C);
TC_ASSERT_OFF(plic_last_claim_id,    0x040);
TC_ASSERT_OFF(plic_claim_count,      0x044);
TC_ASSERT_OFF(plic_context_base_used,0x048);
TC_ASSERT_OFF(heartbeat_ring_head,   0x050);
TC_ASSERT_OFF(trap_count,            0x054);
TC_ASSERT_OFF(trap_mcause,           0x058);
TC_ASSERT_OFF(trap_mepc,             0x060);
TC_ASSERT_OFF(trap_mtval,            0x068);
TC_ASSERT_OFF(misa,                  0x070);
TC_ASSERT_OFF(mxstatus,              0x078);
TC_ASSERT_OFF(mhcr,                  0x080);
TC_ASSERT_OFF(csr_plic_base,         0x088);
TC_ASSERT_OFF(cpu_hz_measured,       0x090);
TC_ASSERT_OFF(mtime_last,            0x098);
TC_ASSERT_OFF(heartbeat_count,       0x0A0);
TC_ASSERT_OFF(timer_load_count,      0x0A8);
TC_ASSERT_OFF(timer_assumed_hz,      0x0AC);
TC_ASSERT_OFF(uptime_ns,             0x0B0);
TC_ASSERT_OFF(ring_size,             0x0B8);
TC_ASSERT_OFF(ring_offset,           0x0BC);
TC_ASSERT_OFF(mailbox_r2m_sts_last,  0x0C0);
TC_ASSERT_OFF(mailbox_err_m2r,       0x0C8);
TC_ASSERT_OFF(mailbox_err_r2m,       0x0CC);
TC_ASSERT_OFF(build_id,              0x0D0);
TC_ASSERT_OFF(probe_trapped,         0x0D8);
TC_ASSERT_OFF(timer_plic_src,        0x0DC);
TC_ASSERT_OFF(plic_first_claim_id,   0x0E0);
TC_ASSERT_OFF(plic_masked_count,     0x0E4);
TC_ASSERT_OFF(plic_seen_bitmap,      0x0E8);
/* --- v2, append-only: every offset above is frozen forever --------------- */
TC_ASSERT_OFF(spike_version,         0x108);
TC_ASSERT_OFF(cmu_slots_used,        0x10C);
TC_ASSERT_OFF(cmu_reg_off,           0x110);
TC_ASSERT_OFF(cmu_bits,              0x120);
TC_ASSERT_OFF(cmu_before,            0x130);
TC_ASSERT_OFF(cmu_after,             0x140);
TC_ASSERT_OFF(timer_cur_value,       0x150);
TC_ASSERT_OFF(timer_intr_stat,       0x154);
TC_ASSERT_OFF(timer_hz_measured,     0x158);
TC_ASSERT_OFF(mtime_ld64_raw,        0x160);
TC_ASSERT_OFF(mtime_lw_pair,         0x168);
TC_ASSERT_OFF(mtime_ld64_broken,     0x170);
TC_ASSERT_OFF(timer_running,         0x174);
TC_ASSERT_OFF(tick_isr_count,        0x178);
TC_ASSERT_OFF(tick_poll_count,       0x180);
TC_ASSERT_OFF(timer_ctrl_readback,   0x188);
TC_ASSERT_OFF(timer_load_readback,   0x18C);
/* --- v3, append-only: every offset above is frozen forever --------------- */
TC_ASSERT_OFF(clint_tick_count,      0x190);
TC_ASSERT_OFF(clint_jitter_min_ns,   0x198);
TC_ASSERT_OFF(clint_jitter_max_ns,   0x1A0);
TC_ASSERT_OFF(clint_jitter_last_ns,  0x1A8);
TC_ASSERT_OFF(clint_jitter_sum_ns,   0x1B0);
TC_ASSERT_OFF(clint_jitter_hist,     0x1B8);
TC_ASSERT_OFF(clint_period_ticks,    0x1F8);
TC_ASSERT_OFF(clint_mtimecmp_addr,   0x200);
TC_ASSERT_OFF(clint_mtimecmp_ld64,   0x208);
TC_ASSERT_OFF(clint_mtimecmp_lw,     0x210);
TC_ASSERT_OFF(clint_mtimecmp_ld64_broken, 0x218);
TC_ASSERT_OFF(clint_late_count,      0x21C);
TC_ASSERT_OFF(clint_isr_ns_max,      0x220);
TC_ASSERT_OFF(clint_isr_ns_last,     0x228);
TC_ASSERT_OFF(clint_stats_reset_tick,0x230);
TC_ASSERT_OFF(cmu_clr_bits,          0x238);
TC_ASSERT_OFF(rst_reg_off,           0x248);
TC_ASSERT_OFF(rst_bits,              0x24C);
TC_ASSERT_OFF(rst_mask_rw,           0x250);
TC_ASSERT_OFF(rst_before,            0x254);
TC_ASSERT_OFF(rst_asserted,          0x258);
TC_ASSERT_OFF(rst_after,             0x25C);
TC_ASSERT_OFF(rst_pulsed,            0x260);
TC_ASSERT_OFF(rst_in_reset_on_entry, 0x264);
TC_ASSERT_OFF(timer_clk_cfg_raw,     0x268);
TC_ASSERT_OFF(timer_src_div,         0x26C);
TC_ASSERT_OFF(timer_src_parent_hz,   0x270);
TC_ASSERT_OFF(timer_src_hz,          0x274);
TC_ASSERT_OFF(timer_comp_version,    0x278);
TC_ASSERT_OFF(dwt_freerun_moved,     0x27C);
TC_ASSERT_OFF(dwt_userdef_moved,     0x280);
TC_ASSERT_OFF(dwt_step_count,        0x284);
TC_ASSERT_OFF(dwt_dbg,               0x288);
TC_ASSERT_OFF(clint_hist_edges_us,   0x2E8);
TC_ASSERT_OFF(mtime_at_boot_lo,      0x308);
TC_ASSERT_OFF(mtime_at_boot_hi,      0x30C);
TC_ASSERT_OFF(dram64_probe,          0x310);
TC_ASSERT_OFF(dram64_ld_lo,          0x314);
TC_ASSERT_OFF(dram64_ld_hi,          0x318);
TC_ASSERT_OFF(dram64_lw_lo,          0x31C);
TC_ASSERT_OFF(dram64_lw_hi,          0x320);
TC_ASSERT_OFF(dram64_slot,           0x328);
TC_ASSERT_OFF(ipc_version,           0x330);   /* v4 block base */
TC_ASSERT_OFF(ipc_stray_d1_r2m,      0x3D0);   /* v5 block base */
/* v7 (TCRNG004) appended the two-word v6 block at 0x400/0x404 for the dev0 R2M
 * stray probe (IPC_SPEC amendments 18/19), so reserved[] starts at 0x408 now.
 * The v3 spike writes nothing in that block; the assertion just tracks it. */
TC_ASSERT_OFF(ipc_stray_d0_r2m,      0x400);
TC_ASSERT_OFF(ipc_stray_d0_r2m_sts,  0x404);
/* v8 (TCRNG005) appended the v7 block at 0x408: the isr/poll split on the
 * inbound doorbell (fix 1) and the L2R_BULK coalescing statistics (fix 2).
 * Same deal - the v3 spike writes none of it, the assertions just track it. */
TC_ASSERT_OFF(ipc_db_rx_isr,         0x408);   /* v7 block base */
TC_ASSERT_OFF(ipc_db_rx_poll,        0x40C);
TC_ASSERT_OFF(ipc_poll_fallback,     0x410);
TC_ASSERT_OFF(ipc_plic_guard_exempt, 0x414);
TC_ASSERT_OFF(ipc_db_coalesced,      0x418);
TC_ASSERT_OFF(ipc_db_bulk_sent,      0x41C);
TC_ASSERT_OFF(ipc_db_prio_sent,      0x420);
TC_ASSERT_OFF(ipc_coal_rings_wake,   0x424);
TC_ASSERT_OFF(ipc_coal_rings_wm,     0x428);
TC_ASSERT_OFF(ipc_coal_rings_age,    0x42C);
TC_ASSERT_OFF(ipc_coal_watermark,    0x430);
TC_ASSERT_OFF(ipc_coal_age_ms,       0x434);
TC_ASSERT_OFF(ipc_coal_max_unrung,   0x438);
TC_ASSERT_OFF(ipc_coal_unrung,       0x43C);
/* v9 (TCRNG006) appends the v8 PLIC-delivery-chain block at 0x440.  The v3
 * spike does not publish any of it - it predates the whole IPC transport - but
 * it shares tc_shared.h, so it keeps guarding the layout. */
TC_ASSERT_OFF(plic_prio_110_before,  0x440);
TC_ASSERT_OFF(plic_pending_word_110, 0x454);
TC_ASSERT_OFF(csr_mie_steady,        0x470);
TC_ASSERT_OFF(ipc_coal_rings_tick,   0x4A0);
/* v10 (TCRNG007) appends the v9 block at 0x4A8: per-critical-section MEIE
 * accounting, the unconditional golden probe, ISR liveness timestamps and the
 * coalescing block counters.  Same deal - the v3 spike publishes none of it and
 * only guards the layout. */
TC_ASSERT_OFF(meie_off_us_site,      0x4A8);
TC_ASSERT_OFF(plic_pending_word_or,  0x4B0);
TC_ASSERT_OFF(ipc_isr_first_ns_lo,   0x4CC);
TC_ASSERT_OFF(ipc_coal_blocks_unrung,0x4E0);
/* v11 (TCRNG008) appends the v10 diagnostic block at 0x4E8 - the dual-base
 * PLIC read, the eight-word sticky pending capture and the one-shot
 * claim-identification window.  The v3 spike publishes none of it and only
 * guards the layout, exactly as it does for the v8/v9 blocks above. */
TC_ASSERT_OFF(plic_pend_csr_base,    0x4E8);
TC_ASSERT_OFF(plic_pending_or,       0x510);
TC_ASSERT_OFF(plic_win_state,        0x558);
TC_ASSERT_OFF(plic_win_ring,         0x570);
TC_ASSERT_OFF(plic_win_new_src,      0x608);
TC_ASSERT_OFF(reserved,              0x610);
_Static_assert(sizeof(struct tc_hdr) == 0x1000, "tc_hdr must be exactly 4 KiB");
_Static_assert(TC_VERSION == 3U, "little_core.py expects version 3");
_Static_assert(CLINT_PERIOD_TICKS == 27000ULL, "1 ms at 27 MHz is 27000 ticks");
_Static_assert(sizeof(((struct tc_hdr *)0)->dwt_dbg) == 3 * TC_DWT_STEPS * 4,
               "dwt_dbg must be TC_DWT_STEPS triples");
