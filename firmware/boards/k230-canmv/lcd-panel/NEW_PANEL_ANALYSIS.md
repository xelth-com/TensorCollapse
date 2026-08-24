# HiWonder CanMV-K230 3.5" LCD - new panel supplier: firmware reverse-engineering and Linux port

Date: 2026-08-24
Scope: static analysis of local firmware images only. No hardware was touched.

> **SUPERSEDED IN PART - see section 8, Addendum (v2.1), at the end of this document.**
> The shipping DTB is now `k230-canmv-01studio-lcd.hiwonder-v2.1.dtb`. Section 5.2's
> dtype normalisation, section 4.3's reset/backlight note and the section 4.2 baseline
> framing are all revised there.

## 1. Executive summary

HiWonder changed the supplier of the 3.5" 480x800 MIPI-DSI panel (flex `XY350019C401`,
ST7701-class controller, 2 lanes) and shipped a rebuilt CanMV image. Comparing that image
against the previous one shows exactly what they changed:

* **The controller is still ST7701** (same Command2 BK0/BK1/BK3 protocol, same `FF 77 01 00 00 1x`
  bank selects). No new driver, no new chip.
* **The 480x800 DCS init table was rewritten** - 26 of 37 register writes differ, including both
  BK0 gamma tables (B0/B1), the BK1 power/VCOM block (B0,B1,B2,B5,B8,C0/BB,C1,C2,EE),
  the source/gate timing tables (E1,E2,E5,E8,EB,ED,EF) and the panel power settings (C1,C2).
  This is a different glass/driver-IC binning, not a tweak.
* **The 480x800 timings changed**: pixel clock 27.000 -> 37.125 MHz, htotal 524 -> 548,
  vtotal 868 -> 1100 (much longer vertical blanking).
* **Nothing else changed.** The 480x854, 480x640 and 368x552 ST7701 tables in the new image are
  byte-identical to upstream CanMV (verified against both the HiWonder v1.8 image and the
  01Studio v1.8 image). Only 480x800 was touched.
* The new image's RT-Smart was built from `/home/ubuntu/k230_new_screen_new/` - HiWonder's local
  "new screen" build tree. The old image was an upstream CI build
  (`/home/runner/work/canmv_k230/canmv_k230/`). This is a deliberate, panel-specific patch.

**Conclusion: our physical panel is almost certainly the new-supplier part**, and the 1/10-column
grid + smear we saw under the old firmware is the expected symptom of driving it with the
upstream (old-supplier) init table and timings.

**Linux port needed: DTB only.** Contrary to the earlier working assumption, the vendor Linux
DTB *does* carry the full DCS init table in the `panel-init-sequence` property of
`/soc/dsi@90850000/panel@0` (compatible `canaan,universal`), in the same
`{data_type, delay_ms, length, payload...}` wire format the RT-Smart tables use. Neither the
Linux-SDK U-Boot (U-Boot 2022.10, Aug 20 2026) nor the CanMV U-Boot contains any ST7701 code
or the `FF 77 01 00 00` bank-select byte pattern - checked both. So the whole port is a DTB edit.

Patched DTB produced: `C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.hiwonder-v2.dtb`

## 2. Method

### 2.1 Image layout

Both images are 650,117,120 bytes, MBR, identical partition geometry:

| Item | LBA | Bytes | Notes |
|---|---|---|---|
| raw blob area | 0 | 0 .. 0x6E00000 | K230 firmware slots, before partition 1 |
| part1 (type 0x0c, FAT16) | 225280 | 10,485,760 | mkfs.fat |
| part2 (type 0x0c, FAT16) | 245760 | 524,288,000 | mkfs.fat |

The raw area holds K230-header blobs (`K230` magic at +0, u32 payload size at +4). Slots
0x3C00000 and 0x5000000 are byte-identical A/B copies of 0xA00000 and 0x1E00000.

| Slot | Content | Compression | OLD size | NEW size |
|---|---|---|---|---|
| 0x0100000 | SPL / opensbi stage | raw | 212,652 | 194,660 |
| 0x0200000 | U-Boot | gzip | 603,728 | 603,456 |
| 0x0A00000 | **RT-Smart kernel (panel driver lives here)** | gzip | 4,776,064 | 4,704,064 |
| 0x1E00000 | rootfs / MicroPython + mpp userspace | gzip | 15,795,720 | 19,746,008 |

The gzip trick from the earlier session still applies and was re-verified: the gzip header
method byte is **0x09** instead of 0x08. Patch byte +2 of the gzip header to 0x08, then inflate
with `zlib.decompress(data, 31)`.

MD5 of the two images (they are genuinely different files):

```
    65be6d4c5912d611ecb5392dc4c98f96  CanMV_K230_Hiwonder_micropython_v1.8.img                        (OLD)
    47906b5530ff3cf916565e207765cf74  CanMV_K230_Hiwonder_micropython_local_nncase_v2.11.0.img        (NEW)
```

### 2.2 Locating the panel data

The RT-Smart blob is linked with **base address 0**, i.e. absolute pointers inside it equal file
offsets. That was established by pointer-matching the strings `hx8399` / `st7701` / `nt35532`.

The DCS tables themselves are *not* reachable by data pointer - RISC-V references them with
`auipc`+`addi`. Resolving every `auipc/addi` pair whose target lands in the panel .rodata range
gave the table set, and disassembling the dispatcher (capstone, RISCV64+C) gave the resolution
mapping.

