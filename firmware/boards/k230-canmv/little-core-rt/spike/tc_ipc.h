/*
 * tc_ipc.h - TC-IPC v2 window layout, little (RT payload) side.
 *
 * THE CONTRACT IS IPC_SPEC.md (../IPC_SPEC.md, "TC-IPC v2", 2026-08-23,
 * including the "Amendments (2026-08-23)" section).  Every constant below
 * carries the section it comes from.  Nothing here may be changed without
 * changing the spec first: the Linux side (xelixir
 * crates/dno2_agent/src/tc_ipc.rs) hardcodes the same numbers.
 *
 * Physical layout (spec sec. 1):
 *
 *   0x7F00_0000   4 KiB   IPC header + 3 ring descriptors  (this file)
 *   0x7F01_0000  64 KiB   R2L      data   Linux -> little
 *   0x7F02_0000  64 KiB   L2R_PRIO data   little -> Linux
 *   0x7F04_0000   4 MiB   L2R_BULK data   little -> Linux
 *   0x7F44_0000  ~12 MiB  reserved
 *   0x7FF0_0000   1 MiB   spike debug area (tc_shared.h) - untouched
 *
 * Endianness LE, all fields naturally aligned.  Every 64-bit value in the
 * window and in every message is a pair of LE u32 halves (_lo at the lower
 * offset).  Run 3 proved 64-bit sd/ld to NC DRAM is fine (spec sec. 5,
 * amended), so a reader may use either width - the layout is byte-identical.
 * CLINT register accesses stay strictly 32-bit, forever.
 *
 * The v1 spec's header table double-booked offset 0x30 (three 64-bit fault
 * values cannot fit between 0x2C and 0x38).  Amendment 4 redefined the header
 * with no overlaps and that clean table is what this file implements; there is
 * no deviation left to carry.
 */
#ifndef TC_IPC_H
#define TC_IPC_H

#include <stdint.h>

/* ---------------------------------------------------------------- window -- */

#define TCIP_BASE            0x7F000000UL   /* spec sec. 1 */
#define TCIP_HDR_SIZE        0x1000UL       /* header page: hdr + 3 descriptors */

#define TCIP_R2L_OFF         0x00010000U    /* from TCIP_BASE */
#define TCIP_R2L_SIZE        0x00010000U    /*  64 KiB */
#define TCIP_PRIO_OFF        0x00020000U
#define TCIP_PRIO_SIZE       0x00010000U    /*  64 KiB */
#define TCIP_BULK_OFF        0x00040000U
#define TCIP_BULK_SIZE       0x00400000U    /*   4 MiB */

/* Descriptor offsets from TCIP_BASE.  Published in the header (sec. 2) so
 * neither side hardcodes them; 0x40 apart so no two rings share a 64 B line. */
#define TCIP_R2L_DESC_OFF    0x0100U
#define TCIP_PRIO_DESC_OFF   0x0140U
#define TCIP_BULK_DESC_OFF   0x0180U

#define TCIP_MAGIC           0x54434950U    /* the VALUE whose hex digits spell
                                            * "TCIP"; the LE bytes in memory
                                            * read 'P','I','C','T'.  Same
                                            * convention as TC_MAGIC. */
#define TCIP_VERSION         2U             /* spec sec. 2 (amendment 4 kept 2) */
#define TCIP_PROTO_REV       2U             /* HELLO.proto_rev, sec. 8 */
#define TCIP_MAX_MSG         16384U         /* spec sec. 2 / sec. 4 */

/* header flags, sec. 2 + amendment 5 */
#define TCIP_FLAG_LITTLE_UP  (1U << 0)      /* publication barrier */
#define TCIP_FLAG_LINUX_UP   (1U << 1)
#define TCIP_FLAG_FAULT      (1U << 2)      /* payload trapped and parked */

/* little_feature_bits, sec. 2.  Extensions negotiate here, not by version. */
#define TCIP_FEAT_TIMESYNC          (1ULL << 0)  /* answers 0x0004 -> 0x0005 */
#define TCIP_FEAT_LOG_TEXT          (1ULL << 1)  /* emits 0x0003 */
#define TCIP_FEAT_BLOCK_FRAMING     (1ULL << 2)  /* sec. 5 block header */
#define TCIP_FEAT_SYNTH_TELEMETRY   (1ULL << 3)  /* type 0x0010 demo stream */
#define TCIP_FEAT_FAULT_REPORT      (1ULL << 4)  /* 0x0007 + header slots */
#define TCIP_FEAT_HEARTBEAT         (1ULL << 5)  /* little_heartbeat >= 10 Hz */
#define TCIP_FEAT_KEEPALIVE         (1ULL << 6)  /* 100 ms NOP on PRIO */
/* bit 7 was TCIP_FEAT_FAULT_HI_AT_44 in the pre-amendment draft; the clean
 * header made it meaningless.  Never reuse it: a stale Linux build may still
 * test for it.  */
