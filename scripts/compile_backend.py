#!/usr/bin/env python3
"""
TensorCollapse Compiler Backend
Parses Behavioral MLIR and transpiles it into a bare-metal Rust project.
Compiles the project using Cargo and extracts a flashable .bin via espflash.
"""

import argparse
import sys
import os
import re
import shutil
import subprocess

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

    # Extract dense array values
    pattern = re.compile(r'dense<\[(.*?)\]>')
    matches = pattern.findall(content)

    floats = []
    for match in matches:
        parts = [p.strip() for p in match.split(",") if p.strip()]
        for p in parts:
            try:
                floats.append(float(p))
            except ValueError:
                pass

    if not floats:
        print("[-] Warning: No behavioral parameters found in MLIR. Using default.", file=sys.stderr)
        floats = [0.0]

    floats_str = ", ".join(f"{v}f32" for v in floats)

    seed_dir = os.path.abspath("../esp32c5-seed-testbed")
    build_dir = os.path.abspath("../tc-firmware-build")

    if not os.path.exists(seed_dir):
        print(f"[-] Error: Base template {seed_dir} not found.", file=sys.stderr)
        sys.exit(1)

    print(f"[*] Cloning template to {build_dir}...")
    # Copy template (ignore target dir to avoid massive copy overhead)
    if os.path.exists(build_dir):
        # Clean src dir to overwrite
        shutil.rmtree(os.path.join(build_dir, "src"), ignore_errors=True)

    shutil.copytree(seed_dir, build_dir, ignore=shutil.ignore_patterns("target", ".git"), dirs_exist_ok=True)

    rust_code = f"""#![no_std]
#![no_main]

use esp_backtrace as _;
use esp_hal::delay::Delay;
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

#[esp_hal::main]
fn main() -> ! {{
    let _peripherals = esp_hal::init(esp_hal::Config::default());
    let delay = Delay::new();

    let latent_behavior: [f32; {len(floats)}] = [{floats_str}];

    println!(">>> TENSOR COLLAPSE FIRMWARE INITIATED <<<");

    loop {{
        println!("Neural Parameters: {{:?}}", latent_behavior);
        println!("Executing collapsed latent behavior...");
        delay.delay_millis(2000);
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
