#!/usr/bin/env python3
"""
TensorCollapse two-board observer loop - ONE COMMAND.

    python scripts/run_observer_loop.py --dut COM6 --observer COM7

Board 1 (DUT) materializes a TC_BEHAVIOR schema as a square wave on GPIO4.
Board 2 (OBSERVER) watches that pin through a jumper, timestamps the edges and
reports the measured period/duty over serial. This host compares measurement
against schema and returns a verdict. No human looks at an LED; the reward is
a measurement. That is the whole point of the loop.

WIRING (also in firmware/boards/observer/README.md):

    DUT GPIO4  ------------------>  OBSERVER GPIO5
    DUT GND    ------------------>  OBSERVER GND

What it does:
  1. Refuses to touch any port the fleet probe marks protected (the Korvo
     running wifi_sim) and verifies each target really is an ESP32-C5 before
     writing a single byte of flash.
  2. Reuses boards that are already running the right firmware (detected from
     their banner) instead of reflashing them.
  3. Sets the DUT schema at RUNTIME over serial (`TC_SET`), so a K-schema sweep
     costs milliseconds and zero flash wear. If the DUT does not acknowledge
     (host attached to the UART bridge rather than the USB-Serial-JTAG port),
     it falls back to rebuilding with the schema baked in and reflashing.
  4. Collects N observer samples per schema, compares within tolerance, prints
     PASS/FAIL plus period mean/sigma and duty, and exits honestly.

Exit codes: 0 = all evals passed, 1 = at least one eval failed, 2 = could not
run the loop at all (no boards / not wired / unsafe port).

Offline:
  python scripts/run_observer_loop.py --selftest     # no hardware needed
"""

import argparse
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import observer_fw
import probe_fleet
from observer_host import parse_tcobs_line, reward_from_measurement

BAUD = 115200
ACK_TIMEOUT_S = 4.0
BOOT_TIMEOUT_S = 12.0

DEFAULT_TOL_PCT = 0.5
DEFAULT_DUTY_TOL_PP = 3
DEFAULT_SAMPLES = 8
DEFAULT_DISCARD = 2

# Deterministic sweep. Element 0 is the default single-eval schema, so
# --evals 1 and no --evals agree.
SWEEP = [
    {"period_ms": 500, "duty_pct": 50},
    {"period_ms": 200, "duty_pct": 25},
    {"period_ms": 1000, "duty_pct": 75},
    {"period_ms": 300, "duty_pct": 40},
    {"period_ms": 800, "duty_pct": 60},
    {"period_ms": 150, "duty_pct": 50},
    {"period_ms": 1200, "duty_pct": 30},
    {"period_ms": 650, "duty_pct": 70},
]

WIRING_HINT = (
    "Connect the two ESP32-C5 devkits and wire them per "
    "firmware/boards/observer/README.md:\n"
    f"    DUT {observer_fw.DUT_OUT_PIN} -> OBSERVER {observer_fw.OBSERVER_IN_PIN}\n"
    "    DUT GND   -> OBSERVER GND\n"
    "then re-run this command."
)


# --------------------------------------------------------------------------
# Pure logic (all of this is exercised by --selftest, no hardware involved)
# --------------------------------------------------------------------------

def schedule(evals, period_ms=None, duty_pct=None):
    """Builds the list of schemas to run."""
    if period_ms is not None or duty_pct is not None:
        base = {
            "period_ms": period_ms if period_ms is not None else 500,
            "duty_pct": duty_pct if duty_pct is not None else 50,
        }
        if evals <= 1:
            return [base]
        # Keep the caller's schema first, then walk the sweep for the rest.
        rest = [s for s in SWEEP if s != base]
        return [base] + [rest[i % len(rest)] for i in range(evals - 1)]
    return [SWEEP[i % len(SWEEP)] for i in range(max(1, evals))]


def tc_set_line(schema):
    """The command the DUT firmware parses (first two integers on the line)."""
    return 'TC_SET {"period_ms":%d,"duty_pct":%d}\n' % (
        int(schema["period_ms"]),
        int(schema["duty_pct"]),
    )


