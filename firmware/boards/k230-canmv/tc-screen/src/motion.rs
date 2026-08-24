//! Pure marker geometry: where the marker is at a given travelled distance,
//! whether it is blinking-visible, and the fiducial corner layout.
//!
//! Everything here is deterministic and screen-size relative so the CV side can
//! re-derive it, and so it is unit-testable on the host without a DRM device.

use crate::config::{Config, Mode};

/// Fiducial geometry (see README-marker.md). All in screen pixels.
pub const FID_INSET: i64 = 16; // outer edge of the black border to screen edge
pub const FID_BORDER: i64 = 6; // black border thickness
pub const FID_WHITE: i64 = 40; // white square side
/// Side of the black outer square: white + 2 * border.
pub const FID_OUTER: i64 = FID_WHITE + 2 * FID_BORDER; // 52

/// Top-left corners of the four black outer squares, in TL, TR, BL, BR order.
pub fn fiducial_outer_origins(w: i64, h: i64) -> [(i64, i64); 4] {
    let far_x = w - FID_INSET - FID_OUTER;
    let far_y = h - FID_INSET - FID_OUTER;
    [
        (FID_INSET, FID_INSET),
        (far_x, FID_INSET),
        (FID_INSET, far_y),
        (far_x, far_y),
    ]
}

/// Centres of the four white squares - the actual calibration points.
pub fn fiducial_centers(w: i64, h: i64) -> [(f64, f64); 4] {
    let d = (FID_BORDER + FID_WHITE / 2) as f64;
    fiducial_outer_origins(w, h).map(|(x, y)| (x as f64 + d, y as f64 + d))
}

/// Fold a monotonically increasing travelled distance onto `[a, b]`, bouncing
/// at both ends. `a == b` degenerates to a constant.
pub fn ping_pong(dist: f64, a: f64, b: f64) -> f64 {
    let (lo, hi) = if a <= b { (a, b) } else { (b, a) };
    let span = hi - lo;
    if !(span > 0.0) || !dist.is_finite() {
        return a;
    }
    let mut u = dist % (2.0 * span);
    if u < 0.0 {
        u += 2.0 * span;
    }
    let off = if u <= span { u } else { 2.0 * span - u };
    // Motion always starts at `a`, even when a > b.
    if a <= b {
        lo + off
    } else {
        hi - off
    }
}

/// Clamp a marker top-left so the whole `size` x `size` square stays on screen.
/// A marker wider than the screen is pinned to 0 (the axis cannot be satisfied).
pub fn clamp_pos(x: f64, y: f64, size: i64, w: i64, h: i64) -> (f64, f64) {
    let cl = |v: f64, extent: i64| {
        let max = (extent - size) as f64;
        if !v.is_finite() {
            return 0.0;
        }
        if max <= 0.0 {
            0.0
        } else {
            v.clamp(0.0, max)
        }
    };
    (cl(x, w), cl(y, h))
}

/// Marker top-left after travelling `dist` px along the configured path,
/// already clamped to the screen.
pub fn position(cfg: &Config, dist: f64) -> (f64, f64) {
    let (x, y) = match cfg.mode {
        Mode::Static => (cfg.x, cfg.y),
        Mode::Pingpong => (
            ping_pong(dist, 0.0, (cfg.w - cfg.size) as f64),
            cfg.track_y,
        ),
        Mode::Sweep => (
            ping_pong(dist, cfg.sweep.x0, cfg.sweep.x1),
            cfg.sweep.y,
        ),
        Mode::Circle => {
            let r = cfg.circle.r;
            // Arc length -> angle. r == 0 parks the marker on the centre.
            let theta = if r > 0.0 { dist / r } else { 0.0 };
            let half = cfg.size as f64 / 2.0;
            (
                cfg.circle.cx + r * theta.cos() - half,
                cfg.circle.cy + r * theta.sin() - half,
            )
        }
    };
    clamp_pos(x, y, cfg.size, cfg.w, cfg.h)
}

/// Blink is a FULL period: on for the first `blink_ms / 2`, off for the rest.
/// `blink_ms == 0` means always visible.
pub fn visible(blink_ms: i64, elapsed_ms: i64) -> bool {
    if blink_ms <= 0 {
        return true;
    }
    let mut p = elapsed_ms % blink_ms;
    if p < 0 {
        p += blink_ms;
    }
    p < blink_ms / 2
}

