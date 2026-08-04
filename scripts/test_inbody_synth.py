#!/usr/bin/env python3
"""
test_inbody_synth.py -- byte-exact verification of the synthesized InBody
OpenProtocol responder against the xelixir reference semantics.

Three layers:
  1. RefModel: an independent Python transliteration of the C oracle
     (egym_emulator/main/device_model.c + protocol_framer.c), driven by the
     same virtual millisecond clock as the simulated firmware.
  2. FwRunner: the synthesized RV32I binary running in rv32_sim with an
     ESP32-S31-exact UART0 register model (same addresses as silicon, so the
     verified binary is byte-identical to the shipped one).
  3. Scenario scripts (golden vectors, the hub_sim session, out-of-state
     silences, 10 KB seeded garbage) executed against BOTH, replies diffed
     byte-for-byte.

Run:  python scripts/test_inbody_synth.py [--level N] [-v]
"""

import argparse
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rv32_sim import Sim, UartSim  # noqa: E402
import synth_inbody as SY  # noqa: E402

STX, ETX, ESC = 0x02, 0x03, 0x1B
CYC_MS = SY.S31["cycles_per_ms"]
UART = SY.S31["uart_base"]
CLKRST = SY.S31["clkrst_uart0"]


def frame(cmd, fields=()):
    out = bytearray([STX, cmd])
    for f in fields:
        out += f if isinstance(f, (bytes, bytearray)) else f.encode("latin1")
        out.append(ESC)
    out.append(ETX)
    return bytes(out)


# ------------------------------------------------------------- RefModel -----


