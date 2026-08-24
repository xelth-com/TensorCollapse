//! Global display rotation: `/etc/tc-screen.conf` + `TC_ROTATE`, the
//! logical->physical pixel mapping and the tiled rotate-on-blit.
//!
//! # Why
//!
//! The 3.5" DSI panel is a 480x800 *portrait* scanout that is physically
//! mounted landscape. ST7701S is a RAM-less video-mode controller: there is no
//! MADCTL scan-order trick to lean on, so the host has to rotate.
//!
//! # The contract
//!
//! Everything the app renders, and everything it publishes to the outside world
//! (`/tmp/tc_marker.json`, `tc_marker_state.json`, `tc_play.json`,
//! `tc_play_state.json`, the snapshot protocol and its `.dims`) is expressed in
//! **logical** coordinates on an `LW x LH` canvas. Rotation is applied exactly
//! once, on the way into the DRM dumb buffer. External automation
//! (`emb_screenshot`, the camera homography) must never learn that rotation
//! exists.
//!
//! # The mapping (derived, not assumed)
//!
//! `rotate=90cw` means "the logical image, rotated 90 degrees clockwise, is what
//! is written into the panel's native frame". Rotating an `sw x sh` image 90
//! degrees clockwise yields an `sh x sw` image in which source pixel `(sx, sy)`
//! lands at `(sh - 1 - sy, sx)`. Substituting the logical canvas
//! (`sw = LW`, `sh = LH`) and the physical scanout (`PW = LH`, `PH = LW`):
//!
//! ```text
//! (px, py) = (PW - 1 - ly,  lx)
//! ```
//!
//! Sanity check on the corners: logical top-left `(0, 0)` -> physical
//! `(PW-1, 0)`, the physical *top-right*; logical bottom-left `(0, LH-1)` ->
//! physical `(0, 0)`. Top-left travelling to top-right is exactly what a
//! clockwise rotation does, so the viewer of a panel that has been rotated 90
//! degrees counter-clockwise into landscape sees the logical image upright.
//!
//! The inverse is `(lx, ly) = (py, PW - 1 - px)`, but nothing needs it: the
//! snapshot path reads the logical shadow buffer directly, which is both
//! simpler and exact.

/// Board-local configuration file, read once at startup.
pub const CONF_PATH: &str = "/etc/tc-screen.conf";
/// Environment override; wins over the file.
pub const ENV_VAR: &str = "TC_ROTATE";

/// Side of the square block the rotate-blit walks, in pixels. One axis of a
/// rotation is always strided; tiling keeps both the strided reads and the
/// strided writes of a block inside the L1D working set.
pub const TILE: usize = 32;

/// The global rotation applied on the way into the scanout buffer.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Rotate {
    /// No rotation: the logical canvas *is* the dumb buffer, zero extra copies.
    #[default]
    None,
    /// Logical image rotated 90 degrees clockwise into the panel's frame.
    Cw90,
}

/// Where the effective rotation came from, for the startup log line.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    Default,
    File,
    Env,
}

impl Source {
    pub fn as_str(self) -> &'static str {
        match self {
            Source::Default => "default",
            Source::File => CONF_PATH,
            Source::Env => ENV_VAR,
        }
    }
}

/// The resolved startup decision plus anything worth logging about it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Resolved {
    pub rotate: Rotate,
    pub source: Source,
    pub warnings: Vec<String>,
}

impl Rotate {
    /// The spelling accepted by the config file and the environment variable.
    pub fn as_str(self) -> &'static str {
        match self {
            Rotate::None => "0",
            Rotate::Cw90 => "90cw",
        }
    }

    /// `true` when rendering needs a logical shadow buffer.
    pub fn is_rotated(self) -> bool {
        self != Rotate::None
    }

    /// Logical canvas size for a `pw` x `ph` physical scanout.
    pub fn logical_dims(self, pw: i64, ph: i64) -> (i64, i64) {
        match self {
            Rotate::None => (pw, ph),
            Rotate::Cw90 => (ph, pw),
        }
    }

    /// Logical pixel `(lx, ly)` -> physical pixel `(px, py)`. See the module
    /// docs for the derivation; `pw` is the *physical* buffer width.
    pub fn map_point(self, pw: i64, lx: i64, ly: i64) -> (i64, i64) {
        match self {
            Rotate::None => (lx, ly),
            Rotate::Cw90 => (pw - 1 - ly, lx),
        }
    }

    /// Logical rect -> its physical bounding rect, as `(x, y, w, h)`.
    ///
    /// For `Cw90` the rect's logical x-extent becomes the physical y-extent and
    /// vice versa: `x` spans `[rx, rx+rw)` -> `py` spans the same, and
    /// `y` spans `[ry, ry+rh)` -> `px` spans `[pw-ry-rh, pw-ry)`.
    pub fn map_rect(self, pw: i64, rx: i64, ry: i64, rw: i64, rh: i64) -> (i64, i64, i64, i64) {
        match self {
            Rotate::None => (rx, ry, rw, rh),
            Rotate::Cw90 => (pw - ry - rh, rx, rh, rw),
        }
    }
}