#define TCIP_FEAT_DOORBELL_DEV1     (1ULL << 8)  /* listens on IPI device 1 */

/* ------------------------------------------------------------------ types - */
/* spec sec. 6.  The type space is global across rings and directions. */

#define TCIP_T_NOP           0x0000U
#define TCIP_T_HELLO         0x0001U
#define TCIP_T_HELLO_ACK     0x0002U
#define TCIP_T_LOG_TEXT      0x0003U
#define TCIP_T_TIME_SYNC_REQ 0x0004U
#define TCIP_T_TIME_SYNC_RSP 0x0005U
#define TCIP_T_STATS         0x0006U
#define TCIP_T_FAULT         0x0007U
#define TCIP_T_CTRL_LAST     0x000FU
#define TCIP_T_TC_FIRST      0x0010U         /* TC telemetry range 0x0010..0x00FF */
#define TCIP_T_TC_LAST       0x00FFU
#define TCIP_T_SYNTH         0x0010U         /* v4 demo stream, block-framed */
#define TCIP_T_XLT_FIRST     0x0100U         /* xlt commands 0x0100..0x01FF (spec table) */
#define TCIP_T_XLT_LAST      0x01FFU         /* M1 review fix vs spec: was 0x03FF; bus
                                              * 0x0200.. and GPIO 0x0300.. are SEPARATE
                                              * xelixir ranges. No functional delta in
                                              * v12 (all three ranges are skip+count),
                                              * so the flashed reference stands. */
#define TCIP_T_GPIO_EDGE     0x0300U         /* NOT implemented in v4 */
#define TCIP_T_SKIP          0xFFFFU

/* ------------------------------------------------------------- structures - */

/* Ring descriptor, spec sec. 3.  Padded to 0x40; only 0x00..0x23 is defined. */
struct tcip_desc {
	/* 0x00 */ uint32_t buf_off;        /* from TCIP_BASE            init  */
	/* 0x04 */ uint32_t size;           /* power of two              init  */
	/* 0x08 */ uint32_t head;           /* bytes produced         producer */
	/* 0x0C */ uint32_t tail;           /* bytes consumed         consumer */
	/* 0x10 */ uint32_t dropped_msgs;   /*                        producer */
	/* 0x14 */ uint32_t doorbell_sent;  /*                        producer */
	/* 0x18 */ uint32_t doorbell_rcvd;  /*                        consumer */
	/* 0x1C */ uint32_t consumer_state; /* 0 draining, 1 blocked  consumer */
	/* 0x20 */ uint32_t dropped_bytes;  /*                        producer */
	/* 0x24 */ uint32_t reserved[7];
};

/*
 * Window header, spec sec. 2 as redefined by amendment 4: descriptor offsets
 * moved up to 0x28..0x33 and the fault block moved down to 0x34..0x4F, so
 * nothing overlaps and every 64-bit value keeps its lo/hi pair.
 */
struct tcip_hdr {
	/* 0x00 */ uint32_t magic;
	/* 0x04 */ uint16_t version;
	/* 0x06 */ uint16_t flags;
	/* 0x08 */ uint32_t little_boot_count;
	/* 0x0C */ uint32_t linux_session_count;
	/* 0x10 */ uint32_t little_feature_lo;
	/* 0x14 */ uint32_t little_feature_hi;
	/* 0x18 */ uint32_t linux_feature_lo;
	/* 0x1C */ uint32_t linux_feature_hi;
	/* 0x20 */ uint32_t max_msg;
	/* 0x24 */ uint32_t little_heartbeat;
	/* 0x28 */ uint32_t r2l_desc_off;
	/* 0x2C */ uint32_t l2r_prio_desc_off;
	/* 0x30 */ uint32_t l2r_bulk_desc_off;
	/* 0x34 */ uint32_t trap_count;
	/* 0x38 */ uint32_t mcause_lo;
	/* 0x3C */ uint32_t mcause_hi;
	/* 0x40 */ uint32_t mepc_lo;
	/* 0x44 */ uint32_t mepc_hi;
	/* 0x48 */ uint32_t mtval_lo;
	/* 0x4C */ uint32_t mtval_hi;
	/* 0x50 */ uint8_t  reserved[TCIP_R2L_DESC_OFF - 0x50];
};

/* Message header, spec sec. 4.  Never straddles the end of a ring: every
 * record is padded to 8 and every ring size is a power of two >= 64 KiB. */
struct tcip_msg_hdr {
	/* 0x00 */ uint16_t len;            /* payload bytes, 0 < len <= max_msg */
	/* 0x02 */ uint16_t type;
	/* 0x04 */ uint32_t seq;            /* per-ring, ATTEMPT-monotonic */
};

