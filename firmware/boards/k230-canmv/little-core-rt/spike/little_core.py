#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
little_core.py v11 (TCRNG008) - Linux-side control for the K230 little-core
(CPU0) payloads.  Parses v1..v10 debug headers; the on-disk layout is
append-only, so an old payload under this script still decodes and says so.  It
also speaks TC-IPC v2 (../IPC_SPEC.md) well enough to exercise the transport
with no Rust agent present.

v11 vs v10 - A DIAGNOSTIC REVISION.  No transport behaviour changed on either
side.  The v10 payload run was green on every criterion it owned and the
inbound external trap STILL never fired, while its new sticky OR showed the
little core watching sources 114 / 121 / 127 pend on the very word whose bit 14
Linux reads as SET.  The same physical address reads differently from the two
cores, and this script now renders the three instruments that separate the two
explanations - a per-hart PLIC ALIAS (theory A) or a second PLIC instance with
its own SOURCE NUMBERING (theory B) - plus the third answer, that the line is
not routed to this hart at all (theory C).  See spike/README.md 10.15 and the
2026-08-24 addendum in ../RESEARCH.md.

v7 vs v6 - THE OUTBOUND DOORBELL MOVED TO dev2 M2R (IPC_SPEC amendments 18 and
19, measured on the board on 2026-08-24).  Two facts, both from silicon:

  - ONLY M2R HALVES HAVE A PLIC OUTPUT.  dev0 R2M with line 0 enabled and its
    counter provably moving pends NOTHING in sources 0..255 for either core.
    R2M halves are poll-only counters.  Amendment 13's directional reading is
    superseded: the source is 109 + devn on the M2R half, and it belongs to
    whichever core enabled it in ITS OWN PLIC context.
  - INTEN IS WRITTEN BY THE CONSUMER.  A half whose own INTEN is 0 counts but
    never asserts.  So the listener writes INTEN; the ringer writes INTSET and
    nothing else.

So the payload now rings dev2 M2R INTSET 0x91104054 and LINUX is the consumer
there: this script (standing in for the driver) writes INTEN 0x91104050, reads
INTSTS 0x9110405C and acks INTCLR 0x91104058 with value 0x0, and the real driver
claims PLIC source 111.  Proof run: 200 INTSETs = 200 IRQs = 200 acks, 0
spurious; doorbell -> userspace wake min 50.1 / median 55.4 / p90 77.0 / max
129.6 us.  Our own outgoing direction (ipc-hello / ipc-ding / ipc-nop -> dev1
M2R INTSET 0x9110402C) is UNCHANGED.

The post-mortem is two independent faults: v5 rang the wrong LINE (fixed in v6,
and that fix is confirmed correct on the outbound counter path), and v3..v6 all
rang a HALF with no listener behind it.  Fixing either alone could not work.

v6 vs v5 - WE WERE RINGING A LINE NOBODY ENABLED (IPC_SPEC amendments 16 and 17,
settled from the vendor sources in ../RESEARCH.md, "Mailbox->PLIC link").  The
INTSET/INTCLR registers take a plain LINE NUMBER 0..15, not a bitmask, and 0 is
a valid line - it is the line both vendor ends use.  INTEN bits 31..16 are a
per-line enable mask, bit 1 resets the counters and bit 0 is the DEVICE
interrupt enable, the gate onto PLIC source 109+devn.  v5 wrote 0x1, i.e. LINE
1, while every INTEN in the system enabled only LINE 0 - so the 2-bit INTSTS
counter moved (the transport always worked) but the device never asserted its
PLIC input.  v6 rings LINE 0, value 0x0, on both sides.  Nothing else changed:
same addresses, same INTEN values 0x00010003 / 0x00010001.

Expected consequence on hardware: our ring at dev1 M2R raises PLIC source 110 on
the little core (109 + devn, per device).  (v6 also predicted 109 here for the
payload's ring at dev0 R2M; amendment 18 says that half has no output at all,
which is what v7 fixes.)

v5 vs v4 - THE DOORBELL DIRECTION MAP WAS BACKWARDS (IPC_SPEC amendment 13,
measured on the board with the phase-2 kernel driver).  The M2R / R2M half of
an IPI device selects WHICH CORE IS INTERRUPTED, not which core may write:
M2R interrupts the little core, R2M interrupts Linux.  So the ipc-* helpers
below, which stand in for the Linux side of the transport, now ring the
payload at dev1 M2R_INTSET 0x9110402C and no longer touch dev1 R2M at all.

Runs ON THE BOARD, as root, against /dev/mem.  Python 3 stdlib only.

    ./little_core.py status              dump the shared header + tail of the log ring
    ./little_core.py log                 follow the log ring (Ctrl-C to stop)
    ./little_core.py load spike.bin      copy the payload to phys 0x78000000
    ./little_core.py start               point cpu0_hart_rstvec at it and pulse reset
    ./little_core.py park                park CPU0 on a `wfi; j .-4` stub (the real stop)
    ./little_core.py stop                alias of `park` (see note below)
    ./little_core.py restart             pulse reset only -> payload re-enters at rstvec
    ./little_core.py reload spike.bin    park + load + start
    ./little_core.py ding [n]            spike-era (v1..v3) doorbell probe; refuses
                                         to run against a v5 payload
    ./little_core.py regs                raw dump of the registers we use
    ./little_core.py ipc                 dump the TC-IPC window: header, 3 descriptors,
                                         and the tail of each ring, decoded
    ./little_core.py ipc-hello           attach: session_count++, flags.bit1, HELLO_ACK
    ./little_core.py ipc-ding [n]        n x TIME_SYNC_REQ + doorbell, measure the RTT
    ./little_core.py ipc-nop [n]         n x NOP (keepalive) into R2L + doorbell
    ./little_core.py selftest            host-side unit test of the parsers/framing

NOTE on `stop`, learned the hard way on silicon (2026-08-23): bit 0 of
SYSCTL_RESET_CPU0_CORE (0x91101004) is **W1T - a self-clearing pulse, not a
level**.  Writing 0x00010001 does NOT hold CPU0 in reset, it *restarts* the
payload at its reset vector (observed as spike_boot_count going 1 -> 2).  The
only way to actually silence the core is to point the reset vector at a park
stub and pulse: that is what `park` does, and `stop` is now an alias of it.
`restart` is the bare pulse, i.e. the old `stop` behaviour, honestly named.

Every register address below is a named constant with the RESEARCH.md citation
that justifies it (firmware/boards/k230-canmv/little-core-rt/RESEARCH.md).

