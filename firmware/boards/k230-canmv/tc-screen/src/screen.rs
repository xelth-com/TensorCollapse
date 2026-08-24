//! Linux/DRM side of tc-k230-screen: modeset, the legacy status panel, the
//! file-driven marker mode, raw-BGRA sequence playback and snapshot-on-request.
//! All of the pure geometry lives in `motion.rs`, all of the schema handling in
//! `config.rs`, the playback policy in `play.rs`, the snapshot encoding in
//! `snapshot.rs` and the display rotation in `rotate.rs`, so this file is only
//! plumbing.
//!
//! Everything below renders in **logical** coordinates (`w` x `h`). With
//! `rotate=0` the logical canvas *is* the dumb buffer and nothing is copied;
//! with `rotate=90cw` it is a per-buffer shadow `Vec<u32>` whose dirty rect is
//! rotate-blitted into the physical scanout right before `evict_cache()`.
//! See `rotate.rs` for the mapping and README-marker.md for the contract.

use tc_screen::config::{format_color, Config, Pattern};
use tc_screen::motion::{
    fiducial_outer_origins, position, state_json, visible, FID_BORDER, FID_OUTER, FID_WHITE,
};
use tc_screen::play::{self, PlayConfig, Step};
use tc_screen::rotate::{self, Rotate};
use tc_screen::snapshot;
use drm::control::dumbbuffer::DumbBuffer;
use drm::control::{connector, ClipRect, Device as ControlDevice};
use drm::Device;
use std::os::fd::{AsFd, BorrowedFd};
use std::path::Path;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub const CONFIG_PATH: &str = "/tmp/tc_marker.json";
pub const STATE_PATH: &str = "/tmp/tc_marker_state.json";
pub const STATE_TMP_PATH: &str = "/tmp/.tc_marker_state.tmp";
const CONFIG_POLL: Duration = Duration::from_millis(200);
const MARKER_FRAME: Duration = Duration::from_millis(33); // ~30 fps
const LEGACY_FRAME: Duration = Duration::from_millis(500);
/// Snapshot requests are polled this often in *both* modes: every marker frame
/// (~33 ms) is already faster than this, and the 500 ms legacy sleep is sliced
/// into chunks of it. Worst-case latency before the copy starts is one period.
const SNAPSHOT_POLL: Duration = Duration::from_millis(snapshot::POLL_MS);
/// `/tmp/tc_play.json` is polled this often in every mode - including *inside*
/// a playback wait, so deleting it aborts back to the panel within one period.
const PLAY_POLL: Duration = Duration::from_millis(play::POLL_MS);

struct Card(std::fs::File);
impl AsFd for Card {
    fn as_fd(&self) -> BorrowedFd<'_> {
        self.0.as_fd()
    }
}
impl Device for Card {}
impl ControlDevice for Card {}

const BG: u32 = 0xFF10141C; // dark slate
const FG: u32 = 0xFFE8E8F0;
const BLACK: u32 = 0xFF000000;
const WHITE: u32 = 0xFFFFFFFF;
const BAR_COLORS: [u32; 7] = [
    0xFFFFFFFF, 0xFFFFE000, 0xFF00E0E0, 0xFF00C840, 0xFFE000E0, 0xFFE02020, 0xFF2040E0,
];

/// CLOCK_MONOTONIC in ns - the same clock the consuming process must read, so
/// its capture timestamps and our per-frame ground truth are directly comparable.
pub fn monotonic_ns() -> u64 {
    let mut ts = libc::timespec { tv_sec: 0, tv_nsec: 0 };
    unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) };
    ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
}

/// Evict CPU caches by streaming through a scratch buffer, so that dirty
/// framebuffer lines reach DRAM before the VO DMA scans them out.
/// (canaan-drm maps dumb buffers cacheable; Zicbom user cbo.* traps SIGILL;
/// DIRTYFB is a no-op in this kernel - measured, not guessed.)
fn evict_cache(scratch: &mut [u64]) {
    // READ sweep: streaming *writes* bypass allocation on T-Head cores, so a
    // write sweep evicts nothing; reads must allocate, forcing dirty fb lines out.
    let mut acc = 0u64;
    for v in scratch.iter() {
        acc = acc.wrapping_add(unsafe { std::ptr::read_volatile(v) });
    }
    std::sync::atomic::fence(std::sync::atomic::Ordering::SeqCst);
    if acc == 0xDEAD_BEEF_DEAD_BEEF {
        println!("{acc}");
    } // keep the loop alive
}

fn fill(buf: &mut [u32], w: usize, x: usize, y: usize, rw: usize, rh: usize, c: u32) {
    for row in y..y + rh {
        let o = row * w + x;
        buf[o..o + rw].fill(c);
    }
}