def stats(samples):
    """Collapses TCOBS dicts into period mean/sigma/median and duty."""
    periods = [
        (s["period_us"] / 1000.0) if s.get("period_us") else float(s["period_ms"])
        for s in samples
        if s.get("period_us") or s.get("period_ms")
    ]
    duties = [float(s["duty_pct"]) for s in samples if "duty_pct" in s]
    if not periods:
        return None
    return {
        "n": len(periods),
        "period_mean_ms": statistics.fmean(periods),
        "period_median_ms": statistics.median(periods),
        "period_sigma_ms": statistics.pstdev(periods) if len(periods) > 1 else 0.0,
        "duty_mean_pct": statistics.fmean(duties) if duties else None,
        "duty_sigma_pp": statistics.pstdev(duties) if len(duties) > 1 else 0.0,
    }


def judge(schema, samples, tol_pct=DEFAULT_TOL_PCT, duty_tol_pp=DEFAULT_DUTY_TOL_PP):
    """Compares observer samples against the schema. Returns (ok, report)."""
    st = stats(samples)
    if st is None:
        return False, {
            "status": "no_tcobs",
            "schema": schema,
            "hint": f"no edges seen - check the {observer_fw.DUT_OUT_PIN} -> "
                    f"{observer_fw.OBSERVER_IN_PIN} jumper and the GND-GND wire",
        }

    # Median is the verdict statistic (one bounced edge must not fail a board);
    # mean and sigma are reported so the human sees the real spread.
    period_err_pct = abs(st["period_median_ms"] - schema["period_ms"]) / schema["period_ms"] * 100.0
    duty_err_pp = (
        abs(st["duty_mean_pct"] - schema["duty_pct"]) if st["duty_mean_pct"] is not None else None
    )
    ok = period_err_pct <= tol_pct and (duty_err_pp is None or duty_err_pp <= duty_tol_pp)

    meas = {"period_ms": st["period_median_ms"], "duty_pct": st["duty_mean_pct"]}
    return ok, {
        "status": "ok" if ok else "out_of_tolerance",
        "schema": schema,
        "samples": st["n"],
        "period_mean_ms": round(st["period_mean_ms"], 3),
        "period_median_ms": round(st["period_median_ms"], 3),
        "period_sigma_ms": round(st["period_sigma_ms"], 3),
        "period_err_pct": round(period_err_pct, 4),
        "duty_mean_pct": round(st["duty_mean_pct"], 2) if st["duty_mean_pct"] is not None else None,
        "duty_sigma_pp": round(st["duty_sigma_pp"], 2),
        "duty_err_pp": round(duty_err_pp, 2) if duty_err_pp is not None else None,
        "reward": round(reward_from_measurement(meas, schema["period_ms"], schema["duty_pct"]), 5),
    }


def render_table(reports):
    head = (
        f"{'#':>2}  {'SCHEMA':<22}  {'MEASURED period ms':<22}  "
        f"{'sigma':>7}  {'err%':>7}  {'duty%':>7}  {'reward':>8}  VERDICT"
    )
    rows = [head, "-" * len(head)]
    for i, (ok, r) in enumerate(reports, 1):
        sch = f"{r['schema']['period_ms']}ms/{r['schema']['duty_pct']}%"
        if r["status"] == "no_tcobs":
            rows.append(f"{i:>2}  {sch:<22}  {'(no edges observed)':<22}  "
                        f"{'-':>7}  {'-':>7}  {'-':>7}  {'-':>8}  FAIL")
            continue
        rows.append(
            f"{i:>2}  {sch:<22}  "
            f"{r['period_mean_ms']:<22.3f}  {r['period_sigma_ms']:>7.3f}  "
            f"{r['period_err_pct']:>7.3f}  "
            f"{(r['duty_mean_pct'] if r['duty_mean_pct'] is not None else float('nan')):>7.2f}  "
            f"{r['reward']:>8.5f}  {'PASS' if ok else 'FAIL'}"
        )
    return "\n".join(rows)


# --------------------------------------------------------------------------
# Hardware plumbing
# --------------------------------------------------------------------------

def sniff(port, seconds=2.5):
    """Passively identifies what firmware a port is running."""
    status, text = probe_fleet.listen(port, seconds=seconds)
    role = probe_fleet.classify_banner(text) if status == "ok" else None
    return status, role, text


