//! `/tmp/tc_marker.json` schema: parsing, validation and defaulting.
//!
//! Every field is optional. Defaults reproduce the legacy animated square:
//! a `h/40` px (27 px @1080p) green `#00C840` marker ping-ponging along the
//! bottom track. A parse or validation error leaves the previous good config
//! in place (see `main.rs`), so a half-written file never blanks the screen.

use crate::json::{self, Json};

pub const DEFAULT_COLOR: u32 = 0x00C840;
pub const DEFAULT_BG: u32 = 0x000000;
pub const DEFAULT_SPEED_PX_S: f64 = 54.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Pingpong,
    Static,
    Circle,
    Sweep,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pattern {
    Solid,
    Checker,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Circle {
    pub cx: f64,
    pub cy: f64,
    pub r: f64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Sweep {
    pub x0: f64,
    pub x1: f64,
    pub y: f64,
}

/// A config already resolved against a concrete screen size, so every field is
/// concrete and every position is expressible in pixels.
#[derive(Debug, Clone, PartialEq)]
pub struct Config {
    pub w: i64,
    pub h: i64,
    pub mode: Mode,
    pub size: i64,
    /// top-left of the marker for `Mode::Static`
    pub x: f64,
    pub y: f64,
    pub speed_px_s: f64,
    /// 0x00RRGGBB (the alpha byte is added at paint time)
    pub color: u32,
    pub blink_ms: i64,
    pub pattern: Pattern,
    pub fiducials: bool,
    pub bg: u32,
    pub circle: Circle,
    pub sweep: Sweep,
    /// y of the legacy bottom track, used by `Mode::Pingpong`
    pub track_y: f64,
}

/// y of the legacy status-panel bottom track (`main.rs` uses the same formula).
pub fn track_y(h: i64) -> f64 {
    (h - h / 12 - h / 30 - 4) as f64
}

/// `#RRGGBB` -> `0x00RRGGBB`. Strict: exactly 7 chars, leading `#`, hex digits.
pub fn parse_color(s: &str) -> Result<u32, String> {
    let b = s.as_bytes();
    if b.len() != 7 || b[0] != b'#' {
        return Err(format!("color {s:?} must be \"#RRGGBB\""));
    }
    u32::from_str_radix(&s[1..], 16).map_err(|_| format!("color {s:?} is not hex"))
}

/// `0x00RRGGBB` (or `0xAARRGGBB`, alpha ignored) -> `#RRGGBB`.
pub fn format_color(c: u32) -> String {
    format!("#{:06X}", c & 0x00FF_FFFF)
}

fn want_i64(v: &Json, key: &str) -> Result<i64, String> {
    v.as_i64().ok_or_else(|| format!("{key} must be an integer"))
}
fn want_f64(v: &Json, key: &str) -> Result<f64, String> {
    v.as_f64()
        .filter(|f| f.is_finite())
        .ok_or_else(|| format!("{key} must be a finite number"))
}
fn want_str<'a>(v: &'a Json, key: &str) -> Result<&'a str, String> {
    v.as_str().ok_or_else(|| format!("{key} must be a string"))
}

impl Config {
    /// Everything-defaulted config for a `w`x`h` screen: the legacy square.
    pub fn defaults(w: i64, h: i64) -> Config {
        let size = (h / 40).max(1);
        Config {
            w,
            h,
            mode: Mode::Pingpong,
            size,
            x: ((w - size) / 2) as f64,
            y: ((h - size) / 2) as f64,
            speed_px_s: DEFAULT_SPEED_PX_S,
            color: DEFAULT_COLOR,
            blink_ms: 0,
            pattern: Pattern::Solid,
            fiducials: false,
            bg: DEFAULT_BG,
            circle: Circle {
                cx: (w / 2) as f64,
                cy: (h / 2) as f64,
                r: (w.min(h) / 4) as f64,
            },
            sweep: Sweep {
                x0: 0.0,
                x1: (w - size) as f64,
                y: track_y(h),
            },
            track_y: track_y(h),
        }
    }