If /dev/mem reads fail with EPERM or return zeros, the kernel probably has
CONFIG_STRICT_DEVMEM=y.  Check with:   zcat /proc/config.gz | grep DEVMEM
(RESEARCH.md open question Q5).  Workaround: boot with iomem=relaxed, or use
the U-Boot `boot_baremetal 0 ...` path documented in README.md.
"""

import ctypes
import mmap
import os
import re
import struct
import sys
import time

# --------------------------------------------------------------------------
# Register map.  Sources: RESEARCH.md sections 1.3, 1.4, 2.3, 3.1, 3.2.
# --------------------------------------------------------------------------

# RESEARCH.md 1.3 - u-boot k230_boot_baremetal(), CPU0 branch.
CPU0_HART_RSTVEC = 0x91102100      # little core reset vector (32-bit write)
CPU1_HART_RSTVEC = 0x91102104      # big core (Linux) - never written here
SYSCTL_RST_CPU0 = 0x91101004       # SYSCTL_RESET_CPU0_CORE, reset ctl

# RESEARCH.md 1.4 - bits 16..31 are write-enable masks for bits 0..15;
# bit 0 = reset, bit 12 = "done" latch (write-enable at bit 28).
RST_CLEAR_DONE = 0x10001000        # (1<<28) | (1<<12)  clear the DONE latch
RST_ASSERT = 0x00010001            # (1<<16) | (1<<0)   assert  reset
RST_DEASSERT = 0x00010000          # (1<<16) | (0<<0)   release reset
# HARDWARE-CORRECTED 2026-08-23: bit 0 is a W1T *pulse*, not a level.  Writing
# RST_ASSERT does not hold the core down, it kicks it through reset and it
# re-enters at cpu0_hart_rstvec immediately.  RST_DEASSERT is therefore a no-op
# in practice; the sequence below is kept only because it is what the vendor
# U-Boot does and it demonstrably works.

# Park stub, hand-assembled rv64 (see selftest for the bit-level derivation):
#   0x10500073  wfi                 SYSTEM, funct12=0x105, rs1=0, funct3=0, rd=0
#   0xFFDFF06F  j .-4  (jal x0,-4)  JAL, rd=0, imm=-4
# Little-endian on the wire:  73 00 50 10   6f f0 df ff
PARK_STUB_ADDR = 0x78100000        # inside the RT carve-out, clear of the payload
PARK_STUB_WORDS = (0x10500073, 0xFFDFF06F)

# RESEARCH.md 2.3 - proposed carve-out for the 2 GiB board.
RT_LOAD_ADDR = 0x78000000          # RT payload text/data/bss/stack
RT_REGION_END = 0x80000000         # end of everything the RT core may touch
SHM_BASE = 0x7FF00000              # Linux <-> RT shared window (1 MiB)
SHM_MAP_LEN = 0x5000               # header (4 KiB) + log ring (16 KiB)

# RESEARCH.md 3.1/3.2 - IPI device 0.  We deliberately touch ONLY these offsets
# and never the hardlock array that shares the same page (3.4).
#
# NAMING CAVEAT, IPC_SPEC amendment 13: the "M2R = little writes, R2M = Linux
# writes" reading these names encode is WRONG.  The half selects which core is
# INTERRUPTED - M2R interrupts the little core, R2M interrupts Linux - and
# either core may write either half.  The names are kept because they are the
# vendor's register names, and because the v1..v3 spike commands below (`ding`,
# `regs`) are historical and must keep addressing exactly what they used to.
# The TC-IPC transport uses the amendment-13 map in the TCIP_* block further
# down; that is the one to copy.
IPI_BASE = 0x91104000
IPI_DEV = 0
IPI_LINE = 0
IPI_DEV_BASE = IPI_BASE + 0x28 * IPI_DEV
M2R_INTEN = IPI_DEV_BASE + 0x00    # interrupts the LITTLE core: enable
M2R_INTSET = IPI_DEV_BASE + 0x04   # interrupts the LITTLE core (amendment 13)
M2R_INTCLR = IPI_DEV_BASE + 0x08
M2R_INTSTS = IPI_DEV_BASE + 0x0C
M2R_INTERR = IPI_DEV_BASE + 0x10
R2M_INTEN = IPI_DEV_BASE + 0x14    # interrupts LINUX: enable
R2M_INTSET = IPI_DEV_BASE + 0x18   # interrupts LINUX (v5 payload rings here)
R2M_INTCLR = IPI_DEV_BASE + 0x1C   # Linux acks the payload's doorbell here
R2M_INTSTS = IPI_DEV_BASE + 0x20
R2M_INTERR = IPI_DEV_BASE + 0x24

TC_MAGIC = 0x54433230              # "TC20"
TC_VERSION = 11                    # payload TCRNG009; v1..v10 headers still parse
RING_OFFSET = 0x1000
RING_SIZE = 0x4000

FLAG_BITS = [
    (1 << 0, "PLIC_SILENT"),
    (1 << 1, "UART_DEAD"),
    (1 << 2, "TIMER_POLLED"),
    (1 << 3, "DCACHE_OFF"),
    (1 << 4, "MBOX_VIA_PLIC"),
    (1 << 5, "TIMER_VIA_PLIC"),
    (1 << 6, "RUNNING"),
    (1 << 7, "TIMER_RUNNING"),         # v2
    (1 << 8, "CMU_TOUCHED"),           # v2
    (1 << 9, "MTIME_LD64_BAD"),        # v2
    (1 << 10, "CLINT_TICKING"),        # v3
    (1 << 11, "DWT_RESET_PULSED"),     # v3
    (1 << 12, "DWT_FREERUN_OK"),       # v3
    (1 << 13, "CMU_MUX_FIXED"),        # v3
    (1 << 14, "DRAM64_OK"),            # v3
    (1 << 15, "IPC_UP"),               # v4
    (1 << 16, "IPC_HELLO_ACK"),        # v4
    (1 << 17, "IPC_LINUX_UP"),         # v4
    (1 << 18, "IPC_FAULT"),            # v4
]

# (name, offset, struct format).  Must match tc_shared.h exactly; spike.c has
# _Static_asserts on every one of these offsets.
HDR_FIELDS = [
    ("magic",                  0x000, "<I"),
    ("version",                0x004, "<I"),
    ("spike_boot_count",       0x008, "<I"),
    ("flags",                  0x00C, "<I"),
    ("mhartid",                0x010, "<Q"),
    ("timer_tick_count",       0x018, "<Q"),
    ("jitter_min_ns",          0x020, "<Q"),
    ("jitter_max_ns",          0x028, "<Q"),
    ("jitter_last_ns",         0x030, "<Q"),
    ("doorbell_rx_count",      0x038, "<I"),
    ("doorbell_tx_count",      0x03C, "<I"),
    ("plic_last_claim_id",     0x040, "<I"),
    ("plic_claim_count",       0x044, "<I"),
    ("plic_context_base_used", 0x048, "<Q"),
    ("heartbeat_ring_head",    0x050, "<I"),
    ("trap_count",             0x054, "<I"),
    ("trap_mcause",            0x058, "<Q"),
    ("trap_mepc",              0x060, "<Q"),
    ("trap_mtval",             0x068, "<Q"),
    ("misa",                   0x070, "<Q"),
    ("mxstatus",               0x078, "<Q"),
    ("mhcr",                   0x080, "<Q"),
    ("csr_plic_base",          0x088, "<Q"),
    ("cpu_hz_measured",        0x090, "<Q"),
    ("mtime_last",             0x098, "<Q"),
    ("heartbeat_count",        0x0A0, "<Q"),
    ("timer_load_count",       0x0A8, "<I"),
    ("timer_assumed_hz",       0x0AC, "<I"),
    ("uptime_ns",              0x0B0, "<Q"),
    ("ring_size",              0x0B8, "<I"),
    ("ring_offset",            0x0BC, "<I"),
    ("mailbox_r2m_sts_last",   0x0C0, "<Q"),
    ("mailbox_err_m2r",        0x0C8, "<I"),
    ("mailbox_err_r2m",        0x0CC, "<I"),
    ("build_id",               0x0D0, "<Q"),
    ("probe_trapped",          0x0D8, "<I"),
    ("timer_plic_src",         0x0DC, "<I"),
    ("plic_first_claim_id",    0x0E0, "<I"),
    ("plic_masked_count",      0x0E4, "<I"),
]
HDR_BITMAP_OFF = 0x0E8
HDR_BITMAP_LEN = 32
HDR_V1_LEN = HDR_BITMAP_OFF + HDR_BITMAP_LEN        # 0x108, frozen forever

# v2 additions.  APPEND-ONLY: v1 offsets above never move, so a v1 payload
# still parses (its `version` reads 1 and these fields are simply skipped).
TC_CMU_SLOTS = 4
HDR_FIELDS_V2 = [
    ("spike_version",          0x108, "<I"),
    ("cmu_slots_used",         0x10C, "<I"),
    ("timer_cur_value",        0x150, "<I"),
    ("timer_intr_stat",        0x154, "<I"),
    ("timer_hz_measured",      0x158, "<Q"),
    ("mtime_ld64_raw",         0x160, "<Q"),
    ("mtime_lw_pair",          0x168, "<Q"),
    ("mtime_ld64_broken",      0x170, "<I"),
    ("timer_running",          0x174, "<I"),
    ("tick_isr_count",         0x178, "<Q"),
    ("tick_poll_count",        0x180, "<Q"),
    ("timer_ctrl_readback",    0x188, "<I"),
    ("timer_load_readback",    0x18C, "<I"),
]
# The four parallel u32 arrays describing the clock gates the payload touched.
HDR_CMU_ARRAYS = [
    ("cmu_reg_off", 0x110),   # byte offset from CMU_BASE
    ("cmu_bits",    0x120),   # the exact bits OR-ed in
    ("cmu_before",  0x130),   # register value before the RMW
    ("cmu_after",   0x140),   # register value read back after
]
CMU_BASE = 0x91100000
RST_BASE = 0x91101000
HDR_V2_LEN = 0x190

# v3 additions.  APPEND-ONLY again: everything below 0x190 is frozen.
TC_CLINT_BUCKETS = 8
TC_DWT_STEPS = 8

# --------------------------------------------------------------------------
# TC-IPC v2 (../IPC_SPEC.md, including the 2026-08-23 amendments).  Every
# constant here is mirrored by tc_ipc.h, which _Static_asserts all of them.
# --------------------------------------------------------------------------

TCIP_BASE = 0x7F000000
TCIP_HDR_SIZE = 0x1000
TCIP_MAGIC = 0x54434950            # "TCIP"
TCIP_VERSION = 2

# v11 (TCRNG008) diagnostic constants, mirrored from tc_shared.h.
TC_PLIC_PEND_WORDS = 8      # sources 0..255, 32 per word
TC_PLIC_WIN_RING = 16       # claim ids recorded in the window
TC_PLIC_WIN_DELAY_MS = 5000 # the window opens this long after boot
TC_PLIC_WIN_LEN_MS = 500    # ... and closes this long after that
TC_PLIC_WIN_SRC_MAX = 256   # sources swept: 1 .. TC_PLIC_WIN_SRC_MAX-1
TCIP_MAX_MSG = 16384

TCIP_R2L_OFF, TCIP_R2L_SIZE = 0x00010000, 0x00010000     # Linux -> little
TCIP_PRIO_OFF, TCIP_PRIO_SIZE = 0x00020000, 0x00010000   # little -> Linux, prio
TCIP_BULK_OFF, TCIP_BULK_SIZE = 0x00040000, 0x00400000   # little -> Linux, bulk
TCIP_MAP_LEN = TCIP_BULK_OFF + TCIP_BULK_SIZE            # 4.25 MiB, one mmap

TCIP_R2L_DESC, TCIP_PRIO_DESC, TCIP_BULK_DESC = 0x0100, 0x0140, 0x0180

# spec sec. 2, amendment 4 (the clean, non-overlapping header)
TCIP_HDR_FIELDS = [
    ("magic",               0x00, "<I"),
    ("version",             0x04, "<H"),
    ("flags",               0x06, "<H"),
    ("little_boot_count",   0x08, "<I"),
    ("linux_session_count", 0x0C, "<I"),
    ("little_feature_lo",   0x10, "<I"),
    ("little_feature_hi",   0x14, "<I"),
    ("linux_feature_lo",    0x18, "<I"),
    ("linux_feature_hi",    0x1C, "<I"),
    ("max_msg",             0x20, "<I"),
    ("little_heartbeat",    0x24, "<I"),
    ("r2l_desc_off",        0x28, "<I"),
    ("l2r_prio_desc_off",   0x2C, "<I"),
    ("l2r_bulk_desc_off",   0x30, "<I"),
    ("trap_count",          0x34, "<I"),
    ("mcause_lo",           0x38, "<I"),
    ("mcause_hi",           0x3C, "<I"),
    ("mepc_lo",             0x40, "<I"),
    ("mepc_hi",             0x44, "<I"),
    ("mtval_lo",            0x48, "<I"),
    ("mtval_hi",            0x4C, "<I"),
]

# spec sec. 3
TCIP_DESC_FIELDS = [
    ("buf_off",        0x00, "<I"),
    ("size",           0x04, "<I"),
    ("head",           0x08, "<I"),
    ("tail",           0x0C, "<I"),
    ("dropped_msgs",   0x10, "<I"),
    ("doorbell_sent",  0x14, "<I"),
    ("doorbell_rcvd",  0x18, "<I"),
    ("consumer_state", 0x1C, "<I"),
    ("dropped_bytes",  0x20, "<I"),
]
TCIP_DESC_LEN = 0x40

# little_core.py-only scratch, NOT part of the spec: the R2L producer sequence
# number this tool left behind, parked in the R2L descriptor's reserved tail so
# successive invocations stay attempt-monotonic.  The payload never reads it.
TCIP_SEQ_SCRATCH = 0x24

TCIP_FLAGS = [(1 << 0, "LITTLE_UP"), (1 << 1, "LINUX_UP"), (1 << 2, "FAULT")]

TCIP_FEATURES = [
    (1 << 0, "TIMESYNC"), (1 << 1, "LOG_TEXT"), (1 << 2, "BLOCK_FRAMING"),
    (1 << 3, "SYNTH_TELEMETRY"), (1 << 4, "FAULT_REPORT"), (1 << 5, "HEARTBEAT"),
    (1 << 6, "KEEPALIVE"), (1 << 8, "DOORBELL_DEV1"),
]

# spec sec. 6 - the type space is global across rings and directions
TCIP_TYPES = {
    0x0000: "NOP", 0x0001: "HELLO", 0x0002: "HELLO_ACK", 0x0003: "LOG_TEXT",
    0x0004: "TIME_SYNC_REQ", 0x0005: "TIME_SYNC_RESP", 0x0006: "STATS",
    0x0007: "FAULT", 0x0010: "SYNTH_BLOCK", 0x0200: "BUS_TX", 0x0201: "BUS_RX",
    0x0202: "BUS_CFG", 0x0203: "BUS_ERR", 0x0300: "GPIO_EDGE",
    0x0301: "TRIG_FIRED", 0x0302: "CAM_SYNC", 0xFFFF: "SKIP",
}
T_NOP, T_HELLO, T_HELLO_ACK, T_LOG = 0x0000, 0x0001, 0x0002, 0x0003
T_TSREQ, T_TSRESP, T_STATS, T_FAULT, T_SKIP = 0x0004, 0x0005, 0x0006, 0x0007, 0xFFFF

TCIP_FMT = {0: "u16le", 1: "i16le", 2: "u32le", 3: "i32le", 4: "f32le"}
TCIP_FMT_BYTES = {0: 2, 1: 2, 2: 4, 3: 4, 4: 4}

# spec sec. 7 as rewritten by AMENDMENTS 18 and 19.  Device stride 0x28; the M2R
# half starts at dev_base + 0x00 and the R2M half at dev_base + 0x14; within a
# half INTEN/INTSET/INTCLR/INTSTS/INTERR at +0x00/04/08/0C/10 (amendment 1).
#
# AMENDMENT 18: only M2R halves have a PLIC output, at source 109 + devn, and it
# belongs to whichever core enabled that source in its own PLIC context.  R2M
# halves count in INTSTS and interrupt nobody - dev0 R2M, line 0 enabled and its
# counter moving, pended nothing in 0..255 for either core.
# AMENDMENT 19: INTEN is the CONSUMER's register.  A half whose own INTEN is 0
# counts but never asserts.
#
#   little -> Linux : dev2 M2R.  Payload INTSETs 0x91104054 and touches nothing
#                     else there; WE write INTEN 0x91104050, read INTSTS
#                     0x9110405C / INTERR 0x91104060 and ack INTCLR 0x91104058.
#                     PLIC source 111, ours to enable and claim.
#   Linux -> little : dev1 M2R, unchanged.  WE INTSET 0x9110402C; the payload
#                     acks 0x91104030, polls 0x91104034, owns INTEN 0x91104028.
#                     PLIC source 110, the payload's.
TCIP_IPI_DEV0 = IPI_BASE + 0x00
TCIP_IPI_DEV1 = IPI_BASE + 0x28
TCIP_IPI_DEV2 = IPI_BASE + 0x50

# our outgoing direction is the payload's incoming one: dev1 M2R
TCIP_D1_M2R_INTEN = TCIP_IPI_DEV1 + 0x00      # 0x91104028  <- the payload's
TCIP_D1_M2R_INTSET = TCIP_IPI_DEV1 + 0x04     # 0x9110402C  <- Linux rings here
TCIP_D1_M2R_INTCLR = TCIP_IPI_DEV1 + 0x08     # 0x91104030  <- payload acks here
TCIP_D1_M2R_INTSTS = TCIP_IPI_DEV1 + 0x0C     # 0x91104034
TCIP_D1_M2R_INTERR = TCIP_IPI_DEV1 + 0x10     # 0x91104038

# the payload's outgoing direction as of v7: dev2 M2R.  WE are the consumer, so
# INTEN 0x91104050 is OURS to write (amendment 19) and the payload must never
# store to it.  The payload's only access to device 2 is `sw zero` to INTSET.
TCIP_D2_M2R_INTEN = TCIP_IPI_DEV2 + 0x00      # 0x91104050  <- LINUX writes this
TCIP_D2_M2R_INTSET = TCIP_IPI_DEV2 + 0x04     # 0x91104054  <- payload rings here
TCIP_D2_M2R_INTCLR = TCIP_IPI_DEV2 + 0x08     # 0x91104058  <- we ack here
TCIP_D2_M2R_INTSTS = TCIP_IPI_DEV2 + 0x0C     # 0x9110405C  <- we poll here
TCIP_D2_M2R_INTERR = TCIP_IPI_DEV2 + 0x10     # 0x91104060

# dev0 R2M: the payload's outgoing half in v5/v6, ABANDONED by v7 (amendment 18
# - an R2M half has no PLIC output, so nothing rung here was ever heard).  Kept
# so `regs` can show it and so a v5/v6-era payload is recognisable; v7 writes
# nothing here, and in particular nobody writes INTEN 0x91104014 any more.
TCIP_D0_R2M_INTEN = TCIP_IPI_DEV0 + 0x14      # 0x91104014  (v6 wrote it; v7 does not)
TCIP_D0_R2M_INTSET = TCIP_IPI_DEV0 + 0x18     # 0x91104018  <- v5/v6 rang here
TCIP_D0_R2M_INTCLR = TCIP_IPI_DEV0 + 0x1C     # 0x9110401C
TCIP_D0_R2M_INTSTS = TCIP_IPI_DEV0 + 0x20     # 0x91104020
TCIP_D0_R2M_INTERR = TCIP_IPI_DEV0 + 0x24     # 0x91104024

# the two halves v4 used and v5 abandoned.  Kept ONLY so `regs` can show them
# and so a v4-era Linux side is recognisable; nothing since v5 writes them.
TCIP_D1_R2M_INTEN = TCIP_IPI_DEV1 + 0x14      # 0x9110403C
TCIP_D1_R2M_INTSET = TCIP_IPI_DEV1 + 0x18     # 0x91104040  <- v4 rang here
TCIP_D1_R2M_INTCLR = TCIP_IPI_DEV1 + 0x1C     # 0x91104044
TCIP_D1_R2M_INTSTS = TCIP_IPI_DEV1 + 0x20     # 0x91104048
TCIP_D1_R2M_INTERR = TCIP_IPI_DEV1 + 0x24     # 0x9110404C

TCIP_IPI_LINE = 0
# AMENDMENT 6, FINAL FORM (amendment 16): INTSET and INTCLR take a plain LINE
# NUMBER 0..15, never a bitmask, and 0 is a perfectly valid line.  NuttX
# k230_ipi.h:53-70 says so outright and k230_ipi.c:155 writes the bare number;
# vendor RT-Smart platform_riscv_rtsmart.c:69-71 clears with all sixteen values
# 0..15, which only means anything if the value is an index; and both vendor
# ends ring with 0.  v5 wrote 0x1 = LINE 1, whose enable bit (INTEN bit 17)
# nothing ever set - THE BUG.  See ../RESEARCH.md, "Mailbox->PLIC link", sec. D.
TCIP_IPI_VAL = TCIP_IPI_LINE                  # the value we store: 0x0
# Used ONLY inside an INTEN value, as (mask << 16).  Never stored to SET/CLEAR.
TCIP_IPI_LINE_MASK = 1 << TCIP_IPI_LINE
# INTEN: bits 31..16 per-line enable mask, bit 1 counter reset, bit 0 device
# interrupt enable (amendment 17, retracting half of amendment 14).  These are
# the values the payload writes; identical bytes to v5, corrected meaning.
TCIP_INTEN_RESET = (TCIP_IPI_LINE_MASK << 16) | (1 << 1) | (1 << 0)   # 0x00010003
TCIP_INTEN_STEADY = (TCIP_IPI_LINE_MASK << 16) | (1 << 0)             # 0x00010001

TCIP_IPI_SRC_FIRST = 109                      # source = 109 + devn, PER DEVICE
TCIP_IPI_SRC_EXPECT_LITTLE = 110              # the payload's inbound half, dev1
TCIP_IPI_SRC_LINUX = 111                      # OUR inbound half, dev2 M2R.  The
                                              # payload must NOT enable this one
                                              # in its own PLIC context.
TC_IPC_PLIC_SRCS = 4
TCIP_MAP_REV = 15                             # amendment-18/19 dev2 M2R outbound
TCIP_IPI_SRC_IN = 110                         # dev1 M2R: the source WE own

# v9 (TCRNG006) constants, mirrored from tc_ipc.h.  The payload also PUBLISHES
# the two coalescing thresholds it was built with (header +0x430/+0x434), so
# `status` reports the binary's values and only falls back on these.
TCIP_COAL_WATERMARK = 32768                   # bytes of unrung L2R_BULK payload
TCIP_COAL_AGE_MS = 75                         # age bound (v9 item (b): was 10)
TCIP_COAL_WAKE_IDLE_MS = 2 * TCIP_COAL_AGE_MS  # rule (a) is armed only after this
                                              # much silence on L2R_BULK
TCIP_POLL_ARM_MS = 250                        # fallback arms if the ISR never fires
TCIP_POLL_STALL_MS = 250                      # ... or goes quiet this long

TCIP_COAL_NONE, TCIP_COAL_WAKE, TCIP_COAL_WM, TCIP_COAL_AGE = 0, 1, 2, 3
TCIP_COAL_NAMES = {
    TCIP_COAL_NONE: "-",
    TCIP_COAL_WAKE: "wake (blocked + empty->nonempty)",
    TCIP_COAL_WM: "watermark",
    TCIP_COAL_AGE: "age",
}

MTIME_HZ = 27000000
HDR_FIELDS_V3 = [
    ("clint_tick_count",          0x190, "<Q"),
    ("clint_jitter_min_ns",       0x198, "<Q"),
    ("clint_jitter_max_ns",       0x1A0, "<Q"),
    ("clint_jitter_last_ns",      0x1A8, "<Q"),
    ("clint_jitter_sum_ns",       0x1B0, "<Q"),
    ("clint_period_ticks",        0x1F8, "<Q"),
    ("clint_mtimecmp_addr",       0x200, "<Q"),
    ("clint_mtimecmp_ld64",       0x208, "<Q"),
    ("clint_mtimecmp_lw",         0x210, "<Q"),
    ("clint_mtimecmp_ld64_broken", 0x218, "<I"),
    ("clint_late_count",          0x21C, "<I"),
    ("clint_isr_ns_max",          0x220, "<Q"),
    ("clint_isr_ns_last",         0x228, "<Q"),
    ("clint_stats_reset_tick",    0x230, "<Q"),
    ("rst_reg_off",               0x248, "<I"),
    ("rst_bits",                  0x24C, "<I"),
    ("rst_mask_rw",               0x250, "<I"),
    ("rst_before",                0x254, "<I"),
    ("rst_asserted",              0x258, "<I"),
    ("rst_after",                 0x25C, "<I"),
    ("rst_pulsed",                0x260, "<I"),
    ("rst_in_reset_on_entry",     0x264, "<I"),
    ("timer_clk_cfg_raw",         0x268, "<I"),
    ("timer_src_div",             0x26C, "<I"),
    ("timer_src_parent_hz",       0x270, "<I"),
    ("timer_src_hz",              0x274, "<I"),
    ("timer_comp_version",        0x278, "<I"),
    ("dwt_freerun_moved",         0x27C, "<I"),
    ("dwt_userdef_moved",         0x280, "<I"),
    ("dwt_step_count",            0x284, "<I"),
    ("mtime_at_boot_lo",          0x308, "<I"),
    ("mtime_at_boot_hi",          0x30C, "<I"),
    ("dram64_probe",              0x310, "<I"),
    ("dram64_ld_lo",              0x314, "<I"),
    ("dram64_ld_hi",              0x318, "<I"),
    ("dram64_lw_lo",              0x31C, "<I"),
    ("dram64_lw_hi",              0x320, "<I"),
    ("dram64_slot",               0x328, "<Q"),
]
# parallel arrays
HDR_V3_ARRAYS = [
    ("clint_jitter_hist",   0x1B8, TC_CLINT_BUCKETS, "Q"),
    ("cmu_clr_bits",        0x238, 4, "I"),
    ("dwt_dbg",             0x288, 3 * TC_DWT_STEPS, "I"),
    ("clint_hist_edges_us", 0x2E8, TC_CLINT_BUCKETS, "I"),
]
HDR_V3_LEN = 0x330

# --- v4 (payload_ring.c / TCRNG001): TC-IPC health mirrored into the debug
# window, so the whole transport can be inspected even when the IPC window
# itself looks wrong.  tc_shared.h is the authority; payload_ring.c asserts
# every one of these offsets at compile time.
HDR_FIELDS_V4 = [
    ("ipc_version",         0x330, "<I"),
    ("ipc_flags",           0x334, "<I"),
    ("ipc_base",            0x338, "<Q"),
    ("ipc_boot_count",      0x340, "<I"),
    ("ipc_hello_sent",      0x344, "<I"),
    ("ipc_r2l_msgs",        0x348, "<I"),
    ("ipc_r2l_unknown",     0x34C, "<I"),
    ("ipc_r2l_xlt",         0x350, "<I"),
    ("ipc_r2l_skips",       0x354, "<I"),
    ("ipc_r2l_resync",      0x358, "<I"),
    ("ipc_prio_sent",       0x35C, "<I"),
    ("ipc_prio_dropped",    0x360, "<I"),
    ("ipc_bulk_blocks",     0x364, "<I"),
    ("ipc_bulk_dropped",    0x368, "<I"),
    ("ipc_timesync_count",  0x36C, "<I"),
    ("ipc_keepalive_count", 0x370, "<I"),
    ("ipc_doorbell_tx",     0x374, "<I"),
    ("ipc_doorbell_rx",     0x378, "<I"),
    ("ipc_stray_dev0",      0x37C, "<I"),   # v5: total of the two stray counts
    # 0x380 ipc_plic_src_count[4] - parallel array, below
    ("ipc_plic_first_src",  0x390, "<I"),
    ("ipc_hello_ack_seen",  0x394, "<I"),
    ("ipc_tel_seq_block",   0x398, "<I"),
    ("ipc_tel_overrun",     0x39C, "<I"),
    ("ipc_isr_ns_max",      0x3A0, "<Q"),
    ("ipc_isr_ns_last",     0x3A8, "<Q"),
    ("ipc_linux_up",        0x3B0, "<I"),
    ("ipc_fault_emitted",   0x3B4, "<I"),
    ("ipc_heartbeat",       0x3B8, "<I"),
    ("ipc_db_rx_plic",      0x3BC, "<I"),
    ("ipc_intclr_enc",      0x3C0, "<I"),
    ("ipc_rx_line_mask",    0x3C4, "<I"),
    ("ipc_ipi_send_val",    0x3C8, "<I"),
    ("ipc_intclr_flips",    0x3CC, "<I"),
]
HDR_V4_ARRAYS = [
    ("ipc_plic_src_count", 0x380, TC_IPC_PLIC_SRCS, "I"),
]
HDR_V4_LEN = 0x3D0

# --- v5 (payload_ring.c, TCRNG002 and up incl. v6/TCRNG003): the amendment-13
# doorbell map, plus the
# read-only watch the payload keeps on the two halves it abandoned.  If a Linux
# side built against the v4 map is loaded, its doorbells land on dev1 R2M and
# ipc_stray_d1_r2m counts them instead of the payload just going deaf.
HDR_FIELDS_V5 = [
    ("ipc_stray_d1_r2m",      0x3D0, "<I"),
    ("ipc_stray_d1_r2m_sts",  0x3D4, "<I"),
    ("ipc_stray_d0_m2r",      0x3D8, "<I"),
    ("ipc_stray_d0_m2r_sts",  0x3DC, "<I"),
    ("ipc_plic_unproductive", 0x3E0, "<I"),
    ("ipc_plic_ipi_masked",   0x3E4, "<I"),
    ("ipc_produce_inten",     0x3E8, "<I"),
    ("ipc_consume_inten",     0x3EC, "<I"),
    ("ipc_db_out_addr",       0x3F0, "<I"),
    ("ipc_db_in_sts_addr",    0x3F4, "<I"),
    ("ipc_db_in_clr_addr",    0x3F8, "<I"),
    ("ipc_map_rev",           0x3FC, "<I"),
]
HDR_V5_LEN = 0x400

# v6 block (payload v7 / TCRNG004, amendments 18+19): dev0 R2M became the third
# half we watch read-only, so it got its own counter pair.
HDR_FIELDS_V6 = [
    ("ipc_stray_d0_r2m",      0x400, "<I"),
    ("ipc_stray_d0_r2m_sts",  0x404, "<I"),
]
HDR_V6_LEN = 0x408

# v7 block (payload v8 / TCRNG005).  Two fixes' worth of evidence:
#   fix 1 - the inbound doorbell is taken by the PLIC ISR and the main-loop
#           INTSTS poll is a gated fallback, so ipc_db_rx_isr / ipc_db_rx_poll
#           PROVE which path took each doorbell.  poll != 0 is a bug report.
#   fix 2 - L2R_BULK coalesces its doorbells; the counters say how many were
#           saved and which rule fired.
HDR_FIELDS_V7 = [
    ("ipc_db_rx_isr",         0x408, "<I"),
    ("ipc_db_rx_poll",        0x40C, "<I"),
    ("ipc_poll_fallback",     0x410, "<I"),
    ("ipc_plic_guard_exempt", 0x414, "<I"),
    ("ipc_db_coalesced",      0x418, "<I"),
    ("ipc_db_bulk_sent",      0x41C, "<I"),
    ("ipc_db_prio_sent",      0x420, "<I"),
    ("ipc_coal_rings_wake",   0x424, "<I"),
    ("ipc_coal_rings_wm",     0x428, "<I"),
    ("ipc_coal_rings_age",    0x42C, "<I"),
    ("ipc_coal_watermark",    0x430, "<I"),
    ("ipc_coal_age_ms",       0x434, "<I"),
    ("ipc_coal_max_unrung",   0x438, "<I"),
    ("ipc_coal_unrung",       0x43C, "<I"),
]
HDR_V7_LEN = 0x440

# v8 block (payload v9 / TCRNG006): THE PLIC DELIVERY CHAIN, one field per
# link.  v8 restructured the inbound doorbell into an ISR-first path and the
# external trap STILL never fired - ipc_plic_src_count[110] == 0,
# ipc_db_rx_isr == 0, 9879 doorbells all taken by the fallback poll.  The
# transport was fine; the interrupt simply never arrived.  Rather than guess a
# fourth time, v9 publishes every link and renders a verdict per link.
HDR_FIELDS_V8 = [
    ("plic_prio_110_before",   0x440, "<I"),
    ("plic_prio_110",          0x444, "<I"),
    ("plic_ctx0_thresh_before",0x448, "<I"),
    ("plic_ctx0_threshold",    0x44C, "<I"),
    ("plic_enable_word_110",   0x450, "<I"),
    ("plic_pending_word_110",  0x454, "<I"),
    ("plic_pending_samples",   0x458, "<I"),
    ("plic_pending_seen_1",    0x45C, "<I"),
    ("plic_pending_seen_0",    0x460, "<I"),
    ("plic_ext_trap_count",    0x464, "<I"),
    ("plic_ext_trap_dry",      0x468, "<I"),
    ("plic_thresh_written",    0x46C, "<I"),
    ("csr_mie_steady",         0x470, "<Q"),
    ("csr_mstatus_steady",     0x478, "<Q"),
    ("csr_mtvec",              0x480, "<Q"),
    ("plic_prio_addr",         0x488, "<Q"),
    ("plic_pending_addr",      0x490, "<Q"),
    ("meie_off_us_max",        0x498, "<I"),
    ("meie_off_us_last",       0x49C, "<I"),
    ("ipc_coal_rings_tick",    0x4A0, "<I"),
    ("ipc_coal_publishes",     0x4A4, "<I"),
]
HDR_V8_LEN = 0x4A8

# v9 block (payload v10 / TCRNG007).  v9's run plus the Linux team's
# counter-experiments moved the inbound-IRQ fault OUT of the mailbox->PLIC link
# and INTO the payload's main loop:
#
#   - Linux attached a driver to hwirq 110 with our dev1 M2R INTEN 0x00010001
#     untouched and took an interrupt INSTANTLY off the latched pending bit,
#     then 5 rings = 6 irqs / 5 acks clean.  Link 1 is INTACT.
#   - dev3 M2R with the same INTEN value asserts source 112: 109 + devn holds.
#   - 0xF0000100C read 0x00044000 from Linux - bit 14 (source 110) SET - while
#     our golden probe reported bit = 0 in 4401 samples of the same word.
#   - and our own meie_off_us_max was 28908: the loop held mie.MEIE masked for
#     TWENTY-NINE MILLISECONDS (the 1 Hz serial log lived inside the blanket
#     mask), during which the armed poll drained the LEVEL source and retracted
#     the request before the hart could ever be interrupted.
#
# So the v9 block is the evidence for the restructure: per-critical-section
# MEIE accounting, an UNCONDITIONAL golden probe that can finally observe the
# pending-latched / counter-drained state v9's INTSTS gate discarded, the
# first-ISR-alive timestamp, and coalescing counters in BLOCKS so that
# coalesced + rung == published is an identity rather than a coincidence.
HDR_FIELDS_V9 = [
    ("meie_off_us_site",       0x4A8, "<I"),
    ("meie_cs_count",          0x4AC, "<I"),
    ("plic_pending_word_or",   0x4B0, "<I"),
    ("plic_probe_sts_last",    0x4B4, "<I"),
    ("plic_probe_cell_0",      0x4B8, "<I"),
    ("plic_probe_cell_1",      0x4BC, "<I"),
    ("plic_probe_cell_2",      0x4C0, "<I"),
    ("plic_probe_cell_3",      0x4C4, "<I"),
    ("plic_probe_samples",     0x4C8, "<I"),
    ("ipc_isr_first_ns_lo",    0x4CC, "<I"),
    ("ipc_isr_first_ns_hi",    0x4D0, "<I"),
    ("ipc_isr_alive_ns_lo",    0x4D4, "<I"),
    ("ipc_isr_alive_ns_hi",    0x4D8, "<I"),
    ("ipc_poll_yield",         0x4DC, "<I"),
    ("ipc_coal_blocks_unrung", 0x4E0, "<I"),
    ("ipc_coal_max_blocks",    0x4E4, "<I"),
]
HDR_V9_LEN = 0x4E8

# v10 block (payload v11 / TCRNG008).  A DIAGNOSTIC revision.
#
# The v10 payload run was green on everything it owned - meie_off_us_max 45 us,
# 8.08 blocks per consumer wake at 12.9 wakes/s with the identity holding,
# 0.536 % of a core, 111 750 000 PLIC interrupts on the Linux side with zero
# spurious - and plic_ext_trap_count was STILL 0 (db_rx_poll 3990 / isr 0).
#
# What it did buy is the sticky OR, and that is why this block exists:
#
#   G1  plic_pending_word_or = 0x82040000.  On the word holding sources
#       96..127 the LITTLE CORE saw bits 18 / 25 / 31 pend - sources 114, 121,
#       127 - and never bit 14, source 110.
#   G2  Linux, on hwirq 110, with our INTEN untouched, catches the same
#       doorbells instantly: 11 rings, 11 interrupts.
#   G3  Both cores name the same physical word 0xF0000100C and read DIFFERENT
#       CONTENTS out of it.
#
#   THEORY A  per-hart ALIAS: the little core's PLIC window shows only the
#             sources whose gateways route to this hart, and 110 is not one.
#   THEORY B  a SECOND PLIC INSTANCE with its own source numbering: 114 / 121 /
#             127 are little-core peripherals and the mailbox M2R devices sit
#             at indices nobody has watched.
#   THEORY C  the mailbox line is genuinely not routed to this hart at all, on
#             either numbering - the little core can never take it as an IRQ.
#
# Three instruments answer them: a dual-base read of the 96..127 word, an
# eight-word sticky capture of the whole pending array with an ambient 1 Hz
# baseline to subtract, and a one-shot 500 ms claim-identification window with
# every source enabled and the poll drain suspended.
HDR_FIELDS_V10 = [
    ("plic_pend_csr_base",      0x4E8, "<I"),
    ("plic_pend_lit_base",      0x4EC, "<I"),
    ("plic_dual_samples",       0x4F0, "<I"),
    ("plic_dual_mismatch",      0x4F4, "<I"),
    ("plic_dual_or_csr",        0x4F8, "<I"),
    ("plic_dual_or_lit",        0x4FC, "<I"),
    ("plic_csr_base_raw",       0x500, "<Q"),
    ("plic_csr_base_trapped",   0x508, "<I"),
    ("plic_csr_base_differs",   0x50C, "<I"),
    ("plic_pending_or_samples", 0x550, "<I"),
    ("plic_pending_base_samples", 0x554, "<I"),
    ("plic_win_state",          0x558, "<I"),
    ("plic_win_start_ns_lo",    0x55C, "<I"),
    ("plic_win_start_ns_hi",    0x560, "<I"),
    ("plic_win_dur_us",         0x564, "<I"),
    ("plic_win_claims",         0x568, "<I"),
    ("plic_win_traps",          0x56C, "<I"),
    ("plic_win_ring_n",         0x5B0, "<I"),
    ("plic_win_prio_set",       0x5B4, "<I"),
    ("plic_win_prio_restored",  0x5B8, "<I"),
    ("plic_win_prio_nonzero",   0x5BC, "<I"),
    ("plic_win_en_restore_ok",  0x600, "<I"),
    ("plic_win_masked",         0x604, "<I"),
    ("plic_win_new_src",        0x608, "<I"),
    ("plic_win_db_stalled",     0x60C, "<I"),
]
# name, offset, count, struct code
HDR_V10_ARRAYS = [
    ("plic_pending_or",      0x510, TC_PLIC_PEND_WORDS, "I"),
    ("plic_pending_base_or", 0x530, TC_PLIC_PEND_WORDS, "I"),
    ("plic_win_ring",        0x570, TC_PLIC_WIN_RING,   "I"),
    ("plic_win_en_before",   0x5C0, TC_PLIC_PEND_WORDS, "I"),
    ("plic_win_en_after",    0x5E0, TC_PLIC_PEND_WORDS, "I"),
]
HDR_V10_LEN = 0x610

# Every PLIC source number this project has a NAME for.  Anything outside this
# table that lights up in the v11 capture is, by definition, news.
PLIC_SRC_NAMES = {}
for _s in range(26, 32):
    PLIC_SRC_NAMES[_s] = "spike-era: claimed by the v1/v2 all-source probe"
PLIC_SRC_NAMES[101] = "spike-era: DW timer0 (v3 identified it here)"
PLIC_SRC_NAMES[109] = "mailbox dev0 M2R"
PLIC_SRC_NAMES[110] = "mailbox dev1 M2R - OURS (linux hwirq 110)"
PLIC_SRC_NAMES[111] = "mailbox dev2 M2R - linux's inbound, hands off"
PLIC_SRC_NAMES[112] = "mailbox dev3 M2R"
for _s in (114, 121, 127):
    PLIC_SRC_NAMES[_s] = "ambient: pending in the v10 little-core sticky OR"
for _s in (133, 142, 144):
    PLIC_SRC_NAMES[_s] = "ambient: seen on the linux side"

MBOX_SRCS = (109, 110, 111, 112)

# The v11 verdict codes.  status prints the text; selftest checks the code.
PLIC_THEORY_A = "A"        # per-hart alias, proven by a dual-base mismatch
PLIC_THEORY_B = "B"        # renumbered source, proven by a novel bit or claim
PLIC_THEORY_C = "C"        # not routed to this hart at all
PLIC_THEORY_WORKS = "works"  # the chain delivered - no theory needed
PLIC_THEORY_NODATA = "nodata"

# meie_off_us_site codes, mirrored from tc_shared.h.  Every masked window in
# payload v10 is one of these; the name is what status prints next to the
# worst window it measured.
TC_CS_SITES = {
    0: "none",
    1: "poll drain",
    2: "r2l drain",
    3: "prio keepalive",
    4: "park handshake",
    5: "doorbell",
    6: "log ring",
}

# Acceptance bar for v10: every masked window is microseconds.  v9 measured
# 28908 us with a blanket mask over the whole loop body.
MEIE_OFF_US_ACCEPT = 100

# The exact words the payload touches, so the tool can say "this is the
# address that was read" instead of "somewhere in the PLIC".
PLIC_BASE_ADDR = 0x0F00000000
PLIC_PRIO_110 = PLIC_BASE_ADDR + 4 * TCIP_IPI_SRC_IN            # 0xF000001B8
PLIC_PENDING_110 = PLIC_BASE_ADDR + 0x1000 + 4 * (TCIP_IPI_SRC_IN // 32)
PLIC_ENABLE_110 = PLIC_BASE_ADDR + 0x2000 + 4 * (TCIP_IPI_SRC_IN // 32)
PLIC_THRESH_CTX0 = PLIC_BASE_ADDR + 0x200000
PLIC_BIT_110 = 1 << (TCIP_IPI_SRC_IN % 32)

MIE_MEIE_BIT = 1 << 11
MSTATUS_MIE_BIT = 1 << 3

# What the eight dwt_dbg snapshots mean, in the order timer_init() takes them.
DWT_STEP_NAMES = [
    "entry (as Linux left it)",
    "after SYSCTL_RESET_TIMER0 pulse",
    "after CMU fix (pclk on, mux->timer0_clk_src, gate on)",
    "CONTROL=0, EOI read",
    "free-running probe, interrupt masked",
    "CONTROL=0 again",
    "LOAD_COUNT written, still disabled",
    "armed: ENABLE|USER_MODE, unmasked",
]

# dram64_probe result codes (tc_shared.h).
DRAM64_VERDICT = {
    0: "64-bit sd/ld to the shared window round-trips - the IPC ring MAY use 64-bit",
    1: "sd landed but the 64-bit ld is corrupt - the LOAD is the broken half",
    2: "the 64-bit sd itself did not land - stay 32-bit everywhere",
}

HDR_PARSE_LEN = HDR_V9_LEN

HEX_FIELDS = {
    "magic", "flags", "misa", "mxstatus", "mhcr", "csr_plic_base",
    "trap_mcause", "trap_mepc", "trap_mtval", "plic_context_base_used",
    "mailbox_r2m_sts_last", "mailbox_err_m2r", "mailbox_err_r2m",
    "timer_cur_value", "timer_ctrl_readback",
    "mtime_ld64_raw", "mtime_lw_pair",
    # v3
    "clint_mtimecmp_addr", "clint_mtimecmp_ld64", "clint_mtimecmp_lw",
    "rst_before", "rst_asserted", "rst_after", "rst_mask_rw", "rst_bits",
    "timer_clk_cfg_raw", "timer_comp_version", "dram64_slot",
}


# --------------------------------------------------------------------------
# Pure functions (unit-tested by `selftest`, no hardware needed)
# --------------------------------------------------------------------------

def parse_header(blob):
    """Decode the shared-window header.

    `blob` must be >= 0x108 bytes (the frozen v1 part).  If it is >= 0x190 and
    the payload says version >= 2, the v2 fields are decoded too and `has_v2`
    is True.  A v1 payload under a v2 script therefore still parses cleanly.
    """
    if len(blob) < HDR_V1_LEN:
        raise ValueError("header blob too short: %d < %d" % (len(blob), HDR_V1_LEN))
    out = {}
    for name, off, fmt in HDR_FIELDS:
        out[name] = struct.unpack_from(fmt, blob, off)[0]
    bm = blob[HDR_BITMAP_OFF:HDR_BITMAP_OFF + HDR_BITMAP_LEN]
    out["plic_seen"] = [i for i in range(HDR_BITMAP_LEN * 8)
                        if bm[i >> 3] & (1 << (i & 7))]
    out["build_id_str"] = struct.pack("<Q", out["build_id"]).decode("ascii", "replace")
    out["flags_str"] = decode_flags(out["flags"])
    out["valid"] = (out["magic"] == TC_MAGIC and 1 <= out["version"] <= TC_VERSION)

    out["has_v2"] = (out["valid"] and out["version"] >= 2 and len(blob) >= HDR_V2_LEN)
    if out["has_v2"]:
        for name, off, fmt in HDR_FIELDS_V2:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        for name, off in HDR_CMU_ARRAYS:
            out[name] = list(struct.unpack_from("<%dI" % TC_CMU_SLOTS, blob, off))
        n = min(out["cmu_slots_used"], TC_CMU_SLOTS)
        out["cmu_gates"] = [
            {
                "phys": CMU_BASE + out["cmu_reg_off"][i],
                "off": out["cmu_reg_off"][i],
                "bits": out["cmu_bits"][i],
                "before": out["cmu_before"][i],
                "after": out["cmu_after"][i],
            }
            for i in range(n)
        ]
    else:
        out["cmu_gates"] = []

    out["has_v3"] = (out["valid"] and out["version"] >= 3 and len(blob) >= HDR_V3_LEN)
    if out["has_v3"]:
        for name, off, fmt in HDR_FIELDS_V3:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        for name, off, n, code in HDR_V3_ARRAYS:
            out[name] = list(struct.unpack_from("<%d%s" % (n, code), blob, off))
        out["mtime_at_boot"] = (out["mtime_at_boot_hi"] << 32) | out["mtime_at_boot_lo"]
        out["dram64_ld"] = (out["dram64_ld_hi"] << 32) | out["dram64_ld_lo"]
        out["dram64_lw"] = (out["dram64_lw_hi"] << 32) | out["dram64_lw_lo"]
        # the clr mask is v3-only, so a v2-shaped gate record gets it too
        for i, g in enumerate(out["cmu_gates"]):
            g["clr"] = out["cmu_clr_bits"][i]
        out["dwt_steps"] = [
            {
                "name": DWT_STEP_NAMES[i] if i < len(DWT_STEP_NAMES) else "?",
                "ctrl": out["dwt_dbg"][3 * i + 0],
                "load": out["dwt_dbg"][3 * i + 1],
                "cur":  out["dwt_dbg"][3 * i + 2],
            }
            for i in range(min(out["dwt_step_count"], TC_DWT_STEPS))
        ]
    else:
        for g in out["cmu_gates"]:
            g["clr"] = 0
        out["dwt_steps"] = []

    out["has_v4"] = (out["valid"] and out["version"] >= 4 and len(blob) >= HDR_V4_LEN)
    if out["has_v4"]:
        for name, off, fmt in HDR_FIELDS_V4:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        for name, off, n, code in HDR_V4_ARRAYS:
            out[name] = list(struct.unpack_from("<%d%s" % (n, code), blob, off))
        out["ipc_plic_srcs"] = [
            (TCIP_IPI_SRC_FIRST + i, c)
            for i, c in enumerate(out["ipc_plic_src_count"]) if c
        ]

    out["has_v5"] = (out["valid"] and out["version"] >= 5 and len(blob) >= HDR_V5_LEN)
    if out["has_v5"]:
        for name, off, fmt in HDR_FIELDS_V5:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        out["ipc_plic_masked_srcs"] = [
            TCIP_IPI_SRC_FIRST + i for i in range(TC_IPC_PLIC_SRCS)
            if out["ipc_plic_ipi_masked"] & (1 << i)
        ]

    out["has_v6"] = (out["valid"] and out["version"] >= 6 and len(blob) >= HDR_V6_LEN)
    if out["has_v6"]:
        for name, off, fmt in HDR_FIELDS_V6:
            out[name] = struct.unpack_from(fmt, blob, off)[0]

    out["has_v7"] = (out["valid"] and out["version"] >= 7 and len(blob) >= HDR_V7_LEN)
    if out["has_v7"]:
        for name, off, fmt in HDR_FIELDS_V7:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        # The one thing the next silicon run has to answer: did the doorbell
        # arrive as an interrupt, or did the fallback poll pick it up?
        rx = out["ipc_doorbell_rx"]
        out["ipc_db_rx_isr_pct"] = (100.0 * out["ipc_db_rx_isr"] / rx) if rx else 0.0
        out["ipc_db_rx_unaccounted"] = rx - out["ipc_db_rx_isr"] - out["ipc_db_rx_poll"]
        sent = out["ipc_db_bulk_sent"] + out["ipc_db_coalesced"]
        out["ipc_coal_ratio"] = (1.0 * out["ipc_db_coalesced"] / sent) if sent else 0.0
        out["ipc_plic_in_masked"] = bool(
            out["ipc_plic_ipi_masked"] & (1 << (TCIP_IPI_SRC_IN - TCIP_IPI_SRC_FIRST)))

    out["has_v8"] = (out["valid"] and out["version"] >= 8 and len(blob) >= HDR_V8_LEN)
    if out["has_v8"]:
        for name, off, fmt in HDR_FIELDS_V8:
            out[name] = struct.unpack_from(fmt, blob, off)[0]

    # The v9 block must be decoded BEFORE the derived values below: both the
    # chain verdicts and the coalescing identity change meaning once the
    # unconditional probe and the block counters are present.
    out["has_v9"] = (out["valid"] and out["version"] >= 9 and len(blob) >= HDR_V9_LEN)
    if out["has_v9"]:
        for name, off, fmt in HDR_FIELDS_V9:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        out["plic_probe_cell"] = [out["plic_probe_cell_%d" % i] for i in range(4)]
        out["meie_off_us_site_name"] = TC_CS_SITES.get(
            out["meie_off_us_site"], "site %d" % out["meie_off_us_site"])
        out["ipc_isr_first_ns"] = ((out["ipc_isr_first_ns_hi"] << 32) |
                                   out["ipc_isr_first_ns_lo"])
        out["ipc_isr_alive_ns"] = ((out["ipc_isr_alive_ns_hi"] << 32) |
                                   out["ipc_isr_alive_ns_lo"])
        out["isr_alive"] = (out["ipc_isr_first_ns"] != 0 or
                            out.get("ipc_db_rx_isr", 0) != 0)
        out["meie_off_ok"] = out["meie_off_us_max"] < MEIE_OFF_US_ACCEPT

    out["has_v10"] = (out["valid"] and out["version"] >= 10 and
                      len(blob) >= HDR_V10_LEN)
    if out["has_v10"]:
        for name, off, fmt in HDR_FIELDS_V10:
            out[name] = struct.unpack_from(fmt, blob, off)[0]
        for name, off, cnt, code in HDR_V10_ARRAYS:
            out[name] = list(struct.unpack_from("<%d%s" % (cnt, code), blob, off))
        out["plic_win_start_ns"] = ((out["plic_win_start_ns_hi"] << 32) |
                                    out["plic_win_start_ns_lo"])
        out["plic_pending_srcs"] = pending_bits(out["plic_pending_or"])
        out["plic_pending_base_srcs"] = pending_bits(out["plic_pending_base_or"])
        out["plic_pending_map"] = pending_map(out["plic_pending_or"],
                                              out["plic_pending_base_or"])
        out["plic_pending_novel"] = [r["src"] for r in out["plic_pending_map"]
                                     if r["novel"]]
        out["plic_dual_verdict"] = dual_base_verdict(out)
        out["plic_claim_ring"] = claim_ring_decode(out)
        out["plic_theory"] = plic_theory_verdict(out)
        out["plic_win_restore_ok"] = bool(
            out["plic_win_state"] != 2 or
            (out["plic_win_en_restore_ok"] and
             out["plic_win_prio_restored"] == out["plic_win_prio_set"]))

    if out["has_v8"]:
        out["plic_chain"] = plic_chain_verdicts(out)
        # v9 item (c) / v10 fix 4: the honest coalescing statistics.
        out.update(coal_stats(out))

    return out


def decode_flags(v):
    names = [n for bit, n in FLAG_BITS if v & bit]
    left = v & ~sum(bit for bit, _ in FLAG_BITS)
    if left:
        names.append("0x%x" % left)
    return "|".join(names) if names else "-"


def ring_linearise(ring, head, size=RING_SIZE):
    """Return the valid ASCII text of the ring given a MONOTONIC head."""
    if head <= 0:
        return b""
    if head <= size:
        return bytes(ring[:head])
    p = head % size
    return bytes(ring[p:]) + bytes(ring[:p])


def parse_mem_size(s):
    """Parse a kernel size string like 1920M / 0x78000000 / 1G into bytes."""
    s = s.strip()
    mult = 1
    if s and s[-1] in "kKmMgG":
        mult = {"k": 1 << 10, "m": 1 << 20, "g": 1 << 30}[s[-1].lower()]
        s = s[:-1]
    return int(s, 0) * mult


def cmdline_carveout_ok(cmdline, lo, hi):
    """True if `cmdline` proves that [lo, hi) is NOT Linux RAM.

    Recognises `mem=<size>` (Linux uses only the first <size> bytes) and
    `memmap=<size>$<addr>` (that range is reserved).
    """
    for tok in cmdline.split():
        m = re.match(r"^mem=([0-9a-fA-FxX]+[kKmMgG]?)$", tok)
        if m:
            try:
                limit = parse_mem_size(m.group(1))
            except ValueError:
                continue
            if limit <= lo:
                return True
        m = re.match(r"^memmap=([0-9a-fA-FxX]+[kKmMgG]?)\$([0-9a-fA-FxX]+[kKmMgG]?)$", tok)
        if m:
            try:
                sz = parse_mem_size(m.group(1))
                at = parse_mem_size(m.group(2))
            except ValueError:
                continue
            if at <= lo and at + sz >= hi:
                return True
    return False


def iomem_carveout_ok(iomem, lo, hi):
    """True if no `System RAM` resource in /proc/iomem overlaps [lo, hi).

    This is what the U-Boot `bootm_low`/`bootm_size` carve-out (RESEARCH.md 2.3)
    looks like from Linux: the DT memory node is trimmed, so there is no mem=
    on the cmdline but the range simply is not System RAM.
    """
    saw_ram = False
    for line in iomem.splitlines():
        if "System RAM" not in line:
            continue
        m = re.match(r"\s*([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:", line)
        if not m:
            continue
        saw_ram = True
        a = int(m.group(1), 16)
        b = int(m.group(2), 16) + 1
        if a < hi and b > lo:
            return False
    return saw_ram


# ----------------------------------------------------------------------
# v9 item (a): THE PLIC DELIVERY CHAIN, link by link.
#
# Pure, hardware-free, and unit-tested by `selftest`.  Feed it a parsed v8
# header; get back an ordered list of (link, state, text) where state is one of
#
#   "ok"     this link demonstrably works
#   "break"  THIS is the break - stop reading here
#   "warn"   suspicious, but not on its own fatal
#   "n/a"    no evidence either way yet (usually: nothing has arrived)
#
# The ORDER is the signal.  Report the FIRST "break" and nothing downstream of
# it, because a broken link makes every later link untestable.
# ----------------------------------------------------------------------

PLIC_CTX = 0                       # little core, M-mode (proven in run 3)
PLIC_CHAIN_OK = "ok"
PLIC_CHAIN_BREAK = "break"
PLIC_CHAIN_WARN = "warn"
PLIC_CHAIN_NA = "n/a"


def plic_chain_verdicts(h):
    """Per-link verdicts for the inbound doorbell interrupt path.

    `h` is a parsed header dict; only the v8 fields and ipc_db_rx_isr are read,
    so a synthetic dict works and `selftest` uses one.
    """
    v = []
    prio = h.get("plic_prio_110", 0)
    thr = h.get("plic_ctx0_threshold", 0)
    en = h.get("plic_enable_word_110", 0)
    pend_1 = h.get("plic_pending_seen_1", 0)
    pend_0 = h.get("plic_pending_seen_0", 0)
    samples = h.get("plic_pending_samples", 0)
    traps = h.get("plic_ext_trap_count", 0)
    mie = h.get("csr_mie_steady", 0)
    mst = h.get("csr_mstatus_steady", 0)
    mtvec = h.get("csr_mtvec", 0)
    isr = h.get("ipc_db_rx_isr", 0)

    # link 1 - the mailbox gateway drives its PLIC input
    #
    # v10 (TCRNG007) rewrites this verdict, because v9's probe could not
    # produce evidence about it.  v9 sampled the pending word ONLY while dev1
    # M2R INTSTS was nonzero, which structurally discards the state the Linux
    # side read straight out of 0xF0000100C: pending LATCHED while the counter
    # has already been drained.  With v9's fallback poll armed on every pass
    # that WAS the steady state, so "bit clear on all 4401 samples" said
    # nothing about the gateway.  v10 samples unconditionally into four cells
    # and ORs every sample into plic_pending_word_or; cell 1 and the sticky OR
    # are the two things a sampling phase cannot hide.
    if h.get("has_v9"):
        cells = h.get("plic_probe_cell") or [0, 0, 0, 0]
        orw = h.get("plic_pending_word_or", 0)
        latched = cells[1]
        live = cells[3]
        counting_only = cells[2]
        if orw & PLIC_BIT_110 or latched or live:
            v.append((1, PLIC_CHAIN_OK,
                      "gateway: pending bit %d observed SET - %d samples with "
                      "the counter still loaded, %d with it already drained "
                      "(latched and undelivered), sticky OR 0x%08X.  The "
                      "mailbox IS driving its PLIC input; this matches the "
                      "Linux-side read of 0x%09X."
                      % (TCIP_IPI_SRC_IN, live, latched, orw,
                         PLIC_PENDING_110)))
        elif counting_only:
            v.append((1, PLIC_CHAIN_BREAK,
                      "gateway: %d unconditional samples caught dev1 M2R "
                      "INTSTS nonzero and the pending bit CLEAR every time, "
                      "and the sticky OR (0x%08X) never saw bit %d at all.  "
                      "The device counts doorbells without asserting - the "
                      "break is INTEN / the device interrupt output, upstream "
                      "of the PLIC."
                      % (counting_only, orw, TCIP_IPI_SRC_IN)))
        else:
            v.append((1, PLIC_CHAIN_NA,
                      "gateway: %d probe passes, none of which caught either a "
                      "loaded counter or a pending bit.  Either nothing was "
                      "sent, or the ISR is taking every doorbell inside the "
                      "microseconds between passes - which is the healthy "
                      "case.  Read link 6."
                      % h.get("plic_probe_samples", 0)))
    elif samples == 0:
        v.append((1, PLIC_CHAIN_NA,
                  "gateway: never sampled - dev1 M2R INTSTS was never nonzero "
                  "on a main-loop pass.  Either nothing was sent, or the ISR "
                  "took every doorbell before the loop could look (which is "
                  "the healthy case: read link 6)."))
    elif pend_1 == 0:
        v.append((1, PLIC_CHAIN_BREAK,
                  "gateway: PLIC pending bit %d was CLEAR on all %d samples "
                  "taken while a doorbell was provably waiting in INTSTS.  The "
                  "mailbox is COUNTING doorbells but NOT driving its PLIC "
                  "input - the break is INTEN / the device interrupt output, "
                  "upstream of the PLIC entirely.  CAVEAT (v10): this payload "
                  "predates the unconditional probe, and a v9-era probe gated "
                  "on INTSTS != 0 cannot see a latched-but-undelivered pending "
                  "bit.  The Linux side read 0x%09X directly and found bit %d "
                  "SET, so do NOT treat this verdict as evidence against the "
                  "gateway - reflash TCRNG007 and read link 1 again."
                  % (TCIP_IPI_SRC_IN, samples, PLIC_PENDING_110,
                     TCIP_IPI_SRC_IN % 32)))
    elif pend_0:
        v.append((1, PLIC_CHAIN_WARN,
                  "gateway: pending bit %d was set on %d of %d samples and "
                  "clear on %d.  Intermittent assertion; the clear samples are "
                  "most likely races against a drain."
                  % (TCIP_IPI_SRC_IN, pend_1, samples, pend_0)))
    else:
        v.append((1, PLIC_CHAIN_OK,
                  "gateway: pending bit %d SET on all %d samples - the mailbox "
                  "IS asserting its PLIC input."
                  % (TCIP_IPI_SRC_IN, samples)))

    # link 2 - the source has a priority at all
    if prio == 0:
        v.append((2, PLIC_CHAIN_BREAK,
                  "priority: PLIC_PRIO[%d] reads 0 AFTER the payload wrote 1 "
                  "to 0x%09X.  A source with priority 0 is permanently "
                  "disabled by the PLIC spec.  THIS is the break - the "
                  "register is not writable from this hart."
                  % (TCIP_IPI_SRC_IN, PLIC_PRIO_110)))
    else:
        v.append((2, PLIC_CHAIN_OK,
                  "priority: PLIC_PRIO[%d] = %d at 0x%09X."
                  % (TCIP_IPI_SRC_IN, prio, PLIC_PRIO_110)))

    # link 3 - the context enables it
    if not (en & PLIC_BIT_110):
        v.append((3, PLIC_CHAIN_BREAK,
                  "enable: context %d enable word 0x%08X at 0x%09X has bit %d "
                  "CLEAR.  THIS is the break - the context does not want this "
                  "source."
                  % (PLIC_CTX, en, PLIC_ENABLE_110, TCIP_IPI_SRC_IN % 32)))
    else:
        v.append((3, PLIC_CHAIN_OK,
                  "enable: context %d enable word 0x%08X has bit %d set."
                  % (PLIC_CTX, en, TCIP_IPI_SRC_IN % 32)))

    # link 4 - the threshold lets it through.  Strictly greater, not >=.
    if prio and thr >= prio:
        v.append((4, PLIC_CHAIN_BREAK,
                  "threshold: context %d threshold is %d and the source "
                  "priority is %d.  A source is delivered only when its "
                  "priority is STRICTLY GREATER than the threshold, so this "
                  "one never is.  THIS is the break." % (PLIC_CTX, thr, prio)))
    else:
        v.append((4, PLIC_CHAIN_OK,
                  "threshold: context %d threshold %d < priority %d."
                  % (PLIC_CTX, thr, prio)))

    # link 5 - the hart unmasks machine-external interrupts
    if not (mie & MIE_MEIE_BIT):
        v.append((5, PLIC_CHAIN_BREAK,
                  "hart mask: mie = 0x%X sampled in the steady loop with MEIE "
                  "(bit 11) CLEAR.  THIS is the break - the payload runs with "
                  "the external interrupt masked." % mie))
    elif not (mst & MSTATUS_MIE_BIT):
        v.append((5, PLIC_CHAIN_BREAK,
                  "hart mask: mie.MEIE is set but mstatus = 0x%X has MIE "
                  "(bit 3) CLEAR - no interrupt of any kind is taken.  THIS "
                  "is the break." % mst))
    else:
        v.append((5, PLIC_CHAIN_OK,
                  "hart mask: mie = 0x%X (MEIE set), mstatus = 0x%X (MIE set)."
                  % (mie, mst)))

    # link 6 - the trap actually lands
    if traps == 0:
        v.append((6, PLIC_CHAIN_BREAK,
                  "delivery: not one trap with mcause = 11 in the whole run "
                  "(mtvec = 0x%X).  If every link above is ok, the fault is "
                  "between the PLIC's context-%d output and this hart's "
                  "external interrupt line - a routing question, not a "
                  "programming one.  If link 1 says n/a as well, suspect that "
                  "nothing was ever sent." % (mtvec, PLIC_CTX)))
    elif isr == 0:
        v.append((6, PLIC_CHAIN_WARN,
                  "delivery: %d external traps taken but none of them drained "
                  "a doorbell (%d were spurious - the first CLAIM read 0).  "
                  "The interrupt arrives; the source identity does not."
                  % (traps, h.get("plic_ext_trap_dry", 0))))
    else:
        v.append((6, PLIC_CHAIN_OK,
                  "delivery: %d external traps, %d doorbells drained by the "
                  "ISR." % (traps, isr)))
    return v


def plic_chain_break(verdicts):
    """The FIRST broken link, or None if the chain is whole.

    Everything downstream of a break is untestable, so status names this one
    link rather than printing six lines of consequences.
    """
    for link, state, _text in verdicts:
        if state == PLIC_CHAIN_BREAK:
            return link
    return None


# ----------------------------------------------------------------------
# v9 item (c): the coalescing statistics, with the arithmetic fixed.
#
# v8's status line read
#
#     ipc_db_coalesced / (ipc_db_bulk_sent + ipc_db_coalesced)
#
# and called it "% of bulk blocks published without a doorbell".  That
# denominator MIXES TWO POPULATIONS.  ipc_db_coalesced counts PUBLISH decisions
# that chose not to ring.  ipc_db_bulk_sent counts DOORBELLS, and doorbells
# come from two places: a publish that decided to ring, and the age sweep in
# bulk_coal_tick(), which is not a publish at all.  Adding them gives a number
# that is neither blocks nor doorbells, which is how the v8 run could report
# "49.8 % published without a doorbell" in the same breath as rings == blocks
# published.
#
# Nothing was double-counted in the payload; the ratio was simply built out of
# two different units.  v9 adds ipc_coal_rings_tick, which makes the missing
# term explicit, and reports two statistics that each mean something:
#
#   coal_coalesced_pct    ipc_db_coalesced / ipc_bulk_blocks
#                         publishes COALESCED AWAY.  High is GOOD - it is the
#                         entire point of the feature - so it is no longer
#                         phrased as an anomaly.
#   coal_blocks_per_wake  ipc_bulk_blocks / ipc_db_bulk_sent
#                         blocks the consumer gets per wake-up.  This is the
#                         number the feature exists to raise.
#
# and one identity that must hold exactly:
#
#   ipc_db_coalesced + (ipc_db_bulk_sent - ipc_coal_rings_tick)
#       == ipc_bulk_blocks == ipc_coal_publishes
# ----------------------------------------------------------------------


def coal_stats(h):
    """Coalescing statistics from a parsed v8/v9 header (pure; selftest-able).

    TWO IDENTITIES, because v10 (TCRNG007) changed what ipc_db_coalesced MEANS.

      payload v9 (TCRNG006)   ipc_db_coalesced accumulated "publish decisions
        that chose not to ring".  Its identity is
            saved + (rung - tick) == blocks == publishes
        and the v9 run satisfied it while being meaningless: the age sweep rang
        for every one of those "saved" publishes microseconds later, so
        saved == published == rung and 1.00 blocks per wake.

      payload v10 (TCRNG007)  ipc_db_coalesced is DERIVED as publishes - rings,
        i.e. "BULK blocks that cost no doorbell", and the identity is
            saved + rung == publishes,   rung == wake + wm + age,
            tick <= rung,                publishes == blocks
        which v9's numbers VIOLATE (65372 + 65372 != 65372) and v10's satisfy.
        That is the point of the change: an identity that can fail.
    """
    blocks = h.get("ipc_bulk_blocks", 0)
    saved = h.get("ipc_db_coalesced", 0)
    rung = h.get("ipc_db_bulk_sent", 0)
    tick = h.get("ipc_coal_rings_tick", 0)
    pub = h.get("ipc_coal_publishes", 0)
    wake = h.get("ipc_coal_rings_wake", 0)
    wm = h.get("ipc_coal_rings_wm", 0)
    age = h.get("ipc_coal_rings_age", 0)
    rung_pub = rung - tick
    if h.get("has_v9"):
        ok = (saved + rung == pub and wake + wm + age == rung
              and tick <= rung and pub == blocks)
        rule = "coalesced + rung == published (v10)"
    else:
        ok = (saved + rung_pub == blocks == pub)
        rule = "coalesced + publish rings == blocks == published (v9)"
    return {
        "coal_rings_publish": rung_pub,
        "coal_coalesced_pct": (100.0 * saved / blocks) if blocks else 0.0,
        "coal_blocks_per_wake": (1.0 * blocks / rung) if rung else 0.0,
        "coal_identity_rule": rule,
        # The identity.  False means the payload's counters disagree with each
        # other, which would be a payload bug and not a rendering one.
        "coal_identity_ok": ok,
    }


def coal_age_clamped(now, t0):
    """Mirror of coal_age() in payload_ring.c (v10 fix 3, part ii).

    THE v9 BUG IN ONE LINE.  bulk_coal_tick() was handed the `now` sampled at
    the TOP of the loop iteration while g_coal_t0 is stamped from a LATER
    mtime() inside ring_send2() further down the same iteration, so `now - t0`
    went negative - and as a uint64_t that is ~2^64, always >= the age bound.
    Every publish was followed immediately by an age ring.  v10 clamps with a
    signed compare, so a t0 in the future reads as age zero.
    """
    d = now - t0
    return d if d > 0 else 0


def coal_age_v9(now, t0):
    """What v9 computed: the same subtraction, wrapped to 64 bits."""
    return (now - t0) & ((1 << 64) - 1)


def probe_cell(sts, pend_bit):
    """Mirror of plic_probe_pre_drain()'s cell index (v10 fix 2).

    cell 0  INTSTS 0 / pend 0   idle
    cell 1  INTSTS 0 / pend 1   latched and undelivered - the state v9's
                                INTSTS != 0 gate structurally discarded, and
                                the one Linux read out of 0xF0000100C
    cell 2  INTSTS 1 / pend 0   the device counts but does not assert
    cell 3  INTSTS 1 / pend 1   chain healthy, pre-delivery
    """
    return (2 if sts else 0) + (1 if pend_bit else 0)


def probe_v9_would_sample(sts):
    """Mirror of v9's probe gate: it sampled ONLY when INTSTS was nonzero."""
    return bool(sts)