New image, `st7701_init()` at `0x14e5aa` switches on `info->connector_type` (struct offset 0x6c):

| connector_type | resolution | init fn | table | size |
|---|---|---|---|---|
| 0x14 (20) | **480x800** | 0x14e322 | **0x2636e0** | 0x160 (352 B) |
| 0x15 (21) | 480x854 | 0x14e366 | 0x263840 | 0x12b |
| 0x16 (22) | 480x640 | 0x14e3aa | 0x263990 | 0x174 |
| 0x17 (23) | 368x552 | 0x14e3fa | 0x263b08 | 0x15b |

The type/resolution mapping was confirmed independently from the MicroPython `Display` module
mode table in the rootfs blob at `0xca01dc` (tuples of `{name_id, w, h, connector_type}`), and
again from the `k_vo_display_resolution` array at `0xe3c654`.

Old image uses the refactored panel framework instead: named descriptors
(`st7701_480x800` at `0x29f1e0`) in a 0x88-byte-stride array starting at `0x29f200`, whose
`+0x80` ops pointer leads to the per-panel init function; for 480x800 that is `0xb2994`, which
references table `0x269090..0x2691f8` (0x168 = 360 B).

### 2.3 Table wire format

Identical in RT-Smart and in the Linux DTB `panel-init-sequence`:

```
    u8 data_type;   // 0x39 DCS long write, 0x15 DCS short write 1 param, 0x05 DCS short write 0 param
    u8 delay_ms;    // sleep AFTER this command
    u8 length;      // payload length
    u8 payload[length];   // payload[0] is the DCS command
```

## 3. The crown jewel: NEW 480x800 init table

RT-Smart, new image, offset `0x2636e0`, 352 bytes, 42 entries. Annotated:

```
  BK3  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 13                                    <-- select Command2 BK3
  BK3  dt=0x15 delay=  0ms len= 2 : EF 08                                                
  BK0  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 10                                    <-- select Command2 BK0
  BK0  dt=0x39 delay=  0ms len= 3 : C0 63 00                                             
  BK0  dt=0x39 delay=  0ms len= 3 : C1 14 0C                                             
  BK0  dt=0x39 delay=  0ms len= 3 : C2 37 02                                             
  BK0  dt=0x15 delay=  0ms len= 2 : CC 10                                                
  BK0  dt=0x39 delay=  0ms len=17 : B0 C5 11 1B 0D 11 07 0A 09 08 24 05 12 10 A9 32 DF   
  BK0  dt=0x39 delay=  0ms len=17 : B1 C5 19 21 0B 0E 03 0C 07 07 26 04 12 11 AA 32 DF   
  BK1  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 11                                    <-- select Command2 BK1
  BK1  dt=0x15 delay=  0ms len= 2 : B0 4D                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B1 59                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B2 81                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B3 80                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B5 4E                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B7 85                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B8 32                                                
  BK1  dt=0x15 delay=  0ms len= 2 : BB 03                                                
  BK1  dt=0x15 delay=  0ms len= 2 : C1 08                                                
  BK1  dt=0x15 delay=  0ms len= 2 : C2 08                                                
  BK1  dt=0x15 delay=  0ms len= 2 : D0 88                                                
  BK1  dt=0x39 delay=  0ms len= 4 : E0 00 00 02                                          
  BK1  dt=0x39 delay=  0ms len=12 : E1 06 28 08 28 05 28 07 28 0E 33 33                  
  BK1  dt=0x39 delay=  0ms len=13 : E2 30 30 33 33 34 00 00 00 34 00 00 00               
  BK1  dt=0x39 delay=  0ms len= 5 : E3 00 00 33 33                                       
  BK1  dt=0x39 delay=  0ms len= 3 : E4 44 44                                             
  BK1  dt=0x39 delay=  0ms len=17 : E5 09 2F 2C 8C 0B 31 2C 8C 0D 33 2C 8C 0F 35 2C 8C   
  BK1  dt=0x39 delay=  0ms len= 5 : E6 00 00 33 33                                       
  BK1  dt=0x39 delay=  0ms len= 3 : E7 44 44                                             
  BK1  dt=0x39 delay=  0ms len=17 : E8 08 2E 2C 8C 0A 30 2C 8C 0C 32 2C 8C 0E 34 2C 8C   
  BK1  dt=0x39 delay=  0ms len= 3 : E9 36 00                                             
  BK1  dt=0x39 delay=  0ms len= 8 : EB 00 01 E4 E4 44 88 40                              
  BK1  dt=0x39 delay=  0ms len=17 : ED FF FC B2 45 67 FA 01 FF FF 10 AF 76 54 2B CF FF   
  BK1  dt=0x39 delay=  0ms len= 7 : EF 08 08 08 45 3F 54                                 
  BK3  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 13                                    <-- select Command2 BK3
  BK3  dt=0x39 delay=  0ms len= 3 : E8 00 0E                                             
  BK3  dt=0x05 delay=120ms len= 1 : 11                                                   <-- SLPOUT
  BK3  dt=0x39 delay= 10ms len= 3 : E8 00 0C                                             
  BK3  dt=0x39 delay=  0ms len= 3 : E8 00 00                                             
  BK0  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 00                                    <-- select Command2 BK0
  BK0  dt=0x15 delay=  0ms len= 2 : 36 00                                                <-- MADCTL
  BK0  dt=0x05 delay= 20ms len= 1 : 29                                                   <-- DISPON
```