def assert_safe(port, role, allow_unverified=False):
    """Hard gate: never flash a protected board, never flash a non-C5."""
    if role in probe_fleet.PROTECTED_ROLES:
        sys.exit(
            f"[-] REFUSING to touch {port}: it is running '{role}'. "
            "That board is not part of this loop."
        )
    if allow_unverified:
        return None
    print(f"[*] Verifying chip identity on {port} (esptool chip-id; this resets the board) ...")
    chip = probe_fleet.chip_id(port)
    if chip is None:
        sys.exit(
            f"[-] Could not read the chip id on {port}. Refusing to flash an unidentified "
            "board. Run `python scripts/probe_fleet.py` first, or pass --skip-chip-check "
            "if you are certain."
        )
    if "C5" not in chip.upper():
        sys.exit(
            f"[-] REFUSING to flash {port}: chip is {chip}, not an ESP32-C5. "
            "Only the two idle C5 devkits are in scope for this loop."
        )
    print(f"[+] {port} is {chip}.")
    return chip


def ensure_firmware(port, variant, expect_role, force=False, skip_chip_check=False,
                    period_ms=500, duty_pct=50):
    """Flashes `variant` onto `port` unless it already runs the right firmware."""
    status, role, _ = sniff(port)
    if status == "busy":
        sys.exit(f"[-] {port} is in use by another process. Close the monitor and re-run.")
    if status.startswith("error"):
        sys.exit(f"[-] Cannot open {port}: {status}")
    if role in probe_fleet.PROTECTED_ROLES:
        assert_safe(port, role)  # exits

    if role == expect_role and not force:
        print(f"[+] {port} already runs the {variant} firmware - reusing it (no flash).")
        return False

    assert_safe(port, role, allow_unverified=skip_chip_check)
    bin_file = observer_fw.bin_path(variant)
    if force or not os.path.exists(bin_file):
        observer_fw.build(variant, period_ms=period_ms, duty_pct=duty_pct)
    observer_fw.flash(port, bin_file)
    return True


def wait_for(port, predicate, timeout, ser=None, echo=False):
    """Reads lines until `predicate(line)` is true. Returns (line, all_text)."""
    own = ser is None
    if own:
        ser = probe_fleet.open_no_reset(port, baud=BAUD, timeout=0.2)
    seen = []
    end = time.time() + timeout
    try:
        while time.time() < end:
            raw = ser.readline().decode("utf-8", errors="replace")
            if not raw.strip():
                continue
            seen.append(raw.strip())
            if echo:
                print(f"    {port}: {raw.strip()}")
            if predicate(raw):
                return raw.strip(), seen
    finally:
        if own:
            ser.close()
    return None, seen


def set_schema(dut_ser, schema, timeout=ACK_TIMEOUT_S):
    """Sends TC_SET and waits for the DUT's TC_ACK. Returns True on ack."""
    dut_ser.reset_input_buffer()
    dut_ser.write(tc_set_line(schema).encode("ascii"))
    dut_ser.flush()
    end = time.time() + timeout
    while time.time() < end:
        raw = dut_ser.readline().decode("utf-8", errors="replace")
        if "TC_ACK" in raw:
            return True
        if "TC_NAK" in raw:
            return False
    return False


def collect(observer_port, want, discard=DEFAULT_DISCARD, timeout=None):
    """Collects `want` TCOBS samples after discarding the first `discard`."""
    samples, idle_seen = [], 0
    ser = probe_fleet.open_no_reset(observer_port, baud=BAUD, timeout=0.5)
    try:
        ser.reset_input_buffer()
        need = want + discard
        # Generous ceiling: enough for the slowest sweep schema plus settling.
        end = time.time() + (timeout if timeout else max(20.0, need * 2.0))
        while len(samples) < need and time.time() < end:
            raw = ser.readline().decode("utf-8", errors="replace")
            if not raw.strip():
                continue
            if "TCOBS_IDLE" in raw:
                idle_seen += 1
                continue
            d = parse_tcobs_line(raw)
            if d:
                samples.append(d)
    finally:
        ser.close()
    return samples[discard:], idle_seen


# --------------------------------------------------------------------------
# Headless simulation - exercises the whole loop with no boards attached
# --------------------------------------------------------------------------

