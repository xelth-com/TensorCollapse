# tc-k230-screen — marker tracking, sequence playback

DRM/KMS test-pattern generator for the Kendryte K230 (CanMV / 01Studio board,
riscv64 Linux). Three behaviours in one binary:

* **Legacy status panel** — the default, unchanged. Active whenever
  `/tmp/tc_marker.json` does **not** exist.
* **Marker mode** — a smoothly moving calibration marker on a flat background,
  with **per-frame ground truth** written to `/tmp/tc_marker_state.json`.
  Active whenever `/tmp/tc_marker.json` exists and parses.
* **Play mode** — a pre-rendered raw-BGRA frame sequence shown 1:1 on a
  drift-free schedule, with **per-frame ground truth** written to
  `/tmp/tc_play_state.json`. Active whenever `/tmp/tc_play.json` exists and has
  frames to show, and it **takes precedence over marker mode** (section 6).

Both modes serve **snapshot requests**: drop a `/tmp/tc_snapshot.json` and the
render loop dumps the frame currently on screen as raw BGRA (section 5) — in
play mode too.

A global **90° rotation** (`rotate=90cw` in `/etc/tc-screen.conf`, or
`TC_ROTATE=90cw`) drives the landscape-mounted 480x800 DSI panel. Everything
outside the process stays in **logical** coordinates — 800x480 when rotated —
so no consumer ever learns that rotation exists (section 7).

The binary is statically linked (`riscv64gc-unknown-linux-musl`, rust-lld,
`-C target-feature=+crt-static`). No runtime dependencies: copy and run.

```sh
./tc-k230-screen            # legacy panel
echo '{"mode":"circle","fiducials":true}' > /tmp/tc_marker.json   # marker mode, live
rm /tmp/tc_marker.json      # back to the legacy panel, live

# grab whatever is on screen right now, half size
echo '{"path":"/tmp/xlt_snap.bgra","scale":2}' > /tmp/tc_snapshot.json

# play /tmp/psicode/run001/frame_0001.bgra ... at 10 fps, 800x600, centred
echo '{"dir":"/tmp/psicode/run001","fps":10,"w":800,"h":600}' > /tmp/tc_play.json
rm /tmp/tc_play.json        # abort back to whatever was on screen before
```

---

## 1. Legacy behaviour (preserved)

With no config file, the program behaves exactly as before:

* opens `/dev/dri/card0`; if no connector is `Connected` it prints
  `TC_SCREEN HEADLESS ...` and exits 0 (server mode);