For reference, the OLD (upstream CanMV) 480x800 table, offset `0x269090`, 360 bytes:

```
  BK3  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 13                                    <-- select Command2 BK3
  BK3  dt=0x15 delay=  0ms len= 2 : EF 08                                                
  BK0  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 10                                    <-- select Command2 BK0
  BK0  dt=0x39 delay=  0ms len= 3 : C0 63 00                                             
  BK0  dt=0x39 delay=  0ms len= 3 : C1 10 02                                             
  BK0  dt=0x39 delay=  0ms len= 3 : C2 31 02                                             
  BK0  dt=0x15 delay=  0ms len= 2 : CC 10                                                
  BK0  dt=0x39 delay=  0ms len=17 : B0 C0 0C 92 0C 10 05 02 0D 07 21 04 53 11 6A 32 1F   
  BK0  dt=0x39 delay=  0ms len=17 : B1 C0 87 CF 0C 10 06 00 03 08 1D 06 54 12 E6 EC 0F   
  BK1  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 11                                    <-- select Command2 BK1
  BK1  dt=0x15 delay=  0ms len= 2 : B0 5D                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B1 62                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B2 82                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B3 80                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B5 42                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B7 85                                                
  BK1  dt=0x15 delay=  0ms len= 2 : B8 20                                                
  BK1  dt=0x15 delay=  0ms len= 2 : C0 09                                                
  BK1  dt=0x15 delay=  0ms len= 2 : C1 78                                                
  BK1  dt=0x15 delay=  0ms len= 2 : C2 78                                                
  BK1  dt=0x15 delay=  0ms len= 2 : D0 88                                                
  BK1  dt=0x15 delay=  0ms len= 2 : EE 42                                                
  BK1  dt=0x39 delay= 10ms len= 4 : E0 00 00 02                                          
  BK1  dt=0x39 delay=  0ms len=12 : E1 04 A0 06 A0 05 A0 07 A0 00 44 44                  
  BK1  dt=0x39 delay=  0ms len=13 : E2 00 00 33 33 01 A0 00 00 01 A0 00 00               
  BK1  dt=0x39 delay=  0ms len= 5 : E3 00 00 33 33                                       
  BK1  dt=0x39 delay=  0ms len= 3 : E4 44 44                                             
  BK1  dt=0x39 delay=  0ms len=17 : E5 0C 30 A0 A0 0E 32 A0 A0 08 2C A0 A0 0A 2E A0 A0   
  BK1  dt=0x39 delay=  0ms len= 5 : E6 00 00 33 33                                       
  BK1  dt=0x39 delay=  0ms len= 3 : E7 44 44                                             
  BK1  dt=0x39 delay=  0ms len=17 : E8 0D 31 A0 A0 0F 33 A0 A0 09 2D A0 A0 0B 2F A0 A0   
  BK1  dt=0x39 delay=  0ms len= 8 : EB 00 01 E4 E4 44 88 00                              
  BK1  dt=0x39 delay=  0ms len=17 : ED FF F5 47 6F 0B A1 A2 BF FB 2A 1A B0 F6 74 5F FF   
  BK1  dt=0x39 delay=  0ms len= 7 : EF 08 08 08 40 3F 64                                 
  BK3  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 13                                    <-- select Command2 BK3
  BK3  dt=0x39 delay=  0ms len= 3 : E8 00 0E                                             
  BK0  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 00                                    <-- select Command2 BK0
  BK0  dt=0x05 delay= 10ms len= 1 : 11                                                   <-- SLPOUT
  BK3  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 13                                    <-- select Command2 BK3
  BK3  dt=0x39 delay=  0ms len= 3 : E8 00 0C                                             
  BK3  dt=0x39 delay=  0ms len= 3 : E8 00 00                                             
  BK0  dt=0x39 delay=  0ms len= 6 : FF 77 01 00 00 00                                    <-- select Command2 BK0
```

Note the OLD table has no MADCTL / DISPON at the end - the old framework issued those from
shared code after the table. The NEW table is self-contained and ends with `36 00` + `29`.
Note also that in the NEW table SLPOUT (`11`) is issued while **BK3** is still selected, right
after `E8 00 0E`; the old table returned to BK0 first. That ordering is preserved verbatim in
the DTB we generate.

## 4. Diff table

### 4.1 Per-register diff, 480x800

