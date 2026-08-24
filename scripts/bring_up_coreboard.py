#!/usr/bin/env python3
"""
ESP32-S31-Function-CoreBoard-1 bring-up: the first S31 toolchain gate.

Two stages, exit criteria hard-coded:

  PROBE   python scripts/bring_up_coreboard.py --probe --port COM8
          No firmware needed. Runs esptool chip detection over the Type-C->UART
          port (CP2102N bridge, DTR/RTS auto-program). PASS = an ESP32-S31 is
          identified -> prints S31_PROBE_OK. Because the same WROOM-3 module sits
          on the Korvo and the 3 bare modules, this single PASS clears the
          toolchain question for the whole S31 fleet. Tries both esptool v5
          ("chip-id") and v4 ("chip_id") command spellings.

  LOOPBACK  python scripts/bring_up_coreboard.py --port COM8
          Jumper GPIO2 -> GPIO3 on the J2 header. Flashes the bring-up firmware
          (same TC_EXPECT/TCOBS self-loopback protocol as the C5 observer) and
          reuses the observer verdict: COREBOARD_BRINGUP_OK if median period
          within --tolerance-pct (default 0.1%) and duty within +/-2 pp.
          NOTE: needs a built .bin. esp-hal gained esp32s31 on git main
          2026-07-17; build recipe in firmware/boards/coreboard-s31/path-a-esp-hal/
          (espflash 4.5.0 save-image, not esptool elf2image).

Env: TC_ESPTOOL_BIN (default 'esptool'), TC_ESPTOOL_CHIP (default 'esp32s31'),
     TC_FLASH_OFFSET (default '0x10000' — UNVERIFIED for S31, check the ESP-IDF
     partition table on first flash), TC_S31_BUILD_DIR (default
     <repo>/../tc-s31-build).
"""

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bring_up_observer import measure, parse_tc_expect_line, verdict

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.environ.get(
    "TC_S31_BUILD_DIR", os.path.join(os.path.dirname(REPO_ROOT), "tc-s31-build")
)
BIN_NAME = "coreboard_firmware.bin"
DEFAULT_CHIP = os.environ.get("TC_ESPTOOL_CHIP", "esp32s31")


def probe_cmds(port, esptool_bin=None):
    """Chip-detection invocations, esptool v5 spelling first, v4 fallback."""
    esptool_bin = esptool_bin or os.environ.get("TC_ESPTOOL_BIN", "esptool")
    return [
        [esptool_bin, "--port", port, "chip-id"],
        [esptool_bin, "--port", port, "chip_id"],
    ]


def parse_probe_output(text):
    """Extracts the detected chip name from esptool output, or None.

    esptool prints e.g. 'Chip is ESP32-S31 (revision v0.1)' / 'Detecting chip
    type... ESP32-S31'.
    """
    m = re.search(r"Chip is\s+([A-Za-z0-9\-]+)", text)
    if not m:
        m = re.search(r"Detecting chip type\.+\s*([A-Za-z0-9\-]+)", text)
    return m.group(1) if m else None


def probe(port):
    last_output = ""
    for cmd in probe_cmds(port):
        print(f"[*] {' '.join(cmd)}")
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            sys.exit(f"[-] '{cmd[0]}' not found. pip install -U esptool")
        except subprocess.TimeoutExpired:
            print("[-] esptool timed out (board not in download mode? wrong port?)")
            continue
        last_output = (res.stdout or "") + (res.stderr or "")
        chip = parse_probe_output(last_output)
        if chip:
            print(f"[+] Detected chip: {chip}")
            if "S31" in chip.upper():
                print("S31_PROBE_OK")
                return True
            print(f"[-] Expected an ESP32-S31 on this port, esptool sees {chip}.")
            print("S31_PROBE_FAIL")
            return False
        # Unknown-command error -> try the other spelling; else keep output.
    print(last_output.strip()[-2000:])
    print("[-] esptool could not identify a chip. If it errored with 'unknown")
    print("    command' or 'unsupported chip', UPGRADE esptool (S31 support is")
    print("    recent): pip install -U esptool. Manual download mode: hold BOOT")
    print("    (GPIO61), press RESET, release BOOT.")
    print("S31_PROBE_FAIL")
    return False


