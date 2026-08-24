# Korvo-1 microSD dumper — agent handoff

The ESP32-S31-Korvo-1 on **COM6** runs `sd_dump` firmware: it brings the microSD up
over SDMMC (4-bit) and serves it on the Type-C UART port at **2 Mbps** (boot log at
115200 first — ignore the garbage). Any agent on this machine can use it; **the COM
port is exclusive**, so only one process at a time — scripts open/close it per run.

## Card currently inserted (2026-08-22): DNO3 / i.MX6Q SabreSD Linux card
- SanDisk SDHC `SE32G`, 62,333,952 sectors × 512 B
- MBR: **p1** FAT (`mkfs.fat`) start=20480, 1,024,000 sectors — boot: `zImage`,
  `imx6q-sabresd.dtb`, `mac_addr` (`ethaddr=00:13:62:04:18:C1`), `lcd_info`
  (`InBody_LCD_800x480`); **p2** ext4 start=1,044,480, 61,289,471 sectors, label
  `dno3_filesystem`, 2.92 GB used. Sectors 0–20480 hold U-Boot (i.MX6 SPL @ 1 KB).
- Already pulled to `C:\Users\Dmytro\korvo_sd2_dno3_2026-08-22\` (p1 files + first 10 MB raw).

## Host tools (repo `C:\Users\Dmytro\TensorCollapse`)
```
python scripts/korvo_sd_raw.py  --port COM6 info                      # CID/CSD + MBR/GPT + fs hints
python scripts/korvo_sd_raw.py  --port COM6 dump <lba> <n> <out.bin>   # raw sectors, CRC32-checked
python scripts/korvo_sd_pull.py --port COM6 --out <dir>                # all files of the FAT partition
```
Throughput ≈ 200 KB/s (UART-bound): 1 GB ≈ 1.5 h. For the ext4 partition read
sectors with `dump` and parse on the PC (superblock at p2+2 sectors, block size 4096).
`python -c "import sys; sys.path.insert(0,'scripts'); import korvo_sd_raw as R; s=R.connect('COM6',2000000); data=R.read(s, lba, n)"`
gives in-process access without temp files.

## Wire protocol (if you'd rather talk to it directly, 2,000,000 8N1, `\n`-terminated)
| host → board            | board → host                                                  |
|-------------------------|---------------------------------------------------------------|
| `INFO`                  | `INFO name=.. size_mb=.. sectors=.. sector_size=512 fs=fat\|none` |
| `CARD`                  | `sdmmc_card_print_info` text … `END`                          |
| `READ <lba> <n>`        | `SIZE <n*512>` + raw bytes + `CRC <crc32 hex8>`               |
| `LIST` (FAT only)       | `D <path>` / `F <size> <path>` … `END`                        |
| `GET <path>` (FAT only) | `SIZE <n>` + raw bytes + `CRC <hex8>`                         |
Reset the board with DTR low / RTS pulse; wait for a line containing `SDDUMP_READY`.

`WRITE <lba> <n>` exists too (host sends raw bytes after `GO`) — use `scripts/korvo_sd_write.py`; it CAN overwrite
through it. Rebuild: `idf.py --preview set-target esp32s31 && idf.py --preview build`
(ESP-IDF master at `C:\Users\Dmytro\esp\esp-idf`), flash with `build/flash_args`.
Stock Korvo firmware backup: `../stock_backup/`.
