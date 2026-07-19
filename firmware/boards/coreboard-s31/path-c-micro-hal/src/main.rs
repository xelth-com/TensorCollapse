#![no_std]
#![no_main]

//! ESP32-S31 bring-up — PATH C: micro-HAL (raw registers, zero dependencies).
//!
//! Same schema and protocol as paths A/B: GPIO2 drives 500 ms / 50%, GPIO3
//! measures it через джампер, TC_EXPECT once + TCOBS every 4 cycles on UART0.
//!
//! The whole "HAL" is the register table below, extracted from ESP-IDF master
//! `components/soc/esp32s31/register/soc/{reg_base,gpio_reg,uart_reg}.h`
//! (2026-07-19) — the de-facto TRM. Timing uses the RISC-V `rdcycle` CSR:
//! pure ISA, no peripheral timer needed.
//!
//! KNOWN ASSUMPTIONS (each self-exposes in TCOBS if wrong):
//!  * CPU_HZ = 40 MHz (ROM default = XTAL, clocks not reconfigured). If the
//!    measured period comes out K× off 500 ms, true clock = 40 MHz × K —
//!    recalibrate the constant and re-run.
//!  * IO_MUX resets to the plain-GPIO function on GPIO2/3 (true on every
//!    modern ESP32 family member for these pins).
//!  * RAM window 0x2F010000+256K is free of ROM data (see link.x).
//!
//! Build & run (no esp-hal, no ESP-IDF, no bootloader, no flash):
//!   cargo build --release
//!   esptool --chip esp32s31 elf2image --version 3 -o bringup.bin \
//!       target/riscv32imac-unknown-none-elf/release/s31-micro-hal-bringup
//!   python scripts/bring_up_coreboard.py --port COMx --ram --bin bringup.bin --label micro-hal

use core::arch::{asm, global_asm};
use core::fmt::Write;
use core::ptr::{read_volatile, write_volatile};

// --- Register table (ESP-IDF master, esp32s31) ---------------------------
const DR_REG_GPIO_BASE: u32 = 0x2058_3000;
const GPIO_OUT_W1TS_REG: u32 = DR_REG_GPIO_BASE + 0x8; // pins 0-31
const GPIO_OUT_W1TC_REG: u32 = DR_REG_GPIO_BASE + 0xC;
const GPIO_ENABLE_W1TS_REG: u32 = DR_REG_GPIO_BASE + 0x38;
const GPIO_IN_REG: u32 = DR_REG_GPIO_BASE + 0x64;

const DR_REG_UART0_BASE: u32 = 0x2038_A000;
const UART_FIFO_REG: u32 = DR_REG_UART0_BASE + 0x0;
const UART_STATUS_REG: u32 = DR_REG_UART0_BASE + 0x1C;
const UART_TXFIFO_CNT_S: u32 = 16; // bits [23:16]
const UART_TXFIFO_CNT_V: u32 = 0xFF;

// --- Wiring / schema ------------------------------------------------------
const OUT_PIN: u32 = 2; // J2 header, jumper ->
const IN_PIN: u32 = 3;
const TARGET_PERIOD_MS: u64 = 500;
const TARGET_DUTY_PCT: u64 = 50;
const REPORT_EVERY_CYCLES: u32 = 4;

/// ROM-default CPU clock guess; see ASSUMPTIONS above.
const CPU_HZ: u64 = 40_000_000;

global_asm!(
    r#"
    .section .init, "ax"
    .global _start
_start:
    la sp, _stack_top
    call rust_main
1:  j 1b
"#
);

#[inline(always)]
fn regw(addr: u32, val: u32) {
    unsafe { write_volatile(addr as *mut u32, val) }
}

#[inline(always)]
fn regr(addr: u32) -> u32 {
    unsafe { read_volatile(addr as *const u32) }
}

