# K230 little core as a real-time subsystem next to vendor Linux — research

Date: 2026-08-23. Desk research only; **no hardware was touched**. Every claim below is
either quoted from source we read, or explicitly marked as an assumption / open question.

Target: HiWonder CanMV-K230 (= 01Studio CanMV-K230 design), 2 GiB LPDDR4, running
`kendryte/k230_linux_sdk` (dev, Buildroot, kernel 6.6.x from `ruyisdk/linux-xuantie-kernel`).
In that image **Linux runs on the big core (CPU1, 1.6 GHz, has RVV)** and the
**little core (CPU0, 800 MHz, no RVV) is parked**. We want the little core to become a
dedicated RT subsystem that Linux can start, stop and restart.

---

## 0. Executive facts (the short version)

| Fact | Value | Source |
|---|---|---|
| Boot ROM starts on | **CPU0 (little core)** | Canaan SDK user manual; `k230_spl.c` |
| Big core release regs | rstvec `0x91102104`, reset ctl `0x9110100c` | `k230_img.c: de_reset_big_core()` |
| **Little core release regs** | **rstvec `0x91102100`, reset ctl `0x91101004`** | `k230_linux_sdk` u-boot `cpu.c: k230_boot_baremetal()` |
| Vendor U-Boot cmd to start CPU0 | `boot_baremetal 0 <addr> <size>` | same |
| Cores distinguishable by | `MISA` bit 21 (`V`): set ⇒ big core | NuttX `k230_hart.c: k230_hart_is_big()` |
| Mailbox / IPI block | `0x91104000`, 4 devices × 0x28 bytes, 16 lines each | NuttX `k230_ipi.h`; vendor `ipcm_platform.h` |
| Mailbox PLIC sources | **109, 110, 111, 112** (= 16+93 … 16+96) | vendor `k230.dtsi`; NuttX `include/k230/irq.h` |
| HW spinlocks | 128 locks, same block `0x91104000` (⚠ overlap, see §3.4) | `canaan-hardlock.c`, vendor `k230.dtsi` |
| Cache coherency between cores | **none** — `soc { dma-noncoherent; }`; both vendor and NuttX map shared RAM **non-cacheable** | kernel `k230.dtsi`; ipcm `os_adapt.c` `ioremap_wc()`; NuttX `k230_mm_init.c` `K230_SHM_FLAGS` |
| Runtime start/stop from Linux | **feasible from S-mode**, no vendor driver exists | NuttX `k230_hart_big_boot()` "can run in S-mode" |

---

## 1. Boot chain: how the second core is started

### 1.1 Overall flow in `kendryte/k230_sdk` (the dual-OS SDK)

Boot ROM → **CPU0 (little)** → U-Boot SPL in DDR → SPL loads/decompresses images and
either jumps to them itself or releases CPU1.

`src/little/uboot/board/canaan/common/k230_img.c` is the dispatcher. It keys on the
uImage name string:

```c
if (0 == strcmp(image_get_name(pUh), "linux"))      k230_boot_linux_uimage(pUh);
else if (0 == strcmp(image_get_name(pUh), "rtt"))   k230_boot_rtt_uimage(pUh);   // ← big core
else if (0 == strcmp(image_get_name(pUh), "uboot")) k230_boot_uboot_uimage(pUh);
```

