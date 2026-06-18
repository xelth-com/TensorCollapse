#!/usr/bin/env python3
"""
TensorCollapse Observer Host (Consilium R4).

Reads the observer board's UART stream, parses TCOBS measurement lines, and
turns them into (a) a behavioral fingerprint and (b) a dense scalar reward —
the signal that replaces the human y/N and enables unattended overnight
evolution.

TCOBS line format (emitted by firmware/observer_main.rs):
  TCOBS {"period_ms":501,"period_us":501230,"duty_pct":50,"cycles":4}

Usage:
  python scripts/observer_host.py --port COM7 --seconds 8 \
         --target-period 500 --target-duty 50
  python scripts/observer_host.py --selftest      # no hardware, parser unit test

As a library:
  from observer_host import read_measurement, reward_from_measurement
"""

import argparse
import json
import statistics
import sys
import time

PERIOD_SPAN_MS = 1900  # matches behavior.PERIOD_SPAN_MS


def parse_tcobs_line(line):
    """Returns the parsed dict for a TCOBS line, or None."""
    idx = line.find("TCOBS ")
    if idx < 0:
        return None
    try:
        return json.loads(line[idx + len("TCOBS "):].strip())
    except json.JSONDecodeError:
        return None


def aggregate(samples):
    """Collapses a list of TCOBS dicts into one measurement (median of fields)."""
    if not samples:
        return None
    periods = [s["period_ms"] for s in samples if "period_ms" in s]
    duties = [s["duty_pct"] for s in samples if "duty_pct" in s]
    return {
        "period_ms": statistics.median(periods) if periods else None,
        "period_std_ms": statistics.pstdev(periods) if len(periods) > 1 else 0.0,
        "duty_pct": statistics.median(duties) if duties else None,
        "samples": len(samples),
    }


def reward_from_measurement(meas, target_period, target_duty=None):
    """Dense scalar reward in (-inf, 0]. 0 = exact. Same normalization as
    behavior.reward so sim and hardware rewards are commensurable."""
    if meas is None or meas.get("period_ms") is None:
        return -10.0  # crash / no signal: large penalty
    r = -abs(meas["period_ms"] - target_period) / PERIOD_SPAN_MS
    if target_duty is not None and meas.get("duty_pct") is not None:
        r -= abs(meas["duty_pct"] - target_duty) / 100.0
    return r


def read_measurement(port, seconds=8, baud=115200):
    """Opens the serial port, collects TCOBS samples for `seconds`, aggregates."""
    try:
        import serial
    except ImportError:
        sys.exit("[-] pyserial not installed. pip install pyserial")

    ser = None
    for _ in range(10):
        try:
            ser = serial.Serial(port, baud, timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    if not ser:
        print(f"[-] Could not open {port}.")
        return None

    samples, end = [], time.time() + seconds
    while time.time() < end:
        try:
            raw = ser.readline().decode("utf-8", errors="replace")
        except Exception:
            break
        d = parse_tcobs_line(raw)
        if d:
            samples.append(d)
            print(f"observer: {raw.strip()}")
    ser.close()
    return aggregate(samples)


def selftest():
    lines = [
        'noise',
        'TCOBS {"period_ms":501,"period_us":501230,"duty_pct":50,"cycles":4}',
        'ESP32: unrelated',
        'TCOBS {"period_ms":499,"period_us":499010,"duty_pct":49,"cycles":4}',
        'TCOBS {"period_ms":500,"period_us":500120,"duty_pct":51,"cycles":4}',
        'TCOBS {"bad json',
    ]
    parsed = [parse_tcobs_line(x) for x in lines]
    assert parsed[0] is None and parsed[2] is None and parsed[5] is None, "non-TCOBS must be None"
    samples = [p for p in parsed if p]
    assert len(samples) == 3, f"expected 3 valid samples, got {len(samples)}"
    meas = aggregate(samples)
    assert meas["period_ms"] == 500, meas
    assert meas["duty_pct"] == 50, meas
    r_good = reward_from_measurement(meas, 500, 50)
    r_off = reward_from_measurement({"period_ms": 1000, "duty_pct": 50}, 500, 50)
    r_dead = reward_from_measurement(None, 500, 50)
    assert r_good > r_off > r_dead, (r_good, r_off, r_dead)
    assert abs(r_good) < 1e-6, f"exact match should be ~0, got {r_good}"
    print("OBSERVER_HOST_OK: parsing, aggregation, reward ordering all pass.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM7")
    parser.add_argument("--seconds", type=int, default=8)
    parser.add_argument("--target-period", type=int, default=500)
    parser.add_argument("--target-duty", type=int, default=None)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return

    meas = read_measurement(args.port, args.seconds)
    if meas is None:
        print(json.dumps({"status": "no_signal", "reward": -10.0}))
        sys.exit(1)
    r = reward_from_measurement(meas, args.target_period, args.target_duty)
    meas["reward"] = round(r, 4)
    meas["status"] = "ok"
    print(json.dumps(meas, indent=2))


if __name__ == "__main__":
    main()