def coal_window_sim(passes, tick_ticks, block_ticks, block_bytes, age_ticks,
                    watermark=TCIP_COAL_WATERMARK,
                    retire_baseline=True, stale_sweep=False, eps=1000):
    """Pure simulation of the payload's L2R_BULK coalescer.  No board.

    One iteration of the model is one main-loop pass.  Inside a pass, in the
    order the payload runs them:

      1. `loop_now` is sampled at the top of the body;
      2. tel_flush() publishes any due block at `loop_now + eps`, i.e. LATER
         than loop_now - that inversion is the whole of the v9 bug;
      3. bulk_coal_tick() sweeps, with a FRESH clock (v10) or with the stale
         `loop_now` it was handed as a parameter (v9, stale_sweep=True).

    retire_baseline models v10's bulk_ring(): the rung baseline advances to the
    published head AND the age reference is re-stamped, so the next age ring
    needs new data plus a fresh window.  With retire_baseline=False the age
    reference survives the ring, which is v9's behaviour.

    Returns the counters the payload publishes, so coal_stats() can be run
    straight off the result.
    """
    head = rung_head = 0
    t0 = 0
    pub = rung = wake = wm = age_n = tick_n = saved_v9 = 0
    next_block = block_ticks

    def fire(why, when):
        rung_ = 1
        if why == TCIP_COAL_WAKE:
            return rung_, 1, 0, 0
        if why == TCIP_COAL_WM:
            return rung_, 0, 1, 0
        return rung_, 0, 0, 1

    for i in range(passes):
        loop_now = i * tick_ticks

        while next_block <= loop_now:
            t_pub = loop_now + eps
            if head == rung_head:
                t0 = t_pub
            head += block_bytes
            pub += 1
            why = coal_decide(0, 0, head - rung_head,
                              coal_age_clamped(t_pub, t0), watermark,
                              age_ticks)
            if why:
                d = fire(why, t_pub)
                rung += d[0]
                wake += d[1]
                wm += d[2]
                age_n += d[3]
                rung_head = head
                if retire_baseline:
                    t0 = t_pub
            else:
                saved_v9 += 1
            next_block += block_ticks

        if head != rung_head:
            if stale_sweep:
                t_sweep = loop_now
                aged = coal_age_v9(t_sweep, t0)
            else:
                t_sweep = loop_now + 2 * eps
                aged = coal_age_clamped(t_sweep, t0)
            why = coal_decide(0, 0, head - rung_head, aged, watermark,
                              age_ticks)
            if why:
                d = fire(why, t_sweep)
                rung += d[0]
                wake += d[1]
                wm += d[2]
                age_n += d[3]
                tick_n += 1
                rung_head = head
                if retire_baseline:
                    t0 = t_sweep

    return {
        "ipc_bulk_blocks": pub,
        "ipc_coal_publishes": pub,
        "ipc_db_bulk_sent": rung,
        "ipc_coal_rings_wake": wake,
        "ipc_coal_rings_wm": wm,
        "ipc_coal_rings_age": age_n,
        "ipc_coal_rings_tick": tick_n,
        # v10 derives it; v9 accumulated it.  Both are returned so the
        # selftest can feed either flavour into coal_stats().
        "ipc_db_coalesced": pub - rung,
        "ipc_db_coalesced_v9": saved_v9,
    }


def coal_expected_blocks_per_wake(age_ms, block_period_ms, sweep=True):
    """What the age rule should yield, given the block cadence.

    TWO REGIMES, and the difference is bulk_coal_tick():

      sweep=True (what the payload does)  the age sweep runs on every main-loop
        pass, i.e. at the 1 ms tick, so the doorbell is rung as soon as the
        oldest unrung byte turns age_ms old - NOT at the next block boundary.
        A batch therefore lasts age_ms of wall clock and holds
        age_ms / period blocks.  75 / 8.3 = 9.0 blocks per wake, 1000 / 75 =
        13.3 wakes per second.

      sweep=False (publish path alone, which is what a pure coal_decide() trace
        models)  the decision is only ever taken when a block is published, so
        the batch closes on the FIRST block whose age has passed the bound:
        1 + ceil(age_ms / period) blocks.

    Watermark rule (b) is not modelled: at 4 ch x u16 x 10 samples the block is
    112 B on the wire and the 32 KiB watermark cannot be reached before the age
    bound fires.
    """
    if block_period_ms <= 0:
        return 0.0
    if sweep:
        return float(age_ms) / float(block_period_ms)
    n = age_ms / float(block_period_ms)
    return 1.0 + float(int(n) + (1 if n > int(n) else 0))


def coal_decide(consumer_state, was_empty, unrung_bytes, unrung_age_ticks,
                watermark=TCIP_COAL_WATERMARK, age_ticks=None):
    """L2R_BULK doorbell decision, IPC_SPEC sec. 7 (payload v8 / TCRNG005).

    A LINE-FOR-LINE mirror of coal_decide() in payload_ring.c.  It exists twice
    on purpose: the C side is the one that runs, this one is the one `selftest`
    can pin without a board.  If you change one, change the other, and add the
    vector that would have caught the difference.

      (a) TCIP_COAL_WAKE  consumer blocked AND the ring just went empty ->
                          non-empty.  The sec. 7 lost-wakeup protocol, kept
                          verbatim; checked FIRST so a real wake-up is never
                          mis-attributed to the watermark.
      (b) TCIP_COAL_WM    unrung bytes reached the watermark.
      (c) TCIP_COAL_AGE   the OLDEST unrung byte is at least the age bound old.

    Nothing unrung -> never ring.  There is nobody to wake.
    """
    if age_ticks is None:
        age_ticks = ticks_per_ms() * TCIP_COAL_AGE_MS
    if unrung_bytes == 0:
        return TCIP_COAL_NONE
    if consumer_state == 1 and was_empty:
        return TCIP_COAL_WAKE
    if unrung_bytes >= watermark:
        return TCIP_COAL_WM
    if unrung_age_ticks >= age_ticks:
        return TCIP_COAL_AGE
    return TCIP_COAL_NONE


def ticks_per_ms():
    """mtime ticks in a millisecond at the nominal 27 MHz timebase."""
    return 27000


def coal_wake_armed(now_ticks, last_ring_ticks, idle_ticks=None):
    """Is rule (a) - the wake - on the table at all?  (payload v8 / TCRNG005)

    Mirrors coal_wake_armed() in payload_ring.c.  Rule (a) is offered only to a
    bulk stream that started or RESUMED, i.e. one with no doorbell for longer
    than TCIP_COAL_WAKE_IDLE_MS.

    Why it is gated: Linux drains L2R_BULK to empty and re-parks between the
    payload's 10 ms blocks, so taken unconditionally rule (a) fires on every
    single block and v8 rings exactly as often as v7 did.  Deferring is safe -
    IPC_SPEC sec. 7's lost-wakeup fix lives in the CONSUMER's idle-flag
    handshake (park, fence, re-read head, unpark if non-empty), which v8 does
    not touch, and rule (c) bounds the deferral at TCIP_COAL_AGE_MS.  The idle
    bound is two age bounds so ordinary tick jitter cannot re-arm it.
    """
    if idle_ticks is None:
        idle_ticks = ticks_per_ms() * TCIP_COAL_WAKE_IDLE_MS
    return 1 if (now_ticks - last_ring_ticks) > idle_ticks else 0


def plic_guard_masks(src, dry_count, dry_limit=16, exempt_src=TCIP_IPI_SRC_IN):
    """Would the unproductive-claim guard mask `src` after `dry_count` dry claims?

    Mirrors trap_handler() in payload_ring.c, amendment 21.  The source we own
    is EXEMPT: a dry claim on it means something else already drained the
    counter (the armed fallback poll, or an earlier turn of the same claim
    loop), which with a LEVEL trigger is a race and not a stuck level.  Masking
    it would be permanent, silent deafness - the v8 fix-1 failure mode.
    """
    if src == exempt_src:
        return False
    return dry_count >= dry_limit


# --------------------------------------------------------------------------
# TC-IPC v2 pure functions (unit-tested by `selftest`, no hardware needed).
# These are the reference decoder AND the reference producer: every rule they
# implement is quoted from IPC_SPEC.md next to the code.
# --------------------------------------------------------------------------

U32 = 0xFFFFFFFF


def pending_bits(words):
    """Source numbers for every set bit of a PLIC word array, in order.

    `words` is the eight-word pending (or enable) array, word i covering
    sources 32i..32i+31.  Pure, and the whole of instrument (2) is built on it.
    """
    out = []
    for i, w in enumerate(words):
        for b in range(32):
            if w & (1 << b):
                out.append(32 * i + b)
    return out


def src_label(src):
    """A human name for a PLIC source number, or the honest admission."""
    return PLIC_SRC_NAMES.get(src, "UNKNOWN - this project has never named it")


def pending_map(gated, base):
    """Annotate the sticky pending capture against its ambient baseline.

    Returns one record per source that appeared in either array:

        src      the source number
        name     src_label(src)
        gated    it pended while a doorbell was sitting in the mailbox
        base     it pended in the unconditional 1 Hz sample too
        novel    gated and NOT base - the theory-B candidates

    The subtraction is the entire method: ambient sources light in both, so
    what is left in `novel` lit up exactly when there was a doorbell to see.
    """
    g = set(pending_bits(gated))
    b = set(pending_bits(base))
    out = []
    for src in sorted(g | b):
        out.append({
            "src": src,
            "name": src_label(src),
            "gated": src in g,
            "base": src in b,
            "novel": (src in g) and (src not in b),
        })
    return out


def pending_novel(gated, base):
    """Just the theory-B candidate source numbers."""
    return [r["src"] for r in pending_map(gated, base) if r["novel"]]


def dual_base_verdict(h):
    """Instrument (1): does CSR 0xfc1 hand this hart a different window?

    Returns (state, text) where state is one of PLIC_CHAIN_*.  A single
    mismatched pair is decisive: the same nominal word read through two bases
    returned different data, which is what a hart-local ALIAS means.
    """
    if h.get("plic_csr_base_trapped"):
        return (PLIC_CHAIN_WARN,
                "CSR 0xfc1 TRAPS on this hart - there is no CSR-advertised "
                "PLIC base to compare against, so the dual read degenerates "
                "into the literal 0x%09X twice" % PLIC_BASE_ADDR)
    csr = h.get("plic_csr_base_raw", 0)
    if h.get("plic_dual_samples", 0) == 0:
        return (PLIC_CHAIN_NA,
                "no dual-base pair was ever taken: nothing pended and INTSTS "
                "was never loaded (CSR 0xfc1 = 0x%X)" % csr)
    if h.get("plic_dual_mismatch", 0):
        return (PLIC_CHAIN_BREAK,
                "THEORY A CONFIRMED: %d of %d pairs DIFFERED.  CSR 0xfc1 "
                "(0x%X) addresses a hart-local ALIAS of the PLIC, not the "
                "same window as the literal 0x%09X"
                % (h["plic_dual_mismatch"], h["plic_dual_samples"],
                   csr, PLIC_BASE_ADDR))
    return (PLIC_CHAIN_OK,
            "%d pairs, 0 mismatches: CSR 0xfc1 (0x%X) and the literal "
            "0x%09X are the same window.  Theory A is NOT an addressing "
            "artefact - if it holds, it holds inside one PLIC"
            % (h["plic_dual_samples"], csr, PLIC_BASE_ADDR))


def claim_ring_decode(h):
    """Instrument (3): name every id the one-shot window claimed.

    Returns a list of "N  <name>" strings in claim order, longest-prefix
    annotated, with the theory-B callout attached to the first id that is not
    one of the four mailbox sources.
    """
    out = []
    ring = h.get("plic_win_ring") or []
    for i in range(min(h.get("plic_win_ring_n", 0), len(ring))):
        src = ring[i]
        tag = ""
        if src not in MBOX_SRCS:
            tag = "   <== NEW SOURCE FOUND: %d" % src
        elif src == TCIP_IPI_SRC_IN:
            tag = "   <== OURS, claimed on this hart"
        out.append("%-4d %s%s" % (src, src_label(src), tag))
    return out


def plic_theory_verdict(h):
    """Which of the three theories the capture supports, and why.

    Evaluated in order of how decisive the evidence is:

      works   an external trap landed and drained a doorbell.  No theory is
              needed; whatever v11 changed by accident, it works.
      B       a source outside 109..112 was CLAIMED in the window, or a bit
              lit in the gated sticky capture that the ambient baseline never
              shows.  Either way there is a source number carrying our
              doorbell that this project had not watched.
      A       the dual-base read mismatched: the CSR window is an alias.
      C       the window ran, claimed nothing for the mailbox, and no novel
              bit ever pended.  The line is not routed to this hart.
    """
    if not h.get("has_v10"):
        return (PLIC_THEORY_NODATA, "no v10 block in this header")
    if h.get("plic_ext_trap_count", 0) and h.get("ipc_db_rx_isr", 0):
        return (PLIC_THEORY_WORKS,
                "%d external traps, %d doorbells drained by the ISR.  The "
                "chain DELIVERS on this hart; none of the three theories is "
                "needed." % (h["plic_ext_trap_count"], h["ipc_db_rx_isr"]))
    novel = pending_novel(h.get("plic_pending_or") or [],
                          h.get("plic_pending_base_or") or [])
    new_src = h.get("plic_win_new_src", 0)
    if new_src:
        return (PLIC_THEORY_B,
                "THEORY B: source %d was CLAIMED on this hart's PLIC and it "
                "is not one of 109..112.  %s.  The mailbox is reachable here "
                "under a different source numbering."
                % (new_src, src_label(new_src)))
    if novel:
        return (PLIC_THEORY_B,
                "THEORY B: source(s) %s pended EXACTLY when a doorbell was "
                "sitting in the mailbox and never in the ambient baseline.  "
                "That is the doorbell, under a number nobody watched."
                % ", ".join(str(x) for x in novel))
    if h.get("plic_dual_mismatch", 0):
        return (PLIC_THEORY_A,
                "THEORY A: the dual-base read mismatched %d times.  This "
                "hart sees a PLIC alias, and source 110's gateway does not "
                "route into it." % h["plic_dual_mismatch"])
    if h.get("plic_win_state", 0) != 2:
        return (PLIC_THEORY_NODATA,
                "the claim-identification window has not closed yet "
                "(state %d) - re-read status after t+%d ms"
                % (h.get("plic_win_state", 0),
                   TC_PLIC_WIN_DELAY_MS + TC_PLIC_WIN_LEN_MS))
    return (PLIC_THEORY_C,
            "THEORY C: the window enabled every source 1..%d with the poll "
            "drain suspended for %d ms, took %d claims and %d traps, and not "
            "one of them was the mailbox; no novel bit ever pended and the "
            "dual-base read is clean.  The dev1 M2R line is NOT ROUTED to "
            "this hart on any numbering - the little core cannot take it as "
            "an interrupt and the poll fallback is not a workaround, it is "
            "the transport."
            % (TC_PLIC_WIN_SRC_MAX - 1, h.get("plic_win_dur_us", 0) // 1000,
               h.get("plic_win_claims", 0), h.get("plic_win_traps", 0)))


def tcip_pad8(n):
    """Payloads are padded to an 8-byte boundary (spec sec. 4)."""
    return (n + 7) & ~7


def tcip_decode_bits(v, table):
    names = [n for bit, n in table if v & bit]
    left = v & ~sum(bit for bit, _ in table)
    if left:
        names.append("0x%x" % left)
    return "|".join(names) if names else "-"


def tcip_parse_hdr(blob):
    out = {}
    for name, off, fmt in TCIP_HDR_FIELDS:
        out[name] = struct.unpack_from(fmt, blob, off)[0]
    out["little_feature"] = (out["little_feature_hi"] << 32) | out["little_feature_lo"]
    out["linux_feature"] = (out["linux_feature_hi"] << 32) | out["linux_feature_lo"]
    out["mcause"] = (out["mcause_hi"] << 32) | out["mcause_lo"]
    out["mepc"] = (out["mepc_hi"] << 32) | out["mepc_lo"]
    out["mtval"] = (out["mtval_hi"] << 32) | out["mtval_lo"]
    out["flags_str"] = tcip_decode_bits(out["flags"], TCIP_FLAGS)
    out["little_feature_str"] = tcip_decode_bits(out["little_feature"], TCIP_FEATURES)
    # spec sec. 9: the window is invalid until magic+version match AND flags.bit0
    out["valid"] = (out["magic"] == TCIP_MAGIC and out["version"] == TCIP_VERSION
                    and (out["flags"] & 1) != 0)
    return out


def tcip_parse_desc(blob, off=0):
    d = {}
    for name, o, fmt in TCIP_DESC_FIELDS:
        d[name] = struct.unpack_from(fmt, blob, off + o)[0]
    # spec sec. 3: indices are free-running u32 byte counters; EVERY comparison
    # is a wrapping difference, or it breaks 87 minutes into a run.
    d["used"] = (d["head"] - d["tail"]) & U32
    d["free"] = d["size"] - d["used"] if d["size"] else 0
    return d


def tcip_frame(mtype, payload, seq):
    """One framed record: u16 len | u16 type | u32 seq | payload | pad8 (sec. 4)."""
    n = len(payload)
    if not (0 < n <= TCIP_MAX_MSG):
        raise ValueError("len must be 0 < len <= %d (spec sec. 4), got %d"
                         % (TCIP_MAX_MSG, n))
    return (struct.pack("<HHI", n, mtype & 0xFFFF, seq & U32) + payload
            + b"\x00" * (tcip_pad8(n) - n))


def tcip_fullness(size, head, tail, length):
    """The producer's accept/reject decision, spec sec. 4 as corrected by
    amendment 12: with skip_bytes the FULL cost of a wrap SKIP,
        accept iff  size - (head - tail) >= skip_bytes + 8 + len_padded
    Returns {need, skip, free, ok}."""
    used = (head - tail) & U32
    free = size - used
    need = 8 + tcip_pad8(length)
    pos = head & (size - 1)
    rem = size - pos                      # always a multiple of 8 and >= 8
    skip = rem if rem < need else 0
    return {"need": need, "skip": skip, "free": free, "pos": pos,
            "ok": free >= skip + need}


def tcip_skip_record(skip_bytes):
    """A SKIP is 8 bytes, header only; len = remaining - 8; seq = 0xFFFFFFFF and
    is excluded from sequence accounting (spec sec. 4)."""
    return struct.pack("<HHI", skip_bytes - 8, T_SKIP, U32)


def tcip_walk(data, size, tail, head, limit=None):
    """Read-only walk of [tail, head).  Never advances anything; returns the
    records it could decode plus a `bad` marker if the framing stops making
    sense.  Unknown types are decoded structurally and counted, never fatal
    (spec sec. 4/sec. 6)."""
    out = []
    t = tail & U32
    guard = 0
    while ((head - t) & U32) != 0 and guard < 100000:
        guard += 1
        avail = (head - t) & U32
        if avail < 8 or avail > size:
            out.append({"bad": "avail=%d" % avail, "off": t})
            break
        pos = t & (size - 1)
        ln, ty, sq = struct.unpack_from("<HHI", data, pos)
        total = 8 + ln if ty == T_SKIP else 8 + tcip_pad8(ln)
        if ln > TCIP_MAX_MSG or total > avail or (total & 7):
            out.append({"bad": "len=%d type=0x%04X total=%d avail=%d"
                        % (ln, ty, total, avail), "off": t})
            break
        rec = {"off": t, "pos": pos, "len": ln, "type": ty, "seq": sq,
               "name": TCIP_TYPES.get(ty, "0x%04X" % ty), "total": total,
               "payload": bytes(data[pos + 8:pos + 8 + ln]) if ty != T_SKIP else b""}
        out.append(rec)
        t = (t + total) & U32
    if limit is not None and len(out) > limit:
        out = out[-limit:]
    return out


def tcip_parse_block(payload):
    """Block header, spec sec. 5: 24 bytes, then n_samples x n_ch interleaved."""
    if len(payload) < 24:
        return None
    (t0_lo, t0_hi, period, n_samples, n_ch, fmt, ch_map,
     seq_block) = struct.unpack_from("<IIIIBBHI", payload, 0)
    width = TCIP_FMT_BYTES.get(fmt, 0)
    want = n_samples * n_ch * width
    b = {"t0": (t0_hi << 32) | t0_lo, "period_ticks": period,
         "n_samples": n_samples, "n_ch": n_ch, "fmt": fmt,
         "fmt_str": TCIP_FMT.get(fmt, "?"), "ch_map": ch_map,
         "seq_block": seq_block, "body": len(payload) - 24, "want": want,
         "ok": (want == len(payload) - 24 and 1 <= n_ch <= 8 and width != 0)}
    if b["ok"] and fmt == 0 and n_samples:
        b["first"] = list(struct.unpack_from("<%dH" % n_ch, payload, 24))
        b["last"] = list(struct.unpack_from(
            "<%dH" % n_ch, payload, 24 + (n_samples - 1) * n_ch * 2))
    return b


def tcip_parse_hello(payload):
    """HELLO, spec sec. 8 amendment 2: byte-exact 92 bytes."""
    if len(payload) != 92:
        return None
    f = struct.unpack_from("<15I", payload, 0)
    tag = payload[60:92].split(b"\x00")[0].decode("ascii", "replace")
    return {
        "proto_rev": f[0], "build_id": f[1], "boot_count": f[2],
        "timebase_hz_nominal": f[3], "mtime": (f[5] << 32) | f[4],
        "l2r_bulk_off": f[6], "l2r_bulk_size": f[7],
        "l2r_prio_off": f[8], "l2r_prio_size": f[9],
        "r2l_off": f[10], "r2l_size": f[11], "max_msg": f[12],
        "feature_bits": (f[14] << 32) | f[13], "build_tag": tag,
    }


def tcip_parse_tsresp(payload):
    """TIME_SYNC_RESP, spec sec. 8 amendment 8: 20 bytes of little-core ticks."""
    if len(payload) != 20:
        return None
    tok, rlo, rhi, tlo, thi = struct.unpack_from("<5I", payload, 0)
    return {"token": tok, "rx_ticks": (rhi << 32) | rlo,
            "tx_ticks": (thi << 32) | tlo}


def tcip_tsreq(token, mono_ns):
    """TIME_SYNC_REQ, spec sec. 8 amendment 8: {token, mono_ns lo, hi}."""
    return struct.pack("<III", token & U32, mono_ns & U32, (mono_ns >> 32) & U32)


def tcip_parse_fault(payload):
    if len(payload) != 36:
        return None
    f = struct.unpack_from("<9I", payload, 0)
    return {"trap_count": f[0], "mcause": (f[2] << 32) | f[1],
            "mepc": (f[4] << 32) | f[3], "mtval": (f[6] << 32) | f[5],
            "mtime": (f[8] << 32) | f[7]}


# --------------------------------------------------------------------------
# /dev/mem plumbing
# --------------------------------------------------------------------------

def safe_flush(mm):
    """mmap.flush() on a /dev/mem VM_IO mapping raises EINVAL on this kernel.

    The mapping is O_SYNC (uncached) so there is nothing to flush anyway; the
    store has already reached DRAM by the time flush() would be called.  Hit on
    hardware 2026-08-23.  Returns True if the flush actually happened.
    """
    try:
        mm.flush()
        return True
    except (OSError, ValueError):
        return False


