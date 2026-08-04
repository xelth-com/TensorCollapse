#!/usr/bin/env python3
"""rv32_emit.py -- pure-Python RV32I encoder + two-pass mini-assembler.

Part of the TensorCollapse compiler-free synthesis path: Python emits raw
RISC-V machine code bytes directly, with no GCC/LLVM/rustc anywhere in the
loop.  Stdlib only.

Usage::

    from rv32_emit import Asm, AssemblyError

    a = Asm(org=0x40380000)
    a.li('a0', 0xDEADBEEF)
    a.label('loop')
    a.addi('a0', 'a0', -1)
    a.bnez('a0', 'loop')
    a.ret()
    blob = a.assemble()            # -> bytes
    print(a.listing())             # human-readable receipt

Instruction formats (bit layouts, MSB..LSB of the 32-bit word)::

    R   funct7[31:25] rs2[24:20]  rs1[19:15] funct3[14:12] rd[11:7]      opcode[6:0]
    I   imm[11:0][31:20]          rs1[19:15] funct3[14:12] rd[11:7]      opcode[6:0]
    S   imm[11:5][31:25] rs2[24:20] rs1[19:15] funct3[14:12] imm[4:0][11:7] opcode
    B   imm[12][31] imm[10:5][30:25] rs2 rs1 funct3 imm[4:1][11:8] imm[11][7] opcode
    U   imm[31:12][31:12]                                     rd[11:7]  opcode[6:0]
    J   imm[20][31] imm[10:1][30:21] imm[11][20] imm[19:12][19:12] rd[11:7] opcode

B and J immediates are *scrambled*: the hardware keeps every immediate bit in
a fixed wire position across formats, which costs the assembler a shuffle but
saves the decoder a mux.  Both encode a signed byte offset whose bit 0 is
always 0 (2-byte alignment), so bit 0 is not stored at all.
"""

from typing import Dict, List, Optional, Sequence, Tuple, Union

__all__ = ["Asm", "AssemblyError"]


class AssemblyError(Exception):
    """Raised for any encoding/relocation problem (range, alignment, labels)."""


# --------------------------------------------------------------------------
# registers
# --------------------------------------------------------------------------

_ABI_NAMES = [
    "zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2",
    "s0", "s1", "a0", "a1", "a2", "a3", "a4", "a5",
    "a6", "a7", "s2", "s3", "s4", "s5", "s6", "s7",
    "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6",
]

REGS: Dict[str, int] = {name: i for i, name in enumerate(_ABI_NAMES)}
REGS.update({"x%d" % i: i for i in range(32)})
REGS["fp"] = 8  # s0 == fp

RegLike = Union[str, int]
Target = Union[str, int]


def reg(r: RegLike) -> int:
    """Resolve an ABI name ('a0'), an 'xNN' name, or a raw index to 0..31."""
    if isinstance(r, int):
        if not 0 <= r <= 31:
            raise AssemblyError("register index out of range: %d" % r)
        return r
    key = r.strip().lower()
    if key not in REGS:
        raise AssemblyError("unknown register: %r" % (r,))
    return REGS[key]


# --------------------------------------------------------------------------
# opcodes / funct fields
# --------------------------------------------------------------------------

OP_LUI = 0x37
OP_AUIPC = 0x17
OP_JAL = 0x6F
OP_JALR = 0x67
OP_BRANCH = 0x63
OP_LOAD = 0x03
OP_STORE = 0x23
OP_IMM = 0x13
OP_REG = 0x33
OP_SYSTEM = 0x73

BRANCH_RANGE = (-(1 << 12), (1 << 12) - 2)      # +/- 4 KiB
JAL_RANGE = (-(1 << 20), (1 << 20) - 2)         # +/- 1 MiB


def _u32(v: int) -> int:
    return v & 0xFFFFFFFF


def _sext(v: int, bits: int) -> int:
    """Sign-extend the low `bits` of v to a Python int."""
    v &= (1 << bits) - 1
    if v & (1 << (bits - 1)):
        v -= 1 << bits
    return v


def _chk_imm12(imm: int, what: str) -> int:
    if not -2048 <= imm <= 2047:
        raise AssemblyError("%s: 12-bit signed immediate out of range: %d" % (what, imm))
    return imm & 0xFFF


def _chk_shamt(sh: int) -> int:
    if not 0 <= sh <= 31:
        raise AssemblyError("shift amount out of range (0..31): %d" % sh)
    return sh


def _chk_csr(csr: int) -> int:
    if not 0 <= csr <= 0xFFF:
        raise AssemblyError("CSR number out of range (0..0xFFF): %d" % csr)
    return csr


def _chk_imm20(imm: int, what: str) -> int:
    """U-type raw 20-bit field (result = imm20 << 12)."""
    if not -(1 << 19) <= imm <= (1 << 20) - 1:
        raise AssemblyError("%s: 20-bit immediate out of range: %d" % (what, imm))
    return imm & 0xFFFFF


# --------------------------------------------------------------------------
# raw format encoders
# --------------------------------------------------------------------------

def enc_r(funct7: int, rs2: int, rs1: int, funct3: int, rd: int, opcode: int) -> int:
    return _u32((funct7 << 25) | (rs2 << 20) | (rs1 << 15) |
                (funct3 << 12) | (rd << 7) | opcode)


