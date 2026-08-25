#!/usr/bin/env python3
"""
Path 4 (FPGA / spatial-logic lowering) golden oracle.

sinc^3 (CIC order N=3, differential delay M=1) decimator for a 1-bit
sigma-delta bitstream, plus a software 2nd-order sigma-delta modulator used to
generate stimulus.  This module is the ORACLE: rtl/sinc3.v must reproduce its
output stream sample-for-sample, bit-for-bit.

--------------------------------------------------------------------------
CONVENTIONS (must match rtl/sinc3.v exactly)
--------------------------------------------------------------------------

Input stream
    1 bit per input clock.  Sigma-delta convention: DIN=1 means +1 (positive
    full scale), DIN=0 means -1 (negative full scale).  Internally we
    accumulate the *unsigned* 0/1 value, not +-1.  That is a pure affine
    change of variable:

        v_pm1[n] = 2*b[n] - 1
        sinc3{v_pm1}[k] = 2*sinc3{b}[k] - (R*M)^N

    so the unsigned accumulation carries identical information and yields the
    result directly in OFFSET-BINARY form (0 = -FS, mid = 0, max = +FS).
    This is the usual convention in sigma-delta ADC decimators and is what
    makes the classic Hogenauer bit-growth bound B_in = 1 apply.

Bit growth (Hogenauer)
    G      = (R*M)^N = R^3                       CIC DC gain
    GBITS  = ceil(N * log2(R*M)) = ceil(3*log2(R))
    W      = GBITS + B_in = GBITS + 1            register width, all stages

    Every integrator and comb register is W bits wide and all arithmetic is
    two's-complement modulo 2^W.  Wraparound in the integrators is CORRECT and
    intentional (Hogenauer): the comb chain undoes it exactly, provided W is
    at least the bound above.  For R=64: GBITS=18, W=19.

Structure (register-accurate; RTL uses the same pipeline)
    input rate:   i1 <= i1 + b ;  i2 <= i2 + i1 ;  i3 <= i3 + i2
                  (three cascaded registered accumulators -> 3 clocks latency;
                   magnitude response is unaffected, only a z^-3 delay)
    decimation:   a counter counts valid inputs 0..R-1; on count==R-1 the
                  current i3 is captured into the comb chain and one output
                  sample is produced.
    output rate:  c1 = s  - s_d1 ; c2 = c1 - c1_d1 ; c3 = c2 - c2_d1
                  (M=1 differential delay, three comb stages, all mod 2^W)

Output scaling / truncation  (EXACT rule, no rounding)
    The comb output `y` is an unsigned value in 0 .. R^3 (offset binary).
    Full scale is R^3 = 2^GBITS for power-of-two R, so we align R^3 to 2^16:

        SHL = max(0, 16 - GBITS)
        SHR = max(0, GBITS - 16)
        scaled = (y << SHL) >> SHR          # >> is a plain right shift =
                                            # truncation toward -inf = floor;
                                            # NO rounding, NO dithering
        DOUT   = 0xFFFF if scaled > 0xFFFF else scaled     # saturate

    For power-of-two R, `scaled` reaches 0x10000 only for a sustained
    all-ones input over a full window (true +FS), which saturates to 0xFFFF;
    mid-scale (density 0.5) maps to 0x8000.  DOUT is OFFSET BINARY: a signed
    sample is `DOUT - 32768`, and the analog estimate in [-1, +1) is
    `DOUT / 32768.0 - 1.0`.

    Supported R: 32 .. 256 (default 64).  Non-power-of-two R works but then
    full scale R^3 is not 2^GBITS and the top of the 16-bit range is unused.
"""

from __future__ import annotations

import argparse
import math
import os

import numpy as np

# ---------------------------------------------------------------------------
# parameters
# ---------------------------------------------------------------------------

N_STAGES = 3          # CIC order (sinc^3)
M_DELAY = 1           # comb differential delay
DOUT_BITS = 16


