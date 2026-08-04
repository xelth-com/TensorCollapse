#!/usr/bin/env python3
"""
synth_inbody.py -- TC_RESPONDER/1 designed decoder: schema -> RV32I opcodes.

The fourth lowering path of the TensorCollapse coreboard experiment: the eGym
OpenProtocol device-side responder (InBody 270S dialect) synthesized directly
to machine code by this Python module. No GCC / LLVM / rustc anywhere: the
instruction bytes come from scripts/rv32_emit.py, the ESP load_ram image is
assembled byte-by-byte here (format recon'd from esptool 5.2.0 bin_image.py,
which parses but never verifies checksum/sha).

Ground truth being cloned (read-only oracle, byte-exact):
  C:/Users/Dmytro/xelixir/egym_emulator/main/protocol_framer.c
  C:/Users/Dmytro/xelixir/egym_emulator/main/device_model.c
  vR field content: firmware/synth/inbody_responder/vr_table.json (extracted
  from the emulator's generated vr_table_gen.c, 765 fields / 95 populated).

Levels are schema instances, not code forks: the decoder emits only what the
schema demands (L0 poll-const ... L3 full 9-command clone).

Usage:
  python scripts/synth_inbody.py --level 3 [--measure-ms 20000] [--out DIR]
"""

import argparse
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rv32_emit import Asm  # noqa: E402

DECODER_VERSION = "tc-designed-rv32/1.0"
SCHEMA_VERSION = "TC_RESPONDER/1"

HERE = os.path.dirname(os.path.abspath(__file__))
ART_DIR = os.path.join(HERE, "..", "firmware", "synth", "inbody_responder")
VR_TABLE_JSON = os.path.join(ART_DIR, "vr_table.json")

# ------------------------------------------------------------------ target ---
# ESP32-S31 coreboard, esptool --no-stub load_ram path (hardware-verified by
# path C).  The simulator models these exact addresses, so the simulated binary
# is byte-identical to the shipped one.

S31 = dict(
    name="esp32s31-coreboard",
    load_addr=0x2F010000,          # HP SRAM, proven entry of path C
    bss_addr=0x2F020000,
    stack_top=0x2F050000,
    uart_base=0x2038A000,
    clkrst_uart0=0x20587088,       # HP_SYS_CLKRST_UART0_CTRL0_REG
    cycles_per_ms=40000,           # CPU @ XTAL 40 MHz, confirmed on silicon
    clkdiv_19200=0x00500823,       # CLKDIV=2083 FRAG=5 @ XTAL -> 19199.99 Bd
)

# UART register offsets (S31 = C5/C6/P4 IP generation, REG_UPDATE at +0x98)
U_FIFO = 0x00
U_INT_CLR = 0x10
U_CLKDIV = 0x14
U_STATUS = 0x1C      # RXFIFO_CNT (0xFF,0)  TXFIFO_CNT (0xFF,16)
U_CONF0 = 0x20       # BIT_NUM (3,2)=8b STOP (3,4)=1  RXFIFO_RST b22 TXFIFO_RST b23
U_AFIFO = 0x90       # TX_AFIFO_EMPTY b1
U_UPDATE = 0x98      # REG_UPDATE b0 (self-clearing)

STX, ETX, ESC = 0x02, 0x03, 0x1B

# ------------------------------------------------------------------ schemas --


def make_schema(level, measure_ms=20000):
    s = {
        "schema": SCHEMA_VERSION,
        "protocol": "egym-openprotocol-thin",
        "level": level,
        "uart": {"baud": 19200, "frame": "8N1"},
        "framing": {"stx": STX, "etx": ETX, "esc": ESC,
                    "rx_cap": 4096, "kept_fields": 4},
    }
    if level == 0:
        s["states"] = ["id_input"]
        s["commands"] = {"sR": "status"}
        return s
    s["states"] = ["idle", "id_input", "measuring", "result"]
    s["timers_ms"] = {"idle_to_id_input": 1000, "measure": measure_ms,
                      "result_timeout": 60000}
    if level == 1:
        s["commands"] = {"sR": "status"}
        return s
    s["commands"] = {"sR": "status", "vU": "user_record"}
    s["validation"] = {"sex": ["M", "F"], "height": [50.0, 300.0],
                       "age": [0.0, 150.0], "id_max": 19}
    if level == 2:
        return s
    s["commands"].update({"vR": "result", "vI": "id_only", "lO": "ack",
                          "sK": "ack", "kR": "weight", "wR": "set_id",
                          "tR": "set_clock"})
    s["defaults"] = {"sex": "M", "height": 169.1, "age": 43.0,
                     "vi_height": 170.0, "vi_age": 30.0, "weight_kg": 70.2}
    s["rtc_boot"] = "2026-08-04T12:00:00"
    s["vr"] = {"field_count": 765,
               "dynamic_indices": {"1": "id", "2": "sex", "3": "height",
                                   "4": "age", "6": "date", "7": "time"},
               "table": "vr_table.json"}
    return s


# ------------------------------------------------------- BSS memory layout ---
# All small state is gp-relative (gp = bss_addr); big buffers via la.

V = dict(
    STATE=0, DL_ON=4, DEADLINE=8, NEXT_ST=12,
    MS=16, CYC_ACC=20, LAST_LO=24, LAST_HI=28, MSACC=32,
    SEC=36, MIN=40, HOUR=44, DAY=48, MON=52, YEAR=56,
    UVALID=60, USEX=64, UHT=68, UAGE=72, UID=76,          # UID: 20 bytes
    INFRAME=96, RXLEN=100, NFIELDS=104,
    FOFF=108, FLEN=124,                                    # 4 words each
    RING_W=140, RING_R=144,
    FMT=148,                                               # 48-byte scratch
    SCRA=196, SCRB=200, CUR=204, TRP=208, TRL=212,
    TRV=216,                                               # 6 words
    DIGBUF=240,                                            # 10 bytes
)
RING_OFF = 256
RXBUF_OFF = RING_OFF + 4096
BSS_SIZE = RXBUF_OFF + 4096


# ------------------------------------------------------------- the decoder --


