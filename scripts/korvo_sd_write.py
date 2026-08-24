#!/usr/bin/env python3
"""Write a raw disk image to the microSD in the Korvo-1 via the sd_dump firmware.
    python scripts/korvo_sd_write.py --port COM6 --image sysimage-sdcard.img [--lba 0] [--verify]
Streams 16 KB chunks (WRITE <lba> <n>), checks the board's CRC32 of each chunk, and with
--verify reads everything back and compares CRC32. ~200 KB/s (UART-bound).
THIS OVERWRITES THE CARD FROM --lba ONWARDS. Back it up first (korvo_sd_pull/raw)."""
import argparse
import gzip
import os
import sys
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import korvo_sd_raw as R  # noqa: E402

SEC = 512
CHUNK = 16384  # must match CHUNK in sd_dump.c


def write_chunk(s, lba, data):
    n = len(data) // SEC
    s.write(f"WRITE {lba} {n}\n".encode())
    l = R.rl(s)
    if l != "GO":
        raise RuntimeError(f"WRITE refused: {l}")
    s.write(data)
    s.flush()
    l = R.rl(s)
    if l != f"CRC {zlib.crc32(data):08x}":
        raise RuntimeError(f"chunk @{lba}: {l}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM6")
    ap.add_argument("--baud", type=int, default=2000000)
    ap.add_argument("--image", required=True, help=".img or .img.gz")
    ap.add_argument("--lba", type=int, default=0)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    a = ap.parse_args()

    opener = gzip.open if a.image.endswith(".gz") else open
    with opener(a.image, "rb") as f:
        img = f.read()
    pad = (-len(img)) % SEC
    img += b"\0" * pad
    total = len(img)
    print(f"[+] image {a.image}: {total / 1e6:.1f} MB ({total // SEC} sectors), padded {pad} B")

    s = R.connect(a.port, a.baud)
    if not a.yes:
        ans = input(f"    overwrite card on {a.port} from LBA {a.lba}? [y/N] ")
        if ans.strip().lower() != "y":
            sys.exit("aborted")

    t0 = time.time()
    off = 0
    while off < total:
        d = img[off:off + CHUNK]
        write_chunk(s, a.lba + off // SEC, d)
        off += len(d)
        el = time.time() - t0
        print(f"\r  write {off / 1e6:8.1f}/{total / 1e6:.1f} MB  {off / el / 1e3 if el else 0:6.0f} KB/s  eta {((total - off) / (off / el)) if off and el else 0:5.0f}s", end="", flush=True)
    print(f"\n[+] written in {time.time() - t0:.0f}s")

    if a.verify:
        t0 = time.time()
        off = 0
        bad = 0
        while off < total:
            n = min(CHUNK, total - off)
            back = R.read(s, a.lba + off // SEC, n // SEC)
            if back != img[off:off + n]:
                bad += 1
                print(f"\n[-] mismatch at LBA {a.lba + off // SEC}")
            off += n
            el = time.time() - t0
            print(f"\r  verify {off / 1e6:8.1f}/{total / 1e6:.1f} MB  {off / el / 1e3 if el else 0:6.0f} KB/s", end="", flush=True)
        print(f"\n[{'+' if not bad else '-'}] verify: {bad} bad chunks")
        sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
