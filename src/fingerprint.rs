//! Behavioral Fingerprint Encoder
//! Runs RISC-V binaries in QEMU and captures execution traces for behavioral embeddings.

use tokio::process::Command;
use tracing::{info, error};

pub async fn generate_fingerprint(bin_path: &str) -> Result<String, String> {
    info!("Running QEMU trace for binary: {}", bin_path);

    let output = Command::new("qemu-system-riscv32")
        .args(&[
            "-nographic",
            "-machine", "virt",
            "-bios", "none",
            "-kernel", bin_path,
            "-d", "in_asm,cpu",
        ])
        .output()
        .await;

    match output {
        Ok(out) => {
            if out.status.success() {
                let trace = String::from_utf8_lossy(&out.stderr).to_string();
                Ok(trace)
            } else {
                let stderr = String::from_utf8_lossy(&out.stderr);
                error!("QEMU execution failed: {}", stderr);
                Err(format!("QEMU execution failed. Exit code: {}", out.status))
            }
        }
        Err(e) => {
            error!("Failed to invoke QEMU. Is 'qemu-system-riscv32' installed? Error: {}", e);
            Err(format!("QEMU invocation error: {}", e))
        }
    }
}
