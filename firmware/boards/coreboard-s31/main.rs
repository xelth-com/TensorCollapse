#![no_std]
#![no_main]

//! ESP32-S31-Function-CoreBoard-1 bring-up firmware (self-loopback).
//!
//! Same protocol as firmware/observer_main.rs: drive OUT_PIN with a known
//! square wave, measure it on IN_PIN through a physical jumper, print
//! TC_EXPECT once and TCOBS lines forever. Host verdict:
//!   python scripts/bring_up_coreboard.py --port COMx   -> COREBOARD_BRINGUP_OK
//!
//! WIRING (J2 header): jumper GPIO2 -> GPIO3. Both are exposed on J2 and free —
//! Ethernet PHY (RGMII), audio codec (I2C/I2S), and USB1.1 (IO33/34) all live
//! on other pins (schematic p.1-3, docs/hw/esp32-s31/). BOOT is GPIO61 here,
//! NOT GPIO0; RGB LED on GPIO60.
//!
//! BUILD STATUS (2026-07-19): esp-hal has NO esp32s31 target yet (chip shipped
//! 2026-05, ESP-IDF support is master/v6.1-beta only). This file is written
//! against the same esp-hal 1.x API as observer_main.rs so it becomes a drop-in
//! `src/main.rs` the day the target lands. Until then the bring-up script's
//! --probe stage (esptool chip detection) is the toolchain test, and an
//! ESP-IDF blink is the flash-path fallback.

use esp_backtrace as _;
use esp_hal::gpio::{Input, InputConfig, Level, Output, OutputConfig, Pull};
use esp_hal::time::Instant;
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

// --- Wiring config -------------------------------------------------------
// Jumper GPIO2 (OUT) -> GPIO3 (IN) on the J2 header.
const TARGET_PERIOD_MS: u64 = 500;
const TARGET_DUTY_PCT: u64 = 50;
const REPORT_EVERY_CYCLES: u32 = 4;

#[esp_hal::main]
fn main() -> ! {
    let peripherals = esp_hal::init(esp_hal::Config::default());

    let mut out_pin = Output::new(peripherals.GPIO2, Level::Low, OutputConfig::default());
    let in_pin = Input::new(peripherals.GPIO3, InputConfig::default().with_pull(Pull::Down));

    let high_ms = TARGET_PERIOD_MS * TARGET_DUTY_PCT / 100;
    let low_ms = TARGET_PERIOD_MS - high_ms;

    println!(">>> TENSOR COLLAPSE S31 COREBOARD BRING-UP <<<");
    println!(
        "TC_EXPECT {{\"period_ms\":{},\"duty_pct\":{}}}",
        TARGET_PERIOD_MS, TARGET_DUTY_PCT
    );

    let mut out_high = false;
    let mut next_toggle = Instant::now();

    let mut prev_level = in_pin.is_high();
    let mut last_rising: Option<Instant> = None;
    let mut high_start: Option<Instant> = None;
    let mut acc_period_us: u64 = 0;
    let mut acc_high_us: u64 = 0;
    let mut cycles: u32 = 0;

    loop {
        let now = Instant::now();

        if now >= next_toggle {
            if out_high {
                out_pin.set_low();
                out_high = false;
                next_toggle = now + esp_hal::time::Duration::from_millis(low_ms);
            } else {
                out_pin.set_high();
                out_high = true;
                next_toggle = now + esp_hal::time::Duration::from_millis(high_ms);
            }
        }

        let level = in_pin.is_high();
        if level != prev_level {
            if level {
                if let Some(prev_rise) = last_rising {
                    acc_period_us += (now - prev_rise).as_micros();
                    cycles += 1;
                }
                last_rising = Some(now);
                high_start = Some(now);

                if cycles >= REPORT_EVERY_CYCLES {
                    let period_us = acc_period_us / cycles as u64;
                    let high_us = acc_high_us / cycles as u64;
                    let duty_pct = if period_us > 0 { high_us * 100 / period_us } else { 0 };
                    println!(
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
            } else {
                if let Some(hs) = high_start {
                    acc_high_us += (now - hs).as_micros();
                }
            }
            prev_level = level;
        }
    }
}