The `"rtt"` payload (RT-Smart, gzip'd inside a multi-file uImage) is decompressed to its
`ih_load` address and then the big core is released:

```c
/* src/little/uboot/board/canaan/common/k230_img.c, ~line 147 */
static int de_reset_big_core(ulong core_run_addr)
{
    writel(core_run_addr, (void*)0x91102104ULL); // cpu1_hart_rstvec
    writel(0x10001000,    (void*)0x9110100cULL); // clear DONE bit  (bit12 + write-enable bit28)
    writel(0x10001,       (void*)0x9110100cULL); // assert  RESET   (bit0  + write-enable bit16)
    writel(0x10000,       (void*)0x9110100cULL); // release RESET
    return 0;
}
```

There is **no OpenSBI involvement in the core release, no separate SBI per core, no
OpenSBI domain split, and no PMP handshake.** The second core simply comes out of reset
in **M-mode** at the address written to its reset-vector register, with caches and MMU off.
Each OS image carries its own OpenSBI (or none, in the bare-metal case).

The commented-out `writel(0x80199805, 0x91100004); //1.6Ghz` in the same function shows the
big core's clock is also raised from U-Boot via the clock block at `0x91100000`.

### 1.2 Mirrored case: Linux on the big core

`CONFIG_LINUX_RUN_CORE_ID` (root `Kconfig`) selects which core Linux ends up on.
`configs/k230_canmv_only_linux_defconfig` and `k230_evb_only_linux_defconfig` set it to `1`.
Effect, in `k230_img.c: k230_boot_uboot_uimage()`:

```c
#if defined(CONFIG_LINUX_RUN_CORE_ID) && (CONFIG_LINUX_RUN_CORE_ID == 1)
    de_reset_big_core(image_get_load(pUh));   // U-Boot *proper* runs on CPU1
    while (1) { asm volatile("wfi"); }        // ← CPU0 parks here forever
#endif
    uboot(0, (void*)OPENSBI_DTB_ADDR);
```

and in `k230_spl.c: quick_boot()`:

```c
#if defined(CONFIG_LINUX_RUN_CORE_ID) && (CONFIG_LINUX_RUN_CORE_ID == 1)
    return 0; // no quick boot; uboot runs on the big core
#endif
```

`k230_linux_sdk`'s U-Boot overlay ships exactly this configuration —
`buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/board/canaan/common/sdk_autoconf.h`
contains `#define CONFIG_LINUX_RUN_CORE_ID 1`.

**Consequence for us: on our board the little core is currently sitting in an infinite
`wfi` loop inside SPL code in low DRAM.** It is not held in reset — it is running. To take
it over we reset it and re-point its reset vector. (Its SPL residence in low DRAM is
irrelevant afterwards; the loop does nothing but `wfi`.)

### 1.3 The little-core registers — and the vendor command that already exists

`k230_linux_sdk`'s U-Boot overlay extends `boot_baremetal` with a CPU0 branch that
`k230_sdk`'s copy does not have:

```c
/* buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/arch/riscv/cpu/k230/cpu.c, ~line 124 */
static int k230_boot_baremetal(struct cmd_tbl *cmdtp, int flag, int argc, char *const argv[])
{
    boot_cpu     = hextoul(argv[1], NULL);
    boot_address = hextoul(argv[2], NULL);
    boot_size    = hextoul(argv[3], NULL);
    flush_cache(boot_address, boot_size);
    if (boot_cpu) {
        writel(boot_address, (void*)0x91102104ULL); // cpu1_hart_rstvec
        writel(0x10001000,   (void*)0x9110100cULL);
        writel(0x10001,      (void*)0x9110100cULL);
        writel(0x10000,      (void*)0x9110100cULL);
    } else {
        writel(boot_address, (void*)0x91102100ULL); // cpu0_hart_rstvec
        writel(0x10001000,   (void*)0x91101004ULL);
        writel(0x10001,      (void*)0x91101004ULL);
        writel(0x10000,      (void*)0x91101004ULL);
    }
}
U_BOOT_CMD_COMPLETE(boot_baremetal, 4, 1, k230_boot_baremetal,
                    "boot_baremetal", "\n boot_baremetal cpu addr size\n", NULL);
```

And the default environment shipped in our image already has a canned recipe for running a
**NuttX image on the little core**:

```
# buildroot-overlay/board/canaan/k230-soc/default.env
nuttex=nuttx-7000000-uart2.bin
bnuttx=ext4load mmc ${mmc_boot_dev_num}:1 0x7000000 /${nuttex} && boot_baremetal 0 0x${fileaddr} 0x${filesize};
blinux=k230_set_dtb && ext4load mmc ${mmc_boot_dev_num}:1 0x3000000 /fw_jump_add_uboot_head.bin \
       && ext4load mmc ${mmc_boot_dev_num}:1 0x200000 /${k} \
       && ext4load mmc ${mmc_boot_dev_num}:1 0x2200000 /${dtb} && bootm 0x3000000 - 0x2200000;
```

`buildroot-overlay/board/canaan/k230-soc/post-image.sh` only wires `run bnuttx` into
`bootcmd` for the `k230d*` / `BPI-CanMV-K230D-Zero*` configs, but **the `bnuttx` variable
and the `boot_baremetal` command are present in every build**, including our
`k230_canmv_01studio_defconfig`. The vendor's own little-core payload is loaded at
**`0x07000000`** and uses **UART2** as console — a template we should copy.

So the boot-time path is essentially free:

```
setenv bootcmd 'run bnuttx; run blinux;'      # or a custom rtapp variable
```

### 1.4 Sysctl reset register semantics (authoritative table)

`k230_sdk/src/little/linux/drivers/reset/canaan/reset-k230.c` gives the full map for the
reset block at **`SYSCTL_RST_BASE_ADDR = 0x91101000`**
(`src/little/uboot/arch/riscv/cpu/k230/platform.h`). Struct is
`{id, type, reg_offset, reset_bit, done_bit, mask_rw}`:

```c
{SYSCTL_RESET_CPU0_CORE,  WE|W1T|W1C,   0x4, 0, 12, 0x0},   // → 0x91101004
{SYSCTL_RESET_CPU0_FLUSH, WE|RWSC,      0x4, 4,  4, 0x0},
{SYSCTL_RESET_CPU1_CORE,  WE|RW_1|W1C,  0xc, 0, 12, 0x1},   // → 0x9110100c
{SYSCTL_RESET_CPU1_FLUSH, WE|RWSC,      0xc, 4,  4, 0x1},
...
{SYSCTL_RESET_MAILBOX,    RW_0,        0x20, 17, 0, 0xff0ff}, // → 0x91101020 bit17
{SYSCTL_RESET_TIMER0..5,  RW_0,        0x20, 0..5,0, 0xff0ff},
{SYSCTL_RESET_UART0..4,   RW_0,        0x24, 1..5,0, 0x7e7fff},
{SYSCTL_RESET_I2C0..4,    RW_0,        0x24, 6..10,0,0x7e7fff},
{SYSCTL_RESET_PWM_APB,    RW_0,        0x24, 22, 0, 0x7e7fff},
{SYSCTL_RESET_SPI0..2,    RW_0,        0x44, 0..2, 28..30, 0x0},
```

Convention: **bits 16..31 are write-enable masks for bits 0..15**; `WE|W1T` means write-1
triggers a self-clearing pulse; done bits (12 here) latch and are cleared by writing 1
with their own write-enable at `done_bit + 16`. That is exactly the
`0x10001000 / 0x10001 / 0x10000` triple.

Other base addresses (`src/little/uboot/arch/riscv/cpu/k230/platform.h`):

```
SYSCTL_CLK_BASE_ADDR  0x91100000
SYSCTL_RST_BASE_ADDR  0x91101000
SYSCTL_BOOT_BASE_ADDR 0x91102000     (cpu0_hart_rstvec 0x91102100, cpu1 0x91102104)
SYSCTL_PWR_BASE_ADDR  0x91103000
SYSCTL_STC_BASE_ADDR  0x91108000
PLIC_BASE_ADDR        0x0F00000000
CLINT                 0x0F04000000   (timebase-frequency = 27 MHz)
SRAM_START_ADDRESS    0x80000000     (on-chip SRAM; SPL uses 0x80200000..0x80400000)
DEFAULT_CPU0_CLK      800 MHz
```

### 1.5 Can **Linux** start / stop / restart the little core at runtime?

**Yes, and there is no vendor driver for it — we write ~150 lines ourselves.**

Evidence that the reset/vector registers are reachable from S-mode (i.e. OpenSBI's PMP
does not fence them off): NuttX implements exactly the mirror-image operation and
documents it as S-mode-safe —

```c
/* nuttx/arch/risc-v/src/k230/k230_hart.c */
#define K230_CPU1_BOOTA  0x91102104UL
#define K230_CPU1_RESET  0x9110100cUL
void k230_hart_big_stop(void);            /* "stop big core, can run in S-mode"  */
void k230_hart_big_boot(uintptr_t addr);  /* "start big core ..., can run in S-mode" */
```

Neither `k230_sdk` nor `k230_linux_sdk` contains **any** `remoteproc` / `rpmsg` / `rproc`
code (grep over both trees: zero hits). The vendor's inter-core story is entirely the
custom `ipcm` kernel module plus user-space IPCMSG/DATAFIFO; core lifecycle is a
boot-time-only affair for them.

Two implementation options for us, in increasing order of politeness:

**(A) `/dev/mem` from user space (fastest to prototype).**
```
mmap /dev/mem O_SYNC @ 0x91101000 (4K)  and  @ 0x91102000 (4K)
mmap /dev/mem O_SYNC @ <RT payload base>            # O_SYNC ⇒ non-cached mapping
write payload; write entry to 0x91102100; 0x10001000 / 0x10001 / 0x10000 to 0x91101004
stop:  write 0x10001 to 0x91101004 (leave reset asserted)
```
Risk: `CONFIG_STRICT_DEVMEM` — must be checked on target (see §6 Q5).

**(B) A small misc/platform driver `k230_littlecore` (recommended for the real thing).**
Sysfs/ioctl surface: `firmware` (write blob), `state` (`start`/`stop`/`restart`),
`entry`. Internals: `ioremap()` the two sysctl pages, `memremap(..., MEMREMAP_WC)` or
`ioremap_wc()` the carved payload region so the copy lands in DRAM without a cache flush
dance, then run the reset sequence. Optionally register it as a real `remoteproc`
device so `firmware_class` + `/sys/class/remoteproc/remoteproc0/state` do the plumbing —
`rproc_ops.start/stop` map 1:1 onto these register writes, and that also buys the
`rpmsg_virtio` transport for free (see §3.6).

**Restart caveat:** the payload must be re-loaded (or at least its `.data`/`.bss`
re-initialised) before each start, because a warm restart re-enters at the reset vector
with dirty memory. Have the payload's entry stub zero its own `.bss` and copy `.data`
from a pristine `.data.init` image, as U-Boot SPL does.

---

## 2. Memory carving

### 2.1 How `k230_sdk` splits DRAM in the dual-OS build

Driven by `Kconfig.memory` + per-board defconfig. For `k230_canmv_01studio_defconfig`
(1 GiB variant):

```
CONFIG_MEM_TOTAL_SIZE     = 0x40000000
CONFIG_MEM_IPCM_BASE      = 0x00100000   size 0x00100000   (1 MiB  inter-core shared)
CONFIG_MEM_RTT_SYS_BASE   = 0x00200000   size 0x07E00000   (126 MiB RT-Smart, big core)
CONFIG_MEM_LINUX_SYS_BASE = 0x08000000   size 0x08000000   (128 MiB Linux, little core)
CONFIG_MEM_MMZ_BASE       = 0x10000000   size 0x2FC00000   (media/AI buffers, shared)
CONFIG_MEM_BOUNDARY_RESERVED_SIZE = 0x1000  (4 KiB guard at each boundary)
```

The Linux DTB then hard-codes its own slice
(`src/little/linux/arch/riscv/boot/dts/kendryte/k230_canmv_01studio.dts`):

```dts
&ddr { reg = <0x0 0x8200000 0x0 0x7dff000>; /* linux memory config */ };
```

i.e. Linux is *told* about only its 126 MiB window and never learns the rest exists.
That is the whole enforcement mechanism: **DT trimming. No OpenSBI domains, no PMP.**
(`src/common/opensbi` is a stock OpenSBI with only `platform/kendryte/fpgac908`
customisation and `build_env.sh` building `PLATFORM=kendryte/fpgac908`; no
`domains` node anywhere.) The mainline-derived kernel we run does have
`chosen { opensbi-domains { compatible = "opensbi,domain,config"; system-suspend-test; }; }`
but with **no domain instances declared** — it is a stub.

The 1 MiB IPCM window is sub-divided by
`src/common/cdk/kernel/ipcm/arch/k230/configs/k230_riscv_rtsmart_config` +
`ipcm_platform.h`:

```
shm_phys_1to0 = 0x00100000  size 0x80000   (512 KiB, big → little)
shm_phys_0to1 = 0x00180000  size 0x79000   (484 KiB, little → big)
virt_tty_phys = 0x001F9000  size 0x4000    (16 KiB virtual TTY)
__NODES_DESC_MEM_BASE__ = 0x001FD000       (12 KiB node descriptors)
```

which matches the doc's "1 MB total, 512 KB per direction plus a 4 KB state area".

### 2.2 How memory is sized in **our** image (`k230_linux_sdk`)

Different, and much friendlier. U-Boot auto-detects DRAM by address aliasing and then
rewrites the Linux DTB memory node:

```c
/* u-boot-2022.10-overlay/arch/riscv/cpu/k230/dram.c */
u32 detect_ddr_size(void) {                 /* probes 128M..1G by wrap-around aliasing */
    gd->ram_base = 0; gd->ram_size = ddr_size; ...
}
/* u-boot-2022.10-overlay/board/canaan/common/k230_board_common.c:562 */
__weak int ft_board_setup(void *blob, struct bd_info *bd) {
    base = env_get_bootm_low();
    size = env_get_bootm_size();
    fdt_fixup_memory(blob, (u64)base, (u64)size);
}
```

(`arch/riscv/dts/k230_canmv_01studio.dts` in U-Boot says `memory@0 reg = <0 0 0 0x40000000>`
and the kernel DTS `canaan/k230-canmv-01studio.dts` says the same 1 GiB — both are
overridden at runtime by `ft_board_setup`, which is why our 2 GiB board reports 2 GiB.
Note `detect_ddr_size()`'s probe loop stops at 1 GiB; on a 2 GiB part it will not find an
alias and falls out of the loop with `ddr_size = 2 GiB` — **verify on target**, see §6 Q6.)

**This gives us a zero-source-change carving lever: the U-Boot environment variables
`bootm_low` and `bootm_size`.**

### 2.3 Proposed split for our 2 GiB board

Take the **top** of DRAM (keeps Linux's load addresses — Image@0x200000, dtb@0x2200000,
OpenSBI fw_jump@0x3000000 — untouched):

```
0x0000_0000 .. 0x7800_0000   1920 MiB   Linux  (bootm_low=0x0, bootm_size=0x78000000)
0x7800_0000 .. 0x7F00_0000    112 MiB   RT payload text/data/heap   (entry = 0x78000000)
0x7F00_0000 .. 0x7FF0_0000     15 MiB   spare / RT DMA buffers, non-cacheable
0x7FF0_0000 .. 0x8000_0000      1 MiB   Linux <-> RT shared ring region (non-cacheable both sides)
```

U-Boot env to apply it:

```
setenv bootm_low  0x0
setenv bootm_size 0x78000000
setenv rtload     0x78000000
setenv brt 'ext4load mmc ${mmc_boot_dev_num}:1 ${rtload} /rtcore.bin && boot_baremetal 0 ${rtload} ${filesize}'
setenv bootcmd 'run brt; run blinux;'
saveenv
```

Notes and rationale:
* The little core's reset-vector register is **32-bit** (`writel`), so the RT entry must be
  below 4 GiB — 0x78000000 is fine.
* Keeping Linux at the bottom means we do not have to touch `blinux`, the OpenSBI
  `fw_jump` load address, or `linux,initrd-start`.
* Also shrink `cma=1024M` — with 1920 MiB of Linux RAM a 1 GiB CMA is almost certainly
  more than the AI/media stack needs; `cma=256M` frees a lot. (Kernel defconfig has
  `CONFIG_CMA_SIZE_PERCENTAGE=50`, which is where the 1 GiB comes from.)
* If we prefer not to touch `bootm_*`, the alternative is `mem=1920M` in `bootargs`; it
  works but leaves the DT memory node lying, which confuses `/proc/iomem`.

**Alternative ring location — on-chip SRAM.** NuttX's K230 RPTUN defaults to
`CONFIG_K230_RPTUN_SHM_ADDR = 0x80200000`, i.e. the SoC's internal SRAM
(`SRAM_START_ADDRESS 0x80000000`, and NuttX maps `0x80400000` onwards as "KPU config",
so SRAM is roughly 4 MiB at `0x8000_0000`). Advantages: it is outside DRAM entirely, so
CMA/Linux can never touch it, and access latency is far lower. Disadvantage: SPL uses
`0x80200000..0x80400000` during boot (`unzip.c: SRAM_WR_ADDR 0x80200000`,
`platform.h: FIRMWARE_CODE_ADDR 0x80300000`) — harmless once Linux is up, but its
cacheability from each core is unverified. Worth a hardware experiment (§6 Q8); if it
behaves, move the ring there and keep DRAM purely for RT code/data.

---

## 3. IPC hardware and a proposed ring design

### 3.1 The mailbox block

There **is** a hardware mailbox / IPI block. Vendor DT
(`k230_sdk/src/little/linux/arch/riscv/boot/dts/kendryte/k230.dtsi:217`):

```dts
ipcm: ipcm@91104000 {
    compatible = "canaan,ipcm-interrupt";
    reg = <0x0 0x91104000 0x0 0x1000>;
    interrupt-parent = <&intc>;
    interrupts = <109>,<110>,<111>,<112>;
    clocks = <&dummy_apb>;
    status = "okay";
};
```

Vendor register names (`k230_sdk/src/common/cdk/kernel/ipcm/arch/k230/ipcm_platform.h`):

```c
#define MAILBOX_REG_BASE   0x91104000
#define CPU2DSP_INT_EN0     0x0000   /* little -> big  direction */
#define CPU2DSP_INT_SET0    0x0004
#define CPU2DSP_INT_CLEAR0  0x0008
#define CPU2DSP_INT_STATUS0 0x000C
#define CPU2DSP_INT_ERR0    0x0010
#define DSP2CPU_INT_EN0     0x0014   /* big -> little  direction */
#define DSP2CPU_INT_SET0    0x0018
#define DSP2CPU_INT_CLEAR0  0x001C
#define DSP2CPU_INT_STATUS0 0x0020
#define DSP2CPU_INT_ERR0    0x0024
#define IRQN_MAILBOX_CPUATOCPUB_0_INTERRUPT (16 + 93)   /* = 109 */
... _1_ = 110, _2_ = 111, _3_ = 112
```

NuttX's driver documents the block far better than Canaan does
(`nuttx/arch/risc-v/src/k230/k230_ipi.h`):

> K230 has 4 IPI devices, each has 10 registers with 32 bit width.
> `#define K230_IPI_BASE(n) (0x91104000ul + n * 0x28)`, `K230_IPI_DEVN_MAX 3`,
> `K230_IPI_LINE_MAX 15`.
> "The IPI registers are organized in two directions (M2R or R2M), there are 5 registers
> for each direction, with 16 IPI lines for each node. Though K230 names the two
> directions as CPU2DSP or DSP2CPU, we use M2R or R2M. The Status register has 2-bit
> counter for each IPI line. The Set/Clear registers accepts values from 0..15 for 16 IPI
> lines. Setting a line increases its counter by 1, clearing the line decreases it by 1.
> The Error register further uses the high/low 16 bits to flag the over/under-run
> situations of counters. The Enable register's bit 16..31 are for line enable, bit 0 is
> for device interrupt enable, bit 1 for resetting line counters to zero.
> Also note the directions M2R/R2M are tied to the CPU cores: **little core is M and big
> core is R**."

So: **4 independent doorbell devices × 16 lines × 2 directions, one PLIC source per
device (109..112).** That is plenty; we can dedicate a whole device to our transport and
still leave three for anything else.

Enable-register usage in the wild (both sides write both directions' EN):
* Linux/vendor: `mailbox_write_reg(CPU2DSP_INT_EN0, 0x1<<16 | 0x1<<0);` and the same for
  `DSP2CPU_INT_EN0` — line 0 enabled, device IRQ enabled.
* RT-Smart/vendor adds bit 1 (`0x1<<16 | 0x1<<1 | 0x1<<0`) — the counter-reset bit.

### 3.2 Direction table (derived, self-consistent across three implementations)

| Offset (dev n base = `0x91104000 + n*0x28`) | Name (vendor / NuttX) | Who writes | Who reads/clears |
|---|---|---|---|
| +0x00 | `CPU2DSP_INT_EN0` / `M2R_INTEN` | both, at init | — |
| +0x04 | `CPU2DSP_INT_SET0` / `M2R_INTSET` | **little core** (send) | — |
| +0x08 | `CPU2DSP_INT_CLEAR0` / `M2R_INTCLR` | — | **big core** (ack in ISR) |
| +0x0C | `..._STATUS0` / `M2R_INTSTS` | — | per-line 2-bit counters |
| +0x10 | `..._ERR0` / `M2R_INTERR` | — | over/under-run flags |
| +0x14 | `DSP2CPU_INT_EN0` / `R2M_INTEN` | both, at init | — |
| +0x18 | `DSP2CPU_INT_SET0` / `R2M_INTSET` | **big core** (send) | — |
| +0x1C | `DSP2CPU_INT_CLEAR0` / `R2M_INTCLR` | — | **little core** (ack in ISR) |
| +0x20 / +0x24 | status / err | | |

Cross-checks: vendor Linux (little core, master) triggers on `CPU2DSP_INT_SET0` and acks
on `DSP2CPU_INT_CLEAR0` (`platform_riscv_linux.c`); vendor RT-Smart (big core) triggers on
`DSP2CPU_INT_SET0` and acks on `CPU2DSP_INT_CLEAR0` (`platform_riscv_rtsmart.c`). ✔

**⚠ In our configuration the roles are swapped relative to the vendor:** Linux is on the
**big** core (= "R"/remote/DSP side), the RT payload is on the **little** core (= "M"/master
side). So our Linux driver must use the `DSP2CPU/R2M` half and our RT payload the
`CPU2DSP/M2R` half — the mirror of the vendor's `ipcm` module.

Mailbox soft reset, if ever needed:
`0x91101020` bit 17 (`SYSCTL_RESET_MAILBOX`, `RW_0` ⇒ write 0 to assert, 1 to release);
the vendor RT-Smart code has this as dead `#if 0` code with a `reset_delay()` busy loop.

### 3.3 The vendor's software stack on top (for reference, not for reuse)

`src/common/cdk/kernel/ipcm/` — kernel-side `k_ipcm.ko` with `class/` plugins:
`cdev`, `virt-tty` (a serial console tunnel), `sharefs` (POSIX file ops forwarded from the
RT core to Linux's FS), `rtt-ctrl` (Linux launches RT-Smart processes).
`src/common/cdk/user/component/{ipcmsg,datafifo}/` — user-space: IPCMSG (control
messages, ≤1024 B body, ports 0..512, sync with 60 s timeout) and DATAFIFO (ring of
pointers into shared memory, zero-copy for bulk).
The public docs are: `K230_Inter_Processer_Communication_API_Reference` and
`K230_Inter_Processer_Communication_sharefs_Usage`.

This stack is large, RT-Smart-coupled, and its user API is not what we want for a
jitter-critical ring. **Recommendation: reuse the mailbox register knowledge, not the
`ipcm` code.**

### 3.4 Hardware spinlocks — and a documentation conflict

`k230.dtsi` also declares:

```dts
hardlock: canaan-hardlock@91104000 {
    compatible = "canaan,k230-hardlock";
    reg = <0x0 0x91104000 0x0 0x01000>;
};
```

`drivers/canaan-hardlock/canaan-hardlock.c`: `HARDLOCK_MAX = 128`; `hardlock_lock(n)`
= "`readl(base + n*4)` returns 0 ⇒ you got it"; `hardlock_unlock(n)` = `writel(0, base+n*4)`.
In-tree users: tsensor (lock 2), power domains (3,4,5), hash (6), aes (7), one more (9).

**This overlaps the mailbox registers at the same base.** Either (a) the hardlock array
starts at some offset within the 4 KiB page and the DT `reg` is just the page base
(most likely — 4 IPI devices occupy `0x00..0x9F`, and a 128×4 B lock array would fit
neatly at `0x100..0x2FF` or higher), or (b) one of the two DT nodes has a copy-paste
error. **Must be resolved on hardware before using hardlocks** (§6 Q4). Do not build the
ring's correctness on hardlocks until then — a lock-free SPSC ring needs none.

### 3.5 Cache coherency — the crucial constraint

The two C908 cores are **not** cache-coherent with each other. Evidence:

1. Kernel DT: `soc { ... dma-noncoherent; ... }` (`canaan/k230.dtsi`).
2. Vendor Linux ipcm maps all shared memory **write-combining / uncached**:
   `src/common/cdk/kernel/ipcm/sysdeps/linux/os_adapt.c:106` → `void *virt = ioremap_wc(addr, sz);`
   and its `__barrier__()` is an **empty function** — because there is nothing to flush
   when nothing is cached.
3. NuttX maps its RPTUN shared window non-cacheable via PTE memory-type bits:
   `nuttx/arch/risc-v/src/k230/k230_mm_init.c` —
   `#define K230_SHM_FLAGS (_THEAD_NC | MMU_KDATA_FLAGS)` (T-Head MAEE) or
   `(SVPBMT_NC | MMU_KDATA_FLAGS)` (standard Svpbmt), while text/data get `SVPBMT_PMA`.
   The kernel DT for cpu@0 lists `svpbmt` and `zicbom/zicbop/zicboz` with
   `riscv,cbom-block-size = <64>`.
4. Caches are per-core: `d-cache-size 32768`, `i-cache-size 32768`, private
   `l2-cache { cache-size = <262144>; }`.

**Design rule: the shared ring region is mapped non-cacheable on both sides. Period.**
That removes the entire class of bug we hit before (user-space `cbo.*` trapping SIGILL is
then irrelevant, because we never need a CBO from user space).

* Linux side: `ioremap_wc()` / `memremap(..., MEMREMAP_WC)` in a kernel module, or
  `mmap("/dev/mem", O_SYNC)` from user space (RISC-V maps `O_SYNC` to
  `pgprot_noncached`, i.e. Svpbmt `IO`). Prefer `WC` over `IO` for the ring payload
  (allows write buffering) but keep the head/tail indices in a separate cache-line and
  use explicit `fence` before the doorbell.
* RT side, two possibilities:
  - **MMU on (Sv39):** mirror NuttX — map RT text/data with PMA (cached, fast) and only
    the ring page(s) with MAEE-NC / Svpbmt-NC. Needs `MENVCFG.PBMT` (bit 62) set in
    M-mode; NuttX does `SET_CSR(CSR_MENVCFG, 1ul<<62)` and `MXSTATUS = 0x438000`
    (standard PTE format) or `0x638000` (T-Head MAEE format).
  - **MMU off (flat M-mode):** no PTE attributes available. Then you must either run the
    whole payload with D-cache disabled (`MHCR` bit 1 clear — simple, costs perf) or do
    explicit T-Head cache maintenance around every ring access. The opcodes are already
    reverse-engineered in NuttX `k230_hart.c`:
    ```
    dcache.ciall  .long 0x0030000b     icache.iall  .long 0x0100000b
    l2.iall       .long 0x0170000b     sync.is      .long 0x01b0000b
    sync.b (data) .long 0x0ff0000f     sync.b (ins) .long 0x0000100f / 0x0220000f
    ```
    (per-line `dcache.cva`/`dcache.iva` encodings need the C908 manual — the SDK only
    uses the "all" forms; U-Boot's `spl_board_prepare_for_boot()` likewise does
    `asm volatile(".long 0x0170000b")` for `l2.iall`.)

**Recommendation: MMU on, NuttX-style, from day one.** The flat variant looks simpler and
then costs you a week of coherency debugging.

### 3.6 Proposed Linux ⇄ RT transport

```
+------------------------- 0x7FF0_0000 (1 MiB, non-cacheable both sides) -------------+
| 0x0000  control page (4 KiB)                                                        |
|         magic, version, layout descriptor, RT heartbeat counter, RT state,          |
|         Linux state, agreed IPI dev/line numbers                                    |
| 0x1000  L2R ring header  (head/tail/mask, each on its own 64-B line)                |
| 0x2000  L2R ring data    (Linux -> RT)   commands, config, setpoints    ~ 256 KiB   |
| 0x42000 R2L ring header                                                             |
| 0x43000 R2L ring data    (RT -> Linux)   timestamped samples, ISR jitter  ~ 512 KiB |
| ...     scratch / bulk buffers                                                      |
+-------------------------------------------------------------------------------------+
```

Two lock-free SPSC rings, one per direction. Fixed 32- or 64-byte records so the
producer never has to publish a length before the payload.

Protocol per direction, producer side:
1. Write record body at `data[head & mask]` (non-cacheable store; no flush needed).
2. `fence w, w` (RISC-V `FENCE ow, ow` is enough given both mappings are non-cacheable and
   the store buffer must drain in order).
3. Publish `head = head + 1`.
4. `fence w, w`, then ring the doorbell: **one 32-bit write** to the peer's `INTSET`
   with the line number as the value.

Consumer side (ISR):
1. Ack immediately: write the line number to **its own direction's `INTCLR`**
   (little core → `+0x1C`; big core → `+0x08`). The Set/Clear registers are counters, so
   an ack must happen exactly once per notification or `INTERR` will flag under/over-run.
2. Drain: `while (tail != head) { consume(data[tail & mask]); tail++; }`
3. Publish `tail`.

Doorbell direction summary for **our** (Linux-on-big) layout, using IPI device 0:

| Direction | Doorbell write | Receiver's PLIC source | Receiver's ack write |
|---|---|---|---|
| RT (little) → Linux (big) | `0x91104004` (`M2R_INTSET`) ← line# | 109 | `0x91104008` (`M2R_INTCLR`) ← line# |
| Linux (big) → RT (little) | `0x91104018` (`R2M_INTSET`) ← line# | 109 (little core's own PLIC context) | `0x9110401C` (`R2M_INTCLR`) ← line# |

Init (both sides, once): write `(1<<16)|(1<<1)|(1<<0)` to both `M2R_INTEN` (`+0x00`) and
`R2M_INTEN` (`+0x14`) of the chosen device — line 0 enabled, device IRQ enabled, counters
reset.

Coalescing: for a high-rate sample stream, do **not** ring the doorbell per record. Ring
it when the ring crosses a watermark or when a "consumer is idle" flag in the control page
says the peer needs waking. That is the difference between 100 k IRQ/s and 1 k IRQ/s on
the Linux side.

**Optional upgrade path:** because the RT core has NuttX support with a working
`k230_rptun.c` (virtio/rpmsg over the same mailbox), a Linux-side `remoteproc` +
`rpmsg_virtio` driver would give us `/dev/rpmsg*` endpoints, `rpmsg_uart` console and
firmware-loading state machine for a few hundred lines of glue. Consider it once the raw
ring works — do not start there.

---

## 4. RT payload options

Shared context that applies to all of them:

* The little core comes out of reset in **M-mode**, caches off, MMU off, at
  `[0x91102100]`. It must do its own hart init. Reference implementation, verbatim from
  the SDK/NuttX (`k230_hart.c`, `k230osbi/lib/sbi/sbi_init.c`):
  ```c
  /* clean up whatever the previous occupant left in the caches */
  sync.b; icache.iall; dcache.ciall; l2.iall;
  MXSTATUS = 0x438000;   /* standard PTE format (0x638000 = T-Head MAEE format) */
  MHCR     = 0x11ff;     /* I$+D$ enable, prefetch, way-predict ... */
  MCOR     = 0x70013;
  MSMPR    = 1;
  MCCR2    = 0xe0000009; /* little core; big core uses 0xe0410009 */
  MHINT    = 0x6e30c;    /* little core; big core uses 0x16e30c    */
  MENVCFG |= (1<<62);    /* Svpbmt */
  ```
  Note the little/big split of `MCCR2`/`MHINT` — NuttX selects them by `MISA` bit 21.
* **Both cores appear to report `mhartid == 0`.** Inferred, strongly: NuttX's
  `k230_head.S` hangs any hart with `mhartid >= CONFIG_SMP_NCPUS` (= 1) yet
  `canmv230:remote` boots on the big core; the vendor Linux DT declares a single
  `cpu@0 { reg = <0> }` regardless of which core Linux is on; and NuttX distinguishes the
  cores by `MISA.V`, not by hart id. Must be confirmed (§6 Q1).
* **PLIC:** `0xF00000000`, `riscv,ndev = 208`, `thead,c900-plic`. NuttX uses context 0
  (M-mode: enable `+0x2000`, threshold/claim `+0x200000`) and context 1 (S-mode:
  `+0x2080` / `+0x201000`) **unconditionally on both cores**, and the T-Head per-hart CSR
  `0xfc1` (`CSR_PLIC_BASE`) exists, which suggests each hart sees its own context window
  at the same offsets. `PLIC_CTRL` at `+0x01FFFFC`, write 1 in M-mode to delegate PLIC
  access to S-mode (`k230osbi/lib/utils/irqchip/plic.c: plic_enable_deleg()`).
  **Interrupt *sources* are global**: a source must be enabled in exactly one core's
  context. Verify (§6 Q2).
* **CLINT:** `0xF04000000`, `timebase-frequency = 27000000` (37.04 ns tick) — good enough
  for scheduling, but for **ISR jitter measurement use `mcycle`** at the core clock
  (800 MHz ⇒ 1.25 ns).
* **Peripheral IP is all Synopsys DesignWare** — `DW_apb_uart` (16550-compatible,
  `reg-shift = 2`, `reg-io-width = 4`, clk 50 MHz), `DW_apb_timers`, `DW_apb_gpio`,
  `DW_apb_ssi` (SPI), `DW_apb_i2c`, `DW_apb_wdt`. Register maps are public. This is what
  makes options (b) and (e) cheap.

Peripheral inventory for the RT core (all free in our current Linux config unless noted):

| Function | Block | Notes |
|---|---|---|
| Timers | `0x91105800`, 6 channels, stride 0x14; per-channel `LOAD_COUNT 0x00 / CURRENT_VALUE 0x04 / CONTROL 0x08 / EOI 0x0c / INTR_STAT 0x10` (`canaan-hwtimer.c`) | not instantiated in our (mainline-style) kernel DT ⇒ **free**. PLIC source numbers not in any DT — need TRM (§6 Q3) |
| UART | UART2 `0x91402000`, PLIC src 18 | `status = "disabled"` in our kernel DT ⇒ **free**. Vendor's own little-core NuttX image uses UART2 |
| GPIO | GPIO0 `0x9140b000` (IO0-31, PLIC src 32..63), GPIO1 `0x9140c000` (IO32-63) | ⚠ shared controllers — see below |
| PWM | `0x9140a000`, 6 channels (`pwm0` `0x9140a000` len 0x40, `pwm1` `0x9140a040`) | Linux binds `canaan,k230-pwm`; disable in Linux DT to hand over |
| SPI | SPI0 `0x91584000` (src 146..154), SPI1 `0x91582000`, SPI2 `0x91583000` | pick one, disable in Linux DT |
| I2C | I2C0..4 `0x91405000`+0x1000·n, PLIC src 21..25 | I2C3/I2C4 are used by Linux (HDMI bridge, camera) on this board; I2C0..2 free |

**GPIO caveat:** GPIO0 and GPIO1 are single DW controllers whose registers would be
read-modify-written by both cores. Cleanest split: hand **GPIO1 (IO32..IO63) entirely** to
the RT core and delete/disable the `gpio1` node from the Linux DT. Edge-capture with
timestamps then uses GPIO1's per-pin PLIC sources enabled only in the RT core's context,
with `mcycle` read in the ISR.

**Clock/reset caveat (a real foot-gun):** Linux's `clk-k230` driver owns `0x91100000` and
Linux's `reset-k230` owns `0x91101000`. If Linux considers UART2 / TIMER0-5 / GPIO1 unused
it will gate their clocks during `clk_disable_unused()` and the RT core will silently die.
Mitigations, in order of preference: (1) boot with `clk_ignore_unused` while prototyping;
(2) mark the relevant gates `CLK_IS_CRITICAL` in `clk-k230.c`; (3) keep dummy consumer
nodes in the Linux DT. Same reasoning for `sysctl_power` domains.

### 4.1 Options table

| # | Option | First-boot effort | To "requirements met"* | Reusable vendor drivers | Risk |
|---|---|---|---|---|---|
| a | **RT-Smart** (`src/big/rt-smart`) retargeted to the little core | 6–10 pd | 12–20 pd | Everything: timer, GPIO, UART, SPI, I2C, PWM, plus the `ipcm` slave side and `sharefs`/`virt-tty` | **High.** The BSP (`kernel/bsp/maix3`) assumes the big core: RVV toolchain flags (`riscv64-unknown-linux-musl-` + `-mcpu=c908v`), `MCCR2/MHINT` big-core values, its own OpenSBI wrap, console on UART3, MMU/PMP layout tuned for `MEM_RTT_SYS_BASE=0x00200000`, and IPCM `node_id=1 / top_role=slave`. Roles are exactly inverted from ours. Also ~126 MiB footprint, and it is a vendor fork with no upstream. Poor fit for a *lean* RT subsystem. |
| b | **Bare-metal C**, hand-rolled | 3–5 pd | 8–14 pd | None as-is, but copy/paste-able: U-Boot's `arch/riscv/cpu/k230/*` (DW UART, sysctl, cache ops), `canaan-hwtimer.c` (timer regs), `gpio-k230.c` | **Low–medium.** Nothing to fight; you own every line, including the scheduler you eventually want. Best achievable jitter. No vendor "baremetal samples" exist — `boot_baremetal` is only a U-Boot *command*, not an SDK. |
| c | **NuttX** (`canmv230` board, upstream Apache) | 2–4 pd | 6–10 pd | Upstream `arch/risc-v/src/k230`: hart init, PLIC, 16550 UART, IPI/mailbox driver, RPTUN/rpmsg, MMU with correct NC attributes. Timer/GPIO/SPI/I2C/PWM: NuttX has generic DW drivers but the K230 chip layer does **not** wire them up yet | **Low.** Best-supported path. Caveats: upstream `canmv230:master` assumes NuttX-on-little + NuttX-on-big; we need NuttX-on-little + **Linux**-on-big, so RPTUN's peer must become a Linux `remoteproc`/`rpmsg_virtio` driver we write (+4–8 pd), or we ignore RPTUN and use our own ring (§3.6). Also its `knsh` config wants the K230 OpenSBI extract (`yf13/k230osbi`, `K230_LITTLE_CORE=1`); `nsbi` avoids that with a built-in mini-SBI. |
| d | **RT-Thread classic** (nano, no Smart/MMU) | 4–7 pd | 10–16 pd | The `rt-thread` kernel inside `src/big/rt-smart/kernel/` is the standard RT-Thread; its K230 BSP drivers are RT-Smart-flavoured (they call `rt_ioremap`) but are mostly straight DW register code | Medium. Middle ground: real RTOS, small, but you still write/port most drivers and there is no upstream K230 BSP. |
| e | **Rust `no_std`** (nice-to-have assessment) | 4–7 pd | 10–18 pd | None. Reference: `andelf/k230-bare-metal` (targets `riscv64gc-unknown-none-elf` / `riscv64gcv-...`; UART/GPIO/timer/SPI/I2C via DW register access; loads to `0x80300000` from the boot ROM path, plus a `k230_serial_load.py` that pushes to CPU1 at `0x01000000`) | Medium. All peripherals are DesignWare, so `riscv` + `embedded-hal` + hand-written PACs get you there; `embassy` on the timer is proven by that project. Everything below `main()` is yours: `MHCR/MCCR2/MHINT` setup, Sv39 page tables with MAEE/Svpbmt NC bits, PLIC. Note the **little core has no RVV**, so use the plain `riscv64gc` target. Attractive for our codebase; costs ~1.5× option (b). |

\* "requirements met" = HW timers with ISR-jitter measurement, GPIO edge capture with
timestamps, UART, SPI, I2C, PWM, plus the mailbox ring of §3.6 working against a Linux
counterpart. Person-days assume one engineer already fluent in RISC-V M-mode bring-up and
include board bring-up debugging but not the eventual workload.

### 4.2 Recommendation

1. **Spike (1–2 days, option b):** ~300 lines of M-mode C, entry at `0x78000000`, hart
   init from `k230_hart.c`, UART2 at 115200, blink IO32, hexdump `mhartid`/`MISA`/`mcycle`.
   Start it with `boot_baremetal 0 0x78000000 0x...` from the U-Boot prompt. This single
   experiment answers open questions Q1, Q2 (partly), Q7 and Q11 at once.
2. **Then choose between (b/e) and (c)** on the basis of what the spike showed. If the
   PLIC context story is clean, NuttX (c) buys the most per day spent and its `k230_ipi.c`
   is already correct code for our mailbox. If we want the RT core to stay a few hundred
   KiB and fully ours, go (b) with a Rust rewrite (e) once it is proven.
3. **Do not** pursue (a). Retargeting RT-Smart to the little core is the largest effort,
   the largest binary, and inherits a vendor fork we would then own.

---

## 5. What has to change in the Linux side (summary checklist)

1. U-Boot env: `bootm_low` / `bootm_size` to carve the top 128 MiB (§2.3), plus a `brt`
   command that loads the RT image and calls `boot_baremetal 0 ...`.
2. `bootargs`: shrink `cma=` ; add `clk_ignore_unused` while prototyping.
3. Kernel DT (or a DT overlay): disable `gpio1`, `pwm0/pwm1`, the chosen SPI and I2C
   instances so Linux stops driving them; leave `uart2` disabled (it already is);
   the hwtimer block is not instantiated in our kernel DT at all.
4. New driver `k230_littlecore` (misc device, or a proper `remoteproc`): firmware load,
   start/stop/restart via `0x91102100` + `0x91101004`, `ioremap_wc` for the payload window.
5. New driver or user-space library for the mailbox ring: `ioremap_wc` on `0x7FF00000`,
   `request_irq` on PLIC source 109, doorbell writes to `0x91104018`, acks to `0x9110401C`.

---

## 6. Open questions that need hardware experiments

| # | Question | How to answer |
|---|---|---|
| Q1 | Does `mhartid` read **0** on the little core (and on the big core)? | Spike payload prints `mhartid`, `MISA`, `MXSTATUS` over UART2; compare with `/proc/cpuinfo` and an SBI-less big-core probe. |
| Q2 | Does each core have its **own PLIC context window** at contexts 0/1, or does the little core need contexts 2/3? What does CSR `0xfc1` (`CSR_PLIC_BASE`) read as on each core? | Spike: enable UART2 (src 18) in context 0 of `0xF00000000`, take an IRQ; also dump `csrr 0xfc1`. Confirm Linux (big core) still services its own sources. |
| Q3 | PLIC source numbers for TIMER0..5 at `0x91105800` | Not present in *any* DT we found, and `canaan-hwtimer.c` never requests an IRQ. Needs the K230 TRM interrupt table, or brute-force: fire timer0, scan PLIC pending bits. |
| Q4 | Is `0x91104000` the mailbox, the 128-entry hardlock array, or both at different offsets? | Read `0x91104000..0x91104400` from Linux; correlate: writing `M2R_INTSET` should change `M2R_INTSTS` counters, not a "lock" word. Resolve before relying on hardlocks. |
| Q5 | Is `CONFIG_STRICT_DEVMEM` enabled in our kernel? Can user space `mmap /dev/mem` at `0x91101000` and at the carved DRAM window? | `zcat /proc/config.gz \| grep DEVMEM`, then a 20-line mmap test. Determines whether we need the kernel module on day one. |
| Q6 | Does `detect_ddr_size()` actually report 2 GiB (its probe loop only walks 128 M…1 G), and does setting `bootm_low`/`bootm_size` really shrink Linux's memory node? | U-Boot: `printenv`, `bdinfo`; Linux: `/proc/iomem`, `free -m`, `dmesg \| grep -i memory`. |
| Q7 | Does `clk_disable_unused()` gate UART2 / TIMER / GPIO1 clocks after Linux boots (killing an already-running RT core)? | Start the spike, let Linux boot fully, see if UART2 output stops. Retest with `clk_ignore_unused`. |
| Q8 | On-chip SRAM at `0x80200000`: exact size, is it free after boot, and is it cached from either core? | Map it from Linux, write a pattern; read it from the RT core with D-cache on and off; compare. |
| Q9 | Which T-Head per-line cache ops (`dcache.cva`, `dcache.civa`, `dcache.iva`) are legal in M-mode on the little core, and their exact encodings? | C908 manual + trap-and-see. Only needed if we go MMU-off; irrelevant if we use NC PTE mappings. |
| Q10 | Is resetting CPU0 while it sits in SPL's `while(1) wfi` safe, i.e. does it hold no bus transaction / lock? Does a *warm restart* of an already-running RT payload work reliably? | Loop `stop` → reload → `start` a few hundred times from Linux; watch for bus hangs and for Linux stalls. |
| Q11 | What clock is the little core actually left at once U-Boot has migrated to the big core — 800 MHz, or something lower? Can we raise it? | Spike measures `mcycle` against CLINT `mtime` (known 27 MHz). Clock control is in `0x91100000` (`0x91100004` is the CPU1 clock reg per the commented `writel(0x80199805, 0x91100004) //1.6Ghz`; CPU0's is likely `0x91100000`). |
| Q12 | Do the mailbox `INTSTS` counters and `INTERR` over/under-run flags behave as NuttX describes (increment on Set, decrement on Clear)? | Direct register poking from Linux with the little core halted. |
| Q13 | Does the vendor `nuttx-7000000-uart2.bin` in the SDK's `rootfs_overlay/boot/` still run as-is on this board? | Cheapest possible end-to-end smoke test of the whole little-core path — copy it to the boot partition and `run bnuttx`. |

---

## 7. Sources consulted

### Vendor source (cloned shallow into the scratchpad; upstream paths given)

`github.com/kendryte/k230_sdk` (main):
* `Kconfig`, `Kconfig.memory` — `LINUX_RUN_CORE_ID`, memory carving options
* `configs/k230_canmv_01studio_defconfig`, `configs/k230_canmv_only_linux_defconfig`,
  `configs/k230_evb_only_linux_defconfig`
* `board/common/env/default.env`
* `src/little/uboot/board/canaan/common/k230_img.c` — **`de_reset_big_core()`**, image dispatch
* `src/little/uboot/board/canaan/common/k230_spl.c` — SPL flow, `quick_boot()`
* `src/little/uboot/board/canaan/common/sdk_autoconf.h`
* `src/little/uboot/board/canaan/k230_fpga/board.c` — same reset sequence, verbose
* `src/little/uboot/arch/riscv/cpu/k230/cpu.c` — **`boot_baremetal`** (CPU1 only in this SDK)
* `src/little/uboot/arch/riscv/cpu/k230/platform.h` — base addresses, `SRAM_START_ADDRESS`
* `src/little/uboot/arch/riscv/cpu/k230/sysctl.h`, `unzip.c`, `dram.c`
* `src/little/linux/arch/riscv/boot/dts/kendryte/k230.dtsi` — `ipcm@91104000` (IRQ 109-112),
  `canaan-hardlock@91104000`, `clint@f04000000`, `intc@f00000000`, timers, uarts
* `src/little/linux/arch/riscv/boot/dts/kendryte/k230_canmv_01studio.dts` — `&ddr` trimming
* `src/little/linux/drivers/reset/canaan/reset-k230.c` — **full sysctl reset map**
* `src/little/linux/drivers/canaan-hardlock/canaan-hardlock.c`, `include/linux/canaan-hardlock.h`
* `src/little/linux/drivers/canaan-hwtimer/canaan-hwtimer.c` — timer register offsets
* `src/common/cdk/kernel/ipcm/arch/k230/ipcm_platform.h` — **mailbox register names/IRQs**
* `src/common/cdk/kernel/ipcm/arch/k230/platform_riscv_linux.c`, `platform_riscv_rtsmart.c`
* `src/common/cdk/kernel/ipcm/arch/k230/configs/k230_riscv_{linux,rtsmart}_config` — shm map
* `src/common/cdk/kernel/ipcm/sysdeps/linux/os_adapt.c` — `ioremap_wc()`
* `src/common/opensbi/build_env.sh`, `platform/` — stock OpenSBI, no domains

`github.com/kendryte/k230_linux_sdk` (dev):
* `Makefile`, `buildroot-overlay/configs/k230_canmv_01studio_defconfig` — kernel repo/commit
* `buildroot-overlay/board/canaan/k230-soc/default.env` — **`bnuttx` / `boot_baremetal 0`**
* `buildroot-overlay/board/canaan/k230-soc/post-image.sh` — which configs enable it
* `buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/arch/riscv/cpu/k230/cpu.c`
  — **`boot_baremetal` with the CPU0 branch: `0x91102100` / `0x91101004`**
* `buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/arch/riscv/cpu/k230/dram.c`
* `buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/board/canaan/common/k230_board_common.c`
  — `ft_board_setup()` / `fdt_fixup_memory()`
* `buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/board/canaan/common/sdk_autoconf.h`
  — `CONFIG_LINUX_RUN_CORE_ID 1`
* `buildroot-overlay/boot/uboot/u-boot-2022.10-overlay/arch/riscv/dts/k230d_canmv.dts`
  — `memory@0` with an explicit `/*nuttx*/` bank at `0x7000000`

`github.com/ruyisdk/linux-xuantie-kernel` @ `7d4e1f444f461dbe3833bd99a4640e7b6c2cd529`:
* `arch/riscv/boot/dts/canaan/k230.dtsi` — cpu@0 ISA/caches, `dma-noncoherent`,
  `thead,c900-plic` `ndev=208`, sysctl nodes, no mailbox node
* `arch/riscv/boot/dts/canaan/k230-canmv-01studio.dts` — `memory@0` 0x40000000 (overridden)
* `arch/riscv/configs/k230_defconfig` — `CMA_SIZE_PERCENTAGE=50`

### Upstream RTOS / SBI work

* `github.com/apache/nuttx` (master):
  `arch/risc-v/src/k230/hardware/k230_memorymap.h` (`K230_CPU1_BOOTA/RESET`, C908 CSRs),
  `hardware/k230_plic.h` (context offsets, `PLIC_CTRL`),
  `include/k230/irq.h` (`K230_IRQ_IPI0 = MEXT+16+93`),
  `k230_ipi.h` / `k230_ipi.c` (**the best mailbox documentation that exists**),
  `k230_rptun.c`, `k230_hart.c` (**hart init, `MISA.V` core detection, cache opcodes,
  `k230_hart_big_boot/stop` "can run in S-mode"**), `k230_mm_init.c` (**NC PTE flags**),
  `k230_start.c`, `k230_head.S`, `Kconfig`,
  `boards/risc-v/k230/canmv230/scripts/ld-kernel.script`,
  `boards/risc-v/k230/canmv230/configs/{nsh,master,remote}/defconfig`
* `nuttx.apache.org/docs/latest/platforms/risc-v/k230/boards/canmv230/index.html`
  and `Documentation/platforms/risc-v/k230/boards/canmv230/index.rst` — AMP how-to,
  `tftp 7000000 remote.bin` / `tftp 8000000 master.bin` / `go 8000000`
* `github.com/yf13/k230osbi` — K230 OpenSBI extract; `K230_LITTLE_CORE=1` diffs in
  `lib/sbi/sbi_init.c` (`k230_hart_init`), `lib/sbi/sbi_scratch.c`,
  `lib/utils/irqchip/plic.c` (`plic_enable_deleg`, `PLIC_CTRL 0x01FFFFC`),
  `lib/utils/serial/fdt_serial_uart8250.c`, `platform/generic/canmv230.dts`
* `github.com/andelf/k230-bare-metal` + `dev.to/andelf/bare-metal-embedded-programming-on-k230-using-rust-4h4g`
  — Rust `no_std` reference, DesignWare peripheral inventory

### Canaan documentation

* `kendryte.com/k230/en/main/index.html` — SDK doc root
* `kendryte.com/k230/en/main/01_software/board/K230_SDK_User_Manual.html` — memory config
* `kendryte.com/k230/en/dev/01_software/board/cdk/K230_Inter_Processer_Communication_API_Reference.html`
  — IPCMSG / DATAFIFO / mailbox, "1 MB shared, 512 KB per direction + 4 KB state"
* `kendryte.com/k230/en/dev/02_applications/tutorials/K230_Inter_Processer_Communication_sharefs_Usage.html`
* `kendryte.com/k230/en/v1.7/01_software/board/osdrv/K230_Little_Core_Linux_Driver_API_Reference.html`
* `kendryte.com/k230/en/main/CanMV_K230_Tutorial.html` — "CPU0 (small core) / CPU1 (big
  core) ... CPU1 supports RVV 1.0"; "Boot ROM starts execution on the small core ... the
  de-reset of the big core is controlled by the small core"
* `github.com/kendryte/k230_docs` — markdown sources of the above
* `matrix.ruyisdk.org/reports/K230-NuttX-README/` — third-party NuttX-on-K230 test report

### Not found (negative results worth recording)

* **No** `remoteproc` / `rpmsg` / `rproc` driver in either vendor SDK.
* **No** OpenSBI domain configuration, PMP carve-up, or per-core SBI in either SDK.
* **No** timer PLIC source numbers in any device tree we could find.
* **No** "baremetal sample" project in `k230_sdk` — only the U-Boot `boot_baremetal` command.

---

## Mailbox→PLIC link (2026-08-24 research)

Sources-only investigation (no hardware) into why the IPI block at `0x91104000`
moves its `INTSTS` counters but raises no PLIC interrupt. **The link is not
broken and nothing outside the IPI block gates it. `INTEN` has a per-line enable
field that we have been decoding wrong since v1, and v5 rings a line that field
never enables.** Details, then the v6 plan.

Vendor trees read from the working clones under `…\scratchpad\k230\`
(`k230_sdk`, `k230_linux_sdk`, `k230osbi`, plus NuttX `k230_ipi.c` /
`k230_ipi.h` / `k230_rptun.c` from `apache/nuttx` master).

### A. Vendor Linux — the IPCM CDK module

`k230_sdk/src/common/cdk/kernel/ipcm/arch/k230/ipcm_platform.h` is the whole
vendor register model, and it is deliberately minimal — the vendor uses **one
device, one line**:

* `ipcm_platform.h:13` — `MAILBOX_REG_BASE 0x91104000`.
* `ipcm_platform.h:14-23` — `CPU2DSP_INT_{EN,SET,CLEAR,STATUS,ERR}0` at
  `+0x00/04/08/0C/10` and `DSP2CPU_INT_*0` at `+0x14/18/1C/20/24`. The trailing
  `0` is the **device** index; a device is 0x28 bytes. Our `M2R` = vendor
  `CPU2DSP`, our `R2M` = vendor `DSP2CPU`. Our address map is confirmed correct.
* `ipcm_platform.h:32-35` — `IRQN_MAILBOX_CPUATOCPUB_{0,1,2,3}_INTERRUPT` =
  `(16+93)`…`(16+96)` = **109, 110, 111, 112**, i.e. one PLIC source **per
  device**, `109 + devn`. Not per line, not per direction.
* `ipcm_platform.h:25-30` — the bit names: `INTR_RAW_EN_EABLE (1<<16)`,
  `INTR_SOFT_RST_VALID (1<<1)`, `INTR_EN_EABLE (1<<0)`. **These names are what
  misled us.** See §B for what they actually are.
* `arch/k230/platform_riscv_linux.c:51-52` — probe writes `0x1<<16 | 0x1<<0` to
  **both** `CPU2DSP_INT_EN0` and `DSP2CPU_INT_EN0`.
* `platform_riscv_linux.c:22-25` — the doorbell is
  `mailbox_write_reg(CPU2DSP_INT_SET0, 0)` — the written value is **0**.
* `platform_riscv_linux.c:32` — the ack is `DSP2CPU_INT_CLEAR0` ← **0**.
* `platform_riscv_linux.c:46-49` — the IRQ comes from
  `platform_get_irq(pdev, 0)`, i.e. the **first** cell of the DT `interrupts`
  property; the handler is registered with flags `0` (no trigger type given).

DT node,
`k230_sdk/src/little/linux/arch/riscv/boot/dts/kendryte/k230.dtsi:217-224`:

```
ipcm: ipcm@91104000 {
        compatible = "canaan,ipcm-interrupt";
        reg = <0x0 0x91104000 0x0 0x1000>;
        interrupt-parent = <&intc>;
        interrupts = <109>,<110>,<111>,<112>;
        clocks = <&dummy_apb>;
        status = "okay";
};
```

Three negative results that close off whole hypothesis branches:

1. **No `resets` property and no real clock** — `clocks = <&dummy_apb>` is the
   vendor's null clock. Linux never ungates or de-resets the mailbox. The
   `MAILBOX` reset bit 17 at `0x91101020` exists (NuttX `k230_ipi.c:19-20`
   `K230_SOC_RESET_ADDR 0x91101020` / `K230_MBOX_RESET_BIT 17`; RT-Smart
   `platform_riscv_rtsmart.c:41-58` has the same code **`#if 0`-ed out**) but is
   only ever used as an optional *recovery* reset, never as an enable. Our
   counters already move, which independently proves the block is clocked and
   out of reset.
2. **No SYSCTL interrupt route or mask register is touched by anybody.** No
   vendor tree writes anything in `0x9110xxxx` for the mailbox other than the
   optional reset above. There is no PLIC-routing shim.
3. `interrupts = <109>,…` are **raw PLIC source numbers, one cell each** — the
   PLIC binding carries no trigger-type cell, so "edge vs level" was never a
   real degree of freedom. Our `request_irq` sweep over edge/level was probing a
   variable the hardware does not have.

**Also in the same 4 KB window — do not blind-scan it.**
`k230.dtsi:496-499` maps `canaan-hardlock@91104000` over the *same* `reg`, and
`k230_sdk/src/little/linux/drivers/canaan-hardlock/canaan-hardlock.c:79` sets
`hardlock->base = 0xa0 + <block base>`, with `HARDLOCK_MAX 128`
(`src/little/linux/include/linux/canaan-hardlock.h:9`) locks of 4 bytes each.
So the window is:

| range | contents |
|---|---|
| `0x91104000`–`0x9110409F` | IPI devices 0..3, 0x28 bytes each — **exactly 0xA0, nothing left over** |
| `0x911040A0`–`0x9110429F` | 128 hardlock registers |

`canaan-hardlock.c:28` shows a hardlock is **acquired by a plain `readl`**. A
read-only sweep of `0x91104000..FFF` would therefore silently take up to 128
hardware locks out from under Linux. **The hypothesis "there is an undocumented
global enable somewhere in the window" is dead**: the IPI file is 0xA0 bytes and
fully accounted for.

### B. NuttX — the authoritative bit layout

`arch/risc-v/src/k230/k230_ipi.h:53-70` is the only place any tree writes down
what the `INTEN` bits mean, and it directly contradicts the vendor's macro
names:

> The Status register has 2-bit counter for each IPI line.
> The Set/Clear registers accepts values from 0..15 for 16 IPI lines.
> Setting a line increases its counter by 1, clearing the line decreases it by 1.
> **The Enable register's bit 16..31 are for line enable, bit 0 is for device
> interrupt enable, bit 1 for resetting line counters to zero.**

So the real `INTEN` layout is:

| bits | meaning |
|---|---|
| `31..16` | **per-line enable mask**, bit `16+L` enables line `L` |
| `1` | reset all line counters to zero (holds them at zero while set) |
| `0` | **device interrupt enable** — the gate onto PLIC source `109+devn` |

and the real `INTSET`/`INTCLR` value encoding is a **plain line number 0..15**,
not a bitmask. `INTSTS` is 16 × 2-bit saturating counters, so line `L` occupies
bits `[2L+1 : 2L]` and tops out at 3.

Corroborating code:

* `k230_ipi.h:51` — `K230_IPI_BASE(n) = 0x91104000 + n*0x28`; `:49` `DEVN_MAX 3`;
  `:50` `LINE_MAX 15`. Our stride and device count are right.
* `k230_ipi.h:72-81` — `M2R_*` at `+0/4/8/12/16`, `R2M_*` at `+20/24/28/32/36`.
  Identical to ours.
* `k230_ipi.c:127-129` — `v = (master ? 3u : 1u) | (mask << 16);` written to
  **both** `R2M_INTEN(devn)` **and** `M2R_INTEN(devn)`. Note bit 0 is
  unconditional and the line mask is `<< 16`.
* `k230_ipi.c:155` — `putreg32(line, regs)` — the doorbell writes the **line
  number**.
* `k230_ipi.c:59-65` — the ISR walks `stat & (3 << (i << 1))`, i.e. treats
  `INTSTS` as 2-bit-per-line counters, and acks with `putreg32(i, regc)` — again
  the line number.
* `k230_ipi.c:18` — `K230_IPI_IRQ(n) = K230_IRQ_IPI0 + n`, with
  `K230_IRQ_IPI0 = MEXT+16+93`. **PLIC source = `109 + devn`.** Confirms §A.
* `k230_ipi.c:169` — `k230_ipi_finish` writes `2u | mask << 16`: line mask kept,
  bit 1 set (counters held at zero), **bit 0 cleared**. That is NuttX's explicit
  "disable the interrupt" and it is *exactly* the state v5 approximates.
* `k230_rptun.c:94-95` — `RPTUN_IPI_LINE 0`, `RPTUN_IPI_LINE_MASK (1 << 0)`. So
  NuttX's actual `INTEN` value is `3 | (1<<16)` = **`0x00010003`** on the master
  and `1 | (1<<16)` = **`0x00010001`** on the remote — the very constants our
  spike writes, but meaning *line 0 enabled + device interrupt enabled*, not
  *"raw en + enable"*.

Nothing outside `0x91104000..FFF` is written. NuttX enables its end purely with
`irq_attach` + `up_enable_irq` on `109+devn` and those two `INTEN` writes.

### C. RT-Smart big core

`k230_sdk/src/common/cdk/kernel/ipcm/arch/k230/platform_riscv_rtsmart.c`:

* `:74-75` — `CPU2DSP_INT_EN0` and `DSP2CPU_INT_EN0` ← `0x1<<16 | 0x1<<1 |
  0x1<<0` = **`0x00010003`**, i.e. exactly NuttX's master value: line 0 enabled,
  counters reset, device interrupt enabled.
* `:69-71` — before that,
  `for (i = 0; i < 16; i++) mailbox_write_reg(CPU2DSP_INT_CLEAR0, i);` —
  **sixteen clears with values 0..15**. This is decisive independent proof that
  the `SET`/`CLEAR` value is a line *index* 0..15 and not a bitmask, and that
  **0 is a perfectly valid line**.
* `:25` — trigger is `DSP2CPU_INT_SET0` ← `0`; `:31` ack is `CPU2DSP_INT_CLEAR0`
  ← `0`. Mirror image of the Linux side, same device 0, same line 0.
* `:72-73` — `rt_hw_interrupt_install(IRQ_NUM, …)` / `rt_hw_interrupt_umask` —
  nothing but the PLIC. No route register, no SYSCTL write.

Both vendor ends therefore run: **device 0, line 0, `INTEN = 0x00010003` /
`0x00010001` on both halves, doorbell value 0, PLIC source 109.**

### D. Our own archaeology — why v2/v3 got claims and v5 gets none

The magic difference is **hypothesis (3), the ding value** — but the mechanism
is software, not per-line hardwiring.

**What v2/v3 did.** `spike\README.md:591` records the U-Boot-era probe verbatim:

```
=> mw.l 0x91104018 0             ; R2M_INTSET, line 0  (Linux/big -> little)
```

Value **0** → line 0 → device 0. Line 0 is the line that `INTEN = 0x00010001`
enables (bit 16), and bit 0 of that same value is the device interrupt enable.
Device 0's PLIC source is 109. `BUILD_K230.md:639-641` then shows exactly that:
`plic_claim_count = 10  first=26  last=109  masked=9`,
`plic_seen = [26,27,28,29,30,31,109,114,133,144]`, `MBOX_VIA_PLIC` set in
`flags = 0x5C` (`:634`). **Every element of that chain is consistent and none of
it was luck.**

Caveat on how much of v2/v3's traffic came via PLIC: of those 10 claims, 9 were
masked as unproductive and the nine masked ids are exactly the nine non-109
entries of `plic_seen`. So **109 was claimed once**, as `last`, immediately
after the ding — while `doorbell_rx_count` reached 10. The other nine doorbells
were consumed by the payload's poll path (`README.md:1286` documents the two
paths and `:287` defines `MBOX_VIA_PLIC` as "at least one doorbell arrived as a
PLIC interrupt"). So the PLIC claim was **never required** for `rx` to count —
the transport always rode the poller. What the single 109 claim does prove, and
it is the load-bearing fact, is that **the IPI→PLIC path physically exists and
fires on this silicon**; `BUILD_K230.md:839-840`'s conclusion that 109–112 are
"not connected on this part" is wrong.

**What v5 does.** `spike\tc_ipc.h:269` `TCIP_IPI_LINE 0`, `:291`
`TCIP_IPI_VAL (1U << TCIP_IPI_LINE)` = **`0x1`**, and `payload_ring.c:1575`
asserts it with the comment "line 1 doorbell value". The payload rings with
`wr32(TCIP_D0_R2M_INTSET, TCIP_IPI_VAL)` (`payload_ring.c:505`) and Linux rings
with `Reg(dev, TCIP_D1_M2R_INTSET).write(TCIP_IPI_VAL)` (`little_core.py:1522`).
Under the real encoding, **value `0x1` is line 1**, not line 0.

Meanwhile `tc_ipc.h:343-344` defines
`TCIP_INTEN_RESET = (1<<16)|(1<<1)|TCIP_IPI_VAL` = `0x00010003` and
`TCIP_INTEN_STEADY = (1<<16)|TCIP_IPI_VAL` = `0x00010001`, written at
`payload_ring.c:956-959`. Decoded properly, `0x00010001` enables **line 0**
(bit 16) and the device interrupt (bit 0). **Line 1's enable, bit 17, is never
set by anyone.**

That is the entire bug:

> v5 rings **line 1** on a device whose `INTEN` enables **line 0**. The line's
> 2-bit counter in `INTSTS` still moves — which is why the transport works
> perfectly — but a line that is not in the enable mask contributes nothing to
> the device's interrupt output, so the PLIC input never asserts. Not one bit
> changes anywhere in the pending array, for any trigger type, on either core,
> because there is nothing to change.

Corroborating detail that clinches it: the reported `INTSTS` progression
**`0x08 → 0x0C`** is `0b1000 → 0b1100`. Bits `[3:2]` are **line 1's** counter,
going 2 → 3. Not a free-running counter at all — a 2-bit saturating counter for
line 1, already pinned at its maximum of 3. Under the old "counter" reading that
sequence was inexplicable; under NuttX's it is exact.

The coordinator's fresh datapoint fits too, and is now *supporting* evidence
rather than a contradiction. Writing **0** to `0x9110402C` left `INTSTS`
`0x91104034` at `0x00000000` at 0.3 s and 1 s — because value 0 is line 0, line
0 **is** enabled, and the v5 payload's `ipi_drain_half`
(`payload_ring.c:998-1009`, which scans all 16 lines and acks via `INTCLR`)
consumed it within microseconds. Linux sampling 300 ms later necessarily sees
zero. So the write of 0 was not rejected; it was the *only* doorbell v5 has ever
sent that the hardware could actually have delivered, and the payload ate it
before Linux looked. Nothing here says 0 is invalid; §C's 16-value clear loop
says the opposite. (Cheap confirmation, in E1 below: watch the payload's
`ipc_doorbell_rx` across such a write rather than watching `INTSTS`.)

Ranking of the four candidate hypotheses from the brief:

| # | hypothesis | verdict |
|---|---|---|
| 3 | ding value 0 vs `1<<0`; "line 0 is routed, line 1 is not" | **CORRECT in effect, wrong in mechanism.** It is not per-line PLIC routing — it is the per-line enable mask in `INTEN[31:16]`, which is ours to set. Enabling bit 17 should make line 1 work identically (E2). |
| 2 | `(1<<16)` on the *producer* half gates the device output | **Wrong as stated, right by accident.** `(1<<16)` is line 0's enable, not a "device IRQ" bit. The real device gate, bit 0, *is* genuinely required — but both vendor and NuttX write the full value to **both halves**, and v5 does set bit 0, so v5 is not actually missing it. |
| 1 | v2/v3's all-sources PLIC probe unmasked something v5 leaves masked | **Rejected.** v5 enables 109..112 with threshold 0 in context 0 and gets nothing; there is no source left to unmask. The stray `26..31, 114, 133, 144` claims were pre-existing permanently-pending sources unrelated to the doorbell — `BUILD_K230.md:843` already says so. |
| 4 | leftover CMU/reset state from v3's timer experiments | **Rejected.** No tree ungates or de-resets the mailbox in normal operation (§A.1); reset bit 17 is `#if 0` in RT-Smart and behind `CONFIG_K230_IPI_RESET_UPON_INIT` in NuttX. The counters moving proves the block is live. |

Secondary defect found while decoding, independent of the above: **the PLIC
source is per device.** v5 splits the two directions across *two* devices — dev0
R2M outbound, dev1 M2R inbound (`tc_ipc.h:305,312`) — so the little core's
inbound doorbell on **dev1** raises **110**, not 109. Enabling 109..112 covers
it, but any code or comment that assumes "the doorbell is 109" is wrong for the
v5 map.

Third: `INTSTS` line 1 sitting at `0x0C` means that counter is **saturated**.
`INTERR`'s high/low halves flag over/under-run (`k230_ipi.h:59-60`); once a
line's counter is pinned at 3, further sets are over-runs. Any half whose
counter is stuck at max should be drained, or zeroed via `INTEN` bit 1, before
drawing conclusions from it.

Finally, `spike\README.md:336-337` and amendment 14 (`:1436-1438`, "There is no
per-line enable bit") are hereby **retracted** — that is precisely the bit that
is missing.

### E. v6 experiment plan

Ordered smallest-blast-radius first. E1 alone is expected to fix the bug; E2–E3
are the confirmations that make it a proof rather than a coincidence; E4–E6 are
only worth running if E1 fails.

**E0 — retract the encoding in the source of truth (no hardware).**
Fix `tc_ipc.h` so the line encoding is explicit and cannot be re-confused:
`TCIP_IPI_LINE 0`, `TCIP_IPI_SET_VAL TCIP_IPI_LINE` (the **line number**, value
`0`), and `TCIP_IPI_LINE_MASK (1U << TCIP_IPI_LINE)` used *only* as
`mask << 16`. Redefine
`TCIP_INTEN_RESET = (TCIP_IPI_LINE_MASK << 16) | (1U << 1) | (1U << 0)` and
`TCIP_INTEN_STEADY = (TCIP_IPI_LINE_MASK << 16) | (1U << 0)`. For line 0 these
evaluate to the same `0x00010003` / `0x00010001` we already write — **the bytes
on the bus do not change, only the meaning** — so E0 is a zero-risk refactor
that makes E1 a one-constant change. Bump `ipc_map_rev` to 14 and add
`ipc_ipi_line` + `ipc_inten_mask` to the debug header so the payload publishes
its own decode. Rollback: revert the header.

**E1 — ring line 0 instead of line 1.** *This is the fix.*
Change the value written to `INTSET` from `0x1` to `0x0` on **both** sides
(`payload_ring.c:505`, `little_core.py:1522`), leaving every address and every
`INTEN` value byte-identical.
*Expected if the diagnosis is right:* the outbound ring at `0x91104018` (dev0)
raises PLIC **109** on the Linux core; the inbound ring at `0x9110402C` (dev1)
raises PLIC **110** on the little core; `ipc_db_rx_plic` climbs and
`ipc_plic_ipi_masked` stays 0. `INTSTS` counters now move in bits `[1:0]`, not
`[3:2]` — and, per §D, they will read back 0 from Linux because the payload
drains them, so judge this by `ipc_doorbell_rx` / `ipc_db_rx_plic`, not by
`INTSTS`.
*Expected if wrong:* identical to today (counters in `[1:0]`, no claims) — which
falsifies the enable-mask theory outright and sends us to E4.
*Rollback:* one constant.

**E2 — the control: prove line 1 works once enabled.**
Keep ringing value `1` (line 1) but write `INTEN = (0x0002 << 16) | 1` =
`0x00020001` to both halves of both devices.
*Expected:* line 1 now raises the PLIC exactly as line 0 does in E1, with
`INTSTS` still moving in bits `[3:2]`. That isolates the enable mask as the sole
variable and rules out "line 0 is special in silicon". Belt and braces: a third
run with `INTEN = (0x0003 << 16) | 1` and rings alternating between lines 0 and
1 should produce claims for both.
*Rollback:* revert to E1's values.

**E3 — the negative control: prove bit 0 is the device gate.**
With E1's working configuration, write `INTEN = (1 << 16) | (1 << 1)` — line 0
enabled, device interrupt **disabled** (this is literally NuttX's
`k230_ipi_finish` value, `k230_ipi.c:169`) — then ring.
*Expected:* counters held at zero by bit 1 and no PLIC claim; restoring
`0x00010001` brings claims back immediately. Confirms which bit is the gate and
gives us a documented way to mask the doorbell without touching the PLIC.
*Rollback:* rewrite `0x00010001`.

**E4 — device / PLIC-source pairing sweep** (only if E1 produces claims on an
unexpected id). Ring each of dev0..dev3, line 0, one at a time with all of
109..112 enabled, and record `plic_last_claim_id` per device. Expected mapping
`109 + devn`. Read-only apart from the four `INTSET` writes. This also settles
whether the *direction* half affects the source number — it should not: one
source per device, shared by both halves, which is why NuttX's ISR picks the
`INTSTS` of the half matching its role (`k230_ipi.c:54-57`).

**E5 — publish the full IPI register file in the debug header** (diagnostic, no
behaviour change). Dump all 40 registers, `0x91104000`–`0x9110409F`, as
read-only u32s into a new debug block, sampled before and after a ring. That is
the entire IPI file (§A) — **stop at `0x9110409F`**. Under no circumstances read
`0x911040A0..0x9110429F`: those are the 128 hardlocks and a bare `readl`
*acquires* one (`canaan-hardlock.c:28`), which would deadlock the vendor stack.
The previously planned "scan `0x91104000..FFF` for an undocumented global
enable" is **cancelled** — there is no undocumented space there and the scan is
actively harmful.

**E6 — SYSCTL, last resort only.** No tree writes any `0x9110xxxx` mailbox route
or mask register, so there is no candidate to try. The only defensible SYSCTL
action is the *recovery* reset both vendors ship but disable: read `0x91101020`,
clear bit 17, delay ~100 µs, set bit 17, delay again
(`platform_riscv_rtsmart.c:49-55`, `k230_ipi.c:108-115`). Use it only to unstick
a saturated counter or a wedged device, and only after E1–E3, since it resets
the block under Linux's feet. Reading `0x91101020` to log bit 17 is free and
should go into E5's dump.

Documentation follow-ups once E1 lands: retract amendment 14 in
`spike\README.md:336-337` and `:1436-1438`; correct the "value written to
`INTSET`/`INTCLR` is `(1 << line)`" claim in `tc_ipc.h:272-292`; and drop
`BUILD_K230.md:839-840`'s conclusion that sources 109–112 are "not connected on
this part" — they are connected, we were ringing an unenabled line.

---

## Mailbox: only M2R halves interrupt (2026-08-24, silicon)

Follow-up run by the Linux team with the phase-2 kernel driver on the board.
This resolves E1 and, in the same run, kills the assumption E1 was built on.

1. **E1 (line 0) was correct.** The line fix holds: rung with the plain line
   number `0x0`, the outbound counter path behaves exactly as §D predicted.
   `TCRNG003`'s change was necessary. It was simply not sufficient.
2. **R2M halves NEVER raise a PLIC interrupt.** dev0 `R2M` with line 0 enabled
   in its own `INTEN` and its INTSTS counter provably advancing pended
   **nothing in sources 0..255**, to *either* core. `R2M` halves are poll-only
   counters. **Only `M2R` halves reach the PLIC**, at `source = 109 + devn`, and
   that source is claimed by **whichever core enabled it in its own PLIC
   context** — there is no hardware notion of "the little core's half".
   (The spike's claim of 109 was the little core hearing a write to dev0 `M2R`
   while Linux had 109 disabled: fully consistent with this rule, and *not*
   evidence that `M2R` is directional.)
3. **Proof run:** dev2 `M2R`, line 0, value `0` → **200 INTSETs = 200 IRQs =
   200 acks, 0 spurious**, on PLIC source **111**. Doorbell → userspace wake
   latency: min **50.1 µs**, median **55.4 µs**, p90 **77.0 µs**, max
   **129.6 µs**. A Python harness sits inside every sample, so the transport
   itself is better than these numbers.
4. **`INTEN` must be written by the CONSUMER** — the listening side. A half
   whose own `INTEN` is `0` still *counts* in INTSTS but does not pull the
   device's interrupt output. Their driver writes `INTEN 0x91104050`
   (`0x00010003` then `0x00010001`) for dev2 `M2R` before requesting IRQ 111.
   This retires §B's inference that the producer should mirror `INTEN` onto the
   half it transmits into: the vendor drivers only look symmetric because each
   end consumes one half and produces into the other half *of the same device*.
5. **`INTERR` is per line too** — bit `16+n` is line *n*'s error latch, the same
   geometry as `INTEN`'s enable mask — and still has no write-clear (§ amendment
   15 stands).

Consequences, folded into IPC_SPEC.md as **amendments 18 and 19** and
implemented in `TCRNG004` (map rev 15):

* little → Linux moves from dev0 `R2M` (`INTSET 0x91104018`) to dev2 `M2R`,
  `INTSET` **`0x91104054`**, value `0x0`. Linux acks `0x91104058`, reads INTSTS
  `0x9110405C` / INTERR `0x91104060`, owns `INTEN 0x91104050`, claims PLIC 111.
* Linux → little is **unchanged**: dev1 `M2R`, `INTSET 0x9110402C`, payload acks
  `0x91104030`, owns `INTEN 0x91104028`, claims PLIC 110.
* The payload stops writing `INTEN` on its produce half entirely, and stops
  enabling PLIC source 111 in its own context — enabling it would let it claim
  the doorbell it just sent.
* dev0 `R2M` joins dev0 `M2R` and dev1 `R2M` as a read-only stray probe.

**The post-mortem is two independent faults.** The outbound doorbell was broken
twice: the wrong *line* (fixed in v6, confirmed correct here) and the wrong
*half* (fixed in v7). Neither fix alone could produce an interrupt, which is why
v6 changed the right constant and still saw nothing.

---

## Addendum: mailbox PLIC trigger type is LEVEL (2026-08-24, silicon)

Phase-2 run, Linux side IRQ-attached on PLIC **111** (dev2 `M2R`, the half the little core
rings — amendment 18):

* **72 293 interrupts, 0 spurious, acks == interrupts.** No `IRQ_NONE` at all.
* doorbell → consume latency: min **5 µs**, median **48 µs**, p90 **89 µs**, max **5.06 ms**
  (the max is a scheduling tail, not a mailbox effect).
* `INTERR` reads `0x0` on **both** working halves after a clean boot, which is the amendment-15
  criterion finally being evaluable and finally being met.

**Trigger type: LEVEL** (spec amendment 20). The line is asserted exactly while an enabled
line's counter is non-zero and deasserts when the counter reaches zero. DT nodes pass a raw
`4`; that is correct and should not be "fixed". Configured as **edge** the link still appears
to work but delivers **exactly 2× the interrupts**, each real doorbell followed by a second
that returns `IRQ_NONE` — that alternating pattern is the diagnostic fingerprint, and it is
worth recognising on sight because everything else about the link looks healthy.

The level semantics have a second consequence that cost the little core three revisions.
Because the line follows the counter, **anything that drains the counter retracts a pending
PLIC request.** A consumer that both polls INTSTS and enables the interrupt does not get
"both paths" — the poller wins and the interrupt is never delivered. Measured on the little
core with `TCRNG004` (v7): `ipc_doorbell_rx` tracked Linux's ~11 rings/s exactly, strays 0,
`INTEN` `0x00010001` at `0x91104028`, source 110 enabled in context 0 — and
`plic_claim_count` **0** for the entire run. The v7 main loop drained INTSTS with `mie.MEIE`
masked at the top of every iteration, i.e. at least once per millisecond. `TCRNG005` (v8)
gives the counter one owner (the ISR) and arms the poll only after 250 ms of ISR silence.

See also amendment 21: the "unproductive claim" guard must **exempt the source the core
owns**, because under a level trigger a dry claim on it is a race and not a stuck level, and
masking it clears the PLIC enable bit permanently and silently.

## Addendum: the PLIC priority-register hypothesis, and what v2/v3 actually claimed (2026-08-24, code archaeology)

After the `TCRNG005` (v8) run — Linux side excellent, little core still at
`ipc_plic_src_count[110] = 0`, `ipc_db_rx_isr = 0`, 9879 doorbells all taken by
the fallback poll — the consuming team proposed a new prime hypothesis for the
dead external trap:

> A PLIC source is delivered only when its **`PRIORITY`** register
> (`PLIC_BASE + 4×src`, base `0xF00000000` per CSR `0xfc1`) is **strictly
> greater** than the context's `THRESHOLD`. Priority defaults to 0, and 0 is
> "never deliver". Linux's driver sets priority for the sources it owns — which
> is why source 111 works for Linux. If the little-core payload never writes a
> priority for 110, 110 can never assert, no matter how correct everything else
> is.

**The mechanism is exactly right and is worth recording as a standing fact about
this PLIC.** Priority 0 is a permanent disable, the comparison against the
threshold is strictly-greater and not greater-or-equal, and both registers are
per-context/per-source words with no read-modify-write required.

**The hypothesis does not, however, describe the payload that ran.**
`plic_init()` in `payload_ring.c` has written `PLIC_PRIO(s) = 1` for each of
109/110/112 and `PLIC_THRESH(0) = 0` since `TCRNG001` (v4). A register-level
disassembly audit of the shipped v8 binary confirms it at the instruction level:
there is a store to `0xF000001B8` (= `PLIC_BASE + 4×110`) and a store to
`0xF00200000` (context-0 threshold). So the priority link was never the missing
one, and eliminating it is the useful part of the result.

### What let v2/v3 claim, then?

The v3 spike's probe is still in `spike.c`:

```c
static void plic_enable_all(uint32_t ctx)
{
        for (s = 1; s <= 208; s++)  wr32(PLIC_PRIO(s), 1);       /* every source */
        for (s = 0; s < 7; s++)     wr32(PLIC_ENABLE(ctx) + 4*s, 0xffffffff);
        wr32(PLIC_THRESH(ctx), 0);                               /* threshold 0 */
}
```

So the answer to the archaeology question is **yes on both counts** — the probe
set priorities to 1 *and* zeroed the context-0 threshold. But the sources it
claimed were **133 and 144**, which belong to *Linux's* peripherals. It never
claimed 109 or 110, not even with every source enabled at priority 1 against a
zero threshold, which is the most permissive configuration the PLIC can be put
in.

Two conclusions, and the second one is the important one:

1. **Context 0 is genuinely routed to the little core's machine-external line.**
   The hart can take `mcause = 11` and can claim from `0xF00200004`. That part
   of the plumbing has been proven since run 3 and needs no further testing.
2. **Source 110 has never asserted, in any revision.** The recollection that
   "the mailbox interrupt worked in v2/v3 and later broke" is a misreading of the
   probe's output: the probe claimed *something*, and that something was always
   somebody else's device. There is no regression to bisect.

Since the pending array is **global** (one bit per source, `PLIC_BASE + 0x1000 +
4×(src/32)`) while the enable arrays are **per context**, an all-sources probe on
one context will happily observe and claim interrupts raised for another core's
devices. That is what happened, and it is a trap worth flagging for anyone who
runs a similar probe: *a claim proves the context is wired to your hart; it says
nothing about the source you care about.*

### The discriminating measurement, and why it is a pending-word read

Given that the priority, enable, threshold, `mie.MEIE`, `mstatus.MIE` and the
`CLAIM`/`COMPLETE` discipline all read as correct on inspection, the remaining
question is binary: **does the mailbox device drive its PLIC input at all?**
`TCRNG006` (v9) answers it by reading the global pending word for source 110 at
the exact moment dev1 M2R `INTSTS` is nonzero — i.e. when a doorbell is provably
sitting in the mailbox and waiting.

Both reads are non-destructive: `INTSTS` does not clear on read, and the pending
array has no write path at all. This matters more than usual here, because the
line is **LEVEL** (see the previous addendum) and *any* access that drains the
counter retracts the pending request — which is precisely the fault that cost v7
its interrupt path. A pending-word read is the only probe of this chain that
cannot destroy the evidence it is looking for.

* **pending bit set, no `mcause = 11` trap** → the gateway asserts and the PLIC
  latches the request; the fault is in the PLIC context → hart routing or in a
  mask, and it stays a programmable problem.
* **pending bit clear while `INTSTS != 0`** → the mailbox is *counting*
  doorbells but not *driving* its interrupt output. The break is the `INTEN`
  gate or the device's interrupt output, upstream of the PLIC entirely, and the
  whole PLIC line of enquiry can be closed. Given that `INTEN` is
  `0x00010001` — line 0 enabled, device enabled — a clear pending bit would then
  point at something outside the register interface: a clock or reset domain for
  the M2R half, or an SoC-level interrupt-routing mux that the vendor firmware
  configures for the halves *it* uses.

Either outcome is progress, which is the point: this is the first measurement in
the sequence whose two possible answers send the investigation in two different
and both-actionable directions.

---

## Addendum (2026-08-24): the mailbox → PLIC link is EXONERATED

Recorded here as fact, not hypothesis. Three measurements from the Linux side,
taken against the running `TCRNG006` payload with **our** register programming
left untouched, close the question that sections above kept reopening.

| # | experiment | result |
|---|---|---|
| **F1** | A Linux driver was attached to **hwirq 110** — the little core's own inbound source (`dev1 M2R`), with our `INTEN = 0x00010001` at `0x91104028` left exactly as the payload wrote it. | It took an interrupt **instantly**, off a pending bit that had been **latched** the whole time. Five subsequent rings gave **6 irqs / 5 acks**, clean. |
| **F2** | `dev3 M2R` programmed with `INTEN = 0x00010001`. | Asserts **PLIC source 112**. The `109 + devn` rule (amendment 18) holds for a second device, with our `INTEN` value. |
| **F3** | Read the physical word the payload samples, **`0xF0000100C`**, from Linux. | **`0x00044000`** — bit 14, i.e. **source 110, SET** — at a moment when the payload's own golden probe was reporting bit = 0 across 4401 samples of the same address. |

**Conclusion.** The mailbox *does* drive the PLIC at `109 + devn` with the
`INTEN` value the payload writes, our inbound source *is* 110, and the pending
request *was* being raised and latched throughout the runs that reported
"`plic_claim_count == 0`". Every hypothesis in this document that placed the
break at `INTEN`, at the device interrupt output, at the `109 + devn` mapping,
or at the priority register is **retired**.

The fault was on our side of the line, in `payload_ring.c`'s main loop: it held
`mie.MEIE` clear for **28 903 µs** per iteration (the 1 Hz serial log lived
inside a blanket mask), and the armed fallback poll drained the LEVEL source
inside that window, retracting the request before the hart could be interrupted.
The payload measured this itself — `meie_off_us_max = 28908` — and the analysis
read past it. See README §10.14.

Two methodological notes worth keeping:

* **F3 is also a lesson about instrumentation.** The payload's probe had the
  right address and the right bit; it was gated on `dev1 M2R INTSTS != 0`, which
  structurally discards the *latched-pending / counter-already-drained* state —
  the only state a self-draining poller is ever in, and the exact state F3
  captured. A probe that drains before it reads a LEVEL source always reads 0.
  `TCRNG007` samples unconditionally and OR-accumulates.
* **The other side's counter-experiment was decisive and ours was not.** F1
  works precisely because it removes our hart from the equation. When a link is
  contested, the cheapest next experiment is the one that takes the suspect out
  of the loop entirely.


## Addendum (2026-08-24): the same PLIC word reads differently from the two cores

**Open question.** *Does the little core's PLIC window contain PLIC source 110
at all — and if it does not, is that because the window is a per-hart alias, or
because this hart has its own PLIC instance with its own source numbering?*

The `TCRNG007` (payload v10) run closed the last software explanation and left
exactly this. Three facts from that run motivate it, and nothing in them is an
inference:

1. **The little core's sticky OR of the sources-96..127 pending word is
   `0x82040000`.** Bits 18, 25 and 31 — sources **114, 121, 127** — pended at
   some point during the run. Bit 14, **source 110**, never did, across 3990
   gated samples with the fallback poll running. So the read is live, the
   address arithmetic is right, and the word is not stuck at zero: this hart
   simply never sees 110 pend.
2. **Linux, on `hwirq 110`, catches the same doorbells instantly.** With our
   `dev1 M2R INTEN = 0x00010001` untouched, they attached a driver and took an
   interrupt off the latched pending bit immediately, then 11 rings for 11
   interrupts. The mailbox asserts and the gateway latches. `109 + devn` holds.
3. **Both cores name the same physical word, `0xF0000100C`, and read different
   contents out of it.** The little core also reports
   `plic_ext_trap_count == 0` with `meie_off_us_max == 45 µs` — the 29 ms
   blanket mask of v9 is gone, so "the loop drained the level before the hart
   could be interrupted" is no longer available as an explanation.

Two hypotheses survive:

* **A — per-hart alias.** CSR `0xfc1` (`0xF00000000` on the little core) hands
  each hart an alias of one PLIC instance in which only the sources whose
  gateways route to *that* hart are visible. 110 routes to the big core.
* **B — a second PLIC instance with its own source numbering.** 114 / 121 / 127
  are little-core peripherals, and the mailbox `M2R` devices sit at different
  indices here. The old "claim 109 on the little core" observation remains
  consistent if dev0 `M2R` is 109 on both numberings. Under B the doorbell is
  pending *right now* under a source number nobody has watched.

A third answer has to be nameable, because it decides the architecture rather
than the code: **C — the dev1 `M2R` line is not routed to this hart at all**, on
either numbering, and the poll is not a fallback but the transport.

`TCRNG008` (payload v11, `spike/README.md` §10.15) is the diagnostic build that
separates them: a dual-base read of the pending word (CSR-derived vs literal,
with a mismatch counter), a sticky capture of **all 256 sources** with an
unconditional 1 Hz ambient baseline to subtract, and a one-shot 500 ms window
with every source enabled at priority 1 and the poll drain suspended, recording
every claimed id. If the mailbox is claimable on this hart's PLIC under any
number, that window names it.


---

## RESOLVED (2026-08-24): the little core cannot receive a mailbox interrupt — answer C

**This closes the mailbox→PLIC question opened at "Mailbox→PLIC link
(2026-08-24 research)" and carried through five addenda.** Of the three
hypotheses named at the end of the previous addendum, the answer is **C**, with
**A** as the mechanism and **B** eliminated outright:

> **`M2R` interrupt outputs route to the big-core PLIC plane only. `R2M` halves
> route nowhere. The dev1 `M2R` line is not routed to this hart under any
> numbering, and the poll is not a fallback — it is the transport.**

### The run that settled it

`TCRNG008` (payload v11), K230 CanMV, 2026-08-24. All three instruments fired
and all three said the same thing.

| instrument | result | what it kills |
|---|---|---|
| (1) dual-base read: pending word via CSR `0xfc1` vs the literal `0x0F00000000`, sample for sample | `plic_dual_mismatch = 0` | **hypothesis B.** One PLIC, one numbering. There is no second instance to look in, and no alternate base at which the doorbell is pending under a different source number |
| (2) sticky capture of all 8 pending words, pre-drain, plus a 1 Hz ambient baseline | bit 14 of word 3 (source 110) **never set**, in **5096** samples. The v10 finding stands: 114 / 121 / 127 pend, 110 does not | the "we were looking at the wrong moment" explanation. The capture is unconditional and taken before any `INTCLR` of the pass |
| (3) one-shot 500 ms claim window: **all 255** sources enabled in context 0, **220** priorities raised 0→1, threshold 0, inbound drain suspended so nothing could retract a level | `plic_win_claims = 0`, `plic_win_traps = 0`, `plic_ext_trap_count = 0`, `plic_win_en_restore_ok = 1` | **everything else.** If the mailbox were claimable from this hart under *any* source number, with the level held and every gate open, this window named it. It named nothing |

Against that, the same doorbells, at the same moment, on the other core: Linux
reads the **same physical word** `0x0F0000100C` as `0x00044000` and takes real
interrupts on hwirq **110, 111 and 112**. The gateways latch. They latch
somewhere this hart cannot see or claim.

### Why this took eight revisions, and why none of them were wasted

Each revision removed exactly one software explanation, and each removal was
necessary before the hardware conclusion could be trusted:

| revision | removed the explanation |
|---|---|
| v5–v7 | wrong device, wrong half, wrong line, wrong `INTSET` value (amendments 13–19) |
| v8 (`TCRNG005`) | "the poll drains the LEVEL out from under the claim" — the ISR became the counter's sole owner, the poll a gated fallback |
| v9 (`TCRNG006`) | "some link in the chain is unprogrammed" — priority, threshold, enable word and pending word all put on the record, per second |
| v10 (`TCRNG007`) | "the loop is deaf when it matters" — `meie_off_us_max` cut from **28 908 µs** to **45 µs**, the golden probe made unconditional |
| v11 (`TCRNG008`) | "we are watching the wrong PLIC / the wrong source number / the wrong instant" — all three, at once |

By v11 there was no software explanation left to remove. That is what makes the
hardware conclusion an inference rather than a shrug.

### The synthesis

The K230 PLIC presents a per-hart view (hypothesis A is the *mechanism*): each
hart sees, and can claim, only the sources whose gateways are wired to its own
plane. The mailbox `M2R` outputs are wired to the big-core plane. The little
core's plane carries its own peripherals — which is precisely why 114, 121 and
127 pend there and 110 never does. Nothing about this is programmable from the
little core: it is routing, not configuration.

This is consistent with every earlier observation once they are re-read:

* Spike v3's celebrated "PLIC source 109" was the little core hearing its own
  dev0 `M2R` write — a self-interrupt, and the one case where the *little core
  itself* was the asserting agent. It is not a counter-example.
* Amendment 18's "no `R2M` half pended anything in 0..255 for either core" is
  the same fact from the other side.
* The vendor's own RT-Smart firmware polls its mailbox. Nobody ever shipped a
  little-core mailbox ISR on this part, and now we know why.

### Consequences, and they are architectural rather than cosmetic

1. **Little-core inbound is poll-as-transport, by design.** `TCRNG009` (v12)
   drains dev1 `M2R` INTSTS unconditionally every ~1 ms tick: worst case
   ≤ ~1.5 ms, mean ~0.5 ms. `IPC_SPEC.md` **amendment 22** states it.
2. **Linux inbound is unaffected** — still a real IRQ on PLIC 111, ~50 µs
   (72 293 interrupts, 0 spurious, median 48 µs). The asymmetry is permanent
   and it is in the direction that matters least: bulk telemetry flows
   little→Linux and is the side that keeps its interrupt.
3. **A ~1.5 ms inbound floor is now a fixed design constraint.** Anything on the
   little core needing sub-millisecond reaction to an external event must take
   that event from its own peripheral on its own plane, not through the mailbox.
   The bus-emulation design already assumed this (its loop closes entirely on
   the little core; only configuration arrives over TC-IPC), so nothing planned
   has to move — but the constraint should be stated before something new is
   planned against the wrong number.
4. **v12 programs no PLIC register at all.** Its disassembly contains no address
   in `0x0F0000xxx` or `0x0F0200xxx` — v11 resolved to 28 such addresses, v12 to
   zero. This is worth keeping as a regression bar: a PLIC address reappearing
   in a little-core build means someone is re-litigating a settled question.

### What would reopen this

Only new silicon or vendor documentation of the interrupt routing. Specifically:
a K230 revision whose `M2R` gateways are wired to both planes, or a documented
per-hart context mapping showing a context number for the little core that this
work never tried. Note that instrument (3) swept **all 255 sources in context
0** — so a reopening would have to come from a *different context*, not a
different source. Absent that, this question is closed, and the poll is the
answer.