    /// Parse the config file body. Unknown keys are ignored (forward compat);
    /// a key present with the wrong type or an out-of-range value is an error.
    pub fn parse(src: &str, w: i64, h: i64) -> Result<Config, String> {
        let root = json::parse(src)?;
        if !matches!(root, Json::Obj(_)) {
            return Err("top level value must be an object".into());
        }
        let mut c = Config::defaults(w, h);

        if let Some(v) = root.get("mode") {
            c.mode = match want_str(v, "mode")? {
                "pingpong" => Mode::Pingpong,
                "static" => Mode::Static,
                "circle" => Mode::Circle,
                "sweep" => Mode::Sweep,
                other => return Err(format!("unknown mode {other:?}")),
            };
        }
        if let Some(v) = root.get("size_px") {
            let s = want_i64(v, "size_px")?;
            if s < 1 {
                return Err("size_px must be >= 1".into());
            }
            // A marker larger than the screen can never be fully on screen.
            c.size = s.min(w.min(h));
            // size participates in the sweep/static defaults; recompute those
            // that the caller has not overridden yet.
            c.x = ((w - c.size) / 2) as f64;
            c.y = ((h - c.size) / 2) as f64;
            c.sweep.x1 = (w - c.size) as f64;
        }
        if let Some(v) = root.get("x") {
            c.x = want_f64(v, "x")?;
        }
        if let Some(v) = root.get("y") {
            c.y = want_f64(v, "y")?;
        }
        if let Some(v) = root.get("speed_px_s") {
            let s = want_f64(v, "speed_px_s")?;
            if s < 0.0 {
                return Err("speed_px_s must be >= 0".into());
            }
            c.speed_px_s = s;
        }
        if let Some(v) = root.get("color") {
            c.color = parse_color(want_str(v, "color")?)?;
        }
        if let Some(v) = root.get("bg") {
            c.bg = parse_color(want_str(v, "bg")?)?;
        }
        if let Some(v) = root.get("blink_ms") {
            let b = want_i64(v, "blink_ms")?;
            if b < 0 {
                return Err("blink_ms must be >= 0".into());
            }
            c.blink_ms = b;
        }
        if let Some(v) = root.get("pattern") {
            c.pattern = match want_str(v, "pattern")? {
                "solid" => Pattern::Solid,
                "checker" => Pattern::Checker,
                other => return Err(format!("unknown pattern {other:?}")),
            };
        }
        if let Some(v) = root.get("fiducials") {
            c.fiducials = v.as_bool().ok_or("fiducials must be a boolean")?;
        }
        if let Some(v) = root.get("circle") {
            if !matches!(v, Json::Obj(_)) {
                return Err("circle must be an object".into());
            }
            if let Some(n) = v.get("cx") {
                c.circle.cx = want_f64(n, "circle.cx")?;
            }
            if let Some(n) = v.get("cy") {
                c.circle.cy = want_f64(n, "circle.cy")?;
            }
            if let Some(n) = v.get("r") {
                let r = want_f64(n, "circle.r")?;
                if r < 0.0 {
                    return Err("circle.r must be >= 0".into());
                }
                c.circle.r = r;
            }
        }
        if let Some(v) = root.get("sweep") {
            if !matches!(v, Json::Obj(_)) {
                return Err("sweep must be an object".into());
            }
            if let Some(n) = v.get("x0") {
                c.sweep.x0 = want_f64(n, "sweep.x0")?;
            }
            if let Some(n) = v.get("x1") {
                c.sweep.x1 = want_f64(n, "sweep.x1")?;
            }
            if let Some(n) = v.get("y") {
                c.sweep.y = want_f64(n, "sweep.y")?;
            }
        }
        Ok(c)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const W: i64 = 1920;
    const H: i64 = 1080;

    #[test]
    fn empty_object_is_the_legacy_square() {
        let c = Config::parse("{}", W, H).unwrap();
        assert_eq!(c, Config::defaults(W, H));
        assert_eq!(c.mode, Mode::Pingpong);
        assert_eq!(c.size, 27); // h/40 @1080p
        assert_eq!(c.color, 0x00C840);
        assert_eq!(c.speed_px_s, 54.0);
        assert_eq!(c.blink_ms, 0);
        assert_eq!(c.pattern, Pattern::Solid);
        assert!(!c.fiducials);
        assert_eq!(c.bg, 0x000000);
        assert_eq!(c.track_y, (1080 - 90 - 36 - 4) as f64);
    }

    #[test]
    fn all_fields_round_trip() {
        let src = r##"{
            "mode":"circle", "size_px":64, "x":10, "y":20, "speed_px_s":123.5,
            "color":"#FF8000", "blink_ms":500, "pattern":"checker",
            "fiducials":true, "bg":"#101010",
            "circle":{"cx":900,"cy":500,"r":300},
            "sweep":{"x0":100,"x1":800,"y":700}
        }"##;
        let c = Config::parse(src, W, H).unwrap();
        assert_eq!(c.mode, Mode::Circle);
        assert_eq!(c.size, 64);
        assert_eq!((c.x, c.y), (10.0, 20.0));
        assert_eq!(c.speed_px_s, 123.5);
        assert_eq!(c.color, 0xFF8000);
        assert_eq!(c.bg, 0x101010);
        assert_eq!(c.blink_ms, 500);
        assert_eq!(c.pattern, Pattern::Checker);
        assert!(c.fiducials);
        assert_eq!(c.circle, Circle { cx: 900.0, cy: 500.0, r: 300.0 });
        assert_eq!(c.sweep, Sweep { x0: 100.0, x1: 800.0, y: 700.0 });
    }