/* Block header, spec sec. 5.  Exactly 24 bytes, immediately after the message
 * header, followed by n_samples * n_ch * sizeof(fmt) interleaved samples. */
struct tcip_block_hdr {
	/* 0x00 */ uint32_t t0_lo;          /* CLINT mtime of sample 0 */
	/* 0x04 */ uint32_t t0_hi;
	/* 0x08 */ uint32_t period_ticks;   /* mtime ticks between samples */
	/* 0x0C */ uint32_t n_samples;      /* per channel */
	/* 0x10 */ uint8_t  n_ch;           /* 1..8, interleaved */
	/* 0x11 */ uint8_t  fmt;            /* TCIP_FMT_* */
	/* 0x12 */ uint16_t ch_map;         /* bit i = logical channel i present */
	/* 0x14 */ uint32_t seq_block;      /* per-stream, monotonic, never reset */
};

#define TCIP_FMT_U16LE  0U
#define TCIP_FMT_I16LE  1U
#define TCIP_FMT_U32LE  2U
#define TCIP_FMT_I32LE  3U
#define TCIP_FMT_F32LE  4U

/*
 * HELLO payload, spec sec. 8 (byte-exact per amendment 2): 92 bytes, all LE
 * u32 except the trailing tag, off-then-size, ring order bulk -> prio -> r2l.
 */
struct tcip_hello {
	/* 0x00 */ uint32_t proto_rev;
	/* 0x04 */ uint32_t build_id;
	/* 0x08 */ uint32_t boot_count;
	/* 0x0C */ uint32_t timebase_hz_nominal;   /* 27000000 nominal; Linux FITS it */
	/* 0x10 */ uint32_t mtime_lo;              /* stamped at hello send */
	/* 0x14 */ uint32_t mtime_hi;
	/* 0x18 */ uint32_t l2r_bulk_off;
	/* 0x1C */ uint32_t l2r_bulk_size;
	/* 0x20 */ uint32_t l2r_prio_off;
	/* 0x24 */ uint32_t l2r_prio_size;
	/* 0x28 */ uint32_t r2l_off;
	/* 0x2C */ uint32_t r2l_size;
	/* 0x30 */ uint32_t max_msg;
	/* 0x34 */ uint32_t feature_lo;
	/* 0x38 */ uint32_t feature_hi;
	/* 0x3C */ char     build_tag[32];
};                                             /* 0x5C = 92 bytes */

/*
 * TIME_SYNC, spec sec. 8 with the amendment-8 field names.  REQ is Linux's
 * CLOCK_MONOTONIC_RAW stamp; RESP is the little core's mtime at REQ receipt
 * and at RESP send.  The payload never interprets mono_ns - it is echoed
 * nowhere and read only by Linux - but the layout is declared here so both
 * sides assert the same 12/20 bytes.
 */
struct tcip_tsync_req {
	/* 0x00 */ uint32_t token;
	/* 0x04 */ uint32_t mono_ns_lo;      /* Linux CLOCK_MONOTONIC_RAW at TX */
	/* 0x08 */ uint32_t mono_ns_hi;
};                                       /* 12 bytes */

struct tcip_tsync_rsp {
	/* 0x00 */ uint32_t token;
	/* 0x04 */ uint32_t rx_ticks_lo;     /* mtime at doorbell-ISR entry */
	/* 0x08 */ uint32_t rx_ticks_hi;
	/* 0x0C */ uint32_t tx_ticks_lo;     /* mtime immediately before publish */
	/* 0x10 */ uint32_t tx_ticks_hi;
};                                       /* 20 bytes */

/*
 * FAULT payload (type 0x0007).  Spec sec. 9 mandates the message but not its
 * body; this is the little side's definition and is advertised by
 * TCIP_FEAT_FAULT_REPORT.  Identical information to the header slots, so a
 * consumer that missed the message can still read it out of the header.
 */
struct tcip_fault {
	/* 0x00 */ uint32_t trap_count;
	/* 0x04 */ uint32_t mcause_lo;
	/* 0x08 */ uint32_t mcause_hi;
	/* 0x0C */ uint32_t mepc_lo;
	/* 0x10 */ uint32_t mepc_hi;
	/* 0x14 */ uint32_t mtval_lo;
	/* 0x18 */ uint32_t mtval_hi;
	/* 0x1C */ uint32_t mtime_lo;
	/* 0x20 */ uint32_t mtime_hi;
};                                  /* 36 bytes */