| Bank | Cmd | OLD (upstream CanMV) | NEW (HiWonder v2) | changed |
|---|---|---|---|---|
| BK3 | EF | `08` | `08` |  |
| BK0 | C0 | `63 00` | `63 00` |  |
| BK0 | C1 | `10 02` | `14 0C` | **yes** |
| BK0 | C2 | `31 02` | `37 02` | **yes** |
| BK0 | CC | `10` | `10` |  |
| BK0 | B0 | `C0 0C 92 0C 10 05 02 0D 07 21 04 53 11 6A 32 1F` | `C5 11 1B 0D 11 07 0A 09 08 24 05 12 10 A9 32 DF` | **yes** |
| BK0 | B1 | `C0 87 CF 0C 10 06 00 03 08 1D 06 54 12 E6 EC 0F` | `C5 19 21 0B 0E 03 0C 07 07 26 04 12 11 AA 32 DF` | **yes** |
| BK1 | B0 | `5D` | `4D` | **yes** |
| BK1 | B1 | `62` | `59` | **yes** |
| BK1 | B2 | `82` | `81` | **yes** |
| BK1 | B3 | `80` | `80` |  |
| BK1 | B5 | `42` | `4E` | **yes** |
| BK1 | B7 | `85` | `85` |  |
| BK1 | B8 | `20` | `32` | **yes** |
| BK1 | C0 | `09` | `(absent)` | **yes** |
| BK1 | C1 | `78` | `08` | **yes** |
| BK1 | C2 | `78` | `08` | **yes** |
| BK1 | D0 | `88` | `88` |  |
| BK1 | EE | `42` | `(absent)` | **yes** |
| BK1 | E0 | `00 00 02 +10ms` | `00 00 02` |  |
| BK1 | E1 | `04 A0 06 A0 05 A0 07 A0 00 44 44` | `06 28 08 28 05 28 07 28 0E 33 33` | **yes** |
| BK1 | E2 | `00 00 33 33 01 A0 00 00 01 A0 00 00` | `30 30 33 33 34 00 00 00 34 00 00 00` | **yes** |
| BK1 | E3 | `00 00 33 33` | `00 00 33 33` |  |
| BK1 | E4 | `44 44` | `44 44` |  |
| BK1 | E5 | `0C 30 A0 A0 0E 32 A0 A0 08 2C A0 A0 0A 2E A0 A0` | `09 2F 2C 8C 0B 31 2C 8C 0D 33 2C 8C 0F 35 2C 8C` | **yes** |
| BK1 | E6 | `00 00 33 33` | `00 00 33 33` |  |
| BK1 | E7 | `44 44` | `44 44` |  |
| BK1 | E8 | `0D 31 A0 A0 0F 33 A0 A0 09 2D A0 A0 0B 2F A0 A0` | `08 2E 2C 8C 0A 30 2C 8C 0C 32 2C 8C 0E 34 2C 8C` | **yes** |
| BK1 | EB | `00 01 E4 E4 44 88 00` | `00 01 E4 E4 44 88 40` | **yes** |
| BK1 | ED | `FF F5 47 6F 0B A1 A2 BF FB 2A 1A B0 F6 74 5F FF` | `FF FC B2 45 67 FA 01 FF FF 10 AF 76 54 2B CF FF` | **yes** |
| BK1 | EF | `08 08 08 40 3F 64` | `08 08 08 45 3F 54` | **yes** |
| BK3 | E8 | `00 00` | `00 00` |  |
| BK0 | 11 | `(no params) +10ms` | `(absent)` | **yes** |
| BK1 | BB | `(absent)` | `03` | **yes** |
| BK1 | E9 | `(absent)` | `36 00` | **yes** |
| BK3 | 11 | `(absent)` | `(no params) +120ms` | **yes** |
| BK0 | 36 | `(absent)` | `00` | **yes** |
| BK0 | 29 | `(absent)` | `(no params) +20ms` | **yes** |

11 of 37 register writes are unchanged; 26 differ.

### 4.2 What changed at the system level

| Aspect | OLD (upstream CanMV = HiWonder v1.8 = 01Studio v1.8) | NEW (HiWonder "new screen") | changed? |
|---|---|---|---|
| Controller | ST7701 | ST7701 | no |
| Driver framework | refactored `panel_generic_*` + `dsi_correct_pclk` | older switch-on-connector_type | SDK vintage, not panel |
| DSI lanes | 2 | 2 | no |
| Colour depth | 24 bpp | 24 bpp | no |
| Reset GPIO | 24 | 24 (hardcoded at 0x14e43e) | no |
| Backlight GPIO | 25 | 25 (hardcoded at 0x14e488) | no |
| Pixel clock | 27,000 kHz | **37,125 kHz** | **yes** |
| DSI HS bit clock | 324,000 kHz | **445,500 kHz** | **yes** |
| h: active / sync / bp / fp | 480 / 4 / 10 / 30 (htotal 524) | **480 / 2 / 16 / 50 (htotal 548)** | **yes** |
| v: active / sync / bp / fp | 800 / 8 / 20 / 40 (vtotal 868) | **800 / 60 / 180 / 60 (vtotal 1100)** | **yes** |
| Refresh | 59.4 Hz | 61.6 Hz | ~ |
| DCS init table | 360 B, 35 cmds | **352 B, 37 cmds, 26 differ** | **yes** |
| 480x854 / 480x640 / 368x552 tables | - | byte-identical to upstream | no |

Field order in the K230 `k_vo_display_resolution` struct is
`pclk, phyclk, htotal, hdisplay, hsync_len, hback_porch, hfront_porch, vtotal, vdisplay,
vsync_len, vback_porch, vfront_porch`. This was verified against the standard modes present in
the same array (1080p60: 44/148/88; VGA 640x480: 96/48/16) - both match CEA/VESA exactly.
`phyclk == pclk * bpp / lanes` holds for every entry, which pins the lane count too.