/// Ground-truth state line for `/tmp/tc_marker_state.json`.
pub fn state_json(t_ns: u64, x: f64, y: f64, size: i64, color_hex: &str, frame: u64) -> String {
    format!(
        "{{\"t_ns\":{t_ns},\"x\":{x:.3},\"y\":{y:.3},\"size\":{size},\"color\":\"{}\",\"frame\":{frame}}}\n",
        crate::json::escape(color_hex)
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{Config, Mode, Sweep};

    const W: i64 = 1920;
    const H: i64 = 1080;

    fn cfg() -> Config {
        Config::defaults(W, H)
    }

    #[test]
    fn ping_pong_bounces_and_stays_in_range() {
        assert_eq!(ping_pong(0.0, 0.0, 100.0), 0.0);
        assert_eq!(ping_pong(50.0, 0.0, 100.0), 50.0);
        assert_eq!(ping_pong(100.0, 0.0, 100.0), 100.0);
        assert_eq!(ping_pong(150.0, 0.0, 100.0), 50.0);
        assert_eq!(ping_pong(200.0, 0.0, 100.0), 0.0);
        assert_eq!(ping_pong(250.0, 0.0, 100.0), 50.0);
        // reversed endpoints start at `a` and travel down
        assert_eq!(ping_pong(0.0, 100.0, 0.0), 100.0);
        assert_eq!(ping_pong(30.0, 100.0, 0.0), 70.0);
        // degenerate span
        assert_eq!(ping_pong(999.0, 42.0, 42.0), 42.0);
        for i in 0..5000 {
            let v = ping_pong(i as f64 * 7.3, 10.0, 310.0);
            assert!((10.0..=310.0).contains(&v), "escaped range at {i}: {v}");
        }
    }

    #[test]
    fn pingpong_mode_is_smooth_and_matches_speed() {
        let mut c = cfg();
        c.mode = Mode::Pingpong;
        c.speed_px_s = 54.0;
        let dt = 1.0 / 30.0;
        let mut dist = 0.0;
        let mut prev = position(&c, dist).0;
        let step = c.speed_px_s * dt; // 1.8 px per frame
        for _ in 0..2000 {
            dist += step;
            let (x, y) = position(&c, dist);
            assert_eq!(y, c.track_y);
            let d = (x - prev).abs();
            // Smooth: never jumps more than one step (bounce frames move less).
            assert!(d <= step + 1e-9, "jump of {d} > {step}");
            assert!((0.0..=(W - c.size) as f64).contains(&x));
            prev = x;
        }
    }

    #[test]
    fn pingpong_period_is_two_spans() {
        let c = cfg();
        let span = (W - c.size) as f64;
        assert!((position(&c, 0.0).0 - position(&c, 2.0 * span).0).abs() < 1e-9);
        assert!((position(&c, span).0 - span).abs() < 1e-9);
    }

    #[test]
    fn sweep_uses_its_own_endpoints_and_y() {
        let mut c = cfg();
        c.mode = Mode::Sweep;
        c.sweep = Sweep { x0: 200.0, x1: 800.0, y: 640.0 };
        assert_eq!(position(&c, 0.0), (200.0, 640.0));
        assert_eq!(position(&c, 600.0), (800.0, 640.0));
        assert_eq!(position(&c, 900.0), (500.0, 640.0));
        assert_eq!(position(&c, 1200.0), (200.0, 640.0));
    }

    #[test]
    fn sweep_clamps_out_of_bounds_endpoints() {
        let mut c = cfg();
        c.mode = Mode::Sweep;
        c.sweep = Sweep { x0: -500.0, x1: 5000.0, y: 99999.0 };
        for i in 0..500 {
            let (x, y) = position(&c, i as f64 * 37.0);
            assert!((0.0..=(W - c.size) as f64).contains(&x), "x={x}");
            assert_eq!(y, (H - c.size) as f64);
        }
    }

    #[test]
    fn circle_travels_the_arc_at_speed() {
        let mut c = cfg();
        c.mode = Mode::Circle;
        c.circle.cx = 960.0;
        c.circle.cy = 540.0;
        c.circle.r = 300.0;
        let half = c.size as f64 / 2.0;
        // dist 0 -> angle 0 -> right of centre
        let (x, y) = position(&c, 0.0);
        assert!((x - (960.0 + 300.0 - half)).abs() < 1e-6);
        assert!((y - (540.0 - half)).abs() < 1e-6);
        // quarter circumference -> straight down (+y)
        let quarter = std::f64::consts::FRAC_PI_2 * 300.0;
        let (x, y) = position(&c, quarter);
        assert!((x - (960.0 - half)).abs() < 1e-6, "x={x}");
        assert!((y - (540.0 + 300.0 - half)).abs() < 1e-6, "y={y}");
        // full circumference -> back to start
        let full = 2.0 * std::f64::consts::PI * 300.0;
        let (x0, y0) = position(&c, 0.0);
        let (x1, y1) = position(&c, full);
        assert!((x0 - x1).abs() < 1e-6 && (y0 - y1).abs() < 1e-6);
        // every sampled point sits on the circle (within rounding)
        for i in 0..1000 {
            let (x, y) = position(&c, i as f64 * 3.7);
            let d = ((x + half - 960.0).powi(2) + (y + half - 540.0).powi(2)).sqrt();
            assert!((d - 300.0).abs() < 1e-6, "off circle: {d}");
        }
    }

    #[test]
    fn circle_zero_radius_parks_on_centre() {
        let mut c = cfg();
        c.mode = Mode::Circle;
        c.circle.r = 0.0;
        let half = c.size as f64 / 2.0;
        assert_eq!(position(&c, 12345.0), (c.circle.cx - half, c.circle.cy - half));
    }

    #[test]
    fn circle_bigger_than_screen_is_clamped_on_screen() {
        let mut c = cfg();
        c.mode = Mode::Circle;
        c.circle.r = 3000.0;
        for i in 0..2000 {
            let (x, y) = position(&c, i as f64 * 11.0);
            assert!((0.0..=(W - c.size) as f64).contains(&x));
            assert!((0.0..=(H - c.size) as f64).contains(&y));
        }
    }

    #[test]
    fn static_mode_clamps() {
        let mut c = cfg();
        c.mode = Mode::Static;
        c.x = -40.0;
        c.y = 100.0;
        assert_eq!(position(&c, 999.0), (0.0, 100.0));
        c.x = 1e9;
        c.y = 1e9;
        assert_eq!(position(&c, 0.0), ((W - c.size) as f64, (H - c.size) as f64));
    }

    #[test]
    fn clamp_handles_degenerate_sizes() {
        assert_eq!(clamp_pos(50.0, 50.0, 4000, W, H), (0.0, 0.0));
        assert_eq!(clamp_pos(f64::NAN, 5.0, 10, W, H), (0.0, 5.0));
        assert_eq!(clamp_pos(5.0, 5.0, 10, W, H), (5.0, 5.0));
    }

    #[test]
    fn blink_is_a_full_period_on_first_half() {
        assert!(visible(0, 12345));
        assert!(visible(500, 0));
        assert!(visible(500, 249));
        assert!(!visible(500, 250));
        assert!(!visible(500, 499));
        assert!(visible(500, 500));
        assert!(!visible(500, 750));
        // odd period: on for floor(n/2)
        assert!(visible(3, 0));
        assert!(!visible(3, 1));
        assert!(!visible(3, 2));
    }

    #[test]
    fn fiducial_geometry_is_exact_at_1080p() {
        assert_eq!(FID_OUTER, 52);
        assert_eq!(
            fiducial_outer_origins(1920, 1080),
            [(16, 16), (1852, 16), (16, 1012), (1852, 1012)]
        );
        assert_eq!(
            fiducial_centers(1920, 1080),
            [(42.0, 42.0), (1878.0, 42.0), (42.0, 1038.0), (1878.0, 1038.0)]
        );
    }

    #[test]
    fn state_json_shape() {
        let s = state_json(123456789, 10.5, 20.25, 27, "#00C840", 7);
        assert_eq!(
            s,
            "{\"t_ns\":123456789,\"x\":10.500,\"y\":20.250,\"size\":27,\"color\":\"#00C840\",\"frame\":7}\n"
        );
        // and it is valid JSON with the documented fields
        let v = crate::json::parse(s.trim()).unwrap();
        assert_eq!(v.get("t_ns").unwrap().as_f64(), Some(123456789.0));
        assert_eq!(v.get("x").unwrap().as_f64(), Some(10.5));
        assert_eq!(v.get("size").unwrap().as_i64(), Some(27));
        assert_eq!(v.get("color").unwrap().as_str(), Some("#00C840"));
        assert_eq!(v.get("frame").unwrap().as_i64(), Some(7));
    }
}