class RefModel:
    """Python transliteration of the C reference (strict mode, auto flow).

    atof is modelled without exponent/hex forms (documented divergence of the
    synthesized binary too); test inputs stay inside the common grammar.
    """

    def __init__(self, measure_ms=20000):
        self.measure_ms = measure_ms
        self.ms = 0
        self.state = 0
        self.dl_on = True
        self.deadline = 1000            # power-on: 0 -> 1 after 1000 ms
        self.next_state = 1
        self.user = None                # (id str, sex byte, ht float, age float)
        self.rtc = [2026, 8, 4, 12, 0, 0]
        self.msacc = 0
        self.tx = bytearray()
        self.in_frame = False
        self.raw = bytearray()

    # ---- time
    def advance_to(self, ms):
        while ms > self.ms:
            step = min(ms - self.ms,
                       (self.deadline - self.ms) if self.dl_on else ms - self.ms)
            step = max(step, 0)
            self.ms += step
            self.msacc += step
            while self.msacc >= 1000:
                self.msacc -= 1000
                self._tick_sec()
            if self.dl_on and self.ms >= self.deadline:
                self.dl_on = False
                self._goto(self.next_state)
            if step == 0 and not self.dl_on:
                break

    def _tick_sec(self):
        r = self.rtc
        r[5] += 1
        if r[5] < 60:
            return
        r[5] = 0
        r[4] += 1
        if r[4] < 60:
            return
        r[4] = 0
        r[3] += 1
        if r[3] < 24:
            return
        r[3] = 0
        dim = 31
        if 1 <= r[1] <= 12:
            dim = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][r[1] - 1]
            if r[1] == 2 and (r[0] % 4 == 0 and (r[0] % 100 != 0 or
                                                 r[0] % 400 == 0)):
                dim += 1
        r[2] += 1
        if r[2] <= dim:
            return
        r[2] = 1
        r[1] += 1
        if r[1] > 12:
            r[1] = 1
            r[0] += 1

    def _goto(self, st):
        self.state = st
        self.dl_on = False
        if st == 0:
            self.deadline, self.next_state, self.dl_on = self.ms + 1000, 1, True
        elif st == 2:
            self.deadline, self.next_state, self.dl_on = \
                self.ms + self.measure_ms, 3, True
        elif st == 3:
            self.deadline, self.next_state, self.dl_on = self.ms + 60000, 0, True

    # ---- framing (proto_rx_feed / rx_deliver)
    def feed(self, data):
        for b in data:
            if b == STX:
                self.in_frame = True
                self.raw = bytearray()
                continue
            if not self.in_frame:
                continue
            if b == ETX:
                self._deliver()
                self.in_frame = False
                self.raw = bytearray()
                continue
            if len(self.raw) < 4096:
                self.raw.append(b)

    def _deliver(self):
        if not self.raw:
            return
        cmd = self.raw[0]
        fields = []
        start = 0
        for i in range(1, len(self.raw)):
            if self.raw[i] != ESC:
                continue
            fields.append(bytes(self.raw[1 + start:i]))
            start = i
        self.handle(cmd, fields)

    # ---- C-string helpers
    @staticmethod
    def cstr(b):
        i = b.find(b"\0")
        return b if i < 0 else b[:i]

    @staticmethod
    def atof(b):
        m = re.match(rb"[ \t\n\v\f\r]*[+-]?\d*(\.\d*)?", RefModel.cstr(b))
        t = m.group(0).strip()
        if t in (b"", b"+", b"-", b".", b"+.", b"-."):
            try:
                return float(t) if t not in (b"", b"+", b"-") else 0.0
            except ValueError:
                return 0.0
        return float(t)

    # ---- device_model handlers
    def handle(self, cmd, f):
        if cmd == 0x63:
            self.tx += frame(0x63, ["%d" % self.state])
        elif cmd == 0x75:
            self.h_vu(f)
        elif cmd == 0x64:
            self.h_vr()
        elif cmd == 0x69:
            self.h_vi(f)
        elif cmd == 0x6C:
            self.tx += frame(0x6C)
        elif cmd == 0x73:
            self.tx += frame(0x73)
        elif cmd == 0x6B:
            have = self.state in (2, 3)
            self.tx += frame(0x6B, ["1" if have else "0",
                                    "%.1f" % (70.2 if have else 0.0)])
        elif cmd == 0x77:
            if len(f) >= 1:
                uid = self.cstr(f[0])[:19].decode("latin1")
                old = self.user or ("", 0, 0.0, 0.0)
                self.user = (uid, old[1], old[2], old[3])
                self.tx += frame(0x77)
        elif cmd == 0x74:
            self.h_tr(f)
        # anything else: total silence

    def h_vu(self, f):
        if self.state != 1:
            return
        sex = self.cstr(f[1]) if len(f) > 1 else b""
        ht = f[2] if len(f) > 2 else b""
        age = f[3] if len(f) > 3 else b""
        if not (sex[:1] in (b"M", b"F") and len(sex) == 1):
            self.tx += frame(0x63, ["5", "1"])
            return
        h = self.atof(ht)
        if not (50.0 <= h <= 300.0):
            self.tx += frame(0x63, ["5", "2"])
            return
        a = self.atof(age)
        if not (0.0 <= a <= 150.0):
            self.tx += frame(0x63, ["5", "3"])
            return
        uid = self.cstr(f[0] if f else b"")[:19].decode("latin1")
        self.user = (uid, sex[0], h, a)
        self.tx += frame(0x75)
        self._goto(2)

    def h_vi(self, f):
        if self.state != 1:
            return
        if len(f) < 1:
            return
        uid = self.cstr(f[0])[:19].decode("latin1")
        if self.user is None:
            self.user = (uid, ord("M"), 170.0, 30.0)
        else:
            self.user = (uid, self.user[1], self.user[2], self.user[3])
        self.tx += frame(0x69)
        self._goto(2)

    def h_tr(self, f):
        if len(f) < 1:
            return
        s = self.cstr(f[0])
        pos = [0]

        def ws():
            while pos[0] < len(s) and s[pos[0]] in b" \t\n\v\f\r":
                pos[0] += 1

        def num():
            ws()
            p0 = pos[0]
            if pos[0] < len(s) and s[pos[0]] in b"+-":
                pos[0] += 1
            d0 = pos[0]
            v = 0
            while pos[0] < len(s) and 0x30 <= s[pos[0]] <= 0x39:
                v = min(v * 10 + (s[pos[0]] - 0x30), 99999999)
                pos[0] += 1
            if pos[0] == d0:
                pos[0] = p0
                return None
            return -v if s[p0:p0 + 1] == b"-" else v

        def lit(ch):
            if pos[0] < len(s) and s[pos[0]:pos[0] + 1] == ch:
                pos[0] += 1
                return True
            return False

        vals = []
        for i, sep in enumerate((None, b"-", b"-", b"ws", b":", b":")):
            if sep == b"ws":
                ws()
            elif sep is not None and not lit(sep):
                return
            v = num()
            if v is None:
                return
            vals.append(v)
        self.rtc = vals
        self.msacc = 0
        self.tx += frame(0x74)

    def h_vr(self):
        if self.state != 3:
            return
        vals = list(VR_VALUES)
        if self.user is not None:
            uid, sex, h, a = self.user
            vals[1] = uid if uid else "0" if False else uid
            if uid == "":
                vals[1] = ""
            vals[2] = chr(sex) if sex else ""
            vals[3] = "%3.1f" % h
            vals[4] = "%3.1f" % a
        vals[6] = "%04d/%02d/%02d" % tuple(self.rtc[0:3])
        vals[7] = "%02d:%02d:%02d" % tuple(self.rtc[3:6])
        self.tx += frame(0x64, vals)
        self._goto(0)


