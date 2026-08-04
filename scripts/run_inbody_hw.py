#!/usr/bin/env python3
"""
run_inbody_hw.py -- load the synthesized InBody responder onto the ESP32-S31
coreboard via esptool load_ram and grade it over the wire at 19200 8N1.

Mirrors the xelixir hub_sim_serial.ps1 session (which needs the C emulator's
console to shorten the measure time; here the bench schema bakes measure=2 s),
plus the 10 KB mid-session garbage robustness test, with expected replies
computed by the same RefModel used for the ISS verification.

  python scripts/run_inbody_hw.py --port COM7 \
      --image firmware/synth/inbody_responder/out/responder_l3_bench.ram.bin
"""

import argparse
import json
import random
import subprocess
import sys
import time
import os

import serial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_inbody_synth import RefModel, frame, count_fields, _h  # noqa: E402

STX, ETX, ESC = 0x02, 0x03, 0x1B
CHECKS = []


def check(name, got, want):
    ok = got == want
    CHECKS.append((name, ok))
    print("  %s %s" % ("ok  " if ok else "FAIL", name))
    if not ok:
        print("       got  %s" % (_h(got) if isinstance(got, (bytes, bytearray)) else got))
        print("       want %s" % (_h(want) if isinstance(want, (bytes, bytearray)) else want))
    return ok


def load_ram(port, image):
    cmd = [sys.executable, "-m", "esptool", "--chip", "esp32s31",
           "--port", port, "--no-stub", "load-ram", image]
    print("[*] %s" % " ".join(cmd[2:]))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        cmd[cmd.index("load-ram")] = "load_ram"      # esptool v4 spelling
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    tail = (r.stdout or "") + (r.stderr or "")
    print("    " + " | ".join(tail.strip().splitlines()[-3:]))
    if r.returncode != 0:
        raise SystemExit("esptool load_ram failed")


def open_port(port):
    s = serial.Serial()
    s.port = port
    s.baudrate = 19200
    s.bytesize = 8
    s.parity = "N"
    s.stopbits = 1
    s.dtr = False              # auto-program circuit: keep EN/BOOT released
    s.rts = False
    s.timeout = 0.05
    s.open()
    return s


def read_reply(s, quiet_ms=300, max_ms=4000):
    buf = bytearray()
    t0 = time.monotonic()
    last = t0
    while (time.monotonic() - t0) * 1000 < max_ms:
        chunk = s.read(256)
        if chunk:
            buf += chunk
            last = time.monotonic()
        elif buf and (time.monotonic() - last) * 1000 > quiet_ms:
            break
    return bytes(buf)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM7")
    ap.add_argument("--image", required=True)
    ap.add_argument("--measure-ms", type=int, default=2000)
    ap.add_argument("--skip-garbage", action="store_true")
    args = ap.parse_args()

    load_ram(args.port, args.image)
    time.sleep(0.8)                      # esptool releases port; board boots
    s = open_port(args.port)
    time.sleep(0.5)
    s.reset_input_buffer()

    print("--- hub session (hub_sim_serial.ps1 dialect) ---")
    # 1) poll until state '1' (boot -> 0 -> 1 after 1 s)
    digit = None
    for _ in range(8):
        s.write(frame(0x63))
        r = read_reply(s)
        if len(r) >= 3:
            digit = chr(r[2])
            if digit == "1":
                break
        time.sleep(0.4)
    check("1) sR poll reaches state '1'", r, bytes.fromhex("0263311b03"))

    vu = frame(0x75, ["TESTCLIENT01", "M", "180.0", "35"])
    s.write(vu)
    r = read_reply(s)
    check("2) vU -> ACK 02 75 03", r, bytes.fromhex("027503"))

    s.write(frame(0x63))
    r = read_reply(s)
    check("3) sR poll -> '2' measuring", r, bytes.fromhex("0263321b03"))

    digit = ""
    polls = 0
    for i in range(15):
        time.sleep(0.5)
        s.write(frame(0x63))
        r = read_reply(s)
        polls += 1
        if len(r) >= 3:
            digit = chr(r[2])
        if digit == "3":
            break
    check("4) polled to '3' (result ready), %d polls" % polls, digit, "3")

    s.write(frame(0x64))
    r = read_reply(s, 500, 8000)
    nf = count_fields(r)
    check("5) vR field count == 765", nf, 765)
    check("5) vR framing STX 'd' ... ETX",
          (r[:2], r[-1:]), (bytes([STX, 0x64]), bytes([ETX])))
    print("     vR frame: %d bytes; head: %s" %
          (len(r), r[:60].decode("latin1", "replace")
           .replace("\x1b", "|").replace("\x02", "#").replace("\x03", "#")))
    vr_frame = r

    time.sleep(1.2)                      # post-result: 0 -> (1 s) -> 1
    s.write(frame(0x63))
    r = read_reply(s)
    check("6) post-result poll -> '1'", r, bytes.fromhex("0263311b03"))

    # 7) force out-of-state: accept a vU (state->2), then fire another vU
    s.write(vu)
    r = read_reply(s)
    check("7a) vU accepted again", r, bytes.fromhex("027503"))
    s.write(vu)
    r = read_reply(s, 300, 1500)
    check("7b) vU in state 2 -> ZERO reply bytes", r, b"")

    ok_all = True
    if not args.skip_garbage:
        print("--- 10 KB random garbage, mid-session ---")
        rng = random.Random(0xEC)
        garbage = bytes(rng.randrange(256) for _ in range(10240))
        ref = RefModel(args.measure_ms)
        ref.state = 2                    # measuring right now (vU just accepted)
        ref.dl_on = False                # transitions handled manually below
        got = bytearray()
        pos = 0
        t_start = time.monotonic()
        while pos < len(garbage):
            n = rng.randrange(1, 700)
            chunk = garbage[pos:pos + n]
            # keep RefModel's state digit in sync with the real elapsed time
            el = (time.monotonic() - t_start) * 1000
            ref.state = 2 if el < args.measure_ms else 3
            s.write(chunk)
            ref.feed(chunk)
            pos += n
            got += read_reply(s, 120, 2500)
        got += read_reply(s, 400, 2000)
        want = bytes(ref.tx)
        check("garbage replies == oracle replies (%d bytes)" % len(want),
              bytes(got), want)
        s.write(frame(0x63))
        r = read_reply(s)
        check("alive after garbage (status reply)", r[:2], bytes([STX, 0x63]))

    bad = [n for n, ok in CHECKS if not ok]
    verdict = "INBODY_SYNTH_HW_OK" if not bad else "INBODY_SYNTH_HW_FAIL"
    print()
    print("%s  (%d checks, %d failed)" % (verdict, len(CHECKS), len(bad)))
    report = {
        "verdict": verdict,
        "port": args.port,
        "image": args.image,
        "checks": [{"name": n, "ok": ok} for n, ok in CHECKS],
        "vr_bytes": len(vr_frame),
    }
    out = os.path.join(os.path.dirname(os.path.abspath(args.image)),
                       "hw_report.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print("report -> %s" % out)
    s.close()
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
