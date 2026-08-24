#!/usr/bin/env python3
"""In-place FAT file surgery on the Korvo-1 microSD via the sd_dump firmware (raw sectors).
Recovery tool: replace the DATA of an existing same-size file and/or rename directory
entries without touching the FAT. Supports FAT16/FAT32 root + subdirs, long names.

    python scripts/korvo_sd_fatfile.py --port COM6 --part 1 ls [/dir]
    python scripts/korvo_sd_fatfile.py --port COM6 --part 1 replace /file.bin local.bin   # same size only
    python scripts/korvo_sd_fatfile.py --port COM6 --part 1 rename /old.name /new.name
    python scripts/korvo_sd_fatfile.py --port COM6 --part 1 delete /file.name
Partition index is 1-based over GPT (preferred) or MBR entries."""
import argparse
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import korvo_sd_raw as R  # noqa: E402

SEC = 512


def lfn_checksum(sfn11):
    s = 0
    for c in sfn11:
        s = ((s >> 1) | ((s & 1) << 7)) + c
        s &= 0xFF
    return s


class Fat:
    def __init__(self, s, part_lba):
        self.s = s
        self.base = part_lba
        bs = R.read(s, part_lba, 1)
        self.bps = struct.unpack_from("<H", bs, 11)[0]
        self.spc = bs[13]
        self.rsvd = struct.unpack_from("<H", bs, 14)[0]
        self.nfats = bs[16]
        self.root_ents = struct.unpack_from("<H", bs, 17)[0]
        tot16 = struct.unpack_from("<H", bs, 19)[0]
        fatsz16 = struct.unpack_from("<H", bs, 22)[0]
        tot32 = struct.unpack_from("<I", bs, 32)[0]
        fatsz32 = struct.unpack_from("<I", bs, 36)[0]
        self.fatsz = fatsz16 or fatsz32
        self.total = tot16 or tot32
        self.root_dir_secs = (self.root_ents * 32 + self.bps - 1) // self.bps
        self.fat_lba = self.base + self.rsvd
        self.root_lba = self.fat_lba + self.nfats * self.fatsz
        self.data_lba = self.root_lba + self.root_dir_secs
        clusters = (self.total - (self.rsvd + self.nfats * self.fatsz + self.root_dir_secs)) // self.spc
        self.fat32 = clusters >= 65525
        self.root_clus = struct.unpack_from("<I", bs, 44)[0] if self.fat32 else 0
        assert self.bps == SEC, f"unsupported bytes/sector {self.bps}"
        print(f"[+] {'FAT32' if self.fat32 else 'FAT16'} spc={self.spc} fat@{self.fat_lba} root@{self.root_lba} data@{self.data_lba} clusters={clusters}")
        self._fat_cache = {}

    def clus_lba(self, c):
        return self.data_lba + (c - 2) * self.spc

    def fat_next(self, c):
        if self.fat32:
            off = c * 4
        else:
            off = c * 2
        lba = self.fat_lba + off // SEC
        if lba not in self._fat_cache:
            self._fat_cache[lba] = R.read(self.s, lba, 1)
        sec = self._fat_cache[lba]
        if self.fat32:
            v = struct.unpack_from("<I", sec, off % SEC)[0] & 0x0FFFFFFF
            return None if v >= 0x0FFFFFF8 else v
        v = struct.unpack_from("<H", sec, off % SEC)[0]
        return None if v >= 0xFFF8 else v

    def chain(self, c):
        out = []
        while c and c >= 2 and len(out) < 1_000_000:
            out.append(c)
            c = self.fat_next(c)
        return out

    def dir_sectors(self, first_clus):
        """list of LBAs holding this directory (root for FAT16 if first_clus==0)"""
        if first_clus == 0 and not self.fat32:
            return list(range(self.root_lba, self.root_lba + self.root_dir_secs))
        if first_clus == 0:
            first_clus = self.root_clus
        lbas = []
        for c in self.chain(first_clus):
            lbas += list(range(self.clus_lba(c), self.clus_lba(c) + self.spc))
        return lbas

    def read_dir(self, first_clus):
        """-> list of entries: dict(name, sfn, attr, clus, size, slots=[(lba, off), ...] incl. LFN slots)"""
        lbas = self.dir_sectors(first_clus)
        ents = []
        lfn = []
        slots = []
        for lba in lbas:
            sec = R.read(self.s, lba, 1)
            for off in range(0, SEC, 32):
                e = sec[off:off + 32]
                if e[0] == 0:
                    return ents
                if e[0] == 0xE5:
                    lfn, slots = [], []
                    continue
                attr = e[11]
                if attr == 0x0F:
                    lfn.append((e[0] & 0x1F, e[1:11] + e[14:26] + e[28:32]))
                    slots.append((lba, off))
                    continue
                sfn = e[:11]
                name = None
                if lfn:
                    parts = [p for _, p in sorted(lfn, key=lambda x: x[0])]
                    raw = b"".join(parts)
                    name = raw.decode("utf-16-le", "replace").split("￿")[0].rstrip("\0")
                if not name:
                    base = sfn[:8].decode("ascii", "replace").rstrip()
                    ext = sfn[8:].decode("ascii", "replace").rstrip()
                    name = base + ("." + ext if ext else "")
                clus = struct.unpack_from("<H", e, 26)[0] | (struct.unpack_from("<H", e, 20)[0] << 16 if self.fat32 else 0)
                size = struct.unpack_from("<I", e, 28)[0]
                ents.append({"name": name, "sfn": sfn, "attr": attr, "clus": clus, "size": size, "slots": slots + [(lba, off)]})
                lfn, slots = [], []
        return ents

    def lookup(self, path):
        parts = [p for p in path.strip("/").split("/") if p]
        clus = 0
        ent = None
        for i, p in enumerate(parts):
            ents = self.read_dir(clus)
            m = [e for e in ents if e["name"].lower() == p.lower()]
            if not m:
                raise FileNotFoundError(path)
            ent = m[0]
            if i < len(parts) - 1:
                clus = ent["clus"]
        return ent

    def write_sectors(self, lba, data):
        assert len(data) % SEC == 0
        import zlib
        self.s.write(f"WRITE {lba} {len(data) // SEC}\n".encode())
        l = R.rl(self.s)
        if l != "GO":
            raise RuntimeError(l)
        self.s.write(data)
        self.s.flush()
        l = R.rl(self.s)
        if l != f"CRC {zlib.crc32(data):08x}":
            raise RuntimeError(f"write @{lba}: {l}")

    def patch_entry_bytes(self, lba, off, new32):
        sec = bytearray(R.read(self.s, lba, 1))
        sec[off:off + 32] = new32
        self.write_sectors(lba, bytes(sec))
        self._fat_cache.pop(lba, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM6")
    ap.add_argument("--baud", type=int, default=2000000)
    ap.add_argument("--part", type=int, default=1)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ls"); p.add_argument("dir", nargs="?", default="/")
    p = sub.add_parser("replace"); p.add_argument("path"); p.add_argument("local")
    p = sub.add_parser("rename"); p.add_argument("path"); p.add_argument("newname")
    p = sub.add_parser("delete"); p.add_argument("path")
    a = ap.parse_args()
    s = R.connect(a.port, a.baud)
    mbr = R.read(s, 0, 1)
    parts = R.parse_mbr(mbr) or []
    if parts and any(pp[1] == 0xEE for pp in parts):
        gpt = R.read(s, 1, 33)
        gparts = R.parse_gpt(gpt[:512], gpt[512:])
        start = gparts[a.part - 1][1]
    else:
        start = parts[a.part - 1][2]
    print(f"[+] partition {a.part} starts at LBA {start}")
    fs = Fat(s, start)

    if a.cmd == "ls":
        d = fs.lookup(a.dir) if a.dir.strip("/") else {"clus": 0}
        for e in fs.read_dir(d["clus"]):
            print(f"  {'<DIR>' if e['attr'] & 0x10 else e['size']:>10}  clus={e['clus']:<8} {e['name']}")
    elif a.cmd == "replace":
        e = fs.lookup(a.path)
        data = open(a.local, "rb").read()
        if len(data) != e["size"]:
            sys.exit(f"[-] size mismatch: file on card {e['size']} vs local {len(data)} (same-size only)")
        chain = fs.chain(e["clus"])
        csz = fs.spc * SEC
        need = (len(data) + csz - 1) // csz
        if len(chain) < need:
            sys.exit(f"[-] chain too short: {len(chain)} clusters for {need}")
        pad = data + b"\0" * (need * csz - len(data))
        for i, c in enumerate(chain[:need]):
            fs.write_sectors(fs.clus_lba(c), pad[i * csz:(i + 1) * csz])
        back = b"".join(R.read(s, fs.clus_lba(c), fs.spc) for c in chain[:need])[:len(data)]
        print("[+] replaced and verified" if back == data else "[-] VERIFY FAILED")
        sys.exit(0 if back == data else 1)
    elif a.cmd == "delete":
        e = fs.lookup(a.path)
        for lba, off in e["slots"]:
            sec = bytearray(R.read(s, lba, 1))
            sec[off] = 0xE5
            fs.write_sectors(lba, bytes(sec))
        print(f"[+] deleted {a.path} ({len(e['slots'])} slots)")
    elif a.cmd == "rename":
        e = fs.lookup(a.path)
        new = a.newname
        lfn_slots = e["slots"][:-1]
        need = (len(new) + 12) // 13
        if need > len(lfn_slots):
            sys.exit(f"[-] new name needs {need} LFN slots, entry has {len(lfn_slots)}")
        chk = lfn_checksum(e["sfn"])
        buf = new.encode("utf-16-le") + b"\0\0"
        buf += b"\xff" * (need * 26 - len(buf))
        # LFN slots on disk are stored last-first: slots[0] is the highest sequence number
        for i in range(need):
            seq = need - i
            chunk = buf[(seq - 1) * 26:seq * 26]
            ent = bytes([seq | (0x40 if seq == need else 0)]) + chunk[:10] + b"\x0f\x00" + bytes([chk]) + chunk[10:22] + b"\0\0" + chunk[22:26]
            lba, off = lfn_slots[len(lfn_slots) - need + i]
            fs.patch_entry_bytes(lba, off, ent)
        # surplus leading LFN slots (if the old name was longer) -> deleted
        for lba, off in lfn_slots[:len(lfn_slots) - need]:
            sec = bytearray(R.read(s, lba, 1)); sec[off] = 0xE5; fs.write_sectors(lba, bytes(sec))
        print(f"[+] renamed {a.path} -> {new}")
        print("   now:", [x["name"] for x in fs.read_dir(fs.lookup(os.path.dirname(a.path) or "/")["clus"] if os.path.dirname(a.path).strip("/") else 0)])


if __name__ == "__main__":
    main()