/* --------------------------------------------------------------- doorbell - */
/*
 * spec sec. 7 as rewritten by AMENDMENTS 18 and 19, measured on silicon by the
 * Linux side on 2026-08-24.  Amendment 13's *directional* reading of the two
 * halves is SUPERSEDED, and the truth is simpler and less symmetric than either
 * of the two maps we tried:
 *
 *   - ONLY THE M2R HALF OF A DEVICE HAS A PLIC OUTPUT AT ALL.  dev0 R2M, with
 *     line 0 enabled and its INTSTS counter provably moving, pends NOTHING in
 *     sources 0..255 for either core.  The R2M halves are poll-only counters.
 *   - An M2R half raises PLIC source 109 + devn, and that source belongs to
 *     WHICHEVER CORE ENABLED IT IN ITS OWN PLIC CONTEXT.  There is no hardware
 *     notion of "the little core's half" or "Linux's half": the listener is
 *     decided entirely by PLIC enables.
 *   - AMENDMENT 19: INTEN is written by the CONSUMER.  A half whose own INTEN
 *     is 0 still COUNTS in INTSTS but never pulls the device's interrupt
 *     output.  So the side that wants to be woken writes INTEN; the side that
 *     rings writes INTSET and nothing else.
 *
 * That is also the honest post-mortem of v5/v6: there were TWO independent
 * faults, and fixing one at a time could never work.  v5 rang the wrong LINE
 * (value 0x1 = line 1, which no INTEN enabled - amendment 16); v6 fixed the
 * line and still rang the wrong HALF (dev0 R2M, which has no PLIC output at
 * all).  v6's line fix is CONFIRMED CORRECT on the outbound counter path; it
 * was simply not sufficient.
 *
 * So v7's map is:
 *
 *   little -> Linux : device 2, M2R half.  We INTSET 0x91104054 (value 0x0)
 *                     and NOTHING else on that device.  Linux acks INTCLR
 *                     0x91104058, reads INTSTS 0x9110405C / INTERR 0x91104060,
 *                     owns INTEN 0x91104050, and claims PLIC source 111.
 *                     Their proof run: 200 INTSETs = 200 IRQs = 200 acks, 0
 *                     spurious, doorbell -> userspace wake median 55.4 us.
 *   Linux -> little : device 1, M2R half - UNCHANGED since v5.  Linux INTSETs
 *                     0x9110402C; we ack INTCLR 0x91104030, poll INTSTS
 *                     0x91104034, own INTEN 0x91104028 (we are the consumer),
 *                     and claim PLIC source 110.
 *
 * Half layout is unchanged and still confirmed against RESEARCH.md sec. 3.2
 * (vendor ipcm + NuttX k230_ipi.h) and amendment 1: device stride 0x28; the
 * M2R half starts at dev_base + 0x00 and the R2M half at dev_base + 0x14;
 * within a half,
 *      +0x00 INTEN   +0x04 INTSET   +0x08 INTCLR   +0x0C INTSTS   +0x10 INTERR
 *
 * The three halves we do not own - dev1 R2M (v4's inbound), dev0 M2R (v3/v4's
 * outbound and the spike's self-interrupt) and dev0 R2M (v5/v6's outbound) -
 * are kept as #defines because payload_ring.c reads their INTSTS as READ-ONLY
 * stray probes, so a peer still built against an older map is visible rather
 * than silently unheard.  v7 never WRITES any of them.
 */
#define TCIP_IPI_BASE(n)    (0x91104000UL + 0x28UL * (n))
#define TCIP_IPI_LINE       0U

/*
 * Value written to INTSET / INTCLR: the LINE NUMBER, 0..15.  NOT a bitmask.
 * Line 0 is a perfectly valid line, and its value is therefore 0x0.
 *
 * SETTLED FROM SOURCES, 2026-08-24 (RESEARCH.md, "Mailbox->PLIC link", sec. B
 * and C; IPC_SPEC amendment 6 final form).  NuttX k230_ipi.h:53-70 states it
 * outright - "The Set/Clear registers accepts values from 0..15 for 16 IPI
 * lines" - and k230_ipi.c:155 writes the bare line number.  The vendor RT-Smart
 * driver clinches it: platform_riscv_rtsmart.c:69-71 clears with all sixteen
 * values 0..15 in a loop, which is only meaningful if the value is an index.
 * Both vendor ends then ring with value 0 (platform_riscv_linux.c:22-25,
 * platform_riscv_rtsmart.c:25): line 0, the line everybody uses.
 *
 * THIS WAS THE v5 BUG (amendment 16).  v5 defined the value as (1 << line) =
 * 0x1, which under the real encoding is LINE 1, while INTEN's per-line enable
 * mask (see below) only ever enabled LINE 0.  An unenabled line still counts in
 * INTSTS - which is exactly why the transport always worked - but contributes
 * nothing to the device's interrupt output, so the PLIC input never asserted.
 * v5's INTSTS reading 0x08 -> 0x0C is line 1's 2-bit counter going 2 -> 3, i.e.
 * already saturated.  See RESEARCH.md sec. D.
 *
 * TCIP_IPI_LINE_MASK is a DIFFERENT thing and is only ever used as
 * (mask << 16) inside an INTEN value.  Never write it to INTSET/INTCLR.
 */
