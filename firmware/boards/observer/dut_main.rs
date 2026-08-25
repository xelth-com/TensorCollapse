#![no_std]
#![no_main]

//! TensorCollapse DUT firmware — board 1 of the two-board loop.
//!
//! Role: materialize a `TC_BEHAVIOR` schema as a real square wave on a real
//! pin, so that board 2 (the observer) can measure it. This is the "actor"
//! half of the closed loop that replaces the human y/N with a measurement.
//!
//! Unlike `compile_backend.py`'s generated blink, this firmware is
//! RECONFIGURABLE AT RUNTIME. The host sends a line
//!
//!     TC_SET {"period_ms":300,"duty_pct":25}\n
//!
//! over the USB-Serial-JTAG console and the wave changes on the next edge —
//! no rebuild, no reflash, so an N-schema sweep costs milliseconds instead of
//! N x 8-12 s of flash cycles (and zero flash wear). The parser is
//! deliberately tolerant: it takes the first two decimal integers on the line,
//! so `TC_SET 300 25` works identically.
//!
//! If the host is attached to the UART bridge instead of the USB-Serial-JTAG
//! port, TC_SET will not arrive; `run_observer_loop.py` detects the missing
//! `TC_ACK` and falls back to rebuilding with the schema baked in via
//! `TC_PERIOD_MS` / `TC_DUTY_PCT` build-time env vars.
//!
//! WIRING (see README.md):  DUT GPIO4 -> OBSERVER GPIO5,  DUT GND -> OBS GND.
//!
//! GPIO4 is not an ESP32-C5 strapping pin (GPIO2/MTMS, GPIO3/MTDI, GPIO7,
//! GPIO25..28) and not a USB/UART0 pin (GPIO11/12 = UART0 TX/RX, GPIO13/14 =
//! USB D-/D+), so driving it is safe at any time. NOTE: `behavior.SAFE_PINS`
//! still lists GPIO12 and GPIO13, which are NOT safe on a C5 devkit; index 1
//! (GPIO4) is the one this loop uses.
//!
//! BUILD: `python scripts/observer_fw.py --variant dut`

use esp_backtrace as _;
use esp_hal::gpio::{Level, Output, OutputConfig};
use esp_hal::time::{Duration, Instant};
use esp_hal::usb_serial_jtag::UsbSerialJtag;
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

/// Pin this board drives. Jumper it to the observer's input pin.
const OUT_PIN_NAME: &str = "GPIO4";
/// Index of GPIO4 in `behavior.SAFE_PINS` — reported so the host can tie the
/// measurement back to a full schema.
const PIN_INDEX: u32 = 1;

const PERIOD_MIN_MS: u64 = 10;
const PERIOD_MAX_MS: u64 = 10_000;

/// Compile-time defaults. Overridable at build time (the reflash fallback):
///   TC_PERIOD_MS=300 TC_DUTY_PCT=25 cargo build --release
const DEFAULT_PERIOD_MS: u64 = const_u64(option_env!("TC_PERIOD_MS"), 500);
const DEFAULT_DUTY_PCT: u64 = const_u64(option_env!("TC_DUTY_PCT"), 50);

/// `str::parse` is not const, so parse the env var by hand.
const fn const_u64(s: Option<&str>, default: u64) -> u64 {
    match s {
        None => default,
        Some(s) => {
            let b = s.as_bytes();
            if b.is_empty() {
                return default;
            }
            let mut i = 0;
            let mut v: u64 = 0;
            while i < b.len() {
                let c = b[i];
                if c < b'0' || c > b'9' {
                    return default;
                }
                v = v * 10 + (c - b'0') as u64;
                i += 1;
            }
            v
        }
    }
}

fn clamp(v: u64, lo: u64, hi: u64) -> u64 {
    if v < lo {
        lo
    } else if v > hi {
        hi
    } else {
        v
    }
}

/// Splits a schema into (high_ms, low_ms), keeping both phases non-zero so the
/// observer always sees edges even at an extreme duty.
fn phases(period_ms: u64, duty_pct: u64) -> (u64, u64) {
    let period = clamp(period_ms, PERIOD_MIN_MS, PERIOD_MAX_MS);
    let duty = clamp(duty_pct, 1, 99);
    let high = clamp(period * duty / 100, 1, period - 1);
    (high, period - high)
}

