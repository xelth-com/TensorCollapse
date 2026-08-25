#!/usr/bin/env python3
"""
TensorCollapse observer-loop firmware builder + esptool shim.

One place that knows how to turn `firmware/boards/observer/*_main.rs` into a
flashable .bin, and how to talk to esptool across the v4/v5 command-spelling
change (v5 renamed `write_flash` -> `write-flash`, `chip_id` -> `chip-id`;
the underscore forms still work but print a deprecation warning).

Variants:
  dut       - drives GPIO4 with a runtime-settable square wave (board 1)
  observer  - measures GPIO5 and prints TCOBS lines (board 2)
  selftest  - single-board loopback, jumper GPIO4 -> GPIO5 (bring-up only)

Build dir defaults to <repo>/../tc-observer-build (the esp32c5-seed-testbed
clone the June bring-up already used); override with TC_OBS_BUILD_DIR.
"""

import os
import shutil
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FW_DIR = os.path.join(REPO_ROOT, "firmware", "boards", "observer")
BUILD_DIR = os.environ.get(
    "TC_OBS_BUILD_DIR", os.path.join(os.path.dirname(REPO_ROOT), "tc-observer-build")
)
SEED_DIR = os.environ.get(
    "TC_SEED_DIR", os.path.join(os.path.dirname(REPO_ROOT), "esp32c5-seed-testbed")
)
CHIP = os.environ.get("TC_ESPTOOL_CHIP", "esp32c5")
ESPTOOL = os.environ.get("TC_ESPTOOL_BIN", "esptool")
CRATE = "esp32c5-seed-testbed"
ELF_REL = os.path.join("target", "riscv32imac-unknown-none-elf", "release", CRATE)
APP_OFFSET = "0x10000"
BAUD = 115200

VARIANTS = {
    "dut": "dut_main.rs",
    "observer": "observer_main.rs",
    "selftest": "selftest_main.rs",
}

# Pin contract - single source of truth for the wiring table in the README and
# for anything that needs to name the pins (probe output, failure hints).
DUT_OUT_PIN = "GPIO4"
OBSERVER_IN_PIN = "GPIO5"
DUT_PIN_INDEX = 1  # index of GPIO4 in behavior.SAFE_PINS

RESPELL = ("write-flash", "chip-id", "load-ram", "read-mac", "flash-id")


def source_path(variant):
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant '{variant}'; expected one of {sorted(VARIANTS)}")
    return os.path.join(FW_DIR, VARIANTS[variant])


def bin_path(variant):
    return os.path.join(BUILD_DIR, f"{variant}_firmware.bin")


# --------------------------------------------------------------------------
# esptool command spelling (v5 hyphens, v4 underscores)
# --------------------------------------------------------------------------

def esptool_cmd(port, subcommand, *args, chip=CHIP, extra_global=()):
    """Builds an esptool argv. `subcommand` uses the v5 hyphenated spelling."""
    return [ESPTOOL, "--chip", chip, "--port", port, *extra_global, subcommand, *args]


def esptool_cmd_legacy(cmd):
    """The same argv with the v4 underscore spelling of the subcommand.

    Only known subcommand tokens are respelled, so ports and paths containing
    hyphens (/dev/tty-usb0) survive untouched.
    """
    return [c.replace("-", "_") if c in RESPELL else c for c in cmd]


def _looks_like_unknown_command(text):
    return "No such command" in text or "Error: Invalid value for" in text


def run_esptool(port, subcommand, *args, chip=CHIP, timeout=120, capture=True):
    """Runs esptool, retrying with the v4 spelling if v5's is rejected."""
    cmd = esptool_cmd(port, subcommand, *args, chip=chip)
    res = subprocess.run(cmd, timeout=timeout, capture_output=capture, text=True)
    if res.returncode == 0:
        return res
    blob = ((res.stdout or "") + (res.stderr or "")) if capture else ""
    legacy = esptool_cmd_legacy(cmd)
    if legacy != cmd and _looks_like_unknown_command(blob):
        res = subprocess.run(legacy, timeout=timeout, capture_output=capture, text=True)
    return res


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def ensure_build_dir():
    """Materializes the build dir from the seed testbed if it is missing."""
    if os.path.exists(os.path.join(BUILD_DIR, "Cargo.toml")):
        return True
    if not os.path.exists(os.path.join(SEED_DIR, "Cargo.toml")):
        return False
    print(f"[*] Seeding {BUILD_DIR} from {SEED_DIR} ...")
    shutil.copytree(
        SEED_DIR, BUILD_DIR, ignore=shutil.ignore_patterns("target", ".git"), dirs_exist_ok=True
    )
    return True