#define TCIP_IPI_VAL        TCIP_IPI_LINE           /* INTSET/INTCLR value: 0x0 */
#define TCIP_IPI_LINE_MASK  (1U << TCIP_IPI_LINE)   /* INTEN only, as mask << 16 */
#define TCIP_IPI_LINES      16U          /* INTSTS: 2-bit counter per line */

/* device 0, M2R half - v3/v4's outgoing doorbell.  ABANDONED by v5: this half
 * interrupts the LITTLE core, so writing INTSET here only rings ourselves.
 * INTSTS is read as a stray probe; nothing here is ever written. */
#define TCIP_D0_M2R_INTEN   (TCIP_IPI_BASE(0) + 0x00UL)   /* 0x91104000 */
#define TCIP_D0_M2R_INTSET  (TCIP_IPI_BASE(0) + 0x04UL)   /* 0x91104004, v4 only */
#define TCIP_D0_M2R_INTCLR  (TCIP_IPI_BASE(0) + 0x08UL)   /* 0x91104008 */
#define TCIP_D0_M2R_INTSTS  (TCIP_IPI_BASE(0) + 0x0CUL)   /* 0x9110400C, probe */
#define TCIP_D0_M2R_INTERR  (TCIP_IPI_BASE(0) + 0x10UL)   /* 0x91104010 */

/* device 0, R2M half - v5/v6's outgoing doorbell.  ABANDONED by v7: R2M halves
 * have no PLIC output at all (amendment 18), so INTSET here counts and is never
 * heard.  INTSTS is read as a stray probe; nothing here is ever written - in
 * particular INTEN 0x91104014 is NOT written any more, because enabling is the
 * consumer's job (amendment 19) and there is no consumer on an R2M half. */
#define TCIP_D0_R2M_INTEN   (TCIP_IPI_BASE(0) + 0x14UL)   /* 0x91104014, v6 only */
#define TCIP_D0_R2M_INTSET  (TCIP_IPI_BASE(0) + 0x18UL)   /* 0x91104018, v5/v6 rang */
#define TCIP_D0_R2M_INTCLR  (TCIP_IPI_BASE(0) + 0x1CUL)   /* 0x9110401C */
#define TCIP_D0_R2M_INTSTS  (TCIP_IPI_BASE(0) + 0x20UL)   /* 0x91104020, probe */
#define TCIP_D0_R2M_INTERR  (TCIP_IPI_BASE(0) + 0x24UL)   /* 0x91104024 */

/* device 1, M2R half - OUR INCOMING DOORBELL, unchanged since v5.  We are the
 * CONSUMER here, so INTEN 0x91104028 is ours to write (amendment 19). */
#define TCIP_D1_M2R_INTEN   (TCIP_IPI_BASE(1) + 0x00UL)   /* 0x91104028, ours */
#define TCIP_D1_M2R_INTSET  (TCIP_IPI_BASE(1) + 0x04UL)   /* 0x9110402C, Linux rings */
#define TCIP_D1_M2R_INTCLR  (TCIP_IPI_BASE(1) + 0x08UL)   /* 0x91104030, we ack */
#define TCIP_D1_M2R_INTSTS  (TCIP_IPI_BASE(1) + 0x0CUL)   /* 0x91104034, we poll */
#define TCIP_D1_M2R_INTERR  (TCIP_IPI_BASE(1) + 0x10UL)   /* 0x91104038 */

/* device 1, R2M half - v4's incoming doorbell.  ABANDONED by v5: this half
 * interrupts LINUX, so a doorbell Linux writes here never reaches us.  INTSTS
 * is read as a stray probe; nothing here is ever written. */
#define TCIP_D1_R2M_INTEN   (TCIP_IPI_BASE(1) + 0x14UL)   /* 0x9110403C */
#define TCIP_D1_R2M_INTSET  (TCIP_IPI_BASE(1) + 0x18UL)   /* 0x91104040, v4 only */
#define TCIP_D1_R2M_INTCLR  (TCIP_IPI_BASE(1) + 0x1CUL)   /* 0x91104044 */
#define TCIP_D1_R2M_INTSTS  (TCIP_IPI_BASE(1) + 0x20UL)   /* 0x91104048, probe */
#define TCIP_D1_R2M_INTERR  (TCIP_IPI_BASE(1) + 0x24UL)   /* 0x9110404C */

/*
 * device 2, M2R half - OUR OUTGOING DOORBELL in v7 (amendments 18 + 19).
 *
 * The ONLY register of this device the payload ever touches is INTSET, and it
 * touches it with a single `sw zero`.  Everything else here belongs to LINUX,
 * which is the consumer: it writes INTEN (0x00010003 then 0x00010001), acks
 * INTCLR, reads INTSTS/INTERR, and enables PLIC source 111 in its own context.
 * We must not write INTEN 0x91104050 - a producer that enables a half it does
 * not consume is exactly the mistake v6 made on dev0 R2M - and we must not
 * enable source 111 in OUR PLIC context, or we would claim Linux's doorbell
 * (the same self-interrupt the spike suffered on 109).
 */