class Devmem(object):
    def __init__(self):
        try:
            self.fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        except OSError as e:
            die("cannot open /dev/mem (%s).\n"
                "  Run as root.  If it is a permission/limit problem the kernel may have\n"
                "  CONFIG_STRICT_DEVMEM=y -- check with: zcat /proc/config.gz | grep DEVMEM\n"
                "  (RESEARCH.md Q5).  Fall back to the U-Boot recipe in README.md." % e)
        self._maps = []

    def window(self, phys, length):
        """Return (mmap_obj, offset_of_phys_within_it)."""
        ps = mmap.PAGESIZE
        base = phys & ~(ps - 1)
        delta = phys - base
        total = ((delta + length + ps - 1) // ps) * ps
        try:
            mm = mmap.mmap(self.fd, total, mmap.MAP_SHARED,
                           mmap.PROT_READ | mmap.PROT_WRITE, offset=base)
        except OSError as e:
            die("mmap(/dev/mem, 0x%x, 0x%x) failed: %s\n"
                "  Likely CONFIG_STRICT_DEVMEM=y (RESEARCH.md Q5)." % (base, total, e))
        self._maps.append(mm)
        return mm, delta


class Reg(object):
    """A single 32-bit MMIO register, accessed with real 4-byte loads/stores."""

    def __init__(self, dev, phys):
        mm, off = dev.window(phys, 4)
        self._cell = ctypes.c_uint32.from_buffer(mm, off)
        self.phys = phys

    def read(self):
        return self._cell.value

    def write(self, v):
        self._cell.value = v & 0xFFFFFFFF


def die(msg, code=1):
    sys.stderr.write("little_core: " + msg + "\n")
    sys.exit(code)


def read_file(path):
    try:
        with open(path, "r") as f:
            return f.read()
    except IOError:
        return ""


# --------------------------------------------------------------------------
# Shared-window access
# --------------------------------------------------------------------------

class Shm(object):
    def __init__(self, dev):
        self.mm, self.off = dev.window(SHM_BASE, SHM_MAP_LEN)

    def header(self):
        blob = self.mm[self.off:self.off + HDR_PARSE_LEN]
        return parse_header(blob)

    def ring(self):
        a = self.off + RING_OFFSET
        return self.mm[a:a + RING_SIZE]

    def text(self):
        h = self.header()
        return ring_linearise(self.ring(), h["heartbeat_ring_head"])


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def _dw_version_str(v):
    """DW_apb_timer component version: four ASCII digits, e.g. 0x3231312A = '112*'."""
    if not v:
        return ""
    ch = [chr((v >> (8 * i)) & 0xFF) for i in range(3, -1, -1)]
    if all(c.isdigit() for c in ch[:3]):
        # DesignWare packs the version as ASCII "XYZ" + a letter-revision byte,
        # '*' meaning "no letter": 0x3130372A = "107*" = v1.07, so
        # 0x3231312A = "211*" = v2.11.
        suffix = "" if ch[3] == "*" else ch[3]
        return ("DW_apb_timer v%s.%s%s%s  => the APB side is alive"
                % (ch[0], ch[1], ch[2], suffix))
    return "".join(c if 32 <= ord(c) < 127 else "." for c in ch)


def cmd_status(argv):
    dev = Devmem()
    shm = Shm(dev)
    h = shm.header()
    print("shared window @ 0x%08X  (header 0x000..0x%03X, ring 0x%04X + %d B)"
          % (SHM_BASE,
             (HDR_V3_LEN if h.get("has_v3") else
              HDR_V2_LEN if h["has_v2"] else HDR_V1_LEN) - 1,
             RING_OFFSET, RING_SIZE))
    if not h["valid"]:
        print("  !! magic=0x%08X version=%d -- little core has not booted this payload"
              % (h["magic"], h["version"]))
    width = max(len(n) for n, _, _ in HDR_FIELDS)
    for name, off, _ in HDR_FIELDS:
        v = h[name]
        if name in HEX_FIELDS:
            s = "0x%X" % v
        else:
            s = str(v)
        extra = ""
        if name == "flags":
            extra = "  " + h["flags_str"]
        elif name == "build_id":
            extra = "  '" + h["build_id_str"] + "'"
        elif name == "misa" and v:
            extra = "  V=%d (1 => big core!)" % ((v >> 21) & 1)
        elif name == "cpu_hz_measured" and v:
            extra = "  %.3f MHz" % (v / 1e6)
        elif name == "uptime_ns" and v:
            extra = "  %.3f s" % (v / 1e9)
        print("  +0x%03X  %-*s = %s%s" % (off, width, name, s, extra))
    print("  +0x%03X  %-*s = %s" % (HDR_BITMAP_OFF, width, "plic_seen",
                                    h["plic_seen"] if h["plic_seen"] else "-"))

    if h["has_v2"]:
        print("  --- v2 block (payload %s, header v%d) ---"
              % (h["build_id_str"], h["version"]))
        for name, off, _ in HDR_FIELDS_V2:
            v = h[name]
            extra = ""
            if name == "timer_hz_measured" and v:
                extra = "  %.3f MHz" % (v / 1e6)
            elif name == "mtime_ld64_broken":
                extra = "  <- CLINT 64-bit ld mirrors the low word" if v else "  (ld is sane)"
            elif name == "timer_running":
                extra = "" if v else "  <- TIMER0 still not counting"
            print("  +0x%03X  %-*s = %s%s"
                  % (off, width, name, ("0x%X" % v) if name in HEX_FIELDS else v, extra))
        for i, g in enumerate(h["cmu_gates"]):
            changed = g["after"] ^ g["before"]
            want = (g["before"] | g["bits"]) & ~g["clr"]
            print("  +0x%03X  %-*s = 0x%08X set 0x%08X clr 0x%08X : 0x%08X -> 0x%08X%s"
                  % (0x110 + 4 * i, width, "cmu_gate[%d]" % i, g["phys"], g["bits"],
                     g["clr"], g["before"], g["after"],
                     "" if g["after"] == want
                     else "   !! unexpected delta 0x%08X" % changed))
    elif h["valid"]:
        print("  (v%d payload -- no v2 fields; rebuild with TCSPK002 for the timer"
              " and CLINT fixes)" % h["version"])

    if h.get("has_v3"):
        print("  --- v3 (%s): CLINT tick, THE DELIVERABLE ---" % h["build_id_str"])
        print("  +0x200  mtimecmp                 = 0x%X  (CLINT + 0x4000 + 8*hart)"
              % h["clint_mtimecmp_addr"])
        print("  +0x1F8  period                   = %d ticks  = %.3f ms @ 27 MHz"
              % (h["clint_period_ticks"], h["clint_period_ticks"] / 27000.0))
        print("  +0x190  clint_tick_count         = %d" % h["clint_tick_count"])
        print("  +0x230  clint_stats_reset_tick   = %d  (min/max/hist cover ticks after this)"
              % h["clint_stats_reset_tick"])
        n = h["clint_tick_count"] - h["clint_stats_reset_tick"]
        print("  +0x198  clint_jitter_min_ns      = %d  (%.3f us)"
              % (h["clint_jitter_min_ns"], h["clint_jitter_min_ns"] / 1000.0))
        print("  +0x1A0  clint_jitter_max_ns      = %d  (%.3f us)"
              % (h["clint_jitter_max_ns"], h["clint_jitter_max_ns"] / 1000.0))
        print("  +0x1A8  clint_jitter_last_ns     = %d  (%.3f us)"
              % (h["clint_jitter_last_ns"], h["clint_jitter_last_ns"] / 1000.0))
        if n > 0:
            print("  +0x1B0  clint_jitter_mean_ns     = %d  (%.3f us over %d ticks)"
                  % (h["clint_jitter_sum_ns"] // n,
                     h["clint_jitter_sum_ns"] / float(n) / 1000.0, n))
        print("  +0x21C  clint_late_count         = %d  (deadlines missed by >= 1 period)"
              % h["clint_late_count"])
        print("  +0x220  clint_isr_ns_max         = %d  (%.3f us ISR body)"
              % (h["clint_isr_ns_max"], h["clint_isr_ns_max"] / 1000.0))
        print("  +0x228  clint_isr_ns_last        = %d" % h["clint_isr_ns_last"])
        print("  +0x218  clint_mtimecmp_ld64      = 0x%016X  vs lw 0x%016X  broken=%d"
              % (h["clint_mtimecmp_ld64"], h["clint_mtimecmp_lw"],
                 h["clint_mtimecmp_ld64_broken"]))
        tot = sum(h["clint_jitter_hist"]) or 1
        print("  +0x1B8  clint_jitter_hist:")
        for i, c in enumerate(h["clint_jitter_hist"]):
            e = h["clint_hist_edges_us"][i]
            label = ("< %d us" % e) if e else (">= %d us" % h["clint_hist_edges_us"][i - 1])
            bar = "#" * int(round(40.0 * c / tot))
            print("            %-10s %10d  %5.1f%%  %s" % (label, c, 100.0 * c / tot, bar))

        print("  --- v3: DW APB timer diagnosis (secondary) ---")
        print("  +0x264  rst_in_reset_on_entry    = %d  %s"
              % (h["rst_in_reset_on_entry"],
                 "<- TIMER0 WAS held in reset" if h["rst_in_reset_on_entry"]
                 else "(TIMER0 was already released)"))
        print("  +0x254  0x%08X (SYSCTL_RESET_TIMER0 grp, mask_rw 0x%05X)"
              "  before=0x%08X asserted=0x%08X after=0x%08X pulsed=%d"
              % (RST_BASE + h["rst_reg_off"], h["rst_mask_rw"], h["rst_before"],
                 h["rst_asserted"], h["rst_after"], h["rst_pulsed"]))
        print("  +0x268  timer_clk_cfg (0x%08X)  = 0x%08X  div=/%d  src=%.3f MHz "
              "(parent %.3f MHz)"
              % (CMU_BASE + 0x54, h["timer_clk_cfg_raw"], h["timer_src_div"],
                 h["timer_src_hz"] / 1e6, h["timer_src_parent_hz"] / 1e6))
        print("  +0x278  timer_comp_version       = 0x%08X  %s"
              % (h["timer_comp_version"], _dw_version_str(h["timer_comp_version"])))
        print("  +0x27C  dwt_freerun_moved        = %d   +0x280 dwt_userdef_moved = %d"
              % (h["dwt_freerun_moved"], h["dwt_userdef_moved"]))
        if h["dwt_freerun_moved"] and not h["dwt_userdef_moved"]:
            print("          ^^ free-run counts but user-defined does not:"
                  " the clock is fine, the RELOAD path is the fault")
        elif not h["dwt_freerun_moved"]:
            print("          ^^ not even free-running: still no functional clock"
                  " (mux/gate/pad), not a mode problem")
        print("  +0x288  dwt_dbg (CONTROL / LOAD_COUNT / CURRENT_VALUE):")
        for i, st in enumerate(h["dwt_steps"]):
            print("            [%d] ctl=0x%08X load=0x%08X cur=0x%08X   %s"
                  % (i, st["ctrl"], st["load"], st["cur"], st["name"]))

        print("  --- v3: boot / bus probes ---")
        print("  +0x308  mtime_at_boot            = 0x%016X  (%.3f s of CLINT uptime)"
              % (h["mtime_at_boot"], h["mtime_at_boot"] / 27e6))
        if h["spike_boot_count"] > 1:
            print("          boot_count=%d and mtime_at_boot != 0 => the CLINT counter"
                  " survives a little-core reset pulse" % h["spike_boot_count"]
                  if h["mtime_at_boot"] else
                  "          boot_count=%d but mtime_at_boot == 0 => the CLINT IS reset"
                  " with the core" % h["spike_boot_count"])
        print("  +0x310  dram64_probe             = %d  %s"
              % (h["dram64_probe"],
                 DRAM64_VERDICT.get(h["dram64_probe"], "?")))
        print("  +0x328  dram64_slot              = 0x%016X   ld=0x%016X  lw=0x%016X"
              % (h["dram64_slot"], h["dram64_ld"], h["dram64_lw"]))
    elif h["valid"] and h["version"] < 3:
        print("  (v%d payload -- no v3 fields; rebuild with TCSPK003 for the CLINT"
              " tick and the DW timer diagnosis)" % h["version"])

    if h.get("has_v4"):
        print("  --- v4: TC-IPC v2 transport (see `little_core.py ipc` for the window) ---")
        print("  +0x330  ipc window               = 0x%08X  ver=%d flags=0x%04X %s"
              % (h["ipc_base"], h["ipc_version"], h["ipc_flags"],
                 tcip_decode_bits(h["ipc_flags"], TCIP_FLAGS)))
        print("  +0x340  boot=%-6d heartbeat=%-10d linux_up=%d hello_sent=%d ack=%d"
              % (h["ipc_boot_count"], h["ipc_heartbeat"], h["ipc_linux_up"],
                 h["ipc_hello_sent"], h["ipc_hello_ack_seen"]))
        print("  +0x348  R2L consumed=%-8d unknown=%-6d xlt=%-6d skip=%-6d resync=%d"
              % (h["ipc_r2l_msgs"], h["ipc_r2l_unknown"], h["ipc_r2l_xlt"],
                 h["ipc_r2l_skips"], h["ipc_r2l_resync"]))
        print("  +0x35C  PRIO sent=%-8d dropped=%-6d | BULK blocks=%-8d dropped=%-6d"
              " overrun=%d"
              % (h["ipc_prio_sent"], h["ipc_prio_dropped"], h["ipc_bulk_blocks"],
                 h["ipc_bulk_dropped"], h["ipc_tel_overrun"]))
        print("  +0x36C  timesync=%-8d keepalive=%-8d seq_block=%d"
              % (h["ipc_timesync_count"], h["ipc_keepalive_count"],
                 h["ipc_tel_seq_block"]))
        print("  +0x374  doorbell tx=%-8d rx=%-8d stray(total)=%-6d via PLIC=%d"
              % (h["ipc_doorbell_tx"], h["ipc_doorbell_rx"], h["ipc_stray_dev0"],
                 h["ipc_db_rx_plic"]))
        print("  +0x380  PLIC sources that fired  = %s   first=%s"
              % (h["ipc_plic_srcs"] or "none (polling only, which still works)",
                 h["ipc_plic_first_src"] or "-"))
        if h.get("has_v7") and not h["ipc_plic_srcs"] and h["ipc_doorbell_rx"]:
            print("          => WARNING: doorbells are arriving but NOTHING has "
                  "claimed PLIC %d.  That is the v7 failure mode (fix 1) and it "
                  "must not survive into v8: check that source %d is still "
                  "enabled in context 0 and that the trigger is LEVEL "
                  "(amendment 20)." % (TCIP_IPI_SRC_IN, TCIP_IPI_SRC_IN))
        print("  +0x3A0  doorbell ISR ns          = max %d  last %d"
              % (h["ipc_isr_ns_max"], h["ipc_isr_ns_last"]))
        print("  +0x3C0  INTCLR encoding          = %s  (flips=%d, INTSET value=0x%X,"
              " lines seen=0x%04X)"
              % ("(1 << line)" if h["ipc_intclr_enc"] else "line number",
                 h["ipc_intclr_flips"], h["ipc_ipi_send_val"], h["ipc_rx_line_mask"]))
        if h["ipc_intclr_flips"] == 0 and h["ipc_doorbell_rx"]:
            print("          => amendment 6 (final) confirmed on silicon: the "
                  "mailbox SET/CLEAR registers take a LINE NUMBER")
        if h["ipc_intclr_flips"]:
            print("          => WARNING: the payload had to flip the INTCLR "
                  "encoding.  That contradicts the vendor sources (amendment "
                  "6/16); say so before trusting anything else here.")
        if h["ipc_rx_line_mask"] and h["ipc_rx_line_mask"] != 0x0001:
            print("          => WARNING: doorbells arrived on lines other than "
                  "line 0 (mask 0x%04X).  Only line 0 is enabled in INTEN "
                  "(bit 16), so anything else counts in INTSTS but can never "
                  "raise the PLIC - that was the v5 bug."
                  % h["ipc_rx_line_mask"])
        if h["ipc_stray_dev0"] and not h.get("has_v5"):
            print("          => WARNING: doorbells are arriving on IPI device 0, "
                  "not device 1.  Spec sec. 7 says device 1; check the Linux side.")
        if h["ipc_fault_emitted"]:
            print("  ** the payload trapped and parked; FAULT emitted %d time(s)"
                  % h["ipc_fault_emitted"])

    if h.get("has_v5"):
        print("  --- v5+: self-describing doorbell map ---")
        print("  +0x3F0  out INTSET=0x%08X   in INTSTS=0x%08X INTCLR=0x%08X  map rev %d"
              % (h["ipc_db_out_addr"], h["ipc_db_in_sts_addr"],
                 h["ipc_db_in_clr_addr"], h["ipc_map_rev"]))
        if h["ipc_map_rev"] != TCIP_MAP_REV:
            print("          => WARNING: payload reports map rev %d, this tool "
                  "speaks rev %d" % (h["ipc_map_rev"], TCIP_MAP_REV))
        if h["ipc_db_in_sts_addr"] != TCIP_D1_M2R_INTSTS:
            print("          => WARNING: the payload is NOT listening where this "
                  "tool rings (0x%08X)" % TCIP_D1_M2R_INTSET)
        if h["ipc_db_out_addr"] != TCIP_D2_M2R_INTSET:
            print("          => WARNING: the payload rings 0x%08X, but this tool "
                  "listens on dev2 M2R (INTSTS 0x%08X).  Anything before v7 rang "
                  "an R2M half, which amendment 18 says has no PLIC output at "
                  "all." % (h["ipc_db_out_addr"], TCIP_D2_M2R_INTSTS))
        print("  +0x3E8  INTEN written by the payload: produce-half=%s "
              "consume-half(dev1 M2R)=0x%08X"
              % ("none (amendment 19: the consumer owns INTEN)"
                 if h["ipc_produce_inten"] == 0
                 else "0x%08X  <- v6-era mirror on dev0 R2M"
                      % h["ipc_produce_inten"],
                 h["ipc_consume_inten"]))
        if h["ipc_produce_inten"]:
            print("          => WARNING: the payload is writing INTEN on a half "
                  "it only produces into.  Amendment 19 makes that the "
                  "consumer's register; rebuild the payload as v7.")
        _en = h["ipc_consume_inten"]
        print("          => decoded: line enable mask 0x%04X (lines %s), "
              "counter reset %d, device IRQ enable %d"
              % (_en >> 16,
                 ",".join(str(i) for i in range(16) if (_en >> (16 + i)) & 1)
                 or "none",
                 (_en >> 1) & 1, _en & 1))
        if not ((_en >> (16 + TCIP_IPI_LINE)) & 1):
            print("          => WARNING: the line this tool rings (line %d) is "
                  "NOT in the payload's enable mask; the PLIC can never fire."
                  % TCIP_IPI_LINE)
        if not (_en & 1):
            print("          => WARNING: INTEN bit 0 is clear - the device "
                  "interrupt is gated off (NuttX k230_ipi_finish state).")
        print("  +0x3D0  strays on the halves we do not own: dev1 R2M=%-6d "
              "(sts 0x%08X)  dev0 M2R=%-6d (sts 0x%08X)"
              % (h["ipc_stray_d1_r2m"], h["ipc_stray_d1_r2m_sts"],
                 h["ipc_stray_d0_m2r"], h["ipc_stray_d0_m2r_sts"]))
        if h["ipc_stray_d1_r2m"]:
            print("          => WARNING: something is ringing dev1 R2M "
                  "(0x%08X).  That is the v4 map: the Linux side is stale, "
                  "rebuild it against amendment 13." % TCIP_D1_R2M_INTSET)
        if h["ipc_stray_d0_m2r"]:
            print("          => note: dev0 M2R is pending (0x%08X).  Either a "
                  "spike-era tool is ringing it, or the payload's own v4-era "
                  "doorbells were never drained." % M2R_INTSET)
        if h["ipc_plic_unproductive"] or h["ipc_plic_ipi_masked"]:
            print("  +0x3E0  PLIC claims that drained nothing = %d   masked: %s"
                  % (h["ipc_plic_unproductive"],
                     h.get("ipc_plic_masked_srcs") or "none"))
            if h["ipc_plic_ipi_masked"]:
                print("          => a level we cannot ack was storming; those "
                      "sources are masked and the transport is polling.")
        if h.get("ipc_plic_srcs") and any(
                src == TCIP_IPI_SRC_LINUX for src, _ in h["ipc_plic_srcs"]):
            print("          => WARNING: the payload claimed PLIC source %d.  "
                  "That is OUR inbound source (dev2 M2R): it is claiming the "
                  "doorbells it sends us.  v7 must leave %d disabled in its own "
                  "context." % (TCIP_IPI_SRC_LINUX, TCIP_IPI_SRC_LINUX))

    if h.get("has_v7"):
        print("  --- v8 (TCRNG005) fix 1: who takes the inbound doorbell ---")
        print("  +0x408  doorbell rx by ISR=%-8d by fallback poll=%-8d "
              "unaccounted=%d"
              % (h["ipc_db_rx_isr"], h["ipc_db_rx_poll"],
                 h["ipc_db_rx_unaccounted"]))
        if h["ipc_doorbell_rx"]:
            print("          => %.1f%% of %d doorbells came in as a real "
                  "interrupt" % (h["ipc_db_rx_isr_pct"], h["ipc_doorbell_rx"]))
        if h["ipc_db_rx_poll"]:
            print("          => WARNING: the fallback poll took %d doorbell(s).  "
                  "The poll only arms after %d ms with no ISR traffic, so the "
                  "IRQ path stalled at least once.  ipc_poll_fallback=%d says "
                  "how many separate episodes."
                  % (h["ipc_db_rx_poll"], TCIP_POLL_STALL_MS,
                     h["ipc_poll_fallback"]))
        elif h["ipc_poll_fallback"]:
            print("          => note: the fallback armed %d time(s) but drained "
                  "nothing - quiet link, not a broken one."
                  % h["ipc_poll_fallback"])
        if h["ipc_plic_in_masked"]:
            print("          => WARNING: PLIC source %d - OUR OWN INBOUND - is "
                  "MASKED.  Amendment 21 exempts it from the dry-claim guard, "
                  "so this should be unreachable in v8; the payload is deaf on "
                  "the IRQ path and is only alive because of the fallback poll."
                  % TCIP_IPI_SRC_IN)
        if h["ipc_plic_guard_exempt"]:
            print("          => %d dry claim(s) on source %d were exempted "
                  "instead of masking it (amendment 21).  Expected to be small "
                  "and non-fatal; large means the fallback poll is still racing "
                  "the ISR." % (h["ipc_plic_guard_exempt"], TCIP_IPI_SRC_IN))

        print("  --- L2R_BULK doorbell coalescing (v8 fix 2, v9 item (b)) ---")
        print("  +0x430  watermark=%d B  age=%d ms   (as compiled into the payload)"
              % (h["ipc_coal_watermark"], h["ipc_coal_age_ms"]))
        if (h["ipc_coal_watermark"], h["ipc_coal_age_ms"]) != (
                TCIP_COAL_WATERMARK, TCIP_COAL_AGE_MS):
            print("          => note: this tool's defaults are %d B / %d ms; the "
                  "payload's own values above are the ones that ran."
                  % (TCIP_COAL_WATERMARK, TCIP_COAL_AGE_MS))
        print("  +0x418  bulk blocks published=%-8d doorbells rung=%-8d saved=%d"
              % (h["ipc_bulk_blocks"], h["ipc_db_bulk_sent"],
                 h["ipc_db_coalesced"]))
        print("  +0x424  ring reasons: wake=%-8d watermark=%-8d age=%d"
              % (h["ipc_coal_rings_wake"], h["ipc_coal_rings_wm"],
                 h["ipc_coal_rings_age"]))
        print("  +0x438  unrung bulk bytes: now=%-8d high-water=%d"
              % (h["ipc_coal_unrung"], h["ipc_coal_max_unrung"]))
        if h.get("has_v8"):
            # v9 item (c): the honest pair.  See coal_stats() for why v8's
            # single ratio could not be right.
            print("  +0x4A0  rings by source: publish=%-8d age sweep=%d"
                  % (h["coal_rings_publish"], h["ipc_coal_rings_tick"]))
            print("          => %.1f%% of publishes coalesced away (expected: "
                  "that is what coalescing IS)" % h["coal_coalesced_pct"])
            print("          => %.2f blocks per consumer wake  (age bound %d ms; "
                  "1.0 means coalescing bought nothing)"
                  % (h["coal_blocks_per_wake"], h["ipc_coal_age_ms"]))
            print("          => identity: %s  -- %s"
                  % (h["coal_identity_rule"],
                     "HOLDS" if h["coal_identity_ok"] else "VIOLATED"))
            if not h["coal_identity_ok"]:
                print("          => WARNING: saved(%d) + rung(%d) vs "
                      "published(%d) / blocks(%d), rings wake+wm+age=%d.  The "
                      "payload's own counters disagree."
                      % (h["ipc_db_coalesced"], h["ipc_db_bulk_sent"],
                         h["ipc_coal_publishes"], h["ipc_bulk_blocks"],
                         h["ipc_coal_rings_wake"] + h["ipc_coal_rings_wm"]
                         + h["ipc_coal_rings_age"]))
            if h.get("has_v9"):
                print("  +0x4E0  unrung right now: %d blocks / %d B   "
                      "high-water %d blocks"
                      % (h["ipc_coal_blocks_unrung"], h["ipc_coal_unrung"],
                         h["ipc_coal_max_blocks"]))
                _exp = coal_expected_blocks_per_wake(h["ipc_coal_age_ms"], 10.0)
                if h["coal_blocks_per_wake"] < 2.0:
                    print("          => FAIL: %.2f blocks per wake.  The age "
                          "sweep is ringing per BLOCK, not per window - that "
                          "is v9's bug (see coal_age_clamped())."
                          % h["coal_blocks_per_wake"])
                else:
                    print("          => %.2f blocks per wake against ~%.1f "
                          "expected for a %d ms window at ~10 ms blocks."
                          % (h["coal_blocks_per_wake"], _exp,
                             h["ipc_coal_age_ms"]))
        elif h["ipc_db_bulk_sent"] + h["ipc_db_coalesced"]:
            # pre-v9 payload: the old, mixed-denominator number, labelled as
            # the artefact it is rather than as a finding.
            print("          => %.1f%% (v8's mixed-denominator ratio - not a "
                  "percentage of anything; see coal_stats())"
                  % (100.0 * h["ipc_coal_ratio"]))
        if h["ipc_db_prio_sent"] + h["ipc_db_bulk_sent"] != h["ipc_doorbell_tx"]:
            print("          => WARNING: prio(%d) + bulk(%d) != doorbell_tx(%d).  "
                  "Somebody is ringing outside ring_send2()."
                  % (h["ipc_db_prio_sent"], h["ipc_db_bulk_sent"],
                     h["ipc_doorbell_tx"]))

    if h.get("has_v8"):
        print("  --- v9 (TCRNG006) item (a): THE PLIC DELIVERY CHAIN ---")
        print("  +0x440  prio[%d] %d -> %d @0x%09X   thresh[ctx%d] %d -> %d%s"
              % (TCIP_IPI_SRC_IN, h["plic_prio_110_before"], h["plic_prio_110"],
                 h["plic_prio_addr"] or PLIC_PRIO_110, PLIC_CTX,
                 h["plic_ctx0_thresh_before"], h["plic_ctx0_threshold"],
                 "  (written)" if h["plic_thresh_written"] else "  (left alone)"))
        print("  +0x450  enable word 0x%08X   pending word 0x%08X @0x%09X"
              % (h["plic_enable_word_110"], h["plic_pending_word_110"],
                 h["plic_pending_addr"] or PLIC_PENDING_110))
        print("  +0x458  pending samples=%-6d bit%d set=%-6d clear=%d"
              % (h["plic_pending_samples"], TCIP_IPI_SRC_IN,
                 h["plic_pending_seen_1"], h["plic_pending_seen_0"]))
        print("  +0x464  mcause=11 traps=%-6d of which spurious=%d"
              % (h["plic_ext_trap_count"], h["plic_ext_trap_dry"]))
        print("  +0x470  mie=0x%X (MEIE %s)  mstatus=0x%X (MIE %s)  mtvec=0x%X"
              % (h["csr_mie_steady"],
                 "set" if h["csr_mie_steady"] & MIE_MEIE_BIT else "CLEAR",
                 h["csr_mstatus_steady"],
                 "set" if h["csr_mstatus_steady"] & MSTATUS_MIE_BIT else "CLEAR",
                 h["csr_mtvec"]))
        if h.get("has_v9"):
            print("  +0x498  MEIE masked: max=%d us (site: %s)  last=%d us  "
                  "over %d critical sections"
                  % (h["meie_off_us_max"], h["meie_off_us_site_name"],
                     h["meie_off_us_last"], h["meie_cs_count"]))
            if h["meie_off_ok"]:
                print("          => PASS: every masked window is under %d us.  "
                      "v9 measured 28908 us with a blanket mask over the whole "
                      "loop body - that was the inbound-IRQ bug."
                      % MEIE_OFF_US_ACCEPT)
            else:
                print("          => FAIL: %d us >= the %d us bar, at site '%s'.  "
                      "A level source drained inside that window is retracted "
                      "before the hart can be interrupted."
                      % (h["meie_off_us_max"], MEIE_OFF_US_ACCEPT,
                         h["meie_off_us_site_name"]))
        else:
            print("  +0x498  MEIE masked by the main loop: max=%d us  last=%d us"
                  % (h["meie_off_us_max"], h["meie_off_us_last"]))
            if h["meie_off_us_max"] >= 1000:
                print("          => WARNING: the loop holds MEIE off for a whole "
                      "tick period or more.  Fix that before blaming the PLIC.")
        if h["version"] < 11:
            print("  chain verdicts, in delivery order:")
            chain = h.get("plic_chain") or plic_chain_verdicts(h)
            broke = plic_chain_break(chain)
            for link, state, text in chain:
                mark = {"ok": "  ok  ", "break": " BREAK", "warn": " warn ",
                        "n/a": "  n/a "}[state]
                if broke is not None and link > broke:
                    print("    %d %s  (not evaluable: link %d is broken)"
                          % (link, "  --  ", broke))
                    continue
                print("    %d %s %s" % (link, mark, text))
            if broke is None:
                print("          => the chain is WHOLE.  If doorbells are still "
                      "being taken by the poll fallback, the bug is in the "
                      "handler, not in the delivery path.")
            else:
                print("          => FIRST BREAK IS LINK %d.  Everything after "
                      "it is a consequence, not a second bug." % broke)

    if h.get("has_v9") and h["version"] < 11:
        print("  --- v10 (TCRNG007): the golden probe, unconditional ---")
        print("  +0x4B8  probe passes=%-8d  cells [sts/pend]: "
              "0/0=%-8d 0/1=%-8d 1/0=%-8d 1/1=%d"
              % (h["plic_probe_samples"], h["plic_probe_cell_0"],
                 h["plic_probe_cell_1"], h["plic_probe_cell_2"],
                 h["plic_probe_cell_3"]))
        print("  +0x4B0  sticky OR of every pending sample = 0x%08X   "
              "last INTSTS = 0x%08X   (word 0x%09X, bit %d)"
              % (h["plic_pending_word_or"], h["plic_probe_sts_last"],
                 h["plic_pending_addr"] or PLIC_PENDING_110,
                 TCIP_IPI_SRC_IN % 32))
        if h["plic_probe_cell_1"]:
            print("          => %d passes saw the pending bit LATCHED with the "
                  "counter already drained.  That is the state v9's probe was "
                  "blind to and the one Linux read as 0x00044000."
                  % h["plic_probe_cell_1"])
        print("  --- v10: inbound ISR liveness ---")
        if h["isr_alive"]:
            print("          ISR ALIVE since t_ns=%d (%.3f s after boot); "
                  "most recent doorbell at t_ns=%d; %d drained by the ISR, "
                  "%d by the poll"
                  % (h["ipc_isr_first_ns"], h["ipc_isr_first_ns"] / 1e9,
                     h["ipc_isr_alive_ns"], h.get("ipc_db_rx_isr", 0),
                     h.get("ipc_db_rx_poll", 0)))
            _gap_ns = h["uptime_ns"] - h["ipc_isr_alive_ns"]
            if h["ipc_isr_alive_ns"] and _gap_ns > 1e9:
                print("          => WARNING: no ISR doorbell for %.1f s.  It "
                      "came up and then died." % (_gap_ns / 1e9))
        else:
            print("          ISR NEVER ALIVE: not one doorbell drained by the "
                  "external handler.  %d external traps were taken."
                  % h.get("plic_ext_trap_count", 0))
        if h["ipc_poll_yield"]:
            print("          poll stood down %d times because a real trap had "
                  "landed since the arm decision (v10 rule b)"
                  % h["ipc_poll_yield"])

    if h.get("has_v10") and h["version"] < 11:
        print("  === v11 (TCRNG008) DIAGNOSTIC: where is the little core's "
              "PLIC, really? ===")

        # (1) the dual-base control
        _st, _tx = h["plic_dual_verdict"]
        print("  --- (1) dual-base read of the sources 96..127 pending word ---")
        print("  +0x500  CSR 0xfc1 = 0x%X   trapped=%d   differs from the "
              "literal 0x%09X: %s"
              % (h["plic_csr_base_raw"], h["plic_csr_base_trapped"],
                 PLIC_BASE_ADDR, "YES" if h["plic_csr_base_differs"] else "no"))
        print("  +0x4E8  last pair: via CSR 0x%08X   via literal 0x%08X"
              % (h["plic_pend_csr_base"], h["plic_pend_lit_base"]))
        print("  +0x4F8  sticky OR: via CSR 0x%08X   via literal 0x%08X"
              % (h["plic_dual_or_csr"], h["plic_dual_or_lit"]))
        print("          %s %s" % ({"ok": "  ok  ", "break": " BREAK",
                                    "warn": " warn ", "n/a": "  n/a "}[_st], _tx))

        # (2) the whole pending array, annotated, with the ambient subtraction
        print("  --- (2) sticky pending capture, sources 0..255 ---")
        print("  +0x510  gated  (INTSTS!=0 or anything pending), %d samples:"
              % h["plic_pending_or_samples"])
        print("          " + " ".join("%08X" % w for w in h["plic_pending_or"]))
        print("  +0x530  ambient (unconditional, 1 Hz), %d samples:"
              % h["plic_pending_base_samples"])
        print("          " + " ".join("%08X" % w
                                      for w in h["plic_pending_base_or"]))
        if not h["plic_pending_map"]:
            print("          (nothing pended in either capture)")
        for r in h["plic_pending_map"]:
            where = ("gated+ambient" if (r["gated"] and r["base"]) else
                     "GATED ONLY" if r["gated"] else "ambient only")
            print("          src %-4d %-14s %s%s"
                  % (r["src"], where, r["name"],
                     "   <== NEW SOURCE FOUND: %d" % r["src"] if r["novel"] else ""))
        if h["plic_pending_novel"]:
            print("          => %d source(s) pended ONLY while a doorbell was "
                  "in the mailbox.  Under theory B one of them IS the "
                  "doorbell." % len(h["plic_pending_novel"]))

        # (3) the one-shot claim-identification window
        _wst = {0: "ARMED (not opened yet)", 1: "RUNNING - the inbound drain "
                "is suspended RIGHT NOW", 2: "closed"}.get(
                    h["plic_win_state"], "state %d" % h["plic_win_state"])
        print("  --- (3) one-shot claim-identification window ---")
        print("  +0x558  %s   opened t+%.3f s   ran %d us (bound %d ms)"
              % (_wst, h["plic_win_start_ns"] / 1e9, h["plic_win_dur_us"],
                 TC_PLIC_WIN_LEN_MS))
        print("  +0x568  claims=%-5d traps=%-5d masked=%-5d  inbound drain "
              "suspended for %d main-loop passes"
              % (h["plic_win_claims"], h["plic_win_traps"],
                 h["plic_win_masked"], h["plic_win_db_stalled"]))
        print("  +0x5B4  priorities raised 0->1: %-4d  restored to 0: %-4d  "
              "left alone (non-zero): %d"
              % (h["plic_win_prio_set"], h["plic_win_prio_restored"],
                 h["plic_win_prio_nonzero"]))
        print("  +0x600  ctx-0 enable array restored word for word: %s"
              % ("yes" if h["plic_win_en_restore_ok"] else "NO - the PLIC was "
                 "left in a state this payload changed"))
        if h["plic_win_state"] == 2 and not h["plic_win_restore_ok"]:
            print("          => WARNING: the window did not fully undo "
                  "itself.  before=%s after=%s"
                  % (" ".join("%08X" % w for w in h["plic_win_en_before"]),
                     " ".join("%08X" % w for w in h["plic_win_en_after"])))
        if h["plic_claim_ring"]:
            print("  +0x570  claim ring, in order (%d of %d slots):"
                  % (h["plic_win_ring_n"], TC_PLIC_WIN_RING))
            for line in h["plic_claim_ring"]:
                print("          " + line)
        else:
            print("  +0x570  claim ring EMPTY: not one source could be "
                  "claimed on this hart in the whole window")

        _code, _text = h["plic_theory"]
        print("  --- v11 VERDICT [%s] ---" % _code)
        print("          " + _text)

    if h["version"] >= 11:
        print("  === v12 (TCRNG009) CLOSURE ===")
        print("  inbound: poll-as-transport (by silicon)")
        print("          IPC_SPEC amendment 22: mailbox M2R interrupt outputs "
              "route to the")
        print("          big-core PLIC plane only, so the little core cannot "
              "receive a mailbox")
        print("          interrupt on this part.  Inbound is drained "
              "UNCONDITIONALLY once per")
        print("          ~1 ms tick - worst case <= ~1.5 ms.  This payload "
              "programs NO PLIC")
        print("          register and never sets mie.MEIE.  Linux inbound is "
              "unaffected:")
        print("          still a real IRQ on PLIC 111, ~50 us.")
        print("  +0x4C8  inbound poll passes = %-10d  last dev1 M2R INTSTS = "
              "0x%08X"
              % (h.get("plic_probe_samples", 0),
                 h.get("plic_probe_sts_last", 0)))
        print("  +0x408  doorbells rx = %-10d  (poll %d / isr %d)"
              % (h.get("ipc_doorbell_rx", 0), h.get("ipc_db_rx_poll", 0),
                 h.get("ipc_db_rx_isr", 0)))
        _dead = [("ext traps", h.get("plic_ext_trap_count", 0)),
                 ("plic claims", h.get("plic_claim_count", 0)),
                 ("isr rx", h.get("ipc_db_rx_isr", 0)),
                 ("meie_off_us_max", h.get("meie_off_us_max", 0)),
                 ("meie_cs_count", h.get("meie_cs_count", 0)),
                 ("poll fallback episodes", h.get("ipc_poll_fallback", 0))]
        _bad = [n for n, v in _dead if v]
        print("          structurally-unreachable counters: %s"
              % ", ".join("%s=%d" % nv for nv in _dead))
        if _bad:
            print("          => WARNING: %s should be 0 in a v12 build.  Either "
                  "this is not a v12 binary, or the header was not zeroed at "
                  "boot." % ", ".join(_bad))
        else:
            print("          => PASS: all zero, as the closure build requires.")
        if h.get("ipc_db_rx_poll", 0) != h.get("ipc_doorbell_rx", 0):
            print("          => WARNING: poll rx != total rx.  The poll is the "
                  "only inbound consumer in v12; a difference means a stale "
                  "header.")

    if h.get("has_v6"):
        print("  --- v7: amendments 18/19, outbound on dev2 M2R ---")
        print("  +0x400  strays on dev0 R2M (v5/v6's outgoing half) = %-6d "
              "(sts 0x%08X)"
              % (h["ipc_stray_d0_r2m"], h["ipc_stray_d0_r2m_sts"]))
        if h["ipc_stray_d0_r2m"]:
            print("          => note: dev0 R2M is pending (0x%08X).  Either a "
                  "spike-era `ding` rang it, or those are leftover counts from a "
                  "v5/v6 payload - nobody drains that half any more."
                  % TCIP_D0_R2M_INTSET)

    if h["timer_tick_count"] and h["jitter_last_ns"]:
        print("  derived: mean tick ~ %.1f us, spread %.1f us"
              % (h["jitter_last_ns"] / 1000.0,
                 (h["jitter_max_ns"] - h["jitter_min_ns"]) / 1000.0))
        if h["timer_assumed_hz"] and h["jitter_last_ns"]:
            real = (h["timer_load_count"] + 1) * 1e9 / h["jitter_last_ns"]
            print("  derived: DW timer input clock ~ %.3f MHz (assumed %.3f MHz)"
                  % (real / 1e6, h["timer_assumed_hz"] / 1e6))
    txt = shm.text()
    tail = txt[-2048:]
    print("\n--- log ring tail (%d of %d bytes) ---" % (len(tail), len(txt)))
    sys.stdout.write(tail.decode("ascii", "replace"))
    sys.stdout.write("\n")


def cmd_log(argv):
    dev = Devmem()
    shm = Shm(dev)
    h = shm.header()
    last = h["heartbeat_ring_head"]
    sys.stdout.write(ring_linearise(shm.ring(), last).decode("ascii", "replace"))
    sys.stdout.flush()
    try:
        while True:
            h = shm.header()
            head = h["heartbeat_ring_head"]
            if head < last:                     # little core restarted
                last = 0
            if head != last:
                n = min(head - last, RING_SIZE)
                ring = shm.ring()
                start = (head - n) % RING_SIZE
                chunk = bytes(ring[start:start + n]) if start + n <= RING_SIZE else \
                    bytes(ring[start:]) + bytes(ring[:(start + n) - RING_SIZE])
                sys.stdout.write(chunk.decode("ascii", "replace"))
                sys.stdout.flush()
                last = head
            time.sleep(0.05)
    except KeyboardInterrupt:
        sys.stdout.write("\n")


def _require_carveout(nbytes):
    lo = RT_LOAD_ADDR
    hi = RT_REGION_END
    cmdline = read_file("/proc/cmdline")
    iomem = read_file("/proc/iomem")
    if iomem_carveout_ok(iomem, lo, hi):
        return
    if cmdline_carveout_ok(cmdline, lo, hi):
        return
    die("REFUSING to write 0x%X bytes to phys 0x%08X: that range is still live Linux RAM.\n"
        "  /proc/cmdline = %s\n"
        "  Carve it out first, either\n"
        "    (a) kernel cmdline:   mem=1920M clk_ignore_unused\n"
        "        (1920 MiB = 0x78000000, so Linux stops exactly where the RT core starts;\n"
        "         clk_ignore_unused keeps UART2/TIMER clocks alive -- RESEARCH.md Q7)\n"
        "    or\n"
        "    (b) U-Boot:           setenv bootm_low 0x0 ; setenv bootm_size 0x78000000 ; saveenv\n"
        "        (RESEARCH.md 2.3 -- ft_board_setup() then trims the DT memory node and\n"
        "         /proc/iomem shows no System RAM at 0x78000000, which this check accepts)\n"
        "  Or skip Linux entirely and use the U-Boot boot_baremetal recipe in README.md."
        % (nbytes, lo, cmdline.strip() or "<unreadable>"), 2)


def cmd_load(argv):
    if not argv:
        die("usage: little_core.py load <spike.bin>")
    path = argv[0]
    with open(path, "rb") as f:
        blob = f.read()
    if not blob:
        die("%s is empty" % path)
    if RT_LOAD_ADDR + len(blob) > RT_REGION_END:
        die("payload too large for the RT window")
    _require_carveout(len(blob))

    dev = Devmem()
    mm, off = dev.window(RT_LOAD_ADDR, len(blob))
    mm[off:off + len(blob)] = blob
    safe_flush(mm)
    # Read back: /dev/mem O_SYNC is an uncached mapping, so this is a real
    # DRAM read, not a cache hit.
    back = mm[off:off + len(blob)]
    if back != blob:
        die("verify failed: DRAM readback differs from the file")
    print("loaded %s (%d bytes) at phys 0x%08X, verified" % (path, len(blob), RT_LOAD_ADDR))


def _pulse_reset(rstctl):
    """The vendor U-Boot reset kick.  Bit 0 is W1T, so this is a PULSE: the
    core goes through reset and immediately re-enters at cpu0_hart_rstvec."""
    rstctl.write(RST_CLEAR_DONE)
    time.sleep(0.001)
    rstctl.write(RST_ASSERT)
    time.sleep(0.001)
    rstctl.write(RST_DEASSERT)


def cmd_start(argv):
    dev = Devmem()
    rstvec = Reg(dev, CPU0_HART_RSTVEC)
    rstctl = Reg(dev, SYSCTL_RST_CPU0)
    entry = int(argv[0], 0) if argv else RT_LOAD_ADDR
    rstvec.write(entry)
    got = rstvec.read()
    if got != entry:
        die("cpu0_hart_rstvec readback 0x%08X != 0x%08X" % (got, entry))
    # RESEARCH.md 1.3: clear DONE, pulse reset.
    _pulse_reset(rstctl)
    print("started little core at 0x%08X (rstvec=0x%08X @0x%08X, pulse @0x%08X)"
          % (entry, entry, CPU0_HART_RSTVEC, SYSCTL_RST_CPU0))


def cmd_park(argv):
    """Actually stop the little core.

    Writing RST_ASSERT does NOT hold CPU0 down - bit 0 is W1T, so it restarts
    the payload (measured on hardware: spike_boot_count 1 -> 2).  Instead we
    plant a two-instruction park stub in the carve-out, point the reset vector
    at it, and pulse.  The core then sits in `wfi; j .-4` drawing no bus
    traffic, and `start` brings the payload back.
    """
    _require_carveout(len(PARK_STUB_WORDS) * 4)
    dev = Devmem()
    mm, off = dev.window(PARK_STUB_ADDR, 8)
    stub = struct.pack("<%dI" % len(PARK_STUB_WORDS), *PARK_STUB_WORDS)
    mm[off:off + len(stub)] = stub
    safe_flush(mm)
    back = bytes(mm[off:off + len(stub)])
    if back != stub:
        die("park stub readback differs at 0x%08X" % PARK_STUB_ADDR)

    rstvec = Reg(dev, CPU0_HART_RSTVEC)
    rstctl = Reg(dev, SYSCTL_RST_CPU0)
    rstvec.write(PARK_STUB_ADDR)
    got = rstvec.read()
    if got != PARK_STUB_ADDR:
        die("cpu0_hart_rstvec readback 0x%08X != 0x%08X" % (got, PARK_STUB_ADDR))
    _pulse_reset(rstctl)
    print("parked little core on the wfi stub at 0x%08X (rstvec=0x%08X)"
          % (PARK_STUB_ADDR, PARK_STUB_ADDR))
    print("  `start` reloads rstvec with 0x%08X and pulses again" % RT_LOAD_ADDR)


def cmd_stop(argv):
    """Alias of `park`.  See the module docstring: the old `stop` (a bare
    RST_ASSERT write) restarts the core instead of stopping it."""
    return cmd_park(argv)


def cmd_restart(argv):
    """Pulse reset only: the payload re-enters at whatever cpu0_hart_rstvec
    already holds.  This is the honest name for what the old `stop` did."""
    dev = Devmem()
    rstvec = Reg(dev, CPU0_HART_RSTVEC)
    rstctl = Reg(dev, SYSCTL_RST_CPU0)
    entry = rstvec.read()
    _pulse_reset(rstctl)
    print("pulsed reset; little core re-entered at rstvec=0x%08X" % entry)


def cmd_reload(argv):
    """park + load + start - the full warm-restart loop (RESEARCH.md Q10)."""
    cmd_park([])
    time.sleep(0.05)
    cmd_load(argv)
    cmd_start([])


def cmd_ding(argv):
    """SPIKE-ERA (v1..v3) doorbell probe.  It rings dev0 R2M_INTSET 0x91104018,
    which v5 and v6 used as their own outgoing doorbell and which amendment 18
    has since retired outright: an R2M half has no PLIC output, so nothing rung
    here reaches any core.  Writing it from here only perturbs a counter the
    payload watches as a stray probe.  So it refuses to run against a ring
    payload; use `ipc-ding`, which rings dev1 M2R 0x9110402C.  (Its own value,
    IPI_LINE = 0, is already the correct line number under amendment 6's final
    form; only the address is wrong here.)"""
    n = int(argv[0], 0) if argv else 1
    dev = Devmem()
    shm = Shm(dev)
    _h0 = shm.header()
    if _h0.get("has_v5"):
        die("`ding` is the spike-era probe and rings 0x%08X, a half amendment 18 "
            "retired: R2M halves have no PLIC output, and the ring payload "
            "(v7/v8, TCRNG004+) only watches it as a stray probe.  Use `ipc-ding` "
            "instead." % R2M_INTSET)
    intset = Reg(dev, R2M_INTSET)
    r2m_sts = Reg(dev, R2M_INTSTS)
    m2r_sts = Reg(dev, M2R_INTSTS)
    m2r_clr = Reg(dev, M2R_INTCLR)
    m2r_err = Reg(dev, M2R_INTERR)
    r2m_err = Reg(dev, R2M_INTERR)

    h = shm.header()
    if not h["valid"]:
        print("warning: shared header invalid (magic=0x%08X) -- is the spike running?"
              % h["magic"])

    lat = []
    lost = 0
    for i in range(n):
        rx0 = shm.header()["doorbell_rx_count"]
        tx0 = shm.header()["doorbell_tx_count"]
        t0 = time.time()
        # The Set/Clear registers are 2-bit-per-line counters (RESEARCH.md 3.1),
        # so we send exactly one and wait for it to be consumed before the next.
        intset.write(IPI_LINE)
        deadline = t0 + 1.0
        while time.time() < deadline:
            hh = shm.header()
            if hh["doorbell_rx_count"] != rx0:
                lat.append((time.time() - t0) * 1e6)
                break
        else:
            lost += 1
            continue
        # Ack the echo the little core sent us on the M2R half, exactly once.
        if (m2r_sts.read() >> (2 * IPI_LINE)) & 0x3:
            m2r_clr.write(IPI_LINE)
        _ = tx0

    h = shm.header()
    print("sent %d doorbell(s) via R2M_INTSET @0x%08X (line %d, dev %d)"
          % (n, R2M_INTSET, IPI_LINE, IPI_DEV))
    print("  doorbell_rx_count = %d   doorbell_tx_count = %d   lost = %d"
          % (h["doorbell_rx_count"], h["doorbell_tx_count"], lost))
    print("  R2M_INTSTS=0x%08X  M2R_INTSTS=0x%08X  R2M_INTERR=0x%08X  M2R_INTERR=0x%08X"
          % (r2m_sts.read(), m2r_sts.read(), r2m_err.read(), m2r_err.read()))
    if lat:
        print("  echo latency us: min=%.1f avg=%.1f max=%.1f (n=%d)"
              % (min(lat), sum(lat) / len(lat), max(lat), len(lat)))
    else:
        print("  no echo -- the little core is not consuming R2M doorbells")


def cmd_regs(argv):
    dev = Devmem()
    rows = [
        ("cpu0_hart_rstvec", CPU0_HART_RSTVEC),
        ("cpu1_hart_rstvec", CPU1_HART_RSTVEC),
        ("sysctl_rst_cpu0", SYSCTL_RST_CPU0),
        # dev0: both halves abandoned.  M2R is the spike's self-interrupt (109),
        # R2M is v5/v6's outgoing half, which amendment 18 says was never heard.
        ("d0 M2R_INTEN", M2R_INTEN),
        ("d0 M2R_INTSTS", M2R_INTSTS),
        ("d0 M2R_INTERR", M2R_INTERR),
        ("d0 R2M_INTEN", R2M_INTEN),
        ("d0 R2M_INTSTS", R2M_INTSTS),        # v5/v6 rang here; nobody drains it
        ("d0 R2M_INTERR", R2M_INTERR),
        # dev1: M2R is the half we ring (payload's inbound); R2M is v4's
        ("d1 M2R_INTEN", TCIP_D1_M2R_INTEN),
        ("d1 M2R_INTSTS", TCIP_D1_M2R_INTSTS),
        ("d1 M2R_INTERR", TCIP_D1_M2R_INTERR),
        ("d1 R2M_INTEN", TCIP_D1_R2M_INTEN),
        ("d1 R2M_INTSTS", TCIP_D1_R2M_INTSTS),
        ("d1 R2M_INTERR", TCIP_D1_R2M_INTERR),
        # dev2 M2R: the payload rings it, WE consume it (amendments 18 + 19)
        ("d2 M2R_INTEN", TCIP_D2_M2R_INTEN),
        ("d2 M2R_INTSTS", TCIP_D2_M2R_INTSTS),
        ("d2 M2R_INTERR", TCIP_D2_M2R_INTERR),
        ("TIMER0_LOAD", 0x91105800),
        ("TIMER0_CUR", 0x91105804),
        ("TIMER0_CTRL", 0x91105808),
        ("TIMER0_ISTAT", 0x91105810),
        ("TIMER_VERSION", 0x911058AC),
        ("CMU_CLKEN_CFG", 0x91100050),
        ("CMU_TIMER_CLK", 0x91100054),
        ("RST_TIMER_GRP", 0x91101020),
    ]
    for name, phys in rows:
        print("  0x%08X  %-18s = 0x%08X" % (phys, name, Reg(dev, phys).read()))
    # Whatever clock gates the running payload says it touched, read back live.
    try:
        gates = Shm(dev).header().get("cmu_gates", [])
    except ValueError:
        gates = []
    for g in gates:
        print("  0x%08X  %-18s = 0x%08X   (bits 0x%08X, was 0x%08X)"
              % (g["phys"], "CMU+0x%03X" % g["off"], Reg(dev, g["phys"]).read(),
                 g["bits"], g["before"]))


# --------------------------------------------------------------------------
# TC-IPC window access + the `ipc*` commands
# --------------------------------------------------------------------------

class Tcip(object):
    """One O_SYNC mapping of the whole TC-IPC window (header + all three ring
    buffers, 4.25 MiB).  The window is not System RAM under mem=1920M, so the
    kernel maps it pgprot_noncached and there is nothing to flush -- see
    IPC_SPEC sec. 1."""

    def __init__(self, dev):
        self.mm, self.off = dev.window(TCIP_BASE, TCIP_MAP_LEN)

    def rd(self, off, n):
        return bytes(self.mm[self.off + off:self.off + off + n])

    def wr(self, off, data):
        self.mm[self.off + off:self.off + off + len(data)] = data

    def u32(self, off):
        return struct.unpack("<I", self.rd(off, 4))[0]

    def w32(self, off, v):
        self.wr(off, struct.pack("<I", v & U32))

    def hdr(self):
        return tcip_parse_hdr(self.rd(0, 0x100))

    def desc(self, desc_off):
        return tcip_parse_desc(self.rd(desc_off, TCIP_DESC_LEN))

    def ring_bytes(self, d):
        return self.rd(d["buf_off"], d["size"])

    def rings(self, h=None):
        """[(label, desc_off, desc)], descriptor offsets read from the header
        rather than hardcoded (spec sec. 2)."""
        h = h or self.hdr()
        return [("R2L      (Linux->little)", h["r2l_desc_off"],
                 self.desc(h["r2l_desc_off"])),
                ("L2R_PRIO (little->Linux)", h["l2r_prio_desc_off"],
                 self.desc(h["l2r_prio_desc_off"])),
                ("L2R_BULK (little->Linux)", h["l2r_bulk_desc_off"],
                 self.desc(h["l2r_bulk_desc_off"]))]


def _tcip_require(t):
    h = t.hdr()
    if h["magic"] != TCIP_MAGIC:
        die("TC-IPC window at 0x%08X has magic 0x%08X, expected 0x%08X (\"TCIP\").\n"
            "  Is tc_ring.bin loaded and started?  `little_core.py status` will say."
            % (TCIP_BASE, h["magic"], TCIP_MAGIC))
    if h["version"] != TCIP_VERSION:
        die("TC-IPC version %d, this tool speaks %d" % (h["version"], TCIP_VERSION))
    if not (h["flags"] & 1):
        die("TC-IPC flags.bit0 (little side up) is clear: the payload has not "
            "finished publishing the window (spec sec. 9).  Nothing may be read yet.")
    return h


def _tcip_doorbell(dev):
    """Ring the payload: one write to dev1 M2R_INTSET, 0x9110402C (spec sec. 7
    as corrected by AMENDMENT 13 -- the M2R half is the one that interrupts the
    LITTLE core).  v4 wrote dev1 R2M_INTSET 0x91104040, which interrupts Linux
    and never reached the payload at all.

    The value is the LINE NUMBER, 0x0 = line 0, on both sides (amendment 6
    final form / amendment 16).  v5 wrote 0x1, which is line 1, and line 1's
    enable bit was never set by anyone -- the doorbell counted in INTSTS but
    could not reach the PLIC.  This tool always rings, like the keepalive does
    -- it never consults consumer_state, because a test tool that only rings
    when the payload says it is blocked cannot prove the payload wakes up at
    all."""
    Reg(dev, TCIP_D1_M2R_INTSET).write(TCIP_IPI_VAL)


def _tcip_consumer_arm(dev):
    """Stand in for the Linux kernel driver on OUR inbound half, dev2 M2R.

    AMENDMENT 19: INTEN belongs to the CONSUMER.  A half whose own INTEN is 0
    still counts doorbells in INTSTS but never pulls the device's interrupt
    output, so the side that wants to be woken is the side that must write it.
    The payload therefore writes nothing on dev2; this write is ours, and the
    real driver issues exactly the same two words before it requests IRQ 111.

    Reset-then-enable, the vendor idiom (NuttX k230_ipi.c:127-129, RT-Smart
    platform_riscv_rtsmart.c:74-75): 0x00010003 zeroes the line counters while
    holding line 0 enabled and the device gated on, then 0x00010001 lets them
    count again."""
    en = Reg(dev, TCIP_D2_M2R_INTEN)
    en.write(TCIP_INTEN_RESET)
    en.write(TCIP_INTEN_STEADY)


def _tcip_consumer_drain(dev, limit=64):
    """Drain the payload's doorbells off dev2 M2R and return how many we acked.

    INTSTS is sixteen 2-bit saturating counters; ours is line 0, i.e. bits
    [1:0].  INTCLR takes the LINE NUMBER (amendment 6 final form), so acking
    line 0 means storing 0x0 -- exactly once per doorbell, never speculatively:
    a clear with no matching set under-runs the counter and lights INTERR, and
    INTERR has no write-clear at all (amendment 15).

    All sixteen lines are scanned rather than just line 0, for the same reason
    the payload scans them: a peer ringing another line should be heard, not
    left asserting the source forever."""
    sts_r = Reg(dev, TCIP_D2_M2R_INTSTS)
    clr_r = Reg(dev, TCIP_D2_M2R_INTCLR)
    n = 0
    for _ in range(limit):
        sts = sts_r.read()
        if sts == 0:
            break
        line = next((L for L in range(16) if (sts >> (2 * L)) & 0x3), None)
        if line is None:
            break
        clr_r.write(line)
        if sts_r.read() == sts:
            break            # the clear did nothing; stop rather than under-run
        n += 1
    return n


def _tcip_push(t, mtype, payload, dev, ring=True):
    """Produce one message on R2L, exactly as tc_ipc.rs must: fullness check
    with the SKIP fully costed, SKIP if it wraps, payload, fence (a plain store
    barrier is implicit here -- CPython's mmap stores to an uncached mapping
    are already ordered by the time the next Python bytecode runs), then head,
    then the doorbell.

    Returns (ok, info).  On a full ring this raises rather than dropping: R2L
    overflow is a HARD FAULT (spec sec. 9), never a silent drop."""
    h = t.hdr()
    d = t.desc(h["r2l_desc_off"])
    f = tcip_fullness(d["size"], d["head"], d["tail"], len(payload))
    if not f["ok"]:
        die("R2L is full (free=%d, need=%d+%d skip).  Spec sec. 9: an R2L "
            "overflow is a hard fault, not a dropped message -- the payload is "
            "not draining." % (f["free"], f["need"], f["skip"]))

    seq = t.u32(h["r2l_desc_off"] + TCIP_SEQ_SCRATCH)
    pos = f["pos"]
    if f["skip"]:
        t.wr(d["buf_off"] + pos, tcip_skip_record(f["skip"]))
        pos = 0
    t.wr(d["buf_off"] + pos, tcip_frame(mtype, payload, seq))

    # seq is ATTEMPT-monotonic (spec sec. 4); we never drop, so it is also
    # message-monotonic here.  Parked in the descriptor's reserved tail so a
    # second invocation of this script does not restart the sequence.
    t.w32(h["r2l_desc_off"] + TCIP_SEQ_SCRATCH, (seq + 1) & U32)
    t.w32(h["r2l_desc_off"] + 0x08, (d["head"] + f["skip"] + f["need"]) & U32)
    if ring:
        _tcip_doorbell(dev)
    return seq, f


def _fmt_rec(r, verbose=False):
    if "bad" in r:
        return "    !! framing stops making sense at head-relative %d: %s" % (
            r["off"], r["bad"])
    out = "    seq=%-10s %-15s len=%-6d" % (
        "-" if r["type"] == T_SKIP else r["seq"], r["name"], r["len"])
    p = r["payload"]
    if r["type"] == T_HELLO:
        hh = tcip_parse_hello(p)
        if hh:
            out += ("\n      proto=%d build=0x%08X boot=%d tag=%r tb=%d Hz mtime=0x%X"
                    "\n      max_msg=%d feat=0x%016X  bulk=+0x%X/%dK prio=+0x%X/%dK "
                    "r2l=+0x%X/%dK"
                    % (hh["proto_rev"], hh["build_id"], hh["boot_count"],
                       hh["build_tag"], hh["timebase_hz_nominal"], hh["mtime"],
                       hh["max_msg"], hh["feature_bits"],
                       hh["l2r_bulk_off"], hh["l2r_bulk_size"] // 1024,
                       hh["l2r_prio_off"], hh["l2r_prio_size"] // 1024,
                       hh["r2l_off"], hh["r2l_size"] // 1024))
        else:
            out += "  (HELLO is %d bytes, expected 92 -- version skew!)" % len(p)
    elif r["type"] == T_LOG:
        out += "  %r" % p.decode("ascii", "replace")
    elif r["type"] == T_TSRESP:
        ts = tcip_parse_tsresp(p)
        if ts:
            out += ("  token=0x%08X rx=%d tx=%d (turnaround %.1f us)"
                    % (ts["token"], ts["rx_ticks"], ts["tx_ticks"],
                       (ts["tx_ticks"] - ts["rx_ticks"]) * 1e6 / MTIME_HZ))
    elif r["type"] == T_FAULT:
        fl = tcip_parse_fault(p)
        if fl:
            out += ("\n      traps=%d mcause=0x%X mepc=0x%X mtval=0x%X"
                    % (fl["trap_count"], fl["mcause"], fl["mepc"], fl["mtval"]))
    elif r["type"] == T_NOP:
        if len(p) == 4:
            out += "  keepalive #%d" % struct.unpack("<I", p)[0]
    elif r["type"] == 0x0010:
        b = tcip_parse_block(p)
        if b:
            out += ("\n      block seq=%d t0=%d period=%d n=%d nch=%d fmt=%s "
                    "chmap=0x%04X %s"
                    % (b["seq_block"], b["t0"], b["period_ticks"], b["n_samples"],
                       b["n_ch"], b["fmt_str"], b["ch_map"],
                       "OK" if b["ok"] else "SIZE MISMATCH body=%d want=%d"
                       % (b["body"], b["want"])))
            if "first" in b:
                out += "\n      first=%s last=%s" % (b["first"], b["last"])
    elif verbose:
        out += "  " + " ".join("%02X" % c for c in p[:32])
    return out


def cmd_ipc(argv):
    n = 6
    verbose = False
    for a in argv:
        if a in ("-v", "--verbose"):
            verbose = True
        else:
            n = int(a, 0)
    dev = Devmem()
    t = Tcip(dev)
    h = t.hdr()

    print("TC-IPC window @ 0x%08X   magic=0x%08X %s  version=%d"
          % (TCIP_BASE, h["magic"],
             "(\"TCIP\")" if h["magic"] == TCIP_MAGIC else "(BAD)", h["version"]))
    if h["magic"] != TCIP_MAGIC:
        print("  window not published -- is tc_ring.bin running?")
        return 1
    print("  flags               = 0x%04X  %s" % (h["flags"], h["flags_str"]))
    print("  little_boot_count   = %-10d linux_session_count = %d"
          % (h["little_boot_count"], h["linux_session_count"]))
    print("  little_feature      = 0x%016X  %s"
          % (h["little_feature"], h["little_feature_str"]))
    print("  linux_feature       = 0x%016X" % h["linux_feature"])
    print("  max_msg             = %-10d little_heartbeat    = %d"
          % (h["max_msg"], h["little_heartbeat"]))
    print("  desc offsets        = r2l 0x%03X  prio 0x%03X  bulk 0x%03X"
          % (h["r2l_desc_off"], h["l2r_prio_desc_off"], h["l2r_bulk_desc_off"]))
    if h["trap_count"] or (h["flags"] & (1 << 2)):
        print("  ** FAULT: traps=%d mcause=0x%X mepc=0x%X mtval=0x%X  (payload parked)"
              % (h["trap_count"], h["mcause"], h["mepc"], h["mtval"]))
    if not (h["flags"] & 1):
        print("  flags.bit0 clear: the payload has not published yet; "
              "everything below is meaningless (spec sec. 9).")
        return 1

    for label, doff, d in t.rings(h):
        print("")
        print("%s  desc@0x%03X  buf=+0x%06X size=%d KiB"
              % (label, doff, d["buf_off"], d["size"] // 1024))
        print("  head=%-12u tail=%-12u used=%-8u free=%u"
              % (d["head"], d["tail"], d["used"], d["free"]))
        print("  dropped msgs=%-8u bytes=%-10u doorbell sent=%-8u rcvd=%-8u "
              "consumer_state=%d"
              % (d["dropped_msgs"], d["dropped_bytes"], d["doorbell_sent"],
                 d["doorbell_rcvd"], d["consumer_state"]))
        if d["used"] > d["size"]:
            print("  !! used > size: the producer broke its own invariant "
                  "(spec sec. 3)")
            continue
        if not d["used"]:
            print("  (empty)")
            continue
        recs = tcip_walk(t.ring_bytes(d), d["size"], d["tail"], d["head"], limit=n)
        print("  last %d record(s) from tail (read-only walk, tail NOT advanced):"
              % len(recs))
        for r in recs:
            print(_fmt_rec(r, verbose))
    return 0


def cmd_ipc_hello(argv):
    """Attach the way tc_ipc.rs must: validate, bump linux_session_count, set
    flags.bit1, then send HELLO_ACK on R2L and ring (spec sec. 9 + sec. 6)."""
    dev = Devmem()
    t = Tcip(dev)
    h = _tcip_require(t)

    # spec sec. 9: boot_count must read the same value twice before we trust it
    if t.hdr()["little_boot_count"] != h["little_boot_count"]:
        die("little_boot_count changed while attaching -- the payload restarted "
            "under us; try again.")

    t.w32(0x0C, (h["linux_session_count"] + 1) & U32)
    t.wr(0x06, struct.pack("<H", h["flags"] | (1 << 1)))
    seq, _ = _tcip_push(t, T_HELLO_ACK, struct.pack("<I", h["little_boot_count"]), dev)

    print("attached: session_count %d -> %d, flags.bit1 set, HELLO_ACK seq=%d sent"
          % (h["linux_session_count"], h["linux_session_count"] + 1, seq))
    print("  payload build: ", end="")
    hello = None
    d = t.desc(h["l2r_prio_desc_off"])
    if d["used"] and d["used"] <= d["size"]:
        for r in tcip_walk(t.ring_bytes(d), d["size"], d["tail"], d["head"]):
            if r.get("type") == T_HELLO:
                hello = tcip_parse_hello(r["payload"])
    print("%r boot=%d" % (hello["build_tag"], hello["boot_count"]) if hello
          else "(no HELLO still in the PRIO ring -- it may already be drained)")
    return 0


def cmd_ipc_ding(argv):
    """n x TIME_SYNC_REQ, measuring how long the payload takes to answer.  The
    payload must answer FIRST THING in its doorbell ISR, before draining
    anything else (spec sec. 8), so this is the tightest latency the transport
    can show without a Rust agent."""
    n = int(argv[0], 0) if argv else 8
    dev = Devmem()
    t = Tcip(dev)
    h = _tcip_require(t)
    pd = h["l2r_prio_desc_off"]

    # Amendment 19: we are the consumer on dev2 M2R, so WE enable it, before we
    # listen.  Then drain whatever is already pending so the count below is the
    # doorbells this run produced and nothing else.
    _tcip_consumer_arm(dev)
    _tcip_consumer_drain(dev)

    rtt, turnaround, lost, acked = [], [], 0, 0
    for i in range(n):
        token = 0xD1D00000 | (i & 0xFFFF)
        before = t.desc(pd)["head"]
        mono = int(time.monotonic() * 1e9)
        t0 = time.time()
        _tcip_push(t, T_TSREQ, tcip_tsreq(token, mono), dev)

        got = None
        while time.time() - t0 < 1.0 and got is None:
            d = t.desc(pd)
            if d["head"] == before:
                continue
            for r in tcip_walk(t.ring_bytes(d), d["size"], before, d["head"]):
                if r.get("type") == T_TSRESP:
                    ts = tcip_parse_tsresp(r["payload"])
                    if ts and ts["token"] == token:
                        got = ts
                        break
        if got is None:
            lost += 1
            continue
        rtt.append((time.time() - t0) * 1e6)
        turnaround.append((got["tx_ticks"] - got["rx_ticks"]) * 1e6 / MTIME_HZ)
        acked += _tcip_consumer_drain(dev)

    print("sent %d TIME_SYNC_REQ via R2L + INTSET 0x%08X (value 0x%X, map rev %d)"
          % (n, TCIP_D1_M2R_INTSET, TCIP_IPI_VAL, TCIP_MAP_REV))
    print("  answered=%d lost=%d" % (len(rtt), lost))
    if rtt:
        print("  round trip us (Linux-side wall clock): min=%.1f avg=%.1f max=%.1f"
              % (min(rtt), sum(rtt) / len(rtt), max(rtt)))
        print("  payload turnaround us (rx->tx mtime):   min=%.1f avg=%.1f max=%.1f"
              % (min(turnaround), sum(turnaround) / len(turnaround), max(turnaround)))
    print("  dev1 M2R INTSTS=0x%08X INTERR=0x%08X   (the half we ring; the "
          "payload drains INTSTS)"
          % (Reg(dev, TCIP_D1_M2R_INTSTS).read(),
             Reg(dev, TCIP_D1_M2R_INTERR).read()))
    print("  dev2 M2R INTSTS=0x%08X INTERR=0x%08X INTEN=0x%08X   (the half the "
          "payload rings; ours to enable and ack) -- acked %d doorbell(s)"
          % (Reg(dev, TCIP_D2_M2R_INTSTS).read(),
             Reg(dev, TCIP_D2_M2R_INTERR).read(),
             Reg(dev, TCIP_D2_M2R_INTEN).read(), acked))
    print("  dev0 R2M INTSTS=0x%08X   (v5/v6's outgoing half, abandoned by "
          "amendment 18; nobody drains it)"
          % Reg(dev, TCIP_D0_R2M_INTSTS).read())
    print("  amendment 15: INTERR has no write-clear and survives rmmod, so a "
          "non-zero value is only meaningful from a clean boot.  It is per line "
          "too: bit 16+n is line n.")
    d = t.desc(h["r2l_desc_off"])
    print("  R2L head=%d tail=%d used=%d consumer_state=%d"
          % (d["head"], d["tail"], d["used"], d["consumer_state"]))
    return 0 if lost == 0 else 1


def cmd_ipc_nop(argv):
    """n keepalive NOPs into R2L.  Cheapest possible proof that the payload is
    draining: R2L tail must catch up with head."""
    n = int(argv[0], 0) if argv else 1
    dev = Devmem()
    t = Tcip(dev)
    h = _tcip_require(t)
    for i in range(n):
        _tcip_push(t, T_NOP, struct.pack("<I", i), dev)
    t0 = time.time()
    while time.time() - t0 < 1.0:
        d = t.desc(h["r2l_desc_off"])
        if d["head"] == d["tail"]:
            print("sent %d NOP(s); R2L drained in %.0f us (head=tail=%d)"
                  % (n, (time.time() - t0) * 1e6, d["head"]))
            return 0
    d = t.desc(h["r2l_desc_off"])
    print("sent %d NOP(s); R2L did NOT drain: head=%d tail=%d used=%d"
          % (n, d["head"], d["tail"], d["used"]))
    return 1


# --------------------------------------------------------------------------
# selftest - runs anywhere, no /dev/mem
# --------------------------------------------------------------------------

def _synth_header():
    b = bytearray(HDR_PARSE_LEN)
    def put(off, fmt, v):
        struct.pack_into(fmt, b, off, v)
    put(0x000, "<I", TC_MAGIC)
    put(0x004, "<I", 3)      # this is the v3 fixture
    put(0x008, "<I", 7)
    put(0x00C, "<I", (1 << 0) | (1 << 3) | (1 << 6))
    put(0x010, "<Q", 0)
    put(0x018, "<Q", 12345)
    put(0x020, "<Q", 999000)
    put(0x028, "<Q", 1004000)
    put(0x030, "<Q", 1000500)
    put(0x038, "<I", 5)
    put(0x03C, "<I", 5)
    put(0x040, "<I", 0)
    put(0x044, "<I", 0)
    put(0x048, "<Q", 0x200000)
    put(0x050, "<I", 40000)
    put(0x054, "<I", 1)
    put(0x058, "<Q", 5)
    put(0x060, "<Q", 0x78000123)
    put(0x068, "<Q", 0xDEAD)
    put(0x070, "<Q", 0x8000000000141105)
    put(0x078, "<Q", 0x438000)
    put(0x080, "<Q", 0x11FD)
    put(0x088, "<Q", 0)
    put(0x090, "<Q", 799_999000)
    put(0x098, "<Q", 27000000)
    put(0x0A0, "<Q", 60)
    put(0x0A8, "<I", 49999)
    put(0x0AC, "<I", 50000000)
    put(0x0B0, "<Q", 60000000000)
    put(0x0B8, "<I", RING_SIZE)
    put(0x0BC, "<I", RING_OFFSET)
    put(0x0C0, "<Q", 0x1)
    put(0x0C8, "<I", 0)
    put(0x0CC, "<I", 0)
    put(0x0D0, "<Q", struct.unpack("<Q", b"TCSPK003")[0])
    put(0x0D8, "<I", 0)
    put(0x0DC, "<I", 0)
    put(0x0E0, "<I", 0)
    put(0x0E4, "<I", 0)
    b[HDR_BITMAP_OFF + (109 >> 3)] |= 1 << (109 & 7)
    b[HDR_BITMAP_OFF + (18 >> 3)] |= 1 << (18 & 7)
    # --- v2 ---
    put(0x108, "<I", 3)                       # spike_version
    put(0x10C, "<I", 3)                       # cmu_slots_used
    for i, off in enumerate((0x50, 0x50, 0x50)):
        put(0x110 + 4 * i, "<I", off)
    # v3: slot 1 CLEARS the mux bit instead of setting it (that is the fix).
    for i, bits in enumerate((1 << 3, 0, 1 << 13)):
        put(0x120 + 4 * i, "<I", bits)
    for i, before in enumerate((0x003FFFF6, 0x003FFFFE, 0x003FFF7E)):
        put(0x130 + 4 * i, "<I", before)
    for i, after in enumerate((0x003FFFFE, 0x003FFF7E, 0x003FFF7E)):
        put(0x140 + 4 * i, "<I", after)
    put(0x150, "<I", 0x0000A1B2)              # timer_cur_value
    put(0x154, "<I", 0)                       # timer_intr_stat
    put(0x158, "<Q", 49998000)                # timer_hz_measured
    put(0x160, "<Q", 0x5F1D59785F1D5978)      # mtime_ld64_raw (the real defect)
    put(0x168, "<Q", 0x0000002F5F1D5A10)      # mtime_lw_pair
    put(0x170, "<I", 1)                       # mtime_ld64_broken
    put(0x174, "<I", 1)                       # timer_running
    put(0x178, "<Q", 59000)                   # tick_isr_count
    put(0x180, "<Q", 12)                      # tick_poll_count
    put(0x188, "<I", 0x3)                     # timer_ctrl_readback
    put(0x18C, "<I", 12499)                   # timer_load_readback
    # --- v3 ---
    put(0x190, "<Q", 60000)                   # clint_tick_count
    put(0x198, "<Q", 296)                     # clint_jitter_min_ns
    put(0x1A0, "<Q", 8148)                    # clint_jitter_max_ns
    put(0x1A8, "<Q", 592)                     # clint_jitter_last_ns
    put(0x1B0, "<Q", 34000000)                # clint_jitter_sum_ns
    for i, c in enumerate((43000, 9000, 3500, 1200, 250, 40, 8, 2)):
        put(0x1B8 + 8 * i, "<Q", c)
    put(0x1F8, "<Q", 27000)                   # clint_period_ticks
    put(0x200, "<Q", 0x0F04004000)            # clint_mtimecmp_addr
    put(0x208, "<Q", 0x0000002F5F1D5A10)      # clint_mtimecmp_ld64
    put(0x210, "<Q", 0x0000002F5F1D5A10)      # clint_mtimecmp_lw
    put(0x218, "<I", 0)                       # clint_mtimecmp_ld64_broken
    put(0x21C, "<I", 0)                       # clint_late_count
    put(0x220, "<Q", 1518)                    # clint_isr_ns_max
    put(0x228, "<Q", 962)                     # clint_isr_ns_last
    put(0x230, "<Q", 3000)                    # clint_stats_reset_tick
    for i, clr in enumerate((0, 1 << 7, 0)):
        put(0x238 + 4 * i, "<I", clr)         # cmu_clr_bits
    put(0x248, "<I", 0x20)                    # rst_reg_off
    put(0x24C, "<I", 1)                       # rst_bits
    put(0x250, "<I", 0x000FF0FF)              # rst_mask_rw
    put(0x254, "<I", 0x000FF0FF)              # rst_before  (the real dump)
    put(0x258, "<I", 0x000FF0FE)              # rst_asserted
    put(0x25C, "<I", 0x000FF0FF)              # rst_after
    put(0x260, "<I", 1)                       # rst_pulsed
    put(0x264, "<I", 0)                       # rst_in_reset_on_entry
    put(0x268, "<I", 0x80000007)              # timer_clk_cfg_raw -> /8
    put(0x26C, "<I", 8)                       # timer_src_div
    put(0x270, "<I", 100000000)               # timer_src_parent_hz
    put(0x274, "<I", 12500000)                # timer_src_hz
    put(0x278, "<I", 0x3231312A)              # timer_comp_version
    put(0x27C, "<I", 1)                       # dwt_freerun_moved
    put(0x280, "<I", 1)                       # dwt_userdef_moved
    put(0x284, "<I", 8)                       # dwt_step_count
    dwt = [
        (0x00000003, 0x0000C34F, 0xFFFFFFFF),
        (0x00000003, 0x0000C34F, 0xFFFFFFFF),
        (0x00000003, 0x0000C34F, 0x0000A1B2),
        (0x00000000, 0x0000C34F, 0x00007777),
        (0x00000005, 0x0000C34F, 0xFEDCBA98),
        (0x00000000, 0x0000C34F, 0x12345678),
        (0x00000000, 0x000030D3, 0x12345678),
        (0x00000003, 0x000030D3, 0x00002B1C),
    ]
    for i, (c, l, cur) in enumerate(dwt):
        put(0x288 + 12 * i + 0, "<I", c)
        put(0x288 + 12 * i + 4, "<I", l)
        put(0x288 + 12 * i + 8, "<I", cur)
    for i, e in enumerate((1, 2, 5, 10, 20, 50, 100, 0)):
        put(0x2E8 + 4 * i, "<I", e)
    put(0x308, "<I", 0x5F1D5A10)              # mtime_at_boot_lo
    put(0x30C, "<I", 0x0000002F)              # mtime_at_boot_hi
    put(0x310, "<I", 0)                       # dram64_probe: 64-bit DRAM is fine
    put(0x314, "<I", 0x89ABCDEF)              # dram64_ld_lo
    put(0x318, "<I", 0x01234567)              # dram64_ld_hi
    put(0x31C, "<I", 0x89ABCDEF)              # dram64_lw_lo
    put(0x320, "<I", 0x01234567)              # dram64_lw_hi
    put(0x328, "<Q", 0x0123456789ABCDEF)      # dram64_slot
    return bytes(b)


def _synth_header_v1():
    """A v1 header: same frozen prefix, version 1, nothing after 0x108."""
    b = bytearray(_synth_header()[:HDR_V1_LEN])
    struct.pack_into("<I", b, 0x004, 1)
    struct.pack_into("<Q", b, 0x0D0, struct.unpack("<Q", b"TCSPK001")[0])
    return bytes(b)


def _synth_header_v2():
    """A v2 header: frozen prefix + the v2 block, version 2, nothing past 0x190."""
    b = bytearray(_synth_header()[:HDR_V2_LEN])
    struct.pack_into("<I", b, 0x004, 2)
    struct.pack_into("<I", b, 0x108, 2)
    struct.pack_into("<Q", b, 0x0D0, struct.unpack("<Q", b"TCSPK002")[0])
    return bytes(b)


def cmd_selftest(argv):
    fails = []
    nchecks = [0]

    def check(cond, what):
        nchecks[0] += 1
        if not cond:
            fails.append(what)

    # 1. offsets are unique, sorted, non-overlapping, and inside the header
    prev_end = 0
    for name, off, fmt in HDR_FIELDS:
        check(off >= prev_end, "field %s overlaps the previous one" % name)
        check(off % struct.calcsize(fmt) == 0, "field %s is misaligned" % name)
        prev_end = off + struct.calcsize(fmt)
    check(prev_end <= HDR_BITMAP_OFF, "fields run into the plic bitmap")

    # 2. round-trip a synthetic header
    h = parse_header(_synth_header())
    check(h["valid"], "synthetic header should be valid")
    check(h["spike_boot_count"] == 7, "spike_boot_count")
    check(h["mhartid"] == 0, "mhartid")
    check(h["jitter_max_ns"] == 1004000, "jitter_max_ns")
    check(h["build_id_str"] == "TCSPK003", "build_id_str -> %r" % h["build_id_str"])
    check(h["plic_seen"] == [18, 109], "plic_seen -> %r" % (h["plic_seen"],))
    check("PLIC_SILENT" in h["flags_str"] and "RUNNING" in h["flags_str"],
          "flags_str -> %s" % h["flags_str"])
    check((h["misa"] >> 21) & 1 == 0, "misa V bit")

    # 2b. v2 fields
    check(h["has_v2"], "v2 header should decode the v2 block")
    check(h["spike_version"] == 3, "spike_version")
    check(h["cmu_slots_used"] == 3, "cmu_slots_used")
    check(len(h["cmu_gates"]) == 3, "cmu_gates length -> %d" % len(h["cmu_gates"]))
    check(all(g["phys"] == 0x91100050 for g in h["cmu_gates"]),
          "every cmu gate must be the single CMU register 0x91100050")
    check([g["bits"] for g in h["cmu_gates"]] == [1 << 3, 0, 1 << 13],
          "cmu SET bits must be exactly pclk(3), -, timer0(13)")
    check([g["clr"] for g in h["cmu_gates"]] == [0, 1 << 7, 0],
          "the only CLEARED cmu bit may be the timer0 parent mux (bit 7)")
    for g in h["cmu_gates"]:
        # v3 rule: after == (before | set) & ~clr, and no other bit may move.
        check(g["after"] == ((g["before"] | g["bits"]) & ~g["clr"]),
              "cmu RMW must touch only set|clr (0x%08X -> 0x%08X, set 0x%08X clr 0x%08X)"
              % (g["before"], g["after"], g["bits"], g["clr"]))
        check(g["bits"] & g["clr"] == 0, "a cmu slot may not set and clear the same bit")
    check(h["mtime_ld64_broken"] == 1, "mtime_ld64_broken")
    check((h["mtime_ld64_raw"] >> 32) == (h["mtime_ld64_raw"] & 0xFFFFFFFF),
          "the recorded ld64 sample must show the mirrored-low-word defect")
    check(h["timer_running"] == 1, "timer_running")
    check(abs(h["timer_hz_measured"] - 50_000_000) < 100_000,
          "timer_hz_measured near 50 MHz -> %d" % h["timer_hz_measured"])
    check(decode_flags(1 << 10) == "CLINT_TICKING", "flag bit 10 name")
    check(decode_flags(1 << 11) == "DWT_RESET_PULSED", "flag bit 11 name")
    check(decode_flags(1 << 12) == "DWT_FREERUN_OK", "flag bit 12 name")
    check(decode_flags(1 << 13) == "CMU_MUX_FIXED", "flag bit 13 name")
    check(decode_flags(1 << 14) == "DRAM64_OK", "flag bit 14 name")
    check("TIMER_RUNNING" not in h["flags_str"], "synthetic flags have no v2 bits")
    check(decode_flags(1 << 7) == "TIMER_RUNNING", "flag bit 7 name")
    check(decode_flags(1 << 8) == "CMU_TOUCHED", "flag bit 8 name")
    check(decode_flags(1 << 9) == "MTIME_LD64_BAD", "flag bit 9 name")

    # 2b2. v3 fields
    check(h["has_v3"], "v3 header should decode the v3 block")
    check(h["clint_tick_count"] == 60000, "clint_tick_count")
    check(h["clint_period_ticks"] == 27000, "1 ms at 27 MHz")
    check(h["clint_mtimecmp_addr"] == 0x0F04000000 + 0x4000,
          "mtimecmp = CLINT + 0x4000 for hart 0 -> 0x%X" % h["clint_mtimecmp_addr"])
    check(h["clint_jitter_min_ns"] <= h["clint_jitter_last_ns"] <= h["clint_jitter_max_ns"],
          "jitter min <= last <= max")
    check(len(h["clint_jitter_hist"]) == TC_CLINT_BUCKETS, "histogram length")
    check(sum(h["clint_jitter_hist"])
          == h["clint_tick_count"] - h["clint_stats_reset_tick"],
          "the histogram must account for every tick since the stats reset")
    check(h["clint_hist_edges_us"] == [1, 2, 5, 10, 20, 50, 100, 0],
          "histogram edges -> %r" % (h["clint_hist_edges_us"],))
    check(h["clint_hist_edges_us"][-1] == 0, "the last bucket is open-ended")
    check(h["clint_jitter_sum_ns"] // (h["clint_tick_count"] - h["clint_stats_reset_tick"])
          <= h["clint_jitter_max_ns"], "mean jitter cannot exceed max")

    # the reset-block decode, against the real read-only dump from the board
    check(h["rst_reg_off"] == 0x20, "SYSCTL_RESET_TIMER0 lives at 0x91101000 + 0x20")
    check(h["rst_bits"] == 1, "SYSCTL_RESET_TIMER0 is bit 0")
    check(h["rst_mask_rw"] == 0x000FF0FF, "mask_rw must match reset-k230.c")
    check(h["rst_before"] & ~h["rst_mask_rw"] == 0,
          "no bit outside mask_rw may be set before we write")
    check(h["rst_before"] & h["rst_bits"] and not h["rst_in_reset_on_entry"],
          "RW_0: a 1 in bit 0 means TIMER0 is NOT held in reset")
    check(h["rst_asserted"] & h["rst_bits"] == 0, "asserting reset must clear bit 0")
    check(h["rst_after"] & h["rst_bits"] != 0, "releasing reset must set bit 0 again")
    check(h["rst_after"] == h["rst_before"],
          "a complete pulse must land back on the value we started from")
    check(h["rst_asserted"] ^ h["rst_before"] == h["rst_bits"],
          "the pulse may move exactly one bit")

    # the clock chain
    check(h["timer_src_parent_hz"] == 100_000_000, "pll0_div16 = 100 MHz")
    check(h["timer_src_div"] == (h["timer_clk_cfg_raw"] & 0x7) + 1,
          "timer0_clk_src divider is 0x91100054[2:0] + 1")
    check(h["timer_src_hz"] == h["timer_src_parent_hz"] // h["timer_src_div"],
          "timer_src_hz = parent / div")
    check(h["timer_src_hz"] == 12_500_000,
          "the divider Linux left is /8 -> 12.5 MHz, matching clk_summary")
    check(h["timer_load_readback"] == h["timer_src_hz"] // 1000 - 1,
          "LOAD_COUNT must be one 1 ms period of the derived clock")
    check(_dw_version_str(0x3231312A).startswith("DW_apb_timer v2.11"),
          "comp_version decode -> %r" % _dw_version_str(0x3231312A))

    # the dwt programming-order snapshots
    check(len(h["dwt_steps"]) == TC_DWT_STEPS, "eight dwt snapshots")
    check(len(DWT_STEP_NAMES) == TC_DWT_STEPS, "one name per dwt step")
    check(h["dwt_steps"][4]["ctrl"] & 0x2 == 0,
          "step 4 is the FREE-RUNNING probe: the mode bit must be clear")
    check(h["dwt_steps"][4]["ctrl"] & 0x4 != 0,
          "the free-running probe must keep its interrupt MASKED")
    check(h["dwt_steps"][7]["ctrl"] == 0x3,
          "step 7 must be ENABLE|USER_MODE with the interrupt unmasked")
    check(h["dwt_steps"][3]["ctrl"] == 0 and h["dwt_steps"][5]["ctrl"] == 0,
          "the timer must be disabled before each (re)programming")

    # boot / bus probes
    check(h["mtime_at_boot"] == 0x0000002F5F1D5A10, "mtime_at_boot recomposition")
    check(h["dram64_probe"] == 0 and h["dram64_slot"] == 0x0123456789ABCDEF,
          "dram64 probe verdict 0 means the round trip matched")
    check(h["dram64_ld"] == h["dram64_slot"] and h["dram64_lw"] == h["dram64_slot"],
          "verdict 0 requires both readbacks to equal the pattern")
    check(set(DRAM64_VERDICT) == {0, 1, 2}, "three dram64 verdicts")

    # 2c2. a v2 payload must still parse under this v3 script
    h2 = parse_header(_synth_header_v2())
    check(h2["valid"] and h2["version"] == 2, "v2 header stays valid under a v3 parser")
    check(h2["has_v2"] and not h2["has_v3"], "v2 header must not claim v3 fields")
    check(h2["build_id_str"] == "TCSPK002", "v2 build id")
    check(h2["dwt_steps"] == [], "v2 header has no dwt snapshots")
    check(all(g["clr"] == 0 for g in h2["cmu_gates"]),
          "a v2 header reports no cleared cmu bits")

    # 2c. a v1 payload must still parse under this v2 script
    h1 = parse_header(_synth_header_v1())
    check(h1["valid"], "v1 header must stay valid under a v2 parser")
    check(h1["version"] == 1, "v1 version")
    check(not h1["has_v2"], "v1 header must not claim v2 fields")
    check(h1["cmu_gates"] == [], "v1 header has no cmu gates")
    check(h1["build_id_str"] == "TCSPK001", "v1 build id")
    check(not h1["has_v3"], "v1 header must not claim v3 fields")
    check(h1["plic_seen"] == [18, 109], "v1 plic_seen still decodes")
    # and a v1-length blob (0x108 bytes) must not raise
    check(parse_header(_synth_header()[:HDR_V1_LEN])["has_v2"] is False,
          "a truncated v2 blob degrades to v1 instead of raising")

    # 2d. v2 field table sanity: aligned, non-overlapping, inside the header
    v2 = sorted(HDR_FIELDS_V2 + [(n, o, "<%dI" % TC_CMU_SLOTS) for n, o in HDR_CMU_ARRAYS],
                key=lambda t: t[1])
    prev = HDR_V1_LEN
    for name, off, fmt in v2:
        check(off >= prev, "v2 field %s overlaps the previous one" % name)
        check(off % 4 == 0, "v2 field %s is misaligned" % name)
        prev = off + struct.calcsize(fmt)
    check(prev <= HDR_V2_LEN, "v2 fields run past 0x190")
    check(prev == HDR_V2_LEN, "HDR_V2_LEN should be exactly the end of the table")

    # 2e. v3 field table sanity: aligned, non-overlapping, inside the header
    v3 = sorted(HDR_FIELDS_V3
                + [(n, o, "<%d%s" % (k, c)) for n, o, k, c in HDR_V3_ARRAYS],
                key=lambda t: t[1])
    prev = HDR_V2_LEN
    for name, off, fmt in v3:
        check(off >= prev, "v3 field %s overlaps the previous one" % name)
        check(off % min(8, struct.calcsize(fmt)) == 0, "v3 field %s is misaligned" % name)
        prev = off + struct.calcsize(fmt)
    check(prev <= HDR_V3_LEN, "v3 fields run past 0x%X" % HDR_V3_LEN)
    check(HDR_V3_LEN == 0x330, "HDR_V3_LEN is frozen at 0x330")
    # no v3 name may collide with a v1/v2 name
    names1 = {n for n, _, _ in HDR_FIELDS} | {n for n, _, _ in HDR_FIELDS_V2}
    names1 |= {n for n, _ in HDR_CMU_ARRAYS} | {"plic_seen"}
    names3 = {n for n, _, _ in HDR_FIELDS_V3} | {n for n, _, _, _ in HDR_V3_ARRAYS}
    check(not (names1 & names3), "v3 field names collide with v1/v2: %r"
          % (names1 & names3))

    # 3. short blob rejected
    try:
        parse_header(b"\x00" * 8)
        fails.append("parse_header accepted a short blob")
    except ValueError:
        pass

    # 4. ring linearisation
    ring = bytes(bytearray(range(256)) * (RING_SIZE // 256))
    check(ring_linearise(ring, 0) == b"", "ring head=0")
    check(ring_linearise(ring, 5) == ring[:5], "ring head=5")
    check(ring_linearise(ring, RING_SIZE) == ring, "ring head=size")
    check(ring_linearise(ring, RING_SIZE + 3) == ring[3:] + ring[:3], "ring wrapped")

    # 5. size parsing
    check(parse_mem_size("1920M") == 0x78000000, "1920M")
    check(parse_mem_size("0x78000000") == 0x78000000, "hex size")
    check(parse_mem_size("2G") == 0x80000000, "2G")

    # 6. cmdline / iomem carve-out logic
    lo, hi = RT_LOAD_ADDR, RT_REGION_END
    check(cmdline_carveout_ok("console=ttyS0 mem=1920M rw", lo, hi), "mem=1920M accepted")
    check(not cmdline_carveout_ok("console=ttyS0 rw", lo, hi), "bare cmdline rejected")
    check(not cmdline_carveout_ok("mem=2G", lo, hi), "mem=2G must be rejected")
    check(cmdline_carveout_ok("memmap=128M$0x78000000", lo, hi), "memmap accepted")
    check(iomem_carveout_ok("00000000-77ffffff : System RAM\n"
                            "91100000-911fffff : sysctl\n", lo, hi),
          "trimmed iomem accepted")
    check(not iomem_carveout_ok("00000000-7fffffff : System RAM\n", lo, hi),
          "full iomem rejected")
    check(not iomem_carveout_ok("", lo, hi), "empty iomem rejected")

    # 7. register arithmetic matches the RESEARCH.md table
    check(M2R_INTSET == 0x91104004, "M2R_INTSET")
    check(M2R_INTCLR == 0x91104008, "M2R_INTCLR")
    check(R2M_INTSET == 0x91104018, "R2M_INTSET")
    check(R2M_INTCLR == 0x9110401C, "R2M_INTCLR")
    check(RST_ASSERT == 0x10001 and RST_DEASSERT == 0x10000
          and RST_CLEAR_DONE == 0x10001000, "reset pulse constants")

    # 8. the park stub, decoded from first principles (rv64i, RISC-V ISA 20191213)
    #
    #    wfi:  SYSTEM, funct12=0b000100000101 (0x105), rs1=0, funct3=0, rd=0
    #          0x105 << 20 | 0 << 15 | 0 << 12 | 0 << 7 | 0b1110011
    #        = 0x10500000 | 0x73 = 0x10500073
    wfi, jmp = PARK_STUB_WORDS
    check(wfi == (0x105 << 20) | (0 << 15) | (0 << 12) | (0 << 7) | 0x73,
          "wfi encoding -> 0x%08X" % wfi)
    check(wfi == 0x10500073, "wfi literal")
    #    j .-4 == jal x0, -4.  JAL packs the 21-bit signed offset (imm[0] is
    #    always 0) as  imm[20] | imm[10:1] | imm[11] | imm[19:12].
    #    -4 as 21 bits = 0x1FFFFC:
    #        imm[20]    = 1
    #        imm[10:1]  = (0x1FFFFC >> 1) & 0x3FF = 0x3FE
    #        imm[11]    = 1
    #        imm[19:12] = (0x1FFFFC >> 12) & 0xFF = 0xFF
    #    = 1<<31 | 0x3FE<<21 | 1<<20 | 0xFF<<12 | 0<<7 | 0b1101111
    #    = 0x80000000 | 0x7FC00000 | 0x00100000 | 0x000FF000 | 0x6F
    #    = 0xFFDFF06F
    off21 = (-4) & 0x1FFFFF
    enc = (((off21 >> 20) & 1) << 31) | (((off21 >> 1) & 0x3FF) << 21) \
        | (((off21 >> 11) & 1) << 20) | (((off21 >> 12) & 0xFF) << 12) \
        | (0 << 7) | 0x6F
    check(jmp == enc, "j .-4 encoding: computed 0x%08X, constant 0x%08X" % (enc, jmp))
    check(jmp == 0xFFDFF06F, "j .-4 literal")
    #    ... and the byte order that actually lands in DRAM
    check(struct.pack("<II", *PARK_STUB_WORDS)
          == bytes([0x73, 0x00, 0x50, 0x10, 0x6F, 0xF0, 0xDF, 0xFF]),
          "park stub bytes")
    check(PARK_STUB_ADDR >= RT_LOAD_ADDR and PARK_STUB_ADDR + 8 <= RT_REGION_END,
          "park stub must live inside the RT carve-out")
    check(PARK_STUB_ADDR >= RT_LOAD_ADDR + 0x100000,
          "park stub must be clear of the payload's 1 MiB text/data/stack")
    check(cmd_stop is not cmd_park and COMMANDS["stop"].__doc__ is not None,
          "stop must be documented as an alias")

    # 9. safe_flush swallows the /dev/mem EINVAL
    class _BoomEINVAL(object):
        def flush(self):
            raise OSError(22, "Invalid argument")

    class _BoomValue(object):
        def flush(self):
            raise ValueError("mmap closed")

    class _Fine(object):
        def __init__(self):
            self.n = 0

        def flush(self):
            self.n += 1

    check(safe_flush(_BoomEINVAL()) is False, "safe_flush swallows OSError")
    check(safe_flush(_BoomValue()) is False, "safe_flush swallows ValueError")
    ok = _Fine()
    check(safe_flush(ok) is True and ok.n == 1, "safe_flush forwards a working flush")

    # ----------------------------------------------------------------------
    # TC-IPC v2.  Every check below quotes the section of IPC_SPEC.md it
    # enforces; payload_ring.c / tc_ipc.h carry the identical _Static_asserts,
    # so a divergence between the two sides fails here AND at compile time.
    # ----------------------------------------------------------------------

    # -- sec. 1: window geometry
    check(TCIP_MAGIC == 0x54434950, "magic is ASCII \"TCIP\"")
    check(struct.pack("<I", TCIP_MAGIC) == b"PICT",
          "the spec's magic is the VALUE 0x54434950, whose hex digits spell "
          "\"TCIP\"; in memory the LE bytes therefore read 'P','I','C','T'. "
          "Same convention as tc_shared.h's TC_MAGIC. Do not \"fix\" either side.")
    check(TCIP_VERSION == 2, "version is 2")
    check(TCIP_MAX_MSG == 16384, "max_msg is 16 KiB")
    for nm, sz in (("R2L", TCIP_R2L_SIZE), ("PRIO", TCIP_PRIO_SIZE),
                   ("BULK", TCIP_BULK_SIZE)):
        check(sz and (sz & (sz - 1)) == 0, "%s ring size must be a power of two" % nm)
    check((TCIP_R2L_OFF, TCIP_R2L_SIZE) == (0x10000, 0x10000), "R2L at +64K, 64 KiB")
    check((TCIP_PRIO_OFF, TCIP_PRIO_SIZE) == (0x20000, 0x10000), "PRIO at +128K, 64 KiB")
    check((TCIP_BULK_OFF, TCIP_BULK_SIZE) == (0x40000, 0x400000), "BULK at +256K, 4 MiB")
    check(TCIP_BASE + TCIP_BULK_OFF + TCIP_BULK_SIZE <= 0x7F440000,
          "the rings must stay clear of the reserved region at 0x7F440000")
    check(TCIP_BASE + TCIP_MAP_LEN <= SHM_BASE,
          "the TC-IPC window must not reach the spike debug window")

    # -- sec. 2 / amendment 4: the header has no overlapping fields
    prev_end = 0
    for name, off, fmt in TCIP_HDR_FIELDS:
        check(off >= prev_end, "tcip header field %s overlaps the previous one" % name)
        check(off % struct.calcsize(fmt) == 0, "tcip header field %s is misaligned" % name)
        prev_end = off + struct.calcsize(fmt)
    check(prev_end == 0x50, "the header's defined part ends at 0x50, got 0x%X" % prev_end)
    check(dict((n, o) for n, o, _ in TCIP_HDR_FIELDS)["r2l_desc_off"] == 0x28,
          "amendment 4 moved r2l_desc_off to 0x28")
    check(dict((n, o) for n, o, _ in TCIP_HDR_FIELDS)["mtval_hi"] == 0x4C,
          "amendment 4 put mtval_hi at 0x4C")
    check(TCIP_R2L_DESC >= 0x50 and TCIP_BULK_DESC + TCIP_DESC_LEN <= TCIP_HDR_SIZE,
          "descriptors must sit after the header and inside the 4 KiB page")
    check(TCIP_PRIO_DESC - TCIP_R2L_DESC == TCIP_DESC_LEN
          and TCIP_BULK_DESC - TCIP_PRIO_DESC == TCIP_DESC_LEN,
          "descriptor stride is 0x40 so no two rings share a 64-byte line")

    # -- sec. 3: descriptor layout + wrapping arithmetic
    prev_end = 0
    for name, off, fmt in TCIP_DESC_FIELDS:
        check(off >= prev_end, "descriptor field %s overlaps" % name)
        prev_end = off + struct.calcsize(fmt)
    check(prev_end == 0x24, "descriptor's defined part ends at 0x24")
    check(TCIP_SEQ_SCRATCH >= 0x24, "the seq scratch must live in the reserved tail")
    _d = bytearray(TCIP_DESC_LEN)
    struct.pack_into("<IIII", _d, 0, TCIP_R2L_OFF, TCIP_R2L_SIZE, 0x00000010, 0xFFFFFFF8)
    _p = tcip_parse_desc(bytes(_d))
    check(_p["used"] == 24, "head-tail must be a WRAPPING difference, got %d" % _p["used"])
    check(_p["free"] == TCIP_R2L_SIZE - 24, "free across the u32 wrap")

    # -- sec. 4: framing round-trip
    for ln in (1, 4, 7, 8, 9, 20, 92, 4096, TCIP_MAX_MSG):
        body = bytes(((i * 7 + ln) & 0xFF) for i in range(ln))
        fr = tcip_frame(0x0010, body, 0x11223344)
        check(len(fr) == 8 + tcip_pad8(ln), "frame len for %d" % ln)
        check(len(fr) % 8 == 0, "every record is 8-aligned (len=%d)" % ln)
        l2, t2, s2 = struct.unpack_from("<HHI", fr, 0)
        check((l2, t2, s2) == (ln, 0x0010, 0x11223344), "header round-trip len=%d" % ln)
        check(fr[8:8 + ln] == body, "payload round-trip len=%d" % ln)
        check(fr[8 + ln:] == b"\x00" * (tcip_pad8(ln) - ln),
              "the pad must be zeros, len=%d" % ln)
    for bad in (0, TCIP_MAX_MSG + 1):
        try:
            tcip_frame(0, b"x" * bad, 0)
            check(False, "len=%d must be rejected (spec sec. 4: 0 < len <= max_msg)" % bad)
        except ValueError:
            check(True, "len=%d rejected" % bad)

    # -- sec. 4: the SKIP fullness rule, amendment 12.
    # size=64 keeps the vectors readable; the function is size-agnostic.
    def _old_rule(size, head, tail, ln):
        """The pre-amendment rule, kept here purely so the test can prove the
        new one is strictly stricter."""
        f = tcip_fullness(size, head, tail, ln)
        return (size - ((head - tail) & U32)) >= 8 + tcip_pad8(ln) + (8 if f["skip"] else 0)

    _vec = [
        # (size, head, tail, len, expect_skip, expect_ok, note)
        (64,  0,  0,  8,  0, True,  "empty ring, no wrap"),
        (64, 48,  0,  8,  0, True,  "fits exactly up to the end"),
        (64, 48,  0, 16, 16, False, "needs a 16 B skip and there is no room"),
        (64, 56,  0,  8,  8, False, "degenerate 8 B skip, ring full"),
        (64, 56, 32,  8,  8, True,  "degenerate 8 B skip, room after the wrap"),
        (64, 48, 16, 16, 16, False, "AMENDMENT 12: the old rule wrongly accepts this"),
    ]
    for size, head, tail, ln, esk, eok, note in _vec:
        f = tcip_fullness(size, head, tail, ln)
        check(f["skip"] == esk, "fullness skip for %s: got %d want %d" % (note, f["skip"], esk))
        check(f["ok"] == eok, "fullness ok for %s: got %s want %s" % (note, f["ok"], eok))
    check(_old_rule(64, 48, 16, 16) and not tcip_fullness(64, 48, 16, 16)["ok"],
          "amendment 12 vector must be accepted by the OLD rule and rejected by the new")
    # the corrected rule must be a strict subset of the draft rule, everywhere
    for size in (64, 128, 512):
        for head in range(0, size, 8):
            for tail in (0, 8, size // 2, size - 8):
                for ln in (1, 8, 17, 64):
                    if ((head - tail) & U32) > size:
                        continue
                    if tcip_fullness(size, head, tail, ln)["ok"]:
                        check(_old_rule(size, head, tail, ln),
                              "new rule accepted what the draft rejected "
                              "(size=%d head=%d tail=%d len=%d)" % (size, head, tail, ln))
    check(tcip_skip_record(8) == struct.pack("<HHI", 0, 0xFFFF, 0xFFFFFFFF),
          "the degenerate SKIP is len=0, type=0xFFFF, seq=0xFFFFFFFF")
    check(len(tcip_skip_record(4096)) == 8, "a SKIP is 8 bytes, header only")
    check(struct.unpack_from("<H", tcip_skip_record(4096), 0)[0] == 4088,
          "SKIP len = remaining - 8")

    # -- sec. 4: walking a ring, including a wrap with a SKIP in it
    _size = 256
    _ring = bytearray(_size)
    _msgs = [(T_LOG, b"hello"), (T_NOP, b"\x01\x02\x03\x04"), (0x0111, b"xlt cmd")]
    _head = 0
    for i, (ty, body) in enumerate(_msgs):
        fr = tcip_frame(ty, body, 100 + i)
        _ring[_head:_head + len(fr)] = fr
        _head += len(fr)
    _recs = tcip_walk(bytes(_ring), _size, 0, _head)
    check(len(_recs) == 3, "walk found %d records, expected 3" % len(_recs))
    check([r["type"] for r in _recs] == [T_LOG, T_NOP, 0x0111], "walk types")
    check([r["seq"] for r in _recs] == [100, 101, 102], "walk seqs")
    check([r["payload"] for r in _recs] == [m[1] for m in _msgs], "walk payloads")
    check(_recs[2]["name"] == "0x0111",
          "an unknown type decodes structurally and is never fatal (sec. 4/6)")
    check(tcip_walk(bytes(_ring), _size, _head, _head) == [], "empty walk")
    # now the wrap: SKIP at 240, message at 0
    _ring2 = bytearray(_size)
    _ring2[240:248] = tcip_skip_record(16)
    _fr = tcip_frame(T_HELLO_ACK, b"\xAA" * 4, 7)
    _ring2[0:len(_fr)] = _fr
    _recs2 = tcip_walk(bytes(_ring2), _size, 240, 240 + 16 + len(_fr))
    check(len(_recs2) == 2, "wrap walk found %d records, expected SKIP + message"
          % len(_recs2))
    check(_recs2[0]["type"] == T_SKIP and _recs2[0]["total"] == 16,
          "the SKIP consumes 8 + len = 16 bytes")
    check(_recs2[1]["type"] == T_HELLO_ACK and _recs2[1]["seq"] == 7,
          "the message after the wrap decodes")
    # corrupt framing must stop the walk, not throw
    _ring3 = bytearray(_size)
    struct.pack_into("<HHI", _ring3, 0, 0xFFFE, 0x1234, 0)
    check("bad" in tcip_walk(bytes(_ring3), _size, 0, 64)[-1],
          "a nonsense length must end the walk with a marker, not an exception")

    # -- sec. 5: block header layout, 24 bytes exactly
    _blk = struct.pack("<IIIIBBHI", 0x11111111, 0x22222222, 27000, 10, 4, 0, 0x000F, 5)
    check(len(_blk) == 24, "the block header is 24 bytes, got %d" % len(_blk))
    _samples = struct.pack("<40H", *range(40))
    _b = tcip_parse_block(_blk + _samples)
    check(_b["t0"] == 0x2222222211111111, "block t0 is an LE u32 lo/hi pair")
    check(_b["period_ticks"] == 27000, "period_ticks = 1 ms at 27 MHz")
    check((_b["n_samples"], _b["n_ch"], _b["fmt_str"], _b["ch_map"], _b["seq_block"])
          == (10, 4, "u16le", 0x000F, 5), "block header fields")
    check(_b["ok"], "block body size must match n_samples * n_ch * width")
    check(_b["first"] == [0, 1, 2, 3] and _b["last"] == [36, 37, 38, 39],
          "samples are interleaved sample-major")
    check(not tcip_parse_block(_blk + _samples[:-2])["ok"],
          "a short block body must be flagged, not silently accepted")
    check(24 + 4096 <= TCIP_MAX_MSG,
          "a 4 KiB block plus its 24 B header must fit inside max_msg")

    # -- sec. 8: HELLO is byte-exact 92 bytes (amendment 2)
    _hello = struct.pack("<15I", 2, 0x00040001, 3, 27000000, 0xDEADBEEF, 0x2F,
                         TCIP_BULK_OFF, TCIP_BULK_SIZE,
                         TCIP_PRIO_OFF, TCIP_PRIO_SIZE,
                         TCIP_R2L_OFF, TCIP_R2L_SIZE,
                         TCIP_MAX_MSG, 0x0000017F, 0) + b"TCRNG001" + b"\x00" * 24
    check(len(_hello) == 92, "HELLO is 92 bytes, got %d" % len(_hello))
    _h = tcip_parse_hello(_hello)
    check(_h["proto_rev"] == 2 and _h["boot_count"] == 3, "HELLO scalars")
    check(_h["mtime"] == 0x0000002FDEADBEEF, "HELLO mtime lo/hi pair")
    check(_h["build_tag"] == "TCRNG001", "HELLO build_tag -> %r" % _h["build_tag"])
    check((_h["l2r_bulk_off"], _h["l2r_bulk_size"]) == (TCIP_BULK_OFF, TCIP_BULK_SIZE),
          "HELLO ring order is off-then-size, bulk first")
    check(_h["r2l_size"] == TCIP_R2L_SIZE, "HELLO r2l_size is the last ring pair")
    check(tcip_parse_hello(_hello[:88]) is None, "a short HELLO is rejected outright")

    # -- sec. 8: TIME_SYNC, amendment 8
    check(len(tcip_tsreq(0x1234, 0x1122334455667788)) == 12, "TIME_SYNC_REQ is 12 bytes")
    check(struct.unpack("<III", tcip_tsreq(0x1234, 0x1122334455667788))
          == (0x1234, 0x55667788, 0x11223344), "REQ carries Linux mono_ns as lo/hi")
    _ts = tcip_parse_tsresp(struct.pack("<5I", 0xABCD, 1, 2, 3, 4))
    check(len(struct.pack("<5I", 0, 0, 0, 0, 0)) == 20, "TIME_SYNC_RESP is 20 bytes")
    check(_ts["token"] == 0xABCD and _ts["rx_ticks"] == 0x200000001
          and _ts["tx_ticks"] == 0x400000003, "RESP carries little-core ticks as lo/hi")

    # -- sec. 9: FAULT
    check(len(struct.pack("<9I", *([0] * 9))) == 36, "the FAULT payload is 36 bytes")
    _fl = tcip_parse_fault(struct.pack("<9I", 1, 2, 0, 3, 0, 4, 0, 5, 0))
    check(_fl["trap_count"] == 1 and _fl["mcause"] == 2 and _fl["mepc"] == 3
          and _fl["mtval"] == 4, "FAULT fields")

    # -- sec. 7 as corrected by AMENDMENT 13: the four addresses, both ways
    check(TCIP_D1_M2R_INTEN == 0x91104028, "dev1 M2R_INTEN - the payload's")
    check(TCIP_D1_M2R_INTSET == 0x9110402C, "dev1 M2R_INTSET - Linux rings HERE")
    check(TCIP_D1_M2R_INTCLR == 0x91104030, "dev1 M2R_INTCLR - the payload acks here")
    check(TCIP_D1_M2R_INTSTS == 0x91104034, "dev1 M2R_INTSTS - the payload polls here")
    check(TCIP_D1_M2R_INTERR == 0x91104038, "dev1 M2R_INTERR")
    check(TCIP_D2_M2R_INTEN == 0x91104050, "dev2 M2R_INTEN - LINUX writes it (amend. 19)")
    check(TCIP_D2_M2R_INTSET == 0x91104054, "dev2 M2R_INTSET - the payload rings here")
    check(TCIP_D2_M2R_INTCLR == 0x91104058, "dev2 M2R_INTCLR - we ack here, value 0x0")
    check(TCIP_D2_M2R_INTSTS == 0x9110405C, "dev2 M2R_INTSTS - we poll here, bits [1:0]")
    check(TCIP_D2_M2R_INTERR == 0x91104060, "dev2 M2R_INTERR - per line, bit 16+n")
    check(TCIP_IPI_DEV2 - TCIP_IPI_DEV1 == 0x28 and TCIP_IPI_DEV1 - TCIP_IPI_DEV0 == 0x28,
          "IPI device stride is 0x28 (amendment 1)")
    check(TCIP_IPI_SRC_LINUX == TCIP_IPI_SRC_FIRST + 2,
          "dev2 M2R raises PLIC 109 + 2 = 111, ours to claim")
    check(TCIP_IPI_SRC_EXPECT_LITTLE == TCIP_IPI_SRC_FIRST + 1,
          "dev1 M2R raises PLIC 109 + 1 = 110, the payload's to claim")
    check(TCIP_D0_R2M_INTEN == 0x91104014, "dev0 R2M_INTEN - v6 wrote it, v7 must not")
    check(TCIP_D0_R2M_INTSET == 0x91104018, "dev0 R2M_INTSET - v5/v6 rang here")
    check(TCIP_D0_R2M_INTCLR == 0x9110401C, "dev0 R2M_INTCLR")
    check(TCIP_D0_R2M_INTSTS == 0x91104020, "dev0 R2M_INTSTS - now a stray probe")
    check(TCIP_D0_R2M_INTERR == 0x91104024, "dev0 R2M_INTERR")
    check(TCIP_MAP_REV == 15, "this tool speaks the amendment-18/19 map rev")

    # the halves the v4 map used, kept only so a stale peer is recognisable
    check(TCIP_D1_R2M_INTEN == 0x9110403C, "dev1 R2M_INTEN (v4, abandoned)")
    check(TCIP_D1_R2M_INTSET == 0x91104040, "dev1 R2M_INTSET (v4, abandoned)")
    check(TCIP_D1_R2M_INTCLR == 0x91104044, "dev1 R2M_INTCLR (v4, abandoned)")
    check(TCIP_D1_R2M_INTSTS == 0x91104048, "dev1 R2M_INTSTS - now a stray probe")
    check(M2R_INTSET == 0x91104004 and M2R_INTCLR == 0x91104008,
          "dev0 M2R - v3/v4's outgoing half; it interrupts the LITTLE core")
    check(_tcip_doorbell.__doc__ and "0x9110402C" in _tcip_doorbell.__doc__,
          "the doorbell helper documents the address it writes")
    _rung = []

    class _FakeReg(object):
        def __init__(self, dev, phys):
            self.phys = phys

        def write(self, v):
            _rung.append((self.phys, v))

    _real_reg = globals()["Reg"]
    globals()["Reg"] = _FakeReg
    try:
        _tcip_doorbell(None)
    finally:
        globals()["Reg"] = _real_reg
    check(_rung == [(TCIP_D1_M2R_INTSET, TCIP_IPI_VAL)],
          "_tcip_doorbell writes ONLY dev1 M2R_INTSET 0x9110402C -> %r"
          % ([("0x%08X" % a, v) for a, v in _rung],))
    check(all(a != TCIP_D1_R2M_INTSET and a != M2R_INTSET for a, _ in _rung),
          "the Linux side must not touch dev1 R2M or dev0 M2R any more")

    # -- the CONSUMER side of dev2 M2R: INTEN is ours, INTCLR takes the line
    #    number, and we must never write anything else on that device.
    _cw = []

    class _FakeMbox(object):
        """dev2 M2R with a saturating 2-bit counter on line 0, so the drain loop
        is exercised for real: INTSET/an injected count raises it, INTCLR with
        the LINE NUMBER decrements it, INTCLR with a bitmask does nothing."""

        pending = 0

        def __init__(self, dev, phys):
            self.phys = phys

        def read(self):
            if self.phys == TCIP_D2_M2R_INTSTS:
                return _FakeMbox.pending & 0x3
            return 0

        def write(self, v):
            _cw.append((self.phys, v))
            if self.phys == TCIP_D2_M2R_INTCLR and v == TCIP_IPI_LINE:
                _FakeMbox.pending = max(0, _FakeMbox.pending - 1)

    _real_reg = globals()["Reg"]
    globals()["Reg"] = _FakeMbox
    try:
        _FakeMbox.pending = 0
        _tcip_consumer_arm(None)
        _armed = list(_cw)
        _cw[:] = []
        _FakeMbox.pending = 2
        _drained = _tcip_consumer_drain(None)
        _acks = list(_cw)
    finally:
        globals()["Reg"] = _real_reg
        _FakeMbox.pending = 0

    check(_armed == [(TCIP_D2_M2R_INTEN, TCIP_INTEN_RESET),
                     (TCIP_D2_M2R_INTEN, TCIP_INTEN_STEADY)],
          "the consumer arms dev2 M2R INTEN 0x91104050 with 0x00010003 then "
          "0x00010001 -> %r" % ([("0x%08X" % a, "0x%08X" % v) for a, v in _armed],))
    check(_drained == 2 and _acks == [(TCIP_D2_M2R_INTCLR, TCIP_IPI_VAL)] * 2,
          "the consumer acks each doorbell exactly once at 0x91104058 with the "
          "LINE NUMBER 0x0 -> drained=%r acks=%r"
          % (_drained, [("0x%08X" % a, v) for a, v in _acks]))
    check(all(a in (TCIP_D2_M2R_INTEN, TCIP_D2_M2R_INTCLR) for a, _ in _armed + _acks),
          "the consumer writes ONLY INTEN and INTCLR on dev2 M2R")
    check(all(a != TCIP_D2_M2R_INTSET for a, _ in _armed + _acks),
          "the consumer must never write dev2 M2R INTSET - that is the "
          "payload's, and a stray set would under-run its own ack")

    # -- amendment 19, enforced against the payload source that sits next to us:
    #    the payload writes INTEN on the half it CONSUMES and nowhere else.
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "payload_ring.c"), "rb") as _pf:
            _psrc = _pf.read().decode("utf-8", "replace")
    except (IOError, OSError):
        _psrc = None
    if _psrc is None:
        check(True, "payload_ring.c not next to this script; INTEN-ownership "
                    "scan skipped")
        check(True, "payload_ring.c not next to this script; outbound-address "
                    "scan skipped")
    else:
        _wr = re.findall(r"wr32\(\s*(TCIP_[A-Z0-9_]+)", _psrc)
        check(set(n for n in _wr if n.endswith("_INTEN")) == {"TCIP_D1_M2R_INTEN"},
              "amendment 19: the payload writes INTEN ONLY on dev1 M2R "
              "(0x91104028) - never 0x91104050 (Linux's) and never 0x91104014 "
              "(v6's dead produce-half mirror).  Found: %r"
              % sorted(set(n for n in _wr if n.endswith("_INTEN"))))
        check(set(n for n in _wr if n.endswith("_INTSET")) == {"TCIP_D2_M2R_INTSET"},
              "the payload's only INTSET is dev2 M2R 0x91104054.  Found: %r"
              % sorted(set(n for n in _wr if n.endswith("_INTSET"))))
        # The ack itself goes through ipi_drain_half(sts, clr), so the literal
        # to check is the call site, not the wr32.
        _drains = re.findall(r"ipi_drain_half\(\s*(TCIP_[A-Z0-9_]+)\s*,"
                             r"\s*(TCIP_[A-Z0-9_]+)", _psrc)
        check(_drains == [("TCIP_D1_M2R_INTSTS", "TCIP_D1_M2R_INTCLR")],
              "the payload drains (and therefore acks) exactly one half, dev1 "
              "M2R.  Found: %r" % (_drains,))
        check("0x91104050" not in _psrc.replace("never store", "")
              or "TCIP_D2_M2R_INTEN" in _psrc,
              "dev2 M2R INTEN appears only as the named Linux-owned constant")
    check(TCIP_IPI_VAL == 0,
          "both sides write the LINE NUMBER 0x0 = line 0 (amendment 6 final / 16)")
    check(TCIP_IPI_VAL == TCIP_IPI_LINE,
          "the INTSET/INTCLR value IS the line number, never a bitmask")
    check(TCIP_IPI_LINE_MASK == 1 and TCIP_IPI_LINE_MASK != TCIP_IPI_VAL,
          "the line MASK is a different quantity from the line VALUE")
    check(TCIP_INTEN_STEADY == 0x00010001,
          "INTEN steady = line-0 enable (bit 16) | device IRQ enable (bit 0)")
    check(TCIP_INTEN_RESET == 0x00010003,
          "INTEN reset = steady | bit 1, the counter reset (amendment 14)")
    check((TCIP_INTEN_STEADY >> (16 + TCIP_IPI_LINE)) & 1,
          "the line we ring must be enabled in INTEN's per-line mask (amendment 17)")
    check(TCIP_IPI_SRC_EXPECT_LITTLE == TCIP_IPI_SRC_FIRST + 1,
          "PLIC source = 109 + devn, and we consume dev1 -> 110")
    # the ack path: the payload clears line 0 by storing the line NUMBER, 0x0
    check((0x0001 >> (2 * TCIP_IPI_LINE)) & 0x3 == 1,
          "line 0's INTSTS counter is bits [1:0]")
    check((0x000C >> (2 * TCIP_IPI_LINE)) & 0x3 == 0,
          "v5's 0x0C was line 1's counter (bits [3:2]), not line 0's")
    _acked = []

    class _FakeClr(object):
        def __init__(self, dev, phys):
            self.phys = phys

        def write(self, v):
            _acked.append((self.phys, v))

    _real_reg2 = globals()["Reg"]
    globals()["Reg"] = _FakeClr
    try:
        Reg(None, TCIP_D1_M2R_INTCLR).write(TCIP_IPI_VAL)
    finally:
        globals()["Reg"] = _real_reg2
    check(_acked == [(TCIP_D1_M2R_INTCLR, 0x0)],
          "acking line 0 stores INTCLR value 0x0 -> %r"
          % ([("0x%08X" % a, v) for a, v in _acked],))

    # -- sec. 2 header parse + the sec. 9 validity rule
    _w = bytearray(0x100)
    struct.pack_into("<IHHII", _w, 0, TCIP_MAGIC, TCIP_VERSION, 0x0001, 4, 2)
    struct.pack_into("<II", _w, 0x10, 0x0000017F, 0)
    struct.pack_into("<II", _w, 0x20, TCIP_MAX_MSG, 4242)
    struct.pack_into("<III", _w, 0x28, TCIP_R2L_DESC, TCIP_PRIO_DESC, TCIP_BULK_DESC)
    _wh = tcip_parse_hdr(bytes(_w))
    check(_wh["valid"], "a published window is valid")
    check(_wh["little_boot_count"] == 4 and _wh["linux_session_count"] == 2,
          "boot/session counts")
    check(_wh["little_heartbeat"] == 4242, "heartbeat at 0x24")
    check(_wh["l2r_bulk_desc_off"] == TCIP_BULK_DESC, "bulk desc offset at 0x30")
    check("LITTLE_UP" in _wh["flags_str"], "flags decode")
    check("TIMESYNC" in _wh["little_feature_str"]
          and "DOORBELL_DEV1" in _wh["little_feature_str"], "feature decode")
    struct.pack_into("<H", _w, 0x06, 0x0000)
    check(not tcip_parse_hdr(bytes(_w))["valid"],
          "flags.bit0 clear => the window is NOT valid yet (spec sec. 9)")
    struct.pack_into("<H", _w, 0x06, 0x0005)
    check("FAULT" in tcip_parse_hdr(bytes(_w))["flags_str"],
          "amendment 5: flags bit2 is the fault bit")
    struct.pack_into("<I", _w, 0x00, 0)
    check(not tcip_parse_hdr(bytes(_w))["valid"], "bad magic => invalid")

    # -- the v4 debug-header mirror
    prev_end = HDR_V3_LEN
    for name, off, fmt in HDR_FIELDS_V4:
        check(off >= prev_end, "v4 field %s overlaps the previous one" % name)
        check(off % struct.calcsize(fmt) == 0, "v4 field %s is misaligned" % name)
        prev_end = max(prev_end, off + struct.calcsize(fmt))
    check(prev_end <= HDR_V4_LEN, "the v4 block must fit below 0x%X" % HDR_V4_LEN)
    check(HDR_V4_ARRAYS[0][1] == 0x380 and HDR_V4_ARRAYS[0][2] == TC_IPC_PLIC_SRCS,
          "ipc_plic_src_count[4] at 0x380 covers PLIC sources 109..112")
    _v4 = bytearray(_synth_header())
    struct.pack_into("<I", _v4, 0x004, 4)
    struct.pack_into("<I", _v4, 0x108, 4)
    struct.pack_into("<Q", _v4, 0x0D0, struct.unpack("<Q", b"TCRNG001")[0])
    _v4_marker = True
    struct.pack_into("<I", _v4, 0x330, TCIP_VERSION)
    struct.pack_into("<Q", _v4, 0x338, TCIP_BASE)
    struct.pack_into("<I", _v4, 0x364, 12345)          # ipc_bulk_blocks
    struct.pack_into("<I", _v4, 0x384, 77)             # src 110 fired
    struct.pack_into("<I", _v4, 0x3C0, 1)              # ipc_intclr_enc
    _hv4 = parse_header(bytes(_v4))
    check(_hv4["has_v4"], "a v4 header must decode the v4 block")
    check(_hv4["build_id_str"] == "TCRNG001", "v4 build tag")
    check(_hv4["ipc_base"] == TCIP_BASE, "ipc_base mirror")
    check(_hv4["ipc_bulk_blocks"] == 12345, "ipc_bulk_blocks")
    check(_hv4["ipc_plic_srcs"] == [(110, 77)],
          "PLIC source counters index from 109 -> %r" % (_hv4["ipc_plic_srcs"],))
    check(_hv4["ipc_intclr_enc"] == 1, "ipc_intclr_enc")
    check(not parse_header(_synth_header())["has_v4"],
          "a v3 header must NOT claim to have a v4 block")
    check(not _hv4.get("has_v5"),
          "a v4 header must NOT claim to have a v5 block")
    assert _v4_marker

    # -- the v5 debug-header mirror (amendment 13 doorbell map + stray probes)
    prev_end = HDR_V4_LEN
    for name, off, fmt in HDR_FIELDS_V5:
        check(off >= prev_end, "v5 field %s overlaps the v4 block" % name)
        check(off % struct.calcsize(fmt) == 0, "v5 field %s is misaligned" % name)
        prev_end = max(prev_end, off + struct.calcsize(fmt))
    check(prev_end <= HDR_V5_LEN, "the v5 block must fit below 0x%X" % HDR_V5_LEN)
    check(HDR_PARSE_LEN == HDR_V9_LEN,
          "parse_header must map far enough to see the v9 block")
    _v5names = set(n for n, _, _ in HDR_FIELDS_V5)
    check(not (_v5names & set(n for n, _, _ in HDR_FIELDS_V4)),
          "no v5 field may reuse a v4 name")

    # A v6-era payload (TCRNG003, version 5): still decodable, and it must be
    # RECOGNISABLE as pre-amendment-18 rather than quietly accepted.
    _v5 = bytearray(_synth_header())
    struct.pack_into("<I", _v5, 0x004, 5)
    struct.pack_into("<I", _v5, 0x108, 5)
    struct.pack_into("<Q", _v5, 0x0D0, struct.unpack("<Q", b"TCRNG003")[0])
    struct.pack_into("<I", _v5, 0x330, TCIP_VERSION)
    struct.pack_into("<Q", _v5, 0x338, TCIP_BASE)
    struct.pack_into("<I", _v5, 0x3D0, 3)                  # stray on dev1 R2M
    struct.pack_into("<I", _v5, 0x3D4, 0x0C)               # ...with INTSTS 0x0C
    struct.pack_into("<I", _v5, 0x3E4, 0b0101)             # 109 and 111 masked
    struct.pack_into("<I", _v5, 0x3E8, TCIP_INTEN_STEADY)    # produce-half INTEN
    struct.pack_into("<I", _v5, 0x3EC, TCIP_INTEN_STEADY)    # consume-half INTEN
    struct.pack_into("<I", _v5, 0x3F0, TCIP_D0_R2M_INTSET)
    struct.pack_into("<I", _v5, 0x3F4, TCIP_D1_M2R_INTSTS)
    struct.pack_into("<I", _v5, 0x3F8, TCIP_D1_M2R_INTCLR)
    struct.pack_into("<I", _v5, 0x3FC, 14)
    _hv5 = parse_header(bytes(_v5))
    check(_hv5["has_v4"] and _hv5["has_v5"], "a v5 header decodes both blocks")
    check(not _hv5.get("has_v6"), "a v5 header must NOT claim to have a v6 block")
    check(_hv5["build_id_str"] == "TCRNG003", "v6 build tag")
    check(_hv5["ipc_map_rev"] == 14 and TCIP_MAP_REV == 15,
          "a v6 payload publishes map rev 14; this tool speaks 15")
    check(_hv5["ipc_db_out_addr"] == 0x91104018,
          "a v6 payload rang dev0 R2M - the half amendment 18 retired")
    check(_hv5["ipc_db_out_addr"] != TCIP_D2_M2R_INTSET,
          "so it does not match where this tool now listens")
    check(_hv5["ipc_db_in_sts_addr"] == 0x91104034
          and _hv5["ipc_db_in_clr_addr"] == 0x91104030,
          "the inbound half is unchanged: the payload listens on dev1 M2R")
    check(_hv5["ipc_db_in_sts_addr"] == TCIP_D1_M2R_INTSTS,
          "tool and payload agree on the incoming half")
    check(_hv5["ipc_stray_d1_r2m"] == 3 and _hv5["ipc_stray_d1_r2m_sts"] == 0x0C,
          "a v4-era Linux side shows up as a dev1 R2M stray")
    check(_hv5["ipc_plic_masked_srcs"] == [109, 111],
          "the PLIC mask bitmap indexes from 109 -> %r"
          % (_hv5["ipc_plic_masked_srcs"],))
    check(_hv5["ipc_produce_inten"] == 0x00010001,
          "a v6 payload wrote INTEN on its produce half - amendment 19 says no")

    # -- the v6 debug-header mirror (payload v7 / TCRNG004, amendments 18 + 19)
    prev_end = HDR_V5_LEN
    for name, off, fmt in HDR_FIELDS_V6:
        check(off >= prev_end, "v6 field %s overlaps the v5 block" % name)
        check(off % struct.calcsize(fmt) == 0, "v6 field %s is misaligned" % name)
        prev_end = max(prev_end, off + struct.calcsize(fmt))
    check(prev_end <= HDR_V6_LEN, "the v6 block must fit below 0x%X" % HDR_V6_LEN)
    _v6names = set(n for n, _, _ in HDR_FIELDS_V6)
    check(not (_v6names & set(n for n, _, _ in HDR_FIELDS_V5)),
          "no v6 field may reuse a v5 name")

    _v6 = (bytearray(_synth_header()) + bytearray(HDR_V6_LEN))[:HDR_V6_LEN]
    struct.pack_into("<I", _v6, 0x004, 6)
    struct.pack_into("<I", _v6, 0x108, 6)
    struct.pack_into("<Q", _v6, 0x0D0, struct.unpack("<Q", b"TCRNG004")[0])
    struct.pack_into("<I", _v6, 0x330, TCIP_VERSION)
    struct.pack_into("<Q", _v6, 0x338, TCIP_BASE)
    struct.pack_into("<I", _v6, 0x384, 91)                 # src 110 fired
    struct.pack_into("<I", _v6, 0x3E8, 0)                  # produce INTEN: none
    struct.pack_into("<I", _v6, 0x3EC, TCIP_INTEN_STEADY)
    struct.pack_into("<I", _v6, 0x3F0, TCIP_D2_M2R_INTSET)
    struct.pack_into("<I", _v6, 0x3F4, TCIP_D1_M2R_INTSTS)
    struct.pack_into("<I", _v6, 0x3F8, TCIP_D1_M2R_INTCLR)
    struct.pack_into("<I", _v6, 0x3FC, TCIP_MAP_REV)
    struct.pack_into("<I", _v6, 0x400, 5)                  # stray on dev0 R2M
    struct.pack_into("<I", _v6, 0x404, 0x0003)             # ...with INTSTS 0x03
    _hv6 = parse_header(bytes(_v6))
    check(_hv6["has_v4"] and _hv6["has_v5"] and _hv6["has_v6"],
          "a v6 header decodes all three appended blocks")
    check(_hv6["build_id_str"] == "TCRNG004", "v7 build tag")
    check(_hv6["ipc_map_rev"] == 15, "the payload publishes map rev 15")
    check(_hv6["ipc_db_out_addr"] == 0x91104054,
          "v7 outgoing INTSET is dev2 M2R -> 0x%08X" % _hv6["ipc_db_out_addr"])
    check(_hv6["ipc_db_out_addr"] == TCIP_D2_M2R_INTSET,
          "the payload rings exactly where this tool listens")
    check(_hv6["ipc_produce_inten"] == 0,
          "amendment 19: v7 writes NO INTEN on the half it produces into")
    check(_hv6["ipc_consume_inten"] == TCIP_INTEN_STEADY,
          "v7 still owns INTEN on dev1 M2R, the half it consumes")
    check(_hv6["ipc_stray_d0_r2m"] == 5 and _hv6["ipc_stray_d0_r2m_sts"] == 0x03,
          "dev0 R2M is now watched read-only and has its own counter")
    check(_hv6["ipc_plic_srcs"] == [(110, 91)],
          "v7 claims 110 and only 110 -> %r" % (_hv6["ipc_plic_srcs"],))
    check(all(src != TCIP_IPI_SRC_LINUX for src, _ in _hv6["ipc_plic_srcs"]),
          "v7 must never claim PLIC 111 - that is the Linux side doorbell")
    check(not _hv6.get("has_v7"),
          "a v6 header must NOT claim to have a v7 block")

    # ------------------------------------------------------------------
    # v8 (TCRNG005) fix 2: the L2R_BULK coalescing decision.
    #
    # coal_decide() is pure, so it is pinned here exactly, case by case.  These
    # vectors are the contract the C mirror in payload_ring.c has to satisfy;
    # if the two ever drift, the case that drifted is the one to add.
    # ------------------------------------------------------------------
    _ms = ticks_per_ms()
    _age = TCIP_COAL_AGE_MS * _ms
    _wm = TCIP_COAL_WATERMARK

    # nothing published -> never ring, whatever else is true
    check(coal_decide(1, 1, 0, 0) == TCIP_COAL_NONE,
          "coalescing: an empty ring is never rung, even for a blocked consumer")
    check(coal_decide(1, 1, 0, 10 * _age) == TCIP_COAL_NONE,
          "coalescing: zero unrung bytes beats the age rule")

    # rule (a): the sec. 7 lost-wakeup protocol, kept verbatim
    check(coal_decide(1, 1, 8, 0) == TCIP_COAL_WAKE,
          "rule (a): blocked consumer + empty->nonempty rings immediately")
    check(coal_decide(0, 1, 8, 0) == TCIP_COAL_NONE,
          "rule (a): empty->nonempty alone is NOT enough - the consumer is running")
    check(coal_decide(1, 0, 8, 0) == TCIP_COAL_NONE,
          "rule (a): blocked alone is NOT enough - no transition, no lost wakeup")
    check(coal_decide(1, 1, _wm, 0) == TCIP_COAL_WAKE,
          "rule (a) is tested FIRST: a wake-up is never billed to the watermark")

    # rule (b): the watermark, exact boundary
    check(coal_decide(0, 0, _wm - 1, 0) == TCIP_COAL_NONE,
          "rule (b): one byte below the watermark does not ring")
    check(coal_decide(0, 0, _wm, 0) == TCIP_COAL_WM,
          "rule (b): exactly the watermark rings")
    check(coal_decide(1, 0, _wm, 0) == TCIP_COAL_WM,
          "rule (b): a blocked consumer with no transition still waits for the "
          "watermark")
    check(coal_decide(0, 0, _wm + 4096, 0) == TCIP_COAL_WM,
          "rule (b): above the watermark rings")

    # rule (c): the age of the OLDEST unrung byte, exact boundary
    check(coal_decide(0, 0, 104, _age - 1) == TCIP_COAL_NONE,
          "rule (c): one tick short of the age bound does not ring")
    check(coal_decide(0, 0, 104, _age) == TCIP_COAL_AGE,
          "rule (c): exactly the age bound rings")
    check(coal_decide(0, 0, 104, 5 * _age) == TCIP_COAL_AGE,
          "rule (c): a long-stalled consumer still gets its doorbell")
    check(coal_decide(0, 0, _wm, _age) == TCIP_COAL_WM,
          "watermark is checked before age, so a full ring reports 'watermark'")

    # thresholds are parameters, not globals: the payload publishes its own
    check(coal_decide(0, 0, 1024, 0, watermark=1024, age_ticks=_age)
          == TCIP_COAL_WM,
          "the watermark is a parameter - a payload built with 1 KiB rings at 1 KiB")
    check(coal_decide(0, 0, 8, _ms, watermark=_wm, age_ticks=_ms)
          == TCIP_COAL_AGE,
          "the age bound is a parameter - a payload built with 1 ms rings at 1 ms")

    # -- rule (a)'s arming gate
    check(coal_wake_armed(200 * _ms, 0) == 1,
          "a bulk stream silent for 200 ms arms the wake rule (the v9 idle "
          "bound is %d ms)" % TCIP_COAL_WAKE_IDLE_MS)
    check(coal_wake_armed(100 * _ms, 0) == 0,
          "100 ms does NOT, now that the bound follows the 75 ms age bound - "
          "this vector changed with item (b) and is the reason it is derived "
          "from the constant rather than written out")
    check(coal_wake_armed(10 * _ms, 0) == 0,
          "the steady block cadence does NOT re-arm it - that is the whole point")
    check(coal_wake_armed(TCIP_COAL_WAKE_IDLE_MS * _ms, 0) == 0,
          "exactly the idle bound is not enough; the test is strictly greater")
    check(coal_wake_armed(TCIP_COAL_WAKE_IDLE_MS * _ms + 1, 0) == 1,
          "one tick past it arms")
    check(TCIP_COAL_WAKE_IDLE_MS >= 2 * TCIP_COAL_AGE_MS,
          "the idle bound must clear the age bound with room for tick jitter")

    # The steady-state trace the next silicon run should reproduce.  4 ch x u16
    # at 1 kS/s flushed every 10 ms is 8 + 24 + 80 = 112 B per block, so the
    # 32 KiB watermark is unreachable and rule (c) owns the decision.  The
    # consumer is modelled the way Linux actually behaves - it drains to empty
    # and re-parks between blocks, so was_empty is TRUE every time and
    # consumer_state is 1.  Without the arming gate that would ring on every
    # block and save nothing, which is exactly the regression this vector
    # exists to catch.
    #
    # v9 item (b) moved the age bound from 10 ms to 75 ms, so the expectation
    # is DERIVED from the bound and not hard-coded: this trace exercises the
    # publish path only, so the batch closes on the first block past the bound
    # and the yield is coal_expected_blocks_per_wake(..., sweep=False).
    _blk = 112
    _period_ms = 10
    _rung = _saved = _unrung = 0
    _t0 = _last_ring = 0
    _t = 10 ** 9                       # start well past any idle bound
    _n = 200
    for _i in range(_n):
        _t += _period_ms * _ms
        if _unrung == 0:
            _t0 = _t
        _unrung += _blk
        _why = coal_decide(1, 1 & coal_wake_armed(_t, _last_ring), _unrung,
                           _t - _t0)
        if _why:
            _rung += 1
            _unrung = 0
            _last_ring = _t
        else:
            _saved += 1
    check(_why in (TCIP_COAL_NONE, TCIP_COAL_AGE),
          "the synthetic stream never reaches the 32 KiB watermark")
    check(_rung + _saved == _n,
          "every block is either rung or saved, never both and never neither")
    _exp = coal_expected_blocks_per_wake(TCIP_COAL_AGE_MS, _period_ms,
                                         sweep=False)
    check(abs((1.0 * _n / _rung) - _exp) < 0.6,
          "%d blocks at %d ms with a %d ms age bound coalesce to %d doorbells "
          "(%.2f blocks/wake, predicted %.2f)"
          % (_n, _period_ms, TCIP_COAL_AGE_MS, _rung, 1.0 * _n / _rung, _exp))
    check(_rung < _n // 5,
          "the v9 age bound must cut the doorbell rate by at least 5x: %d "
          "doorbells for %d blocks" % (_rung, _n))

    # The SAME trace at the v8 bound, to show what the consuming team measured
    # and why they asked for the change: 10 ms against a 10 ms cadence closes
    # the batch on the second block, i.e. 2.0 blocks/wake, and on silicon
    # (8.3 ms blocks) it degenerated all the way to the measured 1.10.
    _rung8 = _unrung = 0
    _t0 = _last_ring = 0
    _t = 10 ** 9
    for _i in range(_n):
        _t += _period_ms * _ms
        if _unrung == 0:
            _t0 = _t
        _unrung += _blk
        if coal_decide(1, 1 & coal_wake_armed(_t, _last_ring, 2 * 10 * _ms),
                       _unrung, _t - _t0, age_ticks=10 * _ms):
            _rung8 += 1
            _unrung = 0
            _last_ring = _t
    check(_rung8 > 4 * _rung,
          "v8's 10 ms bound rang %d times where v9's %d ms bound rings %d - "
          "that is the whole of item (b)"
          % (_rung8, TCIP_COAL_AGE_MS, _rung))

    # The sweep regime, which is what the payload actually runs: the age sweep
    # fires between blocks, so the batch is bounded by wall clock, not by a
    # block boundary.  These are the numbers README 10.13.2 promises.
    check(abs(coal_expected_blocks_per_wake(75, 8.3) - 9.036) < 0.01,
          "75 ms over the measured 8.3 ms block period is 9.0 blocks per wake")
    check(abs(1000.0 / 75 - 13.333) < 0.01,
          "...which is 13.3 consumer wakes per second, down from ~120")
    check(coal_expected_blocks_per_wake(10, 8.3) < 1.3,
          "and it says of v8's 10 ms bound exactly what the run measured: "
          "%.2f blocks per wake, i.e. nothing"
          % coal_expected_blocks_per_wake(10, 8.3))
    check(coal_expected_blocks_per_wake(75, 0) == 0.0,
          "a nonsense block period yields no prediction rather than a crash")

    # ...and the same trace WITHOUT the gate is the v7 behaviour, unchanged.
    _rung_nogate = 0
    _unrung = 0
    for _i in range(200):
        _unrung += _blk
        if coal_decide(1, 1, _unrung, 0):
            _rung_nogate += 1
            _unrung = 0
    check(_rung_nogate == 200,
          "un-gated, rule (a) fires on every block and coalescing saves nothing "
          "- %d doorbells for 200 blocks" % _rung_nogate)

    # a stream that pauses and resumes still gets its wake-up immediately
    check(coal_decide(1, 1 & coal_wake_armed(5 * 10 ** 6, 0), _blk, 0)
          == TCIP_COAL_WAKE,
          "after a pause the first block wakes a blocked consumer at once")

    # ------------------------------------------------------------------
    # v8 fix 1 / amendment 21: the unproductive-claim guard exemption.
    # ------------------------------------------------------------------
    check(plic_guard_masks(109, 16) is True,
          "a foreign source that claims 16 times without draining IS masked")
    check(plic_guard_masks(109, 15) is False,
          "15 dry claims is still under the limit")
    check(plic_guard_masks(112, 99) is True,
          "the guard still protects us from any half we cannot ack")
    check(plic_guard_masks(TCIP_IPI_SRC_IN, 16) is False,
          "amendment 21: source %d - the one we OWN - is never masked"
          % TCIP_IPI_SRC_IN)
    check(plic_guard_masks(TCIP_IPI_SRC_IN, 10 ** 6) is False,
          "not after a million dry claims either: a dry claim on 110 is a race, "
          "not a stuck level")
    check(TCIP_IPI_SRC_IN == 110 and TCIP_IPI_SRC_IN != TCIP_IPI_SRC_LINUX,
          "the exempt source is our inbound 110, never Linux's 111")

    # ------------------------------------------------------------------
    # the v7 debug-header mirror (payload v8 / TCRNG005)
    # ------------------------------------------------------------------
    prev_end = HDR_V6_LEN
    for name, off, fmt in HDR_FIELDS_V7:
        check(off >= prev_end, "v7 field %s overlaps the v6 block" % name)
        check(off % struct.calcsize(fmt) == 0, "v7 field %s is misaligned" % name)
        prev_end = max(prev_end, off + struct.calcsize(fmt))
    check(prev_end <= HDR_V7_LEN, "the v7 block must fit below 0x%X" % HDR_V7_LEN)
    _v7names = set(n for n, _, _ in HDR_FIELDS_V7)
    check(not (_v7names & set(n for n, _, _ in HDR_FIELDS_V6)),
          "no v7 field may reuse a v6 name")
    check(not (_v7names & set(n for n, _, _ in HDR_FIELDS_V5)),
          "no v7 field may reuse a v5 name")
    check(not (_v7names & set(n for n, _, _ in HDR_FIELDS_V4)),
          "no v7 field may reuse a v4 name")

    _v7 = (bytearray(_synth_header()) + bytearray(HDR_V7_LEN))[:HDR_V7_LEN]
    struct.pack_into("<I", _v7, 0x004, 7)
    struct.pack_into("<I", _v7, 0x108, 7)
    struct.pack_into("<Q", _v7, 0x0D0, struct.unpack("<Q", b"TCRNG005")[0])
    struct.pack_into("<I", _v7, 0x330, TCIP_VERSION)
    struct.pack_into("<Q", _v7, 0x338, TCIP_BASE)
    struct.pack_into("<I", _v7, 0x364, 1180)               # ipc_bulk_blocks
    struct.pack_into("<I", _v7, 0x374, 1090)               # doorbell tx
    struct.pack_into("<I", _v7, 0x378, 110)                # doorbell rx
    struct.pack_into("<I", _v7, 0x384, 110)                # src 110 fired
    struct.pack_into("<I", _v7, 0x3FC, TCIP_MAP_REV)
    struct.pack_into("<I", _v7, 0x408, 110)                # rx by ISR
    struct.pack_into("<I", _v7, 0x40C, 0)                  # rx by poll: none
    struct.pack_into("<I", _v7, 0x410, 1)                  # fallback armed once
    struct.pack_into("<I", _v7, 0x414, 2)                  # 2 exempted dry claims
    struct.pack_into("<I", _v7, 0x418, 590)                # coalesced (saved)
    struct.pack_into("<I", _v7, 0x41C, 590)                # bulk doorbells rung
    struct.pack_into("<I", _v7, 0x420, 500)                # prio doorbells rung
    struct.pack_into("<I", _v7, 0x424, 10)                 # rings: wake
    struct.pack_into("<I", _v7, 0x428, 0)                  # rings: watermark
    struct.pack_into("<I", _v7, 0x42C, 580)                # rings: age
    struct.pack_into("<I", _v7, 0x430, TCIP_COAL_WATERMARK)
    struct.pack_into("<I", _v7, 0x434, TCIP_COAL_AGE_MS)
    struct.pack_into("<I", _v7, 0x438, 4096)               # high-water unrung
    struct.pack_into("<I", _v7, 0x43C, 224)                # unrung right now
    _hv7 = parse_header(bytes(_v7))
    check(_hv7["has_v4"] and _hv7["has_v5"] and _hv7["has_v6"] and _hv7["has_v7"],
          "a v7 header decodes all four appended blocks")
    check(_hv7["build_id_str"] == "TCRNG005", "v8 build tag")
    check(_hv7["ipc_map_rev"] == TCIP_MAP_REV == 15,
          "v8 changes NO register: still map rev 15")
    check(_hv7["ipc_db_rx_isr"] == 110 and _hv7["ipc_db_rx_poll"] == 0,
          "fix 1 healthy: every doorbell came in through the ISR")
    check(_hv7["ipc_db_rx_isr_pct"] == 100.0,
          "...which is 100%% of them -> %.1f" % _hv7["ipc_db_rx_isr_pct"])
    check(_hv7["ipc_db_rx_unaccounted"] == 0,
          "isr + poll must account for every doorbell in ipc_doorbell_rx")
    check(not _hv7["ipc_plic_in_masked"],
          "source %d must never be masked in v8 (amendment 21)" % TCIP_IPI_SRC_IN)
    check(_hv7["ipc_plic_guard_exempt"] == 2,
          "exempted dry claims are counted, not acted on")
    check(_hv7["ipc_db_prio_sent"] + _hv7["ipc_db_bulk_sent"]
          == _hv7["ipc_doorbell_tx"],
          "prio + bulk doorbells account for every INTSET issued")
    check(abs(_hv7["ipc_coal_ratio"] - 0.5) < 1e-9,
          "half the bulk blocks shipped without a doorbell -> %.3f"
          % _hv7["ipc_coal_ratio"])
    check((_hv7["ipc_coal_watermark"], _hv7["ipc_coal_age_ms"])
          == (TCIP_COAL_WATERMARK, TCIP_COAL_AGE_MS),
          "the payload publishes the thresholds it was compiled with")
    check(_hv7["ipc_coal_rings_wake"] + _hv7["ipc_coal_rings_wm"]
          + _hv7["ipc_coal_rings_age"] == _hv7["ipc_db_bulk_sent"],
          "every bulk doorbell is attributed to exactly one rule")

    # the v7 failure mode this build exists to kill: rx climbing, PLIC silent
    _bad = bytearray(_v7)
    struct.pack_into("<I", _bad, 0x384, 0)                 # nothing claimed 110
    struct.pack_into("<I", _bad, 0x408, 0)                 # nothing via the ISR
    struct.pack_into("<I", _bad, 0x40C, 110)               # ...all via the poll
    _hbad = parse_header(bytes(_bad))
    check(_hbad["ipc_plic_srcs"] == [] and _hbad["ipc_doorbell_rx"] == 110,
          "the v7 symptom is representable: doorbells consumed, PLIC silent")
    check(_hbad["ipc_db_rx_isr_pct"] == 0.0 and _hbad["ipc_db_rx_poll"] == 110,
          "and v8's split names the culprit instead of leaving it ambiguous")
    check(not _hbad["ipc_plic_in_masked"],
          "REFUTED: the v7 outage needed no masked source - "
          "ipc_plic_ipi_masked was 0 on silicon and the guard never ran")


    # ------------------------------------------------------------------
    # v9 (TCRNG006) item (a): the PLIC delivery chain, and item (c): the
    # coalescing arithmetic.  Both are pure functions, so both are pinned
    # here case by case, with no board in the loop.
    # ------------------------------------------------------------------
    prev_end = HDR_V7_LEN
    for name, off, fmt in HDR_FIELDS_V8:
        check(off >= prev_end, "v8 field %s overlaps the v7 block" % name)
        check(off % struct.calcsize(fmt) == 0, "v8 field %s is misaligned" % name)
        prev_end = max(prev_end, off + struct.calcsize(fmt))
    check(prev_end <= HDR_V8_LEN, "the v8 block must fit below 0x%X" % HDR_V8_LEN)
    _v8names = set(n for n, _, _ in HDR_FIELDS_V8)
    for _older, _label in ((HDR_FIELDS_V7, "v7"), (HDR_FIELDS_V6, "v6"),
                           (HDR_FIELDS_V5, "v5"), (HDR_FIELDS_V4, "v4")):
        check(not (_v8names & set(n for n, _, _ in _older)),
              "no v8 field may reuse a %s name" % _label)

    # The MMIO words the payload touches, spelled out.  These must match the
    # _Static_asserts at the bottom of payload_ring.c, and they are what the
    # disassembly audit in README 10.13.3 diffs against.
    check(PLIC_BIT_110 == (1 << 14),
          "110 mod 32 = 14, so the bit in both words is 0x%08X" % PLIC_BIT_110)

    # A HEALTHY chain: every link ok.  This is what a fixed v9 run looks like.
    _good = {
        "plic_prio_110": 1, "plic_ctx0_threshold": 0,
        "plic_enable_word_110": PLIC_BIT_110,
        "plic_pending_word_110": PLIC_BIT_110,
        "plic_pending_samples": 3, "plic_pending_seen_1": 3,
        "plic_pending_seen_0": 0, "plic_ext_trap_count": 900,
        "plic_ext_trap_dry": 0, "csr_mie_steady": MIE_MEIE_BIT | (1 << 7),
        "csr_mstatus_steady": MSTATUS_MIE_BIT, "csr_mtvec": 0x78000004,
        "ipc_db_rx_isr": 900,
    }
    _c = plic_chain_verdicts(_good)
    check(len(_c) == 6, "the chain always reports exactly six links")
    check([l for l, _, _ in _c] == [1, 2, 3, 4, 5, 6],
          "and always in delivery order")

    def _chain_break(**over):
        d = dict(_good)
        d.update(over)
        return plic_chain_break(plic_chain_verdicts(d))

    # Each link, broken on its own, must be named - and named FIRST, so that
    # status never blames a downstream consequence.
    check(_chain_break(plic_pending_seen_1=0, plic_pending_seen_0=3) == 1,
          "pending clear while INTSTS is nonzero -> link 1, the gateway/INTEN "
          "side (and NOT link 6, which is only its consequence)")
    check(_chain_break(plic_prio_110=0) == 2,
          "priority 0 after the write -> link 2, THE break the consuming "
          "team hypothesised")
    check(_chain_break(plic_enable_word_110=0) == 3,
          "enable bit clear -> link 3")
    check(_chain_break(plic_ctx0_threshold=1) == 4,
          "threshold == priority -> link 4: delivery needs STRICTLY greater")
    check(_chain_break(plic_ctx0_threshold=7) == 4, "threshold 7 likewise")
    check(_chain_break(plic_ctx0_threshold=0, plic_prio_110=2) is None,
          "priority 2 over threshold 0 is fine - only the ordering matters")
    check(_chain_break(csr_mie_steady=0) == 5, "MEIE clear -> link 5")
    check(_chain_break(csr_mstatus_steady=0) == 5,
          "mstatus.MIE clear -> link 5 as well, with its own wording")
    check(_chain_break(plic_ext_trap_count=0, ipc_db_rx_isr=0) == 6,
          "everything programmed and still no mcause=11 -> link 6, routing")

    # Precedence: with TWO links broken, the EARLIER one is reported, because
    # the later one is untestable.
    check(_chain_break(plic_prio_110=0, csr_mie_steady=0) == 2,
          "priority beats mask: the first break is the only real one")
    check(_chain_break(plic_pending_seen_1=0, plic_pending_seen_0=1,
                       plic_prio_110=0) == 1,
          "and the gateway beats everything - nothing downstream is testable "
          "if the source never asserts")

    # The v8 run as measured, replayed through the new logic.  Its own header
    # had no v8 block, so this is the shape v9 will produce IF nothing changed:
    # the fallback poll took all 9879 doorbells and no external trap fired.
    _v8run = dict(_good)
    _v8run.update({"plic_ext_trap_count": 0, "ipc_db_rx_isr": 0,
                   "plic_pending_samples": 0, "plic_pending_seen_1": 0})
    _c8 = plic_chain_verdicts(_v8run)
    check("n/a" in _c8[0][2] or "never sampled" in _c8[0][2],
          "the n/a text says WHY there is no evidence")

    # A warn, not a break: intermittent pending.
    _c9 = plic_chain_verdicts(dict(_good, plic_pending_seen_1=2,
                                   plic_pending_seen_0=1))
    _c10 = plic_chain_verdicts(dict(_good, ipc_db_rx_isr=0,
                                    plic_ext_trap_dry=900))

    # ---- item (c): the coalescing arithmetic --------------------------
    #
    # The v8 run, with the missing term supplied.  88137 blocks published,
    # every one of them either rung from the publish path or coalesced away;
    # the age sweep rang a further 8012 times.  v8's ratio divided 87400 by
    # (80125 + 8012 + 87400) - a denominator that is part blocks and part
    # doorbells - and printed 49.8 %.
    _cs = coal_stats({"ipc_bulk_blocks": 88137, "ipc_db_coalesced": 80125,
                      "ipc_db_bulk_sent": 16024, "ipc_coal_rings_tick": 8012,
                      "ipc_coal_publishes": 88137})
    check(_cs["coal_identity_ok"],
          "coalesced + publish-path rings == blocks == publishes")
    check(_cs["coal_rings_publish"] == 8012,
          "the publish-path ring count is recoverable: %d"
          % _cs["coal_rings_publish"])
    check(abs(_cs["coal_coalesced_pct"] - 90.91) < 0.01,
          "90.9%% of publishes were coalesced away - a GOOD number, not an "
          "anomaly (%.2f)" % _cs["coal_coalesced_pct"])
    check(abs(_cs["coal_blocks_per_wake"] - 5.50) < 0.01,
          "5.50 blocks per consumer wake (%.2f)" % _cs["coal_blocks_per_wake"])
    check(not coal_stats({"ipc_bulk_blocks": 100, "ipc_db_coalesced": 50,
                          "ipc_db_bulk_sent": 50, "ipc_coal_rings_tick": 10,
                          "ipc_coal_publishes": 100})["coal_identity_ok"],
          "the identity FAILS when the counters genuinely disagree - that is "
          "what it is for")
    _cz = coal_stats({})
    check(_cz["coal_coalesced_pct"] == 0.0 and _cz["coal_blocks_per_wake"] == 0.0,
          "a run with no bulk traffic divides by nothing and says 0")

    # ---- a whole synthetic v8 header, end to end ----------------------
    _v8 = (bytearray(_v7) + bytearray(HDR_V8_LEN))[:HDR_V8_LEN]
    struct.pack_into("<I", _v8, 0x004, 8)
    struct.pack_into("<I", _v8, 0x108, 8)
    struct.pack_into("<Q", _v8, 0x0D0, struct.unpack("<Q", b"TCRNG006")[0])
    struct.pack_into("<I", _v8, 0x364, 88137)              # ipc_bulk_blocks
    struct.pack_into("<I", _v8, 0x418, 80125)              # coalesced
    struct.pack_into("<I", _v8, 0x41C, 16024)              # bulk doorbells
    struct.pack_into("<I", _v8, 0x434, TCIP_COAL_AGE_MS)
    struct.pack_into("<I", _v8, 0x440, 0)                  # prio before: none
    struct.pack_into("<I", _v8, 0x444, 1)                  # prio after: 1
    struct.pack_into("<I", _v8, 0x448, 0)                  # threshold before
    struct.pack_into("<I", _v8, 0x44C, 0)                  # threshold after
    struct.pack_into("<I", _v8, 0x450, PLIC_BIT_110)       # enable word
    struct.pack_into("<I", _v8, 0x454, PLIC_BIT_110)       # pending word
    struct.pack_into("<I", _v8, 0x458, 4)                  # samples
    struct.pack_into("<I", _v8, 0x45C, 4)                  # ...bit set
    struct.pack_into("<I", _v8, 0x460, 0)                  # ...bit clear
    struct.pack_into("<I", _v8, 0x464, 910)                # mcause=11 traps
    struct.pack_into("<I", _v8, 0x468, 0)                  # spurious
    struct.pack_into("<I", _v8, 0x46C, 0)                  # threshold untouched
    struct.pack_into("<Q", _v8, 0x470, MIE_MEIE_BIT | (1 << 7))
    struct.pack_into("<Q", _v8, 0x478, MSTATUS_MIE_BIT)
    struct.pack_into("<Q", _v8, 0x480, 0x78000004)         # mtvec
    struct.pack_into("<Q", _v8, 0x488, PLIC_PRIO_110)
    struct.pack_into("<Q", _v8, 0x490, PLIC_PENDING_110)
    struct.pack_into("<I", _v8, 0x498, 37)                 # MEIE off, max us
    struct.pack_into("<I", _v8, 0x49C, 12)                 # ...last
    struct.pack_into("<I", _v8, 0x4A0, 8012)               # rings by the sweep
    struct.pack_into("<I", _v8, 0x4A4, 88137)              # publishes
    _hv8 = parse_header(bytes(_v8))
    check(_hv8["has_v7"] and _hv8["has_v8"],
          "a v8 header decodes every appended block, v7 included")
    check(_hv8["build_id_str"] == "TCRNG006", "v9 build tag")
    check(_hv8["coal_identity_ok"], "and self-consistent coalescing counters")
    check(_hv8["meie_off_us_max"] == 37,
          "the MEIE-off window is microseconds, as it must be")
    check(not _hv7.get("has_v8"),
          "a v7 header must NOT claim to have a v8 block")

    # ...and the same header with the v8 symptom still present, which is what
    # the next run will look like if the priority hypothesis was the wrong one.
    _v8bad = bytearray(_v8)
    struct.pack_into("<I", _v8bad, 0x45C, 0)               # pending never set
    struct.pack_into("<I", _v8bad, 0x460, 4)               # ...always clear
    struct.pack_into("<I", _v8bad, 0x464, 0)               # no external trap
    _hv8bad = parse_header(bytes(_v8bad))

    # ==================================================================
    # v10 (TCRNG007).  Four things, all pure logic, none of them needing a
    # board: the MEIE critical-section accounting, the unconditional golden
    # probe, the coalescing baseline, and the identity that v9's numbers must
    # FAIL.
    # ==================================================================
    prev_end = HDR_V8_LEN
    for name, off, fmt in HDR_FIELDS_V9:
        check(off >= prev_end, "v9 field %s overlaps the v8 block" % name)
        check(off % struct.calcsize(fmt) == 0, "v9 field %s is misaligned" % name)
        prev_end = max(prev_end, off + struct.calcsize(fmt))
    check(prev_end <= HDR_V9_LEN, "the v9 block must fit below 0x%X" % HDR_V9_LEN)
    _v9names = set(n for n, _, _ in HDR_FIELDS_V9)
    for _older, _label in ((HDR_FIELDS_V8, "v8"), (HDR_FIELDS_V7, "v7"),
                           (HDR_FIELDS_V6, "v6"), (HDR_FIELDS_V5, "v5"),
                           (HDR_FIELDS_V4, "v4")):
        check(not (_v9names & set(n for n, _, _ in _older)),
              "no v9 field may reuse a %s name" % _label)

    # ---- the probe, cell by cell -------------------------------------
    check(probe_cell(0, 0) == 0 and probe_cell(0, 1) == 1
          and probe_cell(4, 0) == 2 and probe_cell(4, 1) == 3,
          "probe cells index as [INTSTS != 0][pending bit]")
    check(probe_cell(0, 1) == 1,
          "pending LATCHED with the counter drained is cell 1 - the state the "
          "Linux side read as 0x00044000 and v9 could not see")
    check(not probe_v9_would_sample(0) and probe_v9_would_sample(4),
          "v9's gate sampled only when INTSTS was nonzero, which is exactly "
          "why cell 1 was unreachable for it")
    # ORDER: the probe must read the pending word BEFORE any drain of the same
    # pass.  Modelled as: drain-then-read on a LEVEL source always reads 0.
    def _probe_order(read_first):
        sts, pend = 4, 1                       # a doorbell is latched
        if not read_first:
            sts, pend = 0, 0                   # our own INTCLR retracted it
        return probe_cell(sts, pend)
    check(_probe_order(True) == 3,
          "sampling BEFORE the drain sees the chain healthy (cell 3)")
    check(_probe_order(False) == 0,
          "sampling AFTER our own drain reads zero on a LEVEL source - which "
          "is why plic_probe_pre_drain() is called from spike_main() ahead of "
          "the TC_CS_POLL_DRAIN section and never from inside it")

    # ---- the age clamp: v9's bug, in one line ------------------------
    check(coal_age_v9(1000, 1000 + 27) >= TCIP_COAL_AGE_MS * 27000,
          "v9's unsigned subtraction of a FUTURE t0 reads as ~2^64 ticks, "
          "i.e. always older than the age bound - the whole of the "
          "rings_age == publishes pathology")
    check(coal_decide(0, 0, 112, coal_age_v9(1000, 1027)) == TCIP_COAL_AGE,
          "...and it therefore fires rule (c) on every single block")
    check(coal_age_clamped(1000, 1027) == 0,
          "v10 clamps a future t0 to age zero")
    check(coal_decide(0, 0, 112, coal_age_clamped(1000, 1027)) == TCIP_COAL_NONE,
          "...so the same publish coalesces instead of ringing")

    # ---- the baseline, simulated over 3 s of the real cadence --------
    _SIM = dict(passes=3000, tick_ticks=27000, block_ticks=270000,
                block_bytes=112, age_ticks=TCIP_COAL_AGE_MS * 27000)
    _sim10 = coal_window_sim(**_SIM)
    _sim9 = coal_window_sim(retire_baseline=False, stale_sweep=True, **_SIM)
    check(_sim9["ipc_db_bulk_sent"] == _sim9["ipc_coal_publishes"],
          "v9's coalescer rings once per BLOCK (%d rings / %d publishes) - "
          "which is what the silicon run measured as rings_age = 65372 == "
          "published" % (_sim9["ipc_db_bulk_sent"], _sim9["ipc_coal_publishes"]))
    check(_sim9["ipc_coal_rings_age"] == _sim9["ipc_coal_publishes"],
          "and every one of those rings is attributed to rule (c)")
    check(_sim10["ipc_db_bulk_sent"] * 6 < _sim10["ipc_coal_publishes"],
          "v10 rings once per WINDOW: %d rings for %d blocks"
          % (_sim10["ipc_db_bulk_sent"], _sim10["ipc_coal_publishes"]))
    _bpw = (1.0 * _sim10["ipc_coal_publishes"] / _sim10["ipc_db_bulk_sent"])
    check(7.0 <= _bpw <= 9.5,
          "%.2f blocks per wake at 10 ms blocks / %d ms age bound (the board "
          "runs ~118 blocks/s, so expect ~9)" % (_bpw, TCIP_COAL_AGE_MS))
    check(abs(1000.0 / TCIP_COAL_AGE_MS - 13.3) < 0.1,
          "which is ~13 consumer wakes per second")

    # ---- the identity, and the vector that FAILS on v9's arithmetic ---
    _id10 = coal_stats(dict(_sim10, has_v9=True))
    check(_id10["coal_identity_ok"],
          "v10: coalesced + rung == published holds on the simulated run")
    # v9's own published numbers, verbatim from the TCRNG006 silicon run.
    _v9run = {"has_v9": True, "ipc_bulk_blocks": 65372,
              "ipc_coal_publishes": 65372, "ipc_db_bulk_sent": 65372,
              "ipc_db_coalesced": 65372, "ipc_coal_rings_tick": 65372,
              "ipc_coal_rings_wake": 0, "ipc_coal_rings_wm": 0,
              "ipc_coal_rings_age": 65372}
    check(not coal_stats(_v9run)["coal_identity_ok"],
          "coal_identity_v9_regression: saved == published == rung is "
          "IMPOSSIBLE when every block rang, and the v10 identity says so "
          "(65372 + 65372 != 65372)")
    check(coal_stats(dict(_v9run, has_v9=False))["coal_identity_ok"],
          "...while v9's own weaker identity happily accepted it - which is "
          "why the counters had to change, not just the coalescer")
    check(abs(coal_stats(_v9run)["coal_blocks_per_wake"] - 1.0) < 0.001,
          "and 1.00 blocks per wake is the symptom that reached the log")

    # ---- a whole synthetic v9 header, end to end ---------------------
    _v9h = (bytearray(_v8) + bytearray(HDR_V9_LEN))[:HDR_V9_LEN]
    struct.pack_into("<I", _v9h, 0x004, 9)
    struct.pack_into("<I", _v9h, 0x108, 9)
    struct.pack_into("<Q", _v9h, 0x0D0, struct.unpack("<Q", b"TCRNG007")[0])
    struct.pack_into("<I", _v9h, 0x364, _sim10["ipc_bulk_blocks"])
    struct.pack_into("<I", _v9h, 0x418, _sim10["ipc_db_coalesced"])
    struct.pack_into("<I", _v9h, 0x41C, _sim10["ipc_db_bulk_sent"])
    struct.pack_into("<I", _v9h, 0x424, _sim10["ipc_coal_rings_wake"])
    struct.pack_into("<I", _v9h, 0x428, _sim10["ipc_coal_rings_wm"])
    struct.pack_into("<I", _v9h, 0x42C, _sim10["ipc_coal_rings_age"])
    struct.pack_into("<I", _v9h, 0x4A0, _sim10["ipc_coal_rings_tick"])
    struct.pack_into("<I", _v9h, 0x4A4, _sim10["ipc_coal_publishes"])
    struct.pack_into("<I", _v9h, 0x498, 6)                 # MEIE off max, us
    struct.pack_into("<I", _v9h, 0x49C, 2)                 # ...last
    struct.pack_into("<I", _v9h, 0x4A8, 2)                 # ...at the r2l site
    struct.pack_into("<I", _v9h, 0x4AC, 41000)             # critical sections
    struct.pack_into("<I", _v9h, 0x4B0, PLIC_BIT_110)      # sticky OR
    struct.pack_into("<I", _v9h, 0x4B4, 0)                 # last INTSTS
    struct.pack_into("<I", _v9h, 0x4B8, 4200)              # cell 0/0
    struct.pack_into("<I", _v9h, 0x4BC, 3)                 # cell 0/1 LATCHED
    struct.pack_into("<I", _v9h, 0x4C0, 0)                 # cell 1/0
    struct.pack_into("<I", _v9h, 0x4C4, 7)                 # cell 1/1
    struct.pack_into("<I", _v9h, 0x4C8, 4210)              # probe passes
    struct.pack_into("<I", _v9h, 0x4CC, 431000000)         # isr first ns
    struct.pack_into("<I", _v9h, 0x4D4, 2950000000)        # isr alive ns
    struct.pack_into("<I", _v9h, 0x4DC, 1)                 # poll yields
    struct.pack_into("<I", _v9h, 0x4E0, 3)                 # unrung blocks
    struct.pack_into("<I", _v9h, 0x4E4, 9)                 # high-water blocks
    _hv9 = parse_header(bytes(_v9h))
    check(_hv9["has_v8"] and _hv9["has_v9"],
          "a v9 header decodes every appended block, v8 included")
    check(_hv9["build_id_str"] == "TCRNG007", "v10 build tag")
    check(not _hv8.get("has_v9"),
          "a v8 header must NOT claim to have a v9 block")
    check(_hv9["meie_off_ok"] and _hv9["meie_off_us_site_name"] == "r2l drain",
          "the worst masked window is microseconds and it NAMES its site")
    check(_hv9["coal_identity_ok"],
          "the synthetic v10 run satisfies coalesced + rung == published")
    check(_hv9["isr_alive"] and _hv9["ipc_isr_first_ns"] == 431000000,
          "ISR ALIVE since t_ns is a timestamp, not a count")

    # ...and the two failure shapes v10 is built to distinguish.
    _v9break = bytearray(_v9h)
    struct.pack_into("<I", _v9break, 0x4B0, 0)             # sticky OR: nothing
    struct.pack_into("<I", _v9break, 0x4BC, 0)             # no latched pending
    struct.pack_into("<I", _v9break, 0x4C0, 900)           # counting, not asserting
    struct.pack_into("<I", _v9break, 0x4C4, 0)
    struct.pack_into("<I", _v9break, 0x464, 0)             # and no trap
    _v9latch = bytearray(_v9h)
    struct.pack_into("<I", _v9latch, 0x4C0, 0)
    struct.pack_into("<I", _v9latch, 0x4C4, 0)
    struct.pack_into("<I", _v9latch, 0x4BC, 4000)          # latched, undelivered
    struct.pack_into("<I", _v9latch, 0x464, 0)             # no trap taken
    struct.pack_into("<I", _v9latch, 0x498, 28908)         # v9's MEIE window
    _hlatch = parse_header(bytes(_v9latch))
    check(not _hlatch["meie_off_ok"],
          "and the 28908 us MEIE window fails its acceptance bar, naming the "
          "reason the trap could not land")

    # ==================================================================
    # v11 (TCRNG008).  A DIAGNOSTIC revision, so the tests are about the
    # ANNOTATION and the VERDICT logic: a wrong verdict here would send the
    # hardware team after the wrong theory, which costs a board run.
    # ==================================================================
    prev_end = HDR_V9_LEN
    _v10_all = ([(nm, off, struct.calcsize(f)) for nm, off, f in HDR_FIELDS_V10] +
                [(nm, off, cnt * struct.calcsize(cd))
                 for nm, off, cnt, cd in HDR_V10_ARRAYS])
    for nm, off, sz in sorted(_v10_all, key=lambda r: r[1]):
        check(off >= prev_end, "v10 field %s overlaps the v9 block or a "
              "sibling (0x%X < 0x%X)" % (nm, off, prev_end))
        prev_end = off + sz
    check(prev_end <= HDR_V10_LEN, "the v10 block must fit below 0x%X" % HDR_V10_LEN)
    for nm, off, fmt in HDR_FIELDS_V10:
        check(off % struct.calcsize(fmt) == 0, "v10 field %s is misaligned" % nm)
    _v10names = set(nm for nm, _, _ in HDR_FIELDS_V10) | \
                set(nm for nm, _, _, _ in HDR_V10_ARRAYS)
    for _older, _label in ((HDR_FIELDS_V9, "v9"), (HDR_FIELDS_V8, "v8"),
                           (HDR_FIELDS_V7, "v7"), (HDR_FIELDS_V6, "v6"),
                           (HDR_FIELDS_V5, "v5"), (HDR_FIELDS_V4, "v4")):
        check(not (_v10names & set(nm for nm, _, _ in _older)),
              "no v10 field may reuse a %s name" % _label)
    check(HDR_V10_LEN == 0x610 and HDR_V9_LEN == 0x4E8,
          "the v10 block is appended at 0x4E8 and ends at 0x610")

    # ---- bit -> source arithmetic, against the numbers from the v10 run ----
    check(pending_bits([0, 0, 0, 0x82040000, 0, 0, 0, 0]) == [114, 121, 127],
          "0x82040000 in word 3 is sources 114 / 121 / 127 - exactly what the "
          "v10 silicon run reported, and NOT 110")
    check(110 not in pending_bits([0, 0, 0, 0x82040000, 0, 0, 0, 0]),
          "...and bit 14, source 110, is absent, which is the whole problem")
    check(pending_bits([0, 0, 0, 1 << 14, 0, 0, 0, 0]) == [110],
          "bit 14 of word 3 is source 110")
    check(pending_bits([1 << 0] + [0] * 7) == [0] and
          pending_bits([0] * 7 + [1 << 31]) == [255],
          "the array spans sources 0..255")

    # ---- the annotation table -----------------------------------------
    check(src_label(110).startswith("mailbox dev1 M2R"), "110 is ours")
    check(src_label(111).startswith("mailbox dev2 M2R"), "111 is linux's")
    check("ambient" in src_label(114) and "ambient" in src_label(144),
          "114 (little-core sticky OR) and 144 (linux side) are both ambient")
    check(src_label(101).startswith("spike-era"), "101 is the DW timer")
    check(src_label(27).startswith("spike-era"), "26..31 are the spike probe")
    check("UNKNOWN" in src_label(200), "an unnamed source says so")

    # ---- the ambient subtraction --------------------------------------
    _gated = [0, 0, 0, 0x82040000 | (1 << 9), 0, 0, 0, 0]   # + source 105
    _base = [0, 0, 0, 0x82040000, 0, 0, 0, 0]
    check(pending_novel(_gated, _base) == [105],
          "a bit present in the gated capture and absent from the ambient "
          "baseline is the theory-B candidate, and nothing else is")
    check(pending_novel(_base, _base) == [],
          "an entirely ambient capture yields no candidate")
    check(pending_novel(_base, [0] * 8) == [114, 121, 127],
          "with an EMPTY baseline every gated bit is a candidate - which is "
          "why the baseline is sampled unconditionally at 1 Hz")
    _m = dict((r["src"], r) for r in pending_map(_gated, _base))
    check(_m[114]["gated"] and _m[114]["base"] and not _m[114]["novel"],
          "114 is in both captures")
    check(_m[105]["novel"] and _m[105]["name"].startswith("UNKNOWN"),
          "105 is novel AND unnamed - the loudest possible result")

    # ---- the dual-base verdict ----------------------------------------
    _dual_ok = {"plic_csr_base_trapped": 0, "plic_csr_base_raw": PLIC_BASE_ADDR,
                "plic_dual_samples": 4000, "plic_dual_mismatch": 0}
    check("THEORY A CONFIRMED" in
          dual_base_verdict(dict(_dual_ok, plic_dual_mismatch=7))[1],
          "...and the text says so in the words the hardware team asked for")

    # ---- the claim ring ------------------------------------------------
    _ring = {"plic_win_ring": [110, 110, 121, 0] + [0] * 12,
             "plic_win_ring_n": 3}
    _lines = claim_ring_decode(_ring)
    check(len(_lines) == 3, "only the slots actually written are decoded")
    check("OURS" in _lines[0], "110 is annotated as ours")
    check("NEW SOURCE FOUND: 121" in _lines[2],
          "a claimed id outside 109..112 is called out by number")
    check(claim_ring_decode({"plic_win_ring": [0] * 16,
                            "plic_win_ring_n": 0}) == [],
          "an empty ring decodes to nothing, not to a spurious source 0")

    # ---- the three theories, one vector each ---------------------------
    _base_hdr = {"has_v10": True, "plic_ext_trap_count": 0, "ipc_db_rx_isr": 0,
                 "plic_pending_or": _base, "plic_pending_base_or": _base,
                 "plic_win_new_src": 0, "plic_dual_mismatch": 0,
                 "plic_win_state": 2, "plic_win_dur_us": 500000,
                 "plic_win_claims": 0, "plic_win_traps": 0}

    # ---- a whole synthetic v10 header, end to end ----------------------
    _v10h = (bytearray(_v9h) + bytearray(HDR_V10_LEN))[:HDR_V10_LEN]
    struct.pack_into("<I", _v10h, 0x004, 10)
    struct.pack_into("<I", _v10h, 0x108, 10)
    struct.pack_into("<Q", _v10h, 0x0D0, struct.unpack("<Q", b"TCRNG008")[0])
    struct.pack_into("<I", _v10h, 0x4E8, 0x82040000)       # last pair, csr
    struct.pack_into("<I", _v10h, 0x4EC, 0x82040000)       # ... and literal
    struct.pack_into("<I", _v10h, 0x4F0, 3990)             # dual pairs
    struct.pack_into("<I", _v10h, 0x4F4, 0)                # ... 0 mismatches
    struct.pack_into("<I", _v10h, 0x4F8, 0x82040000)
    struct.pack_into("<I", _v10h, 0x4FC, 0x82040000)
    struct.pack_into("<Q", _v10h, 0x500, PLIC_BASE_ADDR)   # CSR 0xfc1
    struct.pack_into("<I", _v10h, 0x51C, 0x82040000 | (1 << 9))  # gated word 3
    struct.pack_into("<I", _v10h, 0x53C, 0x82040000)       # ambient word 3
    struct.pack_into("<I", _v10h, 0x550, 3990)
    struct.pack_into("<I", _v10h, 0x554, 30)
    struct.pack_into("<I", _v10h, 0x558, 2)                # window closed
    struct.pack_into("<I", _v10h, 0x55C, 5000000000 & 0xFFFFFFFF)
    struct.pack_into("<I", _v10h, 0x560, 5000000000 >> 32)
    struct.pack_into("<I", _v10h, 0x564, 500123)           # duration us
    struct.pack_into("<I", _v10h, 0x568, 2)                # claims
    struct.pack_into("<I", _v10h, 0x56C, 2)                # traps
    struct.pack_into("<I", _v10h, 0x570, 105)              # claim ring[0]
    struct.pack_into("<I", _v10h, 0x574, 121)              # claim ring[1]
    struct.pack_into("<I", _v10h, 0x5B0, 2)                # ring_n
    struct.pack_into("<I", _v10h, 0x5B4, 240)              # priorities raised
    struct.pack_into("<I", _v10h, 0x5B8, 240)              # ... restored
    struct.pack_into("<I", _v10h, 0x5BC, 15)               # left alone
    for _i in range(TC_PLIC_PEND_WORDS):                   # enable journal
        struct.pack_into("<I", _v10h, 0x5C0 + 4 * _i, 0x00005000)
        struct.pack_into("<I", _v10h, 0x5E0 + 4 * _i, 0x00005000)
    struct.pack_into("<I", _v10h, 0x600, 1)                # restore ok
    struct.pack_into("<I", _v10h, 0x604, 1)                # foreign masked
    struct.pack_into("<I", _v10h, 0x608, 105)              # NEW SOURCE
    struct.pack_into("<I", _v10h, 0x60C, 5100)             # stalled passes
    # A v11 run that still has the fault: the ISR never fired, so the v9
    # vector's healthy trap/ISR counters must be cleared or the verdict is
    # correctly - and uselessly - "works".
    struct.pack_into("<I", _v10h, 0x408, 0)                # ipc_db_rx_isr
    struct.pack_into("<I", _v10h, 0x464, 0)                # plic_ext_trap_count
    _hv10 = parse_header(bytes(_v10h))
    check(_hv10["has_v9"] and _hv10["has_v10"],
          "a v10 header decodes every appended block, v9 included")
    check(not _hv9.get("has_v10"),
          "a v9 header must NOT claim to have a v10 block")
    check(_hv10["build_id_str"] == "TCRNG008", "v11 build tag")
    check(_hv10["plic_pending_srcs"] == [105, 114, 121, 127],
          "the gated capture decodes to 105 / 114 / 121 / 127")
    check(_hv10["plic_pending_novel"] == [105],
          "and 105 is the one that never appears in the ambient baseline")
    check("NEW SOURCE FOUND: 105" in _hv10["plic_claim_ring"][0],
          "the claim ring calls it out too")
    check(_hv10["plic_win_restore_ok"],
          "240 priorities raised, 240 restored, enable array identical")
    check(_hv10["plic_win_start_ns"] == 5000000000,
          "the window opened at t+5 s, as briefed")
    check(isinstance(_hv10["plic_chain"], list) and len(_hv10["plic_chain"]) >= 5,
          "the v9 chain verdicts still evaluate on a v10 header")

    # the theory-A shape: identical everywhere EXCEPT a dual-base mismatch
    _v10a = bytearray(_v10h)
    struct.pack_into("<I", _v10a, 0x4F4, 11)               # mismatches
    struct.pack_into("<I", _v10a, 0x51C, 0x82040000)       # no novel bit
    struct.pack_into("<I", _v10a, 0x570, 0)                # empty claim ring
    struct.pack_into("<I", _v10a, 0x574, 0)
    struct.pack_into("<I", _v10a, 0x5B0, 0)
    struct.pack_into("<I", _v10a, 0x568, 0)
    struct.pack_into("<I", _v10a, 0x608, 0)
    _ha = parse_header(bytes(_v10a))

    # the theory-C shape: everything clean, everything empty
    _v10c = bytearray(_v10a)
    struct.pack_into("<I", _v10c, 0x4F4, 0)
    _hc = parse_header(bytes(_v10c))
    check(_hc["plic_win_restore_ok"] and _hc["plic_win_en_restore_ok"],
          "...and it put the PLIC back exactly as it found it")

    check(TC_VERSION == 11, "this tool speaks payload version 11 (tag TCRNG009)")

    # ---- v12 (TCRNG009): the closure build ----------------------------------
    #
    # The payload no longer touches ANY PLIC register (IPC_SPEC amendment 22:
    # mailbox M2R interrupt outputs route to the big-core PLIC plane only, so
    # the little core cannot receive a mailbox interrupt on this silicon).
    # The chain-verdict and theory-verdict vectors of v9..v11 are RETIRED with
    # the question they were asking; the functions stay so that a v1..v10
    # header captured before the verdict still renders.
    #
    # The bar that replaces them: the PEER-VISIBLE register contract - every
    # TCIP_* address this tool and the payload agree on - must contain no PLIC
    # address at all.  A TCIP_* constant landing in the PLIC aperture means
    # somebody is re-litigating a settled question.
    _tcip_addrs = {_n: _v for _n, _v in sorted(globals().items())
                   if _n.startswith("TCIP_") and isinstance(_v, int)}
    check(len(_tcip_addrs) >= 12,
          "the TCIP_* register contract is present (%d constants)"
          % len(_tcip_addrs))
    _plic_leak = ["%s=0x%X" % (_n, _v) for _n, _v in _tcip_addrs.items()
                  if 0x0F00000000 <= _v <= 0x0F03FFFFFF]
    check(not _plic_leak,
          "no TCIP_* constant is a PLIC address (%d checked)%s"
          % (len(_tcip_addrs),
             "" if not _plic_leak else " -- LEAKED: " + ", ".join(_plic_leak)))
    check(all(0x91104000 <= _v <= 0x91104FFF
              for _n, _v in _tcip_addrs.items()
              if re.match(r"TCIP_Dd_", _n)),
          "every TCIP_D<n>_* address is still in the mailbox page 0x91104xxx")
    check(TCIP_MAP_REV == 15,
          "v12 keeps map rev 15: nothing peer-visible moved, so no peer rebuild")
    check(TCIP_D2_M2R_INTSET == 0x91104054,
          "the outbound doorbell is untouched by the closure build")


    if fails:
        for f in fails:
            print("FAIL: %s" % f)
        print("selftest: %d failure(s)" % len(fails))
        return 1
    print("selftest: OK (%d checks)" % nchecks[0])
    return 0


# --------------------------------------------------------------------------

COMMANDS = {
    "status": cmd_status,
    "log": cmd_log,
    "load": cmd_load,
    "start": cmd_start,
    "park": cmd_park,
    "stop": cmd_stop,
    "restart": cmd_restart,
    "reload": cmd_reload,
    "ding": cmd_ding,
    "regs": cmd_regs,
    "ipc": cmd_ipc,
    "ipc-hello": cmd_ipc_hello,
    "ipc-ding": cmd_ipc_ding,
    "ipc-nop": cmd_ipc_nop,
    "selftest": cmd_selftest,
}


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help", "help"):
        sys.stdout.write(__doc__)
        return 0
    cmd = argv[1]
    if cmd not in COMMANDS:
        die("unknown command %r (try --help)" % cmd)
    if cmd != "selftest" and os.geteuid() != 0:
        die("must run as root (/dev/mem)")
    return COMMANDS[cmd](argv[2:]) or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