with open(SY.VR_TABLE_JSON, encoding="utf-8") as _fh:
    import json as _json
    VR_VALUES = _json.load(_fh)["values"]


# ------------------------------------------------------------- FwRunner -----


class S31UartModel:
    """The exact S31 UART0 + clock-select registers the firmware touches."""

    def __init__(self):
        self.u = UartSim()
        self.regs = {CLKRST: 0x83, UART + 0x14: 694, UART + 0x20: 0x1C,
                     UART + 0x98: 0}

    def read(self, addr, size):
        if addr == UART + 0x00:
            return self.u.read_rx()
        if addr == UART + 0x1C:
            return min(len(self.u.rx), 128)          # txcnt always 0
        if addr == UART + 0x90:
            return 0b1010                            # both AFIFOs empty
        if addr == UART + 0x98:
            return 0                                 # REG_UPDATE self-cleared
        return self.regs.get(addr, 0)

    def write(self, addr, size, val):
        if addr == UART + 0x00:
            self.u.write_tx(val & 0xFF)
            return
        self.regs[addr] = val


class FwRunner:
    def __init__(self, flat, verbose=False):
        self.uart = S31UartModel()
        org = SY.S31["load_addr"]
        self.sim = Sim(flat, org=org, entry=org,
                       ram=[(org, SY.S31["stack_top"] - org)],
                       mmio_read=self.uart.read, mmio_write=self.uart.write)
        self.bss = SY.S31["bss_addr"]
        self.verbose = verbose
        self.sim.run(max_steps=100000)   # execute through boot before settling
        self._settle()

    def _rd(self, off):
        return int.from_bytes(self.sim.read_mem(self.bss + off, 4), "little")

    def virtual_ms(self):
        return (self.sim.cycles + self.sim.cycle_offset) // CYC_MS

    def _settle(self, cap=4_000_000):
        """Run until the firmware is quiescent (ring drained, RX empty)."""
        stable = 0
        spent = 0
        while spent < cap:
            n0 = len(self.uart.u.tx)
            self.sim.run(max_steps=20000)
            spent += 20000
            if (not self.uart.u.rx and
                    self._rd(SY.V["RING_R"]) == self._rd(SY.V["RING_W"]) and
                    len(self.uart.u.tx) == n0):
                stable += 1
                if stable >= 2:
                    return
            else:
                stable = 0
        raise RuntimeError("firmware did not go quiescent")

    def advance_to(self, ms):
        # Chunked, so timer chains fire quasi-continuously like on silicon
        # (a single 60 s cycle_offset warp would postpone follow-on deadlines).
        cur = self.virtual_ms()
        while cur < ms:
            step = min(100, ms - cur)
            self.sim.cycle_offset += step * CYC_MS
            self.sim.run(max_steps=4000)
            cur = self.virtual_ms()
        self._settle()

    def feed(self, data):
        self.uart.u.feed(bytes(data))
        self._settle()

    def take_tx(self):
        out = bytes(self.uart.u.tx)
        del self.uart.u.tx[:]
        return out


# ------------------------------------------------------------ scenarios -----