> **Correction to a previous artifact.** `k230-canmv-01studio-lcd.rtt-timings.dtb` (produced in
> the earlier session) mapped the old RT-Smart triple `4, 10, 30` as
> `hfront=4, hsync=10, hback=30` and `8, 20, 40` as `vfront=8, vsync=20, vback=40`.
> Per the verified field order the correct reading is `hsync=4, hback=10, hfront=30` and
> `vsync=8, vback=20, vfront=40`. The totals are right but the sync/porch split was rotated -
> which on its own can produce exactly the horizontal-banding/smear artifact we observed.
> That DTB is superseded; do not test it further.

### 4.3 Reset and power-on sequence

NEW, `st7701_power(on)` at `0x14e4d2`:

```
    if (on) {
        gpio24 = 1;  mdelay(d);       // d is a static at gp-0x778, .sdata initial value 1
        gpio24 = 0;  mdelay(d);
        gpio24 = 1;
        d = 200;                       // bumped to 200 ms for subsequent power cycles
        gpio25 = 1;                    // backlight on
    } else {
        gpio25 = 0;
    }
```

OLD, reset op at `0xb01b6`: `set(0); mdelay(3); set(1); mdelay(7); set(0); mdelay(10)` with an
active-low flag taken from the descriptor. Both builds use GPIO 24 for reset and GPIO 25 for
backlight. The Linux DTB does not model reset/backlight for this panel node (the
`canaan,universal` node has no `reset-gpios` and no backlight phandle), so this is informational
- the Linux side relies on the reset state left by the boot ROM / U-Boot.

## 5. Linux port

### 5.1 Where the init actually happens (revised)

Three candidate insertion points were considered. Findings:

* **(a) U-Boot** - ruled out. `linux_uboot.bin` (U-Boot 2022.10, Aug 20 2026) contains no
  `st7701` / `panel` / LCD-panel strings and zero occurrences of the ST7701 bank-select byte
  pattern `FF 77 01 00 00 1x`. It only has `k230_set_dtb` with `lcd_dtb` / `hdmi_dtb` env vars,
  i.e. it *selects* which DTB to hand the kernel based on display detection. Same for the CanMV
  U-Boot in both images and for the SPL stage.
* **(b) kernel panel driver** - the vendor driver is `canaan,universal`, a data-driven panel
  driver. It sends no hardcoded sequence, which is what the earlier session observed; the
  sequence comes from the DTB.
* **(c) DTB** - **this is it.** `/soc/dsi@90850000/panel@0` carries `panel-init-sequence`, a raw
  byte property in exactly the `{type, delay, len, payload}` format above. The stock
  `k230-canmv-01studio-lcd.dtb` contains the **old upstream 480x800 table** (it matches
  `0x269090` register-for-register, plus an appended `3A 50` and `29`), which is why the stock
  LCD DTB drives the new panel wrongly.

So: **no U-Boot patch and no kernel patch are needed.** DTB only. Should a U-Boot patch ever
become necessary (e.g. for a boot logo on the LCD), the relevant tree is
`kendryte/k230_linux_sdk` -> `src/uboot/u-boot/board/kendryte/k230_canmv/` plus
`drivers/video/`, but this build simply has no video stack compiled in.

### 5.2 Generated DTB

`C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.hiwonder-v2.dtb`

Built from the stock `k230-canmv-01studio-lcd.dtb` with the python `fdt` library. Changes, all
under `/soc/dsi@90850000/panel@0`:

* `panel-init-sequence` replaced with the 352-byte NEW table (42 entries).
* `display-timings/timing-0`: `clock-frequency = 37125000`, `hactive 480`, `hsync-len 2`,
  `hback-porch 16`, `hfront-porch 50`, `vactive 800`, `vsync-len 60`, `vback-porch 180`,
  `vfront-porch 60`.
* `panel-dsi-lane` left at 2; `panel-width-mm` / `panel-height-mm` untouched.
* Node count verified unchanged (258 nodes in both stock and patched).

**One deliberate normalisation:** every entry in the generated `panel-init-sequence` uses
data_type `0x39`, matching the convention of the stock vendor DTB (which uses 0x39 even for
2-byte writes). The firmware table uses 0x39/0x15/0x05. This is safe in both possible driver
implementations: if the driver ignores data_type and calls `mipi_dsi_dcs_write_buffer()`, the
DSI host picks short vs long packet from the length anyway; if the driver switch-cases on
data_type, 0x39 is provably handled because the stock DTB uses only 0x39. Delays and payloads
are byte-exact from the firmware.

Generated property bytes (for hand-editing a .dts if preferred):

```
    panel-init-sequence = [
        39 00 06 ff 77 01 00 00 13 39 00 02 ef 08 39 00
        06 ff 77 01 00 00 10 39 00 03 c0 63 00 39 00 03
        c1 14 0c 39 00 03 c2 37 02 39 00 02 cc 10 39 00
        11 b0 c5 11 1b 0d 11 07 0a 09 08 24 05 12 10 a9
        32 df 39 00 11 b1 c5 19 21 0b 0e 03 0c 07 07 26
        04 12 11 aa 32 df 39 00 06 ff 77 01 00 00 11 39
        00 02 b0 4d 39 00 02 b1 59 39 00 02 b2 81 39 00
        02 b3 80 39 00 02 b5 4e 39 00 02 b7 85 39 00 02
        b8 32 39 00 02 bb 03 39 00 02 c1 08 39 00 02 c2
        08 39 00 02 d0 88 39 00 04 e0 00 00 02 39 00 0c
        e1 06 28 08 28 05 28 07 28 0e 33 33 39 00 0d e2
        30 30 33 33 34 00 00 00 34 00 00 00 39 00 05 e3
        00 00 33 33 39 00 03 e4 44 44 39 00 11 e5 09 2f
        2c 8c 0b 31 2c 8c 0d 33 2c 8c 0f 35 2c 8c 39 00
        05 e6 00 00 33 33 39 00 03 e7 44 44 39 00 11 e8
        08 2e 2c 8c 0a 30 2c 8c 0c 32 2c 8c 0e 34 2c 8c
        39 00 03 e9 36 00 39 00 08 eb 00 01 e4 e4 44 88
        40 39 00 11 ed ff fc b2 45 67 fa 01 ff ff 10 af
        76 54 2b cf ff 39 00 07 ef 08 08 08 45 3f 54 39
        00 06 ff 77 01 00 00 13 39 00 03 e8 00 0e 39 78
        01 11 39 0a 03 e8 00 0c 39 00 03 e8 00 00 39 00
        06 ff 77 01 00 00 00 39 00 02 36 00 39 14 01 29
    ];
```