def emit_program(schema, tgt=S31):
    lvl = schema["level"]
    cmds = schema["commands"]
    has_timers = "timers_ms" in schema
    has_vu = "vU" in cmds
    has_vr = "vR" in cmds
    has_misc = "kR" in cmds
    has_rtc = "rtc_boot" in schema
    has_split = has_vu or has_misc
    measure_ms = schema.get("timers_ms", {}).get("measure", 20000)

    if has_vr:
        with open(VR_TABLE_JSON, encoding="utf-8") as fh:
            vrt = json.load(fh)
        vals = vrt["values"]
        assert len(vals) == 765
        # chunk0 = STX 'd' field0;  chunk1 = field5;  chunk2 = fields 8..764 + ETX
        vrc0 = bytes([STX, 0x64]) + vals[0].encode("latin1") + bytes([ESC])
        vrc1 = vals[5].encode("latin1") + bytes([ESC])
        vrc2 = b"".join(v.encode("latin1") + bytes([ESC])
                        for v in vals[8:765]) + bytes([ETX])

    a = Asm(tgt["load_addr"])
    RING = tgt["bss_addr"] + RING_OFF
    RXBUF = tgt["bss_addr"] + RXBUF_OFF

    def gv(name):                     # gp-relative var offset
        return V[name]

    # ---------------------------------------------------------------- boot --
    a.label("boot")
    a.li("sp", tgt["stack_top"])
    a.li("gp", tgt["bss_addr"])
    # zero .bss (load_ram transfers only the image; path-C-proven necessity)
    a.mv("t0", "gp")
    a.li("t1", tgt["bss_addr"] + BSS_SIZE)
    a.label("bz")
    a.sw("zero", 0, "t0")
    a.addi("t0", "t0", 4)
    a.bltu("t0", "t1", "bz")
    a.li("tp", tgt["uart_base"])

    # --- UART0 -> 19200 8N1 (sequence per S31 recon; ROM left UART0 alive) --
    # 0. drain ROM/esptool tail at the old baud: TXFIFO empty + AFIFO empty
    a.label("u_drain1")
    a.lw("t0", U_STATUS, "tp")
    a.srli("t0", "t0", 16)
    a.andi("t0", "t0", 0xFF)
    a.bnez("t0", "u_drain1")
    a.label("u_drain2")
    a.lw("t0", U_AFIFO, "tp")
    a.andi("t0", "t0", 2)              # TX_AFIFO_EMPTY
    a.beqz("t0", "u_drain2")
    #    + one character time of settle (~87us @115200): counted delay
    a.li("t0", 8000)
    a.label("u_settle")
    a.addi("t0", "t0", -1)
    a.bnez("t0", "u_settle")
    # 1. source = XTAL 40 MHz, pre-divider 1, keep enables
    a.li("t1", tgt["clkrst_uart0"])
    a.lw("t0", 0, "t1")
    a.li("t2", (0x3 << 5) | (0xFF << 8) | (0xFF << 16) | (0xFF << 24))
    a.xori("t2", "t2", -1) if False else None  # (kept explicit below)
    a.li("t3", 0xFFFFFFFF ^ ((0x3 << 5) | (0xFF << 8) | (0xFF << 16) | (0xFF << 24)))
    a.and_("t0", "t0", "t3")
    a.li("t3", (1 << 0) | (1 << 1) | (1 << 7))
    a.or_("t0", "t0", "t3")
    a.sw("t0", 0, "t1")
    # 2. divisor for 19200 @ XTAL
    a.li("t0", tgt["clkdiv_19200"])
    a.sw("t0", U_CLKDIV, "tp")
    # 3. 8N1, no flow/inversion/autobaud/loopback
    a.lw("t0", U_CONF0, "tp")
    clr = ((1 << 0) | (1 << 1) | (0x3 << 2) | (0x3 << 4) | (1 << 12) |
           (1 << 13) | (1 << 14) | (1 << 15) | (1 << 16) | (1 << 19))
    a.li("t3", 0xFFFFFFFF ^ clr)
    a.and_("t0", "t0", "t3")
    a.li("t3", (3 << 2) | (1 << 4))
    a.or_("t0", "t0", "t3")
    a.sw("t0", U_CONF0, "tp")

    def reg_update(tag):
        a.li("t0", 1)
        a.sw("t0", U_UPDATE, "tp")
        a.label("upd_%s" % tag)
        a.lw("t0", U_UPDATE, "tp")
        a.andi("t0", "t0", 1)
        a.bnez("t0", "upd_%s" % tag)

    reg_update("baud")
    # 5. flush both FIFOs; every _SYNC edge needs its own REG_UPDATE
    for i, bit in enumerate((22, 23)):
        a.lw("t1", U_CONF0, "tp")
        a.li("t2", 1 << bit)
        a.or_("t1", "t1", "t2")
        a.sw("t1", U_CONF0, "tp")
        reg_update("fr%da" % i)
        a.lw("t1", U_CONF0, "tp")
        a.li("t2", 0xFFFFFFFF ^ (1 << bit))
        a.and_("t1", "t1", "t2")
        a.sw("t1", U_CONF0, "tp")
        reg_update("fr%db" % i)
    # 6. stale interrupt flags
    a.li("t0", 0x7FFFF)
    a.sw("t0", U_INT_CLR, "tp")

    # --- state / clock init --------------------------------------------------
    if has_rtc:
        for name, val in (("YEAR", 2026), ("MON", 8), ("DAY", 4),
                          ("HOUR", 12), ("MIN", 0), ("SEC", 0)):
            a.li("t0", val)
            a.sw("t0", gv(name), "gp")
    if has_timers:
        a.call("read_cyc64")
        a.sw("a0", gv("LAST_LO"), "gp")
        a.sw("a1", gv("LAST_HI"), "gp")
        a.li("a0", 0)
        a.call("goto_state")           # boot -> state 0, 1000 ms -> state 1
    else:
        a.li("t0", 1)                  # L0: pinned to ID-INPUT
        a.sw("t0", gv("STATE"), "gp")

    # ------------------------------------------------------------ main loop --
    a.label("mainloop")
    if has_timers:
        a.call("tick_clock")
        a.lw("t0", gv("DL_ON"), "gp")
        a.beqz("t0", "ml_rx")
        a.lw("t1", gv("MS"), "gp")
        a.lw("t2", gv("DEADLINE"), "gp")
        a.sub("t3", "t1", "t2")
        a.bltz("t3", "ml_rx")          # wrap-safe signed compare
        a.sw("zero", gv("DL_ON"), "gp")
        a.lw("a0", gv("NEXT_ST"), "gp")
        a.call("goto_state")
    a.label("ml_rx")
    a.call("drain_hw")
    a.label("ml_ring")
    a.lw("t0", gv("RING_R"), "gp")
    a.lw("t1", gv("RING_W"), "gp")
    a.beq("t0", "t1", "mainloop")
    a.la("t2", RING)
    a.add("t2", "t2", "t0")
    a.lbu("a0", 0, "t2")
    a.addi("t0", "t0", 1)
    a.li("t3", 4096)
    a.bne("t0", "t3", "ml_nw")
    a.li("t0", 0)
    a.label("ml_nw")
    a.sw("t0", gv("RING_R"), "gp")
    a.call("framer_byte")
    a.j("ml_ring")

    # --------------------------------------------------------- subroutines --
    if has_timers:
        a.label("read_cyc64")
        a.label("rc_retry")
        a.rdcycleh("a1")
        a.rdcycle("a0")
        a.rdcycleh("t0")
        a.bne("a1", "t0", "rc_retry")
        a.ret()

        a.label("tick_clock")
        a.addi("sp", "sp", -16)
        a.sw("ra", 12, "sp")
        a.call("read_cyc64")
        a.lw("t0", gv("LAST_LO"), "gp")
        a.sub("t2", "a0", "t0")        # 32-bit delta (stalls >107 s impossible)
        a.sw("a0", gv("LAST_LO"), "gp")
        a.sw("a1", gv("LAST_HI"), "gp")
        a.lw("t5", gv("CYC_ACC"), "gp")
        a.add("t5", "t5", "t2")
        a.li("t6", tgt["cycles_per_ms"] * 1000)
        a.li("a2", 0)
        a.label("tc_t1")
        a.bltu("t5", "t6", "tc_t2p")
        a.sub("t5", "t5", "t6")
        a.addi("a2", "a2", 1000)
        a.j("tc_t1")
        a.label("tc_t2p")
        a.li("t6", tgt["cycles_per_ms"])
        a.label("tc_t2")
        a.bltu("t5", "t6", "tc_done")
        a.sub("t5", "t5", "t6")
        a.addi("a2", "a2", 1)
        a.j("tc_t2")
        a.label("tc_done")
        a.sw("t5", gv("CYC_ACC"), "gp")
        a.beqz("a2", "tc_ret")
        a.lw("t0", gv("MS"), "gp")
        a.add("t0", "t0", "a2")
        a.sw("t0", gv("MS"), "gp")
        if has_rtc:
            a.lw("t0", gv("MSACC"), "gp")
            a.add("t0", "t0", "a2")
            a.sw("t0", gv("MSACC"), "gp")
            a.label("tc_rtc")
            a.lw("t0", gv("MSACC"), "gp")
            a.li("t1", 1000)
            a.bltu("t0", "t1", "tc_ret")
            a.sub("t0", "t0", "t1")
            a.sw("t0", gv("MSACC"), "gp")
            a.call("rtc_tick_sec")
            a.j("tc_rtc")
        a.label("tc_ret")
        a.lw("ra", 12, "sp")
        a.addi("sp", "sp", 16)
        a.ret()

        a.label("goto_state")
        a.sw("a0", gv("STATE"), "gp")
        a.sw("zero", gv("DL_ON"), "gp")
        a.beqz("a0", "gs0")
        a.li("t0", 2)
        a.beq("a0", "t0", "gs2")
        a.li("t0", 3)
        a.beq("a0", "t0", "gs3")
        a.ret()
        a.label("gs0")
        a.lw("t1", gv("MS"), "gp")
        a.addi("t1", "t1", 1000)       # POST_RESULT_IDLE_MS (also power-on)
        a.li("t2", 1)
        a.j("gs_set")
        a.label("gs2")
        a.lw("t1", gv("MS"), "gp")
        a.li("t3", measure_ms)
        a.add("t1", "t1", "t3")
        a.li("t2", 3)
        a.j("gs_set")
        a.label("gs3")
        a.lw("t1", gv("MS"), "gp")
        a.li("t3", 60000)              # RESULT_TIMEOUT_MS
        a.add("t1", "t1", "t3")
        a.li("t2", 0)
        a.label("gs_set")
        a.sw("t1", gv("DEADLINE"), "gp")
        a.sw("t2", gv("NEXT_ST"), "gp")
        a.li("t3", 1)
        a.sw("t3", gv("DL_ON"), "gp")
        a.ret()

    if has_rtc:
        a.label("rtc_tick_sec")
        a.lw("t0", gv("SEC"), "gp")
        a.addi("t0", "t0", 1)
        a.li("t1", 60)
        a.blt("t0", "t1", "rt_ssec")
        a.sw("zero", gv("SEC"), "gp")
        a.lw("t0", gv("MIN"), "gp")
        a.addi("t0", "t0", 1)
        a.blt("t0", "t1", "rt_smin")
        a.sw("zero", gv("MIN"), "gp")
        a.lw("t0", gv("HOUR"), "gp")
        a.addi("t0", "t0", 1)
        a.li("t1", 24)
        a.blt("t0", "t1", "rt_shour")
        a.sw("zero", gv("HOUR"), "gp")
        # day rollover
        a.lw("t0", gv("DAY"), "gp")
        a.addi("t0", "t0", 1)
        a.lw("t2", gv("MON"), "gp")
        a.li("t3", 1)
        a.blt("t2", "t3", "rt_dim31")
        a.li("t3", 12)
        a.blt("t3", "t2", "rt_dim31")
        a.la("t4", "dim_table")
        a.add("t4", "t4", "t2")
        a.lbu("t5", -1, "t4")          # dim[mon-1]
        a.li("t3", 2)
        a.bne("t2", "t3", "rt_havedim")
        a.lw("t6", gv("YEAR"), "gp")
        a.andi("a2", "t6", 3)
        a.bnez("a2", "rt_havedim")     # y%4 != 0
        a.mv("a3", "t6")
        a.li("a4", 100)
        a.label("rt_m100")
        a.bltu("a3", "a4", "rt_m100d")
        a.sub("a3", "a3", "a4")
        a.j("rt_m100")
        a.label("rt_m100d")
        a.bnez("a3", "rt_leap")        # y%100 != 0 -> leap
        a.mv("a3", "t6")
        a.li("a4", 400)
        a.label("rt_m400")
        a.bltu("a3", "a4", "rt_m400d")
        a.sub("a3", "a3", "a4")
        a.j("rt_m400")
        a.label("rt_m400d")
        a.bnez("a3", "rt_havedim")     # y%400 != 0 -> not leap
        a.label("rt_leap")
        a.addi("t5", "t5", 1)
        a.j("rt_havedim")
        a.label("rt_dim31")
        a.li("t5", 31)
        a.label("rt_havedim")
        a.bge("t5", "t0", "rt_sday")   # day <= dim
        a.li("t0", 1)
        a.sw("t0", gv("DAY"), "gp")
        a.lw("t0", gv("MON"), "gp")
        a.addi("t0", "t0", 1)
        a.li("t1", 12)
        a.bge("t1", "t0", "rt_smon")
        a.li("t0", 1)
        a.sw("t0", gv("MON"), "gp")
        a.lw("t0", gv("YEAR"), "gp")
        a.addi("t0", "t0", 1)
        a.sw("t0", gv("YEAR"), "gp")
        a.ret()
        a.label("rt_smon")
        a.sw("t0", gv("MON"), "gp")
        a.ret()
        a.label("rt_sday")
        a.sw("t0", gv("DAY"), "gp")
        a.ret()
        a.label("rt_shour")
        a.sw("t0", gv("HOUR"), "gp")
        a.ret()
        a.label("rt_smin")
        a.sw("t0", gv("MIN"), "gp")
        a.ret()
        a.label("rt_ssec")
        a.sw("t0", gv("SEC"), "gp")
        a.ret()

    # RX hardware FIFO -> software ring (also pumped while TX spins, so a
    # frame arriving during the ~0.9 s vR transmission is not lost).
    a.label("drain_hw")
    a.lw("t0", U_STATUS, "tp")
    a.andi("t0", "t0", 0xFF)
    a.beqz("t0", "dh_ret")
    a.la("t4", RING)
    a.label("dh_loop")
    a.lw("t1", U_FIFO, "tp")           # FIFO: 32-bit access ONLY
    a.andi("t1", "t1", 0xFF)
    a.lw("t2", gv("RING_W"), "gp")
    a.lw("t3", gv("RING_R"), "gp")
    a.addi("t5", "t2", 1)
    a.li("t6", 4096)
    a.bne("t5", "t6", "dh_nw")
    a.li("t5", 0)
    a.label("dh_nw")
    a.beq("t5", "t3", "dh_full")       # ring full: drop byte
    a.add("t6", "t4", "t2")
    a.sb("t1", 0, "t6")
    a.sw("t5", gv("RING_W"), "gp")
    a.label("dh_full")
    a.addi("t0", "t0", -1)
    a.bnez("t0", "dh_loop")
    a.label("dh_ret")
    a.ret()

    # tx_byte(a2) -- preserves a0/a1
    a.label("tx_byte")
    a.addi("sp", "sp", -16)
    a.sw("ra", 12, "sp")
    a.label("txb_spin")
    a.lw("t0", U_STATUS, "tp")
    a.srli("t0", "t0", 16)
    a.andi("t0", "t0", 0xFF)
    a.li("t1", 120)                    # FIFO depth 128
    a.bltu("t0", "t1", "txb_ok")
    a.call("drain_hw")
    a.j("txb_spin")
    a.label("txb_ok")
    a.sw("a2", U_FIFO, "tp")
    a.lw("ra", 12, "sp")
    a.addi("sp", "sp", 16)
    a.ret()

    a.label("tx_buf")                  # (a0 ptr, a1 len)
    a.addi("sp", "sp", -16)
    a.sw("ra", 12, "sp")
    a.beqz("a1", "txf_done")
    a.label("txf_loop")
    a.lbu("a2", 0, "a0")
    a.call("tx_byte")
    a.addi("a0", "a0", 1)
    a.addi("a1", "a1", -1)
    a.bnez("a1", "txf_loop")
    a.label("txf_done")
    a.lw("ra", 12, "sp")
    a.addi("sp", "sp", 16)
    a.ret()

    if has_vr:
        a.label("tx_field")            # (a0 ptr, a1 len) + trailing ESC
        a.addi("sp", "sp", -16)
        a.sw("ra", 12, "sp")
        a.call("tx_buf")
        a.li("a2", ESC)
        a.call("tx_byte")
        a.lw("ra", 12, "sp")
        a.addi("sp", "sp", 16)
        a.ret()

    # ------------------------------------------------------------- framer ---
    a.label("framer_byte")             # (a0 byte)
    a.li("t0", STX)
    a.beq("a0", "t0", "fb_stx")
    a.lw("t1", gv("INFRAME"), "gp")
    a.beqz("t1", "fb_ret")
    a.li("t0", ETX)
    a.beq("a0", "t0", "fb_etx")
    a.lw("t2", gv("RXLEN"), "gp")
    a.li("t3", 4096)
    a.bgeu("t2", "t3", "fb_ret")       # overflow: excess dropped (ref parses
    a.la("t4", RXBUF)                  # only the kept 4096 anyway)
    a.add("t4", "t4", "t2")
    a.sb("a0", 0, "t4")
    a.addi("t2", "t2", 1)
    a.sw("t2", gv("RXLEN"), "gp")
    a.label("fb_ret")
    a.ret()
    a.label("fb_stx")                  # mid-frame STX restarts
    a.li("t1", 1)
    a.sw("t1", gv("INFRAME"), "gp")
    a.sw("zero", gv("RXLEN"), "gp")
    a.ret()
    a.label("fb_etx")
    a.addi("sp", "sp", -16)
    a.sw("ra", 12, "sp")
    a.call("deliver")
    a.sw("zero", gv("INFRAME"), "gp")
    a.sw("zero", gv("RXLEN"), "gp")
    a.lw("ra", 12, "sp")
    a.addi("sp", "sp", 16)
    a.ret()

    if has_split:
        a.label("split_fields")
        a.li("t0", 0)                  # kept fields
        a.lw("t4", gv("RXLEN"), "gp")
        a.li("t2", 0)                  # start = prev ESC index (0 = none)
        a.li("t3", 1)                  # i
        a.la("t5", RXBUF)
        a.label("sf_loop")
        a.bgeu("t3", "t4", "sf_end")
        a.add("t6", "t5", "t3")
        a.lbu("t6", 0, "t6")
        a.li("a1", ESC)
        a.bne("t6", "a1", "sf_next")
        a.sub("a2", "t3", "t2")        # flen = i - 1 - start
        a.addi("a2", "a2", -1)
        a.addi("a3", "t2", 1)          # fstart = start + 1
        a.li("a4", 4)
        a.bgeu("t0", "a4", "sf_nostore")
        a.slli("a5", "t0", 2)
        a.add("a6", "gp", "a5")
        a.sw("a3", gv("FOFF"), "a6")
        a.sw("a2", gv("FLEN"), "a6")
        a.addi("t0", "t0", 1)
        a.label("sf_nostore")
        a.mv("t2", "t3")
        a.label("sf_next")
        a.addi("t3", "t3", 1)
        a.j("sf_loop")
        a.label("sf_end")
        a.sw("t0", gv("NFIELDS"), "gp")
        a.ret()

    # ------------------------------------------------------------ deliver ---
    a.label("deliver")
    a.addi("sp", "sp", -16)
    a.sw("ra", 12, "sp")
    a.lw("t0", gv("RXLEN"), "gp")
    a.beqz("t0", "d_ret")              # STX ETX: no command byte, drop
    if has_split:
        a.call("split_fields")
    a.la("t1", RXBUF)
    a.lbu("t2", 0, "t1")
    a.li("t3", 0x63)
    a.beq("t2", "t3", "h_sr")
    if has_vu:
        a.li("t3", 0x75)
        a.beq("t2", "t3", "h_vu")
    if has_vr:
        a.li("t3", 0x64)
        a.beq("t2", "t3", "h_vr")
    if has_misc:
        for byte, lbl in ((0x69, "h_vi"), (0x6C, "h_lo"), (0x73, "h_sk"),
                          (0x6B, "h_kr"), (0x77, "h_wr"), (0x74, "h_tr")):
            a.li("t3", byte)
            a.beq("t2", "t3", lbl)
    a.j("d_ret")                       # unknown command: total silence

    # ---- sR: 02 63 <'0'+state> 1B 03
    a.label("h_sr")
    a.lw("t0", gv("STATE"), "gp")
    a.addi("t0", "t0", 0x30)
    a.li("t1", STX)
    a.sb("t1", gv("FMT") + 0, "gp")
    a.li("t1", 0x63)
    a.sb("t1", gv("FMT") + 1, "gp")
    a.sb("t0", gv("FMT") + 2, "gp")
    a.li("t1", ESC)
    a.sb("t1", gv("FMT") + 3, "gp")
    a.li("t1", ETX)
    a.sb("t1", gv("FMT") + 4, "gp")
    a.addi("a0", "gp", gv("FMT"))
    a.li("a1", 5)
    a.call("tx_buf")
    a.j("d_ret")

    if has_vu:
        # ---- vU: gate state 1; sex/height/age validation; ACK + measuring
        a.label("h_vu")
        a.lw("t0", gv("STATE"), "gp")
        a.li("t1", 1)
        a.bne("t0", "t1", "d_ret")     # out of state: total silence
        # sex = field[1]: exactly "M" or "F" as C string
        a.lw("t2", gv("NFIELDS"), "gp")
        a.li("t3", 2)
        a.blt("t2", "t3", "vu_sexbad")
        a.lw("t4", gv("FLEN") + 4, "gp")
        a.beqz("t4", "vu_sexbad")
        a.lw("t5", gv("FOFF") + 4, "gp")
        a.la("t6", RXBUF)
        a.add("t6", "t6", "t5")
        a.lbu("a0", 0, "t6")
        a.li("t3", 0x4D)               # 'M'
        a.beq("a0", "t3", "vu_sex1")
        a.li("t3", 0x46)               # 'F'
        a.beq("a0", "t3", "vu_sex1")
        a.j("vu_sexbad")
        a.label("vu_sex1")
        a.li("t3", 1)
        a.beq("t4", "t3", "vu_sexok")
        a.lbu("a1", 1, "t6")           # "M\0..." passes like C's sex[1]=='\0'
        a.beqz("a1", "vu_sexok")
        a.label("vu_sexbad")
        a.li("a0", 1)
        a.j("vu_err")
        a.label("vu_sexok")
        # height = field[2]: atof-in-[50.0,300.0] as exact hundredths+sticky
        a.lw("t2", gv("NFIELDS"), "gp")
        a.li("t3", 3)
        a.blt("t2", "t3", "vu_ht_e")
        a.lw("a0", gv("FOFF") + 8, "gp")
        a.la("t5", RXBUF)
        a.add("a0", "a0", "t5")
        a.lw("a1", gv("FLEN") + 8, "gp")
        a.j("vu_ht_p")
        a.label("vu_ht_e")
        a.li("a0", 0)
        a.li("a1", 0)
        a.label("vu_ht_p")
        a.call("parse_num")            # a0 hundredths, a1 neg, a2 sticky
        a.bnez("a1", "vu_htbad")
        a.li("t0", 5000)
        a.bltu("a0", "t0", "vu_htbad")
        a.li("t0", 30000)
        a.bltu("t0", "a0", "vu_htbad")
        a.bne("a0", "t0", "vu_htok")
        a.beqz("a2", "vu_htok")        # ==300.00 with dropped digits: > 300.0
        a.label("vu_htbad")
        a.li("a0", 2)
        a.j("vu_err")
        a.label("vu_htok")
        a.call("hund_to_tenths")
        a.sw("a0", gv("SCRA"), "gp")
        # age = field[3]: atof-in-[0.0,150.0]; "" -> 0.0 -> accepted
        a.lw("t2", gv("NFIELDS"), "gp")
        a.li("t3", 4)
        a.blt("t2", "t3", "vu_age_e")
        a.lw("a0", gv("FOFF") + 12, "gp")
        a.la("t5", RXBUF)
        a.add("a0", "a0", "t5")
        a.lw("a1", gv("FLEN") + 12, "gp")
        a.j("vu_age_p")
        a.label("vu_age_e")
        a.li("a0", 0)
        a.li("a1", 0)
        a.label("vu_age_p")
        a.call("parse_num")
        a.beqz("a1", "vu_age_pos")
        a.bnez("a0", "vu_agebad")      # negative nonzero
        a.bnez("a2", "vu_agebad")
        a.j("vu_age_ok")               # "-0" == -0.0 >= 0.0: accepted
        a.label("vu_age_pos")
        a.li("t0", 15000)
        a.bltu("t0", "a0", "vu_agebad")
        a.bne("a0", "t0", "vu_age_ok")
        a.beqz("a2", "vu_age_ok")
        a.label("vu_agebad")
        a.li("a0", 3)
        a.j("vu_err")
        a.label("vu_age_ok")
        a.call("hund_to_tenths")
        a.sw("a0", gv("SCRB"), "gp")
        # all valid -> store record
        a.lw("a0", gv("FOFF"), "gp")
        a.la("t5", RXBUF)
        a.add("a0", "a0", "t5")
        a.lw("a1", gv("FLEN"), "gp")
        a.call("copy_id")
        a.lw("t5", gv("FOFF") + 4, "gp")
        a.la("t6", RXBUF)
        a.add("t6", "t6", "t5")
        a.lbu("t0", 0, "t6")
        a.sw("t0", gv("USEX"), "gp")
        a.lw("t0", gv("SCRA"), "gp")
        a.sw("t0", gv("UHT"), "gp")
        a.lw("t0", gv("SCRB"), "gp")
        a.sw("t0", gv("UAGE"), "gp")
        a.li("t0", 1)
        a.sw("t0", gv("UVALID"), "gp")
        a.la("a0", "ack_u")
        a.li("a1", 3)
        a.call("tx_buf")
        a.li("a0", 2)
        a.call("goto_state")
        a.j("d_ret")
        # error reply 02 63 35 1B <'0'+a0> 1B 03 -- state UNCHANGED
        a.label("vu_err")
        a.addi("t0", "a0", 0x30)
        for i, b in enumerate((STX, 0x63, 0x35, ESC)):
            a.li("t1", b)
            a.sb("t1", gv("FMT") + i, "gp")
        a.sb("t0", gv("FMT") + 4, "gp")
        a.li("t1", ESC)
        a.sb("t1", gv("FMT") + 5, "gp")
        a.li("t1", ETX)
        a.sb("t1", gv("FMT") + 6, "gp")
        a.addi("a0", "gp", gv("FMT"))
        a.li("a1", 7)
        a.call("tx_buf")
        a.j("d_ret")

    if has_vr:
        # ---- vR: only in state 3; 765 fields; then -> 0
        a.label("h_vr")
        a.lw("t0", gv("STATE"), "gp")
        a.li("t1", 3)
        a.bne("t0", "t1", "d_ret")
        a.la("a0", "vrc0")
        a.li("a1", len(vrc0))
        a.call("tx_buf")
        # field 1: USERID
        a.lw("t0", gv("UVALID"), "gp")
        a.bnez("t0", "vr_id_u")
        a.la("a0", "str_zero")
        a.li("a1", 1)
        a.call("tx_field")
        a.j("vr_sex")
        a.label("vr_id_u")
        a.addi("a0", "gp", gv("UID"))
        a.call("id_len")               # -> a1
        a.addi("a0", "gp", gv("UID"))
        a.call("tx_field")
        # field 2: SEX ('M' default; empty if a wR left sex==0, like the ref)
        a.label("vr_sex")
        a.lw("t0", gv("UVALID"), "gp")
        a.bnez("t0", "vr_sex_u")
        a.li("t0", 0x4D)
        a.j("vr_sex_e")
        a.label("vr_sex_u")
        a.lw("t0", gv("USEX"), "gp")
        a.label("vr_sex_e")
        a.sb("t0", gv("FMT"), "gp")
        a.addi("a0", "gp", gv("FMT"))
        a.li("a1", 1)
        a.bnez("t0", "vr_sex_tx")
        a.li("a1", 0)
        a.label("vr_sex_tx")
        a.call("tx_field")
        # field 3: HT
        a.lw("t0", gv("UVALID"), "gp")
        a.bnez("t0", "vr_ht_u")
        a.la("a0", "str_1691")
        a.li("a1", 5)
        a.call("tx_field")
        a.j("vr_age")
        a.label("vr_ht_u")
        a.lw("a0", gv("UHT"), "gp")
        a.addi("a1", "gp", gv("FMT"))
        a.call("fmt_tenths")           # -> a0 len
        a.mv("a1", "a0")
        a.addi("a0", "gp", gv("FMT"))
        a.call("tx_field")
        # field 4: AGE
        a.label("vr_age")
        a.lw("t0", gv("UVALID"), "gp")
        a.bnez("t0", "vr_age_u")
        a.la("a0", "str_430")
        a.li("a1", 4)
        a.call("tx_field")
        a.j("vr_wt")
        a.label("vr_age_u")
        a.lw("a0", gv("UAGE"), "gp")
        a.addi("a1", "gp", gv("FMT"))
        a.call("fmt_tenths")
        a.mv("a1", "a0")
        a.addi("a0", "gp", gv("FMT"))
        a.call("tx_field")
        # field 5: WT (canned)
        a.label("vr_wt")
        a.la("a0", "vrc1")
        a.li("a1", len(vrc1))
        a.call("tx_buf")
        # fields 6/7: DATE / TIME from the RTC
        a.call("fmt_date")
        a.mv("a1", "a0")
        a.addi("a0", "gp", gv("FMT"))
        a.call("tx_field")
        a.call("fmt_time")
        a.mv("a1", "a0")
        a.addi("a0", "gp", gv("FMT"))
        a.call("tx_field")
        # fields 8..764 + ETX
        a.la("a0", "vrc2")
        a.li("a1", len(vrc2))
        a.call("tx_buf")
        a.li("a0", 0)
        a.call("goto_state")           # result delivered -> idle -> (1 s) -> 1
        a.j("d_ret")

    if has_misc:
        # ---- vI: gate state 1; >=1 field; ID only, default demographics
        a.label("h_vi")
        a.lw("t0", gv("STATE"), "gp")
        a.li("t1", 1)
        a.bne("t0", "t1", "d_ret")
        a.lw("t2", gv("NFIELDS"), "gp")
        a.beqz("t2", "d_ret")
        a.lw("a0", gv("FOFF"), "gp")
        a.la("t5", RXBUF)
        a.add("a0", "a0", "t5")
        a.lw("a1", gv("FLEN"), "gp")
        a.call("copy_id")
        a.lw("t0", gv("UVALID"), "gp")
        a.bnez("t0", "vi_have")
        a.li("t0", 0x4D)
        a.sw("t0", gv("USEX"), "gp")
        a.li("t0", 1700)
        a.sw("t0", gv("UHT"), "gp")
        a.li("t0", 300)
        a.sw("t0", gv("UAGE"), "gp")
        a.label("vi_have")
        a.li("t0", 1)
        a.sw("t0", gv("UVALID"), "gp")
        a.la("a0", "ack_i")
        a.li("a1", 3)
        a.call("tx_buf")
        a.li("a0", 2)
        a.call("goto_state")
        a.j("d_ret")

        a.label("h_lo")                # lO: unconditional ACK
        a.la("a0", "ack_l")
        a.li("a1", 3)
        a.call("tx_buf")
        a.j("d_ret")

        a.label("h_sk")                # sK: unconditional ACK
        a.la("a0", "ack_s")
        a.li("a1", 3)
        a.call("tx_buf")
        a.j("d_ret")

        a.label("h_kr")                # kR: mode + weight, any state
        a.lw("t0", gv("STATE"), "gp")
        a.li("t1", 2)
        a.beq("t0", "t1", "kr_have")
        a.li("t1", 3)
        a.beq("t0", "t1", "kr_have")
        a.la("a0", "kr0")
        a.li("a1", 9)
        a.call("tx_buf")
        a.j("d_ret")
        a.label("kr_have")
        a.la("a0", "kr1")
        a.li("a1", 10)
        a.call("tx_buf")
        a.j("d_ret")

        a.label("h_wr")                # wR: >=1 field; set ID; ACK
        a.lw("t2", gv("NFIELDS"), "gp")
        a.beqz("t2", "d_ret")
        a.lw("a0", gv("FOFF"), "gp")
        a.la("t5", RXBUF)
        a.add("a0", "a0", "t5")
        a.lw("a1", gv("FLEN"), "gp")
        a.call("copy_id")
        a.li("t0", 1)
        a.sw("t0", gv("UVALID"), "gp")
        a.la("a0", "ack_w")
        a.li("a1", 3)
        a.call("tx_buf")
        a.j("d_ret")

        # ---- tR: "%d-%d-%d %d:%d:%d" -> RTC; silence unless all 6 parse
        a.label("h_tr")
        a.lw("t2", gv("NFIELDS"), "gp")
        a.beqz("t2", "d_ret")
        a.lw("t0", gv("FOFF"), "gp")
        a.la("t1", RXBUF)
        a.add("t0", "t0", "t1")
        a.sw("t0", gv("TRP"), "gp")
        a.lw("t0", gv("FLEN"), "gp")
        a.sw("t0", gv("TRL"), "gp")
        for i, (sep, slot) in enumerate((
                (None, 0), (0x2D, 4), (0x2D, 8),
                ("ws", 12), (0x3A, 16), (0x3A, 20))):
            if sep == "ws":
                a.call("tr_ws")
            elif sep is not None:
                a.li("a0", sep)
                a.call("tr_lit")
                a.beqz("a1", "d_ret")
            a.call("tr_int")
            a.beqz("a1", "d_ret")
            a.sw("a0", gv("TRV") + slot, "gp")
        for slot, name in ((0, "YEAR"), (4, "MON"), (8, "DAY"),
                           (12, "HOUR"), (16, "MIN"), (20, "SEC")):
            a.lw("t0", gv("TRV") + slot, "gp")
            a.sw("t0", gv(name), "gp")
        a.sw("zero", gv("MSACC"), "gp")   # settimeofday zeroes the sub-second
        a.la("a0", "ack_t")
        a.li("a1", 3)
        a.call("tx_buf")
        a.j("d_ret")

    a.label("d_ret")
    a.lw("ra", 12, "sp")
    a.addi("sp", "sp", 16)
    a.ret()

    # ------------------------------------------------- numeric subroutines --
    if has_vu:
        # parse_num(a0 ptr, a1 len) -> a0 hundredths (sat), a1 neg, a2 sticky
        # atof-compatible for the non-exponent grammar: ws* [+-] dig* [. dig*]
        a.label("parse_num")
        a.li("t0", 0)                  # integer part (capped at 1e6)
        a.li("t1", 0)                  # neg
        a.li("t2", 0)                  # sticky (nonzero digit beyond 1/100ths)
        a.li("t5", 0)                  # fractional hundredths
        a.label("pn_ws")
        a.beqz("a1", "pn_fin")
        a.lbu("t3", 0, "a0")
        a.li("t4", 32)
        a.beq("t3", "t4", "pn_wsadv")
        a.li("t4", 9)
        a.bltu("t3", "t4", "pn_sign")
        a.li("t4", 14)
        a.bgeu("t3", "t4", "pn_sign")
        a.label("pn_wsadv")
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.j("pn_ws")
        a.label("pn_sign")
        a.li("t4", 0x2B)
        a.beq("t3", "t4", "pn_sadv")
        a.li("t4", 0x2D)
        a.bne("t3", "t4", "pn_int")
        a.li("t1", 1)
        a.label("pn_sadv")
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.label("pn_int")
        a.beqz("a1", "pn_fin")
        a.lbu("t3", 0, "a0")
        a.li("t4", 0x30)
        a.bltu("t3", "t4", "pn_dot")
        a.li("t4", 0x3A)
        a.bgeu("t3", "t4", "pn_dot")
        a.addi("t3", "t3", -0x30)
        a.slli("t4", "t0", 3)
        a.slli("t6", "t0", 1)
        a.add("t0", "t4", "t6")
        a.add("t0", "t0", "t3")
        a.li("t4", 1000000)
        a.bltu("t0", "t4", "pn_iadv")
        a.li("t0", 1000000)            # saturate: certainly out of range
        a.label("pn_iadv")
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.j("pn_int")
        a.label("pn_dot")
        a.li("t4", 0x2E)
        a.bne("t3", "t4", "pn_fin")
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.beqz("a1", "pn_fin")         # tenths digit
        a.lbu("t3", 0, "a0")
        a.li("t4", 0x30)
        a.bltu("t3", "t4", "pn_fin")
        a.li("t4", 0x3A)
        a.bgeu("t3", "t4", "pn_fin")
        a.addi("t3", "t3", -0x30)
        a.slli("t4", "t3", 3)
        a.slli("t6", "t3", 1)
        a.add("t5", "t4", "t6")        # f = d1 * 10
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.beqz("a1", "pn_fin")         # hundredths digit
        a.lbu("t3", 0, "a0")
        a.li("t4", 0x30)
        a.bltu("t3", "t4", "pn_fin")
        a.li("t4", 0x3A)
        a.bgeu("t3", "t4", "pn_fin")
        a.addi("t3", "t3", -0x30)
        a.add("t5", "t5", "t3")
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.label("pn_rest")             # remaining digits: sticky only
        a.beqz("a1", "pn_fin")
        a.lbu("t3", 0, "a0")
        a.li("t4", 0x30)
        a.bltu("t3", "t4", "pn_fin")
        a.li("t4", 0x3A)
        a.bgeu("t3", "t4", "pn_fin")
        a.beq("t3", "t4", "pn_radv") if False else None
        a.li("t4", 0x30)
        a.beq("t3", "t4", "pn_radv")
        a.li("t2", 1)
        a.label("pn_radv")
        a.addi("a0", "a0", 1)
        a.addi("a1", "a1", -1)
        a.j("pn_rest")
        a.label("pn_fin")              # hundredths = ip*100 + f
        a.slli("t4", "t0", 6)
        a.slli("t6", "t0", 5)
        a.add("t4", "t4", "t6")
        a.slli("t6", "t0", 2)
        a.add("t0", "t4", "t6")
        a.add("t0", "t0", "t5")
        a.mv("a0", "t0")
        a.mv("a1", "t1")
        a.mv("a2", "t2")
        a.ret()

        # hund_to_tenths(a0 hund, a2 sticky) -> a0 tenths, %3.1f-style rounding
        a.label("hund_to_tenths")
        a.li("t0", 0)
        a.li("t1", 10)
        a.label("htt_div")
        a.bltu("a0", "t1", "htt_r")
        a.sub("a0", "a0", "t1")
        a.addi("t0", "t0", 1)
        a.j("htt_div")
        a.label("htt_r")               # a0 = remainder 0..9
        a.li("t1", 5)
        a.bltu("t1", "a0", "htt_up")   # r > 5
        a.bne("a0", "t1", "htt_no")    # r < 5
        a.beqz("a2", "htt_no")         # r == 5, no dropped digits: ties down
        a.label("htt_up")
        a.addi("t0", "t0", 1)
        a.label("htt_no")
        a.mv("a0", "t0")
        a.ret()

    if has_vu or has_misc:
        # copy_id(a0 ptr, a1 len): strncpy(id, f, 19) + forced NUL
        a.label("copy_id")
        a.li("t0", 19)
        a.bgeu("a1", "t0", "ci_go")
        a.mv("t0", "a1")
        a.label("ci_go")
        a.addi("t1", "gp", gv("UID"))
        a.label("ci_loop")
        a.beqz("t0", "ci_end")
        a.lbu("t2", 0, "a0")
        a.beqz("t2", "ci_end")         # embedded NUL stops, like strncpy
        a.sb("t2", 0, "t1")
        a.addi("a0", "a0", 1)
        a.addi("t1", "t1", 1)
        a.addi("t0", "t0", -1)
        a.j("ci_loop")
        a.label("ci_end")
        a.sb("zero", 0, "t1")
        a.ret()

    if has_vr:
        a.label("id_len")              # (a0 ptr) -> a1 (stops at NUL, cap 20)
        a.li("a1", 0)
        a.label("il_loop")
        a.add("t0", "a0", "a1")
        a.lbu("t0", 0, "t0")
        a.beqz("t0", "il_end")
        a.addi("a1", "a1", 1)
        a.li("t1", 20)
        a.bltu("a1", "t1", "il_loop")
        a.label("il_end")
        a.ret()

        # fmt_tenths(a0 tenths, a1 buf) -> a0 len : "%3.1f" for our ranges
        a.label("fmt_tenths")
        a.li("t0", 0)                  # integer part
        a.li("t1", 10)
        a.label("ftd")
        a.bltu("a0", "t1", "ftr")
        a.sub("a0", "a0", "t1")
        a.addi("t0", "t0", 1)
        a.j("ftd")
        a.label("ftr")                 # t0 = int (<=3000), a0 = tenth digit
        a.mv("t2", "a1")               # cursor
        a.li("t3", 0)                  # started
        for pw, tag in ((1000, "k"), (100, "h"), (10, "t")):
            a.li("t4", pw)
            a.li("t5", 0)
            a.label("ft%s_l" % tag)
            a.bltu("t0", "t4", "ft%s_d" % tag)
            a.sub("t0", "t0", "t4")
            a.addi("t5", "t5", 1)
            a.j("ft%s_l" % tag)
            a.label("ft%s_d" % tag)
            a.bnez("t5", "ft%s_e" % tag)
            a.beqz("t3", "ft%s_s" % tag)
            a.label("ft%s_e" % tag)
            a.addi("t6", "t5", 0x30)
            a.sb("t6", 0, "t2")
            a.addi("t2", "t2", 1)
            a.li("t3", 1)
            a.label("ft%s_s" % tag)
        a.addi("t6", "t0", 0x30)       # ones (always)
        a.sb("t6", 0, "t2")
        a.addi("t2", "t2", 1)
        a.li("t6", 0x2E)
        a.sb("t6", 0, "t2")
        a.addi("t2", "t2", 1)
        a.addi("t6", "a0", 0x30)
        a.sb("t6", 0, "t2")
        a.addi("t2", "t2", 1)
        a.sub("a0", "t2", "a1")
        a.ret()

        # zeropad(a0 val signed, a1 buf, a2 width) -> a0 len : printf %0*d
        a.label("zeropad")
        a.li("t0", 0)
        a.bgez("a0", "zp_pos")
        a.li("t0", 1)
        a.sub("a0", "zero", "a0")
        a.label("zp_pos")
        a.la("t1", "pow10")
        a.addi("t2", "gp", gv("DIGBUF"))
        a.li("t3", 0)
        a.label("zp_dig")
        a.li("t4", 10)
        a.bgeu("t3", "t4", "zp_x")
        a.slli("t5", "t3", 2)
        a.add("t5", "t5", "t1")
        a.lw("t5", 0, "t5")
        a.li("t6", 0)
        a.label("zp_sub")
        a.bltu("a0", "t5", "zp_s2")
        a.sub("a0", "a0", "t5")
        a.addi("t6", "t6", 1)
        a.j("zp_sub")
        a.label("zp_s2")
        a.add("a3", "t2", "t3")
        a.sb("t6", 0, "a3")
        a.addi("t3", "t3", 1)
        a.j("zp_dig")
        a.label("zp_x")
        a.li("t3", 0)
        a.label("zp_f")
        a.li("t4", 9)
        a.bgeu("t3", "t4", "zp_have")
        a.add("a3", "t2", "t3")
        a.lbu("t5", 0, "a3")
        a.bnez("t5", "zp_have")
        a.addi("t3", "t3", 1)
        a.j("zp_f")
        a.label("zp_have")             # digits at DIGBUF[t3..9]
        a.li("t4", 10)
        a.sub("t4", "t4", "t3")        # numdigits
        a.mv("t5", "a1")
        a.beqz("t0", "zp_nosign")
        a.li("t6", 0x2D)
        a.sb("t6", 0, "t5")
        a.addi("t5", "t5", 1)
        a.label("zp_nosign")
        a.sub("t6", "a2", "t0")
        a.sub("t6", "t6", "t4")        # zeros = width - neg - numdigits
        a.label("zp_z")
        a.blez("t6", "zp_ed")
        a.li("a3", 0x30)
        a.sb("a3", 0, "t5")
        a.addi("t5", "t5", 1)
        a.addi("t6", "t6", -1)
        a.j("zp_z")
        a.label("zp_ed")
        a.label("zp_e")
        a.li("t4", 10)
        a.bgeu("t3", "t4", "zp_len")
        a.add("a3", "t2", "t3")
        a.lbu("a4", 0, "a3")
        a.addi("a4", "a4", 0x30)
        a.sb("a4", 0, "t5")
        a.addi("t5", "t5", 1)
        a.addi("t3", "t3", 1)
        a.j("zp_e")
        a.label("zp_len")
        a.sub("a0", "t5", "a1")
        a.ret()

        # fmt_date / fmt_time -> FMT, return a0 len
        def fmt3(tag, f1, f2, f3, w1, sepchar):
            a.label("fmt_%s" % tag)
            a.addi("sp", "sp", -16)
            a.sw("ra", 12, "sp")
            a.lw("a0", gv(f1), "gp")
            a.addi("a1", "gp", gv("FMT"))
            a.li("a2", w1)
            a.call("zeropad")
            a.addi("t1", "gp", gv("FMT"))
            a.add("t1", "t1", "a0")
            a.sw("t1", gv("CUR"), "gp")
            for fld in (f2, f3):
                a.lw("t1", gv("CUR"), "gp")
                a.li("t2", sepchar)
                a.sb("t2", 0, "t1")
                a.addi("t1", "t1", 1)
                a.sw("t1", gv("CUR"), "gp")
                a.lw("a0", gv(fld), "gp")
                a.lw("a1", gv("CUR"), "gp")
                a.li("a2", 2)
                a.call("zeropad")
                a.lw("t1", gv("CUR"), "gp")
                a.add("t1", "t1", "a0")
                a.sw("t1", gv("CUR"), "gp")
            a.lw("t1", gv("CUR"), "gp")
            a.addi("t2", "gp", gv("FMT"))
            a.sub("a0", "t1", "t2")
            a.lw("ra", 12, "sp")
            a.addi("sp", "sp", 16)
            a.ret()

        fmt3("date", "YEAR", "MON", "DAY", 4, 0x2F)
        fmt3("time", "HOUR", "MIN", "SEC", 2, 0x3A)

    if has_misc:
        # tr_int: cursor TRP/TRL; sscanf %d (ws skip, sign, >=1 digit)
        a.label("tr_int")
        a.lw("t0", gv("TRP"), "gp")
        a.lw("t1", gv("TRL"), "gp")
        a.li("t2", 0)                  # value
        a.li("t3", 0)                  # neg
        a.li("a1", 0)                  # ok
        a.label("ti_ws")
        a.beqz("t1", "ti_fin")
        a.lbu("t4", 0, "t0")
        a.li("t5", 32)
        a.beq("t4", "t5", "ti_wsa")
        a.li("t5", 9)
        a.bltu("t4", "t5", "ti_sign")
        a.li("t5", 14)
        a.bgeu("t4", "t5", "ti_sign")
        a.label("ti_wsa")
        a.addi("t0", "t0", 1)
        a.addi("t1", "t1", -1)
        a.j("ti_ws")
        a.label("ti_sign")
        a.li("t5", 0x2B)
        a.beq("t4", "t5", "ti_sadv")
        a.li("t5", 0x2D)
        a.bne("t4", "t5", "ti_dig")
        a.li("t3", 1)
        a.label("ti_sadv")
        a.addi("t0", "t0", 1)
        a.addi("t1", "t1", -1)
        a.label("ti_dig")
        a.beqz("t1", "ti_fin")
        a.lbu("t4", 0, "t0")
        a.li("t5", 0x30)
        a.bltu("t4", "t5", "ti_fin")
        a.li("t5", 0x3A)
        a.bgeu("t4", "t5", "ti_fin")
        a.li("a1", 1)                  # at least one digit seen
        a.addi("t4", "t4", -0x30)
        a.slli("t5", "t2", 3)
        a.slli("t6", "t2", 1)
        a.add("t2", "t5", "t6")
        a.add("t2", "t2", "t4")
        a.li("t5", 99999999)
        a.bltu("t2", "t5", "ti_dadv")
        a.li("t2", 99999999)
        a.label("ti_dadv")
        a.addi("t0", "t0", 1)
        a.addi("t1", "t1", -1)
        a.j("ti_dig")
        a.label("ti_fin")
        a.sw("t0", gv("TRP"), "gp")
        a.sw("t1", gv("TRL"), "gp")
        a.beqz("t3", "ti_ret")
        a.sub("t2", "zero", "t2")
        a.label("ti_ret")
        a.mv("a0", "t2")
        a.ret()

        a.label("tr_lit")              # (a0 char) -> a1 ok; consumes on match
        a.lw("t0", gv("TRP"), "gp")
        a.lw("t1", gv("TRL"), "gp")
        a.li("a1", 0)
        a.beqz("t1", "tl_ret")
        a.lbu("t2", 0, "t0")
        a.bne("t2", "a0", "tl_ret")
        a.addi("t0", "t0", 1)
        a.addi("t1", "t1", -1)
        a.sw("t0", gv("TRP"), "gp")
        a.sw("t1", gv("TRL"), "gp")
        a.li("a1", 1)
        a.label("tl_ret")
        a.ret()

        a.label("tr_ws")               # skip whitespace run (may be empty)
        a.lw("t0", gv("TRP"), "gp")
        a.lw("t1", gv("TRL"), "gp")
        a.label("tw_l")
        a.beqz("t1", "tw_fin")
        a.lbu("t2", 0, "t0")
        a.li("t3", 32)
        a.beq("t2", "t3", "tw_a")
        a.li("t3", 9)
        a.bltu("t2", "t3", "tw_fin")
        a.li("t3", 14)
        a.bgeu("t2", "t3", "tw_fin")
        a.label("tw_a")
        a.addi("t0", "t0", 1)
        a.addi("t1", "t1", -1)
        a.j("tw_l")
        a.label("tw_fin")
        a.sw("t0", gv("TRP"), "gp")
        a.sw("t1", gv("TRL"), "gp")
        a.ret()

    # -------------------------------------------------------------- rodata --
    a.align(4)
    if has_vr:
        a.label("pow10")
        for p in (1000000000, 100000000, 10000000, 1000000, 100000,
                  10000, 1000, 100, 10, 1):
            a.dw(p)
    if has_rtc:
        a.label("dim_table")
        a.db(bytes([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]))
        a.align(4)
    if has_vu:
        a.label("ack_u")
        a.db(bytes([STX, 0x75, ETX]))
    if has_misc:
        a.label("ack_i")
        a.db(bytes([STX, 0x69, ETX]))
        a.label("ack_l")
        a.db(bytes([STX, 0x6C, ETX]))
        a.label("ack_s")
        a.db(bytes([STX, 0x73, ETX]))
        a.label("ack_w")
        a.db(bytes([STX, 0x77, ETX]))
        a.label("ack_t")
        a.db(bytes([STX, 0x74, ETX]))
        a.label("kr0")                 # 02 6B "0" 1B "0.0" 1B 03
        a.db(bytes([STX, 0x6B, 0x30, ESC]) + b"0.0" + bytes([ESC, ETX]))
        a.label("kr1")                 # 02 6B "1" 1B "70.2" 1B 03
        a.db(bytes([STX, 0x6B, 0x31, ESC]) + b"70.2" + bytes([ESC, ETX]))
    if has_vr:
        a.label("str_zero")
        a.db(b"0")
        a.label("str_1691")
        a.db(b"169.1")
        a.label("str_430")
        a.db(b"43.0")
        a.align(4)
        a.label("vrc0")
        a.db(vrc0)
        a.label("vrc1")
        a.db(vrc1)
        a.label("vrc2")
        a.db(vrc2)
    a.align(4)

    blob = a.assemble()
    return blob, a