def enc_i(imm12: int, rs1: int, funct3: int, rd: int, opcode: int) -> int:
    return _u32(((imm12 & 0xFFF) << 20) | (rs1 << 15) |
                (funct3 << 12) | (rd << 7) | opcode)


def enc_s(imm12: int, rs2: int, rs1: int, funct3: int, opcode: int) -> int:
    imm = imm12 & 0xFFF
    return _u32(((imm >> 5) << 25) | (rs2 << 20) | (rs1 << 15) |
                (funct3 << 12) | ((imm & 0x1F) << 7) | opcode)


def enc_b(off: int, rs2: int, rs1: int, funct3: int, opcode: int = OP_BRANCH) -> int:
    """B-type: imm[12|10:5] in 31:25, imm[4:1|11] in 11:7. Bit 0 implicit 0."""
    o = off & 0x1FFF
    return _u32((((o >> 12) & 1) << 31) | (((o >> 5) & 0x3F) << 25) |
                (rs2 << 20) | (rs1 << 15) | (funct3 << 12) |
                (((o >> 1) & 0xF) << 8) | (((o >> 11) & 1) << 7) | opcode)


def enc_u(imm20: int, rd: int, opcode: int) -> int:
    return _u32(((imm20 & 0xFFFFF) << 12) | (rd << 7) | opcode)


def enc_j(off: int, rd: int, opcode: int = OP_JAL) -> int:
    """J-type: imm[20|10:1|11|19:12] in 31:12. Bit 0 implicit 0."""
    o = off & 0x1FFFFF
    return _u32((((o >> 20) & 1) << 31) | (((o >> 1) & 0x3FF) << 21) |
                (((o >> 11) & 1) << 20) | (((o >> 12) & 0xFF) << 12) |
                (rd << 7) | opcode)


def split_hi_lo(value: int) -> Tuple[int, int]:
    """Split a 32-bit value into (lui imm20, addi imm12-signed).

    addi sign-extends its immediate, so when bit 11 of the value is set the
    low half subtracts; compensate by rounding the high half up (+0x800).
    Guaranteed: (hi << 12) + lo == value (mod 2**32).
    """
    v = _u32(value)
    hi = ((v + 0x800) >> 12) & 0xFFFFF
    lo = _sext(v, 12)
    return hi, lo


# --------------------------------------------------------------------------
# assembler
# --------------------------------------------------------------------------

class _Item:
    """One listing entry: an instruction word or a data run."""
    __slots__ = ("addr", "off", "size", "text", "is_data")

    def __init__(self, addr: int, off: int, size: int, text: str, is_data: bool):
        self.addr = addr
        self.off = off
        self.size = size
        self.text = text
        self.is_data = is_data


class _Fixup:
    """A pass-1 relocation to be patched in pass 2."""
    __slots__ = ("kind", "off", "addr", "target", "item", "item2", "rd", "mnem")

    def __init__(self, kind: str, off: int, addr: int, target: Target,
                 item: int, item2: int = -1, rd: int = 0, mnem: str = ""):
        self.kind = kind        # 'B' | 'J' | 'LA'
        self.off = off          # byte offset into buf of the first word
        self.addr = addr        # absolute address of the first word
        self.target = target    # label name or absolute int
        self.item = item        # listing index of first word
        self.item2 = item2      # listing index of second word (LA)
        self.rd = rd
        self.mnem = mnem


