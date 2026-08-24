//! Pure, host-testable core of tc-k230-screen: the `/tmp/tc_marker.json`
//! schema, the marker motion math, the ground-truth state line, the snapshot
//! request/encode protocol and the raw-BGRA frame-sequence player.
//! The DRM/Linux plumbing lives in the binary (`src/screen.rs`).

pub mod config;
pub mod json;
pub mod motion;
pub mod play;
pub mod rotate;
pub mod snapshot;
