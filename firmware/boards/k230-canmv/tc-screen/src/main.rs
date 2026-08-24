//! TensorCollapse K230 status screen.
//!
//! Default (no `/tmp/tc_marker.json`): if an HDMI monitor is connected, modeset
//! 1080p (or preferred) and draw the status panel with the animated square; if
//! nothing is connected, print HEADLESS and exit 0 (server mode).
//!
//! With `/tmp/tc_marker.json` present: marker mode - a smoothly moving
//! calibration marker, with per-frame ground truth in `/tmp/tc_marker_state.json`.
//! See README-marker.md.

#[cfg(target_os = "linux")]
mod screen;

#[cfg(target_os = "linux")]
fn main() {
    screen::run();
}

#[cfg(not(target_os = "linux"))]
fn main() {
    eprintln!(
        "tc-k230-screen is a Linux/DRM binary (target riscv64gc-unknown-linux-musl). \
         The marker math is host-testable with `cargo test`."
    );
    std::process::exit(1);
}
