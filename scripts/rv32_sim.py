#!/usr/bin/env python3
"""rv32_sim -- a pure-Python RV32I instruction-set simulator.

Byte-exact verification harness for compiler-free synthesized firmware: you hand
it a raw image (the bytes you are about to flash), a memory map and a couple of
MMIO callbacks, and it tells you exactly what the silicon would do -- register by
register, byte by byte -- without a toolchain, a board or a serial cable.

Design notes / semantic decisions (see module docstring of the self-test too):

  * Base ISA: RV32I plus the Zicsr subset needed to read the cycle counter.
    No M/A/F/D/C.  Compressed (16-bit) instructions are rejected as faults, so a
    stray C-extension word cannot silently decode as garbage.
  * ``self.cycles`` counts *retired* instructions and is incremented before the
    instruction body runs, so an instruction observes a counter that includes
    itself (the first instruction of an image reads cycle == 1).
  * CSR cycle/cycleh report ``self.cycles + self.cycle_offset``.  ``cycle_offset``
    is a plain 64-bit Python int the harness may bump between ``run()`` calls to
    simulate elapsed wall time (firmware timing loops then behave as they would
    on real silicon without us having to model the true IPC).
  * CSR writes are ignored and the counters are read-only; CSRRW/S/C therefore
    have no side effects beyond the rd write-back.  rd == x0 suppresses the read
    (moot here, but keeps the model honest).
  * Misaligned loads/stores are ALLOWED and assembled byte-wise little-endian --
    ESP32 SRAM tolerates them -- but every misaligned access bumps
    ``sim.stats['misaligned']`` so you can see whether firmware relies on it.
    A misaligned *instruction fetch* is NOT allowed: without the C extension
    the hardware traps, so we raise SimFault rather than quietly decoding a
    word that no core would ever execute.
  * Any access outside the declared RAM regions goes to the ``mmio_read`` /
    ``mmio_write`` callbacks with the natural access size (1/2/4).  With no
    callbacks installed, such an access raises SimFault (pc, addr).
  * ECALL/EBREAK raise SimExit(code=a0); pc is left pointing *past* the
    instruction so a subsequent ``run()`` resumes after it.  FENCE/FENCE.I are
    nops.

Public API:  ``from rv32_sim import Sim, UartSim, SimFault, SimExit``

Python 3.8+, standard library only.
"""

import collections
import sys
import time

__all__ = ['Sim', 'UartSim', 'SimFault', 'SimExit']

MASK32 = 0xFFFFFFFF
SIGN32 = 0x80000000


class SimFault(Exception):
    """A condition the hardware would trap on (or that we refuse to guess at)."""

    def __init__(self, msg, pc=None, addr=None, word=None):
        self.msg = msg
        self.pc = pc
        self.addr = addr
        self.word = word
        parts = [msg]
        if pc is not None:
            parts.append('pc=0x%08x' % (pc & MASK32))
        if addr is not None:
            parts.append('addr=0x%08x' % (addr & MASK32))
        if word is not None:
            parts.append('word=0x%08x' % (word & MASK32))
        super(SimFault, self).__init__(' '.join(parts))


class SimExit(Exception):
    """ECALL / EBREAK executed.  ``code`` is the value of a0 (x10)."""

    def __init__(self, code, pc=None, ebreak=False):
        self.code = code
        self.pc = pc
        self.ebreak = ebreak
        super(SimExit, self).__init__(
            '%s pc=0x%08x code=%d' % ('EBREAK' if ebreak else 'ECALL',
                                      (pc or 0) & MASK32, code))


class UartSim(object):
    """Layout-agnostic polled-UART model.

    Deliberately knows nothing about registers: the real ESP32 layout (which
    bits of which status word mean "rx bytes available", where the FIFO window
    lives) is chip-specific and is injected by the harness inside its own
    ``mmio_read``/``mmio_write`` callbacks.  This object is only the endpoint:
    a queue of bytes coming in and a log of bytes going out.
    """

    def __init__(self, rx=b'', name='uart'):
        self.name = name
        self.rx = collections.deque(rx)
        self.tx = bytearray()

    # -- inbound (host -> firmware) -------------------------------------
    def feed(self, data):
        """Queue bytes for the firmware to read."""
        self.rx.extend(data)

    def rx_count(self):
        return len(self.rx)

    def read_rx(self):
        """Pop one pending inbound byte (0 when the FIFO is empty)."""
        if self.rx:
            return self.rx.popleft() & 0xFF
        return 0

    # -- outbound (firmware -> host) ------------------------------------
    def write_tx(self, b):
        self.tx.append(b & 0xFF)

    def take_tx(self):
        """Drain and return everything transmitted so far."""
        out = bytes(self.tx)
        del self.tx[:]
        return out

    def __repr__(self):
        return '<UartSim %s rx=%d tx=%d>' % (self.name, len(self.rx), len(self.tx))