def build(variant, period_ms=None, duty_pct=None, quiet=False):
    """Copies the variant's main.rs into the crate, builds, saves the image.

    period_ms/duty_pct only matter for the `dut` variant, where they become the
    compile-time defaults (the fallback path for hosts whose serial port cannot
    reach the DUT's USB-Serial-JTAG console).
    """
    src = source_path(variant)
    if not os.path.exists(src):
        raise FileNotFoundError(src)
    if not ensure_build_dir():
        raise FileNotFoundError(
            f"No build dir at {BUILD_DIR} and no seed crate at {SEED_DIR}. "
            "Set TC_OBS_BUILD_DIR or TC_SEED_DIR."
        )

    dst = os.path.join(BUILD_DIR, "src", "main.rs")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)

    env = dict(os.environ)
    if variant == "dut":
        # Always set both, so a previous run's values can never leak in.
        env["TC_PERIOD_MS"] = str(int(period_ms if period_ms is not None else 500))
        env["TC_DUTY_PCT"] = str(int(duty_pct if duty_pct is not None else 50))

    print(f"[*] cargo build --release ({variant}) in {BUILD_DIR} ...")
    res = subprocess.run(
        ["cargo", "build", "--release"], cwd=BUILD_DIR, env=env, capture_output=quiet, text=True
    )
    if res.returncode != 0:
        if quiet:
            print(res.stdout or "", file=sys.stderr)
            print(res.stderr or "", file=sys.stderr)
        raise RuntimeError(f"cargo build failed for variant '{variant}'")

    elf = os.path.join(BUILD_DIR, ELF_REL)
    out = bin_path(variant)
    res = subprocess.run(
        ["espflash", "save-image", "--chip", CHIP, elf, out],
        cwd=BUILD_DIR,
        capture_output=quiet,
        text=True,
    )
    if res.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("espflash save-image failed")
    print(f"[+] Built {out} ({os.path.getsize(out)} bytes)")
    return out


def flash(port, bin_file, chip=CHIP):
    print(f"[*] Flashing {os.path.basename(bin_file)} -> {port} (chip={chip}) at {APP_OFFSET} ...")
    res = run_esptool(port, "write-flash", APP_OFFSET, bin_file, chip=chip, timeout=180)
    if res.returncode != 0:
        sys.stdout.write(res.stdout or "")
        sys.stderr.write(res.stderr or "")
        raise RuntimeError(f"esptool write-flash failed on {port}")
    print(f"[+] Flashed {port}.")


def selftest():
    """Offline checks: no hardware, no toolchain required."""
    for v in VARIANTS:
        assert os.path.exists(source_path(v)), f"missing firmware source for variant '{v}'"

    cmd = esptool_cmd("COM9", "write-flash", APP_OFFSET, "fw.bin")
    assert cmd == [
        ESPTOOL, "--chip", CHIP, "--port", "COM9", "write-flash", APP_OFFSET, "fw.bin"
    ], cmd
    assert esptool_cmd_legacy(cmd)[5] == "write_flash", esptool_cmd_legacy(cmd)
    # Only the subcommand is respelled - ports/paths with hyphens survive.
    keep = esptool_cmd_legacy(esptool_cmd("/dev/tty-usb0", "chip-id"))
    assert keep[4] == "/dev/tty-usb0" and keep[5] == "chip_id", keep

    # The pin contract the README documents must match the firmware sources.
    obs = open(source_path("observer"), encoding="utf-8").read()
    dut = open(source_path("dut"), encoding="utf-8").read()
    assert f"peripherals.{OBSERVER_IN_PIN}" in obs, "observer input pin drifted from the contract"
    assert f"peripherals.{DUT_OUT_PIN}" in dut, "DUT output pin drifted from the contract"
    assert "Output::new" not in obs, "observer firmware must not drive any pin"
    assert f"const PIN_INDEX: u32 = {DUT_PIN_INDEX};" in dut, "DUT pin_index drifted"
    print("OBSERVER_FW_SELFTEST_OK: variants present, pin contract consistent, esptool spellings ok.")


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Build/flash observer-loop firmware variants.")
    parser.add_argument("--variant", choices=sorted(VARIANTS), default="observer")
    parser.add_argument("--period-ms", type=int, default=500)
    parser.add_argument("--duty-pct", type=int, default=50)
    parser.add_argument("--flash-to", help="port to flash the built image to")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return

    out = build(args.variant, args.period_ms, args.duty_pct)
    if args.flash_to:
        flash(args.flash_to, out)


if __name__ == "__main__":
    main()