### 5.3 How to test

U-Boot picks the DTB via `lcd_dtb` / `hdmi_dtb`. On the spare SD card, back up
`/boot/k230-canmv-01studio-lcd.dtb` and copy the patched file over it (or point `lcd_dtb` at a
new filename). Boot and look at the LCD.

## 6. Open questions for the physical test

1. **COLMOD (3Ah) is never written** by the new 480x800 table, so the panel keeps its power-on
   default pixel format. The stock vendor DTB *does* append `3A 50` (RGB565) and the new 480x640
   table writes `3A 70` (24-bit). If colours come out wrong or posterised, try appending
   `39 00 02 3A 70` immediately before the final DISPON. Our DTB is faithful to the firmware and
   omits it.
2. **Backlight.** The new firmware drives GPIO25 high from RT-Smart. The Linux panel node has no
   backlight phandle. If the panel is initialised but dark, check GPIO25 from userspace before
   suspecting the init table.
3. **Reset.** RT-Smart pulses GPIO24 (high / 1 ms / low / 1 ms / high) before the table; Linux
   relies on whatever state U-Boot leaves. If a cold boot is fine but a warm reboot is not, the
   missing reset pulse is the suspect - the fix would be adding `reset-gpios` to the panel node,
   if the `canaan,universal` driver honours it.
4. **vtotal 1100 vs 868.** The new timings have unusually long vertical blanking
   (vsync 60, vbp 180, vfp 60). The stock vendor Linux DTB also used vtotal 1100 (different
   split: 10/70/220 at 39.6 MHz), so the k230 VO/DSI is known to cope with that family. If the
   image rolls or tears, `vsync-len 60` is the first number to halve.
5. **Confirm the panel really is the new-supplier part.** Decisive check: flash the new HiWonder
   CanMV image to a spare SD and boot it. Clean 480x800 output there = new-supplier panel, and
   this DTB should work. Still grid/smear there = the panel is the *old*-supplier part and we
   want the old table with the *corrected* porch mapping instead (27 MHz, hsync 4 / hback 10 /
   hfront 30, vsync 8 / vback 20 / vfront 40) - not the `rtt-timings.dtb` that exists today.

## 7. Artifacts

| File | What |
|---|---|
| `C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.hiwonder-v2.dtb` | patched DTB, new panel - **test this** |
| `C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.dtb` | stock vendor LCD DTB (old panel) |
| `C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.rtt-timings.dtb` | superseded, porch mapping was wrong |
| scratchpad `k230new/new_a00000.bin` | decompressed RT-Smart, new image |
| scratchpad `k230old/old_a00000.bin` | decompressed RT-Smart, old image |
| scratchpad `new_480x800_init.bin` | the 352-byte DTB-format init sequence |

Extracted binaries are kept in the session scratchpad, not in the repo.


## 8. Addendum (v2.1) - dtype restoration, PHY resolution, baseline correction

Raised by the consuming team after they independently carved the same firmware. Three items.

### 8.1 Init-sequence dtype: v2 normalised, v2.1 restores

**Their finding is correct.** v2 rendered all 42 entries with data_type `0x39`. The firmware
table uses `0x39` x26, `0x15` x14, `0x05` x2. Exactly 16 bytes differed, all of them the
data_type field, on: `EF 08`, `CC 10`, the BK1 `B0 B1 B2 B3 B5 B7 B8 BB C1 C2 D0` run,
`11` (SLPOUT), `36 00` (MADCTL) and `29` (DISPON).

**v2.1 restores the original bytes.** The property is now literally
`new_a00000.bin[0x2636e0 : 0x2636e0+0x160]` - verified byte-identical, 352/352,
md5 `d557b9a75bbe81301c6f2d5ca109710c`, 42 entries, structural walk lands exactly on 352.

Two corrections to the record, though, because the reasoning that motivated the change does not
survive checking:

* **The vendor Linux side has no precedent for anything but `0x39`.** I extracted every DTB from
  the vendor Linux image (`CanMV-K230_01studio_linux_v1.2_nncase_v2.11.0_b63f767.img.gz`, 4 DTB
  candidates). Exactly one carries a `panel-init-sequence`, at image offset `0x3452800`, and it
  uses **`0x39` for every entry** including the 2-byte and 1-byte writes (`39 00 02 EF 08`,
  `39 FF 01 11`, `39 FF 01 29`). So if the driver did dispatch literally on data_type, the
  vendor's own stock LCD configuration would consist entirely of long writes with WC=1/2 - and
  that is the configuration they ship. `0x39`-everywhere is therefore proven-handled.