fn announce(period_ms: u64, duty_pct: u64, source: &str) {
    println!(
        "TC_BEHAVIOR {{\"pin_index\":{},\"pin\":\"{}\",\"period_ms\":{},\"duty_pct\":{},\"source\":\"{}\"}}",
        PIN_INDEX, OUT_PIN_NAME, period_ms, duty_pct, source
    );
}

/// Tolerant TC_SET parser: returns the first two decimal integers on the line.
fn parse_two_ints(line: &[u8]) -> Option<(u64, u64)> {
    let mut found: [u64; 2] = [0; 2];
    let mut n = 0;
    let mut i = 0;
    while i < line.len() && n < 2 {
        if line[i].is_ascii_digit() {
            let mut v: u64 = 0;
            while i < line.len() && line[i].is_ascii_digit() {
                v = v.saturating_mul(10).saturating_add((line[i] - b'0') as u64);
                i += 1;
            }
            found[n] = v;
            n += 1;
        } else {
            i += 1;
        }
    }
    if n == 2 { Some((found[0], found[1])) } else { None }
}

#[esp_hal::main]
fn main() -> ! {
    let peripherals = esp_hal::init(esp_hal::Config::default());

    let mut out_pin = Output::new(peripherals.GPIO4, Level::Low, OutputConfig::default());
    let mut console = UsbSerialJtag::new(peripherals.USB_DEVICE);

    let mut period_ms = DEFAULT_PERIOD_MS;
    let mut duty_pct = DEFAULT_DUTY_PCT;
    let (mut high_ms, mut low_ms) = phases(period_ms, duty_pct);

    println!(">>> TENSOR COLLAPSE DUT (2-BOARD) <<<");
    println!("TC_ROLE {{\"role\":\"dut\",\"out_pin\":\"{}\",\"settable\":1}}", OUT_PIN_NAME);
    announce(period_ms, duty_pct, "boot");

    let mut out_high = false;
    let mut next_toggle = Instant::now();

    // Line buffer for incoming TC_SET commands.
    let mut rx: [u8; 96] = [0; 96];
    let mut rx_len = 0usize;

    loop {
        let now = Instant::now();

        // --- DRIVE: non-blocking square-wave scheduler --------------------
        if now >= next_toggle {
            if out_high {
                out_pin.set_low();
                out_high = false;
                next_toggle = now + Duration::from_millis(low_ms);
            } else {
                out_pin.set_high();
                out_high = true;
                next_toggle = now + Duration::from_millis(high_ms);
            }
        }

        // --- CONTROL: drain the console without ever blocking the wave ----
        while let Ok(byte) = console.read_byte() {
            if byte == b'\n' || byte == b'\r' {
                if rx_len > 0 {
                    if let Some((p, d)) = parse_two_ints(&rx[..rx_len]) {
                        period_ms = clamp(p, PERIOD_MIN_MS, PERIOD_MAX_MS);
                        duty_pct = clamp(d, 1, 99);
                        let ph = phases(period_ms, duty_pct);
                        high_ms = ph.0;
                        low_ms = ph.1;
                        // Restart the wave cleanly on a rising edge so the
                        // observer's first measured period is already the new
                        // one, not a hybrid of old-low and new-high.
                        out_pin.set_high();
                        out_high = true;
                        next_toggle = Instant::now() + Duration::from_millis(high_ms);
                        println!(
                            "TC_ACK {{\"period_ms\":{},\"duty_pct\":{}}}",
                            period_ms, duty_pct
                        );
                        announce(period_ms, duty_pct, "tc_set");
                    } else {
                        println!("TC_NAK {{\"reason\":\"need two integers\"}}");
                    }
                    rx_len = 0;
                }
            } else if rx_len < rx.len() {
                rx[rx_len] = byte;
                rx_len += 1;
            } else {
                rx_len = 0; // overlong line: drop it
            }
        }
    }
}