* otherwise modesets an **explicitly chosen listed mode** (prefers 1920x1080 —
  the kernel's "default" mode on this SoC is bogus);
* two dumb buffers, ARGB8888, legacy `add_framebuffer(&db, 32, 32)`
  (XR24 `addfb2` is rejected by `canaan-drm`);
* paints the status panel (TC logo + colour bars), animates the green square one
  cell per tick along the bottom track, `page_flip` with a `set_crtc` fallback,
  500 ms tick, plus the first six frames of readback verification.

Deleting the config file while marker mode is running restores the panel
immediately (logged as `TC_MARKER OFF`).

### The K230 cache gotcha (applies to every frame, both modes)

`canaan-drm` maps dumb buffers **cacheable**, the VO scans out of DRAM,
`DIRTYFB` is a no-op in this kernel, and user-mode `cbo.*` traps SIGILL. After
every CPU draw the program therefore streams a **16 MB volatile READ sweep**
(`evict_cache`) before flipping — a *write* sweep evicts nothing on T-Head
cores. Marker mode keeps this per frame. The sweep size can be tuned with the
`TC_EVICT_MB` env var (default `16`) if the 30 fps budget needs it; do not set
it below the L2 size or you will scan out stale lines.

---

## 2. Config file `/tmp/tc_marker.json`

Polled every **200 ms** by `stat()` (mtime + size). On any change the file is
re-read and re-parsed. **Every field is optional**; the all-defaults config
`{}` is the legacy green square, moving smoothly.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `mode` | `"pingpong"` \| `"static"` \| `"circle"` \| `"sweep"` | `"pingpong"` | trajectory |
| `size_px` | int ≥ 1 | `h / 40` (**27** @1080p) | marker side, px. Capped to `min(w,h)` |
| `x`, `y` | number | screen centre, `((w-size)/2, (h-size)/2)` | marker **top-left**, `mode:"static"` only |
| `speed_px_s` | number ≥ 0 | `54` | path speed in px/s (arc length for `circle`) |
| `color` | `"#RRGGBB"` | `"#00C840"` | marker colour |
| `blink_ms` | int ≥ 0 | `0` | blink **full period**, ms. `0` = never blink |
| `pattern` | `"solid"` \| `"checker"` | `"solid"` | marker fill |
| `fiducials` | bool | `false` | draw the four corner calibration targets |
| `bg` | `"#RRGGBB"` | `"#000000"` | full-screen background in marker mode |
| `circle` | `{"cx":int,"cy":int,"r":int}` | `{w/2, h/2, min(w,h)/4}` | `mode:"circle"` path |
| `sweep` | `{"x0":int,"x1":int,"y":int}` | `{0, w-size, track_y}` | `mode:"sweep"` path |

`track_y = h - h/12 - h/30 - 4` (**950** @1080p) — the legacy bottom track.

Unknown keys are **ignored** (forward compatibility). A key present with the
wrong type, an unknown enum string, a malformed colour, or a negative
`size_px`/`speed_px_s`/`blink_ms`/`circle.r` makes the **whole file invalid**.

### Trajectories

* **`pingpong`** (default) — `x` bounces `0 → w-size → 0`, `y = track_y`.
  Continuous motion at `speed_px_s`, **not** the legacy one-cell-per-500 ms step.
* **`sweep`** — `x` bounces `sweep.x0 → sweep.x1 → sweep.x0` at `speed_px_s`,
  `y = sweep.y`. Motion always **starts at `x0`**, even if `x0 > x1`.
* **`circle`** — the marker **centre** travels the circle
  `(cx + r·cos θ, cy + r·sin θ)`, `θ = distance / r`, starting at θ=0 (the
  3-o'clock point) and going **clockwise on screen** (+y is down).
  `r = 0` parks the marker on the centre.
* **`static`** — fixed at `(x, y)`.

Position is a `f64` advanced by `speed_px_s · dt` each frame with the real
measured `dt`, so the speed is correct regardless of the achieved frame rate.
The painted pixel origin is `round(x), round(y)`; the state file reports the
un-rounded float (see §4).

### Clamping

Positions are clamped so the **entire** `size × size` marker stays on screen:
`x ∈ [0, w-size]`, `y ∈ [0, h-size]`. A `circle` larger than the screen, an
out-of-range `sweep`, or a bad `static` position is flattened against the edge
rather than rejected. (If `size > w` or `size > h` on an axis, that axis pins
to 0.)

### Blink semantics (documented choice)

`blink_ms` is interpreted as a **full period**: the marker is **fully drawn**
for the first `blink_ms / 2` ms and **not drawn at all** for the remaining
`blink_ms - blink_ms/2` ms (background shows through — *visible/invisible*,
not bright/dark). Odd periods give the off-half the extra millisecond
(`blink_ms = 3` → on for 1 ms, off for 2 ms).

The phase clock starts when the config is (re)loaded. **The state file keeps
reporting the position on invisible frames** — the trajectory never pauses, so
the CV side can tell a blink-off frame from a stalled renderer by comparing
`frame`/`t_ns` against the captured image.

### Reload semantics

* Any successful reload **restarts the trajectory** (`distance = 0`) and the
  blink phase, and forces a full repaint of both buffers. The `frame` counter
  keeps counting; it resets to 0 only when marker mode is entered from legacy.
* **Malformed / invalid JSON → the last good config stays live**, and one line
  is logged to stdout per file change:
  `TC_MARKER BAD_CONFIG (<reason>); keeping last good config`.
  A half-written file therefore never blanks the display. Write the config
  atomically (write + `rename`) if you can.
* If the very first config read is invalid, the program stays in legacy mode.

---

## 3. Fiducials — exact geometry for the CV side

With `"fiducials": true`, four identical targets are drawn at the screen
corners, **always static**, on top of the background and under nothing (the
marker is drawn after them and may overlap). Constants:

```
INSET  = 16   px   outer edge of the black border to the screen edge
BORDER =  6   px   black border thickness
WHITE  = 40   px   white square side
OUTER  = WHITE + 2*BORDER = 52 px   black square side
```

Black outer square top-left corners (TL, TR, BL, BR):

```
TL = (INSET,                 INSET)
TR = (w - INSET - OUTER,     INSET)
BL = (INSET,                 h - INSET - OUTER)
BR = (w - INSET - OUTER,     h - INSET - OUTER)
```

White square top-left = outer top-left + `(BORDER, BORDER)`.
**Calibration point** = white square centre = outer top-left +
`(BORDER + WHITE/2, BORDER + WHITE/2)` = outer top-left + `(26, 26)`.

At **1920x1080** these are exactly:

| corner | black outer TL | white TL | **white centre (calibration point)** |
|---|---|---|---|
| TL | (16, 16) | (22, 22) | **(42, 42)** |
| TR | (1852, 16) | (1858, 22) | **(1878, 42)** |
| BL | (16, 1012) | (22, 1018) | **(42, 1038)** |
| BR | (1852, 1012) | (1858, 1018) | **(1878, 1038)** |

General form: white centres are at
`(42, 42)`, `(w-42, 42)`, `(42, h-42)`, `(w-42, h-42)` — i.e. `INSET + BORDER +
WHITE/2 = 42` px in from each edge, for any resolution.

### Checker pattern

`"pattern": "checker"` divides the marker into 2×2 cells: **top-left and
bottom-right** get the marker colour, **top-right and bottom-left** are black
(`#000000`, opaque — not transparent to `bg`). With an odd `size_px` the extra
pixel goes to the right/bottom cells (cell sizes `size/2` and `size - size/2`).

---

## 4. Ground truth `/tmp/tc_marker_state.json`

Written **once per rendered frame, in marker mode only** (never in legacy mode;
the file is left stale when marker mode ends). One line, newline-terminated:

```json
{"t_ns":123456789012,"x":640.500,"y":950.000,"size":27,"color":"#00C840","frame":42}
```

| key | type | meaning |
|---|---|---|
| `t_ns` | u64 | `clock_gettime(CLOCK_MONOTONIC)` in nanoseconds |
| `x`, `y` | float (3 dp) | marker **top-left** in screen px, un-rounded |
| `size` | int | marker side in px |
| `color` | string | `"#RRGGBB"`, uppercase hex |
| `frame` | u64 | frame counter, from 0 at marker-mode entry |

**Timestamp placement:** taken after the cache-eviction sweep and immediately
before `page_flip` — i.e. as close to hand-off to the display as user space can
get. It is *not* a vblank timestamp: the frame becomes visible one flip later,
so expect a fixed offset of up to one frame period plus panel latency. Measure
it once and subtract it.

**Clock:** plain `CLOCK_MONOTONIC` (not `_RAW`, not `_BOOTTIME`) so that a
consumer on the same machine can call `clock_gettime(CLOCK_MONOTONIC)` and
compare the raw values directly.

**Atomicity:** each frame is written to `/tmp/.tc_marker_state.tmp` and then
`rename(2)`d onto `/tmp/tc_marker_state.json`. Same filesystem, so the rename is
atomic: a reader always sees a complete line — either this frame's or the
previous one's, never a torn write. Read it with a single `open`/`read`/`close`;
do not hold the fd across frames (the inode is replaced every frame).

**Rate:** the marker loop targets **~30 fps** (33 ms period). If drawing
overruns, the loop runs flat out and the motion stays speed-correct via the
measured `dt` — so consumers must pace off `t_ns`/`frame`, never off an assumed
30 fps.

---

## 5. Snapshot on request

The render loop can dump **the frame currently on screen** to a file on demand.
No extra process, no threads: the app drew that buffer itself through a
CPU-cached mapping, so it reads it straight back inside the loop.

### Request

Write a JSON object to `/tmp/tc_snapshot.json`:

```jsonc
{"path": "/tmp/xlt_snap.bgra", "scale": 1}
```

| field | type | required | meaning |
|---|---|---|---|
| `path` | string | **yes** | destination for the raw BGRA blob |
| `scale` | integer `1..=4` | no (default `1`) | integer nearest-neighbour downscale |

Unknown keys are ignored (forward compat).

### Done signal

**The app deletes `/tmp/tc_snapshot.json` when it is finished** — on success and
on failure alike. Poll for its disappearance; do not poll the output file (it
appears atomically, but the `.dims` sidecar lands a moment later).

```sh
echo '{"path":"/tmp/xlt_snap.bgra","scale":2}' > /tmp/tc_snapshot.json
while [ -e /tmp/tc_snapshot.json ]; do sleep 0.02; done
[ -e /tmp/xlt_snap.bgra.err ] && cat /tmp/xlt_snap.bgra.err
```

### Output

`<path>` — **raw BGRA, 4 bytes per pixel, row major, no header**, exactly
`out_w * out_h * 4` bytes.

The framebuffer is `DRM_FORMAT_ARGB8888`, i.e. a little-endian `u32`
`0xAARRGGBB`, so the bytes already sit in memory as B, G, R, A and are written
verbatim — no swizzle. Pixel `0xFFE04010` serialises as `10 40 E0 FF`
(B=0x10, G=0x40, R=0xE0, A=0xFF). This is asserted by a unit test.

Downscaling is nearest neighbour with truncating integer division:

```
out_w = w / scale        out_h = h / scale
out(x, y) = src(x * scale, y * scale)
```

so 1920x1080 @ `scale=2` → 960x540, and an odd 7x5 source @ `scale=2` → 3x2.
`scale=1` is a straight row-wise copy of the mapped buffer.

`<path>.dims` — written after the blob, containing exactly:

```
<out_w>,<out_h>
32
```

i.e. `"1920,1080\n32\n"`. Same shape as the `virtual_size` +
`bits_per_pixel` pair under `/sys/class/graphics/fbX`.

Both files are written to a same-directory `.tmp` and `rename()`d into place, so
a reader never sees a partial file.

### Errors

On a bad request or an I/O failure the app writes the reason as plain text to
`<path>.err` and deletes the request file anyway. If the request is so malformed
that no usable `path` could be read (bad JSON, missing/empty/non-string `path`),
there is nowhere to put the `.err` and the reason only goes to stdout.

A stale `<path>.err` from a previous attempt is **deleted before** a successful
write, so `.err` present == this attempt failed.

| condition | `.err` | stdout |
|---|---|---|
| bad JSON / missing `path` | — | `TC_SNAPSHOT BAD_REQUEST (...)` |
| `scale` not an integer in `1..=4` | yes | `TC_SNAPSHOT BAD_REQUEST (...)` |
| write failed | yes | `TC_SNAPSHOT FAIL (...)` |
| success | removed | `TC_SNAPSHOT OK <path> <w>x<h> scale=N in M ms` |

### Latency

The request file is polled every **100 ms** in both modes — marker mode already
runs at ~30 fps (~33 ms) and checks every frame, and the legacy mode's 500 ms
frame sleep is sliced into 100 ms chunks. Worst case before the copy starts is
therefore ~100 ms; the copy + write of a full 1080p `scale=1` frame is ~8 MB into
tmpfs, well under the 500 ms budget. The `TC_SNAPSHOT OK` line reports the
measured copy+write time.

Marker mode needs no special casing: whatever is on screen, marker included, is
what you get.

---

## 6. Play sequence — `/tmp/tc_play.json`

Play a pre-rendered raw-BGRA frame sequence 1:1 on the display, on a drift-free
schedule, with per-frame ground truth. This is the "show me exactly these
pixels at exactly these times" mode: no drawing, no scaling, no interpolation.

**Play wins.** `/tmp/tc_play.json` is polled every **100 ms** in every mode. While
it exists *and* has frames to show, marker mode and the legacy panel are both
suspended — even if `/tmp/tc_marker.json` exists too.

### Config

```jsonc
{"dir":"/tmp/psicode/run001","fps":10,"loop":false,"bg":"#000000","w":800,"h":600}
```

| key | required | type | default | notes |
|---|---|---|---|---|
| `dir` | **yes** | string | — | directory holding the frame files; must be non-empty |
| `w` | **yes** | int | — | frame width in px, `1..=1920` |
| `h` | **yes** | int | — | frame height in px, `1..=1080` |
| `fps` | no | int | `10` | `1..=30`; **out-of-range values are clamped, not rejected** (logged once as `TC_PLAY WARN`) |
| `loop` | no | bool | `false` | wrap to frame 1 at the end instead of returning to the panel |
| `bg` | no | `"#RRGGBB"` | `"#000000"` | fills the screen area around the centred frame |

Unknown keys are ignored (forward compat). A malformed file, a missing/invalid
`dir`/`w`/`h`, or a non-integer `fps` is a **hard error**: the previous good
config stays in effect and the reason is logged once
(`TC_PLAY BAD_CONFIG (...)`), exactly like `/tmp/tc_marker.json`.

### Frame files

```
<dir>/frame_0001.bgra
<dir>/frame_0002.bgra
...
```

* numbering starts at **0001**, zero-padded to 4 digits, **no gaps**;
* each file must be **exactly `w*h*4` bytes**;
* the format is **raw BGRA, row-major, no header** — byte-for-byte identical to
  what section 5 writes, i.e. a little-endian `ARGB8888` `u32` buffer dumped
  verbatim. Byte order per pixel is `B, G, R, A`. The alpha byte is copied
  through unchanged.

So the round trip is exact: a snapshot taken at `scale=1` can be replayed as a
frame with no conversion at all.

**End of sequence = the first file that is not a usable frame.** Missing,
wrong-size, or unreadable — all three are treated identically (the first such
file is logged once as `TC_PLAY BAD_FRAME` / `TC_PLAY READ_ERR`):

* `loop:false` → playback stops and the normal panel/marker logic resumes. The
  sequence is **not** replayed until `/tmp/tc_play.json` changes.
* `loop:true` → wraps back to `frame_0001.bgra`. The wrap does not consume a
  schedule slot, so looping keeps the nominal frame rate.
* `frame_0001.bgra` itself unusable → nothing is displayed, the panel stays up,
  and the directory is **re-checked on every 100 ms poll**. Writing the config
  before the frames therefore works: playback starts by itself the moment
  `frame_0001.bgra` appears.

### Placement

The frame is drawn **1:1 and centred** on the current mode — never scaled:

```
origin = ( (screen_w - w) / 2 , (screen_h - h) / 2 )      # truncating division
```

The odd pixel of an odd remainder goes right/bottom. `bg` fills everything
outside the frame rect. The background is painted once per dumb buffer on entry;
after that only the frame rect is touched per frame, since every frame has the
same size and position. A frame larger than the screen is cropped, not scaled.
The mandatory K230 cache-eviction sweep (section 1) runs after every frame.

### Pacing

Targets are **absolute**, recomputed from the start of playback every time:

```
target(n) = t0 + n / fps          # t0 and target on CLOCK_MONOTONIC
```

where `n` counts frames displayed since playback started (loops included). A
late frame therefore never pushes the following ones back — errors do not
accumulate. The wait is sliced into ≤100 ms chunks so an abort or a snapshot
request is still serviced at ≥10 Hz inside a long inter-frame gap.

> **Vsync quantisation — read this before you analyse timings.** The scheduler
> is drift-free, but the *display* is not continuous: a page flip becomes
> visible only on the panel's next vsync, so on a 60 Hz output every frame lands
> on an 8.33 ms grid. Nominal schedule error is therefore ±8.3 ms no matter how
> good the pacing is, and non-divisor rates (e.g. 25 fps on a 60 Hz panel) show
> a regular beat pattern in the frame intervals. **Trust `t_ns` from
> `/tmp/tc_play_state.json`, never the nominal `n/fps` schedule**, when
> correlating with a camera or a stimulus log. This is also why `fps` is capped
> at 30: above that the grid dominates the signal.

### Ground truth `/tmp/tc_play_state.json`

Rewritten after **every displayed frame**, with the same write-temp + `rename`
as `/tmp/tc_marker_state.json`, so a reader never sees a partial line:

```json
{"frame":12,"t_ns":987654321,"path":"frame_0003.bgra"}
```

| field | meaning |
|---|---|
| `frame` | frames displayed since playback started, **loops included**, 1-based |
| `t_ns` | `CLOCK_MONOTONIC` in ns, sampled **immediately after the page flip** |
| `path` | file name (not the full path) of the frame now on screen |

With `loop:true`, `frame` keeps counting up while `path` cycles — that pair is
how you tell loop 1 from loop 2.

### Aborting and reloading

| event | reaction | latency |
|---|---|---|
| `/tmp/tc_play.json` deleted | playback aborts, panel/marker restored | ≤100 ms, checked between frames **and inside waits** |
| `/tmp/tc_play.json` rewritten (mtime or size changes) | config reloaded, sequence restarts from `frame_0001.bgra` | ≤100 ms |
| sequence ends, `loop:false` | back to panel/marker; not replayed until the config changes | immediate |

### Snapshots during playback

Section 5 keeps working unchanged: `/tmp/tc_snapshot.json` is serviced at every
frame boundary and inside every wait slice, and captures the front buffer — i.e.
the frame currently on screen, background included. Poll latency is the same
~100 ms.

### Example

```sh
# 3 s of 800x600 frames at 10 fps, played once, then back to the panel
mkdir -p /tmp/psicode/run001
# ... write frame_0001.bgra .. frame_0030.bgra, 800*600*4 = 1920000 bytes each
echo '{"dir":"/tmp/psicode/run001","fps":10,"w":800,"h":600}' > /tmp/tc_play.json

# loop it on a dark grey field instead
echo '{"dir":"/tmp/psicode/run001","fps":10,"w":800,"h":600,"loop":true,"bg":"#202020"}' \
  > /tmp/tc_play.json

# stop
rm /tmp/tc_play.json
```

---

## 7. Rotation — `/etc/tc-screen.conf`

The 3.5" DSI panel is a **480x800 portrait** scanout that is physically mounted
**landscape**. ST7701S is a RAM-less video-mode controller: there is no MADCTL
scan-order trick to lean on, so the host rotates. `rotate=90cw` makes the app
render on a **logical 800x480 landscape canvas** and rotate once, on the way
into the DRM dumb buffer.

### 7.1 Configuring it

```sh
# on the board
printf 'rotate=90cw\n' > /etc/tc-screen.conf
```

`/etc/tc-screen.conf` is a plain `key=value` file, hand-parsed, read **once at
startup** (restart the binary to change it):

* one `key = value` per line; whitespace around key and value is ignored
* `#` starts a comment, to end of line; blank lines are skipped
* unknown keys are ignored (forward compat), so this file can grow later
* the only key today is `rotate`, accepted values **`0`** (default) and
  **`90cw`** (case-insensitive)

The environment variable **`TC_ROTATE` wins over the file**:

```sh
TC_ROTATE=90cw ./tc-k230-screen     # try landscape without touching /etc
TC_ROTATE=0    ./tc-k230-screen     # force portrait even if the file says 90cw
```

Rotation is never a startup failure: an invalid `TC_ROTATE` falls back to the
file, an invalid file value falls back to `0`, and both cases log
`TC_ROTATE WARN (...)`. A sideways screen is a better failure than a blank one.

The effective setting is on the startup line:

```
TC_SCREEN DISPLAY DSI 480x800 rotate=90cw (from /etc/tc-screen.conf) logical 800x480
TC_SCREEN DISPLAY HDMIA 1920x1080 rotate=0 (from default) logical 1920x1080
```

Rotation is **global** — it applies to whichever connector was selected, HDMI
included. It is intended for the panel, and since the config file lives on the
board an HDMI boot with no config gets `rotate=0`.

### 7.2 The logical-coordinate contract

> **Rotation is invisible from outside the process.** Every coordinate that
> crosses the process boundary — in either direction — is **logical**.

With `rotate=90cw` on the 480x800 panel the logical canvas is **800x480**, and
that is the only size any consumer ever sees:

| surface | dimensions / coordinates |
|---|---|
| `/tmp/tc_marker.json` — `x`, `y`, `size_px`, `circle`, `sweep` | logical 800x480 |
| `/tmp/tc_marker_state.json` — `x`, `y`, `size` | logical 800x480 |
| fiducial geometry (section 3) | logical: 42 px from the **logical** screen edges, unchanged semantics |
| `/tmp/tc_play.json` — `w`, `h`, and the centring of each frame | logical 800x480 |
| `/tmp/tc_play_state.json` | unchanged |
| `/tmp/tc_snapshot.json` output blob | the **logical** frame, row-major 800x480 |
| `<path>.dims` | `800,480` + `32` |

So `emb_screenshot`, the camera homography and every other piece of external
automation work exactly as they did on an unrotated screen of the same logical
size, and **must never be taught that rotation exists**. Nothing in the marker
or play schema changes, and no config needs a rotation-aware variant.

The snapshot is taken **straight from the logical shadow buffer** rather than
rotated back out of the scanout buffer: that is both simpler and exact — the
bytes a consumer receives are bit-for-bit what the renderer drew.

### 7.3 The mapping

`rotate=90cw` means "the logical image, rotated 90 degrees clockwise, is what is
written into the panel's native frame". Rotating an `sw x sh` image 90 degrees
clockwise yields an `sh x sw` image in which source pixel `(sx, sy)` lands at
`(sh - 1 - sy, sx)`. Substituting the logical canvas (`sw = LW`, `sh = LH`) and
the physical scanout (`PW = LH`, `PH = LW`):

```
(px, py) = (PW - 1 - ly, lx)          PW = physical width  (480)
                                      PH = physical height (800)
inverse: (lx, ly) = (py, PW - 1 - px)
```

Corner check on the real panel (logical 800x480 -> physical 480x800):

| logical | physical | |
|---|---|---|
| `(0, 0)` top-left | `(479, 0)` | top-**right** |
| `(799, 0)` top-right | `(479, 799)` | bottom-right |
| `(799, 479)` bottom-right | `(0, 799)` | bottom-left |
| `(0, 479)` bottom-left | `(0, 0)` | top-left |

Top-left travelling to top-right is exactly what a clockwise rotation does: the
viewer of a panel that has been rotated 90 degrees **counter-clockwise** into
landscape sees the logical image upright.

A logical rect maps to the physical bounding rect
`(PW - ry - rh, rx, rh, rw)` — the logical x-extent becomes the physical
y-extent and vice versa. Unit tests cover all four corners, a 2x3 test image, a
multi-tile full-frame blit, a partial rect (asserting it touches *only* its
image) and the clipping paths; see `src/rotate.rs`.

### 7.4 Performance

* **`rotate=0` costs nothing.** No shadow buffer is allocated, no extra copy is
  made, and the render code writes straight into the mapped dumb buffer exactly
  as before. The rotated path is strictly additive.
* **`rotate=90cw`** allocates one logical shadow `Vec<u32>` per dumb buffer
  (2 x 800 x 480 x 4 B = 3 MB total on the panel) and adds one rotate-blit per
  frame.
* The blit walks **32x32 tiles**. One axis of a rotation is always strided;
  tiling keeps a block's strided reads and strided writes inside the L1D
  working set instead of touching a fresh line per pixel.
* Only the frame's **dirty logical rect** is rotated, not the whole canvas:
  the marker's incremental repaint pushes the bounding box of (erased rect +
  new marker rect), the legacy panel pushes its track band, and play mode
  pushes the frame rect after the one-off background paint. A full 480x800
  frame is 384 000 px — small enough that even the full-canvas case (first
  frame into each buffer, and every config reload) is not the bottleneck.
* The mandatory K230 cache-eviction sweep still runs **after** the rotate-blit
  and before the flip, since the blit is itself a CPU write through the same
  cacheable mapping.
* The first-6-frames `t=N x=M readback:` coherency check is **skipped** when
  rotated: the dumb buffer is no longer in logical order there, so the check
  would compare the wrong pixels.

---

## 8. Stdout log lines

| line | meaning |
|---|---|
| `TC_SCREEN HEADLESS no-drm (...)` | `/dev/dri/card0` could not be opened; exit 0 |
| `TC_SCREEN HEADLESS no-display` | no connected connector; exit 0 |
| `TC_SCREEN DISPLAY <iface> <pw>x<ph> rotate=<r> (from <src>) logical <w>x<h>` | mode selected; `<pw>x<ph>` is the physical scanout, `<w>x<h>` the logical canvas everything else uses (section 7) |
| `TC_ROTATE WARN (<reason>)` | bad `TC_ROTATE` or `/etc/tc-screen.conf` value; degraded, not fatal |
| `TC_SCREEN UP` | first `set_crtc` done |
| `TC_MARKER ON mode=... size=... color=... ...` | config loaded / reloaded |
| `TC_MARKER OFF (config removed, legacy panel restored)` | config file deleted |
| `TC_MARKER BAD_CONFIG (<reason>); keeping last good config` | parse/validation failure |
| `TC_PLAY ON dir=... WxH fps=N loop=B bg=#RRGGBB` | play config loaded / reloaded |
| `TC_PLAY WARN (fps N clamped to M ...)` | `fps` outside `1..=30`, clamped |
| `TC_PLAY BAD_CONFIG (<reason>); keeping last good config` | parse/validation failure |
| `TC_PLAY BAD_FRAME <path> (N bytes, want M); ...` | frame file is not `w*h*4` bytes; end of sequence (logged once) |
| `TC_PLAY READ_ERR <path> (<reason>); ...` | frame file unreadable; end of sequence (logged once) |
| `TC_PLAY END (sequence finished, panel restored)` | non-looping sequence played out |
| `TC_PLAY ABORT (config removed, panel restored)` | `/tmp/tc_play.json` deleted mid-playback |
| `TC_PLAY RELOAD (config changed, restarting from frame 1)` | `/tmp/tc_play.json` rewritten mid-playback |
| `TC_PLAY OFF (config removed)` | `/tmp/tc_play.json` deleted while idle |
| `t=N x=M readback: ...` | legacy-mode cache-coherency check, first 6 frames (skipped when rotated) |
| `TC_SNAPSHOT OK <path> <w>x<h> scale=N in M ms` | snapshot written |
| `TC_SNAPSHOT BAD_REQUEST (<reason>)` | `/tmp/tc_snapshot.json` malformed |
| `TC_SNAPSHOT FAIL (<reason>)` | snapshot encode/write failed |

---

## 9. Build

```sh
rustup target add riscv64gc-unknown-linux-musl
cargo build --release --target riscv64gc-unknown-linux-musl
cargo test                      # host: JSON, config, motion math, snapshot, play + rotation (69 tests)
```

`.cargo/config.toml` pins `rust-lld` + `-C target-feature=+crt-static
-C link-self-contained=yes -C linker-flavor=ld.lld` — this exact combination is
what produced a working binary on the board.

Layout:

| file | role |
|---|---|
| `src/json.rs` | hand-rolled JSON reader/writer (no serde — keeps the static binary dependency-free) |
| `src/config.rs` | `/tmp/tc_marker.json` schema, defaults, validation |
| `src/motion.rs` | pure geometry: ping-pong, circle, clamping, blink, fiducial layout, state line |
| `src/play.rs` | `/tmp/tc_play.json` schema, frame naming, centering, drift-free schedule, end/loop policy |
| `src/snapshot.rs` | `/tmp/tc_snapshot.json` schema, nearest-neighbour downscale, BGRA serialisation, atomic writes |
| `src/rotate.rs` | `/etc/tc-screen.conf` + `TC_ROTATE` parsing, the logical→physical mapping, the tiled rotate-on-blit |
| `src/screen.rs` | DRM plumbing, all three render loops (Linux only) |
| `src/main.rs` | entry point |
| `src/lib.rs` | re-exports the pure modules so `cargo test` runs on a non-Linux host |

`drm` and `libc` are declared as `cfg(target_os = "linux")` dependencies, so the
math is unit-testable on a Windows/macOS host without a DRM device.

---

## 10. Example configs

```jsonc
// smooth green square along the bottom, exactly the legacy look
{}

// static red 80 px marker with corner fiducials, for homography calibration
{"mode":"static","x":900,"y":500,"size_px":80,"color":"#FF0000","fiducials":true}

// latency probe: 5 Hz blinking checkerboard sweeping fast across the middle
{"mode":"sweep","sweep":{"x0":100,"x1":1800,"y":520},"speed_px_s":600,
 "size_px":48,"pattern":"checker","blink_ms":200,"bg":"#202020"}

// circular track for tracker evaluation
{"mode":"circle","circle":{"cx":960,"cy":540,"r":400},"speed_px_s":300,
 "size_px":40,"color":"#00C8FF","fiducials":true}
```

And for `/tmp/tc_play.json`:

```jsonc
// play a run once at 10 fps, then fall back to the panel
{"dir":"/tmp/psicode/run001","fps":10,"w":800,"h":600}

// loop it forever at 30 fps on a dark grey field
{"dir":"/tmp/psicode/run001","fps":30,"w":800,"h":600,"loop":true,"bg":"#202020"}

// full-screen 1080p playback, 1:1, no background visible at all
{"dir":"/tmp/psicode/full","fps":24,"w":1920,"h":1080}
```
