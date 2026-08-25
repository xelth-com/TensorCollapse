#![no_std]
#![no_main]

//! TensorCollapse OBSERVER firmware — board 2 of the two-board loop.
//!
//! Role: watch the DUT's driven pin through a jumper, timestamp edges, and
//! report the measured period/duty over serial as `TCOBS` JSON lines. The host
//! (`scripts/run_observer_loop.py`) compares those measurements against the
//! TC_BEHAVIOR schema the DUT was told to run — that comparison IS the reward,
//! with no human in the loop.
//!
//! This is the observe-only sibling of `selftest_main.rs` (the single-board
//! loopback that proved the measurement premise). The DRIVE block is gone:
//! nothing on this board touches an output pin, so it can never be confused
//! with the signal it is measuring.
//!
//! WIRING (see README.md):
//!   DUT GPIO4  ->  OBSERVER GPIO5
//!   DUT GND    ->  OBSERVER GND      (mandatory — no common ground, no edges)
//!
//! Neither GPIO4 nor GPIO5 is an ESP32-C5 strapping pin (those are GPIO2/MTMS,
//! GPIO3/MTDI, GPIO7, GPIO25..28) nor a USB/UART0 pin (GPIO11/12 = UART0
//! TX/RX, GPIO13/14 = USB D-/D+), so the DUT may drive the line at any time,
//! including while the observer is resetting.
//!
//! BUILD: `python scripts/observer_fw.py --variant observer`
//!        (drop-in `src/main.rs` for the esp32c5-seed-testbed crate).

use esp_backtrace as _;
use esp_hal::gpio::{Input, InputConfig, Pull};
use esp_hal::time::{Duration, Instant};
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

/// Pin this board samples. Jumper it to the DUT's driven pin.
const IN_PIN_NAME: &str = "GPIO5";
/// Cycles averaged into one TCOBS line. 1 = report every period, which lets
/// the host compute an honest per-cycle sigma instead of a sigma of means.
const REPORT_EVERY_CYCLES: u32 = 1;
/// Emit a liveness line if no edge is seen for this long, so the host can tell
/// "observer dead" from "observer fine, nothing on the wire" (i.e. no jumper).
const IDLE_REPORT_MS: u64 = 2000;

#[esp_hal::main]
fn main() -> ! {
    let peripherals = esp_hal::init(esp_hal::Config::default());

    // Pull-down so an unwired input reads a stable low rather than picking up
    // noise and inventing edges.
    let in_pin = Input::new(peripherals.GPIO5, InputConfig::default().with_pull(Pull::Down));

    println!(">>> TENSOR COLLAPSE OBSERVER (2-BOARD) <<<");
    println!("TC_ROLE {{\"role\":\"observer\",\"in_pin\":\"{}\"}}", IN_PIN_NAME);

    let mut prev_level = in_pin.is_high();
    let mut last_rising: Option<Instant> = None;
    let mut high_start: Option<Instant> = None;
    let mut acc_period_us: u64 = 0;
    let mut acc_high_us: u64 = 0;
    let mut cycles: u32 = 0;
    let mut last_edge = Instant::now();

    loop {
        let now = Instant::now();
        let level = in_pin.is_high();

        if level != prev_level {
            last_edge = now;
            if level {
                // Rising edge closes a period (rise -> rise).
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
                        "TCOBS {{\"period_ms\":{},\"period_us\":{},\"high_us\":{},\"duty_pct\":{},\"cycles\":{}}}",
                        period_us / 1000,
                        period_us,
                        high_us,
                        duty_pct,
                        cycles
                    );
                    acc_period_us = 0;
                    acc_high_us = 0;
                    cycles = 0;
                }
            } else if let Some(hs) = high_start {
                // Falling edge closes the high phase of the cycle that the
                // NEXT rising edge will count, so high and period stay paired.
                acc_high_us += (now - hs).as_micros();
            }
            prev_level = level;
        } else if now - last_edge >= Duration::from_millis(IDLE_REPORT_MS) {
            // Alive, but the wire is quiet. Repeats every IDLE_REPORT_MS so a
            // host that attaches late still sees it.
            println!(
                "TCOBS_IDLE {{\"in_pin\":\"{}\",\"level\":{},\"quiet_ms\":{}}}",
                IN_PIN_NAME,
                if level { 1 } else { 0 },
                IDLE_REPORT_MS
            );
            last_edge = now;
        }
    }
}
