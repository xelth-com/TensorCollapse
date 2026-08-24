/*
 * start.S - K230 little core (T-Head C908, rv64imac) M-mode entry.
 *
 * The core leaves reset in M-mode, MMU off, caches off, at the address held in
 * cpu0_hart_rstvec (0x91102100).  We are linked and loaded at 0x78000000.
 *
 * Init recipe follows nuttx/arch/risc-v/src/k230/k230_hart.c (see RESEARCH.md
 * sec. 4), with ONE deliberate change: MHCR is programmed with the D-cache
 * ENABLE bit (DE, bit 1) CLEAR.  The two C908 cores are not cache coherent
 * (RESEARCH.md sec. 3.5) and this spike runs with the MMU off, so there are no
 * PTE attribute bits available to mark the shared window non-cacheable.
 * Running D-cache-off is the documented, simplest correct option.
 *
 * T-Head cache-op encodings are the ones already reverse engineered in
 * k230_hart.c / U-Boot spl_board_prepare_for_boot().
 */

#define TH_SYNC_B	.long 0x0ff0000f	/* fence iorw, iorw */
#define TH_ICACHE_IALL	.long 0x0100000b
#define TH_DCACHE_CIALL	.long 0x0030000b
#define TH_L2_IALL	.long 0x0170000b
#define TH_SYNC_IS	.long 0x01b0000b

/* T-Head C908 M-mode custom CSRs */
#define CSR_MXSTATUS	0x7c0
#define CSR_MHCR	0x7c1
#define CSR_MCOR	0x7c2
#define CSR_MCCR2	0x7c3
#define CSR_MHINT	0x7c5
#define CSR_MSMPR	0x7f3

	.section .text.init, "ax"
	.global _start
	.type _start, @function
_start:
	/* No interrupts until we say so. */
	csrw	mstatus, zero
	csrw	mie, zero
	csrw	mip, zero

	/* Stack first, so the trap handler is usable as early as possible. */
	lla	sp, _stack_top

	/* Trap vector, direct mode (mtvec[1:0] = 0). */
	lla	t0, _trap_entry
	csrw	mtvec, t0

	/* Scrub whatever the previous occupant (SPL's wfi park loop) left. */
	TH_SYNC_B
	TH_ICACHE_IALL
	TH_DCACHE_CIALL
	TH_L2_IALL
	TH_SYNC_IS

	li	t0, 0x438000		/* MXSTATUS: standard PTE format, MM/UCME */
	csrw	CSR_MXSTATUS, t0
	li	t0, 0x000011fd		/* MHCR: NuttX 0x11ff with DE (bit1) CLEARED */
	csrw	CSR_MHCR, t0
	li	t0, 0x00070013		/* MCOR */
	csrw	CSR_MCOR, t0
	li	t0, 1			/* MSMPR: SMP coherency enable */
	csrw	CSR_MSMPR, t0
	li	t0, 0xe0000009		/* MCCR2: little-core value */
	csrw	CSR_MCCR2, t0
	li	t0, 0x0006e30c		/* MHINT: little-core value */
	csrw	CSR_MHINT, t0
	TH_SYNC_IS

	/* Zero .bss (a warm restart re-enters here over dirty DRAM). */
	lla	t0, _bss_start
	lla	t1, _bss_end
1:	bgeu	t0, t1, 2f
	sd	zero, 0(t0)
	addi	t0, t0, 8
	j	1b
2:
	/* Re-align sp (paranoia) and enter C. */
	lla	sp, _stack_top
	andi	sp, sp, -16
	call	spike_main
3:	wfi
	j	3b
	.size _start, . - _start

/* ------------------------------------------------------------------------- */

	.section .text, "ax"
	.balign 64
	.global _trap_entry
	.type _trap_entry, @function
_trap_entry:
	addi	sp, sp, -144
	sd	ra,   0(sp)
	sd	t0,   8(sp)
	sd	t1,  16(sp)
	sd	t2,  24(sp)
	sd	t3,  32(sp)
	sd	t4,  40(sp)
	sd	t5,  48(sp)
	sd	t6,  56(sp)
	sd	a0,  64(sp)
	sd	a1,  72(sp)
	sd	a2,  80(sp)
	sd	a3,  88(sp)
	sd	a4,  96(sp)
	sd	a5, 104(sp)
	sd	a6, 112(sp)
	sd	a7, 120(sp)

	csrr	a0, mcause
	csrr	a1, mepc
	csrr	a2, mtval
	call	trap_handler		/* returns the mepc to resume at */
	csrw	mepc, a0

	ld	ra,   0(sp)
	ld	t0,   8(sp)
	ld	t1,  16(sp)
	ld	t2,  24(sp)
	ld	t3,  32(sp)
	ld	t4,  40(sp)
	ld	t5,  48(sp)
	ld	t6,  56(sp)
	ld	a0,  64(sp)
	ld	a1,  72(sp)
	ld	a2,  80(sp)
	ld	a3,  88(sp)
	ld	a4,  96(sp)
	ld	a5, 104(sp)
	ld	a6, 112(sp)
	ld	a7, 120(sp)
	addi	sp, sp, 144
	mret
	.size _trap_entry, . - _trap_entry

/* ------------------------------------------------------------------------- */
/* Cache maintenance helpers callable from C (see shm_publish()).             */

	.global th_cache_publish
	.type th_cache_publish, @function
th_cache_publish:
	TH_SYNC_B
	TH_DCACHE_CIALL
	TH_L2_IALL
	TH_SYNC_IS
	ret
	.size th_cache_publish, . - th_cache_publish

/*
 * Probe CSR 0xfc1 (T-Head CSR_PLIC_BASE, RESEARCH.md Q2).  It may not exist,
 * in which case we take an illegal-instruction trap; trap_handler() knows the
 * address of the faulting instruction below and skips it, returning here with
 * a0 untouched.  We therefore pre-load a0 with 0 and set a global marker.
 */
	.global th_read_plic_base
	.type th_read_plic_base, @function
th_read_plic_base:
	li	a0, 0
	.global _plic_base_probe_insn
_plic_base_probe_insn:
	csrr	a0, 0xfc1
	ret
	.size th_read_plic_base, . - th_read_plic_base