/// 64-bit cycle counter from the rdcycle/rdcycleh CSR pair (standard
/// overflow-safe read sequence).
fn cycles64() -> u64 {
    loop {
        let hi1: u32;
        let lo: u32;
        let hi2: u32;
        unsafe {
            asm!("rdcycleh {0}", out(reg) hi1);
            asm!("rdcycle {0}", out(reg) lo);
            asm!("rdcycleh {0}", out(reg) hi2);
        }
        if hi1 == hi2 {
            return ((hi1 as u64) << 32) | lo as u64;
        }
    }
}

fn micros() -> u64 {
    cycles64() / (CPU_HZ / 1_000_000)
}

struct Uart0;

impl Write for Uart0 {
    fn write_str(&mut self, s: &str) -> core::fmt::Result {
        for b in s.bytes() {
            while (regr(UART_STATUS_REG) >> UART_TXFIFO_CNT_S) & UART_TXFIFO_CNT_V > 100 {}
            regw(UART_FIFO_REG, b as u32);
        }
        Ok(())
    }
}

#[no_mangle]
extern "C" fn rust_main() -> ! {
    // Zero .bss (load_ram loads PT_LOAD segments only).
    unsafe {
        extern "C" {
            static mut _sbss: u32;
            static mut _ebss: u32;
        }
        let mut p = core::ptr::addr_of_mut!(_sbss);
        let e = core::ptr::addr_of_mut!(_ebss);
        while p < e {
            write_volatile(p, 0);
            p = p.add(1);
        }
    }

    let mut uart = Uart0;

    regw(GPIO_ENABLE_W1TS_REG, 1 << OUT_PIN);
    regw(GPIO_OUT_W1TC_REG, 1 << OUT_PIN);

    let _ = writeln!(uart, ">>> TENSOR COLLAPSE S31 COREBOARD BRING-UP (PATH C: MICRO-HAL) <<<");
    let _ = writeln!(
        uart,
        "TC_EXPECT {{\"period_ms\":{},\"duty_pct\":{}}}",
        TARGET_PERIOD_MS, TARGET_DUTY_PCT
    );

    let high_us = TARGET_PERIOD_MS * 1000 * TARGET_DUTY_PCT / 100;
    let low_us = TARGET_PERIOD_MS * 1000 - high_us;

    let mut out_high = false;
    let mut next_toggle = micros();

    let mut prev_level = regr(GPIO_IN_REG) & (1 << IN_PIN) != 0;
    let mut last_rising: Option<u64> = None;
    let mut high_start: Option<u64> = None;
    let mut acc_period_us: u64 = 0;
    let mut acc_high_us: u64 = 0;
    let mut cycles: u32 = 0;

    loop {
        let now = micros();

        if now >= next_toggle {
            if out_high {
                regw(GPIO_OUT_W1TC_REG, 1 << OUT_PIN);
                out_high = false;
                next_toggle = now + low_us;
            } else {
                regw(GPIO_OUT_W1TS_REG, 1 << OUT_PIN);
                out_high = true;
                next_toggle = now + high_us;
            }
        }

        let level = regr(GPIO_IN_REG) & (1 << IN_PIN) != 0;
        if level != prev_level {
            if level {
                if let Some(prev_rise) = last_rising {
                    acc_period_us += now - prev_rise;
                    cycles += 1;
                }
                last_rising = Some(now);
                high_start = Some(now);

                if cycles >= REPORT_EVERY_CYCLES {
                    let period_us = acc_period_us / cycles as u64;
                    let hus = acc_high_us / cycles as u64;
                    let duty_pct = if period_us > 0 { hus * 100 / period_us } else { 0 };
                    let _ = writeln!(
                        uart,
                        "TCOBS {{\"period_ms\":{},\"period_us\":{},\"duty_pct\":{},\"cycles\":{}}}",
                        period_us / 1000,
                        period_us,
                        duty_pct,
                        cycles
                    );
                    acc_period_us = 0;
                    acc_high_us = 0;
                    cycles = 0;
                }
            } else if let Some(hs) = high_start {
                acc_high_us += now - hs;
            }
            prev_level = level;
        }
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {}
}