class Duo:
    """Runs firmware and RefModel in lock-step on the same timed script."""

    def __init__(self, level, measure_ms=20000, verbose=False):
        _, flat, _, _ = SY.build(level, measure_ms)
        self.fw = FwRunner(flat, verbose)
        self.ref = RefModel(measure_ms)
        self.ref_enabled = (level >= 2)
        self.level = level
        self.checks = []
        self.verbose = verbose

    def at(self, ms, data=b"", note=""):
        """Advance both to >= ms, feed bytes, return (fw_reply, ref_reply)."""
        self.fw.advance_to(ms)
        t = self.fw.virtual_ms()
        self.ref.advance_to(t)
        if data:
            self.fw.feed(data)
            t = self.fw.virtual_ms()
            self.ref.advance_to(t)
            self.ref.feed(data)
        fw_out = self.fw.take_tx()
        ref_out = bytes(self.ref.tx)
        del self.ref.tx[:]
        return fw_out, ref_out

    def expect(self, name, got, want):
        ok = got == want
        self.checks.append((name, ok, got, want))
        tag = "ok  " if ok else "FAIL"
        print("  %s %s" % (tag, name))
        if not ok:
            print("       got  %s" % _h(got))
            print("       want %s" % _h(want))
        return ok

    def cross(self, name, fw_out, ref_out):
        """fw vs RefModel byte-exactness (levels >= 2)."""
        if not self.ref_enabled:
            return True
        return self.expect(name + " [vs ref]", fw_out, ref_out)


def _h(b):
    if len(b) > 96:
        return "%d bytes: %s ... %s" % (len(b), b[:48].hex(" "), b[-16:].hex(" "))
    return b.hex(" ") if b else "(empty)"


def count_fields(reply):
    return reply.count(bytes([ESC]))


CAPTURED_VU = bytes.fromhex(
    "027564656f6a7574756a6937736c1b4d1b3136392e311b34331b03")


def scenario_level0(v):
    print("--- L0: constant-status responder")
    d = Duo(0, verbose=v)
    fw, _ = d.at(10, frame(0x63))
    d.expect("poll -> '1'", fw, bytes.fromhex("026331 1b03".replace(" ", "")))
    fw, _ = d.at(20, frame(0x75, ["X", "M", "170.0", "30"]))
    d.expect("vU silent at L0", fw, b"")
    fw, _ = d.at(30, frame(0x7A))
    d.expect("unknown cmd silent", fw, b"")
    fw, _ = d.at(40, b"\x55\xaa\xff" + frame(0x63) + b"\x00\x01")
    d.expect("poll amid junk", fw, bytes.fromhex("0263311b03"))
    rng = random.Random(7)
    junk = bytes(rng.randrange(256) for _ in range(10240))
    fw, _ = d.at(50, junk)
    n_expected = _l0_garbage_expect(junk)
    d.expect("10KB garbage: only legit-formed polls answered",
             fw, n_expected)
    fw, _ = d.at(9000, frame(0x63))
    d.expect("alive after garbage", fw, bytes.fromhex("0263311b03"))
    return d.checks


def _l0_garbage_expect(junk):
    """L0 known-set = {sR}: replies random garbage would legitimately earn."""
    r = RefModel()
    r.state = 1
    r.dl_on = False
    out = bytearray()
    in_frame, raw = False, bytearray()
    for b in junk:
        if b == STX:
            in_frame, raw = True, bytearray()
            continue
        if not in_frame:
            continue
        if b == ETX:
            if raw and raw[0] == 0x63:
                out += frame(0x63, ["1"])
            in_frame, raw = False, bytearray()
            continue
        raw.append(b)
    return bytes(out)


def scenario_level1(v):
    print("--- L1: framer + state variable + timers")
    d = Duo(1, verbose=v)
    fw, _ = d.at(200, frame(0x63))
    d.expect("boot poll -> '0'", fw, bytes.fromhex("0263301b03"))
    fw, _ = d.at(1500, frame(0x63))
    d.expect("after 1 s -> '1'", fw, bytes.fromhex("0263311b03"))
    fw, _ = d.at(1600, frame(0x75, ["X", "M", "170.0", "30"]))
    d.expect("vU out of L1 scope: silent", fw, b"")
    fw, _ = d.at(1700, bytes([STX, 0x78]) + b"junk" + frame(0x63))
    d.expect("mid-frame STX restart", fw, bytes.fromhex("0263311b03"))
    fw, _ = d.at(1800, bytes([STX, ETX]) + frame(0x02) if False else
                 bytes([STX, ETX]))
    d.expect("empty frame dropped", fw, b"")
    return d.checks