/// Clipped rectangle fill - marker/fiducial rects are already on screen, but a
/// caller mistake must never panic a running display.
fn fill_clipped(buf: &mut [u32], w: usize, h: usize, x: i64, y: i64, rw: i64, rh: i64, c: u32) {
    let x0 = x.max(0);
    let y0 = y.max(0);
    let x1 = (x + rw).min(w as i64);
    let y1 = (y + rh).min(h as i64);
    if x1 <= x0 || y1 <= y0 {
        return;
    }
    fill(
        buf,
        w,
        x0 as usize,
        y0 as usize,
        (x1 - x0) as usize,
        (y1 - y0) as usize,
        c,
    );
}

/// Draw thick block letters "TC" using rectangles only.
fn draw_logo(buf: &mut [u32], w: usize, ox: usize, oy: usize, s: usize) {
    // T
    fill(buf, w, ox, oy, 5 * s, s, FG);
    fill(buf, w, ox + 2 * s, oy, s, 5 * s, FG);
    // C
    let cx = ox + 7 * s;
    fill(buf, w, cx, oy, 4 * s, s, FG);
    fill(buf, w, cx, oy, s, 5 * s, FG);
    fill(buf, w, cx, oy + 4 * s, 4 * s, s, FG);
}

#[derive(Clone, Copy)]
struct Rect {
    x: i64,
    y: i64,
    w: i64,
    h: i64,
}

impl Rect {
    /// Bounding box of two rects. Used to fold a frame's individual repaints
    /// into the one logical rect the rotate-blit has to push.
    fn union(a: Rect, b: Rect) -> Rect {
        let x = a.x.min(b.x);
        let y = a.y.min(b.y);
        let x1 = (a.x + a.w).max(b.x + b.w);
        let y1 = (a.y + a.h).max(b.y + b.h);
        Rect { x, y, w: x1 - x, h: y1 - y }
    }
}

/// Accumulate a frame's dirty logical rect. `None` means "nothing drawn yet".
fn grow(acc: &mut Option<Rect>, r: Rect) {
    *acc = Some(match acc.take() {
        None => r,
        Some(a) => Rect::union(a, r),
    });
}

/// The panel's two coordinate systems.
///
/// `pw` x `ph` is what the CRTC scans out (the dumb-buffer size). `w` x `h` is
/// the logical canvas everything else - rendering, the marker/play configs,
/// the ground-truth state lines and the snapshot protocol - is expressed in.
/// They are identical unless `rot` is rotated, in which case they are swapped.
#[derive(Clone, Copy)]
struct Geom {
    rot: Rotate,
    pw: usize,
    ph: usize,
    w: usize,
    h: usize,
}

impl Geom {
    /// The whole logical canvas: the dirty rect of a full repaint.
    fn full(&self) -> Rect {
        Rect { x: 0, y: 0, w: self.w as i64, h: self.h as i64 }
    }
}

/// Draw one frame into dumb buffer `idx` through a *logical* pixel buffer, then
/// push the dirtied logical rect to the physical scanout buffer.
///
/// Unrotated this is exactly the legacy path: `f` writes straight into the
/// mapped dumb buffer and nothing is copied (the returned rect is ignored).
/// Rotated, `f` writes into that buffer's logical shadow and only the rect it
/// reports is rotate-blitted. Either way the caller still owes the mandatory
/// `evict_cache()` before the flip.
fn draw_into(
    card: &Card,
    bufs: &mut [(DumbBuffer, drm::control::framebuffer::Handle)],
    shadow: &mut [Vec<u32>],
    idx: usize,
    g: &Geom,
    f: impl FnOnce(&mut [u32]) -> Rect,
) {
    if !g.rot.is_rotated() {
        let (db, _) = &mut bufs[idx];
        let mut map = card.map_dumb_buffer(db).expect("map");
        let px: &mut [u32] = unsafe {
            std::slice::from_raw_parts_mut(map.as_mut().as_mut_ptr() as *mut u32, g.w * g.h)
        };
        let _ = f(px);
        return;
    }
    let dirty = f(&mut shadow[idx]);
    let (db, _) = &mut bufs[idx];
    let mut map = card.map_dumb_buffer(db).expect("map");
    let dst: &mut [u32] = unsafe {
        std::slice::from_raw_parts_mut(map.as_mut().as_mut_ptr() as *mut u32, g.pw * g.ph)
    };
    rotate::blit(
        g.rot, dst, g.pw, g.ph, &shadow[idx], g.w, g.h, dirty.x, dirty.y, dirty.w, dirty.h,
    );
}

/// What each of the two dumb buffers currently holds, so a marker frame only
/// has to repaint the area it dirtied instead of the whole 8 MB surface.
struct BufState {
    needs_full: bool,
    last: Option<Rect>,
}

