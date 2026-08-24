# K230 little-core spike - freestanding rv64imac M-mode build.
#
# Toolchain: Ubuntu's gcc-riscv64-linux-gnu (13.x).  We never link libc or
# libgcc, so the fact that it is a *-linux-gnu triple is irrelevant; -nostdlib
# plus our own memset/memcpy/udiv64 covers everything.
#
#   make            -> BOTH payloads: spike.{elf,bin,dis,map} (v3, TCSPK003)
#                       and tc_ring.{elf,bin,dis,map} (v12, TCRNG009)
#   make spike       -> the v3 diagnosis spike only
#   make tc_ring     -> the v12 TC-IPC payload only
#   make CROSS=riscv64-unknown-elf-   to use a bare-metal toolchain instead
#
# Both link the same start.S and link.ld and load at 0x78000000; they are
# alternative payloads, never linked together.

CROSS ?= riscv64-linux-gnu-
CC     = $(CROSS)gcc
OBJCOPY= $(CROSS)objcopy
OBJDUMP= $(CROSS)objdump
SIZE   = $(CROSS)size

ARCH   = -march=rv64imac_zicsr_zifencei -mabi=lp64 -mcmodel=medany -mno-relax

CFLAGS = $(ARCH) -O2 -g -std=gnu11 \
         -ffreestanding -fno-builtin -fno-pic -fno-common \
         -fno-stack-protector -fno-strict-aliasing \
         -fno-asynchronous-unwind-tables -fno-unwind-tables \
         -Wall -Wextra -Werror

ASFLAGS = $(ARCH) -g

LDFLAGS = $(ARCH) -nostdlib -nostartfiles -static \
          -Wl,-T,link.ld -Wl,--build-id=none \
          -Wl,--no-warn-rwx-segments -Wl,--gc-sections

all: spike tc_ring

spike:   spike.bin spike.dis
tc_ring: tc_ring.bin tc_ring.dis

start.o: start.S
	$(CC) $(ASFLAGS) -c -o $@ $<

spike.o: spike.c tc_shared.h
	$(CC) $(CFLAGS) -c -o $@ $<

payload_ring.o: payload_ring.c tc_shared.h tc_ipc.h
	$(CC) $(CFLAGS) -c -o $@ $<

spike.elf: start.o spike.o link.ld
	$(CC) $(LDFLAGS) -Wl,-Map,spike.map -o $@ start.o spike.o
	$(SIZE) $@

tc_ring.elf: start.o payload_ring.o link.ld
	$(CC) $(LDFLAGS) -Wl,-Map,tc_ring.map -o $@ start.o payload_ring.o
	$(SIZE) $@

%.bin: %.elf
	$(OBJCOPY) -O binary --gap-fill 0 $< $@

%.dis: %.elf
	$(OBJDUMP) -d -S $< > $@