def scenario_level2(v):
    print("--- L2: full vU handling")
    d = Duo(2, verbose=v)
    d.at(1500)  # -> state 1

    fw, rf = d.at(1600, frame(0x63))
    d.expect("poll '1'", fw, bytes.fromhex("0263311b03"))
    d.cross("poll '1'", fw, rf)

    fw, rf = d.at(1700, frame(0x75, ["u1", "X", "170.0", "30"]))
    d.expect("bad sex -> 5/1", fw, bytes.fromhex("0263351b311b03"))
    d.cross("bad sex", fw, rf)
    fw, rf = d.at(1800, frame(0x75, ["u1", "M", "12.0", "30"]))
    d.expect("bad height -> 5/2", fw, bytes.fromhex("0263351b321b03"))
    d.cross("bad height", fw, rf)
    fw, rf = d.at(1900, frame(0x75, ["u1", "M", "170.0", "199"]))
    d.expect("bad age -> 5/3", fw, bytes.fromhex("0263351b331b03"))
    d.cross("bad age", fw, rf)
    fw, rf = d.at(2000, frame(0x63))
    d.expect("still state 1 after errors", fw, bytes.fromhex("0263311b03"))
    d.cross("state after errors", fw, rf)

    fw, rf = d.at(2100, CAPTURED_VU)
    d.expect("captured 27-byte vU -> ACK", fw, bytes.fromhex("027503"))
    d.cross("captured vU", fw, rf)
    fw, rf = d.at(2200, frame(0x63))
    d.expect("measuring '2'", fw, bytes.fromhex("0263321b03"))
    d.cross("measuring", fw, rf)
    fw, rf = d.at(2300, CAPTURED_VU)
    d.expect("vU out-of-state: silent", fw, b"")
    d.cross("vU out-of-state", fw, rf)

    fw, rf = d.at(23000, frame(0x63))
    d.expect("after 20 s -> '3'", fw, bytes.fromhex("0263331b03"))
    d.cross("result ready", fw, rf)

    # 60 s result timeout -> 0 -> (1 s) -> 1  (3 at 22100, 0 at 82100, 1 at 83100)
    fw, rf = d.at(82500, frame(0x63))
    d.expect("timeout -> '0'", fw, bytes.fromhex("0263301b03"))
    d.cross("timeout", fw, rf)
    fw, rf = d.at(84500, frame(0x63))
    d.expect("-> '1' again", fw, bytes.fromhex("0263311b03"))
    d.cross("idle to id", fw, rf)

    # unterminated field drop: vU with junk tail == 1 field -> bad sex
    fw, rf = d.at(84600, bytes([STX, 0x75]) + b"abc" + bytes([ESC]) +
                  b"trailing" + bytes([ETX]))
    d.expect("unterminated tail dropped -> 1 field -> 5/1",
             fw, bytes.fromhex("0263351b311b03"))
    d.cross("unterminated", fw, rf)

    # 3-field vU: age "" -> atof 0.0 -> in range -> ACCEPTED (oracle quirk)
    fw, rf = d.at(84700, frame(0x75, ["u2", "F", "160.5"]))
    d.expect("3-field vU accepted (age '' == 0.0)", fw,
             bytes.fromhex("027503"))
    d.cross("3-field vU", fw, rf)
    return d.checks


