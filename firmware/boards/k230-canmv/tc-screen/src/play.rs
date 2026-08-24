//! `/tmp/tc_play.json`: play a raw-BGRA frame sequence 1:1 on the display.
//!
//! Everything in this module is pure `std` and free of DRM, so the schema, the
//! frame-file naming, the centering math, the drift-free schedule and the
//! end/loop/abort decisions are all unit-testable on a non-Linux host. The
//! blitting and the page flip live in `screen.rs`.
//!
//! Protocol, from the producing server's point of view:
//!
//! 1. write `<dir>/frame_0001.bgra`, `frame_0002.bgra`, ... - each exactly
//!    `w*h*4` bytes of raw BGRA, i.e. byte-for-byte what a snapshot produces
//!    (a little-endian ARGB8888 `u32` buffer written verbatim)
//! 2. write `{"dir":"<dir>","fps":10,"w":800,"h":600}` to `/tmp/tc_play.json`
//! 3. read `/tmp/tc_play_state.json` for per-frame ground truth
//! 4. delete `/tmp/tc_play.json` to abort back to the normal panel
//!
//! Play beats marker: while `/tmp/tc_play.json` exists and has frames to show,
//! `/tmp/tc_marker.json` is ignored.

use crate::json::{self, Json};
use std::path::PathBuf;

/// Where the render loop looks for a playback request.
pub const CONFIG_PATH: &str = "/tmp/tc_play.json";
/// Per-frame ground truth, written with the same atomic rename as snapshots.
pub const STATE_PATH: &str = "/tmp/tc_play_state.json";
/// Config polling period; also the worst-case latency of an abort.
pub const POLL_MS: u64 = 100;

pub const MIN_FPS: i64 = 1;
pub const MAX_FPS: i64 = 30;
pub const MAX_W: i64 = 1920;
pub const MAX_H: i64 = 1080;
pub const DEFAULT_FPS: i64 = 10;

/// A validated playback request. `w`/`h` are the *frame* size, not the screen
/// size: frames are shown 1:1, centred, with `bg` filling the rest.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlayConfig {
    /// Directory holding `frame_0001.bgra`, `frame_0002.bgra`, ...
    pub dir: String,
    /// 1..=30, already clamped.
    pub fps: i64,
    /// Wrap to frame 1 at the end of the sequence instead of returning to the panel.
    pub looping: bool,
    /// 0x00RRGGBB background behind the centred frame.
    pub bg: u32,
    pub w: i64,
    pub h: i64,
}

/// What the render loop should do next in a running sequence.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    /// Display this 1-based frame number.
    Show(u32),
    /// The sequence is over; return to the normal panel.
    End,
}

/// Which of the three file-driven modes owns the screen. Play wins over marker,
/// marker wins over the legacy panel.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ActiveMode {
    Play,
    Marker,
    Panel,
}

/// Precedence between the two config files.
pub fn active_mode(play_exists: bool, marker_exists: bool) -> ActiveMode {
    if play_exists {
        ActiveMode::Play
    } else if marker_exists {
        ActiveMode::Marker
    } else {
        ActiveMode::Panel
    }
}

/// `frame_0001.bgra` for `n == 1`. Numbering starts at 1, zero-padded to 4;
/// a sequence longer than 9999 frames simply grows the field.
pub fn frame_name(n: u32) -> String {
    format!("frame_{n:04}.bgra")
}

/// `<dir>/frame_NNNN.bgra`.
pub fn frame_path(dir: &str, n: u32) -> PathBuf {
    PathBuf::from(dir).join(frame_name(n))
}

/// Exact size every frame file must have.
pub fn frame_bytes(w: i64, h: i64) -> u64 {
    (w as u64) * (h as u64) * 4
}

/// A frame file is usable only when it is exactly `w*h*4` bytes; anything else
/// is treated as end-of-sequence (see `step`).
pub fn frame_ok(len: u64, w: i64, h: i64) -> bool {
    len == frame_bytes(w, h)
}

/// Top-left of the 1:1 centred frame inside a `sw`x`sh` screen. Truncating
/// division puts the extra pixel of an odd remainder on the right/bottom; an
/// oversized frame yields a negative origin and is clipped by the blitter.
pub fn center_origin(sw: i64, sh: i64, fw: i64, fh: i64) -> (i64, i64) {
    ((sw - fw) / 2, (sh - fh) / 2)
}

/// Absolute schedule: frame `n` (0-based slot) is due at `t0 + n/fps`, computed
/// from `t0` every time so a late frame never pushes the following ones back.
pub fn frame_target_ns(t0_ns: u64, n: u64, fps: i64) -> u64 {
    let fps = fps.clamp(MIN_FPS, MAX_FPS) as u64;
    t0_ns + (n * 1_000_000_000 + fps / 2) / fps
}