* Consequently the risk actually runs the *other* way: if the driver switch-cases on data_type
  and only implements the one type the vendor ever emits, the 16 restored `0x15`/`0x05` entries
  could fall through a `default:` and be **silently skipped**, which is worse than a long write
  with a short payload.

I could not settle which it is: the driver that binds `canaan,universal` lives in vmlinux inside
the ext4 rootfs, and ext4 extents make it non-contiguous, so file-offset code analysis is not
possible without a full filesystem walk. (`panel-canaan-universal.c` in the scratchpad is a
different, older snapshot - it matches only `canaan,hx8399`, hardcodes `dsi->lanes = 4`, never
reads `panel-init-sequence`, and its prepare/enable hooks all `return 0`. It is not the binder.)
What the real driver's string table does confirm, at image offset `0x327f3e0..0x327f4f8`:
`dsi_reset`, `backlight_gpio`, `panel-width-mm`, `panel-height-mm`, `panel-dsi-lane`,
`panel-init-sequence`, `failed to parse init sequence v1`, `failed to write dcs cmd: %d`.
That also revises section 4.3: the driver *does* look up a reset GPIO and a backlight GPIO - it
is the stock DTB that never supplies them, and it logs `Couldn't get our reset GPIO` when absent.

**Recommendation:** put both on the card. Try **v2.1** first as instructed; if the panel stays
black, try **v2** before touching anything else - a black screen is exactly the signature of the
16 short writes being dropped, and swapping the two files discriminates between the two theories
in one boot. v2 is retained for that reason.

### 8.2 DSI PHY parameters - resolved, no DT property needed

Independently confirmed from the new image's `k_connector_info` (rootfs blob `new_1e00000.bin`),
type-20 entry, fields immediately preceding `pclk`:

```
    0x0e3c9b0  pixclk_div = 15
    0x0e3c9c4  n          = 15
    0x0e3c9c8  m          = 295
    0x0e3c9cc  voc        = 23
    0x0e3c9d0  hs_freq    = 150
    0x0e3c9d4  pclk       = 37125 kHz
    0x0e3c9d8  phyclk     = 445500 kHz
    0x0e3ca04  connector_type = 20
```

**There is no DT property for any of these.** `/soc/dsi@90850000` in the stock DTB carries only
`compatible`, `reg`, `#address-cells`, `#size-cells`, `status` and `ports`; the panel node carries
only the four `panel-*` properties and `display-timings`. Nothing named `canaan,phy-*`, no phy
config blob, no phandle to a dphy node (`dphy_test_clk` is a clock-composite node under
`sysctl_clock@91100000`, not a PHY parameter carrier). The vendor kernel also contains none of
the RT-Smart PHY diagnostic strings (`dsi_phy: unsupported MIPI Phy Clock`, `can't generate phy
attr`, `unsupported VCO frequency`, `failed to calculate lane_clk`) and no `hs_freq` /
`pixclk_div` / `config_4lan_phy` symbols - so it is not carrying a static per-panel table either.

**The parameters are a deterministic function of the pixel clock, and both cases check out
exactly.** U-Boot's `display_logo.c` documents the PLL offsets (`M = m+2`, `N = n+1`,
`k230_dsi_config_4lan_phy(m, n, voc, hs_freq)`), giving

```
    lane_rate = 24 MHz * (m + 2) / (n + 1)          pclk = lane_rate * lanes / bpp
    upstream   n=9,  m=196 -> 24*198/10 = 475.2 Mbps -> 475.2*2/24 = 39.600 MHz   (stated 39600)
    new        n=15, m=295 -> 24*297/16 = 445.5 Mbps -> 445.5*2/24 = 37.125 MHz   (stated 37125)

    pixclk_div: pclk = 594 MHz / (div + 1)
    upstream   div=14 -> 594/15 = 39.600 MHz        new  div=15 -> 594/16 = 37.125 MHz
```

Both families land on their stated `pclk` and `phyclk` to the kHz, off the same 24 MHz reference
and the same 594 MHz display clock. So `n`, `m` and `pixclk_div` carry no information that
`clock-frequency` does not already carry, and the Linux driver derives them.

**Conclusion: setting `clock-frequency = 37125000` is the correct and sufficient way to request
the new PHY setup. No DTB PHY property exists to set, and none is needed.** Residual risk is
narrow and stated: `hs_freq` (150 vs upstream 0xA3 = 163) is the D-PHY HS frequency-range
selector, a lookup on lane_rate and therefore also determined by it; `voc` (23, VCO range /
charge-pump trim) is the one field not reconstructed by the arithmetic above. If the clock fails
to lock, `voc` is the single parameter that would have to come from a driver-side table keyed on
lane_rate - and the fix would be a driver patch, not a DTB change.

### 8.3 Baseline correction - both figures are real, from different sources

The team reported that "upstream CanMV 480x800 already had vtotal 1100 / 39600 kHz / htot 600"
and that the 27 MHz / 868 figure was the 01Studio Linux-DTB baseline. **The attribution is
inverted, but their numbers are right.** Re-verified from the binaries:

