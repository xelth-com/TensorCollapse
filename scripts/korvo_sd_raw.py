#!/usr/bin/env python3
"""Raw-sector access to the Korvo-1 microSD via the sd_dump firmware.
    python scripts/korvo_sd_raw.py --port COM6 info            # card + partition table
    python scripts/korvo_sd_raw.py --port COM6 dump <lba> <n> <out.bin>
CRC32-verified. Bandwidth is UART-bound (~200 KB/s at 2 Mbps)."""
import argparse
import struct
import sys
import time
import zlib

import serial


def rl(s):
    b = s.readline()
    if not b:
        raise TimeoutError("board silent")
    return b.decode("utf-8", "replace").rstrip("\r\n")


def connect(port, baud):
    s = serial.Serial(port, baud, timeout=20)
    s.dtr = False
    s.rts = True
    time.sleep(0.1)
    s.rts = False  # hard reset; boot log at 115200 shows as garbage, skip it
    t0 = time.time()
    while time.time() - t0 < 20:
        l = rl(s)
        if "SDDUMP_READY" in l:
            l = l[l.index("SDDUMP_READY"):]
            print("[+]", l)
            s.reset_input_buffer()
            return s
        if "SDDUMP_FAIL" in l:
            sys.exit(f"[-] {l}")
    sys.exit("[-] no SDDUMP_READY")


def read(s, lba, n, progress=False):
    s.write(f"READ {lba} {n}\n".encode())
    l = rl(s)
    if not l.startswith("SIZE "):
        raise RuntimeError(l)
    size = int(l[5:])
    data = bytearray()
    t0 = time.time()
    while len(data) < size:
        c = s.read(min(65536, size - len(data)))
        if not c:
            raise TimeoutError("short read")
        data += c
        if progress:
            el = time.time() - t0
            print(f"\r  {len(data) / 1e6:8.1f}/{size / 1e6:.1f} MB  {len(data) / el / 1e3 if el else 0:6.0f} KB/s", end="", flush=True)
    if progress:
        print()
    crc_l = rl(s)
    if crc_l != f"CRC {zlib.crc32(data):08x}":
        raise RuntimeError(f"CRC mismatch: {crc_l}")
    return bytes(data)


def parse_mbr(b):
    if b[510:512] != b"\x55\xaa":
        print("  no 0x55AA boot signature")
        return None
    parts = []
    for i in range(4):
        e = b[446 + 16 * i: 446 + 16 * (i + 1)]
        boot, ptype, start, count = e[0], e[4], struct.unpack_from("<I", e, 8)[0], struct.unpack_from("<I", e, 12)[0]
        if ptype:
            parts.append((i + 1, ptype, start, count, boot))
    return parts


def parse_gpt(hdr, entries):
    if hdr[:8] != b"EFI PART":
        return None
    n, esz = struct.unpack_from("<II", hdr, 80)
    out = []
    for i in range(n):
        e = entries[i * esz:(i + 1) * esz]
        if len(e) < 56 or e[:16] == b"\0" * 16:
            continue
        first, last = struct.unpack_from("<QQ", e, 32)
        name = e[56:128].decode("utf-16-le", "replace").rstrip("\0")
        out.append((i + 1, first, last - first + 1, name, e[:16].hex()))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM6")
    ap.add_argument("--baud", type=int, default=2000000)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    d = sub.add_parser("dump")
    d.add_argument("lba", type=int)
    d.add_argument("n", type=int)
    d.add_argument("out")
    a = ap.parse_args()
    s = connect(a.port, a.baud)

    if a.cmd == "info":
        s.write(b"CARD\n")
        while True:
            l = rl(s)
            if l == "END":
                break
            print("  " + l)
        mbr = read(s, 0, 1)
        print("[+] MBR:")
        parts = parse_mbr(mbr)
        for p in parts or []:
            n, t, st, cnt, boot = p
            print(f"  p{n} type=0x{t:02x} start={st} sectors={cnt} ({cnt * 512 / 1e9:.2f} GB){' boot' if boot == 0x80 else ''}")
        if parts and any(p[1] == 0xEE for p in parts):
            gpt = read(s, 1, 33)
            gparts = parse_gpt(gpt[:512], gpt[512:])
            print("[+] GPT:")
            for n, first, cnt, name, guid in gparts or []:
                print(f"  p{n} start={first} sectors={cnt} ({cnt * 512 / 1e9:.2f} GB) name='{name}' type={guid}")
        # peek at each partition's first sector for a filesystem hint
        for p in parts or []:
            b = read(s, p[2], 3)
            hint = "?"
            if b[510:512] == b"\x55\xaa" and b[3:11].strip():
                hint = f"boot sector OEM='{b[3:11].decode('ascii', 'replace')}'"
            if b[1024 + 56:1024 + 58] == b"\x53\xef":
                hint = "ext2/3/4 superblock"
            print(f"  p{p[0]}: {hint}")
    else:
        data = read(s, a.lba, a.n, progress=True)
        with open(a.out, "wb") as f:
            f.write(data)
        print(f"[+] wrote {len(data)} bytes -> {a.out}")


if __name__ == "__main__":
    main()