fn draw_fiducials(px: &mut [u32], w: usize, h: usize) {
    for (ox, oy) in fiducial_outer_origins(w as i64, h as i64) {
        fill_clipped(px, w, h, ox, oy, FID_OUTER, FID_OUTER, BLACK);
        fill_clipped(
            px,
            w,
            h,
            ox + FID_BORDER,
            oy + FID_BORDER,
            FID_WHITE,
            FID_WHITE,
            WHITE,
        );
    }
}

fn draw_marker(px: &mut [u32], w: usize, h: usize, r: Rect, color: u32, pattern: Pattern) {
    let argb = 0xFF00_0000 | (color & 0x00FF_FFFF);
    match pattern {
        Pattern::Solid => fill_clipped(px, w, h, r.x, r.y, r.w, r.h, argb),
        Pattern::Checker => {
            // 2x2 cells; the odd pixel of an odd size goes to the far cells.
            let a = r.w / 2;
            let b = r.w - a;
            let c = r.h / 2;
            let d = r.h - c;
            fill_clipped(px, w, h, r.x, r.y, a, c, argb);
            fill_clipped(px, w, h, r.x + a, r.y, b, c, BLACK);
            fill_clipped(px, w, h, r.x, r.y + c, a, d, BLACK);
            fill_clipped(px, w, h, r.x + a, r.y + c, b, d, argb);
        }
    }
}

/// mtime+len signature of the config file; `None` when it does not exist.
fn config_sig(path: &str) -> Option<(u128, u64)> {
    let md = std::fs::metadata(path).ok()?;
    let mtime = md
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    Some((mtime, md.len()))
}

/// Cheap existence probe on the request file (one `stat` per poll).
fn snapshot_pending() -> bool {
    std::fs::metadata(snapshot::REQUEST_PATH).is_ok()
}

/// Serve one `/tmp/tc_snapshot.json` request from the current *front* buffer -
/// the last frame we page-flipped. We drew it ourselves through the same
/// CPU-cached mapping, so reading it straight back is coherent; no threads and
/// no extra copy of the scanout path are involved.
///
/// The delivered image is always **logical**, so external automation never
/// learns that rotation exists. Rotated, that means reading the logical shadow
/// buffer rather than the dumb buffer: it is exactly the frame the renderer
/// drew, so no rotate-back round trip and no chance of an off-by-one.
///
/// The request file is deleted on every path (success, bad request, I/O error):
/// that deletion is the requester's "done" signal.
fn service_snapshot(
    card: &Card,
    bufs: &mut [(DumbBuffer, drm::control::framebuffer::Handle)],
    shadow: &[Vec<u32>],
    g: &Geom,
    idx: usize,
) {
    let (w, h) = (g.w, g.h);
    let body = match std::fs::read_to_string(snapshot::REQUEST_PATH) {
        Ok(s) => s,
        Err(e) => {
            // vanished or unreadable between the stat and the read
            println!("TC_SNAPSHOT BAD_REQUEST (reading {}: {e})", snapshot::REQUEST_PATH);
            let _ = std::fs::remove_file(snapshot::REQUEST_PATH);
            return;
        }
    };
    match snapshot::parse_request(&body) {
        Err(e) => {
            if let Some(p) = e.path.as_deref() {
                snapshot::write_err(p, &e.message);
            }
            println!("TC_SNAPSHOT BAD_REQUEST ({})", e.message);
        }
        Ok(req) => {
            let t0 = Instant::now();
            let delivered = if g.rot.is_rotated() {
                snapshot::deliver(&shadow[idx], w, h, &req)
            } else {
                let (db, _) = &mut bufs[idx];
                let mut map = card.map_dumb_buffer(db).expect("map");
                let px: &[u32] = unsafe {
                    std::slice::from_raw_parts(map.as_mut().as_ptr() as *const u32, w * h)
                };
                snapshot::deliver(px, w, h, &req)
            };
            match delivered {
                Ok((ow, oh)) => println!(
                    "TC_SNAPSHOT OK {} {}x{} scale={} in {} ms",
                    req.path,
                    ow,
                    oh,
                    req.scale,
                    t0.elapsed().as_millis()
                ),
                Err(m) => {
                    snapshot::write_err(&req.path, &m);
                    println!("TC_SNAPSHOT FAIL ({m})");
                }
            }
        }
    }
    let _ = std::fs::remove_file(snapshot::REQUEST_PATH);
}

// ---------------------------------------------------------------------------
// raw-BGRA sequence playback (/tmp/tc_play.json)
// ---------------------------------------------------------------------------

/// Why `run_play` handed the screen back.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum PlayExit {
    /// Nothing was displayed (no usable `frame_0001.bgra` yet). The panel keeps
    /// running and we retry on every poll, so a late-arriving run directory
    /// starts playing by itself.
    Idle,
    /// A non-looping sequence played to its end; do not restart it until the
    /// config file changes.
    Finished,
    /// `/tmp/tc_play.json` disappeared mid-playback.
    ConfigGone,
    /// `/tmp/tc_play.json` was rewritten; reload and restart from frame 1.
    ConfigChanged,
}

