#!/usr/bin/env python3
"""Pull every file off the Korvo-1 microSD via the sd_dump firmware
(firmware/boards/korvo-s31/sd_dump). Usage:
    python scripts/korvo_sd_pull.py --port COM6 --out <dir>
Files are written under <dir>, CRC32-verified, and a manifest.txt is produced."""
import argparse
import os
import sys
import time
import zlib

import serial


def rl(s):
    b = s.readline()
    if not b:
        raise TimeoutError("board silent")
    return b.decode("utf-8", "replace").rstrip("\r\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM6")
    ap.add_argument("--out", required=True)
    ap.add_argument("--baud", type=int, default=2000000)
    a = ap.parse_args()
    s = serial.Serial(a.port, a.baud, timeout=20)
    s.dtr = False
    s.rts = True
    time.sleep(0.1)
    s.rts = False  # hard reset
    t0 = time.time()
    ready = None
    while time.time() - t0 < 20:
        l = rl(s)
        if "SDDUMP_READY" in l:
            l = l[l.index("SDDUMP_READY"):]
            ready = l
            break
        if "SDDUMP_FAIL" in l:
            sys.exit(f"[-] {l}")
    if not ready:
        sys.exit("[-] no SDDUMP_READY")
    print("[+]", ready)
    s.reset_input_buffer()
    s.write(b"LIST\n")
    files, dirs = [], []
    while True:
        l = rl(s)
        if l == "END":
            break
        if l.startswith("D "):
            dirs.append(l[2:])
        elif l.startswith("F "):
            sz, p = l[2:].split(" ", 1)
            files.append((p, int(sz)))
        else:
            print("[!]", l)
    total = sum(sz for _, sz in files)
    print(f"[+] {len(dirs)} dirs, {len(files)} files, {total / 1e6:.1f} MB")
    os.makedirs(a.out, exist_ok=True)
    for d in dirs:
        os.makedirs(os.path.join(a.out, d.lstrip("/")), exist_ok=True)
    man = open(os.path.join(a.out, "manifest.txt"), "w", encoding="utf-8")
    man.write(ready + "\n")
    done = bad = 0
    t0 = time.time()
    for p, sz in files:
        s.write(f"GET {p}\n".encode())
        l = rl(s)
        if not l.startswith("SIZE "):
            print(f"[-] {p}: {l}")
            bad += 1
            continue
        n = int(l[5:])
        data = bytearray()
        while len(data) < n:
            c = s.read(min(65536, n - len(data)))
            if not c:
                break
            data += c
        crc_l = rl(s)
        ok = len(data) == n and crc_l == f"CRC {zlib.crc32(data):08x}"
        dst = os.path.join(a.out, p.lstrip("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(data)
        done += n
        bad += not ok
        tag = "OK " if ok else "BAD"
        man.write(f"{tag} {n:>10} {p}\n")
        el = time.time() - t0
        rate = done / el / 1e3 if el else 0
        print(f"\r  {done / 1e6:7.1f}/{total / 1e6:.1f} MB  {rate:6.0f} KB/s  {tag} {p[:60]:<60}", end="", flush=True)
    print()
    man.close()
    print(f"[{'+' if not bad else '-'}] done, {bad} bad files, {time.time() - t0:.0f}s -> {a.out}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