#define TCIP_D2_M2R_INTEN   (TCIP_IPI_BASE(2) + 0x00UL)   /* 0x91104050, LINUX'S */
#define TCIP_D2_M2R_INTSET  (TCIP_IPI_BASE(2) + 0x04UL)   /* 0x91104054, WE ring */
#define TCIP_D2_M2R_INTCLR  (TCIP_IPI_BASE(2) + 0x08UL)   /* 0x91104058, Linux acks */
#define TCIP_D2_M2R_INTSTS  (TCIP_IPI_BASE(2) + 0x0CUL)   /* 0x9110405C, Linux reads */
#define TCIP_D2_M2R_INTERR  (TCIP_IPI_BASE(2) + 0x10UL)   /* 0x91104060, diagnostic */

/*
 * INTEN.  AMENDMENT 19: THIS IS THE CONSUMER'S REGISTER.  A half whose own
 * INTEN is 0 still counts doorbells in INTSTS, but never pulls the device's
 * interrupt output - so writing INTEN on a half you only PRODUCE into achieves
 * nothing, and writing it on a half somebody else consumes is interference.
 * v7 therefore writes INTEN on EXACTLY ONE half: dev1 M2R, the one it consumes.
 * The outbound half's INTEN (dev2 M2R, 0x91104050) is Linux's to write, and
 * the payload never stores to that address.
 *
 * The real bit layout, from NuttX k230_ipi.h:53-70 - the only place any tree
 * writes it down, and it overrides the vendor's misleading macro names
 * (INTR_RAW_EN_EABLE / INTR_EN_EABLE).  RESEARCH.md sec. B:
 *
 *   bits 31..16  PER-LINE ENABLE MASK - bit 16+L enables line L
 *   bit  1       reset all line counters to zero (held at zero while set)
 *   bit  0       DEVICE interrupt enable - the gate onto PLIC source 109+devn
 *
 * AMENDMENT 14 IS HALF RETRACTED (amendment 17).  Its measured half stands:
 * bit 1 really is a counter reset, 0x00010003 really does hold INTSTS at zero
 * while doorbells keep arriving.  Its inferred half - "there is no per-line
 * enable bit at all; bit 16 is the device IRQ enable and that is the whole of
 * it" - is WRONG and is withdrawn.  Bit 16 is LINE 0's enable; bit 0 is the
 * device gate.  That per-line mask is precisely the bit v5 never set for the
 * line it rang.
 *
 * THE BYTES ARE UNCHANGED from v5: 0x00010003 / 0x00010001.  For line 0 the old
 * accidental expression and the correct one evaluate identically; only the
 * meaning changed, to (line-0 enable) | (counter reset) | (device enable).
 * These are also literally NuttX's and RT-Smart's own values (k230_ipi.c:127-129
 * with k230_rptun.c:94-95 RPTUN_IPI_LINE 0; platform_riscv_rtsmart.c:74-75).
 * Keep the reset-then-enable two-write idiom exactly as it is.
 *
 * v6 wrote it to BOTH the half it consumed (dev1 M2R) and the half it produced
 * into (dev0 R2M), mirroring the vendor ends.  v7 DROPS the produce-half write:
 * amendment 19 says the enable belongs to the listener, and the vendor drivers
 * only look symmetric because each of them consumes one half and produces into
 * the other half OF THE SAME DEVICE.
 */
#define TCIP_INTEN_RESET    ((TCIP_IPI_LINE_MASK << 16) | (1U << 1) | (1U << 0))
#define TCIP_INTEN_STEADY   ((TCIP_IPI_LINE_MASK << 16) | (1U << 0))

/* PLIC sources the IPI block is wired to (spec sec. 7 / sec. 10).  The source
 * is PER DEVICE - not per line, not per direction:
 *
 *     PLIC source = 109 + devn
 *
 * (NuttX k230_ipi.c:18 K230_IRQ_IPI0 = MEXT+16+93; vendor ipcm_platform.h:32-35
 * IRQN_MAILBOX_CPUATOCPUB_{0..3} = 109..112; k230.dtsi:217-224 lists exactly
 * those four cells.  RESEARCH.md sec. A/B.)  Amendment 18 adds the missing
 * half of that rule: the output exists only on the M2R half, and the source
 * belongs to whichever core enabled it in its own PLIC context.  So:
 *
 *   109  dev0 M2R - spike-era / v3's self-interrupt.  RESERVED, unused now.
 *   110  dev1 M2R - OUR INBOUND.  Enabled in context 0, ours to claim.
 *   111  dev2 M2R - LINUX'S INBOUND, i.e. the doorbell WE ring.  LINUX enables
 *                   and claims it; we must NOT enable it in context 0.
 *   112  dev3 M2R - unused.
 *
 * We enable 109, 110 and 112 - every IPI source EXCEPT Linux's - so a peer
 * ringing a stale device is still heard and counted by ipc_plic_src_count[]
 * rather than vanishing, while 111 is left strictly alone. */