/// `"0"` / `"90cw"` (case-insensitive, surrounding space ignored).
pub fn parse_rotate(s: &str) -> Result<Rotate, String> {
    match s.trim().to_ascii_lowercase().as_str() {
        "0" => Ok(Rotate::None),
        "90cw" => Ok(Rotate::Cw90),
        other => Err(format!(r#"rotate {other:?} must be "0" or "90cw""#)),
    }
}

/// Hand-parse the `key=value` config body. Blank lines and `#` comments are
/// skipped, unknown keys are ignored (forward compat), surrounding whitespace
/// is trimmed from both key and value. Returns the `rotate` value if the key
/// was present *and* valid, plus anything the caller should log.
pub fn parse_conf(src: &str) -> (Option<Rotate>, Vec<String>) {
    let mut found = None;
    let mut warnings = Vec::new();
    for (i, raw) in src.lines().enumerate() {
        let line = match raw.split_once('#') {
            Some((head, _)) => head,
            None => raw,
        }
        .trim();
        if line.is_empty() {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            warnings.push(format!(
                "{CONF_PATH}:{}: {line:?} is not key=value; ignored",
                i + 1
            ));
            continue;
        };
        if key.trim() != "rotate" {
            continue; // unknown key: forward compat, stay quiet
        }
        match parse_rotate(value) {
            Ok(r) => found = Some(r),
            Err(e) => warnings.push(format!("{CONF_PATH}:{}: {e}; ignored", i + 1)),
        }
    }
    (found, warnings)
}

/// Resolve the effective rotation. `conf` is the config file body (`None` when
/// the file does not exist), `env` the raw `TC_ROTATE` value. The environment
/// wins; an invalid environment value falls back to the file, and an invalid
/// file value falls back to `0`. Rotation is never a startup failure - a
/// blank screen is worse than a sideways one.
pub fn resolve(conf: Option<&str>, env: Option<&str>) -> Resolved {
    let mut warnings = Vec::new();
    if let Some(raw) = env {
        match parse_rotate(raw) {
            Ok(rotate) => {
                return Resolved { rotate, source: Source::Env, warnings };
            }
            Err(e) => warnings.push(format!("{ENV_VAR}: {e}; falling back to {CONF_PATH}")),
        }
    }
    if let Some(body) = conf {
        let (found, mut w) = parse_conf(body);
        warnings.append(&mut w);
        if let Some(rotate) = found {
            return Resolved { rotate, source: Source::File, warnings };
        }
    }
    Resolved { rotate: Rotate::None, source: Source::Default, warnings }
}

/// Copy the logical rect `(rx, ry, rw, rh)` out of the logical canvas `src`
/// (`lw` x `lh`) into the physical buffer `dst` (`pw` x `ph`), applying `rot`.
///
/// The rect is clipped to the logical canvas, so an over-large or negative rect
/// is cropped rather than a panic on a running display. Mismatched dimensions
/// are a no-op (they can only be a programming error, and blanking the panel is
/// the worse failure).
///
/// The caller still owes the usual `evict_cache()` before the flip: this writes
/// through the same cacheable mapping as every other CPU draw.
pub fn blit(
    rot: Rotate,
    dst: &mut [u32],
    pw: usize,
    ph: usize,
    src: &[u32],
    lw: usize,
    lh: usize,
    rx: i64,
    ry: i64,
    rw: i64,
    rh: i64,
) {
    let (elw, elh) = rot.logical_dims(pw as i64, ph as i64);
    if elw != lw as i64
        || elh != lh as i64
        || dst.len() < pw * ph
        || src.len() < lw * lh
    {
        return;
    }
    let x0 = rx.max(0);
    let y0 = ry.max(0);
    let x1 = rx.saturating_add(rw).min(lw as i64);
    let y1 = ry.saturating_add(rh).min(lh as i64);
    if x1 <= x0 || y1 <= y0 {
        return;
    }
    match rot {
        Rotate::None => {
            let run = (x1 - x0) as usize;
            for y in y0..y1 {
                let o = y as usize * lw + x0 as usize;
                dst[o..o + run].copy_from_slice(&src[o..o + run]);
            }
        }
        Rotate::Cw90 => {
            // (px, py) = (pw - 1 - ly, lx). For a fixed logical row `y` the
            // physical column is fixed and the physical row walks with `x`, so
            // a tile is a TILE x TILE block on both sides.
            for ty in (y0..y1).step_by(TILE) {
                let tye = (ty + TILE as i64).min(y1);
                for tx in (x0..x1).step_by(TILE) {
                    let txe = (tx + TILE as i64).min(x1);
                    for y in ty..tye {
                        let srow = y as usize * lw;
                        let pcol = pw - 1 - y as usize;
                        for x in tx..txe {
                            dst[x as usize * pw + pcol] = src[srow + x as usize];
                        }
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::snapshot;

    #[test]
    fn logical_dims_swap_only_when_rotated() {
        assert_eq!(Rotate::None.logical_dims(480, 800), (480, 800));
        assert_eq!(Rotate::Cw90.logical_dims(480, 800), (800, 480));
        assert_eq!(Rotate::Cw90.logical_dims(1920, 1080), (1080, 1920));
    }

    /// The load-bearing test: all four corners of the panel's real geometry.
    #[test]
    fn cw90_corner_mapping() {
        // physical 480x800 portrait scanout -> logical 800x480 landscape
        let (pw, ph) = (480i64, 800i64);
        let (lw, lh) = Rotate::Cw90.logical_dims(pw, ph);
        assert_eq!((lw, lh), (800, 480));
        let m = |x, y| Rotate::Cw90.map_point(pw, x, y);

        // logical top-left  -> physical top-right
        assert_eq!(m(0, 0), (pw - 1, 0));
        // logical top-right -> physical bottom-right
        assert_eq!(m(lw - 1, 0), (pw - 1, ph - 1));
        // logical bottom-right -> physical bottom-left
        assert_eq!(m(lw - 1, lh - 1), (0, ph - 1));
        // logical bottom-left -> physical top-left
        assert_eq!(m(0, lh - 1), (0, 0));

        // every mapped point is on the physical buffer
        for &(x, y) in &[(0, 0), (lw - 1, 0), (lw - 1, lh - 1), (0, lh - 1)] {
            let (px, py) = m(x, y);
            assert!((0..pw).contains(&px) && (0..ph).contains(&py));
        }
    }

    #[test]
    fn none_maps_identity() {
        assert_eq!(Rotate::None.map_point(480, 0, 0), (0, 0));
        assert_eq!(Rotate::None.map_point(480, 123, 456), (123, 456));
        assert_eq!(Rotate::None.map_rect(480, 3, 4, 5, 6), (3, 4, 5, 6));
    }

    /// A 3-wide x 2-high logical image on a 2x3 physical panel.
    ///
    ///   logical        physical (90cw)
    ///   1 2 3            4 1
    ///   4 5 6            5 2
    ///                    6 3
    #[test]
    fn cw90_blits_a_2x3_image() {
        let (pw, ph) = (2usize, 3usize);
        let (lw, lh) = (3usize, 2usize);
        let src = [1u32, 2, 3, 4, 5, 6];
        let mut dst = [0u32; 6];
        blit(Rotate::Cw90, &mut dst, pw, ph, &src, lw, lh, 0, 0, lw as i64, lh as i64);
        assert_eq!(dst, [4, 1, 5, 2, 6, 3]);

        // and pixel-by-pixel through map_point, independently of the blit
        for y in 0..lh {
            for x in 0..lw {
                let (px, py) = Rotate::Cw90.map_point(pw as i64, x as i64, y as i64);
                assert_eq!(dst[py as usize * pw + px as usize], src[y * lw + x]);
            }
        }
    }

    #[test]
    fn none_blits_verbatim() {
        let src = [1u32, 2, 3, 4, 5, 6];
        let mut dst = [0u32; 6];
        blit(Rotate::None, &mut dst, 3, 2, &src, 3, 2, 0, 0, 3, 2);
        assert_eq!(dst, src);
    }

    /// A partial rect must touch exactly the pixels it maps to, and nothing else.
    #[test]
    fn cw90_partial_rect_touches_only_its_image() {
        let (pw, ph) = (4usize, 6usize); // logical 6x4
        let (lw, lh) = (6usize, 4usize);
        let src: Vec<u32> = (1..=(lw * lh) as u32).collect();
        let mut dst = vec![0u32; pw * ph];
        // logical rect x=2..5, y=1..3
        blit(Rotate::Cw90, &mut dst, pw, ph, &src, lw, lh, 2, 1, 3, 2);
        for y in 0..lh {
            for x in 0..lw {
                let (px, py) = Rotate::Cw90.map_point(pw as i64, x as i64, y as i64);
                let got = dst[py as usize * pw + px as usize];
                let inside = (2..5).contains(&x) && (1..3).contains(&y);
                assert_eq!(got, if inside { src[y * lw + x] } else { 0 }, "at ({x},{y})");
            }
        }
    }

    /// A rect spanning more than one tile still lands pixel-exact.
    #[test]
    fn cw90_full_blit_is_tile_independent() {
        let (pw, ph) = (70usize, 100usize); // > 2 tiles on both axes
        let (lw, lh) = (100usize, 70usize);
        let src: Vec<u32> = (0..(lw * lh) as u32).map(|v| v.wrapping_mul(2654435761)).collect();
        let mut dst = vec![0u32; pw * ph];
        blit(Rotate::Cw90, &mut dst, pw, ph, &src, lw, lh, 0, 0, lw as i64, lh as i64);
        for y in 0..lh {
            for x in 0..lw {
                let (px, py) = Rotate::Cw90.map_point(pw as i64, x as i64, y as i64);
                assert_eq!(dst[py as usize * pw + px as usize], src[y * lw + x]);
            }
        }
    }

    #[test]
    fn blit_clips_instead_of_panicking() {
        let (pw, ph) = (4usize, 6usize);
        let (lw, lh) = (6usize, 4usize);
        let src = vec![7u32; lw * lh];
        let mut dst = vec![0u32; pw * ph];
        // wildly oversized and negative rects are clipped, not panics
        blit(Rotate::Cw90, &mut dst, pw, ph, &src, lw, lh, -100, -100, 1000, 1000);
        assert!(dst.iter().all(|&v| v == 7));
        // fully off-canvas: no-op
        let mut dst2 = vec![0u32; pw * ph];
        blit(Rotate::Cw90, &mut dst2, pw, ph, &src, lw, lh, 99, 99, 10, 10);
        assert!(dst2.iter().all(|&v| v == 0));
        // dimension mismatch: no-op, never an out-of-bounds write
        let mut dst3 = vec![0u32; pw * ph];
        blit(Rotate::Cw90, &mut dst3, pw, ph, &src, lh, lw, 0, 0, 100, 100);
        assert!(dst3.iter().all(|&v| v == 0));
    }

    #[test]
    fn cw90_rect_mapping_matches_the_point_mapping() {
        let pw = 480i64;
        // logical (10, 20, 30, 40) -> physical (480-20-40, 10, 40, 30)
        assert_eq!(Rotate::Cw90.map_rect(pw, 10, 20, 30, 40), (420, 10, 40, 30));
        // the mapped rect is exactly the bounding box of the mapped corners
        for &(rx, ry, rw, rh) in &[(0i64, 0i64, 1i64, 1i64), (10, 20, 30, 40), (0, 0, 800, 480)] {
            let (bx, by, bw, bh) = Rotate::Cw90.map_rect(pw, rx, ry, rw, rh);
            let corners = [
                Rotate::Cw90.map_point(pw, rx, ry),
                Rotate::Cw90.map_point(pw, rx + rw - 1, ry),
                Rotate::Cw90.map_point(pw, rx, ry + rh - 1),
                Rotate::Cw90.map_point(pw, rx + rw - 1, ry + rh - 1),
            ];
            let xs: Vec<i64> = corners.iter().map(|c| c.0).collect();
            let ys: Vec<i64> = corners.iter().map(|c| c.1).collect();
            assert_eq!(bx, *xs.iter().min().unwrap());
            assert_eq!(by, *ys.iter().min().unwrap());
            assert_eq!(bx + bw - 1, *xs.iter().max().unwrap());
            assert_eq!(by + bh - 1, *ys.iter().max().unwrap());
        }
    }

    // ---- config ----------------------------------------------------------

    #[test]
    fn rotate_values_parse() {
        assert_eq!(parse_rotate("0").unwrap(), Rotate::None);
        assert_eq!(parse_rotate("90cw").unwrap(), Rotate::Cw90);
        assert_eq!(parse_rotate("  90CW \t").unwrap(), Rotate::Cw90);
        for bad in ["", "90", "cw90", "90ccw", "180", "270cw", "1", "true", "-90cw"] {
            assert!(parse_rotate(bad).is_err(), "should have rejected {bad:?}");
        }
        assert_eq!(Rotate::None.as_str(), "0");
        assert_eq!(Rotate::Cw90.as_str(), "90cw");
        assert_eq!(parse_rotate(Rotate::Cw90.as_str()).unwrap(), Rotate::Cw90);
    }

    #[test]
    fn conf_file_is_hand_parsed() {
        let (r, w) = parse_conf("rotate=90cw\n");
        assert_eq!(r, Some(Rotate::Cw90));
        assert!(w.is_empty());

        let (r, w) = parse_conf(
            "# tc-screen config\n\
             \n\
             	rotate = 90cw   # landscape-mounted DSI panel\n\
             future_key = whatever\n",
        );
        assert_eq!(r, Some(Rotate::Cw90));
        assert!(w.is_empty(), "unknown keys must stay quiet: {w:?}");

        // absent key -> no opinion
        assert_eq!(parse_conf("other=1\n").0, None);
        assert_eq!(parse_conf("").0, None);
        // explicit 0
        assert_eq!(parse_conf("rotate=0").0, Some(Rotate::None));
        // last one wins
        assert_eq!(parse_conf("rotate=0\nrotate=90cw\n").0, Some(Rotate::Cw90));
    }

    #[test]
    fn conf_file_warns_but_never_fails() {
        let (r, w) = parse_conf("rotate=sideways\n");
        assert_eq!(r, None);
        assert_eq!(w.len(), 1);
        assert!(w[0].contains("rotate"), "{w:?}");

        let (r, w) = parse_conf("this is not key=value ok\nnokeyvalue\nrotate=90cw\n");
        assert_eq!(r, Some(Rotate::Cw90));
        assert_eq!(w.len(), 1); // only the line without an '='
        assert!(w[0].contains("nokeyvalue"), "{w:?}");
    }

    #[test]
    fn env_beats_file_and_bad_values_degrade() {
        // nothing configured
        let r = resolve(None, None);
        assert_eq!((r.rotate, r.source), (Rotate::None, Source::Default));
        assert!(r.warnings.is_empty());

        // file only
        let r = resolve(Some("rotate=90cw"), None);
        assert_eq!((r.rotate, r.source), (Rotate::Cw90, Source::File));

        // env only
        let r = resolve(None, Some("90cw"));
        assert_eq!((r.rotate, r.source), (Rotate::Cw90, Source::Env));

        // env wins, both directions
        let r = resolve(Some("rotate=0"), Some("90cw"));
        assert_eq!((r.rotate, r.source), (Rotate::Cw90, Source::Env));
        let r = resolve(Some("rotate=90cw"), Some("0"));
        assert_eq!((r.rotate, r.source), (Rotate::None, Source::Env));

        // invalid env falls back to the file, with a warning
        let r = resolve(Some("rotate=90cw"), Some("upside-down"));
        assert_eq!((r.rotate, r.source), (Rotate::Cw90, Source::File));
        assert_eq!(r.warnings.len(), 1);

        // invalid env and invalid file: rotation 0, two warnings, still running
        let r = resolve(Some("rotate=nope"), Some("also-nope"));
        assert_eq!((r.rotate, r.source), (Rotate::None, Source::Default));
        assert_eq!(r.warnings.len(), 2);
    }

    // ---- the logical-coordinate contract ---------------------------------

    #[test]
    fn snapshot_dims_are_logical() {
        // The panel scans out 480x800; every externally visible dimension - the
        // snapshot `.dims` sidecar above all - must read 800x480.
        let (lw, lh) = Rotate::Cw90.logical_dims(480, 800);
        assert_eq!(snapshot::dims_string(lw as usize, lh as usize), "800,480\n32\n");
        // unrotated: unchanged behaviour
        let (lw, lh) = Rotate::None.logical_dims(1920, 1080);
        assert_eq!(snapshot::dims_string(lw as usize, lh as usize), "1920,1080\n32\n");
    }

    #[test]
    fn snapshot_reads_the_logical_shadow_verbatim() {
        // The snapshot path takes the shadow buffer, so what a consumer gets is
        // byte-identical to what the renderer drew, in logical order - no
        // rotate-back round trip and no chance of an off-by-one.
        let (lw, lh) = (6usize, 4usize);
        let shadow: Vec<u32> = (0..(lw * lh) as u32).collect();
        let (ow, oh, out) = snapshot::downsample(&shadow, lw, lh, 1);
        assert_eq!((ow, oh), (lw, lh));
        assert_eq!(out, shadow);
    }
}