class SimBoards:
    """A software stand-in for the DUT + observer pair.

    Reproduces what the firmware actually does: the DUT clamps the schema and
    splits it into whole-millisecond high/low phases; the observer measures
    rise-to-rise in microseconds with a little edge-detection latency. Enough
    to regression-test every host-side decision (settling, judging, sweeping,
    reward) without touching hardware.
    """

    #: microseconds of edge-detection latency the observer's poll loop adds
    JITTER_US = 40

    def __init__(self, wired=True, seed=1234):
        import random

        self.wired = wired
        self.rng = random.Random(seed)
        self.period_ms = 500
        self.duty_pct = 50

    def set_schema(self, _ser, schema, timeout=None):
        p = min(max(int(schema["period_ms"]), 10), 10_000)
        d = min(max(int(schema["duty_pct"]), 1), 99)
        high = min(max(p * d // 100, 1), p - 1)
        self.period_ms, self.duty_pct = p, high * 100 / p
        self.high_ms = high
        return True

    def collect(self, _port, want, discard=DEFAULT_DISCARD, timeout=None):
        if not self.wired:
            return [], want + discard
        out = []
        for _ in range(want + discard):
            j = self.rng.uniform(-self.JITTER_US, self.JITTER_US)
            period_us = self.period_ms * 1000 + j
            high_us = self.high_ms * 1000 + self.rng.uniform(-self.JITTER_US, self.JITTER_US)
            out.append(
                {
                    "period_ms": int(period_us // 1000),
                    "period_us": int(period_us),
                    "high_us": int(high_us),
                    "duty_pct": int(high_us * 100 / period_us),
                }
            )
        return out[discard:], 0


def install_simulation(sim):
    """Swaps the two hardware entry points for their simulated twins."""
    g = globals()
    g["set_schema"] = sim.set_schema
    g["collect"] = sim.collect


# --------------------------------------------------------------------------
# Selftest
# --------------------------------------------------------------------------

def selftest():
    # --- schedule -------------------------------------------------------
    assert schedule(1) == [SWEEP[0]]
    assert schedule(3) == SWEEP[:3]
    assert len(schedule(12)) == 12, "sweep must cycle, not truncate"
    custom = schedule(1, period_ms=250, duty_pct=30)
    assert custom == [{"period_ms": 250, "duty_pct": 30}], custom
    multi = schedule(3, period_ms=250, duty_pct=30)
    assert multi[0] == {"period_ms": 250, "duty_pct": 30} and len(multi) == 3, multi

    # --- TC_SET wire format matches what the firmware parses -------------
    line = tc_set_line({"period_ms": 300, "duty_pct": 25})
    assert line.endswith("\n") and "300" in line and "25" in line, line
    ints = [int(t) for t in __import__("re").findall(r"\d+", line)]
    assert ints[:2] == [300, 25], f"firmware takes the first two integers: {ints}"

    # --- judge ----------------------------------------------------------
    sch = {"period_ms": 500, "duty_pct": 50}
    good = [{"period_us": 500000 + d, "period_ms": 500, "duty_pct": 50} for d in (-90, 40, 10, -30)]
    ok, rep = judge(sch, good)
    assert ok and rep["period_err_pct"] < 0.05, rep
    assert rep["period_sigma_ms"] > 0, "sigma must be reported"
    assert abs(rep["reward"]) < 1e-3, rep

    slow = [{"period_us": 530000, "period_ms": 530, "duty_pct": 50}] * 4
    ok, rep = judge(sch, slow)
    assert not ok and rep["status"] == "out_of_tolerance", rep

    skew = [{"period_us": 500000, "period_ms": 500, "duty_pct": 62}] * 4
    ok, rep = judge(sch, skew)
    assert not ok and rep["duty_err_pp"] == 12.0, rep

    ok, rep = judge(sch, [])
    assert not ok and rep["status"] == "no_tcobs" and "jumper" in rep["hint"], rep

    # One outlier (contact bounce) must not fail an otherwise clean run.
    bouncy = good + [{"period_us": 531000, "period_ms": 531, "duty_pct": 47}]
    ok, rep = judge(sch, bouncy)
    assert ok, f"median must absorb a single bounced edge: {rep}"

    # ms-only fallback (firmware without period_us) still judges.
    ok, rep = judge(sch, [{"period_ms": 500, "duty_pct": 50}] * 3)
    assert ok, rep

    # --- sweep aggregation + table --------------------------------------
    reports = [judge(s, [{"period_us": s["period_ms"] * 1000, "period_ms": s["period_ms"],
                          "duty_pct": s["duty_pct"]}] * 4) for s in schedule(3)]
    assert all(ok for ok, _ in reports)
    table = render_table(reports)
    assert "PASS" in table and "sigma" in table and "reward" in table
    fail_table = render_table([judge(sch, [])])
    assert "FAIL" in fail_table and "no edges" in fail_table

    # --- safety gate ----------------------------------------------------
    assert "korvo-wifi_sim" in probe_fleet.PROTECTED_ROLES
    assert observer_fw.DUT_OUT_PIN == "GPIO4" and observer_fw.OBSERVER_IN_PIN == "GPIO5"

    # --- headless end-to-end: the full sweep against simulated boards ----
    sim = SimBoards(wired=True)
    for s in schedule(len(SWEEP)):
        assert sim.set_schema(None, s)
        got, _ = sim.collect(None, DEFAULT_SAMPLES)
        ok, rep = judge(s, got)
        assert ok, f"simulated loop must pass schema {s}: {rep}"
        assert rep["period_sigma_ms"] > 0, "simulated jitter must survive to the report"

    unwired = SimBoards(wired=False)
    unwired.set_schema(None, SWEEP[0])
    got, idle = unwired.collect(None, DEFAULT_SAMPLES)
    ok, rep = judge(SWEEP[0], got)
    assert not ok and rep["status"] == "no_tcobs" and idle > 0, (ok, rep, idle)

    print("OBSERVER_LOOP_SELFTEST_OK: schedule, TC_SET format, verdict, sweep table, "
          "safety constants, headless wired/unwired sweep all pass.")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def resolve_ports(args):
    if args.dut and args.observer:
        if args.dut == args.observer:
            sys.exit("[-] --dut and --observer must be different ports.")
        return args.dut, args.observer

    print("[*] No ports given; probing the fleet ...")
    results = probe_fleet.probe(seconds=2.0)
    print(probe_fleet.render(results))
    cands = probe_fleet.candidates(results)
    if len(cands) < 2:
        print()
        print("[-] Need two idle ESP32-C5 boards; found "
              f"{len(cands)} ({', '.join(cands) or 'none'}).")
        print(WIRING_HINT)
        sys.exit(2)
    dut, obs = args.dut or cands[0], args.observer or cands[1]
    print(f"[*] Auto-selected --dut {dut} --observer {obs}")
    return dut, obs


def main():
    ap = argparse.ArgumentParser(description="Run the two-board observer loop.")
    ap.add_argument("--dut", help="port of the board that DRIVES the waveform")
    ap.add_argument("--observer", help="port of the board that MEASURES it")
    ap.add_argument("--period-ms", type=int, help="schema period (default 500)")
    ap.add_argument("--duty-pct", type=int, help="schema duty (default 50)")
    ap.add_argument("--evals", type=int, default=1, help="how many schemas to sweep")
    ap.add_argument("--samples", type=int, default=DEFAULT_SAMPLES,
                    help="observer samples judged per schema")
    ap.add_argument("--discard", type=int, default=DEFAULT_DISCARD,
                    help="samples dropped after a schema change (settling)")
    ap.add_argument("--tol-pct", type=float, default=DEFAULT_TOL_PCT)
    ap.add_argument("--duty-tol-pp", type=float, default=DEFAULT_DUTY_TOL_PP)
    ap.add_argument("--build", action="store_true", help="rebuild both images first")
    ap.add_argument("--force-flash", action="store_true", help="flash even if already correct")
    ap.add_argument("--skip-chip-check", action="store_true",
                    help="do not run esptool chip-id before flashing (NOT recommended)")
    ap.add_argument("--json", help="write the full report to this path")
    ap.add_argument("--simulate", action="store_true",
                    help="run the whole loop against simulated boards (no hardware)")
    ap.add_argument("--unwired", action="store_true",
                    help="with --simulate, model a missing jumper (expects FAIL)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return

    schemas = schedule(args.evals, args.period_ms, args.duty_pct)

    if args.simulate:
        install_simulation(SimBoards(wired=not args.unwired))
        dut_port = obs_port = "SIM"
        dut_ser = None
        print("[*] SIMULATION: no hardware touched; the host-side loop is exercised in full.")
    else:
        dut_port, obs_port = resolve_ports(args)

        if args.build:
            observer_fw.build("observer")
            observer_fw.build("dut", schemas[0]["period_ms"], schemas[0]["duty_pct"])

        print()
        ensure_firmware(obs_port, "observer", "tc-observer",
                        force=args.force_flash, skip_chip_check=args.skip_chip_check)
        dut_flashed = ensure_firmware(
            dut_port, "dut", "tc-dut", force=args.force_flash,
            skip_chip_check=args.skip_chip_check,
            period_ms=schemas[0]["period_ms"], duty_pct=schemas[0]["duty_pct"],
        )
        if dut_flashed:
            print("[*] Waiting for the DUT to boot ...")
            wait_for(dut_port, lambda ln: "TC_ROLE" in ln or "TC_BEHAVIOR" in ln,
                     BOOT_TIMEOUT_S, echo=True)

        # Keep one no-reset handle on the DUT for the whole sweep: reopening
        # with DTR/RTS asserted would reset it back to its compiled-in schema.
        try:
            dut_ser = probe_fleet.open_no_reset(dut_port, baud=BAUD, timeout=0.3)
        except Exception as exc:
            sys.exit(f"[-] Cannot open the DUT port {dut_port}: {exc}")

    reports, runtime_ok = [], True
    try:
        for i, schema in enumerate(schemas, 1):
            print()
            print(f"[eval {i}/{len(schemas)}] schema "
                  f"{{period_ms:{schema['period_ms']}, duty_pct:{schema['duty_pct']}}}")

            applied = set_schema(dut_ser, schema)
            if applied:
                print("    DUT acknowledged (TC_SET, no reflash).")
            else:
                runtime_ok = False
                print("    DUT did not acknowledge TC_SET "
                      "(host is probably on the UART bridge, not USB-Serial-JTAG).")
                print("    Falling back to a rebuild + reflash with the schema baked in.")
                dut_ser.close()
                observer_fw.build("dut", schema["period_ms"], schema["duty_pct"])
                observer_fw.flash(dut_port, observer_fw.bin_path("dut"))
                wait_for(dut_port, lambda ln: "TC_BEHAVIOR" in ln, BOOT_TIMEOUT_S, echo=True)
                dut_ser = probe_fleet.open_no_reset(dut_port, baud=BAUD, timeout=0.3)

            # Settling ceiling scales with the period so slow schemas still fill.
            budget = max(20.0, (args.samples + args.discard) * schema["period_ms"] / 1000.0 * 2.5)
            samples, idle = collect(obs_port, args.samples, args.discard, timeout=budget)
            if idle and not samples:
                print(f"    observer reported TCOBS_IDLE x{idle}: alive, but nothing on the wire.")
            ok, rep = judge(schema, samples, args.tol_pct, args.duty_tol_pp)
            rep["reflashed"] = not applied
            reports.append((ok, rep))
            print(f"    {'PASS' if ok else 'FAIL'}  " + json.dumps(
                {k: v for k, v in rep.items() if k not in ("schema", "hint")}))
            if rep.get("hint"):
                print(f"    hint: {rep['hint']}")
    finally:
        try:
            dut_ser.close()
        except Exception:
            pass

    print()
    print(render_table(reports))
    print()
    all_ok = all(ok for ok, _ in reports)
    if not runtime_ok:
        print("[!] At least one schema needed a reflash; the runtime TC_SET path is not "
              "reaching the DUT. Try the board's USB-Serial-JTAG port for a faster sweep.")
    if not all_ok and any(r["status"] == "no_tcobs" for _, r in reports):
        print(WIRING_HINT)

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "dut_port": dut_port,
                    "observer_port": obs_port,
                    "dut_pin": observer_fw.DUT_OUT_PIN,
                    "observer_pin": observer_fw.OBSERVER_IN_PIN,
                    "tolerance_pct": args.tol_pct,
                    "duty_tolerance_pp": args.duty_tol_pp,
                    "runtime_tc_set": runtime_ok,
                    "evals": [r for _, r in reports],
                    "verdict": "OBSERVER_LOOP_HW_OK" if all_ok else "OBSERVER_LOOP_HW_FAIL",
                },
                f,
                indent=2,
            )
        print(f"[+] Wrote {args.json}")

    print("OBSERVER_LOOP_HW_OK" if all_ok else "OBSERVER_LOOP_HW_FAIL")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
