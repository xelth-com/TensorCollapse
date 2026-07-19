#!/usr/bin/env python3
"""
TensorCollapse Observer Bring-Up (Consilium R4, week-1 falsifier).

One command: build (optional) -> flash -> measure -> verdict.

The observer firmware (firmware/observer_main.rs) drives GPIO4 with a known
500 ms / 50% square wave and simultaneously measures it on GPIO5. WIRING:
a physical jumper GPIO4 -> GPIO5 must be in place, otherwise the board prints
TC_EXPECT but no TCOBS lines (the script detects and reports exactly that).

Verdict: OBSERVER_BRINGUP_OK if the median measured period is within
--tolerance-pct (default 0.1%) of the expected period AND duty within ±2 pp.
If a board cannot measure its own square wave to <0.1%, the closed-loop-
verification premise is dead — better to learn that now.

Usage:
  python scripts/bring_up_observer.py --port COM6                 # flash + verify
  python scripts/bring_up_observer.py --port COM6 --build         # cargo build first
  python scripts/bring_up_observer.py --selftest                  # no hardware

Env: TC_ESPTOOL_BIN (default 'esptool'), TC_ESPTOOL_CHIP (default 'esp32c5'),
     TC_OBS_BUILD_DIR (default <repo>/../tc-observer-build).
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from observer_host import parse_tcobs_line

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.environ.get(
    "TC_OBS_BUILD_DIR", os.path.join(os.path.dirname(REPO_ROOT), "tc-observer-build")
)
ELF_REL = os.path.join("target", "riscv32imac-unknown-none-elf", "release", "esp32c5-seed-testbed")
BIN_NAME = "observer_firmware.bin"


def parse_tc_expect_line(line):
    """Returns the parsed dict for a TC_EXPECT line, or None."""
    idx = line.find("TC_EXPECT ")
    if idx < 0:
        return None
    try:
        return json.loads(line[idx + len("TC_EXPECT "):].strip())
    except json.JSONDecodeError:
        return None


def verdict(expect, samples, tolerance_pct=0.1, duty_tol_pp=2):
    """Compares TCOBS samples against the expected period/duty.

    Returns (ok: bool, report: dict). Uses period_us (µs precision) when the
    firmware provides it; integer period_ms floors at 1 ms which is already
    0.2% of a 500 ms period — too coarse for the 0.1% verdict.
    """
    if not samples:
        return False, {"status": "no_tcobs", "hint": "jumper GPIO4->GPIO5 missing or board dead"}
    periods_ms = [
        s["period_us"] / 1000.0 if s.get("period_us") else float(s["period_ms"])
        for s in samples
        if s.get("period_us") or s.get("period_ms")
    ]
    duties = [s["duty_pct"] for s in samples if "duty_pct" in s]
    period = statistics.median(periods_ms)
    duty = statistics.median(duties) if duties else None
    err_pct = abs(period - expect["period_ms"]) / expect["period_ms"] * 100.0
    duty_err = abs(duty - expect["duty_pct"]) if duty is not None else None
    ok = err_pct <= tolerance_pct and (duty_err is None or duty_err <= duty_tol_pp)
    return ok, {
        "status": "ok" if ok else "out_of_tolerance",
        "expected_period_ms": expect["period_ms"],
        "measured_period_ms": round(period, 3),
        "period_err_pct": round(err_pct, 4),
        "expected_duty_pct": expect["duty_pct"],
        "measured_duty_pct": duty,
        "samples": len(samples),
    }


def build():
    print(f"[*] cargo build --release in {BUILD_DIR} ...")
    res = subprocess.run(["cargo", "build", "--release"], cwd=BUILD_DIR)
    if res.returncode != 0:
        sys.exit("[-] Cargo build failed.")
    elf = os.path.join(BUILD_DIR, ELF_REL)
    out_bin = os.path.join(BUILD_DIR, BIN_NAME)
    chip = os.environ.get("TC_ESPTOOL_CHIP", "esp32c5")
    res = subprocess.run(["espflash", "save-image", "--chip", chip, elf, out_bin], cwd=BUILD_DIR)
    if res.returncode != 0 or not os.path.exists(out_bin):
        sys.exit("[-] espflash save-image failed.")
    print(f"[+] Built {out_bin}")
    return out_bin


def flash(port, bin_path):
    esptool_bin = os.environ.get("TC_ESPTOOL_BIN", "esptool")
    chip = os.environ.get("TC_ESPTOOL_CHIP", "esp32c5")
    print(f"[*] Flashing {bin_path} to {port} (chip={chip}) at 0x10000 ...")
    # Mirrors the orchestrator's TclStep::Flash invocation (src/orchestrator.rs).
    res = subprocess.run(
        [esptool_bin, "--chip", chip, "--port", port, "write_flash", "0x10000", bin_path],
        timeout=60,
    )
    if res.returncode != 0:
        sys.exit(f"[-] esptool write_flash failed on {port}.")
    print("[+] Flashed; board hard-resets and boots the observer.")


def measure(port, seconds, baud=115200):
    """Reads the port for `seconds`, returns (expect_dict_or_None, tcobs_samples)."""
    try:
        import serial
    except ImportError:
        sys.exit("[-] pyserial not installed. pip install pyserial")

    ser = None
    for _ in range(10):  # esptool may not have released the port yet
        try:
            ser = serial.Serial(port, baud, timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    if not ser:
        sys.exit(f"[-] Could not open {port}.")

    expect, samples = None, []
    end = time.time() + seconds
    while time.time() < end:
        try:
            raw = ser.readline().decode("utf-8", errors="replace")
        except Exception:
            break
        if not raw.strip():
            continue
        e = parse_tc_expect_line(raw)
        if e:
            expect = e
            print(f"observer: {raw.strip()}")
        d = parse_tcobs_line(raw)
        if d:
            samples.append(d)
            print(f"observer: {raw.strip()}")
    ser.close()
    return expect, samples


def selftest():
    e = parse_tc_expect_line('TC_EXPECT {"period_ms":500,"duty_pct":50}')
    assert e == {"period_ms": 500, "duty_pct": 50}, e
    assert parse_tc_expect_line("noise") is None

    good = [{"period_us": 500120, "period_ms": 500, "duty_pct": 50, "cycles": 4}] * 3
    ok, rep = verdict(e, good)
    assert ok and rep["period_err_pct"] <= 0.1, rep

    bad = [{"period_us": 507000, "period_ms": 507, "duty_pct": 50, "cycles": 4}] * 3
    ok, rep = verdict(e, bad)
    assert not ok and rep["status"] == "out_of_tolerance", rep

    ok, rep = verdict(e, [])
    assert not ok and rep["status"] == "no_tcobs", rep

    # ms-only fallback (no period_us field): 1 ms floor must not fail 500 ms
    ms_only = [{"period_ms": 500, "duty_pct": 50}] * 3
    ok, rep = verdict(e, ms_only)
    assert ok, rep
    print("BRINGUP_SELFTEST_OK: TC_EXPECT parse, verdict tolerance, no-jumper path all pass.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM6")
    parser.add_argument("--seconds", type=int, default=15)
    parser.add_argument("--tolerance-pct", type=float, default=0.1)
    parser.add_argument("--build", action="store_true", help="cargo build + save-image first")
    parser.add_argument("--bin", default=os.path.join(BUILD_DIR, BIN_NAME))
    parser.add_argument("--no-flash", action="store_true", help="only listen and judge")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return

    bin_path = build() if args.build else args.bin
    if not args.no_flash:
        if not os.path.exists(bin_path):
            sys.exit(f"[-] {bin_path} not found. Run with --build first.")
        flash(args.port, bin_path)

    print(f"[*] Listening on {args.port} for {args.seconds}s ...")
    expect, samples = measure(args.port, args.seconds)
    if expect is None:
        # Fall back to the firmware defaults if the boot banner was missed.
        expect = {"period_ms": 500, "duty_pct": 50}
        print("[-] TC_EXPECT not seen (boot banner missed?); using defaults 500ms/50%.")

    ok, report = verdict(expect, samples, tolerance_pct=args.tolerance_pct)
    print(json.dumps(report, indent=2))
    if report.get("status") == "no_tcobs":
        print("[-] Firmware is alive but measures nothing: place a jumper GPIO4 -> GPIO5.")
    print("OBSERVER_BRINGUP_OK" if ok else "OBSERVER_BRINGUP_FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