# MMIO audit.  Absolute addresses above 2 GiB are built with lui+slli on RV64,
# so grepping for "0x91104004" finds nothing useful; the honest audit is the
# SET of lui immediates, diffed against the payload that was already audited by
# hand on silicon (spike/v3).  Anything in the "NEW" list must be a constant or
# an address you can name.  The expected new addresses are the IPC window pages
# 0x7f000/0x7f001/0x7f010/0x7f020/0x7f040 and nothing else; the ring payload
# must also DROP 0x911 (the CMU / reset / DW-timer page), which it no longer
# touches.
#
# The lui-set audit is DELIBERATELY COARSE and does not resolve the mailbox
# page: on RV64 0x91104000 is built as lui+slli, so the register-level delta in
# README sections 10.2 and 10.11.3 (which resolve lui/addi/slli and list every
# load and store in 0x91104000..0x91104FFF) are the audit that matters for the
# doorbell moves.  Keep both.  v7's expected store set in that page is exactly
# three addresses: 0x91104028 (INTEN x2), 0x91104030 (ack) and 0x91104054
# (the doorbell, a bare `sw zero`); nothing in device 0 is written at all.
#
# v8 (TCRNG005) changes NOTHING in this page and that is its acceptance bar:
# both v8 fixes (ISR-owned inbound doorbell, L2R_BULK doorbell coalescing) are
# pure control flow, so the store/load set in 0x91104xxx must be exactly the set
# v7 had.  Any delta means something changed by accident.  See README 10.12.
#
# v9 (TCRNG006) INHERITS that bar unchanged - the mailbox page is byte for byte
# the same set again - and adds a SECOND one for the PLIC page, because item (a)
# is instrumentation and instrumentation is exactly where an accidental store
# hides.  The only permitted new MMIO in v9 is:
#
#   0xF0000100C   read  - the PLIC pending word holding bit 110 (no write path)
#   0xF00200000   read  - context-0 threshold (written only if found nonzero)
#   0xF000001B8   read  - the read-back of source 110's priority (the store to
#                         this word is v8's, not new)
#
# All four addresses are pinned by _Static_assert at the bottom of
# payload_ring.c and re-derived in little_core.py selftest.  README 10.13.3 has
# the resolved before/after tables for both pages.
#
# v10 (TCRNG007) INHERITS BOTH BARS AND ADDS NOTHING.  It touches exactly the
# words v9 touched - the mailbox store/load set and the same five PLIC
# addresses - because every v10 fix is control flow or arithmetic: the MEIE
# blanket mask is gone, the golden probe stopped gating on INTSTS, the BULK age
# sweep got its own clock and retires its window, and ipc_db_coalesced became a
# derived quantity.  README 10.14.7 has the resolved v9-vs-v10 diff (identical,
# including the lui immediate set) and 10.14.3 explains the CS marker audit:
# every masked window is bracketed by li zero,1365 (55500013) and li zero,682
# (2aa00013), six of each, and the regions between them must contain no block
# build, no ring memcpy and no logging.
#
# v11 (TCRNG008) was a DIAGNOSTIC build and its expected new MMIO was all PLIC.
# See git history for the v11 note; it is superseded in full by v12.
#
# v12 (TCRNG009) IS THE CLOSURE BUILD AND ITS AUDIT BAR IS SUBTRACTIVE.
#
# The v11 run settled the question every revision since v4 was really asking:
# mailbox M2R interrupt outputs route to the BIG-CORE PLIC plane only, so the
# little core cannot receive a mailbox interrupt on this silicon (IPC_SPEC
# amendment 22, README 10.16, RESEARCH.md "RESOLVED (2026-08-24)").  Inbound is
# now poll-as-transport, and v12 removes the inbound ISR, plic_init(), every
# PLIC probe and window, the CSR-0xfc1 read and all six MEIE critical sections.
#
# THE BAR: the payload must touch NO PLIC REGISTER AT ALL.  Resolved-address
# audit of tc_ring.dis must show ZERO accesses in 0x0F0000xxx (priority /
# pending / enable) and ZERO in 0x0F0200xxx (threshold / claim).  v11 resolved
# to 28 distinct PLIC addresses; v12 resolves to none.  The only 0x0F04xxxxx
# accesses left are CLINT mtime 0x0F0400BFF8/BFFC (and mtimecmp, whose base is
# computed from mhartid and so does not resolve to a literal, unchanged since
# v3).
#
# NOTE ON THE `audit` TARGET BELOW: the lui-immediate diff is DELIBERATELY
# COARSE and is NOT sufficient for this bar.  PLIC and CLINT share lui
# immediates on RV64 medany, so v11 and v12 have IDENTICAL lui sets even though
# one touches 28 PLIC words and the other touches none.  The honest audit is a
# resolved-address walk (track lui/addi/slli/li per register, then resolve every
# load/store base) - README 10.16.3 records the result.  Keep both; the lui diff
# is still the cheap canary for a whole new peripheral page appearing.
#
# THE 0x91104xxx BAR IS UNCHANGED AND IS THE PEER CONTRACT.  Stores: 0x91104028
# (INTEN x2), 0x91104030 (ack), 0x91104054 (the outbound doorbell, `sw zero`).
# Loads: 0x91104034, 0x91104038, 0x91104048, 0x9110400C, 0x91104020, 0x91104060.
# Nothing in device 0 or device 2 is written except that single INTSET.  The
# static MULTIPLICITY of some of those moves between revisions - it is the count
# of times GCC inlined the enclosing block, and v12 restructured the main loop -
# so the bar is the SET of addresses, not the per-address count.  In v12
# 0x91104034 is loop-hoisted into a register by GCC and therefore no longer
# resolves to a literal at all; the address is pinned by _Static_assert in
# payload_ring.c instead (TCIP_D1_M2R_INTSTS == 0x91104034).
audit: tc_ring.dis spike.dis
	@for f in spike tc_ring; do 	    grep -oE "lui[ 	]+[a-z0-9]+,0x[0-9a-f]+" $$f.dis 	      | grep -oE "0x[0-9a-f]+" | sort -u > .$$f.lui; done
	@echo "=== lui immediates only in tc_ring (v4 NEW) ==="; 	  comm -13 .spike.lui .tc_ring.lui
	@echo "=== only in spike (dropped by v4) ==="; 	  comm -23 .spike.lui .tc_ring.lui
	@rm -f .spike.lui .tc_ring.lui

clean:
	rm -f .spike.lui .tc_ring.lui *.o spike.elf spike.bin spike.dis spike.map \
	      tc_ring.elf tc_ring.bin tc_ring.dis tc_ring.map

.PHONY: all clean spike tc_ring audit