# ----------------------------------------------------------- ESP image ------
# Format per esptool 5.2.0 bin_image.py recon: plain ESP32 app image, chip_id
# 32, hash_appended=0 (esptool parses but never verifies checksum/sha; we
# write the correct XOR checksum anyway).


def esp_ram_image(flat, load_addr, entry_addr):
    if len(flat) % 4:
        flat += b"\0" * (4 - len(flat) % 4)
    hdr = bytes([0xE9, 1, 0, 0]) + struct.pack("<I", entry_addr)
    ext = struct.pack("<BBBBHBHH4BB", 0xEE, 0, 0, 0, 32, 0, 0, 0xFFFF,
                      0, 0, 0, 0, 0)
    seg = struct.pack("<II", load_addr, len(flat)) + flat
    img = hdr + ext + seg
    pad = 15 - (len(img) % 16)
    img += b"\0" * pad
    chk = 0xEF
    for b in flat:
        chk ^= b
    img += bytes([chk])
    return img


# ----------------------------------------------------------------- build ----


def build(level, measure_ms=20000, out_dir=None, tag=""):
    out_dir = out_dir or os.path.join(ART_DIR, "out")
    os.makedirs(out_dir, exist_ok=True)
    schema = make_schema(level, measure_ms)
    flat, asm = emit_program(schema)
    img = esp_ram_image(flat, S31["load_addr"], S31["load_addr"])
    name = "responder_l%d%s" % (level, tag)
    paths = {}
    for suffix, data in (("flat.bin", flat), ("ram.bin", img)):
        p = os.path.join(out_dir, "%s.%s" % (name, suffix))
        with open(p, "wb") as fh:
            fh.write(data)
        paths[suffix] = p
    with open(os.path.join(out_dir, "%s.lst" % name), "w",
              encoding="utf-8") as fh:
        fh.write(asm.listing())
    with open(os.path.join(out_dir, "%s.schema.json" % name), "w",
              encoding="utf-8") as fh:
        json.dump(schema, fh, indent=2)
    manifest = {
        "artifact": name,
        "decoder": DECODER_VERSION,
        "schema": schema,
        "target": {k: (hex(v) if isinstance(v, int) and v > 256 else v)
                   for k, v in S31.items()},
        "flat_size": len(flat),
        "image_size": len(img),
        "flat_sha256": hashlib.sha256(flat).hexdigest(),
        "image_sha256": hashlib.sha256(img).hexdigest(),
        "toolchain": "python+rv32_emit (no GCC/LLVM/rustc)",
    }
    with open(os.path.join(out_dir, "MANIFEST_%s.json" % name), "w",
              encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return schema, flat, img, manifest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", type=int, default=3, choices=(0, 1, 2, 3))
    ap.add_argument("--measure-ms", type=int, default=20000)
    ap.add_argument("--out", default=None)
    ap.add_argument("--tag", default="")
    args = ap.parse_args()
    schema, flat, img, man = build(args.level, args.measure_ms, args.out,
                                   args.tag)
    print("synthesized %s: flat %d B, ram image %d B, sha256 %s" %
          (man["artifact"], len(flat), len(img), man["flat_sha256"][:16]))


if __name__ == "__main__":
    main()
