#!/usr/bin/env python3
"""ext4 browser/extractor for the Korvo microSD dumper (COM6, read-only).

  python sdfs.py info
  python sdfs.py ls /biospace /usr/inbody
  python sdfs.py tree /biospace          (recursive listing, 2 levels)
  python sdfs.py get /biospace/_gv_580_data [/more/files ...]
  python sdfs.py head /biospace/filesystem_ver          (first 512 B, hexdump+text)

Files land in OUTDIR (default C:\\Users\\Dmytro\\inbodyDNO\\DNO3_sdcard_18C1).
The sector cache (sectors.pkl next to this script) makes repeated runs cheap.
"""
import hashlib
import os
import stat
import sys
import time

sys.path.insert(0, r"C:\Users\Dmytro\TensorCollapse\scripts")
import korvo_sd_raw as R  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ext4 import CachedDev, Ext4  # noqa: E402

PART_LBA = 1044480
PORT = "COM6"
OUTDIR = r"C:\Users\Dmytro\inbodyDNO\DNO3_sdcard_18C1"
CACHE = os.path.join(HERE, "sectors.pkl")

FT = {1: "-", 2: "d", 3: "c", 4: "b", 5: "p", 6: "s", 7: "l"}


def human_time(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "-"


def open_fs():
    s = R.connect(PORT, 2000000)
    dev = CachedDev(lambda lba, n: R.read(s, lba, n), CACHE)
    return s, dev, Ext4(dev, PART_LBA)


def cmd_info(fs):
    print(f"  volume label : {fs.volume_name!r}   uuid {fs.uuid}")
    print(f"  last mounted : {fs.last_mounted!r}")
    print(f"  block size   : {fs.block_size}   blocks {fs.blocks_count}  groups {fs.groups}")
    print(f"  inodes       : {fs.inodes_count} total, {fs.inodes_per_group}/group, size {fs.inode_size}")
    print(f"  blocks/group : {fs.blocks_per_group}   desc_size {fs.desc_size}  64bit={fs.is_64bit}")
    print(f"  features     : compat={fs.feat_compat:#x} incompat={fs.feat_incompat:#x} ro_compat={fs.feat_ro:#x}")
    names = []
    for bit, nm in [(0x1, "compression"), (0x2, "filetype"), (0x4, "recover"), (0x8, "journal_dev"),
                    (0x10, "meta_bg"), (0x40, "extents"), (0x80, "64bit"), (0x100, "mmp"),
                    (0x200, "flex_bg"), (0x2000, "dirdata"), (0x10000, "inline_data"), (0x20000, "encrypt")]:
        if fs.feat_incompat & bit:
            names.append(nm)
    print(f"  incompat     : {', '.join(names)}")


def listing(fs, path, indent=""):
    d = fs.resolve(path)
    if d is None:
        print(f"{indent}!! {path}: not found")
        return []
    if not d.is_dir():
        print(f"{indent}{path}: not a directory (mode {d.mode:o}, size {d.size})")
        return []
    ents = sorted(fs.listdir(d), key=lambda e: e[0])
    rows = []
    for name, num, ft in ents:
        if name in (".", ".."):
            continue
        ino = fs.inode(num)
        kind = FT.get(ft, "?")
        if kind == "?":
            kind = "d" if ino.is_dir() else ("l" if ino.is_lnk() else "-")
        extra = ""
        if ino.is_lnk():
            extra = " -> " + fs.readlink(ino)
        addr = "ext" if ino.uses_extents() else "blk"
        print(f"{indent}{kind}{stat.filemode(ino.mode)[1:]} {ino.size:>10}  {human_time(ino.mtime)}  "
              f"[i{num} {addr}]  {name}{extra}")
        rows.append((name, ino, kind))
    return rows


def cmd_get(fs, path):
    ino = fs.resolve(path)
    if ino is None:
        print(f"!! {path}: not found")
        return
    if ino.is_dir():
        print(f"!! {path}: is a directory")
        return
    rel = path.lstrip("/").replace("/", os.sep)
    dst = os.path.join(OUTDIR, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    print(f"  fetching {path} ({ino.size} B) ...")
    data = fs.read_file(ino, progress=ino.size > 200000)
    with open(dst, "wb") as f:
        f.write(data)
    os.utime(dst, (ino.atime, ino.mtime))
    print(f"  -> {dst}  {len(data)} B  sha256={hashlib.sha256(data).hexdigest()}  mtime={human_time(ino.mtime)}")


def cmd_head(fs, path, n=512):
    ino = fs.resolve(path)
    if ino is None:
        print(f"!! {path}: not found")
        return
    data = fs.read_file(ino, limit=n)
    print(f"  {path}  size={ino.size} mtime={human_time(ino.mtime)}")
    print("  text: " + repr(data[:400]))


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    cmd, rest = args[0], args[1:]
    s, dev, fs = open_fs()
    try:
        if cmd == "info":
            cmd_info(fs)
        elif cmd == "ls":
            for p in rest:
                print(f"\n=== {p} ===")
                listing(fs, p)
        elif cmd == "tree":
            for p in rest:
                print(f"\n=== {p} ===")
                for name, ino, kind in listing(fs, p):
                    if kind == "d":
                        print(f"  --- {p.rstrip('/')}/{name} ---")
                        listing(fs, f"{p.rstrip('/')}/{name}", indent="    ")
        elif cmd == "get":
            for p in rest:
                cmd_get(fs, p)
        elif cmd == "head":
            for p in rest:
                cmd_head(fs, p)
        else:
            print("unknown command", cmd)
    finally:
        dev.flush()
        print(f"[cache] {len(dev.cache)} sectors, {dev.bytes_read/1024:.0f} KB fetched this run")
        s.close()


if __name__ == "__main__":
    main()
