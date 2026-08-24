#!/usr/bin/env python3
"""Minimal read-only ext4 reader on top of a raw-sector block device.

Designed for very slow transports (UART/SD dumper at ~200 KB/s): every read goes
through a persistent on-disk sector cache, and only the metadata actually needed
for navigation is fetched (superblock, the relevant group descriptors, the
relevant inode-table blocks, directory blocks, and the data blocks of the files
we ask for). Nothing is ever written to the card.

Supports: extents (ext4) and the classic 12 direct + 1/2/3 indirect block map
(ext2/3 style), 64-bit group descriptors, flex_bg (irrelevant for reading),
linear directory blocks (htree dirs are read as linear, which is valid).
"""
import os
import pickle
import struct
import sys

SECTOR = 512

EXT4_EXTENTS_FL = 0x00080000
EXT4_INLINE_DATA_FL = 0x10000000

S_IFMT = 0o170000
S_IFDIR = 0o040000
S_IFREG = 0o100000
S_IFLNK = 0o120000


class CachedDev:
    """Raw sector reader with a persistent cache. `raw(lba, n) -> bytes`."""

    def __init__(self, raw, cache_path=None, readahead=8):
        self._raw = raw
        self.cache = {}
        self.cache_path = cache_path
        self.readahead = readahead
        self.hits = 0
        self.misses = 0
        self.bytes_read = 0
        if cache_path and os.path.exists(cache_path):
            with open(cache_path, "rb") as f:
                self.cache = pickle.load(f)
            print(f"[cache] loaded {len(self.cache)} sectors from {cache_path}")

    def flush(self):
        if not self.cache_path:
            return
        tmp = self.cache_path + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump(self.cache, f, protocol=4)
        os.replace(tmp, self.cache_path)

    def read(self, lba, n):
        missing = [l for l in range(lba, lba + n) if l not in self.cache]
        if missing:
            # group the missing sectors into contiguous runs and fetch each run
            runs = []
            start = prev = missing[0]
            for l in missing[1:]:
                if l == prev + 1:
                    prev = l
                    continue
                runs.append((start, prev - start + 1))
                start = prev = l
            runs.append((start, prev - start + 1))
            for rl, rn in runs:
                # pad short runs up to `readahead` sectors; metadata is clustered
                rn2 = max(rn, self.readahead)
                data = self._raw(rl, rn2)
                self.bytes_read += len(data)
                self.misses += rn2
                for i in range(rn2):
                    self.cache[rl + i] = data[i * SECTOR:(i + 1) * SECTOR]
        self.hits += n
        return b"".join(self.cache[l] for l in range(lba, lba + n))


class Extent:
    __slots__ = ("block", "len", "start", "uninit")

    def __init__(self, block, ln, start):
        self.block = block
        self.uninit = ln > 32768
        self.len = ln - 32768 if self.uninit else ln
        self.start = start


class Inode:
    def __init__(self, fs, num, raw):
        self.fs = fs
        self.num = num
        self.raw = raw
        (self.mode, self.uid, size_lo, self.atime, self.ctime, self.mtime,
         self.dtime, self.gid, self.links, self.blocks_lo) = struct.unpack_from("<HHIIIIIHHI", raw, 0)
        self.flags = struct.unpack_from("<I", raw, 32)[0]
        self.i_block = raw[40:100]
        size_hi = struct.unpack_from("<I", raw, 108)[0]
        self.size = size_lo | (size_hi << 32) if self.is_reg() else size_lo

    def is_dir(self):
        return (self.mode & S_IFMT) == S_IFDIR

    def is_reg(self):
        return (self.mode & S_IFMT) == S_IFREG

    def is_lnk(self):
        return (self.mode & S_IFMT) == S_IFLNK

    def uses_extents(self):
        return bool(self.flags & EXT4_EXTENTS_FL)