/// How long to sleep next: `None` once the target has passed, otherwise the
/// remaining time capped at `max_slice_ns`, so an abort or a snapshot request
/// is still serviced at >= 10 Hz inside a long wait.
pub fn sleep_slice_ns(now_ns: u64, target_ns: u64, max_slice_ns: u64) -> Option<u64> {
    if now_ns >= target_ns {
        None
    } else {
        Some((target_ns - now_ns).min(max_slice_ns))
    }
}

/// Decide what to show next. `next` is the 1-based frame we would like, `ok`
/// says whether its file exists and is exactly `w*h*4` bytes.
///
/// A missing/short/unreadable file *is* the end of the sequence: looping wraps
/// back to frame 1, non-looping returns to the panel. Frame 1 itself being
/// unusable always ends, so a vanished sequence can never spin forever.
pub fn step(next: u32, ok: bool, looping: bool) -> Step {
    if ok {
        Step::Show(next)
    } else if looping && next > 1 {
        Step::Show(1)
    } else {
        Step::End
    }
}

/// Ground-truth line for `/tmp/tc_play_state.json`. `frame` counts every frame
/// actually displayed since playback started, loops included; `path` is the
/// file name (not the full path) of the frame on screen.
pub fn state_json(frame: u64, t_ns: u64, path: &str) -> String {
    format!(
        "{{\"frame\":{frame},\"t_ns\":{t_ns},\"path\":\"{}\"}}\n",
        json::escape(path)
    )
}

fn want_i64(v: &Json, key: &str) -> Result<i64, String> {
    v.as_i64().ok_or_else(|| format!("{key} must be an integer"))
}