#define TCIP_IPI_SRC_FIRST  109U
#define TCIP_IPI_SRC_LAST   112U
#define TCIP_IPI_SRC_N      (TCIP_IPI_SRC_LAST - TCIP_IPI_SRC_FIRST + 1U)
#define TCIP_IPI_SRC_IN     110U        /* dev1 M2R, we claim this one */
#define TCIP_IPI_SRC_LINUX  111U        /* dev2 M2R, Linux's - never enable here */

/* Consecutive PLIC claims of one IPI source that drain no doorbell from the
 * half we own before that source is masked.  A stuck level on a half we do not
 * own cannot be acked, so without this the claim loop would spin forever; a genuine burst never produces more than one or two dry claims
 * in a row (a drain takes every coalesced doorbell at once). */
#define TCIP_PLIC_DRY_LIMIT 16U

/* ----------------------------------------------- v8: guard exemption ------ *
 * AMENDMENT 21.  The dry-claim guard above exists for a source we cannot ack -
 * a half we do not own, stuck at level, which would spin the claim loop.  It
 * must NEVER be applied to the ONE source we do own, TCIP_IPI_SRC_IN (110):
 * a dry claim there is a RACE, not a stuck level.  The mailbox line is LEVEL
 * (amendment 20), so anything that drains the counter - the fallback poll, or
 * an earlier iteration of the same claim loop - deasserts the line, and the
 * claim that was already in flight then finds nothing.  Masking 110 for that
 * would take our own doorbell away for the rest of the run, silently, which is
 * exactly the failure this payload must never have.  Dry claims on 110 are
 * counted in ipc_plic_guard_exempt and otherwise ignored.
 */
#define TCIP_PLIC_GUARD_EXEMPT_SRC  TCIP_IPI_SRC_IN

/* ------------------------------------------- v8: poll is a FALLBACK -------- *
 * Fix 1.  Up to v7 the main loop drained the inbound INTSTS counter on every
 * iteration (<= 1 ms) with mie.MEIE masked, so it beat the ISR to the counter
 * essentially always; with a LEVEL-triggered source (amendment 20) that
 * retracts the PLIC request before it can be claimed, and the external trap is
 * simply never taken - which is precisely what the phase-2 run measured
 * (doorbell_rx climbing, plic_claim_count == 0).
 *
 * v8 makes the ISR the owner of the counter and ARMS the poll only when the
 * IRQ path has demonstrably failed:
 *
 *   - source 110 was masked (should now be impossible, see amendment 21), or
 *   - no ISR-drained doorbell in the first TCIP_POLL_ARM_MS after boot, or
 *   - no ISR-drained doorbell for TCIP_POLL_STALL_MS.
 *
 * Both bounds sit far above the 100 ms keepalive cadence, so in a healthy run
 * the poll never touches the counter at all and ipc_db_rx_poll stays 0.  The
 * rest of the main-loop service (R2L drain, stray probe, INTERR mirrors) is
 * unconditional as before: it races nothing, and it is what keeps the
 * transport alive while the fallback is disarmed.
 */
#define TCIP_POLL_ARM_MS    250U
#define TCIP_POLL_STALL_MS  250U

/* ------------------------------------ v8: L2R_BULK doorbell coalescing ----- *
 * Fix 2, IPC_SPEC sec. 7's producer rule, finally implemented.  v7 rang the
 * doorbell for EVERY bulk block whenever the consumer said it was blocked
 * (~118/s, 1.67 % of a Linux core in the agent).  The spec's rule is:
 *
 *   (a) consumer_state == blocked AND the ring went empty -> non-empty:
 *       ring.  This is the lost-wakeup protocol and is kept verbatim.
 *   (b) otherwise ring once the unrung byte count reaches the watermark,
 *   (c) or once the OLDEST unrung byte is older than the age bound.
 *   Between doorbells the producer just publishes head.
 *
 * L2R_PRIO is untouched: it rings on every message (sec. 7 consumer-priority
 * rule), so control latency stays IRQ-fast.
 *
 * The decision itself is coal_decide() in payload_ring.c - pure, no MMIO, no
 * globals - and little_core.py mirrors it under `selftest`.
 */