def cic_params(osr: int) -> dict:
    """Derive the exact width / shift parameters for a given OSR."""
    if not (2 <= osr <= 4096):
        raise ValueError("osr out of range")
    gbits = math.ceil(N_STAGES * math.log2(osr * M_DELAY))
    w = gbits + 1                      # B_in = 1
    shl = max(0, DOUT_BITS - gbits)
    shr = max(0, gbits - DOUT_BITS)
    return {
        "OSR": osr,
        "GBITS": gbits,
        "W": w,
        "MASK": (1 << w) - 1,
        "SHL": shl,
        "SHR": shr,
        "GAIN": (osr * M_DELAY) ** N_STAGES,
    }


# ---------------------------------------------------------------------------
# the sinc^3 decimator itself (bit-exact reference)
# ---------------------------------------------------------------------------


class Sinc3:
    """Register-accurate sinc^3 decimator. One .step(bit) per input clock."""

    def __init__(self, osr: int = 64):
        p = cic_params(osr)
        self.p = p
        self.osr = osr
        self.mask = p["MASK"]
        self.shl = p["SHL"]
        self.shr = p["SHR"]
        self.reset()

    def reset(self) -> None:
        self.i1 = self.i2 = self.i3 = 0
        self.cnt = 0
        self.s_d1 = self.c1_d1 = self.c2_d1 = 0
        self.dout = 0
        self.dout_raw = 0
        self.dout_valid = False

    def step(self, bit: int) -> tuple[bool, int]:
        """Advance one input clock. Returns (dout_valid, dout)."""
        b = 1 if bit else 0
        m = self.mask

        # ---- output-rate section fires on the decimation phase, and it uses
        # ---- the *current* (pre-update) integrator state, exactly like the
        # ---- RTL where all these are non-blocking assignments in one clock.
        valid = self.cnt == self.osr - 1
        if valid:
            s = self.i3
            c1 = (s - self.s_d1) & m
            c2 = (c1 - self.c1_d1) & m
            c3 = (c2 - self.c2_d1) & m
            self.s_d1, self.c1_d1, self.c2_d1 = s, c1, c2

            # Unscaled, unsaturated comb output (0 .. 2^W-1). Exposed purely
            # so golden/cic_closed_form.py can check the datapath against the
            # closed-form CIC transfer function without the 16-bit
            # scale/saturate stage in the way. Nothing in the model reads it.
            self.dout_raw = c3

            scaled = (c3 << self.shl) >> self.shr
            self.dout = 0xFFFF if scaled > 0xFFFF else scaled

        # ---- input-rate integrators (cascade sees previous-cycle values)
        i1, i2, i3 = self.i1, self.i2, self.i3
        self.i1 = (i1 + b) & m
        self.i2 = (i2 + i1) & m
        self.i3 = (i3 + i2) & m

        self.cnt = 0 if valid else self.cnt + 1
        self.dout_valid = valid
        return valid, self.dout

    def run(self, bits) -> list[int]:
        """Feed a whole bitstream, return the list of output samples."""
        out = []
        for b in bits:
            v, d = self.step(b)
            if v:
                out.append(d)
        return out


def dout_to_analog(dout: int) -> float:
    """Offset-binary 16-bit code -> normalized analog value in [-1, +1)."""
    return dout / 32768.0 - 1.0


# ---------------------------------------------------------------------------
# stimulus: software 2nd-order sigma-delta modulator
# ---------------------------------------------------------------------------


def sd2_modulate(x, gain1: float = 0.5, gain2: float = 0.5):
    """Classic 2nd-order (Boser-Wooley / CIFB) sigma-delta modulator.

        v1 += g1 * (x - y)
        v2 += g2 * (v1 - y)
        y   = +1 if v2 >= 0 else -1
        bit = 1 if y > 0 else 0

    x must be in [-1, +1]; |x| <= 0.9 keeps the loop comfortably stable.
    Returns a list of 0/1 ints.
    """
    v1 = 0.0
    v2 = 0.0
    y = 1.0
    bits = []
    for xn in x:
        v1 += gain1 * (xn - y)
        v2 += gain2 * (v1 - y)
        y = 1.0 if v2 >= 0.0 else -1.0
        bits.append(1 if y > 0.0 else 0)
    return bits


def gen_dc(level: float, n: int):
    return sd2_modulate(np.full(n, float(level)))