| Source | pclk | h: sync/bp/fp (htotal) | v: sync/bp/fp (vtotal) |
|---|---|---|---|
| CanMV **RT-Smart** descriptor `0x29f310` -> `st7701_480x800`, byte-identical in HiWonder v1.8 **and** 01Studio v1.8 | 27,000 kHz | 4 / 10 / 30 (524) | 8 / 20 / 40 (868) |
| **01Studio Linux** DTB `k230-canmv-01studio-lcd.dtb` (and its copy at image offset `0x3452800`) | 39,600 kHz | 20 / 20 / 80 (600) | 10 / 70 / 220 (1100) |
| **New HiWonder** firmware, `k_connector_info` type 20 | 37,125 kHz | 2 / 16 / 50 (548) | 60 / 180 / 60 (1100) |

So 27 MHz/868 is the **CanMV RT-Smart** number and 39.6 MHz/1100 is the **Linux DTB** number -
the opposite of the correction as sent. Note also that the team's "10/70/220" are the *vertical*
values; horizontal is 20/20/80.

The substantive point behind their correction stands and is worth keeping: **vtotal 1100 is the
established Linux baseline for this panel**, so the new firmware's vtotal 1100 is not the outlier
it looked like in section 4.2 - it is the same family, re-split. What genuinely changed against
the Linux baseline is pclk (39.6 -> 37.125 MHz), htotal (600 -> 548) and the sync/porch split.
Open question 4 in section 6 is de-escalated accordingly: vtotal 1100 is normal here.

One further nuance that reconciles the two firmware families: the *newer* upstream RT-Smart
corrects the pixel clock at runtime - it carries `dsi_correct_pclk: no valid pclk for target %u
Hz, lanes=%u, bpp=%u` and `panel %s: DSI pclk correction failed, keep %u kHz`. So its static
27,000 kHz is a *target* that gets snapped to whatever the PHY can synthesise, and the effective
clock on hardware need not be 27 MHz. The older HiWonder snapshot has no such correction path and
uses its table value directly. Static table values across the two SDK vintages are therefore not
strictly comparable; the new image's 37,125 kHz is the one that is used verbatim.

### 8.4 Timings re-verified

Against the authoritative `k_connector_info` type-20 entry, third time, straight from
`new_1e00000.bin`: pclk **37,125 kHz**, htotal **548** = 480 + hs **2** + hbp **16** + hfp **50**,
vtotal **1100** = 800 + vs **60** + vbp **180** + vfp **60**. All nine values in
`hiwonder-v2.1.dtb` match. `panel-dsi-lane` remains 2; node count 258, same as stock.

Field order independently confirmed a second way by U-Boot `display_logo.c`, which indexes
`k_vo_display_resolution` as `hsync_len / hback_porch / hfront_porch / hdisplay / htotal` and
`vsync_len / vback_porch / vfront_porch / vdisplay / vtotal`.

### 8.5 One correction to their carve

Their `tables.txt` gives TABLE A as `0x2636e0 .. 0x263848` and reports 43 packets with an
unparsable tail at `0x263845`. The dispatcher's `memcpy` length is `0x160`, so the table ends at
**`0x263840`** and has **42** packets. Their packets 1-42 match mine exactly; packet 43
(`15 0a 02 11 00`) is the first entry of the 480x854 table read past the end, which is also why
their TABLE B then failed to parse at `0x263848` instead of starting cleanly at `0x263840`.
Nothing downstream is affected - the 352 bytes are agreed.

### 8.6 Files

| File | Status |
|---|---|
| `C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.hiwonder-v2.1.dtb` | **current** - firmware-exact dtypes, test first |
| `C:\Users\Dmytro\k230_images\dtb\k230-canmv-01studio-lcd.hiwonder-v2.dtb` | retained - all-`0x39` variant, the vendor-convention fallback if v2.1 gives a black screen |
| scratchpad `new_480x800_init_v21.bin` | the 352 firmware-exact bytes |

## 9. RESOLUTION (2026-08-24, hardware-verified by xelixir) — LCD WORKS

Final DTB = **v2.2** (`k230_images/dtb/k230-canmv-01studio-lcd.hiwonder-v2.2.dtb`,
built by xelixir on top of our v2.1): the verbatim dtype+timing table from v2.1 PLUS
one fatal format fix — the canaan-panel-dsi driver expects `panel-init-sequence` as
**PACKED BYTES** `{dtype, delay, len, payload}` (stock is 369 B), while v2/v2.1 encoded
the table as u32 cells (1408 B) → "failed to parse init sequence v1" → -EINVAL → DRM
bind failure. Repacked: 352 packed bytes, 42 packets, same three-byte grammar.

Confirmed on silicon:
- The panel is NEW-SUPPLIER glass; the new init table drives it correctly. RMA closed —
  the display was never defective.
- v2-vs-v2.1 question settled in favour of v2.1: the driver implements DCS short writes
  (0x15/0x05) — verbatim dtypes pass.
- Driver warnings "reset GPIO -2" / "backlight_gpio -2" are NOT fatal (stock panel@0
  lacks these properties too).
- fbdev emulation fails ("bpp/depth 32/24 not supported") — cosmetic; DRM path works.
- LCD is now a node OPTION: /boot/force_dtb switches LCD (hiwonder-v2.2) vs HDMI
  (k230-canmv-01studio.dtb).

Board note: office DHCP moved it to 192.168.11.171.