class Sim(object):
    """RV32I core + flat memory model."""

    def __init__(self, image, org, entry=None, ram=(), mmio_read=None,
                 mmio_write=None, trace=False):
        if isinstance(image, (bytes, bytearray, memoryview)):
            image = bytes(image)
        else:
            raise TypeError('image must be bytes-like')

        self.org = org & MASK32
        self.entry = self.org if entry is None else (entry & MASK32)
        self.pc = self.entry
        self.regs = [0] * 32
        self.cycles = 0
        self.cycle_offset = 0
        self.mmio_read = mmio_read
        self.mmio_write = mmio_write
        self.trace = trace
        self.stats = {'misaligned': 0, 'mmio_reads': 0, 'mmio_writes': 0}

        # regions: list of [base, end, bytearray, writable]
        regions = []
        for base, size in ram:
            base &= MASK32
            regions.append([base, base + size, bytearray(size), True])
        regions.sort(key=lambda r: r[0])
        for a, b in zip(regions, regions[1:]):
            if a[1] > b[0]:
                raise ValueError('overlapping RAM regions at 0x%08x / 0x%08x'
                                 % (a[0], b[0]))

        host = None
        for r in regions:
            if r[0] <= self.org < r[1]:
                host = r
                break
        if host is not None:
            if self.org + len(image) > host[1]:
                raise ValueError('image (%d bytes at 0x%08x) overruns RAM region '
                                 '0x%08x-0x%08x'
                                 % (len(image), self.org, host[0], host[1]))
            off = self.org - host[0]
            host[2][off:off + len(image)] = image
        elif image:
            # Image lives outside declared RAM: model it as a read-only ROM
            # window (writes to it fault -- that is the point of the check).
            rom = [self.org, self.org + len(image), bytearray(image), False]
            for r in regions:
                if not (rom[1] <= r[0] or r[1] <= rom[0]):
                    raise ValueError('image window overlaps RAM region')
            regions.append(rom)

        # Hot region first: the one holding the entry point (instruction fetch
        # dominates the inner loop and the single-region case is the norm).
        for i, r in enumerate(regions):
            if r[0] <= self.entry < r[1]:
                regions.insert(0, regions.pop(i))
                break
        self._regions = [tuple(r) for r in regions]

        # Word-granular view of the hot region: instruction fetch and LW/SW go
        # through it, which is ~3x faster than assembling four bytes in Python.
        # Only valid on a little-endian host with a 4-aligned region base; when
        # it cannot be built every access simply falls back to the (correct but
        # slower) generic path.
        self._mv0 = None
        self._s0w = -1
        if self._regions and sys.byteorder == 'little':
            b, e, mem, w = self._regions[0]
            if (b & 3) == 0:
                size = e - b
                self._mv0 = memoryview(mem)[:size & ~3].cast('I')
                self._s0w = size - 3

    # ------------------------------------------------------------------
    # memory plumbing (slow paths; the hot paths are inlined in _loop)
    # ------------------------------------------------------------------
    def _region_of(self, addr, n=1):
        for base, end, mem, w in self._regions:
            if base <= addr and addr + n <= end:
                return base, end, mem, w
        return None

    def _overlaps_ram(self, addr, n):
        for base, end, mem, w in self._regions:
            if addr < end and base < addr + n:
                return True
        return False

    def _read_byte(self, addr, pc=None):
        for base, end, mem, w in self._regions:
            if base <= addr < end:
                return mem[addr - base]
        if self.mmio_read is None:
            raise SimFault('unmapped read', pc=pc, addr=addr)
        self.stats['mmio_reads'] += 1
        return self.mmio_read(addr, 1) & 0xFF

    def _write_byte(self, addr, val, pc=None):
        for base, end, mem, w in self._regions:
            if base <= addr < end:
                if not w:
                    raise SimFault('write to read-only memory', pc=pc, addr=addr)
                mem[addr - base] = val & 0xFF
                return
        if self.mmio_write is None:
            raise SimFault('unmapped write', pc=pc, addr=addr)
        self.stats['mmio_writes'] += 1
        self.mmio_write(addr, 1, val & 0xFF)

    def _load_slow(self, addr, n, pc):
        r = self._region_of(addr, n)
        if r is not None:
            base, end, mem, w = r
            o = addr - base
            if n == 1:
                return mem[o]
            if n == 2:
                return mem[o] | (mem[o + 1] << 8)
            return mem[o] | (mem[o + 1] << 8) | (mem[o + 2] << 16) | (mem[o + 3] << 24)
        if self._overlaps_ram(addr, n):
            # straddles a region boundary: assemble byte-wise, little-endian
            v = 0
            for i in range(n):
                v |= self._read_byte((addr + i) & MASK32, pc) << (8 * i)
            return v
        if self.mmio_read is None:
            raise SimFault('unmapped read', pc=pc, addr=addr)
        self.stats['mmio_reads'] += 1
        v = self.mmio_read(addr, n)
        if v is None:
            v = 0
        return v & ((1 << (8 * n)) - 1)

    def _store_slow(self, addr, n, val, pc):
        r = self._region_of(addr, n)
        if r is not None:
            base, end, mem, w = r
            if not w:
                raise SimFault('write to read-only memory', pc=pc, addr=addr)
            o = addr - base
            mem[o] = val & 0xFF
            if n > 1:
                mem[o + 1] = (val >> 8) & 0xFF
            if n == 4:
                mem[o + 2] = (val >> 16) & 0xFF
                mem[o + 3] = (val >> 24) & 0xFF
            return
        if self._overlaps_ram(addr, n):
            for i in range(n):
                self._write_byte((addr + i) & MASK32, (val >> (8 * i)) & 0xFF, pc)
            return
        if self.mmio_write is None:
            raise SimFault('unmapped write', pc=pc, addr=addr)
        self.stats['mmio_writes'] += 1
        self.mmio_write(addr, n, val & ((1 << (8 * n)) - 1))

    # ------------------------------------------------------------------
    # public memory helpers (route exactly like the CPU would)
    # ------------------------------------------------------------------
    def read_mem(self, addr, n):
        addr &= MASK32
        r = self._region_of(addr, n)
        if r is not None:
            base, end, mem, w = r
            return bytes(mem[addr - base:addr - base + n])
        return bytes(bytearray(self._read_byte((addr + i) & MASK32, self.pc)
                               for i in range(n)))

    def write_mem(self, addr, data):
        addr &= MASK32
        data = bytes(data)
        n = len(data)
        r = self._region_of(addr, n)
        if r is not None:
            base, end, mem, w = r
            if not w:
                raise SimFault('write to read-only memory', pc=self.pc, addr=addr)
            mem[addr - base:addr - base + n] = data
            return
        for i, b in enumerate(data):
            self._write_byte((addr + i) & MASK32, b, self.pc)

    # ------------------------------------------------------------------
    # execution
    # ------------------------------------------------------------------
    def step(self):
        """Execute exactly one instruction."""
        return self._loop(1, None, None)

    def run(self, max_steps=None, until_pc=None, until=None):
        """Run until a stop condition.

        max_steps -- retire at most this many instructions
        until_pc  -- stop once pc equals this address (checked after each instr)
        until     -- callable(sim) -> bool, polled every 64 instructions

        Returns the number of instructions retired.  SimExit / SimFault
        propagate to the caller with sim.pc / sim.cycles already synced.
        """
        return self._loop(max_steps, until_pc, until)

    def _loop(self, max_steps, until_pc, until):
        regs = self.regs
        pc = self.pc
        cycles = self.cycles
        trace = self.trace
        stats = self.stats

        regions = self._regions
        if regions:
            b0, e0, m0, w0 = regions[0]
        else:
            b0 = e0 = 0
            m0 = None
            w0 = False
        mv0 = self._mv0         # word view of region 0 (may be None)
        s0w = self._s0w         # offset limit for a whole word (-1 = no view)
        s0 = e0 - b0            # region 0 size in bytes
        s0h = s0 - 1            # offset limit for a halfword
        if not w0:              # read-only region: never take the store fast path
            s0w_st = -1
            s0h_st = -1
            s0_st = -1
        else:
            s0w_st = s0w
            s0h_st = s0h
            s0_st = s0

        # -1 sentinels: pc and steps can never equal them, so the stop checks
        # collapse to two integer comparisons in the hot loop.
        limit = -1 if max_steps is None else max_steps
        stop_pc = -1 if until_pc is None else (until_pc & MASK32)
        steps = 0

        try:
            while True:
                # ---- fetch ------------------------------------------------
                o = pc - b0
                if 0 <= o < s0w and not o & 3:
                    word = mv0[o >> 2]
                else:
                    if pc & 3:
                        raise SimFault('misaligned instruction fetch', pc=pc,
                                       addr=pc)
                    word = self._load_slow(pc, 4, pc)
                cycles += 1
                if trace:
                    self._trace(pc, word, regs)
                npc = (pc + 4) & MASK32
                opcode = word & 0x7F

                # ---- OP-IMM ----------------------------------------------
                if opcode == 0x13:
                    f3 = (word >> 12) & 7
                    a = regs[(word >> 15) & 0x1F]
                    imm = word >> 20                       # 0..4095
                    if f3 == 0:                            # ADDI
                        v = (a + (imm - 4096 if imm >= 2048 else imm)) & MASK32
                    elif f3 == 1:                          # SLLI
                        if word & 0xFE000000:
                            raise SimFault('bad SLLI encoding', pc=pc, word=word)
                        v = (a << (imm & 31)) & MASK32
                    elif f3 == 5:                          # SRLI / SRAI
                        f7 = word & 0xFE000000
                        sh = imm & 31
                        if f7 == 0:
                            v = a >> sh
                        elif f7 == 0x40000000:
                            v = ((a - 0x100000000) >> sh) & MASK32 if a >= SIGN32 else (a >> sh)
                        else:
                            raise SimFault('bad shift-immediate encoding', pc=pc, word=word)
                    elif f3 == 2:                          # SLTI (signed)
                        si = imm - 4096 if imm >= 2048 else imm
                        sa = a - 0x100000000 if a >= SIGN32 else a
                        v = 1 if sa < si else 0
                    elif f3 == 3:                          # SLTIU (unsigned vs sext imm)
                        ui = (imm - 4096) & MASK32 if imm >= 2048 else imm
                        v = 1 if a < ui else 0
                    elif f3 == 4:                          # XORI
                        v = (a ^ (imm - 4096 if imm >= 2048 else imm)) & MASK32
                    elif f3 == 6:                          # ORI
                        v = (a | (imm - 4096 if imm >= 2048 else imm)) & MASK32
                    else:                                  # ANDI
                        v = (a & (imm - 4096 if imm >= 2048 else imm)) & MASK32
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = v

                # ---- OP ---------------------------------------------------
                elif opcode == 0x33:
                    f3 = (word >> 12) & 7
                    f7 = word >> 25
                    a = regs[(word >> 15) & 0x1F]
                    b = regs[(word >> 20) & 0x1F]
                    if f7 == 0:
                        if f3 == 0:                        # ADD
                            v = (a + b) & MASK32
                        elif f3 == 1:                      # SLL
                            v = (a << (b & 31)) & MASK32
                        elif f3 == 2:                      # SLT
                            sa = a - 0x100000000 if a >= SIGN32 else a
                            sb = b - 0x100000000 if b >= SIGN32 else b
                            v = 1 if sa < sb else 0
                        elif f3 == 3:                      # SLTU
                            v = 1 if a < b else 0
                        elif f3 == 4:                      # XOR
                            v = a ^ b
                        elif f3 == 5:                      # SRL
                            v = a >> (b & 31)
                        elif f3 == 6:                      # OR
                            v = a | b
                        else:                              # AND
                            v = a & b
                    elif f7 == 0x20:
                        if f3 == 0:                        # SUB
                            v = (a - b) & MASK32
                        elif f3 == 5:                      # SRA
                            sh = b & 31
                            v = ((a - 0x100000000) >> sh) & MASK32 if a >= SIGN32 else (a >> sh)
                        else:
                            raise SimFault('bad OP funct7=0x20', pc=pc, word=word)
                    elif f7 == 0x01:
                        raise SimFault('M extension (mul/div) not supported',
                                       pc=pc, word=word)
                    else:
                        raise SimFault('unknown OP funct7', pc=pc, word=word)
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = v

                # ---- LOAD -------------------------------------------------
                elif opcode == 0x03:
                    f3 = (word >> 12) & 7
                    imm = word >> 20
                    addr = (regs[(word >> 15) & 0x1F] +
                            (imm - 4096 if imm >= 2048 else imm)) & MASK32
                    o = addr - b0
                    if f3 == 2:                            # LW
                        if 0 <= o < s0w and not o & 3:
                            v = mv0[o >> 2]
                        else:
                            if addr & 3:
                                stats['misaligned'] += 1
                            v = self._load_slow(addr, 4, pc)
                    elif f3 == 0:                          # LB
                        if 0 <= o < s0:
                            v = m0[o]
                        else:
                            v = self._load_slow(addr, 1, pc)
                        if v >= 0x80:
                            v = (v - 0x100) & MASK32
                    elif f3 == 4:                          # LBU
                        if 0 <= o < s0:
                            v = m0[o]
                        else:
                            v = self._load_slow(addr, 1, pc)
                    elif f3 == 1:                          # LH
                        if addr & 1:
                            stats['misaligned'] += 1
                        if 0 <= o < s0h:
                            v = m0[o] | (m0[o + 1] << 8)
                        else:
                            v = self._load_slow(addr, 2, pc)
                        if v >= 0x8000:
                            v = (v - 0x10000) & MASK32
                    elif f3 == 5:                          # LHU
                        if addr & 1:
                            stats['misaligned'] += 1
                        if 0 <= o < s0h:
                            v = m0[o] | (m0[o + 1] << 8)
                        else:
                            v = self._load_slow(addr, 2, pc)
                    else:
                        raise SimFault('unknown LOAD width', pc=pc, word=word)
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = v

                # ---- STORE ------------------------------------------------
                elif opcode == 0x23:
                    f3 = (word >> 12) & 7
                    imm = ((word >> 25) << 5) | ((word >> 7) & 0x1F)
                    addr = (regs[(word >> 15) & 0x1F] +
                            (imm - 4096 if imm >= 2048 else imm)) & MASK32
                    v = regs[(word >> 20) & 0x1F]
                    o = addr - b0
                    if f3 == 2:                            # SW
                        if 0 <= o < s0w_st and not o & 3:
                            mv0[o >> 2] = v
                        else:
                            if addr & 3:
                                stats['misaligned'] += 1
                            self._store_slow(addr, 4, v, pc)
                    elif f3 == 0:                          # SB
                        if 0 <= o < s0_st:
                            m0[o] = v & 0xFF
                        else:
                            self._store_slow(addr, 1, v, pc)
                    elif f3 == 1:                          # SH
                        if addr & 1:
                            stats['misaligned'] += 1
                        if 0 <= o < s0h_st:
                            m0[o] = v & 0xFF
                            m0[o + 1] = (v >> 8) & 0xFF
                        else:
                            self._store_slow(addr, 2, v, pc)
                    else:
                        raise SimFault('unknown STORE width', pc=pc, word=word)

                # ---- BRANCH -----------------------------------------------
                elif opcode == 0x63:
                    f3 = (word >> 12) & 7
                    a = regs[(word >> 15) & 0x1F]
                    b = regs[(word >> 20) & 0x1F]
                    if f3 == 0:
                        taken = a == b
                    elif f3 == 1:
                        taken = a != b
                    elif f3 == 4:                          # BLT (signed)
                        taken = ((a - 0x100000000 if a >= SIGN32 else a) <
                                 (b - 0x100000000 if b >= SIGN32 else b))
                    elif f3 == 5:                          # BGE (signed)
                        taken = ((a - 0x100000000 if a >= SIGN32 else a) >=
                                 (b - 0x100000000 if b >= SIGN32 else b))
                    elif f3 == 6:                          # BLTU
                        taken = a < b
                    elif f3 == 7:                          # BGEU
                        taken = a >= b
                    else:
                        raise SimFault('unknown BRANCH funct3', pc=pc, word=word)
                    if taken:
                        imm = (((word >> 31) << 12) | (((word >> 25) & 0x3F) << 5) |
                               (((word >> 8) & 0xF) << 1) | (((word >> 7) & 1) << 11))
                        if imm & 0x1000:
                            imm -= 0x2000
                        npc = (pc + imm) & MASK32

                # ---- JAL --------------------------------------------------
                elif opcode == 0x6F:
                    imm = (((word >> 31) << 20) | (((word >> 21) & 0x3FF) << 1) |
                           (((word >> 20) & 1) << 11) | (word & 0xFF000))
                    if imm & 0x100000:
                        imm -= 0x200000
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = npc
                    npc = (pc + imm) & MASK32

                # ---- JALR -------------------------------------------------
                elif opcode == 0x67:
                    if (word >> 12) & 7:
                        raise SimFault('unknown JALR funct3', pc=pc, word=word)
                    imm = word >> 20
                    tgt = (regs[(word >> 15) & 0x1F] +
                           (imm - 4096 if imm >= 2048 else imm)) & 0xFFFFFFFE
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = npc
                    npc = tgt

                # ---- LUI / AUIPC ------------------------------------------
                elif opcode == 0x37:
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = word & 0xFFFFF000
                elif opcode == 0x17:
                    rd = (word >> 7) & 0x1F
                    if rd:
                        regs[rd] = (pc + (word & 0xFFFFF000)) & MASK32

                # ---- SYSTEM (ECALL/EBREAK + Zicsr) -------------------------
                elif opcode == 0x73:
                    f3 = (word >> 12) & 7
                    if f3 == 0:
                        imm12 = word >> 20
                        if imm12 == 0 or imm12 == 1:
                            trap_pc = pc
                            pc = npc               # resume *after* the trap
                            raise SimExit(regs[10], pc=trap_pc,
                                          ebreak=(imm12 == 1))
                        raise SimFault('unsupported privileged instruction',
                                       pc=pc, word=word)
                    if f3 == 4:
                        raise SimFault('unknown SYSTEM funct3', pc=pc, word=word)
                    # CSRRW/S/C and their immediate forms.  Our CSRs are
                    # read-only counters, so writes are dropped and the only
                    # architectural effect is the rd write-back.
                    rd = (word >> 7) & 0x1F
                    if rd:
                        csr = word >> 20
                        if csr == 0xC00 or csr == 0xC01 or csr == 0xC02:
                            regs[rd] = (cycles + self.cycle_offset) & MASK32
                        elif csr == 0xC80 or csr == 0xC81 or csr == 0xC82:
                            regs[rd] = ((cycles + self.cycle_offset) >> 32) & MASK32
                        else:
                            regs[rd] = 0

                # ---- MISC-MEM (FENCE / FENCE.I) ----------------------------
                elif opcode == 0x0F:
                    f3 = (word >> 12) & 7
                    if f3 != 0 and f3 != 1:
                        raise SimFault('unknown MISC-MEM funct3', pc=pc, word=word)
                    # nop: no caches, no store buffer, strongly ordered.

                else:
                    if (word & 3) != 3:
                        raise SimFault('compressed/illegal instruction '
                                       '(C extension not supported)',
                                       pc=pc, word=word)
                    raise SimFault('unknown opcode', pc=pc, word=word)

                pc = npc
                steps += 1
                if pc == stop_pc or steps == limit:
                    break
                if until is not None and (steps & 63) == 0:
                    self.pc = pc
                    self.cycles = cycles
                    if until(self):
                        break
        finally:
            self.pc = pc
            self.cycles = cycles
        return steps

    def _trace(self, pc, word, regs):
        if callable(self.trace):
            self.trace(self, pc, word)
        else:
            sys.stderr.write('%08x: %08x\n' % (pc, word))

    # ------------------------------------------------------------------
    def dump_regs(self):
        names = ('zero', 'ra', 'sp', 'gp', 'tp', 't0', 't1', 't2',
                 's0', 's1', 'a0', 'a1', 'a2', 'a3', 'a4', 'a5',
                 'a6', 'a7', 's2', 's3', 's4', 's5', 's6', 's7',
                 's8', 's9', 's10', 's11', 't3', 't4', 't5', 't6')
        lines = ['pc  = 0x%08x   cycles=%d' % (self.pc, self.cycles)]
        for i in range(0, 32, 4):
            lines.append('  '.join('x%-2d/%-4s=0x%08x' % (i + j, names[i + j],
                                                          self.regs[i + j])
                                   for j in range(4)))
        return '\n'.join(lines)

    def __repr__(self):
        return '<Sim pc=0x%08x cycles=%d>' % (self.pc, self.cycles)