/// Parse a playback request. `dir`, `w` and `h` are required; `fps` (default
/// 10) is clamped into 1..=30 with a warning rather than rejected, because a
/// silly frame rate is still playable. Unknown keys are ignored (forward
/// compat). Warnings are returned so the caller can log them exactly once per
/// config change.
pub fn parse(src: &str) -> Result<(PlayConfig, Vec<String>), String> {
    let root = json::parse(src)?;
    if !matches!(root, Json::Obj(_)) {
        return Err("top level value must be an object".into());
    }
    let mut warn = Vec::new();

    let dir = match root.get("dir") {
        None => return Err("missing \"dir\"".into()),
        Some(v) => match v.as_str() {
            None => return Err("\"dir\" must be a string".into()),
            Some(s) if s.is_empty() => return Err("\"dir\" must not be empty".into()),
            Some(s) => s.to_string(),
        },
    };

    let dim = |key: &str, max: i64| -> Result<i64, String> {
        let v = root.get(key).ok_or_else(|| format!("missing \"{key}\""))?;
        let n = want_i64(v, key)?;
        if n < 1 || n > max {
            return Err(format!("{key} {n} not in 1..={max}"));
        }
        Ok(n)
    };
    let w = dim("w", MAX_W)?;
    let h = dim("h", MAX_H)?;

    let fps = match root.get("fps") {
        None => DEFAULT_FPS,
        Some(v) => {
            let n = want_i64(v, "fps")?;
            let c = n.clamp(MIN_FPS, MAX_FPS);
            if c != n {
                warn.push(format!(
                    "fps {n} clamped to {c} (allowed {MIN_FPS}..={MAX_FPS})"
                ));
            }
            c
        }
    };

    let looping = match root.get("loop") {
        None => false,
        Some(v) => v.as_bool().ok_or("loop must be a boolean")?,
    };

    let bg = match root.get("bg") {
        None => crate::config::DEFAULT_BG,
        Some(v) => {
            let s = v.as_str().ok_or("bg must be a string")?;
            crate::config::parse_color(s)?
        }
    };

    Ok((
        PlayConfig {
            dir,
            fps,
            looping,
            bg,
            w,
            h,
        },
        warn,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    // ---- config schema ---------------------------------------------------
    #[test]
    fn minimal_config_defaults() {
        let (c, warn) = parse(r#"{"dir":"/tmp/psicode/run001","w":800,"h":600}"#).unwrap();
        assert_eq!(
            c,
            PlayConfig {
                dir: "/tmp/psicode/run001".into(),
                fps: DEFAULT_FPS,
                looping: false,
                bg: 0x000000,
                w: 800,
                h: 600,
            }
        );
        assert!(warn.is_empty());
    }

    #[test]
    fn full_config_round_trips() {
        let src = r##"{"dir":"/tmp/x","fps":25,"loop":true,"bg":"#101820","w":1920,"h":1080}"##;
        let (c, warn) = parse(src).unwrap();
        assert_eq!(c.fps, 25);
        assert!(c.looping);
        assert_eq!(c.bg, 0x101820);
        assert_eq!((c.w, c.h), (1920, 1080));
        assert!(warn.is_empty());
        // unknown keys are ignored
        let (c2, _) = parse(&src.replacen('{', r#"{"future":[1,2],"#, 1)).unwrap();
        assert_eq!(c, c2);
    }

    #[test]
    fn w_and_h_are_required_and_bounded() {
        assert!(parse(r#"{"dir":"/tmp/x","h":600}"#).is_err());
        assert!(parse(r#"{"dir":"/tmp/x","w":800}"#).is_err());
        assert!(parse(r#"{"w":800,"h":600}"#).is_err());
        for bad in [
            r#"{"dir":"/tmp/x","w":0,"h":600}"#,
            r#"{"dir":"/tmp/x","w":-1,"h":600}"#,
            r#"{"dir":"/tmp/x","w":1921,"h":600}"#,
            r#"{"dir":"/tmp/x","w":800,"h":0}"#,
            r#"{"dir":"/tmp/x","w":800,"h":1081}"#,
            r#"{"dir":"/tmp/x","w":800.5,"h":600}"#,
            r#"{"dir":"/tmp/x","w":"800","h":600}"#,
        ] {
            assert!(parse(bad).is_err(), "should have rejected: {bad}");
        }
        // the exact bounds are accepted
        assert!(parse(r#"{"dir":"/tmp/x","w":1,"h":1}"#).is_ok());
        assert!(parse(r#"{"dir":"/tmp/x","w":1920,"h":1080}"#).is_ok());
    }

    #[test]
    fn fps_is_clamped_with_a_warning_not_rejected() {
        for (given, want) in [(0, 1), (-5, 1), (31, 30), (1000, 30)] {
            let src = format!(r#"{{"dir":"/tmp/x","w":8,"h":8,"fps":{given}}}"#);
            let (c, warn) = parse(&src).unwrap();
            assert_eq!(c.fps, want, "fps {given}");
            assert_eq!(warn.len(), 1, "fps {given} should warn once");
        }
        for ok in [1, 10, 30] {
            let src = format!(r#"{{"dir":"/tmp/x","w":8,"h":8,"fps":{ok}}}"#);
            let (c, warn) = parse(&src).unwrap();
            assert_eq!(c.fps, ok);
            assert!(warn.is_empty());
        }
        // a non-integer fps is still a hard error
        assert!(parse(r#"{"dir":"/tmp/x","w":8,"h":8,"fps":"fast"}"#).is_err());
    }

    #[test]
    fn malformed_configs_are_rejected() {
        for bad in [
            "",
            "not json",
            "{",
            "[]",
            "{}",
            r#"{"dir":123,"w":8,"h":8}"#,
            r#"{"dir":"","w":8,"h":8}"#,
            r#"{"dir":"/tmp/x","w":8,"h":8,"loop":"yes"}"#,
            r#"{"dir":"/tmp/x","w":8,"h":8,"bg":7}"#,
            r##"{"dir":"/tmp/x","w":8,"h":8,"bg":"#12345"}"##,
        ] {
            assert!(parse(bad).is_err(), "should have rejected: {bad:?}");
        }
    }

    // ---- frame files -----------------------------------------------------
    #[test]
    fn frame_names_start_at_0001() {
        assert_eq!(frame_name(1), "frame_0001.bgra");
        assert_eq!(frame_name(2), "frame_0002.bgra");
        assert_eq!(frame_name(42), "frame_0042.bgra");
        assert_eq!(frame_name(9999), "frame_9999.bgra");
        assert_eq!(frame_name(10000), "frame_10000.bgra");
        let p = frame_path("/tmp/psicode/run001", 7);
        assert_eq!(p.file_name().unwrap(), "frame_0007.bgra");
        assert!(p.ends_with("frame_0007.bgra"));
    }

    #[test]
    fn only_an_exact_w_h_4_file_is_a_frame() {
        assert_eq!(frame_bytes(800, 600), 800 * 600 * 4);
        assert!(frame_ok(800 * 600 * 4, 800, 600));
        assert!(!frame_ok(800 * 600 * 4 - 1, 800, 600)); // truncated writer
        assert!(!frame_ok(800 * 600 * 4 + 1, 800, 600)); // stray trailing byte
        assert!(!frame_ok(0, 800, 600)); // created but not yet written
                                         // a wrong-size file ends the sequence exactly like a missing one
        assert_eq!(step(3, frame_ok(0, 800, 600), false), Step::End);
        assert_eq!(step(3, frame_ok(0, 800, 600), true), Step::Show(1));
    }

    // ---- centering -------------------------------------------------------
    #[test]
    fn centering_handles_odd_sizes_and_oversize() {
        assert_eq!(center_origin(1920, 1080, 800, 600), (560, 240));
        assert_eq!(center_origin(1920, 1080, 1920, 1080), (0, 0));
        // odd remainders: the extra pixel goes right/bottom
        assert_eq!(center_origin(101, 101, 100, 100), (0, 0));
        assert_eq!(center_origin(100, 100, 99, 99), (0, 0));
        assert_eq!(center_origin(103, 105, 100, 100), (1, 2));
        assert_eq!(center_origin(11, 11, 4, 5), (3, 3));
        // an oversized frame is centred negatively and clipped by the blitter
        assert_eq!(center_origin(800, 600, 1000, 800), (-100, -100));
    }

    // ---- schedule --------------------------------------------------------
    #[test]
    fn schedule_is_absolute_and_evenly_spaced() {
        let t0 = 1_000_000_000u64;
        assert_eq!(frame_target_ns(t0, 0, 10), t0);
        assert_eq!(frame_target_ns(t0, 1, 10), t0 + 100_000_000);
        assert_eq!(frame_target_ns(t0, 10, 10), t0 + 1_000_000_000);
        // 30 fps does not divide evenly; the rounding stays within 1 ns of exact
        for n in 0..1000u64 {
            let exact = n as f64 * 1e9 / 30.0;
            let got = frame_target_ns(t0, n, 30) - t0;
            assert!((got as f64 - exact).abs() <= 1.0, "n={n}");
        }
        // out-of-range fps is clamped rather than dividing by zero
        assert_eq!(frame_target_ns(t0, 1, 0), frame_target_ns(t0, 1, 1));
    }

    #[test]
    fn jittery_sleeps_do_not_accumulate_drift() {
        // Simulate 300 frames at 10 fps where every wake-up overshoots by a
        // pseudo-random 0..40 ms. The schedule is recomputed from t0, so the
        // error of frame n stays bounded instead of summing.
        let t0 = 5_000_000_000u64;
        let fps = 10;
        let mut now = t0;
        let mut rng = 0x243F_6A88u64;
        let mut worst = 0i64;
        for n in 0..300u64 {
            let target = frame_target_ns(t0, n, fps);
            // sleep in <=100 ms slices until due, then overshoot
            while let Some(slice) = sleep_slice_ns(now, target, POLL_MS * 1_000_000) {
                now += slice;
            }
            rng = rng
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            now += (rng >> 33) % 40_000_000;
            let err = now as i64 - target as i64;
            assert!(err >= 0);
            worst = worst.max(err);
        }
        // bounded by one overshoot, *not* by 300 of them
        assert!(worst < 40_000_000, "drift accumulated: {worst} ns");
        // and the last target is exactly 299/10 s after t0, whatever happened
        assert_eq!(frame_target_ns(t0, 299, fps), t0 + 29_900_000_000);
    }

    #[test]
    fn sleep_slices_are_capped_and_terminate() {
        let cap = POLL_MS * 1_000_000;
        assert_eq!(sleep_slice_ns(0, 1_000_000_000, cap), Some(cap));
        assert_eq!(sleep_slice_ns(0, 5_000_000, cap), Some(5_000_000));
        assert_eq!(sleep_slice_ns(1_000, 1_000, cap), None);
        assert_eq!(sleep_slice_ns(2_000, 1_000, cap), None);
    }

    // ---- sequence transitions --------------------------------------------
    #[test]
    fn non_looping_ends_after_the_last_frame() {
        assert_eq!(step(1, true, false), Step::Show(1));
        assert_eq!(step(2, true, false), Step::Show(2));
        assert_eq!(step(3, false, false), Step::End);
    }

    #[test]
    fn looping_wraps_to_frame_one() {
        assert_eq!(step(4, false, true), Step::Show(1));
        assert_eq!(step(2, false, true), Step::Show(1));
    }

    #[test]
    fn a_missing_frame_one_always_ends_even_when_looping() {
        assert_eq!(step(1, false, true), Step::End);
        assert_eq!(step(1, false, false), Step::End);
    }

    // ---- precedence ------------------------------------------------------
    #[test]
    fn play_beats_marker_beats_panel() {
        assert_eq!(active_mode(true, true), ActiveMode::Play);
        assert_eq!(active_mode(true, false), ActiveMode::Play);
        assert_eq!(active_mode(false, true), ActiveMode::Marker);
        assert_eq!(active_mode(false, false), ActiveMode::Panel);
    }

    // ---- ground truth ----------------------------------------------------
    #[test]
    fn state_line_shape() {
        let s = state_json(12, 987_654_321, "frame_0003.bgra");
        assert_eq!(
            s,
            "{\"frame\":12,\"t_ns\":987654321,\"path\":\"frame_0003.bgra\"}\n"
        );
        let v = crate::json::parse(s.trim()).unwrap();
        assert_eq!(v.get("frame").unwrap().as_i64(), Some(12));
        assert_eq!(v.get("t_ns").unwrap().as_f64(), Some(987_654_321.0));
        assert_eq!(v.get("path").unwrap().as_str(), Some("frame_0003.bgra"));
    }
}