def scenario_level3(v):
    print("--- L3: full clone incl. vR / misc commands")
    d = Duo(3, verbose=v)
    d.at(1500)

    # hub_sim_serial.ps1 sequence (with real 20 s measure)
    fw, rf = d.at(1600, frame(0x63))
    d.expect("1) poll '1'", fw, bytes.fromhex("0263311b03"))
    d.cross("1) poll", fw, rf)
    vu = frame(0x75, ["TESTCLIENT01", "M", "180.0", "35"])
    fw, rf = d.at(1700, vu)
    d.expect("2) vU ACK", fw, bytes.fromhex("027503"))
    d.cross("2) vU", fw, rf)
    fw, rf = d.at(1800, frame(0x63))
    d.expect("3) poll '2'", fw, bytes.fromhex("0263321b03"))
    d.cross("3) poll", fw, rf)
    fw, rf = d.at(22500, frame(0x63))
    d.expect("4) poll '3'", fw, bytes.fromhex("0263331b03"))
    d.cross("4) poll", fw, rf)
    fw, rf = d.at(22800, frame(0x64))
    d.expect("5) vR: 765 ESC-terminated fields", count_fields(fw), 765)
    d.expect("5) vR framing", (fw[:2], fw[-1:]),
             (bytes([STX, 0x64]), bytes([ETX])))
    d.cross("5) vR bytes", fw, rf)
    fw, rf = d.at(24500, frame(0x63))
    d.expect("6) post-result poll '1'", fw, bytes.fromhex("0263311b03"))
    d.cross("6) poll", fw, rf)
    fw, rf = d.at(24600, vu)
    d.expect("7) ...but vU here is ACCEPTED again (state 1)", fw,
             bytes.fromhex("027503"))
    d.cross("7) vU", fw, rf)
    # true out-of-state silence, state 2:
    fw, rf = d.at(24700, vu)
    d.expect("8) vU in state 2: ZERO reply bytes", fw, b"")
    d.cross("8) silence", fw, rf)

    # misc commands, mid-measuring
    fw, rf = d.at(24800, frame(0x6B))
    d.expect("kR measuring -> 1/70.2", fw,
             bytes([STX, 0x6B, 0x31, ESC]) + b"70.2" + bytes([ESC, ETX]))
    d.cross("kR", fw, rf)
    fw, rf = d.at(24900, frame(0x73))
    d.cross("sK ack", fw, rf)
    fw, rf = d.at(25000, frame(0x6C, ["1"]))
    d.cross("lO ack", fw, rf)
    fw, rf = d.at(25100, frame(0x74, ["2027-01-15 08:30:00"]))
    d.expect("tR ACK", fw, bytes.fromhex("027403"))
    d.cross("tR", fw, rf)
    fw, rf = d.at(25200, frame(0x74, ["not a date"]))
    d.expect("bad tR silent", fw, b"")
    d.cross("bad tR", fw, rf)
    fw, rf = d.at(25300, frame(0x77, ["WROTE_ID"]))
    d.expect("wR ACK", fw, bytes.fromhex("027703"))
    d.cross("wR", fw, rf)

    # second full cycle: vR content must now carry the tR clock + new user
    fw, rf = d.at(46000, frame(0x63))
    d.cross("poll '3' cycle 2", fw, rf)
    fw, rf = d.at(46200, frame(0x64))
    d.expect("vR cycle 2: 765 fields", count_fields(fw), 765)
    d.cross("vR cycle 2 bytes (tR-set RTC)", fw, rf)
    fields = fw[2:-1].split(bytes([ESC]))[:-1]
    d.expect("vR date field uses tR clock", fields[6][:8], b"2027/01/")

    # 10 KB garbage mid-session, in chunks, against both models
    rng = random.Random(0xEC)
    garbage = bytes(rng.randrange(256) for _ in range(10240))
    t = 47000
    fw_all, ref_all = bytearray(), bytearray()
    pos = 0
    while pos < len(garbage):
        n = rng.randrange(1, 700)
        fw, rf = d.at(t, garbage[pos:pos + n])
        fw_all += fw
        ref_all += rf
        pos += n
        t += rng.randrange(2, 40)
    d.expect("10KB garbage: fw replies == oracle replies",
             bytes(fw_all), bytes(ref_all))
    fw, rf = d.at(t + 500, frame(0x63))
    d.expect("alive after garbage", fw[:2], bytes([STX, 0x63]))
    d.cross("post-garbage poll", fw, rf)

    # empty-age quirk + vI + kR idle
    fw, rf = d.at(t + 600, frame(0x6B))
    d.cross("kR idle", fw, rf)
    return d.checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", type=int, default=None)
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args()
    levels = [args.level] if args.level is not None else [0, 1, 2, 3]
    all_checks = []
    for lv in levels:
        fn = {0: scenario_level0, 1: scenario_level1,
              2: scenario_level2, 3: scenario_level3}[lv]
        all_checks += fn(args.v)
    bad = [c for c in all_checks if not c[1]]
    print()
    print("%d checks, %d failed" % (len(all_checks), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