/// Read exactly `buf.len() * 4` bytes of raw BGRA into `buf`.
///
/// The file is the byte image of a little-endian ARGB8888 `u32` buffer (exactly
/// what a snapshot writes), so on a little-endian target the bytes land in
/// `buf` with no swizzle. `buf` is a `u32` slice, hence 4-byte aligned, so the
/// byte view is always sound. A short or unreadable file is an error and the
/// caller treats it as end-of-sequence.
#[cfg(target_endian = "little")]
fn read_frame(path: &Path, buf: &mut [u32]) -> std::io::Result<()> {
    use std::io::Read;
    let mut f = std::fs::File::open(path)?;
    let bytes =
        unsafe { std::slice::from_raw_parts_mut(buf.as_mut_ptr() as *mut u8, buf.len() * 4) };
    f.read_exact(bytes)?;
    Ok(())
}

/// Copy a `sw`x`sh` image into `dst` at `(ox, oy)`, clipped to the screen so an
/// oversized frame is cropped instead of panicking.
fn blit(dst: &mut [u32], dw: usize, dh: usize, src: &[u32], sw: i64, sh: i64, ox: i64, oy: i64) {
    let x0 = ox.max(0);
    let y0 = oy.max(0);
    let x1 = (ox + sw).min(dw as i64);
    let y1 = (oy + sh).min(dh as i64);
    if x1 <= x0 || y1 <= y0 {
        return;
    }
    let run = (x1 - x0) as usize;
    let sx = (x0 - ox) as usize;
    for y in y0..y1 {
        let so = (y - oy) as usize * sw as usize + sx;
        let d0 = y as usize * dw + x0 as usize;
        dst[d0..d0 + run].copy_from_slice(&src[so..so + run]);
    }
}

/// Play `<dir>/frame_0001.bgra`, `frame_0002.bgra`, ... 1:1 and centred, on an
/// absolute `t0 + n/fps` schedule read from CLOCK_MONOTONIC, until the sequence
/// ends or the config file is removed/changed. Blocks the caller's render loop;
/// snapshot requests are still served at every frame boundary and inside every
/// wait slice, so they capture whatever frame is currently on screen.
#[allow(clippy::too_many_arguments)]
fn run_play(
    card: &Card,
    bufs: &mut [(DumbBuffer, drm::control::framebuffer::Handle)],
    shadow: &mut [Vec<u32>],
    bstate: &mut [BufState; 2],
    scratch: &mut [u64],
    crtc: drm::control::crtc::Handle,
    conn: connector::Handle,
    mode: drm::control::Mode,
    g: &Geom,
    t: &mut usize,
    single: bool,
    cfg: &PlayConfig,
    sig: Option<(u128, u64)>,
) -> PlayExit {
    // Frames are logical: `w`/`h` here are the logical canvas, so a 800x480
    // sequence centres on the logical 800x480 panel exactly as it would on an
    // unrotated screen of the same size.
    let (w, h) = (g.w, g.h);
    let (ox, oy) = play::center_origin(w as i64, h as i64, cfg.w, cfg.h);
    let bg_argb = 0xFF00_0000 | (cfg.bg & 0x00FF_FFFF);
    let mut fbuf = vec![0u32; (cfg.w * cfg.h) as usize];
    // Frames are all the same size and in the same place, so the background
    // only has to be painted once per dumb buffer.
    let mut bg_done = [false, false];
    let mut front: Option<usize> = None;
    let mut shown = 0u64; // frames displayed, loops included
    let mut next = 1u32; // 1-based frame number we want next
    let mut logged_bad = false;
    let t0 = monotonic_ns();

    let exit = 'play: loop {
        // ---- wait for this frame's absolute slot ----------------------------
        let target = play::frame_target_ns(t0, shown, cfg.fps);
        loop {
            if let Some(f) = front {
                if snapshot_pending() {
                    service_snapshot(card, bufs, shadow, g, f);
                }
            }
            match config_sig(play::CONFIG_PATH) {
                None => break 'play PlayExit::ConfigGone,
                now if now != sig => break 'play PlayExit::ConfigChanged,
                _ => {}
            }
            match play::sleep_slice_ns(monotonic_ns(), target, play::POLL_MS * 1_000_000) {
                None => break,
                Some(ns) => std::thread::sleep(Duration::from_nanos(ns)),
            }
        }

        // ---- fetch the frame ------------------------------------------------
        let path = play::frame_path(&cfg.dir, next);
        let len = std::fs::metadata(&path).ok().map(|m| m.len());
        let mut ok = matches!(len, Some(l) if play::frame_ok(l, cfg.w, cfg.h));
        if let Some(l) = len {
            if !ok && !logged_bad {
                logged_bad = true;
                println!(
                    "TC_PLAY BAD_FRAME {} ({l} bytes, want {}); treating as end of sequence",
                    path.display(),
                    play::frame_bytes(cfg.w, cfg.h)
                );
            }
        }
        if ok {
            if let Err(e) = read_frame(&path, &mut fbuf) {
                if !logged_bad {
                    logged_bad = true;
                    println!(
                        "TC_PLAY READ_ERR {} ({e}); treating as end of sequence",
                        path.display()
                    );
                }
                ok = false;
            }
        }
        match play::step(next, ok, cfg.looping) {
            Step::End => {
                break 'play if shown == 0 { PlayExit::Idle } else { PlayExit::Finished };
            }
            // A wrap does not consume a schedule slot: retry immediately at the
            // same target with frame 1.
            Step::Show(n) if n != next => {
                next = n;
                continue;
            }
            Step::Show(_) => {}
        }

        // ---- draw + present ---------------------------------------------------
        let back = if single { 0 } else { (*t + 1) % 2 };
        draw_into(card, bufs, shadow, back, g, |px| {
            // The background only has to be painted once per buffer (every
            // frame is the same size in the same place), but that first paint
            // is what makes the whole buffer dirty.
            let dirty = if !bg_done[back] {
                px.fill(bg_argb);
                bg_done[back] = true;
                g.full()
            } else {
                Rect { x: ox, y: oy, w: cfg.w, h: cfg.h }
            };
            blit(px, w, h, &fbuf, cfg.w, cfg.h, ox, oy);
            dirty
        });
        evict_cache(scratch);
        let fb = bufs[back].1;
        let _ = card.dirty_framebuffer(fb, &[ClipRect::new(0, 0, g.pw as u16, g.ph as u16)]);
        if let Err(e) = card.page_flip(crtc, fb, drm::control::PageFlipFlags::empty(), None) {
            if shown < 3 {
                println!("page_flip err: {e}; falling back to set_crtc");
            }
            let _ = card.set_crtc(crtc, Some(fb), (0, 0), &[conn], Some(mode));
        }
        // Ground truth is stamped *after* the flip. The panel quantises the
        // flip to its own vsync grid, so t_ns - not the nominal schedule - is
        // what a consumer must correlate against.
        let t_ns = monotonic_ns();
        shown += 1;
        let line = play::state_json(shown, t_ns, &play::frame_name(next));
        let _ = snapshot::write_atomic(Path::new(play::STATE_PATH), line.as_bytes());
        front = Some(back);
        *t += 1;
        next += 1;

        if snapshot_pending() {
            service_snapshot(card, bufs, shadow, g, back);
        }
    };

    // Whatever we painted has to be fully overdrawn by the next panel/marker frame.
    if shown > 0 {
        for b in bstate.iter_mut() {
            b.needs_full = true;
            b.last = None;
        }
    }
    exit
}