def gen_sine(amp: float, cycles: float, n: int, period_n: int | None = None):
    """`cycles` tone periods per `period_n` input samples (default: per `n`).

    Passing period_n < n lets the caller keep the tone COHERENT with a shorter
    analysis window taken after the CIC transient, which is what makes a
    rectangular-window single-bin DFT leakage-free.
    """
    t = np.arange(n)
    return sd2_modulate(amp * np.sin(2.0 * np.pi * cycles * t / (period_n or n)))


def gen_ramp(lo: float, hi: float, n: int):
    return sd2_modulate(np.linspace(lo, hi, n))


def gen_prbs(n: int, seed: int = 0xACE1):
    """Raw pseudo-random 1-bit stream (not from a modulator).

    Not a physical bitstream, deliberately: it hammers the integrators with
    maximal-entropy input so the RTL-vs-golden comparison exercises the
    modulo-2^W wraparound paths that a well-behaved modulator never reaches.
    """
    lfsr = seed & 0xFFFF
    bits = []
    for _ in range(n):
        bit = ((lfsr >> 0) ^ (lfsr >> 2) ^ (lfsr >> 3) ^ (lfsr >> 5)) & 1
        lfsr = (lfsr >> 1) | (bit << 15)
        bits.append(lfsr & 1)
    return bits


def gen_allones(n: int):
    return [1] * n


def gen_allzeros(n: int):
    return [0] * n


# ---------------------------------------------------------------------------
# test-case table
# ---------------------------------------------------------------------------

# name -> (osr, generator, n_input_bits, expected_dc or None)
def build_cases(base_len: int = 64 * 256):
    n = base_len
    return [
        # (name,          osr, bits,                   expect_dc)
        ("dc_mid",         64, gen_dc(0.0, n),          0.0),
        ("dc_p05",         64, gen_dc(0.5, n),          0.5),
        ("dc_m05",         64, gen_dc(-0.5, n),        -0.5),
        ("dc_p09",         64, gen_dc(0.9, n),          0.9),
        ("dc_m09",         64, gen_dc(-0.9, n),        -0.9),
        ("sine",           64, gen_sine(0.7, 8, n),     None),
        ("ramp",           64, gen_ramp(-0.9, 0.9, n),  None),
        ("prbs",           64, gen_prbs(n),             None),
        ("rail_high",      64, gen_allones(64 * 16),    None),
        ("rail_low",       64, gen_allzeros(64 * 16),   None),
        ("osr32_dc",       32, gen_dc(0.25, 32 * 256),  0.25),
        ("osr128_dc",     128, gen_dc(-0.3, 128 * 128), -0.3),
        ("osr256_sine",   256, gen_sine(0.6, 4, 256 * 96), None),
    ]


# ---------------------------------------------------------------------------
# vector emission  (stimulus.txt / golden_out.txt, consumed by tb/tb_sinc3.v)
# ---------------------------------------------------------------------------

VEC_DIR_DEFAULT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vectors"
)


def emit_vectors(vec_dir: str = VEC_DIR_DEFAULT, base_len: int = 64 * 256) -> list[dict]:
    os.makedirs(vec_dir, exist_ok=True)
    cases = build_cases(base_len)
    manifest = []

    for name, osr, bits, _expect in cases:
        stim_path = os.path.join(vec_dir, f"{name}_stimulus.txt")
        gold_path = os.path.join(vec_dir, f"{name}_golden_out.txt")

        with open(stim_path, "w", newline="\n") as f:
            f.write("".join(f"{b}\n" for b in bits))

        out = Sinc3(osr).run(bits)
        with open(gold_path, "w", newline="\n") as f:
            f.write("".join(f"{d:04x}\n" for d in out))

        manifest.append(
            {"name": name, "osr": osr, "n_bits": len(bits), "n_out": len(out)}
        )

    # cases.txt drives the testbench loop: name osr n_bits n_out
    with open(os.path.join(vec_dir, "cases.txt"), "w", newline="\n") as f:
        for m in manifest:
            f.write(f"{m['name']} {m['osr']} {m['n_bits']} {m['n_out']}\n")

    return manifest


# ---------------------------------------------------------------------------
# self-test: modulator -> sinc3 -> recovered value
# ---------------------------------------------------------------------------