def flash_cmds(port, bin_path, ram=False, esptool_bin=None):
    """Flash (or load-to-RAM) invocations, esptool v5 spelling first."""
    esptool_bin = esptool_bin or os.environ.get("TC_ESPTOOL_BIN", "esptool")
    offset = os.environ.get("TC_FLASH_OFFSET", "0x10000")
    if ram:
        # Path C: execute straight from SRAM — no bootloader, no flash wear.
        # --no-stub is REQUIRED: the stub flasher occupies 0x2f00a000-0x2f01ce84
        # and overlaps our 0x2f010000 load address (verified on silicon).
        return [
            [esptool_bin, "--chip", DEFAULT_CHIP, "--port", port, "--no-stub", "load-ram", bin_path],
            [esptool_bin, "--chip", DEFAULT_CHIP, "--port", port, "--no-stub", "load_ram", bin_path],
        ]
    return [
        [esptool_bin, "--chip", DEFAULT_CHIP, "--port", port, "write-flash", offset, bin_path],
        [esptool_bin, "--chip", DEFAULT_CHIP, "--port", port, "write_flash", offset, bin_path],
    ]


def flash(port, bin_path, ram=False):
    for cmd in flash_cmds(port, bin_path, ram=ram):
        print(f"[*] {' '.join(cmd)}")
        res = subprocess.run(cmd, timeout=120)
        if res.returncode == 0:
            print("[+] Image delivered; board runs the bring-up loop.")
            return
    sys.exit(f"[-] esptool {'load_ram' if ram else 'flash'} failed on {port}.")


def selftest():
    cmds = probe_cmds("COMX", esptool_bin="esptool")
    assert cmds[0][-1] == "chip-id" and cmds[1][-1] == "chip_id", cmds
    assert all(c[2] == "COMX" for c in cmds), cmds

    assert parse_probe_output("Connecting...\nChip is ESP32-S31 (revision v0.1)\n") == "ESP32-S31"
    assert parse_probe_output("Detecting chip type... ESP32-S31") == "ESP32-S31"
    assert parse_probe_output("Chip is ESP32-C5 (revision v1.0)") == "ESP32-C5"
    assert parse_probe_output("A fatal error occurred") is None

    fc = flash_cmds("COMX", "fw.bin", ram=False, esptool_bin="esptool")
    assert fc[0][-3] == "write-flash" and fc[1][-3] == "write_flash", fc
    rc = flash_cmds("COMX", "fw.bin", ram=True, esptool_bin="esptool")
    assert rc[0][-2] == "load-ram" and rc[1][-2] == "load_ram", rc
    assert all("--no-stub" in c for c in rc), rc

    # Loopback stage reuses the observer protocol end-to-end.
    e = parse_tc_expect_line('TC_EXPECT {"period_ms":500,"duty_pct":50}')
    ok, rep = verdict(e, [{"period_us": 500120, "period_ms": 500, "duty_pct": 50, "cycles": 4}] * 3)
    assert ok, rep
    ok, rep = verdict(e, [])
    assert not ok and rep["status"] == "no_tcobs", rep
    print("COREBOARD_SELFTEST_OK: probe cmds, chip parse, flash/ram cmds, verdict reuse all pass.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM8")
    parser.add_argument("--probe", action="store_true", help="toolchain gate only, no firmware")
    parser.add_argument("--seconds", type=int, default=15)
    parser.add_argument("--tolerance-pct", type=float, default=0.1)
    parser.add_argument("--bin", default=os.path.join(BUILD_DIR, BIN_NAME))
    parser.add_argument("--ram", action="store_true", help="esptool load_ram instead of write_flash (path C)")
    parser.add_argument("--label", default=None, help="lowering path tag for the report (esp-hal/esp-idf/micro-hal)")
    parser.add_argument("--no-flash", action="store_true", help="only listen and judge")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return
    if args.probe:
        sys.exit(0 if probe(args.port) else 1)

    if not args.no_flash:
        if not os.path.exists(args.bin):
            sys.exit(
                f"[-] {args.bin} not found. Build one of the three lowering paths "
                "(see firmware/boards/coreboard-s31/README.md) or run --probe."
            )
        flash(args.port, args.bin, ram=args.ram)

    print(f"[*] Listening on {args.port} for {args.seconds}s ...")
    expect, samples = measure(args.port, args.seconds)
    if expect is None:
        expect = {"period_ms": 500, "duty_pct": 50}
        print("[-] TC_EXPECT not seen (boot banner missed?); using defaults 500ms/50%.")

    ok, report = verdict(expect, samples, tolerance_pct=args.tolerance_pct)
    if report.get("status") == "no_tcobs":
        report["hint"] = "jumper GPIO2->GPIO3 missing or board dead"  # observer hint names C5 pins
    if args.label:
        report["lowering_path"] = args.label
    print(json.dumps(report, indent=2))
    if report.get("status") == "no_tcobs":
        print("[-] Firmware alive but measures nothing: place a jumper GPIO2 -> GPIO3 on J2.")
    print("COREBOARD_BRINGUP_OK" if ok else "COREBOARD_BRINGUP_FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