fn write_state(line: &str) {
    // write-to-temp + atomic rename on the same filesystem: a reader either
    // sees the previous frame's file or this one, never a partial line.
    if std::fs::write(STATE_TMP_PATH, line).is_ok() {
        let _ = std::fs::rename(STATE_TMP_PATH, STATE_PATH);
    }
}

pub fn run() {
    let card = match std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open("/dev/dri/card0")
    {
        Ok(f) => Card(f),
        Err(e) => {
            println!("TC_SCREEN HEADLESS no-drm ({e})");
            return;
        }
    };
    let res = card.resource_handles().expect("resources");
    let mut target = None;
    for &ch in res.connectors() {
        let info = card.get_connector(ch, true).expect("connector");
        if info.state() == connector::State::Connected && !info.modes().is_empty() {
            target = Some(info);
            break;
        }
    }
    let Some(conn) = target else {
        println!("TC_SCREEN HEADLESS no-display");
        return;
    };
    // prefer 1920x1080, else the first (preferred) mode
    let mode = *conn
        .modes()
        .iter()
        .find(|m| m.size() == (1920, 1080))
        .unwrap_or(&conn.modes()[0]);
    let (pw, ph) = (mode.size().0 as usize, mode.size().1 as usize);

    // ---- rotation ---------------------------------------------------------
    // Read once, at startup: /etc/tc-screen.conf, overridden by TC_ROTATE.
    // A bad value is a warning, never a startup failure - a sideways screen is
    // better than a blank one.
    let conf_src = std::fs::read_to_string(rotate::CONF_PATH).ok();
    let env_src = std::env::var(rotate::ENV_VAR).ok();
    let resolved = rotate::resolve(conf_src.as_deref(), env_src.as_deref());
    for m in &resolved.warnings {
        println!("TC_ROTATE WARN ({m})");
    }
    let (lw, lh) = resolved.rotate.logical_dims(pw as i64, ph as i64);
    let g = Geom { rot: resolved.rotate, pw, ph, w: lw as usize, h: lh as usize };
    // From here on `w`/`h` are the LOGICAL canvas: every config, every state
    // line and every snapshot is expressed in it.
    let (w, h) = (g.w, g.h);
    println!(
        "TC_SCREEN DISPLAY {:?} {}x{} rotate={} (from {}) logical {}x{}",
        conn.interface(),
        pw,
        ph,
        g.rot.as_str(),
        resolved.source.as_str(),
        w,
        h
    );

    let crtc = *card.resource_handles().unwrap().crtcs().first().expect("crtc");

    // double buffering: draw into the back buffer, then page-flip
    let mut bufs = Vec::new();
    for _ in 0..2 {
        let db = card
            .create_dumb_buffer((pw as u32, ph as u32), drm::buffer::DrmFourcc::Argb8888, 32)
            .expect("dumb buffer");
        let fb = card.add_framebuffer(&db, 32, 32).expect("framebuffer");
        bufs.push((db, fb));
    }

    // One logical shadow per dumb buffer, so the incremental-repaint history of
    // a buffer and its shadow stay in lockstep. Empty (and never touched) when
    // rotate=0: that path allocates nothing and copies nothing.
    let mut shadow: Vec<Vec<u32>> = if g.rot.is_rotated() {
        vec![vec![0u32; w * h]; 2]
    } else {
        Vec::new()
    };

    let s = w / 40;
    let bw = w / BAR_COLORS.len();
    let paint_static = |px: &mut [u32]| {
        px.fill(BG);
        draw_logo(px, w, w / 2 - 6 * s, h / 3, s);
        for (i, c) in BAR_COLORS.iter().enumerate() {
            fill(px, w, i * bw, h - h / 12, bw, h / 12, *c);
        }
    };
    let evict_mb: usize = std::env::var("TC_EVICT_MB")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(16);
    let mut scratch = vec![1u64; evict_mb * 1024 * 1024 / 8]; // read-sweep, >> L1D+L2
    for i in 0..bufs.len() {
        draw_into(&card, &mut bufs, &mut shadow, i, &g, |px| {
            paint_static(px);
            g.full()
        });
        evict_cache(&mut scratch);
    }

    card.set_crtc(crtc, Some(bufs[0].1), (0, 0), &[conn.handle()], Some(mode))
        .expect("set_crtc");
    println!("TC_SCREEN UP");

    let track_y = h - h / 12 - h / 30 - 4;
    let bs = h / 40;
    let n = w / bs - 2;
    let mut t = 0usize;
    let single = std::env::var("TC_SINGLE").is_ok();

    // marker-mode state
    let mut cfg: Option<Config> = None;
    let mut sig: Option<(u128, u64)> = None;
    // start one period in the past so the first poll happens immediately
    // (checked: Instant - Duration panics on underflow early after boot)
    let mut last_poll = Instant::now().checked_sub(CONFIG_POLL).unwrap_or_else(Instant::now);
    let mut bstate = [
        BufState { needs_full: true, last: None },
        BufState { needs_full: true, last: None },
    ];
    let mut dist = 0.0f64; // px travelled along the configured path
    let mut marker_start = Instant::now();
    let mut frame = 0u64;
    let mut last_tick = Instant::now();

    // play-mode state
    let mut play_cfg: Option<PlayConfig> = None;
    let mut play_sig: Option<(u128, u64)> = None;
    // A non-looping sequence that reached its end: stay on the panel until the
    // config file changes, instead of replaying it forever.
    let mut play_done = false;
    let mut last_play_poll = Instant::now().checked_sub(PLAY_POLL).unwrap_or_else(Instant::now);

    loop {
        let frame_start = Instant::now();

        // ---- play poll (mtime + size, every 100 ms) -------------------------
        // Play wins over marker: while a playable sequence is configured the
        // marker/legacy frame below never runs.
        if frame_start.duration_since(last_play_poll) >= PLAY_POLL {
            last_play_poll = frame_start;
            let now_sig = config_sig(play::CONFIG_PATH);
            if now_sig != play_sig {
                play_sig = now_sig;
                play_done = false;
                match now_sig {
                    None => {
                        if play_cfg.take().is_some() {
                            println!("TC_PLAY OFF (config removed)");
                            for b in bstate.iter_mut() {
                                b.needs_full = true;
                                b.last = None;
                            }
                        }
                    }
                    Some(_) => match std::fs::read_to_string(play::CONFIG_PATH)
                        .map_err(|e| e.to_string())
                        .and_then(|src| play::parse(&src))
                    {
                        Ok((pc, warnings)) => {
                            for m in &warnings {
                                println!("TC_PLAY WARN ({m})");
                            }
                            println!(
                                "TC_PLAY ON dir={} {}x{} fps={} loop={} bg={}",
                                pc.dir,
                                pc.w,
                                pc.h,
                                pc.fps,
                                pc.looping,
                                format_color(pc.bg)
                            );
                            play_cfg = Some(pc);
                        }
                        Err(e) => {
                            // Once per config change, same policy as the marker.
                            println!("TC_PLAY BAD_CONFIG ({e}); keeping last good config");
                        }
                    },
                }
            }
        }

        if let Some(pc) = play_cfg.clone() {
            if !play_done {
                let exit = run_play(
                    &card,
                    &mut bufs,
                    &mut shadow,
                    &mut bstate,
                    &mut scratch,
                    crtc,
                    conn.handle(),
                    mode,
                    &g,
                    &mut t,
                    single,
                    &pc,
                    play_sig,
                );
                // playback blocked for a while; do not charge that to marker dt
                last_tick = Instant::now();
                match exit {
                    PlayExit::ConfigGone => {
                        println!("TC_PLAY ABORT (config removed, panel restored)");
                        play_cfg = None;
                        play_sig = None;
                    }
                    PlayExit::ConfigChanged => {
                        println!("TC_PLAY RELOAD (config changed, restarting from frame 1)");
                        play_sig = None;
                        last_play_poll =
                            frame_start.checked_sub(PLAY_POLL).unwrap_or(frame_start);
                        continue;
                    }
                    PlayExit::Finished => {
                        println!("TC_PLAY END (sequence finished, panel restored)");
                        play_done = true;
                    }
                    // No frame_0001.bgra yet: fall through to the panel and keep
                    // re-checking, so a late-arriving run directory starts itself.
                    PlayExit::Idle => {}
                }
            }
        }

        // ---- config poll (mtime + size, every 200 ms) -----------------------
        if frame_start.duration_since(last_poll) >= CONFIG_POLL {
            last_poll = frame_start;
            let now_sig = config_sig(CONFIG_PATH);
            if now_sig != sig {
                sig = now_sig;
                match now_sig {
                    None => {
                        if cfg.is_some() {
                            println!("TC_MARKER OFF (config removed, legacy panel restored)");
                            cfg = None;
                            for b in bstate.iter_mut() {
                                b.needs_full = true;
                                b.last = None;
                            }
                            t = 0;
                        }
                    }
                    Some(_) => match std::fs::read_to_string(CONFIG_PATH)
                        .map_err(|e| e.to_string())
                        .and_then(|src| Config::parse(&src, w as i64, h as i64))
                    {
                        Ok(newc) => {
                            println!(
                                "TC_MARKER ON mode={:?} size={} color={} speed={} blink_ms={} pattern={:?} fiducials={} bg={}",
                                newc.mode,
                                newc.size,
                                format_color(newc.color),
                                newc.speed_px_s,
                                newc.blink_ms,
                                newc.pattern,
                                newc.fiducials,
                                format_color(newc.bg)
                            );
                            let entering = cfg.is_none();
                            cfg = Some(newc);
                            // a reload restarts the trajectory and the blink phase
                            dist = 0.0;
                            marker_start = Instant::now();
                            if entering {
                                frame = 0;
                            }
                            for b in bstate.iter_mut() {
                                b.needs_full = true;
                                b.last = None;
                            }
                        }
                        Err(e) => {
                            // Once per config change: the mtime+size gate above
                            // means we do not re-log an unchanged bad file.
                            println!("TC_MARKER BAD_CONFIG ({e}); keeping last good config");
                        }
                    },
                }
            }
        }

        let now = Instant::now();
        let dt = now.duration_since(last_tick).as_secs_f64();
        last_tick = now;

        // ---- render ---------------------------------------------------------
        let back = if single { 0 } else { (t + 1) % 2 };
        let mut state_line: Option<String> = None;

        if let Some(c) = cfg.as_ref() {
            dist += c.speed_px_s * dt.clamp(0.0, 0.25);
            let (mx, my) = position(c, dist);
            let elapsed_ms = now.duration_since(marker_start).as_millis() as i64;
            let on = visible(c.blink_ms, elapsed_ms);
            let rect = Rect {
                x: mx.round() as i64,
                y: my.round() as i64,
                w: c.size,
                h: c.size,
            };
            {
                let bs_i = &mut bstate[back];
                draw_into(&card, &mut bufs, &mut shadow, back, &g, |px| {
                    let bg_argb = 0xFF00_0000 | (c.bg & 0x00FF_FFFF);
                    // Dirty rect = whatever we erased plus whatever we drew.
                    // The fiducials never move, so a partial frame leaves the
                    // copy in the scanout buffer untouched and correct.
                    let mut dirty: Option<Rect> = None;
                    if bs_i.needs_full {
                        px.fill(bg_argb);
                        bs_i.needs_full = false;
                        bs_i.last = None;
                        grow(&mut dirty, g.full());
                    } else if let Some(r) = bs_i.last.take() {
                        fill_clipped(px, w, h, r.x, r.y, r.w, r.h, bg_argb);
                        grow(&mut dirty, r);
                    }
                    if c.fiducials {
                        draw_fiducials(px, w, h);
                    }
                    if on {
                        draw_marker(px, w, h, rect, c.color, c.pattern);
                        bs_i.last = Some(rect);
                        grow(&mut dirty, rect);
                    }
                    dirty.unwrap_or(Rect { x: 0, y: 0, w: 0, h: 0 })
                });
            }
            evict_cache(&mut scratch);
            // Ground truth is stamped after the eviction sweep and immediately
            // before the flip, so t_ns is as close to scanout as we can get.
            state_line = Some(state_json(
                monotonic_ns(),
                mx,
                my,
                c.size,
                &format_color(c.color),
                frame,
            ));
        } else {
            {
                let bs_i = &mut bstate[back];
                draw_into(&card, &mut bufs, &mut shadow, back, &g, |px| {
                    let full = single || bs_i.needs_full;
                    if full {
                        paint_static(px);
                        bs_i.needs_full = false;
                    } else {
                        fill(px, w, 0, track_y, w, bs, BG);
                    }
                    let pos = t % (2 * n);
                    let x = if pos < n { pos } else { 2 * n - pos - 1 };
                    let phase = (SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs()
                        % 2) as usize;
                    let c = if phase == 0 { 0xFF00C840u32 } else { 0xFF007828u32 };
                    fill(px, w, x * bs, track_y, bs, bs, c);
                    if full {
                        g.full()
                    } else {
                        Rect { x: 0, y: track_y as i64, w: w as i64, h: bs as i64 }
                    }
                });
            }
            evict_cache(&mut scratch);
            // readback verification (arrives from DRAM after the eviction sweep).
            // Rotated, the dumb buffer is no longer in logical order and this
            // check would compare the wrong pixels; the shadow buffer is a plain
            // CPU allocation and proves nothing about DRAM, so we skip it.
            if t < 6 && !g.rot.is_rotated() {
                let pos = t % (2 * n);
                let x = if pos < n { pos } else { 2 * n - pos - 1 };
                let (db, _) = &mut bufs[back];
                let map = card.map_dumb_buffer(db).expect("map");
                let px: &[u32] =
                    unsafe { std::slice::from_raw_parts(map.as_ref().as_ptr() as *const u32, w * h) };
                let mut bad_sq = 0usize;
                let mut bad_bg = 0usize;
                for row in track_y..track_y + bs {
                    for col in 0..w {
                        let v = px[row * w + col];
                        let in_sq = col >= x * bs && col < (x + 1) * bs;
                        if in_sq {
                            if v == BG {
                                bad_sq += 1;
                            }
                        } else if v != BG {
                            bad_bg += 1;
                        }
                    }
                }
                println!("t={t} x={x} readback: bad_in_square={bad_sq} ghosts_outside={bad_bg}");
            }
        }

        // ---- present --------------------------------------------------------
        let fb = bufs[back].1;
        let _ = card.dirty_framebuffer(fb, &[ClipRect::new(0, 0, g.pw as u16, g.ph as u16)]);
        if let Some(line) = state_line.as_deref() {
            write_state(line);
            frame += 1;
        }
        let period = if cfg.is_some() { MARKER_FRAME } else { LEGACY_FRAME };
        // TC_SINGLE repaints buffer 0 in place and never flips.
        if !(single && cfg.is_none()) {
            if let Err(e) = card.page_flip(crtc, fb, drm::control::PageFlipFlags::empty(), None) {
                if t < 3 {
                    println!("page_flip err: {e}; falling back to set_crtc");
                }
                if let Err(e2) = card.set_crtc(crtc, Some(fb), (0, 0), &[conn.handle()], Some(mode))
                {
                    if t < 3 {
                        println!("set_crtc err: {e2}");
                    }
                }
            }
        }
        // The buffer we just presented is now the front buffer - the one a
        // snapshot must read (in TC_SINGLE mode it is simply buffer 0 again).
        let front = back;
        t += 1;

        // ---- snapshot -------------------------------------------------------
        if snapshot_pending() {
            service_snapshot(&card, &mut bufs, &shadow, &g, front);
        }

        // Pace the loop; if drawing already overran the budget, run flat out and
        // let dt keep the motion speed-correct. The wait is sliced so that a
        // snapshot request never waits longer than SNAPSHOT_POLL - which only
        // matters in legacy mode, where a whole frame is 500 ms.
        loop {
            let Some(rem) = period.checked_sub(frame_start.elapsed()) else { break };
            std::thread::sleep(rem.min(SNAPSHOT_POLL));
            if snapshot_pending() {
                service_snapshot(&card, &mut bufs, &shadow, &g, front);
            }
        }
    }
}