def _settled(out: list[int], osr: int) -> list[int]:
    """Drop the CIC transient: N*M taps of the comb chain plus a little slack."""
    skip = N_STAGES * M_DELAY + 2
    return out[skip:] if len(out) > skip else out


def selftest_dc(verbose: bool = True) -> bool:
    ok = True
    for level in (-0.9, -0.5, -0.25, 0.0, 0.25, 0.5, 0.9):
        osr = 64
        bits = gen_dc(level, osr * 256)
        out = _settled(Sinc3(osr).run(bits), osr)
        rec = float(np.mean([dout_to_analog(d) for d in out]))
        err = abs(rec - level)
        good = err < 0.02
        ok &= good
        if verbose:
            print(
                f"  DC {level:+.2f} -> {rec:+.5f}  err={err:.5f}  "
                f"{'ok' if good else 'FAIL'}"
            )
    return ok


def selftest_droop(verbose: bool = True) -> bool:
    """Measured passband droop vs the analytic sinc^3 curve.

        |H(f)| = | sin(pi*f*R*M) / (R*M*sin(pi*f)) |^N

    f is normalized to the INPUT (oversampled) rate.  The stimulus is made
    coherent with the post-transient analysis window (integer number of tone
    periods in exactly NA output samples), so a rectangular-window single-bin
    DFT is exact -- no window, no leakage, no scalloping loss.
    """
    osr, skip, na, amp = 64, 8, 1024, 0.5
    ok = True
    for cycles in (4, 17, 40, 80, 160):
        n = (na + skip) * osr
        bits = gen_sine(amp, cycles, n, period_n=na * osr)
        out = Sinc3(osr).run(bits)[skip:skip + na]
        sig = np.array([dout_to_analog(d) for d in out])
        sig = sig - sig.mean()
        meas = 2.0 * abs(np.fft.rfft(sig)[cycles]) / na

        f = cycles / (na * osr)
        num = math.sin(math.pi * f * osr * M_DELAY)
        den = osr * M_DELAY * math.sin(math.pi * f)
        pred = amp * abs(num / den) ** N_STAGES

        err = abs(meas - pred) / pred
        good = err < 1e-3
        ok &= good
        if verbose:
            print(f"  droop cycles={cycles:4d}  meas={meas:.5f} pred={pred:.5f} "
                  f"rel_err={err:.2e}  {'ok' if good else 'FAIL'}")
    return ok


def selftest_snr(verbose: bool = True) -> bool:
    """End-to-end SNR: analog sine -> 2nd-order SD -> sinc3 -> recovered.

    Coherently sampled, rectangular window, single signal bin.  Noise is the
    whole remaining spectrum up to the OUTPUT Nyquist (f_in / (2*OSR)) -- i.e.
    this is the SNR an application actually sees on DOUT, including the
    sinc^3-attenuated shaped noise that folds near output Nyquist.
    """
    osr, skip, na, cycles = 64, 8, 1024, 17
    ok = True
    for amp in (0.25, 0.5, 0.9):
        n = (na + skip) * osr
        bits = gen_sine(amp, cycles, n, period_n=na * osr)
        out = Sinc3(osr).run(bits)[skip:skip + na]
        sig = np.array([dout_to_analog(d) for d in out])
        sig = sig - sig.mean()
        spec = np.abs(np.fft.rfft(sig)) ** 2
        bins = np.arange(len(spec))
        sig_mask = np.abs(bins - cycles) <= 1
        p_sig = spec[sig_mask].sum()
        p_noise = spec.sum() - p_sig - spec[0:2].sum()
        snr = 10.0 * math.log10(p_sig / p_noise)
        good = snr > 65.0
        ok &= good
        if verbose:
            print(f"  SNR OSR=64 amp={amp:.2f} -> {snr:5.1f} dB  "
                  f"{'ok' if good else 'FAIL'} (need > 65 dB)")
    return ok


def selftest_rails(verbose: bool = True) -> bool:
    """All-ones must reach saturation (0xffff); all-zeros must reach 0x0000."""
    osr = 64
    hi = Sinc3(osr).run(gen_allones(osr * 16))[-1]
    lo = Sinc3(osr).run(gen_allzeros(osr * 16))[-1]
    good = hi == 0xFFFF and lo == 0x0000
    if verbose:
        print(f"  rails: all-ones -> 0x{hi:04x} (want 0xffff), "
              f"all-zeros -> 0x{lo:04x} (want 0x0000)  "
              f"{'ok' if good else 'FAIL'}")
    return good


