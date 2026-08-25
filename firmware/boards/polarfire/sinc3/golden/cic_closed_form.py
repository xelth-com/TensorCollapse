#!/usr/bin/env python3
"""
Closed-form CIC validation of the sinc^3 golden model  (evidence upgrade E3 -> E1).

`sinc3_model.py` is the oracle that `rtl/sinc3.v` is graded against, and its own
self-test grades it by SIMULATION: push a sigma-delta bitstream through it, FFT
the result, see whether the numbers look right. That is empirical evidence about
one oracle. It cannot tell "the RTL and the model share a bug" from "both are
correct", because nothing outside the pair is consulted.

This module closes that gap by checking the model against the ANALYTIC CIC
transfer function - textbook mathematics, derived independently of both the
model and the RTL:

    H(z) = ( (1 - z^-(R*M)) / (1 - z^-1) )^N            N = 3, M = 1

  * Impulse response: h = rect_R * rect_R * rect_R (exact integer convolution),
    length 3R-2, symmetric.
  * DC gain:  H(1) = sum(h) = (R*M)^N = R^3, EXACT - an integer identity, not a
    tolerance.
  * Magnitude:  |H(f)| / R^3 = | sin(pi f R M) / (R M sin(pi f)) |^N,
    f normalized to the INPUT (oversampled) rate.
  * Nulls at f = m/(R*M), m = 1 .. R-1.
  * Passband droop at the output Nyquist f = 1/(2R) tends to (2/pi)^N as R grows
    (-11.767 dB for N=3).

Checks performed (each prints PASS/FAIL):

  1  h-exact          exact integer impulse response: length, symmetry, peak
  2  dc-gain          sum(h) == R^3 exactly, and the model's own settled
                      all-ones output equals R^3 exactly (integer, no tolerance)
  3  datapath         the model's raw comb output equals the closed-form
                      convolution (h, then decimate) mod 2^W, BIT-EXACT, over
                      PRBS / sine / DC streams - this also proves the Hogenauer
                      wraparound is being undone correctly
  4  freq-response    |DFT(h)| vs the closed-form magnitude at M frequency
                      points, to machine precision
  5  nulls            |H| at f = m/R is zero to machine precision
  6  droop            droop at the passband edge (and at f_edge/2, f_edge/4)
                      vs the closed-form value, plus the (2/pi)^3 asymptote
  7  simulated        the FULL pipeline (sigma-delta modulator -> model ->
                      coherent DFT) lands on the closed-form magnitude

Checks 1-6 involve no simulation at all: they are analytic identities, which is
what moves the FPGA result from "our oracle agrees with our RTL" (E3) to "our
oracle agrees with the mathematics the oracle is supposed to implement" (E1).

Usage:
    python golden/cic_closed_form.py                 # full table, all OSRs
    python golden/cic_closed_form.py --osr 64        # one OSR
    python golden/cic_closed_form.py --points 512    # denser frequency sweep
"""

from __future__ import annotations

import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sinc3_model import (  # noqa: E402
    M_DELAY,
    N_STAGES,
    Sinc3,
    cic_params,
    dout_to_analog,
    gen_dc,
    gen_prbs,
    gen_sine,
)

#: Input-rate clocks between a bit entering the integrator chain and its
#: contribution appearing at the comb output: three cascaded registered
#: accumulators, i1 -> i2 -> i3. Verified for every OSR by check 3.
PIPELINE_LATENCY = N_STAGES

DEFAULT_OSRS = (32, 64, 128, 256)