# ======================================================================
# self-test
# ======================================================================
if __name__ == '__main__':

    RAM_BASE = 0x40000000
    RAM_SIZE = 0x10000
    ORG = RAM_BASE
    DATA = RAM_BASE + 0x1000

    CHECKS = [0]

    def check(cond, what):
        CHECKS[0] += 1
        if not cond:
            raise AssertionError('FAILED: ' + what)

    def eq(got, want, what):
        CHECKS[0] += 1
        if got != want:
            raise AssertionError('FAILED: %s -- got 0x%08x want 0x%08x'
                                 % (what, got & MASK32, want & MASK32))

    # -- encoders (every field built explicitly from the spec) ----------
    def R(f7, rs2, rs1, f3, rd, op):
        return ((f7 & 0x7F) << 25) | ((rs2 & 31) << 20) | ((rs1 & 31) << 15) \
            | ((f3 & 7) << 12) | ((rd & 31) << 7) | op

    def I(imm, rs1, f3, rd, op):
        return ((imm & 0xFFF) << 20) | ((rs1 & 31) << 15) | ((f3 & 7) << 12) \
            | ((rd & 31) << 7) | op

    def S(imm, rs2, rs1, f3, op):
        imm &= 0xFFF
        return ((imm >> 5) << 25) | ((rs2 & 31) << 20) | ((rs1 & 31) << 15) \
            | ((f3 & 7) << 12) | ((imm & 0x1F) << 7) | op

    def B(imm, rs2, rs1, f3, op):
        imm &= 0x1FFF
        return (((imm >> 12) & 1) << 31) | (((imm >> 5) & 0x3F) << 25) \
            | ((rs2 & 31) << 20) | ((rs1 & 31) << 15) | ((f3 & 7) << 12) \
            | (((imm >> 1) & 0xF) << 8) | (((imm >> 11) & 1) << 7) | op

    def U(imm, rd, op):
        return ((imm & 0xFFFFF) << 12) | ((rd & 31) << 7) | op

    def J(imm, rd, op):
        imm &= 0x1FFFFF
        return (((imm >> 20) & 1) << 31) | (((imm >> 1) & 0x3FF) << 21) \
            | (((imm >> 11) & 1) << 20) | (((imm >> 12) & 0xFF) << 12) \
            | ((rd & 31) << 7) | op

    # mnemonic shorthands
    def LUI(rd, imm20):   return U(imm20, rd, 0x37)
    def AUIPC(rd, imm20): return U(imm20, rd, 0x17)
    def JAL(rd, off):     return J(off, rd, 0x6F)
    def JALR(rd, rs1, o): return I(o, rs1, 0, rd, 0x67)
    def BEQ(a, b, o):     return B(o, b, a, 0, 0x63)
    def BNE(a, b, o):     return B(o, b, a, 1, 0x63)
    def BLT(a, b, o):     return B(o, b, a, 4, 0x63)
    def BGE(a, b, o):     return B(o, b, a, 5, 0x63)
    def BLTU(a, b, o):    return B(o, b, a, 6, 0x63)
    def BGEU(a, b, o):    return B(o, b, a, 7, 0x63)
    def LB(rd, rs1, o):   return I(o, rs1, 0, rd, 0x03)
    def LH(rd, rs1, o):   return I(o, rs1, 1, rd, 0x03)
    def LW(rd, rs1, o):   return I(o, rs1, 2, rd, 0x03)
    def LBU(rd, rs1, o):  return I(o, rs1, 4, rd, 0x03)
    def LHU(rd, rs1, o):  return I(o, rs1, 5, rd, 0x03)
    def SB(rs2, rs1, o):  return S(o, rs2, rs1, 0, 0x23)
    def SH(rs2, rs1, o):  return S(o, rs2, rs1, 1, 0x23)
    def SW(rs2, rs1, o):  return S(o, rs2, rs1, 2, 0x23)
    def ADDI(rd, rs1, i): return I(i, rs1, 0, rd, 0x13)
    def SLTI(rd, rs1, i): return I(i, rs1, 2, rd, 0x13)
    def SLTIU(rd, rs1, i):return I(i, rs1, 3, rd, 0x13)
    def XORI(rd, rs1, i): return I(i, rs1, 4, rd, 0x13)
    def ORI(rd, rs1, i):  return I(i, rs1, 6, rd, 0x13)
    def ANDI(rd, rs1, i): return I(i, rs1, 7, rd, 0x13)
    def SLLI(rd, rs1, s): return I(s & 31, rs1, 1, rd, 0x13)
    def SRLI(rd, rs1, s): return I(s & 31, rs1, 5, rd, 0x13)
    def SRAI(rd, rs1, s): return I(0x400 | (s & 31), rs1, 5, rd, 0x13)
    def ADD(rd, a, b):    return R(0x00, b, a, 0, rd, 0x33)
    def SUB(rd, a, b):    return R(0x20, b, a, 0, rd, 0x33)
    def SLL(rd, a, b):    return R(0x00, b, a, 1, rd, 0x33)
    def SLT(rd, a, b):    return R(0x00, b, a, 2, rd, 0x33)
    def SLTU(rd, a, b):   return R(0x00, b, a, 3, rd, 0x33)
    def XOR(rd, a, b):    return R(0x00, b, a, 4, rd, 0x33)
    def SRL(rd, a, b):    return R(0x00, b, a, 5, rd, 0x33)
    def SRA(rd, a, b):    return R(0x20, b, a, 5, rd, 0x33)
    def OR(rd, a, b):     return R(0x00, b, a, 6, rd, 0x33)
    def AND(rd, a, b):    return R(0x00, b, a, 7, rd, 0x33)
    def CSRRS(rd, csr, rs1): return I(csr, rs1, 2, rd, 0x73)
    def CSRRW(rd, csr, rs1): return I(csr, rs1, 1, rd, 0x73)
    def CSRRC(rd, csr, rs1): return I(csr, rs1, 3, rd, 0x73)
    def CSRRWI(rd, csr, u):  return I(csr, u, 5, rd, 0x73)
    def CSRRSI(rd, csr, u):  return I(csr, u, 6, rd, 0x73)
    def CSRRCI(rd, csr, u):  return I(csr, u, 7, rd, 0x73)
    ECALL = 0x00000073
    EBREAK = 0x00100073
    FENCE = 0x0FF0000F
    NOP = 0x00000013

    def LI(rd, val):
        """Materialize a 32-bit constant: LUI + ADDI with the +0x800 fixup."""
        val &= MASK32
        lo = val & 0xFFF
        hi = ((val + 0x800) >> 12) & 0xFFFFF
        if hi == 0:
            return [ADDI(rd, 0, lo)]
        if lo == 0:
            return [LUI(rd, hi)]
        return [LUI(rd, hi), ADDI(rd, rd, lo)]

    # ------------------------------------------------------------------
    # 0. encoder sanity: hand-computed reference words
    # ------------------------------------------------------------------
    eq(ADDI(1, 0, 5), 0x00500093, 'encode addi x1,x0,5')
    eq(ADD(3, 1, 2), 0x002081B3, 'encode add x3,x1,x2')
    eq(SUB(3, 1, 2), 0x402081B3, 'encode sub x3,x1,x2')
    eq(LUI(5, 0x12345), 0x123452B7, 'encode lui x5,0x12345')
    eq(SW(2, 1, 4), 0x0020A223, 'encode sw x2,4(x1)')
    eq(BEQ(1, 2, 8), 0x00208463, 'encode beq x1,x2,+8')
    eq(JAL(1, 8), 0x008000EF, 'encode jal x1,+8')
    eq(JALR(1, 2, 0), 0x000100E7, 'encode jalr x1,0(x2)')
    eq(LW(10, 2, 0x10), 0x01012503, 'encode lw x10,16(x2)')
    eq(LBU(11, 2, 3), 0x00314583, 'encode lbu x11,3(x2)')
    eq(SRAI(6, 5, 4), 0x4042D313, 'encode srai x6,x5,4')
    eq(CSRRS(5, 0xC00, 0), 0xC00022F3, 'encode rdcycle x5')
    eq(CSRRS(6, 0xC80, 0), 0xC8002373, 'encode rdcycleh x6')
    eq(NOP, ADDI(0, 0, 0), 'nop is addi x0,x0,0')
    eq(ECALL, 0x00000073, 'ecall word')
    eq(EBREAK, 0x00100073, 'ebreak word')

    # ------------------------------------------------------------------
    def image(words):
        out = bytearray()
        for w in words:
            out += (w & MASK32).to_bytes(4, 'little')
        return bytes(out)

    def mksim(words, **kw):
        kw.setdefault('ram', [(RAM_BASE, RAM_SIZE)])
        return Sim(image(words), ORG, **kw)

    def go(words, max_steps=200000, **kw):
        """Run until ECALL/EBREAK; returns (sim, SimExit or None)."""
        sim = mksim(words, **kw)
        exit_exc = None
        try:
            sim.run(max_steps=max_steps)
        except SimExit as e:
            exit_exc = e
        return sim, exit_exc

    # ------------------------------------------------------------------
    # 1. arithmetic / logic / shifts / comparisons, signed+unsigned edges
    # ------------------------------------------------------------------
    prog = [
        LUI(1, 0x80000),            # x1 = 0x80000000
        ADDI(2, 0, 1),              # x2 = 1
        SLT(3, 1, 2),               # signed: -2^31 < 1  -> 1
        SLTU(4, 1, 2),              # unsigned: 0x80000000 > 1 -> 0
        SRAI(5, 1, 4),              # 0xF8000000
        SRLI(6, 1, 4),              # 0x08000000
        SRA(7, 1, 2),               # shamt 1 -> 0xC0000000
        SRL(8, 1, 2),               # 0x40000000
        SLL(9, 2, 1),               # shamt = 0x80000000 & 31 = 0 -> 1
        ADDI(10, 0, -1),            # 0xFFFFFFFF
        SLTIU(11, 10, -1),          # 0xFFFFFFFF < 0xFFFFFFFF -> 0
        SLTIU(12, 2, -1),           # 1 < 0xFFFFFFFF -> 1
        SLTI(13, 10, 0),            # -1 < 0 -> 1
        XORI(14, 10, -1),           # ~0xFFFFFFFF -> 0
        ADD(15, 1, 1),              # overflow wraps to 0
        SUB(16, 0, 2),              # 0 - 1 -> 0xFFFFFFFF
        ANDI(17, 10, 0x0F0),        # 0xF0
        ORI(18, 0, -256),           # 0xFFFFFF00
        XOR(19, 1, 10),             # 0x7FFFFFFF
        AND(20, 1, 10),             # 0x80000000
        OR(21, 2, 1),               # 0x80000001
        SLLI(22, 2, 31),            # 0x80000000
        ADDI(0, 0, 5),              # x0 stays 0
        AUIPC(23, 0x00001),         # pc_of_this + 0x1000
        FENCE,
        ECALL,
    ]
    auipc_pc = ORG + 4 * 23
    sim, ex = go(prog)
    eq(sim.regs[1], 0x80000000, 'lui')
    eq(sim.regs[3], 1, 'slt signed 0x80000000 < 1')
    eq(sim.regs[4], 0, 'sltu unsigned 0x80000000 > 1')
    eq(sim.regs[5], 0xF8000000, 'srai of negative')
    eq(sim.regs[6], 0x08000000, 'srli of negative')
    eq(sim.regs[7], 0xC0000000, 'sra reg')
    eq(sim.regs[8], 0x40000000, 'srl reg')
    eq(sim.regs[9], 1, 'sll shamt masked to 5 bits')
    eq(sim.regs[10], 0xFFFFFFFF, 'addi -1')
    eq(sim.regs[11], 0, 'sltiu equal')
    eq(sim.regs[12], 1, 'sltiu sign-extended immediate is unsigned-huge')
    eq(sim.regs[13], 1, 'slti -1 < 0')
    eq(sim.regs[14], 0, 'xori with -1')
    eq(sim.regs[15], 0, 'add wraps mod 2^32')
    eq(sim.regs[16], 0xFFFFFFFF, 'sub borrow')
    eq(sim.regs[17], 0x0F0, 'andi')
    eq(sim.regs[18], 0xFFFFFF00, 'ori sign-extended')
    eq(sim.regs[19], 0x7FFFFFFF, 'xor')
    eq(sim.regs[20], 0x80000000, 'and')
    eq(sim.regs[21], 0x80000001, 'or')
    eq(sim.regs[22], 0x80000000, 'slli 31')
    eq(sim.regs[0], 0, 'x0 is hard-wired zero')
    eq(sim.regs[23], (auipc_pc + 0x1000) & MASK32, 'auipc')
    check(ex is not None and not ex.ebreak, 'ecall raised SimExit')
    eq(ex.code, sim.regs[10], 'SimExit.code is a0')
    eq(sim.pc, ORG + 4 * len(prog), 'pc resumes past the ecall')

    # EBREAK is distinguishable and also carries a0
    sim, ex = go(LI(10, 0x2A) + [EBREAK])
    check(ex is not None and ex.ebreak, 'ebreak raised SimExit(ebreak=True)')
    eq(ex.code, 0x2A, 'ebreak code from a0')

    # ------------------------------------------------------------------
    # 2. loads / stores: widths, sign extension, little-endian, misaligned
    # ------------------------------------------------------------------
    prog = (LI(1, DATA) +                # x1 = scratch base
            LI(2, 0x89ABCDEF) +
            [SW(2, 1, 0),
             LW(3, 1, 0),
             LB(4, 1, 0),                # 0xEF -> sign extended
             LBU(5, 1, 0),
             LH(6, 1, 0),                # 0xCDEF -> sign extended
             LHU(7, 1, 0),
             LB(8, 1, 3),                # top byte 0x89 -> sign extended
             LBU(9, 1, 3),
             LHU(10, 1, 2),              # 0x89AB
             # byte/half stores composing one word at +8
             ADDI(11, 0, 0x7F),
             SB(11, 1, 8),
             ADDI(12, 0, -2),            # 0xFFFFFFFE
             SH(12, 1, 10),
             LW(13, 1, 8),               # -> 0xFFFE007F
             LW(14, 1, 1)] +             # misaligned word load
            LI(15, 0x11223344) +
            [SW(15, 1, 17),              # misaligned word store
             LW(16, 1, 17),
             LHU(17, 1, 19),             # misaligned half load
             ECALL])
    sim, ex = go(prog)
    eq(sim.regs[3], 0x89ABCDEF, 'lw round-trip')
    eq(sim.regs[4], 0xFFFFFFEF, 'lb sign extension')
    eq(sim.regs[5], 0x000000EF, 'lbu zero extension')
    eq(sim.regs[6], 0xFFFFCDEF, 'lh sign extension')
    eq(sim.regs[7], 0x0000CDEF, 'lhu zero extension')
    eq(sim.regs[8], 0xFFFFFF89, 'lb of top byte')
    eq(sim.regs[9], 0x00000089, 'lbu of top byte')
    eq(sim.regs[10], 0x000089AB, 'lhu of upper half')
    eq(sim.regs[13], 0xFFFE007F, 'sb + sh composed into a word')
    eq(sim.regs[14], 0x0089ABCD, 'misaligned lw assembles bytes LE')
    eq(sim.regs[16], 0x11223344, 'misaligned sw/lw round-trip')
    eq(sim.regs[17], 0x00001122, 'misaligned lhu')
    eq(sim.read_mem(DATA, 4), b'\xef\xcd\xab\x89', 'memory image is little-endian')
    eq(sim.stats['misaligned'], 4, 'misaligned accesses counted (lw,sw,lw,lhu)')

    # public helpers route like the CPU
    s2 = mksim([ECALL])
    s2.write_mem(DATA, b'\x01\x02\x03\x04')
    eq(s2.read_mem(DATA, 4), b'\x01\x02\x03\x04', 'write_mem/read_mem round-trip')

    # ------------------------------------------------------------------
    # 3. branches, both directions, taken and not taken
    # ------------------------------------------------------------------
    #   x1=5 x2=5 x3=-1 (0xFFFFFFFF)
    prog = [
        ADDI(1, 0, 5),
        ADDI(2, 0, 5),
        ADDI(3, 0, -1),
        ADDI(4, 0, 0),              # result accumulator
        BEQ(1, 2, 8),               # taken -> skip next
        ADDI(4, 4, 1),              # skipped
        ORI(4, 4, 0x02),            # executed
        BNE(1, 2, 8),               # not taken
        ORI(4, 4, 0x04),            # executed
        BLT(3, 1, 8),               # -1 < 5 signed -> taken
        ORI(4, 4, 0x08),            # skipped
        ORI(4, 4, 0x10),
        BLTU(3, 1, 8),              # 0xFFFFFFFF < 5 unsigned -> not taken
        ORI(4, 4, 0x20),            # executed
        BGEU(3, 1, 8),              # taken
        ORI(4, 4, 0x40),            # skipped
        BGE(1, 3, 8),               # 5 >= -1 signed -> taken
        ORI(4, 4, 0x80),            # skipped
        ORI(4, 4, 0x100),
        ECALL,
    ]
    sim, ex = go(prog)
    eq(sim.regs[4], 0x02 | 0x04 | 0x10 | 0x20 | 0x100, 'branch taken/not-taken matrix')

    # backward branch (the loop primitive) -- sum 1..10
    prog = [
        ADDI(1, 0, 0),              # sum
        ADDI(2, 0, 1),              # i
        ADDI(3, 0, 11),             # limit
        ADD(1, 1, 2),               # loop:
        ADDI(2, 2, 1),
        BLT(2, 3, -8),              # back to loop
        ECALL,
    ]
    sim, ex = go(prog)
    eq(sim.regs[1], 55, 'loop summing 1..10')
    eq(sim.regs[2], 11, 'loop counter final value')

    # ------------------------------------------------------------------
    # 4. JAL / JALR link values, x0 as link register
    # ------------------------------------------------------------------
    # Fixed byte layout (LI of a big constant is exactly two words):
    #   0x00 LUI  x8, hi   \  x8 = (ORG+0x0C) | 1  -- deliberately odd, so the
    #   0x04 ADDI x8,x8,lo /  JALR below must clear bit 0 to land correctly
    #   0x08 JALR x2, x8, 0    x2 = ORG+0x0C, jump to ORG+0x0C
    #   0x0C ADDI x5, x0, 1    <- JALR target
    #   0x10 JAL  x1, +8       x1 = ORG+0x14, jump to 0x18
    #   0x14 ADDI x6, x0, 2    <- skipped
    #   0x18 JAL  x0, +8       no link write, jump to 0x20
    #   0x1C ADDI x7, x0, 3    <- skipped
    #   0x20 ECALL
    target = ORG + 0x0C
    li8 = LI(8, target | 1)
    check(len(li8) == 2, 'LI of a big constant is two words')
    prog = li8 + [JALR(2, 8, 0), ADDI(5, 0, 1), JAL(1, 8), ADDI(6, 0, 2),
                  JAL(0, 8), ADDI(7, 0, 3), ECALL]
    sim, ex = go(prog)
    eq(sim.regs[2], ORG + 0x0C, 'JALR link = pc+4')
    eq(sim.regs[5], 1, 'JALR cleared bit 0 and landed on the target')
    eq(sim.regs[1], ORG + 0x14, 'JAL link = pc+4')
    eq(sim.regs[6], 0, 'JAL skipped the instruction after it')
    eq(sim.regs[7], 0, 'JAL with rd=x0 still jumps')
    eq(sim.pc, ORG + 0x24, 'execution ended past the ecall at 0x20')

    # x0 as JAL rd writes nothing
    sim, ex = go([JAL(0, 4), ECALL])
    eq(sim.regs[0], 0, 'JAL with rd=x0 does not write x0')

    # ------------------------------------------------------------------
    # 5. CSR cycle / cycleh with cycle_offset
    # ------------------------------------------------------------------
    prog = [
        CSRRS(1, 0xC00, 0),         # rdcycle  -> instruction #1 sees 1
        CSRRS(2, 0xC00, 0),         # -> 2
        CSRRS(3, 0xC80, 0),         # rdcycleh
        CSRRWI(4, 0xC00, 0),        # immediate form still reads
        CSRRC(0, 0xC00, 0),         # rd = x0 -> no write anywhere
        ECALL,
    ]
    sim, ex = go(prog)
    eq(sim.regs[1], 1, 'rdcycle counts the reading instruction itself')
    eq(sim.regs[2], 2, 'rdcycle increments per instruction')
    eq(sim.regs[3], 0, 'rdcycleh is 0 early on')
    eq(sim.regs[4], 4, 'csrrwi reads the counter into rd')
    eq(sim.regs[0], 0, 'csr write to x0 stays 0')

    # bump cycle_offset past 2^32 and re-read: cycleh must carry
    OFF = (3 << 32) + 0x1234
    sim = mksim(prog)
    sim.cycle_offset = OFF
    try:
        sim.run(max_steps=100)
    except SimExit:
        pass
    eq(sim.regs[1], (OFF + 1) & MASK32, 'cycle low word with 64-bit offset')
    eq(sim.regs[3], ((OFF + 3) >> 32) & MASK32, 'cycleh high word carries')
    check(sim.cycles == 6, 'cycles counts retired instructions (%d)' % sim.cycles)

    # unknown CSRs read as zero, writes ignored
    sim, ex = go([CSRRW(1, 0x340, 0), CSRRSI(2, 0x340, 31),
                  CSRRS(3, 0x340, 0), ECALL])
    eq(sim.regs[1], 0, 'unknown CSR reads 0')
    eq(sim.regs[3], 0, 'CSR write was ignored (still 0)')

    # ------------------------------------------------------------------
    # 6. MMIO: polled UART echo through UartSim-backed callbacks
    # ------------------------------------------------------------------
    UART = 0x60000000
    U_STATUS = UART + 0x00      # bit0 = rx byte available
    U_FIFO_RD = UART + 0x04
    U_FIFO_WR = UART + 0x08

    uart = UartSim(name='test-uart')
    uart.feed(b'Hello, silicon!')
    mmio_log = []

    def mmio_rd(addr, size):
        mmio_log.append(('r', addr, size))
        if addr == U_STATUS:
            return 1 if uart.rx_count() else 0
        if addr == U_FIFO_RD:
            return uart.read_rx()
        raise SimFault('unexpected MMIO read', addr=addr)

    def mmio_wr(addr, size, value):
        mmio_log.append(('w', addr, size))
        if addr == U_FIFO_WR:
            uart.write_tx(value)
            return
        raise SimFault('unexpected MMIO write', addr=addr)

    #   0x08 loop: LW   x2, 0(x1)   status
    #   0x0C       ANDI x2, x2, 1
    #   0x10       BEQ  x2, x0, +16 -> 0x20 (done)
    #   0x14       LBU  x3, 4(x1)   FIFO read  (byte-sized MMIO)
    #   0x18       SB   x3, 8(x1)   FIFO write (byte-sized MMIO)
    #   0x1C       JAL  x0, -20     -> 0x08
    #   0x20 done: ECALL
    prog = LI(1, UART) + [
        LW(2, 1, 0x00),
        ANDI(2, 2, 1),
        BEQ(2, 0, 16),
        LBU(3, 1, 0x04),
        SB(3, 1, 0x08),
        JAL(0, -20),
        ECALL,
    ]
    sim, ex = go(prog, mmio_read=mmio_rd, mmio_write=mmio_wr)
    eq(len(uart.tx), 15, 'uart echoed every byte')
    check(bytes(uart.tx) == b'Hello, silicon!',
          'tx bytes equal the rx bytes fed (%r)' % bytes(uart.tx))
    check(sim.stats['mmio_reads'] == len([1 for e in mmio_log if e[0] == 'r']),
          'mmio read counter matches callback invocations')
    check(('w', U_FIFO_WR, 1) in mmio_log, 'byte-sized MMIO write reported size=1')
    check(('r', U_STATUS, 4) in mmio_log, 'word-sized MMIO read reported size=4')
    eq(uart.rx_count(), 0, 'rx drained')
    eq(uart.take_tx(), b'Hello, silicon!', 'take_tx drains')
    eq(len(uart.tx), 0, 'tx cleared after take_tx')

    # ------------------------------------------------------------------
    # 7. faults
    # ------------------------------------------------------------------
    BAD = 0x0000000B            # custom-0 opcode: not RV32I
    sim = mksim([ADDI(1, 0, 1), BAD, ECALL])
    try:
        sim.run(max_steps=10)
        raise AssertionError('FAILED: unknown opcode did not fault')
    except SimFault as e:
        eq(e.word, BAD, 'SimFault reports the offending word')
        eq(e.pc, ORG + 4, 'SimFault reports the faulting pc')
        CHECKS[0] += 1

    # compressed instruction is rejected rather than silently misdecoded
    sim = mksim([0x00004501, ECALL])
    try:
        sim.run(max_steps=10)
        raise AssertionError('FAILED: compressed word did not fault')
    except SimFault as e:
        check('compressed' in e.msg, 'C-extension word rejected explicitly')

    # unmapped access with no callbacks installed
    prog = LI(2, 0x70000000) + [LW(1, 2, 0), ECALL]
    sim = mksim(prog)
    try:
        sim.run(max_steps=20)
        raise AssertionError('FAILED: unmapped load did not fault')
    except SimFault as e:
        eq(e.addr, 0x70000000, 'SimFault reports the unmapped address')
        check(e.pc == ORG + 4 * len(LI(2, 0x70000000)), 'unmapped-load pc')

    prog = LI(2, 0x70000000) + [ADDI(3, 0, 1), SW(3, 2, 0), ECALL]
    sim = mksim(prog)
    try:
        sim.run(max_steps=20)
        raise AssertionError('FAILED: unmapped store did not fault')
    except SimFault as e:
        eq(e.addr, 0x70000000, 'SimFault reports the unmapped store address')

    # image outside RAM is a read-only window (AUIPC points x2 back at it)
    rom_sim = Sim(image([ADDI(1, 0, 1), AUIPC(2, 0), SW(1, 2, 0), ECALL]),
                  0x42000000, ram=[(RAM_BASE, RAM_SIZE)])
    try:
        rom_sim.run(max_steps=10)
        raise AssertionError('FAILED: ROM write did not fault')
    except SimFault as e:
        check('read-only' in e.msg, 'store into the image window faults')

    # M-extension words are called out by name
    sim = mksim([R(0x01, 2, 1, 0, 3, 0x33), ECALL])
    try:
        sim.run(max_steps=10)
        raise AssertionError('FAILED: MUL did not fault')
    except SimFault as e:
        check('M extension' in e.msg, 'MUL rejected with a helpful message')

    # ------------------------------------------------------------------
    # 8. stop conditions: max_steps, until_pc, until callable, step()
    # ------------------------------------------------------------------
    spin = [ADDI(1, 1, 1), JAL(0, -4)]
    sim = mksim(spin)
    n = sim.run(max_steps=1000)
    eq(n, 1000, 'run() honours max_steps')
    eq(sim.regs[1], 500, 'spin loop did 500 increments')

    sim = mksim(spin)
    sim.run(until_pc=ORG + 4)
    eq(sim.pc, ORG + 4, 'run() honours until_pc')
    eq(sim.regs[1], 1, 'stopped after one instruction')

    sim = mksim(spin)
    sim.run(until=lambda s: s.regs[1] >= 100, max_steps=100000)
    check(sim.regs[1] >= 100, 'run() honours the until callback')
    check(sim.regs[1] < 200, 'until callback polled often enough (every 64)')

    sim = mksim([ADDI(1, 0, 7), ADDI(2, 0, 9), ECALL])
    sim.step()
    eq(sim.regs[1], 7, 'step() executes one instruction')
    eq(sim.pc, ORG + 4, 'step() advances pc by one instruction')
    eq(sim.regs[2], 0, 'step() executed only one instruction')

    # a Sim with entry != org
    sim = Sim(image([ECALL, ADDI(1, 0, 3), ECALL]), ORG, entry=ORG + 4,
              ram=[(RAM_BASE, RAM_SIZE)])
    try:
        sim.run(max_steps=10)
    except SimExit:
        pass
    eq(sim.regs[1], 3, 'entry point honoured')

    # ------------------------------------------------------------------
    # 9. speed: a 1M-instruction loop
    # ------------------------------------------------------------------
    #   li x2, 500000 ; loop: addi x1,x1,1 ; blt x1,x2,loop ; ecall
    #   -> 2 instructions per iteration = 1,000,000 retired instructions
    ITER = 500000
    speed_prog = LI(2, ITER) + [ADDI(1, 1, 1), BLT(1, 2, -4), ECALL]
    sim = mksim(speed_prog)
    t0 = time.perf_counter()
    try:
        sim.run(max_steps=3000000)
    except SimExit:
        pass
    dt = time.perf_counter() - t0
    eq(sim.regs[1], ITER, 'speed loop counted to 500000')
    retired = sim.cycles
    ips = retired / dt if dt > 0 else float('inf')
    check(retired >= 1000000, 'speed loop retired >= 1M instructions')
    check(ips >= 300000, 'throughput >= 300k instr/sec (measured %.0f)' % ips)

    print('rv32_sim self-test OK (%d checks, %.0f instr/sec)' % (CHECKS[0], ips))