class Ext4:
    def __init__(self, dev, part_lba):
        self.dev = dev
        self.part_lba = part_lba
        sb = dev.read(part_lba + 2, 2)  # superblock at byte offset 1024, 1 KB long
        if struct.unpack_from("<H", sb, 56)[0] != 0xEF53:
            raise RuntimeError("no ext2/3/4 magic")
        self.sb = sb
        u32 = lambda o: struct.unpack_from("<I", sb, o)[0]
        u16 = lambda o: struct.unpack_from("<H", sb, o)[0]
        self.inodes_count = u32(0)
        self.blocks_count = u32(4) | (u32(0x150) << 32)
        self.first_data_block = u32(20)
        self.block_size = 1024 << u32(24)
        self.blocks_per_group = u32(32)
        self.inodes_per_group = u32(40)
        self.rev = u32(76)
        self.inode_size = u16(88) if self.rev >= 1 else 128
        self.feat_compat = u32(92)
        self.feat_incompat = u32(96)
        self.feat_ro = u32(100)
        self.volume_name = sb[120:136].rstrip(b"\0").decode("ascii", "replace")
        self.last_mounted = sb[136:200].rstrip(b"\0").decode("ascii", "replace")
        self.uuid = sb[104:120].hex()
        self.is_64bit = bool(self.feat_incompat & 0x80)
        self.desc_size = (u16(254) or 64) if self.is_64bit else 32
        self.spb = self.block_size // SECTOR
        self.groups = (self.blocks_count - self.first_data_block + self.blocks_per_group - 1) // self.blocks_per_group
        self._gd_cache = {}
        self._inode_cache = {}

    # ---- low level ----
    def read_block(self, bno, count=1):
        if bno == 0:
            return b"\0" * (self.block_size * count)
        return self.dev.read(self.part_lba + bno * self.spb, self.spb * count)

    def group_desc(self, g):
        if g in self._gd_cache:
            return self._gd_cache[g]
        gd_start = self.first_data_block + 1
        off = g * self.desc_size
        blk = gd_start + off // self.block_size
        data = self.read_block(blk)
        d = data[off % self.block_size: off % self.block_size + self.desc_size]
        itab = struct.unpack_from("<I", d, 8)[0]
        if self.is_64bit and self.desc_size >= 64:
            itab |= struct.unpack_from("<I", d, 40)[0] << 32
        self._gd_cache[g] = itab
        return itab

    def inode(self, num):
        if num in self._inode_cache:
            return self._inode_cache[num]
        g, idx = divmod(num - 1, self.inodes_per_group)
        itab = self.group_desc(g)
        byte_off = idx * self.inode_size
        blk = itab + byte_off // self.block_size
        data = self.read_block(blk)
        o = byte_off % self.block_size
        ino = Inode(self, num, data[o:o + self.inode_size])
        self._inode_cache[num] = ino
        return ino

    # ---- block mapping ----
    def _extents(self, node, out):
        magic, entries, _max, depth = struct.unpack_from("<HHHH", node, 0)
        if magic != 0xF30A:
            raise RuntimeError(f"bad extent magic {magic:#x}")
        for i in range(entries):
            e = node[12 + 12 * i: 24 + 12 * i]
            if depth == 0:
                blk, ln = struct.unpack_from("<IH", e, 0)
                hi, lo = struct.unpack_from("<HI", e, 6)
                out.append(Extent(blk, ln, lo | (hi << 32)))
            else:
                lo, hi = struct.unpack_from("<IH", e, 4)
                child = self.read_block(lo | (hi << 32))
                self._extents(child, out)

    def extent_map(self, ino):
        """-> dict logical_block -> physical_block (sparse-safe)."""
        m = {}
        if ino.uses_extents():
            exts = []
            self._extents(ino.i_block, exts)
            for e in exts:
                for k in range(e.len):
                    m[e.block + k] = e.start + k
            return m
        # classic block map
        ptrs = struct.unpack_from("<15I", ino.i_block, 0)
        for i in range(12):
            if ptrs[i]:
                m[i] = ptrs[i]
        ppb = self.block_size // 4
        nblocks = (ino.size + self.block_size - 1) // self.block_size

        def ind(bno, base, level):
            if not bno or base > nblocks:
                return
            tbl = struct.unpack_from(f"<{ppb}I", self.read_block(bno), 0)
            span = ppb ** (level - 1)
            for j, p in enumerate(tbl):
                lb = base + j * span
                if lb >= nblocks:
                    break
                if not p:
                    continue
                if level == 1:
                    m[lb] = p
                else:
                    ind(p, lb, level - 1)

        ind(ptrs[12], 12, 1)
        ind(ptrs[13], 12 + ppb, 2)
        ind(ptrs[14], 12 + ppb + ppb * ppb, 3)
        return m

    def read_file(self, ino, limit=None, progress=False):
        if ino.flags & EXT4_INLINE_DATA_FL:
            raise RuntimeError("inline_data inode not supported")
        size = ino.size if limit is None else min(ino.size, limit)
        m = self.extent_map(ino)
        nb = (size + self.block_size - 1) // self.block_size
        out = bytearray()
        i = 0
        while i < nb:
            # coalesce contiguous runs to make the UART fetch one big read
            p = m.get(i)
            if p is None:
                out += b"\0" * self.block_size
                i += 1
                continue
            run = 1
            while i + run < nb and m.get(i + run) == p + run:
                run += 1
            out += self.read_block(p, run)
            i += run
            if progress:
                print(f"\r    {len(out)/1e6:.2f}/{size/1e6:.2f} MB", end="", flush=True)
        if progress:
            print()
        return bytes(out[:size])

    # ---- directories ----
    def listdir(self, ino):
        """-> list of (name, inode_no, file_type)."""
        if not ino.is_dir():
            raise RuntimeError("not a directory")
        data = self.read_file(ino)
        out = []
        off = 0
        n = len(data)
        while off + 8 <= n:
            inum, rec_len, name_len, ftype = struct.unpack_from("<IHBB", data, off)
            if rec_len < 8:
                break
            if inum and name_len:
                name = data[off + 8: off + 8 + name_len]
                # skip the htree fake entries ('.' with rec_len covering the block)
                out.append((name.decode("utf-8", "replace"), inum, ftype))
            off += rec_len
        return out

    def lookup(self, ino, name):
        for n, num, ft in self.listdir(ino):
            if n == name:
                return self.inode(num)
        return None

    def resolve(self, path, follow=True, depth=0):
        cur = self.inode(2)
        parts = [p for p in path.split("/") if p]
        for i, p in enumerate(parts):
            if not cur.is_dir():
                return None
            cur = self.lookup(cur, p)
            if cur is None:
                return None
            if cur.is_lnk() and follow and depth < 8:
                tgt = self.readlink(cur)
                base = "/".join(parts[:i]) if not tgt.startswith("/") else ""
                nxt = self.resolve(("/" + base + "/" + tgt) if base else tgt, follow, depth + 1)
                if nxt is None:
                    return None
                cur = nxt
        return cur

    def readlink(self, ino):
        if ino.size <= 60:
            return ino.i_block[:ino.size].decode("utf-8", "replace")
        return self.read_file(ino).decode("utf-8", "replace")
