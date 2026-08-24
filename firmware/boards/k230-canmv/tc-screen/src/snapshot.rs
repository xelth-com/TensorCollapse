//! Snapshot-on-request: `/tmp/tc_snapshot.json` asks the render loop to dump
//! the current front buffer as raw BGRA.
//!
//! Everything here is pure `std` (no DRM, no libc), so the request schema, the
//! nearest-neighbour downsampler, the byte serialisation and the atomic writes
//! are all unit-testable on a non-Linux host. The only device-specific part -
//! mapping the last page-flipped dumb buffer - stays in `screen.rs`.
//!
//! Protocol, from the consuming server's point of view:
//!
//! 1. write `{"path":"/tmp/xlt_snap.bgra","scale":1}` to `/tmp/tc_snapshot.json`
//! 2. poll for `/tmp/tc_snapshot.json` to disappear - that deletion is the
//!    "done" signal, and it happens on success *and* on failure
//! 3. then read `<path>` (raw BGRA) + `<path>.dims`, or `<path>.err` if it failed

use crate::json::{self, Json};
use std::path::{Path, PathBuf};

/// Where the render loop looks for a request.
pub const REQUEST_PATH: &str = "/tmp/tc_snapshot.json";
/// Request polling period; also the worst-case latency added before the copy.
pub const POLL_MS: u64 = 100;
/// Only integer downscales 1..=4 are accepted.
pub const MAX_SCALE: u32 = 4;

/// A validated request.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Request {
    /// Absolute (or at least openable) destination for the raw BGRA blob.
    pub path: String,
    /// Integer nearest-neighbour downscale factor, 1..=4.
    pub scale: u32,
}

/// A rejected request. `path` is `Some` when we got far enough to know where an
/// `.err` file could usefully go; otherwise the caller can only log.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RequestError {
    pub path: Option<String>,
    pub message: String,
}

impl RequestError {
    fn bare(message: impl Into<String>) -> RequestError {
        RequestError { path: None, message: message.into() }
    }
    fn at(path: &str, message: impl Into<String>) -> RequestError {
        RequestError { path: Some(path.to_string()), message: message.into() }
    }
}

/// `<path>.err` - failure reason, plain text.
pub fn err_path(path: &str) -> PathBuf {
    PathBuf::from(format!("{path}.err"))
}
/// `<path>.dims` - `"<w>,<h>\n32\n"`, matching the `virtual_size` +
/// `bits_per_pixel` pair the consuming server already parses from
/// `/sys/class/graphics/fbX`.
pub fn dims_path(path: &str) -> PathBuf {
    PathBuf::from(format!("{path}.dims"))
}
/// Same-directory temp file for the atomic rename.
fn tmp_path(path: &Path) -> PathBuf {
    let mut s = path.as_os_str().to_os_string();
    s.push(".tmp");
    PathBuf::from(s)
}

/// Parse a request body. Unknown keys are ignored (forward compat).
/// `scale` may be omitted, in which case it defaults to 1.
pub fn parse_request(src: &str) -> Result<Request, RequestError> {
    let root = json::parse(src).map_err(|e| RequestError::bare(format!("invalid JSON: {e}")))?;
    if !matches!(root, Json::Obj(_)) {
        return Err(RequestError::bare("top level value must be an object"));
    }
    let path = match root.get("path") {
        None => return Err(RequestError::bare("missing \"path\"")),
        Some(v) => match v.as_str() {
            None => return Err(RequestError::bare("\"path\" must be a string")),
            Some(s) if s.is_empty() => return Err(RequestError::bare("\"path\" must not be empty")),
            Some(s) => s.to_string(),
        },
    };
    // From here on the path is usable, so failures can be reported in <path>.err.
    let scale = match root.get("scale") {
        None => 1,
        Some(v) => match v.as_i64() {
            None => return Err(RequestError::at(&path, "\"scale\" must be an integer")),
            Some(n) if n < 1 || n > MAX_SCALE as i64 => {
                return Err(RequestError::at(&path, format!("scale {n} not in 1..={MAX_SCALE}")))
            }
            Some(n) => n as u32,
        },
    };
    Ok(Request { path, scale })
}

/// Nearest-neighbour integer downscale of a `w`x`h` ARGB8888 image.
/// `out_w = w / scale`, `out_h = h / scale` (truncating), output pixel (x, y)
/// is source pixel (x*scale, y*scale). `scale == 1` is a plain row copy.
/// Returns `(out_w, out_h, pixels)`; the result is empty when the scale is
/// larger than the image.
pub fn downsample(src: &[u32], w: usize, h: usize, scale: u32) -> (usize, usize, Vec<u32>) {
    let s = scale.max(1) as usize;
    let (ow, oh) = (w / s, h / s);
    let mut out = Vec::with_capacity(ow * oh);
    if ow == 0 || oh == 0 {
        return (ow, oh, out);
    }
    if s == 1 {
        // whole-row memcpy: no per-pixel work in the common 1:1 case
        for y in 0..oh {
            out.extend_from_slice(&src[y * w..y * w + ow]);
        }
    } else {
        for y in 0..oh {
            let row = y * s * w;
            for x in 0..ow {
                out.push(src[row + x * s]);
            }
        }
    }
    (ow, oh, out)
}