#define TCIP_COAL_WATERMARK  32768U      /* bytes of unrung L2R_BULK payload */
/*
 * v9 item (b): 10 -> 75 ms, at the consuming team's request and with their
 * stated latency budget (+50..100 ms on BULK; PRIO is untouched and still
 * rings on every message, so control latency does not move at all).
 *
 * WHY 10 MS BOUGHT NOTHING.  The synthetic stream flushes a block roughly
 * every 8.3 ms on silicon (v8 run: 88137 blocks in ~12 min).  An age bound of
 * 10 ms is therefore shorter than 1.2 block periods: the oldest unrung byte
 * ages past the bound before the second block of the batch is even produced,
 * and the measured yield was 1.10 blocks per wake - a rounding error against
 * one doorbell per block.  Coalescing was ON and doing nothing, because the
 * bound was set at the same order of magnitude as the thing it was meant to
 * batch.
 *
 * AT 75 MS the arithmetic works out to 75 / 8.3 = 9.0 blocks per wake and
 * 1000 / 75 = 13.3 consumer wakes per second, down from ~120.  Rule (b) still
 * cannot fire in this workload - 9 blocks is 9 * 80 = 720 B of payload against
 * a 32 KiB watermark - so ipc_coal_rings_age should own essentially the whole
 * run and ipc_coal_rings_wm should stay 0.  Rule (a)'s idle bound follows the
 * age bound (below) to 150 ms, which is 18 block periods: in steady state it
 * cannot arm either, so ipc_coal_rings_wake should be a handful of events at
 * start-up and after any genuine pause, and nothing more.
 *
 * WORST-CASE ADDED LATENCY for a BULK byte is still TCIP_COAL_AGE_MS plus one
 * main-loop iteration (the age sweep runs at the 1 ms tick), i.e. <= 76 ms,
 * inside the budget we were given.
 */
#define TCIP_COAL_AGE_MS     75U         /* age bound on the oldest unrung byte */

/*
 * WHEN RULE (a) IS OFFERED AT ALL.
 *
 * Rule (a) is a WAKE, and taken unconditionally it cancels the whole feature:
 * Linux drains BULK to empty and re-parks between our ~8.3 ms blocks, so every
 * single block is an empty -> non-empty transition against a blocked consumer
 * and v8 would ring exactly as often as v7 did.  The transition test is also
 * the "naive rule" IPC_SPEC sec. 7 explicitly calls racy and REPLACES with the
 * consumer_state handshake - and that handshake is what makes deferral safe:
 * the consumer publishes consumer_state = 1, fences, re-reads head and unparks
 * itself if the ring is non-empty.  Nothing is lost by not ringing; the wait is
 * bounded by rule (c) at TCIP_COAL_AGE_MS.
 *
 * So rule (a) is offered only for a stream that genuinely STARTED or RESUMED:
 * no BULK doorbell for longer than this.  Two age bounds, not one, so ordinary
 * tick jitter around the block cadence cannot re-arm it and drag the rate back
 * to one doorbell per block.  At the v9 age bound this is 150 ms, i.e. 18
 * block periods - comfortably out of reach of jitter.  In steady state rules (b)/(c) own the decision;
 * after a pause the first block still wakes the consumer immediately.
 *
 * The payload publishes ipc_coal_rings_wake / _wm / _age so the split is
 * measured on silicon rather than argued about here.
 */
#define TCIP_COAL_WAKE_IDLE_MS  (2U * TCIP_COAL_AGE_MS)

/* coal_decide() return codes / doorbell reasons */
#define TCIP_COAL_NONE  0U
#define TCIP_COAL_WAKE  1U               /* rule (a) */
#define TCIP_COAL_WM    2U               /* rule (b) */
#define TCIP_COAL_AGE   3U               /* rule (c) */

/* ring_send2() doorbell policy */
#define TCIP_DB_NEVER    0U
#define TCIP_DB_ALWAYS   1U              /* L2R_PRIO */
#define TCIP_DB_COALESCE 2U              /* L2R_BULK */

/* ------------------------------------------------------- telemetry (v4) --- */
/*
 * The synthetic demo stream, so xelixir can prove their intake path end to end
 * before a single wire is soldered.  4 channels x u16 x 1 kS/s, block-framed
 * per sec. 5 on L2R_BULK.  The producer rule is the spec's ("4 KiB target,
 * flush early after 10 ms"); at 8 B per sample-time the 10 ms flush always
 * fires first, giving 10 samples/block, 100 blocks/s, ~8 KB/s.  Modest on
 * purpose: v4 is about correctness, not throughput.
 */
#define TCIP_TEL_TYPE        TCIP_T_SYNTH
#define TCIP_TEL_NCH         4U
#define TCIP_TEL_FMT         TCIP_FMT_U16LE
#define TCIP_TEL_CHMAP       0x000FU
#define TCIP_TEL_TARGET_BYTES 4096U       /* spec sec. 5 target */
#define TCIP_TEL_FLUSH_TICKS 10U          /* spec sec. 5 "flush early after 10 ms" */
#define TCIP_TEL_MAX_SAMPLES (TCIP_TEL_TARGET_BYTES / (TCIP_TEL_NCH * 2U))  /* 512 */

#endif /* TC_IPC_H */