    #[test]
    fn partial_configs_keep_other_defaults() {
        let c = Config::parse(r##"{"mode":"sweep","color":"#FFFFFF"}"##, W, H).unwrap();
        assert_eq!(c.mode, Mode::Sweep);
        assert_eq!(c.color, 0xFFFFFF);
        assert_eq!(c.size, 27);
        assert_eq!(c.sweep, Sweep { x0: 0.0, x1: (W - 27) as f64, y: track_y(H) });
    }

    #[test]
    fn size_px_reflows_dependent_defaults_but_not_overrides() {
        let c = Config::parse(r#"{"size_px":100}"#, W, H).unwrap();
        assert_eq!(c.sweep.x1, (W - 100) as f64);
        assert_eq!(c.x, ((W - 100) / 2) as f64);
        // explicit x/y win regardless of key order in the file
        let c = Config::parse(r#"{"x":5,"size_px":100,"y":7}"#, W, H).unwrap();
        assert_eq!((c.x, c.y), (5.0, 7.0));
    }

    #[test]
    fn oversized_marker_is_capped_to_the_screen() {
        let c = Config::parse(r#"{"size_px":99999}"#, W, H).unwrap();
        assert_eq!(c.size, H);
    }

    #[test]
    fn unknown_keys_are_ignored() {
        let c = Config::parse(r#"{"mode":"static","future_field":[1,2,3]}"#, W, H).unwrap();
        assert_eq!(c.mode, Mode::Static);
    }

    #[test]
    fn malformed_and_invalid_are_rejected() {
        for bad in [
            "",
            "not json",
            "{",
            "[]",                          // top level must be an object
            r#"{"mode":"spiral"}"#,
            r#"{"mode":7}"#,
            r#"{"pattern":"stripes"}"#,
            r#"{"size_px":0}"#,
            r#"{"size_px":12.5}"#,
            r#"{"speed_px_s":-1}"#,
            r#"{"blink_ms":-5}"#,
            r#"{"color":"00C840"}"#,       // missing '#'
            r##"{"color":"#00C8"}"##,        // too short
            r##"{"color":"#00C84G"}"##,      // not hex
            r#"{"bg":123}"#,
            r#"{"fiducials":"yes"}"#,
            r#"{"circle":5}"#,
            r#"{"circle":{"r":-1}}"#,
            r#"{"sweep":{"y":"low"}}"#,
        ] {
            assert!(Config::parse(bad, W, H).is_err(), "should have rejected: {bad:?}");
        }
    }

    #[test]
    fn color_helpers() {
        assert_eq!(parse_color("#00C840").unwrap(), 0x00C840);
        assert_eq!(parse_color("#ffffff").unwrap(), 0xFFFFFF);
        assert_eq!(parse_color("#000000").unwrap(), 0);
        assert!(parse_color("#fff").is_err());
        assert!(parse_color("").is_err());
        assert!(parse_color("#-00000").is_err());
        assert_eq!(format_color(0x00C840), "#00C840");
        assert_eq!(format_color(0xFF00C840), "#00C840"); // alpha stripped
    }
}