def selftest_widths(verbose: bool = True) -> bool:
    ok = True
    for osr in (32, 64, 128, 256):
        p = cic_params(osr)
        good = p["W"] == N_STAGES * round(math.log2(osr)) + 1
        ok &= good
        if verbose:
            print(f"  OSR={osr:3d}  GBITS={p['GBITS']:2d} W={p['W']:2d} "
                  f"SHL={p['SHL']} SHR={p['SHR']} gain={p['GAIN']}  "
                  f"{'ok' if good else 'FAIL'}")
    return ok


def selftest(verbose: bool = True) -> bool:
    print("sinc3 golden model self-test")
    print("-- widths / bit growth")
    ok = selftest_widths(verbose)
    print("-- DC recovery (modulator -> sinc3)")
    ok &= selftest_dc(verbose)
    print("-- passband droop vs analytic sinc^3")
    ok &= selftest_droop(verbose)
    print("-- end-to-end SNR")
    ok &= selftest_snr(verbose)
    print("-- rails / saturation")
    ok &= selftest_rails(verbose)
    print("SELFTEST:", "PASS" if ok else "FAIL")
    return ok


# ---------------------------------------------------------------------------
# comparison against the RTL output written by the testbench
# ---------------------------------------------------------------------------


def _read_hex(path: str) -> list[int]:
    with open(path) as f:
        return [int(line, 16) for line in f if line.strip()]


def compare(vec_dir: str = VEC_DIR_DEFAULT) -> bool:
    with open(os.path.join(vec_dir, "cases.txt")) as f:
        cases = [line.split() for line in f if line.strip()]

    all_ok = True
    print(f"{'case':<14}{'OSR':>5}{'samples':>9}  result")
    for name, osr, _n_bits, n_out in cases:
        gold_p = os.path.join(vec_dir, f"{name}_golden_out.txt")
        rtl_p = os.path.join(vec_dir, f"{name}_rtl_out.txt")
        if not os.path.exists(rtl_p):
            print(f"{name:<14}{osr:>5}{'-':>9}  MISSING {os.path.basename(rtl_p)}")
            all_ok = False
            continue
        gold = _read_hex(gold_p)
        rtl = _read_hex(rtl_p)
        if len(gold) != len(rtl):
            print(f"{name:<14}{osr:>5}{len(gold):>9}  FAIL length "
                  f"golden={len(gold)} rtl={len(rtl)}")
            all_ok = False
            continue
        bad = [i for i, (g, r) in enumerate(zip(gold, rtl)) if g != r]
        if bad:
            all_ok = False
            first = bad[0]
            print(f"{name:<14}{osr:>5}{len(gold):>9}  FAIL {len(bad)} mismatch(es), "
                  f"first @{first}: golden={gold[first]:04x} rtl={rtl[first]:04x}")
        else:
            print(f"{name:<14}{osr:>5}{len(gold):>9}  PASS (bit-exact)")

    print()
    print("RTL-vs-GOLDEN:", "PASS" if all_ok else "FAIL")
    return all_ok


# ---------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("cmd", choices=["selftest", "gen", "compare", "all"],
                    help="selftest | gen (write vectors) | compare (vs RTL)")
    ap.add_argument("--vec-dir", default=VEC_DIR_DEFAULT)
    ap.add_argument("--len", type=int, default=64 * 256,
                    help="base stimulus length in input bits")
    a = ap.parse_args()

    ok = True
    if a.cmd in ("selftest", "all"):
        ok &= selftest()
    if a.cmd in ("gen", "all"):
        man = emit_vectors(a.vec_dir, a.len)
        total_b = sum(m["n_bits"] for m in man)
        total_o = sum(m["n_out"] for m in man)
        print(f"wrote {len(man)} cases to {a.vec_dir}: "
              f"{total_b} input bits, {total_o} output samples")
    if a.cmd == "compare":
        ok &= compare(a.vec_dir)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