class Asm:
    """Two-pass RV32I assembler emitting little-endian machine code.

    `org` is the absolute load address of byte 0.  Every instruction is
    4 bytes, so addresses are known during pass 1; only label-relative
    immediates (branches, jal, la) are deferred to pass 2.
    """

    def __init__(self, org: int = 0) -> None:
        self.org = int(org)
        self.buf = bytearray()
        self.labels: Dict[str, int] = {}
        self.fixups: List[_Fixup] = []
        self._items: List[_Item] = []

    # -- position / labels -------------------------------------------------

    @property
    def pc(self) -> int:
        """Absolute address of the next byte to be emitted."""
        return self.org + len(self.buf)

    def label(self, name: str) -> int:
        if name in self.labels:
            raise AssemblyError("duplicate label: %r" % (name,))
        self.labels[name] = self.pc
        self._items.append(_Item(self.pc, len(self.buf), 0, "%s:" % name, False))
        return self.labels[name]

    # -- low level emit ----------------------------------------------------

    def _word(self, w: int, text: str) -> int:
        idx = len(self._items)
        self._items.append(_Item(self.pc, len(self.buf), 4, text, False))
        self.buf += _u32(w).to_bytes(4, "little")
        return idx

    def _patch(self, off: int, w: int) -> None:
        self.buf[off:off + 4] = _u32(w).to_bytes(4, "little")

    def _word_at(self, off: int) -> int:
        return int.from_bytes(bytes(self.buf[off:off + 4]), "little")

    # -- data directives ---------------------------------------------------

    def db(self, data: Union[bytes, bytearray, Sequence[int], str]) -> "Asm":
        """Emit raw bytes (str is encoded as latin-1/ASCII)."""
        if isinstance(data, str):
            data = data.encode("latin-1")
        blob = bytes(bytearray(data))
        self._items.append(_Item(self.pc, len(self.buf), len(blob),
                                 _fmt_db(blob), True))
        self.buf += blob
        return self

    def dw(self, value: int) -> "Asm":
        """Emit one little-endian 32-bit word of data."""
        blob = _u32(value).to_bytes(4, "little")
        self._items.append(_Item(self.pc, len(self.buf), 4,
                                 ".dw 0x%08X" % _u32(value), True))
        self.buf += blob
        return self

    def space(self, n: int) -> "Asm":
        """Emit n zero bytes."""
        if n < 0:
            raise AssemblyError("space(): negative size %d" % n)
        self._items.append(_Item(self.pc, len(self.buf), n, ".space %d" % n, True))
        self.buf += bytes(n)
        return self

    def align(self, n: int, fill: int = 0) -> "Asm":
        """Pad with `fill` until the absolute address is a multiple of n."""
        if n <= 0:
            raise AssemblyError("align(): bad alignment %d" % n)
        pad = (-self.pc) % n
        if pad:
            self._items.append(_Item(self.pc, len(self.buf), pad,
                                     ".align %d (%d bytes)" % (n, pad), True))
            self.buf += bytes([fill & 0xFF]) * pad
        return self

    # -- U-type ------------------------------------------------------------

    def lui(self, rd: RegLike, imm20: int) -> "Asm":
        """rd = imm20 << 12"""
        self._word(enc_u(_chk_imm20(imm20, "lui"), reg(rd), OP_LUI),
                   "lui %s, 0x%X" % (_rn(rd), imm20 & 0xFFFFF))
        return self

    def auipc(self, rd: RegLike, imm20: int) -> "Asm":
        """rd = pc + (imm20 << 12)"""
        self._word(enc_u(_chk_imm20(imm20, "auipc"), reg(rd), OP_AUIPC),
                   "auipc %s, 0x%X" % (_rn(rd), imm20 & 0xFFFFF))
        return self

    # -- J / JALR ----------------------------------------------------------

    def jal(self, rd: RegLike, target: Target) -> "Asm":
        """rd = pc+4; pc += sext(offset). `target` is a label or abs address."""
        rdn = reg(rd)
        addr = self.pc
        idx = self._word(enc_j(0, rdn), "jal %s, %s" % (_rn(rd), _tn(target)))
        self.fixups.append(_Fixup("J", len(self.buf) - 4, addr, target, idx,
                                  rd=rdn, mnem="jal %s" % _rn(rd)))
        return self

    def jalr(self, rd: RegLike, rs1: RegLike, imm12: int = 0) -> "Asm":
        self._word(enc_i(_chk_imm12(imm12, "jalr"), reg(rs1), 0, reg(rd), OP_JALR),
                   "jalr %s, %d(%s)" % (_rn(rd), imm12, _rn(rs1)))
        return self

    # -- I-type ALU --------------------------------------------------------

    def _op_imm(self, name: str, funct3: int, rd: RegLike, rs1: RegLike,
                imm12: int) -> "Asm":
        self._word(enc_i(_chk_imm12(imm12, name), reg(rs1), funct3, reg(rd), OP_IMM),
                   "%s %s, %s, %d" % (name, _rn(rd), _rn(rs1), imm12))
        return self

    def addi(self, rd: RegLike, rs1: RegLike, imm12: int) -> "Asm":
        return self._op_imm("addi", 0, rd, rs1, imm12)

    def slti(self, rd: RegLike, rs1: RegLike, imm12: int) -> "Asm":
        return self._op_imm("slti", 2, rd, rs1, imm12)

    def sltiu(self, rd: RegLike, rs1: RegLike, imm12: int) -> "Asm":
        return self._op_imm("sltiu", 3, rd, rs1, imm12)

    def xori(self, rd: RegLike, rs1: RegLike, imm12: int) -> "Asm":
        return self._op_imm("xori", 4, rd, rs1, imm12)

    def ori(self, rd: RegLike, rs1: RegLike, imm12: int) -> "Asm":
        return self._op_imm("ori", 6, rd, rs1, imm12)

    def andi(self, rd: RegLike, rs1: RegLike, imm12: int) -> "Asm":
        return self._op_imm("andi", 7, rd, rs1, imm12)

    # shifts: shamt in imm[4:0], funct7-ish selector in imm[11:5]
    def slli(self, rd: RegLike, rs1: RegLike, shamt: int) -> "Asm":
        self._word(enc_i(_chk_shamt(shamt), reg(rs1), 1, reg(rd), OP_IMM),
                   "slli %s, %s, %d" % (_rn(rd), _rn(rs1), shamt))
        return self

    def srli(self, rd: RegLike, rs1: RegLike, shamt: int) -> "Asm":
        self._word(enc_i(_chk_shamt(shamt), reg(rs1), 5, reg(rd), OP_IMM),
                   "srli %s, %s, %d" % (_rn(rd), _rn(rs1), shamt))
        return self

    def srai(self, rd: RegLike, rs1: RegLike, shamt: int) -> "Asm":
        self._word(enc_i(0x400 | _chk_shamt(shamt), reg(rs1), 5, reg(rd), OP_IMM),
                   "srai %s, %s, %d" % (_rn(rd), _rn(rs1), shamt))
        return self

    # -- loads -------------------------------------------------------------

    def _load(self, name: str, funct3: int, rd: RegLike, off12: int,
              rs1: RegLike) -> "Asm":
        self._word(enc_i(_chk_imm12(off12, name), reg(rs1), funct3, reg(rd), OP_LOAD),
                   "%s %s, %d(%s)" % (name, _rn(rd), off12, _rn(rs1)))
        return self

    def lb(self, rd: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._load("lb", 0, rd, off12, rs1)

    def lh(self, rd: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._load("lh", 1, rd, off12, rs1)

    def lw(self, rd: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._load("lw", 2, rd, off12, rs1)

    def lbu(self, rd: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._load("lbu", 4, rd, off12, rs1)

    def lhu(self, rd: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._load("lhu", 5, rd, off12, rs1)

    # -- stores ------------------------------------------------------------

    def _store(self, name: str, funct3: int, rs2: RegLike, off12: int,
               rs1: RegLike) -> "Asm":
        self._word(enc_s(_chk_imm12(off12, name), reg(rs2), reg(rs1), funct3, OP_STORE),
                   "%s %s, %d(%s)" % (name, _rn(rs2), off12, _rn(rs1)))
        return self

    def sb(self, rs2: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._store("sb", 0, rs2, off12, rs1)

    def sh(self, rs2: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._store("sh", 1, rs2, off12, rs1)

    def sw(self, rs2: RegLike, off12: int, rs1: RegLike) -> "Asm":
        return self._store("sw", 2, rs2, off12, rs1)

    # -- branches ----------------------------------------------------------

    def _branch(self, name: str, funct3: int, rs1: RegLike, rs2: RegLike,
                target: Target) -> "Asm":
        addr = self.pc
        idx = self._word(enc_b(0, reg(rs2), reg(rs1), funct3),
                         "%s %s, %s, %s" % (name, _rn(rs1), _rn(rs2), _tn(target)))
        self.fixups.append(_Fixup("B", len(self.buf) - 4, addr, target, idx,
                                  mnem=name))
        return self

    def beq(self, rs1: RegLike, rs2: RegLike, target: Target) -> "Asm":
        return self._branch("beq", 0, rs1, rs2, target)

    def bne(self, rs1: RegLike, rs2: RegLike, target: Target) -> "Asm":
        return self._branch("bne", 1, rs1, rs2, target)

    def blt(self, rs1: RegLike, rs2: RegLike, target: Target) -> "Asm":
        return self._branch("blt", 4, rs1, rs2, target)

    def bge(self, rs1: RegLike, rs2: RegLike, target: Target) -> "Asm":
        return self._branch("bge", 5, rs1, rs2, target)

    def bltu(self, rs1: RegLike, rs2: RegLike, target: Target) -> "Asm":
        return self._branch("bltu", 6, rs1, rs2, target)

    def bgeu(self, rs1: RegLike, rs2: RegLike, target: Target) -> "Asm":
        return self._branch("bgeu", 7, rs1, rs2, target)

    # -- R-type ------------------------------------------------------------

    def _op_reg(self, name: str, funct7: int, funct3: int, rd: RegLike,
                rs1: RegLike, rs2: RegLike) -> "Asm":
        self._word(enc_r(funct7, reg(rs2), reg(rs1), funct3, reg(rd), OP_REG),
                   "%s %s, %s, %s" % (name, _rn(rd), _rn(rs1), _rn(rs2)))
        return self

    def add(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("add", 0x00, 0, rd, rs1, rs2)

    def sub(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("sub", 0x20, 0, rd, rs1, rs2)

    def sll(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("sll", 0x00, 1, rd, rs1, rs2)

    def slt(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("slt", 0x00, 2, rd, rs1, rs2)

    def sltu(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("sltu", 0x00, 3, rd, rs1, rs2)

    def xor(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("xor", 0x00, 4, rd, rs1, rs2)

    def srl(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("srl", 0x00, 5, rd, rs1, rs2)

    def sra(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("sra", 0x20, 5, rd, rs1, rs2)

    def or_(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("or", 0x00, 6, rd, rs1, rs2)

    def and_(self, rd: RegLike, rs1: RegLike, rs2: RegLike) -> "Asm":
        return self._op_reg("and", 0x00, 7, rd, rs1, rs2)

    # aliases (or/and are Python keywords)
    orr = or_
    andd = and_

    # -- CSR ---------------------------------------------------------------

    def csrrw(self, rd: RegLike, csr: int, rs1: RegLike) -> "Asm":
        self._word(enc_i(_chk_csr(csr), reg(rs1), 1, reg(rd), OP_SYSTEM),
                   "csrrw %s, 0x%03X, %s" % (_rn(rd), csr, _rn(rs1)))
        return self

    def csrrs(self, rd: RegLike, csr: int, rs1: RegLike) -> "Asm":
        self._word(enc_i(_chk_csr(csr), reg(rs1), 2, reg(rd), OP_SYSTEM),
                   "csrrs %s, 0x%03X, %s" % (_rn(rd), csr, _rn(rs1)))
        return self

    def csrrci(self, rd: RegLike, csr: int, uimm5: int) -> "Asm":
        """Immediate form: the rs1 field carries a 5-bit zero-extended uimm."""
        if not 0 <= uimm5 <= 31:
            raise AssemblyError("csrrci: uimm out of range (0..31): %d" % uimm5)
        self._word(enc_i(_chk_csr(csr), uimm5, 7, reg(rd), OP_SYSTEM),
                   "csrrci %s, 0x%03X, %d" % (_rn(rd), csr, uimm5))
        return self

    def rdcycle(self, rd: RegLike) -> "Asm":
        """csrrs rd, cycle(0xC00), x0"""
        return self.csrrs(rd, 0xC00, "zero")

    def rdcycleh(self, rd: RegLike) -> "Asm":
        """csrrs rd, cycleh(0xC80), x0"""
        return self.csrrs(rd, 0xC80, "zero")

    # -- pseudo-instructions ----------------------------------------------

    def nop(self) -> "Asm":
        return self.addi("zero", "zero", 0)

    def mv(self, rd: RegLike, rs: RegLike) -> "Asm":
        return self.addi(rd, rs, 0)

    def li(self, rd: RegLike, imm32: int) -> "Asm":
        """Load any 32-bit constant (signed or unsigned) into rd."""
        v = _u32(imm32)
        sv = _sext(v, 32)
        if -2048 <= sv <= 2047:
            return self.addi(rd, "zero", sv)
        hi, lo = split_hi_lo(v)
        self.lui(rd, hi)
        if lo:
            self.addi(rd, rd, lo)
        return self

    def la(self, rd: RegLike, label: str) -> "Asm":
        """Load the absolute address of `label` into rd (lui + addi pair).

        `org` is fixed at construction, so absolute addressing is exact; the
        pair is emitted unpatched in pass 1 and fixed up in pass 2.
        """
        rdn = reg(rd)
        addr = self.pc
        off = len(self.buf)
        i1 = self._word(enc_u(0, rdn, OP_LUI), "lui %s, %%hi(%s)" % (_rn(rd), label))
        i2 = self._word(enc_i(0, rdn, 0, rdn, OP_IMM),
                        "addi %s, %s, %%lo(%s)" % (_rn(rd), _rn(rd), label))
        self.fixups.append(_Fixup("LA", off, addr, label, i1, i2, rdn, "la"))
        return self

    def j(self, target: Target) -> "Asm":
        return self.jal("zero", target)

    def jr(self, rs: RegLike) -> "Asm":
        return self.jalr("zero", rs, 0)

    def ret(self) -> "Asm":
        return self.jalr("zero", "ra", 0)

    def call(self, target: Target) -> "Asm":
        """Near call: jal ra, target (within +/-1 MiB)."""
        return self.jal("ra", target)

    def beqz(self, rs: RegLike, target: Target) -> "Asm":
        return self.beq(rs, "zero", target)

    def bnez(self, rs: RegLike, target: Target) -> "Asm":
        return self.bne(rs, "zero", target)

    def bltz(self, rs: RegLike, target: Target) -> "Asm":
        return self.blt(rs, "zero", target)

    def bgez(self, rs: RegLike, target: Target) -> "Asm":
        return self.bge(rs, "zero", target)

    def blez(self, rs: RegLike, target: Target) -> "Asm":
        return self.bge("zero", rs, target)

    def bgtz(self, rs: RegLike, target: Target) -> "Asm":
        return self.blt("zero", rs, target)

    def seqz(self, rd: RegLike, rs: RegLike) -> "Asm":
        return self.sltiu(rd, rs, 1)

    def snez(self, rd: RegLike, rs: RegLike) -> "Asm":
        return self.sltu(rd, "zero", rs)

    # -- pass 2 ------------------------------------------------------------

    def _resolve(self, target: Target, mnem: str) -> int:
        if isinstance(target, int):
            return target
        if target not in self.labels:
            raise AssemblyError("unknown label %r referenced by %s" % (target, mnem))
        return self.labels[target]

    def assemble(self) -> bytes:
        """Run pass 2 (label resolution + relocation) and return the image."""
        for f in self.fixups:
            dst = self._resolve(f.target, f.mnem)
            if f.kind == "LA":
                hi, lo = split_hi_lo(dst)
                self._patch(f.off, enc_u(hi, f.rd, OP_LUI))
                self._patch(f.off + 4, enc_i(lo & 0xFFF, f.rd, 0, f.rd, OP_IMM))
                self._items[f.item].text = "lui %s, 0x%05X" % (_xn(f.rd), hi)
                self._items[f.item2].text = ("addi %s, %s, %d   ; = %s (0x%08X)"
                                             % (_xn(f.rd), _xn(f.rd), lo,
                                                f.target, _u32(dst)))
                continue

            off = dst - f.addr
            if off & 1:
                raise AssemblyError("%s: odd branch offset %d to %s"
                                    % (f.mnem, off, _tn(f.target)))
            if f.kind == "B":
                lo_r, hi_r = BRANCH_RANGE
                if not lo_r <= off <= hi_r:
                    raise AssemblyError(
                        "%s: branch to %s out of +/-4KiB range (offset %d)"
                        % (f.mnem, _tn(f.target), off))
                w = self._word_at(f.off) | enc_b(off, 0, 0, 0, 0)
            else:  # 'J'
                lo_r, hi_r = JAL_RANGE
                if not lo_r <= off <= hi_r:
                    raise AssemblyError(
                        "%s: jump to %s out of +/-1MiB range (offset %d)"
                        % (f.mnem, _tn(f.target), off))
                w = self._word_at(f.off) | enc_j(off, 0, 0)
            self._patch(f.off, w)
            self._items[f.item].text += "   ; -> 0x%08X (%+d)" % (_u32(dst), off)
        return bytes(self.buf)

    # -- receipts ----------------------------------------------------------

    def listing(self) -> str:
        """addr / hex word / mnemonic, one line per item (data abbreviated)."""
        out: List[str] = []
        for it in self._items:
            if it.size == 0:                       # label
                out.append("%08X                %s" % (it.addr, it.text))
            elif it.is_data:
                blob = bytes(self.buf[it.off:it.off + it.size])
                out.append("%08X  %-14s %s" % (it.addr, _hex_head(blob), it.text))
            else:
                w = self._word_at(it.off)
                out.append("%08X  %08X       %s" % (it.addr, w, it.text))
        return "\n".join(out)

    def __len__(self) -> int:
        return len(self.buf)

    def __repr__(self) -> str:
        return "<Asm org=0x%08X size=%d labels=%d>" % (
            self.org, len(self.buf), len(self.labels))


# --------------------------------------------------------------------------
# small formatting helpers
# --------------------------------------------------------------------------

def _rn(r: RegLike) -> str:
    """Pretty register name for listings."""
    return _ABI_NAMES[reg(r)]


def _xn(i: int) -> str:
    return _ABI_NAMES[i]


def _tn(t: Target) -> str:
    return t if isinstance(t, str) else "0x%08X" % _u32(t)


def _fmt_db(blob: bytes) -> str:
    if len(blob) <= 8:
        return ".db " + " ".join("%02X" % b for b in blob)
    return (".db " + " ".join("%02X" % b for b in blob[:8]) +
            " ... (%d bytes)" % len(blob))


def _hex_head(blob: bytes) -> str:
    s = "".join("%02X" % b for b in blob[:4])
    return s + ".." if len(blob) > 4 else s


# ==========================================================================
# self-test
# ==========================================================================

if __name__ == "__main__":
    _checks = 0

    def one(method: str, *args, **kw) -> int:
        """Assemble a single instruction at `org` and return its word."""
        a = Asm(kw.pop("org", 0))
        getattr(a, method)(*args, **kw)
        blob = a.assemble()
        assert len(blob) == 4, "%s emitted %d bytes" % (method, len(blob))
        return int.from_bytes(blob, "little")

    def check(method: str, args, expect: int, org: int = 0) -> None:
        global _checks
        got = one(method, *args, org=org)
        assert got == expect, ("%s%r -> 0x%08X, expected 0x%08X"
                               % (method, args, got, expect))
        _checks += 1

    # ---- golden encodings (RV32I spec) ----------------------------------
    GOLDEN = [
        # (method, args, expected word, org)
        ("addi",   ("x1", "x0", 5),          0x00500093, 0),
        ("addi",   ("x2", "x1", -1),         0xFFF08113, 0),
        ("addi",   ("x0", "x0", 0),          0x00000013, 0),   # nop
        ("mv",     ("a0", "a1"),             0x00058513, 0),
        ("slti",   ("x1", "x2", -2048),      0x80012093, 0),
        ("sltiu",  ("x3", "x4", 255),        0x0FF23193, 0),
        ("xori",   ("x5", "x6", -1),         0xFFF34293, 0),
        ("ori",    ("x7", "x8", 15),         0x00F46393, 0),
        ("andi",   ("x9", "x10", 1),         0x00157493, 0),
        ("slli",   ("x1", "x2", 1),          0x00111093, 0),
        ("srli",   ("x1", "x2", 4),          0x00415093, 0),
        ("srai",   ("x1", "x2", 4),          0x40415093, 0),
        ("lui",    ("x5", 0x12345),          0x123452B7, 0),
        ("auipc",  ("x1", 0x1),              0x00001097, 0),
        ("jal",    ("x1", 8),                0x008000EF, 0),
        ("jal",    ("x0", 0),                0xFF9FF06F, 8),   # j -8
        ("call",   (0,),                     0x000000EF, 0),
        ("jalr",   ("x0", "x1", 0),          0x00008067, 0),
        ("ret",    (),                       0x00008067, 0),
        ("jr",     ("t0",),                  0x00028067, 0),
        ("beq",    ("x1", "x2", 8),          0x00208463, 0),
        ("bne",    ("x1", "x2", -4),         0xFE209EE3, 0),  # offset -4
        ("blt",    ("x1", "x2", 4),          0x0020C263, 0),
        ("bge",    ("x1", "x2", 4),          0x0020D263, 0),
        ("bltu",   ("x1", "x2", 4),          0x0020E263, 0),
        ("bgeu",   ("x1", "x2", 4),          0x0020F263, 0),
        ("beqz",   ("a0", 0),                0x00050063, 0),
        ("bltz",   ("x1", 4),                0x0000C263, 0),
        ("bgtz",   ("x1", 4),                0x00104263, 0),  # blt x0, x1, +4
        ("lb",     ("x1", 0, "x2"),          0x00010083, 0),
        ("lh",     ("x1", -2048, "x2"),      0x80011083, 0),
        ("lw",     ("x5", 4, "x6"),          0x00432283, 0),
        ("lbu",    ("x7", 0, "x8"),          0x00044383, 0),
        ("lhu",    ("x2", 2, "x3"),          0x0021D103, 0),
        ("sb",     ("x5", -1, "x6"),         0xFE530FA3, 0),
        ("sh",     ("x1", 2, "x2"),          0x00111123, 0),
        ("sw",     ("x5", 8, "x6"),          0x00532423, 0),
        ("add",    ("x1", "x2", "x3"),       0x003100B3, 0),
        ("sub",    ("x1", "x2", "x3"),       0x403100B3, 0),
        ("sll",    ("x1", "x2", "x3"),       0x003110B3, 0),
        ("slt",    ("x1", "x2", "x3"),       0x003120B3, 0),
        ("sltu",   ("x1", "x2", "x3"),       0x003130B3, 0),
        ("xor",    ("x1", "x2", "x3"),       0x003140B3, 0),
        ("srl",    ("x1", "x2", "x3"),       0x003150B3, 0),
        ("sra",    ("x1", "x2", "x3"),       0x403150B3, 0),
        ("or_",    ("x1", "x2", "x3"),       0x003160B3, 0),
        ("and_",   ("x1", "x2", "x3"),       0x003170B3, 0),
        ("orr",    ("x1", "x2", "x3"),       0x003160B3, 0),
        ("andd",   ("x1", "x2", "x3"),       0x003170B3, 0),
        ("seqz",   ("x1", "x2"),             0x00113093, 0),
        ("snez",   ("x1", "x2"),             0x002030B3, 0),
        ("csrrs",  ("x5", 0xC00, "x0"),      0xC00022F3, 0),
        ("rdcycle", ("a0",),                 0xC0002573, 0),
        ("rdcycleh", ("a0",),                0xC8002573, 0),
        ("csrrw",  ("x0", 0x300, "x1"),      0x30009073, 0),
        ("csrrci", ("x0", 0x300, 8),         0x30047073, 0),
    ]
    for _m, _a, _e, _o in GOLDEN:
        check(_m, _a, _e, _o)

    # ---- ABI name / xN equivalence --------------------------------------
    assert one("addi", "a0", "sp", 16) == one("addi", "x10", "x2", 16)
    assert one("addi", "fp", "s0", 0) == one("addi", "x8", "x8", 0)
    _checks += 2

    # ---- li() semantics: decode the emitted pair -------------------------
    def sim_li(words: List[int]) -> int:
        """Simulate lui/addi (or lone addi/lui) and return the final rd value."""
        rv = 0
        for w in words:
            op = w & 0x7F
            if op == OP_LUI:
                rv = _u32((w >> 12) << 12)
            elif op == OP_IMM:
                assert ((w >> 12) & 7) == 0, "expected addi in li sequence"
                rs1 = (w >> 15) & 0x1F
                base = rv if rs1 != 0 else 0
                rv = _u32(base + _sext(w >> 20, 12))
            else:
                raise AssertionError("unexpected opcode 0x%02X in li" % op)
        return rv

    for val in (0, 1, -1, 0x800, 0x7FF, -2048, -2049, 0xFFFFF800, 0x12345678,
                0xDEADBEEF, 0x80000000, 0x7FFFFFFF, 0xFFFFFFFF, 0xFFFFF7FF,
                0x00001000, 0x00000FFF):
        a = Asm(0x40000000)
        a.li("a0", val)
        blob = a.assemble()
        assert len(blob) in (4, 8), "li(%r) emitted %d bytes" % (val, len(blob))
        words = [int.from_bytes(blob[i:i + 4], "little") for i in range(0, len(blob), 4)]
        got = sim_li(words)
        assert got == _u32(val), "li(0x%08X) -> 0x%08X" % (_u32(val), got)
        _checks += 1

    # li that fits in 12 bits must be a single instruction
    assert len(Asm(0).li("a0", -2048).assemble()) == 4
    assert len(Asm(0).li("a0", 2047).assemble()) == 4
    # low 12 bits zero -> single lui
    assert len(Asm(0).li("a0", 0x80000000).assemble()) == 4
    assert Asm(0).li("a0", 0x80000000).assemble() == (0x80000537).to_bytes(4, "little")
    _checks += 4

    # ---- branch fixups: forward and backward ----------------------------
    a = Asm(0x40380000)
    a.label("loop")               # org+0
    a.addi("a0", "a0", -1)        # off 0
    a.bnez("a0", "loop")          # off 4,  offset = -4
    a.beqz("a0", "done")          # off 8,  offset = +8
    a.nop()                       # off 12
    a.label("done")               # org+16
    a.ret()                       # off 16
    img = a.assemble()
    w = lambda i: int.from_bytes(img[i:i + 4], "little")
    # bnez a0, loop  == bne a0, x0, -4
    assert w(4) == 0xFE051EE3, "backward branch 0x%08X" % w(4)
    # beqz a0, done  == beq a0, x0, +8
    assert w(8) == 0x00050463, "forward branch 0x%08X" % w(8)
    _checks += 2

    # ---- jal fixup over a label -----------------------------------------
    a = Asm(0)
    a.j("skip")
    a.nop()
    a.label("skip")
    a.ret()
    img = a.assemble()
    assert int.from_bytes(img[0:4], "little") == 0x0080006F, "j +8"
    _checks += 1

    # ---- la() absolute address ------------------------------------------
    ORG = 0x40380000
    a = Asm(ORG)
    a.la("a0", "msg")             # 8 bytes
    a.ret()                       # 4 bytes -> msg at ORG+12
    a.label("msg")
    a.db(b"hi TensorCollapse\x00")
    img = a.assemble()
    pair = [int.from_bytes(img[i:i + 4], "little") for i in (0, 4)]
    assert sim_li(pair) == ORG + 12, "la -> 0x%08X" % sim_li(pair)
    assert img[12:14] == b"hi"
    _checks += 2

    # la with a low half whose bit 11 is set (exercises the +0x800 carry)
    for base in (0x40380800, 0x40380FFF, 0x400007FF, 0xFFFFF000):
        a = Asm(base)
        a.la("a0", "here")
        a.label("here")
        img = a.assemble()
        pair = [int.from_bytes(img[i:i + 4], "little") for i in (0, 4)]
        assert sim_li(pair) == _u32(base + 8), "la base 0x%08X" % base
        _checks += 1

    # ---- data directives -------------------------------------------------
    a = Asm(0x1000)
    a.db(b"\x01\x02")
    a.align(4, fill=0xFF)
    a.dw(0xCAFEBABE)
    a.space(3)
    img = a.assemble()
    assert img == b"\x01\x02\xFF\xFF\xBE\xBA\xFE\xCA\x00\x00\x00", img.hex()
    assert a.pc == 0x1000 + 11
    _checks += 2

    # ---- error paths -----------------------------------------------------
    def expect_err(fn, needle: str) -> None:
        global _checks
        try:
            fn()
        except AssemblyError as e:
            assert needle in str(e), "message %r lacks %r" % (str(e), needle)
            _checks += 1
        else:
            raise AssertionError("expected AssemblyError containing %r" % needle)

    def dup():
        a = Asm(0)
        a.label("x")
        a.label("x")
    expect_err(dup, "duplicate label")

    def unknown():
        a = Asm(0)
        a.beqz("a0", "nowhere")
        a.assemble()
    expect_err(unknown, "nowhere")

    def unknown_la():
        a = Asm(0)
        a.la("a0", "ghost")
        a.assemble()
    expect_err(unknown_la, "ghost")

    def branch_far():
        a = Asm(0)
        a.beq("x1", "x2", 5000)
        a.assemble()
    expect_err(branch_far, "4KiB")

    def branch_far_label():
        a = Asm(0)
        a.beqz("a0", "far")
        a.space(4100)
        a.label("far")
        a.nop()
        a.assemble()
    expect_err(branch_far_label, "far")

    def jal_far():
        a = Asm(0)
        a.jal("ra", 1 << 20)
        a.assemble()
    expect_err(jal_far, "1MiB")

    def odd_branch():
        a = Asm(0)
        a.beq("x1", "x2", 3)
        a.assemble()
    expect_err(odd_branch, "odd branch offset")

    expect_err(lambda: Asm(0).addi("x1", "x2", 2048), "out of range")
    expect_err(lambda: Asm(0).addi("x1", "x2", -2049), "out of range")
    expect_err(lambda: Asm(0).slli("x1", "x2", 32), "shift amount")
    expect_err(lambda: Asm(0).lw("x1", 4096, "x2"), "out of range")
    expect_err(lambda: Asm(0).csrrs("x1", 0x1000, "x0"), "CSR")
    expect_err(lambda: Asm(0).csrrci("x1", 0x300, 32), "uimm")
    expect_err(lambda: Asm(0).addi("q7", "x2", 0), "unknown register")
    expect_err(lambda: Asm(0).lui("x1", 1 << 20), "out of range")
    expect_err(lambda: Asm(0).space(-1), "negative size")
    expect_err(lambda: Asm(0).align(0), "bad alignment")

    # branch exactly at the range boundary must succeed
    Asm(0).beq("x1", "x2", 4094).assemble()
    Asm(4096).beq("x1", "x2", 0).assemble()
    Asm(0).jal("ra", (1 << 20) - 2).assemble()
    _checks += 3

    # ---- listing smoke test ---------------------------------------------
    a = Asm(0x40380000)
    a.label("start")
    a.li("a0", 0xDEADBEEF)
    a.la("a1", "table")
    a.lw("a2", 0, "a1")
    a.bnez("a2", "start")
    a.rdcycle("a3")
    a.ret()
    a.align(16)
    a.label("table")
    a.db(bytes(range(20)))
    a.assemble()
    txt = a.listing()
    assert "start:" in txt and "table:" in txt and "... (20 bytes)" in txt
    assert "rdcycle" not in txt and "csrrs a3, 0xC00, zero" in txt
    _checks += 1

    print(a.listing())
    print()
    print("rv32_emit self-test OK -- %d checks passed" % _checks)