/// ARGB8888 `u32`s -> raw BGRA bytes.
///
/// The framebuffer is `DRM_FORMAT_ARGB8888`, i.e. a little-endian `u32`
/// `0xAARRGGBB`, so the *bytes* in memory are already B, G, R, A. Writing each
/// pixel's little-endian bytes verbatim therefore *is* BGRA - no swizzle.
pub fn pixels_to_bgra(px: &[u32]) -> Vec<u8> {
    #[cfg(target_endian = "little")]
    {
        // Reinterpret rather than re-serialise: a `u32` slice on a little-endian
        // target is bit-for-bit the BGRA byte stream we want. `u32` has stricter
        // alignment than `u8`, so the cast direction is always sound.
        let bytes = unsafe { std::slice::from_raw_parts(px.as_ptr() as *const u8, px.len() * 4) };
        bytes.to_vec()
    }
    #[cfg(target_endian = "big")]
    {
        let mut out = Vec::with_capacity(px.len() * 4);
        for &v in px {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out
    }
}

/// Downscale + serialise in one step. Errors when the scale leaves nothing.
pub fn encode(
    src: &[u32],
    w: usize,
    h: usize,
    scale: u32,
) -> Result<(usize, usize, Vec<u8>), String> {
    let (ow, oh, px) = downsample(src, w, h, scale);
    if ow == 0 || oh == 0 {
        return Err(format!("scale {scale} is larger than the {w}x{h} framebuffer"));
    }
    Ok((ow, oh, pixels_to_bgra(&px)))
}

/// Body of `<path>.dims`: exactly `"<w>,<h>\n32\n"`.
pub fn dims_string(w: usize, h: usize) -> String {
    format!("{w},{h}\n32\n")
}

/// Write-to-temp + rename, so a reader never sees a partial file. The temp file
/// is removed on failure.
pub fn write_atomic(path: &Path, data: &[u8]) -> std::io::Result<()> {
    let tmp = tmp_path(path);
    if let Err(e) = std::fs::write(&tmp, data) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    if let Err(e) = std::fs::rename(&tmp, path) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    Ok(())
}

/// Best effort `<path>.err`. Never panics, never propagates.
pub fn write_err(path: &str, message: &str) {
    let _ = std::fs::write(err_path(path), format!("{message}\n"));
}

/// Encode `src` per `req` and publish `<path>` + `<path>.dims` atomically.
/// Any stale `<path>.err` from a previous attempt is removed first.
/// Returns the output dimensions.
pub fn deliver(src: &[u32], w: usize, h: usize, req: &Request) -> Result<(usize, usize), String> {
    let _ = std::fs::remove_file(err_path(&req.path));
    let (ow, oh, bytes) = encode(src, w, h, req.scale)?;
    let out = PathBuf::from(&req.path);
    write_atomic(&out, &bytes).map_err(|e| format!("writing {}: {e}", req.path))?;
    let dims = dims_path(&req.path);
    write_atomic(&dims, dims_string(ow, oh).as_bytes())
        .map_err(|e| format!("writing {}: {e}", dims.display()))?;
    Ok((ow, oh))
}

#[cfg(test)]
mod tests {
    use super::*;

    // ---- request schema -------------------------------------------------
    #[test]
    fn valid_requests() {
        let r = parse_request(r#"{"path":"/tmp/xlt_snap.bgra","scale":1}"#).unwrap();
        assert_eq!(r, Request { path: "/tmp/xlt_snap.bgra".into(), scale: 1 });
        for s in 1..=MAX_SCALE {
            let src = format!(r#"{{"path":"/tmp/a.bgra","scale":{s}}}"#);
            assert_eq!(parse_request(&src).unwrap().scale, s);
        }
        // scale is optional and defaults to 1; unknown keys are ignored
        let r = parse_request(r#"{"path":"/tmp/a.bgra","future":[1,2]}"#).unwrap();
        assert_eq!(r.scale, 1);
    }

    #[test]
    fn invalid_requests_without_a_usable_path() {
        for bad in [
            "",
            "not json",
            "{",
            "[]",
            "{}",
            r#"{"scale":2}"#,
            r#"{"path":123,"scale":1}"#,
            r#"{"path":"","scale":1}"#,
        ] {
            let e = parse_request(bad).unwrap_err();
            assert!(e.path.is_none(), "{bad:?} should not yield an .err path");
            assert!(!e.message.is_empty());
        }
    }

    #[test]
    fn scale_bounds_are_reported_at_the_path() {
        for bad in ["0", "-1", "5", "100", "2.5", "\"2\"", "null"] {
            let src = format!(r#"{{"path":"/tmp/a.bgra","scale":{bad}}}"#);
            let e = parse_request(&src).unwrap_err();
            assert_eq!(e.path.as_deref(), Some("/tmp/a.bgra"), "for scale {bad}");
        }
    }

    // ---- downsampling ----------------------------------------------------
    /// 7x5 ramp: pixel value == y*100 + x, so a sample proves its coordinates.
    fn ramp(w: usize, h: usize) -> Vec<u32> {
        (0..h).flat_map(|y| (0..w).map(move |x| (y * 100 + x) as u32)).collect()
    }

    #[test]
    fn scale_one_is_the_identity() {
        let src = ramp(7, 5);
        let (w, h, out) = downsample(&src, 7, 5, 1);
        assert_eq!((w, h), (7, 5));
        assert_eq!(out, src);
    }

    #[test]
    fn non_divisible_dims_truncate() {
        // 7x5 @ scale 2 -> 3x2, sampling (0,0) (2,0) (4,0) / (0,2) (2,2) (4,2)
        let src = ramp(7, 5);
        let (w, h, out) = downsample(&src, 7, 5, 2);
        assert_eq!((w, h), (3, 2));
        assert_eq!(out, vec![0, 2, 4, 200, 202, 204]);
    }

    #[test]
    fn scales_three_and_four() {
        let src = ramp(13, 9);
        let (w, h, out) = downsample(&src, 13, 9, 3);
        assert_eq!((w, h), (4, 3));
        assert_eq!(out, vec![0, 3, 6, 9, 300, 303, 306, 309, 600, 603, 606, 609]);

        let (w, h, out) = downsample(&src, 13, 9, 4);
        assert_eq!((w, h), (3, 2));
        assert_eq!(out, vec![0, 4, 8, 400, 404, 408]);
    }

    #[test]
    fn scale_larger_than_the_image_yields_nothing() {
        let src = ramp(3, 3);
        let (w, h, out) = downsample(&src, 3, 3, 4);
        assert_eq!((w, h, out.len()), (0, 0, 0));
        assert!(encode(&src, 3, 3, 4).is_err());
    }

    // ---- byte order ------------------------------------------------------
    #[test]
    fn argb_u32_serialises_as_bgra_bytes() {
        // 0xAARRGGBB = FF E0 40 10 -> B=0x10, G=0x40, R=0xE0, A=0xFF
        assert_eq!(pixels_to_bgra(&[0xFFE0_4010]), vec![0x10, 0x40, 0xE0, 0xFF]);
        assert_eq!(
            pixels_to_bgra(&[0xFF00_0000, 0xFFFF_FFFF]),
            vec![0x00, 0x00, 0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF]
        );
        // 4 bytes per pixel, row major, no header
        let src = ramp(7, 5);
        let (w, h, bytes) = encode(&src, 7, 5, 2).unwrap();
        assert_eq!(bytes.len(), w * h * 4);
        assert_eq!(&bytes[..4], &0u32.to_le_bytes()[..]); // first output pixel = src (0,0)
        assert_eq!(&bytes[4..8], &2u32.to_le_bytes()[..]); // second = src (2,0)
    }

    // ---- dims ------------------------------------------------------------
    #[test]
    fn dims_string_matches_the_sysfs_shape() {
        assert_eq!(dims_string(1920, 1080), "1920,1080\n32\n");
        assert_eq!(dims_string(480, 270), "480,270\n32\n");
    }

    // ---- end-to-end file publishing --------------------------------------
    #[test]
    fn deliver_writes_blob_and_dims_and_clears_stale_err() {
        let dir = std::env::temp_dir().join("tc_snapshot_test");
        let _ = std::fs::create_dir_all(&dir);
        let path = dir.join("snap.bgra").to_string_lossy().into_owned();
        std::fs::write(err_path(&path), "stale failure\n").unwrap();

        let src = ramp(7, 5);
        let req = Request { path: path.clone(), scale: 2 };
        let (w, h) = deliver(&src, 7, 5, &req).unwrap();
        assert_eq!((w, h), (3, 2));

        let blob = std::fs::read(&path).unwrap();
        assert_eq!(blob.len(), 3 * 2 * 4);
        assert_eq!(&blob[..4], &0u32.to_le_bytes()[..]);
        assert_eq!(&blob[4..8], &2u32.to_le_bytes()[..]);
        assert_eq!(std::fs::read_to_string(dims_path(&path)).unwrap(), "3,2\n32\n");
        assert!(!err_path(&path).exists(), "stale .err must be removed");
        assert!(!tmp_path(Path::new(&path)).exists(), "temp file must not survive");

        let _ = std::fs::remove_dir_all(&dir);
    }
}
