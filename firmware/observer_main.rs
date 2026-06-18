#![no_std]
#![no_main]

//! TensorCollapse Observer / Self-Test firmware (Consilium R4).
//!
//! WEEK-1 MVP: single-board self-loopback. Drive OUT_PIN at a known period/duty
//! with a NON-BLOCKING scheduler while simultaneously sampling IN_PIN (jumper
//! OUT_PIN -> IN_PIN). The chip measures the square wave it is generating and
//! prints expected-vs-measured. If a board can measure its own 500 ms / 50%
//! square to <0.1%, the entire closed-loop-verification premise is validated —
//! before any second board is wired.
//!
//! TWO-BOARD OBSERVER: delete the DRIVE block; IN_PIN reads the actor board's
//! output. Everything else (edge detection, measurement, UART report) is
//! identical, so this file doubles as the observer firmware.
//!
//! HOW TO BUILD: this is a drop-in `src/main.rs` for the esp32c5-seed-testbed
//! crate (same toolchain compile_backend.py already uses). Copy over src/main.rs
//! and `cargo build --release`, then flash with esptool at 0x10000.
//!
//! VERIFICATION STATUS: the init / Delay / Output / println / esp_app_desc
//! patterns are the ones compile_backend.py already compiles cleanly on
//! esp-hal 1.1.1. The Input / InputConfig / Pull and esp_hal::time::Instant
//! APIs are written to the esp-hal 1.x surface but were NOT compile-checked
//! here (no hardware in this session). If an API name differs in your exact
//! esp-hal patch, adjust the call — the MEASUREMENT LOGIC is API-independent.

use esp_backtrace as _;
use esp_hal::gpio::{Input, InputConfig, Level, Output, OutputConfig, Pull};
use esp_hal::time::Instant;
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

// --- Wiring config -------------------------------------------------------
// Jumper OUT_PIN -> IN_PIN for the self-test. For the two-board observer,
// IN_PIN goes to the actor board's driven pin and the DRIVE block is removed.
const TARGET_PERIOD_MS: u64 = 500;
const TARGET_DUTY_PCT: u64 = 50;
const REPORT_EVERY_CYCLES: u32 = 4; // average over N cycles before reporting

#[esp_hal::main]
fn main() -> ! {
    let peripherals = esp_hal::init(esp_hal::Config::default());

    // DRIVE: GPIO4 generates the test square wave (self-test only).
    let mut out_pin = Output::new(peripherals.GPIO4, Level::Low, OutputConfig::default());
    // OBSERVE: GPIO5 samples the waveform (jumper GPIO4 -> GPIO5).
    let in_pin = Input::new(peripherals.GPIO5, InputConfig::default().with_pull(Pull::Down));

    let high_ms = TARGET_PERIOD_MS * TARGET_DUTY_PCT / 100;
    let low_ms = TARGET_PERIOD_MS - high_ms;

    println!(">>> TENSOR COLLAPSE OBSERVER / SELF-TEST <<<");
    println!(
        "TC_EXPECT {{\"period_ms\":{},\"duty_pct\":{}}}",
        TARGET_PERIOD_MS, TARGET_DUTY_PCT
    );

    // Non-blocking drive state.
    let mut out_high = false;
    let mut next_toggle = Instant::now();

    // Measurement state.
    let mut prev_level = in_pin.is_high();
    let mut last_rising: Option<Instant> = None;
    let mut high_start: Option<Instant> = None;
    let mut acc_period_us: u64 = 0;
    let mut acc_high_us: u64 = 0;
    let mut cycles: u32 = 0;

    loop {
        let now = Instant::now();

        // --- DRIVE (remove this block for the two-board observer) ---------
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

        // --- OBSERVE: edge detection on IN_PIN ---------------------------
        let level = in_pin.is_high();
        if level != prev_level {
            if level {
                // rising edge: complete a period
                if let Some(prev_rise) = last_rising {
                    acc_period_us += (now - prev_rise).as_micros();
                    if let Some(hs) = high_start {
                        // high_start was set on the *previous* rising; high time
                        // ended at the falling edge captured below — but we read
                        // it via the duty accumulator on the falling edge.
                        let _ = hs;
                    }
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
                // falling edge: accumulate the high duration of this cycle
                if let Some(hs) = high_start {
                    acc_high_us += (now - hs).as_micros();
                }
            }
            prev_level = level;
        }
    }
}
