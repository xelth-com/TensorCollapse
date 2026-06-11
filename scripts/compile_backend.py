#!/usr/bin/env python3
"""
TensorCollapse Compiler Backend
Parses the Behavioral IR (named TC_BEHAVIOR schema embedded in MLIR) and
transpiles it into a bare-metal Rust project. Compiles via Cargo and extracts
a flashable .bin via espflash.

The behavior schema is produced by the Hyperdecoder's SMOOTH collapse map
(pin = argmax of 5 logits, period = sigmoid-bounded). This backend only
materializes the schema into silicon — no behavioral decisions happen here.
"""

import argparse
import json
import sys
import os
import re
import shutil
import subprocess

SAFE_PINS = ["GPIO2", "GPIO4", "GPIO8", "GPIO12", "GPIO13"]


def parse_behavior(content):
    """Extracts the named behavior schema from the MLIR text.

    Primary: `// TC_BEHAVIOR: {...}` JSON line (Phase 4+).
    Fallback: legacy dense<[...]> floats mapped through the OLD chaotic
    abs%5 formula, so pre-Phase-4 MLIR artifacts still compile."""
    m = re.search(r'//\s*TC_BEHAVIOR:\s*(\{.*\})', content)
    if m:
        try:
            schema = json.loads(m.group(1))
            pin_index = int(schema["pin_index"]) % len(SAFE_PINS)
            period_ms = max(100, min(2000, int(schema["period_ms"])))
            raw = [float(v) for v in schema.get("raw_params", [])] or [0.0]
            return pin_index, period_ms, raw, "schema"
        except (json.JSONDecodeError, KeyError, ValueError) as e:
            print(f"[-] Warning: malformed TC_BEHAVIOR line ({e}); trying legacy dense<> fallback.",
                  file=sys.stderr)

    floats = []
    for match in re.findall(r'dense<\[(.*?)\]>', content):
        for p in (s.strip() for s in match.split(",") if s.strip()):
            try:
                floats.append(float(p))
            except ValueError:
                pass
    if not floats:
        print("[-] Warning: No behavioral parameters found in MLIR. Using defaults.", file=sys.stderr)
        floats = [0.0, 500.0]

    pin_index = int(abs(floats[0])) % len(SAFE_PINS)
    period_ms = max(100, min(2000, int(abs(floats[1])) if len(floats) > 1 else 500))
    return pin_index, period_ms, floats, "legacy-dense"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Path to behavioral_ir.mlir")
    parser.add_argument("--output", required=True, help="Path to write the output firmware.bin")
    args = parser.parse_args()

    input_mlir = os.path.abspath(args.input)
    output_bin = os.path.abspath(args.output)

    if not os.path.exists(input_mlir):
        print(f"[-] Error: MLIR file {input_mlir} does not exist.", file=sys.stderr)
        sys.exit(1)

    print(f"[*] Parsing MLIR from {input_mlir}...")
    with open(input_mlir, "r") as f:
        content = f.read()

    pin_index, period_ms, raw_params, source = parse_behavior(content)
    print(f"[*] Behavior ({source}): pin_index={pin_index} ({SAFE_PINS[pin_index]}), period_ms={period_ms}")

    floats_str = ", ".join(f"{v}f32" for v in raw_params)
    half_period = max(1, period_ms // 2)

    # Anchor sibling dirs to the repo root (parent of scripts/), not the CWD,
    # so the backend works no matter where it is invoked from.
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    seed_dir = os.environ.get("TC_SEED_DIR", os.path.join(os.path.dirname(repo_root), "esp32c5-seed-testbed"))
    build_dir = os.environ.get("TC_FW_BUILD_DIR", os.path.join(os.path.dirname(repo_root), "tc-firmware-build"))

    if not os.path.exists(seed_dir):
        print(f"[-] Error: Base template {seed_dir} not found.", file=sys.stderr)
        sys.exit(1)

    print(f"[*] Cloning template to {build_dir}...")
    # Copy template (ignore target dir to avoid massive copy overhead)
    if os.path.exists(build_dir):
        # Clean src dir to overwrite
        shutil.rmtree(os.path.join(build_dir, "src"), ignore_errors=True)

    shutil.copytree(seed_dir, build_dir, ignore=shutil.ignore_patterns("target", ".git"), dirs_exist_ok=True)

    match_arms = "\n".join(
        f"        {i} => Output::new(peripherals.{pin}, Level::Low, OutputConfig::default()),"
        for i, pin in enumerate(SAFE_PINS[:-1])
    )
    last_pin = SAFE_PINS[-1]

    rust_code = f"""#![no_std]
#![no_main]

use esp_backtrace as _;
use esp_hal::delay::Delay;
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

#[esp_hal::main]
fn main() -> ! {{
    let peripherals = esp_hal::init(esp_hal::Config::default());
    let delay = Delay::new();

    // Provenance: raw decoder outputs that produced this behavior
    let latent_behavior: [f32; {len(raw_params)}] = [{floats_str}];

    // Collapsed behavior schema (decided upstream by the smooth collapse map)
    let pin_index: u32 = {pin_index};
    let period_ms: u32 = {period_ms};

    println!(">>> TENSOR COLLAPSE FIRMWARE INITIATED <<<");
    println!("Neural Parameters: {{:?}}", latent_behavior);
    // Machine-parseable line for serial monitors / observer boards
    println!("TC_BEHAVIOR {{{{\\"pin_index\\":{pin_index},\\"period_ms\\":{period_ms}}}}}");

    // Output::new in esp-hal 1.1.1 internally type-erases the pin,
    // so all match arms unify to the same Output<'static> type.
    use esp_hal::gpio::{{Level, Output, OutputConfig}};

    let mut dynamic_pin: Output<'static> = match pin_index {{
{match_arms}
        _ => Output::new(peripherals.{last_pin}, Level::Low, OutputConfig::default()),
    }};

    loop {{
        println!("TC_TICK pin_index={{}} period_ms={{}}", pin_index, period_ms);
        dynamic_pin.set_high();
        delay.delay_millis({half_period});
        dynamic_pin.set_low();
        delay.delay_millis({half_period});
    }}
}}
"""

    main_rs_path = os.path.join(build_dir, "src", "main.rs")
    os.makedirs(os.path.dirname(main_rs_path), exist_ok=True)
    with open(main_rs_path, "w") as f:
        f.write(rust_code)

    print("[*] Compiling injected firmware via Cargo...")
    res = subprocess.run(["cargo", "build", "--release"], cwd=build_dir)
    if res.returncode != 0:
        print("[-] Cargo build failed.", file=sys.stderr)
        sys.exit(1)

    # Note: Package name in Cargo.toml is still esp32c5-seed-testbed
    elf_path = os.path.join(build_dir, "target", "riscv32imac-unknown-none-elf", "release", "esp32c5-seed-testbed")

    print("[*] Packaging final firmware.bin using espflash...")
    # We do NOT use --merge here, so the binary is meant for offset 0x10000 (app partition)
    # exactly as our `flash` TCL step expects.
    res = subprocess.run(["espflash", "save-image", "--chip", "esp32c5", elf_path, output_bin], cwd=build_dir)

    if res.returncode == 0 and os.path.exists(output_bin):
        print(f"[+] Successfully compiled real ESP32-C5 firmware to {output_bin}")
    else:
        print("[-] Failed to generate firmware.bin via espflash.", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