def _pow2(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


# ---------------------------------------------------------------------------
# closed form
# ---------------------------------------------------------------------------

def impulse_response(osr: int, n: int = N_STAGES, m: int = M_DELAY) -> np.ndarray:
    """h = rect_(R*M) convolved with itself N times, in exact integers."""
    rect = np.ones(osr * m, dtype=np.int64)
    h = np.array([1], dtype=np.int64)
    for _ in range(n):
        h = np.convolve(h, rect)
    return h


def magnitude(f, osr: int, n: int = N_STAGES, m: int = M_DELAY):
    """Closed-form |H(f)| normalized to unity at DC.

        |H(f)| / (R*M)^N = | sin(pi f R M) / (R M sin(pi f)) |^N

    f is normalized to the input (oversampled) rate; f = 0 uses the limit 1.
    """
    f = np.asarray(f, dtype=float)
    rm = osr * m
    num = np.sin(np.pi * f * rm)
    den = rm * np.sin(np.pi * f)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(np.isclose(np.sin(np.pi * f), 0.0), 1.0, num / den)
    return np.abs(ratio) ** n


def droop_db(f, osr: int) -> float:
    return 20.0 * math.log10(float(magnitude(f, osr)))


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

class Table:
    def __init__(self):
        self.rows = []
        self.ok = True

    def add(self, check, osr, detail, good, metric=""):
        self.rows.append((check, osr, detail, metric, bool(good)))
        self.ok &= bool(good)
        return good

    def render(self):
        w_c = max(9, max(len(r[0]) for r in self.rows))
        w_d = max(6, min(58, max(len(r[2]) for r in self.rows)))
        w_m = max(6, max(len(r[3]) for r in self.rows))
        head = f"{'CHECK':<{w_c}}  {'OSR':>4}  {'DETAIL':<{w_d}}  {'METRIC':>{w_m}}  RESULT"
        out = [head, "-" * len(head)]
        for c, osr, d, m, good in self.rows:
            out.append(
                f"{c:<{w_c}}  {osr:>4}  {d[:w_d]:<{w_d}}  {m:>{w_m}}  "
                f"{'PASS' if good else 'FAIL'}"
            )
        return "\n".join(out)


def check_h_exact(t: Table, osr: int) -> None:
    h = impulse_response(osr)
    want_len = N_STAGES * (osr * M_DELAY - 1) + 1
    t.add("h-exact", osr, f"len(h) == N*(R*M-1)+1 == {want_len}", len(h) == want_len,
          str(len(h)))
    t.add("h-exact", osr, "h is symmetric (linear phase)",
          bool(np.array_equal(h, h[::-1])))
    # Peak of a triple rectangular convolution. h[n] counts the (a,b,c) in
    # [0,R-1]^3 with a+b+c == n, which inclusion-exclusion gives in closed
    # form as sum_k (-1)^k C(3,k) C(n - kR + 2, 2); the maximum sits at the
    # centre n = floor(3(R-1)/2).
    centre = (N_STAGES * (osr - 1)) // 2
    peak_ref = sum(
        (-1) ** k * math.comb(N_STAGES, k) * math.comb(centre - k * osr + 2, 2)
        for k in range(N_STAGES + 1)
        if centre - k * osr >= 0
    )
    t.add("h-exact", osr, "peak matches the inclusion-exclusion kernel value",
          int(h.max()) == peak_ref, str(int(h.max())))


def check_dc_gain(t: Table, osr: int) -> None:
    h = impulse_response(osr)
    gain = (osr * M_DELAY) ** N_STAGES
    t.add("dc-gain", osr, f"sum(h) == (R*M)^N == {gain}  (exact integer)",
          int(h.sum()) == gain, str(int(h.sum())))
    t.add("dc-gain", osr, "cic_params GAIN agrees", cic_params(osr)["GAIN"] == gain)

    # The model itself: a sustained all-ones window must produce exactly R^3.
    model = Sinc3(osr)
    raws = []
    for _ in range(osr * (N_STAGES + 4)):
        for _ in range(osr):
            model.step(1)
        raws.append(model.dout_raw)
    settled = raws[N_STAGES + 2]
    t.add("dc-gain", osr, "model all-ones raw output == R^3 (no tolerance)",
          settled == gain, str(settled))
    if _pow2(osr):
        t.add("dc-gain", osr, "and it saturates DOUT to 0xffff", model.dout == 0xFFFF,
              f"0x{model.dout:04x}")
    else:
        # Documented model limitation: for non-power-of-two R, full scale R^3
        # is not 2^GBITS, so the top of the 16-bit output range is unused and
        # +FS does not reach 0xffff. The raw check above is the real one.
        t.add("dc-gain", osr, "DOUT full scale < 0xffff (R not a power of two, by design)",
              model.dout < 0xFFFF, f"0x{model.dout:04x}")


def _closed_form_decimate(bits, osr: int) -> list[int]:
    """Reference implementation straight from H(z): FIR by h, then decimate.

    Output k corresponds to input index n_k = (k+1)*R - 1, and the model's
    three-clock integrator pipeline delays every contribution by
    PIPELINE_LATENCY, so the tap index runs from n_k - PIPELINE_LATENCY.
    Everything is reduced mod 2^W, which is where Hogenauer's claim - that the
    comb chain exactly undoes integrator wraparound - gets tested.
    """
    h = impulse_response(osr)
    w_mask = cic_params(osr)["MASK"]
    b = np.asarray(bits, dtype=np.int64)
    full = np.convolve(b, h)  # full[n] = sum_j h[j] * b[n-j]
    out = []
    k = 0
    while True:
        n = (k + 1) * osr - 1 - PIPELINE_LATENCY
        if (k + 1) * osr - 1 >= len(b):
            break
        out.append(int(full[n]) & w_mask if n >= 0 else 0)
        k += 1
    return out


def check_datapath(t: Table, osr: int) -> None:
    streams = {
        "prbs": gen_prbs(osr * 24, seed=0xACE1),
        "sine": gen_sine(0.7, 5, osr * 24),
        "dc+0.5": gen_dc(0.5, osr * 24),
        "rails": ([1] * (osr * 12) + [0] * (osr * 12)),
    }
    for name, bits in streams.items():
        model = Sinc3(osr)
        got = []
        for bit in bits:
            valid, _ = model.step(bit)
            if valid:
                got.append(model.dout_raw)
        want = _closed_form_decimate(bits, osr)
        n = min(len(got), len(want))
        # The first N outputs are the comb chain filling; h-convolution has no
        # such state, so compare from output N onwards.
        skip = N_STAGES
        bad = [i for i in range(skip, n) if got[i] != want[i]]
        t.add("datapath", osr, f"{name}: raw comb == conv(h) mod 2^W, bit-exact",
              not bad, f"{n - skip - len(bad)}/{n - skip}")


def check_freq_response(t: Table, osr: int, points: int) -> None:
    h = impulse_response(osr).astype(float)
    gain = float((osr * M_DELAY) ** N_STAGES)

    # Zero-pad to a length that is a multiple of R*M, so the FFT bin grid lands
    # exactly on the analytic nulls and the comparison is not softened by grid
    # misalignment. Never shorter than h itself, or the "padding" would
    # silently truncate the impulse response.
    period = osr * M_DELAY
    need = max(2 * points, len(h))
    length = int(np.ceil(need / period)) * period
    spec = np.abs(np.fft.rfft(h, n=length)) / gain
    freqs = np.arange(len(spec)) / length
    ref = magnitude(freqs, osr)

    null = np.isclose(np.sin(np.pi * freqs * osr * M_DELAY), 0.0, atol=1e-12) & (freqs > 0)
    body = ~null

    # Two tolerances, because a sinc^3 stopband reaches 1e-10 of DC gain and a
    # pure relative test there would only be measuring float64 cancellation in
    # the FFT. Absolute error (normalized to the DC gain of 1) is the strict
    # machine-precision claim; the relative test covers everything above the
    # noise floor of the arithmetic itself.
    abs_err = float(np.max(np.abs(spec[body] - ref[body])))
    t.add("freq-resp", osr,
          f"|FFT(h)|/R^3 vs closed form, max ABS err over {int(body.sum())} pts",
          abs_err < 1e-13, f"{abs_err:.2e}")

    big = body & (ref > 1e-6)
    rel_err = float(np.max(np.abs(spec[big] - ref[big]) / ref[big]))
    t.add("freq-resp", osr,
          f"same, max REL err over the {int(big.sum())} pts with |H| > 1e-6",
          rel_err < 1e-9, f"{rel_err:.2e}")

    t.add("nulls", osr, f"|H| at the {int(null.sum())} analytic nulls f=m/R",
          float(np.max(spec[null])) < 1e-12 if null.any() else True,
          f"{float(np.max(spec[null])) if null.any() else 0.0:.2e}")


def check_droop(t: Table, osr: int) -> None:
    h = impulse_response(osr).astype(float)
    gain = float((osr * M_DELAY) ** N_STAGES)
    edge = 1.0 / (2.0 * osr)  # output Nyquist, normalized to the input rate

    for label, f in (("f_edge (out Nyquist)", edge),
                     ("f_edge/2", edge / 2.0),
                     ("f_edge/4", edge / 4.0)):
        # Exact DTFT of h at this single frequency - no FFT grid involved.
        j = np.arange(len(h))
        dtft = abs(np.sum(h * np.exp(-2j * np.pi * f * j))) / gain
        ref = float(magnitude(f, osr))
        rel = abs(dtft - ref) / ref
        t.add("droop", osr, f"{label}: DTFT vs closed form ({20 * math.log10(ref):+.3f} dB)",
              rel < 1e-12, f"{rel:.2e}")

    # As R grows the edge droop approaches (2/pi)^N; the residual is O(1/R^2).
    asym = (2.0 / math.pi) ** N_STAGES
    got = float(magnitude(edge, osr))
    t.add("droop", osr, f"edge droop -> (2/pi)^3 = {20 * math.log10(asym):+.3f} dB as R grows",
          abs(got - asym) < 4.0 / (osr * osr), f"{20 * math.log10(got):+.3f}dB")


def check_simulated(t: Table, osr: int) -> None:
    """The one empirical check: full modulator -> model -> coherent DFT.

    Ties the analytic magnitude to what the pipeline actually produces. The
    tolerance is loose because sigma-delta quantization noise is real; the
    point is that the SHAPE is the closed form, not that it is exact.

    Only meaningful for power-of-two R: `dout_to_analog` assumes full scale
    R^3 aligns to 2^16, which is exactly the case the model documents.
    """
    if not _pow2(osr):
        t.add("simulated", osr, "skipped: dout_to_analog needs R^3 == 2^GBITS", True, "n/a")
        return
    skip, na, amp = 8, 1024, 0.5
    worst = 0.0
    for cycles in (4, 17, 40, 80, 160):
        n = (na + skip) * osr
        bits = gen_sine(amp, cycles, n, period_n=na * osr)
        out = Sinc3(osr).run(bits)[skip:skip + na]
        sig = np.array([dout_to_analog(d) for d in out])
        sig = sig - sig.mean()
        meas = 2.0 * abs(np.fft.rfft(sig)[cycles]) / na
        pred = amp * float(magnitude(cycles / (na * osr), osr))
        worst = max(worst, abs(meas - pred) / pred)
    t.add("simulated", osr, "modulator->model->DFT lands on the closed form (5 tones)",
          worst < 2e-3, f"{worst:.2e}")


# ---------------------------------------------------------------------------

def run(osrs=DEFAULT_OSRS, points: int = 256, simulated: bool = True) -> bool:
    t = Table()
    for osr in osrs:
        check_h_exact(t, osr)
        check_dc_gain(t, osr)
        check_datapath(t, osr)
        check_freq_response(t, osr, points)
        check_droop(t, osr)
        if simulated:
            check_simulated(t, osr)

    print("sinc^3 golden model vs closed-form CIC transfer function")
    print(f"H(z) = ((1 - z^-(R*M)) / (1 - z^-1))^{N_STAGES}   with N={N_STAGES}, M={M_DELAY}")
    print()
    print(t.render())
    print()
    passed = sum(1 for r in t.rows if r[4])
    print(f"{passed}/{len(t.rows)} checks passed")
    print("CIC_CLOSED_FORM:", "PASS" if t.ok else "FAIL")
    return t.ok


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate sinc3_model.py against the CIC closed form.")
    ap.add_argument("--osr", type=int, action="append",
                    help="OSR to check (repeatable; default 32/64/128/256)")
    ap.add_argument("--points", type=int, default=256,
                    help="minimum number of frequency points in the sweep")
    ap.add_argument("--no-simulated", action="store_true",
                    help="analytic checks only (no sigma-delta simulation)")
    a = ap.parse_args()
    return 0 if run(a.osr or DEFAULT_OSRS, a.points, not a.no_simulated) else 1


if __name__ == "__main__":
    raise SystemExit(main())
